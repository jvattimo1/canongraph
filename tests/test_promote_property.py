"""`promote_property` (Task 2) — the migration verb: an existing FLAT property becomes concept
nodes + edges via the SAME crash-safe protocol as `extend` (`_migration_protocol`).

The non-negotiables locked here:
  * the event log's EXISTING rows are NEVER rewritten or deleted — the column is dropped, the
    data is not (the flat residue in materialized properties is what makes the verb reversible
    via a later additive `extend`);
  * crash-mid-migration is recoverable with REAL crash injection (rebuild monkeypatched to
    raise): topology rolled back, marker left 'migrating', re-run with the SAME arguments
    completes with events_appended == 0 (idem-key dedup — recovery never double-appends);
  * run-twice is a clean no-op.

Embedded backend, MCP-tool level (mirrors tests/test_server_extend_tool.py conventions).
"""
import os

import pytest

import canongraph.server as S

_FLAT_YAML = """\
vertical: promo
entities:
  - key: company
    label: Company
    properties: [name, hq, sector]
    resolution_keys: [name]
relationships: []
queries: []
"""

# The promoted-from-the-start twin: what a fresh memory with the reference declared looks like.
_REF_YAML = """\
vertical: promo
entities:
  - key: company
    label: Company
    properties: [name, hq]
    resolution_keys: [name]
    references:
      - property: sector
        to: sector
        rel: in_sector
  - key: sector
    label: Sector
    properties: [name]
    resolution_keys: [name]
relationships:
  - key: in_sector
    from: company
    to: sector
    rel_type: IN_SECTOR
queries: []
"""

_COMPANIES = [
    ("Acme", {"hq": "NYC", "sector": "Fintech"}),
    ("Globex", {"hq": "LA", "sector": "Fintech"}),
    ("Initech", {"hq": "Austin", "sector": "Health Tech"}),
    ("Multi", {"sector": ["Fintech", "Climate"]}),        # list-valued: one edge per item
    ("NoSector", {"hq": "Boise"}),                        # missing: no node, no edge
    ("Blank", {"sector": ""}),                            # empty: no node, no edge
]


@pytest.fixture()
def home(tmp_path, monkeypatch):
    monkeypatch.setenv("CANONGRAPH_HOME", str(tmp_path / "cg"))
    for v in ("CG_TOPOLOGY", "CG_DATA_DIR", "CG_BACKEND", "CANONGRAPH_PROFILE", "CG_EMBEDDER",
              "CG_READ_ONLY", "CANONGRAPH_LOCK_MEMORIES", "CG_AUTO_RESOLVE"):
        monkeypatch.delenv(v, raising=False)
    S._reset_backend()
    yield tmp_path / "cg"
    S._reset_backend()


def _write(path, text):
    with open(path, "w") as f:
        f.write(text)
    return path


def _seed(name, base_dir, yaml_text=_FLAT_YAML, companies=_COMPANIES):
    """Create + activate profile `name` on `yaml_text` and seed the flat company set."""
    from canongraph import profile as P
    from canongraph.backends.factory import make_backend
    from canongraph.topology import load_topology
    os.makedirs(base_dir, exist_ok=True)
    base = _write(os.path.join(base_dir, f"topo-{name}.yaml"), yaml_text)
    P.create_profile(name, topology_src=base)
    P.set_active_profile(name)
    S._reset_backend()
    r = P.resolve_profile(explicit=name)
    log, graph = make_backend(load_topology(r.topology_path), backend=r.backend,
                              data_dir=r.data_dir)
    try:
        log.append_events([
            {"kind": "entity", "entity_type": "company", "entity_key": n,
             "payload": {"properties": {"name": n, **props}}}
            for n, props in companies])
        log.replay()
    finally:
        log.close()
        graph.close()
    S._reset_backend()
    return r


def _promote(**kw):
    return S.promote_property("company", "sector", to="sector", rel="in_sector", **kw)


def _store_state():
    s = S._store()
    ents = sorted((e["entity_type"], e["natural_key"]) for e in s.current_entities())
    id2nk = {e["entity_id"]: (e["entity_type"], e["natural_key"]) for e in s.current_entities()}
    rels = sorted((r["rel_key"], id2nk.get(r["from_entity_id"]), id2nk.get(r["to_entity_id"]))
                  for r in s.current_relationships())
    return ents, rels


def _graph_rows(r, spec, params=None):
    """Run a DECLARATIVE query (canongraph/query_dsl.py) against a freshly opened backend — the
    embedded graph store has no Cypher engine since Phase 1."""
    from canongraph.backends.factory import make_backend
    from canongraph.topology import load_topology
    S._reset_backend()
    log, graph = make_backend(load_topology(r.topology_path), backend=r.backend,
                              data_dir=r.data_dir)
    try:
        return graph.run_named_query(spec, params)
    finally:
        log.close()
        graph.close()


# ── the happy path ───────────────────────────────────────────────────────────────────────


def test_promote_commits_topology_data_and_graph(home, tmp_path):
    from canongraph import profile as P
    r = _seed("m", str(tmp_path))
    log_before = [(e["event_id"], e["kind"], e["payload"])
                  for e in _events_snapshot()]

    out = _promote()
    assert "error" not in out, out
    assert out["entities_scanned"] == 6
    assert out["entities_promoted"] == 4          # Acme, Globex, Initech, Multi
    assert out["concept_nodes"] == 3              # Fintech, Health Tech, Climate
    assert out["edges"] == 5                      # 1+1+1+2
    assert out["events_appended"] == 8            # 3 concepts + 5 edges
    assert out["resuming"] is False

    # Topology: property moved to references; target entity + rel auto-declared.
    topo = S.get_topology()
    (company,) = [e for e in topo["entities"] if e["key"] == "company"]
    assert "sector" not in company["properties"]
    assert company["references"] == [{"property": "sector", "to": "sector", "rel": "in_sector"}]
    assert any(e["key"] == "sector" for e in topo["entities"])
    assert any(rl["key"] == "in_sector" and rl["from"] == "company" and rl["to"] == "sector"
               for rl in topo["relationships"])
    assert P.read_migration(r.root) == {"status": "committed"}
    assert not os.path.exists(r.topology_path + ".bak")

    # THE LOG'S EXISTING ROWS ARE UNTOUCHED — byte-identical payloads, only appends after them.
    log_after = [(e["event_id"], e["kind"], e["payload"]) for e in _events_snapshot()]
    assert log_after[:len(log_before)] == log_before
    assert len(log_after) == len(log_before) + 8

    # Materialized state: concept nodes + edges exist; the flat residue REMAINS in properties
    # (append-only log; the column is dropped, the data is not — this is the reversal fuel).
    ents, rels = _store_state()
    assert ("sector", "name=fintech") in ents
    assert ("company", "name=acme") in ents
    assert (("in_sector", ("company", "name=acme"), ("sector", "name=fintech"))) in rels
    assert len([x for x in rels if x[0] == "in_sector"]) == 5
    acme = next(e for e in S._store().current_entities()
                if e["natural_key"] == "name=acme")
    assert acme["properties"]["sector"] == "Fintech"      # residue, deliberate

    # Graph: Sector nodes + IN_SECTOR edges projected; `sector` is NOT a Company column.
    assert _graph_rows(r, {"match": [{"node": "s", "type": "sector"}],
                           "return": {"n": "count(s)"}})[0]["n"] == 3
    assert _graph_rows(r, {"match": [{"node": "c", "type": "company"}, {"rel": "in_sector"},
                                     {"node": "s", "type": "sector"}],
                           "return": {"n": "count(c)"}})[0]["n"] == 5
    with pytest.raises(Exception):     # `sector` is no longer a declared Company property
        _graph_rows(r, {"match": [{"node": "c", "type": "company"}],
                        "return": {"sector": "c.sector"}})


def _events_snapshot():
    # DATA events only. Since Phase 4 the log also records the SCHEMA change itself (a
    # `topology_set` / `*_added` event — canongraph/schema_log.py); these assertions are about the
    # fact events the migration mints, which is still exactly what they count.
    from canongraph.schema_log import SCHEMA_KINDS
    return [e for e in S._store().read_events() if e["kind"] not in SCHEMA_KINDS]


def test_promote_matches_a_reference_from_scratch_graph(home, tmp_path):
    """Acceptance: promote on a pre-existing flat graph reaches the SAME structural end state
    (nodes + edges by natural key) as capturing through a topology that declared the reference
    from the start — modulo the deliberate flat residue on the promoted side."""
    _seed("flat", str(tmp_path))
    assert "error" not in _promote()
    promoted = _store_state()

    from canongraph import profile as P
    _seed("ref", str(tmp_path), yaml_text=_REF_YAML, companies=[])
    P.set_active_profile("ref")
    S._reset_backend()
    for n, props in _COMPANIES:
        S.ingest([{"kind": "entity", "entity_type": "company", "entity_key": n,
                   "payload": {"properties": {"name": n, **props}}}])
    scratch_ents, scratch_rels = _store_state()

    assert promoted[1] == scratch_rels                    # identical edge set
    assert promoted[0] == scratch_ents                    # identical (type, natural_key) set


def test_promote_dry_run_previews_and_mutates_nothing(home, tmp_path):
    r = _seed("m", str(tmp_path))
    before_file = open(r.topology_path).read()
    before_events = len(_events_snapshot())

    out = _promote(dry_run=True)
    assert out["dry_run"] is True
    assert out["entities_scanned"] == 6
    assert out["entities_with_value"] == 4
    assert out["distinct_values"] == 3
    assert any("sector" in line for line in out["summary"])

    assert open(r.topology_path).read() == before_file
    assert len(_events_snapshot()) == before_events
    assert not os.path.exists(r.topology_path + ".bak")


def test_promote_skips_missing_and_empty_values(home, tmp_path):
    _seed("m", str(tmp_path))
    _promote()
    _, rels = _store_state()
    froms = {frm for (rk, frm, _to) in rels if rk == "in_sector"}
    assert ("company", "name=nosector") not in froms
    assert ("company", "name=blank") not in froms


def test_promote_uses_existing_declarations_without_duplicating(home, tmp_path):
    """When `to`/`rel` are already declared, promote reuses them — no duplicate defs."""
    yaml_text = """\
vertical: promo
entities:
  - key: company
    label: Company
    properties: [name, hq, sector]
    resolution_keys: [name]
  - key: sector
    label: Sector
    properties: [name, description]
    resolution_keys: [name]
relationships:
  - key: in_sector
    from: company
    to: sector
    rel_type: IN_SECTOR
queries: []
"""
    _seed("m", str(tmp_path), yaml_text=yaml_text)
    out = _promote()
    assert "error" not in out, out
    topo = S.get_topology()
    assert len([e for e in topo["entities"] if e["key"] == "sector"]) == 1
    assert len([rl for rl in topo["relationships"] if rl["key"] == "in_sector"]) == 1
    # the richer pre-existing sector def survives untouched
    (sec,) = [e for e in topo["entities"] if e["key"] == "sector"]
    assert sec["properties"] == ["name", "description"]


# ── idempotence + crash recovery (the reviewer targets) ──────────────────────────────────


def test_promote_twice_is_a_clean_noop(home, tmp_path):
    _seed("m", str(tmp_path))
    assert "error" not in _promote()
    events_after_first = len(_events_snapshot())

    out = _promote()
    assert out.get("already") is True and out.get("promoted") is False
    assert len(_events_snapshot()) == events_after_first  # nothing appended
    # different target on an already-promoted property is a refusal, not a re-run
    out2 = S.promote_property("company", "sector", to="sector", rel="belongs_to")
    assert "already a reference" in out2["error"]


def _raw_event_count(r):
    """Count log rows WITHOUT going through the server (S._store() is correctly REFUSED by the
    reconcile guard while a 'migrating' marker is in place — asserting mid-crash state must not
    trip the very guard that protects it)."""
    import sqlite3
    con = sqlite3.connect(os.path.join(r.data_dir, "log.sqlite"))
    try:
        # DATA events only — the Phase 4 schema events are counted by tests/test_schema_ops.py.
        from canongraph.schema_log import SCHEMA_KINDS
        marks = ",".join("?" * len(SCHEMA_KINDS))
        return con.execute(f"SELECT COUNT(*) FROM event_log WHERE kind NOT IN ({marks})",
                           SCHEMA_KINDS).fetchone()[0]
    finally:
        con.close()


def test_promote_crash_mid_rebuild_rolls_back_and_recovers(home, tmp_path, monkeypatch):
    """REAL crash injection: the rebuild raises after the topology swap + event append. The
    protocol must roll the topology back, LEAVE the 'migrating' marker, and a re-run with the
    SAME arguments must complete — appending ZERO new events (idem-key dedup)."""
    from canongraph import profile as P
    from canongraph.project import Projector
    r = _seed("m", str(tmp_path))
    before_file = open(r.topology_path).read()
    before_events = _raw_event_count(r)

    real_rebuild = Projector.rebuild_from_log

    def _boom(self, *a, **kw):
        raise RuntimeError("injected crash mid-rebuild")

    monkeypatch.setattr(Projector, "rebuild_from_log", _boom)
    out = _promote()
    assert "injected crash" in out["error"]
    assert "SAME arguments" in out["hint"]

    # Rolled back: topology byte-identical; marker LEFT for recovery; minted events remain in
    # the log (append committed before the crash) — non-corrupting: they simply don't project
    # under the restored topology until the re-run completes. (Read the log RAW here — the
    # server store is correctly refused while the marker says 'migrating'.)
    assert open(r.topology_path).read() == before_file
    assert P.read_migration(r.root) == {"status": "migrating", "kind": "promote_property"}
    assert _raw_event_count(r) == before_events + 8

    # Recovery: same arguments, crash removed. (Restore the method explicitly — .undo() would
    # also tear down the `home` fixture's env, which shares this monkeypatch instance.)
    monkeypatch.setattr(Projector, "rebuild_from_log", real_rebuild)
    out = _promote()
    assert "error" not in out, out
    assert out["events_appended"] == 0         # THE dedup guarantee: recovery never double-appends
    assert _raw_event_count(r) == before_events + 8
    assert P.read_migration(r.root) == {"status": "committed"}
    ents, rels = _store_state()
    assert len([x for x in rels if x[0] == "in_sector"]) == 5


def test_promote_crash_after_install_resumes_as_promote(home, tmp_path, monkeypatch):
    """Crash AFTER the topology swap hit the disk (rollback itself interrupted): the on-disk
    topology already has the reference, the marker says 'migrating'. The re-run must RESUME —
    not report 'already promoted' — and complete the append + rebuild."""
    from canongraph import profile as P
    from canongraph.profile import write_migration
    r = _seed("m", str(tmp_path))
    # Simulate the torn state directly: install the promoted topology + leave the marker, as a
    # crash between _install_topology and the rollback would.
    out = _promote(dry_run=False)
    assert "error" not in out
    write_migration(r.root, {"status": "migrating", "kind": "promote_property"})
    S._reset_backend()

    out = _promote()
    assert "error" not in out, out
    assert out["resuming"] is True
    assert out["events_appended"] == 0         # everything already in the log — pure completion
    assert P.read_migration(r.root) == {"status": "committed"}


# ── refusals (nothing mutated) ───────────────────────────────────────────────────────────


@pytest.mark.parametrize("args,needle", [
    (("company", "ticker", "sector", "in_sector"), "not a declared property"),
    (("company", "name", "sector", "in_sector"), "resolution key"),
    (("startup", "sector", "sector", "in_sector"), "unknown entity type"),
    (("company", "Sector Name", "sector", "in_sector"), "snake_case"),
])
def test_promote_refusals_mutate_nothing(home, tmp_path, args, needle):
    r = _seed("m", str(tmp_path))
    before = open(r.topology_path).read()
    before_events = len(_events_snapshot())
    out = S.promote_property(*args)
    assert needle in out["error"]
    assert open(r.topology_path).read() == before
    assert len(_events_snapshot()) == before_events


def test_promote_refuses_composite_identity_target(home, tmp_path):
    yaml_text = """\
vertical: promo
entities:
  - key: company
    label: Company
    properties: [name, sector]
    resolution_keys: [name]
  - key: sector
    label: Sector
    properties: [name, region]
    resolution_keys: [name, region]
relationships: []
queries: []
"""
    _seed("m", str(tmp_path), yaml_text=yaml_text)
    out = _promote()
    assert "composite" in out["error"]


def test_promote_refuses_mismatched_rel_endpoints(home, tmp_path):
    yaml_text = """\
vertical: promo
entities:
  - key: company
    label: Company
    properties: [name, sector]
    resolution_keys: [name]
  - key: sector
    label: Sector
    properties: [name]
    resolution_keys: [name]
relationships:
  - key: in_sector
    from: sector
    to: company
    rel_type: IN_SECTOR
queries: []
"""
    _seed("m", str(tmp_path), yaml_text=yaml_text)
    out = _promote()
    assert "needs company->sector" in out["error"]


def test_promote_refuses_while_a_named_query_reads_the_column(home, tmp_path):
    """Pre-flight, not mid-crash: a named query still reading the doomed column fails with a
    clean error BEFORE anything mutates."""
    yaml_text = _FLAT_YAML.replace("queries: []", """\
queries:
  - id: by_sector
    description: "companies in a sector"
    params: [sector]
    cypher: |
      MATCH (c:Company) WHERE c.sector = $sector RETURN c.name AS name
""")
    r = _seed("m", str(tmp_path), yaml_text=yaml_text)
    before = open(r.topology_path).read()
    out = _promote()
    assert "named queries still reference" in out["error"]
    assert any("by_sector" in v for v in out["violations"])
    assert open(r.topology_path).read() == before


def test_promote_refuses_while_a_declarative_named_query_reads_the_column(home, tmp_path):
    """The same pre-flight for the DECLARATIVE form (Phase 1): a `match:` query whose `return:`
    reads the doomed column fails structurally, with the same error, before anything mutates.
    DELIBERATE-BREAK (applied, failed, restored): skipping `_declarative_query_issues` — the
    refusal became a generic "does not validate" from load_topology instead."""
    yaml_text = _FLAT_YAML.replace("queries: []", """\
queries:
  - id: by_sector
    description: "companies in a sector"
    params: []
    match:
      - {node: c, type: company}
    return: {name: c.name, sector: c.sector}
""")
    r = _seed("m", str(tmp_path), yaml_text=yaml_text)
    before = open(r.topology_path).read()
    out = _promote()
    assert "named queries still reference" in out["error"], out
    assert any("by_sector" in v for v in out["violations"])
    assert open(r.topology_path).read() == before


# ── reversal (the residue is the fuel) ───────────────────────────────────────────────────


def test_promote_is_reversible_via_additive_extend(home, tmp_path):
    """Reversal: `extend` restoring the property (additive) + dropping the reference re-creates
    the column, repopulated from the log's untouched flat payloads on the rebuild."""
    r = _seed("m", str(tmp_path))
    assert "error" not in _promote()

    restore = """\
vertical: promo
entities:
  - key: company
    label: Company
    properties: [name, hq, sector]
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
queries: []
"""
    out = S.extend(restore)
    assert "error" not in out, out
    topo = S.get_topology()
    (company,) = [e for e in topo["entities"] if e["key"] == "company"]
    assert "sector" in company["properties"]
    assert "references" not in company
    rows = _graph_rows(r, {"match": [{"node": "c", "type": "company",
                                      "where": {"name": "Acme"}}],
                           "return": {"sector": "c.sector"}})
    assert rows[0]["sector"] == "Fintech"                 # column back, refilled from the log


# ── targeting + gating ───────────────────────────────────────────────────────────────────


def test_promote_targets_a_non_active_profile(home, tmp_path):
    from canongraph import profile as P
    _seed("other", str(tmp_path))
    _seed("m", str(tmp_path))                              # active
    out = S.promote_property("company", "sector", to="sector", rel="in_sector",
                             profile="other")
    assert "error" not in out, out
    other = {e["key"]: e for e in S.get_topology(profile="other")["entities"]}
    assert "sector" not in other["company"]["properties"]
    active = {e["key"]: e for e in S.get_topology()["entities"]}
    assert "sector" in active["company"]["properties"]     # active memory untouched
    assert S._resolved().name == "m"


def test_promote_suppressed_under_read_only_and_lock_memories(monkeypatch):
    monkeypatch.setenv("CG_READ_ONLY", "1")
    S._register_write_tools()
    try:
        assert "promote_property" not in S.mcp._tool_manager._tools
    finally:
        monkeypatch.delenv("CG_READ_ONLY", raising=False)
        S._register_write_tools()
    monkeypatch.setenv("CANONGRAPH_LOCK_MEMORIES", "1")
    S._register_write_tools()
    try:
        registered = S.mcp._tool_manager._tools
        assert "promote_property" not in registered        # memory-admin: locked out
        assert "ingest" in registered                      # data writes stay available
    finally:
        monkeypatch.delenv("CANONGRAPH_LOCK_MEMORIES", raising=False)
        S._register_write_tools()


def test_promote_property_drops_the_enums_entry(home, tmp_path):
    """REGRESSION (review defect 2). The YAML surgery dropped `single_valued`, `expected` and
    `property_types` for the promoted property but MISSED `enums` — so promoting an enum'd
    property produced a topology that failed its own validation ("enums entry is a reference
    property"), nothing mutated, and the verb that promises to perform the edit for you became a
    hard dead end needing a hand-edit. Nothing was ever at risk — the validator caught it — but a
    verb that cannot do its job on a legal schema is a defect."""
    import yaml as _yaml
    from canongraph import profile as P
    r = _seed("m", str(tmp_path))

    path = P.resolve_profile("m").topology_path
    topo = _yaml.safe_load(open(path).read())
    company = next(e for e in topo["entities"] if e["key"] == "company")
    company.setdefault("enums", {})["sector"] = ["fintech", "climate"]
    with open(path, "w") as fh:
        _yaml.safe_dump(topo, fh, sort_keys=False)
    S._reset_backend()

    out = _promote()
    assert "error" not in out, out

    after = _yaml.safe_load(open(path).read())
    company = next(e for e in after["entities"] if e["key"] == "company")
    assert "sector" not in (company.get("enums") or {})      # the enum went with the column
    assert any(ref["property"] == "sector" for ref in company.get("references", []))
