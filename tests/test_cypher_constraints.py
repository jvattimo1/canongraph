from canongraph.topology import load_topology
from canongraph.project import constraint_statements


def test_constraints_one_per_entity_label():
    t = load_topology("topologies/buyout-pe.yaml")
    stmts = constraint_statements(t)
    assert any("Company" in s and "entity_id" in s and "UNIQUE" in s for s in stmts)
    assert len(stmts) == len(t.entities)
