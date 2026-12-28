"""Content-hash embedding cache (Plan P1a — incremental embedding).

Memoizes embeddings by ``(embedder identity, chunk-content)`` so a rebuild only embeds NEW or
CHANGED chunks — turning the dominant ``O(all-chunks)`` per-write embedding cost into
``O(changed-chunks)``. Keyed by embedder identity so a different embedder never reuses
wrong-dim/wrong-model vectors. Derived cache: a miss just recomputes, so correctness is
preserved — cached vectors are byte-identical to freshly-computed ones for the same
embedder + text.
"""

import hashlib
import json
import sqlite3
import threading
from typing import Callable, List, Optional, Sequence


class EmbedCache:
    """SQLite-backed memoization of embeddings keyed by ``sha256(identity ∥ chunk)``.

    ``embed_cached(chunks, embed_fn)`` returns vectors in the ORIGINAL chunk order: cache hits
    are served from SQLite, misses are embedded in ONE batched ``embed_fn(miss_chunks)`` call
    and stored. Empty ``chunks`` → ``[]``.
    """

    _SEP = "\x1f"  # unit separator between identity and chunk text in the hashed key

    def __init__(self, path: str, embedder_identity: str):
        self.path = path
        self.identity = embedder_identity
        # check_same_thread=False + a lock to serialize DB access, matching SqliteLogStore's
        # discipline — safe if MCP tool dispatch is ever moved off the single event-loop thread.
        self._conn = sqlite3.connect(path, check_same_thread=False)
        self._lock = threading.Lock()
        self._closed = False
        self._conn.execute("PRAGMA journal_mode=WAL")
        from .backends.sqlite_log_store import busy_timeout_ms
        self._conn.execute(f"PRAGMA busy_timeout={busy_timeout_ms()}")   # cg29: shared by processes
        # Zero freed pages on delete so a purged document's cached vectors (a vector-inversion
        # risk) aren't left readable in slack space. Hardening, not a guarantee — see SECURITY.md.
        self._conn.execute("PRAGMA secure_delete=ON")
        self._ensure_schema()
        # Data-at-rest hardening: keep the cache (which holds embedding vectors — a
        # vector-inversion risk) owner-only. Best-effort/POSIX.
        self._chmod_secure()

    def _ensure_schema(self) -> None:
        # `content_hash` = sha256(chunk) is IDENTITY-INDEPENDENT, so purge() can delete a
        # document's cached vectors across ALL embedder namespaces (needed after an `embeddings
        # migrate` changed the identity). If an older cache table lacks the column, recreate it:
        # the cache is a disposable derived store (a miss just recomputes), so dropping stale
        # rows is safe and self-heals on the next embed.
        cur = self._conn.execute(
            "SELECT 1 FROM sqlite_master WHERE type='table' AND name='embed_cache'")
        if cur.fetchone():
            cols = {r[1] for r in self._conn.execute("PRAGMA table_info(embed_cache)")}
            if "content_hash" not in cols:
                self._conn.execute("DROP TABLE embed_cache")
        self._conn.execute(
            "CREATE TABLE IF NOT EXISTS embed_cache "
            "(key TEXT PRIMARY KEY, content_hash TEXT, vec TEXT)")
        self._conn.execute(
            "CREATE INDEX IF NOT EXISTS idx_embed_cache_content_hash "
            "ON embed_cache (content_hash)")
        self._conn.commit()

    def _chmod_secure(self) -> None:
        try:
            from .profile import _chmod
            _chmod(self.path, 0o600)
        except Exception:
            pass

    def _key(self, chunk: str, context: str = "") -> str:
        # A chunk embedded WITH a context ("title > heading path", see Projector._prepare_document)
        # is a different vector from the bare chunk, so the context is part of the key. An empty
        # context keeps the pre-existing key exactly, so no already-cached vector is invalidated.
        body = (context + self._SEP + chunk) if context else chunk
        return hashlib.sha256(
            (self.identity + self._SEP + body).encode()).hexdigest()

    def _content_hash(self, chunk: str) -> str:
        """Identity-independent digest of the chunk text, so purge() matches a chunk's cache
        rows regardless of which embedder identity stored them."""
        return hashlib.sha256(chunk.encode()).hexdigest()

    def embed_cached(self, chunks: List[str], embed_fn: Callable[[List[str]], List[List[float]]],
                     contexts: Optional[Sequence[str]] = None,
                     render: Optional[Callable[[str, str], str]] = None) -> List[List[float]]:
        """`contexts` (optional, one per chunk) is extra text the embedder sees but the chunk does
        not contain — the document title and heading path. It enters the cache KEY (a different
        input is a different vector) but NOT `content_hash`, which stays sha256 of the bare chunk
        so `purge()` — which hashes the stored chunk strings — still finds every row. `render`
        builds the embedded string from (context, chunk)."""
        vecs, rows = self.embed_deferred(chunks, embed_fn, contexts=contexts, render=render)
        self.put(rows)
        return vecs

    def embed_deferred(self, chunks: List[str], embed_fn: Callable[[List[str]], List[List[float]]],
                       contexts: Optional[Sequence[str]] = None,
                       render: Optional[Callable[[str, str], str]] = None):
        """`embed_cached` WITHOUT the write-back: returns (vectors, rows), where `rows` are the
        cache-miss rows the caller stores with `put` once it knows the document still exists.

        cg71 fix round (I1): a background caller that embeds OUTSIDE the log's write lock must not
        write a vector back after a concurrent redact purged that document's rows - the redact
        cannot find it again (the document is gone from the log). Such a caller re-checks the
        document under the write lock (redact purges under that same lock) and only then `put`s."""
        if not chunks:
            return [], []
        ctxs = list(contexts) if contexts is not None else [""] * len(chunks)
        if len(ctxs) != len(chunks):
            raise ValueError("contexts must be one per chunk")

        keys = [self._key(c, x) for c, x in zip(chunks, ctxs)]

        # Look up all keys in one query; build key -> cached vector.
        found = {}
        placeholders = ",".join("?" for _ in keys)
        with self._lock:
            if not self._closed:      # closed under us (see close): every key is a miss
                for k, vec_json in self._conn.execute(
                        f"SELECT key, vec FROM embed_cache WHERE key IN ({placeholders})", keys):
                    found[k] = json.loads(vec_json)

        # Collect cache-miss positions/chunks (preserving order).
        miss_positions = [i for i, k in enumerate(keys) if k not in found]

        rows = []
        if miss_positions:
            miss_chunks = [render(ctxs[i], chunks[i]) if render and ctxs[i] else chunks[i]
                           for i in miss_positions]
            miss_vecs = embed_fn(miss_chunks)   # embed OUTSIDE the lock (the slow part)
            for pos, vec in zip(miss_positions, miss_vecs):
                found[keys[pos]] = vec
                rows.append((keys[pos], self._content_hash(chunks[pos]), json.dumps(vec)))
        return [found[k] for k in keys], rows

    def put(self, rows) -> None:
        """Store rows produced by `embed_deferred` (no-op on empty input)."""
        if not rows:
            return
        with self._lock:
            if self._closed:
                return
            self._conn.executemany(
                "INSERT OR REPLACE INTO embed_cache (key, content_hash, vec) "
                "VALUES (?, ?, ?)", rows)
            self._conn.commit()

    def purge(self, chunks: List[str]) -> int:
        """Delete the cached embedding rows for the given chunk texts across ALL embedder
        identities (matched by content_hash = sha256(chunk)), so `redact` fully removes a
        document's vectors from the cache even if the embedder identity has changed since ingest
        (post-migrate). No-op on empty input. Returns the number of rows deleted."""
        if not chunks:
            return 0
        hashes = list({self._content_hash(c) for c in chunks})
        placeholders = ",".join("?" for _ in hashes)
        with self._lock:
            if self._closed:
                return 0
            cur = self._conn.execute(
                f"DELETE FROM embed_cache WHERE content_hash IN ({placeholders})", hashes)
            self._conn.commit()
            return cur.rowcount

    def secure_scrub(self) -> None:
        """Best-effort scrub of freed pages/WAL after purge(): checkpoint-truncate the WAL and
        VACUUM to release the (secure_delete-zeroed) freed pages holding purged vectors. Hardening,
        not a guarantee. A miss just recomputes, so this can never lose correctness."""
        with self._lock:
            if self._closed:
                return
            try:
                self._conn.execute("PRAGMA wal_checkpoint(TRUNCATE)")
                self._conn.execute("VACUUM")
                self._conn.execute("PRAGMA wal_checkpoint(TRUNCATE)")
            except Exception:
                pass

    def close(self):
        """Close UNDER THE LOCK, and leave the object usable. A backend reset (a schema change, a
        project switch) closes this cache while an import on another thread may still hold it:
        closing the connection in the middle of that thread's query crashed the whole engine
        (a segfault inside sqlite3, seen on CI in a schema-apply-during-import test). After close
        a lookup finds nothing and a write is dropped, so the import in flight just embeds its
        passages again; a miss only recomputes, so nothing can be wrong."""
        with self._lock:
            if self._closed:
                return
            self._closed = True
            self._conn.close()
