"""Turn a report's Markdown into safe HTML for the window.

Reports are written by a model that read untrusted web pages, so they may
contain anything. Raw HTML is escaped, and links become inert elements that
show their address: clicking never loads a page inside the app (which would
bypass Tor) or opens a normal browser.
"""

from __future__ import annotations

import html
import re

import mistune

from ..evidence.claims import CLOSE, MARK_RE, MID, OPEN

_md = mistune.create_markdown(escape=True, plugins=["table", "strikethrough"])
_LINK = re.compile(r'<a href="([^"]*)"(?: title="[^"]*")?>(.*?)</a>', re.DOTALL)
_IMG = re.compile(r"<img [^>]*>")
_WARN = re.compile(r"⚠ <em>(citation not found in any source|no supporting passage in this source|"
                   r"a source contradicts this|unsourced)</em>")
_NOTE = re.compile(r"<em>(\((?:second-hand: mentioned by a source, not read|"
                   r"evidence is in a different source|"
                   r"evidence is from a source with a commercial interest)\))</em>")


def render_report(markdown_text: str, statuses: dict[int, str] | None = None) -> str:
    """statuses: claim id -> status; claims become focusable, highlightable spans."""
    out = _md(markdown_text or "")
    statuses = statuses or {}

    def claim_span(m: re.Match) -> str:
        if m.group(0) == CLOSE:
            return "</span>"
        cid = int(m.group(1))
        st = statuses.get(cid, "not_checked")
        st = st if st in {"supported", "partial", "contradicted", "unsupported", "filler"} else "none"
        return (f'<span class="claim st-{st}" data-claim="{cid}" tabindex="0" '
                f'role="button">')

    opens, closes = out.count(OPEN), out.count(CLOSE)
    if opens != closes or out.count(MID) != opens:
        out = MARK_RE.sub("", out).translate({ord(OPEN): None, ord(MID): None, ord(CLOSE): None})
    out = MARK_RE.sub(claim_span, out)
    # Citation-check notes (added by evidence/enforce.py) become clear tags.
    out = _WARN.sub(r'<span class="cite-warn">⚠ \1</span>', out)
    out = _NOTE.sub(r'<span class="cite-note">\1</span>', out)
    out = _IMG.sub("", out)  # never load images

    def inert(m: re.Match) -> str:
        url = html.unescape(m.group(1))
        safe = html.escape(url, quote=True)
        return (f'<span class="ext-link" data-href="{safe}" title="{safe}" '
                f'tabindex="0" role="link">{m.group(2)}</span>')

    return _LINK.sub(inert, out)
