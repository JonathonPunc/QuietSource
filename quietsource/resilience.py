"""Make searching over Tor survive flaky circuits and rate limits.

Every search request gets its own Tor circuit (a random SOCKS username, which
Tor isolates by default), so parallel searches leave through different exits
instead of hammering one rate limit. Failed or empty searches are retried
with a new circuit and a short back-off. Every failure is recorded so the run
can be honest about it, and a run that finds nothing at all is refused.
"""

from __future__ import annotations

import logging
import os
import secrets
import sys
import threading
import time
import types

import requests

log = logging.getLogger(__name__)

ATTEMPTS = 3
BACKOFF_SECONDS = (0, 3, 8)

_lock = threading.Lock()
_failures: list[dict] = []


def failures() -> list[dict]:
    with _lock:
        return list(_failures)


def reset() -> None:
    with _lock:
        _failures.clear()


def fresh_proxy() -> str | None:
    proxy = os.environ.get("ALL_PROXY") or ""
    if not proxy.startswith("socks5h://"):
        return proxy or None
    host = proxy.removeprefix("socks5h://").split("@")[-1]
    return f"socks5h://ar-{secrets.token_hex(6)}:x@{host}"


class _RequestsWithFreshCircuit(types.ModuleType):
    """Stands in for the `requests` module inside a retriever module."""

    def __init__(self):
        super().__init__("requests")

    def __getattr__(self, name):
        return getattr(requests, name)

    @staticmethod
    def _with_proxy(kwargs, url=""):
        from urllib.parse import urlsplit
        if (urlsplit(str(url)).hostname or "") in ("127.0.0.1", "localhost", "::1"):
            # Local services (our private SearXNG) are reached directly, never via Tor.
            kwargs["proxies"] = {"http": None, "https": None}
            return kwargs
        p = fresh_proxy()
        if p and "proxies" not in kwargs:
            kwargs["proxies"] = {"http": p, "https": p}
        return kwargs

    @staticmethod
    def _with_dates(url, kwargs):
        from . import search_options as so

        opts = so.SearchOptions.from_env()
        params = dict(kwargs.get("params") or {})
        if "api.openalex.org" in str(url) and (f := so.openalex_filter(opts)):
            params["filter"] = f
        elif str(url).rstrip("/").endswith("/search") and "q" in params:  # SearXNG
            if tr := so.searx_time_range(opts):
                params["time_range"] = tr
        kwargs["params"] = params
        return kwargs

    def get(self, url, *a, **kw):
        return requests.get(url, *a, **self._with_proxy(self._with_dates(url, kw), url))

    def post(self, url, *a, **kw):
        return requests.post(url, *a, **self._with_proxy(kw, url))


class _DDG:
    """DDGS with a fresh circuit and the date filter.

    DuckDuckGo's own engine blocks Tor, so we can't force it; the other
    engines ddgs uses understand day/week/month/year, and only some honour an
    exact range. Hence web date filtering is reported as approximate."""

    def __init__(self, proxy):
        from ddgs import DDGS
        self._ddgs = DDGS(proxy=proxy)

    def text(self, query, **kwargs):
        from .search_options import SearchOptions, ddg_timelimit
        if tl := ddg_timelimit(SearchOptions.from_env()):
            kwargs["timelimit"] = tl
        return self._ddgs.text(query, **kwargs)


def _wrap(cls: type) -> type:
    name = cls.__name__
    module = sys.modules.get(cls.__module__)
    if module is not None and getattr(module, "requests", None) is requests:
        module.requests = _RequestsWithFreshCircuit()

    def search(self, *args, **kwargs):
        last_error = "no results"
        for attempt in range(ATTEMPTS):
            if BACKOFF_SECONDS[attempt]:
                time.sleep(BACKOFF_SECONDS[attempt])
            if hasattr(self, "ddg"):  # DuckDuckGo library: own circuit, dates
                self.ddg = _DDG(fresh_proxy())
            if name == "OpenAlexSearch" and not getattr(self, "_ar_translated", False):
                from .search_options import openalex_query
                self.query, self._ar_translated = openalex_query(self.query), True
            try:
                results = cls.search(self, *args, **kwargs)
            except Exception as exc:  # noqa: BLE001 - any failure: retry
                last_error = f"{type(exc).__name__}: {exc}"[:200]
                results = None
            if results:
                from .evidence import trail
                trail.event("search", engine=name, query=getattr(self, "query", ""),
                            results=len(results), attempt=attempt + 1,
                            off_topic_dropped=getattr(self, "ar_filtered", 0))
                return results
        with _lock:
            _failures.append({"search": name, "query": getattr(self, "query", ""),
                              "error": last_error, "attempts": ATTEMPTS})
        from .evidence import trail
        trail.event("search_failed", engine=name, query=getattr(self, "query", ""),
                    error=last_error)
        log.warning("%s search failed after %d attempts: %s", name, ATTEMPTS, last_error)
        return []

    return type(name, (cls,), {"search": search, "__module__": cls.__module__})


_wrapped: dict[type, type] = {}


def install() -> None:
    """Wrap every search engine the engine creates, including the extra
    researchers deep mode spawns. Call after importing gpt_researcher."""
    from gpt_researcher import agent

    if getattr(agent.get_retrievers, "_ar_wrapped", False):
        return
    original = agent.get_retrievers

    def get_retrievers(*args, **kwargs):
        out = []
        for cls in original(*args, **kwargs):
            if cls not in _wrapped:
                _wrapped[cls] = _wrap(cls)
            out.append(_wrapped[cls])
        return out

    get_retrievers._ar_wrapped = True
    agent.get_retrievers = get_retrievers


class NothingFoundError(RuntimeError):
    pass
