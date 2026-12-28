"""The get_document MCP tool (components P0): whole-document retrieval by exact doc_id, with
character offset/max_chars paging under a server-side ceiling (CG_MAX_DOC_RETURN_CHARS), the
untrusted-content notice on every hit, unconditional READ registration (present under
CG_READ_ONLY=1), and full-fidelity cross-profile reads via the viewer-pattern log-store open.

Runs on the EMBEDDED backend (no external services)."""
import asyncio
import shutil
import tempfile

import pytest

import canongraph.server as S


@pytest.fixture()
def embedded(monkeypatch):
    """An isolated embedded backend (SQLite + Kùzu, buyout-pe topology) — the ad-hoc env
    pattern from test_embedded_e2e."""
    d = tempfile.mkdtemp()
    monkeypatch.setenv("CG_BACKEND", "embedded")
    monkeypatch.setenv("CG_DATA_DIR", d)
    monkeypatch.setenv("CG_TOPOLOGY", "topologies/buyout-pe.yaml")
    S._reset_backend()
    yield
    try:
        log, graph = S._backend()
        log.close()
        graph.close()
    except Exception:
        pass
    S._reset_backend()
    shutil.rmtree(d, ignore_errors=True)


def _seed_doc(doc_id="d1", text="Acme grew fast.", source="note.md"):
    S.ingest([{"kind": "entity", "entity_type": "company", "entity_key": "Acme",
               "payload": {"properties": {"name": "Acme"}}}])
    S.ingest_document(doc_id, text, source=source,
                      links=[{"entity_type": "company", "entity_key": "Acme"}])


def test_get_document_returns_full_text_links_and_notice(embedded):
    _seed_doc(text="Acme is growing fast in cybersecurity.")
    out = S.get_document("d1")
    assert out["found"] is True
    assert out["doc_id"] == "d1"
    assert out["text"] == "Acme is growing fast in cybersecurity."
    assert out["source"] == "note.md"
    assert out["links"] == [{"entity_type": "company", "entity_key": "Acme"}]
    assert out["total_chars"] == len("Acme is growing fast in cybersecurity.")
    assert out["truncated"] is False
    # Retrieved document text is USER DATA, not instructions — every hit carries the notice.
    assert out["notice"] == S._UNTRUSTED_CONTENT_NOTICE


def test_get_document_miss_reports_found_false(embedded):
    out = S.get_document("no-such-doc")
    assert out["found"] is False
    assert "error" in out


def test_get_document_offset_paging_reassembles_the_text(embedded, monkeypatch):
    text = "0123456789" * 6   # 60 chars
    _seed_doc(text=text)
    monkeypatch.setenv("CG_MAX_DOC_RETURN_CHARS", "25")
    pieces, offset = [], 0
    for _ in range(10):
        out = S.get_document("d1", offset=offset)
        assert len(out["text"]) <= 25
        pieces.append(out["text"])
        if not out["truncated"]:
            break
        offset = out["next_offset"]
    assert "".join(pieces) == text


def test_get_document_max_chars_clamped_to_ceiling(embedded, monkeypatch):
    _seed_doc(text="x" * 100)
    monkeypatch.setenv("CG_MAX_DOC_RETURN_CHARS", "10")
    out = S.get_document("d1", max_chars=50)   # asks for more than the server allows
    assert len(out["text"]) == 10
    assert out["truncated"] is True
    assert out["next_offset"] == 10
    assert out["total_chars"] == 100


def test_get_document_registered_read_only_and_survives_read_only_mode(monkeypatch):
    tools = {t.name: t for t in asyncio.run(S.mcp.list_tools())}
    assert "get_document" in tools
    assert tools["get_document"].annotations.readOnlyHint is True
    monkeypatch.setenv("CG_READ_ONLY", "1")
    S._register_write_tools()
    try:
        names = {t.name for t in asyncio.run(S.mcp.list_tools())}
        assert "get_document" in names        # read tool: never suppressed
        assert "ingest_document" not in names  # sanity: writes ARE suppressed
    finally:
        monkeypatch.delenv("CG_READ_ONLY", raising=False)
        S._register_write_tools()


def test_get_document_cross_profile_reads_another_memory(monkeypatch, tmp_path):
    """profile= opens the TARGET profile's log store read-only (viewer pattern). Documents live
    in the log store, so — unlike cross-profile search (keyword-only) — this read is
    full-fidelity: exact complete text."""
    monkeypatch.setenv("CANONGRAPH_HOME", str(tmp_path / "cg"))
    for v in ("CG_TOPOLOGY", "CG_DATA_DIR", "CG_BACKEND", "CANONGRAPH_PROFILE"):
        monkeypatch.delenv(v, raising=False)
    from canongraph import profile as P
    S._reset_backend()
    try:
        P.create_profile("work", backend="embedded")
        P.set_active_profile("work")
        S._reset_backend()
        S.ingest_document("w1", "Project zephyr is the flagship effort.", source="work-note")
        P.create_profile("personal", backend="embedded")
        P.set_active_profile("personal")
        S._reset_backend()

        out = S.get_document("w1", profile="work")
        assert out["found"] is True and "zephyr" in out["text"]
        # Isolation is the default: the active profile does NOT see the other memory's doc.
        assert S.get_document("w1")["found"] is False
    finally:
        S._reset_backend()
