"""P2: `capture_status` MCP tool — observability over the capture pipeline (recent ledger
entries, pending-inbox count, effective config), driven against the EMBEDDED backend."""
import pytest


@pytest.fixture()
def embedded_profile(monkeypatch, tmp_path):
    import canongraph.server as S
    from canongraph import profile as P
    monkeypatch.setenv("CANONGRAPH_HOME", str(tmp_path))
    for var in ("CG_TOPOLOGY", "CG_DATA_DIR", "CG_BACKEND", "CANONGRAPH_PROFILE", "CG_READ_ONLY"):
        monkeypatch.delenv(var, raising=False)
    monkeypatch.setenv("CG_EMBEDDER", "model2vec")
    P.create_profile("work", topology_src="topologies/buyout-pe.yaml")
    P.set_active_profile("work")
    S._reset_backend()
    yield "work"
    l, g = S._backend()
    l.close(); g.close()
    S._reset_backend()


def _root(S):
    return S._resolved().root


def test_capture_status_shape_empty(embedded_profile):
    import canongraph.server as S
    out = S.capture_status()
    assert out["profile"] == "work"
    assert out["recent"] == []
    assert out["pending_inbox"] == 0
    assert "config" in out and "demote_floor" in out["config"]


def test_capture_status_reports_pending_and_recent(embedded_profile):
    import canongraph.server as S
    from canongraph import inbox
    root = _root(S)
    inbox.spool_session(root, "doc-1", "hello", "session:s1", "s1")
    inbox.append_ledger(root, "spool", ok=True, doc_id="doc-1", session="s1")
    out = S.capture_status()
    assert out["pending_inbox"] == 1
    assert len(out["recent"]) == 1
    assert out["recent"][0]["step"] == "spool"
    assert out["recent"][0]["ok"] is True


def test_capture_status_reflects_effective_env_config(embedded_profile, monkeypatch):
    import canongraph.server as S
    monkeypatch.setenv("CANONGRAPH_STOP_CAPTURE", "1")
    monkeypatch.setenv("CANONGRAPH_STRUCTURED_AUTOCAPTURE", "1")   # RETIRED value (P3) -> inert
    monkeypatch.setenv("CANONGRAPH_DEMOTE_FLOOR", "0.5")
    out = S.capture_status()
    assert out["config"]["stop_capture"] is True
    # F4: "1" no longer activates the structured pass -> must report False, not a false "on".
    assert out["config"]["structured_autocapture"] is False
    assert out["config"]["demote_floor"] == 0.5
    # only the explicit =legacy opt-in still reports on.
    monkeypatch.setenv("CANONGRAPH_STRUCTURED_AUTOCAPTURE", "legacy")
    assert S.capture_status()["config"]["structured_autocapture"] is True


def test_capture_status_reflects_a_real_drain(embedded_profile):
    """Integration with drain_inbox: after a real drain, capture_status shows the drain step and
    zero pending."""
    import canongraph.server as S
    from canongraph import inbox
    root = _root(S)
    inbox.spool_session(root, "doc-1", "Acme is a fast-growing company.", "session:s1", "s1")
    S.drain_inbox()
    status = S.capture_status()
    assert status["pending_inbox"] == 0
    steps = [e["step"] for e in status["recent"]]
    assert "drain" in steps
