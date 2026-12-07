"""Split saved sources into passages and find the ones relevant to a claim.

Plain BM25 keyword ranking with a bonus for matching numbers: no model and
no network, so it's fast, deterministic and works inside the sandbox.
"""

from __future__ import annotations

import hashlib
import math
import re
from collections import Counter
from dataclasses import dataclass

WORD = re.compile(r"[a-z0-9][a-z0-9'\-]*")
NUMBER = re.compile(r"\d[\d,.]*")
STOP = set("""a an the and or but of in on at to for from by with as is are was were be been
being this that these those it its into than then there their they them which who whom whose
what when where why how not no can could may might will would shall should do does did has have
had also such more most other some any each all both about over under between after before
during while if so very per""".split())

PASSAGE_WORDS = 110  # ~3-5 sentences
OVERLAP_WORDS = 30


def tokens(text: str) -> list[str]:
    return [w for w in WORD.findall(text.lower()) if w not in STOP and len(w) > 1]


def numbers(text: str) -> set[str]:
    return {n.rstrip(".,").replace(",", "") for n in NUMBER.findall(text)} - {""}


@dataclass
class Passage:
    pid: int
    source: int  # index into the run's sources
    url: str
    title: str
    text: str


def content_hash(text: str) -> str:
    return hashlib.sha256((text or "").encode()).hexdigest()


def split_sources(sources: list[dict]) -> list[Passage]:
    out: list[Passage] = []
    for si, s in enumerate(sources):
        words = (s.get("raw_content") or "").split()
        step = PASSAGE_WORDS - OVERLAP_WORDS
        for start in range(0, max(len(words), 1), step):
            chunk = " ".join(words[start:start + PASSAGE_WORDS])
            if len(chunk) < 40:
                continue
            out.append(Passage(len(out), si, s.get("url", ""), s.get("title", ""), chunk))
            if start + PASSAGE_WORDS >= len(words):
                break
    return out


class Index:
    def __init__(self, passages: list[Passage]):
        self.passages = passages
        self.docs = [Counter(tokens(p.text)) for p in passages]
        self.lens = [sum(d.values()) for d in self.docs]
        self.avg = (sum(self.lens) / len(self.lens)) if self.lens else 1
        df = Counter(t for d in self.docs for t in d)
        n = len(passages)
        self.idf = {t: math.log(1 + (n - f + 0.5) / (f + 0.5)) for t, f in df.items()}
        self.nums = [numbers(p.text) for p in passages]

    def score(self, i: int, q: list[str], qnums: set[str], k1=1.4, b=0.75) -> float:
        d, s = self.docs[i], 0.0
        for t in q:
            if t in d:
                tf = d[t]
                s += self.idf.get(t, 0) * tf * (k1 + 1) / (tf + k1 * (1 - b + b * self.lens[i] / self.avg))
        # Matching figures matter a lot when checking facts.
        s += 1.5 * len(qnums & self.nums[i])
        return s

    def best_score(self, text: str) -> float:
        q, qn = tokens(text), numbers(text)
        return max((self.score(i, q, qn) for i in range(len(self.passages))), default=0.0)

    def search(self, text: str, k: int = 4, sources: set[int] | None = None,
               exclude_sources: set[int] | None = None,
               weights: list[float] | None = None) -> list[Passage]:
        """Top passages by relevance; with per-source weights, the better
        sources win among passages that are about equally relevant."""
        scored = self.scored(text, sources, exclude_sources)
        if weights:
            scored = [(sc * (0.5 + 0.5 * weights[self.passages[i].source]), i) for sc, i in scored]
            scored.sort(reverse=True)
        return [self.passages[i] for _, i in scored[:k]]

    def scored(self, text: str, sources: set[int] | None = None,
               exclude_sources: set[int] | None = None) -> list[tuple[float, int]]:
        q, qn = tokens(text), numbers(text)
        scored = []
        for i, p in enumerate(self.passages):
            if sources is not None and p.source not in sources:
                continue
            if exclude_sources and p.source in exclude_sources:
                continue
            sc = self.score(i, q, qn)
            if sc > 0:
                scored.append((sc, i))
        scored.sort(reverse=True)
        return scored
