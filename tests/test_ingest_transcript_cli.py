"""End-to-end tests for `canongraph ingest-transcript` (Fable #15 — automatic capture).

Drives the CLI on the EMBEDDED backend (SQLite + Kùzu, zero external services): a realistic
sample transcript is extracted into a searchable session document, a later `search` finds its
content, re-running is idempotent (no duplicate document), and the failure paths (malformed /
empty transcript, --dry-run, CG_READ_ONLY) write nothing.
"""
import contextlib
import io
import json
import os

import pytest

import canongraph.cli as C

TOPO_PATH = "topologies/buyout-pe.yaml"

SAMPLE = [
    {"type": "user", "sessionId": "sess-e2e", "timestamp": "2026-07-16T09:00:00.000Z",
     "message": {"role": "user",
                 "content": "Acme is a cybersecurity company with strong net revenue retention."}},
    {"type": "assistant", "sessionId": "sess-e2e", "timestamp": "2026-07-16T09:00:05.000Z",
     "message": {"role": "assistant", "content": [
         {"type": "thinking", "thinking": "secret internal reasoning"},
         {"type": "text", "text": "Noted — Acme operates in the cyber sector."},
         {"type": "tool_use", "name": "Bash", "input": {"command": "echo hidden-tool-noise"}}]}},
    {"type": "user", "sessionId": "sess-e2e", "timestamp": "2026-07-16T09:00:10.000Z",
     "message": {"role": "user", "content": [
         {"type": "tool_result", "content": "hidden-tool-output-12345"}]}},
]


def _run(argv):
    buf = io.StringIO()
    with contextlib.redirect_stdout(buf):
        code = C.main(argv)
    return code, buf.getvalue()


def _run_err(argv):
    out, err = io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        code = C.main(argv)
    return code, out.getvalue(), err.getvalue()


def _write_transcript(path, records):
    with open(path, "w", encoding="utf-8") as f:
        f.write("\n".join(json.dumps(r) for r in records) + "\n")


@pytest.fixture()
def emb_profile(monkeypatch, tmp_path):
    """An isolated embedded profile (buyout-pe topology) under a tmp CANONGRAPH_HOME."""
    from canongraph import profile as P
    monkeypatch.setenv("CANONGRAPH_HOME", str(tmp_path))
    for var in ("CG_TOPOLOGY", "CG_DATA_DIR", "CG_BACKEND", "CANONGRAPH_PROFILE",
                "CG_READ_ONLY"):
        monkeypatch.delenv(var, raising=False)
    # This file's SAMPLE transcript is a short (2-turn) exchange, deliberately below the P5
    # substance-gate defaults (CAPTURE_MIN_TURNS=3 / CAPTURE_MIN_CHARS=400) -- these tests are
    # about extraction/idempotency/overrides, not the gate (which has its own dedicated tests),
    # so force capture here.
    monkeypatch.setenv("CAPTURE_FORCE", "1")
    P.create_profile("me", topology_src=TOPO_PATH)
    return P


def _docs(P):
    """Current documents in profile 'me' via the log store only (coexists with no graph)."""
    from canongraph.backends.factory import make_backend
    from canongraph.topology import load_topology
    t = load_topology(TOPO_PATH)
    log, graph = make_backend(t, backend="embedded", data_dir=P.profile_dir("me"))
    try:
        return log.current_documents()
    finally:
        log.close()
        graph.close()


def test_ingest_transcript_e2e_searchable(emb_profile, tmp_path):
    P = emb_profile
    tp = str(tmp_path / "sess-e2e.jsonl")
    _write_transcript(tp, SAMPLE)

    code, out = _run(["--profile", "me", "ingest-transcript", tp])
    assert code == 0, out
    assert "session-sess-e2e" in out

    # The session document exists, attributed to a session source, and is searchable.
    docs = _docs(P)
    session_docs = [d for d in docs if d["doc_id"] == "session-sess-e2e"]
    assert len(session_docs) == 1
    assert session_docs[0].get("source") == "session:sess-e2e"
    # Substantive turns kept; tool/thinking noise stripped from the stored text.
    text = session_docs[0].get("text") or ""
    assert "cybersecurity company" in text
    assert "cyber sector" in text
    assert "secret internal reasoning" not in text
    assert "hidden-tool-noise" not in text
    assert "hidden-tool-output-12345" not in text

    # A vector search over the projected graph finds content from the captured session.
    from canongraph.backends.factory import make_backend
    from canongraph.topology import load_topology
    from canongraph.embed import make_embedder
    t = load_topology(TOPO_PATH)
    log, graph = make_backend(t, backend="embedded", data_dir=P.profile_dir("me"))
    try:
        qv = make_embedder().embed(["net revenue retention"])[0]
        hits = graph.vector_search(qv, 5) or []
        assert any((h.get("chunk_id") or "").startswith("session-sess-e2e#")
                   or h.get("source") == "session:sess-e2e" for h in hits), hits
    finally:
        log.close()
        graph.close()


def test_idempotent_reingest_no_duplicate(emb_profile, tmp_path):
    P = emb_profile
    tp = str(tmp_path / "sess-e2e.jsonl")
    _write_transcript(tp, SAMPLE)

    code, _ = _run(["--profile", "me", "ingest-transcript", tp])
    assert code == 0
    code, _ = _run(["--profile", "me", "ingest-transcript", tp])
    assert code == 0

    docs = _docs(P)
    session_docs = [d for d in docs if d["doc_id"] == "session-sess-e2e"]
    assert len(session_docs) == 1, "re-ingesting the same session must not duplicate the document"


def test_dry_run_writes_nothing(emb_profile, tmp_path):
    P = emb_profile
    tp = str(tmp_path / "sess-e2e.jsonl")
    _write_transcript(tp, SAMPLE)

    code, out = _run(["--profile", "me", "ingest-transcript", tp, "--dry-run"])
    assert code == 0
    assert "session-sess-e2e" in out
    assert "dry-run" in out.lower()
    # Nothing was written.
    assert _docs(P) == [] or all(d["doc_id"] != "session-sess-e2e" for d in _docs(P))


def test_read_only_refuses(emb_profile, tmp_path, monkeypatch):
    P = emb_profile
    tp = str(tmp_path / "sess-e2e.jsonl")
    _write_transcript(tp, SAMPLE)
    monkeypatch.setenv("CG_READ_ONLY", "1")

    code, out, err = _run_err(["--profile", "me", "ingest-transcript", tp])
    assert code != 0
    assert "read-only" in (out + err).lower()
    assert all(d["doc_id"] != "session-sess-e2e" for d in _docs(P))


def test_malformed_transcript_clean_error(emb_profile, tmp_path):
    P = emb_profile
    tp = str(tmp_path / "empty.jsonl")
    with open(tp, "w", encoding="utf-8") as f:
        f.write("   \n")

    code, out, err = _run_err(["--profile", "me", "ingest-transcript", tp])
    assert code != 0
    assert (out + err).strip()                     # a clear message, not a traceback
    # nothing was written for this transcript
    assert _docs(P) == []


def test_source_and_session_id_overrides(emb_profile, tmp_path):
    P = emb_profile
    tp = str(tmp_path / "whatever.jsonl")
    _write_transcript(tp, SAMPLE)

    code, out = _run(["--profile", "me", "ingest-transcript", tp,
                      "--session-id", "custom-1", "--source", "my-source"])
    assert code == 0
    docs = _docs(P)
    d = next(d for d in docs if d["doc_id"] == "session-custom-1")
    assert d.get("source") == "my-source"


def test_session_document_gets_extractive_title(emb_profile, tmp_path):
    """Nice-names P1: the stored session document opens with a plain-language headline (the
    session's own first user words), not "Session <id>" — while doc_id/source keep the stable
    session identity and the body still records the Session: line."""
    P = emb_profile
    tp = str(tmp_path / "sess-e2e.jsonl")
    _write_transcript(tp, SAMPLE)

    code, out = _run(["--profile", "me", "ingest-transcript", tp])
    assert code == 0, out

    (doc,) = [d for d in _docs(P) if d["doc_id"] == "session-sess-e2e"]
    text = doc.get("text") or ""
    first_line = text.splitlines()[0]
    assert first_line == "Acme is a cybersecurity company with strong net revenue retention."
    assert "Session: sess-e2e" in text
    assert doc.get("source") == "session:sess-e2e"
