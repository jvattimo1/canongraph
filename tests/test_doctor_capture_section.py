"""F4/P2: `canongraph doctor` gains a capture section (last capture step, pending-inbox count,
effective config) — it used to say nothing about capture, which is why F1 took a sandbox
reproduction to discover."""
import contextlib
import io
import os
import subprocess
import sys
import time
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parent.parent
@contextlib.contextmanager
def _hold_graph_lock(topology_path, data_dir, tmp_path):
    """Hold the memory open from a genuinely separate OS process — how a live `canongraph serve`
    holds it (tests/_memory_holder.py)."""
    from tests._memory_holder import hold_memory
    with hold_memory(topology_path, data_dir, tmp_path) as proc:
        yield proc


def _run(cli_module, argv):
    buf = io.StringIO()
    with contextlib.redirect_stdout(buf):
        code = cli_module.main(argv)
    return code, buf.getvalue()


@pytest.fixture()
def home(monkeypatch, tmp_path):
    monkeypatch.setenv("CANONGRAPH_HOME", str(tmp_path))
    for var in ("CG_TOPOLOGY", "CG_DATA_DIR", "CG_BACKEND", "CANONGRAPH_PROFILE", "CG_READ_ONLY"):
        monkeypatch.delenv(var, raising=False)
    return str(tmp_path)


def test_doctor_reports_capture_section_with_no_activity(home):
    import canongraph.cli as C
    code, out = _run(C, ["doctor"])
    assert code == 0
    assert "capture:" in out
    assert "no capture activity recorded yet" in out
    assert "pending inbox: 0" in out
    assert "config:" in out
    assert "demote_floor=" in out


def test_doctor_reports_pending_inbox_count_and_last_step(home):
    import canongraph.cli as C
    from canongraph import profile as P
    from canongraph import inbox
    root = P.profile_dir("default")
    inbox.spool_session(root, "doc-1", "hello", "session:s1", "s1")
    inbox.append_ledger(root, "spool", ok=True, doc_id="doc-1", session="s1")

    code, out = _run(C, ["doctor"])
    assert code == 0
    assert "last: spool ok=True" in out
    # doctor auto-drains a pending inbox when it can (no server running) -- the item should be
    # gone afterward and a "drained now" line reported.
    assert "drained now: 1" in out
    assert inbox.pending(root) == []


def test_doctor_reports_effective_capture_config_from_env(home, monkeypatch):
    import canongraph.cli as C
    monkeypatch.setenv("CANONGRAPH_STOP_CAPTURE", "1")
    monkeypatch.setenv("CANONGRAPH_STRUCTURED_AUTOCAPTURE", "1")   # RETIRED value (P3) -> inert
    monkeypatch.setenv("CANONGRAPH_DEMOTE_FLOOR", "0.5")
    code, out = _run(C, ["doctor"])
    assert code == 0
    assert "stop_capture=True" in out
    # F4: a plain "1" no longer activates the structured pass, so doctor must NOT claim it's on.
    assert "structured_autocapture=False" in out
    assert "demote_floor=0.5" in out
    # the deprecated structured pass survives only under the explicit =legacy opt-in.
    monkeypatch.setenv("CANONGRAPH_STRUCTURED_AUTOCAPTURE", "legacy")
    code, out = _run(C, ["doctor"])
    assert "structured_autocapture=True" in out


def test_doctor_does_not_drain_when_a_server_holds_the_lock(home, tmp_path):
    """When the graph is IN-USE (a live server holds the lock), doctor must NOT attempt to open
    a competing backend to drain -- it just reports the pending count."""
    import canongraph.cli as C
    from canongraph import profile as P
    from canongraph import inbox

    rp = P.resolve_profile(explicit="default")   # auto-creates the profile + topology.yaml
    inbox.spool_session(rp.root, "doc-1", "hello", "session:s1", "s1")
    with _hold_graph_lock(rp.topology_path, rp.data_dir, tmp_path):
        code, out = _run(C, ["doctor"])

    assert code == 0
    assert "IN-USE" in out
    assert "pending inbox: 1" in out
    assert "drained now" not in out
    assert len(inbox.pending(rp.root)) == 1
