"""Background re-index of a memory built before cg71 (index version 1 -> 2).

A v1 memory serves keyword reads from `chunk_fts` and carries vectors embedded with the old
"title > heading" framing. Version 2 adds the deterministic chunk header (canongraph/chunkctx.py) to
the keyword index (`chunk_fts2`) and to the embedding text. This module upgrades a memory IN PLACE:

  * it never blocks a read - reads keep using the v1 index until the last document is done, and the
    flip to v2 is one transaction (SqliteLogStore.finish_fts_migration);
  * it re-embeds nothing by default (the embedding framing is unchanged; only the keyword index and
    the header table are new), and when it does (CG_CTX_EMBED=on) the embeddings are computed OUTSIDE the lock;
  * it works in small batches, each under the log's write lock only for that batch, at background
    priority, so an ingest or a search interleaves;
  * every ingest during the migration writes BOTH indexes, so nothing lands only in the old one;
  * progress is real: {state, done, total, version} on `status()` and `GET /api/v1/reindex/status`;
  * it is idempotent and restartable - a restart re-runs from the start on emptied v2 tables
    (nothing is re-embedded by default, so a repeat is cheap), and the recorded index version only
    moves at the flip. A run that fails is retried at the next open of that memory;
  * state is per memory (keyed by its log file), so a memory switch never strands the new memory;
  * cross-process: `write_lock` serializes one process only. A projection in ANOTHER process that
    decided "gen 1, migrating" just before this process flipped fails closed (its watermark stays
    and the next projection heals it), and two processes may each run the migration (wasteful, not
    wrong);
  * `CG_REINDEX=off` disables the automatic start (the status route still reports `pending`).

The event log is untouched: every row here is a disposable projection.
"""
from __future__ import annotations

import logging
import os
import threading
import time
from typing import Any, Dict, Optional

from . import chunkctx

logger = logging.getLogger(__name__)

BATCH = 8
# cg71 fix round (M3): one state PER MEMORY (keyed by its log file), not per process - a memory
# switch mid-migration must neither block the new memory's upgrade nor report the old one's progress.
_STATES: Dict[str, Dict[str, Any]] = {}
_LOCK = threading.Lock()
_THREADS: Dict[str, threading.Thread] = {}


def _key(store) -> str:
    return str(getattr(store, "db_path", None) or f"store:{id(store)}")


def _state(key: str) -> Dict[str, Any]:
    return _STATES.setdefault(key, {"state": "idle", "done": 0, "total": 0})


def status(store=None) -> Dict[str, Any]:
    """{state: idle|pending|running|done|failed, done, total, index_version, target_version}."""
    with _LOCK:
        out = dict(_state(_key(store))) if store is not None else {"state": "idle", "done": 0, "total": 0}
    out["target_version"] = chunkctx.INDEX_VERSION
    if store is not None:
        try:
            ver = 1 if store.fts_gen() == 1 else chunkctx.INDEX_VERSION
        except Exception:  # noqa: BLE001
            ver = None
        out["index_version"] = ver
        if out["state"] in ("idle", "done") and ver == 1:
            out["state"] = "pending"
    return out


def enabled() -> bool:
    return (os.getenv("CG_REINDEX") or "on").strip().lower() not in ("0", "off", "false", "no")


def needed(store) -> bool:
    try:
        return store.fts_gen() == 1
    except Exception:  # noqa: BLE001
        return False


def maybe_start(S) -> bool:
    """Start the background upgrade when this memory is below the current index version."""
    if not enabled():
        return False
    try:
        store = S._store()
    except Exception:  # noqa: BLE001
        return False
    if not needed(store):
        return False
    return start(S, wait=False)


def start(S, wait: bool = False) -> bool:
    """Upgrade the CURRENT memory (the one `S._store()` names now), in a thread unless `wait`."""
    store = S._store()
    key = _key(store)
    with _LOCK:
        st = _state(key)
        if st.get("state") == "running":
            return False
        st.update({"state": "running", "done": 0, "total": 0, "error": None,
                   "started_at": time.time(), "finished_at": None})
    if wait:
        _run(S, store, key)
        return True
    t = threading.Thread(target=_run, args=(S, store, key), name="cg-reindex", daemon=True)
    with _LOCK:
        _THREADS[key] = t
    t.start()
    return True


def _set(key: str, **kw) -> None:
    with _LOCK:
        _state(key).update(kw)


def _run(S, store, key: str) -> None:
    from . import bgpriority
    bgpriority.mark()
    try:
        # The graph and projector are looked up here (building the projector loads the embedder -
        # never on the opening thread) and must belong to the SAME memory as `store` (review M3:
        # a switch between two separate lookups could pair memory A's store with B's projector, and
        # every document would then fail `_fresh` and A would flip to an empty index).
        # Never OPEN a memory from this thread: if the backend was reset (a switch, a test teardown)
        # `S._backend()` would open whatever memory is current now.
        live = getattr(S, "_BACKEND", store and (store,))
        if live is None or live[0] is not store:
            raise RuntimeError("the memory changed before its re-index started; it resumes on next open")
        cur, graph = S._backend()
        proj = S._projector()
        if cur is not store or getattr(proj, "store", store) is not store:
            raise RuntimeError("the memory changed before its re-index started; it resumes on next open")
        # Starts from EMPTY v2 tables (a previous run's rows, or rows an older app left stale, are
        # never trusted - see begin_fts_migration) and re-does every document.
        store.begin_fts_migration()
        ids = [d["doc_id"] for d in store.query("SELECT doc_id FROM document ORDER BY doc_id")]
        _set(key, total=len(ids))
        for i in range(0, len(ids), BATCH):
            if store.fts_gen() == 2:
                break        # a full rebuild (redact / purge / replay) already completed the upgrade
            _upgrade_batch(store, graph, proj, ids[i:i + BATCH])
            _set(key, done=min(len(ids), i + BATCH))
        with store.write_lock():
            store.finish_fts_migration()
        _set(key, state="done", done=len(ids), finished_at=time.time())
    except Exception as exc:  # noqa: BLE001 - surfaced through status, never raised on a thread
        logger.warning("reindex failed", exc_info=True)
        _set(key, state="failed", finished_at=time.time(), error=f"{type(exc).__name__}: {exc}")


def _fresh(store, d: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    """The current document when its chunking is still what `d` was prepared from (an ingest may
    have replaced it, or a redact removed it, while `d` was prepared outside the lock), else None.
    Chunk ids are content addressed, so equal ids mean equal text."""
    from .vault.documents import effective_chunk_rows
    cur = store.get_document(d["doc_id"])
    if not cur:
        return None
    rows = effective_chunk_rows(store, d["doc_id"], cur["text"])
    if [r["chunk_id"] for r in rows] != list(d.get("chunk_ids") or []):
        return None
    return cur


def _upgrade_batch(store, graph, proj, doc_ids) -> int:
    """Chunk + header a batch with NO lock held (the slow part - a read or an ingest is never queued
    behind it), then take the write lock only to swap the KEYWORD rows in; a document that changed
    or vanished in between is skipped (its own ingest or redact already wrote the current shape).

    cg71 fix round:
      * I1 - nothing is written to the embed cache outside the lock. By default nothing is embedded
        at all (the embedding framing is unchanged by v2). With CG_CTX_EMBED=on the vectors are
        computed outside the lock but their cache rows are written only under it, after `_fresh`
        proved the document still exists - so a redact (which purges the cache under this lock)
        can never be followed by a write-back of the redacted chunk's vector.
      * I2 - the graph projection is not touched unless vectors change (CG_CTX_EMBED=on); then the
        link targets are resolved UNDER the lock, so a merge / alias / retract that landed while the
        batch was being prepared is what the mention rows say."""
    embed = chunkctx.enabled("CG_CTX_EMBED", "off")
    docs = proj.prepare_for_reindex(doc_ids, embed=embed)
    if not docs:
        return 0
    with store.write_lock():
        keep = []
        for d in docs:
            cur = _fresh(store, d)
            if cur is None:
                continue
            if embed:
                cache = getattr(proj, "embed_cache", None)
                if cache is not None:
                    cache.put(d.get("_cache_rows"))
                d["links"] = proj.resolve_links(cur.get("links"))
            keep.append(d)
        if keep:
            if embed:
                graph.project_incremental({"entities": [], "relationships": [], "documents": keep,
                                           "documents_scope": "changed", "force_vectors": True})
            store.reindex_documents(keep)         # both indexes while migrating
    return len(keep)


async def rest_status(request):
    from starlette.responses import JSONResponse
    import canongraph.server as S
    return JSONResponse(status(S._store()))


def refresh_documents(S, doc_ids) -> int:
    """Re-derive the header (and so the keyword rows, and with CG_CTX_EMBED=on the vectors) of
    specific documents - e.g. after extraction recorded observations for them (CG_CTX_OBS). Caller
    must NOT hold the write lock (preparation runs outside it)."""
    store, graph = S._backend()
    proj = S._projector()
    ids = list(dict.fromkeys(doc_ids))
    n = 0
    for i in range(0, len(ids), BATCH):
        n += _upgrade_batch(store, graph, proj, ids[i:i + BATCH])
    return n
