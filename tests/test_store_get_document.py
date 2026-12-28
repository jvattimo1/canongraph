"""get_document (components P0): a KEYED full-document read on the log store — the read surface
pull-in/reuse needs. `search` returns short ranked passages (900 chars) and describe_entity lists
only {doc_id, source}; nothing returned a stored document's full text before this. Conformance
across BOTH backends: same shape, decoded links, upsert-visible, None on a miss."""
import pytest


def _doc_event(doc_id, text, source=None, links=None):
    return {"kind": "document", "source": source,
            "payload": {"doc_id": doc_id, "text": text, "source": source,
                        "links": links or []}}


def test_get_document_roundtrips_text_source_and_decoded_links(log_store):
    links = [{"entity_type": "company", "entity_key": "Acme"}]
    log_store.append_events([_doc_event("d1", "Full document body.", "note.md", links)])
    log_store.replay()
    doc = log_store.get_document("d1")
    assert doc is not None
    assert doc["doc_id"] == "d1"
    assert doc["text"] == "Full document body."
    assert doc["source"] == "note.md"
    # links must come back DECODED (a list), never a raw JSON string — same shape both backends.
    assert doc["links"] == links


def test_get_document_missing_id_returns_none(log_store):
    assert log_store.get_document("no-such-doc") is None


def test_get_document_reflects_reingest_upsert(log_store):
    """Re-ingesting a doc_id REPLACES the document (upsert) — the keyed read must serve the
    latest text, pairing with the doc-reingest semantics tests."""
    log_store.append_events([_doc_event("d1", "version one")])
    log_store.replay()
    log_store.append_events([_doc_event("d1", "version two, replaced")])
    log_store.replay()
    assert log_store.get_document("d1")["text"] == "version two, replaced"
