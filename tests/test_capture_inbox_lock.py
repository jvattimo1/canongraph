"""F1 end-to-end: hold the memory open from another process the way a live `canongraph serve`
would, then drive the CLI paths a hook/session would use. `ingest-transcript` now lands directly
(no graph file lock exists since Phase 1); `spool-transcript` ALWAYS spools without ever touching
the backend, and `canongraph drain` lands it with a spool -> drain ledger trail — the acceptance
test from the diagnosis doc (Part 3, item 1)."""
import contextlib
import io
import json
import os
import subprocess
import sys
import time
from pathlib import Path

import pytest

import canongraph.cli as C

REPO_ROOT = Path(__file__).resolve().parent.parent
TOPO_PATH = "topologies/buyout-pe.yaml"

SAMPLE = [
    {"type": "user", "sessionId": "sess-lock", "timestamp": "2026-07-16T09:00:00.000Z",
     "message": {"role": "user", "content": "Acme is a cybersecurity company."}},
    {"type": "assistant", "sessionId": "sess-lock", "timestamp": "2026-07-16T09:00:05.000Z",
     "message": {"role": "assistant", "content": [
         {"type": "text", "text": "Noted — Acme operates in the cyber sector."}]}},
]


def _run(argv):
    buf = io.StringIO()
    with contextlib.redirect_stdout(buf):
        code = C.main(argv)
    return code, buf.getvalue()


def _write_transcript(path, records):
    with open(path, "w", encoding="utf-8") as f:
        f.write("\n".join(json.dumps(r) for r in records) + "\n")


@pytest.fixture()
def emb_profile(monkeypatch, tmp_path):
    from canongraph import profile as P
    monkeypatch.setenv("CANONGRAPH_HOME", str(tmp_path))
    for var in ("CG_TOPOLOGY", "CG_DATA_DIR", "CG_BACKEND", "CANONGRAPH_PROFILE", "CG_READ_ONLY"):
        monkeypatch.delenv(var, raising=False)
    # This file's SAMPLE transcript is a short (2-turn) exchange, deliberately below the P5
    # substance-gate defaults -- these tests are about the F1 spool/drain lock repro, not the
    # gate (which has its own dedicated tests), so force capture here.
    monkeypatch.setenv("CAPTURE_FORCE", "1")
    P.create_profile("me", topology_src=TOPO_PATH)
    return P


@contextlib.contextmanager
def _hold_graph_lock(profile_root, tmp_path):
    """Hold the memory open from a genuinely separate OS process, the way a live `canongraph
    serve` does (tests/_memory_holder.py)."""
    from tests._memory_holder import hold_memory
    with hold_memory(os.path.join(profile_root, "topology.yaml"), profile_root, tmp_path) as proc:
        yield proc


def _docs_via_log_store(P, name="me"):
    from canongraph.viewer import _open_log_store
    from canongraph.profile import resolve_read_profile
    log = _open_log_store(resolve_read_profile(name))
    try:
        return log.current_documents()
    finally:
        log.close()


def test_ingest_transcript_lands_directly_while_another_process_serves_the_memory(emb_profile,
                                                                                tmp_path):
    """F1 was: a live server held Kùzu's single-writer lock, so a hook's `ingest-transcript` could
    not open the memory at all — hence the spool-and-drain machinery. Since Phase 1 there is no
    graph file lock: two processes share one memory and SQLite serializes their writes. So the
    same situation now simply INGESTS, with nothing left waiting in the inbox."""
    P = emb_profile
    root = P.profile_dir("me")
    tp = str(tmp_path / "sess-lock.jsonl")
    _write_transcript(tp, SAMPLE)

    with _hold_graph_lock(root, tmp_path):
        code, out = _run(["--profile", "me", "ingest-transcript", tp])

    assert code == 0, out
    assert "spooled" not in out.lower()

    from canongraph import inbox
    assert inbox.pending(root) == []
    docs = [d for d in _docs_via_log_store(P) if d["doc_id"] == "session-sess-lock"]
    assert len(docs) == 1 and "cybersecurity" in docs[0]["text"]


def test_spool_transcript_never_opens_the_backend(emb_profile, tmp_path, monkeypatch):
    P = emb_profile
    root = P.profile_dir("me")
    tp = str(tmp_path / "sess-lock2.jsonl")
    _write_transcript(tp, SAMPLE)

    # Poison _open_backend / make_backend so a call to either would raise loudly -- proves
    # spool-transcript truly never touches the graph/backend, lock or no lock.
    def _boom(*a, **kw):
        raise AssertionError("spool-transcript must never open the backend")
    monkeypatch.setattr(C, "_open_backend", _boom)

    code, out = _run(["--profile", "me", "spool-transcript", tp])
    assert code == 0, out
    assert "spooled" in out.lower()

    from canongraph import inbox
    assert len(inbox.pending(root)) == 1


def test_end_to_end_hold_lock_spool_release_drain(emb_profile, tmp_path):
    """The diagnosis doc's acceptance test: hold the lock, fire the spool path (what the
    SessionEnd hook now does), release the lock, `canongraph drain` -- the document lands and the
    ledger shows spool -> drain ok."""
    P = emb_profile
    root = P.profile_dir("me")
    tp = str(tmp_path / "sess-lock.jsonl")
    _write_transcript(tp, SAMPLE)

    with _hold_graph_lock(root, tmp_path):
        code, _ = _run(["--profile", "me", "spool-transcript", tp])
        assert code == 0

    # Lock released -- drain now (the no-server case).
    code, out = _run(["--profile", "me", "drain"])
    assert code == 0, out
    assert "drained 1" in out

    docs = _docs_via_log_store(P)
    session_docs = [d for d in docs if d["doc_id"] == "session-sess-lock"]
    assert len(session_docs) == 1
    assert "cybersecurity" in (session_docs[0].get("text") or "")

    from canongraph import inbox
    assert inbox.pending(root) == []
    entries = [e["step"] for e in inbox.read_ledger(root, n=20)]
    assert "spool" in entries
    assert "drain" in entries
    assert entries.index("spool") < entries.index("drain")


def test_drain_command_reports_empty_inbox(emb_profile):
    code, out = _run(["--profile", "me", "drain"])
    assert code == 0
    assert "empty" in out.lower()


def test_drain_command_refuses_under_read_only(emb_profile, tmp_path, monkeypatch):
    P = emb_profile
    root = P.profile_dir("me")
    tp = str(tmp_path / "sess-lock.jsonl")
    _write_transcript(tp, SAMPLE)
    _run(["--profile", "me", "spool-transcript", tp])
    monkeypatch.setenv("CG_READ_ONLY", "1")

    buf, err = io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(buf), contextlib.redirect_stderr(err):
        code = C.main(["--profile", "me", "drain"])
    assert code != 0
    assert "read-only" in (buf.getvalue() + err.getvalue()).lower()

    from canongraph import inbox
    assert len(inbox.pending(root)) == 1   # nothing drained
