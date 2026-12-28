"""W3-10 — Blind spots: make ABSENCE queryable (`canongraph.gaps`).

Both-backend (postgres + sqlite via the `log_store` fixture) tests for the population-derived
structural-norm engine. The design constraint under test throughout is PRECISION: a legitimately
sparse property must NOT be reported, a barely-known stub must NOT be reported, and the whole
seeded graph must yield a handful of gaps, not a firehose.

Seed (buyout-pe topology), 27 entities / 4 populated types:
  * 13 companies, each `in_sector` one sector and targeted by one deal.
    c01..c12 have `hq`; c13 does NOT  -> ONE genuine property gap (12/13 peers have it).
  * 13 deals, each `targets` its company. d01..d12 have an `advised_by` edge; d13 does NOT
    -> ONE genuine relationship gap (12/13 peers have it).
    Only d01..d04 carry `date` (4/13 = 31%) -> a legitimately sparse property, NEVER reported.
  * 1 sector, 1 advisor -> populations below `min_peers`, so no norms are inferred at all.
"""
import pytest

from canongraph import gaps as G
from canongraph.topology import load_topology

TOPO_PATH = "topologies/buyout-pe.yaml"

COMPANIES = [f"Company {i:02d}" for i in range(1, 14)]
DEALS = [f"Deal {i:02d}" for i in range(1, 14)]


@pytest.fixture()
def topo():
    return load_topology(TOPO_PATH)


def _ent(etype, key, props):
    return {"kind": "entity", "entity_type": etype, "entity_key": key,
            "payload": {"properties": props}}


def _rel(rel_key, from_type, from_key, to_type, to_key):
    return {"kind": "relationship",
            "payload": {"rel_key": rel_key, "from_type": from_type, "from_key": from_key,
                        "to_type": to_type, "to_key": to_key}}


def _seed(store):
    events = [_ent("sector", "Software", {"name": "Software"}),
              _ent("advisor", "Big Bank", {"name": "Big Bank"})]
    for i, name in enumerate(COMPANIES):
        props = {"name": name}
        if i < 12:                                   # c13 (index 12) has NO hq -> the gap
            props["hq"] = "Boston"
        events.append(_ent("company", name, props))
        events.append(_rel("in_sector", "company", name, "sector", "Software"))
    for i, codename in enumerate(DEALS):
        props = {"codename": codename}
        if i < 4:                                    # only 4/13 carry a date -> legitimately sparse
            props["date"] = "2026-01-01"
        events.append(_ent("deal", codename, props))
        events.append(_rel("targets", "deal", codename, "company", COMPANIES[i]))
        if i < 12:                                   # d13 has NO advisor -> the relationship gap
            events.append(_rel("advised_by", "deal", codename, "advisor", "Big Bank"))
    store.append_events(events)
    store.apply_incremental()


@pytest.fixture()
def seeded(log_store):
    _seed(log_store)
    return log_store


def _gap(report, entity_type, natural_key_fragment):
    for g in report.to_dict()["gaps"]:
        if g["entity_type"] == entity_type and natural_key_fragment.lower() in g["key"].lower():
            return g
    return None


# ── 1. a genuine gap IS flagged, with correct evidence counts ────────────────────────────────
def test_property_gap_is_flagged_with_evidence(seeded, topo):
    d = G.find_gaps(seeded, topo).to_dict()
    g = _gap(G.find_gaps(seeded, topo), "company", "company 13")
    assert g is not None, f"expected Company 13 to be flagged; got {d['gaps']}"
    m = next(m for m in g["missing"] if m["attribute"] == "hq")
    assert m["kind"] == "property"
    assert (m["peers_with"], m["peers_total"]) == (12, 13)
    assert m["rate"] == pytest.approx(12 / 13, abs=1e-3)
    assert m["source"] == "inferred"
    assert "12/13" in m["evidence"] and "hq" in m["evidence"]


def test_relationship_gap_is_flagged_with_direction(seeded, topo):
    g = _gap(G.find_gaps(seeded, topo), "deal", "deal 13")
    assert g is not None
    m = next(m for m in g["missing"] if m["attribute"] == "advised_by")
    assert m["kind"] == "relationship"
    assert m["direction"] == "out"
    assert (m["peers_with"], m["peers_total"]) == (12, 13)


# ── 2. precision: no firehose on a fully-seeded graph ────────────────────────────────────────
def test_no_firehose_whole_graph_yields_exactly_the_two_real_gaps(seeded, topo):
    d = G.find_gaps(seeded, topo).to_dict()
    assert d["entities_scanned"] == 28          # 13 companies + 13 deals + 1 sector + 1 advisor
    assert d["gaps_total"] == 2, d["gaps"]
    assert {(g["entity_type"], len(g["missing"])) for g in d["gaps"]} == {
        ("company", 1), ("deal", 1)}


def test_legitimately_sparse_property_is_not_flagged(seeded, topo):
    d = G.find_gaps(seeded, topo).to_dict()
    for g in d["gaps"]:
        assert "date" not in _missing_attrs_names(g)
    # ...and `date` never became a norm in the first place (4/13 = 31% < 80%).
    deal_norms = {n["attribute"] for n in d["entity_types"]["deal"]["norms"]}
    assert "date" not in deal_norms


def _missing_attrs_names(gap):
    return {m["attribute"] for m in gap["missing"]}


def test_universal_property_is_not_reported_as_a_norm(seeded, topo):
    # `name`/`codename` are on 13/13 peers: a norm with nothing missing is not actionable, so it
    # is not emitted (and obviously produces no gaps).
    d = G.find_gaps(seeded, topo).to_dict()
    assert "name" not in {n["attribute"] for n in d["entity_types"]["company"]["norms"]}


def test_small_population_infers_no_norms_and_says_so(seeded, topo):
    d = G.find_gaps(seeded, topo).to_dict()
    for etype in ("sector", "advisor"):
        assert d["entity_types"][etype]["norms"] == []
        assert d["entity_types"][etype]["peers"] < G.DEFAULT_MIN_PEERS
    assert any("too few" in n or "min_peers" in n for n in d["notes"])


# ── 3. the activity gate: a brand-new / barely-connected entity is NOT flagged ────────────────
def test_brand_new_stub_is_not_flagged_and_does_not_dilute_the_norm(seeded, topo):
    seeded.append_events([_ent("company", "Company 99", {"name": "Company 99"})])
    seeded.apply_incremental()                       # no hq, no relationships -> a stub
    d = G.find_gaps(seeded, topo).to_dict()

    assert _gap(G.find_gaps(seeded, topo), "company", "company 99") is None
    # and it is excluded from the DENOMINATOR too -- the evidence stays 12/13, not 12/14.
    g = _gap(G.find_gaps(seeded, topo), "company", "company 13")
    m = next(m for m in g["missing"] if m["attribute"] == "hq")
    assert (m["peers_with"], m["peers_total"]) == (12, 13)
    assert d["entity_types"]["company"]["population"] == 14
    assert d["entity_types"]["company"]["peers"] == 13
    assert d["entity_types"]["company"]["gated_out"] == 1


def test_activity_gate_can_be_disabled_explicitly(seeded, topo):
    seeded.append_events([_ent("company", "Company 99", {"name": "Company 99"})])
    seeded.apply_incremental()
    d = G.find_gaps(seeded, topo, min_evidence=0, activity_ratio=0.0).to_dict()
    assert d["entity_types"]["company"]["gated_out"] == 0
    keys = {g["key"] for g in d["gaps"] if g["entity_type"] == "company"}
    assert any("company 99" in k.lower() for k in keys)


# ── 4. demoted facts are excluded from BOTH numerator and denominator ─────────────────────────
def _demote(store, target):
    store.append_events([{"kind": "demotion",
                          "payload": {"target": target, "actor": "test", "tier": "soft"}}])
    store.apply_incremental()


def test_demoted_entity_is_neither_peer_nor_gap(seeded, topo):
    nk = seeded.derive_key("company", {"name": COMPANIES[12]})
    _demote(seeded, {"type": "entity", "entity_type": "company", "natural_key": nk})
    d = G.find_gaps(seeded, topo).to_dict()
    assert _gap(G.find_gaps(seeded, topo), "company", "company 13") is None
    # denominator drops to the 12 trusted peers, all of which HAVE hq -> `hq` is no longer a norm
    assert d["entity_types"]["company"]["peers"] == 12
    assert "hq" not in {n["attribute"] for n in d["entity_types"]["company"]["norms"]}


def test_demoted_relationship_counts_as_absent(seeded, topo):
    # A demoted edge is distrusted structure: it no longer counts as "this peer HAS the
    # relationship", so d01 joins d13 as a gap and the evidence drops from 12/13 to 11/13.
    fnk = seeded.derive_key("deal", {"codename": DEALS[0]})
    tnk = seeded.derive_key("advisor", {"name": "Big Bank"})
    _demote(seeded, {"type": "relationship", "rel_key": "advised_by",
                     "from_type": "deal", "from_natural_key": fnk,
                     "to_type": "advisor", "to_natural_key": tnk})
    report = G.find_gaps(seeded, topo)
    d = report.to_dict()
    norms = {(n["attribute"], n["peers_with"], n["peers_total"])
             for n in d["entity_types"]["deal"]["norms"]}
    assert ("advised_by", 11, 13) in norms
    g = _gap(report, "deal", "deal 01")
    assert g is not None and "advised_by" in _missing_attrs_names(g)


# ── 5. the opt-in topology annotation ────────────────────────────────────────────────────────
def test_absence_of_the_annotation_changes_nothing(seeded, topo):
    plain = G.find_gaps(seeded, load_topology(TOPO_PATH)).to_dict()
    assert plain["gaps_total"] == 2
    for e in load_topology(TOPO_PATH).entities:
        assert e.expected == [] and e.expected_relationships == []


def test_declared_expected_property_overrides_the_inferred_norm(seeded, topo):
    topo.entity("deal").expected = ["date"]
    d = G.find_gaps(seeded, topo).to_dict()
    norm = next(n for n in d["entity_types"]["deal"]["norms"] if n["attribute"] == "date")
    assert norm["source"] == "declared"
    flagged = {g["key"] for g in d["gaps"] if g["entity_type"] == "deal"
               and "date" in _missing_attrs_names(g)}
    assert len(flagged) == 9                    # 13 deals - the 4 that carry a date
    assert "the topology declares" in norm["evidence"]


def test_declared_expected_relationship_replaces_the_inferred_directional_norm(seeded, topo):
    topo.entity("deal").expected_relationships = ["advised_by"]
    d = G.find_gaps(seeded, topo).to_dict()
    norms = [n for n in d["entity_types"]["deal"]["norms"] if n["attribute"] == "advised_by"]
    assert len(norms) == 1, "a declared expectation must not be double-counted with the inferred one"
    assert norms[0]["source"] == "declared"
    assert norms[0]["direction"] == "any"          # declared expectations are direction-agnostic
    flagged = [g for g in d["gaps"] if g["entity_type"] == "deal"
               and "advised_by" in _missing_attrs_names(g)]
    assert len(flagged) == 1                       # still only Deal 13


def test_declared_expectation_bypasses_the_activity_gate(seeded, topo):
    seeded.append_events([_ent("company", "Company 99", {"name": "Company 99"})])
    seeded.apply_incremental()
    topo.entity("company").expected = ["hq"]
    d = G.find_gaps(seeded, topo).to_dict()
    keys = {g["key"] for g in d["gaps"] if g["entity_type"] == "company"}
    assert any("company 99" in k.lower() for k in keys), "a declared rule is the user's, not a guess"


# ── 6. the cap is enforced AND reported (no silent truncation) ────────────────────────────────
def test_cap_is_enforced_and_reported(seeded, topo):
    topo.entity("deal").expected = ["date"]
    d = G.find_gaps(seeded, topo, limit=3).to_dict()
    assert d["capped"] is True
    assert d["limit"] == 3
    assert d["gaps_returned"] == 3 == len(d["gaps"])
    # 9 dateless deals (Deal 13 among them, which ALSO lacks advised_by) + Company 13.
    assert d["gaps_total"] == 10
    assert any("capped" in n.lower() or "truncat" in n.lower() for n in d["notes"])


def test_uncapped_report_says_so(seeded, topo):
    d = G.find_gaps(seeded, topo).to_dict()
    assert d["capped"] is False
    assert d["gaps_returned"] == d["gaps_total"] == 2


# ── 7. knobs ─────────────────────────────────────────────────────────────────────────────────
def test_entity_type_filter(seeded, topo):
    d = G.find_gaps(seeded, topo, entity_type="deal").to_dict()
    assert {g["entity_type"] for g in d["gaps"]} == {"deal"}
    assert set(d["entity_types"]) == {"deal"}


def test_raising_the_threshold_above_the_observed_rate_drops_the_norm(seeded, topo):
    d = G.find_gaps(seeded, topo, threshold=0.95).to_dict()
    assert d["gaps_total"] == 0               # 12/13 = 92.3% no longer clears the bar


def test_min_peers_suppresses_inference_on_a_small_population(seeded, topo):
    d = G.find_gaps(seeded, topo, min_peers=50).to_dict()
    assert d["gaps_total"] == 0
    assert all(t["norms"] == [] for t in d["entity_types"].values())


def test_report_is_deterministic(seeded, topo):
    a = G.find_gaps(seeded, topo).to_dict()
    b = G.find_gaps(seeded, topo).to_dict()
    a.pop("generated_at"); b.pop("generated_at")
    assert a == b


# ── 8. reference-eligible repeated strings (Task 2's read-side companion) ────────────────────
# `find_reference_candidates` counts normalized value cardinalities; the values themselves are
# NEVER returned. Unit tests drive a stub store (current_entities is the only surface it
# touches); one seeded test covers the real store.


class _Stub:
    def __init__(self, ents, rels=()):
        self._e = ents
        self._r = list(rels)

    def current_entities(self):
        return self._e

    def current_relationships(self):
        return self._r


def _row(etype, name, props, demoted=False):
    return {"entity_type": etype, "entity_id": name, "natural_key": f"name={name.lower()}",
            "demoted": demoted, "properties": {"name": name, **props}}


def _mini_topo(**entity_overrides):
    from canongraph.topology import Topology
    entity = {"key": "company", "label": "Company",
              "properties": ["name", "sector", "hq", "arr", "tags"],
              "resolution_keys": ["name"], "property_types": {"arr": "DOUBLE"}}
    entity.update(entity_overrides)
    return Topology.model_validate({
        "vertical": "t",
        "entities": [entity,
                     {"key": "sector", "label": "Sector", "properties": ["name"]}],
        "relationships": [{"key": "in_sector", "from": "company", "to": "sector",
                           "rel_type": "IN_SECTOR"}],
    })


def test_reference_candidate_flagged_with_runnable_fixer():
    ents = [_row("company", f"C{i}", {"sector": "Fintech" if i < 4 else "Health Tech"})
            for i in range(6)]
    (c,) = G.find_reference_candidates(_Stub(ents), _mini_topo())
    assert (c["entity_type"], c["property"]) == ("company", "sector")
    assert c["value_occurrences"] == 6 and c["distinct_values"] == 2
    assert c["most_shared_count"] == 4
    assert c["apply"]["tool"] == "promote_property"
    assert c["apply"]["args"] == {"entity_type": "company", "property": "sector",
                                  "to": "sector", "rel": "has_sector"}


def test_reference_candidate_never_returns_a_stored_value():
    ents = [_row("company", f"C{i}", {"sector": "SECRET-VALUE-xyz"}) for i in range(6)]
    out = G.find_reference_candidates(_Stub(ents), _mini_topo())
    assert out and "SECRET-VALUE-xyz" not in repr(out)     # names and counts ONLY


def test_reference_candidate_counts_normalized_variants_as_one():
    ents = [_row("company", f"C{i}", {"sector": v})
            for i, v in enumerate(["Fintech", "FINTECH", "  fintech ", "Fintech", "Fintech"])]
    (c,) = G.find_reference_candidates(_Stub(ents), _mini_topo())
    assert c["distinct_values"] == 1 and c["most_shared_count"] == 5


def test_distinct_heavy_property_is_not_a_candidate():
    ents = [_row("company", f"C{i}", {"sector": f"Sector {i}"}) for i in range(8)]
    assert G.find_reference_candidates(_Stub(ents), _mini_topo()) == []


def test_small_population_is_not_a_candidate():
    ents = [_row("company", f"C{i}", {"sector": "Fintech"}) for i in range(4)]   # < 5 carriers
    assert G.find_reference_candidates(_Stub(ents), _mini_topo()) == []


def test_identity_numeric_and_numeric_looking_values_are_skipped():
    # `name` is a resolution key; `arr` is a DOUBLE column; `hq` carries numeric-looking strings.
    ents = [_row("company", f"C{i}", {"arr": "10", "hq": "02139"}) for i in range(8)]
    assert G.find_reference_candidates(_Stub(ents), _mini_topo()) == []


def test_already_declared_reference_is_skipped():
    topo = _mini_topo(properties=["name", "hq"],
                      references=[{"property": "sector", "to": "sector", "rel": "in_sector"}])
    # sector values now live in props residue (e.g. post-promote) — never re-suggested.
    ents = [_row("company", f"C{i}", {"sector": "Fintech"}) for i in range(8)]
    assert G.find_reference_candidates(_Stub(ents), topo) == []


def test_demoted_entities_are_excluded():
    ents = [_row("company", f"C{i}", {"sector": "Fintech"}, demoted=(i < 4)) for i in range(8)]
    assert G.find_reference_candidates(_Stub(ents), _mini_topo()) == []   # 4 trusted < 5


def test_list_values_count_per_item():
    ents = [_row("company", f"C{i}", {"tags": ["b2b", "saas"]}) for i in range(3)]
    (c,) = G.find_reference_candidates(_Stub(ents), _mini_topo())
    assert c["property"] == "tags"
    assert c["value_occurrences"] == 6 and c["distinct_values"] == 2


def test_reference_candidates_on_the_seeded_store(seeded, topo):
    """Integration on the real (both-backend) store: every seeded company shares hq 'Boston'
    -> the one qualifying candidate, paired with its fixer."""
    cands = G.find_reference_candidates(seeded, topo)
    assert [(c["entity_type"], c["property"]) for c in cands] == [("company", "hq")]
    assert cands[0]["most_shared_count"] == 12
    assert "Boston" not in repr(cands)


# ── 9. singleton declared types (Task 6) ─────────────────────────────────────────────────────
# A type used EXACTLY once: noise, or a fact that belonged on a type you already have. The two
# precision gates (leaf-only entities; relationships need a same-endpoint sibling in use) are
# what keep this from firing on every hub-and-spoke graph, so they get their own tests.


def _rel_row(rel_key, frm, to, demoted=False):
    return {"rel_key": rel_key, "from_entity_id": frm, "to_entity_id": to, "demoted": demoted,
            "properties": {}}


def _singleton_topo():
    from canongraph.topology import Topology
    return Topology.model_validate({
        "vertical": "t",
        "entities": [
            {"key": "person", "label": "Person", "properties": ["name"],
             "resolution_keys": ["name"]},
            {"key": "company", "label": "Company", "properties": ["name"],
             "resolution_keys": ["name"]},
            {"key": "beverage", "label": "Beverage", "properties": ["name"],
             "resolution_keys": ["name"]},
            {"key": "never_used", "label": "NeverUsed", "properties": ["name"],
             "resolution_keys": ["name"]},
        ],
        "relationships": [
            {"key": "works_at", "from": "person", "to": "company", "rel_type": "WORKS_AT"},
            {"key": "advises", "from": "person", "to": "company", "rel_type": "ADVISES"},
            {"key": "drinks", "from": "person", "to": "beverage", "rel_type": "DRINKS"},
        ],
    })


def _singleton_graph(beverage_edges=1):
    """12 people + 1 company + 1 lone `beverage` (a type the AI invented for one fact)."""
    ents = [_row("person", f"P{i}", {}) for i in range(12)]
    ents.append(_row("company", "Acme", {}))
    ents.append(_row("beverage", "Oat Latte", {}))
    rels = [_rel_row("works_at", f"P{i}", "Acme") for i in range(12)]
    rels += [_rel_row("drinks", f"P{i}", "Oat Latte") for i in range(beverage_edges)]
    return ents, rels


def test_singleton_entity_type_is_flagged_with_a_retract_fixer():
    ents, rels = _singleton_graph()
    out = G.find_singleton_types(_Stub(ents, rels), _singleton_topo())
    (f,) = [x for x in out if x["kind"] == "entity_type"]
    assert (f["type"], f["count"], f["degree"]) == ("beverage", 1, 1)
    assert f["population"] == 14
    assert {a["type"]: a["count"] for a in f["alternatives"]} == {"person": 12, "company": 1}
    assert f["apply"]["tool"] == "retract"
    assert f["apply"]["args"] == {"target": "entity", "entity_type": "beverage",
                                  "key": "Oat Latte"}
    assert "NOT a retype" in f["apply"]["note"]


def test_a_one_node_HUB_type_is_not_a_singleton_finding():
    """THE precision gate. `company` is also used exactly once here — but 12 people point at it,
    so it is a legitimate shared concept. Firing on it would fire on every hub-and-spoke graph."""
    ents, rels = _singleton_graph()
    out = G.find_singleton_types(_Stub(ents, rels), _singleton_topo())
    assert [f["type"] for f in out if f["kind"] == "entity_type"] == ["beverage"]


def test_singleton_is_silent_on_a_graph_too_small_to_mean_anything():
    ents = [_row("person", f"P{i}", {}) for i in range(4)] + [_row("beverage", "Oat Latte", {})]
    assert G.find_singleton_types(_Stub(ents), _singleton_topo()) == []


def test_a_declared_but_unused_type_is_not_reported():
    ents, rels = _singleton_graph()
    out = G.find_singleton_types(_Stub(ents, rels), _singleton_topo())
    assert "never_used" not in {f["type"] for f in out}


def test_demoted_rows_are_excluded_from_singleton_counts():
    ents, rels = _singleton_graph()
    ents.append(_row("beverage", "Cold Brew", {}, demoted=True))   # 2nd beverage, distrusted
    out = G.find_singleton_types(_Stub(ents, rels), _singleton_topo())
    assert [f["type"] for f in out if f["kind"] == "entity_type"] == ["beverage"]


def test_singleton_relationship_type_names_its_same_endpoint_alternatives():
    ents, rels = _singleton_graph()
    rels.append(_rel_row("advises", "P0", "Acme"))       # 1 advises vs 12 works_at, same pair
    out = G.find_singleton_types(_Stub(ents, rels), _singleton_topo())
    (f,) = [x for x in out if x["kind"] == "relationship_type"]
    assert (f["type"], f["count"]) == ("advises", 1)
    assert f["alternatives"] == [{"type": "works_at", "count": 12}]
    assert (f["from_type"], f["to_type"]) == ("person", "company")
    assert f["apply"]["args"] == {"target": "relationship", "rel_key": "advises",
                                  "from_key": "P0", "to_key": "Acme"}
    assert "synonyms: [advises]" in f["apply"]["note"]


def test_a_singleton_relationship_with_no_sibling_on_its_pair_is_silent():
    """`drinks` (person->beverage) is asserted once, but nothing else connects that pair — a
    rare fact, not a misspelling of an existing type. Reporting it offers no remediation."""
    ents, rels = _singleton_graph()
    rels += [_rel_row("works_at", f"P{i}", "Acme") for i in range(12)]   # pad past the gate
    out = G.find_singleton_types(_Stub(ents, rels), _singleton_topo())
    assert [f["type"] for f in out if f["kind"] == "relationship_type"] == []


def test_singleton_types_on_the_seeded_store_is_empty(seeded, topo):
    """The seeded graph's two one-node types (`sector`, `advisor`) are both HUBS — 13 companies
    sit in that sector, 12 deals name that advisor. The correct answer is: nothing to report."""
    assert G.find_singleton_types(seeded, topo) == []


# ── 10. property-key synonym drift (Task 6) ──────────────────────────────────────────────────
# Structural, not lexical: keys that fill one slot are near-mutually-exclusive and together
# cover most of the type. NO value is ever read beyond presence.


def _drift_topo(**overrides):
    from canongraph.topology import Topology
    entity = {"key": "person", "label": "Person",
              "properties": ["name", "role", "title", "position", "email", "headcount"],
              "resolution_keys": ["name"], "property_types": {"headcount": "INT64"}}
    entity.update(overrides)
    return Topology.model_validate({"vertical": "t", "entities": [entity]})


def _drifted_people(role=6, title=4, position=3, extra=None):
    """`role`/`title`/`position` on DISJOINT slices of one 13-person population."""
    rows, i = [], 0
    for key, n in (("role", role), ("title", title), ("position", position)):
        for _ in range(n):
            rows.append(_row("person", f"P{i:02d}", {key: "Engineer", **(extra or {})}))
            i += 1
    return rows


def test_key_drift_clusters_exclusive_keys_with_a_unify_fixer():
    (d,) = G.find_key_drift(_Stub(_drifted_people()), _drift_topo())
    assert (d["entity_type"], d["canonical"]) == ("person", "role")
    assert d["aliases"] == ["position", "title"]
    assert {k["key"]: k["carriers"] for k in d["keys"]} == {"role": 6, "title": 4, "position": 3}
    assert (d["cluster_carriers"], d["population"], d["co_occurrences"]) == (13, 13, 0)
    assert d["coverage"] == 1.0
    assert d["apply"]["tool"] == "unify_property"
    assert d["apply"]["args"] == {"entity_type": "person", "canonical": "role",
                                  "aliases": ["position", "title"]}


def test_key_drift_never_returns_a_stored_value():
    rows = [_row("person", f"P{i}", {"role": "SECRET-VALUE-xyz"}) for i in range(7)]
    rows += [_row("person", f"Q{i}", {"title": "SECRET-VALUE-xyz"}) for i in range(6)]
    out = G.find_key_drift(_Stub(rows), _drift_topo())
    assert out and "SECRET-VALUE-xyz" not in repr(out)     # names and counts ONLY


def test_a_property_that_co_occurs_freely_is_not_dragged_into_the_cluster():
    """`email` is on every person, so it co-occurs with all three drifted keys — a real,
    separate property, and it must not join the slot."""
    (d,) = G.find_key_drift(_Stub(_drifted_people(extra={"email": "e@x.test"})), _drift_topo())
    assert "email" not in {k["key"] for k in d["keys"]}


def test_two_keys_on_the_SAME_entities_are_not_reported():
    """The honest bound: same-entity drift is structurally indistinguishable from two real
    properties. This tool reports nothing rather than guessing."""
    rows = [_row("person", f"P{i}", {"role": "Eng", "title": "Eng"}) for i in range(13)]
    assert G.find_key_drift(_Stub(rows), _drift_topo()) == []


def test_a_chained_cluster_that_is_not_internally_exclusive_is_dropped():
    """`role`/`title` are exclusive and `title`/`position` are exclusive, but `position` sits on
    the very same people as `role`. Connectivity alone would fold all three and propose merging
    two keys that DO co-occur; the clique requirement drops the whole inconsistent cluster."""
    rows = [_row("person", f"P{i}", {"role": "Eng", "position": "Eng"}) for i in range(7)]
    rows += [_row("person", f"Q{i}", {"title": "Eng"}) for i in range(6)]
    assert G.find_key_drift(_Stub(rows), _drift_topo()) == []


def test_a_cluster_that_does_not_cover_the_type_is_not_reported():
    rows = _drifted_people(role=5, title=4, position=0)
    rows += [_row("person", f"X{i}", {}) for i in range(11)]     # 9/20 = 0.45 coverage
    assert G.find_key_drift(_Stub(rows), _drift_topo()) == []


def test_a_key_on_too_few_entities_is_not_a_cluster_member():
    (d,) = G.find_key_drift(_Stub(_drifted_people(role=7, title=4, position=2)), _drift_topo())
    assert d["aliases"] == ["title"]           # `position` (2 carriers) is below the floor


def test_identity_display_and_reference_keys_are_never_cluster_members():
    topo = _drift_topo(properties=["name", "label", "role", "title"],
                       display_property="label", property_types={},
                       references=[{"property": "title", "to": "person", "rel": "has_title"}])
    rows = [_row("person", f"P{i}", {"role": "Eng"}) for i in range(7)]
    rows += [_row("person", f"Q{i}", {"label": "L", "title": "T"}) for i in range(6)]
    assert G.find_key_drift(_Stub(rows), topo) == []


def test_a_declared_synonym_alternate_is_never_re_reported():
    """Run-twice sanity: after `unify_property`, the alias's values survive as residue in
    materialized properties. The check must skip a key the topology already folds."""
    topo = _drift_topo(properties=["name", "role", "position", "email", "headcount"],
                       synonyms={"role": ["title"]})
    rows = _drifted_people()          # still carries `title` residue on 4 people
    (d,) = G.find_key_drift(_Stub(rows), topo)
    assert d["aliases"] == ["position"]        # `title` is already handled, never re-suggested


def test_keys_with_different_column_types_are_never_folded_together():
    topo = _drift_topo(properties=["name", "headcount", "staff_count"],
                       property_types={"headcount": "INT64"})
    rows = [_row("person", f"P{i}", {"headcount": 5}) for i in range(7)]
    rows += [_row("person", f"Q{i}", {"staff_count": "5"}) for i in range(6)]
    assert G.find_key_drift(_Stub(rows), topo) == []


def test_a_cluster_with_no_declared_member_is_skipped():
    topo = _drift_topo(properties=["name"], property_types={})
    rows = _drifted_people()
    assert G.find_key_drift(_Stub(rows), topo) == []


def test_key_drift_on_the_seeded_store_is_empty(seeded, topo):
    assert G.find_key_drift(seeded, topo) == []


def test_new_checks_are_deterministic(seeded, topo):
    for fn in (G.find_singleton_types, G.find_key_drift):
        assert fn(seeded, topo) == fn(seeded, topo)
