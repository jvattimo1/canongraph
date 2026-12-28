"""The embedded GraphStore, answered from the log store's own relational projection.

WHY THERE IS NO GRAPH ENGINE HERE ANY MORE. `log.sqlite` already materializes `entity`,
`relationship`, `document`, `document_chunk`, `assertion_evidence` and now `mention`. Kùzu held a
SECOND copy of those same rows (measured 18x the log's size on disk), was archived upstream in
October 2025 and pinned `<0.12` forever, and could SIGSEGV the whole engine on a damaged file —
which is why `graph_health` had to probe it in a subprocess before every open. And only four read
paths ever touched it: named queries, metric points, vector search (already sqlite-vec) and chunk
mentions. All four are small, bounded reads over tables the log store already has.

So this store PROJECTS ALMOST NOTHING. Entities and relationships are served straight from the
materialized tables the log store's replay/apply already maintain — there is no second copy to
drift, no watermark between two engines, and nothing that can crash on open. What it does own:

  * chunk VECTORS, in `chunk_vec.sqlite` beside the log (sqlite-vec, behind the RagIndex seam), keyed
    by the ONE chunk id every index shares (the vault's `chunk:docver:…`);
  * the DOCUMENT-LEVEL half of the `mention` table (`source='link'`: a document's caller-supplied
    links applied to each of its chunks — exactly what the old MENTIONS edges were). The
    chunk-level half (`source='evidence'`) belongs to the log store, which is the only thing that
    knows what a reviewer accepted; each side replaces only its own rows.

Named queries arrive in the declarative form (canongraph/query_dsl.py) and compile to ONE
parameterized, bounded SELECT. Legacy `cypher:` bodies are refused here with a message naming the
declarative form.

Concurrency: every read and the mention write go through the log store's own serialized
connection (its RLock), and the vector store has its own; this class holds no connection of its
own, so it adds no lock-ordering of its own either.
"""
import json
import logging
import os
import re
from typing import Any, Dict, List, Optional

from ..rag.sqlite_vec_index import SqliteVecRagIndex
from ..topology import Topology, validate_topology

logger = logging.getLogger("canongraph")

# A liveness probe (`RETURN 1 AS ok`) is the only "Cypher" this store accepts: /ready and the CLI's
# post-migration verify send exactly that, on every backend.
_LIVENESS = re.compile(r"^\s*RETURN\s+1(?:\s+AS\s+([A-Za-z_]\w*))?\s*;?\s*$", re.IGNORECASE)
_VAULT_PREFIX = "chunk:"


def vec_store_path(data_dir_or_log_path: str) -> str:
    """`chunk_vec.sqlite` in the profile's data dir. Disposable: everything in it is re-derived
    from the event log by the next full projection."""
    base = data_dir_or_log_path
    if base.endswith(".sqlite") or base.endswith(".kuzu"):
        base = os.path.dirname(os.path.abspath(base))
    return os.path.join(base, "chunk_vec.sqlite")


def query_dsl_spec_missing(query) -> bool:
    """A topology QueryDef that carries only legacy `cypher:` (no declarative `match:`)."""
    return not isinstance(query, dict) and not getattr(query, "match", None)


class LegacyCypherQuery(ValueError):
    """A `cypher:` named query reached the embedded backend, which no longer runs Cypher."""


class SqliteGraphStore:
    # The Projector may hand this store ONLY the documents that changed in a batch (Phase 1,
    # incremental maintenance): each document's chunks and link mentions are replaced per
    # document, never by diffing the whole corpus.
    supports_partial_documents = True

    def __init__(self, topology: Topology, log, vec_path: str):
        issues = validate_topology(topology)
        if issues:
            raise ValueError(f"invalid topology, refusing to project: {issues}")
        self.t = topology
        self._log = log
        self._vec_path = vec_path
        self._label_to_key = {e.label: e.key for e in topology.entities}
        self._embedding_dim: Optional[int] = None
        self._rag: Optional[SqliteVecRagIndex] = None
        # "Someone is serving this memory" — held for the store's lifetime so profile rename/
        # delete in another process can refuse to move the directory out from under it (the job
        # Kùzu's single-writer lock used to do as a side effect). See canongraph/engine_lock.py.
        from .. import engine_lock
        self._engine_lock = engine_lock.hold(os.path.dirname(os.path.abspath(vec_path)))

    # ── schema / lifecycle ──────────────────────────────────────────────────────────────────

    def ensure_schema(self, embedding_dim: Optional[int] = None) -> None:
        """Nothing to create for entities (the log store's migrations own those tables). Records
        the embedder's dimension so the vector store can be opened for writing."""
        if embedding_dim is not None:
            self._embedding_dim = int(embedding_dim)
            # An index already OPEN at another dimension is closed first: sqlite-vec re-creates its
            # table on a dimension change only when it is opened, so without this an in-process
            # embedder migration (canongraph/embed_migrate.py) kept writing into the old-dim table.
            if self._rag is not None and getattr(self._rag, "_dim", None) != self._embedding_dim:
                try:
                    self._rag.close()
                finally:
                    self._rag = None
            self._ensure_rag()

    def drop_vector_index(self) -> None:
        """No-op: sqlite-vec re-creates its own table on a dimension change (see
        SqliteVecRagIndex._ensure_schema). Kept for GraphStore-interface symmetry."""

    def close(self) -> None:
        if self._rag is not None:
            try:
                self._rag.close()
            except Exception:
                pass
            self._rag = None
        from .. import engine_lock
        engine_lock.release(self._engine_lock)
        self._engine_lock = None

    def __del__(self):   # a dropped (never closed) store must not pin the memory "in use"
        try:
            from .. import engine_lock
            engine_lock.release(getattr(self, "_engine_lock", None))
        except Exception:
            pass

    def secure_scrub(self) -> None:
        """Scrub the vector store's freed pages/WAL after a privacy compaction (the log store
        scrubs its own file; see SqliteVecRagIndex.secure_scrub)."""
        rag = self._ensure_rag()
        if rag is not None:
            rag.secure_scrub()

    def _ensure_rag(self) -> Optional[SqliteVecRagIndex]:
        """The vector store, opened on demand — including on a READ-ONLY open that never learned
        the embedder's dimension: sqlite-vec persists it (`chunk_vec_meta`), and the dimension is
        needed only to CREATE the table, never to query it. None when no vector store exists and
        no dimension is known — nothing was ever embedded, so there is nothing to search."""
        if self._rag is None:
            dim = self._embedding_dim
            if dim is None:
                dim = self._stored_dim()
            if dim is not None:
                self._rag = SqliteVecRagIndex(self._vec_path, dim)
        return self._rag

    def _stored_dim(self) -> Optional[int]:
        if not os.path.exists(self._vec_path):
            return None
        import sqlite3
        try:
            conn = sqlite3.connect(f"file:{self._vec_path}?mode=ro", uri=True)
            try:
                row = conn.execute("SELECT value FROM chunk_vec_meta WHERE key='dim'").fetchone()
            finally:
                conn.close()
            return int(row[0]) if row else None
        except Exception:
            return None

    # ── projection ──────────────────────────────────────────────────────────────────────────

    def project(self, snapshot: Dict[str, Any]) -> None:
        """Entities/relationships are ALREADY projected (they are the log store's materialized
        rows). Only the chunk side is written: vectors + link mentions for the documents handed
        in, which on this path is the full current set."""
        self._write_documents(snapshot.get("documents") or [], full=True, force=False)

    def project_incremental(self, snapshot: Dict[str, Any]) -> None:
        docs = snapshot.get("documents") or []
        if not docs:
            return
        full = snapshot.get("documents_scope", "all") == "all"
        self._write_documents(docs, full=full, force=bool(snapshot.get("force_vectors")))

    def rebuild(self, snapshot: Dict[str, Any]) -> None:
        """Re-derive every chunk vector and link mention from the full current document set,
        deleting whatever is not in it (a redacted document's remains) — and NOT trusting the
        stored ids: a rebuild is what recovers from a projection that crashed half-written."""
        self._write_documents(snapshot.get("documents") or [], full=True, force=True)

    def scrub_documents(self, doc_ids) -> int:
        """cg77: delete the chunk vectors (and the text copy the vector file keeps) of `doc_ids`
        NOW -- a redaction's vectors must not stay searchable until the deferred rebuild.
        Caller holds the log's write lock."""
        rag = self._ensure_rag()
        ids = [d for d in dict.fromkeys(doc_ids or []) if d]
        if rag is None or not ids:
            return 0
        chunks = list(rag.chunk_ids_for_docs(ids))
        if chunks:
            rag.delete_chunks(chunks)
        return len(chunks)

    def existing_entity_ids(self, entity_ids) -> set:
        """Every entity is 'already projected' — this store has no copy that could lag. (The
        deferred-document sweep this gates existed because a MENTIONS edge to an absent node was
        silently dropped; a mention row here is keyed by the deterministic id and simply surfaces
        when the entity materializes.)"""
        return set(entity_ids)

    def chunks_need_reprojection(self) -> bool:
        """True when the vector store must be rebuilt from the log: it still holds rows under the
        retired positional ids (an upgraded memory), or documents exist but no vectors do (the
        file was deleted). The zero-watermark rebuild usually gets there first; this is the
        state-derived backstop that survives a crash between the two."""
        rag = self._ensure_rag()
        if rag is None:
            return False
        if rag.has_chunk_ids_outside(_VAULT_PREFIX):
            return True
        if rag.has_chunks():
            return False
        rows = self._log.query("SELECT EXISTS(SELECT 1 FROM document WHERE text <> '') AS n")
        return bool(rows and rows[0]["n"])

    def _write_documents(self, documents, *, full: bool, force: bool) -> None:
        from ..vault.documents import prepared_chunk_entries
        entries = [c for d in documents for c in prepared_chunk_entries(d)]
        doc_ids = [d["doc_id"] for d in documents]
        new_ids = {c["chunk_id"] for c in entries}
        rag = self._ensure_rag()
        if rag is not None:
            if full:
                stored = rag.stored_chunk_ids()
            else:
                stored = rag.chunk_ids_for_docs(doc_ids)
            stale = [cid for cid in stored if cid not in new_ids]
            if stale:
                rag.delete_chunks(stale)
            # Ids are content-addressed (text hash + version + position), so an id already stored
            # IS this text's row: only new ids need embedding-writes — unless forced.
            changed = [c for c in entries if force or c["chunk_id"] not in stored]
            changed = [c for c in changed if c.get("embedding") is not None]
            if changed:
                rag.upsert_chunks(changed)
        # Document-level mentions from links (source='link').
        rows = []
        for d in documents:
            eids = [eid for _label, eid in d.get("links") or [] if eid]
            for c in prepared_chunk_entries(d):
                for eid in dict.fromkeys(eids):
                    rows.append((c["chunk_id"], eid, d["doc_id"], None, None, "link"))
        replace = getattr(self._log, "_replace_mentions", None)
        if replace is not None:
            replace(None if full else doc_ids, rows, source="link")

    # ── reads ───────────────────────────────────────────────────────────────────────────────

    def run_query(self, cypher: str, params: Optional[Dict] = None) -> List[Dict]:
        """Liveness probe only (`RETURN 1 AS ok`). There is no Cypher engine on this backend."""
        m = _LIVENESS.match(cypher or "")
        if not m:
            raise LegacyCypherQuery(
                "the embedded backend has no Cypher engine; named queries use the declarative "
                "`match:`/`return:` form (canongraph/query_dsl.py)")
        self._log.query("SELECT 1")
        return [{m.group(1) or "1": 1}]

    def run_read_query(self, query, params: Optional[Dict] = None) -> List[Dict]:
        """Run a named query. A declarative spec (dict or topology QueryDef) runs; a Cypher
        string is refused with the migration hint (it would run on the server backend)."""
        if isinstance(query, str) or query_dsl_spec_missing(query):
            # A legacy `cypher:` query — every memory created before Kùzu's removal has them in its
            # own topology.yaml. Translated in memory (never by rewriting the user's file) for the
            # subset the declarative form can express; refused with the hint otherwise.
            from ..cypher_translate import translate
            cypher = query if isinstance(query, str) else (getattr(query, "cypher", "") or "")
            spec = translate(cypher, self.t)
            if spec is not None:
                return self.run_named_query(spec, params)
            raise LegacyCypherQuery(
                "this named query is written in Cypher, which the embedded backend no longer runs "
                "(Kùzu was removed). Rewrite it in the declarative form — `match:` steps plus a "
                "`return:` map; see canongraph/query_dsl.py and the bundled topologies.")
        from .. import query_dsl
        spec = query if isinstance(query, dict) else query_dsl.query_spec(query)
        return self.run_named_query(spec, params)

    def run_named_query(self, spec: Dict[str, Any], params: Optional[Dict] = None) -> List[Dict]:
        from .. import query_dsl
        pq = query_dsl.parse(spec, self.t)
        sql, args = query_dsl.compile_sql(pq, self.t, params or {})
        rows = self._log.query(sql, tuple(args))
        return [query_dsl.coerce_row(pq, self.t, r) for r in rows]

    def vector_search(self, vector, k: int) -> Optional[List[Dict]]:
        """Nearest chunks by embedding, nearest first, each carrying chunk_id/doc_id/text/score/
        source. None when nothing was ever embedded (so `search` can say "no documents")."""
        rag = self._ensure_rag()
        if rag is None or not rag.has_chunks():
            return None
        return [{"chunk_id": r["chunk_id"], "doc_id": r.get("doc_id"), "text": r["text"],
                 "score": r["score"], "source": r.get("source", "")}
                for r in rag.vector_search(vector, k)]

    def chunk_mentions(self, chunk_ids) -> Dict[str, List[Dict]]:
        return self._log.chunk_mentions(chunk_ids)

    def metric_points(self, label: str, name: str) -> List[Dict]:
        """Every data point of the named metric under `label`'s entity type, `value` as a float
        where it parses (the caller runs statistics over it)."""
        etype = self._label_to_key.get(label, label)
        rows = self._log.query(
            "SELECT properties FROM entity WHERE entity_type = %s "
            "AND CAST(json_extract(properties, '$.name') AS TEXT) = CAST(%s AS TEXT) "
            "ORDER BY entity_id", (etype, name))
        out = []
        for r in rows:
            props = r["properties"]
            if isinstance(props, str):
                props = json.loads(props)
            value = props.get("value")
            try:
                value = float(value)
            except (TypeError, ValueError):
                pass
            out.append({"value": value, "period": props.get("period"),
                        "unit": props.get("unit"), "source": props.get("source")})
        return out
