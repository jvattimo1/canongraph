from canongraph.topology import load_topology, validate_topology


def test_buyout_pe_has_queries_and_metrics():
    t = load_topology("topologies/buyout-pe.yaml")
    assert validate_topology(t) == []
    assert t.query("deals_in_sector") is not None
    assert "sector" in t.query("deals_in_sector").params
    assert {m.name for m in t.metrics} >= {"gross_margin", "revenue"}
