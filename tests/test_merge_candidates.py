"""W3-9 — probable duplicates (structural merge candidates), store-level, BOTH backends.

Deterministic entity resolution already folds "Acme / ACME / Acme Corp" into one entity via
normalized resolution keys. These tests cover the ones that SLIP THROUGH: pairs that resolution
cannot see, scored on name similarity PLUS shared-neighborhood overlap.

The safety-critical property under test is the REGIME SPLIT: a name-similar pair may be proposed
for a destructive `merge`, while a LOW-name-similarity pair (found only by neighborhood overlap)
never can be — it is only ever proposed as a provisional, retractable `suspected_same_as` link.
That is enforced numerically as well as by branch: with the overlap term capped at half the
remaining headroom, the best possible structural-only score (0.6 + 0.4*0.5 = 0.8) sits below the
merge bar (0.85), so no amount of neighborhood evidence can push a low-name pair into a merge.

Run against Postgres AND SQLite via the `log_store` fixture (see tests/test_prune_promote.py).
"""
import pytest

import canongraph.server as S
from canongraph.topology import Topology


# ── event builders (buyout-pe topology: company/deal/sector, the log_store fixture's schema) ──
def _co(name, hq=None):
    props = {"name": name}
    if hq:
        props["hq"] = hq
    return {"kind": "entity", "entity_type": "company", "entity_key": name,
            "payload": {"properties": props}}


def _deal(codename):
    return {"kind": "entity", "entity_type": "deal", "entity_key": codename,
            "payload": {"properties": {"codename": codename}}}


def _sector(name):
    return {"kind": "entity", "entity_type": "sector", "entity_key": name,
            "payload": {"properties": {"name": name}}}


def _targets(deal, company):
    return {"kind": "relationship",
            "payload": {"rel_key": "targets", "from_type": "deal", "from_key": deal,
                        "to_type": "company", "to_key": company}}


def _in_sector(company, sector):
    return {"kind": "relationship",
            "payload": {"rel_key": "in_sector", "from_type": "company", "from_key": company,
                        "to_type": "sector", "to_key": sector}}


def _write(store, events):
    store.append_events(events)
    store.apply_incremental()


def _pairs(result):
    """{frozenset of the two display names} -> candidate, for order-free assertions."""
    return {frozenset((c["a"]["name"], c["b"]["name"])): c for c in result["candidates"]}


def _pair(result, one, other):
    return _pairs(result).get(frozenset((one, other)))


# ── 1. an obvious duplicate pair IS found (and proposed for merge) ────────────────────────────
def test_obvious_duplicate_pair_is_found(log_store):
    """'Acme Corp' and 'Acme Corporation' are two live entities (deterministic resolution keyed
    them differently, so it never folded them). Name similarity 0.72 alone is BELOW the confident
    bar — the two shared deals are what carry it over, which is the whole point of the tool."""
    _write(log_store, [
        _co("Acme Corp"), _co("Acme Corporation"), _co("Globex"),
        _deal("Everest"), _deal("Rainier"),
        _targets("Everest", "Acme Corp"), _targets("Rainier", "Acme Corp"),
        _targets("Everest", "Acme Corporation"), _targets("Rainier", "Acme Corporation"),
    ])
    res = S._merge_candidates_impl(log_store, entity_type="company")
    c = _pair(res, "Acme Corp", "Acme Corporation")
    assert c is not None, res["candidates"]
    assert c["regime"] == "name_similar"
    assert c["action"] == "merge"
    assert c["score"] >= S._MERGE_CONFIDENT_MIN
    # the suggestion must be auditable: the SHARED EVIDENCE that justifies it
    assert c["shared_count"] == 2
    assert {n["name"] for n in c["shared_neighbors"]} == {"Everest", "Rainier"}
    assert all("targets" in n["rel_keys"] for n in c["shared_neighbors"])
    # and a ready-to-run call against the EXISTING destructive tool (this tool never writes)
    assert c["apply"]["tool"] == "merge"
    assert {c["apply"]["args"]["winner_key"], c["apply"]["args"]["loser_key"]} == {
        "Acme Corp", "Acme Corporation"}
    assert c["apply"]["args"]["entity_type"] == "company"


# ── 2. two genuinely-different same-type entities are NOT candidates ──────────────────────────
def test_genuinely_different_entities_are_not_candidates(log_store):
    """Same entity_type, different names, disjoint neighborhoods -> neither gate opens."""
    _write(log_store, [
        _co("Globex"), _co("Initech"),
        _deal("Everest"), _deal("Rainier"),
        _targets("Everest", "Globex"), _targets("Rainier", "Initech"),
    ])
    res = S._merge_candidates_impl(log_store, entity_type="company")
    assert _pair(res, "Globex", "Initech") is None
    assert res["candidates"] == []


def test_shared_neighbors_alone_do_not_pair_unrelated_names_below_the_floor(log_store):
    """ONE shared neighbor is not corroboration — a single hub (everyone's sector) must not make
    every company a duplicate of every other. The structural regime needs overlap >= 0.5 AND at
    least 2 shared neighbors."""
    _write(log_store, [
        _co("Globex"), _co("Initech"), _sector("Software"),
        _deal("Everest"), _deal("Rainier"),
        _in_sector("Globex", "Software"), _in_sector("Initech", "Software"),
        _targets("Everest", "Globex"), _targets("Rainier", "Initech"),
    ])
    res = S._merge_candidates_impl(log_store, entity_type="company")
    assert _pair(res, "Globex", "Initech") is None


# ── 3. neighbor overlap RAISES the score (it is a booster, never a damper) ────────────────────
def test_neighbor_overlap_raises_the_score(log_store):
    """Two pairs of comparable name similarity (0.72 / 0.73): the connected one is boosted over
    the merge bar by its shared neighborhood, the isolated one scores exactly its name similarity
    and stays at `review`. Same store, same run — the only difference is the neighborhood."""
    _write(log_store, [
        _co("Acme Corp"), _co("Acme Corporation"),
        _co("Vertex Labs"), _co("Vertex Laboratories"),
        _deal("Everest"), _deal("Rainier"),
        _targets("Everest", "Acme Corp"), _targets("Rainier", "Acme Corp"),
        _targets("Everest", "Acme Corporation"), _targets("Rainier", "Acme Corporation"),
    ])
    res = S._merge_candidates_impl(log_store, entity_type="company")
    connected = _pair(res, "Acme Corp", "Acme Corporation")
    isolated = _pair(res, "Vertex Labs", "Vertex Laboratories")
    assert connected is not None and isolated is not None
    assert connected["neighbor_overlap"] == 1.0
    assert isolated["neighbor_overlap"] == 0.0
    # the boost, precisely: score == name_similarity when there is no overlap, strictly greater
    # (and merge-worthy) when there is.
    assert isolated["score"] == pytest.approx(isolated["name_similarity"])
    assert connected["score"] > connected["name_similarity"]
    assert connected["action"] == "merge" and isolated["action"] == "review"
    assert res["candidates"][0] is not None and res["candidates"][0]["score"] >= isolated["score"]


def test_pair_score_is_monotone_and_bounded():
    """The scoring formula itself: monotone in both signals, never exceeds 1, and NEVER lets a
    low-name pair reach the merge bar however perfect its neighborhood overlap."""
    assert S._merge_pair_score(0.72, 0.0) == pytest.approx(0.72)
    assert S._merge_pair_score(0.72, 1.0) > S._merge_pair_score(0.72, 0.5)
    assert S._merge_pair_score(0.72, 0.5) > S._merge_pair_score(0.72, 0.0)
    assert S._merge_pair_score(0.9, 0.4) > S._merge_pair_score(0.7, 0.4)
    assert S._merge_pair_score(1.0, 1.0) <= 1.0
    # the safety invariant: the ceiling of the structural-only regime is below the merge bar
    ceiling = S._merge_pair_score(S._MERGE_NAME_MIN, 1.0)
    assert ceiling < S._MERGE_CONFIDENT_MIN


# ── 4. the LOW-name-similarity regime: retractable link, never a destructive merge ────────────
def test_low_name_similarity_pair_is_never_proposed_for_merge(log_store):
    """The class this tool uniquely adds — and the one most prone to a confident FALSE merge.
    Two companies with nothing in common by name but an identical neighborhood are surfaced, and
    the recommendation is the provisional, retractable link, never `merge`/`alias`."""
    _write(log_store, [
        _co("Northwind Trading"), _co("Blue Harbor Group"),
        _deal("Everest"), _deal("Rainier"), _sector("Logistics"),
        _targets("Everest", "Northwind Trading"), _targets("Rainier", "Northwind Trading"),
        _in_sector("Northwind Trading", "Logistics"),
        _targets("Everest", "Blue Harbor Group"), _targets("Rainier", "Blue Harbor Group"),
        _in_sector("Blue Harbor Group", "Logistics"),
    ])
    res = S._merge_candidates_impl(log_store, entity_type="company")
    c = _pair(res, "Northwind Trading", "Blue Harbor Group")
    assert c is not None, res["candidates"]
    assert c["name_similarity"] < S._MERGE_NAME_MIN
    assert c["regime"] == "structural_only"
    assert c["action"] == "link_suspected_same_as"
    assert c["score"] < S._MERGE_CONFIDENT_MIN
    assert c["shared_count"] == 3
    # nothing destructive is ever proposed for this regime
    assert all(x["action"] != "merge" for x in res["candidates"] if x["regime"] == "structural_only")


def test_suspected_same_as_link_is_actionable_only_when_the_topology_declares_it(log_store):
    """The provisional link is an ORDINARY relationship event (retractable, sync-replicable) — so
    it must be DECLARED in the topology like any other edge. Without a declaration the tool says
    so instead of handing over a payload `ingest` would reject."""
    _write(log_store, [
        _co("Northwind Trading"), _co("Blue Harbor Group"),
        _deal("Everest"), _deal("Rainier"),
        _targets("Everest", "Northwind Trading"), _targets("Rainier", "Northwind Trading"),
        _targets("Everest", "Blue Harbor Group"), _targets("Rainier", "Blue Harbor Group"),
    ])
    # buyout-pe declares no self-referential company edge -> no runnable payload, honest note.
    res = S._merge_candidates_impl(log_store, entity_type="company")
    c = _pair(res, "Northwind Trading", "Blue Harbor Group")
    assert c["apply"]["tool"] is None
    assert "suspected_same_as" in c["apply"]["note"]

    declared = Topology.model_validate({
        "vertical": "buyout-pe",
        "entities": [{"key": "company", "label": "Company", "properties": ["name"],
                      "resolution_keys": ["name"]}],
        "relationships": [{"key": "suspected_same_as", "from": "company", "to": "company",
                           "rel_type": "SUSPECTED_SAME_AS"}],
    })
    res2 = S._merge_candidates_impl(log_store, entity_type="company", topology=declared)
    c2 = _pair(res2, "Northwind Trading", "Blue Harbor Group")
    assert c2["apply"]["tool"] == "ingest"
    ev = c2["apply"]["args"]["events"][0]
    assert ev["kind"] == "relationship"                     # ordinary event => retractable
    assert ev["payload"]["rel_key"] == "suspected_same_as"
    assert ev["payload"]["from_type"] == ev["payload"]["to_type"] == "company"
    assert ev["confidence"] < 1.0                           # provisional, prunable


# ── 5. the scan cap is ENFORCED and REPORTED (no silent truncation) ───────────────────────────
def test_scan_cap_is_enforced_and_reported(log_store, monkeypatch):
    _write(log_store, [_co(f"Company {i}") for i in range(6)])
    monkeypatch.setenv("CG_MERGE_SCAN", "2")
    res = S._merge_candidates_impl(log_store, entity_type="company")
    assert res["scanned"] == 2
    assert res["capped"] is True
    assert res["caps"]["entity_scan"] == 2
    monkeypatch.setenv("CG_MERGE_SCAN", "500")
    full = S._merge_candidates_impl(log_store, entity_type="company")
    assert full["scanned"] == 6
    assert full["capped"] is False


def test_pair_budget_is_enforced_and_reported(log_store, monkeypatch):
    """The pair budget bounds the comparison work (no unbounded O(n^2) scan) and, like every
    other cap in this repo, is reported rather than silently applied."""
    _write(log_store, [_co(f"Acme Unit {i}") for i in range(8)])
    monkeypatch.setenv("CG_MERGE_PAIR_CAP", "3")
    res = S._merge_candidates_impl(log_store, entity_type="company")
    assert res["pairs_scored"] == 3
    assert res["capped"] is True
    assert res["caps"]["pairs"] == 3


def test_oversized_blocks_are_skipped_and_reported(log_store, monkeypatch):
    """Above the brute-force floor the pair generator blocks on shared name tokens / shared
    neighbors. A hub block bigger than the block cap is skipped — and REPORTED, so the caller
    knows recall was bounded rather than believing the graph is clean."""
    _write(log_store, [_co(f"Acme Unit {i}") for i in range(8)])
    monkeypatch.setenv("CG_MERGE_BRUTE_MAX", "2")   # force the blocked path
    monkeypatch.setenv("CG_MERGE_BLOCK_CAP", "3")   # every 'acme'/'unit' block is oversized
    res = S._merge_candidates_impl(log_store, entity_type="company")
    assert res["capped"] is True
    assert res["caps"]["skipped_blocks"], res["caps"]
    assert {b["kind"] for b in res["caps"]["skipped_blocks"]} == {"name_token"}
    assert "blocking" in res["limits"].lower()


# ── 6. already-merged / already-aliased entities do not resurface ─────────────────────────────
def test_merged_entities_do_not_resurface_as_candidates(log_store):
    _write(log_store, [
        _co("Acme Corp"), _co("Acme Corporation"),
        _deal("Everest"), _deal("Rainier"),
        _targets("Everest", "Acme Corp"), _targets("Rainier", "Acme Corp"),
        _targets("Everest", "Acme Corporation"), _targets("Rainier", "Acme Corporation"),
    ])
    assert _pair(S._merge_candidates_impl(log_store, entity_type="company"),
                 "Acme Corp", "Acme Corporation") is not None
    log_store.append_events([{"kind": "merge", "payload": {
        "entity_type": "company", "winner_key": "Acme Corp", "loser_key": "Acme Corporation",
        "actor": "tester"}}])
    log_store.replay()
    res = S._merge_candidates_impl(log_store, entity_type="company")
    assert res["candidates"] == []
    assert _pair(res, "Acme Corp", "Acme Corporation") is None


def test_aliased_keys_do_not_resurface_as_candidates(log_store):
    """An alias makes the alternate key resolve onto the canonical entity — a later ingest under
    that key must NOT mint a second entity, so there is no pair left to propose."""
    _write(log_store, [_co("Vertex Labs")])
    log_store.append_events([{"kind": "alias", "payload": {
        "entity_type": "company", "canonical_key": "Vertex Labs",
        "alias_key": "Vertex Laboratories", "actor": "tester"}}])
    log_store.replay()
    _write(log_store, [_co("Vertex Laboratories")])
    res = S._merge_candidates_impl(log_store, entity_type="company")
    assert _pair(res, "Vertex Labs", "Vertex Laboratories") is None
    assert res["candidates"] == []


# ── 7. safety details ─────────────────────────────────────────────────────────────────────────
def test_contradicting_evidence_downgrades_a_confident_merge():
    """Two CONTRADICTIONS never let a destructive merge be proposed, however high the score:
    a direct edge between the pair (you rarely record an edge from a thing to itself), and
    differing numbers in otherwise near-identical names ('Fund 2020' / 'Fund 2021')."""
    assert S._merge_action("name_similar", 0.90, contradicted=False) == "merge"
    assert S._merge_action("name_similar", 0.90, contradicted=True) == "review"
    assert S._merge_action("name_similar", 0.70, contradicted=False) == "review"
    assert S._merge_action("structural_only", 0.70, contradicted=False) == "link_suspected_same_as"
    assert S._merge_action("structural_only", 0.70, contradicted=True) == "review"


def test_differing_numbers_are_a_contradiction_not_a_duplicate(log_store):
    """'Fund 2020' vs 'Fund 2021' scores 0.89 on name alone — above the merge bar. Sequential/
    versioned names are the classic confident-but-wrong merge; they are surfaced for review, never
    proposed for merge."""
    _write(log_store, [_co("Fund 2020"), _co("Fund 2021")])
    c = _pair(S._merge_candidates_impl(log_store, entity_type="company"),
              "Fund 2020", "Fund 2021")
    assert c is not None
    assert c["score"] >= S._MERGE_CONFIDENT_MIN     # the score alone would say "merge"
    assert c["numeric_conflict"] is True
    assert c["action"] == "review"                  # ...the contradiction says otherwise
    assert "number" in c["why"].lower()


def test_disagreeing_properties_downgrade_a_confident_merge(log_store):
    """Same shared neighborhood, near-identical names — but the two records disagree on `hq`.
    That is evidence (not proof) they are different things, so the merge is held for review and
    the disagreement is reported as part of the evidence."""
    _write(log_store, [
        _co("Acme Corp", hq="London"), _co("Acme Corporation", hq="Berlin"),
        _deal("Everest"), _deal("Rainier"),
        _targets("Everest", "Acme Corp"), _targets("Rainier", "Acme Corp"),
        _targets("Everest", "Acme Corporation"), _targets("Rainier", "Acme Corporation"),
    ])
    c = _pair(S._merge_candidates_impl(log_store, entity_type="company"),
              "Acme Corp", "Acme Corporation")
    assert c["score"] >= S._MERGE_CONFIDENT_MIN          # the score alone would say "merge"
    conflict, = c["property_conflicts"]
    assert conflict["property"] == "hq"
    assert {conflict["a"], conflict["b"]} == {"London", "Berlin"}
    assert c["action"] == "review"
    assert "hq" in c["why"]


def test_identity_properties_are_not_counted_as_a_conflict(log_store):
    """The identifying property is EXACTLY what differs between two duplicates — counting it as a
    contradiction would veto every merge this tool exists to propose."""
    _write(log_store, [
        _co("Acme Corp", hq="London"), _co("Acme Corporation", hq="London"),
        _deal("Everest"), _deal("Rainier"),
        _targets("Everest", "Acme Corp"), _targets("Rainier", "Acme Corp"),
        _targets("Everest", "Acme Corporation"), _targets("Rainier", "Acme Corporation"),
    ])
    c = _pair(S._merge_candidates_impl(log_store, entity_type="company"),
              "Acme Corp", "Acme Corporation")
    assert c["property_conflicts"] == []
    assert c["action"] == "merge"


def test_directly_related_is_reported(log_store):
    """buyout-pe declares no same-type edge, so this pair cannot be directly related — the flag is
    still reported, since it is part of the evidence a caller audits."""
    _write(log_store, [_co("Acme Corp"), _co("Acme Corporation")])
    c = _pair(S._merge_candidates_impl(log_store, entity_type="company"),
              "Acme Corp", "Acme Corporation")
    assert c["directly_related"] is False


def test_pairs_are_same_type_only_and_ranked(log_store):
    _write(log_store, [_co("Acme Corp"), _co("Acme Corporation"), _co("Vertex Labs"),
                       _co("Vertex Laboratories"), _sector("Acme Corp Sector")])
    res = S._merge_candidates_impl(log_store)
    assert res["candidates"], res
    for c in res["candidates"]:
        assert c["a"]["entity_type"] == c["b"]["entity_type"]
    scores = [c["score"] for c in res["candidates"]]
    assert scores == sorted(scores, reverse=True)


def test_limit_and_min_score_filter(log_store):
    _write(log_store, [_co("Acme Corp"), _co("Acme Corporation"), _co("Vertex Labs"),
                       _co("Vertex Laboratories")])
    assert len(S._merge_candidates_impl(log_store, limit=1)["candidates"]) == 1
    hi = S._merge_candidates_impl(log_store, min_score=0.99)
    assert hi["candidates"] == []
    assert hi["candidate_count"] == 0


def test_empty_graph_is_not_an_error(log_store):
    res = S._merge_candidates_impl(log_store)
    assert res["candidates"] == [] and res["capped"] is False and res["scanned"] == 0
