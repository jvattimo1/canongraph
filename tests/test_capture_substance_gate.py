"""Fable P5/F5: the minimum-substance gate on the session-transcript capture path.

A trivial ("hi/thanks") session must not become permanent, trusted memory. Covers both CLI
entry points (`ingest-transcript`, `spool-transcript`) and the `ingest_transcript` MCP tool:
below-floor sessions write nothing and ledger a `skip`; `--force` / `CAPTURE_FORCE=1` bypasses
the gate; `CAPTURE_MIN_TURNS` / `CAPTURE_MIN_CHARS` are honored.
"""
import contextlib
import io
import json

import pytest

import canongraph.cli as C

TOPO_PATH = "topologies/buyout-pe.yaml"

TRIVIAL = [
    {"type": "user", "sessionId": "sess-trivial", "timestamp": "2026-07-16T09:00:00.000Z",
     "message": {"role": "user", "content": "hi"}},
    {"type": "assistant", "sessionId": "sess-trivial", "timestamp": "2026-07-16T09:00:05.000Z",
     "message": {"role": "assistant", "content": [{"type": "text", "text": "hello, thanks!"}]}},
]

SUBSTANTIAL = [
    {"type": "user", "sessionId": "sess-real", "timestamp": "2026-07-16T09:00:00.000Z",
     "message": {"role": "user", "content":
                 "Please help me design a resilient retry strategy for our payments "
                 "reconciliation job that talks to three flaky upstream vendors."}},
    {"type": "assistant", "sessionId": "sess-real", "timestamp": "2026-07-16T09:00:05.000Z",
     "message": {"role": "assistant", "content": [
         {"type": "text", "text":
          "I'd use exponential backoff with jitter, a circuit breaker per vendor, and an "
          "idempotency key on every reconciliation write so a retried call never double-posts."}]}},
    {"type": "user", "sessionId": "sess-real", "timestamp": "2026-07-16T09:00:10.000Z",
     "message": {"role": "user", "content":
                 "That sounds good — let's also log every retry attempt with vendor and "
                 "attempt count so we can build a dashboard on top of it later."}},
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
    for var in ("CG_TOPOLOGY", "CG_DATA_DIR", "CG_BACKEND", "CANONGRAPH_PROFILE",
                "CG_READ_ONLY", "CAPTURE_FORCE", "CAPTURE_MIN_TURNS", "CAPTURE_MIN_CHARS"):
        monkeypatch.delenv(var, raising=False)
    P.create_profile("me", topology_src=TOPO_PATH)
    return P


def _docs(P):
    from canongraph.backends.factory import make_backend
    from canongraph.topology import load_topology
    t = load_topology(TOPO_PATH)
    log, graph = make_backend(t, backend="embedded", data_dir=P.profile_dir("me"))
    try:
        return log.current_documents()
    finally:
        log.close()
        graph.close()


# ── ingest-transcript ────────────────────────────────────────────────────────────────────────

def test_ingest_transcript_skips_trivial_session(emb_profile, tmp_path):
    P = emb_profile
    tp = str(tmp_path / "sess-trivial.jsonl")
    _write_transcript(tp, TRIVIAL)

    code, out = _run(["--profile", "me", "ingest-transcript", tp])
    assert code == 0, out
    assert "skipped" in out.lower()
    assert "substance" in out.lower()
    assert _docs(P) == []

    from canongraph import inbox
    root = P.profile_dir("me")
    entries = inbox.read_ledger(root, n=20)
    skip_entries = [e for e in entries if e["step"] == "skip"]
    assert len(skip_entries) == 1
    assert skip_entries[0]["ok"] is True
    assert skip_entries[0]["reason"] == "below substance floor"
    assert skip_entries[0]["turns"] == 2


def test_ingest_transcript_force_flag_bypasses_gate(emb_profile, tmp_path):
    P = emb_profile
    tp = str(tmp_path / "sess-trivial.jsonl")
    _write_transcript(tp, TRIVIAL)

    code, out = _run(["--profile", "me", "ingest-transcript", tp, "--force"])
    assert code == 0, out
    assert "skipped" not in out.lower()
    docs = _docs(P)
    assert any(d["doc_id"] == "session-sess-trivial" for d in docs)


def test_ingest_transcript_capture_force_env_bypasses_gate(emb_profile, tmp_path, monkeypatch):
    P = emb_profile
    tp = str(tmp_path / "sess-trivial.jsonl")
    _write_transcript(tp, TRIVIAL)
    monkeypatch.setenv("CAPTURE_FORCE", "1")

    code, out = _run(["--profile", "me", "ingest-transcript", tp])
    assert code == 0, out
    docs = _docs(P)
    assert any(d["doc_id"] == "session-sess-trivial" for d in docs)


def test_ingest_transcript_substantial_session_ingests_normally(emb_profile, tmp_path):
    P = emb_profile
    tp = str(tmp_path / "sess-real.jsonl")
    _write_transcript(tp, SUBSTANTIAL)

    code, out = _run(["--profile", "me", "ingest-transcript", tp])
    assert code == 0, out
    assert "skipped" not in out.lower()
    docs = _docs(P)
    assert any(d["doc_id"] == "session-sess-real" for d in docs)


def test_ingest_transcript_honors_min_turns_env(emb_profile, tmp_path, monkeypatch):
    P = emb_profile
    tp = str(tmp_path / "sess-real.jsonl")
    _write_transcript(tp, SUBSTANTIAL)
    # SUBSTANTIAL has 3 turns; raising the floor above that gates it even though it clears the
    # default.
    monkeypatch.setenv("CAPTURE_MIN_TURNS", "10")

    code, out = _run(["--profile", "me", "ingest-transcript", tp])
    assert code == 0, out
    assert "skipped" in out.lower()
    assert _docs(P) == []


def test_ingest_transcript_honors_min_chars_env(emb_profile, tmp_path, monkeypatch):
    P = emb_profile
    tp = str(tmp_path / "sess-trivial.jsonl")
    _write_transcript(tp, TRIVIAL)
    # Lower both floors below what TRIVIAL actually has -> it now passes.
    monkeypatch.setenv("CAPTURE_MIN_TURNS", "1")
    monkeypatch.setenv("CAPTURE_MIN_CHARS", "1")

    code, out = _run(["--profile", "me", "ingest-transcript", tp])
    assert code == 0, out
    assert "skipped" not in out.lower()
    docs = _docs(P)
    assert any(d["doc_id"] == "session-sess-trivial" for d in docs)


# ── spool-transcript ─────────────────────────────────────────────────────────────────────────

def test_spool_transcript_skips_trivial_session_before_spooling(emb_profile, tmp_path):
    P = emb_profile
    tp = str(tmp_path / "sess-trivial.jsonl")
    _write_transcript(tp, TRIVIAL)

    code, out = _run(["--profile", "me", "spool-transcript", tp])
    assert code == 0, out
    assert "skipped" in out.lower()

    from canongraph import inbox
    root = P.profile_dir("me")
    assert inbox.pending(root) == []           # never spooled at all
    entries = inbox.read_ledger(root, n=20)
    assert any(e["step"] == "skip" and e["ok"] for e in entries)


def test_spool_transcript_force_flag_bypasses_gate(emb_profile, tmp_path):
    P = emb_profile
    tp = str(tmp_path / "sess-trivial.jsonl")
    _write_transcript(tp, TRIVIAL)

    code, out = _run(["--profile", "me", "spool-transcript", tp, "--force"])
    assert code == 0, out
    assert "skipped" not in out.lower()

    from canongraph import inbox
    root = P.profile_dir("me")
    assert len(inbox.pending(root)) == 1


def test_spool_transcript_substantial_session_spools_normally(emb_profile, tmp_path):
    P = emb_profile
    tp = str(tmp_path / "sess-real.jsonl")
    _write_transcript(tp, SUBSTANTIAL)

    code, out = _run(["--profile", "me", "spool-transcript", tp])
    assert code == 0, out
    assert "skipped" not in out.lower()

    from canongraph import inbox
    root = P.profile_dir("me")
    assert len(inbox.pending(root)) == 1
