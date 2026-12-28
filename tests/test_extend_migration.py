import copy
import os

import pytest

from canongraph.topology import Topology


# ------------------------------------------------------------------ e2e fixtures

@pytest.fixture()
def home(monkeypatch, tmp_path):
    """Isolated CANONGRAPH_HOME with ambient CG_*/profile env cleared (same pattern as A1)."""
    monkeypatch.setenv("CANONGRAPH_HOME", str(tmp_path))
    for var in ("CG_TOPOLOGY", "CG_DATA_DIR", "CG_BACKEND", "CANONGRAPH_PROFILE", "CG_EMBEDDER"):
        monkeypatch.delenv(var, raising=False)
    return str(tmp_path)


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

# base + a NEW entity type (person) and a NEW relationship type (advises) — additive.
_EXTENDED_YAML = _BASE_YAML.rstrip() + """
  - key: person
    label: Person
    properties: [name, title]
    resolution_keys: [name]
"""


def _write(path, text):
    with open(path, "w") as f:
        f.write(text)
    return path


def _make_extended_yaml(base_dir):
    """A valid extension of _BASE_YAML: adds a `person` entity and an `advises` relationship."""
    text = (
        "vertical: demo\n"
        "entities:\n"
        "  - key: company\n    label: Company\n    properties: [name, hq]\n    resolution_keys: [name]\n"
        "  - key: sector\n    label: Sector\n    properties: [name]\n    resolution_keys: [name]\n"
        "  - key: person\n    label: Person\n    properties: [name, title]\n    resolution_keys: [name]\n"
        "relationships:\n"
        "  - key: in_sector\n    from: company\n    to: sector\n    rel_type: IN_SECTOR\n    properties: []\n"
        "  - key: advises\n    from: person\n    to: company\n    rel_type: ADVISES\n    properties: []\n"
        "queries: []\n")
    return _write(os.path.join(base_dir, "extended.yaml"), text)


def _make_nonadditive_yaml(base_dir):
    """Removes the `sector` entity — a non-additive change extend must refuse."""
    text = (
        "vertical: demo\n"
        "entities:\n"
        "  - key: company\n    label: Company\n    properties: [name, hq]\n    resolution_keys: [name]\n"
        "relationships: []\n"
        "queries: []\n")
    return _write(os.path.join(base_dir, "nonadditive.yaml"), text)


def _seed(name, base_dir, backend="embedded"):
    """Create profile `name` on _BASE_YAML and seed a company/sector/relationship/document."""
    from canongraph import profile as P
    from canongraph.backends.factory import make_backend
    from canongraph.topology import load_topology
    base = _write(os.path.join(base_dir, "base.yaml"), _BASE_YAML)
    P.create_profile(name, topology_src=base, backend=backend)
    P.set_active_profile(name)
    r = P.resolve_profile(explicit=name)
    log, graph = make_backend(load_topology(r.topology_path),
                              backend=r.backend, data_dir=r.data_dir)
    try:
        log.append_events([
            {"kind": "entity", "entity_type": "company", "entity_key": "Acme",
             "payload": {"properties": {"name": "Acme", "hq": "NYC"}}},
            {"kind": "entity", "entity_type": "sector", "entity_key": "Cyber",
             "payload": {"properties": {"name": "Cyber"}}},
            {"kind": "relationship",
             "payload": {"rel_key": "in_sector", "from_type": "company", "from_key": "Acme",
                         "to_type": "sector", "to_key": "Cyber"}},
            {"kind": "document",
             "payload": {"doc_id": "d1", "source": "memo", "text": "Acme is a cyber company.",
                         "links": [{"entity_type": "company", "entity_key": "Acme"}]}},
        ])
        log.replay()
    finally:
        log.close()
        graph.close()
    return r


def _graph_company_count(r):
    from canongraph.backends.factory import make_backend
    from canongraph.topology import load_topology
    log, graph = make_backend(load_topology(r.topology_path),
                              backend=r.backend, data_dir=r.data_dir)
    try:
        rows = graph.run_named_query({"match": [{"node": "c", "type": "company"}],
                                      "return": {"n": "count(c)"}})
        return rows[0]["n"] if rows else 0
    finally:
        log.close()
        graph.close()


def _base_topology():
    """A small valid topology with one entity, one relationship, and a typed property."""
    return Topology.model_validate({
        "vertical": "demo",
        "entities": [
            {"key": "company", "label": "Company",
             "properties": ["name", "hq", "arr"],
             "resolution_keys": ["name"],
             "property_types": {"arr": "DOUBLE"}},
            {"key": "sector", "label": "Sector",
             "properties": ["name"], "resolution_keys": ["name"]},
        ],
        "relationships": [
            {"key": "in_sector", "from": "company", "to": "sector",
             "rel_type": "IN_SECTOR", "properties": ["since"]},
        ],
    })


# ------------------------------------------------------------------ additive_diff

def test_identity_is_additive():
    from canongraph.migrate import additive_diff
    t = _base_topology()
    assert additive_diff(t, t) == []


def test_adding_entity_is_additive():
    from canongraph.migrate import additive_diff
    old = _base_topology()
    new = copy.deepcopy(old)
    new.entities.append(
        Topology.model_validate({
            "vertical": "demo",
            "entities": [{"key": "person", "label": "Person",
                          "properties": ["name"], "resolution_keys": ["name"]}],
        }).entities[0])
    assert additive_diff(old, new) == []


def test_adding_relationship_is_additive():
    from canongraph.migrate import additive_diff
    old = _base_topology()
    new = copy.deepcopy(old)
    new.relationships.append(
        Topology.model_validate({
            "vertical": "demo",
            "entities": [{"key": "company", "label": "Company"},
                         {"key": "sector", "label": "Sector"}],
            "relationships": [{"key": "competes", "from": "company", "to": "company",
                               "rel_type": "COMPETES", "properties": []}],
        }).relationships[0])
    assert additive_diff(old, new) == []


def test_adding_synonyms_is_additive():
    """Task 3a: synonyms are append-time write policy (fingerprint-excluded) — declaring or
    removing one never orphans data, so additive_diff treats both directions as additive.
    This pins the DECISION, since additive_diff deliberately doesn't inspect the field."""
    from canongraph.migrate import additive_diff
    old = _base_topology()
    new = copy.deepcopy(old)
    new.entities[0].synonyms = {"hq": ["headquarters", "location"]}
    new.relationships[0].synonyms = ["sector_of"]
    assert additive_diff(old, new) == []
    assert additive_diff(new, old) == []   # removal is additive too (fold simply stops)


def test_adding_property_is_additive():
    from canongraph.migrate import additive_diff
    old = _base_topology()
    new = copy.deepcopy(old)
    new.entity("company").properties.append("ceo")
    assert additive_diff(old, new) == []


def test_removing_entity_is_violation():
    from canongraph.migrate import additive_diff
    old = _base_topology()
    new = copy.deepcopy(old)
    new.entities = [e for e in new.entities if e.key != "sector"]
    v = additive_diff(old, new)
    assert v and any("sector" in s for s in v)


def test_removing_relationship_is_violation():
    from canongraph.migrate import additive_diff
    old = _base_topology()
    new = copy.deepcopy(old)
    new.relationships = []
    v = additive_diff(old, new)
    assert v and any("in_sector" in s for s in v)


def test_renaming_label_is_violation():
    from canongraph.migrate import additive_diff
    old = _base_topology()
    new = copy.deepcopy(old)
    new.entity("company").label = "Firm"
    v = additive_diff(old, new)
    assert v and any("company" in s and "label" in s.lower() for s in v)


def test_changing_resolution_key_is_violation():
    from canongraph.migrate import additive_diff
    old = _base_topology()
    new = copy.deepcopy(old)
    new.entity("company").resolution_keys = ["hq"]
    v = additive_diff(old, new)
    assert v and any("resolution" in s.lower() for s in v)


def test_removing_property_is_violation():
    from canongraph.migrate import additive_diff
    old = _base_topology()
    new = copy.deepcopy(old)
    new.entity("company").properties = ["name", "hq"]   # drop "arr"
    v = additive_diff(old, new)
    assert v and any("arr" in s for s in v)


def test_retyping_property_is_violation():
    from canongraph.migrate import additive_diff
    old = _base_topology()
    new = copy.deepcopy(old)
    new.entity("company").property_types = {"arr": "INT64"}   # was DOUBLE
    v = additive_diff(old, new)
    assert v and any("arr" in s and "type" in s.lower() for s in v)


def test_changing_rel_type_is_violation():
    from canongraph.migrate import additive_diff
    old = _base_topology()
    new = copy.deepcopy(old)
    new.relationship("in_sector").rel_type = "BELONGS_TO"
    v = additive_diff(old, new)
    assert v and any("in_sector" in s for s in v)


def test_changing_rel_endpoint_is_violation():
    from canongraph.migrate import additive_diff
    old = _base_topology()
    new = copy.deepcopy(old)
    new.relationship("in_sector").to = "company"
    v = additive_diff(old, new)
    assert v and any("in_sector" in s for s in v)


def test_removing_rel_property_is_violation():
    from canongraph.migrate import additive_diff
    old = _base_topology()
    new = copy.deepcopy(old)
    new.relationship("in_sector").properties = []   # drop "since"
    v = additive_diff(old, new)
    assert v and any("since" in s for s in v)


# ------------------------------------------------------------------ extend e2e (Task 2)

def test_extend_additive_commits_and_preserves_data(home, tmp_path):
    import canongraph.cli as C
    from canongraph import profile as P
    from canongraph.topology import load_topology
    r = _seed("m", str(tmp_path))
    ext = _make_extended_yaml(str(tmp_path))

    code = C.main(["--profile", "m", "extend", "--from-spec", ext])
    assert code == 0

    # the new topology is active (person + advises present).
    topo = load_topology(r.topology_path)
    assert topo.entity("person") is not None
    assert topo.relationship("advises") is not None

    # migration committed, no leftover .bak.
    assert P.read_migration(r.root) == {"status": "committed"}
    assert not os.path.exists(r.topology_path + ".bak")

    # existing data survives — the graph was rebuilt from the immutable log under the new topology.
    assert _graph_company_count(r) == 1


def test_extend_nonadditive_refuses_and_changes_nothing(home, tmp_path, capsys):
    import canongraph.cli as C
    from canongraph import profile as P
    r = _seed("m", str(tmp_path))
    before = open(r.topology_path).read()
    bad = _make_nonadditive_yaml(str(tmp_path))

    code = C.main(["--profile", "m", "extend", "--from-spec", bad])
    assert code == 2
    # topology.yaml untouched, migration still committed (nothing mutated).
    assert open(r.topology_path).read() == before
    assert P.read_migration(r.root) == {"status": "committed"}
    assert "sector" in capsys.readouterr().err


# ------------------------------------------------------------------ Task 3: block writes + recover

def test_ingest_blocked_during_extend_migration(home, tmp_path):
    """While migration.status=='migrating' (kind=extend), the server must refuse ingest with a
    friendly, extend-aware in-progress message (not a raw error)."""
    import canongraph.server as S
    from canongraph import profile as P
    r = _seed("m", str(tmp_path))
    P.write_migration(r.root, {"status": "migrating", "kind": "extend"})
    S._reset_backend()
    try:
        with pytest.raises(RuntimeError) as ei:
            S.ingest([{"kind": "entity", "entity_type": "company", "entity_key": "New",
                       "payload": {"properties": {"name": "New"}}}])
    finally:
        S._reset_backend()
    msg = str(ei.value).lower()
    assert "extend" in msg and ("re-run" in msg or "recover" in msg)


def test_crashed_extend_recovers_on_rerun(home, tmp_path):
    """A crashed extend leaves migration.status=='migrating' (topology rolled back to the old one).
    Re-running `extend --from-spec <same>` must recover: proceed, commit, and land the new types
    with existing data intact."""
    import canongraph.cli as C
    from canongraph import profile as P
    from canongraph.topology import load_topology
    r = _seed("m", str(tmp_path))
    ext = _make_extended_yaml(str(tmp_path))

    # simulate a crashed extend: marker left 'migrating', topology.yaml still the OLD base.
    P.write_migration(r.root, {"status": "migrating", "kind": "extend"})

    code = C.main(["--profile", "m", "extend", "--from-spec", ext])
    assert code == 0
    assert P.read_migration(r.root) == {"status": "committed"}
    topo = load_topology(r.topology_path)
    assert topo.entity("person") is not None
    assert topo.relationship("advises") is not None
    assert _graph_company_count(r) == 1
    assert not os.path.exists(r.topology_path + ".bak")


# ------------------------------------------------------------------ Task 4: --dry-run preview

def test_extend_dry_run_previews_without_mutating(home, tmp_path, capsys):
    import canongraph.cli as C
    from canongraph import profile as P
    r = _seed("m", str(tmp_path))
    ext = _make_extended_yaml(str(tmp_path))
    before = open(r.topology_path).read()

    code = C.main(["--profile", "m", "extend", "--from-spec", ext, "--dry-run"])
    assert code == 0
    out = capsys.readouterr().out.lower()
    assert "person" in out and "advises" in out          # the would-add summary
    # nothing mutated: topology unchanged, marker still committed, no .bak.
    assert open(r.topology_path).read() == before
    assert P.read_migration(r.root) == {"status": "committed"}
    assert not os.path.exists(r.topology_path + ".bak")


def test_extend_dry_run_nonadditive_exits_2(home, tmp_path, capsys):
    import canongraph.cli as C
    from canongraph import profile as P
    r = _seed("m", str(tmp_path))
    bad = _make_nonadditive_yaml(str(tmp_path))
    before = open(r.topology_path).read()

    code = C.main(["--profile", "m", "extend", "--from-spec", bad, "--dry-run"])
    assert code == 2
    assert "sector" in capsys.readouterr().err          # violation printed
    assert open(r.topology_path).read() == before
    assert P.read_migration(r.root) == {"status": "committed"}


# ------------------------------------------------------------ Fix 1: torn-write recovery / atomic swap

def test_install_topology_is_atomic(tmp_path, monkeypatch):
    """The topology install must os.replace a .tmp into place (atomic), leaving no partial file
    and no leftover .tmp."""
    import canongraph.cli as C
    src = _write(str(tmp_path / "src.yaml"), "hello: world\n")
    dst = str(tmp_path / "topology.yaml")
    calls = []
    real_replace = os.replace

    def _spy(a, b):
        calls.append((a, b))
        return real_replace(a, b)

    monkeypatch.setattr(os, "replace", _spy)
    C._install_topology(src, dst)
    assert open(dst).read() == "hello: world\n"
    # os.replace was used, and it replaced INTO the destination path (atomic swap).
    assert calls and calls[-1][1] == dst
    assert not os.path.exists(dst + ".tmp")


def test_extend_recovers_from_torn_topology_write(home, tmp_path):
    """Simulate a crash mid-swap that TRUNCATED topology.yaml. With a migrating/extend marker and a
    .bak holding the OLD topology, re-running `extend --from-spec <same>` must RECOVER (restore from
    .bak), commit, land the new types, preserve existing data, and NOT raise at the `current` load."""
    import canongraph.cli as C
    from canongraph import profile as P
    from canongraph.topology import load_topology
    r = _seed("m", str(tmp_path))
    ext = _make_extended_yaml(str(tmp_path))

    # crash mid-swap: back up the OLD topology, truncate topology.yaml to invalid YAML, mark migrating.
    old = open(r.topology_path).read()
    _write(r.topology_path + ".bak", old)
    _write(r.topology_path, "vertical: demo\nentities: [unclosed")   # torn/invalid YAML
    P.write_migration(r.root, {"status": "migrating", "kind": "extend"})

    code = C.main(["--profile", "m", "extend", "--from-spec", ext])
    assert code == 0
    assert P.read_migration(r.root) == {"status": "committed"}
    topo = load_topology(r.topology_path)
    assert topo.entity("person") is not None
    assert topo.relationship("advises") is not None
    assert _graph_company_count(r) == 1
    assert not os.path.exists(r.topology_path + ".bak")
    assert not os.path.exists(r.topology_path + ".tmp")


# ------------------------------------------------------------ Fix 2: forced rollback + server backend

def test_extend_forced_rollback_then_recovers(home, tmp_path, monkeypatch):
    """Inject a rebuild failure during extend: topology.yaml must be RESTORED from .bak, the
    migration marker LEFT 'migrating' (recovery state), the partial graph removed, and exit non-zero.
    A subsequent good extend then recovers."""
    import canongraph.cli as C
    from canongraph import profile as P
    from canongraph.project import Projector
    from canongraph.topology import load_topology
    r = _seed("m", str(tmp_path))
    ext = _make_extended_yaml(str(tmp_path))
    before = open(r.topology_path).read()

    orig_rebuild = Projector.rebuild_from_log

    def _boom(self, *a, **k):
        raise RuntimeError("injected rebuild failure")

    monkeypatch.setattr(Projector, "rebuild_from_log", _boom)
    code = C.main(["--profile", "m", "extend", "--from-spec", ext])
    assert code != 0
    # topology restored from .bak (still the OLD base), marker left migrating for recovery.
    assert open(r.topology_path).read() == before
    assert P.read_migration(r.root) == {"status": "migrating", "kind": "extend"}
    # the half-rebuilt projection is declared stale (zero watermark) so the next open rebuilds it
    # from the untouched log (there is no separate graph file to remove since Phase 1).
    from canongraph.backends.factory import make_backend
    _log, _graph = make_backend(load_topology(r.topology_path), backend=r.backend,
                                data_dir=r.data_dir)
    try:
        assert _log.projected_watermark() == 0
    finally:
        _log.close(); _graph.close()

    # a subsequent good extend recovers, commits, lands the new types, preserves data. Restore only
    # the patched method (not monkeypatch.undo(), which would also revert the `home` env fixture).
    monkeypatch.setattr(Projector, "rebuild_from_log", orig_rebuild)
    code = C.main(["--profile", "m", "extend", "--from-spec", ext])
    assert code == 0
    assert P.read_migration(r.root) == {"status": "committed"}
    topo = load_topology(r.topology_path)
    assert topo.entity("person") is not None
    assert topo.relationship("advises") is not None
    assert _graph_company_count(r) == 1


def test_extend_under_graph_lock_reports_in_use_and_leaves_state_intact(home, tmp_path, capsys):
    """PI-2: a live server serving this memory makes extend's PRE-MUTATION in-use probe refuse.
    extend bails having mutated NOTHING — topology.yaml unchanged, the marker never stamped
    'migrating' — and the CLI reports an actionable in-use message (exit 2). The server is a real
    separate process holding the memory open (tests/_memory_holder.py), which is what the advisory
    engine lock detects since Kùzu's file lock went away.

    DELIBERATE-BREAK (applied, failed, restored): removing the `graph_in_use(r)` probe from
    `_migration_protocol` — extend ran to completion under the live server."""
    import canongraph.cli as C
    from canongraph import profile as P
    from tests._memory_holder import hold_memory
    r = _seed("m", str(tmp_path))
    ext = _make_extended_yaml(str(tmp_path))
    before = open(r.topology_path).read()

    with hold_memory(r.topology_path, r.data_dir, tmp_path):
        code = C.main(["--profile", "m", "extend", "--from-spec", ext])
    err = capsys.readouterr().err
    assert code == 2
    assert "in use by a running" in err.lower()
    assert open(r.topology_path).read() == before
    assert P.read_migration(r.root) == {"status": "committed"}


def test_extend_resume_with_new_topology_prints_recovered(home, tmp_path, capsys):
    """Fix 3: a resume where topology.yaml is ALREADY the new one (crash after swap, before the
    'committed' marker) has an empty added-summary — the commit must say it RECOVERED an extend,
    not the misleading 'no new types/properties'. Still commits idempotently and drops the .bak."""
    import canongraph.cli as C
    from canongraph import profile as P
    r = _seed("m", str(tmp_path))
    ext = _make_extended_yaml(str(tmp_path))

    # crash after the swap: topology.yaml is the NEW spec, .bak holds the OLD one, marker migrating.
    old = open(r.topology_path).read()
    _write(r.topology_path + ".bak", old)
    _write(r.topology_path, open(ext).read())
    P.write_migration(r.root, {"status": "migrating", "kind": "extend"})

    code = C.main(["--profile", "m", "extend", "--from-spec", ext])
    assert code == 0
    out = capsys.readouterr().out.lower()
    assert "recover" in out and "no new types" not in out
    assert P.read_migration(r.root) == {"status": "committed"}
    assert not os.path.exists(r.topology_path + ".bak")


