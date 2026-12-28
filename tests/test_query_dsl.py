"""Declarative named queries (canongraph/query_dsl.py) — Phase 1, deliverable 4.

The topology `queries:` catalog used to be Cypher strings run on Kùzu (embedded) or Neo4j (server),
guarded by a regex read-shape check. They are now data — a chain of node/rel steps plus a return
map — compiled to ONE parameterized, bounded SELECT over the log store's own tables. These tests
run every bundled query shape against a real SqliteLogStore + SqliteGraphStore and pin the result
columns and values the old Cypher produced.
"""
import os

import pytest

from canongraph import query_dsl as Q
from canongraph.backends.sqlite_graph_store import LegacyCypherQuery, SqliteGraphStore
from canongraph.backends.sqlite_log_store import SqliteLogStore
from canongraph.topology import load_topology, validate_topology


def _open(tmp_path, topo_path):
    t = load_topology(topo_path)
    log = SqliteLogStore(str(tmp_path / "log.sqlite"), resolution=t.resolution_map(),
                         entity_types=[e.key for e in t.entities],
                         relationships={r.key: (r.from_, r.to) for r in t.relationships},
                         personal_names=t.personal_name_map(),
                         entity_properties=t.entity_property_map(),
                         rel_properties=t.rel_property_map())
    log.init_schema()
    return t, log, SqliteGraphStore(t, log, str(tmp_path / "chunk_vec.sqlite"))


def _e(etype, **props):
    return {"kind": "entity", "entity_type": etype, "entity_key": props.get("name") or
            props.get("codename"), "payload": {"properties": props}}


def _r(key, ft, fk, tt, tk, **props):
    return {"kind": "relationship", "payload": {"rel_key": key, "from_type": ft, "from_key": fk,
                                                "to_type": tt, "to_key": tk, "properties": props}}


def _named(t, g, qid, **params):
    return g.run_named_query(Q.query_spec(t.query(qid)), params)


# ── every bundled query, against real rows ─────────────────────────────────────────────────

def test_buyout_pe_queries(tmp_path):
    t, log, g = _open(tmp_path, "topologies/buyout-pe.yaml")
    log.append_events([
        _e("company", name="Aegis Cloud"), _e("company", name="Zenith"),
        _e("sector", name="Cybersecurity"), _e("deal", codename="Aurora"),
        _e("deal", codename="Borealis"),
        _e("metric", company="Aegis Cloud", name="revenue", period="2024", value="215.0",
           unit="USD_M"),
        _r("targets", "deal", "Aurora", "company", "Aegis Cloud"),
        _r("targets", "deal", "Borealis", "company", "Zenith"),
        _r("in_sector", "company", "Aegis Cloud", "sector", "Cybersecurity"),
        _r("in_sector", "company", "Zenith", "sector", "Cybersecurity"),
        _r("has_metric", "deal", "Aurora", "metric",
           {"company": "Aegis Cloud", "name": "revenue", "period": "2024"}),
    ])
    log.apply_incremental()
    assert _named(t, g, "deals_in_sector", sector="Cybersecurity") == [
        {"deal": "Aurora", "company": "Aegis Cloud"}, {"deal": "Borealis", "company": "Zenith"}]
    rows = _named(t, g, "company_metrics", company="Aegis Cloud")
    assert rows == [{"deal": "Aurora", "metric": "revenue", "value": 215.0, "period": "2024",
                     "unit": "USD_M"}]
    # DOUBLE-typed property comes back as a float even though the event carried a string —
    # the parity the Kùzu column coercion gave (and Neo4j's native types give).
    assert isinstance(rows[0]["value"], float)


def test_demo_queries_rel_union_and_type_of_r(tmp_path):
    t, log, g = _open(tmp_path, "topologies/demo.yaml")
    log.append_events([
        _e("company", name="Acme"), _e("person", name="Ada", role="CEO"),
        _e("person", name="Bob", role="advisor"), _e("person", name="Cy", role="x"),
        _r("leads", "person", "Ada", "company", "Acme"),
        _r("advises", "person", "Bob", "company", "Acme"),
        _e("deal", codename="Aurora"), _e("decision", name="Go", outcome="approved",
                                         date="2024-01-02"),
        _r("about", "decision", "Go", "deal", "Aurora"),
    ])
    log.apply_incremental()
    assert _named(t, g, "people_at_company", company="Acme") == [
        {"person": "Ada", "role": "CEO", "relationship": "LEADS"},
        {"person": "Bob", "role": "advisor", "relationship": "ADVISES"}]
    assert _named(t, g, "decisions_for_deal", deal="Aurora") == [
        {"decision": "Go", "outcome": "approved", "date": "2024-01-02"}]


ASPEN = {"capability": "search", "project": "Aspen"}     # implementation's composite identity
BIRCH = {"capability": "search", "project": "Birch"}


def test_personal_queries_chain_through_a_middle_node_and_aggregate(tmp_path):
    t, log, g = _open(tmp_path, "topologies/personal.yaml")
    log.append_events([
        _e("project", name="Aspen", status="active"), _e("person", name="Tom", role="eng"),
        _e("organization", name="Acme"),
        _r("works_on", "person", "Tom", "project", "Aspen"),
        _r("member_of", "person", "Tom", "organization", "Acme"),
        _e("capability", name="search", kind="feature", summary="hybrid search"),
        _e("implementation", name="aspen-search", capability="search", project="Aspen",
           language="py", stack="fastapi", status="shipped", captured_at="2026-01-01"),
        _e("implementation", name="birch-search", capability="search", project="Birch",
           language="ts", stack="node", status="draft", captured_at="2026-02-01"),
        _r("implements", "implementation", ASPEN, "capability", "search"),
        _r("implements", "implementation", BIRCH, "capability", "search"),
        _r("built_in", "implementation", ASPEN, "project", "Aspen"),
    ])
    log.apply_incremental()
    assert _named(t, g, "projects_for_person", name="Tom") == [
        {"project": "Aspen", "status": "active"}]
    assert _named(t, g, "people_in_org", name="Acme") == [{"person": "Tom", "role": "eng"}]
    assert [r["project"] for r in _named(t, g, "implementations_of_capability",
                                         name="search")] == ["Aspen", "Birch"]
    assert _named(t, g, "capabilities_in_project", name="Aspen") == [
        {"capability": "search", "kind": "feature", "summary": "hybrid search",
         "implementation": "aspen-search"}]
    assert _named(t, g, "capability_catalog") == [
        {"capability": "search", "kind": "feature", "implementations": 2}]


def test_tech_diligence_undirected_distinct_and_rel_properties(tmp_path):
    t, log, g = _open(tmp_path, "topologies/tech-diligence.yaml")
    log.append_events([
        _e("organization", name="Target", kind="company"), _e("organization", name="Rival",
                                                               kind="company"),
        _e("organization", name="Other", kind="company"),
        _r("competes_with", "organization", "Target", "organization", "Rival"),
        _r("competes_with", "organization", "Other", "organization", "Target"),
        _e("person", name="Pat"),
        _r("works_at", "person", "Pat", "organization", "Target", role="CTO"),
    ])
    log.apply_incremental()
    # Undirected: edges stored in EITHER direction count, each competitor once.
    assert _named(t, g, "competitor_set", name="Target") == [
        {"competitor": "Other", "kind": "company"}, {"competitor": "Rival", "kind": "company"}]
    assert _named(t, g, "deal_team") == [{"person": "Pat", "role": "CTO", "organization": "Target"}]


def test_bounded_multi_hop_walks_a_homogeneous_edge(tmp_path):
    t, log, g = _open(tmp_path, "topologies/demo.yaml")
    log.append_events([_e("person", name=n) for n in "ABCD"] + [
        _r("knows", "person", "A", "person", "B"), _r("knows", "person", "B", "person", "C"),
        _r("knows", "person", "C", "person", "D"), _r("knows", "person", "C", "person", "A")])
    log.apply_incremental()
    spec = {"params": ["name"], "match": [
        {"node": "a", "type": "person", "where": {"name": "$name"}},
        {"rel": "knows", "hops": "1..2"}, {"node": "b", "type": "person"}],
        "return": {"reached": "b.name"}, "distinct": True, "order_by": ["reached"]}
    assert g.run_named_query(spec, {"name": "A"}) == [{"reached": "B"}, {"reached": "C"}]
    spec["match"][1]["hops"] = "2..3"
    assert [r["reached"] for r in g.run_named_query(spec, {"name": "A"})] == ["A", "C", "D"]


# ── safety ──────────────────────────────────────────────────────────────────────────────────

def test_values_are_bound_never_spliced(tmp_path):
    """DELIBERATE-BREAK (applied, failed, restored): interpolating the `where` value into the SQL
    text in `_where_sql` — the caller's string appeared verbatim in the statement."""
    t, log, g = _open(tmp_path, "topologies/buyout-pe.yaml")
    log.append_events([_e("sector", name="x"), _e("company", name="c")])
    log.apply_incremental()
    evil = "x' ; DROP TABLE entity; --"
    pq = Q.parse(Q.query_spec(t.query("deals_in_sector")), t)
    sql, args = Q.compile_sql(pq, t, {"sector": evil})
    assert evil not in sql and evil in args
    assert _named(t, g, "deals_in_sector", sector=evil) == []
    assert log.count_entities() == 2          # nothing dropped


def test_every_result_is_bounded(tmp_path):
    t, log, g = _open(tmp_path, "topologies/demo.yaml")
    log.append_events([_e("person", name=f"p{i}") for i in range(30)])
    log.apply_incremental()
    spec = {"match": [{"node": "p", "type": "person"}], "return": {"n": "p.name"}, "limit": 7}
    assert len(g.run_named_query(spec)) == 7
    spec["limit"] = 10 ** 9
    assert Q.parse(spec, t).limit == Q.MAX_ROWS


def test_legacy_cypher_runs_when_translatable_and_is_refused_with_the_way_out_otherwise(tmp_path):
    """Existing memories carry `cypher:` queries in their own topology.yaml. The subset the
    declarative form expresses is translated in memory (canongraph/cypher_translate.py); anything
    else is refused with the migration hint rather than guessed at."""
    t, log, g = _open(tmp_path, "topologies/demo.yaml")
    assert g.run_read_query("MATCH (p:Person) RETURN p.name AS n") == []
    with pytest.raises(LegacyCypherQuery, match="declarative"):
        g.run_read_query("MATCH (p:Person) WITH p RETURN p.name AS n")
    assert g.run_query("RETURN 1 AS ok") == [{"ok": 1}]      # the liveness probe still answers


@pytest.mark.parametrize("bad,why", [
    ({"match": [{"node": "p", "type": "spaceship"}], "return": {"x": "p.name"}}, "unknown entity"),
    ({"match": [{"node": "c", "type": "company"}, {"rel": "leads"}, {"node": "p", "type": "person"}],
      "return": {"x": "p.name"}}, "cannot connect"),
    ({"match": [{"node": "p", "type": "person"}], "return": {"x": "p.salary"}}, "not a declared"),
    ({"match": [{"node": "p", "type": "person", "where": {"name": "$who"}}],
      "return": {"x": "p.name"}}, "not declared in `params`"),
    ({"match": [{"node": "p", "type": "person"}, {"rel": "knows", "hops": "1..9"},
                {"node": "q", "type": "person"}], "return": {"x": "q.name"}}, "hops"),
    ({"match": [{"node": "p", "type": "person"}], "return": {"x": "p.name; DROP"}}, "unsupported"),
    ({"match": [{"node": "p", "type": "person"}], "return": {"x": "p.name"},
      "order_by": ["nope"]}, "order_by"),
])
def test_malformed_or_off_topology_queries_are_load_time_errors(bad, why):
    t = load_topology("topologies/demo.yaml")
    with pytest.raises(Q.QuerySpecError, match=why):
        Q.parse(bad, t)


def test_a_topology_with_a_bad_declarative_query_does_not_validate():
    t = load_topology("topologies/demo.yaml")
    t.queries[0].match[0]["type"] = "spaceship"
    assert any("deals_in_sector" in i for i in validate_topology(t))


def test_every_bundled_topology_query_is_declarative_and_valid():
    import glob
    paths = sorted(glob.glob("topologies/*.yaml") + glob.glob("canongraph/topologies/*.yaml")
                   + ["canongraph/default_topology.yaml"])
    total = 0
    for p in paths:
        t = load_topology(p)
        assert validate_topology(t) == [], p
        for q in t.queries:
            assert q.cypher is None and q.match, f"{p}:{q.id} is still Cypher"
            total += 1
    assert total >= 19


