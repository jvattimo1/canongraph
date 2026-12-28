"""Fable F4/P6: `configure_capture` — the MCP write tool that lets the agent change the capture
pipeline's configuration conversationally ("pause auto-capture", "turn on the stop hook") with NO
env vars and no restart. Admin-gated like use_profile/create_profile/extend (memory-admin verb):
CG_READ_ONLY suppresses it universally; CANONGRAPH_LOCK_MEMORIES suppresses it in addition to the
other data writers staying available.
"""
import tempfile
import shutil

import pytest

import canongraph.server as S
from canongraph import profile as P


@pytest.fixture()
def home(monkeypatch, tmp_path):
    monkeypatch.setenv("CANONGRAPH_HOME", str(tmp_path))
    for var in ("CG_TOPOLOGY", "CG_DATA_DIR", "CG_BACKEND", "CANONGRAPH_PROFILE", "CG_READ_ONLY",
                "CANONGRAPH_LOCK_MEMORIES"):
        monkeypatch.delenv(var, raising=False)
    P.create_profile("work", topology_src="topologies/buyout-pe.yaml")
    P.set_active_profile("work")
    S._reset_backend()
    yield str(tmp_path)
    S._reset_backend()


def test_configure_capture_merges_only_given_fields(home):
    root = P.profile_dir("work")
    out = S.configure_capture(min_turns=5)
    assert out["profile"] == "work"
    assert out["capture"] == {"min_turns": 5}
    assert out["effective"]["min_turns"] == 5
    assert out["effective"]["min_chars"] == P.DEFAULT_CAPTURE_CONFIG["min_chars"]   # untouched

    out2 = S.configure_capture(stop_hook=True)
    assert out2["capture"] == {"min_turns": 5, "stop_hook": True}   # min_turns preserved
    assert P.capture_config(root) == {"min_turns": 5, "stop_hook": True}


def test_configure_capture_returns_effective_with_env_still_winning(home, monkeypatch):
    S.configure_capture(demote_floor=0.6)
    assert S._demote_floor() == 0.6
    monkeypatch.setenv("CG_PRUNE_MIN_CONFIDENCE", "0.9")
    out = S.configure_capture(min_turns=1)   # any call re-reports the CURRENT effective config
    assert out["effective"]["demote_floor"] == 0.9   # env overrides the profile value
    assert S._demote_floor() == 0.9


def test_configure_capture_rejects_invalid_values(home):
    with pytest.raises(ValueError):
        S.configure_capture(demote_floor=5.0)
    with pytest.raises(ValueError):
        S.configure_capture(structured="bogus")
    # nothing was persisted by the rejected calls
    assert P.capture_config(P.profile_dir("work")) is None


def test_configure_capture_is_off_the_mcp_surface():
    """Phase 2: capture policy is the CLI's (`canongraph capture config`) — what the hooks read."""
    names = {fn.__name__ for fn, _ann in S._WRITE_TOOLS}
    assert "configure_capture" not in names
    assert "configure_capture" in S._RETIRED_MCP_TOOLS

def test_configure_capture_is_memory_admin_gated():
    assert "configure_capture" in S._MEMORY_ADMIN_TOOLS


def test_configure_capture_suppressed_under_read_only(home, monkeypatch):
    monkeypatch.setenv("CG_READ_ONLY", "1")
    S._register_write_tools()
    try:
        assert "configure_capture" not in S.mcp._tool_manager._tools
    finally:
        monkeypatch.delenv("CG_READ_ONLY", raising=False)
        S._register_write_tools()


def test_configure_capture_suppressed_under_lock_memories_but_ingest_stays(home, monkeypatch):
    monkeypatch.setenv("CANONGRAPH_LOCK_MEMORIES", "1")
    S._register_write_tools()
    try:
        registered = S.mcp._tool_manager._tools
        assert "configure_capture" not in registered
        assert "ingest" in registered   # data writes stay available
    finally:
        monkeypatch.delenv("CANONGRAPH_LOCK_MEMORIES", raising=False)
        S._register_write_tools()


def test_configure_capture_requires_admin_role(home):
    """The admin gate is in the verb itself, so it holds with no MCP registration at all."""
    from canongraph.authz import MemoryAdminDenied
    writer = S._REQUEST_ROLE.set("writer")
    try:
        with pytest.raises(MemoryAdminDenied, match="admin"):
            S.configure_capture(min_turns=5)
    finally:
        S._REQUEST_ROLE.reset(writer)
    admin = S._REQUEST_ROLE.set("admin")
    try:
        out = S.configure_capture(min_turns=5)
        assert "error" not in out
        assert out["capture"]["min_turns"] == 5
    finally:
        S._REQUEST_ROLE.reset(admin)

def test_configure_capture_on_adhoc_profile_raises(monkeypatch, tmp_path):
    """An ad-hoc CG_TOPOLOGY/CG_DATA_DIR target has no profile.json to write into."""
    d = tempfile.mkdtemp()
    try:
        monkeypatch.setenv("CG_BACKEND", "embedded")
        monkeypatch.setenv("CG_DATA_DIR", d)
        monkeypatch.setenv("CG_TOPOLOGY", "topologies/buyout-pe.yaml")
        monkeypatch.delenv("CANONGRAPH_PROFILE", raising=False)
        S._reset_backend()
        with pytest.raises(ValueError):
            S.configure_capture(min_turns=5)
    finally:
        S._reset_backend()
        shutil.rmtree(d, ignore_errors=True)
