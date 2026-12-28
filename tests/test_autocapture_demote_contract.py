"""Auto-capture Phase 1 — the confidence→demote→recall contract.

The core promise: a fact the assistant was UNSURE of (written with low confidence) is demoted
by the default auto-capture floor and drops out of trusted recall, while an honestly-stated
high-confidence fact survives. Runs on both backends via the `log_store` fixture.

We use two `deal` entities each anchored to a shared `company` (so neither is an orphan) and a
policy that flags ONLY low-confidence `deal`s — isolating the confidence signal from the orphan
signal in `prune.select_candidates`.
"""
from datetime import datetime, timezone

from canongraph.topology import load_topology, PruningPolicyDef, PruningRule
from canongraph.prune import (PrunePolicy, select_candidates, build_demotion_events,
                              undemoted_candidates)

# The default floor the auto-capture hook applies (mirrors CANONGRAPH_DEMOTE_FLOOR default in
# hooks/capture-session.sh). Facts strictly below this are demoted.
DEFAULT_FLOOR = 0.35
NOW = datetime(2026, 7, 20, tzinfo=timezone.utc)


def _deal(codename, confidence):
    return {"kind": "entity", "entity_type": "deal", "entity_key": codename,
            "payload": {"properties": {"codename": codename}}, "confidence": confidence}


def _targets(codename):
    # deal --TARGETS--> company anchor, so the deal is not an orphan (degree > 0).
    return {"kind": "relationship",
            "payload": {"rel_key": "targets", "from_type": "deal", "from_key": codename,
                        "to_type": "company", "to_key": "AnchorCo"}}


def _confidence_only_topology():
    t = load_topology("topologies/buyout-pe.yaml")
    # Only `deal` is flagged, and only on confidence (no ttl). Everything else stays exempt, so the
    # anchor company is never selected and orphan status can't confound the assertion.
    t.pruning = PruningPolicyDef(
        entities={"deal": PruningRule(min_confidence=DEFAULT_FLOOR, tier="soft",
                                      protect_verified=True)})
    return t


def _default_topology():
    # The REAL shipped shape: NO pruning block at all (every type exempt by default). This is what
    # a `canongraph init` profile actually looks like — the auto-demote must work here via the
    # CG_PRUNE_MIN_CONFIDENCE env shortcut, WITHOUT a hand-written policy.
    return load_topology("topologies/buyout-pe.yaml")


def _seed(store):
    store.append_events([
        {"kind": "entity", "entity_type": "company", "entity_key": "AnchorCo",
         "payload": {"properties": {"name": "AnchorCo"}}},
        _deal("Alpha", 0.9),      # honestly stated
        _deal("Vague", 0.2),      # unsure / inferred
        _targets("Alpha"),
        _targets("Vague"),
    ])
    store.replay()


def _labels(plan):
    return {c.label() for c in plan.candidates}


def test_low_confidence_fact_is_selected_for_demotion_by_default_floor(log_store):
    _seed(log_store)
    t = _confidence_only_topology()
    plan = select_candidates(log_store, t, PrunePolicy.resolve(t, env={}), now=NOW)

    vague_key = log_store.derive_key("deal", {"codename": "Vague"})
    alpha_key = log_store.derive_key("deal", {"codename": "Alpha"})
    labels = _labels(plan)
    assert f"deal:{vague_key}" in labels          # unsure deal flagged
    assert f"deal:{alpha_key}" not in labels       # honest deal survives
    vague = next(c for c in plan.candidates if c.key == vague_key)
    assert any("confidence" in r for r in vague.reasons)   # flagged FOR confidence, not orphan


def test_default_path_demotes_low_confidence_without_a_written_policy(log_store):
    """Fix #1: the REAL shipped path. No pruning block; the auto-demote drives selection purely via
    the CG_PRUNE_MIN_CONFIDENCE env shortcut. A low-confidence fact must be selected; a *confident*
    standalone (orphan) fact must NOT be — confidence-only mode suppresses the orphan trigger, or a
    confident isolated entity would be wrongly demoted."""
    log_store.append_events([_deal("Alpha", 0.9), _deal("Vague", 0.2)])   # both orphans
    log_store.replay()

    t = _default_topology()                                                # NO .pruning set
    policy = PrunePolicy.resolve(t, env={"CG_PRUNE_MIN_CONFIDENCE": str(DEFAULT_FLOOR)})
    plan = select_candidates(log_store, t, policy, now=NOW)

    vague_key = log_store.derive_key("deal", {"codename": "Vague"})
    alpha_key = log_store.derive_key("deal", {"codename": "Alpha"})
    labels = _labels(plan)
    assert f"deal:{vague_key}" in labels           # low-confidence demoted via env shortcut alone
    assert f"deal:{alpha_key}" not in labels        # confident orphan NOT demoted (orphan suppressed)
    vague = next(c for c in plan.candidates if c.key == vague_key)
    assert any("confidence" in r for r in vague.reasons)


def test_established_entity_survives_a_later_low_confidence_update(log_store):
    """Codex round-3 [high] blast radius: an entity asserted confidently, then given ONE shaky
    later update, must NOT be demoted — confidence folds as BEST (max), so a single unsure property
    can't hide a whole established entity."""
    log_store.append_events([_deal("Acme", 0.95), _deal("Acme", 0.2)])   # established, then shaky
    log_store.replay()
    t = _default_topology()
    policy = PrunePolicy.resolve(t, env={"CG_PRUNE_MIN_CONFIDENCE": str(DEFAULT_FLOOR)})
    plan = select_candidates(log_store, t, policy, now=NOW)
    acme = log_store.derive_key("deal", {"codename": "Acme"})
    assert f"deal:{acme}" not in {c.label() for c in plan.candidates}   # best conf 0.95 -> survives


def test_per_property_confidence_correct_under_interleaved_updates(log_store):
    """Codex round-7 [high]: entity_history's superseded_at is EVENT-level, so a later update to an
    UNRELATED property flips the shaky property's row off 'current' and recall would miss it.
    entity_property_confidence folds PER-PROPERTY, so each property's true current confidence is
    exposed — and the whole entity is not demoted (best conf) so there's no blast radius."""
    log_store.append_events([
        {"kind": "entity", "entity_type": "company", "entity_key": "Acme", "confidence": 0.95,
         "payload": {"properties": {"name": "Acme", "hq": "NYC"}}},           # base, confident
        {"kind": "entity", "entity_type": "company", "entity_key": "Acme", "confidence": 0.2,
         "payload": {"properties": {"name": "Acme", "hq": "Boston"}}},        # SHAKY hq update
        {"kind": "entity", "entity_type": "company", "entity_key": "Acme", "confidence": 0.9,
         "payload": {"properties": {"name": "Acme", "sector": "Fintech"}}},   # confident, UNRELATED prop
    ])
    log_store.replay()
    nk = log_store.derive_key("company", {"name": "Acme"})

    pc = log_store.entity_property_confidence("company", nk)
    assert pc["hq"] == 0.2         # the shaky property is STILL flagged low-confidence...
    assert pc["sector"] == 0.9     # ...even though a later unrelated high-confidence update followed
    assert pc["name"] == 0.9       # name re-asserted each event -> last (confident) wins

    # Whole entity NOT demoted (best conf 0.95) — one shaky property can't hide everything.
    t = _default_topology()
    policy = PrunePolicy.resolve(t, env={"CG_PRUNE_MIN_CONFIDENCE": str(DEFAULT_FLOOR)})
    plan = select_candidates(log_store, t, policy, now=NOW)
    assert f"company:{nk}" not in {c.label() for c in plan.candidates}


def test_document_confidence_uses_best_fold_not_latest(log_store):
    """Codex round-7 [high]: documents must use the SAME best/max confidence fold as entities and
    edges — a doc ingested confidently then re-touched at low confidence must NOT be auto-demoted."""
    log_store.append_events([
        {"kind": "document", "confidence": 0.9, "payload": {"doc_id": "memo", "text": "hello"}},
        {"kind": "document", "confidence": 0.2, "payload": {"doc_id": "memo", "text": "hello v2"}},
    ])
    log_store.replay()
    assert any(d["doc_id"] == "memo" for d in log_store.current_documents())
    t = _default_topology()
    policy = PrunePolicy.resolve(t, env={"CG_PRUNE_MIN_CONFIDENCE": str(DEFAULT_FLOOR)})
    plan = select_candidates(log_store, t, policy, now=NOW)
    assert not any(c.kind == "document" and c.doc_id == "memo" for c in plan.candidates)  # 0.9 kept


def test_low_confidence_relationship_is_selected_but_not_high(log_store):
    """Codex round-3 [high]: relationships are a fact type too. A low-confidence captured edge must
    be selected for demotion (so its materialized `demoted` flag drops it from trusted recall); a
    confident edge must not."""
    log_store.append_events([
        {"kind": "entity", "entity_type": "company", "entity_key": "AnchorCo",
         "payload": {"properties": {"name": "AnchorCo"}}},
        {"kind": "entity", "entity_type": "company", "entity_key": "OtherCo",
         "payload": {"properties": {"name": "OtherCo"}}},
        _deal("Alpha", 0.9), _deal("Vague", 0.9),        # entities confident -> not entity candidates
        {"kind": "relationship", "confidence": 0.9,
         "payload": {"rel_key": "targets", "from_type": "deal", "from_key": "Alpha",
                     "to_type": "company", "to_key": "AnchorCo"}},
        {"kind": "relationship", "confidence": 0.2,
         "payload": {"rel_key": "targets", "from_type": "deal", "from_key": "Vague",
                     "to_type": "company", "to_key": "OtherCo"}},
    ])
    log_store.replay()
    t = _default_topology()
    policy = PrunePolicy.resolve(t, env={"CG_PRUNE_MIN_CONFIDENCE": str(DEFAULT_FLOOR)})
    plan = select_candidates(log_store, t, policy, now=NOW)
    vague_nk = log_store._natural_key("deal", "Vague")
    alpha_nk = log_store._natural_key("deal", "Alpha")
    rels = [c for c in plan.candidates if c.kind == "relationship"]
    assert any(c.from_natural_key == vague_nk and c.rel_key == "targets" for c in rels)  # low-conf
    assert not any(c.from_natural_key == alpha_nk for c in rels)                         # confident kept
    # And the demote target round-trips to a valid, CANONICAL relationship marker target.
    from canongraph.prune import candidate_target
    vague_edge = next(c for c in rels if c.from_natural_key == vague_nk)
    tgt = candidate_target(vague_edge)
    assert tgt == {"type": "relationship", "rel_key": "targets", "from_type": "deal",
                   "from_natural_key": vague_nk, "to_type": "company",
                   "to_natural_key": log_store._natural_key("company", "OtherCo")}


def test_relationship_endpoint_shapes_canonicalize_and_dont_crash(log_store):
    """Codex round-4 [high]: endpoints can be dicts (composite/resolution keys) or vary in
    shape/case. Folding must canonicalize via _natural_key so (a) a dict endpoint doesn't make the
    fold key unhashable/crash, and (b) a bare-string and an equivalent dict endpoint for the SAME
    edge fold together (best-confidence), rather than splitting and wrongly demoting."""
    log_store.append_events([
        {"kind": "entity", "entity_type": "company", "entity_key": "AnchorCo",
         "payload": {"properties": {"name": "AnchorCo"}}},
        _deal("Alpha", 0.9),
        # SAME edge asserted twice: once confident (bare string endpoint), once shaky (DICT endpoint).
        {"kind": "relationship", "confidence": 0.9,
         "payload": {"rel_key": "targets", "from_type": "deal", "from_key": "Alpha",
                     "to_type": "company", "to_key": "AnchorCo"}},
        {"kind": "relationship", "confidence": 0.2,
         "payload": {"rel_key": "targets", "from_type": "deal", "from_key": {"codename": "Alpha"},
                     "to_type": "company", "to_key": {"name": "AnchorCo"}}},
    ])
    log_store.replay()
    t = _default_topology()
    policy = PrunePolicy.resolve(t, env={"CG_PRUNE_MIN_CONFIDENCE": str(DEFAULT_FLOOR)})
    plan = select_candidates(log_store, t, policy, now=NOW)   # must not raise on the dict endpoint
    rels = [c for c in plan.candidates if c.kind == "relationship"]
    assert rels == []            # bare + dict fold to ONE edge, best conf 0.9 -> not demoted


def test_low_confidence_relationship_actually_materializes_demoted(log_store):
    """End-to-end: a selected low-confidence edge, once its demotion marker is applied, flips the
    materialized relationship `demoted` flag (what recall reads via edge_demoted)."""
    log_store.append_events([
        {"kind": "entity", "entity_type": "company", "entity_key": "OtherCo",
         "payload": {"properties": {"name": "OtherCo"}}},
        _deal("Vague", 0.9),
        {"kind": "relationship", "confidence": 0.2,
         "payload": {"rel_key": "targets", "from_type": "deal", "from_key": "Vague",
                     "to_type": "company", "to_key": "OtherCo"}},
    ])
    log_store.replay()
    assert all(not bool(r.get("demoted")) for r in log_store.current_relationships())
    t = _default_topology()
    policy = PrunePolicy.resolve(t, env={"CG_PRUNE_MIN_CONFIDENCE": str(DEFAULT_FLOOR)})
    cands = undemoted_candidates(log_store, select_candidates(log_store, t, policy, now=NOW).candidates)
    log_store.append_events(build_demotion_events(cands, actor="autocapture", now=NOW, undo_days=7))
    log_store.apply_incremental()
    rels = log_store.current_relationships()
    assert rels and all(bool(r["demoted"]) for r in rels)    # the low-confidence edge is demoted
    # idempotent: a second auto-demote pass adds no new candidate for the already-demoted edge.
    again = undemoted_candidates(log_store, select_candidates(log_store, t, policy, now=NOW).candidates)
    assert [c for c in again if c.kind == "relationship"] == []


def test_repeated_auto_demote_does_not_re_demote_the_same_fact(log_store):
    """Codex [medium]: the session-end auto-demote runs every session. An already-demoted fact must
    NOT get a fresh demotion marker each time (log bloat + undo-deadline drift). undemoted_candidates
    filters targets that are already demoted."""
    log_store.append_events([_deal("Vague", 0.2)])
    log_store.replay()
    t = _default_topology()
    policy = PrunePolicy.resolve(t, env={"CG_PRUNE_MIN_CONFIDENCE": str(DEFAULT_FLOOR)})

    # First auto-demote pass: the low-confidence fact is a fresh candidate and gets demoted.
    round1 = undemoted_candidates(log_store, select_candidates(log_store, t, policy, now=NOW).candidates)
    assert round1, "first pass should have a candidate to demote"
    log_store.append_events(build_demotion_events(round1, actor="autocapture", now=NOW, undo_days=7))
    log_store.apply_incremental()

    # Second pass (a later session): still a raw candidate, but already demoted → filtered out.
    raw2 = select_candidates(log_store, t, policy, now=NOW).candidates
    round2 = undemoted_candidates(log_store, raw2)
    assert any(c.key == log_store.derive_key("deal", {"codename": "Vague"}) for c in raw2)  # still scored
    assert round2 == []                                                                     # but not re-demoted


def test_demoting_low_confidence_fact_excludes_it_and_keeps_high_confidence(log_store):
    _seed(log_store)
    t = _confidence_only_topology()
    plan = select_candidates(log_store, t, PrunePolicy.resolve(t, env={}), now=NOW)
    events = build_demotion_events(plan.candidates, actor="autocapture", now=NOW, undo_days=7)
    log_store.append_events(events)
    log_store.apply_incremental()

    vague_key = log_store.derive_key("deal", {"codename": "Vague"})
    alpha_key = log_store.derive_key("deal", {"codename": "Alpha"})
    demoted = {e["natural_key"]: bool(e["demoted"])
               for e in log_store.current_entities() if e["entity_type"] == "deal"}
    assert demoted[vague_key] is True      # unsure fact demoted out of trusted recall
    assert demoted[alpha_key] is False     # honest fact survives
