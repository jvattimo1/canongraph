import shutil
import tempfile

import canongraph.server as S
from canongraph.chunk import chunk_text


def test_embedded_end_to_end(monkeypatch):
    """Drive the WHOLE engine (ingest -> resolve -> query -> ingest_document -> search ->
    get_topology) on the embedded backend: SqliteLogStore + KuzuGraphStore, ZERO external
    services (no Docker, Postgres, or Neo4j). Uses the local sentence-transformers embedder
    cached in the venv, which runs offline."""
    d = tempfile.mkdtemp()
    monkeypatch.setenv("CG_BACKEND", "embedded")
    monkeypatch.setenv("CG_DATA_DIR", d)
    monkeypatch.setenv("CG_TOPOLOGY", "topologies/buyout-pe.yaml")
    S._reset_backend()
    try:
        S.ingest([
            {"kind": "entity", "entity_type": "company", "entity_key": "Acme",
             "payload": {"properties": {"name": "Acme", "hq": "NYC"}}},
            {"kind": "entity", "entity_type": "sector", "entity_key": "Cyber",
             "payload": {"properties": {"name": "Cyber"}}},
            {"kind": "relationship",
             "payload": {"rel_key": "in_sector", "from_type": "company", "from_key": "Acme",
                         "to_type": "sector", "to_key": "Cyber"}}])

        hit = S.resolve("Acme", "company")
        assert hit["is_new"] is False
        # Codex #4: properties must come back as a decoded dict on the embedded (SQLite)
        # backend, never a raw JSON string — identical shape to the server backend.
        assert hit["properties"] == {"name": "Acme", "hq": "NYC"}
        assert isinstance(hit["properties"], dict)

        r = S.query("deals_in_sector", {"sector": "Cyber"})   # no deals -> [] but must not error
        assert "rows" in r

        S.ingest_document(
            "d1", "Acme is a cyber company with strong net revenue retention.",
            links=[{"entity_type": "company", "entity_key": "Acme"}])
        passages = S.search("cyber retention", top_k=1)["passages"]
        assert passages and "score" in passages[0]

        assert S.get_topology()["vertical"] == "buyout-pe"
    finally:
        log, graph = S._backend()
        log.close()
        graph.close()
        S._reset_backend()
        shutil.rmtree(d, ignore_errors=True)


def test_embedded_incremental_embedding_skips_unchanged(monkeypatch):
    """Plan P1a: on the embedded server path, ingesting a SECOND (unrelated) entity forces a
    re-projection over all current documents — but the previously-embedded document must be
    served from the content-hash cache, NOT re-embedded. search must still find it."""
    d = tempfile.mkdtemp()
    monkeypatch.setenv("CG_BACKEND", "embedded")
    monkeypatch.setenv("CG_DATA_DIR", d)
    monkeypatch.setenv("CG_TOPOLOGY", "topologies/buyout-pe.yaml")
    S._reset_backend()
    try:
        # Spy on the embedder BEFORE the projector captures it: record every chunk it embeds.
        emb = S._embedder()
        real_embed = emb.embed
        recorded = []

        def spy_embed(texts):
            texts = list(texts)
            recorded.append(texts)
            return real_embed(texts)

        emb.embed = spy_embed

        S.ingest([{"kind": "entity", "entity_type": "company", "entity_key": "Acme",
                   "payload": {"properties": {"name": "Acme"}}}])

        doc_text = "Acme is a cyber company with strong net revenue retention."
        S.ingest_document("d1", doc_text,
                          links=[{"entity_type": "company", "entity_key": "Acme"}])
        first = [c for batch in recorded for c in batch]
        doc_chunks = chunk_text(doc_text)
        # `in t`, not `in first`: the embedder sees each chunk FRAMED with its document's title
        # ("d1\n\n<chunk>", Phase 3b — embed.document_context), so match the chunk inside it.
        assert any(c in t for t in first for c in doc_chunks), \
            "first ingest should embed the document"

        # A second, unrelated ingest re-projects → _prepare_documents over d1 again. With the
        # cache wired, d1's chunks are HITS and must NOT be re-embedded.
        recorded.clear()
        S.ingest([{"kind": "entity", "entity_type": "sector", "entity_key": "Cyber",
                   "payload": {"properties": {"name": "Cyber"}}}])
        second = [c for batch in recorded for c in batch]
        assert not any(c in t for t in second for c in doc_chunks), \
            "unchanged document must not be re-embedded on the next projection"

        # Correctness preserved: search still finds the document.
        passages = S.search("cyber retention", top_k=5)["passages"]
        assert passages and "score" in passages[0]
    finally:
        log, graph = S._backend()
        log.close()
        graph.close()
        S._reset_backend()
        shutil.rmtree(d, ignore_errors=True)
