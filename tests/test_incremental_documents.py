"""Incremental maintenance (Phase 1, deliverable 5): an ingest touches the changed document only.

Every document ingest used to be O(corpus): the projector re-prepared (re-chunked, re-embedded via
the cache) EVERY document so the graph store could diff the whole corpus, Kùzu dropped and
recreated every MENTIONS table, and the FTS index was fully rebuilt. And every `search` loaded
every document body into Python just to report a token-savings baseline.

Now the embedded path hands the graph store only the changed documents, replaces their vectors,
FTS rows and link mentions in place, and the baseline is computed from SQL LENGTH(). The
equivalence test is the load-bearing one: however the incremental steps are interleaved, the
result must equal a full rebuild from the log.
"""
import pytest


@pytest.fixture()
def S(tmp_path, monkeypatch):
    monkeypatch.setenv("CANONGRAPH_HOME", str(tmp_path / "cg"))
    for v in ("CG_TOPOLOGY", "CG_DATA_DIR", "CG_BACKEND", "CANONGRAPH_PROFILE",
              "CG_READ_ONLY", "CG_STRICT_PROPERTIES"):
        monkeypatch.delenv(v, raising=False)
    import canongraph.server as srv
    from canongraph import profile as P
    P.create_profile("inc", topology_src="topologies/buyout-pe.yaml")
    P.set_active_profile("inc")
    srv._reset_backend()
    yield srv
    srv._reset_backend()


def _projection_state(S):
    """Everything the chunk side of the projection holds, as comparable sets."""
    store, graph = S._store(), S._graph()
    fts = sorted(tuple(r.values()) for r in store.query(
        "SELECT chunk_id, doc_id, source, page, heading_path, text FROM chunk_fts2"))
    mentions = sorted(tuple(r.values()) for r in store.query("SELECT * FROM mention"))
    vectors = sorted(graph._ensure_rag().stored_chunk_ids())
    return fts, mentions, vectors


def test_ingesting_one_document_prepares_and_indexes_only_that_document(S, monkeypatch):
    """DELIBERATE-BREAK (applied, failed, restored): dropping `supports_partial_documents` from
    SqliteGraphStore — the projector fell back to preparing all three documents and the full
    `index_chunks` replace ran."""
    from canongraph.project import Projector
    S.ingest_document(doc_id="a", text="alpha document about garages")
    S.ingest_document(doc_id="b", text="beta document about ferries")
    prepared, full_reindex, partial_reindex = [], [], []
    real_prep = Projector._prepare_document
    monkeypatch.setattr(Projector, "_prepare_document",
                        lambda self, d: prepared.append(d["doc_id"]) or real_prep(self, d))
    store = S._store()
    real_full, real_part = store.index_chunks, store.reindex_documents
    monkeypatch.setattr(store, "index_chunks",
                        lambda docs: full_reindex.append(len(docs)) or real_full(docs))
    monkeypatch.setattr(store, "reindex_documents",
                        lambda docs: partial_reindex.append([d["doc_id"] for d in docs])
                        or real_part(docs))
    S.ingest_document(doc_id="c", text="gamma document about lighthouses")
    assert prepared == ["c"]
    assert full_reindex == [] and partial_reindex == [["c"]]
    assert [p["doc_id"] for p in S.search("lighthouses", top_k=1)["passages"]] == ["c"]
    assert [p["doc_id"] for p in S.search("garages", top_k=1)["passages"]] == ["a"]


def test_incremental_maintenance_equals_a_full_rebuild(S):
    """Interleave new documents, an EDITED re-ingest (new version, new chunk ids — the old ones
    must leave vectors, FTS and mentions), a linked document and an entity-only batch; then compare
    the chunk-side projection with a from-scratch rebuild. DELIBERATE-BREAK (applied, failed,
    restored): skipping the stale-id delete in SqliteGraphStore._write_documents for a partial
    set — the edited document's v1 vectors survived and the sets differed."""
    S.ingest_document(doc_id="a", text="# A\n\nThe first version of alpha.\n\n# B\n\nStable text.")
    S.ingest_document(doc_id="b", text="beta document")
    S.ingest(events=[{"kind": "document", "payload": {
        "doc_id": "memo", "source": "memo.txt", "text": "a memo about Aegis",
        "links": [{"entity_type": "company", "entity_key": "Aegis"}]}}])
    S.ingest(events=[{"kind": "entity", "entity_type": "company", "entity_key": "Aegis",
                      "payload": {"properties": {"name": "Aegis"}}}])
    S.ingest_document(doc_id="a", text="# A\n\nThe SECOND version of alpha.\n\n# B\n\nStable text.")
    incremental = _projection_state(S)
    assert not any(":v1:" in cid and cid.startswith("chunk:docver:a:") for cid in incremental[2])
    with S._store().write_lock():
        S._projector().rebuild_from_log(floor=S._demote_floor())
    assert _projection_state(S) == incremental


def test_search_token_savings_no_longer_loads_every_document_body(S, monkeypatch):
    S.ingest_document(doc_id="a", text="x" * 400)
    store = S._store()

    def _boom():
        raise AssertionError("search loaded every document body for a token count")
    monkeypatch.setattr(store, "current_documents", _boom)
    ts = S.search("xxxx", top_k=1)["token_savings"]
    assert ts["full_memory_tokens"] == 100          # the same ~4 chars/token estimate as before
