"""P2 setup wizard: the OTHER two write surfaces over the one action layer — the
`setup_apply` MCP tool and the `setup submit` CLI. Each is a
thin adapter; these tests pin that they reach the same dispatch and honor the same gating,
so a step behaves identically however it is driven."""
import asyncio
import contextlib
import io
import json

import pytest

import canongraph.cli as C
import canongraph.server as S


@pytest.fixture()
def home(monkeypatch, tmp_path):
    cg_home = tmp_path / "cg"
    user_home = tmp_path / "user"
    user_home.mkdir()
    monkeypatch.setenv("CANONGRAPH_HOME", str(cg_home))
    monkeypatch.setenv("HOME", str(user_home))
    monkeypatch.setenv("CG_EMBEDDER", "model2vec")
    monkeypatch.delenv("CLAUDE_PLUGIN_ROOT", raising=False)
    for var in ("CG_TOPOLOGY", "CG_DATA_DIR", "CG_BACKEND", "CANONGRAPH_PROFILE",
                "CG_READ_ONLY", "CANONGRAPH_LOCK_MEMORIES"):
        monkeypatch.delenv(var, raising=False)
    S._reset_backend()
    yield tmp_path
    S._reset_backend()


def _run(argv):
    buf = io.StringIO()
    with contextlib.redirect_stdout(buf):
        code = C.main(argv)
    return code, buf.getvalue()


# ── setup_apply MCP tool ─────────────────────────────────────────────────────────────────────


def test_setup_apply_dispatches_to_the_action_layer(home):
    r = S.setup_apply("begin", {})
    assert r["ok"] is True and r["report"]["state"]["phase"] == "in-progress"


def test_setup_apply_relays_errors(home):
    r = S.setup_apply("frobnicate", {})
    assert r["ok"] is False and "frobnicate" in r["error"]


def test_setup_apply_creates_a_memory(home):
    S.setup_apply("begin", {})
    r = S.setup_apply("create_simple", {"name": "work"})
    assert r["ok"] is True
    assert r["report"]["profile"]["name"] == "work"


def test_setup_apply_is_a_write_tool_registered(home):
    tools = {t.name: t for t in asyncio.run(S.mcp.list_tools())}
    assert "setup_apply" in tools
    assert tools["setup_apply"].annotations.readOnlyHint is False


def test_setup_apply_suppressed_under_read_only(home, monkeypatch):
    monkeypatch.setenv("CG_READ_ONLY", "1")
    S._register_write_tools()
    try:
        names = {t.name for t in asyncio.run(S.mcp.list_tools())}
        assert "setup_apply" not in names
    finally:
        monkeypatch.delenv("CG_READ_ONLY")
        S._register_write_tools()

def test_setup_apply_suppressed_when_memories_locked(home, monkeypatch):
    """setup_apply can create memories, so CANONGRAPH_LOCK_MEMORIES must suppress it — even
    though data capture stays allowed."""
    monkeypatch.setenv("CANONGRAPH_LOCK_MEMORIES", "1")
    S._register_write_tools()
    try:
        names = {t.name for t in asyncio.run(S.mcp.list_tools())}
        assert "setup_apply" not in names
        assert "ingest" in names                # a plain data write still available
    finally:
        monkeypatch.delenv("CANONGRAPH_LOCK_MEMORIES")
        S._register_write_tools()


# ── CLI: setup submit ────────────────────────────────────────────────────────────────────────


def test_cli_submit_dispatches_and_prints_json(home):
    _run(["setup", "begin"])
    code, out = _run(["setup", "submit", "--action", "note",
                      "--json-args", '{"text": "from the cli"}'])
    assert code == 0
    result = json.loads(out)
    assert result["ok"] is True
    assert any("from the cli" in e["text"]
               for e in result["report"]["state"]["events"])


def test_cli_submit_reads_args_from_a_file(home, tmp_path):
    _run(["setup", "begin"])
    draft = tmp_path / "args.json"
    draft.write_text(json.dumps({"name": "work"}))
    code, out = _run(["setup", "submit", "--action", "create_simple",
                      "--args-file", str(draft)])
    assert code == 0
    assert json.loads(out)["report"]["profile"]["name"] == "work"


def test_cli_submit_failure_is_exit_1_and_pure_json(home):
    code, out = _run(["setup", "submit", "--action", "frobnicate"])
    assert code == 1
    assert json.loads(out)["ok"] is False       # whole stdout still parses


def test_cli_submit_bad_json_args_is_a_clean_error(home, capsys):
    code, _ = _run(["setup", "submit", "--action", "note", "--json-args", "{not json"])
    assert code == 2
    assert capsys.readouterr().err
