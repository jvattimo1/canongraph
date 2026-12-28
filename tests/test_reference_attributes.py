"""Task 2 — reference attributes: shared concepts become nodes at ingest.

`_expand_references` runs in `ingest()` BEFORE provenance stamping and BEFORE the Task 1
resolver: an entity event carrying a declared reference property loses it and the batch gains a
concept `entity` event + a `relationship` event per value. The LOG stores the expanded shape
(append-time decision), so replay is a pure fold — locked here by the rebuild-equivalence test.

Concept identity layers, tested separately and honestly:
  * exact normalized identity (NFKC+casefold+whitespace) dedupes ALWAYS, resolver or not —
    "Fintech"/"FinTech" is ONE node even with CG_AUTO_RESOLVE off (that pair proves nothing
    about resolver wiring);
  * a PUNCTUATION variant ("Cyber Security"/"Cyber-Security") is the real Task 1 wiring proof:
    with the fold gated on it folds, and the minted edge endpoint follows the batch fold map.

Embedded backend, custom topology (company/sector/technology single-key; metric composite),
mirroring the tests/test_ingest_auto_resolve.py conventions.
"""
import os

import pytest

_TOPO = """\
vertical: ref-test
entities:
  - key: company
    label: Company
    properties: [name, stage]
    resolution_keys: [name]
    synonyms:
      sector: [industry]
    references:
      - property: sector
        to: sector
        rel: in_sector
      - property: technologies
        to: technology
        rel: uses
      - property: parent
        to: company
        rel: subsidiary_of
  - key: sector
    label: Sector
    properties: [name, description]
    resolution_keys: [name]
  - key: technology
    label: Technology
    properties: [name]
    resolution_keys: [name]
  - key: metric
    label: Metric
    properties: [company, name, period, value]
    resolution_keys: [company, name, period]
    references:
      - property: sector
        to: sector
        rel: metric_in_sector
relationships:
  - key: in_sector
    from: company
    to: sector
    rel_type: IN_SECTOR
  - key: uses
    from: company
    to: technology
    rel_type: USES
  - key: subsidiary_of
    from: company
    to: company
    rel_type: SUBSIDIARY_OF
  - key: metric_in_sector
    from: metric
    to: sector
    rel_type: METRIC_IN_SECTOR
"""


@pytest.fixture()
def S(monkeypatch, tmp_path):
    """An isolated embedded profile on the reference-declaring topology above."""
    for v in ("CG_TOPOLOGY", "CG_DATA_DIR", "CG_BACKEND", "CANONGRAPH_PROFILE",
              "CG_READ_ONLY", "CG_AUTO_RESOLVE", "CG_STRICT_PROPERTIES"):
        monkeypatch.delenv(v, raising=False)
    topo = tmp_path / "ref-test.yaml"
    topo.write_text(_TOPO)
    import canongraph.server as S
    from canongraph import profile as P
    P.create_profile("refs", topology_src=str(topo))
    P.set_active_profile("refs")
    S._reset_backend()
    yield S
    S._reset_backend()


@pytest.fixture()
def fold_on(monkeypatch):
    monkeypatch.setenv("CG_AUTO_RESOLVE", "on")


def _company(name, **props):
    return {"kind": "entity", "entity_type": "company", "entity_key": name,
            "payload": {"properties": {"name": name, **props}}}


def _by_type(S, etype):
    return [e for e in S._store().current_entities() if e["entity_type"] == etype]


def _rels(S, rel_key=None):
    rels = S._store().current_relationships()
    return [r for r in rels if rel_key is None or r["rel_key"] == rel_key]


def _eid(S, etype, key):
    return S._store().find_endpoint_id(etype, key)


def _entity_events(S, etype=None):
    return [e for e in S._store().read_events()
            if e["kind"] == "entity" and (etype is None or e["entity_type"] == etype)]


# ── expansion basics ─────────────────────────────────────────────────────────────────────


def test_flat_scalar_becomes_node_plus_edge(S):
    out = S.ingest([_company("Acme", sector="Fintech")])
    assert out["appended"] == 3                      # source + concept + edge, all in the log
    assert out["reference_expansions"] == [
        {"entity_type": "company", "property": "sector", "to": "sector",
         "rel": "in_sector", "values": 1}]
    (sec,) = _by_type(S, "sector")
    assert sec["properties"]["name"] == "Fintech"
    (edge,) = _rels(S, "in_sector")
    assert edge["from_entity_id"] == _eid(S, "company", "Acme")
    assert edge["to_entity_id"] == _eid(S, "sector", "Fintech")
    # The entity event LOSES the property: it is not a column, not a payload key, not
    # materialized flat — the edge is the fact now.
    (acme,) = _by_type(S, "company")
    assert "sector" not in acme["properties"]
    src = _entity_events(S, "company")[-1]
    assert "sector" not in src["payload"]["properties"]


def test_acceptance_two_companies_one_sector_node_two_edges(S):
    S.ingest([_company("Acme", sector="Fintech"), _company("Globex", sector="Fintech")])
    assert len(_by_type(S, "sector")) == 1
    assert len(_rels(S, "in_sector")) == 2


def test_sequential_batches_share_the_concept_node(S):
    S.ingest([_company("Acme", sector="Fintech")])
    S.ingest([_company("Globex", sector="Fintech")])
    assert len(_by_type(S, "sector")) == 1
    assert len(_rels(S, "in_sector")) == 2


def test_case_variants_converge_without_the_resolver(S):
    """HONEST framing: "Fintech"/"FinTech" derive ONE normalized identity (NFKC+casefold), so
    they converge with CG_AUTO_RESOLVE OFF — this is normalization, NOT resolver wiring, and
    must never be cited as proof of the Task 1 dependency (see the punctuation test below)."""
    S.ingest([_company("Acme", sector="Fintech")])
    out = S.ingest([_company("Globex", sector="FinTech")])
    assert "resolution_warnings" not in out          # exact identity hit, not a fuzzy call
    assert len(_by_type(S, "sector")) == 1
    assert len(_rels(S, "in_sector")) == 2


def test_list_valued_property_mints_one_edge_per_item(S):
    out = S.ingest([_company("Acme", technologies=["Postgres", "Redis"])])
    assert out["appended"] == 5                      # source + 2 concepts + 2 edges
    assert {t["properties"]["name"] for t in _by_type(S, "technology")} == {"Postgres", "Redis"}
    assert len(_rels(S, "uses")) == 2
    assert out["reference_expansions"][0]["values"] == 2


def test_empty_values_assert_nothing(S):
    out = S.ingest([_company("Acme", sector="", technologies=[])])
    assert out["appended"] == 1
    assert "reference_expansions" not in out
    assert _by_type(S, "sector") == [] and _by_type(S, "technology") == []
    # the empty keys are still dropped from the stored payload (an empty reference is no fact)
    assert "sector" not in _entity_events(S, "company")[-1]["payload"]["properties"]


def test_non_scalar_item_rejects_the_whole_batch(S):
    S.ingest([_company("Seeded")])
    before = len(list(S._store().read_events()))
    with pytest.raises(ValueError, match="must be a scalar"):
        S.ingest([_company("Acme", sector={"name": "Fintech"})])
    assert len(list(S._store().read_events())) == before     # atomic: log untouched


def test_synonym_keyed_reference_expands(S):
    """Canonicalize-then-expand: `industry` folds to `sector` (Task 3a) BEFORE the reference
    lookup, so the synonym-keyed flat shape expands identically."""
    out = S.ingest([_company("Acme", industry="Fintech")])
    assert out["reference_expansions"][0]["property"] == "sector"
    assert len(_by_type(S, "sector")) == 1
    assert len(_rels(S, "in_sector")) == 1


def test_self_reference_minting_same_type(S):
    S.ingest([_company("Acme", parent="Globex Holdings")])
    names = {c["properties"]["name"] for c in _by_type(S, "company")}
    assert names == {"Acme", "Globex Holdings"}
    (edge,) = _rels(S, "subsidiary_of")
    assert edge["from_entity_id"] == _eid(S, "company", "Acme")
    assert edge["to_entity_id"] == _eid(S, "company", "Globex Holdings")


def test_composite_identity_source_gets_dict_shaped_endpoint(S):
    S.ingest([{"kind": "entity", "entity_type": "metric",
               "payload": {"properties": {"company": "Acme", "name": "revenue",
                                          "period": "2024", "value": "10",
                                          "sector": "Fintech"}}}])
    (edge,) = _rels(S, "metric_in_sector")
    assert edge["from_entity_id"] == _eid(
        S, "metric", {"company": "Acme", "name": "revenue", "period": "2024"})
    assert edge["to_entity_id"] == _eid(S, "sector", "Fintech")


def test_no_reference_props_response_is_byte_identical(S):
    out = S.ingest([{"kind": "entity", "entity_type": "technology", "entity_key": "Kafka",
                     "payload": {"properties": {"name": "Kafka"}}}])
    assert set(out) == {"appended", "entities", "relationships"}
    assert out["appended"] == 1


# ── provenance ───────────────────────────────────────────────────────────────────────────


def test_minted_events_carry_the_source_events_provenance(S):
    S.ingest([{**_company("Acme", sector="Fintech"), "source": "memo", "confidence": 0.8,
               "observed_at": "2026-01-01T00:00:00+00:00"}])
    sec = _entity_events(S, "sector")[-1]
    assert sec["source"] == "memo" and sec["confidence"] == 0.8
    prov = sec["payload"]["_prov"]
    assert prov["observed_at"] == "2026-01-01T00:00:00+00:00"
    assert prov["actor"] and prov["schema_version"]
    edge = [e for e in S._store().read_events() if e["kind"] == "relationship"][-1]
    assert edge["source"] == "memo" and edge["confidence"] == 0.8


# ── the Task 1 wiring (the honest acceptance test) ───────────────────────────────────────


def test_punctuation_variant_folds_and_minted_edge_follows_the_fold_map(S, fold_on):
    """THE acceptance test for the Task 1 dependency: a punctuation variant does NOT normalize
    to the same identity, so only the resolver can converge it. With CG_AUTO_RESOLVE=on the
    minted concept event folds onto the canonical sector, resolved_from records the variant,
    and the minted edge's to_key follows the batch fold map onto the canonical node."""
    S.ingest([_company("Acme", sector="Cyber Security")])
    S.ingest([_company("Globex", sector="Cyber-Security")])
    (sec,) = _by_type(S, "sector")                   # ONE node — the resolver folded
    assert sec["properties"]["name"] == "Cyber Security"
    edges = _rels(S, "in_sector")
    assert len(edges) == 2
    sec_id = _eid(S, "sector", "Cyber Security")
    assert all(e["to_entity_id"] == sec_id for e in edges)   # minted edge followed the fold
    folded = _entity_events(S, "sector")[-1]
    assert folded["payload"]["properties"]["name"] == "Cyber Security"
    assert folded["payload"]["_prov"]["resolved_from"] == "Cyber-Security"


def test_punctuation_variant_warns_when_fold_gated_off(S):
    """The shipped default: the variant creates a second node and the advisory names the
    near-match — same asymmetric-cost posture as every other entity."""
    S.ingest([_company("Acme", sector="Cyber Security")])
    out = S.ingest([_company("Globex", sector="Cyber-Security")])
    assert len(_by_type(S, "sector")) == 2
    assert any(w["entity_type"] == "sector" and w["name"] == "Cyber-Security"
               for w in out["resolution_warnings"])


def test_source_entity_fold_rewrites_the_minted_edge_from_key(S, fold_on):
    """The other direction: the SOURCE company folds, and the minted edge's from_key (spelled
    the pre-fold way at expansion time) must follow the fold map onto the canonical company."""
    S.ingest([_company("Acme Corporation")])
    S.ingest([_company("Acme Corporaton", sector="Fintech")])   # typo folds onto the canonical
    (comp,) = _by_type(S, "company")
    (edge,) = _rels(S, "in_sector")
    assert edge["from_entity_id"] == _eid(S, "company", "Acme Corporation")
    assert edge["to_entity_id"] == _eid(S, "sector", "Fintech")


def test_in_batch_variants_and_minted_concepts_share_the_fold(S, fold_on):
    """Concept minted mid-batch + a variant spelling later in the SAME batch: in-batch
    resolution folds the second concept onto the pending first; both edges land on one node."""
    S.ingest([_company("Acme", sector="Cyber Security"),
              _company("Globex", sector="Cyber-Security")])
    (sec,) = _by_type(S, "sector")
    assert sec["properties"]["name"] == "Cyber Security"
    assert len(_rels(S, "in_sector")) == 2


# ── on_conflict interplay ────────────────────────────────────────────────────────────────


def test_call_level_merge_with_expansion_is_not_ambiguous(S):
    """Minted entity events carry on_conflict='auto' EXPLICITLY, so a call-level
    'merge:<key>' batch with ONE client entity still has exactly one defaulted event —
    expansion must not trip the multi-entity ambiguity guard."""
    S.ingest([_company("Acme Corp")])
    S.ingest([_company("Acme Corporation", sector="Fintech")],
             on_conflict="merge:Acme Corp")
    (comp,) = _by_type(S, "company")
    assert comp["properties"]["name"] == "Acme Corp"
    (edge,) = _rels(S, "in_sector")
    assert edge["from_entity_id"] == _eid(S, "company", "Acme Corp")


def test_call_level_force_new_does_not_reach_minted_concepts(S, fold_on):
    """REST forces on_conflict='force_new' per call; minted concepts must keep 'auto' or the
    punctuation fold above silently stops working through REST."""
    S.ingest([_company("Acme", sector="Cyber Security")])
    S.ingest([_company("Globex", sector="Cyber-Security")], on_conflict="force_new")
    assert len(_by_type(S, "sector")) == 1           # concept still folded


# ── vocabulary / strict mode on non-expanding paths ──────────────────────────────────────


def test_strict_mode_accepts_flat_reference_key_on_direct_append(S, monkeypatch):
    """A reference prop IS declared vocabulary: a non-expanding path (CLI/store-direct/sync)
    appending the flat shape under CG_STRICT_PROPERTIES=reject must not be rejected — while a
    genuinely unknown key still is."""
    monkeypatch.setenv("CG_STRICT_PROPERTIES", "reject")
    s = S._store()
    with s.write_lock():
        s.append_events([_company("Direct Co", sector="Fintech")])   # flat, unexpanded: fine
    with pytest.raises(ValueError, match="unknown propert"):
        with s.write_lock():
            s.append_events([_company("Other Co", ticker="OTHR")])


# ── replay determinism (mandatory guardrail) ─────────────────────────────────────────────


def test_rebuild_equivalence_over_a_log_with_expansions(S, fold_on):
    """Same log => same graph, with expansions (and folds of minted concepts) in the log. The
    expansion decision lives in the log as ordinary events; materialization never re-expands."""
    S.ingest([_company("Acme", sector="Cyber Security", technologies=["Postgres", "Redis"])])
    S.ingest([_company("Globex", sector="Cyber-Security", parent="Acme")])
    S.ingest([{"kind": "entity", "entity_type": "metric",
               "payload": {"properties": {"company": "Acme", "name": "revenue",
                                          "period": "2024", "value": "10",
                                          "sector": "Fintech"}}}])
    s = S._store()

    def _state():
        ents = sorted((e["entity_type"], e["natural_key"], tuple(sorted(e["properties"].items())))
                      for e in s.current_entities())
        rels = sorted((r["rel_key"], r["from_entity_id"], r["to_entity_id"])
                      for r in s.current_relationships())
        return ents, rels

    before = _state()
    with s.write_lock():
        s.replay()                                   # full rebuild from the log
    assert _state() == before


# ── REST parity ──────────────────────────────────────────────────────────────────────────


def test_rest_ingest_expands_references(S, monkeypatch):
    from starlette.testclient import TestClient
    from canongraph.server import build_http_app
    monkeypatch.setenv("CG_AUTH_TOKEN", "secret")
    client = TestClient(build_http_app())
    r = client.post("/api/v1/ingest", headers={"Authorization": "Bearer secret"},
                    json={"events": [_company("Rest Co", sector="Fintech")]})
    assert r.status_code == 200
    assert r.json()["appended"] == 3
    assert len(_by_type(S, "sector")) == 1
    assert len(_rels(S, "in_sector")) == 1
