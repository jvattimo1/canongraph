import pytest
from canongraph.server import get_topology


@pytest.fixture()
def buyout_pe_default(tmp_path, monkeypatch):
    """Isolate CANONGRAPH_HOME and seed the default profile with the buyout-pe sample, so this
    test asserts against a known rich schema (metrics, named queries) regardless of the
    machine's real ~/.canongraph or the generic bundled default starter."""
    monkeypatch.setenv("CANONGRAPH_HOME", str(tmp_path / "cg"))
    for v in ("CG_TOPOLOGY", "CG_DATA_DIR", "CG_BACKEND", "CANONGRAPH_PROFILE"):
        monkeypatch.delenv(v, raising=False)
    from canongraph import profile as P
    P.create_profile("default", topology_src="topologies/buyout-pe.yaml")
    import canongraph.server as S
    S._reset_backend()
    yield
    S._reset_backend()


def test_get_topology_exposes_schema(buyout_pe_default):
    out = get_topology()
    assert out["vertical"] == "buyout-pe"
    assert any(e["label"] == "Company" for e in out["entities"])
    assert any(q["id"] == "deals_in_sector" for q in out["queries"])
    assert any(m["name"] == "gross_margin" for m in out["metrics"])


def test_get_topology_exposes_full_vocabulary(buyout_pe_default):
    """Task 3a-ii: the schema surface IS a product surface — whatever get_topology withholds,
    the capture AI reinvents. Every entity carries resolution_keys; optional annotations
    (property_types, rel properties) are emitted when set and OMITTED when not."""
    out = get_topology()
    ents = {e["key"]: e for e in out["entities"]}
    # resolution_keys: always present — the AI can't form a composite endpoint key without it.
    assert all("resolution_keys" in e for e in out["entities"])
    assert ents["metric"]["resolution_keys"] == ["company", "name", "period"]
    # property_types: emitted when declared, omitted when not.
    assert ents["metric"]["property_types"] == {"value": "DOUBLE", "confidence": "DOUBLE"}
    assert "property_types" not in ents["company"]
    # relationship properties: edges carry properties — the topology must advertise them.
    rels = {r["key"]: r for r in out["relationships"]}
    assert rels["advised_by"]["properties"] == ["role", "fee"]
    assert rels["advised_by"]["property_types"] == {"fee": "DOUBLE"}
    assert "properties" not in rels["targets"]


def test_get_topology_surfaces_synonyms(tmp_path, monkeypatch):
    """Declared synonyms (Task 3a-i) surface in the model-accepted shape, so a mapping AI sees
    the accepted alternates and an extend round-trip preserves them."""
    monkeypatch.setenv("CANONGRAPH_HOME", str(tmp_path / "cg"))
    for v in ("CG_TOPOLOGY", "CG_DATA_DIR", "CG_BACKEND", "CANONGRAPH_PROFILE"):
        monkeypatch.delenv(v, raising=False)
    topo = tmp_path / "syn.yaml"
    topo.write_text("""\
vertical: syn-test
entities:
  - key: person
    label: Person
    properties: [name, role]
    resolution_keys: [name]
    synonyms:
      role: [title, position]
relationships:
  - key: works_at
    from: person
    to: person
    rel_type: WORKS_AT
    synonyms: [employed_by]
""")
    from canongraph import profile as P
    import canongraph.server as S
    P.create_profile("syn", topology_src=str(topo))
    P.set_active_profile("syn")
    S._reset_backend()
    try:
        out = get_topology()
        (person,) = [e for e in out["entities"] if e["key"] == "person"]
        assert person["synonyms"] == {"role": ["title", "position"]}
        (rel,) = out["relationships"]
        assert rel["synonyms"] == ["employed_by"]
    finally:
        S._reset_backend()


def test_get_topology_excludes_engine_policy(buyout_pe_default):
    """Deliberate exclusions: indexes (read-side), pruning (lifecycle), personal_name_keys
    (identity folding is automatic — surfacing it invites client-side pre-normalization)."""
    out = get_topology()
    assert "pruning" not in out
    for e in out["entities"]:
        assert "indexes" not in e
        assert "personal_name_keys" not in e
