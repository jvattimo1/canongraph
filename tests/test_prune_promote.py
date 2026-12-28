"""P4 — close the demote ratchet: auto-promotion on confident re-assertion (Fable F2), plus
per-target undo (Fable F6).

Both-backend (postgres+sqlite via the `log_store` fixture) unit tests for the identity-parity-
critical pieces in canongraph.prune: ``auto_promotions`` and ``parse_target_key``. The headline
end-to-end acceptance test (MCP ingest -> prune apply -> re-ingest -> demoted:false, `prune audit`
showing the marker) lives in test_prune_promote_server.py.

Also covers the P4 adversarial-review fixes: the cheap ``has_active_demotions()`` perf gate (no
``read_events()`` scan when nothing is demoted) and per-entity-type / per-document-rule effective
promotion floors (mirroring the demote side's ``_eff_floor``, not just the bare global default).
"""
from datetime import datetime, timezone, timedelta

from canongraph import prune as P
from canongraph.topology import load_topology, PruningPolicyDef, PruningRule

NOW = datetime(2026, 7, 20, tzinfo=timezone.utc)
OLD = "2019-01-01T00:00:00+00:00"


def _ent(etype, key, props, confidence=None, verified=False):
    ev = {"kind": "entity", "entity_type": etype, "entity_key": key,
          "payload": {"properties": props}}
    if confidence is not None:
        ev["confidence"] = confidence
    if verified:
        ev["verified"] = True
    return ev


def _rel(rel_key, from_type, from_key, to_type, to_key, confidence=None, verified=False):
    ev = {"kind": "relationship",
          "payload": {"rel_key": rel_key, "from_type": from_type, "from_key": from_key,
                      "to_type": to_type, "to_key": to_key}}
    if confidence is not None:
        ev["confidence"] = confidence
    if verified:
        ev["verified"] = True
    return ev


def _doc(doc_id, text="a memo", confidence=None, verified=False):
    ev = {"kind": "document", "payload": {"doc_id": doc_id, "text": text, "links": []}}
    if confidence is not None:
        ev["confidence"] = confidence
    if verified:
        ev["verified"] = True
    return ev


def _demote(store, target, actor="pruner", tier="soft", undo_deadline=None):
    payload = {"target": target, "actor": actor, "tier": tier}
    if undo_deadline is not None:
        payload["undo_deadline"] = undo_deadline
    store.append_events([{"kind": "demotion", "payload": payload}])
    store.apply_incremental()


def _demoted_entity(store, etype, nk):
    e = next(e for e in store.current_entities()
             if e["entity_type"] == etype and e["natural_key"] == nk)
    return bool(e["demoted"])


# ── auto_promotions: the F2-flip identity-parity core ────────────────────────────────────────────
def test_auto_promote_entity_reasserted_above_floor(log_store):
    log_store.append_events([_ent("company", "Acme", {"name": "Acme"}, confidence=0.3)])
    log_store.apply_incremental()
    nk = log_store.derive_key("company", {"name": "Acme"})
    _demote(log_store, {"type": "entity", "entity_type": "company", "natural_key": nk})
    assert _demoted_entity(log_store, "company", nk) is True

    reassert = [_ent("company", "Acme", {"name": "Acme", "hq": "Boston"}, confidence=0.95)]
    promos = P.auto_promotions(log_store, reassert, floor=0.35, now=NOW)
    assert len(promos) == 1
    p = promos[0]
    assert p["kind"] == "promotion"
    assert p["payload"]["actor"] == "auto-promote"
    assert "0.95" in p["payload"]["reason"]
    assert p["payload"]["target"] == {"type": "entity", "entity_type": "company", "natural_key": nk}

    log_store.append_events(promos)
    log_store.apply_incremental()
    assert _demoted_entity(log_store, "company", nk) is False


def test_auto_promote_verified_at_low_confidence(log_store):
    log_store.append_events([_ent("company", "Acme", {"name": "Acme"}, confidence=0.3)])
    log_store.apply_incremental()
    nk = log_store.derive_key("company", {"name": "Acme"})
    _demote(log_store, {"type": "entity", "entity_type": "company", "natural_key": nk})

    reassert = [_ent("company", "Acme", {"name": "Acme"}, confidence=0.1, verified=True)]
    promos = P.auto_promotions(log_store, reassert, floor=0.35, now=NOW)
    assert len(promos) == 1
    assert promos[0]["payload"]["reason"] == "verified by user"


def test_no_promote_below_floor_not_verified(log_store):
    log_store.append_events([_ent("company", "Acme", {"name": "Acme"}, confidence=0.3)])
    log_store.apply_incremental()
    nk = log_store.derive_key("company", {"name": "Acme"})
    _demote(log_store, {"type": "entity", "entity_type": "company", "natural_key": nk})

    reassert = [_ent("company", "Acme", {"name": "Acme"}, confidence=0.34)]
    assert P.auto_promotions(log_store, reassert, floor=0.35, now=NOW) == []
    assert _demoted_entity(log_store, "company", nk) is True


def test_no_promote_when_confidence_absent_and_not_verified(log_store):
    log_store.append_events([_ent("company", "Acme", {"name": "Acme"}, confidence=0.3)])
    log_store.apply_incremental()
    nk = log_store.derive_key("company", {"name": "Acme"})
    _demote(log_store, {"type": "entity", "entity_type": "company", "natural_key": nk})

    reassert = [_ent("company", "Acme", {"name": "Acme"})]           # no confidence at all
    assert P.auto_promotions(log_store, reassert, floor=0.35, now=NOW) == []


def test_no_spurious_promotion_when_nothing_demoted(log_store):
    fresh = [_ent("company", "NewCo", {"name": "NewCo"}, confidence=0.95)]
    assert P.auto_promotions(log_store, fresh, floor=0.35, now=NOW) == []


def test_hard_tier_elapsed_window_not_auto_promoted(log_store):
    log_store.append_events([_ent("company", "Acme", {"name": "Acme"}, confidence=0.3)])
    log_store.apply_incremental()
    nk = log_store.derive_key("company", {"name": "Acme"})
    _demote(log_store, {"type": "entity", "entity_type": "company", "natural_key": nk},
           tier="hard", undo_deadline=OLD)

    reassert = [_ent("company", "Acme", {"name": "Acme"}, confidence=0.95)]
    assert P.auto_promotions(log_store, reassert, floor=0.35, now=NOW) == []
    assert _demoted_entity(log_store, "company", nk) is True


def test_hard_tier_within_window_is_auto_promoted(log_store):
    log_store.append_events([_ent("company", "Acme", {"name": "Acme"}, confidence=0.3)])
    log_store.apply_incremental()
    nk = log_store.derive_key("company", {"name": "Acme"})
    future = (NOW + timedelta(days=10)).isoformat()
    _demote(log_store, {"type": "entity", "entity_type": "company", "natural_key": nk},
           tier="hard", undo_deadline=future)

    reassert = [_ent("company", "Acme", {"name": "Acme"}, confidence=0.95)]
    promos = P.auto_promotions(log_store, reassert, floor=0.35, now=NOW)
    assert len(promos) == 1


def test_auto_promote_cap(log_store):
    n = 55
    events = [_ent("company", f"Co{i}", {"name": f"Co{i}"}, confidence=0.3) for i in range(n)]
    log_store.append_events(events)
    log_store.apply_incremental()
    for i in range(n):
        nk = log_store.derive_key("company", {"name": f"Co{i}"})
        _demote(log_store, {"type": "entity", "entity_type": "company", "natural_key": nk})

    reassert = [_ent("company", f"Co{i}", {"name": f"Co{i}"}, confidence=0.95) for i in range(n)]
    promos = P.auto_promotions(log_store, reassert, floor=0.35, now=NOW, cap=50)
    assert len(promos) == 50


def test_auto_promote_relationship(log_store):
    log_store.append_events([
        _ent("deal", "Falcon", {"codename": "Falcon"}),
        _ent("company", "Acme", {"name": "Acme"}),
        _rel("targets", "deal", "Falcon", "company", "Acme", confidence=0.2),
    ])
    log_store.apply_incremental()
    target = {"type": "relationship", "rel_key": "targets",
             "from_type": "deal", "from_natural_key": log_store._natural_key("deal", "Falcon"),
             "to_type": "company", "to_natural_key": log_store._natural_key("company", "Acme")}
    _demote(log_store, target)
    assert bool(log_store.current_relationships()[0]["demoted"]) is True

    reassert = [_rel("targets", "deal", "Falcon", "company", "Acme", confidence=0.9)]
    promos = P.auto_promotions(log_store, reassert, floor=0.35, now=NOW)
    assert len(promos) == 1
    assert promos[0]["payload"]["target"] == target
    log_store.append_events(promos)
    log_store.apply_incremental()
    assert bool(log_store.current_relationships()[0]["demoted"]) is False


def test_auto_promote_document(log_store):
    log_store.append_events([_doc("d1", confidence=0.2)])
    log_store.apply_incremental()
    _demote(log_store, {"type": "document", "doc_id": "d1"})
    d = next(d for d in log_store.current_documents() if d["doc_id"] == "d1")
    assert bool(d["demoted"]) is True

    reassert = [_doc("d1", confidence=0.9)]
    promos = P.auto_promotions(log_store, reassert, floor=0.35, now=NOW)
    assert len(promos) == 1
    log_store.append_events(promos)
    log_store.apply_incremental()
    d = next(d for d in log_store.current_documents() if d["doc_id"] == "d1")
    assert bool(d["demoted"]) is False


def test_auto_promote_skips_malformed_events(log_store):
    """Fail-safe: an event whose target can't be safely derived (missing endpoint identity) is
    skipped, never turned into a guessed/mismatched promotion marker."""
    log_store.append_events([_ent("company", "Acme", {"name": "Acme"}, confidence=0.3)])
    log_store.apply_incremental()
    nk = log_store.derive_key("company", {"name": "Acme"})
    _demote(log_store, {"type": "entity", "entity_type": "company", "natural_key": nk})

    malformed_rel = {"kind": "relationship", "confidence": 0.9,
                     "payload": {"rel_key": "targets", "from_type": "deal"}}   # missing to_*
    assert P.auto_promotions(log_store, [malformed_rel], floor=0.35, now=NOW) == []
    assert _demoted_entity(log_store, "company", nk) is True


# ── parse_target_key ──────────────────────────────────────────────────────────────────────────────
def test_parse_target_key_entity_with_resolution_policy(log_store):
    log_store.append_events([_ent("company", "Acme", {"name": "Acme"})])
    log_store.apply_incremental()
    nk = log_store.derive_key("company", {"name": "Acme"})
    assert P.parse_target_key("company:Acme", log_store) == ("entity", "company", nk)


def test_parse_target_key_document(log_store):
    assert P.parse_target_key("document:d1", log_store) == ("document", "d1")


def test_parse_target_key_relationship(log_store):
    tk = P.parse_target_key("relationship:targets:deal:Falcon:company:Acme", log_store)
    assert tk == ("relationship", "targets", log_store._natural_key("deal", "Falcon"),
                 log_store._natural_key("company", "Acme"))


def test_parse_target_key_composite_resolution_fails_safe(log_store):
    # 'metric' has COMPOSITE resolution_keys (company, name, period) in buyout-pe.yaml -- a single
    # bare string can't derive it. Must fail SAFE (None), never crash or guess.
    assert P.parse_target_key("metric:whatever", log_store) is None


def test_parse_target_key_unrecognized_returns_none(log_store):
    assert P.parse_target_key("not-a-valid-spec-no-colon", log_store) is None
    assert P.parse_target_key("", log_store) is None


def test_parse_target_key_entity_without_resolution_policy_is_raw_and_case_sensitive(tmp_path):
    # An entity type with NO resolution policy stores its natural_key RAW/unnormalized (see
    # kinds._apply_entity) -- unlike store._natural_key's generic normalization, which would
    # wrongly fold case. parse_target_key must match that raw identity space exactly.
    from canongraph.backends.sqlite_log_store import SqliteLogStore
    s = SqliteLogStore(str(tmp_path / "log.sqlite"), resolution={},
                       entity_types=["widget"], relationships={})
    s.init_schema()
    s.append_events([{"kind": "entity", "entity_type": "widget", "entity_key": "Widget-1",
                      "payload": {"properties": {"label": "Widget One"}}}])
    s.apply_incremental()
    e = s.current_entities()[0]
    assert e["natural_key"] == "Widget-1"
    assert P.parse_target_key("widget:Widget-1", s) == ("entity", "widget", "Widget-1")
    assert P.parse_target_key("widget:widget-1", s) != ("entity", "widget", "Widget-1")
    s.close()


# ── P4 review Finding 1: has_active_demotions() perf gate ────────────────────────────────────────
def test_has_active_demotions_false_on_fresh_store(log_store):
    log_store.append_events([{"kind": "entity", "entity_type": "company", "entity_key": "Acme",
                              "payload": {"properties": {"name": "Acme"}}}])
    log_store.apply_incremental()
    assert log_store.has_active_demotions() is False


def test_has_active_demotions_true_after_demote_false_after_promote(log_store):
    log_store.append_events([_ent("company", "Acme", {"name": "Acme"}, confidence=0.3)])
    log_store.apply_incremental()
    nk = log_store.derive_key("company", {"name": "Acme"})
    assert log_store.has_active_demotions() is False

    target = {"type": "entity", "entity_type": "company", "natural_key": nk}
    _demote(log_store, target)
    assert log_store.has_active_demotions() is True

    log_store.append_events([{"kind": "promotion",
                              "payload": {"target": target, "actor": "test"}}])
    log_store.apply_incremental()
    assert log_store.has_active_demotions() is False


def test_auto_promotions_skips_read_events_when_nothing_demoted(log_store, monkeypatch):
    """The perf-critical assertion: with nothing EVER demoted, auto_promotions must not fold the
    whole event log (current_demotions -> read_events) -- it must short-circuit on the cheap
    has_active_demotions() existence check instead."""
    calls = {"n": 0}
    orig_read_events = log_store.read_events

    def _spy():
        calls["n"] += 1
        return orig_read_events()

    monkeypatch.setattr(log_store, "read_events", _spy)
    fresh = [_ent("company", "NewCo", {"name": "NewCo"}, confidence=0.95)]
    assert P.auto_promotions(log_store, fresh, floor=0.35, now=NOW) == []
    assert calls["n"] == 0


def test_auto_promotions_still_reads_log_when_something_demoted(log_store, monkeypatch):
    """Sanity counterpart: once something IS demoted, auto_promotions DOES fall through to the
    log fold (has_active_demotions() only gates the all-clear case; it never hides a real one)."""
    log_store.append_events([_ent("company", "Acme", {"name": "Acme"}, confidence=0.3)])
    log_store.apply_incremental()
    nk = log_store.derive_key("company", {"name": "Acme"})
    _demote(log_store, {"type": "entity", "entity_type": "company", "natural_key": nk})

    calls = {"n": 0}
    orig_read_events = log_store.read_events
    orig_read_events_of = log_store.read_events_of

    def _spy():
        calls["n"] += 1
        return orig_read_events()

    def _spy_of(kinds):          # cg229: the demotion markers are read by kind
        calls["n"] += 1
        return orig_read_events_of(kinds)

    monkeypatch.setattr(log_store, "read_events", _spy)
    monkeypatch.setattr(log_store, "read_events_of", _spy_of)
    reassert = [_ent("company", "Acme", {"name": "Acme"}, confidence=0.95)]
    promos = P.auto_promotions(log_store, reassert, floor=0.35, now=NOW)
    assert len(promos) == 1
    assert calls["n"] >= 1


# ── P4 review Finding 2: per-type/per-rule effective promotion floor ─────────────────────────────
def _topo_with_pruning(pruning):
    t = load_topology("topologies/buyout-pe.yaml")
    t.pruning = pruning
    return t


def test_per_type_floor_stricter_than_global_blocks_then_allows(log_store):
    # "company" gets a per-type floor (0.6) stricter than the global default (0.35).
    t = _topo_with_pruning(PruningPolicyDef(entities={"company": PruningRule(min_confidence=0.6)}))

    log_store.append_events([_ent("company", "Acme", {"name": "Acme"}, confidence=0.3)])
    log_store.apply_incremental()
    nk = log_store.derive_key("company", {"name": "Acme"})
    _demote(log_store, {"type": "entity", "entity_type": "company", "natural_key": nk})

    # 0.5 clears the bare global floor (0.35) but NOT the per-type effective floor (0.6) --
    # must stay demoted (this is exactly the floor-asymmetry bug: the old global-only floor
    # would have wrongly promoted here).
    reassert_mid = [_ent("company", "Acme", {"name": "Acme"}, confidence=0.5)]
    assert P.auto_promotions(log_store, reassert_mid, floor=0.35, now=NOW, topology=t) == []
    assert _demoted_entity(log_store, "company", nk) is True

    # 0.65 clears the per-type floor -> promotes.
    reassert_high = [_ent("company", "Acme", {"name": "Acme"}, confidence=0.65)]
    promos = P.auto_promotions(log_store, reassert_high, floor=0.35, now=NOW, topology=t)
    assert len(promos) == 1
    log_store.append_events(promos)
    log_store.apply_incremental()
    assert _demoted_entity(log_store, "company", nk) is False


def test_per_type_floor_no_override_still_uses_global_default(log_store):
    # "advisor" carries NO per-type override in this policy -- it must still promote at/above the
    # bare global default (0.35), unaffected by "company"'s stricter override.
    t = _topo_with_pruning(PruningPolicyDef(entities={"company": PruningRule(min_confidence=0.6)}))

    log_store.append_events([_ent("advisor", "Jane Doe", {"name": "Jane Doe"}, confidence=0.2)])
    log_store.apply_incremental()
    nk = log_store.derive_key("advisor", {"name": "Jane Doe"})
    _demote(log_store, {"type": "entity", "entity_type": "advisor", "natural_key": nk})

    reassert = [_ent("advisor", "Jane Doe", {"name": "Jane Doe"}, confidence=0.4)]
    promos = P.auto_promotions(log_store, reassert, floor=0.35, now=NOW, topology=t)
    assert len(promos) == 1


def test_per_type_floor_document_rule_variant(log_store):
    # The document pruning rule also supports min_confidence, and it must gate promotion the same
    # way an entity-type override does.
    t = _topo_with_pruning(PruningPolicyDef(documents=PruningRule(min_confidence=0.7)))

    log_store.append_events([_doc("d1", confidence=0.2)])
    log_store.apply_incremental()
    _demote(log_store, {"type": "document", "doc_id": "d1"})

    reassert_mid = [_doc("d1", confidence=0.5)]   # above global .35, below the doc override .7
    assert P.auto_promotions(log_store, reassert_mid, floor=0.35, now=NOW, topology=t) == []
    d = next(d for d in log_store.current_documents() if d["doc_id"] == "d1")
    assert bool(d["demoted"]) is True

    reassert_high = [_doc("d1", confidence=0.75)]
    promos = P.auto_promotions(log_store, reassert_high, floor=0.35, now=NOW, topology=t)
    assert len(promos) == 1
    log_store.append_events(promos)
    log_store.apply_incremental()
    d = next(d for d in log_store.current_documents() if d["doc_id"] == "d1")
    assert bool(d["demoted"]) is False


def test_no_policy_arg_behaves_exactly_as_global_floor(log_store):
    """Backward compatibility: omitting `topology` (legacy callers) must behave byte-identically
    to the pre-fix global-only floor -- no policy resolution, no per-type lookup at all."""
    log_store.append_events([_ent("company", "Acme", {"name": "Acme"}, confidence=0.3)])
    log_store.apply_incremental()
    nk = log_store.derive_key("company", {"name": "Acme"})
    _demote(log_store, {"type": "entity", "entity_type": "company", "natural_key": nk})

    reassert = [_ent("company", "Acme", {"name": "Acme"}, confidence=0.5)]
    promos = P.auto_promotions(log_store, reassert, floor=0.35, now=NOW)   # no topology=
    assert len(promos) == 1   # 0.5 >= the bare global floor 0.35 -> promotes, same as before
