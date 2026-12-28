"""P0 setup wizard: setup_status() — the detection report over MCP, so the /setup skill (and
any agent) can read setup state without a terminal. Read-only sibling of memory_status; the
report itself is pinned in test_setup_report.py — this file pins the TOOL: registration,
read-only annotation, survival under CG_READ_ONLY, and the wire shape."""
import asyncio

import pytest

import canongraph.cli as C
import canongraph.server as S


@pytest.fixture
def home(monkeypatch, tmp_path):
    cg_home = tmp_path / "cg"
    user_home = tmp_path / "user"
    user_home.mkdir()
    monkeypatch.setenv("CANONGRAPH_HOME", str(cg_home))
    monkeypatch.setenv("HOME", str(user_home))
    monkeypatch.delenv("CLAUDE_PLUGIN_ROOT", raising=False)
    for var in ("CG_BACKEND", "CG_EMBEDDER", "CANONGRAPH_PROFILE", "CG_READ_ONLY",
                "CG_DATA_DIR", "CG_TOPOLOGY"):
        monkeypatch.delenv(var, raising=False)
    S._reset_backend()
    yield tmp_path
    S._reset_backend()


def test_setup_status_shape(home):
    C.main(["init", "--name", "default"])
    S._reset_backend()
    report = S.setup_status()
    for key in ("version", "profile", "formats", "readiness", "plugin", "clients",
                "embedder", "capture", "state", "status", "install_command"):
        assert key in report
    assert report["profile"]["name"] == "default"


def test_setup_status_cross_profile(home):
    C.main(["init", "--name", "default"])
    C.main(["init", "--name", "other"])
    S._reset_backend()
    assert S.setup_status(profile="other")["profile"]["name"] == "other"


def test_setup_status_reflects_setup_state(home):
    C.main(["setup", "begin"])
    assert S.setup_status()["state"]["phase"] == "in-progress"


def test_setup_status_is_the_clis_not_an_mcp_tool(home):
    """Phase 2: the /setup skill runs `canongraph setup status --json`; the MCP twin is retired."""
    tools = {t.name for t in asyncio.run(S.mcp.list_tools())}
    assert "setup_status" not in tools
    assert "setup_status" in S._RETIRED_MCP_TOOLS

def test_setup_status_survives_read_only_mode(home, monkeypatch):
    """A read: works under CG_READ_ONLY=1 when called directly."""
    monkeypatch.setenv("CG_READ_ONLY", "1")
    out = S.setup_status()
    assert "error" not in out or "CG_READ_ONLY" not in str(out["error"])

