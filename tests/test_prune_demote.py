"""P1 — reversible demote core: demotion/promotion markers + the materialized `demoted` column.

Both-backend (postgres+sqlite via `log_store`) tests for Fable #20: event-kind validation, the
four materialization arms (replay + incremental, ×2 backends), demote/promote round-trip,
replay==incremental equivalence, cold-rebuild survival, Fix A (re-ingest never un-demotes),
identity invariance, and the has_marker=False invariant that keeps demote off the full-rebuild path.
"""
import pytest

from canongraph.backends.log_base import SCHEMA_VERSION


def _dk(store, etype, prop, val):
    return store.derive_key(etype, {prop: val})


def _ent(etype, key, props):
    return {"kind": "entity", "entity_type": etype, "entity_key": key,
            "payload": {"properties": props}}


def _demote(store, target, actor="pruner"):
    store.append_events([{"kind": "demotion", "payload": {"target": target, "actor": actor}}])


def _promote(store, target, actor="pruner"):
    store.append_events([{"kind": "promotion", "payload": {"target": target, "actor": actor}}])


def _demoted_entity(store, etype, nk):
    e = next(e for e in store.current_entities()
             if e["entity_type"] == etype and e["natural_key"] == nk)
    return bool(e["demoted"])


ACME = {"type": "entity", "entity_type": "company", "key": "Acme"}


# ── migration + validation ──────────────────────────────────────────────────────────────────────
def test_migration_v5_adds_demoted_column(log_store):
    assert SCHEMA_VERSION >= 5
    log_store.append_events([_ent("company", "Acme", {"name": "Acme"})])
    log_store.apply_incremental()
    e = log_store.current_entities()[0]
    assert "demoted" in e and bool(e["demoted"]) is False   # default not-demoted


def test_demotion_promotion_validation(log_store):
    log_store.append_events([{"kind": "demotion",
                              "payload": {"target": {"type": "document", "doc_id": "x"},
                                          "actor": "p"}}])                       # valid
    with pytest.raises(ValueError):                                              # missing actor
        log_store.append_events([{"kind": "demotion",
                                  "payload": {"target": {"type": "document", "doc_id": "x"}}}])
    with pytest.raises(ValueError):                                              # bad target type
        log_store.append_events([{"kind": "promotion",
                                  "payload": {"target": {"type": "bogus"}, "actor": "p"}}])
    with pytest.raises(ValueError):                                              # missing target
        log_store.append_events([{"kind": "demotion", "payload": {"actor": "p"}}])


# ── demote / promote round-trip + equivalence ────────────────────────────────────────────────────
def test_demote_promote_roundtrip(log_store):
    log_store.append_events([_ent("company", "Acme", {"name": "Acme"})])
    log_store.apply_incremental()
    nk = _dk(log_store, "company", "name", "Acme")
    assert _demoted_entity(log_store, "company", nk) is False
    _demote(log_store, ACME)
    log_store.apply_incremental()
    assert _demoted_entity(log_store, "company", nk) is True
    _promote(log_store, ACME)
    log_store.apply_incremental()
    assert _demoted_entity(log_store, "company", nk) is False   # last-wins reverts


def test_replay_equals_incremental(log_store):
    log_store.append_events([_ent("company", "Acme", {"name": "Acme"}),
                             _ent("company", "Beta", {"name": "Beta"})])
    log_store.apply_incremental()
    _demote(log_store, ACME)
    log_store.apply_incremental()
    inc = {(e["entity_type"], e["natural_key"]): bool(e["demoted"])
           for e in log_store.current_entities()}
    log_store.replay()                                          # cold full rebuild from the log
    full = {(e["entity_type"], e["natural_key"]): bool(e["demoted"])
            for e in log_store.current_entities()}
    assert inc == full
    nk = _dk(log_store, "company", "name", "Acme")
    assert full[("company", nk)] is True and full[("company", _dk(log_store, "company", "name", "Beta"))] is False


def test_demotion_survives_cold_rebuild(log_store):
    log_store.append_events([_ent("company", "Acme", {"name": "Acme"})])
    _demote(log_store, ACME)
    log_store.replay()                                          # derive demoted purely from markers
    assert _demoted_entity(log_store, "company", _dk(log_store, "company", "name", "Acme")) is True


def test_reingest_does_not_undemote(log_store):
    log_store.append_events([_ent("company", "Acme", {"name": "Acme", "hq": "Boston"})])
    log_store.apply_incremental()
    _demote(log_store, ACME)
    log_store.apply_incremental()
    nk = _dk(log_store, "company", "name", "Acme")
    assert _demoted_entity(log_store, "company", nk) is True
    # a later property update to the SAME entity must NOT reset demoted (Fix A)
    log_store.append_events([_ent("company", "Acme", {"name": "Acme", "hq": "NYC"})])
    log_store.apply_incremental()
    assert _demoted_entity(log_store, "company", nk) is True
    e = next(e for e in log_store.current_entities() if e["natural_key"] == nk)
    assert e["properties"]["hq"] == "NYC"                       # the update still applied


# ── has_marker invariant: demote must NOT trigger a full graph re-projection ─────────────────────
def test_demotion_is_not_has_marker(log_store):
    log_store.append_events([_ent("company", "Acme", {"name": "Acme"})])
    log_store.apply_incremental()
    h = log_store.head_event_id()
    _demote(log_store, ACME)
    changed = log_store.changed_since(h)
    assert changed["has_marker"] is False        # stays on the cheap incremental path
    assert changed["entity_ids"] == []           # demotion contributes no graph-node change


# ── identity invariance ──────────────────────────────────────────────────────────────────────────
def test_demotion_preserves_identity(log_store):
    log_store.append_events([_ent("company", "Acme", {"name": "Acme"})])
    log_store.apply_incremental()
    eid_before = log_store.find_endpoint_id("company", "Acme")
    _demote(log_store, ACME)
    log_store.apply_incremental()
    assert log_store.find_endpoint_id("company", "Acme") == eid_before
    assert len(log_store.current_entities()) == 1                # no phantom row


# ── relationship + document demotion ─────────────────────────────────────────────────────────────
def test_relationship_demotion(log_store):
    log_store.append_events([
        _ent("deal", "Falcon", {"codename": "Falcon"}),
        _ent("company", "Acme", {"name": "Acme"}),
        {"kind": "relationship",
         "payload": {"rel_key": "targets", "from_type": "deal", "from_key": "Falcon",
                     "to_type": "company", "to_key": "Acme"}},
    ])
    log_store.apply_incremental()
    _demote(log_store, {"type": "relationship", "rel_key": "targets",
                        "from_type": "deal", "from_key": "Falcon",
                        "to_type": "company", "to_key": "Acme"})
    log_store.apply_incremental()
    rel = log_store.current_relationships()[0]
    assert bool(rel["demoted"]) is True
    # cold rebuild preserves it
    log_store.replay()
    assert bool(log_store.current_relationships()[0]["demoted"]) is True


def test_document_demotion(log_store):
    log_store.append_events([
        {"kind": "document", "payload": {"doc_id": "d1", "text": "a memo", "links": []}}])
    log_store.apply_incremental()
    _demote(log_store, {"type": "document", "doc_id": "d1"})
    log_store.apply_incremental()
    d = next(d for d in log_store.current_documents() if d["doc_id"] == "d1")
    assert bool(d["demoted"]) is True
    _promote(log_store, {"type": "document", "doc_id": "d1"})
    log_store.apply_incremental()
    d = next(d for d in log_store.current_documents() if d["doc_id"] == "d1")
    assert bool(d["demoted"]) is False


def test_demotion_of_missing_target_is_noop(log_store):
    # a demotion for a target that doesn't exist must not error and must materialize cleanly.
    log_store.append_events([_ent("company", "Acme", {"name": "Acme"})])
    _demote(log_store, {"type": "entity", "entity_type": "company", "key": "Ghost"})
    log_store.apply_incremental()
    assert _demoted_entity(log_store, "company", _dk(log_store, "company", "name", "Acme")) is False
