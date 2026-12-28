"""Rebuild graph: re-run extraction over an EXISTING memory with the current engine (CG 2.4).

WHY. A memory built by an older extractor keeps what that extractor made: the table rows read as
prose, the lone junk nodes, the missing edges. New documents benefit from the table mapper, the
prose patterns and node admission; old ones do not until they are read again. `canongraph
rebuild` re-derives PROJECTIONS from the log — it never re-reads a document (replay never re-runs
an extractor), so it cannot help. This is the other rebuild: re-read every document.

WHAT IT DOES, all as events:

  1. START — every current document is queued for extraction again (the ordinary background
     job). Its findings are PROPOSED like any extraction's: a finding the memory already holds
     dedupes onto its proposal (and is recorded as re-found), a finding a person REJECTED stays
     rejected, a new one is filed and goes through the autonomy policy (tentative facts, an
     activity entry per document, each undoable).
  2. RECONCILE — once those jobs are done: every ENGINE-written fact (trust `tentative` or `auto`,
     from the bundled extractor, the table mapper or the prose patterns) that the current engine
     did NOT find again is SET ASIDE with the reversible `demotion` marker (actor
     `policy:rebuild`). It stays in the log, in search and in its document's mentions; it leaves
     the graph view. A node is set aside only when nothing re-found it and nothing protects it.
  3. ADMISSION — the salience pass (canongraph/admission.py) runs over the rebuilt graph.

NEVER TOUCHED: anything a person confirmed (a review accept, a right spot-check, a `confirm`
verification) or wrote, anything an agent wrote directly (an
`entity`/`relationship` event with no proposal behind it — including table `dataset` nodes and
manual edits), and any node or edge a confirmed fact names. The reconcile step is ONE activity entry
("Rebuild set aside 1,204 facts the current extraction no longer finds · Undo"); undo promotes them
back exactly.

The rebuild's own bookkeeping (which documents, from which log position) is machine-local job
state in `extraction_jobs.sqlite`, like the extraction queue itself — not a fact about the world.
"""
from __future__ import annotations

import json
from typing import Any, Dict, List, Optional, Set, Tuple

ACTOR = "policy:rebuild"
ENGINE_EXTRACTORS = ("gliner2", "table", "pattern")


def _events_after(store, kinds: Tuple[str, ...], after: int) -> List[Dict[str, Any]]:
    marks = ",".join("?" for _ in kinds)
    rows = store.query(f"SELECT event_id, kind, entity_type, entity_key, payload FROM event_log "
                       f"WHERE kind IN ({marks}) AND event_id > ? ORDER BY event_id",
                       (*kinds, int(after)))
    for r in rows:
        if isinstance(r.get("payload"), str):
            r["payload"] = json.loads(r["payload"])
    # historical type / relationship names -> current ones, exactly as replay reads them
    from .admission import translated
    return translated(store, rows)


def _finding_docs(p: Dict[str, Any]) -> Set[str]:
    docs = {e.get("doc_id") for e in (p.get("evidence") or []) if isinstance(e, dict)}
    docs.update(e.get("doc_id") for e in (p.get("sightings") or []) if isinstance(e, dict))
    return {d for d in docs if d}


def plan(store, started_event_id: int,
         unread_docs: Optional[Set[str]] = None) -> Dict[str, Any]:
    """What reconciling a rebuild that started at `started_event_id` sets aside. Mutates nothing.

    `unread_docs` (cg169): documents the rebuild did not read in full (closed as read in part,
    failed, skipped). A finding with any evidence in one of them is KEPT, not set aside: the
    rebuild cannot tell "no longer found" from "never re-read". (Chosen over re-reading the whole
    file first, which could loop on a file that keeps stopping the reader and costs a whole
    second read; the person's "Read it again" and the next rebuild are the way to settle them.)

    `{entities: [entity rows], relationships: [relationship rows], refound, stale, protected,
    kept_unread}`."""
    from .autonomy import logfold
    from .autonomy.features import extractor_of
    from .autonomy.trust import resolution_trust
    fold = logfold.cached(store)
    refound: Set[str] = set()
    for ev in _events_after(store, ("proposal_created", "finding_sighted"), started_event_id):
        pid = (ev.get("payload") or {}).get("proposal_id")
        if pid:
            refound.add(pid)

    def ent_id(etype, key):
        try:
            return store.find_endpoint_id(etype, key)
        except Exception:  # noqa: BLE001 - composite identity / retired type: not ours to judge
            return None

    keep_e: Set[str] = set()
    keep_r: Set[Tuple[str, str, str]] = set()
    stale_e: Set[str] = set()
    stale_r: Set[Tuple[str, str, str]] = set()
    n_stale = 0
    n_kept_unread = 0
    unread = set(unread_docs or ())
    try:
        from .schema_log import plan_for
        rp = plan_for(store)
        rp = None if rp.trivial else rp
    except Exception:  # noqa: BLE001
        rp = None
    for pid, res in fold.resolutions.items():
        if res.get("status") != "accepted":
            continue
        p = fold.proposals.get(pid) or {}
        ch = res.get("applied_change") or p.get("change") or {}
        if rp is not None:          # the names it was accepted under -> the current ones
            ch = rp.translate_change(ch, rp._segment(res.get("event_id")))
        kind = ch.get("kind")
        if kind not in ("entity", "relationship"):
            continue
        trust = resolution_trust(fold, pid)
        engine = extractor_of(p) in ENGINE_EXTRACTORS and trust in ("tentative", "auto")
        stale = engine and pid not in refound
        if stale and unread and (_finding_docs(p) & unread):
            stale = False                       # cg169: its document was not read in full
            n_kept_unread += 1
        if kind == "entity":
            eid = ent_id(ch.get("entity_type"), ch.get("entity_key")
                         or (ch.get("properties") or {}).get("name"))
            if eid:
                (stale_e if stale else keep_e).add(eid)
        else:
            a = ent_id(ch.get("from_type"), ch.get("from_key"))
            b = ent_id(ch.get("to_type"), ch.get("to_key"))
            if a and b:
                k = (ch.get("rel_key"), a, b)
                (stale_r if stale else keep_r).add(k)
                if not stale:
                    keep_e.update((a, b))       # an edge that stands keeps both its ends
        n_stale += int(stale)
    # Direct writes (an agent's, a person's edit, a table's dataset node): an entity or
    # relationship event no proposal decision appended is never set aside.
    paired = {fe.get("event_id") for fe in fold.fact_for.values()}
    for ev in _events_after(store, ("entity", "relationship"), 0):
        if ev["event_id"] in paired:
            continue
        pl = ev.get("payload") or {}
        if ev["kind"] == "entity":
            eid = ent_id(ev.get("entity_type"), ev.get("entity_key"))
            if eid:
                keep_e.add(eid)
        else:
            a = ent_id(pl.get("from_type"), pl.get("from_key"))
            b = ent_id(pl.get("to_type"), pl.get("to_key"))
            if a and b:
                keep_r.add((pl.get("rel_key"), a, b))
                keep_e.update((a, b))
    # A fact a person VOUCHED for (`confirm` -> a `verification` marker, latest wins) is kept.
    from .admission import marker_key
    vouched: Dict[Tuple, bool] = {}
    for ev in _events_after(store, ("verification",), 0):
        pl = ev.get("payload") or {}
        k = marker_key(pl.get("target") or {})
        if k is not None:
            vouched[k] = bool(pl.get("verified", True))
    vouched_keys = {k for k, v in vouched.items() if v}
    by_id = {r["entity_id"]: r for r in store.query("SELECT entity_id, entity_type, natural_key "
                                                    "FROM entity")}
    for eid, r in by_id.items():
        if (r["entity_type"], str(r["natural_key"])) in vouched_keys:
            keep_e.add(eid)
    drop_e = stale_e - keep_e
    drop_r = {k for k in stale_r - keep_r}
    ents = [r for r in store.query("SELECT entity_id, entity_type, natural_key, demoted "
                                   "FROM entity") if r["entity_id"] in drop_e and not r["demoted"]]
    rels = []
    for r in store.query("SELECT rel_key, from_entity_id, to_entity_id, demoted FROM relationship"):
        k = (r["rel_key"], r["from_entity_id"], r["to_entity_id"])
        if r["demoted"]:
            continue
        # an edge is set aside when it is stale itself, or when an end is set aside
        if k in drop_r or r["from_entity_id"] in drop_e or r["to_entity_id"] in drop_e:
            if k in keep_r:
                continue
            f, t = by_id.get(r["from_entity_id"]), by_id.get(r["to_entity_id"])
            if f and t and ("rel", r["rel_key"], f["entity_type"], str(f["natural_key"]),
                            t["entity_type"], str(t["natural_key"])) not in vouched_keys:
                rels.append({"rel_key": r["rel_key"], "from": f, "to": t})
    return {"entities": ents, "relationships": rels, "refound": len(refound),
            "stale_findings": n_stale, "protected_entities": len(stale_e & keep_e),
            "kept_unread": n_kept_unread}


def events(plan_: Dict[str, Any], group: str, at: str) -> List[Dict[str, Any]]:
    out = []
    why = "the current extraction no longer finds it (rebuild graph)"
    for e in plan_.get("entities") or []:
        out.append({"kind": "demotion", "actor": ACTOR, "payload": {
            "target": {"type": "entity", "entity_type": e["entity_type"], "key": e["natural_key"],
                       "natural_key": e["natural_key"]},
            "actor": ACTOR, "activity": group, "reason": why, "at": at}})
    for r in plan_.get("relationships") or []:
        f, t = r["from"], r["to"]
        out.append({"kind": "demotion", "actor": ACTOR, "payload": {
            "target": {"type": "relationship", "rel_key": r["rel_key"],
                       "from_type": f["entity_type"], "from_key": f["natural_key"],
                       "from_natural_key": f["natural_key"], "to_type": t["entity_type"],
                       "to_key": t["natural_key"], "to_natural_key": t["natural_key"]},
            "actor": ACTOR, "activity": group, "reason": why, "at": at}})
    return out
