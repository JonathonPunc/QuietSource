"""Network sandbox: run research where only approved local services exist.

The research process runs in its own Linux network namespace. That namespace
has a loopback interface and nothing else: no route to the internet and no DNS
server. The only things it can reach are relays we create, each of which
forwards to one approved service outside (Tor's SOCKS port, Ollama, a local
SearXNG). So even a library that ignores proxy settings can't make a direct
connection: there is nowhere for the packets to go.

Relays cross the namespace boundary over Unix sockets in a private tmpfs
directory (the filesystem is shared; the network is not).

No root is needed: this uses an unprivileged user namespace.
"""

from __future__ import annotations

import asyncio
import ctypes
import fcntl
import json
import os
import socket
import struct
import subprocess
import sys
import tempfile
import threading
from dataclasses import dataclass
from pathlib import Path

CLONE_NEWUSER = 0x10000000
CLONE_NEWNET = 0x40000000
CLONE_NEWNS = 0x00020000
MS_NOSUID, MS_NODEV, MS_NOEXEC = 0x2, 0x4, 0x8
MS_BIND, MS_REC, MS_PRIVATE = 0x1000, 0x4000, 0x40000

# Host services reachable through Unix sockets on the shared filesystem. A
# network namespace doesn't cover these, so the sandbox also gets a private
# view of these folders, emptied. /run holds the DNS resolver
# (systemd-resolved, nscd), D-Bus, Avahi, the user's GPG and keyring agents
# and the systemd user manager; /tmp/.X11-unix is the display (keystrokes,
# screenshots).
HIDDEN_DIRS = ("/run", "/tmp/.X11-unix")
SIOCGIFFLAGS = 0x8913
SIOCSIFFLAGS = 0x8914
IFF_UP = 0x1

ENV_SANDBOXED = "QS_SANDBOXED"
ENV_SPEC = "QS_SANDBOX_SPEC"


@dataclass(frozen=True)
class Endpoint:
    name: str
    host: str  # where the service really is (outside)
    port: int  # same port is exposed on 127.0.0.1 inside


class SandboxError(RuntimeError):
    pass


def in_sandbox() -> bool:
    return os.environ.get(ENV_SANDBOXED) == "1"


def runtime_dir() -> Path:
    """A private directory in RAM (tmpfs) for sockets and temp files."""
    base = os.environ.get("XDG_RUNTIME_DIR")
    if not base or not Path(base).is_dir():
        base = "/dev/shm"
    d = Path(tempfile.mkdtemp(prefix="quietsource-", dir=base))
    os.chmod(d, 0o700)
    return d


# ---------------------------------------------------------------- relays

async def _pipe(reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
    try:
        while data := await reader.read(65536):
            writer.write(data)
            await writer.drain()
    except (ConnectionError, OSError):
        pass
    finally:
        try:
            writer.close()
        except OSError:
            pass


async def _bridge(client_r, client_w, open_upstream) -> None:
    try:
        up_r, up_w = await open_upstream()
    except OSError:
        client_w.close()  # fail closed: the service isn't there
        return
    await asyncio.gather(_pipe(client_r, up_w), _pipe(up_r, client_w))


def _start_loop_thread(setup) -> threading.Thread:
    """Run an asyncio loop in a daemon thread; `setup` creates the servers."""
    ready = threading.Event()
    errors: list[BaseException] = []

    def runner():
        loop = asyncio.new_event_loop()
        asyncio.set_event_loop(loop)
        try:
            loop.run_until_complete(setup())
        except BaseException as exc:  # noqa: BLE001
            errors.append(exc)
            ready.set()
            return
        ready.set()
        loop.run_forever()

    t = threading.Thread(target=runner, daemon=True, name="sandbox-relay")
    t.start()
    ready.wait(10)
    if errors:
        raise SandboxError(f"Relay setup failed: {errors[0]}")
    return t


def start_outer_relays(endpoints: list[Endpoint], sock_dir: Path) -> threading.Thread:
    """Outside: Unix socket -> real TCP service."""
    async def setup():
        for ep in endpoints:
            path = str(sock_dir / f"{ep.name}.sock")

            async def handle(r, w, ep=ep):
                await _bridge(r, w, lambda: asyncio.open_connection(ep.host, ep.port))

            await asyncio.start_unix_server(handle, path=path)
            os.chmod(path, 0o600)
    return _start_loop_thread(setup)


def start_inner_relays(endpoints: list[Endpoint], sock_dir: Path) -> threading.Thread:
    """Inside: 127.0.0.1:port -> Unix socket."""
    async def setup():
        for ep in endpoints:
            path = str(sock_dir / f"{ep.name}.sock")

            async def handle(r, w, path=path):
                await _bridge(r, w, lambda: asyncio.open_unix_connection(path))

            await asyncio.start_server(handle, host="127.0.0.1", port=ep.port)
    return _start_loop_thread(setup)


# ------------------------------------------------------- entering the jail

def _unshare(flags: int) -> None:
    if hasattr(os, "unshare"):
        os.unshare(flags)
        return
    libc = ctypes.CDLL(None, use_errno=True)
    if libc.unshare(flags) != 0:
        err = ctypes.get_errno()
        raise OSError(err, os.strerror(err))


def _write(path: str, text: str) -> None:
    with open(path, "w") as f:
        f.write(text)


def _loopback_up() -> None:
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
        ifreq = struct.pack("16sH14x", b"lo", 0)
        flags = struct.unpack("16sH14x", fcntl.ioctl(s.fileno(), SIOCGIFFLAGS, ifreq))[1]
        fcntl.ioctl(s.fileno(), SIOCSIFFLAGS, struct.pack("16sH14x", b"lo", flags | IFF_UP))


def _mount(source: str | None, target: str, fstype: str | None, flags: int,
           data: str | None = None) -> None:
    libc = ctypes.CDLL(None, use_errno=True)
    enc = lambda s: s.encode() if s is not None else None  # noqa: E731
    if libc.mount(enc(source), enc(target), enc(fstype), ctypes.c_ulong(flags), enc(data)) != 0:
        err = ctypes.get_errno()
        raise OSError(err, f"mount {target}: {os.strerror(err)}")


def hide_host_services(keep: list[Path]) -> None:
    """Replace HIDDEN_DIRS with empty folders in this mount namespace, then
    put back only `keep` (the sandbox's own sockets and temp folder)."""
    _mount(None, "/", None, MS_REC | MS_PRIVATE)  # changes stay inside the sandbox
    held = {}
    for p in keep:
        if any(str(p).startswith(d + "/") for d in HIDDEN_DIRS):
            held[p] = os.open(p, os.O_PATH | os.O_DIRECTORY)
    for d in HIDDEN_DIRS:
        if os.path.isdir(d):
            _mount("tmpfs", d, "tmpfs", MS_NOSUID | MS_NODEV | MS_NOEXEC, "mode=755,size=4m")
    for p, fd in held.items():
        os.makedirs(p, exist_ok=True)
        _mount(f"/proc/self/fd/{fd}", str(p), None, MS_BIND | MS_REC)
        os.close(fd)


def enter_namespace(keep: list[Path] | None = None) -> None:
    """Move this (single-threaded) process into a fresh, empty network
    namespace, with host services' sockets hidden."""
    uid, gid = os.getuid(), os.getgid()
    try:
        _unshare(CLONE_NEWUSER | CLONE_NEWNET | CLONE_NEWNS)
    except OSError as exc:
        raise SandboxError(
            f"Couldn't create a network sandbox ({exc}). Unprivileged user namespaces "
            "may be disabled on this system."
        ) from exc
    _write("/proc/self/setgroups", "deny")
    _write("/proc/self/uid_map", f"{uid} {uid} 1")
    _write("/proc/self/gid_map", f"{gid} {gid} 1")
    _loopback_up()
    try:
        hide_host_services(keep or [])
    except OSError as exc:  # fail closed: don't research with the resolver reachable
        raise SandboxError(f"Couldn't hide host services from the sandbox ({exc}).") from exc


def sandboxed_main() -> int:
    """Entry point of the child process (python -m quietsource.sandbox)."""
    spec = json.loads(os.environ.pop(ENV_SPEC))
    endpoints = [Endpoint(**e) for e in spec["endpoints"]]
    enter_namespace(keep=[Path(spec["sock_dir"]).parent])  # before any thread exists
    # After entering: a non-dumpable process can't write its own uid_map.
    from .hardening import no_core_dumps
    no_core_dumps()
    start_inner_relays(endpoints, Path(spec["sock_dir"]))
    os.environ[ENV_SANDBOXED] = "1"
    from .cli import main
    return main(spec["argv"])


# ----------------------------------------------------------- parent side

def run_sandboxed(argv: list[str], endpoints: list[Endpoint],
                  pass_fds: tuple[int, ...] = ()) -> int:
    """Re-run the CLI inside the sandbox, relaying only `endpoints`."""
    work = runtime_dir()
    sock_dir = work / "sockets"
    sock_dir.mkdir(mode=0o700)
    start_outer_relays(endpoints, sock_dir)

    env = os.environ.copy()
    env[ENV_SPEC] = json.dumps({
        "argv": argv,
        "sock_dir": str(sock_dir),
        "endpoints": [e.__dict__ for e in endpoints],
    })
    # Temp files (downloaded PDFs etc.) stay in RAM, never on disk.
    tmp = work / "tmp"
    tmp.mkdir(mode=0o700)
    env["TMPDIR"] = str(tmp)
    try:
        proc = subprocess.run(
            [sys.executable, "-m", "quietsource.sandbox"],
            env=env, pass_fds=pass_fds,
        )
        return proc.returncode
    finally:
        subprocess.run(["rm", "-rf", "--", str(work)], check=False)


if __name__ == "__main__":
    sys.exit(sandboxed_main())
