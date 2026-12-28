"""P0 setup wizard: the `canongraph setup` CLI — the conversational wizard's deterministic
mechanic. `setup status --json` is the agent's detection surface (pure JSON, read-only),
`setup begin/complete` are the state markers the /setup skill and the SessionStart resume
hint share, and bare `setup` is the human overview with next actions."""
import contextlib
import io
import json
import os

import pytest


def _run(argv):
    import canongraph.cli as C
    buf = io.StringIO()
    with contextlib.redirect_stdout(buf):
        code = C.main(argv)
    return code, buf.getvalue()


@pytest.fixture()
def home(monkeypatch, tmp_path):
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


# ── routing ────────────────────────────────────────────────────────────────────────────────


def test_setup_is_a_known_subcommand():
    from canongraph.cli import KNOWN_SUBCOMMANDS
    assert "setup" in KNOWN_SUBCOMMANDS   # else main() routes it to serve()


def test_parser_routes_setup_verbs():
    from canongraph.cli import _HANDLERS, _build_parser
    parser = _build_parser()
    assert _HANDLERS["setup"] is not None
    assert parser.parse_args(["setup"]).setup_action is None
    assert parser.parse_args(["setup", "status"]).setup_action == "status"
    assert parser.parse_args(["setup", "status", "--json"]).json is True
    assert parser.parse_args(["setup", "begin"]).setup_action == "begin"
    assert parser.parse_args(["setup", "complete"]).setup_action == "complete"


# ── setup status ───────────────────────────────────────────────────────────────────────────


def test_status_json_is_pure_parseable_json(home):
    code, out = _run(["setup", "status", "--json"])
    assert code == 0
    report = json.loads(out)              # the ENTIRE stdout must be valid JSON
    for key in ("version", "profile", "plugin", "clients", "embedder", "state", "status"):
        assert key in report


def test_status_is_a_report_not_a_gate(home):
    """Unlike doctor, `setup status` never signals NOT-READY via its exit code — it is the
    skill's detection read, and 'not ready yet' is its normal, successful answer mid-setup."""
    code, _ = _run(["setup", "status", "--json"])
    assert code == 0


def test_status_does_not_create_state(home):
    _run(["setup", "status", "--json"])
    from canongraph.wizard import engine
    assert engine.read_setup_state() is None


# ── begin / complete ───────────────────────────────────────────────────────────────────────


def test_begin_then_complete_roundtrips_through_status(home):
    code, _ = _run(["setup", "begin"])
    assert code == 0
    _, out = _run(["setup", "status", "--json"])
    assert json.loads(out)["state"]["phase"] == "in-progress"
    code, _ = _run(["setup", "complete"])
    assert code == 0
    _, out = _run(["setup", "status", "--json"])
    assert json.loads(out)["state"]["phase"] == "complete"


def test_begin_records_the_resolved_profile(home):
    _run(["setup", "begin"])
    from canongraph.wizard import engine
    assert engine.read_setup_state()["profile"] == "default"


def test_begin_honors_an_explicit_profile(home):
    import canongraph.cli as C
    C.main(["init", "--name", "work"])
    code, _ = _run(["setup", "begin", "--profile", "work"])
    assert code == 0
    from canongraph.wizard import engine
    assert engine.read_setup_state()["profile"] == "work"


def test_setup_verbs_fail_closed_on_an_invalid_profile(home, capsys):
    """Resolution failures ride main()'s ProfileError wrapper: clean stderr + exit 2, the
    same contract every other subcommand honors — no traceback, no state written."""
    code, _ = _run(["setup", "begin", "--profile", "bad/name"])
    assert code == 2
    assert capsys.readouterr().err
    from canongraph.wizard import engine
    assert engine.read_setup_state() is None


# ── bare `setup` (human overview) ──────────────────────────────────────────────────────────


def test_bare_setup_prints_overview_and_next_actions(home):
    code, out = _run(["setup"])
    assert code == 0
    assert "status:" in out
    assert "next:" in out


def test_bare_setup_names_the_install_command_when_binary_missing(home, monkeypatch):
    import shutil
    import canongraph.cli as C
    monkeypatch.setattr(shutil, "which", lambda name: None)
    code, out = _run(["setup"])
    assert code == 0
    assert C.INSTALL_COMMAND in out


def test_bare_setup_suggests_warmup_when_model_uncached(home, monkeypatch):
    from canongraph import embed
    monkeypatch.setattr(embed, "pinned_model_is_cached", lambda: False)
    _, out = _run(["setup"])
    assert "canongraph warmup" in out


def test_bare_setup_reports_unreadable_client_config_as_unknown(home, tmp_path):
    cfg = tmp_path / "user" / ".cursor" / "mcp.json"
    cfg.parent.mkdir(parents=True)
    cfg.write_text("{not json")
    _, out = _run(["setup"])
    assert "unknown (config unreadable)" in out
    assert "cursor" in out.split("unknown (config unreadable):")[1].splitlines()[0]


# ── doctor surfaces skew too ───────────────────────────────────────────────────────────────


def test_doctor_reports_version_skew_when_provable(home, tmp_path, monkeypatch):
    import json as _json
    from canongraph.cli import _version
    root = tmp_path / "user" / "plugin"
    (root / ".claude-plugin").mkdir(parents=True)
    (root / ".claude-plugin" / "plugin.json").write_text(
        _json.dumps({"name": "canongraph", "version": _version() + "+older"}))
    monkeypatch.setenv("CLAUDE_PLUGIN_ROOT", str(root))
    _, out = _run(["doctor"])
    assert "version skew" in out


def test_doctor_is_quiet_about_skew_when_unknowable(home):
    _, out = _run(["doctor"])          # no plugin discoverable in the isolated home
    assert "version skew" not in out
