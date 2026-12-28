"""Writing a table's figures and records (Graph Build 2.0, B3): the step after the expansion plan
(tabular/expand.py) has been filed and its entities have landed.

  * RECORDS go into one `table_records` event per document (tabular/records.py) — no subject needed.
  * OBSERVATIONS (observations/) need the entity they describe to exist: a named subject is looked
    up in the graph by name (type, then alias), the document's subject token `@SUBJECT` is the
    memory's confirmed subject (passed by the caller once the subject pass knows it). A figure whose
    subject is not (yet) a node is not written and is reported as `unresolved`; the same plan run
    again later (after the subject pass) writes it. Writing is idempotent: an observation already in
    the store (same content address) is not appended again.

  * A document's table figures are a SET, like its records: each write ends with a
    `table_figures` event naming the obs_ids the expansion stands behind now. Applying it retires
    (removes from the projection) every earlier table-expansion figure of that document outside the
    set — the old mapping's figures when the mapping changed (another measure, unit, scale or
    period), the old version's when a new version has no tables. A pure fold of the log: an
    observation event filed after the set re-enters (a mapping switched back), and replay ==
    incremental. A figure the write could not resolve a subject for THIS time (the ingest-time write
    knows no subject yet) keeps its row when the planned figure of its cell is unchanged.

Callers hold the store's write lock.
"""
from __future__ import annotations

import logging
from typing import Any, Callable, Dict, Iterable, List, Optional, Sequence, Tuple

from . import records as R

log = logging.getLogger(__name__)
EXTRACTOR = "table@expand1"
EXTRACTOR_PREFIX = "table@expand"
SET_KIND = "table_figures"
BATCH = 500
# a subject token naming "whatever of these the memory has"
ANY_UNIT_TYPES = ("business_unit", "organization", "product")


class NameIndex:
    """The live entities' names and identifier keys, read in ONE scan: a name lookup is then a set
    probe, not a scan of the entity table per name (the expansion asks about thousands of names
    per document). Valid for the projection head it was read at (`name_index` re-reads it when
    the head moves)."""

    def __init__(self, store):
        self.names: Dict[Tuple[str, str], str] = {}
        self.idents: set = set()
        with store._lock:
            for et, nm, eid in store._conn.execute(
                    "SELECT entity_type, lower(json_extract(properties,'$.name')), entity_id "
                    "FROM entity WHERE demoted=0 ORDER BY entity_id"):
                if nm and (et, nm) not in self.names:
                    self.names[(et, nm)] = eid
            for et, sid in store._conn.execute(
                    "SELECT entity_type, source_id FROM entity_identifier WHERE source!='merged_into'"):
                self.idents.add((et, sid))

    def has(self, store, etype: str, name: str) -> bool:
        return find_entity_id(store, etype, name, self) is not None


def _head(store) -> Any:
    try:
        with store._lock:
            r = store._conn.execute("SELECT last_materialized_event_id FROM projection_state "
                                    "WHERE id = 1").fetchone()
        return r[0] if r else None
    except Exception:  # noqa: BLE001
        return None


def name_index(store) -> Optional[NameIndex]:
    """The store's NameIndex at its current projection head (cached on the store)."""
    if not R.supported(store):
        return None
    head = _head(store)
    hit = getattr(store, "_cg_name_index", None)
    if hit is not None and head is not None and hit[0] == head:
        return hit[1]
    idx = NameIndex(store)
    try:
        store._cg_name_index = (head, idx)
    except Exception:  # noqa: BLE001
        pass
    return idx


def find_entity_id(store, etype: str, name: str, index: Optional[NameIndex] = None) -> Optional[str]:
    """The live entity of this type named `name` (case-folded; aliases and merges followed), or
    None. Not-demoted only. With an `index`, a name the index does not know (by name or by an
    identifier key) is answered without touching the store."""
    if not name or not hasattr(store, "query"):
        return None
    norm = store._normalize(name)
    if index is not None:
        hit = index.names.get((etype, name.casefold()))
        if hit:
            return hit
        if (etype, norm) not in index.idents and (etype, "name=" + norm) not in index.idents:
            return None
    else:
        rows = store.query(
            "SELECT entity_id FROM entity WHERE entity_type=? AND demoted=0 AND "
            "lower(json_extract(properties,'$.name'))=? LIMIT 1", (etype, name.casefold()))
        if rows:
            return rows[0]["entity_id"]
    try:
        eid = store.find_entity_id(etype, name)
    except Exception:  # noqa: BLE001 - a composite-identity type cannot be looked up by a bare name
        eid = None
    if eid:
        live = store.query("SELECT 1 FROM entity WHERE entity_id=? AND demoted=0", (eid,))
        return eid if live else None
    rows = store.query(
        "SELECT i.entity_id FROM entity_identifier i JOIN entity e ON e.entity_id=i.entity_id "
        "WHERE i.entity_type=? AND i.source_id IN (?, ?) AND i.source!='merged_into' AND e.demoted=0 "
        "LIMIT 1", (etype, norm, "name=" + norm))
    return rows[0]["entity_id"] if rows else None


def make_resolver(store, subject_id: Optional[str]) -> Callable[[Any], Optional[str]]:
    cache: Dict[Any, Optional[str]] = {}
    index = name_index(store)

    def resolve(token: Any) -> Optional[str]:
        key = token if isinstance(token, str) else tuple(token)
        if key in cache:
            return cache[key]
        if token == "@SUBJECT":
            out = subject_id
        else:
            etype, name = token
            if etype.endswith("?") or etype == "business_unit":
                # a segment is often first read as an organization (or a product) by the prose
                # extractor: its figures land on whichever the memory holds under that name
                kinds = [etype.rstrip("?")] + [t for t in ANY_UNIT_TYPES if t != etype.rstrip("?")]
                out = next((i for i in (find_entity_id(store, t, name, index) for t in kinds) if i), None)
            else:
                out = find_entity_id(store, etype, name, index)
        cache[key] = out
        return out
    return resolve


def _payload(ob: Dict[str, Any], sid: str, doc_id: str, version_id: Optional[str]) -> Dict[str, Any]:
    src: Dict[str, Any] = {"doc_id": doc_id, "cell": ob["cell"]}
    if version_id:
        src["document_version_id"] = version_id
    if ob.get("span"):
        src["char_start"], src["char_end"] = int(ob["span"][0]), int(ob["span"][1])
    p: Dict[str, Any] = {"subject_id": sid, "measure": ob["measure"], "period": ob["period"],
                         "basis": ob["basis"], "value": ob["value"], "source": src,
                         "extractor": EXTRACTOR,
                         "measure_label": ob.get("label") or ob["measure"]}
    if ob.get("unit"):
        p["unit"] = ob["unit"]
    if ob.get("scale"):
        p["scale"] = ob["scale"]
    if ob.get("part"):
        # one line of several that name the same subject (expand._row_figures): a sibling part
        p["part"] = f"{ob.get('sql_name') or ''}|{ob['part']}"
    return p


# ── the figure set of a document ────────────────────────────────────────────────────────────

def validate_set(payload: Any) -> None:
    if not isinstance(payload, dict) or not isinstance(payload.get("doc_id"), str) \
            or not payload["doc_id"].strip():
        raise ValueError("table_figures requires payload.doc_id")
    ids = payload.get("obs_ids")
    if not isinstance(ids, list) or not all(isinstance(i, str) and i for i in ids):
        raise ValueError("table_figures requires payload.obs_ids (a list of ids)")


def apply_set(conn, payload: Dict[str, Any], ctx: Optional[Dict[str, Any]] = None) -> int:
    """Retire the document's table-expansion figures outside `obs_ids`. Returns how many."""
    from ..observations import store as OT
    OT.ensure_schema(conn)
    keep = set(payload.get("obs_ids") or [])
    rows = conn.execute(
        "SELECT obs_id, subject_id, measure, period, basis FROM observation WHERE doc_id=? AND "
        "extractor LIKE ?", (payload["doc_id"], EXTRACTOR_PREFIX + "%")).fetchall()
    gone = [r for r in rows if r[0] not in keep]
    dirty = (ctx or {}).get("obs_dirty")
    for r in gone:
        conn.execute("DELETE FROM observation WHERE obs_id=?", (r[0],))
        conn.execute("UPDATE observation SET superseded_by=NULL WHERE superseded_by=?", (r[0],))
        if dirty is not None:
            dirty.add((r[1], r[2], r[3], r[4]))
    # the slots the removed rows left are resolved at the end of the batch (a replay resolves
    # every slot at its end)
    return len(gone)


def _validate_set(store, entity_type, entity_key, payload) -> None:
    validate_set(payload)


def _apply_set(store, cursor, ev, ctx) -> None:
    import sqlite3
    if not isinstance(cursor, sqlite3.Connection):
        return
    apply_set(cursor, ev["payload"], ctx)


def register_kind() -> None:
    from ..backends.kinds import KindHandler, register
    register(KindHandler(SET_KIND, _validate_set, is_marker=False, forces_full_replay=False,
                         materializes=True, apply=_apply_set))


def _would_retire(store, doc_id: str, keep: Iterable[str], protected: set) -> int:
    """How many of the document's table figures a set of `keep` would retire (no write)."""
    keep = set(keep)
    with store._lock:
        try:
            rows = store._conn.execute(
                "SELECT obs_id, cell, measure_raw, period_raw, scale, value FROM observation"
                " WHERE doc_id=? AND extractor LIKE ?", (doc_id, EXTRACTOR_PREFIX + "%")).fetchall()
        except Exception:  # noqa: BLE001 - no observation table yet
            return 0
    return sum(1 for r in rows if r[0] not in keep
               and (r[1], r[2], r[3], r[4], float(r[5])) not in protected)


def _write_set(store, doc_id: str, keep: Iterable[str], protected: set) -> Optional[int]:
    """Append the document's figure set when it retires something (the caller holds the lock)."""
    from ..observations import store as OT
    keep = set(keep)
    with store._lock:
        OT.ensure_schema(store._conn)
        rows = store._conn.execute(
            "SELECT obs_id, cell, measure_raw, period_raw, scale, value FROM observation"
            " WHERE doc_id=? AND extractor LIKE ?", (doc_id, EXTRACTOR_PREFIX + "%")).fetchall()
    for r in rows:
        if r[0] not in keep and (r[1], r[2], r[3], r[4], float(r[5])) in protected:
            keep.add(r[0])          # its subject is unresolved this time, its figure unchanged
    if all(r[0] in keep for r in rows):
        return None
    return store.append_events([{"kind": SET_KIND,
                                 "payload": {"doc_id": doc_id, "obs_ids": sorted(keep)}}])[0]


def write_observations(store, doc_id: str, version_id: Optional[str],
                       observations: Sequence[Dict[str, Any]], subject_id: Optional[str] = None,
                       materialize: bool = True, dry_run: bool = False) -> Dict[str, Any]:
    """Append the observations of one document whose subjects exist and that the store does not
    hold yet. `{"written", "present", "unresolved", "refused"}`. `dry_run`: write nothing; say what
    would be written (`written` counts them, `by_measure` splits them) and how many earlier table
    figures of the document the new set would retire (`would_retire`)."""
    from ..observations import events as E
    from ..observations import service as OS
    from ..observations import store as OT
    rep = {"written": 0, "present": 0, "unresolved": 0, "refused": 0, "retired_set": 0}
    if not OS.supported(store):
        return rep
    resolve = make_resolver(store, subject_id)
    doc_as_of = OS._doc_as_of(store, doc_id) if observations else None     # once per document
    evs: List[Dict[str, Any]] = []
    ids: List[str] = []
    seen: set = set()
    protected: set = set()
    for ob in observations:
        sid = resolve(ob["subject"])
        if not sid:
            rep["unresolved"] += 1
            sc = ob.get("scale")
            protected.add((ob["cell"], ob["measure"], ob["period"],
                           None if sc is None else str(sc), float(ob["value"])))
            continue
        try:
            basis = OS.choose_basis(ob["measure"], ob["period"], ob["basis"])
            p = _payload(ob, sid, doc_id, version_id)
            p["basis"] = basis
            if doc_as_of:
                p["doc_as_of"] = doc_as_of
            E.validate_payload(p)
        except ValueError:
            rep["refused"] += 1
            continue
        oid = OT.obs_id(p)
        if oid in seen:
            rep["present"] += 1
            continue
        seen.add(oid)
        ids.append(oid)
        evs.append({"kind": E.KIND, "payload": p})
    have: set = set()
    if ids:
        with store._lock:
            OT.ensure_schema(store._conn)
            for i in range(0, len(ids), 500):
                part = ids[i:i + 500]
                q = ",".join("?" for _ in part)
                have.update(r[0] for r in store._conn.execute(
                    f"SELECT obs_id FROM observation WHERE obs_id IN ({q})", part))
    fresh = [e for e, oid in zip(evs, ids) if oid not in have]
    rep["present"] += len(evs) - len(fresh)
    if dry_run:
        rep["written"] = len(fresh)
        by: Dict[str, int] = {}
        for e in fresh:
            m = e["payload"]["measure"]
            by[m] = by.get(m, 0) + 1
        rep["by_measure"] = dict(sorted(by.items()))
        rep["parts"] = sum(1 for e in fresh if e["payload"].get("part"))
        rep["would_retire"] = _would_retire(store, doc_id, ids, protected)
        return rep
    for i in range(0, len(fresh), BATCH):
        store.append_events(fresh[i:i + BATCH])
        rep["written"] += len(fresh[i:i + BATCH])
    if fresh:
        store.apply_incremental()    # the set below is judged against the projection
    if _write_set(store, doc_id, ids, protected) is not None:
        rep["retired_set"] = 1
        store.apply_incremental()
    return rep


def write_figures(store, doc_id: str, version_id: Optional[str], source: Optional[str],
                  plan: Dict[str, Any], subject_id: Optional[str] = None,
                  with_records: bool = True) -> Dict[str, Any]:
    """Records, then observations, of one document's expansion plan."""
    out: Dict[str, Any] = {}
    if with_records:
        payload = plan.get("records")
        if payload is None:
            payload = {"doc_id": doc_id, "extractor": "table@expand1", "tables": []}
        payload = {**payload, "document_version_id": version_id, "source": source}
        out["records_event"] = R.write_records(store, payload, materialize=False)
        out["records"] = sum(len(t.get("records") or []) for t in payload.get("tables") or [])
    out["observations"] = write_observations(store, doc_id, version_id, plan.get("observations") or [],
                                             subject_id=subject_id, materialize=False)
    if out.get("records_event"):
        store.apply_incremental()
    return out
