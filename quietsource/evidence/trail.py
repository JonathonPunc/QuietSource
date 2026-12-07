"""Research trail: a timeline of what the research actually did."""

from __future__ import annotations

import threading
import time

_lock = threading.Lock()
_events: list[dict] = []
_t0 = time.time()


def reset() -> None:
    global _t0
    with _lock:
        _events.clear()
        _t0 = time.time()


def event(kind: str, **data) -> None:
    with _lock:
        _events.append({"t": round(time.time() - _t0, 1), "kind": kind, **data})


def events() -> list[dict]:
    with _lock:
        return list(_events)
