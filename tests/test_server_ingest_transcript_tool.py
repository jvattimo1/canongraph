"""The `ingest_transcript` MCP tool (Fable #15, LLM-drivable): extracts a Claude Code session
transcript into ONE searchable document via the SAME write path as `ingest_document`.

Drives the server module directly on the embedded backend (SQLite + Kùzu, zero external
services) — same pattern as test_prune_server.py.
"""
import json
import shutil
import tempfile

import canongraph.server as S

SAMPLE = [
    {"type": "user", "sessionId": "sess-tool", "timestamp": "2026-07-16T09:00:00.000Z",
     "message": {"role": "user",
                 "content": "Acme is a cybersecurity company with strong net revenue retention."}},
    {"type": "assistant", "sessionId": "sess-tool", "timestamp": "2026-07-16T09:00:05.000Z",
     "message": {"role": "assistant", "content": [
         {"type": "thinking", "thinking": "secret internal reasoning"},
         {"type": "text", "text": "Noted — Acme operates in the cyber sector."},
         {"type": "tool_use", "name": "Bash", "input": {"command": "echo hidden-tool-noise"}}]}},
]


def _setup(monkeypatch):
    d = tempfile.mkdtemp()
    monkeypatch.setenv("CG_BACKEND", "embedded")
    monkeypatch.setenv("CG_DATA_DIR", d)
    monkeypatch.setenv("CG_TOPOLOGY", "topologies/buyout-pe.yaml")
    monkeypatch.delenv("CG_READ_ONLY", raising=False)
    # SAMPLE is a short (2-turn) exchange, deliberately below the P5 substance-gate defaults --
    # these tests cover extraction/idempotency/overrides, not the gate itself (see
    # test_capture_substance_gate.py), so force capture here.
    monkeypatch.setenv("CAPTURE_FORCE", "1")
    S._reset_backend()
    return d


def _teardown(d):
    log, graph = S._backend()
    log.close()
    graph.close()
    S._reset_backend()
    shutil.rmtree(d, ignore_errors=True)


def _write_transcript(path, records):
    with open(path, "w", encoding="utf-8") as f:
        f.write("\n".join(json.dumps(r) for r in records) + "\n")


def test_ingest_transcript_tool_e2e_searchable(monkeypatch, tmp_path):
    d = _setup(monkeypatch)
    try:
        tp = str(tmp_path / "sess-tool.jsonl")
        _write_transcript(tp, SAMPLE)

        out = S.ingest_transcript(tp)
        assert out["doc_id"] == "session-sess-tool"
        assert out["session_id"] == "sess-tool"
        assert out["turns"] == 2
        assert out["chunks_indexed"] >= 1
        assert "title" in out

        # search finds the captured content; noise is stripped.
        hits = S.search("net revenue retention", top_k=5)
        assert any("session:sess-tool" in (p.get("source") or "")
                   for p in hits.get("passages", [])), hits
        doc = S.get_document("session-sess-tool")
        assert doc["found"] is True
        text = doc.get("text") or ""
        assert "cybersecurity company" in text
        assert "secret internal reasoning" not in text
        assert "hidden-tool-noise" not in text
    finally:
        _teardown(d)


def test_ingest_transcript_tool_idempotent_reingest(monkeypatch, tmp_path):
    d = _setup(monkeypatch)
    try:
        tp = str(tmp_path / "sess-tool.jsonl")
        _write_transcript(tp, SAMPLE)

        S.ingest_transcript(tp)
        S.ingest_transcript(tp)

        log, _ = S._backend()
        docs = [doc for doc in log.current_documents() if doc["doc_id"] == "session-sess-tool"]
        assert len(docs) == 1, "re-ingesting the same session must not duplicate the document"
    finally:
        _teardown(d)


def test_ingest_transcript_tool_malformed_writes_nothing(monkeypatch, tmp_path):
    d = _setup(monkeypatch)
    try:
        tp = str(tmp_path / "empty.jsonl")
        with open(tp, "w", encoding="utf-8") as f:
            f.write("   \n")

        out = S.ingest_transcript(tp)
        assert "error" in out

        log, _ = S._backend()
        assert log.current_documents() == []
    finally:
        _teardown(d)


def test_ingest_transcript_tool_session_id_and_source_overrides(monkeypatch, tmp_path):
    d = _setup(monkeypatch)
    try:
        tp = str(tmp_path / "whatever.jsonl")
        _write_transcript(tp, SAMPLE)

        out = S.ingest_transcript(tp, session_id="custom-1", source="my-source")
        assert out["doc_id"] == "session-custom-1"
        assert out["session_id"] == "custom-1"

        log, _ = S._backend()
        (doc,) = [d for d in log.current_documents() if d["doc_id"] == "session-custom-1"]
        assert doc.get("source") == "my-source"
    finally:
        _teardown(d)


def test_ingest_transcript_suppressed_under_read_only(monkeypatch):
    monkeypatch.setenv("CG_READ_ONLY", "1")
    S._register_write_tools()
    try:
        assert "ingest_transcript" not in S.mcp._tool_manager._tools
    finally:
        monkeypatch.delenv("CG_READ_ONLY", raising=False)
        S._register_write_tools()


# ── Fable P5/F5: substance gate + confidence stamp ──────────────────────────────────────────

TRIVIAL = [
    {"type": "user", "sessionId": "sess-trivial", "timestamp": "2026-07-16T09:00:00.000Z",
     "message": {"role": "user", "content": "hi"}},
    {"type": "assistant", "sessionId": "sess-trivial", "timestamp": "2026-07-16T09:00:05.000Z",
     "message": {"role": "assistant", "content": [{"type": "text", "text": "hello, thanks!"}]}},
]


def test_ingest_transcript_tool_skips_trivial_session(monkeypatch, tmp_path):
    d = _setup(monkeypatch)
    monkeypatch.delenv("CAPTURE_FORCE", raising=False)   # this test wants the gate LIVE
    try:
        tp = str(tmp_path / "sess-trivial.jsonl")
        _write_transcript(tp, TRIVIAL)

        out = S.ingest_transcript(tp)
        assert out.get("skipped") is True
        assert out["reason"] == "below substance floor"
        assert out["turns"] == 2

        log, _ = S._backend()
        assert log.current_documents() == []
    finally:
        _teardown(d)


def test_ingest_transcript_tool_force_bypasses_gate(monkeypatch, tmp_path):
    d = _setup(monkeypatch)
    monkeypatch.delenv("CAPTURE_FORCE", raising=False)
    try:
        tp = str(tmp_path / "sess-trivial.jsonl")
        _write_transcript(tp, TRIVIAL)

        out = S.ingest_transcript(tp, force=True)
        assert "skipped" not in out
        assert out["doc_id"] == "session-sess-trivial"

        log, _ = S._backend()
        assert any(doc["doc_id"] == "session-sess-trivial" for doc in log.current_documents())
    finally:
        _teardown(d)


def test_ingest_transcript_tool_stamps_session_doc_confidence(monkeypatch, tmp_path):
    """The session-transcript path stamps confidence 0.5 -- the honest 'unreviewed archive'
    value -- on the document EVENT (not the payload), the same top-level field entity/
    relationship events carry and prune.py's _fold_conf reads."""
    d = _setup(monkeypatch)
    try:
        tp = str(tmp_path / "sess-tool.jsonl")
        _write_transcript(tp, SAMPLE)
        S.ingest_transcript(tp)

        log, _ = S._backend()
        doc_events = [ev for ev in log.read_events()
                     if ev["kind"] == "document"
                     and (ev["payload"] or {}).get("doc_id") == "session-sess-tool"]
        assert len(doc_events) == 1
        assert doc_events[0]["confidence"] == 0.5
    finally:
        _teardown(d)
