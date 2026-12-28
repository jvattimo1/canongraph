"""Changing a memory's embedder: which one a memory USES, and the in-engine re-embed that switches it.

TWO PROBLEMS, ONE MODULE.

1. WHICH EMBEDDER OPENS A MEMORY. The embedder used to be process-global and chosen ONLY by
   `CG_EMBEDDER`. The identity guard (`server._reconcile_embedder`) then refused any memory recorded
   under a different model — correctly, because vectors from two models are not comparable. But it
   meant a memory migrated to a better embedder was locked out again the moment the process
   restarted without the env var, and the desktop app (which has no env to set) could never switch
   at all. `preferred_name` fixes that: with no `CG_EMBEDDER`, a memory is opened with the embedder
   it RECORDED. Only bundled providers are followed (model2vec, onnx, sentence-transformers); a
   custom `pkg.module:attr` identity is never auto-imported from profile.json, because that file is
   data and importing a module named in it would be code execution by configuration. With nothing
   recorded (a new memory), `CG_DEFAULT_EMBEDDER` decides — which is how a build can give NEW
   memories a better model without touching any existing one.

2. SWITCHING, FROM THE APP. `canongraph embeddings migrate` is a CLI; the desktop app needs the
   same re-embed as an engine call with progress. `start_migration` runs it on a background thread
   against the LIVE backend, under the log's write lock (so no ingest interleaves), in the same
   order the CLI proved safe: stamp the `migrating` marker, re-project every chunk with the target
   embedder (sqlite-vec re-creates its table at the new dimension), and only then record the new
   embedder and commit the marker. A failure leaves the marker, so every other surface refuses
   with "re-run the migration" rather than writing into a half-migrated store; re-running is safe.
   `migration_status()` reports progress as chunks embedded / chunks total.

The REST routes (`POST /api/v1/embeddings/migrate`, `GET /api/v1/embeddings/migrate/status`) are
thin adapters at the bottom, registered in server.build_rest_app. The start route is a
MEMORY-ADMIN verb (authz.MEMORY_ADMIN_TOOLS): re-embedding rewrites a whole memory's index.
"""
from __future__ import annotations

import os
import threading
import time
from typing import Any, Callable, Dict, Optional

_STATE: Dict[str, Any] = {"state": "idle"}
_STATE_LOCK = threading.Lock()
_THREAD: Optional[threading.Thread] = None


# ── 1. which embedder a memory uses ────────────────────────────────────────────────────────────

def embedder_name_for(identity: Optional[dict]) -> Optional[str]:
    """The `make_embedder` name that rebuilds a RECORDED identity, or None when it is not a bundled
    provider we may construct (a custom spec, or an unknown model)."""
    if not isinstance(identity, dict):
        return None
    provider, model = identity.get("provider"), identity.get("model")
    if identity.get("spec"):
        return None                                   # custom: never import from profile.json
    if provider == "model2vec":
        from .embed import MODEL2VEC_MODEL
        return "model2vec" if model == MODEL2VEC_MODEL else None
    if provider == "onnx":
        from . import onnx_embed
        try:
            spec = onnx_embed.spec_for(model)
        except ValueError:
            return None
        return "onnx:" + next(k for k, v in onnx_embed.MODELS.items() if v is spec)
    if provider == "sentence-transformers":
        return "st"
    return None


def preferred_name(root_or_resolver) -> Optional[str]:
    """The embedder name to open a memory with. `CG_EMBEDDER` wins (returns None so make_embedder
    reads it); else the memory's RECORDED embedder when it is a bundled one; else, for a memory with
    nothing recorded, `CG_DEFAULT_EMBEDDER`; else None (make_embedder's own default).

    `root_or_resolver` is a profile root path, or a zero-arg callable returning something with a
    `.root` (server passes its `_resolved`), so resolving the profile stays lazy and any failure
    there simply means "no preference"."""
    if os.getenv("CG_EMBEDDER"):
        return None
    root = root_or_resolver
    try:
        if callable(root_or_resolver):
            root = getattr(root_or_resolver(), "root", None)
        elif hasattr(root_or_resolver, "root"):
            root = root_or_resolver.root
    except Exception:  # noqa: BLE001 - a profile we cannot resolve has no preference
        root = None
    recorded = None
    if root:
        try:
            from .profile import read_embedder_meta
            recorded = read_embedder_meta(root)
        except Exception:  # noqa: BLE001
            recorded = None
    if recorded:
        return embedder_name_for(recorded)
    return os.getenv("CG_DEFAULT_EMBEDDER") or None


# ── 2. the in-engine migration ─────────────────────────────────────────────────────────────────

def migration_status() -> Dict[str, Any]:
    with _STATE_LOCK:
        return dict(_STATE)


def _set(**kw) -> None:
    with _STATE_LOCK:
        _STATE.update(kw)


def start_migration(target: Optional[str] = None, *, wait: bool = False) -> Dict[str, Any]:
    """Re-embed the ACTIVE memory with `target` (a make_embedder name; default: the ONNX default
    model). Returns the status dict immediately (`wait=True` runs inline — tests and the CLI-like
    callers). Refuses while one is already running."""
    from .authz import require_memory_admin
    require_memory_admin("embeddings_migrate")
    from .embed import make_embedder
    global _THREAD
    if target is None:
        from . import onnx_embed
        target = "onnx:" + onnx_embed.DEFAULT_MODEL
    embedder = make_embedder(target)          # validates the name before anything starts
    with _STATE_LOCK:
        if _STATE.get("state") == "running":
            return dict(_STATE, error="a migration is already running")
        _STATE.clear()
        _STATE.update({"state": "running", "target": target, "done": 0, "total": None,
                       "started_at": time.time(), "finished_at": None, "error": None})
    if wait:
        _run(embedder)
        return migration_status()
    _THREAD = threading.Thread(target=_run, args=(embedder,), name="cg-embed-migrate",
                               daemon=True)
    _THREAD.start()
    return migration_status()


class _Counting:
    """Wraps the target embedder so progress is visible: counts DOCUMENT chunks as they are
    embedded. Every other attribute (dim, identity, contextualize_documents) passes through."""

    def __init__(self, inner, on_progress: Callable[[int], None]):
        self._inner, self._on = inner, on_progress

    def __getattr__(self, name):
        return getattr(self._inner, name)

    def embed_documents(self, texts):
        from .embed import embed_documents
        out = embed_documents(self._inner, texts)
        self._on(len(texts))
        return out


def _run(embedder) -> None:
    import canongraph.server as S
    from .embed_cache import EmbedCache
    from .profile import write_embedder_meta, write_migration
    from .project import Projector

    try:
        r = S._resolved()
        store, graph = S._backend()
        tid = embedder.identity()
        try:
            total = len(store.document_chunks_all())
        except Exception:  # noqa: BLE001 - progress is advisory
            total = None
        _set(total=total, profile=getattr(r, "name", None),
             to=f"{tid.get('provider')}/{tid.get('model')} dim {tid.get('dim')}")

        def progress(n):
            with _STATE_LOCK:
                _STATE["done"] = int(_STATE.get("done") or 0) + n

        counting = _Counting(embedder, progress)
        with store.write_lock():
            if r.root:
                write_migration(r.root, {"status": "migrating", "target": tid,
                                         "kind": "embeddings"})
            cache = None
            if r.data_dir:
                cache = EmbedCache(os.path.join(r.data_dir, "embed_cache.sqlite"),
                                   embedder.identity_string())
            try:
                graph.drop_vector_index()
                Projector(store, graph, S._topo(), embedder=counting,
                          embed_cache=cache).rebuild_from_log(floor=S._demote_floor())
            finally:
                if cache is not None:
                    cache.close()
            if r.root:
                write_embedder_meta(r.root, tid)
                write_migration(r.root, {"status": "committed"})
            # Swap the live engine onto the new embedder: the query side must embed with the
            # SAME model the corpus now holds, and the projector/cache are bound to the old one.
            _swap_engine_embedder(S, embedder)
        _set(state="done", finished_at=time.time())
    except Exception as exc:  # noqa: BLE001 - reported through status, never raised on a thread
        _set(state="failed", finished_at=time.time(), error=f"{type(exc).__name__}: {exc}")


def _swap_engine_embedder(S, embedder) -> None:
    """Point the running server at `embedder`: its singleton, its projector (bound to the old
    embedder) and its embed cache (namespaced by the old identity) are replaced."""
    old_cache = S._CACHE
    S._EMBED = embedder
    S._PROJ = None
    S._CACHE = None
    if old_cache is not None:
        try:
            old_cache.close()
        except Exception:  # noqa: BLE001
            pass


def _reset_for_tests() -> None:
    global _THREAD
    with _STATE_LOCK:
        _STATE.clear()
        _STATE["state"] = "idle"
    _THREAD = None


# ── REST adapters (registered in server.build_rest_app) ────────────────────────────────────────

async def rest_start(request):
    import asyncio
    from starlette.responses import JSONResponse
    from .authz import MemoryAdminDenied
    from .server import _RestError, _rest_body
    body = await _rest_body(request) if await request.body() else {}
    target = body.get("to") or None
    if target is not None and not isinstance(target, str):
        raise _RestError(400, "'to' must be an embedder name, e.g. 'onnx:bge-small-en-v1.5'")
    try:
        status = await asyncio.to_thread(lambda: start_migration(target))
    except MemoryAdminDenied as exc:
        raise _RestError(403, str(exc))
    except (ValueError, RuntimeError) as exc:
        raise _RestError(400, str(exc))
    return JSONResponse(status, status_code=409 if status.get("error") else 202)


async def rest_status(request):
    from starlette.responses import JSONResponse
    return JSONResponse(migration_status())
