"""One truthful answer to "which models is this engine actually running?" — for Settings → AI.

Four tiers, each degrading to the one below it (Audit and Plan §3): embedder (dense retrieval),
reranker (reorders top-k), extractor (GLiNER2 spans → proposals), and the optional local conductor
LLM. The UI used to be able to show only what it assumed; this reports what is LOADED, what COULD
load, and — where a load failed — why.

⚠️ READ-ONLY AND CHEAP BY CONSTRUCTION. Nothing here loads a model: a status poll that triggered a
35 s extractor load (or a network probe of a hung llama-server) would be the settings page freezing
the app it describes. Every field is read from state that already exists, or from a local
file-cache probe that never touches the network.
"""
from __future__ import annotations

import os
from typing import Any, Dict


def _embedder() -> Dict[str, Any]:
    """The embedder this memory ACTUALLY uses. Read from the live instance when loaded — a memory
    opens with the embedder it recorded (embed_migrate.preferred_name), so an env var is not the
    answer: the status once said `model2vec` for a memory embedding with bge-small."""
    from . import server as S
    from .embed import MODEL2VEC_MODEL, MODEL2VEC_REVISION, pinned_model_is_cached
    loaded = S._EMBED is not None
    out: Dict[str, Any] = {"loaded": loaded, "identity": None}
    if loaded:
        try:
            ident = S._EMBED.identity()
            out["identity"] = ident
            out["name"] = ident.get("provider")
            out["model"] = ident.get("model")
            out["revision"] = ident.get("version")
        except Exception as exc:  # noqa: BLE001 - a status read must not raise
            out["identity_error"] = f"{type(exc).__name__}: {exc}"
    else:
        try:
            from .embed_migrate import preferred_name
            out["name"] = preferred_name(S._resolved) or os.getenv("CG_EMBEDDER", "model2vec")
        except Exception:  # noqa: BLE001
            out["name"] = os.getenv("CG_EMBEDDER", "model2vec")
    if out.get("name") == "model2vec" and not out.get("model"):
        out.update(model=MODEL2VEC_MODEL, revision=MODEL2VEC_REVISION,
                   cached=pinned_model_is_cached())
    return out


def _reranker() -> Dict[str, Any]:
    from . import onnx_rerank
    from . import server as S
    ce = S._CROSS_ENCODER
    backend = None
    if ce is not None:
        backend = "onnx" if type(ce).__name__ == "_OnnxCrossEncoder" else "sentence-transformers"
    return {
        "model": onnx_rerank.MODEL_REPO,
        "loaded": ce is not None,
        "backend": backend,
        "forced_backend": (os.getenv("CG_RERANK_BACKEND") or "").strip().lower() or None,
        "onnx_available": onnx_rerank.available(),
        # `_MISSING` = a load was attempted and failed; the reason is under CG_DEBUG in the log.
        "onnx_failed": onnx_rerank._SESSION is onnx_rerank._MISSING,
    }


def _extractor() -> Dict[str, Any]:
    from . import spotter
    enabled = (os.getenv("CG_SPOTTER") or "").strip().lower() in ("1", "on", "true", "yes")
    return {"enabled": enabled, **spotter.status()}


def models_status() -> Dict[str, Any]:
    from . import llm
    out: Dict[str, Any] = {}
    for key, fn in (("embedder", _embedder), ("reranker", _reranker), ("extractor", _extractor)):
        try:
            out[key] = fn()
        except Exception as exc:  # noqa: BLE001 - one broken tier must not blank the others
            out[key] = {"error": f"{type(exc).__name__}: {exc}"}
    out["llm"] = llm.status()
    return out
