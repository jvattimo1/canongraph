import textwrap
from canongraph.topology import load_topology

def test_load_topology_from_yaml(tmp_path):
    p = tmp_path / "t.yaml"
    p.write_text(textwrap.dedent("""
        vertical: buyout-pe
        entities:
          - key: company
            label: Company
            properties: [name, hq]
            resolution_keys: [name]
          - key: deal
            label: Deal
            properties: [codename]
        relationships:
          - key: targets
            from: deal
            to: company
            rel_type: TARGETS
    """))
    t = load_topology(str(p))
    assert t.vertical == "buyout-pe"
    assert t.entity("company").properties == ["name", "hq"]
    assert t.relationship("targets").from_ == "deal"
