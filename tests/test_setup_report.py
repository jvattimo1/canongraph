"""P0 setup wizard (plan 2026-08-08): the detection engine behind `canongraph setup` /
`setup_status`. One machine-readable report composed from the SAME helpers doctor uses —
never a second doctor — plus the three probes doctor lacks: installed-plugin version skew,
per-client wiring, embedder cache."""
import json
import os

import pytest

from canongraph.wizard import engine


@pytest.fixture()
def home(monkeypatch, tmp_path):
    """Isolate everything the engine probes: the canongraph home AND the user home the
    client-config probes expand `~` into (expanduser honors $HOME). Nothing in these tests
    may touch the real $HOME — client-config probing is exactly the kind of read that must
    never accidentally become a read of the developer's real machine state."""
    cg_home = tmp_path / "cg"
    user_home = tmp_path / "user"
    user_home.mkdir()
    monkeypatch.setenv("CANONGRAPH_HOME", str(cg_home))
    monkeypatch.setenv("HOME", str(user_home))
    monkeypatch.delenv("CLAUDE_PLUGIN_ROOT", raising=False)
    for var in ("CG_TOPOLOGY", "CG_DATA_DIR", "CG_BACKEND", "CG_EMBEDDER",
                "CANONGRAPH_PROFILE"):
        monkeypatch.delenv(var, raising=False)
    return tmp_path


def _report(**kw):
    return engine.setup_report(**kw)


# ---- report shape ------------------------------------------------------------------------


def test_report_has_the_contract_keys(home):
    r = _report()
    for key in ("version", "profile", "formats", "readiness", "plugin", "clients",
                "embedder", "capture", "state", "status", "install_command"):
        assert key in r, f"report missing {key!r}"
    # The report is the wire contract for the skill and the MCP tool: it must be pure data.
    json.dumps(r)


def test_report_never_writes_setup_state(home):
    """setup_report must never create setup STATE — `status` is the read anyone may run
    anytime without becoming "a setup in progress". (It is NOT fully side-effect-free: the
    readiness probe can materialize a fresh default profile's backing files, exactly as
    doctor does — that part is deliberate and documented, not guarded here.)"""
    engine.setup_report()
    cg_home = os.environ["CANONGRAPH_HOME"]
    state_path = os.path.join(cg_home, "setup", "state.json")
    assert not os.path.exists(state_path)


def test_install_command_is_the_single_source(home):
    from canongraph.cli import INSTALL_COMMAND
    assert _report()["install_command"] == INSTALL_COMMAND


# ---- version skew ------------------------------------------------------------------------


def test_skew_unknown_when_no_plugin_found(home):
    p = _report()["plugin"]
    assert p["installed_version"] is None
    assert p["skew"] is None            # honest: unknown, not false


def test_skew_via_claude_plugin_root(home, tmp_path, monkeypatch):
    from canongraph.cli import _version
    stale = _version() + "+older"        # guaranteed != the binary, whatever it reports
    root = tmp_path / "user" / "plugin"
    (root / ".claude-plugin").mkdir(parents=True)
    (root / ".claude-plugin" / "plugin.json").write_text(
        json.dumps({"name": "canongraph", "version": stale}))
    monkeypatch.setenv("CLAUDE_PLUGIN_ROOT", str(root))
    p = _report()["plugin"]
    assert p["installed_version"] == stale
    assert p["skew"] is True


def test_no_skew_when_versions_match(home, tmp_path, monkeypatch):
    from canongraph.cli import _version
    root = tmp_path / "user" / "plugin"
    (root / ".claude-plugin").mkdir(parents=True)
    (root / ".claude-plugin" / "plugin.json").write_text(
        json.dumps({"name": "canongraph", "version": _version()}))
    monkeypatch.setenv("CLAUDE_PLUGIN_ROOT", str(root))
    p = _report()["plugin"]
    assert p["installed_version"] == _version()
    assert p["skew"] is False


def _write_cache_manifest(tmp_path, version, marketplace="canongraph"):
    plug = (tmp_path / "user" / ".claude" / "plugins" / "cache" / marketplace
            / "canongraph" / version / ".claude-plugin")
    plug.mkdir(parents=True)
    (plug / "plugin.json").write_text(json.dumps({"name": "canongraph", "version": version}))
    return plug.parent


def _write_records(tmp_path, version, installed=True, enabled=True, marketplace="canongraph"):
    claude = tmp_path / "user" / ".claude"
    (claude / "plugins").mkdir(parents=True, exist_ok=True)
    plugins = {}
    if installed:
        plugins[f"canongraph@{marketplace}"] = [{
            "scope": "user", "version": version,
            "installPath": str(claude / "plugins" / "cache" / marketplace / "canongraph" / version)}]
    (claude / "plugins" / "installed_plugins.json").write_text(
        json.dumps({"version": 2, "plugins": plugins}))
    (claude / "settings.json").write_text(
        json.dumps({"enabledPlugins": {f"canongraph@{marketplace}": enabled}}))


def test_marketplace_checkout_alone_is_not_installed(home, tmp_path):
    plug = (tmp_path / "user" / ".claude" / "plugins" / "marketplaces" / "canongraph"
            / ".claude-plugin")
    plug.mkdir(parents=True)
    (plug / "plugin.json").write_text(json.dumps({"name": "canongraph", "version": "0.2.0"}))
    assert _report()["plugin"]["installed_version"] is None


def test_cache_only_is_not_installed(home, tmp_path):
    """Claude Code keeps the cache after `claude plugin uninstall`."""
    _write_cache_manifest(tmp_path, "0.1.0")
    assert _report()["plugin"]["installed_version"] is None


def test_cache_with_uninstalled_records_is_not_installed(home, tmp_path):
    _write_cache_manifest(tmp_path, "0.1.0")
    _write_records(tmp_path, "0.1.0", installed=False)
    assert _report()["plugin"]["installed_version"] is None


def test_installed_and_enabled_reports_cache_version(home, tmp_path):
    _write_cache_manifest(tmp_path, "0.1.0")
    _write_records(tmp_path, "0.1.0")
    assert _report()["plugin"]["installed_version"] == "0.1.0"


def test_installed_and_enabled_without_install_path_uses_cache(home, tmp_path):
    _write_cache_manifest(tmp_path, "0.9.0")
    _write_cache_manifest(tmp_path, "0.10.0")
    _write_records(tmp_path, "0.9.0")
    p = tmp_path / "user" / ".claude" / "plugins" / "installed_plugins.json"
    data = json.loads(p.read_text())
    for e in data["plugins"]["canongraph@canongraph"]:
        del e["installPath"]
        del e["version"]
    p.write_text(json.dumps(data))
    assert _report()["plugin"]["installed_version"] == "0.10.0"


def test_installed_but_disabled_is_not_installed(home, tmp_path):
    _write_cache_manifest(tmp_path, "0.1.0")
    _write_records(tmp_path, "0.1.0", enabled=False)
    assert _report()["plugin"]["installed_version"] is None


def test_unreadable_records_are_unknown(home, tmp_path):
    _write_cache_manifest(tmp_path, "0.1.0")
    _write_records(tmp_path, "0.1.0")
    (tmp_path / "user" / ".claude" / "plugins" / "installed_plugins.json").write_text("{nope")
    assert _report()["plugin"]["installed_version"] is None


def test_claude_plugin_root_wins_over_the_cache_scan(home, tmp_path, monkeypatch):
    _write_cache_manifest(tmp_path, "0.1.0")
    root = tmp_path / "user" / "plugin-root"
    (root / ".claude-plugin").mkdir(parents=True)
    (root / ".claude-plugin" / "plugin.json").write_text(
        json.dumps({"name": "canongraph", "version": "9.9.9"}))
    monkeypatch.setenv("CLAUDE_PLUGIN_ROOT", str(root))
    assert _report()["plugin"]["installed_version"] == "9.9.9"


def test_plugin_installed_caller_ignores_leftover_cache(home, tmp_path):
    from canongraph.clients_rest import _plugin_installed
    _write_cache_manifest(tmp_path, "0.1.0")
    assert _plugin_installed() is False
    _write_records(tmp_path, "0.1.0")
    assert _plugin_installed() is True


# ---- client wiring probes ----------------------------------------------------------------


def test_clients_absent_configs_probe_honestly(home):
    c = _report()["clients"]
    for name in ("claude-desktop", "cursor", "codex"):
        assert c[name]["exists"] is False
        assert c[name]["wired"] is False
        assert c[name]["config_path"]           # path is still reported so the skill can act


def test_claude_desktop_wired_detection(home, tmp_path):
    cfg = (tmp_path / "user" / "Library" / "Application Support" / "Claude"
           / "claude_desktop_config.json")
    cfg.parent.mkdir(parents=True)
    cfg.write_text(json.dumps(
        {"mcpServers": {"canongraph": {"command": "canongraph", "args": ["serve"]}}}))
    c = _report()["clients"]["claude-desktop"]
    assert c["exists"] is True and c["wired"] is True


def test_corrupt_client_config_reports_unknown_not_crash(home, tmp_path):
    cfg = tmp_path / "user" / ".cursor" / "mcp.json"
    cfg.parent.mkdir(parents=True)
    cfg.write_text("{not json")
    c = _report()["clients"]["cursor"]
    assert c["exists"] is True
    assert c["wired"] is None           # honest: unreadable, we don't know


def test_codex_wired_detection_is_textual(home, tmp_path):
    cfg = tmp_path / "user" / ".codex" / "config.toml"
    cfg.parent.mkdir(parents=True)
    cfg.write_text('[mcp_servers.canongraph]\ncommand = "canongraph"\nargs = ["serve"]\n')
    c = _report()["clients"]["codex"]
    assert c["exists"] is True and c["wired"] is True


def test_legacy_claude_json_duplicate_flagged(home, tmp_path):
    (tmp_path / "user" / ".claude.json").write_text(json.dumps(
        {"mcpServers": {"canongraph": {"command": "canongraph", "args": ["serve"]}}}))
    c = _report()["clients"]["legacy-claude-json"]
    assert c["wired"] is True           # the duplicate the plugin already covers


def test_valid_json_with_unexpected_shapes_never_crashes(home, tmp_path):
    """Detection runs on exactly the broken machines setup exists for: a config that PARSES
    but isn't the shape we expect must degrade to honest answers, never a traceback."""
    base = tmp_path / "user"
    cfg = base / ".cursor" / "mcp.json"
    cfg.parent.mkdir(parents=True)

    cfg.write_text(json.dumps({"mcpServers": "yes"}))            # non-dict registrations
    assert _report()["clients"]["cursor"]["wired"] is None

    cfg.write_text(json.dumps({"mcpServers": {"canongraph": "yes"}}))  # non-dict entry
    c = _report()["clients"]["cursor"]
    assert c["wired"] is True and c["command"] is None           # present, uninterpretable

    cfg.write_text(json.dumps(["not", "an", "object"]))          # non-dict document
    assert _report()["clients"]["cursor"]["wired"] is None


def test_non_utf8_configs_report_unknown_not_crash(home, tmp_path):
    base = tmp_path / "user"
    (base / ".cursor").mkdir(parents=True)
    (base / ".cursor" / "mcp.json").write_bytes(b"\xff\xfe{\x00}")
    (base / ".codex").mkdir()
    (base / ".codex" / "config.toml").write_bytes(b"\xff\xfemodel")
    clients = _report()["clients"]
    assert clients["cursor"]["wired"] is None
    assert clients["codex"]["wired"] is None


def test_codex_commented_header_counts_as_wired(home, tmp_path):
    cfg = tmp_path / "user" / ".codex" / "config.toml"
    cfg.parent.mkdir(parents=True)
    cfg.write_text('[mcp_servers.canongraph] # my memory server\ncommand = "canongraph"\n')
    c = _report()["clients"]["codex"]
    assert c["wired"] is True and c["command"] == "canongraph"


def test_codex_dotted_and_inline_forms_count_as_wired(home, tmp_path):
    cfg = tmp_path / "user" / ".codex" / "config.toml"
    cfg.parent.mkdir(parents=True)

    cfg.write_text('mcp_servers.canongraph.command = "canongraph"\n')      # dotted keys
    assert _report()["clients"]["codex"]["wired"] is True

    cfg.write_text('[mcp_servers]\ncanongraph = { command = "canongraph" }\n')  # inline
    assert _report()["clients"]["codex"]["wired"] is True


def test_codex_command_is_read_from_our_table_only(home, tmp_path):
    """A canongraph table with no command, followed by ANOTHER server's table: the neighbor's
    command must not be attributed to canongraph."""
    cfg = tmp_path / "user" / ".codex" / "config.toml"
    cfg.parent.mkdir(parents=True)
    cfg.write_text('[mcp_servers.canongraph]\nargs = ["serve"]\n\n'
                   '[mcp_servers.other]\ncommand = "other-server"\n')
    c = _report()["clients"]["codex"]
    assert c["wired"] is True and c["command"] is None


# ---- embedder probe ----------------------------------------------------------------------


def test_embedder_section_names_the_default_model(home):
    e = _report()["embedder"]
    assert e["provider"] == "model2vec"
    assert e["model"]                    # the pinned model id, whatever it is
    assert e["cached"] in (True, False)  # a probe result, never None


# ---- setup state -------------------------------------------------------------------------


def test_state_roundtrip_and_phases(home):
    assert engine.read_setup_state() is None
    engine.begin_setup(profile="default")
    st = engine.read_setup_state()
    assert st["phase"] == "in-progress" and st["profile"] == "default"
    assert st["started_at"] and st["updated_at"]
    engine.complete_setup()
    st = engine.read_setup_state()
    assert st["phase"] == "complete"


def test_complete_preserves_smoke_so_the_done_card_stays_verified(home):
    """complete_setup must keep the smoke state — the Done surface reads
    smoke.client_verified, so wiping it on completion would make Done read 'unverified'
    even right after it was verified."""
    engine.begin_setup(profile="default")
    engine.update_setup_state(step="done",
                              smoke={"server": "ok", "client_verified": True})
    state = engine.complete_setup()
    assert state["phase"] == "complete"
    assert state["smoke"]["client_verified"] is True
    assert state["step"] == "done"


def test_state_survives_corruption_honestly(home):
    engine.begin_setup(profile="default")
    path = engine._state_path()
    with open(path, "w") as f:
        f.write("{broken")
    assert engine.read_setup_state() is None   # unreadable state = no state, never a crash


def test_report_embeds_state(home):
    engine.begin_setup(profile="default")
    assert _report()["state"]["phase"] == "in-progress"


def test_begin_after_complete_starts_a_fresh_flow(home, monkeypatch):
    """Re-running setup months after completing it (wiring a new client) is a NEW story —
    it must not inherit the ancient started_at and read as a year-long stuck setup."""
    monkeypatch.setattr(engine, "_now_iso", lambda: "2026-01-01T00:00:00+0000")
    engine.begin_setup(profile="default")
    engine.complete_setup()
    monkeypatch.setattr(engine, "_now_iso", lambda: "2026-08-08T00:00:00+0000")
    state = engine.begin_setup()
    assert state["phase"] == "in-progress"
    assert state["started_at"] == "2026-08-08T00:00:00+0000"   # fresh, not inherited


def test_begin_while_in_progress_keeps_the_original_start(home, monkeypatch):
    monkeypatch.setattr(engine, "_now_iso", lambda: "2026-01-01T00:00:00+0000")
    engine.begin_setup(profile="default")
    monkeypatch.setattr(engine, "_now_iso", lambda: "2026-01-02T00:00:00+0000")
    state = engine.begin_setup()                               # the post-restart resume
    assert state["started_at"] == "2026-01-01T00:00:00+0000"
    assert state["updated_at"] == "2026-01-02T00:00:00+0000"


def test_update_after_complete_starts_a_fresh_flow(home):
    """Mutating after a completed setup (reopening the wizard to wire another client) must
    reset to a fresh in-progress flow, never leave phase='complete' with a live step."""
    engine.begin_setup(profile="default")
    engine.update_setup_state(step="wire", draft={"stale": True})
    engine.complete_setup()
    # A completed flow strips step/draft; reopening and advancing must begin anew.
    state = engine.update_setup_state(step="detect")
    assert state["phase"] == "in-progress"
    assert state["step"] == "detect"
    assert "draft" not in state or state.get("draft") is None
