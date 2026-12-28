"""Phase-0 scalability: bound request inputs so one oversized ingest/document can't
monopolize the synchronous write path. Limits are checked before any DB work (fail fast)."""
import pytest
import canongraph.server as S


def test_ingest_rejects_oversized_batch(monkeypatch):
    monkeypatch.setenv("CG_MAX_BATCH", "2")
    with pytest.raises(ValueError, match="batch too large"):
        S.ingest([{"kind": "entity", "entity_type": "company", "entity_key": f"c{i}",
                   "payload": {"properties": {"name": f"c{i}"}}} for i in range(3)])


def test_ingest_document_rejects_oversized_text(monkeypatch):
    monkeypatch.setenv("CG_MAX_DOC_BYTES", "10")
    with pytest.raises(ValueError, match="document too large"):
        S.ingest_document("d1", "x" * 50)


def test_ingest_rejects_oversized_document_event(monkeypatch):
    """CG_MAX_DOC_BYTES applies to kind:'document' events in an ingest() BATCH too — batched
    document writes (the componentize path) must not be a cap bypass around ingest_document."""
    monkeypatch.setenv("CG_MAX_DOC_BYTES", "10")
    with pytest.raises(ValueError, match="document too large"):
        S.ingest([{"kind": "document",
                   "payload": {"doc_id": "d1", "text": "x" * 50, "links": []}}])


def test_limits_are_generous_by_default(monkeypatch):
    monkeypatch.delenv("CG_MAX_BATCH", raising=False)
    monkeypatch.delenv("CG_MAX_DOC_BYTES", raising=False)
    # A normal-sized batch/document is nowhere near the default ceilings.
    assert S._limit("CG_MAX_BATCH", 1000) >= 1000
    assert S._limit("CG_MAX_DOC_BYTES", 1_000_000) >= 1_000_000
