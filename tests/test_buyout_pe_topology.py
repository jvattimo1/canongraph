from canongraph.topology import load_topology, validate_topology

def test_buyout_pe_loads_and_is_valid():
    t = load_topology("topologies/buyout-pe.yaml")
    assert validate_topology(t) == []
    assert {e.key for e in t.entities} >= {"company", "deal", "sector", "advisor", "metric"}
    assert t.relationship("targets").rel_type == "TARGETS"


def test_metric_identity_includes_owning_company():
    from canongraph.topology import load_topology
    t = load_topology("topologies/buyout-pe.yaml")
    # metric identity must include the owner, else cross-company metrics would merge
    assert t.resolution_map()["metric"] == ["company", "name", "period"]
    metric = t.entity("metric")
    assert "company" in metric.properties   # the identity data must be carried as a property
