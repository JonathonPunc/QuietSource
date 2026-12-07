"""No span, no citation: mark every problem citation where it appears.

The citation check and the claim checker already know which links are
invented, second-hand, or don't actually support their sentence. A banner at
the top isn't enough: someone skimming a paragraph sees a normal-looking
citation. So each problem is marked in the sentence itself, the bad link is
struck through, and unsourced generalities are tagged.
"""

from __future__ import annotations

import re

from ..citations import _norm
from .claims import CLOSE, MID, OPEN

LINK = re.compile(r"\[([^\]]*)\]\((https?://[^)\s]+)\)")
BARE = re.compile(r"(?<![(\[])\bhttps?://[^\s)\]>]+")
SEGMENT = re.compile(f"{OPEN}(\\d+){MID}(.*?){CLOSE}", re.DOTALL)
TAIL_SECTIONS = re.compile(r"^(---\s*$|#{1,6}\s*(access notes|leads to check))",
                           re.IGNORECASE | re.MULTILINE)

NOT_FOUND = " ⚠ *citation not found in any source*"
SECONDHAND = " *(second-hand: mentioned by a source, not read)*"
NO_SPAN = " ⚠ *no supporting passage in this source*"
CONTRADICTED = " ⚠ *a source contradicts this*"
ELSEWHERE = " *(evidence is in a different source)*"
FILLER = " ⚠ *unsourced*"
COMMERCIAL = " *(evidence is from a source with a commercial interest)*"
# "The sources don't cover X" is the honest gap statement the prompt asks for,
# not filler.
ABOUT_SOURCES = re.compile(
    r"\b(provided|available|given)\s+(information|sources?|data)\b|"
    r"\b(sources?|information|data)\s+(provided|available|given|do(es)?\s+not|don.t)\b|"
    r"\b(this|the)\s+report\s+(cannot|can.t|does\s+not)\b",
    re.IGNORECASE)


def is_filler(claim: dict) -> bool:
    """An unsupported sentence with no citation and nothing specific in it."""
    from .leads import specificity
    text = claim.get("text", "")
    if ABOUT_SOURCES.search(text):
        return False
    return (claim.get("status") == "unsupported" and not claim.get("cited")
            and specificity(text) < 1 and not re.search(r"\d|\"|“", text))


def _split_tail(report: str) -> tuple[str, str]:
    m = TAIL_SECTIONS.search(report)
    return (report[:m.start()], report[m.start():]) if m else (report, "")


def apply(report: str, cite: dict, claims: list[dict] | None) -> tuple[str, dict]:
    unknown = {_norm(u) for u in cite.get("unknown", [])}
    second = {_norm(u) for u in cite.get("secondhand", [])}
    by_id = {c["cid"]: c for c in claims or []}
    stats = {"struck": 0, "secondhand": 0, "no_span": 0, "contradicted": 0,
             "elsewhere": 0, "filler": 0, "commercial": 0}

    # The app's own warning block at the top lists the bad links on purpose;
    # leave it, and the access notes at the end, untouched.
    head = ""
    if report.startswith(">"):
        cut = report.find("\n\n", 0)
        while cut != -1 and report[cut + 2:cut + 3] == ">":
            cut = report.find("\n\n", cut + 2)
        if cut != -1:
            head, report = report[:cut + 2], report[cut + 2:]
    body, tail = _split_tail(report)

    def mark_link(m: re.Match) -> str:
        label, url = m.group(1), m.group(2)
        n = _norm(url)
        if n in unknown:
            stats["struck"] += 1
            return f"~~{label or url}~~{NOT_FOUND}"
        if n in second:
            stats["secondhand"] += 1
            return f"{m.group(0)}{SECONDHAND}"
        return m.group(0)

    def mark_bare(m: re.Match) -> str:
        url = m.group(0).rstrip(".,;:")
        rest = m.group(0)[len(url):]
        if _norm(url) in unknown:
            stats["struck"] += 1
            return f"~~{url}~~{NOT_FOUND}{rest}"
        return m.group(0)

    remaining = {}
    for m in SEGMENT.finditer(body):  # table rows: one claim spread over several cells
        remaining[int(m.group(1))] = remaining.get(int(m.group(1)), 0) + 1

    def mark_claim(m: re.Match) -> str:
        cid, text = int(m.group(1)), m.group(2)
        c = by_id.get(cid)
        note = ""
        remaining[cid] -= 1
        if c and remaining[cid] == 0:  # note once, after the last piece
            ok_cites = [u for u in c.get("cited") or [] if _norm(u) not in unknown]
            if c["status"] == "contradicted":
                note, key = CONTRADICTED, "contradicted"
            elif ok_cites and c["status"] == "unsupported":
                note, key = NO_SPAN, "no_span"
            elif ok_cites and c["status"] in ("supported", "partial") \
                    and not c.get("from_cited_source"):
                note, key = ELSEWHERE, "elsewhere"
            elif is_filler(c):
                note, key = FILLER, "filler"
                c["filler"] = True
            elif c["status"] in ("supported", "partial") and c.get("source_flags") \
                    and not any(x.get("independent") and not x.get("flags")
                                for x in c.get("corroboration") or []):
                note, key = COMMERCIAL, "commercial"
            if note:
                stats[key] += 1
        text = LINK.sub(mark_link, text)
        text = BARE.sub(mark_bare, text)
        # The note goes inside the claim, after its final punctuation.
        if note:
            stripped = text.rstrip()
            text = stripped + note + text[len(stripped):]
        return f"{OPEN}{cid}{MID}{text}{CLOSE}"

    body = SEGMENT.sub(mark_claim, body)
    # Links outside claims (reference list, short lines) still get checked.
    parts = re.split(f"({OPEN}\\d+{MID}.*?{CLOSE})", body, flags=re.DOTALL)
    for i in range(0, len(parts), 2):
        parts[i] = BARE.sub(mark_bare, LINK.sub(mark_link, parts[i]))
    return head + "".join(parts) + tail, stats
