from canongraph.topology import Topology, EntityDef, QueryDef, MetricDef, validate_topology

def test_topology_holds_queries_and_metrics():
    t = Topology(
        vertical="v",
        entities=[EntityDef(key="company", label="Company")],
        queries=[QueryDef(id="deals_in_sector", description="d", params=["sector"],
                          cypher="MATCH (n) RETURN n")],
        metrics=[MetricDef(name="gross_margin", unit="%")],
    )
    assert t.query("deals_in_sector").params == ["sector"]
    assert t.query("missing") is None
    assert t.metrics[0].name == "gross_margin"
    assert validate_topology(t) == []

def test_duplicate_query_ids_flagged():
    t = Topology(vertical="v",
                 entities=[EntityDef(key="c", label="C")],
                 queries=[QueryDef(id="q", cypher="X"), QueryDef(id="q", cypher="Y")])
    assert any("duplicate" in i.lower() and "query" in i.lower() for i in validate_topology(t))
