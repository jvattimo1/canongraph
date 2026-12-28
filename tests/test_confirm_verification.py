"""The up-pole: human `verification` markers (the writer `protect_verified` never had).

Automated pruning is a one-way trust ratchet — `select_candidates` can only ever LOWER trust in a
fact. `protect_verified` (the shield exempting a vouched-for fact from demotion) has been read by
all three scoring loops since P0 but had NO writer: nothing could mark an EXISTING fact verified.
These tests cover that writer — a contentless `verification` marker, deliberately the same shape as
`demotion`/`promotion` — and the three properties that make the marker shape (rather than
re-asserting the fact with `verified=true`) the correct design:

  * it applies UNIFORMLY to entities, relationships AND documents;
  * confirming a document does NOT blank its text (a contentless re-assertion would — document
    `text` REPLACES on materialization while entity properties MERGE);
  * it is reversible (`verified: false` withdraws), and a withdrawal promotes nothing.

Both-backend (postgres + sqlite via the `log_store` fixture), mirroring test_prune_promote.py.
"""
import pytest

from canongraph import prune as P
from canongraph.topology import PruningPolicyDef, PruningRule, load_topology

NOW = None  # select_candidates defaults to utcnow; these tests never depend on wall-clock age


def _ent(etype, key, props, confidence=None, verified=False):
    ev = {"kind": "entity", "entity_type": etype, "entity_key": key,
          "payload": {"properties": props}}
    if confidence is not None:
        ev["confidence"] = confidence
    if verified:
        ev["verified"] = True
    return ev


def _rel(rel_key, from_type, from_key, to_type, to_key, confidence=None):
    ev = {"kind": "relationship",
          "payload": {"rel_key": rel_key, "from_type": from_type, "from_key": from_key,
                      "to_type": to_type, "to_key": to_key}}
    if confidence is not None:
        ev["confidence"] = confidence
    return ev


def _doc(doc_id, text="a memo", confidence=None):
    ev = {"kind": "document", "payload": {"doc_id": doc_id, "text": text, "links": []}}
    if confidence is not None:
        ev["confidence"] = confidence
    return ev


def _demote(store, target, actor="pruner", tier="soft"):
    store.append_events([{"kind": "demotion",
                          "payload": {"target": target, "actor": actor, "tier": tier}}])
    store.apply_incremental()


def _confirm(store, target, actor="user", verified=True, note=None):
    """Append (and materialize) a verification marker the way `server.confirm` does."""
    evs = P.build_verification_events([target], actor=actor, verified=verified, note=note)
    store.append_events(evs)
    store.apply_incremental()
    return evs


def _topology():
    return load_topology("topologies/buyout-pe.yaml")


def _confidence_policy(min_confidence=0.5, protect_verified=True):
    """A policy that demotes anything below `min_confidence` — so a fact only survives when it is
    verified (which is exactly what these tests are probing)."""
    rule = PruningRule(tier="soft", min_confidence=min_confidence,
                       protect_verified=protect_verified)
    t = _topology()
    t.pruning = PruningPolicyDef(default=rule, documents=rule)
    return t, P.PrunePolicy.resolve(t, profile_meta=None, env={})


def _labels(plan):
    return {c.label() for c in plan.candidates}


# ── the marker is a first-class, validated event kind ────────────────────────────────────────────
def test_verification_is_a_valid_event_kind(log_store):
    log_store.append_events([_ent("company", "Acme", {"name": "Acme"})])
    log_store.apply_incremental()
    nk = log_store.derive_key("company", {"name": "Acme"})
    _confirm(log_store, {"type": "entity", "entity_type": "company", "natural_key": nk})
    kinds = [e["kind"] for e in log_store.read_events()]
    assert "verification" in kinds


@pytest.mark.parametrize("payload", [
    {"actor": "user"},                                        # no target
    {"target": {"type": "entity"}},                           # no actor
    {"target": {"entity_type": "company"}, "actor": "user"},  # target without a type
    {"target": {"type": "nonsense"}, "actor": "user"},        # target type not a fact kind
])
def test_malformed_verification_is_rejected(log_store, payload):
    with pytest.raises(ValueError):
        log_store.append_events([{"kind": "verification", "payload": payload}])


# ── the fold: latest marker wins, and a withdrawal is honored ────────────────────────────────────
def test_current_verifications_latest_wins_and_withdraws(log_store):
    log_store.append_events([_ent("company", "Acme", {"name": "Acme"})])
    log_store.apply_incremental()
    nk = log_store.derive_key("company", {"name": "Acme"})
    target = {"type": "entity", "entity_type": "company", "natural_key": nk}
    tk = P._target_key(target)

    assert P.current_verifications(log_store) == {}
    _confirm(log_store, target)
    assert P.current_verifications(log_store)[tk] is True
    _confirm(log_store, target, verified=False)          # withdraw
    assert P.current_verifications(log_store)[tk] is False
    _confirm(log_store, target)                          # re-confirm
    assert P.current_verifications(log_store)[tk] is True


# ── the shield: a confirmed fact is no longer a pruning candidate ────────────────────────────────
def test_confirming_an_entity_shields_it_from_demotion(log_store):
    log_store.append_events([_ent("company", "Acme", {"name": "Acme"}, confidence=0.1)])
    log_store.apply_incremental()
    nk = log_store.derive_key("company", {"name": "Acme"})
    topo, policy = _confidence_policy()

    assert f"company:{nk}" in _labels(P.select_candidates(log_store, topo, policy))
    _confirm(log_store, {"type": "entity", "entity_type": "company", "natural_key": nk})
    assert f"company:{nk}" not in _labels(P.select_candidates(log_store, topo, policy))


def test_confirming_a_document_shields_it_from_demotion(log_store):
    log_store.append_events([_doc("memo-1", confidence=0.1)])
    log_store.apply_incremental()
    topo, policy = _confidence_policy()

    assert "document:memo-1" in _labels(P.select_candidates(log_store, topo, policy))
    _confirm(log_store, {"type": "document", "doc_id": "memo-1"})
    assert "document:memo-1" not in _labels(P.select_candidates(log_store, topo, policy))


def test_confirming_a_relationship_shields_it_from_demotion(log_store):
    log_store.append_events([
        _ent("deal", "Project Aurora", {"codename": "Project Aurora"}, confidence=0.9),
        _ent("advisor", "Ada", {"name": "Ada"}, confidence=0.9),
        _rel("advised_by", "deal", "Project Aurora", "advisor", "Ada", confidence=0.1),
    ])
    log_store.apply_incremental()
    topo, policy = _confidence_policy()

    rel_candidates = [c for c in P.select_candidates(log_store, topo, policy).candidates
                      if c.kind == "relationship"]
    assert len(rel_candidates) == 1
    c = rel_candidates[0]
    _confirm(log_store, P.candidate_target(c))

    after = [x for x in P.select_candidates(log_store, topo, policy).candidates
             if x.kind == "relationship"]
    assert after == []


def test_withdrawing_a_confirmation_restores_candidacy(log_store):
    log_store.append_events([_ent("company", "Acme", {"name": "Acme"}, confidence=0.1)])
    log_store.apply_incremental()
    nk = log_store.derive_key("company", {"name": "Acme"})
    target = {"type": "entity", "entity_type": "company", "natural_key": nk}
    topo, policy = _confidence_policy()

    _confirm(log_store, target)
    assert f"company:{nk}" not in _labels(P.select_candidates(log_store, topo, policy))
    _confirm(log_store, target, verified=False)
    assert f"company:{nk}" in _labels(P.select_candidates(log_store, topo, policy))


def test_marker_overrides_an_inline_verified_flag(log_store):
    """A withdrawal marker must beat a stale inline `verified=true` on the fact event — otherwise a
    confirmation could never be taken back for a fact whose writer set the flag."""
    log_store.append_events([_ent("company", "Acme", {"name": "Acme"},
                                  confidence=0.1, verified=True)])
    log_store.apply_incremental()
    nk = log_store.derive_key("company", {"name": "Acme"})
    topo, policy = _confidence_policy()

    assert f"company:{nk}" not in _labels(P.select_candidates(log_store, topo, policy))
    _confirm(log_store, {"type": "entity", "entity_type": "company", "natural_key": nk},
             verified=False)
    assert f"company:{nk}" in _labels(P.select_candidates(log_store, topo, policy))


def test_protect_verified_false_still_prunes_a_confirmed_fact(log_store):
    """The shield is the RULE's decision. A policy that opts out of protect_verified must still
    consider a confirmed fact — confirming is not a back door around an explicit policy."""
    log_store.append_events([_ent("company", "Acme", {"name": "Acme"}, confidence=0.1)])
    log_store.apply_incremental()
    nk = log_store.derive_key("company", {"name": "Acme"})
    topo, policy = _confidence_policy(protect_verified=False)

    _confirm(log_store, {"type": "entity", "entity_type": "company", "natural_key": nk})
    assert f"company:{nk}" in _labels(P.select_candidates(log_store, topo, policy))


# ── the up-pole: confirming a DEMOTED fact promotes it back into trusted recall ──────────────────
def _demoted_entity(store, etype, nk):
    e = next(e for e in store.current_entities()
             if e["entity_type"] == etype and e["natural_key"] == nk)
    return bool(e["demoted"])


def test_confirming_a_demoted_entity_promotes_it(log_store):
    log_store.append_events([_ent("company", "Acme", {"name": "Acme"}, confidence=0.1)])
    log_store.apply_incremental()
    nk = log_store.derive_key("company", {"name": "Acme"})
    target = {"type": "entity", "entity_type": "company", "natural_key": nk}
    _demote(log_store, target)
    assert _demoted_entity(log_store, "company", nk) is True

    markers = P.build_verification_events([target], actor="user")
    promos = P.auto_promotions(log_store, markers, floor=0.35)
    assert len(promos) == 1
    assert promos[0]["kind"] == "promotion"
    assert promos[0]["payload"]["target"] == target
    assert promos[0]["payload"]["reason"] == "verified by user"

    log_store.append_events(markers + promos)
    log_store.apply_incremental()
    assert _demoted_entity(log_store, "company", nk) is False


def test_withdrawal_promotes_nothing(log_store):
    log_store.append_events([_ent("company", "Acme", {"name": "Acme"}, confidence=0.1)])
    log_store.apply_incremental()
    nk = log_store.derive_key("company", {"name": "Acme"})
    target = {"type": "entity", "entity_type": "company", "natural_key": nk}
    _demote(log_store, target)

    withdrawal = P.build_verification_events([target], actor="user", verified=False)
    assert P.auto_promotions(log_store, withdrawal, floor=0.35) == []
    log_store.append_events(withdrawal)
    log_store.apply_incremental()
    assert _demoted_entity(log_store, "company", nk) is True


# ── the reason the marker shape was chosen: confirming never mutates the fact ────────────────────
def test_confirming_a_document_does_not_blank_its_text(log_store):
    """The load-bearing safety property. Document `text` REPLACES on materialization (entity
    properties merge), so vouching for a document by re-asserting it contentlessly would erase it.
    A contentless MARKER cannot."""
    log_store.append_events([_doc("memo-1", text="the original text")])
    log_store.apply_incremental()
    _confirm(log_store, {"type": "document", "doc_id": "memo-1"})

    doc = next(d for d in log_store.current_documents() if d["doc_id"] == "memo-1")
    assert doc["text"] == "the original text"


def test_confirming_an_entity_does_not_alter_its_properties(log_store):
    log_store.append_events([_ent("company", "Acme", {"name": "Acme", "hq": "Boston"})])
    log_store.apply_incremental()
    nk = log_store.derive_key("company", {"name": "Acme"})
    before = next(e for e in log_store.current_entities()
                  if e["entity_type"] == "company" and e["natural_key"] == nk)["properties"]

    _confirm(log_store, {"type": "entity", "entity_type": "company", "natural_key": nk})

    after = next(e for e in log_store.current_entities()
                 if e["entity_type"] == "company" and e["natural_key"] == nk)["properties"]
    assert after == before


def test_verification_needs_no_graph_reprojection(log_store):
    """Like demotion/promotion, a verification marker materializes no row and must NOT force the
    projector into a full rebuild (`has_marker`) — confirming a fact should be cheap."""
    log_store.append_events([_ent("company", "Acme", {"name": "Acme"})])
    log_store.apply_incremental()
    nk = log_store.derive_key("company", {"name": "Acme"})

    before_head = log_store.read_events()[-1]["event_id"]
    _confirm(log_store, {"type": "entity", "entity_type": "company", "natural_key": nk})
    changed = log_store._compute_changed(
        [e for e in log_store.read_events() if e["event_id"] > before_head])

    assert changed["has_marker"] is False
    assert changed["entity_ids"] == []
    assert changed["doc_ids"] == []


def test_verification_note_is_recorded(log_store):
    log_store.append_events([_ent("company", "Acme", {"name": "Acme"})])
    log_store.apply_incremental()
    nk = log_store.derive_key("company", {"name": "Acme"})
    _confirm(log_store, {"type": "entity", "entity_type": "company", "natural_key": nk},
             note="checked against the signed contract")

    ev = [e for e in log_store.read_events() if e["kind"] == "verification"][-1]
    assert ev["payload"]["note"] == "checked against the signed contract"
    assert ev["payload"]["actor"] == "user"
