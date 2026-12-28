"""W3-12 — the provenance FIREWALL at the store level: query / distrust / purge by ORIGIN.

Every event is stamped with provenance (`_prov.actor` / `source_doc_id` / `schema_version`).
`entity_provenance` already folds that per entity; these tests pin the GRAPH-WIDE fold: the blast
radius of an origin, the reversible demotion built from it (reusing the pruning machinery), and the
destructive purge (reusing retract/redact, so tombstones + sync-durability come for free).

Both backends via the `log_store` conformance fixture.
"""
from datetime import datetime, timezone

import pytest

from canongraph import prune as P
from canongraph import provenance as PV

BAD = "buggy-connector"
GOOD = "alice"


def _company(name, actor=None, **prov):
    ev = {"kind": "entity", "entity_type": "company", "entity_key": name,
          "payload": {"properties": {"name": name}}, "confidence": 0.9}
    if actor is not None:
        ev["actor"] = actor
    ev.update(prov)
    return ev


def _seed(s):
    """Two origins writing into one memory: BAD contributes an entity, an edge and a document;
    GOOD contributes its own entity, the edge's other endpoint, and its own document."""
    s.append_events([
        _company("Acme", BAD, source_doc_id="import-7", schema_version="v1"),
        _company("Beta", GOOD, schema_version="v2"),
        {"kind": "entity", "entity_type": "sector", "entity_key": "Cyber",
         "payload": {"properties": {"name": "Cyber"}}, "actor": GOOD},
        {"kind": "relationship", "actor": BAD, "source_doc_id": "import-7",
         "payload": {"rel_key": "in_sector", "from_type": "company", "from_key": "Acme",
                     "to_type": "sector", "to_key": "Cyber"}},
        {"kind": "document", "actor": BAD, "source_doc_id": "import-7",
         "payload": {"doc_id": "d-bad", "text": "scraped by the buggy connector"}},
        {"kind": "document", "actor": GOOD,
         "payload": {"doc_id": "d-good", "text": "written by hand"}},
    ])
    s.replay()


def _keys(candidates):
    return {c.label() for c in candidates}


# ── 1. provenance_query: the blast radius of an origin (and NOTHING else) ────────────────────

def test_footprint_finds_exactly_the_facts_from_that_actor(log_store):
    _seed(log_store)
    fp = PV.origin_footprint(log_store, PV.origin_filter(actor=BAD))
    assert _keys(fp.entities) == {"company:name=acme"}
    assert _keys(fp.documents) == {"document:d-bad"}
    assert len(fp.relationships) == 1
    assert fp.relationships[0].rel_key == "in_sector"
    d = fp.to_dict()
    assert (d["entities"], d["relationships"], d["documents"]) == (1, 1, 1)
    assert d["matched_events"] == 3            # honest: one event per fact above
    assert d["filter"] == {"actor": BAD}


def test_footprint_excludes_the_other_origin(log_store):
    _seed(log_store)
    fp = PV.origin_footprint(log_store, PV.origin_filter(actor=GOOD))
    assert _keys(fp.entities) == {"company:name=beta", "sector:name=cyber"}
    assert _keys(fp.documents) == {"document:d-good"}
    assert fp.relationships == []


def test_footprint_by_source_doc_id_and_schema_version(log_store):
    _seed(log_store)
    assert PV.origin_footprint(
        log_store, PV.origin_filter(source_doc_id="import-7")).to_dict()["matched_events"] == 3
    v1 = PV.origin_footprint(log_store, PV.origin_filter(schema_version="v1"))
    assert _keys(v1.entities) == {"company:name=acme"}
    v2 = PV.origin_footprint(log_store, PV.origin_filter(schema_version="v2"))
    assert _keys(v2.entities) == {"company:name=beta"}


def test_footprint_ands_the_supplied_fields(log_store):
    _seed(log_store)
    # actor matches BAD's facts, schema_version matches GOOD's -> the AND is empty.
    fp = PV.origin_footprint(log_store, PV.origin_filter(actor=BAD, schema_version="v2"))
    assert fp.is_empty() and fp.to_dict()["matched_events"] == 0
    fp = PV.origin_footprint(log_store, PV.origin_filter(actor=BAD, schema_version="v1"))
    assert _keys(fp.entities) == {"company:name=acme"}


def test_empty_filter_is_refused(log_store):
    with pytest.raises(ValueError):
        PV.origin_filter()
    with pytest.raises(ValueError):
        PV.origin_filter(actor="  ")


def test_legacy_events_without_provenance_never_match(log_store):
    log_store.append_events([
        {"kind": "entity", "entity_type": "company", "entity_key": "Legacy",
         "payload": {"properties": {"name": "Legacy"}}}])   # no actor/_prov at all
    log_store.replay()
    for f in (PV.origin_filter(actor=BAD), PV.origin_filter(source_doc_id="import-7"),
              PV.origin_filter(schema_version="v1")):
        assert PV.origin_footprint(log_store, f).is_empty()


def test_footprint_is_honest_about_shared_facts_and_collateral_cascade(log_store):
    """A fact BOTH origins asserted is reported as shared, and the COLLATERAL a purge would take
    (a trusted origin's edge into a distrusted entity, which retract_entity cascades) is counted —
    the preview must not understate what acting on it would touch."""
    _seed(log_store)
    log_store.append_events([
        _company("Acme", GOOD),                          # GOOD re-asserts BAD's entity
        {"kind": "entity", "entity_type": "deal", "entity_key": "ProjectX", "actor": GOOD,
         "payload": {"properties": {"codename": "ProjectX"}}},
        {"kind": "relationship", "actor": GOOD,          # a TRUSTED edge into the distrusted entity
         "payload": {"rel_key": "targets", "from_type": "deal", "from_key": "ProjectX",
                     "to_type": "company", "to_key": "Acme"}},
    ])
    log_store.replay()
    fp = PV.origin_footprint(log_store, PV.origin_filter(actor=BAD))
    d = fp.to_dict()
    assert d["shared_with_other_origins"] == 1          # company:name=acme
    assert d["cascade_relationships"] == 1              # the TRUSTED edge, not BAD's own edge
    assert fp.entities[0].cascade_relationships == 2    # per-entity degree: both edges
    assert d["sample"] and len(d["sample"]) <= d["entities"] + d["relationships"] + d["documents"]


def test_sample_is_capped_but_counts_are_not(log_store):
    log_store.append_events([_company(f"C{i}", BAD) for i in range(12)])
    log_store.replay()
    d = PV.origin_footprint(log_store, PV.origin_filter(actor=BAD), sample_limit=3).to_dict()
    assert d["entities"] == 12 and len(d["sample"]) == 3 and d["sample_truncated"] is True


# ── 2. distrust: REVERSIBLE demotion, built from the existing pruning machinery ──────────────

def test_distrust_demotes_everything_from_the_origin_and_undoes(log_store):
    _seed(log_store)
    now = datetime.now(timezone.utc)
    fp = PV.origin_footprint(log_store, PV.origin_filter(actor=BAD))
    events = PV.distrust_events(log_store, fp, actor="user", now=now)
    assert len(events) == 3 and {e["kind"] for e in events} == {"demotion"}
    log_store.append_events(events)
    log_store.apply_incremental()

    demoted_ents = {e["natural_key"] for e in log_store.current_entities() if e["demoted"]}
    assert demoted_ents == {"name=acme"}
    assert [d["doc_id"] for d in log_store.current_documents() if d["demoted"]] == ["d-bad"]
    assert [r for r in log_store.current_relationships() if r["demoted"]]

    # UNDOABLE through the existing prune-undo path (no parallel mechanism).
    undo = P.build_undo_events(log_store, actor="user", now=now)
    assert len(undo) == 3
    log_store.append_events(undo)
    log_store.apply_incremental()
    assert not any(e["demoted"] for e in log_store.current_entities())
    assert not any(d["demoted"] for d in log_store.current_documents())
    assert not any(r["demoted"] for r in log_store.current_relationships())


def test_distrust_is_idempotent(log_store):
    _seed(log_store)
    now = datetime.now(timezone.utc)
    fp = PV.origin_footprint(log_store, PV.origin_filter(actor=BAD))
    log_store.append_events(PV.distrust_events(log_store, fp, actor="user", now=now))
    log_store.apply_incremental()
    # already demoted -> a second distrust of the same origin appends nothing (no log bloat)
    assert PV.distrust_events(log_store, fp, actor="user", now=now) == []


def test_distrust_markers_carry_no_undo_deadline(log_store):
    """Distrust is a JUDGEMENT about an origin, not an aging policy: its markers carry no
    undo_deadline, so `prune_undo` can always reverse it, and `prune_commit` (hard tier only)
    can never escalate it into a purge."""
    _seed(log_store)
    fp = PV.origin_footprint(log_store, PV.origin_filter(actor=BAD))
    for ev in PV.distrust_events(log_store, fp, actor="user", now=datetime.now(timezone.utc)):
        assert "undo_deadline" not in ev["payload"]
        assert ev["payload"]["tier"] == "soft"
        assert ev["payload"]["policy_id"] == PV.POLICY_ID


# ── 3. purge: DESTRUCTIVE, driving the existing retract/redact paths ─────────────────────────

def test_purge_physically_removes_the_origins_events_and_leaves_tombstones(log_store):
    _seed(log_store)
    fp = PV.origin_footprint(log_store, PV.origin_filter(actor=BAD))
    res = PV.purge_origin(log_store, fp, actor="user")
    log_store.replay()

    assert res["entities"] == 1 and res["documents"] == 1 and res["purged_events"] >= 3
    keys = {e["natural_key"] for e in log_store.current_entities()}
    assert "name=acme" not in keys and "name=beta" in keys      # only the origin's fact is gone
    assert [d["doc_id"] for d in log_store.current_documents()] == ["d-good"]
    assert log_store.current_relationships() == []

    kinds = [e["kind"] for e in log_store.read_events()]
    assert "retraction" in kinds and "redaction" in kinds       # contentless tombstone markers
    assert not any(e["kind"] == "entity" and "acme" in str(e["payload"]).lower()
                   for e in log_store.read_events())
    assert log_store.retracted_idem_keys()                      # hash-only tombstone set


def test_purged_fact_is_not_resurrected_by_reimporting_a_segment(log_store):
    """The `retracted_idem_keys` guarantee: a purge is durable across re-sync."""
    from canongraph import sync
    from canongraph.topology import load_topology
    topo = load_topology("topologies/buyout-pe.yaml")
    key = "team-shared-secret-key"
    _seed(log_store)
    seg = sync.build_segment(log_store, topo, actor="alice", key=key)   # BEFORE the purge

    fp = PV.origin_footprint(log_store, PV.origin_filter(actor=BAD))
    PV.purge_origin(log_store, fp, actor="user")
    log_store.replay()
    assert "name=acme" not in {e["natural_key"] for e in log_store.current_entities()}

    res = sync.import_segment(log_store, seg, key=key, topo=topo)
    log_store.replay()
    assert "name=acme" not in {e["natural_key"] for e in log_store.current_entities()}
    assert res["appended"] == 0     # every other fact was already present; the purged one is tombstoned


def test_purge_refuses_a_merge_winner_without_aborting_the_batch(log_store):
    """Reuses retract's v1 boundary: a merge WINNER is refused per-item and recorded, the rest of
    the origin is still purged (mirrors _prune_commit_apply's per-item refusal)."""
    _seed(log_store)
    log_store.append_events([
        _company("Acme Corp", BAD),
        {"kind": "merge", "payload": {"entity_type": "company", "loser_key": "Acme Corp",
                                      "winner_key": "Acme", "actor": "user"}}])
    log_store.replay()
    fp = PV.origin_footprint(log_store, PV.origin_filter(actor=BAD))
    res = PV.purge_origin(log_store, fp, actor="user")
    log_store.replay()
    assert res["refused"] and "acme" in str(res["refused"]).lower()
    assert [d["doc_id"] for d in log_store.current_documents()] == ["d-good"]   # batch continued
