"""Drop search results that only share a common word or two with the query.

Small web indexes match loosely: "main health effects of microplastics in
drinking water" brought back a dictionary entry for "main", the stock quote
for ticker MAIN, a hangover story and Bing's generic "Health" pages, and none
of them mention microplastics.

A query's specific words (microplastics, glyphosate, XT2451) are what make
it about something. They're recognised offline with the bundled tokenizer:
everyday words are single tokens, specialised terms and model numbers are
split into pieces. When a query has such a word, a result must contain it,
along with most of the other topic words or the specific word in its title
(many results are only a title). Otherwise most of the topic words must
appear.
"""

from __future__ import annotations

import functools
import math
import os
import re

from .evidence.passages import tokens

# Words that say what kind of answer is wanted, not what it's about.
GENERIC = set("""main key major primary top best latest recent current new today research
researchers study studies according information info news overview summary explain
explained effect effects impact impacts role use uses used using way ways list
examples example facts happen happened""".split())
OPERATOR = re.compile(r"\b(site|filetype|inurl|intitle):\S+|(?<!\w)-\S+|\bOR\b|\bAND\b")


def _stem(w: str) -> str:
    for suf in ("ies", "es", "s"):
        if len(w) > 4 and w.endswith(suf) and not w.endswith("ss"):
            return w[: -len(suf)] + ("y" if suf == "ies" else "")
    return w


def _words(text: str) -> list[str]:
    return tokens(text.replace("-", " "))  # "drinking-water" matches "drinking water"


@functools.lru_cache(maxsize=1)
def _encoding():
    from .privacy import TIKTOKEN_DIR
    os.environ.setdefault("TIKTOKEN_CACHE_DIR", str(TIKTOKEN_DIR))  # never download
    try:
        import tiktoken
        return tiktoken.get_encoding("o200k_base")
    except Exception:  # noqa: BLE001 - without it every word counts as common
        return None


@functools.lru_cache(maxsize=4096)
def is_specific(word: str) -> bool:
    """True for words the tokenizer doesn't know whole, in any capitalisation."""
    enc = _encoding()
    if enc is None or len(word) < 4:
        return False
    return min(len(enc.encode(" " + w)) for w in (word, word.capitalize(), word.upper())) > 1


def _terms(query: str) -> dict[str, str]:
    """Topic terms of a query: stem -> the word as written."""
    q = OPERATOR.sub(" ", query)
    return {_stem(w): w for w in _words(q) if w not in GENERIC and not w.isdigit()}


def topic_terms(query: str) -> set[str]:
    return set(_terms(query))


def needed(n: int) -> int:
    return min(3, math.ceil(0.6 * n)) if n else 0


def filter_results(query: str, results: list[dict]) -> list[dict]:
    """Keep the results about the query's topic. Each result has title, body, url."""
    terms = _terms(query)
    if not terms:
        return list(results)
    specific = {t for t, w in terms.items() if is_specific(w)}
    need = needed(len(terms))
    kept = []
    for r in results:
        title = {_stem(w) for w in _words(r.get("title") or "")}
        rest = {_stem(w) for w in _words(
            f"{r.get('body') or ''} {re.sub(r'[^A-Za-z0-9]+', ' ', r.get('url') or '')}")}
        words = title | rest
        enough = len(terms.keys() & words) >= need
        if specific:
            ok = bool(specific & words) and (enough or bool(specific & title))
        else:
            ok = enough
        if ok:
            kept.append(r)
    return kept
