import contextlib
import io
import json
import os

import pytest

# The sentence-transformers embedder is an opt-in extra (torch): the app does not ship it and the
# CI install leaves it out, so the tests that load it run only where it is installed.
import importlib.util as _ilu  # noqa: E402
_HAS_ST = _ilu.find_spec("sentence_transformers") is not None


def _run(cli_module, argv):
    """Run cli_module.main(argv), capturing stdout; return (exit_code, text)."""
    buf = io.StringIO()
    with contextlib.redirect_stdout(buf):
        code = cli_module.main(argv)
    return code, buf.getvalue()


@pytest.fixture()
def home(monkeypatch, tmp_path):
    """Point CANONGRAPH_HOME at a tmp dir and clear ambient CG_*/CANONGRAPH_PROFILE so each
    CLI test resolves against an isolated, empty profile home (same pattern as A1)."""
    monkeypatch.setenv("CANONGRAPH_HOME", str(tmp_path))
    for var in ("CG_TOPOLOGY", "CG_DATA_DIR", "CG_BACKEND", "CANONGRAPH_PROFILE"):
        monkeypatch.delenv(var, raising=False)
    return str(tmp_path)


def test_main_delegates_to_serve(monkeypatch):
    import canongraph.server as S
    called = {}
    monkeypatch.setattr(S, "serve", lambda: called.setdefault("yes", True))
    S.main()
    assert called.get("yes") is True


def test_bare_invocation_serves(monkeypatch):
    import canongraph.cli as C
    import canongraph.server as S
    called = {}
    monkeypatch.setattr(S, "serve", lambda: called.setdefault("served", True))
    assert C.main([]) == 0
    assert called["served"]


def test_unknown_leading_arg_routes_to_serve(monkeypatch):
    import canongraph.cli as C
    import canongraph.server as S
    called = {}
    monkeypatch.setattr(S, "serve", lambda: called.setdefault("served", True))
    assert C.main(["--some-legacy-flag"]) == 0     # not a known subcommand -> serve
    assert called["served"]


def test_profile_flag_threads_to_resolver(home):
    import canongraph.cli as C
    from canongraph import profile as P
    P.create_profile("work")
    code, out = _run(C, ["--profile", "work", "doctor"])
    assert "work" in out


def test_profile_ls_use_show(home):
    import canongraph.cli as C
    from canongraph import profile as P
    P.create_profile("alpha")
    P.create_profile("beta")

    code, out = _run(C, ["profile", "use", "beta"])
    assert code == 0
    assert P.read_active_profile() == "beta"

    code, out = _run(C, ["profile", "ls"])
    assert code == 0
    lines = {ln.strip() for ln in out.splitlines() if ln.strip()}
    assert "* beta" in lines
    assert "alpha" in lines

    code, out = _run(C, ["profile", "show"])
    assert code == 0
    assert "beta" in out


def test_profile_use_missing_errors(home, capsys):
    import canongraph.cli as C
    code = C.main(["profile", "use", "ghost"])
    assert code == 2
    assert "ghost" in capsys.readouterr().err


def test_profile_new_creates_and_activates(home):
    import canongraph.cli as C
    from canongraph import profile as P
    code, out = _run(C, ["profile", "new", "fresh"])
    assert code == 0
    assert "fresh" in P.list_profiles()
    assert P.read_active_profile() == "fresh"


def test_profile_rename_cli(home):
    import canongraph.cli as C
    from canongraph import profile as P
    P.create_profile("old", topology_src="topologies/buyout-pe.yaml")
    P.set_active_profile("old")
    code, out = _run(C, ["profile", "rename", "old", "new"])
    assert code == 0
    assert "renamed" in out
    assert P.list_profiles() == ["new"]
    assert P.read_active_profile() == "new"


def test_profile_rename_requires_both_names(home, capsys):
    import canongraph.cli as C
    from canongraph import profile as P
    P.create_profile("old", topology_src="topologies/buyout-pe.yaml")
    code = C.main(["profile", "rename", "old"])          # missing NEW
    assert code == 2
    assert P.list_profiles() == ["old"]                   # nothing moved


def test_profile_rename_refuses_when_in_use(home, monkeypatch, capsys):
    import canongraph.cli as C
    from canongraph import profile as P
    P.create_profile("busy", topology_src="topologies/buyout-pe.yaml")
    monkeypatch.setattr(P, "graph_in_use", lambda r: True)   # pretend a server holds it
    code = C.main(["profile", "rename", "busy", "free"])
    assert code == 2
    assert "in use by a running" in capsys.readouterr().err.lower()
    assert P.list_profiles() == ["busy"]                  # nothing moved


def _good_topology(tmp_path):
    import shutil
    dst = os.path.join(str(tmp_path), "good.yaml")
    shutil.copyfile("topologies/buyout-pe.yaml", dst)
    return dst


def _bad_topology(tmp_path):
    path = os.path.join(str(tmp_path), "bad.yaml")
    # entity label must be PascalCase; "company" (lowercase) fails validate_topology.
    with open(path, "w") as f:
        f.write("vertical: broken\n"
                "entities:\n"
                "  - key: company\n"
                "    label: company\n"
                "    resolution_keys: [name]\n"
                "relationships: []\n"
                "queries: []\n")
    return path


def test_init_from_spec_creates_and_activates(home, tmp_path):
    import canongraph.cli as C
    from canongraph import profile as P
    good = _good_topology(tmp_path)
    code, out = _run(C, ["init", "--name", "work", "--from-spec", good])
    assert code == 0
    assert "work" in P.list_profiles()
    assert P.read_active_profile() == "work"


def test_init_from_bad_spec_rejects(home, tmp_path, capsys):
    import canongraph.cli as C
    from canongraph import profile as P
    bad = _bad_topology(tmp_path)
    code = C.main(["init", "--name", "nope", "--from-spec", bad])
    assert code == 2
    assert "nope" not in P.list_profiles()


def test_init_bare_seeds_default(home):
    import canongraph.cli as C
    from canongraph import profile as P
    code, out = _run(C, ["init"])
    assert code == 0
    assert "default" in P.list_profiles()
    assert P.read_active_profile() == "default"


def test_validate_good_and_bad(home, tmp_path, capsys):
    import canongraph.cli as C
    good = _good_topology(tmp_path)
    code, out = _run(C, ["validate", good])
    assert code == 0
    assert "OK" in out

    bad = _bad_topology(tmp_path)
    code = C.main(["validate", bad])
    assert code == 2
    assert capsys.readouterr().err.strip()   # issues printed to stderr


def test_config_emits_mcp_snippet(home):
    import canongraph.cli as C
    from canongraph import profile as P
    P.create_profile("work")
    P.set_active_profile("work")
    code, out = _run(C, ["config", "--client", "claude-desktop"])
    assert code == 0
    # The JSON block is the last portion of stdout; extract from the first '{'.
    blob = out[out.index("{"):]
    cfg = json.loads(blob)
    server = cfg["mcpServers"]["canongraph"]
    assert "serve" in server["args"]
    assert "work" in server["args"]
    assert server["command"].endswith("canongraph")


def test_config_json_emits_pure_parseable_json(home):
    import canongraph.cli as C
    from canongraph import profile as P
    P.create_profile("work")
    P.set_active_profile("work")
    code, out = _run(C, ["config", "--client", "claude-desktop", "--json"])
    assert code == 0
    cfg = json.loads(out)                      # the ENTIRE stdout must be valid JSON
    server = cfg["mcpServers"]["canongraph"]
    assert "serve" in server["args"]
    assert "work" in server["args"]
    assert server["command"].endswith("canongraph")


def test_config_non_json_still_human_readable_with_install_note(home):
    import canongraph.cli as C
    from canongraph import profile as P
    P.create_profile("work")
    P.set_active_profile("work")
    code, out = _run(C, ["config", "--client", "claude-desktop"])
    assert code == 0
    # human-readable comment framing preserved
    assert "#" in out
    # the recommended path is the app's Connect button + its launcher — never a PyPI install
    assert "Settings → AI" in out
    assert "canongraph-mcp" in out
    assert "uv tool install" not in out and "uvx" not in out
    # still contains valid embedded JSON (not the whole stdout)
    blob = out[out.index("{"):]
    json.loads(blob)


def test_config_write_merges_into_fixture_without_clobbering(home, tmp_path):
    import canongraph.cli as C
    from canongraph import profile as P
    P.create_profile("work")
    P.set_active_profile("work")

    cfg = tmp_path / "claude_desktop_config.json"
    cfg.write_text(json.dumps({
        "mcpServers": {"other": {"command": "otherbin", "args": ["x"]}},
        "someOtherKey": 123,
    }, indent=2))

    code, out = _run(C, ["config", "--client", "claude-desktop", "--write",
                         "--config-path", str(cfg)])
    assert code == 0

    data = json.loads(cfg.read_text())
    # other server preserved, unrelated top-level key preserved
    assert data["mcpServers"]["other"] == {"command": "otherbin", "args": ["x"]}
    assert data["someOtherKey"] == 123
    # canongraph entry added and points at serve for the resolved profile
    cg = data["mcpServers"]["canongraph"]
    assert "serve" in cg["args"] and "work" in cg["args"]
    # a backup of the original was written
    assert (tmp_path / "claude_desktop_config.json.bak").exists()


def test_config_write_updates_existing_entry_idempotently(home, tmp_path):
    import canongraph.cli as C
    from canongraph import profile as P
    P.create_profile("work")
    P.set_active_profile("work")

    cfg = tmp_path / "cfg.json"
    cfg.write_text(json.dumps({
        "mcpServers": {"canongraph": {"command": "stale", "args": ["old"]},
                       "keep": {"command": "keepbin"}},
    }, indent=2))

    code, _ = _run(C, ["config", "--write", "--config-path", str(cfg)])
    assert code == 0
    # run again — still one canongraph entry, other server intact
    code, _ = _run(C, ["config", "--write", "--config-path", str(cfg)])
    assert code == 0

    data = json.loads(cfg.read_text())
    assert data["mcpServers"]["keep"] == {"command": "keepbin"}
    cg = data["mcpServers"]["canongraph"]
    assert cg["command"] != "stale" and cg["args"] != ["old"]
    assert "serve" in cg["args"] and "work" in cg["args"]


def test_config_write_creates_missing_file(home, tmp_path):
    import canongraph.cli as C
    from canongraph import profile as P
    P.create_profile("work")
    P.set_active_profile("work")

    cfg = tmp_path / "sub" / "cfg.json"      # parent dir does not exist yet
    code, _ = _run(C, ["config", "--write", "--config-path", str(cfg)])
    assert code == 0
    data = json.loads(cfg.read_text())
    assert set(data["mcpServers"].keys()) == {"canongraph"}
    assert "serve" in data["mcpServers"]["canongraph"]["args"]


def test_config_write_refuses_unparsable_file(home, tmp_path, capsys):
    import canongraph.cli as C
    from canongraph import profile as P
    P.create_profile("work")
    P.set_active_profile("work")

    cfg = tmp_path / "broken.json"
    cfg.write_text("{ this is : not json ,, }")
    code = C.main(["config", "--write", "--config-path", str(cfg)])
    assert code != 0
    err = capsys.readouterr().err
    assert "json" in err.lower() and str(cfg) in err
    # the corrupt file is left untouched and NO backup was written
    assert cfg.read_text() == "{ this is : not json ,, }"
    assert not (tmp_path / "broken.json.bak").exists()


def _seed_profile(name="seeded"):
    """Create a profile on the buyout-pe topology and seed a couple entities, a relationship
    and a document into its embedded store. Returns the profile name."""
    from canongraph import profile as P
    from canongraph.backends.factory import make_backend
    from canongraph.topology import load_topology
    P.create_profile(name, topology_src="topologies/buyout-pe.yaml")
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
    return name


def test_list_entities_and_documents(home):
    import canongraph.cli as C
    name = _seed_profile()
    code, out = _run(C, ["--profile", name, "list"])
    assert code == 0
    assert "Acme" in out
    assert "Cyber" in out

    code, out = _run(C, ["--profile", name, "list", "--type", "company"])
    assert code == 0
    assert "Acme" in out
    assert "Cyber" not in out

    code, out = _run(C, ["--profile", name, "list", "--documents"])
    assert code == 0
    assert "d1" in out


def test_read_commands_never_open_the_graph_store(home, monkeypatch, tmp_path):
    """list/show/export must read the LOG store only — never the graph store — so they stay cheap
    and coexist with a live MCP server. Assert by making graph-store construction explode: the
    read commands must still succeed."""
    import canongraph.cli as C
    import canongraph.backends.sqlite_graph_store as G
    name = _seed_profile()   # seeds via the graph BEFORE we sabotage it

    def _boom(*a, **k):
        raise AssertionError("read command opened the graph store")
    monkeypatch.setattr(G.SqliteGraphStore, "__init__", _boom)

    code, out = _run(C, ["--profile", name, "list"])
    assert code == 0 and "Acme" in out

    code, out = _run(C, ["--profile", name, "show", "Acme"])
    assert code == 0 and "in_sector" in out

    code, out = _run(C, ["--profile", name, "export", "--format", "json",
                         "--out", str(tmp_path / "exp")])
    assert code == 0


def test_show_entity_with_relationship(home):
    import canongraph.cli as C
    name = _seed_profile()
    code, out = _run(C, ["--profile", name, "show", "Acme"])
    assert code == 0
    assert "NYC" in out            # a property
    assert "in_sector" in out      # the relationship
    assert "Cyber" in out          # the related endpoint
    assert "d1" in out             # the linked document


def test_show_missing_entity_exits_1(home):
    import canongraph.cli as C
    name = _seed_profile()
    code = C.main(["--profile", name, "show", "Nonexistent"])
    assert code == 1


def test_redact_removes_document(home):
    import canongraph.cli as C
    name = _seed_profile()   # seeds a document d1

    # It is listed before redaction.
    code, out = _run(C, ["--profile", name, "list", "--documents"])
    assert code == 0 and "d1" in out

    code, out = _run(C, ["--profile", name, "redact", "d1"])
    assert code == 0
    assert "1" in out and "d1" in out          # "removed 1 event(s) for d1"

    # Gone from the document list afterwards.
    code, out = _run(C, ["--profile", name, "list", "--documents"])
    assert code == 0 and "d1" not in out


def test_redact_missing_document_exits_0_with_note(home):
    import canongraph.cli as C
    name = _seed_profile()
    code, out = _run(C, ["--profile", name, "redact", "nope"])
    assert code == 0
    assert "no" in out.lower() or "0" in out    # clear "no such document" note


def _graph_chunk_count(name):
    """Count the chunks projected into the RESOLVED profile's graph (vectors, embedded)."""
    from canongraph import profile as P
    from canongraph.backends.factory import make_backend
    from canongraph.topology import load_topology
    r = P.resolve_profile(explicit=name)
    log, graph = make_backend(load_topology(r.topology_path),
                              backend=r.backend, data_dir=r.data_dir)
    try:
        rag = graph._ensure_rag()
        return rag.count_chunks() if rag is not None else 0   # nothing ever embedded
    finally:
        log.close()
        graph.close()


def test_rebuild_command_reprojects_graph(home):
    """`canongraph rebuild` is the general operator recovery: it re-projects the graph from the
    log. _seed_profile writes the log (incl. a document) but never projects the graph, so the
    graph starts empty; rebuild must populate the document's chunks."""
    import canongraph.cli as C
    name = _seed_profile()          # log seeded (doc d1), graph never projected

    assert _graph_chunk_count(name) == 0
    code, out = _run(C, ["--profile", name, "rebuild"])
    assert code == 0
    assert "rebuil" in out.lower()
    assert _graph_chunk_count(name) > 0


def _extended_buyout_topology(tmp_path):
    """buyout-pe topology + a NEW `person` entity type (additive-only)."""
    import yaml
    data = yaml.safe_load(open("topologies/buyout-pe.yaml"))
    data["entities"].append(
        {"key": "person", "label": "Person", "properties": ["name"],
         "resolution_keys": ["name"]})
    dst = os.path.join(str(tmp_path), "extended.yaml")
    with open(dst, "w") as f:
        yaml.safe_dump(data, f, sort_keys=False)
    return dst


def test_extend_command_additive_commits(home, tmp_path):
    """`canongraph extend --from-spec <additive>` grows the schema and preserves existing data
    (rebuilt from the log under the new topology), committing the migration marker."""
    import canongraph.cli as C
    from canongraph import profile as P
    from canongraph.topology import load_topology
    name = _seed_profile()                       # buyout-pe with Acme/Cyber/d1 in the log
    ext = _extended_buyout_topology(tmp_path)

    code, out = _run(C, ["--profile", name, "extend", "--from-spec", ext])
    assert code == 0
    assert "person" in out.lower()

    r = P.resolve_profile(explicit=name)
    assert load_topology(r.topology_path).entity("person") is not None
    assert P.read_migration(r.root) == {"status": "committed"}

    # existing entities still enumerable after the migration.
    code, out = _run(C, ["--profile", name, "list"])
    assert code == 0 and "Acme" in out


def test_extend_command_nonadditive_exits_2(home, tmp_path, capsys):
    import canongraph.cli as C
    from canongraph import profile as P
    name = _seed_profile()
    r = P.resolve_profile(explicit=name)
    before = open(r.topology_path).read()

    # a topology that drops everything (non-additive).
    bad = os.path.join(str(tmp_path), "bad.yaml")
    with open(bad, "w") as f:
        f.write("vertical: buyout_pe\nentities: []\nrelationships: []\nqueries: []\n")

    code = C.main(["--profile", name, "extend", "--from-spec", bad])
    assert code == 2
    assert open(r.topology_path).read() == before   # nothing mutated
    assert capsys.readouterr().err                   # violations printed


@pytest.mark.skipif(not _HAS_ST, reason="needs sentence-transformers (the st extra): not shipped, not in the CI install")
def test_redact_embedder_mismatch_deletes_nothing(home, monkeypatch, capsys):
    """Fix 2: if the ambient embedder differs (by dim) from the profile's recorded embedder, the
    CLI redact must fail fast BEFORE any log delete, with the friendly 'embeddings migrate' hint —
    otherwise the post-delete rebuild would re-embed at a mismatched dim and crash after the
    delete already committed."""
    import canongraph.cli as C
    import canongraph.server as S
    from canongraph import profile as P
    P.create_profile("work", topology_src="topologies/buyout-pe.yaml")
    P.set_active_profile("work")

    monkeypatch.setenv("CG_EMBEDDER", "model2vec")     # recorded on first build (dim 256)
    S._reset_backend()
    S.ingest_document("d1", "sensitive content to forget")
    l, g = S._backend(); l.close(); g.close(); S._reset_backend()

    monkeypatch.setenv("CG_EMBEDDER", "st")            # dim 384 — mismatches recorded 256
    code = C.main(["--profile", "work", "redact", "d1"])
    assert code != 0
    assert "embeddings migrate" in capsys.readouterr().err

    # NOTHING was deleted: the document survives (checked back under the matching embedder).
    monkeypatch.setenv("CG_EMBEDDER", "model2vec")
    code, out = _run(C, ["--profile", "work", "list", "--documents"])
    assert code == 0 and "d1" in out


@pytest.mark.skipif(not _HAS_ST, reason="needs sentence-transformers (the st extra): not shipped, not in the CI install")
def test_rebuild_embedder_mismatch_guarded(home, monkeypatch, capsys):
    """Fix 2: the same embedder-reconcile guard protects `canongraph rebuild`, which also
    re-embeds during the projection."""
    import canongraph.cli as C
    import canongraph.server as S
    from canongraph import profile as P
    P.create_profile("work", topology_src="topologies/buyout-pe.yaml")
    P.set_active_profile("work")

    monkeypatch.setenv("CG_EMBEDDER", "model2vec")
    S._reset_backend()
    S.ingest_document("d1", "content")
    l, g = S._backend(); l.close(); g.close(); S._reset_backend()

    monkeypatch.setenv("CG_EMBEDDER", "st")
    code = C.main(["--profile", "work", "rebuild"])
    assert code != 0
    assert "embeddings migrate" in capsys.readouterr().err


def test_export_json_round_trip(home, tmp_path):
    import canongraph.cli as C
    from canongraph import profile as P
    from canongraph.backends.factory import make_backend
    from canongraph.topology import load_topology
    name = _seed_profile()

    out_dir = os.path.join(str(tmp_path), "export")
    code, _ = _run(C, ["--profile", name, "export", "--format", "json", "--out", out_dir])
    assert code == 0

    with open(os.path.join(out_dir, "memory.json")) as f:
        dumped = json.load(f)

    # compare to what the store materializes
    r = P.resolve_profile(explicit=name)
    log, graph = make_backend(load_topology(r.topology_path),
                              backend=r.backend, data_dir=r.data_dir)
    try:
        ents = log.current_entities()
        rels = log.current_relationships()
        docs = log.current_documents()
    finally:
        log.close()
        graph.close()

    assert {e["entity_id"] for e in dumped["entities"]} == {e["entity_id"] for e in ents}
    assert {r_["rel_key"] for r_ in dumped["relationships"]} == {r_["rel_key"] for r_ in rels}
    assert {d["doc_id"] for d in dumped["documents"]} == {d["doc_id"] for d in docs}


def test_export_markdown_writes_files(home, tmp_path):
    import canongraph.cli as C
    name = _seed_profile()
    out_dir = os.path.join(str(tmp_path), "md-export")
    code, _ = _run(C, ["--profile", name, "export", "--format", "markdown", "--out", out_dir])
    assert code == 0
    md_files = [f for f in os.listdir(out_dir) if f.endswith(".md")]
    assert md_files
    assert os.path.isdir(os.path.join(out_dir, "documents"))


def test_doctor_reports_effective_target_and_readiness(home):
    import canongraph.cli as C
    code, out = _run(C, ["doctor"])
    assert code == 0
    assert "profile: default" in out
    assert "backend: embedded" in out
    # readiness checks appear
    assert "topology" in out
    assert "log" in out
    assert "status:" in out


def test_doctor_allow_env_override_reports_env_winning(home, monkeypatch):
    # A conflicting CG_BACKEND against an active profile: with --allow-env-override the env
    # value wins and doctor still runs readiness (exit 0), reporting the effective target.
    import canongraph.cli as C
    from canongraph import profile as P
    P.create_profile("srv", backend="server")
    P.set_active_profile("srv")
    monkeypatch.setenv("CG_BACKEND", "embedded")   # conflicts with profile backend "server"
    code, out = _run(C, ["--allow-env-override", "doctor"])
    assert code == 0
    assert "backend: embedded" in out              # env won over the profile's "server"
    assert "status: OK" in out


def test_doctor_conflict_without_override_exits_2(home, monkeypatch, capsys):
    # Same conflict, no flag -> fail closed with exit 2 (readiness never reached).
    import canongraph.cli as C
    from canongraph import profile as P
    P.create_profile("srv", backend="server")
    P.set_active_profile("srv")
    monkeypatch.setenv("CG_BACKEND", "embedded")
    code = C.main(["doctor"])
    assert code == 2
    assert "ambiguous" in capsys.readouterr().err


def test_doctor_does_not_mutate_env_or_server_globals(home):
    # doctor must not poke os.environ["CANONGRAPH_PROFILE"] or the server module singletons.
    import canongraph.cli as C
    import canongraph.server as S
    from canongraph import profile as P
    P.create_profile("work")
    S._reset_backend()
    code, out = _run(C, ["--profile", "work", "doctor"])
    assert code == 0
    assert os.environ.get("CANONGRAPH_PROFILE") is None
    assert S._RESOLVED is None
    assert S._BACKEND is None


def test_version_flag_prints_version_not_serve(monkeypatch):
    import canongraph.cli as C
    import canongraph.server as S
    called = {}
    monkeypatch.setattr(S, "serve", lambda: called.setdefault("served", True))
    code, out = _run(C, ["--version"])
    assert code == 0
    assert out.strip().startswith("canongraph ")
    assert out.strip() != "canongraph"          # an actual version token follows
    assert "served" not in called


def test_doctor_reports_version(home):
    import canongraph.cli as C
    code, out = _run(C, ["doctor"])
    assert code == 0
    assert "version:" in out


def test_warmup_preloads_default_embedder(home):
    import canongraph.cli as C
    code, out = _run(C, ["warmup"])
    assert code == 0
    assert "warmed" in out.lower()
    assert "model2vec" in out
    assert "dim" in out.lower()


def test_help_flag_prints_help_not_serve(monkeypatch):
    import canongraph.cli as C
    import canongraph.server as S
    called = {}
    monkeypatch.setattr(S, "serve", lambda: called.setdefault("served", True))
    for flag in ("-h", "--help", "help"):
        code, out = _run(C, [flag])
        assert code == 0
        assert "doctor" in out and "profile" in out
    assert "served" not in called


def test_glued_short_profile_flag_routes_correctly(home):
    # `-pwork doctor` (glued short profile form) must reach the doctor subcommand, not serve.
    import canongraph.cli as C
    from canongraph import profile as P
    P.create_profile("work")
    code, out = _run(C, ["-pwork", "doctor"])
    assert code == 0
    assert "profile: work" in out


@pytest.mark.skipif(not _HAS_ST, reason="needs sentence-transformers (the st extra): not shipped, not in the CI install")
def test_embeddings_status_ok_and_mismatch(home, monkeypatch):
    import canongraph.cli as C
    from canongraph import profile as P
    P.create_profile("work"); P.set_active_profile("work")
    # Simulate a recorded model2vec build.
    P.write_embedder_meta(P.profile_dir("work"),
                          {"provider": "model2vec", "model": "minishlab/potion-base-8M",
                           "version": "x", "dim": 256, "normalize": True})

    monkeypatch.setenv("CG_EMBEDDER", "model2vec")
    code, out = _run(C, ["--profile", "work", "embeddings", "status"])
    assert code == 0
    assert "model2vec" in out
    assert "OK" in out

    monkeypatch.setenv("CG_EMBEDDER", "st")
    code, out = _run(C, ["--profile", "work", "embeddings", "status"])
    assert code == 0
    assert "MISMATCH" in out


@pytest.mark.skipif(not _HAS_ST, reason="needs sentence-transformers (the st extra): not shipped, not in the CI install")
def test_embeddings_migrate_model2vec_to_st(home, monkeypatch):
    """migrate re-embeds from the immutable log with the target embedder: the recorded
    embedder flips to ST (dim 384), search still works, and the log (source of truth) is
    unchanged."""
    import canongraph.cli as C
    import canongraph.server as S
    from canongraph import profile as P
    from canongraph.backends.factory import make_backend
    from canongraph.topology import load_topology

    P.create_profile("work", topology_src="topologies/buyout-pe.yaml")
    P.set_active_profile("work")

    monkeypatch.setenv("CG_EMBEDDER", "model2vec")
    S._reset_backend()
    S.ingest_document("d_cloud", "Acme grew revenue via cloud software subscriptions.")
    S.ingest_document("d_dental", "Beta runs dental clinics in Denver.")
    log, graph = S._backend()
    head_before = log.head_event_id()
    log.close(); graph.close(); S._reset_backend()
    assert P.read_embedder_meta(P.profile_dir("work"))["provider"] == "model2vec"

    monkeypatch.delenv("CG_EMBEDDER", raising=False)
    code, out = _run(C, ["--profile", "work", "embeddings", "migrate", "--to", "st"])
    assert code == 0, out

    ident = P.read_embedder_meta(P.profile_dir("work"))
    assert ident["provider"] == "sentence-transformers"
    assert ident["dim"] == 384

    # The log (source of truth) is never modified by migrate.
    r = P.resolve_profile(explicit="work")
    log2, graph2 = make_backend(load_topology(r.topology_path),
                                backend=r.backend, data_dir=r.data_dir)
    try:
        assert log2.head_event_id() == head_before
    finally:
        log2.close(); graph2.close()

    # Search still returns results under the migrated ST embedder.
    monkeypatch.setenv("CG_EMBEDDER", "st")
    S._reset_backend()
    try:
        assert S.search("cloud software revenue", top_k=1)["passages"]
    finally:
        l, g = S._backend(); l.close(); g.close(); S._reset_backend()


def test_embeddings_migrate_already_up_to_date(home, monkeypatch):
    import canongraph.cli as C
    import canongraph.server as S
    from canongraph import profile as P

    P.create_profile("work", topology_src="topologies/buyout-pe.yaml")
    P.set_active_profile("work")
    monkeypatch.setenv("CG_EMBEDDER", "model2vec")
    S._reset_backend()
    S.ingest_document("d1", "Acme grew revenue via cloud software.")
    l, g = S._backend(); l.close(); g.close(); S._reset_backend()

    code, out = _run(C, ["--profile", "work", "embeddings", "migrate", "--to", "model2vec"])
    assert code == 0
    assert "already up to date" in out


def test_model2vec_search_ranks_semantic_match_first(home, monkeypatch):
    """Search-quality smoke on the default embedder: a query semantically matching one doc
    ranks that doc's chunk first (guards gross retrieval breakage)."""
    import canongraph.server as S
    from canongraph import profile as P
    P.create_profile("work", topology_src="topologies/buyout-pe.yaml")
    P.set_active_profile("work")
    monkeypatch.setenv("CG_EMBEDDER", "model2vec")
    S._reset_backend()
    try:
        S.ingest_document("d_cloud",
                          "The company grew revenue through cloud computing and software subscriptions.",
                          source="cloud")
        S.ingest_document("d_dental",
                          "The clinic provides dental care and orthodontics to families.",
                          source="dental")
        S.ingest_document("d_ship",
                          "The fleet transports cargo containers across the ocean by ship.",
                          source="ship")
        out = S.search("what drove software revenue growth?", top_k=1)
        assert out["passages"], out
        assert out["passages"][0]["source"] == "cloud"
    finally:
        l, g = S._backend(); l.close(); g.close(); S._reset_backend()


@pytest.mark.skipif(not _HAS_ST, reason="needs sentence-transformers (the st extra): not shipped, not in the CI install")
def test_interrupted_migrate_marker_blocks_serve_then_recovers(home, monkeypatch):
    """A migrate that crashes after the fresh graph stamped the new dim but before completion
    leaves profile.json migration.status='migrating'. Building the backend for `serve` must then
    raise a FRIENDLY 're-run' error (not a raw Kùzu dim-mismatch ValueError). A successful re-run
    of `embeddings migrate` clears the marker to 'committed' and serve works again."""
    import canongraph.cli as C
    import canongraph.server as S
    from canongraph import profile as P

    P.create_profile("work", topology_src="topologies/buyout-pe.yaml")
    P.set_active_profile("work")
    monkeypatch.setenv("CG_EMBEDDER", "model2vec")
    S._reset_backend()
    S.ingest_document("d1", "Acme grew revenue via cloud software.")
    l, g = S._backend(); l.close(); g.close(); S._reset_backend()

    # Simulate an interrupted migrate: stamp the migrating marker (target dim differs).
    P.write_migration(P.profile_dir("work"),
                      {"status": "migrating",
                       "target": {"provider": "sentence-transformers",
                                  "model": "all-MiniLM-L6-v2", "dim": 384}})

    # Building the backend now raises the friendly re-run error, not a raw ValueError.
    S._reset_backend()
    with pytest.raises(RuntimeError, match="did not finish; re-run it to recover"):
        S._backend()
    S._reset_backend()

    # A successful re-run of migrate clears the marker and lets serve open the backend again.
    code, out = _run(C, ["--profile", "work", "embeddings", "migrate", "--to", "st"])
    assert code == 0, out
    assert P.read_migration(P.profile_dir("work"))["status"] == "committed"

    monkeypatch.setenv("CG_EMBEDDER", "st")
    S._reset_backend()
    try:
        assert S.search("cloud software revenue", top_k=1) is not None
    finally:
        l, g = S._backend(); l.close(); g.close(); S._reset_backend()


# ── PI-1: CLI retraction of COMPOSITE-key entities ─────────────────────────────────────────────
# A type whose resolution_keys name several properties (e.g. metric [company, name, period]) is
# keyed by a DICT of the identifying properties, not a bare string. The `retract` MCP tool already
# accepts a dict; the CLI could only forward a positional string, so `retract entity metric <k>`
# hit the store's "needs identifying properties … got a bare value" guard and there was NO CLI path
# to delete a composite-key entity. `_composite_key_arg` parses a JSON-object key arg to that dict.


def test_composite_key_arg_parses_json_object_to_dict():
    from canongraph.cli import _composite_key_arg
    assert _composite_key_arg('{"company":"Aegis","name":"revenue","period":"2024"}') == {
        "company": "Aegis", "name": "revenue", "period": "2024"}
    assert _composite_key_arg("Aurora") == "Aurora"              # single-key type — pass through
    assert _composite_key_arg('{not valid json') == '{not valid json'   # malformed → literal string
    assert _composite_key_arg('["a","b"]') == '["a","b"]'        # JSON array (not object) → literal


def _seed_composite_metric(profile="metrics", props=None):
    """Seed one composite-key `metric` entity into a fresh buyout-pe profile; return (profile, props)."""
    from canongraph import profile as P
    from canongraph.backends.factory import make_backend
    from canongraph.topology import load_topology
    props = props or {"company": "Aegis", "name": "revenue", "period": "2024", "value": 215.0}
    P.create_profile(profile, topology_src="topologies/buyout-pe.yaml")
    P.set_active_profile(profile)
    r = P.resolve_profile(explicit=profile)
    log, graph = make_backend(load_topology(r.topology_path), backend=r.backend, data_dir=r.data_dir)
    try:
        ek = log.derive_key("metric", props)
        log.append_events([{"kind": "entity", "entity_type": "metric",
                            "entity_key": ek, "payload": {"properties": props}}])
        log.replay()
        assert any(e["entity_type"] == "metric" for e in log.current_entities())
    finally:
        log.close()
        graph.close()
    return profile, props


def _metric_count(profile):
    from canongraph import profile as P
    from canongraph.backends.factory import make_backend
    from canongraph.topology import load_topology
    r = P.resolve_profile(explicit=profile)
    log, graph = make_backend(load_topology(r.topology_path), backend=r.backend, data_dir=r.data_dir)
    try:
        return sum(1 for e in log.current_entities() if e["entity_type"] == "metric")
    finally:
        log.close()
        graph.close()


def test_cli_retracts_composite_key_entity_via_json_key(home, monkeypatch):
    """End-to-end: `retract entity metric '<JSON>'` removes a composite-key entity a bare string
    cannot address."""
    monkeypatch.setenv("CG_EMBEDDER", "model2vec")
    import canongraph.cli as C
    profile, props = _seed_composite_metric()
    key = json.dumps({"company": props["company"], "name": props["name"], "period": props["period"]})

    code, out = _run(C, ["retract", "entity", "metric", key])
    assert code == 0, out
    assert "removed" in out
    assert _metric_count(profile) == 0


def test_cli_retract_composite_key_rejects_bare_string(home, monkeypatch):
    """A bare string for a composite type is still a clean non-zero exit (the store's identity guard
    fires) — proving it is the JSON parse, not looser store behavior, that unlocks the retraction."""
    monkeypatch.setenv("CG_EMBEDDER", "model2vec")
    import canongraph.cli as C
    profile, _ = _seed_composite_metric(profile="metrics_bare")
    code, _out = _run(C, ["retract", "entity", "metric", "revenue"])
    assert code == 1
    assert _metric_count(profile) == 1          # nothing was deleted


# ── PI-2 (Layer A): a mutating command under a live server's graph lock fails with a CLEAR,
# actionable message, not the raw Kùzu "Could not set lock on file" internal error. ────────────

# The exact RuntimeError Kùzu raises when another process holds the graph's single-writer lock
# (shape mirrors tests/test_embedded_readiness.py's injected error).
_KUZU_LOCK_ERROR = RuntimeError(
    "IO exception: Could not set lock on file : /x/graph.kuzu\n"
    "See the docs: https://docs.kuzudb.com/concurrency")


def test_cli_mutation_under_graph_lock_prints_actionable_message(home, monkeypatch, capsys):
    import canongraph.cli as C
    C.main(["init", "--name", "default"])                       # a profile to resolve against
    monkeypatch.setattr(C, "_open_backend", lambda args: (_ for _ in ()).throw(_KUZU_LOCK_ERROR))

    code = C.main(["rebuild"])                                  # any command that opens the graph
    err = capsys.readouterr().err
    assert code == 2
    assert "in use by a running" in err.lower()
    assert "mcp tools" in err.lower() or "stop the server" in err.lower()
    assert "Could not set lock" not in err                     # raw Kùzu string is NOT leaked


def test_cli_non_lock_runtime_error_still_surfaces_verbatim(home, monkeypatch, capsys):
    """A non-lock RuntimeError (e.g. an embedder-dim guard) must keep surfacing its own message —
    the lock translation must not swallow other user-actionable guardrails."""
    import canongraph.cli as C
    C.main(["init", "--name", "default"])
    monkeypatch.setattr(C, "_open_backend",
                        lambda args: (_ for _ in ()).throw(RuntimeError("embedder dim mismatch: run `embeddings migrate`")))
    code = C.main(["rebuild"])
    err = capsys.readouterr().err
    assert code == 2
    assert "embedder dim mismatch" in err
    assert "in use by a running" not in err.lower()


def test_cli_retracts_relationship_with_composite_endpoint_via_json_key(home, monkeypatch):
    """PI-1 also wires the JSON-dict parse into the relationship from/to endpoint keys. Seed a
    `has_metric` edge (deal → metric, where metric is composite) and retract it by naming the
    composite `to` endpoint as a JSON dict — the bare-string CLI path could not address it."""
    monkeypatch.setenv("CG_EMBEDDER", "model2vec")
    import canongraph.cli as C
    from canongraph import profile as P
    from canongraph.backends.factory import make_backend
    from canongraph.topology import load_topology
    profile = "rel_composite"
    metric_props = {"company": "Aegis", "name": "revenue", "period": "2024", "value": 215.0}
    P.create_profile(profile, topology_src="topologies/buyout-pe.yaml")
    P.set_active_profile(profile)
    r = P.resolve_profile(explicit=profile)
    log, graph = make_backend(load_topology(r.topology_path), backend=r.backend, data_dir=r.data_dir)
    try:
        metric_key = log.derive_key("metric", metric_props)
        log.append_events([
            {"kind": "entity", "entity_type": "deal", "entity_key": "Project X",
             "payload": {"properties": {"codename": "Project X", "date": "2024-01"}}},
            {"kind": "entity", "entity_type": "metric", "entity_key": metric_key,
             "payload": {"properties": metric_props}},
            {"kind": "relationship",
             "payload": {"rel_key": "has_metric", "from_type": "deal", "from_key": "Project X",
                         "to_type": "metric", "to_key": dict(metric_props)}},
        ])
        log.replay()
        assert any(rel["rel_key"] == "has_metric" for rel in log.current_relationships())
    finally:
        log.close()
        graph.close()

    to_key = json.dumps({"company": "Aegis", "name": "revenue", "period": "2024"})
    code, out = _run(C, ["retract", "relationship", "has_metric", "Project X", to_key])
    assert code == 0, out

    r = P.resolve_profile(explicit=profile)
    log, graph = make_backend(load_topology(r.topology_path), backend=r.backend, data_dir=r.data_dir)
    try:
        assert not any(rel["rel_key"] == "has_metric" for rel in log.current_relationships())
    finally:
        log.close()
        graph.close()
