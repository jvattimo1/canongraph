"""One chunk identity (Phase 1, deliverable 2).

Chunks had TWO ids. The search index, FTS and MENTIONS used the positional `{doc_id}#c{i}`;
citations and `assertion_evidence` used the vault's content-addressed `chunk:docver:…`. Nothing
joined them — which is why `chunk_mentions` was always empty for uploaded files and the graph
prior never fired: evidence pointed at chunks the index had never heard of.

Now the vault id is THE id. These tests pin it end to end through the real server write path: every
id the vector index and the keyword index hold is a persisted `document_chunk` id, and a search
passage's `chunk_id` IS the id its citation resolves to — with page/heading_path carried along.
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
    P.create_profile("ids")
    P.set_active_profile("ids")
    srv._reset_backend()
    yield srv
    srv._reset_backend()


def _persisted_ids(S, doc_id):
    log = S._store()
    v = log.document_versions(doc_id)[-1]
    return {r["chunk_id"] for r in log.document_chunks(v["document_version_id"])}


def test_every_index_keys_on_the_persisted_vault_chunk_ids(S):
    """DELIBERATE-BREAK (applied, failed, restored): making `prepared_chunk_entries` ignore
    `chunk_ids` (always the v0 fallback) — the index ids stopped being persisted ids."""
    S.ingest_document(doc_id="arch", source="arch.md",
                      text="# Architecture\n\nThe datastore is PostgreSQL.\n\n"
                           "## Retention\n\nLogs are kept for ninety days.")
    persisted = _persisted_ids(S, "arch")
    assert persisted and all(c.startswith("chunk:docver:arch:v1:") for c in persisted)
    kw = S._store().keyword_search("datastore retention ninety", 10)
    assert kw and {r["chunk_id"] for r in kw} <= persisted
    vec = S._graph().vector_search(S._embedder().embed(["datastore"])[0], 10)
    assert vec and {r["chunk_id"] for r in vec} <= persisted
    assert all(r.get("doc_id") == "arch" for r in vec)


def test_a_search_passage_is_cited_by_the_same_id_the_index_ranked(S):
    S.ingest_document(doc_id="arch", source="arch.md",
                      text="# Architecture\n\nThe datastore is PostgreSQL.\n\n"
                           "## Retention\n\nLogs are kept for ninety days.")
    p = S.search("ninety days retention", top_k=1)["passages"][0]
    assert p["cited"] is True
    assert p["chunk_id"] in _persisted_ids(S, "arch")
    assert p["doc_id"] == "arch"


def test_a_re_chunked_document_uses_the_same_namespace_and_is_honestly_uncited(S):
    """A bare `document` event (no persisted boundaries) is re-chunked at projection: its ids are
    v0 vault ids — the same shape, never `#c` — and, having no row, it is not claimed as cited."""
    S.ingest(events=[{"kind": "document", "payload": {
        "doc_id": "bare", "source": "bare.txt", "text": "zanzibar quokka lemonade"}}])
    kw = S._store().keyword_search("quokka", 5)
    assert kw and kw[0]["chunk_id"].startswith("chunk:docver:bare:v0:")
    p = S.search("quokka", top_k=1)["passages"][0]
    assert "#c" not in (p.get("chunk_id") or "")
    assert p["doc_id"] == "bare" and p["cited"] is False
