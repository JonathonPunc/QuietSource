"""Leads: specific claims from public forums, checked against the real sources.

Where: Hacker News and Lemmy (public APIs), plus Reddit, Stack Exchange and
other forums found by site-restricted web search (Reddit is read through the
Wayback Machine, since it blocks Tor).

Rules: public posts only, no logins, and no usernames or post histories are
stored: just the claim, the exact quote, a link to the post and its date.
Leads are ranked by how specific and relevant they are, never by popularity,
and nothing is thrown away ("show all leads" lists every one).
"""

from __future__ import annotations

import html
import re
import secrets
import os
from urllib.parse import quote, urlsplit

import requests
from bs4 import BeautifulSoup

from .checker import Judge, quote_in
from .claims import plain
from .passages import Index, split_sources, tokens

MAX_POSTS = 30
MIN_RELATED_SCORE = 4.0  # BM25: below this, no source passage is about the lead
MAX_CLAIMS_PER_POST = 3
LEAD_SCHEMA = {
    "type": "object",
    "properties": {"claims": {"type": "array", "maxItems": MAX_CLAIMS_PER_POST, "items": {
        "type": "object",
        "properties": {"claim": {"type": "string"}, "quote": {"type": "string"}},
        "required": ["claim", "quote"]}}},
    "required": ["claims"],
}
LEAD_SYSTEM = (
    "You read a public forum post and pull out specific, checkable factual claims that are "
    "relevant to a research question: names, dates, figures, places, events, documents. "
    "Skip opinions, jokes, questions and vague statements. For each claim, give a one-sentence "
    "neutral restatement and copy the exact words from the post as the quote. Never include "
    "the poster's username or personal details. If there's nothing specific, return an "
    "empty list. Reply with JSON only."
)
MONTHS = r"(jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec)[a-z]*"


def _session() -> requests.Session:
    s = requests.Session()
    s.headers["User-Agent"] = os.environ.get("USER_AGENT", "Mozilla/5.0")
    proxy = os.environ.get("ALL_PROXY") or ""
    if proxy.startswith("socks5h://"):
        host = proxy.removeprefix("socks5h://").split("@")[-1]
        p = f"socks5h://ar-{secrets.token_hex(6)}:x@{host}"
        s.proxies = {"http": p, "https": p}
    return s


def _text(markup: str) -> str:
    return re.sub(r"\s+", " ", BeautifulSoup(html.unescape(markup or ""), "lxml")
                  .get_text(" ", strip=True)).strip()


GENERIC = set("""main key current recent latest according research researchers study studies
known effects effect impact impacts information data evidence report reports says said
what which whether happening happened people things thing issue issues question questions
new old good bad important major overall general general really actually""".split())


def search_query(question: str, terms: list[str]) -> list[str]:
    """Short, specific phrases: forum search engines match every word, so long
    questions find nothing. Proper nouns and longer words first."""
    raw = re.findall(r"[A-Za-z0-9][A-Za-z0-9'\-]*", question)
    words = []
    for w in raw:
        lw = w.lower()
        if lw in GENERIC or len(lw) < 3 or lw not in tokens(lw):
            continue
        if lw not in [x.lower() for x in words]:
            words.append(w)
    ranked = sorted(words, key=lambda w: (not w[0].isupper(), -len(w)))
    qs = []
    if len(ranked) >= 3:
        qs.append(" ".join(w for w in words if w in ranked[:3]))
    if len(ranked) >= 2:
        qs.append(" ".join(w for w in words if w in ranked[:2]))
    if not qs and ranked:
        qs.append(ranked[0])
    qs += [t for t in terms if t][:3]
    return list(dict.fromkeys(qs))


# ------------------------------------------------------------ sources

def hacker_news(q: str) -> list[dict]:
    out = []
    for tag in ("comment", "story"):
        r = _session().get("https://hn.algolia.com/api/v1/search",
                           params={"query": q, "tags": tag, "hitsPerPage": 15}, timeout=25)
        if r.status_code != 200:
            continue
        for h in r.json().get("hits", []):
            text = _text(h.get("comment_text") or h.get("story_text") or "")
            title = h.get("story_title") or h.get("title") or ""
            if len(text) < 80:
                continue
            out.append({"url": f"https://news.ycombinator.com/item?id={h['objectID']}",
                        "site": "Hacker News", "title": title, "text": text[:6000],
                        "posted": (h.get("created_at") or "")[:10]})
    return out


def lemmy(q: str) -> list[dict]:
    out = []
    for kind in ("Comments", "Posts"):
        r = _session().get("https://lemmy.world/api/v3/search",
                           params={"q": q, "type_": kind, "sort": "TopAll", "limit": 15},
                           timeout=25)
        if r.status_code != 200:
            continue
        data = r.json()
        for c in data.get("comments", []):
            text = _text(c.get("comment", {}).get("content", ""))
            if len(text) >= 80:
                out.append({"url": c["comment"].get("ap_id", ""), "site": "Lemmy",
                            "title": c.get("post", {}).get("name", ""), "text": text[:6000],
                            "posted": (c["comment"].get("published") or "")[:10]})
        for p in data.get("posts", []):
            post = p.get("post", {})
            text = _text(post.get("body", ""))
            if len(text) >= 80:
                out.append({"url": post.get("ap_id", ""), "site": "Lemmy",
                            "title": post.get("name", ""), "text": text[:6000],
                            "posted": (post.get("published") or "")[:10]})
    return out


def forum_pages(q: str) -> list[dict]:
    """Reddit / Stack Exchange / other forums via site-restricted web search."""
    from ddgs import DDGS

    from ..fallbacks import _html_text, _wayback

    found = []
    for scope in ("site:reddit.com", "site:stackexchange.com", "forum"):
        try:
            p = _session().proxies.get("https")
            found += DDGS(proxy=p).text(f"{q} {scope}", max_results=6) or []
        except Exception:  # noqa: BLE001 - one failed search shouldn't stop the others
            continue
    urls = list(dict.fromkeys((h.get("href") or h.get("url") or "", h.get("title", ""))
                              for h in found if h.get("href") or h.get("url")))

    def fetch(item):
        url, title = item
        host = (urlsplit(url).hostname or "").removeprefix("www.")
        text = ""
        try:
            if host.endswith("reddit.com"):  # Reddit blocks Tor: use the archive
                got = _wayback(url, _session())
                if got:
                    text, title = got[0], got[1] or title
            else:
                r = _session().get(url, timeout=25)
                if r.status_code == 200 and "html" in r.headers.get("content-type", ""):
                    text, t = _html_text(r.text)
                    title = t or title
        except (requests.RequestException, ValueError, KeyError):
            return None
        if len(text) < 200:
            return None
        return {"url": url, "site": host, "title": title, "text": text[:8000], "posted": ""}

    from concurrent.futures import ThreadPoolExecutor
    with ThreadPoolExecutor(max_workers=4) as pool:
        return [r for r in pool.map(fetch, urls) if r]


def gather_posts(question: str, terms: list[str], progress=print) -> tuple[list[dict], list[str]]:
    posts, problems = [], []
    for q in search_query(question, terms):
        for name, fn in (("Hacker News", hacker_news), ("Lemmy", lemmy),
                         ("forum search", forum_pages)):
            try:
                got = fn(q)
                posts += got
                progress(f"Leads: {len(got)} posts from {name} for “{q}”")
            except (requests.RequestException, ValueError, KeyError) as exc:
                problems.append(f"{name}: {type(exc).__name__}")
    uniq, seen = [], set()
    for p in posts:
        if p["url"] and p["url"] not in seen:
            seen.add(p["url"])
            uniq.append(p)
    return uniq[:MAX_POSTS], problems


# ------------------------------------------------------- extract + rank

def specificity(text: str) -> float:
    s = len(re.findall(r"\d[\d,.]*%?", text)) * 1.0
    s += len(re.findall(rf"\b{MONTHS}\b|\b(19|20)\d\d\b", text, re.IGNORECASE)) * 1.0
    s += len(re.findall(r"(?<![.!?]\s)(?<!^)\b[A-Z][a-z]+(?:\s[A-Z][a-z]+)*", text)) * 0.6
    s += len(re.findall(r"[$€£]\s?\d", text)) * 1.0
    return round(s, 2)


def relevance(text: str, question: str, terms: list[str]) -> float:
    q = set(tokens(question + " " + " ".join(terms)))
    t = set(tokens(text))
    return round(len(q & t) / max(1, min(len(q), 8)), 2)


def find_leads(question: str, terms: list[str], sources: list[dict], judge: Judge,
               progress=print) -> dict:
    posts, problems = gather_posts(question, terms, progress)
    for post in posts:  # Markdown links and formatting out, so quotes read cleanly
        post["text"] = plain(post["text"])
    progress(f"Leads: reading {len(posts)} posts for specific claims")
    index = Index(split_sources(sources))
    leads = []
    for post in posts:
        try:
            got = judge._chat(LEAD_SYSTEM, f"Research question: {question}\n\n"
                              f"Post ({post['site']}): {post['text'][:5000]}", LEAD_SCHEMA)
        except (requests.RequestException, ValueError, KeyError):
            continue
        for c in (got.get("claims") or [])[:MAX_CLAIMS_PER_POST]:
            claim, q = (c.get("claim") or "").strip(), (c.get("quote") or "").strip()
            if len(claim.split()) < 4 or not quote_in(q, post["text"]):
                continue  # only keep claims whose words really are in the post
            leads.append({"claim": claim, "quote": q, "url": post["url"], "site": post["site"],
                          "thread": post["title"], "posted": post["posted"],
                          "specificity": specificity(q + " " + claim),
                          "relevance": relevance(claim, question, terms)})
    progress(f"Leads: checking {len(leads)} claims against the research sources")
    for lead in leads:
        lead.update(status="unverified", evidence_quote="", evidence_url="")
        # Nothing in the sources is even about this: unverified, no need to ask the model.
        if index.best_score(lead["claim"]) < MIN_RELATED_SCORE:
            continue
        chosen = index.search(lead["claim"], k=4)
        if not chosen:
            continue
        try:
            v = judge.ask(lead["claim"], chosen)
            i = int(v.get("passage") or 0) - 1
            ok = 0 <= i < len(chosen) and quote_in(v.get("quote", ""), chosen[i].text)
            if ok and v.get("verdict") in ("supported", "partial"):
                lead.update(status="corroborated", evidence_quote=v["quote"],
                            evidence_url=chosen[i].url)
            elif ok and v.get("verdict") == "contradicted" \
                    and judge.confirm_contradiction(lead["claim"], v["quote"]):
                lead.update(status="contradicted", evidence_quote=v["quote"],
                            evidence_url=chosen[i].url)
        except (requests.RequestException, ValueError, KeyError):
            pass
    for lead in leads:
        # Relevance first; specificity breaks ties. Popularity plays no part.
        lead["score"] = round(lead["relevance"] * 10 + min(lead["specificity"], 5), 2)
    leads.sort(key=lambda x: x["score"], reverse=True)
    return {"leads": leads, "posts_read": len(posts), "problems": problems}
