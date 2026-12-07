"""Reference lists in common styles, and the editor's fact-check sheet.

Web sources rarely give clean author and date data, so references use what
was actually captured (title, site, address, date read) and say "n.d." rather
than inventing anything.
"""

from __future__ import annotations

import csv
import io
from datetime import datetime

from .quality import FLAG_LABELS, LABELS, flags, label, site_name

STYLES = ("apa", "mla", "chicago", "ap")
STATUS_WORDS = {"supported": "Supported", "partial": "Partly supported",
                "contradicted": "CONTRADICTED", "unsupported": "Not supported",
                "not_checked": "Not checked"}


def _accessed(iso: str | None) -> datetime:
    try:
        return datetime.fromisoformat((iso or "").replace("Z", "+00:00"))
    except ValueError:
        return datetime.now()


def reference(src: dict, style: str, accessed_iso: str | None) -> str:
    title = (src.get("title") or "Untitled").strip().rstrip(".")
    url = src.get("url", "")
    site = site_name(url)
    d = _accessed(accessed_iso)
    long_date = f"{d:%B} {d.day}, {d.year}"
    if style == "apa":
        return f"{title}. (n.d.). *{site}*. Retrieved {long_date}, from {url}"
    if style == "mla":
        return f"“{title}.” *{site}*, {url}. Accessed {d.day} {d:%b}. {d.year}."
    if style == "chicago":
        return f"“{title}.” {site}. Accessed {long_date}. {url}."
    if style == "ap":  # AP has no bibliography format; this is a common newsroom form
        return f"“{title},” {site}, {url} (accessed {d:%b}. {d.day}, {d.year})"
    raise ValueError(f"Unknown style {style}")


def references(sources: list[dict], style: str, accessed_iso: str | None) -> str:
    style = style.lower()
    seen, lines = set(), []
    for s in sources:
        if s.get("url") and s["url"] not in seen:
            seen.add(s["url"])
            lines.append(reference(s, style, accessed_iso))
    lines.sort(key=str.lower)
    head = {"apa": "References (APA)", "mla": "Works Cited (MLA)",
            "chicago": "Bibliography (Chicago)", "ap": "Sources (AP-style)"}[style]
    return f"# {head}\n\n" + "\n\n".join(lines) + "\n"


def factcheck_rows(claims: list[dict]) -> list[dict]:
    rows = []
    for c in claims:
        rows.append({
            "#": c["cid"] + 1,
            "Claim": c["text"],
            "Status": STATUS_WORDS.get(c["status"], c["status"]),
            "Evidence (exact quote)": c.get("quote", ""),
            "Source": c.get("source_title") or c.get("source_url", ""),
            "Source address": c.get("source_url", ""),
            "Source type": LABELS.get(c.get("source_type", ""), ""),
            "Source flags": ", ".join(FLAG_LABELS.get(f, f) for f in c.get("source_flags") or []),
            "Independent sources": c.get("independent_sources", ""),
            "Confidence": c.get("confidence") or "",
            "Also stated by": "; ".join(x["url"] for x in c.get("corroboration") or []
                                        if x.get("independent")),
            "Cited source matches": ("" if not c.get("cited") else
                                     "yes" if c.get("from_cited_source") else "NO"),
            "Notes": c.get("explanation", ""),
            "Editor check": "",
        })
    return rows


def factcheck_csv(claims: list[dict]) -> str:
    rows = factcheck_rows(claims)
    buf = io.StringIO()
    if rows:
        w = csv.DictWriter(buf, fieldnames=list(rows[0]))
        w.writeheader()
        w.writerows(rows)
    return buf.getvalue()


def factcheck_markdown(claims: list[dict], question: str) -> str:
    out = [f"# Fact-check sheet\n\n**Question:** {question}\n",
           "Every claim in the report, the exact words found in a source, and its status. "
           "Quotes were machine-checked against the saved source text. Tick the last column "
           "as you verify each one.\n"]
    for r in factcheck_rows(claims):
        out.append(f"## {r['#']}. {r['Status']}\n\n> {r['Claim']}\n")
        if r["Evidence (exact quote)"]:
            out.append(f"**Evidence:** “{r['Evidence (exact quote)']}”  \n"
                       f"**Source:** {r['Source']} ({r['Source type']}) {r['Source address']}  ")
        if r["Source flags"]:
            out.append(f"**Source flags:** {r['Source flags']}  ")
        if r["Confidence"]:
            out.append(f"**Confidence:** {r['Confidence']} "
                       f"({r['Independent sources']} independent source"
                       f"{'' if r['Independent sources'] == 1 else 's'})  ")
        if r["Also stated by"]:
            out.append(f"**Also stated by:** {r['Also stated by']}  ")
        if r["Cited source matches"] == "NO":
            out.append("**Note:** the evidence is in a different source from the one the "
                       "report cites.  ")
        if r["Notes"]:
            out.append(f"**Checker notes:** {r['Notes']}  ")
        out.append("**Editor check:** ☐\n")
    return "\n".join(out)


def leads_markdown(leads: list[dict], question: str, show_all: bool, top: int = 10) -> str:
    shown = leads if show_all else leads[:top]
    out = [f"# Leads to check (unverified)\n\n**Question:** {question}\n",
           "Specific claims found in public forum posts. They are NOT verified facts. Each is "
           "marked by whether the research sources corroborate or contradict it."]
    if not show_all and len(leads) > top:
        out.append(f"\nShowing the top {top} of {len(leads)}. Use show-all for every lead.\n")
    for n, l in enumerate(shown, 1):
        out.append(f"\n## {n}. [{l['status']}] {l['claim']}\n\n> “{l['quote']}”\n\n"
                   f"Posted on {l['site']}" + (f", {l['posted']}" if l.get("posted") else "")
                   + f": {l['url']}")
        if l.get("evidence_quote"):
            out.append(f"\n**Source says:** “{l['evidence_quote']}” ({l['evidence_url']})")
    return "\n".join(out) + "\n"


def source_types(sources: list[dict]) -> list[dict]:
    return [{"url": s.get("url", ""), "title": s.get("title", ""),
             "type": label(s.get("url", ""), s.get("retrieved_via")),
             "flags": flags(s.get("url", ""), s.get("raw_content", "")),
             "retrieved_via": s.get("retrieved_via")} for s in sources]
