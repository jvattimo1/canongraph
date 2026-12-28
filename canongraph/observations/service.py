"""Observations: what writers call to record a figure, and what readers (MCP, REST) call to ask.

Writers (table expansion, prose extraction) call `record_observation`; it validates, appends ONE
`observation` event and materializes it incrementally. Reads open a read-only handle, so they never
wait on a rebuild (cg38) and never write.
"""
from __future__ import annotations

import sqlite3
from contextlib import contextmanager
from typing import Any, Dict, Iterator, List, Optional

from . import events as E
from . import measures as MS
from . import periods as PD
from . import slot as SL
from . import store as T


def supported(store) -> bool:
    return isinstance(getattr(store, "_conn", None), sqlite3.Connection)


def build_event(subject_id: str, measure: str, period: str, basis: str, value, *,
                source: Dict[str, Any], unit=None, scale=None, currency=None, doc_as_of=None,
                extractor=None, trust=None, supersedes=None,
                measure_label=None, period_label=None, basis_label=None, part=None) -> Dict[str, Any]:
    payload = {"subject_id": subject_id, "measure": measure, "period": period, "basis": basis,
               "value": value, "source": dict(source) if isinstance(source, dict) else source}
    for k, v in (("unit", unit), ("scale", scale), ("currency", currency), ("doc_as_of", doc_as_of),
                 ("extractor", extractor), ("trust", trust), ("supersedes", supersedes),
                 ("measure_label", measure_label), ("period_label", period_label),
                 ("basis_label", basis_label), ("part", part)):
        if v is not None:
            payload[k] = v
    return {"kind": E.KIND, "payload": payload}


def _fy_start(store) -> int:
    """The memory's fiscal-year start month (1 when it cannot say; logged, never silent)."""
    try:
        from ..docdates import fold
        return int(fold.fiscal_setting(store).get("start_month") or 1)
    except Exception:  # noqa: BLE001 - normalising must never block a read
        import logging
        logging.getLogger(__name__).warning(
            "observations: could not read the fiscal-year setting; reading periods with a "
            "January year", exc_info=True)
        return 1


def _doc_as_of(store, doc_id: str) -> Optional[str]:
    """The document's date in force (A2 docdates) as an as-of string, or None (undated, or a
    store that cannot say)."""
    try:
        from ..docdates import fold
        return SL.as_of_text(fold.date_of(store, doc_id))
    except Exception:  # noqa: BLE001 - a lookup never blocks a write
        import logging
        logging.getLogger(__name__).warning("observations: could not read the date of %s",
                                            doc_id, exc_info=True)
        return None


def choose_basis(measure: str, period: str, basis: Optional[str]) -> str:
    """The slot's basis (one of `events.BASES` when it can be told). An explicit basis wins; when
    it is blank — or says only "adjusted / underlying", which qualifies the MEASURE — cue words
    in the period or measure text decide. An unrecognised basis is passed through unchanged (the
    event validator then refuses it). Needs no setting, so it is decided at write time."""
    b = PD.normalise_basis(basis)
    if b.basis:
        return b.basis
    raw = (basis or "").strip()
    if raw and not b.qualifiers:
        return basis                                     # unknown spelling: let validation speak
    cue = PD.normalise_basis(period, measure).basis
    if cue:
        return cue
    if raw:
        raise ValueError(f"basis {basis!r} is a measure qualifier (adjusted), not a basis: give "
                         f"the basis too (one of {E.BASES}), or a cue word in the period")
    return ""


def _query_forms(raw: Optional[str], norm: str):
    """What a read matches on: the normalised form, plus the raw spelling."""
    raw = (raw or "").strip()
    if not raw:
        return None
    return sorted({norm, raw}) if norm else raw


def record_observation(store, subject_id: str, measure: str, period: str, basis: str, value, *,
                       source: Dict[str, Any], materialize: bool = True, **fields) -> int:
    """Append one observation event (validated) and, unless `materialize=False` (a caller batching
    several writes), apply it incrementally. Returns the event id. The caller holds the write
    lock, as every ingest path does.

    The event keeps measure / period AS GIVEN (the projection derives the canonical slot from
    them under the settings in force, `slot.py`, and re-derives when a setting changes) and the
    basis as one of `events.BASES` (`choose_basis`; the basis as given is kept in `basis_label`
    unless the caller passes a label). `doc_as_of`: the document's date; when the writer omits
    it, the document's date in force (A2 docdates) is looked up and recorded. Either way the
    projection anchors relative periods ("LTM", "next quarter") to the document's CURRENT date,
    so a later re-dating moves them; only a genuinely undated document leaves them unanchored."""
    chosen = choose_basis(measure, period, basis)
    if fields.get("doc_as_of") is None and isinstance(source, dict) and source.get("doc_id"):
        found = _doc_as_of(store, source["doc_id"])
        if found:
            fields["doc_as_of"] = found
    if fields.get("basis_label") is None and isinstance(basis, str) and basis.strip() \
            and basis != chosen:
        fields["basis_label"] = basis
    ev = build_event(subject_id, measure, period, chosen, value, source=source, **fields)
    event_id = store.append_events([ev])[0]
    if materialize:
        store.apply_incremental()
    return event_id


@contextmanager
def _reader(store) -> Iterator[sqlite3.Connection]:
    from ..tabular.service import plain_conn
    with plain_conn(store) as conn:
        yield conn


def _resolve_subject(conn, subject: str) -> Dict[str, Any]:
    """An entity id, or a name/key matching exactly one entity (case-insensitive)."""
    s = (subject or "").strip()
    if not s:
        return {"error": "subject is required", "code": "invalid_request"}
    try:
        s = T.follow_merged(conn, s)        # a merged-away id names the entity that absorbed it
        if conn.execute("SELECT 1 FROM entity WHERE entity_id=?", (s,)).fetchone() or \
                conn.execute("SELECT 1 FROM observation WHERE subject_id=? LIMIT 1", (s,)).fetchone():
            return {"subject_id": s}
        found = conn.execute("SELECT entity_id, entity_type, COALESCE(json_extract(properties, '$.name'), "
                             "natural_key) FROM entity WHERE lower(natural_key)=lower(?) "
                             "OR lower(json_extract(properties, '$.name'))=lower(?) LIMIT 6",
                             (s, s)).fetchall()
    except sqlite3.OperationalError:
        found = []
    if len(found) == 1:
        return {"subject_id": found[0][0]}
    if found:
        return {"error": f"{s!r} names several entities; pass an entity id",
                "code": "ambiguous", "candidates": [
                    {"entity_id": r[0], "entity_type": r[1], "name": r[2]} for r in found]}
    return {"error": f"no entity or observation subject {s!r}", "code": "not_found"}


def _cite(r: Dict[str, Any]) -> Dict[str, Any]:
    c = {"doc_id": r["doc_id"]}
    for k in ("document_version_id", "chunk_id", "cell", "char_start", "char_end", "quote"):
        if r.get(k) is not None:
            c[k] = r[k]
    return c


def _shape(r: Dict[str, Any]) -> Dict[str, Any]:
    out = {k: r[k] for k in ("obs_id", "measure", "period", "basis", "value", "unit", "scale",
                             "currency", "doc_as_of", "extractor", "trust", "part")
           if r.get(k) is not None}
    out["citation"] = _cite(r)
    if SL.is_unanchored(r.get("period"), r.get("period_rel")):
        out["unanchored"] = True            # a relative period its undated document cannot anchor
    if r.get("superseded_by"):
        out["superseded_by"] = r["superseded_by"]
    return out


def _read(store, subject, fn):
    if not supported(store):
        return {"error": "observations need the embedded (SQLite) backend",
                "code": "unsupported_backend"}
    try:
        with _reader(store) as conn:
            res = _resolve_subject(conn, subject)
            if "error" in res:
                return res
            return fn(conn, res["subject_id"])
    except sqlite3.OperationalError as e:
        if "no such table" in str(e):
            return {"error": f"no observations for {subject!r}", "code": "not_found"}
        raise


def _norm_query(store, conn, measure, period, basis, include_children=False):
    """A read accepts any phrasing: it is normalised like a write, under the fiscal start the
    stored rows were derived under. Returns (measures, periods, period_rel, bases, canonical
    measure, canonical period)."""
    fy = T.state_fy(conn) or _fy_start(store)
    bb = PD.normalise_basis(basis).basis if (basis or "").strip() else \
        PD.normalise_basis(period, measure).basis            # "ARR FY25 budget": the cue filters
    m = MS.normalise_measure(measure, basis=bb if (basis or "").strip() else None).measure \
        if (measure or "").strip() else ""
    pp = PD.normalise_period(period, fy) if (period or "").strip() else None
    p = pp.period if pp else ""
    rel = pp.relative if pp is not None and pp.kind in ("unanchored", "relative") else None
    ms = _query_forms(measure, m)
    if include_children and m:
        kids = MS.children(m)
        if kids:
            ms = sorted(set([ms] if isinstance(ms, str) else ms or []) | set(kids))
    bs = (_query_forms(basis, bb) if (basis or "").strip() else bb) if bb else (basis or None)
    return ms, _query_forms(period, p), rel, bs, m, p


def observations(store, subject: str, measure: Optional[str] = None, period: Optional[str] = None,
                 basis: Optional[str] = None, include_history: bool = False,
                 limit: int = 200, include_children: bool = False) -> Dict[str, Any]:
    """The figures recorded on `subject`: current values by default, `include_history` adds the
    rows later sources retired (each names `superseded_by`). Every value carries its citation.
    `include_children`: a parent measure ("users") also returns its family (MAU, DAU, seats...),
    each in its own slot. A relative period ("LTM") matches every row read from that phrase,
    anchored or not."""
    limit = max(1, min(int(limit or 200), 1000))

    def run(conn, sid):
        m, p, rel, b, _cm, _cp = _norm_query(store, conn, measure, period, basis, include_children)
        rows = T.rows(conn, sid, m, p, b, include_history, limit, period_rel=rel)
        return {"subject_id": sid, "count": len(rows), "observations": [_shape(r) for r in rows]}
    return _read(store, subject, run)


def observation_at(store, subject: str, measure: str, period: str,
                   basis: Optional[str] = None) -> Dict[str, Any]:
    """One measure at one period, per basis. A slot with two live, differing values is a conflict:
    both are returned, none is picked. A relative period ("LTM") returns one slot per period it
    was anchored to (each names its `period`)."""
    if not (measure or "").strip() or not (period or "").strip():
        return {"error": "measure and period are required", "code": "invalid_request"}

    def run(conn, sid):
        m, p, rel, b, canon_m, canon_p = _norm_query(store, conn, measure, period, basis)
        rows = T.rows(conn, sid, m, p, b, False, 1000, period_rel=rel)
        slots: Dict[tuple, List[Dict[str, Any]]] = {}
        for r in rows:
            slots.setdefault((r["period"], r["basis"]), []).append(r)
        out = []
        for (per, bs), rs in slots.items():
            # the sibling lines of one source are one reading (store.readings): their sum for an
            # additive measure, never a conflict among themselves
            rd = T.readings(rs)
            vals = {g["value"] for g in rd if g["value"] is not None}
            slot = {"basis": bs, "period": per, "observations": [_shape(r) for r in rs],
                    "conflict": len(vals) > 1}
            if not slot["conflict"]:
                if vals:
                    slot["value"] = next(iter(vals))
                if any(g["parts"] for g in rd):
                    slot["parts"] = sum(len(g["rows"]) for g in rd if g["parts"])
            out.append(slot)
        res = {"subject_id": sid, "measure": canon_m, "period": canon_p, "slots": out,
               "found": bool(out)}
        if (measure, period) != (canon_m, canon_p):
            res["asked"] = {"measure": measure, "period": period}
        return res
    return _read(store, subject, run)
