"""Check there's enough memory for the chosen model before research starts.

On Tails everything lives in RAM, and when memory runs out the system stops
the whole app half-way through a run, with no explanation. Measured on Tails
7.18 (no graphics card, 16k context, 8-bit KV cache): a Quick run with
qwen3:8b peaked at 13.1 GB in total, Tails itself included, so the model
process plus the app need about twice the model's 5.2 GB download.
"""

from __future__ import annotations

import json
import urllib.request

MODEL_FACTOR = 2.0  # model process memory / model file size, CPU, 16k context
APP_OVERHEAD_GB = 1.0
GB = 1024 ** 3


def available_gb() -> float | None:
    """Memory the system can still hand out, plus free swap (Tails uses zram)."""
    try:
        info = {}
        with open("/proc/meminfo") as f:
            for line in f:
                k, v = line.split(":", 1)
                info[k] = int(v.split()[0]) * 1024
        return (info["MemAvailable"] + info.get("SwapFree", 0) * 0.5) / GB
    except (OSError, KeyError, ValueError):
        return None


def _get(url: str) -> dict:
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    with opener.open(url, timeout=5) as r:
        return json.load(r)


def needed_gb(model: str, ollama_url: str) -> float | None:
    """Extra memory this model still needs (0 if Ollama already has it loaded)."""
    name = model.split(":", 1)[1] if model.startswith("ollama:") else model
    base = ollama_url.rstrip("/")
    try:
        loaded = {m.get("name") for m in _get(f"{base}/api/ps").get("models", [])}
        if name in loaded or f"{name}:latest" in loaded:
            return APP_OVERHEAD_GB
        for m in _get(f"{base}/api/tags").get("models", []):
            if m.get("name") in (name, f"{name}:latest"):
                return m.get("size", 0) / GB * MODEL_FACTOR + APP_OVERHEAD_GB
    except (OSError, ValueError):
        return None
    return None


def memory_warning(model: str, ollama_url: str) -> str | None:
    """A plain-language warning if the model probably won't fit, else None."""
    need, have = needed_gb(model, ollama_url), available_gb()
    if need is None or have is None or have >= need:
        return None
    name = model.split(":", 1)[-1] if model.count(":") > 1 else model.removeprefix("ollama:")
    return (f"This computer has about {have:.1f} GB of memory free, but {name} needs about "
            f"{need:.1f} GB. The research will probably be stopped part-way when memory runs "
            "out. Close other programs, or choose a smaller model (for example qwen3:4b).")
