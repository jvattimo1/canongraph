"""One contract, every RagIndex implementation.

This suite is the definition of "a RagIndex". It is parametrized over implementations so a new
vector backend cannot ship until it satisfies the same contract as the incumbent — which is the
only way to swap the store without silently changing retrieval.
"""
import pytest

from canongraph.rag.sqlite_vec_index import SqliteVecRagIndex


# Kùzu's KuzuRagIndex, the reference this contract was first arbitrated against, was removed with
# Kùzu in Phase 1; the suite stays parametrized so the next implementation slots in beside it.
@pytest.fixture(params=["sqlite_vec"])
def index(request, tmp_path):
    yield SqliteVecRagIndex(path=str(tmp_path / "vec.sqlite"), dim=4)


def _chunk(cid, doc, text, emb):
    return {"chunk_id": cid, "doc_id": doc, "text": text, "embedding": emb}


def test_upsert_then_vector_search_returns_the_nearest(index):
    index.upsert_chunks([
        _chunk("c1", "d1", "alpha", [1.0, 0.0, 0.0, 0.0]),
        _chunk("c2", "d1", "beta", [0.0, 1.0, 0.0, 0.0]),
    ])
    hits = index.vector_search([1.0, 0.0, 0.0, 0.0], top_k=1)
    assert [h["chunk_id"] for h in hits] == ["c1"]


def test_delete_removes_a_chunk_from_results(index):
    index.upsert_chunks([_chunk("c1", "d1", "alpha", [1.0, 0.0, 0.0, 0.0])])
    index.delete_chunks(["c1"])
    assert index.vector_search([1.0, 0.0, 0.0, 0.0], top_k=5) == []


def test_disjoint_upserts_accumulate(index):
    """THE PINNED UPSERT SEMANTIC (per-id merge): chunks not named in an upsert are RETAINED.
    Two disjoint upserts must leave both chunks searchable. This is the call shape the suite
    never used to issue — which is how it certified one replace-all and one per-id
    implementation as interchangeable."""
    index.upsert_chunks([_chunk("a1", "da", "alpha", [1.0, 0.0, 0.0, 0.0])])
    index.upsert_chunks([_chunk("b1", "db", "beta", [0.0, 1.0, 0.0, 0.0])])
    held = sorted(h["chunk_id"] for h in index.vector_search([0.5, 0.5, 0.0, 0.0], top_k=10))
    assert held == ["a1", "b1"]
    meta = index.chunk_metadata(["a1", "b1"])
    assert meta["a1"]["doc_id"] == "da" and meta["b1"]["doc_id"] == "db"


def test_delete_with_survivors_keeps_survivors_searchable(index):
    """THE PINNED DELETE SEMANTIC (the redaction primitive): deleting some chunks must not
    raise, must remove exactly the named ids, and must leave the survivors searchable. Kùzu's
    first implementation raised `Index with name chunk_vec already exists` whenever any chunk
    survived the delete — and left the vector index dropped-but-registered."""
    index.upsert_chunks([
        _chunk("c1", "d1", "alpha", [1.0, 0.0, 0.0, 0.0]),
        _chunk("c2", "d1", "beta", [0.0, 1.0, 0.0, 0.0]),
        _chunk("c3", "d2", "gamma", [0.0, 0.0, 1.0, 0.0]),
    ])
    index.delete_chunks(["c1"])
    held = sorted(h["chunk_id"] for h in index.vector_search([1.0, 1.0, 1.0, 0.0], top_k=10))
    assert held == ["c2", "c3"]
    # And the survivors must still rank correctly (the index is genuinely rebuilt, not limping).
    assert [h["chunk_id"] for h in index.vector_search([0.0, 1.0, 0.0, 0.0], top_k=1)] == ["c2"]


def test_upsert_is_idempotent_on_the_same_chunk_id(index):
    """Re-indexing the same document must not duplicate its chunks."""
    c = _chunk("c1", "d1", "alpha", [1.0, 0.0, 0.0, 0.0])
    index.upsert_chunks([c])
    index.upsert_chunks([c])
    assert len(index.vector_search([1.0, 0.0, 0.0, 0.0], top_k=10)) == 1


def test_chunk_metadata_round_trips(index):
    index.upsert_chunks([_chunk("c1", "d1", "alpha", [1.0, 0.0, 0.0, 0.0])])
    meta = index.chunk_metadata(["c1"])
    assert meta["c1"]["doc_id"] == "d1" and meta["c1"]["text"] == "alpha"
