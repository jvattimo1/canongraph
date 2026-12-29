"""Chunk vectors in sqlite-vec — the incremental alternative to Kùzu's all-or-nothing index.

Why this exists: Kùzu 0.11.3 has no incremental vector insert, so adding ONE document to an
N-document corpus re-emits every chunk — O(N) per import, O(N^2) over a bulk import, which is
exactly the vault's core workload. sqlite-vec supports INSERT/DELETE, lives in the same SQLite
file family already shipped (no new process, no server), and is maintained; Kùzu was archived
on 2025-10-10.

Its honest limit is brute-force KNN — no ANN index. For a local vault of tens of thousands of
chunks that is single-digit milliseconds and the right trade. scripts/bench_rag_index.py is the
gate that decided this (PASS: +1 document into a 50,000-chunk corpus in 0.038s, KNN p95 well
under the 50ms budget); LanceDB is the fallback behind the same seam if that ever stops holding.
Note that brute force is also the QUALITY ceiling: Kùzu's index is HNSW (approximate), so for the
same embeddings exact KNN can only match or beat it — a retrieval-quality DROP after this swap is
a bug, never a tradeoff.

WHAT THIS OWNS, AND WHAT IT DOES NOT. It owns chunk EMBEDDINGS and vector search, plus the chunk
text/doc_id it must carry to return a passage. Chunk -> entity links live in log.sqlite's `mention`
table (see `SqliteGraphStore`). Every index agrees on ONE key: the vault `chunk_id`
(`chunk:docver:…`), the same id citations and evidence carry.

CONCURRENCY. This is live on the embedded write path, and the server is genuinely threaded (the
inbox drain timer, the view servers, uvicorn). It therefore mirrors `SqliteLogStore` exactly: ONE
shared connection opened with `check_same_thread=False` in autocommit mode (`isolation_level=None`),
every method serialized on a reentrant lock, and each mutation wrapped in an explicit
BEGIN IMMEDIATE/COMMIT so a reader never observes a half-applied change. `upsert_chunks` in
particular is ONE transaction over its delete AND its insert — an earlier draft committed the
delete first, leaving a window in which the chunks were gone and not yet back (a concurrent reader
saw them missing; a crash there lost them until a reindex).
"""
import json
import sqlite3
import threading
from contextlib import contextmanager
from typing import Dict, Iterable, List, Set

import sqlite_vec

# SQLite's default host-parameter ceiling (SQLITE_MAX_VARIABLE_NUMBER) is 999 on older builds, so
# `IN (?,?,...)` lists are issued in batches this size. Deletion lists are unbounded in principle
# (a redaction of a large document, or a rebuild that finds a whole stale corpus).
_PARAM_BATCH = 500


class SqliteVecRagIndex:
    def __init__(self, path: str, dim: int):
        self._dim = int(dim)
        self._path = path
        # check_same_thread=False + one RLock, exactly like SqliteLogStore: the connection is
        # shared across threads and serialized here rather than confined to its creating thread
        # (which would raise the moment a drain-timer or uvicorn worker thread touched it).
        # RLock (not Lock) because a write path calls read helpers on the same thread.
        self._conn = sqlite3.connect(path, isolation_level=None, check_same_thread=False)
        self._lock = threading.RLock()
        with self._lock:
            self._conn.enable_load_extension(True)
            sqlite_vec.load(self._conn)
            self._conn.enable_load_extension(False)
            self._conn.execute("PRAGMA journal_mode=WAL")
            from ..backends.sqlite_log_store import busy_timeout_ms
            self._conn.execute(f"PRAGMA busy_timeout={busy_timeout_ms()}")
            # Data-at-rest hardening, mirroring the log store: zero freed pages so a redacted
            # chunk's text and its (invertible-ish) vector aren't left readable in slack space.
            self._conn.execute("PRAGMA secure_delete=ON")
            self._ensure_schema()

    # ---- schema -------------------------------------------------------------

    def _ensure_schema(self) -> None:
        """Create the vector + metadata tables, re-creating them if the stored dimension differs.

        The dimension is baked into the vec0 table (`float[dim]`), so a store opened at a new dim
        cannot accept inserts — and `CREATE VIRTUAL TABLE IF NOT EXISTS` would silently keep the
        old one. This store is a DISPOSABLE projection of the event log (like the Kùzu graph
        beside it), so the right answer is to drop and let the next projection refill it, not to
        refuse. In practice `canongraph embeddings migrate` removes the whole projection anyway;
        this is the backstop for any path that doesn't. Called under self._lock.
        """
        self._conn.execute(
            "CREATE TABLE IF NOT EXISTS chunk_vec_meta(key TEXT PRIMARY KEY, value TEXT NOT NULL)")
        row = self._conn.execute(
            "SELECT value FROM chunk_vec_meta WHERE key = 'dim'").fetchone()
        if row is not None and int(row[0]) != self._dim:
            self._conn.execute("DROP TABLE IF EXISTS chunk_vec")
            self._conn.execute("DROP TABLE IF EXISTS chunk_meta")
            row = None
        self._conn.execute(
            f"CREATE VIRTUAL TABLE IF NOT EXISTS chunk_vec USING vec0("
            f"chunk_id TEXT PRIMARY KEY, embedding float[{self._dim}])")
        self._conn.execute(
            "CREATE TABLE IF NOT EXISTS chunk_meta("
            "chunk_id TEXT PRIMARY KEY, doc_id TEXT NOT NULL, text TEXT NOT NULL, "
            "meta_json TEXT NOT NULL DEFAULT '{}')")
        # Per-document maintenance (Phase 1: ingest touches only the changed document) finds a
        # document's chunks by doc_id; without this it would scan every chunk to do it.
        self._conn.execute(
            "CREATE INDEX IF NOT EXISTS chunk_meta_doc_idx ON chunk_meta(doc_id)")
        if row is None:
            self._conn.execute(
                "INSERT OR REPLACE INTO chunk_vec_meta(key, value) VALUES ('dim', ?)",
                (str(self._dim),))

    @contextmanager
    def _transaction(self):
        """One explicit BEGIN IMMEDIATE/COMMIT under the lock. BEGIN IMMEDIATE (not deferred) so
        cross-process writers serialize on the write lock up front rather than failing to upgrade
        mid-statement; the lock serializes intra-process writers, and it is reentrant so a nested
        helper that also wants the lock doesn't deadlock."""
        from .. import writegate
        writegate.check()                # cg290
        with self._lock:
            self._conn.execute("BEGIN IMMEDIATE")
            try:
                yield
            except Exception:
                try:
                    self._conn.execute("ROLLBACK")
                except Exception:
                    pass
                raise
            self._conn.execute("COMMIT")

    # ---- the RagIndex contract ----------------------------------------------

    def upsert_chunks(self, chunks: List[Dict]) -> None:
        """Per-id MERGE (the PINNED contract): chunks NOT named here are RETAINED.

        DELETE-then-INSERT rather than INSERT OR REPLACE: vec0 virtual tables do not support
        upsert, and re-indexing an unchanged document must not duplicate rows. Both halves run in
        ONE transaction, so the delete is never visible without its matching insert.
        """
        if not chunks:
            return
        ids = [c["chunk_id"] for c in chunks]
        with self._transaction():
            self._delete_locked(ids)
            self._conn.executemany(
                "INSERT INTO chunk_vec(chunk_id, embedding) VALUES (?, ?)",
                [(c["chunk_id"], json.dumps(list(c["embedding"]))) for c in chunks])
            self._conn.executemany(
                "INSERT INTO chunk_meta(chunk_id, doc_id, text, meta_json) VALUES (?, ?, ?, ?)",
                [(c["chunk_id"], c["doc_id"], c["text"],
                  json.dumps({k: v for k, v in c.items()
                              if k not in ("chunk_id", "doc_id", "text", "embedding")}))
                 for c in chunks])

    def delete_chunks(self, chunk_ids: List[str]) -> None:
        """Remove exactly the named chunks (the redaction primitive); survivors stay searchable.
        Tolerates ids that are not present."""
        ids = list(chunk_ids)
        if not ids:
            return
        with self._transaction():
            self._delete_locked(ids)

    def _delete_locked(self, chunk_ids: List[str]) -> None:
        """Delete rows for `chunk_ids` from both tables. Caller holds the lock AND an open
        transaction. Batched so a large id list can't blow SQLite's host-parameter limit."""
        for i in range(0, len(chunk_ids), _PARAM_BATCH):
            batch = chunk_ids[i:i + _PARAM_BATCH]
            marks = ",".join("?" for _ in batch)
            self._conn.execute(f"DELETE FROM chunk_vec WHERE chunk_id IN ({marks})", batch)
            self._conn.execute(f"DELETE FROM chunk_meta WHERE chunk_id IN ({marks})", batch)

    def vector_search(self, embedding: List[float], top_k: int) -> List[Dict]:
        # sqlite-vec's `distance` is lower-is-better (smaller = nearer); the RagIndex contract
        # (see KuzuRagIndex.vector_search) exposes a higher-is-better `score` instead, so both
        # implementations satisfy the same conformance assertions under the same convention.
        # Same normalization Kùzu uses: score = 1 / (1 + distance), rounded to 3dp.
        # The extra columns a caller stored on the chunk (notably `source`, which the embedded
        # backend's own search result shape carries) ride along in meta_json and are splatted back
        # out here, so a row from this index is shaped like a row from KuzuRagIndex.
        with self._lock:
            rows = self._conn.execute(
                "SELECT v.chunk_id, v.distance, m.doc_id, m.text, m.meta_json FROM chunk_vec v "
                "JOIN chunk_meta m ON m.chunk_id = v.chunk_id "
                "WHERE v.embedding MATCH ? AND k = ? ORDER BY v.distance",
                (json.dumps(list(embedding)), top_k)).fetchall()
        rows = sorted(rows, key=lambda r: r[1])  # nearest-first — defensive, mirrors KuzuRagIndex
        out = []
        for r in rows:
            try:
                extra = json.loads(r[4]) or {}
            except (TypeError, ValueError):
                extra = {}
            extra.update({"chunk_id": r[0], "doc_id": r[2], "text": r[3],
                          "score": round(1.0 / (1.0 + r[1]), 3)})
            out.append(extra)
        return out

    def chunk_metadata(self, chunk_ids: List[str]) -> Dict[str, Dict]:
        ids = list(chunk_ids)
        if not ids:
            return {}
        out: Dict[str, Dict] = {}
        with self._lock:
            for i in range(0, len(ids), _PARAM_BATCH):
                batch = ids[i:i + _PARAM_BATCH]
                marks = ",".join("?" for _ in batch)
                for r in self._conn.execute(
                        f"SELECT chunk_id, doc_id, text, meta_json FROM chunk_meta "
                        f"WHERE chunk_id IN ({marks})", batch).fetchall():
                    try:
                        extra = json.loads(r[3]) or {}
                    except (TypeError, ValueError):
                        extra = {}
                    out[r[0]] = {"doc_id": r[1], "text": r[2], **extra}
        return out

    # ---- beyond the contract -------------------------------------------------

    def count_chunks(self) -> int:
        """Number of stored chunks. Not part of the RagIndex contract — used by the benchmark
        to report the corpus size actually held."""
        with self._lock:
            return self._conn.execute("SELECT count(*) FROM chunk_vec").fetchone()[0]

    def has_chunks(self) -> bool:
        """True iff ANY chunk is stored. Not part of the RagIndex contract: the embedded graph
        store uses it to reconstruct the "no vector index at all" signal its own `vector_search`
        has always returned as None (Kùzu expressed that as "the index does not exist yet").
        O(1) — an existence probe, not a count."""
        with self._lock:
            return self._conn.execute("SELECT EXISTS(SELECT 1 FROM chunk_meta)").fetchone()[0] == 1

    def stored_chunk_ids(self) -> Set[str]:
        """Every chunk_id this index holds. Not part of the RagIndex contract: the embedded graph
        store diffs it against the document set it is projecting, so it can write only the chunks
        that actually CHANGED (the O(changed) win) and delete exactly the stale ones — including
        after the disposable Kùzu graph beside it was deleted and rebuilt, which would otherwise
        leave this store holding orphans nothing else remembers."""
        with self._lock:
            return {r[0] for r in self._conn.execute("SELECT chunk_id FROM chunk_meta").fetchall()}

    def chunk_ids_for_docs(self, doc_ids: Iterable[str]) -> Set[str]:
        """Every stored chunk_id belonging to `doc_ids` — the per-document half of incremental
        maintenance: a re-ingested document's superseded chunks are exactly these minus its new
        ones. Not part of the RagIndex contract."""
        ids = list(dict.fromkeys(doc_ids))
        out: Set[str] = set()
        with self._lock:
            for i in range(0, len(ids), _PARAM_BATCH):
                batch = ids[i:i + _PARAM_BATCH]
                marks = ",".join("?" for _ in batch)
                out |= {r[0] for r in self._conn.execute(
                    f"SELECT chunk_id FROM chunk_meta WHERE doc_id IN ({marks})", batch).fetchall()}
        return out

    def has_chunk_ids_outside(self, prefix: str) -> bool:
        """True iff any stored chunk_id does NOT start with `prefix` — i.e. this store still holds
        rows written under a retired id scheme (the positional `{doc_id}#c{i}`), which is how an
        upgraded memory's vector store announces it must be re-projected. O(1)-ish existence probe."""
        with self._lock:
            return self._conn.execute(
                "SELECT EXISTS(SELECT 1 FROM chunk_meta WHERE substr(chunk_id, 1, ?) != ?)",
                (len(prefix), prefix)).fetchone()[0] == 1

    def chunk_embeddings(self, chunk_ids: Iterable[str]) -> Dict[str, List[float]]:
        """`{chunk_id: embedding}` for the given ids. Not part of the RagIndex contract — it
        exists so the projection-equivalence suite can compare the vectors an incremental build
        produced against a full rebuild's, which used to be readable as a Kùzu column."""
        ids = list(chunk_ids)
        if not ids:
            return {}
        out: Dict[str, List[float]] = {}
        with self._lock:
            for i in range(0, len(ids), _PARAM_BATCH):
                batch = ids[i:i + _PARAM_BATCH]
                marks = ",".join("?" for _ in batch)
                for r in self._conn.execute(
                        f"SELECT chunk_id, vec_to_json(embedding) FROM chunk_vec "
                        f"WHERE chunk_id IN ({marks})", batch).fetchall():
                    out[r[0]] = json.loads(r[1])
        return out

    def secure_scrub(self) -> bool:
        """Best-effort scrub of freed pages/WAL after a privacy compaction (redact / origin purge /
        hard-tier prune), mirroring `SqliteLogStore.secure_scrub` exactly.

        This store is the THIRD place a document's plaintext lands (log.sqlite, embed_cache.sqlite,
        here), and the only one that also holds the chunk's vector — which is invertible-ish, so a
        surviving copy is a real leak and not merely a duplicate of text already scrubbed
        elsewhere. `secure_delete=ON` (set in __init__) zeroes the deleted rows in the MAIN file,
        but a redaction's DELETEs are written through the WAL first, so the plaintext lives on in
        `chunk_vec.sqlite-wal` until the WAL is truncated. Reproduced: a clean end-to-end redaction
        left the secret in that WAL twice while every other store came back clean, which is exactly
        the gap between the code and SECURITY.md's "the stores ... checkpoint-truncate the WAL and
        VACUUM".

        HARDENING, not a guarantee of unrecoverability. Must run OUTSIDE any open transaction
        (VACUUM refuses inside one); swallows failures for the same reason the log store does —
        a scrub that cannot run must never fail the redaction that already succeeded; False says so."""
        try:
            with self._lock:
                self._conn.execute("PRAGMA wal_checkpoint(TRUNCATE)")
                self._conn.execute("VACUUM")
                return self._conn.execute("PRAGMA wal_checkpoint(TRUNCATE)").fetchone()[0] == 0
        except Exception:
            return False

    def close(self) -> None:
        with self._lock:
            self._conn.close()
