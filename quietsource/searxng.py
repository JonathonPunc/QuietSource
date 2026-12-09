"""A private SearXNG started for each research run and stopped afterwards.

At Maximum privacy it runs inside the research sandbox, so it can only reach
the internet through Tor no matter what its settings say. Its settings also
send everything through the proxy, with a fresh secret key every run, no
rate-limiter database, no image proxy and nothing listening outside
127.0.0.1. Install with tools/install_searxng.sh.
"""

from __future__ import annotations

import json
import os
import secrets
import socket
import subprocess
import tempfile
import threading
import time
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
HOME = Path(os.environ.get("QS_SEARXNG_DIR", ROOT / ".searxng"))
PYTHON = HOME / "venv" / "bin" / "python"


# Web engines that return results over Tor (tested 2026-11-23, query by
# query, one engine at a time). Each fails now and then depending on the Tor
# exit, so requests rotate over several circuits and are retried. Weights
# rank the big indexes above the small community ones, whose loose matching
# otherwise floods results with pages that only share a word with the query.
#
# Left out: DuckDuckGo and Google (CAPTCHA over Tor), Brave (rate limited),
# Qwant, Mojeek, Swisscows, Dogpile (access denied), Startpage (proof-of-work
# CAPTCHA), Marginalia (needs a personal API key), Wikipedia and Wikidata
# (need a contact URL sent with every request, which would label our
# traffic), Yandex (works, but its operator is subject to Russian authorities).
ENGINES = {"yahoo": 1.5, "gmx": 1.5, "bing": 1.5, "encyclosearch": 1.0,
           "mwmbl": 0.5, "wiby": 0.3}
ENABLED = list(ENGINES)
CIRCUITS = 8  # Tor circuits searches rotate over


def _proxies(proxy: str) -> list[str]:
    """One proxy entry per circuit: Tor isolates streams by SOCKS username."""
    if not proxy.startswith("socks5h://"):
        return [proxy]
    host = proxy.removeprefix("socks5h://").split("@")[-1]
    return [f"socks5h://sx-{secrets.token_hex(6)}:x@{host}" for _ in range(CIRCUITS)]


class SearxError(RuntimeError):
    pass


def installed() -> bool:
    return PYTHON.exists() and (HOME / "src" / "searx").is_dir()


def _free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def settings_yaml(port: int, proxy: str | None) -> str:
    # JSON is valid YAML, so no YAML library is needed.
    outgoing = {"request_timeout": 8.0, "max_request_timeout": 20.0, "pool_connections": 20,
                "retries": 2}  # each retry takes the next circuit
    if proxy:
        outgoing["proxies"] = {"all://": _proxies(proxy)}
        if proxy.startswith("socks5h://"):
            outgoing["using_tor_proxy"] = True
            outgoing["extra_proxy_timeout"] = 10
    return json.dumps({
        # Only the engines listed here exist; every other default engine is dropped.
        "use_default_settings": {"engines": {"keep_only": ENABLED}},
        "general": {"debug": False, "instance_name": "Quiet Source (private)",
                    "enable_metrics": False},
        "server": {"bind_address": "127.0.0.1", "port": port,
                   "secret_key": secrets.token_hex(32), "limiter": False,
                   "public_instance": False, "image_proxy": False, "method": "GET"},
        "valkey": {"url": False},
        "search": {"formats": ["html", "json"], "safe_search": 0, "autocomplete": ""},
        "outgoing": outgoing,
        "engines": [{"name": e, "disabled": False, "inactive": False, "weight": w}
                    for e, w in ENGINES.items()],
    }, indent=1)


TOR_DOWN = ("Tor is running but can't reach the Tor network right now, so the private "
            "search engine can't start. This often happens after a VPN reconnects or the "
            "network changes. Restart Tor (sudo systemctl restart tor), wait a minute, and "
            "try again. If it keeps happening, your network may be blocking Tor: turn on "
            "your VPN, or set up Tor bridges. On Tails, check the Tor status icon at the "
            "top right.")
STARTUP_TRIES = 3  # each try uses fresh Tor circuits


class Instance:
    """Our private SearXNG. With Tor it checks, once at startup, that its
    traffic really leaves through Tor, and quits if that one request fails;
    a slow circuit shouldn't end the whole run, so startup is retried."""

    def __init__(self, proxy: str | None, port: int | None = None):
        if not installed():
            raise SearxError("SearXNG isn't installed. Run tools/install_searxng.sh")
        self._dir = Path(tempfile.mkdtemp(prefix="qs-searxng-"))
        self.proc = None
        try:
            for attempt in range(1, STARTUP_TRIES + 1):
                self.port = port if port and attempt == 1 else _free_port()
                self.url = f"http://127.0.0.1:{self.port}"
                if self._start(proxy):
                    return
                if not self._tor_check_failed():
                    raise SearxError(f"SearXNG exited during startup "
                                     f"(code {self.proc.returncode})")
                time.sleep(3 * attempt)
            raise SearxError(TOR_DOWN)
        except BaseException:
            self.stop()
            raise

    def _start(self, proxy: str | None) -> bool:
        """Start once (new settings, so new circuits). True when it's serving."""
        (self._dir / "settings.yml").write_text(settings_yaml(self.port, proxy))
        env = {k: v for k, v in os.environ.items()
               if not k.lower().endswith("_proxy")}  # it uses its own settings, not ours
        env["SEARXNG_SETTINGS_PATH"] = str(self._dir / "settings.yml")
        env["PYTHONPATH"] = str(HOME / "src")  # runs from source; no install step needed
        env["NO_PROXY"] = "127.0.0.1,localhost"
        env["TMPDIR"] = str(self._dir)  # its caches go here and are deleted with it
        from .hardening import CHILD_PRELUDE
        # It holds the search queries in memory: no crash dumps for it either.
        run = CHILD_PRELUDE + ("import runpy; runpy.run_module('searx.webapp', "
                               "run_name='__main__', alter_sys=True)")
        self.proc = subprocess.Popen([str(PYTHON), "-c", run], env=env,
                                     cwd=self._dir, stdout=subprocess.DEVNULL,
                                     stderr=subprocess.PIPE, stdin=subprocess.DEVNULL,
                                     text=True, errors="replace")
        # Its error output is read in memory only (it can contain search
        # addresses): the last lines are kept until startup, then discarded.
        self._startup_lines: list[str] = []
        self._serving = threading.Event()
        threading.Thread(target=self._drain, args=(self.proc,), daemon=True).start()
        return self._wait()

    def _drain(self, proc) -> None:
        for line in proc.stderr:
            if not self._serving.is_set():
                self._startup_lines = (self._startup_lines + [line])[-50:]

    def _tor_check_failed(self) -> bool:
        try:
            self.proc.wait(2)  # let the reader take its last lines
        except subprocess.TimeoutExpired:
            pass
        time.sleep(0.2)
        return any("Invalid network configuration" in line for line in self._startup_lines)

    def _wait(self, timeout: float = 45.0) -> bool:
        opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
        deadline = time.time() + timeout
        while time.time() < deadline:
            if self.proc.poll() is not None:
                return False
            try:
                with opener.open(f"{self.url}/healthz", timeout=2) as r:
                    if r.status == 200:
                        self._serving.set()
                        self._startup_lines = []
                        return True
            except OSError:
                time.sleep(0.5)
        self.proc.kill()
        raise SearxError("SearXNG didn't start in time")

    def stop(self) -> None:
        if self.proc is not None and self.proc.poll() is None:
            self.proc.terminate()
            try:
                self.proc.wait(5)
            except subprocess.TimeoutExpired:
                self.proc.kill()
        import shutil
        shutil.rmtree(self._dir, ignore_errors=True)

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.stop()
