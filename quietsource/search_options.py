"""User search terms, search syntax and date ranges.

Syntax people can type (passed to the search engine as written):

    "exact phrase"     words in this exact order
    -word              leave out results containing this word
    site:example.org   only this website
    filetype:pdf       only this file type
    A OR B             either term

OpenAlex uses different syntax, so terms are translated for it
(-word -> NOT word, A OR B stays, quotes stay).

Dates: exact for OpenAlex (publication date); approximate for web search
(the search engine's own idea of a page's date); SearXNG only knows
"past day/week/month/year".
"""

from __future__ import annotations

import calendar
import json
import os
import re
from dataclasses import asdict, dataclass, field
from datetime import date, timedelta

ENV = "QS_SEARCH_OPTIONS"
SYNTAX_HELP = __doc__.split("Dates:")[0].split("as written):")[1].rstrip()


@dataclass
class SearchOptions:
    terms: list[str] = field(default_factory=list)
    date_from: str | None = None  # YYYY-MM-DD
    date_to: str | None = None

    @property
    def has_dates(self) -> bool:
        return bool(self.date_from or self.date_to)

    def to_env(self) -> None:
        os.environ[ENV] = json.dumps(asdict(self))

    @classmethod
    def from_env(cls) -> "SearchOptions":
        raw = os.environ.get(ENV)
        return cls(**json.loads(raw)) if raw else cls()

    def describe(self) -> str:
        parts = []
        if self.terms:
            parts.append("your search terms: " + "; ".join(self.terms))
        if self.has_dates:
            parts.append(f"date range {self.date_from or 'any'} to {self.date_to or 'today'} "
                         "(exact for academic sources, approximate for web search)")
        return ", ".join(parts)


# --------------------------------------------------------------- dates

def parse_date(text: str, end: bool = False) -> str:
    """'2024', '2024-03' or '2024-03-15' -> 'YYYY-MM-DD' (start or end of the period)."""
    text = text.strip()
    try:
        if re.fullmatch(r"\d{4}", text):
            y = int(text)
            return f"{y}-12-31" if end else f"{y}-01-01"
        if re.fullmatch(r"\d{4}-\d{1,2}", text):
            y, m = map(int, text.split("-"))
            last = calendar.monthrange(y, m)[1]
            return date(y, m, last if end else 1).isoformat()
        return date.fromisoformat(text).isoformat()
    except ValueError:
        raise ValueError(f"Can't read the date {text!r}: use 2024, 2024-03 or 2024-03-15") from None


def parse_since(text: str, today: date | None = None) -> str:
    """'7d', '4w', '6m', '2y' -> start date."""
    m = re.fullmatch(r"(\d+)\s*([dwmy])", text.strip().lower())
    if not m:
        raise ValueError(f"Can't read {text!r}: use e.g. 7d, 4w, 6m or 2y")
    n, unit = int(m.group(1)), m.group(2)
    days = {"d": 1, "w": 7, "m": 30, "y": 365}[unit] * n
    return ((today or date.today()) - timedelta(days=days)).isoformat()


def build(terms: list[str] | None, date_from: str | None, date_to: str | None,
          since: str | None) -> SearchOptions:
    if since and date_from:
        raise ValueError("Use either --since or --from, not both.")
    start = parse_since(since) if since else (parse_date(date_from) if date_from else None)
    stop = parse_date(date_to, end=True) if date_to else None
    if start and stop and start > stop:
        raise ValueError(f"The start date ({start}) is after the end date ({stop}).")
    clean = [t.strip() for t in (terms or []) if t.strip()]
    for t in clean:
        if t.count('"') % 2:
            raise ValueError(f"Unbalanced quote in search term: {t}")
    return SearchOptions(terms=clean, date_from=start, date_to=stop)


# ---------------------------------------------------- per-engine adapters

def ddg_timelimit(o: SearchOptions, today: date | None = None) -> str | None:
    """Nearest d/w/m/y when the range ends today (widely supported), else an
    exact 'start..end' range (honoured by only some engines)."""
    if not o.has_dates:
        return None
    if letter := searx_time_range(o, today):
        return letter[0]  # day/week/month/year -> d/w/m/y
    start = o.date_from or "2000-01-01"
    stop = o.date_to or (today or date.today()).isoformat()
    return f"{start}..{stop}"


def openalex_query(q: str) -> str:
    """Translate web-style syntax to OpenAlex's boolean search."""
    q = re.sub(r"\b(site|filetype|intitle|inurl):\S+", "", q)  # not supported there
    q = re.sub(r'(^|\s)-("[^"]+"|\S+)', r"\1NOT \2", q)
    return re.sub(r"\s+", " ", q).strip()


def openalex_filter(o: SearchOptions) -> str | None:
    parts = []
    if o.date_from:
        parts.append(f"from_publication_date:{o.date_from}")
    if o.date_to:
        parts.append(f"to_publication_date:{o.date_to}")
    return ",".join(parts) or None


def searx_time_range(o: SearchOptions, today: date | None = None) -> str | None:
    if not o.date_from:
        return None
    today = today or date.today()
    if o.date_to and date.fromisoformat(o.date_to) < today - timedelta(days=1):
        return None  # SearXNG can't express a range that ends in the past
    span = (today - date.fromisoformat(o.date_from)).days
    for limit, name in ((1, "day"), (7, "week"), (31, "month"), (366, "year")):
        if span <= limit:
            return name
    return None


# ------------------------------------------------- adding the user's terms

def install() -> None:
    """Make the engine search the user's own terms too. Call after import."""
    from gpt_researcher.skills import deep_research, researcher

    conductor = researcher.ResearchConductor
    if not getattr(conductor.plan_research, "_ar_terms", False):
        original_plan = conductor.plan_research

        async def plan_research(self, query, *args, **kwargs):
            subs = list(await original_plan(self, query, *args, **kwargs))
            for t in SearchOptions.from_env().terms:
                if t not in subs:
                    subs.append(t)
            from .evidence import trail
            trail.event("plan", queries=subs)
            return subs

        plan_research._ar_terms = True
        conductor.plan_research = plan_research

    skill = deep_research.DeepResearchSkill
    if not getattr(skill.generate_search_queries, "_ar_terms", False):
        original_gen = skill.generate_search_queries

        async def generate_search_queries(self, query, num_queries=3):
            queries = list(await original_gen(self, query, num_queries))
            if not getattr(self, "_ar_terms_added", False):
                self._ar_terms_added = True  # first round only
                queries += [{"query": t, "researchGoal": "Search term given by the user"}
                            for t in SearchOptions.from_env().terms]
            from .evidence import trail
            trail.event("plan", queries=[q.get("query", "") for q in queries], deep=True)
            return queries

        generate_search_queries._ar_terms = True
        skill.generate_search_queries = generate_search_queries
