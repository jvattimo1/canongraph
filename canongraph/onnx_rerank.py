"""The cross-encoder reranker, without torch.

WHY THIS EXISTS. `_rerank` in server.py loads `cross-encoder/ms-marco-MiniLM-L-6-v2` through
sentence-transformers, which pulls torch. torch is deliberately NOT in the frozen sidecar — that is
why the app is ~120 MB instead of ~2 GB — so the reranker has never shipped to anyone who
downloaded CanonGraph. `rerank=True` silently returned the fused order, and D8's measured gain
(answer-bearing recall 0.857 -> 1.000) was developer-only. onnxruntime runs the same model with no
torch; `tokenizers` is already bundled for model2vec, which is the other half of what inference
needs.

═══ WHY fp32 AND NOT THE 23 MB int8 BUILD ═══

The obvious choice was `model_qint8_arm64.onnx` — 23 MB against fp32's 91 MB. MEASURED, it was
both WRONG and SLOWER, and the reason is worth keeping because it will come up again for the
spotter.

                        MB    padding-invariant   identical order to torch   ms/query (pool 20)
  model_qint8_arm64   23.2    NO  (delta 0.146)   NO  (delta 0.107)          220
  model_O4  (fp16)    45.5    NO  (delta 0.016)   NO  (delta 0.011)          403
  model_O2  (fp32)    90.9    YES (delta 0.0000)  YES (delta 0.0000)         192   <- chosen
  model     (fp32)    91.0    YES (delta 0.0000)  YES (delta 0.0000)         236

Two properties decided it:

1. BIT-EXACT AGREEMENT WITH torch. O2 reproduces the sentence-transformers scores to 0.0000 and
   never reorders. That makes "the ONNX path and the torch path are the same product" a fact the
   tests can assert, rather than a hope with a tolerance attached.

2. PADDING INVARIANCE, which is the subtle one. A quantized model's scale depends on the tensor's
   dynamic range, so PADDING CHANGES THE SCORES: with int8, scoring the same (query, passage) in a
   batch of 20 gave a different number than scoring it alone — max delta 0.146, ENOUGH TO REORDER
   RESULTS. The same passage would rank differently depending on what else happened to be in the
   pool. For a product whose entire claim is that you can trace and reproduce why something
   surfaced, non-reproducible ranking is a defect, not a rounding error. fp32 is invariant: delta
   exactly 0.0000, batched or not. `test_onnx_rerank.py` pins this, because it is the property
   that makes the length-sorted batching below SAFE.

Quantization bought nothing here anyway: at 22.7M parameters the model is not memory-bound, and
int8 was measurably slower than fp32 on this hardware. The 68 MB saved would have cost correctness
for negative performance.

fp32 is also PLATFORM-AGNOSTIC. The int8 builds are per-instruction-set (arm64 / avx2 / avx512),
which would have meant picking a file by `platform.machine()` and shipping a different model per
build. One file works everywhere.

═══ PERFORMANCE ═══

Naively feeding all 20 passages as one padded batch pads every passage to the longest one and wastes
most of the compute: 192 ms. Sorting by length and batching in groups of 8 means each batch pads to
its own longest member — MEASURED 77 ms on the int8 build, the same shape of win here. This is only
safe because fp32 is padding-invariant; on the int8 build the same optimisation silently changed
results. torch's CrossEncoder does the same length-sorting internally, which is most of why it
looked so much faster in the first naive comparison.

═══ OFFLINE IS NOT OPTIONAL ═══

The frozen app must rerank on a machine that has never had a network. Weights are bundled into the
sidecar and reached through HF_HOME exactly as `potion-base-8M` is (desktop/cg-sidecar.spec). This
module never downloads at run time — `local_files_only=True` everywhere — and reports a missing
file rather than reaching for the hub. `embed.py` had precisely this bug: it hit the hub on every
cold load even when cached, so offline first launch hung.
"""
from __future__ import annotations

import os
import threading
from typing import List, Optional, Sequence, Tuple

MODEL_REPO = "cross-encoder/ms-marco-MiniLM-L-6-v2"

# fp32, graph-optimised (optimum O2). See the module docstring for the measurement that rejected
# the smaller quantized builds — this is a correctness choice, not an oversight about size.
MODEL_FILE = "onnx/model_O2.onnx"

# Passages per forward pass, after sorting by length. Bounds the padding waste without paying
# per-call overhead on every passage. Safe ONLY because this model is padding-invariant.
_BATCH = 8

_SESSION = None            # ort.InferenceSession, or _MISSING once we have tried and failed
_TOKENIZER = None
_LOCK = threading.Lock()
_MISSING = object()        # distinct from None: "already tried", so the failure path runs once


def available() -> bool:
    """True when onnxruntime is importable. Cheap — does NOT load the model.

    Deliberately does not check that the weights are on disk: a missing bundled model is a
    PACKAGING bug, and a silent False here would let a broken build ship looking merely
    unconfigured. That failure surfaces in `cross_encoder()` with the path in the message.

    ⚠️ REPORTS WHY IT FAILED under CG_DEBUG. An earlier version returned a bare False, and when the
    first frozen build came back with `reranked: false` there was NOTHING to go on — the one code
    path that could explain it was the one that printed nothing. A diagnostic that is silent in the
    exact case you need it is not a diagnostic."""
    try:
        import onnxruntime  # noqa: F401
    except Exception as exc:  # noqa: BLE001
        if os.getenv("CG_DEBUG"):
            print(f"[canongraph] onnxruntime not importable: {type(exc).__name__}: {exc}")
        return False
    return True


def _resolve(filename: str) -> str:
    """Locate a bundled model file WITHOUT touching the network.

    `local_files_only=True` is the whole point: in the frozen app HF_HOME points at the bundled
    cache, and a cache miss must raise here rather than block on a hub request from a machine that
    may have no network at all."""
    from huggingface_hub import hf_hub_download
    return hf_hub_download(MODEL_REPO, filename, local_files_only=True)


def _resolve_weights() -> str:
    return _resolve(MODEL_FILE)


def _load_tokenizer():
    """The tokenizer, built from `tokenizers` ALONE — deliberately not `transformers`.

    `AutoTokenizer.from_pretrained` would be the idiomatic call, but `transformers` is a large
    dependency the sidecar does not otherwise need, while `tokenizers` is ALREADY BUNDLED for
    model2vec. Verified byte-identical to the AutoTokenizer output — input_ids, attention_mask and
    token_type_ids all match exactly on mixed-length pairs — so this costs nothing but saves the
    whole dependency. `test_onnx_rerank.py` pins the equality where transformers is available.

    Padding and truncation are read from the model's own files rather than hardcoded: a wrong
    max_length silently truncates long passages and a wrong pad id silently poisons every batch,
    and both would look like a mediocre reranker rather than a bug."""
    import json
    from tokenizers import Tokenizer

    tok = Tokenizer.from_file(_resolve("tokenizer.json"))
    with open(_resolve("config.json"), encoding="utf-8") as fh:
        max_len = int(json.load(fh).get("max_position_embeddings", 512))
    pad_token = "[PAD]"
    pad_id = tok.token_to_id(pad_token)
    if pad_id is None:                       # not a BERT-family vocab; fall back to id 0
        pad_token, pad_id = "<pad>", 0
    tok.enable_truncation(max_length=max_len)
    tok.enable_padding(pad_id=pad_id, pad_token=pad_token)
    return tok


class _OnnxCrossEncoder:
    """A `.predict(pairs) -> list[float]` drop-in for sentence_transformers.CrossEncoder.

    Only `predict` is implemented, and only the (query, passage) -> score shape `_rerank` uses.
    Deliberately narrow: this replaces one call site, and a wider surface would invite drift
    between the two backends."""

    def __init__(self, session, tokenizer):
        self._sess = session
        self._tok = tokenizer
        self._input_names = {i.name for i in session.get_inputs()}

    def _forward(self, pairs: Sequence[Tuple[str, str]]) -> List[float]:
        import numpy as np
        encs = self._tok.encode_batch([(a, b) for a, b in pairs])
        built = {
            "input_ids": np.array([e.ids for e in encs], dtype=np.int64),
            "attention_mask": np.array([e.attention_mask for e in encs], dtype=np.int64),
            "token_type_ids": np.array([e.type_ids for e in encs], dtype=np.int64),
        }
        # Feed only what this graph declares. `token_type_ids` is present in this BERT-family
        # export but absent from some others, and passing an undeclared input is a hard error.
        feed = {k: v for k, v in built.items() if k in self._input_names}
        logits = self._sess.run(None, feed)[0]
        # (n, 1) for a regression head. Squeeze the trailing axis ONLY — a bare .squeeze() would
        # collapse a single-pair batch to a 0-d array and break the reshape below.
        if logits.ndim == 2 and logits.shape[1] == 1:
            logits = logits[:, 0]
        return [float(x) for x in np.asarray(logits).reshape(-1)]

    def predict(self, pairs: Sequence[Tuple[str, str]]) -> List[float]:
        """Scores in the caller's order.

        Sorts by passage length so each batch pads to its own longest member rather than to the
        longest passage in the whole pool, then restores the original order. The result is
        IDENTICAL to scoring everything in one batch because this model is padding-invariant —
        a property the module docstring explains and `test_onnx_rerank.py` pins. Do not port this
        optimisation to a quantized model without re-checking that."""
        if not pairs:
            return []
        order = sorted(range(len(pairs)), key=lambda i: len(pairs[i][1]))
        out: List[float] = [0.0] * len(pairs)
        for start in range(0, len(order), _BATCH):
            idx = order[start:start + _BATCH]
            for slot, score in zip(idx, self._forward([pairs[i] for i in idx])):
                out[slot] = score
        return out


def cross_encoder():
    """The ONNX reranker, loaded once, or None when it cannot run here.

    Returning None rather than raising preserves the contract `_rerank` already relies on:
    reranking is an optional quality upgrade whose absence degrades to the fused RRF order, never
    to an error. A genuine packaging failure is reported through CG_DEBUG rather than swallowed,
    because a silent fallback would let a broken build ship."""
    global _SESSION, _TOKENIZER
    if _SESSION is _MISSING:
        return None
    if _SESSION is not None:
        return _OnnxCrossEncoder(_SESSION, _TOKENIZER)

    with _LOCK:
        if _SESSION is _MISSING:
            return None
        if _SESSION is not None:
            return _OnnxCrossEncoder(_SESSION, _TOKENIZER)

        if not available():
            _SESSION = _MISSING
            return None
        try:
            import onnxruntime as ort
            path = _resolve_weights()
            opts = ort.SessionOptions()
            # 0 = let onnxruntime choose. Measured: pinning to 1 thread cost 3.3x on this model,
            # which is a bad trade for a search path a human is waiting on.
            threads = int(os.getenv("CG_ONNX_THREADS", "0") or 0)
            if threads > 0:
                opts.intra_op_num_threads = threads
            session = ort.InferenceSession(path, opts, providers=["CPUExecutionProvider"])
            tokenizer = _load_tokenizer()
        except Exception as exc:  # noqa: BLE001 - any failure means "no rerank", never a crash
            _SESSION = _MISSING
            if os.getenv("CG_DEBUG"):
                print(f"[canongraph] ONNX reranker unavailable: {type(exc).__name__}: {exc}")
            return None

        _SESSION, _TOKENIZER = session, tokenizer
        return _OnnxCrossEncoder(_SESSION, _TOKENIZER)


def bundle_manifest(stage_dir: str):
    """(source, destination_dir) pairs for PyInstaller, with the files staged under real names.

    LIVES HERE RATHER THAN IN THE .spec BECAUSE THE .spec IS UNTESTABLE. The first version of this
    logic was inline in cg-sidecar.spec and carried two bugs that were both completely silent:

      1. one `os.path.dirname` too many, so the revision resolved to the literal string
         "snapshots" and every file landed under snapshots/snapshots/;
      2. the HF cache keeps content in blobs/<hash> with snapshots/ holding symlinks, and
         PyInstaller preserves the SOURCE basename — so resolving the symlink bundled a file
         named after its hash instead of "model_O2.onnx".

    Neither raised. The built app just reported `reranked: false`, which is exactly what it
    reported before the reranker existed — a packaging failure indistinguishable from the feature
    being absent. Moving the arithmetic into an importable function is what lets
    test_onnx_rerank.py assert the destinations directly.

    Copies into `stage_dir` because PyInstaller cannot rename while bundling, so the staged tree IS
    the renaming step. Raises if the weights are not cached on this machine; the caller decides
    whether that is fatal (for the reranker it is not — the app degrades to the fused order)."""
    import os.path
    import shutil

    cache_dir = "hf/hub/models--" + MODEL_REPO.replace("/", "--")
    # hf_hub_download returns <cache>/snapshots/<sha>/<filename>. For "config.json" the file's own
    # directory IS <sha>, so ONE dirname — the bug above was taking two.
    snapshot = os.path.basename(os.path.dirname(_resolve("config.json")))

    out = []
    for name in (MODEL_FILE, "tokenizer.json", "config.json"):
        src = os.path.realpath(_resolve(name))
        staged = os.path.join(stage_dir, name)
        os.makedirs(os.path.dirname(staged), exist_ok=True)
        shutil.copyfile(src, staged)
        out.append((staged, os.path.join(cache_dir, "snapshots", snapshot, os.path.dirname(name))))

    # refs/main is how hf_hub_download decides WHICH snapshot to look in. Without it the offline
    # lookup fails even though the weights are present — a failure that looks like a missing model.
    refs = os.path.expanduser(
        f"~/.cache/huggingface/hub/models--{MODEL_REPO.replace('/', '--')}/refs/main")
    if os.path.isfile(refs):
        out.append((refs, os.path.join(cache_dir, "refs")))
    return out


def _reset_for_tests() -> None:
    """Drop the cached session so a test can exercise the load path more than once."""
    global _SESSION, _TOKENIZER
    with _LOCK:
        _SESSION, _TOKENIZER = None, None
