"""The document type in force for every current document, folded from the log.

Precedence: a person's `document_typed` correction > a model's reading (`actor` "model:…") > the
deterministic classifier (doctypes/classify.py) over the document's name, text and tables. A
person's `revert` drops their correction. Cached per store on the log signature (a correction, an
ingest and a redaction all move it), like docdates.fold.
"""
from __future__ import annotations

import copy
import json
import threading
from typing import Any, Dict, List, Optional, Tuple

from . import classify as C
from .events import KIND

_LOCK = threading.Lock()


def _sig(store) -> Tuple[int, int]:
    try:
        fast = getattr(store, "log_signature", None)
        if fast is not None:
            return fast()
        rows = store.query("SELECT COALESCE(MAX(event_id), 0) AS h, COUNT(*) AS n FROM event_log")
        return int(rows[0]["h"]), int(rows[0]["n"])
    except Exception:  # noqa: BLE001
        return (-1, -1)


def _events(store):
    try:
        rows = store.query("SELECT event_id, payload FROM event_log WHERE kind = %s "
                           "ORDER BY event_id", (KIND,))
    except Exception:  # noqa: BLE001 - a store without a SQL surface
        rows = [{"event_id": e.get("event_id"), "payload": e.get("payload")}
                for e in store.read_events() if e.get("kind") == KIND]
    for r in rows:
        p = r["payload"]
        if isinstance(p, str):
            p = json.loads(p)
        yield r["event_id"], p


def fold_events(events) -> Dict[str, Dict[str, Any]]:
    """{doc_id: {"user": {...}|None, "model": {...}|None}} — a pure fold."""
    st: Dict[str, Dict[str, Any]] = {}
    for eid, p in events:
        doc = p.get("doc_id")
        if not doc:
            continue
        s = st.setdefault(doc, {"user": None, "model": None})
        actor = str(p.get("actor") or "")
        if actor.startswith("model:"):
            s["model"] = None if p.get("revert") else {
                "type": p.get("type"), "by": actor, "at": p.get("at"), "event_id": eid,
                "note": p.get("note")}
        elif p.get("revert"):
            s["user"] = None
        else:
            s["user"] = {"type": p.get("type"), "by": actor, "at": p.get("at"),
                         "event_id": eid, "note": p.get("note")}
    return st


def tables_by_doc(store) -> Dict[str, List[Dict[str, Any]]]:
    out: Dict[str, List[Dict[str, Any]]] = {}
    try:
        from ..tabular import service as _ts
        for t in _ts.list_tables(store):
            out.setdefault(t.get("doc_id"), []).append(t)
    except Exception:  # noqa: BLE001 - a backend without tables
        pass
    return out


def resolve_one(state: Optional[Dict], name: Optional[str], text: Optional[str],
                tables) -> Dict[str, Any]:
    return resolve_auto(state, C.classify(name, text, tables))


def _heads(store) -> List[Tuple[str, Optional[str], str]]:
    """[(doc_id, source, the opening of its text)] for every current document, in doc_id order.
    cg156: the classifier reads only the first `TEXT_WINDOW` characters, so only those are read
    (SQLite's substr counts characters, as Python's slice does); a store without SQL reads them
    off `current_documents`."""
    try:
        rows = store.query(f"SELECT doc_id, source, substr(text, 1, {int(C.TEXT_WINDOW)}) AS head "
                           "FROM document ORDER BY doc_id")
        return [(r["doc_id"], r.get("source"), r.get("head") or "") for r in rows]
    except Exception:  # noqa: BLE001 - a store without the SQL surface
        return [(d["doc_id"], d.get("source"), (d.get("text") or "")[:C.TEXT_WINDOW])
                for d in store.current_documents()]


def _table_key(tables) -> Tuple:
    return tuple(tuple(h) for h in C._headers(tables))


def _classified(store, memo: Dict, name: Optional[str], head: str, tables) -> Dict[str, Any]:
    """`C.classify(name, head, tables)`, remembered per (name, opening, table headers): exactly
    what the classifier reads. A document that did not change since the last compute is not
    classified again. A copy is returned (the result is shared)."""
    k = (name, head, _table_key(tables))
    got = memo.get(k)
    if got is None:
        got = memo[k] = C.classify(name, head, tables)
    return copy.deepcopy(got)


def _memo_of(store) -> Dict:
    try:
        m = store.__dict__.get("_doctypes_memo")
        if m is None or len(m) > 50000:
            m = store.__dict__["_doctypes_memo"] = {}
        return m
    except Exception:  # noqa: BLE001 - a store that cannot carry attributes
        return {}


def resolve_auto(state: Optional[Dict], auto: Dict[str, Any]) -> Dict[str, Any]:
    """`resolve_one` from an already computed automatic reading."""
    if state and state.get("user") and C.valid(state["user"].get("type")):
        u = state["user"]
        return {"type": u["type"], "label": C.LABELS[u["type"]], "basis": "user",
                "by": u.get("by"), "at": u.get("at"), "event_id": u.get("event_id"),
                "why": [f"corrected by {u.get('by')}"],
                "automatic": {k: auto[k] for k in ("type", "label", "basis")}}
    if state and state.get("model") and C.valid(state["model"].get("type")) and \
            auto["type"] == "other":
        m = state["model"]
        return {"type": m["type"], "label": C.LABELS[m["type"]], "basis": "model",
                "by": m.get("by"), "event_id": m.get("event_id"),
                "why": ["read by the local model (no rule matched)"],
                "automatic": {k: auto[k] for k in ("type", "label", "basis")}}
    return dict(auto)


def compute(store, memo: Optional[Dict] = None) -> Dict[str, Dict[str, Any]]:
    """The whole answer, from the store as it is now (no cache read or written). `memo=None`
    classifies every document afresh (the reference the memoized path must equal)."""
    try:
        folded = fold_events(_events(store))
    except Exception:  # noqa: BLE001
        folded = {}
    tabs = tables_by_doc(store)
    out: Dict[str, Dict[str, Any]] = {}
    for did, source, head in _heads(store):
        name = source or did
        t = tabs.get(did)
        auto = _classified(store, memo, name, head, t) if memo is not None else \
            C.classify(name, head, t)
        got = resolve_auto(folded.get(did), auto)
        got["has_tables"] = table_document(name, t)
        out[did] = got
    return out


def _hit(store, sig):
    with _LOCK:
        hit = getattr(store, "_doctypes_cache", None)
    if hit is not None and hit[0] == sig and sig != (-1, -1):
        return hit
    return None


def _build(store) -> Dict[str, Dict[str, Any]]:
    """One compute, keyed on the signature taken BEFORE it (later changes key a later one)."""
    sig = _sig(store)
    hit = _hit(store, sig)
    if hit is not None:
        return hit[1]
    import time as _t
    t0 = _t.monotonic()
    out = compute(store, _memo_of(store))
    try:
        from .. import enginelog
        enginelog.recompute("doctypes", _t.monotonic() - t0, "log_moved")
    except Exception:  # noqa: BLE001
        pass
    with _LOCK:
        try:
            store._doctypes_cache = (sig, out)
        except Exception:  # noqa: BLE001
            pass
    return out


def _bundle(store, stale_ok: bool = False) -> Dict[str, Dict[str, Any]]:
    """cg156: the types for every current document. Exact by default: a current cache is returned,
    else ONE compute runs (`lastgood.flight`: callers that missed together share it) and only the
    documents whose name, opening or tables changed are classified again. `stale_ok` (a desktop
    screen, never a writer): the last answer is returned while one background refresh runs, at most
    every `CG_LASTGOOD_MIN_INTERVAL_S`; never across a rewrite (redaction / purge)."""
    from .. import lastgood
    sig = _sig(store)
    hit = _hit(store, sig)
    if hit is not None:
        return hit[1]
    if stale_ok and lastgood.stale_allowed():
        with _LOCK:
            old = getattr(store, "_doctypes_cache", None)
        if old is not None and old[0] != (-1, -1) and \
                lastgood._rewrites(old[0]) == lastgood._rewrites(sig):
            lastgood.refresh_behind(store, "doctypes", lambda: _bundle(store),
                                    lambda: _hit(store, _sig(store)) is None)
            return old[1]
    return lastgood.flight(store, "doctypes", lambda: _build(store))


def types(store, stale_ok: bool = False) -> Dict[str, Dict[str, Any]]:
    """{doc_id: {type, label, basis, why, has_tables, …}} for every CURRENT document."""
    got = _bundle(store, stale_ok)
    earned = getattr(store, "_earned_kinds", None)
    if not earned:
        return got
    out = got
    for did, kind in earned.items():                 # cg332: a kind re-reading earned fills what no rule found
        t = got.get(did)
        if t and t.get("type") == "other" and t.get("basis") == "default" and C.valid(kind):
            if out is got:
                out = dict(got)
            out[did] = {**t, "type": kind, "label": C.LABELS[kind], "basis": "re-reading",
                        "why": ["re-reading found it, and the app's own checks agree"],
                        "automatic": {k: t.get(k) for k in ("type", "label", "basis")}}
    return out


def type_of(store, doc_id: str) -> Dict[str, Any]:
    got = types(store).get(doc_id)
    if got is not None:
        return got
    # a document not current yet (mid-ingest): classify it from what the store holds
    try:
        d = store.get_document(doc_id) or {}
    except Exception:  # noqa: BLE001
        d = {}
    tabs = tables_by_doc(store).get(doc_id)
    got = resolve_one(None, d.get("source") or doc_id, d.get("text"), tabs)
    got["has_tables"] = table_document(d.get("source") or doc_id, tabs)
    return got


def table_document(name: Optional[str], tables) -> bool:
    """Is this a SPREADSHEET with tables — a document whose tables are its content? (A PDF annual
    report has tables too, but its prose is read as usual.)"""
    return bool(tables) and C.extension(name) in C._SPREADSHEET


def search_only_docs(store, docs: List[Dict[str, Any]]) -> set:
    """doc_ids among `docs` (rows with doc_id/source/text) whose type in force routes SEARCH-ONLY
    (policy, terms, templates). Cheap and per call: only a person's corrections are read from the
    log and only these documents are classified (name, text and tables, exactly as `types`), so the linked-mention pass can ask it on every projection. Empty when typed routing
    is off (CG_DOCTYPES=off)."""
    from . import profiles as P
    from . import service as _svc
    if not docs or not _svc.enabled():
        return set()
    try:
        folded = fold_events(_events(store))
    except Exception:  # noqa: BLE001 - an unreadable log reads as "no corrections"
        folded = {}
    tabs = tables_by_doc(store)       # the SAME inputs `types()` classifies from (name, text, tables)
    out = set()
    for d in docs:
        did = d.get("doc_id")
        got = resolve_one(folded.get(did), d.get("source") or did, d.get("text"), tabs.get(did))
        if not P.route(got.get("type")).get("graph", True):
            out.add(did)
    return out
