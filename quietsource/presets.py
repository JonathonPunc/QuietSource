"""How thorough a research run is (--depth)."""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class Depth:
    name: str
    description: str
    report_type: str
    engine_env: dict[str, str]
    add_academic: bool  # also search OpenAlex alongside web search


# Answer budgets sized for local models. Upstream's defaults (up to 12,000
# tokens) are for large cloud models; on a 16k local window they left only
# ~8k for the sources, and Ollama silently cut the rest off.
# CURATE_SOURCES stays off: its prompt lists every source at once and doesn't
# fit a local window either.
TOKEN_LIMITS = {"FAST_TOKEN_LIMIT": "2000", "STRATEGIC_TOKEN_LIMIT": "3000"}

DEPTHS = {
    "quick": Depth(
        "quick", "Fast overview: ~4 searches, 5 results each (about 3-5 min)",
        "research_report",
        {"MAX_ITERATIONS": "3", "MAX_SEARCH_RESULTS_PER_QUERY": "5",
         "CURATE_SOURCES": "False", "TOTAL_WORDS": "1200", **TOKEN_LIMITS,
         "SMART_TOKEN_LIMIT": "3000"},
        add_academic=False,
    ),
    "standard": Depth(
        "standard", "~6 searches, 8 results each, web + academic",
        "research_report",
        {"MAX_ITERATIONS": "5", "MAX_SEARCH_RESULTS_PER_QUERY": "8",
         "CURATE_SOURCES": "False", "TOTAL_WORDS": "1800", **TOKEN_LIMITS,
         "SMART_TOKEN_LIMIT": "4000"},
        add_academic=True,
    ),
    "deep": Depth(
        "deep", "Follows leads 2 levels deep across 4 angles, web + academic (slow)",
        "deep",
        {"MAX_SEARCH_RESULTS_PER_QUERY": "8", "CURATE_SOURCES": "False",
         "TOTAL_WORDS": "2500", **TOKEN_LIMITS, "SMART_TOKEN_LIMIT": "5000", "DEEP_RESEARCH_BREADTH": "4", "DEEP_RESEARCH_DEPTH": "2",
         # One local GPU: running many research branches at once just queues them.
         "DEEP_RESEARCH_CONCURRENCY": "2"},
        add_academic=True,
    ),
}

DEFAULT_DEPTH = "standard"
ACADEMIC_MIX = "openalex"
