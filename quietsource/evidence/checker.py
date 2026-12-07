"""Check each claim against the saved sources.

For every claim: find the most relevant passages (from the source it cites
first, then from other sources), ask the local model for a verdict plus the
exact supporting words, then verify by machine that those words really
appear in that passage. A quote that can't be found counts as no evidence.
"""

from __future__ import annotations

import difflib
import json
import re
import time
from urllib.parse import urlsplit, urlunsplit

import requests

from .claims import Claim
from .passages import Index, Passage, numbers, split_sources
from .quality import STRONG_TYPES, flags, label, site_key, weight

STATUSES = ("supported", "partial", "contradicted", "unsupported", "not_checked")
SCHEMA = {
    "type": "object",
    "properties": {
        "verdict": {"type": "string",
                    "enum": ["supported", "partial", "not_supported", "contradicted"]},
        "passage": {"type": "integer"},
        "quote": {"type": "string"},
        "explanation": {"type": "string"},
    },
    "required": ["verdict", "passage", "quote", "explanation"],
}
SYSTEM = (
    "You are a meticulous fact-checker. You decide whether numbered source passages support "
    "a claim. Rules: 'supported' only if a passage states the same fact (numbers, dates and "
    "names must match). 'partial' if a passage supports part of it or is vaguer. "
    "'contradicted' only if a passage discusses the SAME specific thing and states "
    "something incompatible with the claim (e.g. a different figure for the same measure). "
    "A passage that is merely about a related topic, or doesn't mention the claim's "
    "subject, is NOT a contradiction: that is 'not_supported'. Otherwise "
    "'not_supported'. Copy the quote word-for-word from the passage you name; never "
    "paraphrase. The quote must state the fact itself: a reference-list entry, a title, or a "
    "passing mention of a name or study is NOT support. For 'not_supported' use passage 0 and "
    "an empty quote. Reply with JSON only."
)


CONTRA_SCHEMA = {
    "type": "object",
    "properties": {"contradicted": {"type": "boolean"}, "passage": {"type": "integer"},
                   "quote": {"type": "string"}},
    "required": ["contradicted", "passage", "quote"],
}
CONTRA_SYSTEM = (
    "You look for conflicts. Does any numbered passage state something that cannot be true "
    "at the same time as the claim (for example a different figure, date, outcome or "
    "comparison for the same thing)? If yes, name the passage and copy the conflicting words "
    "exactly. If the passages are only about related topics, answer contradicted=false with "
    "passage 0 and an empty quote. Reply with JSON only."
)

CONFIRM_SCHEMA = {
    "type": "object",
    "properties": {"incompatible": {"type": "boolean"}},
    "required": ["incompatible"],
}
CONFIRM_SYSTEM = (
    "Compare a claim and a quote. incompatible: true only if the claim and the quote cannot "
    "both be true at the same time (for example they give different figures for the same "
    "thing). If the quote is about something different, or merely doesn't confirm the claim, "
    "they CAN both be true, so answer false. Reply with JSON only."
)


def _norm_url(url: str) -> str:
    p = urlsplit(url.rstrip(".,;:"))
    return urlunsplit(("", (p.hostname or "").lower().removeprefix("www."),
                       p.path.rstrip("/"), p.query, ""))


def _norm_text(t: str) -> str:
    t = t.lower().replace("’", "'").replace("‘", "'").replace("“", '"')
    t = t.replace("”", '"').replace("–", "-").replace("—", "-")
    return re.sub(r"\s+", " ", re.sub(r"[^\w\s%.,'\"-]", " ", t)).strip()


REFERENCE_LIKE = re.compile(
    r"(\bet al\.?|\(\s*(19|20)\d\d\s*\)\.|\bdoi\b|https?://|\bvol\.|\bpp\.|"
    r"^[A-Z][a-z]+,? [A-Z]{1,2}\.?,)", re.IGNORECASE)


def looks_like_reference(quote: str) -> bool:
    """A bibliography entry or bare title proves nothing about what a study found."""
    q = quote.strip()
    return bool(REFERENCE_LIKE.search(q)) and len(re.findall(r"\b[A-Z][a-z]*\b,? [A-Z]\.?", q)) >= 1 \
        or bool(re.search(r"\(\s*(19|20)\d\d\s*\)\.", q))


def quote_in(quote: str, passage: str) -> bool:
    """Is the quote really in the passage? Exact after normalising, or a near-exact
    run covering 85% of it (tolerates ellipses and stray punctuation)."""
    q, p = _norm_text(quote), _norm_text(passage)
    if len(q.split()) < 3:
        return False
    # Figures must match exactly: a quote with a changed number is not a quote.
    if not numbers(quote) <= numbers(passage):
        return False
    if q in p:
        return True
    m = difflib.SequenceMatcher(None, q, p, autojunk=False).find_longest_match(0, len(q), 0, len(p))
    return m.size >= 0.85 * len(q)


class Judge:
    def __init__(self, model: str, ollama_url: str, num_ctx: int):
        self.model = model.split(":", 1)[1]
        self.url = ollama_url.rstrip("/") + "/api/chat"
        self.num_ctx = num_ctx
        self.http = requests.Session()
        self.http.trust_env = False  # local model: never through a proxy

    def _chat(self, system: str, user: str, schema: dict) -> dict:
        """Ask for JSON. Retries vary: the same request at temperature 0 fails the
        same way every time, so try a little randomness, then free-form JSON."""
        import json_repair

        last = None
        plans = [(0.0, schema), (0.3, schema), (0.2, None)]
        for attempt, (temp, fmt) in enumerate(plans):
            body = {
                "model": self.model, "stream": False, "think": False,
                "options": {"temperature": temp, "num_ctx": self.num_ctx, "num_predict": 600,
                            "seed": 1000 + attempt},
                "messages": [{"role": "system", "content": system},
                             {"role": "user", "content": user if fmt else
                              user + "\n\nReply with a single JSON object with keys: "
                              + ", ".join(schema["required"]) + "."}],
            }
            body["format"] = fmt if fmt else "json"
            try:
                r = self.http.post(self.url, timeout=180, json=body)
                r.raise_for_status()
                text = r.json()["message"]["content"]
                out = json.loads(text) if fmt else json_repair.loads(text)
                if isinstance(out, dict) and all(k in out for k in schema["required"]):
                    return out
                last = ValueError("incomplete JSON from model")
            except (requests.RequestException, ValueError, KeyError) as exc:
                last = exc
            time.sleep(0.5)
        raise last

    def ask(self, claim: str, passages: list[Passage]) -> dict:
        listing = "\n\n".join(f"[{i + 1}] ({p.title or p.url})\n{p.text}"
                              for i, p in enumerate(passages))
        user = (f"Claim: {claim}\n\nPassages:\n{listing}\n\n"
                "Verdict as JSON. Keep the explanation under 30 words.")
        return self._chat(SYSTEM, user, SCHEMA)

    def find_contradiction(self, claim: str, passages: list[Passage]) -> dict:
        listing = "\n\n".join(f"[{i + 1}] ({p.title or p.url})\n{p.text}"
                              for i, p in enumerate(passages))
        return self._chat(CONTRA_SYSTEM, f"Claim: {claim}\n\nPassages:\n{listing}",
                          CONTRA_SCHEMA)

    def confirm_contradiction(self, claim: str, quote: str) -> bool:
        """Second, narrower question: is it really a conflict about the same thing?"""
        v = self._chat(CONFIRM_SYSTEM, f"Claim: {claim}\n\nQuote: {quote}", CONFIRM_SCHEMA)
        return bool(v.get("incompatible"))


def source_info(sources: list[dict]) -> list[dict]:
    out = []
    for s in sources:
        t = label(s.get("url", ""), s.get("retrieved_via"))
        f = flags(s.get("url", ""), s.get("raw_content", ""))
        out.append({"type": t, "flags": f, "weight": weight(t, f),
                    "site": site_key(s.get("url", "")) if s.get("url", "").startswith("http")
                    else s.get("url", "")})
    return out


def check_claims(claims: list[Claim], sources: list[dict], judge: Judge,
                 progress=print) -> list[dict]:
    passages = split_sources(sources)
    index = Index(passages)
    by_url: dict[str, set[int]] = {}
    for i, s in enumerate(sources):
        for u in (s.get("url"), s.get("retrieved_from")):
            if u:
                by_url.setdefault(_norm_url(u), set()).add(i)

    info = source_info(sources)
    weights = [i["weight"] for i in info]
    results, started = [], time.time()
    for n, c in enumerate(claims):
        cited_sources = set().union(*(by_url.get(_norm_url(u), set()) for u in c.cited)) \
            if c.cited else set()
        chosen = index.search(c.text, k=2, sources=cited_sources) if cited_sources else []
        chosen += index.search(c.text, k=5 - len(chosen), exclude_sources=cited_sources,
                               weights=weights)
        res = {"cid": c.cid, "text": c.text, "section": c.section, "cited": c.cited,
               "cited_source_read": bool(cited_sources) if c.cited else None,
               "status": "unsupported", "quote": "", "source_url": "", "source_title": "",
               "source_type": "", "source_flags": [], "from_cited_source": False,
               "explanation": "",
               "quote_verified": False}
        if not chosen:
            res["explanation"] = "No passage in the sources mentions this."
        else:
            try:
                v = judge.ask(c.text, chosen)
            except (requests.RequestException, ValueError, KeyError) as exc:
                res.update(status="not_checked", explanation=f"Checker error: {exc}"[:200])
                v = None
            if v is not None:
                verdict = v.get("verdict", "not_supported")
                idx = int(v.get("passage") or 0) - 1
                p = chosen[idx] if 0 <= idx < len(chosen) else None
                res["explanation"] = (v.get("explanation") or "")[:400]
                if verdict == "not_supported" or p is None:
                    # Not supported: is it actually contradicted? Ask directly.
                    try:
                        cv = judge.find_contradiction(c.text, chosen)
                        ci = int(cv.get("passage") or 0) - 1
                        if cv.get("contradicted") and 0 <= ci < len(chosen) \
                                and quote_in(cv.get("quote", ""), chosen[ci].text):
                            verdict, p = "contradicted", chosen[ci]
                            v = {**v, "quote": cv["quote"],
                                 "explanation": "A source states something incompatible."}
                            res["explanation"] = v["explanation"]
                    except (requests.RequestException, ValueError, KeyError):
                        pass
                if verdict == "not_supported" or p is None:
                    res["status"] = "unsupported"
                elif not quote_in(v.get("quote", ""), p.text):
                    res["status"] = "unsupported"
                    res["explanation"] = ("The checker's quote couldn't be found in the source, "
                                          "so this counts as unsupported. " + res["explanation"])
                elif looks_like_reference(v.get("quote", "")) or len(v["quote"].split()) < 6:
                    res["status"] = "unsupported"
                    res["explanation"] = ("The only match was a reference-list entry, title or "
                                          "passing mention, which isn't evidence for the claim.")
                else:
                    if verdict == "contradicted":
                        try:
                            if not judge.confirm_contradiction(c.text, v["quote"]):
                                verdict = "not_supported"
                        except (requests.RequestException, ValueError, KeyError):
                            verdict = "not_supported"  # unconfirmed: don't claim a conflict
                    if verdict == "not_supported":
                        res["status"] = "unsupported"
                        res["explanation"] = ("A related passage was found, but it doesn't "
                                              "address this claim directly.")
                        results.append(res)
                        continue
                    res.update(
                        status={"supported": "supported", "partial": "partial",
                                "contradicted": "contradicted"}[verdict],
                        quote=v["quote"].strip(), quote_verified=True,
                        source_url=p.url, source_title=p.title,
                        source_type=info[p.source]["type"],
                        source_flags=info[p.source]["flags"],
                        from_cited_source=p.source in cited_sources,
                    )
        results.append(res)
        if (n + 1) % 5 == 0 or n + 1 == len(claims):
            el = time.time() - started
            progress(f"Checked {n + 1}/{len(claims)} claims ({int(el)}s)")
    return results


def summary(results: list[dict]) -> dict:
    out = {s: 0 for s in STATUSES}
    for r in results:
        out[r["status"]] = out.get(r["status"], 0) + 1
    out["total"] = len(results)
    out["wrong_citation"] = sum(1 for r in results if r["status"] in ("supported", "partial")
                                and r["cited"] and not r["from_cited_source"])
    return out


# ------------------------------------------------------------ corroboration
CORRO_SCHEMA = {
    "type": "object",
    "properties": {"supporting": {"type": "array", "items": {
        "type": "object",
        "properties": {"passage": {"type": "integer"}, "quote": {"type": "string"}},
        "required": ["passage", "quote"]}}},
    "required": ["supporting"],
}
CORRO_SYSTEM = (
    "You check whether other sources independently state the same fact as a claim. For "
    "each numbered passage that states the claim's fact itself (same numbers, dates and "
    "names), give its number and copy the words that state it exactly. Leave out passages "
    "that are only about the same topic, or only mention a name, title or study. Reply "
    "with JSON only; an empty list if none do."
)
MAX_OTHER = 4  # other sources asked about per claim


def _same_words(a: str, b: str) -> bool:
    a, b = _norm_text(a), _norm_text(b)
    if not a or not b:
        return False
    short, long_ = sorted((a, b), key=len)
    if short in long_:
        return True
    return difflib.SequenceMatcher(None, a, b, autojunk=False).ratio() >= 0.8


def confidence(c: dict) -> str | None:
    """How much weight the claim can bear, from how many independent sources
    state it and what kind they are."""
    st = c.get("status")
    if st == "contradicted":
        return "disputed"
    if st not in ("supported", "partial"):
        return None
    indep = [x for x in c.get("corroboration") or [] if x.get("independent")]
    sources = [{"type": c.get("source_type"), "flags": c.get("source_flags") or []}] + indep
    n = len(sources)
    strong = any(x["type"] in STRONG_TYPES and not x.get("flags") for x in sources)
    if (n >= 2 and strong) or n >= 3:
        level = "high"
    elif n >= 2 or strong:
        level = "medium"
    else:
        level = "low"
    if st == "partial":
        level = {"high": "medium", "medium": "low", "low": "low"}[level]
    return level


def corroborate(results: list[dict], sources: list[dict], judge: Judge,
                progress=print) -> dict:
    """For each supported claim, look for the same fact in OTHER sources.

    A second source only counts as independent if it is a different
    organisation (site) from every source already counted, and its wording
    isn't a copy of theirs: mirrors of the same Wikipedia article, or a press
    release reprinted by ten news sites, are one source, not ten.
    """
    passages = split_sources(sources)
    index = Index(passages)
    info = source_info(sources)
    url_to_src = {}
    for i, s in enumerate(sources):
        url_to_src.setdefault(_norm_url(s.get("url", "")), i)
    todo = [c for c in results if c["status"] in ("supported", "partial")]
    started = time.time()
    for n, c in enumerate(todo):
        first = url_to_src.get(_norm_url(c.get("source_url", "")))
        first_site = info[first]["site"] if first is not None else c.get("source_url", "")
        exclude = {i for i, x in enumerate(info) if x["site"] == first_site}
        picked, seen = [], set()
        for sc, pi in index.scored(c["text"], exclude_sources=exclude):
            p = passages[pi]
            if p.source in seen:
                continue
            seen.add(p.source)
            picked.append(p)
            if len(picked) >= MAX_OTHER:
                break
        found = []
        if picked:
            listing = "\n\n".join(f"[{i + 1}] ({p.title or p.url})\n{p.text}"
                                   for i, p in enumerate(picked))
            try:
                v = judge._chat(CORRO_SYSTEM, f"Claim: {c['text']}\n\nPassages:\n{listing}",
                                CORRO_SCHEMA)
            except (requests.RequestException, ValueError, KeyError):
                v = {"supporting": []}
            counted_sites = {first_site}
            counted_quotes = [c.get("quote", "")]
            for item in v.get("supporting") or []:
                try:
                    idx = int(item.get("passage") or 0) - 1
                except (TypeError, ValueError):
                    continue
                q = (item.get("quote") or "").strip()
                if not (0 <= idx < len(picked)) or len(q.split()) < 6 \
                        or looks_like_reference(q) or not quote_in(q, picked[idx].text):
                    continue
                p = picked[idx]
                # The listing step is generous with "same topic" passages; the
                # strict single-passage check decides whether it states the fact.
                try:
                    verdict = judge.ask(c["text"], [p]).get("verdict")
                except (requests.RequestException, ValueError, KeyError):
                    verdict = None
                if verdict not in ("supported", "partial"):
                    continue
                si = info[p.source]
                copy = any(_same_words(q, prev) for prev in counted_quotes)
                partly = verdict == "partial"
                independent = si["site"] not in counted_sites and not copy and not partly
                found.append({"url": p.url, "title": p.title, "quote": q, "type": si["type"],
                              "flags": si["flags"], "independent": independent,
                              "note": "" if independent else
                              ("same wording as another source (likely copied)" if copy
                               else "same organisation as another source"
                               if si["site"] in counted_sites
                               else "only partly states it")})
                if independent:
                    counted_sites.add(si["site"])
                    counted_quotes.append(q)
        c["corroboration"] = found
        c["independent_sources"] = 1 + sum(1 for x in found if x["independent"])
        c["confidence"] = confidence(c)
        if (n + 1) % 5 == 0 or n + 1 == len(todo):
            progress(f"Corroborated {n + 1}/{len(todo)} claims ({int(time.time() - started)}s)")
    for c in results:
        if c["status"] == "contradicted":
            c["confidence"] = "disputed"
    return corroboration_summary(results)


def corroboration_summary(results: list[dict]) -> dict:
    checked = [c for c in results if c.get("confidence") in ("high", "medium", "low")]
    return {
        "corroborated": sum(1 for c in checked if c.get("independent_sources", 1) >= 2),
        "single_source": sum(1 for c in checked if c.get("independent_sources", 1) < 2),
        "high": sum(1 for c in checked if c["confidence"] == "high"),
        "medium": sum(1 for c in checked if c["confidence"] == "medium"),
        "low": sum(1 for c in checked if c["confidence"] == "low"),
    }
