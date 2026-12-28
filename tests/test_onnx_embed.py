"""The ONNX sentence embedder (canongraph/onnx_embed.py) and the query/document split.

Everything above the `real weights` line runs on FAKES — a stand-in forward pass returning token
states — so batching, pooling, prefixes, identity and packaging are tested in CI with no model on
disk. The tests below it run only where the pinned weights are cached (and sentence-transformers
for the parity check), and skip otherwise.
"""
import os

import numpy as np
import pytest

from canongraph import onnx_embed as O
from canongraph.embed import (Model2VecEmbedder, STEmbedder, document_context, embed_documents,
                              embed_query, make_embedder, render_with_context)


# ── fakes ──────────────────────────────────────────────────────────────────────────────────────

def _fake_backend(calls):
    """(texts) -> (hidden, mask): token i of text t has state [len(t), i, ord(first char)], so CLS
    pooling returns a vector that identifies the TEXT, and every batch is recorded."""
    def run(texts):
        calls.append(list(texts))
        seq = max(len(t) for t in texts) + 1
        hidden = np.zeros((len(texts), seq, 3), dtype=np.float32)
        mask = np.zeros((len(texts), seq), dtype=np.int64)
        for r, t in enumerate(texts):
            for i in range(len(t) + 1):
                hidden[r, i] = [len(t), i + 1, ord(t[0]) if t else 1]
                mask[r, i] = 1
        return hidden, mask
    return run


def test_query_and_document_prefixes_go_to_the_right_side():
    """BGE wants its instruction on the QUERY only. Getting this backwards raises no error and
    silently costs recall — which is why the split exists at all.

    DELIBERATE-BREAK (applied, failed, restored): making embed_query prepend `doc_prefix`
    instead of `query_prefix` failed the first assertion."""
    calls = []
    e = O.OnnxEmbedder("bge-small-en-v1.5", _backend=_fake_backend(calls))
    e.embed_query(["who signed"])
    e.embed_documents(["Acme signed"])
    assert calls[0] == [O.MODELS["bge-small-en-v1.5"].query_prefix + "who signed"]
    assert calls[1] == ["Acme signed"]
    calls.clear()
    n = O.OnnxEmbedder("nomic-embed-text-v1.5", _backend=_fake_backend(calls))
    n.embed_documents(["x"])
    assert calls[0] == ["search_document: x"]


def test_length_sorted_batching_restores_caller_order():
    """Batches are sorted by length (each pads only to its own longest) and results come back
    in the order they were asked for.

    DELIBERATE-BREAK (applied, failed, restored): writing each vector to its SORTED position
    instead of `out[slot]` in `_embed` returned them in length order and failed the check."""
    calls = []
    e = O.OnnxEmbedder("arctic-embed-xs", _backend=_fake_backend(calls))
    texts = ["x" * n for n in (40, 3, 17, 1, 25)] * 5            # 25 texts > one batch
    out = e.embed(texts)
    assert len(calls) == -(-len(texts) // O._BATCH)
    assert all(len(b) <= O._BATCH for b in calls)
    flat = [len(t) for b in calls for t in b]
    assert flat == sorted(flat)
    # CLS vector = normalised [len, 1, ord]; recover each input's length from it.
    for t, v in zip(texts, out):
        expect = np.array([len(t), 1, ord("x")], dtype=np.float64)
        assert np.allclose(v, expect / np.linalg.norm(expect), atol=1e-6)


def test_mean_pooling_ignores_padding():
    hidden = np.array([[[1, 0], [3, 0], [100, 100]]], dtype=np.float32)
    mask = np.array([[1, 1, 0]])
    v = O.pool(hidden, mask, "mean")[0]
    assert np.allclose(v, [1.0, 0.0])          # mean of (1,0),(3,0) -> (2,0) -> normalised
    cls = O.pool(hidden, mask, "cls")[0]
    assert np.allclose(cls, [1.0, 0.0])


def test_empty_input_embeds_nothing():
    calls = []
    e = O.OnnxEmbedder("bge-small-en-v1.5", _backend=_fake_backend(calls))
    assert e.embed_documents([]) == [] and calls == []


def test_identity_is_available_without_loading_and_differs_per_model():
    """The migration guard reads identity() on every open; it must not load a model, and two
    models at the same dimension must NOT look the same (384 is shared by half the encoders)."""
    O._reset_for_tests()
    a, b = O.OnnxEmbedder("bge-small-en-v1.5"), O.OnnxEmbedder("arctic-embed-s")
    ia, ib = a.identity(), b.identity()
    assert ia["dim"] == ib["dim"] == 384
    assert ia["model"] != ib["model"] and ia["provider"] == "onnx"
    assert a.identity_string() != b.identity_string()
    assert O._SESSIONS == {}, "reading identity() loaded a model"


def test_spec_lookup_by_short_name_or_repo():
    assert O.spec_for("BAAI/bge-small-en-v1.5") is O.MODELS["bge-small-en-v1.5"]
    with pytest.raises(ValueError):
        O.spec_for("not-a-model")


def test_every_listed_model_is_permissively_licensed_and_pinned():
    for name, spec in O.MODELS.items():
        assert spec.license in ("mit", "apache-2.0"), name
        assert len(spec.revision) == 40, f"{name} is not pinned to a commit"


# ── selection ─────────────────────────────────────────────────────────────────────────────────

def test_make_embedder_selects_onnx_models(monkeypatch):
    monkeypatch.delenv("CG_EMBEDDER", raising=False)
    e = make_embedder("onnx:arctic-embed-xs")
    assert isinstance(e, O.OnnxEmbedder) and e.spec.repo == "Snowflake/snowflake-arctic-embed-xs"
    assert make_embedder("onnx").spec is O.MODELS[O.DEFAULT_MODEL]
    monkeypatch.setenv("CG_EMBEDDER", "onnx:mxbai-embed-xsmall-v1")
    assert make_embedder().spec.repo == "mixedbread-ai/mxbai-embed-xsmall-v1"
    with pytest.raises(ValueError):
        make_embedder("onnx:nope")


def test_symmetric_embedders_route_query_and_documents_to_embed():
    for cls in (Model2VecEmbedder, STEmbedder):
        assert cls.embed_query.__qualname__.startswith("_SymmetricMixin")
        assert cls.embed_documents.__qualname__.startswith("_SymmetricMixin")


def test_duck_typed_embedders_without_the_split_still_work():
    """A custom CG_EMBEDDER class or test double with only `.embed` keeps working."""
    class Only:
        def embed(self, texts):
            return [[1.0] for _ in texts]
    assert embed_query(Only(), ["q"]) == [[1.0]]
    assert embed_documents(Only(), ["d", "e"]) == [[1.0], [1.0]]


def test_document_context_framing():
    assert document_context("MSA 2024.pdf", "Terms > Termination") == "MSA 2024 > Terms > Termination"
    assert document_context(None, None) == ""
    assert render_with_context("", "chunk") == "chunk"
    assert render_with_context("T", "chunk") == "T\n\nchunk"


# ── offline resolution ────────────────────────────────────────────────────────────────────────

def test_a_frozen_process_never_reaches_for_the_hub(monkeypatch):
    """The frozen app runs on machines with no network: a cache miss must raise, not download.

    DELIBERATE-BREAK (applied, failed, restored): removing the `if _offline(): raise` line made
    the second (network) call happen and failed the assertion."""
    import sys
    import huggingface_hub
    calls = []

    def fake(repo, filename, revision=None, local_files_only=False):
        calls.append(local_files_only)
        if local_files_only:
            raise FileNotFoundError("not cached")
        return "/downloaded"

    monkeypatch.setattr(huggingface_hub, "hf_hub_download", fake)
    monkeypatch.setattr(sys, "frozen", True, raising=False)
    with pytest.raises(FileNotFoundError):
        O._resolve(O.MODELS["bge-small-en-v1.5"], "tokenizer.json")
    assert calls == [True]
    monkeypatch.delattr(sys, "frozen")
    monkeypatch.delenv("HF_HUB_OFFLINE", raising=False)
    calls.clear()
    assert O._resolve(O.MODELS["bge-small-en-v1.5"], "tokenizer.json") == "/downloaded"
    assert calls == [True, False]


# ── packaging ─────────────────────────────────────────────────────────────────────────────────

def test_bundle_manifest_stages_real_names_under_the_pinned_revision(tmp_path, monkeypatch):
    """Same two silent packaging bugs the reranker shipped (see onnx_rerank.bundle_manifest):
    files must land under their REAL names, in snapshots/<pinned sha>/, with refs/main naming it,
    and ONLY the fp32 onnx file is staged — never the int8/fp16 siblings.

    DELIBERATE-BREAK (applied, failed, restored): staging every file at the snapshot root
    (dropping the `onnx/` sub-directory) failed the model.onnx destination assertion."""
    import huggingface_hub
    src = tmp_path / "blobs"
    src.mkdir()

    def fake(repo, filename, revision=None, local_files_only=False):
        p = src / filename.replace("/", "_")
        p.write_text(filename)
        return str(p)

    monkeypatch.setattr(huggingface_hub, "hf_hub_download", fake)
    spec = O.MODELS["bge-small-en-v1.5"]
    stage = tmp_path / "stage"
    pairs = O.bundle_manifest(str(stage))
    dests = {os.path.basename(s): d for s, d in pairs}
    root = "hf/hub/models--BAAI--bge-small-en-v1.5"
    assert dests["model.onnx"] == f"{root}/snapshots/{spec.revision}/onnx"
    assert dests["tokenizer.json"] == f"{root}/snapshots/{spec.revision}"
    assert dests["main"] == f"{root}/refs"
    ref = next(s for s, _ in pairs if os.path.basename(s) == "main")
    assert open(ref).read() == spec.revision
    assert sum(1 for s, _ in pairs if s.endswith(".onnx")) == 1


def test_bundle_manifest_raises_when_not_cached(tmp_path, monkeypatch):
    import huggingface_hub

    def missing(*a, **k):
        raise OSError("nope")

    monkeypatch.setattr(huggingface_hub, "hf_hub_download", missing)
    with pytest.raises(FileNotFoundError):
        O.bundle_manifest(str(tmp_path))


# ── real weights (skipped unless cached on this machine) ──────────────────────────────────────

def _cached_or_skip(name):
    if not O.available() or not O.is_cached(name):
        pytest.skip(f"{name} weights not cached here")


@pytest.mark.parametrize("name", ["bge-small-en-v1.5"])
def test_real_weights_are_padding_invariant(name, monkeypatch):
    """fp32 is what makes length-sorted batching SAFE: a chunk's stored vector must not depend on
    which other chunks shared its batch."""
    _cached_or_skip(name)
    monkeypatch.setenv("HF_HUB_OFFLINE", "1")
    e = O.OnnxEmbedder(name)
    texts = ["short", "a much longer passage " * 30, "Acme signed the statement of work."]
    alone = np.array([e.embed_documents([t])[0] for t in texts])
    together = np.array(e.embed_documents(texts))
    assert np.abs(alone - together).max() < 1e-5


@pytest.mark.parametrize("name", ["bge-small-en-v1.5"])
def test_real_weights_match_sentence_transformers(name, monkeypatch):
    """Parity with the reference implementation: cosine >= 0.9999 on queries and documents."""
    _cached_or_skip(name)
    st = pytest.importorskip("sentence_transformers")
    spec = O.MODELS[name]
    try:
        model = st.SentenceTransformer(spec.repo, revision=spec.revision, device="cpu")
    except Exception as exc:  # noqa: BLE001
        pytest.skip(f"reference model unavailable: {exc}")
    e = O.OnnxEmbedder(name)
    texts = ["Who signed the SOW?", "Acme signed the statement of work on 3 March.",
             "x " * 600]
    for fn, prefix in ((e.embed_query, spec.query_prefix), (e.embed_documents, spec.doc_prefix)):
        ref = model.encode([prefix + t for t in texts], normalize_embeddings=True)
        got = np.array(fn(texts))
        cos = (ref * got).sum(1) / np.linalg.norm(ref, axis=1) / np.linalg.norm(got, axis=1)
        assert cos.min() >= 0.9999
