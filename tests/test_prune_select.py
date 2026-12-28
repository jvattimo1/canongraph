"""P0 — read-only pruning candidate selection (Fable #20).

Both-backend (postgres+sqlite via the `log_store` fixture) tests for canongraph.prune:
deterministic age/orphan/confidence selection, latest-observation folding, the future-date clamp,
verified protection, batch cap, exact dry-run victim counts, and the schema-fingerprint invariance
of the new topology policy field.
"""
from datetime import datetime, timezone

import pytest

from canongraph.topology import (
    load_topology, schema_fingerprint, PruningPolicyDef, PruningRule)
from canongraph.prune import PrunePolicy, select_candidates

NOW = datetime(2026, 7, 17, tzinfo=timezone.utc)
OLD = "2020-01-01T00:00:00+00:00"     # ~2389 days before NOW
FRESH = "2026-07-15T00:00:00+00:00"   # ~2 days before NOW


def _topo(pruning=None):
    t = load_topology("topologies/buyout-pe.yaml")
    t.pruning = pruning
    return t


def _policy(t, env=None):
    return PrunePolicy.resolve(t, env=env or {})


def _key(store, etype, name_prop, value):
    return store.derive_key(etype, {name_prop: value})


def _plan(store, t, now=NOW):
    store.replay()
    return select_candidates(store, t, _policy(t), now=now)


def _labels(plan):
    return {c.label() for c in plan.candidates}


# ── age gate ──────────────────────────────────────────────────────────────────────────────────
def test_age_ttl_selects_old_not_fresh(log_store):
    log_store.append_events([
        {"kind": "entity", "entity_type": "company", "entity_key": "Old",
         "observed_at": OLD, "payload": {"properties": {"name": "Old"}}},
        {"kind": "entity", "entity_type": "company", "entity_key": "Fresh",
         "observed_at": FRESH, "payload": {"properties": {"name": "Fresh"}}},
    ])
    t = _topo(PruningPolicyDef(default=PruningRule(ttl_days=365, tier="soft")))
    plan = _plan(log_store, t)
    old_key = _key(log_store, "company", "name", "Old")
    fresh_key = _key(log_store, "company", "name", "Fresh")
    assert f"company:{old_key}" in _labels(plan)
    assert f"company:{fresh_key}" not in _labels(plan)         # age is the primary gate
    old = next(c for c in plan.candidates if c.key == old_key)
    assert any("age" in r for r in old.reasons)
    assert old.tier == "soft"


def test_default_exempt_selects_nothing(log_store):
    log_store.append_events([
        {"kind": "entity", "entity_type": "company", "entity_key": "Old",
         "observed_at": OLD, "payload": {"properties": {"name": "Old"}}}])
    plan = _plan(log_store, _topo(None))                        # no pruning policy at all
    assert plan.candidates == []
    assert plan.entities_scanned == 1


def test_latest_observation_wins(log_store):
    # create (old) then update (fresh) for the SAME identity -> uses the LATEST observed_at,
    # so the entity is NOT stale under a TTL that the create alone would trip.
    log_store.append_events([
        {"kind": "entity", "entity_type": "company", "entity_key": "Acme",
         "observed_at": OLD, "payload": {"properties": {"name": "Acme", "hq": "Boston"}}},
        {"kind": "entity", "entity_type": "company", "entity_key": "Acme",
         "observed_at": FRESH, "payload": {"properties": {"name": "Acme", "hq": "NYC"}}},
    ])
    t = _topo(PruningPolicyDef(default=PruningRule(ttl_days=365, tier="soft")))
    plan = _plan(log_store, t)
    assert plan.candidates == []                               # latest observation is fresh


def test_future_observed_at_clamped(log_store):
    log_store.append_events([
        {"kind": "entity", "entity_type": "company", "entity_key": "Ahead",
         "observed_at": "2099-01-01T00:00:00+00:00",
         "payload": {"properties": {"name": "Ahead"}}}])
    t = _topo(PruningPolicyDef(default=PruningRule(ttl_days=1, tier="soft")))
    plan = _plan(log_store, t)
    assert plan.candidates == []                               # future date -> age clamps to 0


# ── protection + orphan ────────────────────────────────────────────────────────────────────────
def test_protect_verified(log_store):
    log_store.append_events([
        {"kind": "entity", "entity_type": "company", "entity_key": "Keep",
         "observed_at": OLD, "verified": True,
         "payload": {"properties": {"name": "Keep"}}},
        {"kind": "entity", "entity_type": "company", "entity_key": "Drop",
         "observed_at": OLD, "verified": False,
         "payload": {"properties": {"name": "Drop"}}},
    ])
    t = _topo(PruningPolicyDef(default=PruningRule(ttl_days=365, tier="soft")))
    plan = _plan(log_store, t)
    keys = {c.key for c in plan.candidates}
    assert _key(log_store, "company", "name", "Drop") in keys
    assert _key(log_store, "company", "name", "Keep") not in keys


def test_orphan_qualifies_without_ttl(log_store):
    # a deal targeting a company (both connected) + a lone orphan company; a no-TTL soft rule
    # prunes only the orphan.
    log_store.append_events([
        {"kind": "entity", "entity_type": "deal", "entity_key": "Falcon",
         "observed_at": FRESH, "payload": {"properties": {"codename": "Falcon"}}},
        {"kind": "entity", "entity_type": "company", "entity_key": "Acme",
         "observed_at": FRESH, "payload": {"properties": {"name": "Acme"}}},
        {"kind": "entity", "entity_type": "company", "entity_key": "Lonely",
         "observed_at": FRESH, "payload": {"properties": {"name": "Lonely"}}},
        {"kind": "relationship",
         "payload": {"rel_key": "targets", "from_type": "deal", "from_key": "Falcon",
                     "to_type": "company", "to_key": "Acme"}},
    ])
    t = _topo(PruningPolicyDef(default=PruningRule(tier="soft")))   # no TTL -> orphan qualifies
    plan = _plan(log_store, t)
    labels = _labels(plan)
    assert f"company:{_key(log_store, 'company', 'name', 'Lonely')}" in labels
    assert f"company:{_key(log_store, 'company', 'name', 'Acme')}" not in labels
    assert f"deal:{_key(log_store, 'deal', 'codename', 'Falcon')}" not in labels


# ── dry-run counts ──────────────────────────────────────────────────────────────────────────────
def test_dry_run_victims_match_retraction_targets(log_store):
    log_store.append_events([
        {"kind": "entity", "entity_type": "deal", "entity_key": "Falcon",
         "observed_at": OLD, "payload": {"properties": {"codename": "Falcon"}}},
        {"kind": "entity", "entity_type": "company", "entity_key": "Acme",
         "observed_at": OLD, "payload": {"properties": {"name": "Acme"}}},
        {"kind": "relationship",
         "payload": {"rel_key": "targets", "from_type": "deal", "from_key": "Falcon",
                     "to_type": "company", "to_key": "Acme"}},
    ])
    t = _topo(PruningPolicyDef(default=PruningRule(ttl_days=365, tier="soft")))
    plan = _plan(log_store, t)
    assert plan.candidates
    # expected purge set keyed by the RAW ingest key (_entity_retraction_targets re-derives it).
    expected = {
        ("deal", _key(log_store, "deal", "codename", "Falcon")):
            log_store._entity_retraction_targets("deal", "Falcon"),
        ("company", _key(log_store, "company", "name", "Acme")):
            log_store._entity_retraction_targets("company", "Acme"),
    }
    for c in plan.candidates:
        exp = expected[(c.entity_type, c.key)]
        assert c.victim_event_ids == exp                    # dry-run reflects the real purge set
        assert len(exp) >= 2                                 # the entity event + the cascade rel


def test_max_batch_cap(log_store):
    log_store.append_events([
        {"kind": "entity", "entity_type": "company", "entity_key": f"C{i}",
         "observed_at": OLD, "payload": {"properties": {"name": f"C{i}"}}}
        for i in range(5)])
    t = _topo(PruningPolicyDef(default=PruningRule(ttl_days=365, tier="soft")))
    log_store.replay()
    policy = PrunePolicy.resolve(t, env={"CG_MAX_PRUNE_BATCH": "3"})
    plan = select_candidates(log_store, t, policy, now=NOW)
    assert plan.capped is True
    assert len(plan.candidates) == 3
    assert plan.entities_scanned == 5


# ── documents ──────────────────────────────────────────────────────────────────────────────────
def test_document_ttl_selection(log_store):
    log_store.append_events([
        {"kind": "document", "observed_at": OLD,
         "payload": {"doc_id": "stale-doc", "text": "old memo", "links": []}},
        {"kind": "document", "observed_at": FRESH,
         "payload": {"doc_id": "fresh-doc", "text": "new memo", "links": []}},
    ])
    t = _topo(PruningPolicyDef(documents=PruningRule(ttl_days=365, tier="soft")))
    plan = _plan(log_store, t)
    labels = _labels(plan)
    assert "document:stale-doc" in labels
    assert "document:fresh-doc" not in labels
    doc = next(c for c in plan.candidates if c.doc_id == "stale-doc")
    assert doc.victim_event_ids                              # the doc's own event(s)


# ── policy resolution + fingerprint invariance (no store needed) ────────────────────────────────
def test_schema_fingerprint_unchanged_by_pruning_policy():
    t = load_topology("topologies/buyout-pe.yaml")
    before = schema_fingerprint(t)
    t.pruning = PruningPolicyDef(
        default=PruningRule(ttl_days=90, tier="soft"),
        entities={"company": PruningRule(ttl_days=30, tier="hard")})
    assert schema_fingerprint(t) == before                  # policy never invalidates a graph


def test_env_ttl_shortcut_lifts_exempt_to_soft():
    t = load_topology("topologies/buyout-pe.yaml")           # entity default is exempt (P5 added
                                                              # only a documents: soft/45 rule)
    policy = PrunePolicy.resolve(t, env={"CG_PRUNE_TTL_DAYS": "180"})
    assert policy.default_rule.tier == "soft"
    assert policy.default_rule.ttl_days == 180
    assert policy.document_rule.tier == "soft"


def test_env_min_confidence_and_batch_parse():
    t = load_topology("topologies/buyout-pe.yaml")
    policy = PrunePolicy.resolve(
        t, env={"CG_PRUNE_MIN_CONFIDENCE": "0.4", "CG_MAX_PRUNE_BATCH": "50"})
    assert policy.min_confidence == 0.4
    assert policy.max_batch == 50
