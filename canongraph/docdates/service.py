"""Document dates on the engine's surfaces: the ingest event, a person's correction, and the
read annotations (documents, passages, entity facts, answers). Small hooks — server.py calls in.
"""
from __future__ import annotations

from datetime import datetime, timezone
from typing import Any, Dict, Iterable, List, Optional

from . import fiscal as FY, fold as F, meta as M, parse as P, resolve as R, staleness as ST
from .events import KIND

_LITE = ("label", "display", "precision", "basis")


def ingest_event(doc_id: str, text: str, source: Optional[str],
                 document_version_id: Optional[str],
                 file_meta: Optional[Dict[str, str]] = None) -> Dict[str, Any]:
    """The `document_dated` event for one ingested version: what the resolver decided from the
    text, the source name and (for a file) its own metadata — recorded so replay never needs the
    bytes again."""
    got = R.resolve(text or "", source or doc_id, file_meta)
    # cg27: the fiscal year the text states (or null) — the memory's inferred fiscal-year start
    # is folded from these (docdates.fiscal); the date itself is recorded under the calendar
    # reading and re-mapped on read (docdates.fold).
    payload: Dict[str, Any] = {"doc_id": doc_id, "actor": "resolver", "date": got,
                               "fiscal_year": FY.infer(text or "")}
    if document_version_id:
        payload["document_version_id"] = document_version_id
    ms = M.summary(file_meta)
    if ms:
        payload["meta"] = ms
    return {"kind": KIND, "actor": "resolver", "source": source, "payload": payload}


def correction_event(doc_id: str, actor: str, date_text: Optional[str] = None,
                     revert: bool = False, fy_start: int = 1) -> Dict[str, Any]:
    """A person's correction (or revert). ValueError when `date_text` holds no readable date.
    A fiscal label is read under the memory's fiscal-year start in force (`fy_start`) and is
    recorded as the interval the person saw: it is never re-mapped by a later setting change."""
    at = datetime.now(timezone.utc).isoformat()
    if revert:
        return {"kind": KIND, "actor": actor,
                "payload": {"doc_id": doc_id, "actor": actor, "revert": True, "at": at}}
    d = P.parse_one(date_text or "", fy_start=fy_start)
    if d is None:
        raise ValueError(f"could not read a date in {str(date_text or '')[:60]!r} — try "
                         f"'Feb 2021', '2021-02-15', 'Q3 2025' or 'FY2025-26'")
    date = {**{k: v for k, v in P.public(d).items() if k != "fiscal_src"}, "basis": "user",
            "evidence": str(date_text)[:60]}
    return {"kind": KIND, "actor": actor,
            "payload": {"doc_id": doc_id, "actor": actor, "date": date, "at": at}}


# ── read annotations ────────────────────────────────────────────────────────────────────────

def full(d: Optional[Dict]) -> Optional[Dict[str, Any]]:
    """The served shape of a document's date (the Library / document detail)."""
    if not d:
        return None
    out = {k: v for k, v in d.items() if k not in ("resolver", "event_id", "fiscal_src",
                                             "fiscal_labels")}
    out["basis_text"] = R.BASIS_TEXT.get(d.get("basis"), d.get("basis"))
    out["explain"] = R.explain(d)
    return out


def lite(d: Optional[Dict]) -> Optional[Dict[str, Any]]:
    if not d:
        return None
    return {k: d[k] for k in _LITE if d.get(k) is not None}


class View:
    """Dates + older badges for one store, computed once per read."""

    def __init__(self, store):
        self.store = store
        self.dates = F.dates(store)
        self._badges = None

    @property
    def badges(self) -> Dict[str, Dict[str, Any]]:
        if self._badges is None:
            try:
                self._badges = self._cached_badges()
            except Exception:  # noqa: BLE001 - a badge is information; never fail a read on it
                self._badges = {}
        return self._badges

    def _cached_badges(self) -> Dict[str, Dict[str, Any]]:
        """cg38: the badges for one (dates, mention table) state, remembered on the store. Building
        them reads every document's mentions (1.2 s on a 320-document memory) and ran on every
        dossier and library read; they change only when a document or its dates do, or a mention is
        added or removed."""
        key = None
        try:
            n = self.store.query("SELECT COUNT(*) AS n FROM mention")[0]["n"]
            key = (F._dates_sig(self.store), int(n))
        except Exception:  # noqa: BLE001 - no mention table: not remembered
            key = None
        hit = getattr(self.store, "_docdates_badges", None)
        if key is not None and hit is not None and hit[0] == key:
            return hit[1]
        out = ST.badges(self.store, self.dates)
        if key is not None:
            try:
                self.store._docdates_badges = (key, out)
            except Exception:  # noqa: BLE001
                pass
        return out

    def date(self, doc_id: Optional[str]) -> Optional[Dict]:
        return self.dates.get(doc_id) if doc_id else None

    def older(self, doc_id: Optional[str]) -> Optional[Dict]:
        return self.badges.get(doc_id) if doc_id else None

    def older_sentence(self, doc_id: Optional[str]) -> Optional[str]:
        b = self.older(doc_id)
        return b.get("sentence") if b else None

    def counts(self) -> Dict[str, int]:
        dated = sum(1 for v in self.dates.values() if v)
        return {"dated": dated, "undated": len(self.dates) - dated, "older": len(self.badges)}


def view(store) -> View:
    return View(store)


def annotate_documents(store, rows: List[Dict]) -> Dict[str, int]:
    """Library rows: `as_of` + `older` on each; returns the memory-wide counts."""
    v = view(store)
    for r in rows:
        r["as_of"] = full(v.date(r.get("doc_id")))
        b = v.older(r.get("doc_id"))
        r["older"] = dict(b) if b else None
    return v.counts()


def annotate_document(store, doc: Dict) -> None:
    v = view(store)
    doc["as_of"] = full(v.date(doc.get("doc_id")))
    b = v.older(doc.get("doc_id"))
    doc["older"] = dict(b) if b else None


def annotate_passages(store, passages: Iterable[Dict]) -> None:
    v = view(store)
    for p in passages:
        did = p.get("doc_id")
        p["as_of"] = lite(v.date(did))
        p["older"] = v.older_sentence(did)


def annotate_entity(store, out: Dict) -> None:
    """describe_entity: `as_of` per document, per evidence quote, per property value (its newest
    source), per history entry; `ended` per relationship neighbour stated as over."""
    if not out.get("found"):
        return
    v = view(store)
    for d in out.get("documents") or []:
        d["as_of"] = lite(v.date(d.get("doc_id")))
        d["older"] = v.older_sentence(d.get("doc_id"))
    for e in out.get("evidence") or []:
        e["as_of"] = lite(v.date(e.get("doc_id")))
        e["older"] = v.older_sentence(e.get("doc_id"))
    srcs = _property_sources(store, out)
    names = {}
    for k, row in (out.get("property_trust") or {}).items():
        docs = srcs.get(k) or []
        dated = [(F.sort_key(v.date(d)), d) for d in docs if v.date(d)]
        row["as_of"] = lite(v.date(max(dated)[1])) if dated else None
        if docs and not names:
            try:                    # ids and sources only — never every document's body
                names = {r["doc_id"]: r.get("source")
                         for r in store.query("SELECT doc_id, source FROM document")}
            except Exception:  # noqa: BLE001
                names = {d["doc_id"]: d.get("source") for d in (store.current_documents() or [])}
        row["sources_as_of"] = [{"doc_id": d, "source": names.get(d, d),
                                 "display": (v.date(d) or {}).get("display")} for d in docs]
    for k, hist in (out.get("property_history") or {}).items():
        for h in hist:
            dated = [(F.sort_key(v.date(d)), d) for d in (h.get("doc_ids") or []) if v.date(d)]
            h["as_of"] = lite(v.date(max(dated)[1])) if dated else None


def _property_sources(store, out: Dict) -> Dict[str, List[str]]:
    """{prop: [doc_id]} — the documents that state each CURRENT property value."""
    try:
        from ..autonomy import trust as _t
        ti = _t.index(store)
    except Exception:  # noqa: BLE001
        return {}
    eid = out.get("entity_id")
    res: Dict[str, List[str]] = {}
    for k, val in (out.get("properties") or {}).items():
        if k == "name":
            continue
        docs = []
        for s in ti.value_sources(eid, k, val):
            for d in s.get("doc_ids") or []:
                if d not in docs:
                    docs.append(d)
        res[k] = docs
    return res
