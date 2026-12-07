"""Guard rails between research and report: fit the material into the
model's context window, and check every citation in the finished report.

Why: Ollama silently cuts the *start* off any prompt longer than its window,
which deletes the sources and leaves the model to invent citations. We trim
the material ourselves (evenly across sources) so it always fits, and then
refuse to let a citation through unflagged unless it points at a source the
research actually found.
"""

from __future__ import annotations

import re
from urllib.parse import urlsplit, urlunsplit

INSTRUCTION_RESERVE = 2500  # tokens for the engine's prompt text around the material
URL_RE = re.compile(r"https?://[^\s)\]>\"'`]+")


def _encoding():
    import tiktoken
    return tiktoken.get_encoding("o200k_base")


def count_tokens(text: str) -> int:
    # o200k is close to, not identical to, the local model's tokenizer; the
    # 15% margin keeps us safely inside the window.
    return int(len(_encoding().encode(text)) * 1.15)


def fit_context(context, num_ctx: int, answer_tokens: int) -> tuple[object, dict]:
    """Trim research material so prompt + answer fit in num_ctx tokens."""
    budget = max(1500, num_ctx - answer_tokens - INSTRUCTION_RESERVE)
    items = context if isinstance(context, list) else [str(context)]
    items = [str(i) for i in items]
    sizes = [count_tokens(i) for i in items]
    total = sum(sizes)
    info = {"budget_tokens": budget, "material_tokens": total, "trimmed": False}
    if total <= budget:
        return context, info

    # Water-filling: give every piece an equal share, let small pieces keep
    # all of theirs and hand the rest to the larger ones.
    enc = _encoding()
    remaining, order, caps = budget, sorted(range(len(items)), key=lambda i: sizes[i]), {}
    for n, i in enumerate(order):
        share = remaining // (len(order) - n)
        caps[i] = min(sizes[i], share)
        remaining -= caps[i]
    trimmed = []
    for i, text in enumerate(items):
        if sizes[i] <= caps[i]:
            trimmed.append(text)
        else:
            keep = int(caps[i] / 1.15)
            trimmed.append(enc.decode(enc.encode(text)[:keep]) + "\n[…trimmed to fit…]")
    info.update(trimmed=True, kept_tokens=budget)
    return (trimmed if isinstance(context, list) else "\n\n".join(trimmed)), info


def _norm(url: str) -> str:
    url = url.rstrip(".,;:")
    p = urlsplit(url)
    host = (p.hostname or "").lower().removeprefix("www.")
    return urlunsplit(("", host, p.path.rstrip("/"), p.query, ""))


def check(report: str, known_urls: list[str], source_texts: list[str] | None = None) -> dict:
    """Sort cited links into: verified (a source the research read or found),
    second-hand (only mentioned inside a source's text) and not found
    anywhere (likely invented)."""
    known = {_norm(u) for u in known_urls if u}
    mentioned = {_norm(m.group(0)) for t in (source_texts or []) for m in URL_RE.finditer(t or "")}
    cited = list(dict.fromkeys(m.group(0).rstrip(".,;:") for m in URL_RE.finditer(report)))
    secondhand = [u for u in cited if _norm(u) not in known and _norm(u) in mentioned]
    unknown = [u for u in cited if _norm(u) not in known and _norm(u) not in mentioned]
    return {"cited": len(cited), "verified": len(cited) - len(secondhand) - len(unknown),
            "secondhand": secondhand, "unknown": unknown}


def warning_block(result: dict) -> str:
    unknown, second = result["unknown"], result.get("secondhand", [])
    if not unknown and not second:
        return ""
    total, out = result["cited"], []
    if unknown:
        severe = len(unknown) * 2 >= total
        head = "**⚠ This report is unreliable.**" if severe else "**⚠ Possibly invented citations.**"
        out += [f"> {head} {len(unknown)} of the {total} links cited below don't appear in any "
                "source this research found. The model may have invented them. Don't rely on the "
                "claims they support without checking.", ">"]
        out += [f"> - {u}" for u in unknown[:15]]
        if len(unknown) > 15:
            out.append(f"> - …and {len(unknown) - 15} more")
    if second:
        if out:
            out.append(">")
        out += [f"> **Second-hand citations.** {len(second)} of the {total} links weren't read by "
                "this research; they're documents that a source mentions. The report may describe "
                "them only as that source did. Check the originals.", ">"]
        out += [f"> - {u}" for u in second[:15]]
        if len(second) > 15:
            out.append(f"> - …and {len(second) - 15} more")
    return "\n".join(out) + "\n\n"
