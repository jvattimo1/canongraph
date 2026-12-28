"""Transformer sentence embedders on onnxruntime, without torch.

WHY THIS EXISTS. The default embedder is model2vec `potion-base-8M`: 256-d STATIC embeddings — a
lookup table averaged over tokens. It is tiny and fast, and it is weak exactly where a memory is
asked questions in words the document did not use: "Who signed the SOW?" against "Acme signed the
statement of work" scores cosine 0.26. A contextual encoder reads the sentence, not the bag of
tokens. `STEmbedder` already offered one, but through sentence-transformers, which pulls torch —
and torch is deliberately NOT in the frozen sidecar (~120 MB app vs ~2 GB). So, like the reranker
(onnx_rerank.py) and the spotter (gliner_onnx.py), the model runs on onnxruntime with `tokenizers`,
both of which the sidecar already bundles.

═══ QUERY vs DOCUMENT ═══

Retrieval-tuned encoders are ASYMMETRIC: BGE and Arctic want the query prefixed with
"Represent this sentence for searching relevant passages: " and the passage left bare; nomic wants
"search_query: " / "search_document: ". Embedding both sides the same way silently costs recall and
raises no error. So every embedder in this package exposes `embed_query` and `embed_documents`
(embed.py defaults both to `embed` for adapters that have no such distinction), the Projector
calls `embed_documents` and `search` calls `embed_query`, and the prefixes live in `MODELS` below —
read from each model card, pinned with the revision they were read at.

═══ WHY fp32 ═══

Same finding as the reranker, same reason. A quantized model's activations scale with the batch's
dynamic range, so PADDING CHANGES THE VECTOR: the same chunk embedded alone and embedded next to a
long neighbour gives different numbers. For the embedder that is worse than for the reranker —
the vector is STORED, so the stored vector for a chunk would depend on which other chunks happened
to be ingested in the same batch, and a re-projection would not reproduce it. fp32 is
padding-invariant to float noise (`test_onnx_embed.py` pins it on the real weights when they are
cached), which is what makes the length-sorted batching below safe.

═══ PERFORMANCE ═══

Chunks are ~1,100 characters (~250 tokens). A single padded batch of mixed lengths pads everything
to the longest member; sorting by length and batching in groups of `_BATCH` makes each batch pad to
its own longest member. Outputs are restored to caller order.

═══ OFFLINE ═══

The frozen app never downloads: HF_HOME points at the bundled cache and HF_HUB_OFFLINE=1 (see
desktop/sidecar.py), and every lookup here tries `local_files_only=True` FIRST. A developer CLI
that opts in with `CG_EMBEDDER=onnx:<name>` may fetch the PINNED revision once on a cache miss —
the same first-use behaviour model2vec has — unless the process is frozen or HF_HUB_OFFLINE is set,
in which case a miss is reported with the path rather than turning into a hub request.
"""
from __future__ import annotations

import os
import sys
import threading
from dataclasses import dataclass
from typing import Dict, List, Optional, Sequence, Tuple

# Texts per forward pass, after sorting by length. Safe ONLY because fp32 is padding-invariant.
_BATCH = 16

# BGE and Arctic share this retrieval instruction; it goes on the QUERY only (both model cards).
_RETRIEVAL_INSTRUCTION = "Represent this sentence for searching relevant passages: "


@dataclass(frozen=True)
class ModelSpec:
    """Everything needed to reproduce one model's sentence-transformers output without torch.

    `pooling` and the prefixes are read from the model's own 1_Pooling/config.json and card at the
    pinned `revision`; parity against sentence-transformers is checked by
    tests/test_onnx_embed.py where torch is available. `max_len` is capped at 512 even for models
    that advertise longer contexts: chunks are ~250 tokens, and attention cost is quadratic."""
    repo: str
    revision: str
    dim: int
    pooling: str                     # "cls" | "mean"
    query_prefix: str = ""
    doc_prefix: str = ""
    onnx_file: str = "onnx/model.onnx"
    max_len: int = 512
    license: str = ""


# Short name -> spec. Licenses verified against the model cards (MIT / Apache-2.0 only: this is an
# MIT project and the weights ship inside the app).
MODELS: Dict[str, ModelSpec] = {
    "bge-small-en-v1.5": ModelSpec(
        repo="BAAI/bge-small-en-v1.5",
        revision="5c38ec7c405ec4b44b94cc5a9bb96e735b38267a",
        dim=384, pooling="cls", query_prefix=_RETRIEVAL_INSTRUCTION, license="mit"),
    "arctic-embed-s": ModelSpec(
        repo="Snowflake/snowflake-arctic-embed-s",
        revision="e596f507467533e48a2e17c007f0e1dacc837b33",
        dim=384, pooling="cls", query_prefix=_RETRIEVAL_INSTRUCTION, license="apache-2.0"),
    "arctic-embed-xs": ModelSpec(
        repo="Snowflake/snowflake-arctic-embed-xs",
        revision="d8c86521100d3556476a063fc2342036d45c106f",
        dim=384, pooling="cls", query_prefix=_RETRIEVAL_INSTRUCTION, license="apache-2.0"),
    "mxbai-embed-xsmall-v1": ModelSpec(
        repo="mixedbread-ai/mxbai-embed-xsmall-v1",
        revision="e6ac24e5d6efb8782b59de1647b3ececb4ece94e",
        dim=384, pooling="mean", license="apache-2.0"),
    "nomic-embed-text-v1.5": ModelSpec(
        repo="nomic-ai/nomic-embed-text-v1.5",
        revision="e9b6763023c676ca8431644204f50c2b100d9aab",
        dim=768, pooling="mean", query_prefix="search_query: ",
        doc_prefix="search_document: ", license="apache-2.0"),
}

# The model the desktop build bundles and `CG_EMBEDDER=onnx` (no name) selects. Chosen by
# measurement, not leaderboard position (fp32 on an M-series Mac; nDCG@10 is dense-only, with the
# title framing; "paraphrase" is tests/eval/paraphrase.py vector-only recall@1 / hybrid recall@1):
#
#   model                 MB   ms/chunk  SciFact  NFCorpus  paraphrase
#   potion-base-8M (m2v)  ~30    0.06     0.506    0.244    0.821 / 0.750
#   bge-small-en-v1.5     133    8.4      0.713    0.343    0.786 / 0.750   <- default
#   arctic-embed-s        133    8.7      0.699    0.325    0.786 / 0.643
#   arctic-embed-xs        90    4.2      0.645    0.308    0.893 / 0.714
#   mxbai-embed-xsmall     96    4.4      0.659      -      0.893 / 0.679
#   nomic-embed-text-v1.5 547   29.1        -        -      0.893 / 0.714
#
# bge-small is best on both public benchmarks (+41% / +41% nDCG@10 over potion); the 28-query
# in-repo paraphrase set is too small to separate the encoders (one query = 0.036).
DEFAULT_MODEL = "bge-small-en-v1.5"

_FILES = ("tokenizer.json", "config.json")

_SESSIONS: Dict[str, Tuple[object, object]] = {}   # name -> (InferenceSession, Tokenizer)
_LOCK = threading.Lock()


_IMPORT_LOCK = threading.RLock()
_UNAVAILABLE: Optional[str] = None     # why the last availability check failed, verbatim


def available() -> bool:
    """True when onnxruntime and tokenizers are importable. Cheap — does NOT load a model.

    The import runs under `_IMPORT_LOCK` (its own lock: `_session` calls this while holding `_LOCK`): importing these native extensions from several request
    threads at once (the engine's first requests plus its extraction warm-up) is how a live
    engine once ended up reporting them "not installed" over a million times. The REAL reason is
    kept in `_UNAVAILABLE` and logged — a silent False hid it (see onnx_rerank.available)."""
    global _UNAVAILABLE
    with _IMPORT_LOCK:
        try:
            import onnxruntime  # noqa: F401
            import tokenizers  # noqa: F401
        except Exception as exc:  # noqa: BLE001
            _UNAVAILABLE = f"{type(exc).__name__}: {exc}"
            import logging
            logging.getLogger("canongraph").warning("ONNX embedder unavailable: %s", _UNAVAILABLE)
            if os.getenv("CG_DEBUG"):
                print(f"[canongraph] ONNX embedder unavailable: {_UNAVAILABLE}")
            return False
    _UNAVAILABLE = None
    return True


def unavailable_reason() -> Optional[str]:
    return _UNAVAILABLE


def spec_for(name: str) -> ModelSpec:
    """Resolve a short name ("bge-small-en-v1.5") or a full repo id ("BAAI/bge-small-en-v1.5")."""
    if name in MODELS:
        return MODELS[name]
    for spec in MODELS.values():
        if spec.repo == name:
            return spec
    raise ValueError(f"unknown ONNX embedder {name!r}; expected one of {sorted(MODELS)}")


def _offline() -> bool:
    return bool(getattr(sys, "frozen", False)) or os.getenv("HF_HUB_OFFLINE", "") not in ("", "0")


def _resolve(spec: ModelSpec, filename: str) -> str:
    """Local file path for one pinned model file.

    Cache FIRST (`local_files_only=True`, never a network call). Only a non-frozen, non-offline
    process falls through to fetching the PINNED revision — so the frozen app can never block on
    the hub, and a developer's first `CG_EMBEDDER=onnx:<name>` works like model2vec's first use."""
    from huggingface_hub import hf_hub_download
    try:
        return hf_hub_download(spec.repo, filename, revision=spec.revision, local_files_only=True)
    except Exception:
        if _offline():
            raise
    return hf_hub_download(spec.repo, filename, revision=spec.revision)


def is_cached(name: str = DEFAULT_MODEL) -> bool:
    """Pure cache probe (no network): are all of this model's files present?"""
    try:
        from huggingface_hub import hf_hub_download
        spec = spec_for(name)
        for f in (spec.onnx_file,) + _FILES:
            hf_hub_download(spec.repo, f, revision=spec.revision, local_files_only=True)
        return True
    except Exception:
        return False


def _load_tokenizer(spec: ModelSpec):
    """`tokenizers` alone — not `transformers` (see onnx_rerank._load_tokenizer). Truncation
    length comes from the model's config, capped at `spec.max_len`; the pad id from its vocab."""
    import json
    from tokenizers import Tokenizer

    tok = Tokenizer.from_file(_resolve(spec, "tokenizer.json"))
    with open(_resolve(spec, "config.json"), encoding="utf-8") as fh:
        max_len = min(int(json.load(fh).get("max_position_embeddings", 512)), spec.max_len)
    pad_token = "[PAD]"
    pad_id = tok.token_to_id(pad_token)
    if pad_id is None:
        pad_token, pad_id = "<pad>", 0
    tok.enable_truncation(max_length=max_len)
    tok.enable_padding(pad_id=pad_id, pad_token=pad_token)
    return tok


def _session(spec: ModelSpec):
    """(InferenceSession, Tokenizer) for one model, loaded once per process."""
    got = _SESSIONS.get(spec.repo)
    if got is not None:
        return got
    with _LOCK:
        got = _SESSIONS.get(spec.repo)
        if got is not None:
            return got
        if not available():
            raise RuntimeError(
                "the ONNX embedder needs onnxruntime and tokenizers; install them with: "
                'pip install "canongraph[onnx]"')
        import onnxruntime as ort
        opts = ort.SessionOptions()
        threads = int(os.getenv("CG_ONNX_THREADS", "0") or 0)
        if threads > 0:
            opts.intra_op_num_threads = threads
        sess = ort.InferenceSession(_resolve(spec, spec.onnx_file), opts,
                                    providers=["CPUExecutionProvider"])
        got = (sess, _load_tokenizer(spec))
        _SESSIONS[spec.repo] = got
        return got


def pool(hidden, mask, how: str):
    """Sentence vector from token states, L2-normalised. `hidden` is (n, seq, d), `mask` (n, seq).

    CLS takes position 0. MEAN averages only real tokens — padding positions are masked out, which
    is half of what makes the result padding-invariant (the other half is fp32 attention)."""
    import numpy as np
    hidden = np.asarray(hidden, dtype=np.float32)
    if how == "cls":
        vecs = hidden[:, 0, :]
    elif how == "mean":
        m = np.asarray(mask, dtype=np.float32)[:, :, None]
        vecs = (hidden * m).sum(axis=1) / np.clip(m.sum(axis=1), 1e-9, None)
    else:
        raise ValueError(f"unknown pooling {how!r}")
    norms = np.linalg.norm(vecs, axis=1, keepdims=True)
    return vecs / np.clip(norms, 1e-12, None)


class OnnxEmbedder:
    """EmbeddingAdapter on onnxruntime: `.dim`, `.embed`, `.embed_query`, `.embed_documents`,
    `.identity()`, `.identity_string()`. Lazy: nothing is loaded until the first embed, so building
    one (e.g. to read `.identity()` for the migration guard) costs nothing."""

    # The Projector prepends "title / heading path" to a chunk before embed_documents — only for
    # embedders that ask. A contextual encoder uses that framing; see project.py.
    contextualize_documents = True

    def __init__(self, name: str = DEFAULT_MODEL, *, _backend=None):
        self.spec = spec_for(name)
        self.name = next((k for k, v in MODELS.items() if v is self.spec), name)
        self.dim = self.spec.dim
        # Test seam: a callable (texts) -> (hidden, mask) replacing session+tokenizer, so the
        # batching / pooling / prefix logic is testable with no weights in CI.
        self._backend = _backend

    # ── inference ──────────────────────────────────────────────────────────────────────────────
    def _forward(self, texts: Sequence[str]):
        import numpy as np
        if self._backend is not None:
            hidden, mask = self._backend(list(texts))
            return pool(hidden, mask, self.spec.pooling)
        sess, tok = _session(self.spec)
        encs = tok.encode_batch(list(texts))
        built = {
            "input_ids": np.array([e.ids for e in encs], dtype=np.int64),
            "attention_mask": np.array([e.attention_mask for e in encs], dtype=np.int64),
            "token_type_ids": np.array([e.type_ids for e in encs], dtype=np.int64),
        }
        names = {i.name for i in sess.get_inputs()}
        feed = {k: v for k, v in built.items() if k in names}
        outs = sess.run(None, feed)
        # Token states are the first rank-3 output ("last_hidden_state" for BERT exports,
        # "token_embeddings" for mxbai's). Pool them ourselves rather than trusting a baked-in
        # "sentence_embedding" output, so every model goes through the same, tested pooling.
        hidden = next(o for o in outs if getattr(o, "ndim", 0) == 3)
        return pool(hidden, built["attention_mask"], self.spec.pooling)

    def _embed(self, texts: Sequence[str]) -> List[List[float]]:
        texts = list(texts)
        if not texts:
            return []
        order = sorted(range(len(texts)), key=lambda i: len(texts[i]))
        out: List[Optional[List[float]]] = [None] * len(texts)
        for start in range(0, len(order), _BATCH):
            idx = order[start:start + _BATCH]
            vecs = self._forward([texts[i] for i in idx])
            for slot, v in zip(idx, vecs):
                out[slot] = [float(x) for x in v]
        return out  # type: ignore[return-value]

    def embed_query(self, texts: Sequence[str]) -> List[List[float]]:
        return self._embed([self.spec.query_prefix + t for t in texts])

    def embed_documents(self, texts: Sequence[str]) -> List[List[float]]:
        return self._embed([self.spec.doc_prefix + t for t in texts])

    def embed(self, texts: Sequence[str]) -> List[List[float]]:
        """Symmetric embedding (no prefix). Kept for callers that compare like with like — e.g.
        entity-name similarity — where neither side is a query."""
        return self._embed(texts)

    # ── identity ───────────────────────────────────────────────────────────────────────────────
    def identity(self) -> dict:
        # `version` is the model REVISION, not a package version: a re-pushed model is a different
        # model. (The migration guard compares provider/model/dim/spec, not version.)
        return {"provider": "onnx", "model": self.spec.repo, "version": self.spec.revision[:12],
                "dim": self.dim, "normalize": True, "pooling": self.spec.pooling}

    def identity_string(self) -> str:
        d = self.identity()
        return f"{d['provider']}:{d['model']}:{d['version']}:{d['dim']}"


def bundle_manifest(stage_dir: str, name: str = DEFAULT_MODEL) -> List[Tuple[str, str]]:
    """(source, destination_dir) pairs for PyInstaller: the model's files staged under real names
    at `hf/hub/models--<org>--<name>/snapshots/<pinned revision>/...`, plus a `refs/main` naming
    that revision. Same shape and same reasons as onnx_rerank.bundle_manifest (PyInstaller cannot
    rename; blob symlinks would ship under their hash; the .spec is untestable).

    Only the ONE fp32 onnx file is staged — the upstream repos carry up to seven variants
    (fp16/int8/q4/...) that a build machine may have cached while evaluating.

    refs/main is WRITTEN rather than copied: lookups here use the pinned revision, but writing the
    ref makes the bundled cache self-consistent for any tool that reads it by branch.
    Raises FileNotFoundError (offline, cache-only) if a file is not cached on the build machine."""
    import shutil
    from huggingface_hub import hf_hub_download

    spec = spec_for(name)
    cache_dir = "hf/hub/models--" + spec.repo.replace("/", "--")
    out = []
    for f in (spec.onnx_file,) + _FILES:
        try:
            src = hf_hub_download(spec.repo, f, revision=spec.revision, local_files_only=True)
        except Exception as exc:  # noqa: BLE001
            raise FileNotFoundError(
                f"{spec.repo}@{spec.revision[:12]}:{f} is not cached on this build machine "
                f"({type(exc).__name__})") from exc
        staged = os.path.join(stage_dir, spec.repo.replace("/", "--"), f)
        os.makedirs(os.path.dirname(staged), exist_ok=True)
        shutil.copyfile(os.path.realpath(src), staged)
        dest = os.path.join(cache_dir, "snapshots", spec.revision)
        out.append((staged, os.path.join(dest, os.path.dirname(f)) if os.path.dirname(f)
                    else dest))
    ref = os.path.join(stage_dir, spec.repo.replace("/", "--") + "-refs", "main")
    os.makedirs(os.path.dirname(ref), exist_ok=True)
    with open(ref, "w", encoding="utf-8") as fh:
        fh.write(spec.revision)
    out.append((ref, os.path.join(cache_dir, "refs")))
    return out


def _reset_for_tests() -> None:
    with _LOCK:
        _SESSIONS.clear()
