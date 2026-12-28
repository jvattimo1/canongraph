def test_bundled_default_topology_matches_source():
    import pathlib
    root = pathlib.Path("topologies/personal.yaml").read_text()
    bundled = pathlib.Path("canongraph/default_topology.yaml").read_text()
    assert root == bundled, "canongraph/default_topology.yaml is out of sync with topologies/personal.yaml"


def test_bundled_default_topology_is_valid():
    from canongraph.topology import load_topology, validate_topology
    t = load_topology("canongraph/default_topology.yaml")
    assert validate_topology(t) is None or validate_topology(t) == []
    keys = {e.key for e in t.entities}
    assert keys == {"person", "project", "organization", "topic",
                    "capability", "implementation"}


def test_default_topology_loads_via_resources(monkeypatch, tmp_path):
    # Isolate CANONGRAPH_HOME and clear ambient CG_* so resolve_profile auto-creates a fresh
    # 'default' profile seeded from the bundled default_topology.yaml (via importlib.resources),
    # rather than resolving to any pre-existing on-disk default profile.
    monkeypatch.setenv("CANONGRAPH_HOME", str(tmp_path))
    for var in ("CG_TOPOLOGY", "CG_DATA_DIR", "CG_BACKEND", "CANONGRAPH_PROFILE"):
        monkeypatch.delenv(var, raising=False)
    import canongraph.server as S; S._reset_backend()
    t = S._topo()
    assert t.vertical == "personal"
    S._reset_backend()
