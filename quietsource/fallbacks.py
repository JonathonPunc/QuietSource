"""What to do when a site blocks Tor (PLAN.md section 4.5a).

Order: alternative copy (Europe PMC, open-access copy via OpenAlex, Wayback
Machine), then one retry on a fresh Tor circuit. Never CAPTCHA solving or bot
evasion. Every outcome, recovered or not, is recorded so the report can say
exactly where content came from and what couldn't be read.
"""

from __future__ import annotations

import logging
import os
import re
import secrets
import threading
from dataclasses import asdict, dataclass, field
from urllib.parse import quote, urlparse

import requests
from bs4 import BeautifulSoup

log = logging.getLogger(__name__)

BLOCK_REASONS = re.compile(r"^(HTTP_(401|403|429|451|46\d|503)|Anti-bot.*)$")
DOI_RE = re.compile(r"\b(10\.\d{4,9}/[^\s?#\"'<>]+)", re.IGNORECASE)
PMC_RE = re.compile(r"\b(PMC\d+)\b", re.IGNORECASE)
MIN_TEXT = 300


@dataclass
class Attempt:
    url: str
    reason: str
    recovered_via: str | None = None  # e.g. "Wayback Machine (2025-03-01)"
    source_url: str | None = None  # where the text actually came from
    tried: list[str] = field(default_factory=list)


_lock = threading.Lock()
_attempts: list[Attempt] = []


def attempts() -> list[dict]:
    with _lock:
        return [asdict(a) for a in _attempts]


def reset() -> None:
    with _lock:
        _attempts.clear()


def is_blocked(result: dict) -> bool:
    if result.get("raw_content") is not None:
        return False
    reason = result.get("failure_reason")
    if reason is None:
        return True  # connection error/timeout: often a Tor exit problem
    return bool(BLOCK_REASONS.match(reason)) or reason == PDF_OFF_REASON


def _session(fresh_circuit: bool = False) -> requests.Session:
    s = requests.Session()
    s.headers["User-Agent"] = os.environ.get("USER_AGENT", "Mozilla/5.0")
    proxy = os.environ.get("ALL_PROXY")
    if fresh_circuit and proxy and proxy.startswith("socks5h://"):
        # Tor gives each distinct SOCKS username its own circuit
        # (IsolateSOCKSAuth), so a random username means a new exit.
        host = proxy.removeprefix("socks5h://").split("@")[-1]
        proxy = f"socks5h://ar-{secrets.token_hex(6)}:x@{host}"
        s.proxies = {"http": proxy, "https": proxy}
    return s


def _html_text(html: str) -> tuple[str, str]:
    soup = BeautifulSoup(html, "lxml")
    for tag in soup(["script", "style", "noscript", "nav", "footer", "header"]):
        tag.decompose()
    title = soup.title.get_text(strip=True) if soup.title else ""
    text = re.sub(r"\n{3,}", "\n\n", soup.get_text("\n", strip=True))
    return text, title


MAX_PDF_BYTES = 25 * 1024 * 1024
READ_PDFS = False  # set per run; see the engine scraper's READ_PDFS
PDF_OFF_REASON = "PDF not read (PDF reading is off)"


def _pdf_text(data: bytes) -> tuple[str, str]:
    """Extract text from a PDF in memory (never written to disk)."""
    import pymupdf as fitz

    if len(data) > MAX_PDF_BYTES or not data.startswith(b"%PDF"):
        return "", ""
    with fitz.open(stream=data, filetype="pdf") as doc:
        title = (doc.metadata or {}).get("title") or ""
        pages = [page.get_text() for page in doc.pages(0, min(len(doc), 60))]
    return re.sub(r"[ \t]+", " ", "\n".join(pages)).strip(), title


def _page_text(resp) -> tuple[str, str] | None:
    """Text from a fetched web page or PDF; None for anything else."""
    if resp.status_code != 200:
        return None
    ctype = resp.headers.get("content-type", "").lower()
    if "pdf" in ctype or resp.content[:4] == b"%PDF":
        if not READ_PDFS:
            return None  # never handed to the PDF parser
        text, title = _pdf_text(resp.content)
        return (text, title) if text else None
    if "html" in ctype:
        return _html_text(resp.text)
    return None


def _europe_pmc(url: str, s: requests.Session) -> tuple[str, str, str] | None:
    m = PMC_RE.search(url)
    if not m:
        return None
    pmc = m.group(1).upper()
    api = f"https://www.ebi.ac.uk/europepmc/webservices/rest/{pmc}/fullTextXML"
    r = s.get(api, timeout=20)
    if r.status_code != 200:
        return None
    soup = BeautifulSoup(r.content, "lxml-xml")
    title = soup.find("article-title")
    body = soup.find("body") or soup
    abstract = soup.find("abstract")
    text = "\n\n".join(t.get_text(" ", strip=True) for t in (abstract, body) if t)
    return text, (title.get_text(" ", strip=True) if title else ""), api


def _openalex_oa(url: str, s: requests.Session) -> tuple[str, str, str] | None:
    m = DOI_RE.search(url)
    if not m:
        return None
    doi = m.group(1).rstrip(".,;)")
    r = s.get(f"https://api.openalex.org/works/doi:{quote(doi)}", timeout=20)
    if r.status_code != 200:
        return None
    work = r.json()
    oa = (work.get("best_oa_location") or {})
    for oa_url in [u for u in (oa.get("pdf_url"), oa.get("landing_page_url")) if u]:
        if urlparse(oa_url).hostname == urlparse(url).hostname:
            continue  # the same site that just blocked us
        got = _page_text(s.get(oa_url, timeout=30))
        if got and len(got[0]) >= MIN_TEXT:
            return got[0], got[1] or work.get("title") or "", oa_url
    # Fall back to the abstract, which OpenAlex stores as an inverted index.
    inv = work.get("abstract_inverted_index") or {}
    if inv:
        words = sorted((pos, w) for w, places in inv.items() for pos in places)
        abstract = " ".join(w for _, w in words)
        return (f"{work.get('title', '')}\n\nAbstract: {abstract}",
                work.get("title") or "", f"https://openalex.org/{work['id'].rsplit('/', 1)[-1]}")
    return None


def _wayback(url: str, s: requests.Session) -> tuple[str, str, str] | None:
    r = s.get(f"https://archive.org/wayback/available?url={quote(url, safe='')}", timeout=20)
    if r.status_code != 200:
        return None
    snap = (r.json().get("archived_snapshots") or {}).get("closest") or {}
    if not snap.get("available") or not str(snap.get("status", "")).startswith("2"):
        return None
    ts = snap["timestamp"]
    raw = f"https://web.archive.org/web/{ts}id_/{url}"  # id_ = original page, no toolbar
    got = _page_text(s.get(raw, timeout=45))
    if not got:
        return None
    text, title = got
    return text, title, f"{raw}#archived-{ts[:4]}-{ts[4:6]}-{ts[6:8]}"


def _fresh_circuit(url: str, s_unused: requests.Session) -> tuple[str, str, str] | None:
    if not (os.environ.get("ALL_PROXY") or "").startswith("socks5h://"):
        return None
    got = _page_text(_session(fresh_circuit=True).get(url, timeout=30))
    if not got:
        return None
    return got[0], got[1], url


STRATEGIES = [
    ("Europe PMC", _europe_pmc),
    ("open-access copy (OpenAlex)", _openalex_oa),
    ("Wayback Machine", _wayback),
    ("fresh Tor circuit", _fresh_circuit),
]


def recover(result: dict) -> dict | None:
    """Try to get blocked content another way. Returns a replacement result or None."""
    url = result["url"]
    attempt = Attempt(url=url, reason=result.get("failure_reason") or "connection failed")
    s = _session()
    try:
        for label, fn in STRATEGIES:
            attempt.tried.append(label)
            try:
                got = fn(url, s)
            except (requests.RequestException, ValueError, KeyError) as exc:
                log.info("fallback %s failed for %s: %s", label, url, exc)
                continue
            if not got:
                continue
            text, title, source = got
            if len(text) < MIN_TEXT:
                continue
            if label == "Wayback Machine":
                label = f"Wayback Machine ({source.rsplit('archived-', 1)[-1]})"
                source = source.split("#archived-")[0]
            attempt.recovered_via, attempt.source_url = label, source
            log.warning("Recovered %s via %s", url, label)
            return {
                "url": url,  # cite the original; the manifest records where it came from
                "raw_content": text,
                "image_urls": [],
                "title": title or result.get("title") or "",
                "retrieved_via": label,
                "retrieved_from": source,
            }
        return None
    finally:
        with _lock:
            _attempts.append(attempt)
        from .evidence import trail
        trail.event("blocked", url=url, reason=attempt.reason,
                    recovered_via=attempt.recovered_via)


def gaps_markdown(items: list[dict]) -> str:
    """A report section listing what was recovered another way or not read at all."""
    if not items:
        return ""
    lines = ["", "---", "", "## Access notes", ""]
    recovered = [a for a in items if a["recovered_via"]]
    missing = [a for a in items if not a["recovered_via"]]
    if recovered:
        lines.append("Some sources blocked access over Tor and were read from another copy:")
        lines.append("")
        lines += [f"- {a['url']}: read via {a['recovered_via']} ({a['source_url']})"
                  for a in recovered]
        lines.append("")
    if missing:
        lines.append("These sources couldn't be accessed, so this report may be missing "
                     "information they contain:")
        lines.append("")
        lines += [f"- {a['url']} ({a['reason']})" for a in missing]
        lines.append("")
    return "\n".join(lines)
