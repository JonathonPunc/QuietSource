"""Keep decrypted research out of crash dumps.

If a process crashes, Linux can save its whole memory to disk. With
systemd-coredump (Mint, Ubuntu, Fedora...) that happens even when core files
are "turned off" with ulimit, and the dumps are kept for days under
/var/lib/systemd/coredump. This app's memory holds decrypted reports and,
while unlocked, the vault key.

Marking a process non-dumpable makes the kernel skip the dump entirely. It
also stops other programs running as the same user from attaching a debugger
to read its memory. It has to be done in every process, because starting a
new program resets it.
"""

from __future__ import annotations

import ctypes
import resource
import sys

PR_SET_DUMPABLE = 4
PR_GET_DUMPABLE = 3

# Prepended to a child Python program (e.g. SearXNG) so it is protected too.
CHILD_PRELUDE = ("import ctypes; ctypes.CDLL(None).prctl(4, 0, 0, 0, 0); "
                 "import resource; resource.setrlimit(resource.RLIMIT_CORE, (0, 0)); ")


def no_core_dumps() -> bool:
    """Returns True if the process is now non-dumpable."""
    if not sys.platform.startswith("linux"):
        return False
    try:
        resource.setrlimit(resource.RLIMIT_CORE, (0, 0))
    except (ValueError, OSError):
        pass
    try:
        libc = ctypes.CDLL(None, use_errno=True)
        libc.prctl(PR_SET_DUMPABLE, 0, 0, 0, 0)
        return libc.prctl(PR_GET_DUMPABLE, 0, 0, 0, 0) == 0
    except (OSError, AttributeError):
        return False


def is_dumpable() -> bool:
    libc = ctypes.CDLL(None, use_errno=True)
    return libc.prctl(PR_GET_DUMPABLE, 0, 0, 0, 0) != 0
