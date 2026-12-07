"""Privacy guardrails applied before the research engine is imported.

Everything here fails closed: if a privacy requirement can't be met, the run
stops instead of quietly falling back to something less private.
"""

from __future__ import annotations

import json
import os
import re
import socket
from dataclasses import dataclass, field
from pathlib import Path
from urllib.parse import urlparse

ROOT = Path(__file__).resolve().parent.parent
ENGINE_DIR = ROOT / "engine"
TIKTOKEN_DIR = ROOT / "assets" / "tiktoken"

LEVELS = ("maximum", "balanced", "convenience")

# Providers that run on this machine. "openai" counts as local only when its
# base URL points at localhost (llama.cpp, LM Studio and similar servers).
LOCAL_PROVIDERS = {"ollama", "vllm_openai"}
LOCALHOSTS = {"localhost", "127.0.0.1", "::1"}

# Search backends that need no account or API key.
FREE_SEARCH = {
    "searx": "searx",
    "duckduckgo": "duckduckgo",
    "academic": "openalex,arxiv,semantic_scholar,pubmed_central",
}

# Env vars that turn on third-party services inside the engine or its
# libraries. They are always removed or forced off.
FORCED_ENV = {
    "LANGCHAIN_TRACING_V2": "false",
    "LANGSMITH_TRACING": "false",
    "IMAGE_GENERATION_ENABLED": "false",
    "CONTEXT_FILTER": "keyword",
    "MCP_STRATEGY": "disabled",
    "HF_HUB_OFFLINE": "1",
    "HF_HUB_DISABLE_TELEMETRY": "1",
    "ANONYMIZED_TELEMETRY": "False",
    "DO_NOT_TRACK": "1",
    "SCARF_NO_ANALYTICS": "true",
}
REMOVED_ENV = ("LANGCHAIN_API_KEY", "LANGSMITH_API_KEY", "TYPESAFE_API_KEY")
DEFAULT_TOR_PROXY = "socks5h://127.0.0.1:9050"


class PrivacyError(RuntimeError):
    """A privacy requirement for the chosen level can't be met."""


def is_cloud_model(entry: dict) -> bool:
    """Ollama "cloud" models are listed like local ones, but Ollama forwards
    every prompt to ollama.com. Ollama marks them with remote_host /
    remote_model; their names end in "-cloud" or ":cloud"."""
    name = str(entry.get("name") or entry.get("model") or "")
    return bool(entry.get("remote_host") or entry.get("remote_model")) \
        or name.endswith(("-cloud", ":cloud"))


def ollama_models(ollama_url: str, timeout: float = 5) -> tuple[set[str], set[str]]:
    """(local, cloud) model names known to a local Ollama, with and without ":latest"."""
    import urllib.request
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))  # local: never a proxy
    with opener.open(f"{ollama_url.rstrip('/')}/api/tags", timeout=timeout) as r:
        tags = json.load(r)
    local, cloud = set(), set()
    for m in tags.get("models", []):
        name = str(m.get("name") or m.get("model") or "")
        (cloud if is_cloud_model(m) else local).update({name, name.removesuffix(":latest")})
    return local, cloud


def require_local_model(model: str, local: set[str], cloud: set[str]) -> None:
    name = model.split(":", 1)[1] if model.startswith("ollama:") else model
    if name in cloud or name.endswith(("-cloud", ":cloud")):
        raise PrivacyError(
            f"{name} is an Ollama cloud model: Ollama would send your questions, sources and "
            "reports to ollama.com, outside Tor. Choose a model that runs on this computer. "
            "To switch Ollama's cloud features off entirely, see the README (OLLAMA_NO_CLOUD).")


def _search_options():
    from .search_options import SearchOptions
    return SearchOptions()


@dataclass
class RunSettings:
    level: str = "maximum"
    model: str = "ollama:qwen3:8b"
    embedding: str = "ollama:nomic-embed-text"
    search: str = "searx"  # searx | duckduckgo | academic | off
    searx_url: str | None = None
    searx_managed: bool = False  # our own SearXNG, started per run (see searxng.py)
    docs: Path | None = None
    proxy: str | None = None
    ollama_url: str = "http://127.0.0.1:11434"
    num_ctx: int = 16384  # Ollama context window; its default (4096) is too small
    openai_base_url: str | None = None
    allow_cloud: bool = False
    depth: str = "standard"  # see presets.py
    check_claims: bool = True  # Phase 2: check every claim against the sources
    leads: bool | None = None  # forum leads; None = on for deep research only
    corroborate: bool = False  # look for each supported claim in other, independent sources
    read_pdfs: bool = False  # parse PDFs from the web (off: a crafted PDF could exploit the parser)
    notes: list[str] = field(default_factory=list)  # facts the user confirmed (clarify step)
    search_options: "SearchOptions" = field(default_factory=lambda: _search_options())
    warnings: list[str] = field(default_factory=list)


def is_tails() -> bool:
    from .paths import is_tails as _is_tails
    return _is_tails()


def _is_local_url(url: str | None) -> bool:
    return bool(url) and (urlparse(url).hostname or "") in LOCALHOSTS


def provider_is_local(provider_model: str, openai_base_url: str | None) -> bool:
    provider = provider_model.split(":", 1)[0]
    if provider in LOCAL_PROVIDERS:
        return True
    return provider == "openai" and _is_local_url(openai_base_url)


def check_proxy_reachable(proxy: str) -> None:
    """Kill switch (basic): refuse to run if the proxy isn't listening."""
    parsed = urlparse(proxy)
    if parsed.scheme not in {"socks5h", "socks5", "http", "https"}:
        raise PrivacyError(f"Unsupported proxy scheme: {parsed.scheme!r}")
    if parsed.scheme == "socks5":
        raise PrivacyError(
            "Use socks5h:// (not socks5://) so DNS lookups also go through the proxy."
        )
    host, port = parsed.hostname, parsed.port
    if not host or not port:
        raise PrivacyError(f"Proxy needs a host and port: {proxy!r}")
    try:
        with socket.create_connection((host, port), timeout=3):
            pass
    except OSError as exc:
        raise PrivacyError(
            f"Proxy {host}:{port} isn't reachable ({exc}). Refusing to run without it. "
            "Is Tor running? (sudo systemctl start tor)"
        ) from exc


def validate(s: RunSettings) -> RunSettings:
    """Check settings against the privacy level. Raises PrivacyError."""
    if s.level not in LEVELS:
        raise PrivacyError(f"Unknown privacy level {s.level!r}; choose from {LEVELS}")
    from .presets import DEPTHS
    if s.depth not in DEPTHS:
        raise PrivacyError(f"Unknown depth {s.depth!r}; choose from {', '.join(DEPTHS)}")

    if s.search not in {*FREE_SEARCH, "off"}:
        raise PrivacyError(
            f"Unknown search option {s.search!r}. Phase 0 supports only free search: "
            f"{', '.join([*FREE_SEARCH, 'off'])}"
        )
    if s.search == "off" and (s.search_options.terms or s.search_options.has_dates):
        raise PrivacyError("Search terms and dates need web or academic search, not --search off.")
    if s.search == "off" and not s.docs:
        raise PrivacyError("Search is off, so give documents to research with --docs.")
    if s.docs and not s.docs.is_dir():
        raise PrivacyError(f"Documents folder not found: {s.docs}")
    if s.search == "searx" and not s.searx_url:
        from . import searxng
        if not searxng.installed():
            raise PrivacyError("SearXNG isn't installed (run tools/install_searxng.sh), "
                               "or pass --searx-url for another instance.")
        s.searx_managed = True

    for label, value in (("model", s.model), ("embedding", s.embedding)):
        if ":" not in value:
            raise PrivacyError(f"{label} must be provider:model, e.g. ollama:qwen3:8b")
        if not provider_is_local(value, s.openai_base_url):
            if s.level != "convenience" or not s.allow_cloud:
                raise PrivacyError(
                    f"{label} {value!r} is a cloud service: your questions and findings "
                    "would be sent to it. Use --level convenience --allow-cloud to allow."
                )
            s.warnings.append(f"Cloud {label} in use: data is sent to {value.split(':', 1)[0]}.")

    for name, url in (("Ollama", s.ollama_url), ("OpenAI-compatible server", s.openai_base_url)):
        if url and not _is_local_url(url) and s.level != "convenience":
            raise PrivacyError(f"{name} address {url} isn't on this machine.")

    needs_network = s.search != "off"
    if s.level == "maximum" and needs_network:
        s.proxy = s.proxy or DEFAULT_TOR_PROXY
    if s.proxy:
        check_proxy_reachable(s.proxy)
    elif needs_network and s.level == "balanced":
        s.warnings.append(
            "No proxy set: web traffic leaves directly. Make sure your VPN is on, "
            "with its kill switch enabled."
        )
    elif needs_network:
        s.warnings.append("No proxy: websites you research can see your IP address.")

    if s.search == "searx" and not s.searx_managed and _is_local_url(s.searx_url) and s.proxy:
        s.warnings.append(
            "Local SearXNG: configure SearXNG's own outgoing proxy to use Tor too, "
            "or its searches leave directly."
        )
    return s


def apply_environment(s: RunSettings) -> None:
    """Set the engine's environment. Call before importing gpt_researcher."""
    for key in REMOVED_ENV:
        os.environ.pop(key, None)
    if s.level != "convenience":
        # Remove every cloud API key so nothing can use one by accident.
        for key in list(os.environ):
            if key.endswith("_API_KEY"):
                del os.environ[key]
    os.environ.update(FORCED_ENV)

    os.environ["TIKTOKEN_CACHE_DIR"] = str(TIKTOKEN_DIR)
    os.environ["FAST_LLM"] = os.environ["SMART_LLM"] = os.environ["STRATEGIC_LLM"] = s.model
    os.environ["EMBEDDING"] = s.embedding
    os.environ["OLLAMA_BASE_URL"] = s.ollama_url
    if s.model.startswith("ollama:"):
        os.environ["LLM_KWARGS"] = json.dumps({"num_ctx": s.num_ctx})
    if s.openai_base_url:
        os.environ["OPENAI_BASE_URL"] = s.openai_base_url
        os.environ.setdefault("OPENAI_API_KEY", "local")

    from .presets import ACADEMIC_MIX, DEPTHS

    depth = DEPTHS[s.depth]
    os.environ.update(depth.engine_env)
    s.search_options.to_env()
    if s.search != "off":
        retrievers = FREE_SEARCH[s.search]
        if depth.add_academic and s.search != "academic":
            retrievers += "," + ACADEMIC_MIX
        os.environ["RETRIEVER"] = retrievers
    if s.searx_url:
        os.environ["SEARX_URL"] = s.searx_url
    if s.docs:
        os.environ["DOC_PATH"] = str(s.docs)

    for key in ("HTTP_PROXY", "HTTPS_PROXY", "ALL_PROXY", "DDGS_PROXY",
                "http_proxy", "https_proxy", "all_proxy"):
        os.environ.pop(key, None)
    if s.proxy:
        for key in ("HTTP_PROXY", "HTTPS_PROXY", "ALL_PROXY",
                    "http_proxy", "https_proxy", "all_proxy"):
            os.environ[key] = s.proxy
        os.environ["DDGS_PROXY"] = s.proxy  # the DuckDuckGo library reads its own variable
    # With socks5h, Tor resolves names at the exit. Nothing may look them up
    # locally: that would go to the user's normal DNS (and is blocked in the
    # sandbox). See engine/gpt_researcher/utils/url_security.py.
    if (s.proxy or "").startswith("socks5h://"):
        os.environ["QS_REMOTE_DNS"] = "1"
    else:
        os.environ.pop("QS_REMOTE_DNS", None)
    # Local model servers must never go through the proxy.
    os.environ["NO_PROXY"] = os.environ["no_proxy"] = "localhost,127.0.0.1,::1"


def report_source(s: RunSettings) -> str:
    if s.search == "off":
        return "local"
    return "hybrid" if s.docs else "web"
