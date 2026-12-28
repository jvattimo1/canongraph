"""Fable P7: memory_status() — the `canongraph doctor` view over MCP (health + provenance +
per-memory counts + capture status), read-only and coexistence-safe."""
import pytest

import canongraph.cli as C
import canongraph.server as S


@pytest.fixture
def home(monkeypatch, tmp_path):
    monkeypatch.setenv("CANONGRAPH_HOME", str(tmp_path))
    for var in ("CG_BACKEND", "CG_EMBEDDER", "CANONGRAPH_PROFILE", "CG_READ_ONLY", "CG_DATA_DIR"):
        monkeypatch.delenv(var, raising=False)
    S._reset_backend()
    yield tmp_path
    S._reset_backend()


def test_memory_status_shape_and_default_target(home):
    C.main(["init", "--name", "default"])
    C.main(["init", "--name", "work"])   # init activates the new profile
    S._reset_backend()
    ms = S.memory_status()

    assert set(ms) >= {"version", "profile", "ready", "readiness", "memories", "capture"}
    assert ms["profile"]["name"] == "work"
    names = {m["name"] for m in ms["memories"]}
    assert {"default", "work"} <= names
    # EXACTLY the active profile is flagged as the default write target.
    assert [m["name"] for m in ms["memories"] if m["default_write_target"]] == ["work"]
    for m in ms["memories"]:
        assert set(m) >= {"name", "entities", "relationships", "documents", "default_write_target"}
    assert set(ms["capture"]) == {"last", "pending_inbox", "config"}
    assert ms["capture"]["pending_inbox"] == 0


def test_memory_status_cross_profile(home):
    C.main(["init", "--name", "default"])
    C.main(["init", "--name", "other"])
    S._reset_backend()
    ms = S.memory_status(profile="other")
    assert ms["profile"]["name"] == "other"
    assert [m["name"] for m in ms["memories"] if m["default_write_target"]] == ["other"]
