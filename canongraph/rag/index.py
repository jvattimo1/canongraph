"""The seam between "who owns chunk vectors" and everything else.

Kùzu has been doing two unrelated jobs: the property graph (entities, relationships, MENTIONS)
and the chunk vector index. They have different access patterns and different constraints —
notably that Kùzu 0.11.3 has NO incremental vector insert, so every document-touching
projection drops and recreates the whole Chunk table. Separating them lets the vector store be
chosen on its own merits.

THE CHOICE HAS BEEN MADE: the embedded backend runs on `SqliteVecRagIndex`, and since Phase 1 Kùzu
is gone entirely (the graph is served from log.sqlite; chunk → entity links are its `mention`
table). `KuzuRagIndex`, the reference this contract was first arbitrated against, went with it.

THE PINNED CONTRACT — per-id merge, explicit deletion. This was decided (not inherited): the
two first implementations initially disagreed — Kùzu's upsert replaced the ENTIRE index with
each call's chunks while sqlite-vec merged per chunk_id — and the conformance suite certified
both because it never issued two disjoint upserts. Per-id is pinned because O(changed)
incremental import is the entire point of the vector-store extraction (a replace-all contract
would force every caller to re-emit the whole corpus per document, which is exactly the Kùzu
behaviour being escaped). The consequence is that REDACTION IS EXPLICIT: "forget this
document" is `delete_chunks(<its chunk ids>)` — it can no longer ride implicitly on a
replace-all upsert of the surviving corpus. Any caller projecting a full current snapshot must
delete the stale ids itself (see `SqliteGraphStore._write_documents`, which diffs existing ids
against the incoming set). The conformance suite (`tests/test_rag_index_conformance.py`)
enforces both halves — disjoint upserts accumulate; deletion removes the named ids while
survivors remain searchable — against every implementation.
"""
from typing import Dict, List, Protocol


class RagIndex(Protocol):
    def upsert_chunks(self, chunks: List[Dict]) -> None:
        """Insert or replace the given chunks by `chunk_id`; chunks NOT named in this call are
        RETAINED (per-id merge, never replace-all). Must be idempotent: re-indexing an
        unchanged document must not duplicate rows. An implementation may pay O(corpus) to
        honour this (Kùzu does), but the semantics are non-negotiable."""

    def delete_chunks(self, chunk_ids: List[str]) -> None:
        """Remove exactly the named chunks; survivors are retained AND remain searchable. Must
        tolerate ids that are not present. This is the redaction primitive — "forget this
        document" deletes its chunk ids — so it must actually work with survivors present."""

    def vector_search(self, embedding: List[float], top_k: int) -> List[Dict]:
        """Nearest chunks by vector distance, NEAREST FIRST. Each row carries at least
        `chunk_id`, `doc_id`, `text`, `score`."""

    def chunk_metadata(self, chunk_ids: List[str]) -> Dict[str, Dict]:
        """`{chunk_id: {doc_id, text, ...}}` for the given ids, for citation assembly."""
