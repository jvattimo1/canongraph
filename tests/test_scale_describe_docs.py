"""SF-3 (pre-launch scale audit): describe_entity cheap wins.

The most-called read tool loaded current_documents() with `SELECT *` (INCLUDING the full document
`text`) just to list which docs link an entity by id/source. documents_with_links() now carries the
document `source` alongside doc_id + links so describe_entity never pulls the text column. Verified
on BOTH backends via the parametrized `log_store` fixture.
"""
import pytest


def _seed(store):
    store.append_events([
        {"kind": "entity", "entity_type": "company", "entity_key": "Acme",
         "payload": {"properties": {"name": "Acme"}}},
        {"kind": "document", "payload": {
            "doc_id": "d1", "source": "memo.pdf", "text": "Acme is a cyber company. " * 200,
            "links": [{"entity_type": "company", "entity_key": "Acme"}]}},
        {"kind": "document", "payload": {
            "doc_id": "d2", "source": "note.txt", "text": "unrelated, no links here.",
            "links": []}},
    ])
    store.replay()


@pytest.mark.integration
def test_documents_with_links_carries_source_and_omits_text(log_store):
    _seed(log_store)
    rows = log_store.documents_with_links()
    # only the linked doc (d2 has no links -> excluded)
    assert [r["doc_id"] for r in rows] == ["d1"]
    row = rows[0]
    assert row["source"] == "memo.pdf"
    assert row["links"] == [{"entity_type": "company", "entity_key": "Acme"}]
    # the expensive `text` column is NOT selected (cheap win: describe never loads it)
    assert "text" not in row
