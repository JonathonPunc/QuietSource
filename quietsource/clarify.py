"""Optional first step: make the question precise before any searching.

The local model reads the question and suggests what might be ambiguous,
what names, products, model numbers or places most likely refer to, a
sharper version of the question and a few search terms. Nothing is searched
and nothing leaves the computer: these come from the model's own knowledge,
which can be wrong or out of date, so the user confirms or edits each one.
Confirmed meanings are passed to the research as notes.
"""

from __future__ import annotations

import re

SCHEMA = {
    "type": "object",
    "properties": {
        "refined_question": {"type": "string"},
        "entities": {"type": "array", "items": {
            "type": "object",
            "properties": {"term": {"type": "string"}, "meaning": {"type": "string"},
                           "sure": {"type": "boolean"}},
            "required": ["term", "meaning", "sure"]}},
        "ambiguities": {"type": "array", "items": {
            "type": "object",
            "properties": {"issue": {"type": "string"},
                           "options": {"type": "array", "items": {"type": "string"}}},
            "required": ["issue", "options"]}},
        "search_terms": {"type": "array", "items": {"type": "string"}},
    },
    "required": ["refined_question", "entities", "ambiguities", "search_terms"],
}

SYSTEM = (
    "You help a journalist make a research question precise BEFORE any searching. Do not "
    "answer the question. 1) entities: every specific name in the question (person, "
    "organisation, product, model number, place, law, event) and what it most likely "
    "refers to, in one short phrase; set sure=false if you are not confident or it could "
    "be several things. 2) ambiguities: up to 3 things the journalist should settle (time "
    "period, which country, which meaning of a word), each with 2-4 short options. Skip "
    "this if the question is already clear. 3) refined_question: the question rewritten "
    "to be specific, keeping the journalist's intent; don't add facts you aren't sure of. "
    "4) search_terms: up to 4 short web searches (2-6 words each), using \"quotes\" for "
    "exact names. Reply with JSON only."
)


def _clean(s: object, limit: int = 300) -> str:
    return re.sub(r"\s+", " ", str(s or "")).strip()[:limit]


def suggest(question: str, judge) -> dict:
    """judge: checker.Judge (local Ollama only)."""
    raw = judge._chat(SYSTEM, f"Question: {question}", SCHEMA)
    out = {
        "question": question,
        "refined_question": _clean(raw.get("refined_question"), 600) or question,
        "entities": [], "ambiguities": [], "search_terms": [],
    }
    for e in raw.get("entities") or []:
        if isinstance(e, dict) and _clean(e.get("term")) and _clean(e.get("meaning")):
            out["entities"].append({"term": _clean(e["term"], 80),
                                    "meaning": _clean(e["meaning"], 200),
                                    "sure": bool(e.get("sure"))})
    for a in (raw.get("ambiguities") or [])[:3]:
        if isinstance(a, dict) and _clean(a.get("issue")):
            opts = [_clean(o, 80) for o in a.get("options") or [] if _clean(o)][:4]
            if opts:
                out["ambiguities"].append({"issue": _clean(a["issue"], 160), "options": opts})
    out["search_terms"] = [_clean(t, 100) for t in raw.get("search_terms") or []
                           if _clean(t)][:4]
    return out


def as_text(s: dict) -> str:
    lines = [f"Suggested question:\n  {s['refined_question']}\n"]
    if s["entities"]:
        lines.append("What the names most likely refer to (check these):")
        for e in s["entities"]:
            lines.append(f"  - {e['term']}: {e['meaning']}" + ("" if e["sure"] else "  (unsure)"))
        lines.append("")
    if s["ambiguities"]:
        lines.append("Worth settling first:")
        for a in s["ambiguities"]:
            lines.append(f"  - {a['issue']}  [{' / '.join(a['options'])}]")
        lines.append("")
    if s["search_terms"]:
        lines.append("Suggested search terms:")
        lines += [f"  {t}" for t in s["search_terms"]]
        lines.append("")
    lines.append("These come from the local AI model's own knowledge, not a search: they can be "
                 "wrong or out of date.\nTo use them: research \"<question>\" --note \"<fact>\" "
                 "--terms \"<terms>\"")
    return "\n".join(lines)
