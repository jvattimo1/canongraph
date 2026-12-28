"""Document types on the engine's surfaces: the Library annotation, the distribution, a person's
correction (an event that re-reads the document) and the optional model fallback. Small hooks —
server.py calls in."""
from __future__ import annotations

import collections
import json
import os
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional

from . import classify as C, fold as F, profiles as P
from .events import KIND

_LITE = ("type", "label", "basis")


def enabled() -> bool:
    """`CG_DOCTYPES=off` turns typed ROUTING off (every document read in full, as before cg36);
    the type is still shown."""
    return (os.getenv("CG_DOCTYPES") or "on").strip().lower() not in ("0", "off", "false", "no")


def served(t: Optional[Dict[str, Any]]) -> Optional[Dict[str, Any]]:
    """The Library's shape: type, label, basis, why, how it is read, and what the rules said
    when a person corrected it."""
    if not t:
        return None
    out = {k: t.get(k) for k in ("type", "label", "basis", "why", "by", "at")
           if t.get(k) is not None}
    out["route"] = P.describe(t.get("type"))
    out["search_only"] = not P.route(t.get("type")).get("graph", True)
    if t.get("automatic"):
        out["automatic"] = dict(t["automatic"])
    return out


def annotate_documents(store, rows: List[Dict[str, Any]]) -> None:
    ts = F.types(store)
    for r in rows:
        r["doc_type"] = served(ts.get(r.get("doc_id")))


def annotate_document(store, doc: Dict[str, Any]) -> None:
    if doc.get("doc_id"):
        doc["doc_type"] = served(F.type_of(store, doc["doc_id"]))


def distribution(S) -> Dict[str, Any]:
    ts = F.types(S._store())
    c = collections.Counter(t["type"] for t in ts.values())
    return {"documents": len(ts), "by_type": {k: c.get(k, 0) for k in C.TYPE_KEYS if c.get(k)},
            "by_basis": dict(collections.Counter(t.get("basis") for t in ts.values())),
            "search_only": sum(1 for t in ts.values()
                               if not P.route(t["type"]).get("graph", True))}


def types_list() -> List[Dict[str, str]]:
    """Every type a person may pick, with how it is read."""
    return [{"type": k, "label": C.LABELS[k], "route": P.describe(k)} for k in C.TYPE_KEYS]


def correction_event(doc_id: str, actor: str, doc_type: Optional[str] = None,
                     revert: bool = False, note: Optional[str] = None) -> Dict[str, Any]:
    at = datetime.now(timezone.utc).isoformat()
    if revert:
        payload = {"doc_id": doc_id, "actor": actor, "revert": True, "at": at}
    else:
        if not C.valid(doc_type):
            raise ValueError(f"unknown document type {doc_type!r} — one of "
                             f"{', '.join(C.TYPE_KEYS)}")
        payload = {"doc_id": doc_id, "actor": actor, "type": doc_type, "basis": "user", "at": at}
        if note:
            payload["note"] = str(note)[:200]
    return {"kind": KIND, "actor": actor, "payload": payload}


# ── the optional model fallback (only for documents the rules call `other`) ─────────────────

MODEL_PROMPT = ("You classify one document of a due-diligence data room. Answer with the single "
                "best type key. Types: " + "; ".join(f"{k} = {C.LABELS[k]}" for k in C.TYPE_KEYS))
_SCHEMA = {"type": "object", "properties": {"type": {"type": "string", "enum": list(C.TYPE_KEYS)}},
           "required": ["type"]}


def model_enabled() -> bool:
    return (os.getenv("CG_DOCTYPE_MODEL") or "off").strip().lower() in ("1", "on", "true", "yes")


def model_fallback_events(store, chat=None, limit: int = 50) -> List[Dict[str, Any]]:
    """`document_typed` events (actor `model:doctype`) for current documents the rules left as
    `other` and no person or model has typed. Off unless `CG_DOCTYPE_MODEL=on` and a local model
    answers; the answer is recorded, so replay never calls the model. Never overrides a rule's
    type or a person's."""
    if chat is None:
        if not model_enabled():
            return []
        from .. import llm
        if not llm.configured():
            return []
        chat = llm.chat
    folded = F.fold_events(F._events(store))
    out = []
    for d in store.current_documents():
        if len(out) >= limit:
            break
        did = d["doc_id"]
        st = folded.get(did) or {}
        if st.get("user") or st.get("model"):
            continue
        t = F.types(store).get(did) or {}
        if t.get("type") != "other":
            continue
        msg = [{"role": "system", "content": MODEL_PROMPT},
               {"role": "user", "content": f"File name: {os.path.basename(d.get('source') or '')}"
                                           f"\nOpening:\n{(d.get('text') or '')[:1500]}"}]
        try:
            got = chat(msg, schema=_SCHEMA, max_tokens=24)
            typ = json.loads(got["content"]).get("type") if got else None
        except Exception:  # noqa: BLE001 - no answer is "no reading"
            typ = None
        if not C.valid(typ) or typ == "other":
            continue
        out.append({"kind": KIND, "actor": "model:doctype",
                    "payload": {"doc_id": did, "actor": "model:doctype", "type": typ,
                                "basis": "model",
                                "at": datetime.now(timezone.utc).isoformat()}})
    return out
