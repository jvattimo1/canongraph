"""A call in the what-changed digest (see changes.change_set): one summary line, a line for each
place the call differs from a document, the first decisions and promises, and the full card for
the app (`calls` on the change set)."""
from __future__ import annotations

from typing import Any, Dict, List, Optional

from . import digest as D
from .model import fmt_ts
from .service import is_call

LINES_DECISIONS = 2
LINES_ACTIONS = 3


def _cite(ctx, doc_id: str, locator: Optional[str], quote: Optional[str]) -> Dict[str, Any]:
    c = {"doc_id": doc_id, "document": ctx.doc_name(doc_id), "date": ctx.doc_date(doc_id),
         "locator": locator}
    if quote:
        c["quote"] = " ".join(str(quote).split())[:280]
    return c


def _plural(n: int, word: str) -> str:
    return f"{n} {word}{'' if n == 1 else 's'}"


def card(S, ctx, doc_id: str, counts: Dict[str, int], lines: List[Dict[str, Any]]) -> Optional[Dict[str, Any]]:
    d = ctx.docs.get(doc_id)
    if d is None or not is_call(d):
        return None
    call = d["extraction_meta"]["call"]
    from . import origin as _origin               # cg378: a transcript that is a document at the moment is no call card
    if not _origin.is_person_call(call, doc_id, d.get("source"), _origin.Side(getattr(S._resolved(), "data_dir", None), getattr(S._resolved(), "name", None))):
        return None
    dg = D.call_digest(S, doc_id, d["text"] if "text" in d else ctx.full_text(doc_id))
    name = ctx.doc_name(doc_id)
    title = call.get("title") or name
    date = ctx.doc_date(doc_id)
    bits = [_plural(int(call.get("speakers") or 0), "speaker")] if call.get("speakers") else []
    if call.get("duration_s"):
        bits.append(fmt_ts(call["duration_s"]) + " long")
    summary = f"Call: {title}" + (f" ({date})" if date else "")
    if bits:
        summary += f", {', '.join(bits)}"
    c = dg["counts"]
    summary += (f". {_plural(c['figures'], 'figure')} stated, {_plural(c['decisions'], 'decision')}, "
                f"{_plural(c['action_items'], 'action item')}.")
    lines.append({"kind": "call", "score": 0.45, "text": summary, "doc_id": doc_id})
    counts["calls"] = counts.get("calls", 0) + 1
    from ..changes import cite_text
    for df in dg["differences"]:
        cf, dc = df["call"], df["document"]
        c_call = _cite(ctx, doc_id, cf["locator"], cf["quote"])
        c_doc = {k: v for k, v in dc.items() if k not in ("value", "text")}
        text = (f"On the call, {cf['speaker']} put {df['label']} at {cf['text']} {cite_text(c_call)}; "
                f"{dc['document']} says {dc['text']} {cite_text(c_doc)}. The document stands; "
                f"what was said on the call is a question to check.")
        lines.append({"kind": "call_difference", "score": 2.6, "text": text,
                      "doc_id": doc_id, "citations": [c_call, c_doc]})
        counts["call_differences"] = counts.get("call_differences", 0) + 1
    for x in dg["decisions"][:LINES_DECISIONS]:
        c = _cite(ctx, doc_id, x["locator"], x["text"])
        lines.append({"kind": "call_decision", "score": 1.2, "doc_id": doc_id,
                      "text": f"Decided on the call: {x['text']} {cite_text(c)}", "citations": [c]})
    for x in dg["action_items"][:LINES_ACTIONS]:
        c = _cite(ctx, doc_id, x["locator"], x["text"])
        who = f"{x['owner']}: " if x.get("owner") else ""
        lines.append({"kind": "call_action", "score": 1.1, "doc_id": doc_id,
                      "text": f"Action from the call: {who}{x['text']} {cite_text(c)}",
                      "citations": [c]})
    return {"doc_id": doc_id, "title": title, "date": date, "digest": dg}
