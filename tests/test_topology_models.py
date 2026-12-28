from canongraph.topology import Topology, EntityDef, RelationshipDef

def test_topology_parses_entities_and_relationships():
    t = Topology(
        vertical="buyout-pe",
        entities=[
            EntityDef(key="company", label="Company", properties=["name", "hq"]),
            EntityDef(key="deal", label="Deal", properties=["codename"]),
        ],
        relationships=[
            RelationshipDef(key="targets", from_="deal", to="company", rel_type="TARGETS"),
        ],
    )
    assert t.entity("company").label == "Company"
    assert t.relationship("targets").rel_type == "TARGETS"
    assert t.entity("missing") is None


def test_resolution_map_exposes_keys_per_entity_type():
    from canongraph.topology import Topology, EntityDef
    t = Topology(vertical="demo", entities=[
        EntityDef(key="company", label="Company", properties=["name"], resolution_keys=["name"]),
        EntityDef(key="metric", label="Metric", properties=["company", "name", "period"],
                  resolution_keys=["company", "name", "period"]),
    ])
    assert t.resolution_map() == {"company": ["name"], "metric": ["company", "name", "period"]}
