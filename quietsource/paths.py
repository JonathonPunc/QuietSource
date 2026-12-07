"""Where the app keeps its data, on normal Linux and on Tails.

On Tails the home folder lives in RAM and is wiped at shutdown; only
~/Persistent survives (when Persistent Storage is unlocked). So on Tails the
vault, settings and models go under ~/Persistent/QuietSource. Without
Persistent Storage everything still works, but is gone when Tails shuts down,
and the app says so.
"""

from __future__ import annotations

import os
import re
from pathlib import Path


def is_tails() -> bool:
    try:
        text = Path("/etc/os-release").read_text()
    except OSError:
        text = ""
    return (bool(re.search(r'^ID="?tails"?$', text, re.MULTILINE))
            or "TAILS_PRODUCT_NAME" in text or Path("/etc/amnesia").is_dir())


def tails_persistent() -> Path | None:
    p = Path.home() / "Persistent"
    return p if p.is_dir() and os.access(p, os.W_OK) else None


LEGACY_NAME = "AutomatedResearch"  # the app's name before it became Quiet Source


def data_root() -> Path:
    if override := os.environ.get("QS_DATA_DIR"):
        return Path(override)
    base = persistent if is_tails() and (persistent := tails_persistent()) else Path.home()
    new, old = base / "QuietSource", base / LEGACY_NAME
    # A vault made before the rename stays where it is; nothing is moved.
    if not (new / "vault").exists() and (old / "vault").exists():
        return old
    return new


def amnesic_warning() -> str | None:
    """A warning when saved research won't survive a restart."""
    if is_tails() and not tails_persistent() and not os.environ.get("QS_DATA_DIR"):
        return ("Persistent Storage isn't unlocked, so your research will be deleted when "
                "Tails shuts down. Unlock it at the Welcome Screen to keep your work.")
    return None
