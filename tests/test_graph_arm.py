"""The graph arm (Phase 3a, deliverable 2): a third RRF list walked out of the graph.

A chunk that names only the NEIGHBOUR of the queried entity has no words in common with the
question's entity name, so the text arms have little reason to rank it; the arm is how it enters
the candidate pool. Measured on the relationship probes (tests/eval/corpus.py REL_PROBES): @1
0/7 -> 1/7, mean answer rank 3.43 -> 2.29, and answer-bearing recall@1 13/14 -> 14/14.
"""
import pytest


@pytest.fixture()
def S(tmp_path, monkeypatch):
    monkeypatch.setenv("CANONGRAPH_HOME", str(tmp_path / "cg"))
    for v in ("CG_TOPOLOGY", "CG_DATA_DIR", "CG_BACKEND", "CANONGRAPH_PROFILE",
              "CG_READ_ONLY", "CG_STRICT_PROPERTIES", "CG_GRAPH_PRIOR_W", "CG_GRAPH_ARM",
              "CG_GRAPH_ARM_HOPS"):
        monkeypatch.delenv(v, raising=False)
    import canongraph.server as srv
    from canongraph import profile as P
    P.create_profile("arm", topology_src="canongraph/default_topology.yaml")
    P.set_active_profile("arm")
    srv._reset_backend()
    yield srv
    srv._reset_backend()


def _ent(etype, name):
    return {"kind": "entity", "entity_type": etype, "entity_key": name,
            "payload": {"properties": {"name": name}}}


def _rel(rk, ft, fk, tt, tk):
    return {"kind": "relationship", "payload": {"rel_key": rk, "from_type": ft, "from_key": fk,
                                                "to_type": tt, "to_key": tk}}


def _seed(S):
    S.ingest([_ent("project", "Project Aspen"), _ent("organization", "Ridgeline Analytics"),
              _ent("organization", "Northwind Labs"),
              _rel("owned_by", "project", "Project Aspen", "organization", "Ridgeline Analytics")])
    S.ingest_document("hq_r", "Ridgeline Analytics is headquartered in Denver.", source="hq_r")
    S.ingest_document("hq_n", "Northwind Labs is headquartered in Oslo.", source="hq_n")
    for i in range(6):   # filler so the pool is not trivially everything
        S.ingest_document(f"f{i}", f"Unrelated note {i} about garden planning and soil.",
                          source=f"f{i}")


def test_the_arm_ranks_the_neighbours_chunk_and_says_why(S):
    """DELIBERATE-BREAK (applied, failed, restored): graph_arm.reach not expanding past the seeds
    (hops=0 behaviour) — the Ridgeline chunk was never an arm candidate and `graph_arm` vanished
    from it."""
    _seed(S)
    out = S.search("where is the organization that owns Project Aspen headquartered", top_k=5)
    assert out["graph"]["seeds"] == [S._store().find_endpoint_id("project", "Project Aspen")]
    by = {p["source"]: p for p in out["passages"]}
    arm = by["hq_r"]["graph_arm"]
    assert arm["rank"] == 1
    assert arm["via"] == [S._store().find_endpoint_id("organization", "Ridgeline Analytics")]
    assert "graph_arm" not in by.get("hq_n", {})      # not reached: no edge to Northwind
    assert out["passages"][0]["source"] == "hq_r"


def test_the_arm_fails_closed_when_the_query_names_nothing_known(S):
    _seed(S)
    out = S.search("where is the garden soil", top_k=5)
    assert "graph" not in out
    assert all("graph_arm" not in p for p in out["passages"])


def test_turning_the_arm_off_restores_the_two_arm_order(S, monkeypatch):
    _seed(S)
    q = "where is the organization that owns Project Aspen headquartered"
    on = S.search(q, top_k=8)
    assert any("graph_arm" in p for p in on["passages"])
    monkeypatch.setenv("CG_GRAPH_ARM", "off")
    off = S.search(q, top_k=8)
    assert "graph" not in off and all("graph_arm" not in p for p in off["passages"])


def test_matched_terms_are_spans_of_the_returned_text(S):
    """Which words of the question the passage matched, as offsets into the passage text —
    stem-tolerant ("headquarters" ~ "headquartered"), stopwords never highlighted.

    DELIBERATE-BREAK (applied, failed, restored): dropping the stem fallback — "headquartered" was
    not reported for a question saying "headquarters"."""
    _seed(S)
    (p,) = S.search("Ridgeline headquarters", top_k=1)["passages"]
    got = {(t["term"], p["text"][t["start"]:t["end"]]) for t in p["matched_terms"]}
    assert got == {("ridgeline", "Ridgeline"), ("headquarters", "headquartered")}


def test_the_arm_respects_fanout_bounds_and_is_deterministic(S):
    from canongraph import graph_arm
    hub = [_ent("organization", "Hub Org")]
    hub += [_ent("project", f"Project Number {i:03d}") for i in range(60)]
    hub += [_rel("owned_by", "project", f"Project Number {i:03d}", "organization", "Hub Org")
            for i in range(60)]
    S.ingest(hub)
    d = S._link_dictionary()
    seeds, _ = graph_arm.seeds_for("Hub Org", d)
    reached = graph_arm.reach(S._store(), seeds, d.types, set(), hops=2)
    assert len(reached) == 1 + graph_arm.MAX_FANOUT
    assert reached == graph_arm.reach(S._store(), seeds, d.types, set(), hops=2)


def test_rrf_arms_are_weighted():
    """A zero-weight arm contributes nothing; a heavier arm wins a tie it would otherwise split.
    DELIBERATE-BREAK (applied, failed, restored): `_rrf_fuse` ignoring `weights` — the keyword-only
    chunk still ranked first at keyword weight 0."""
    vec = [{"chunk_id": "v", "text": "v"}]
    kw = [{"chunk_id": "k", "text": "k"}]
    both = S_fuse(vec, kw, (1.0, 0.0, 1.0))
    assert [r["chunk_id"] for r in both] == ["v"]
    assert [r["chunk_id"] for r in S_fuse(vec, kw, (1.0, 2.0, 1.0))][0] == "k"


def S_fuse(vec, kw, w):
    from canongraph.server import _rrf_fuse
    return [r for r in _rrf_fuse(vec, kw, 5, weights=w) if r["score"] > 0]


def test_the_weights_come_from_the_environment(monkeypatch):
    from canongraph.server import _rrf_weights
    monkeypatch.setenv("CG_RRF_W_KEYWORD", "0.5")
    monkeypatch.setenv("CG_RRF_W_GRAPH", "nonsense")
    assert _rrf_weights() == (1.0, 0.5, 1.0)


def test_keyword_stopword_filter_is_opt_in(S, monkeypatch):
    S.ingest_document("a", "the the the what is it", source="a")
    S.ingest_document("b", "Bluefin cutover plan", source="b")
    q = "what is the Bluefin plan"
    assert {r["doc_id"] for r in S._store().keyword_search(q, 10)} == {"a", "b"}
    monkeypatch.setenv("CG_FTS_STOPWORDS", "on")
    assert {r["doc_id"] for r in S._store().keyword_search(q, 10)} == {"b"}
    assert S._store().keyword_search("what is the", 10)       # all-stopword query still searches
