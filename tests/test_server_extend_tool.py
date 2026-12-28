"""The `extend` MCP tool (spec §7, LLM-drivable schema migration): additive-only, crash-safe,
driven by an INLINE topology spec (YAML string or dict) instead of a CLI `--from-spec` file.

Reuses `_extend_apply` (canongraph/cli.py) — the SAME core `canongraph extend` uses — so this
exercises the tool's wrapping (inline-spec staging, profile targeting, admin gating) without
duplicating coverage of the migration protocol itself (see tests/test_extend_migration.py)."""
import os

import pytest

import canongraph.server as S

_BASE_YAML = """\
vertical: demo
entities:
  - key: company
    label: Company
    properties: [name, hq]
    resolution_keys: [name]
  - key: sector
    label: Sector
    properties: [name]
    resolution_keys: [name]
relationships:
  - key: in_sector
    from: company
    to: sector
    rel_type: IN_SECTOR
    properties: []
queries: []
"""

_EXTENDED_YAML = """\
vertical: demo
entities:
  - key: company
    label: Company
    properties: [name, hq]
    resolution_keys: [name]
  - key: sector
    label: Sector
    properties: [name]
    resolution_keys: [name]
  - key: person
    label: Person
    properties: [name, title]
    resolution_keys: [name]
relationships:
  - key: in_sector
    from: company
    to: sector
    rel_type: IN_SECTOR
    properties: []
queries: []
"""

_NONADDITIVE_YAML = """\
vertical: demo
entities:
  - key: company
    label: Company
    properties: [name, hq]
    resolution_keys: [name]
relationships: []
queries: []
"""


def _write(path, text):
    with open(path, "w") as f:
        f.write(text)
    return path


@pytest.fixture()
def home(tmp_path, monkeypatch):
    monkeypatch.setenv("CANONGRAPH_HOME", str(tmp_path / "cg"))
    for v in ("CG_TOPOLOGY", "CG_DATA_DIR", "CG_BACKEND", "CANONGRAPH_PROFILE", "CG_EMBEDDER",
              "CG_READ_ONLY", "CANONGRAPH_LOCK_MEMORIES"):
        monkeypatch.delenv(v, raising=False)
    S._reset_backend()
    yield tmp_path / "cg"
    S._reset_backend()


def _seed(name, base_dir):
    """Create + activate a named profile on _BASE_YAML, and seed one company/sector/relationship."""
    from canongraph import profile as P
    from canongraph.backends.factory import make_backend
    from canongraph.topology import load_topology
    os.makedirs(base_dir, exist_ok=True)
    base = _write(os.path.join(base_dir, f"base-{name}.yaml"), _BASE_YAML)
    P.create_profile(name, topology_src=base)
    P.set_active_profile(name)
    S._reset_backend()
    r = P.resolve_profile(explicit=name)
    log, graph = make_backend(load_topology(r.topology_path), backend=r.backend,
                              data_dir=r.data_dir)
    try:
        log.append_events([
            {"kind": "entity", "entity_type": "company", "entity_key": "Acme",
             "payload": {"properties": {"name": "Acme", "hq": "NYC"}}},
            {"kind": "entity", "entity_type": "sector", "entity_key": "Cyber",
             "payload": {"properties": {"name": "Cyber"}}},
            {"kind": "relationship",
             "payload": {"rel_key": "in_sector", "from_type": "company", "from_key": "Acme",
                         "to_type": "sector", "to_key": "Cyber"}},
        ])
        log.replay()
    finally:
        log.close()
        graph.close()
    S._reset_backend()
    return r


def test_extend_tool_additive_yaml_string_commits(home, tmp_path):
    r = _seed("m", str(tmp_path))
    out = S.extend(_EXTENDED_YAML)
    assert "error" not in out
    assert any("person" in line for line in out["summary"])

    topo = S.get_topology()
    keys = {e["key"] for e in topo["entities"]}
    assert "person" in keys

    from canongraph import profile as P
    assert P.read_migration(r.root) == {"status": "committed"}
    assert not os.path.exists(r.topology_path + ".bak")


def test_extend_tool_additive_dict_commits(home, tmp_path):
    """`topology` may also be a dict (Claude builds a structure, not a YAML string)."""
    _seed("m", str(tmp_path))
    spec = {
        "vertical": "demo",
        "entities": [
            {"key": "company", "label": "Company", "properties": ["name", "hq"],
             "resolution_keys": ["name"]},
            {"key": "sector", "label": "Sector", "properties": ["name"],
             "resolution_keys": ["name"]},
            {"key": "person", "label": "Person", "properties": ["name", "title"],
             "resolution_keys": ["name"]},
        ],
        "relationships": [
            {"key": "in_sector", "from": "company", "to": "sector", "rel_type": "IN_SECTOR",
             "properties": []},
        ],
        "queries": [],
    }
    out = S.extend(spec)
    assert "error" not in out
    topo = S.get_topology()
    assert "person" in {e["key"] for e in topo["entities"]}


def test_extend_tool_nonadditive_refuses_and_mutates_nothing(home, tmp_path):
    r = _seed("m", str(tmp_path))
    before = open(r.topology_path).read()

    out = S.extend(_NONADDITIVE_YAML)
    assert "error" in out
    assert out.get("violations")
    assert any("sector" in v for v in out["violations"])

    assert open(r.topology_path).read() == before
    keys = {e["key"] for e in S.get_topology()["entities"]}
    assert keys == {"company", "sector"}


def test_extend_tool_dry_run_previews_without_mutating(home, tmp_path):
    r = _seed("m", str(tmp_path))
    before = open(r.topology_path).read()

    out = S.extend(_EXTENDED_YAML, dry_run=True)
    assert out.get("dry_run") is True
    assert any("person" in line for line in out["summary"])

    assert open(r.topology_path).read() == before
    keys = {e["key"] for e in S.get_topology()["entities"]}
    assert keys == {"company", "sector"}
    assert not os.path.exists(r.topology_path + ".bak")


def test_extend_tool_dry_run_nonadditive_reports_violations(home, tmp_path):
    _seed("m", str(tmp_path))
    out = S.extend(_NONADDITIVE_YAML, dry_run=True)
    assert "error" in out
    assert any("sector" in v for v in out["violations"])


def test_extend_tool_data_survives_migration(home, tmp_path):
    """Existing entities survive the graph rebuild under the new (additive) schema."""
    _seed("m", str(tmp_path))
    S.extend(_EXTENDED_YAML)
    hit = S.resolve("Acme", "company")
    assert hit.get("exact") is not None


def test_extend_tool_targets_a_non_active_profile(home, tmp_path):
    """`profile=` migrates a NON-active memory in one call, without switching the working profile —
    the active profile's own schema/data must be completely untouched."""
    from canongraph import profile as P
    r_active = _seed("m", str(tmp_path))
    r_other = _seed("other", str(tmp_path))
    P.set_active_profile("m")
    S._reset_backend()
    assert S._resolved().name == "m"

    out = S.extend(_EXTENDED_YAML, profile="other")
    assert "error" not in out, out

    # the target profile got the new type...
    other_keys = {e["key"] for e in S.get_topology(profile="other")["entities"]}
    assert "person" in other_keys
    # ...the active profile's topology is untouched, and the tool never switched it.
    assert S._resolved().name == "m"
    active_keys = {e["key"] for e in S.get_topology()["entities"]}
    assert active_keys == {"company", "sector"}
    assert P.read_migration(r_other.root) == {"status": "committed"}
    assert not os.path.exists(r_other.topology_path + ".bak")
    assert open(r_active.topology_path).read()   # still loads fine / untouched


def test_extend_tool_suppressed_under_read_only(monkeypatch):
    monkeypatch.setenv("CG_READ_ONLY", "1")
    S._register_write_tools()
    try:
        assert "extend" not in S.mcp._tool_manager._tools
    finally:
        monkeypatch.delenv("CG_READ_ONLY", raising=False)
        S._register_write_tools()


def test_extend_tool_suppressed_under_lock_memories(monkeypatch):
    monkeypatch.setenv("CANONGRAPH_LOCK_MEMORIES", "1")
    S._register_write_tools()
    try:
        registered = S.mcp._tool_manager._tools
        assert "extend" not in registered
        assert "ingest" in registered            # data writes stay available
    finally:
        monkeypatch.delenv("CANONGRAPH_LOCK_MEMORIES", raising=False)
        S._register_write_tools()
