"""`unify_property` (Task 6) — the one-shot key-rewrite migration for property-key synonym
drift that is ALREADY in the graph, via the SAME crash-safe protocol as `extend` /
`promote_property` (`_migration_protocol`).

The non-negotiables locked here:
  * the event log's EXISTING rows are NEVER rewritten or deleted — the alias COLUMN is folded
    away, the historical payloads keep their drift forever (the residue in materialized
    properties is what makes the verb reversible via a later additive `extend`);
  * FOLD-ONLY-WHEN-ABSENT, byte-for-byte the same rule append-time canonicalization uses: an
    entity that already has a canonical value is left alone, and among several aliases the
    first by SORTED key order wins;
  * IDENTITY is never touched — a resolution key may be neither canonical nor alias (the Task 5
    fracture hazard: moving a node's key while endpoint keys keep deriving the old one);
  * crash-mid-migration is recoverable with REAL crash injection: topology rolled back, marker
    left 'migrating', re-run with the SAME arguments completes appending ZERO new events;
  * run-twice is a clean no-op, and the migration also fixes the FUTURE (new writes under an
    alias key fold at append).

Embedded backend, MCP-tool level (mirrors tests/test_promote_property.py conventions).
"""
import os

import pytest

import canongraph.server as S

_DRIFT_YAML = """\
vertical: drift
entities:
  - key: person
    label: Person
    properties: [name, role, title, position, email]
    resolution_keys: [name]
relationships: []
queries: []
"""

_PEOPLE = [
    ("Ann", {"role": "Engineer"}),                          # already canonical: untouched
    ("Bob", {"title": "Designer"}),                         # one alias -> corrected
    ("Cid", {"position": "Analyst"}),                       # the other alias -> corrected
    ("Dee", {"role": "PM", "title": "Product Manager"}),    # canonical wins; alias stays raw
    ("Eve", {"title": "Writer", "position": "Editor"}),     # collision: sorted-first wins
    ("Fay", {"email": "f@x.test"}),                         # nothing to correct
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


def _seed(name, base_dir, yaml_text=_DRIFT_YAML, people=_PEOPLE):
    """Create + activate profile `name` on `yaml_text` and seed the drifted person set."""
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
            {"kind": "entity", "entity_type": "person", "entity_key": n,
             "payload": {"properties": {"name": n, **props}}}
            for n, props in people])
        log.replay()
    finally:
        log.close()
        graph.close()
    S._reset_backend()
    return r


def _unify(**kw):
    return S.unify_property("person", "role", ["title", "position"], **kw)


def _events_snapshot():
    # DATA events only. Since Phase 4 the log also records the SCHEMA change itself (a
    # `topology_set` / `*_added` event — canongraph/schema_log.py); these assertions are about the
    # fact events the migration mints, which is still exactly what they count.
    from canongraph.schema_log import SCHEMA_KINDS
    return [e for e in S._store().read_events() if e["kind"] not in SCHEMA_KINDS]


def _props():
    return {e["natural_key"]: e["properties"] for e in S._store().current_entities()}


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


def test_unify_commits_topology_data_and_graph(home, tmp_path):
    from canongraph import profile as P
    r = _seed("m", str(tmp_path))
    log_before = [(e["event_id"], e["kind"], e["payload"]) for e in _events_snapshot()]

    out = _unify()
    assert "error" not in out, out
    assert out["entities_scanned"] == 6
    assert out["entities_corrected"] == 3        # Bob, Cid, Eve
    assert out["entities_skipped"] == 0
    assert out["conflicts"] == 2                 # Dee (canonical wins), Eve (two aliases)
    assert out["events_appended"] == 3
    assert out["resuming"] is False

    # Topology: the aliases left `properties` and became synonyms of the canonical.
    topo = S.get_topology()
    (person,) = [e for e in topo["entities"] if e["key"] == "person"]
    assert person["properties"] == ["name", "role", "email"]
    assert person["synonyms"] == {"role": ["position", "title"]}
    assert P.read_migration(r.root) == {"status": "committed"}
    assert not os.path.exists(r.topology_path + ".bak")

    # THE LOG'S EXISTING ROWS ARE UNTOUCHED — byte-identical payloads, only appends after them.
    log_after = [(e["event_id"], e["kind"], e["payload"]) for e in _events_snapshot()]
    assert log_after[:len(log_before)] == log_before
    assert len(log_after) == len(log_before) + 3

    # Materialized state: one `role` slot, and the alias values SURVIVE as residue (the log is
    # append-only; the column is folded away, the data is not — this is the reversal fuel).
    p = _props()
    assert p["name=ann"]["role"] == "Engineer"
    assert p["name=bob"]["role"] == "Designer" and p["name=bob"]["title"] == "Designer"
    assert p["name=cid"]["role"] == "Analyst"
    assert p["name=dee"]["role"] == "PM"            # canonical won; NOT overwritten
    assert p["name=dee"]["title"] == "Product Manager"
    assert p["name=eve"]["role"] == "Editor"        # `position` < `title` by sorted key order
    assert "role" not in p["name=fay"]

    # Graph: `role` projected for all five; the alias columns are gone.
    rows = _graph_rows(r, {"match": [{"node": "p", "type": "person"}],
                           "return": {"role": "p.role"}})
    assert sum(1 for x in rows if x["role"] is not None) == 5
    with pytest.raises(Exception):     # `title` is no longer a declared Person property
        _graph_rows(r, {"match": [{"node": "p", "type": "person"}],
                        "return": {"title": "p.title"}})


def test_unify_fixes_the_future_too(home, tmp_path):
    """The other half of the fix: after the migration an alias key CANONICALIZES AT APPEND
    (Task 3a), so the drift cannot come back through the same door it arrived by."""
    _seed("m", str(tmp_path))
    assert "error" not in _unify()
    S.ingest([{"kind": "entity", "entity_type": "person", "entity_key": "Gus",
               "payload": {"properties": {"name": "Gus", "title": "Intern"}}}])
    assert _props()["name=gus"] == {"name": "Gus", "role": "Intern"}


def test_unify_dry_run_previews_and_mutates_nothing(home, tmp_path):
    r = _seed("m", str(tmp_path))
    before_file = open(r.topology_path).read()
    before_events = len(_events_snapshot())

    out = _unify(dry_run=True)
    assert out["dry_run"] is True
    assert (out["entities_scanned"], out["entities_corrected"], out["conflicts"]) == (6, 3, 2)
    assert any("title" in line for line in out["summary"])

    assert open(r.topology_path).read() == before_file
    assert len(_events_snapshot()) == before_events
    assert not os.path.exists(r.topology_path + ".bak")


def test_unify_carries_the_per_property_confidence(home, tmp_path):
    """A low-confidence alias value must not become a trusted canonical one: the store keeps
    per-property confidence, so the correction carries it (per-property SOURCE does not exist,
    which is why the docstring states the provenance cost plainly instead of faking it)."""
    from canongraph import profile as P
    from canongraph.backends.factory import make_backend
    from canongraph.topology import load_topology
    r = _seed("m", str(tmp_path), people=[("Ann", {"role": "Engineer"})])
    log, graph = make_backend(load_topology(r.topology_path), backend=r.backend,
                              data_dir=r.data_dir)
    try:
        log.append_events([{"kind": "entity", "entity_type": "person", "entity_key": "Zed",
                            "payload": {"properties": {"name": "Zed", "title": "Rumor"}},
                            "confidence": 0.2}])
        log.replay()
    finally:
        log.close()
        graph.close()
    S._reset_backend()
    assert "error" not in _unify()
    zed = next(e for e in S._store().current_entities() if e["natural_key"] == "name=zed")
    assert zed["properties"]["role"] == "Rumor"
    assert zed["property_confidence"]["role"] == 0.2
    assert P.read_migration(r.root) == {"status": "committed"}


def test_unify_does_not_resurrect_a_demoted_entity(home, tmp_path):
    """The correction is an ordinary entity event appended AFTER the pruning marker, and the
    materialization upsert touches properties only — so a fact the graph has decided not to
    trust stays demoted. A migration that silently un-pruned facts would be a real defect."""
    from canongraph.backends.factory import make_backend
    from canongraph.topology import load_topology
    r = _seed("m", str(tmp_path))
    log, graph = make_backend(load_topology(r.topology_path), backend=r.backend,
                              data_dir=r.data_dir)
    try:
        log.append_events([{"kind": "demotion", "payload": {
            "target": {"type": "entity", "entity_type": "person", "key": "Bob"},
            "actor": "test"}}])
        log.replay()
    finally:
        log.close()
        graph.close()
    S._reset_backend()
    assert "error" not in _unify()
    bob = next(e for e in S._store().current_entities() if e["natural_key"] == "name=bob")
    assert bob["properties"]["role"] == "Designer"    # corrected...
    assert bool(bob["demoted"]) is True               # ...and still not trusted


def test_unify_skips_an_entity_with_no_derivable_identity(home, tmp_path):
    """An entity whose identity property never made it into materialized properties cannot be
    re-keyed safely (replay derives the natural key FROM the payload), so it is skipped and
    counted rather than guessed at."""
    r = _seed("m", str(tmp_path), people=[("Ann", {"role": "Engineer"})])
    import sqlite3
    con = sqlite3.connect(os.path.join(r.data_dir, "log.sqlite"))
    try:
        con.execute("INSERT INTO entity (entity_id, entity_type, natural_key, properties, "
                    "property_confidence) VALUES ('x','person','name=hollow',"
                    "'{\"title\": \"Ghost\"}','{}')")
        con.commit()
    finally:
        con.close()
    S._reset_backend()
    out = _unify()
    assert "error" not in out, out
    assert out["entities_skipped"] == 1 and out["entities_corrected"] == 0


# ── idempotence + crash recovery (the reviewer targets) ──────────────────────────────────


def test_unify_twice_is_a_clean_noop(home, tmp_path):
    _seed("m", str(tmp_path))
    assert "error" not in _unify()
    events_after_first = len(_events_snapshot())

    out = _unify()
    assert out.get("already") is True and out.get("unified") is False
    assert len(_events_snapshot()) == events_after_first    # nothing appended
    # a DIFFERENT canonical for an already-bound alias is a refusal, not a re-run
    out2 = S.unify_property("person", "email", ["title"])
    assert "already a declared synonym of 'role'" in out2["error"]


def _raw_event_count(r):
    """Count log rows WITHOUT going through the server (S._store() is correctly REFUSED by the
    reconcile guard while a 'migrating' marker is in place)."""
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


def test_unify_crash_mid_rebuild_rolls_back_and_recovers(home, tmp_path, monkeypatch):
    """REAL crash injection: the rebuild raises after the topology swap + correction append. The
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
    out = _unify()
    assert "injected crash" in out["error"]
    assert "SAME arguments" in out["hint"]

    assert open(r.topology_path).read() == before_file
    assert P.read_migration(r.root) == {"status": "migrating", "kind": "unify_property"}
    assert _raw_event_count(r) == before_events + 3

    monkeypatch.setattr(Projector, "rebuild_from_log", real_rebuild)
    out = _unify()
    assert "error" not in out, out
    assert out["events_appended"] == 0      # THE dedup guarantee: recovery never double-appends
    assert _raw_event_count(r) == before_events + 3
    assert P.read_migration(r.root) == {"status": "committed"}
    assert _props()["name=bob"]["role"] == "Designer"


def test_unify_crash_after_install_resumes_as_unify(home, tmp_path):
    """Crash AFTER the topology swap hit the disk (rollback itself interrupted): the on-disk
    topology already declares the synonyms, the marker says 'migrating'. The re-run must
    RESUME — not report 'already' — and complete the append + rebuild."""
    from canongraph import profile as P
    from canongraph.profile import write_migration
    r = _seed("m", str(tmp_path))
    assert "error" not in _unify()
    write_migration(r.root, {"status": "migrating", "kind": "unify_property"})
    S._reset_backend()

    out = _unify()
    assert "error" not in out, out
    assert out["resuming"] is True
    assert out["events_appended"] == 0      # everything already in the log — pure completion
    assert P.read_migration(r.root) == {"status": "committed"}


# ── refusals (nothing mutated) ───────────────────────────────────────────────────────────


@pytest.mark.parametrize("args,needle", [
    (("person", "name", ["title"]), "resolution key"),          # identity as canonical
    (("person", "role", ["name"]), "resolution key"),           # identity as alias
    (("person", "ticker", ["title"]), "not a declared property"),
    (("person", "role", ["role"]), "both the canonical and an alias"),
    (("person", "Role", ["title"]), "snake_case"),
    (("person", "role", ["Title"]), "snake_case"),
    (("worker", "role", ["title"]), "unknown entity type"),
    (("person", "role", []), "non-empty list"),
])
def test_unify_refusals_mutate_nothing(home, tmp_path, args, needle):
    r = _seed("m", str(tmp_path))
    before = open(r.topology_path).read()
    before_events = len(_events_snapshot())
    out = S.unify_property(*args)
    assert needle in out["error"], out
    assert open(r.topology_path).read() == before
    assert len(_events_snapshot()) == before_events


def test_unify_refuses_the_display_property_as_an_alias(home, tmp_path):
    yaml_text = _DRIFT_YAML.replace("resolution_keys: [name]",
                                    "resolution_keys: [name]\n    display_property: title")
    _seed("m", str(tmp_path), yaml_text=yaml_text)
    out = _unify()
    assert "display_property" in out["error"]


def test_unify_refuses_a_reference_property_on_either_side(home, tmp_path):
    yaml_text = """\
vertical: drift
entities:
  - key: person
    label: Person
    properties: [name, role]
    resolution_keys: [name]
    references:
      - property: title
        to: job_title
        rel: has_title
  - key: job_title
    label: JobTitle
    properties: [name]
    resolution_keys: [name]
relationships:
  - key: has_title
    from: person
    to: job_title
    rel_type: HAS_TITLE
queries: []
"""
    _seed("m", str(tmp_path), yaml_text=yaml_text, people=[("Ann", {"role": "Engineer"})])
    assert "reference property" in S.unify_property("person", "role", ["title"])["error"]
    assert "promote_property" in S.unify_property("person", "title", ["role"])["error"]


def test_unify_refuses_a_column_type_mismatch(home, tmp_path):
    yaml_text = _DRIFT_YAML.replace(
        "resolution_keys: [name]",
        "resolution_keys: [name]\n    property_types: {position: INT64}")
    _seed("m", str(tmp_path), yaml_text=yaml_text, people=[("Ann", {"role": "Engineer"})])
    out = _unify()
    assert "column types" in out["error"]


def test_unify_refuses_an_alias_that_is_itself_a_canonical(home, tmp_path):
    yaml_text = _DRIFT_YAML.replace(
        "properties: [name, role, title, position, email]",
        "properties: [name, role, title, email]\n    synonyms: {title: [position]}")
    _seed("m", str(tmp_path), yaml_text=yaml_text, people=[("Ann", {"role": "Engineer"})])
    out = S.unify_property("person", "role", ["title"])
    assert "itself a synonym canonical" in out["error"]


def test_unify_refuses_while_a_named_query_reads_a_doomed_column(home, tmp_path):
    """Pre-flight, not mid-crash: a named query still reading a folded column fails with a
    clean error BEFORE anything mutates."""
    yaml_text = _DRIFT_YAML.replace("queries: []", """\
queries:
  - id: by_title
    description: "people by title"
    params: [title]
    cypher: |
      MATCH (p:Person) WHERE p.title = $title RETURN p.name AS name
""")
    r = _seed("m", str(tmp_path), yaml_text=yaml_text)
    before = open(r.topology_path).read()
    out = _unify()
    assert "named queries still reference" in out["error"]
    assert any("by_title" in v for v in out["violations"])
    assert open(r.topology_path).read() == before


def test_unify_drops_the_enums_entry_for_a_folded_alias(home, tmp_path):
    """A controlled vocabulary declared on a column that is about to stop existing must go with
    it — otherwise the half-migrated topology fails its own validation and the verb that
    promises to perform the edit becomes a dead end (the promote_property defect, pre-empted)."""
    import yaml as _yaml
    from canongraph import profile as P
    _seed("m", str(tmp_path), people=[("Ann", {"role": "engineer"})])
    path = P.resolve_profile("m").topology_path
    topo = _yaml.safe_load(open(path).read())
    person = next(e for e in topo["entities"] if e["key"] == "person")
    person.setdefault("enums", {})["title"] = ["engineer", "designer"]
    person.setdefault("single_valued", []).append("position")
    with open(path, "w") as fh:
        _yaml.safe_dump(topo, fh, sort_keys=False)
    S._reset_backend()

    out = _unify()
    assert "error" not in out, out
    after = _yaml.safe_load(open(path).read())
    person = next(e for e in after["entities"] if e["key"] == "person")
    assert "title" not in (person.get("enums") or {})
    assert "position" not in (person.get("single_valued") or [])
    assert person["synonyms"] == {"role": ["position", "title"]}


# ── reversal (the residue is the fuel) ───────────────────────────────────────────────────


def test_unify_is_reversible_via_additive_extend(home, tmp_path):
    """Reversal: `extend` restoring the aliases (additive) + dropping the synonyms re-creates
    the columns, repopulated from the log's untouched drifted payloads on the rebuild."""
    r = _seed("m", str(tmp_path))
    assert "error" not in _unify()
    out = S.extend(_DRIFT_YAML)
    assert "error" not in out, out
    (person,) = [e for e in S.get_topology()["entities"] if e["key"] == "person"]
    assert "title" in person["properties"] and "synonyms" not in person
    rows = _graph_rows(r, {"match": [{"node": "p", "type": "person", "where": {"name": "Bob"}}],
                           "return": {"title": "p.title"}})
    assert rows[0]["title"] == "Designer"          # column back, refilled from the log


# ── targeting + gating ───────────────────────────────────────────────────────────────────


def test_unify_targets_a_non_active_profile(home, tmp_path):
    _seed("other", str(tmp_path))
    _seed("m", str(tmp_path))                              # active
    out = S.unify_property("person", "role", ["title", "position"], profile="other")
    assert "error" not in out, out
    other = {e["key"]: e for e in S.get_topology(profile="other")["entities"]}
    assert "title" not in other["person"]["properties"]
    active = {e["key"]: e for e in S.get_topology()["entities"]}
    assert "title" in active["person"]["properties"]       # active memory untouched
    assert S._resolved().name == "m"


def test_unify_suppressed_under_read_only_and_lock_memories(monkeypatch):
    monkeypatch.setenv("CG_READ_ONLY", "1")
    S._register_write_tools()
    try:
        assert "unify_property" not in S.mcp._tool_manager._tools
    finally:
        monkeypatch.delenv("CG_READ_ONLY", raising=False)
        S._register_write_tools()
    monkeypatch.setenv("CANONGRAPH_LOCK_MEMORIES", "1")
    S._register_write_tools()
    try:
        registered = S.mcp._tool_manager._tools
        assert "unify_property" not in registered          # memory-admin: locked out
        assert "ingest" in registered                      # data writes stay available
    finally:
        monkeypatch.delenv("CANONGRAPH_LOCK_MEMORIES", raising=False)
        S._register_write_tools()
