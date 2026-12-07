"""Find the checkable claims in a report and mark where each one is.

Each claim is wrapped in invisible markers (Unicode private-use characters)
that survive Markdown rendering; the renderer turns them into highlightable
spans. Headings, the reference list and the app's own notes aren't claims.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field

OPEN, MID, CLOSE = "", "", ""
MARK_RE = re.compile(f"{OPEN}(\\d+){MID}|{CLOSE}")

LINK = re.compile(r"\[([^\]]*)\]\((https?://[^)\s]+)\)")
BARE_URL = re.compile(r"(?<!\()https?://[^\s)\]>]+")
SKIP_SECTIONS = re.compile(r"^#{1,6}\s*(references|sources|bibliography|works cited|"
                           r"access notes|leads to check)", re.IGNORECASE)
ABBREV = {"e.g", "i.e", "et al", "al", "dr", "mr", "mrs", "ms", "prof", "no", "fig", "vs",
          "approx", "inc", "ltd", "co", "st", "u.s", "u.k", "e.u", "jan", "feb", "mar", "apr",
          "jun", "jul", "aug", "sep", "sept", "oct", "nov", "dec", "ca", "cf", "etc"}
MIN_WORDS = 6


@dataclass
class Claim:
    cid: int
    text: str  # plain text, links reduced to their label
    cited: list[str] = field(default_factory=list)
    section: str = ""


def plain(md: str) -> str:
    t = LINK.sub(r"\1", md)
    t = re.sub(r"[*_`]{1,3}", "", t)
    return re.sub(r"\s+", " ", t).strip()


def cited_urls(md: str) -> list[str]:
    urls = [u for _, u in LINK.findall(md)] + BARE_URL.findall(LINK.sub("", md))
    return list(dict.fromkeys(u.rstrip(".,;:") for u in urls))


def sentences(text: str) -> list[str]:
    """Split a paragraph into sentences without breaking on 'e.g.' or '3.5'."""
    out, start = [], 0
    for m in re.finditer(r"[.!?][\"')\]*_]*\s+(?=[A-Z0-9\"'(\[*_])", text):
        before = text[start:m.start()].split()
        last = (before[-1] if before else "").strip("([\"'*_").lower()
        if last in ABBREV or re.fullmatch(r"[a-z]", last) or re.fullmatch(r"(?:[a-z]\.)+[a-z]", last):
            continue
        out.append(text[start:m.end()].rstrip())
        start = m.end()
    if text[start:].strip():
        out.append(text[start:].rstrip())
    return out


def _wrap(s: str, cid: int) -> str:
    lead = len(s) - len(s.lstrip())
    return f"{s[:lead]}{OPEN}{cid}{MID}{s[lead:]}{CLOSE}"


def extract(report: str) -> tuple[str, list[Claim]]:
    """Returns (report with markers, claims)."""
    # Text from the web could contain our marker characters; remove any first.
    report = report.translate({ord(OPEN): None, ord(MID): None, ord(CLOSE): None})
    claims: list[Claim] = []
    out_lines: list[str] = []
    skipping = False
    in_warning = True  # the app's citation warning block sits at the very top
    section = ""
    header: list[str] | None = None

    def add(md: str) -> int | None:
        text = plain(md)
        # Any sentence that cites something is checked, however short.
        min_words = 3 if cited_urls(md) else MIN_WORDS
        if len(text.split()) < min_words or not re.search(r"[A-Za-z]", text):
            return None
        c = Claim(len(claims), text, cited_urls(md), section)
        claims.append(c)
        return c.cid

    for line in report.splitlines():
        stripped = line.strip()
        if in_warning and (stripped.startswith(">") or not stripped):
            out_lines.append(line)
            continue
        in_warning = False
        if stripped.startswith("#"):
            skipping = bool(SKIP_SECTIONS.match(stripped))
            section = stripped.lstrip("#").strip()
            header = None
            out_lines.append(line)
            continue
        if skipping or not stripped or stripped == "---" or stripped.startswith("*Search settings"):
            header = None if not stripped else header
            out_lines.append(line)
            continue

        if stripped.startswith("|"):  # table row
            cells = [c.strip() for c in stripped.strip("|").split("|")]
            if all(re.fullmatch(r":?-{2,}:?", c) for c in cells if c):
                out_lines.append(line)
                continue
            if header is None:
                header = [plain(c) for c in cells]
                out_lines.append(line)
                continue
            row = "; ".join(f"{h}: {plain(c)}" if h else plain(c)
                            for h, c in zip(header, cells) if c)
            cid = add(row) if len(row.split()) >= 3 else None
            if cid is None:
                out_lines.append(line)
                continue
            claims[cid].text = row
            new = "| " + " | ".join(_wrap(c, cid) if c else c for c in cells) + " |"
            out_lines.append(new)
            continue
        header = None

        m = re.match(r"^(\s*(?:[-*+]|\d+[.)])\s+|\s*>\s?)?(.*)$", line)
        prefix, body = m.group(1) or "", m.group(2)
        parts = []
        for s in sentences(body):
            cid = add(s)
            parts.append(_wrap(s, cid) if cid is not None else s)
        out_lines.append(prefix + " ".join(parts))
    return "\n".join(out_lines), claims


def strip_markers(text: str) -> str:
    return MARK_RE.sub("", text)
