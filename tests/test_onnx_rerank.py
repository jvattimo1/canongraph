"""The reranker that actually ships.

Before this, `rerank=True` in the frozen app silently returned the fused RRF order: the cross-encoder
loads through sentence-transformers, which pulls torch, and torch is deliberately not in the
sidecar. So D8's measured gain (answer-bearing recall 0.857 -> 1.000) reached developers with the
`[st]` extra and nobody else.

These tests pin the two properties that make the ONNX path a REPLACEMENT rather than an
approximation:

  1. It ranks IDENTICALLY to torch on the eval corpus. Not "closely" — identically.
  2. It is PADDING-INVARIANT, which is what makes the length-sorted batching safe and what ruled
     out the 4x smaller int8 build.

Property 2 is the one that is easy to lose and hard to notice. See `canongraph/onnx_rerank.py` for
the measurement table; the short version is that int8 quantization made the score of a
(query, passage) pair depend on WHAT ELSE WAS IN THE BATCH, by enough to reorder results.
"""
import os

import numpy as np
import pytest

from canongraph import onnx_rerank

pytestmark = pytest.mark.skipif(not onnx_rerank.available(),
                                reason="onnxruntime not installed")


@pytest.fixture(scope="module")
def onnx_ce():
    onnx_rerank._reset_for_tests()
    ce = onnx_rerank.cross_encoder()
    if ce is None:
        pytest.skip("ONNX reranker weights not available locally")
    return ce


@pytest.fixture(scope="module")
def torch_ce():
    """The reference implementation. Skips where torch is absent — which is most CI and the
    frozen app; that is the entire reason this module exists."""
    st = pytest.importorskip("sentence_transformers",
                             reason="no torch reference to compare against")
    return st.CrossEncoder(onnx_rerank.MODEL_REPO)


@pytest.fixture(scope="module")
def eval_corpus():
    """The real eval corpus, not hand-written passages. 21 documents across three probe sets —
    short factual docs, long runbooks, and meeting notes — so the comparison spans the length
    range that actually exercises padding."""
    # `from tests.eval import ...` is the idiom the existing eval tests use, and `tests` is a real
    # package. An earlier draft did `sys.path.insert(0, <tests dir>)` instead, which passed on its
    # own and then broke an unrelated proposal test 1900 tests later: prepending the tests
    # directory to sys.path lets any module inside it shadow a same-named real module, for every
    # test that runs afterwards. Caught only by running the whole suite against a stashed tree.
    from tests.eval import corpus, recall_correctness as rc
    docs = ([t for _, t in corpus.DOCUMENTS]
            + [t for _, t in corpus.TTA_LONG_DOCUMENTS]
            + [t for _, t in corpus.TTA_NOTE_DOCUMENTS])
    queries = ([q["query"] for q in corpus.SEARCH_QUERIES]
               + [q["question"] for q in corpus.TTA_QUESTIONS]
               + [p["q"] for p in rc.ANSWER_PROBES])
    return queries, docs


# ── the gate ──────────────────────────────────────────────────────────────────────────────────

def test_onnx_ranks_identically_to_torch_across_the_eval_corpus(onnx_ce, torch_ce, eval_corpus):
    """THE GATE FOR PHASE 0. A reranker that orders differently is a different product, and
    swapping retrieval quality for a packaging win would be a bad trade made silently.

    Asserts ORDER equality, not float equality. Scores are compared only loosely (1e-3) because
    ONNX and torch accumulate float32 in different orders; measured max delta on this corpus is
    5e-6. The ORDER is what search returns and what the tests therefore pin.

    MEASURED when written: 0/46 queries reorder; max |delta| 5.0e-6; ONNX 72 ms/query vs torch
    85 ms/query on a 21-passage pool.

    DELIBERATE-BREAK (applied, failed, restored): switching MODEL_FILE to
    "onnx/model_qint8_arm64.onnx" — the 4x smaller quantized build — fails this with 45/46 queries
    reordering. That mutation is exactly the "obvious" size optimisation someone will try later,
    which is why this test names it.
    """
    queries, docs = eval_corpus
    reordered, worst = [], 0.0
    for q in queries:
        pairs = [(q, d) for d in docs]
        t = np.asarray(torch_ce.predict(pairs), dtype=float)
        o = np.asarray(onnx_ce.predict(pairs), dtype=float)
        worst = max(worst, float(np.max(np.abs(t - o))))
        if list(np.argsort(-t, kind="stable")) != list(np.argsort(-o, kind="stable")):
            reordered.append(q)
    assert not reordered, (
        f"{len(reordered)}/{len(queries)} queries rank differently under ONNX. "
        f"First: {reordered[0]!r}. max|delta|={worst:.2e}")
    assert worst < 1e-3, f"scores diverge by {worst:.2e} — more than float-order noise"


def test_the_score_of_a_passage_does_not_depend_on_what_else_is_in_the_batch(onnx_ce, eval_corpus):
    """PADDING INVARIANCE — the property that makes length-sorted batching safe, and the one that
    disqualified the int8 build.

    A quantized model's scale follows the tensor's dynamic range, so padding shifts the numbers:
    on `model_qint8_arm64.onnx` the same (query, passage) scored 0.146 differently in a batch of
    20 than alone, which was ENOUGH TO REORDER RESULTS. That means searching twice with different
    pool sizes could rank the same passages differently — for a product whose claim is that you
    can trace and reproduce why something surfaced, that is a defect, not a rounding error.

    DELIBERATE-BREAK (applied, failed, restored): MODEL_FILE -> "onnx/model_qint8_arm64.onnx"
    fails here with delta 0.146 and a changed order. `model_O4.onnx` (fp16) also fails, at 0.016.
    """
    queries, docs = eval_corpus
    pool = docs[:20]
    for q in queries[:6]:
        pairs = [(q, d) for d in pool]
        batched = np.asarray(onnx_ce.predict(pairs), dtype=float)
        alone = np.asarray([onnx_ce.predict([p])[0] for p in pairs], dtype=float)
        delta = float(np.max(np.abs(batched - alone)))
        assert delta < 1e-3, (
            f"batch composition changed scores by {delta:.4f} for {q!r} — ranking is not "
            f"reproducible, so length-sorted batching is unsafe with this model")
        assert list(np.argsort(-batched)) == list(np.argsort(-alone)), (
            f"batch composition REORDERED results for {q!r}")


def test_length_sorted_batching_returns_scores_in_the_callers_order(onnx_ce):
    """`predict` reorders internally for efficiency and must restore the caller's order. An
    off-by-one in that restoration silently attaches every score to the wrong passage — which
    looks like a mediocre reranker rather than a bug.

    DELIBERATE-BREAK (applied, failed, restored): dropping the index restoration in `predict`
    (assigning scores positionally instead of via `slot`) fails this.
    """
    q = "who is the chief executive"
    # Deliberately unsorted by length, with the obvious answer LAST so a lost mapping shows up.
    passages = ["a" * 400, "short one", "b" * 900, "Marisa Varga is the CEO of VELCO."]
    scores = onnx_ce.predict([(q, p) for p in passages])
    assert len(scores) == len(passages)
    assert scores[3] == max(scores), "the answer-bearing passage did not score highest"


def test_batching_matches_a_single_forward_pass(onnx_ce, eval_corpus):
    """The optimisation must be invisible in the output. Guards the batch-boundary arithmetic
    (`_BATCH` slicing) independently of the padding property above."""
    queries, docs = eval_corpus
    pairs = [(queries[0], d) for d in docs]
    batched = np.asarray(onnx_ce.predict(pairs), dtype=float)
    single = np.asarray(onnx_ce._forward(pairs), dtype=float)  # one padded batch, no sorting
    assert np.max(np.abs(batched - single)) < 1e-3
    assert list(np.argsort(-batched)) == list(np.argsort(-single))


# ── degradation, wiring, and the offline promise ──────────────────────────────────────────────

def test_an_empty_pool_is_not_an_error(onnx_ce):
    """`_rerank` can be reached with nothing fused (an empty memory, an over-filtered search)."""
    assert onnx_ce.predict([]) == []


def test_a_missing_runtime_degrades_to_no_rerank_rather_than_crashing(monkeypatch):
    """Reranking is an optional quality upgrade. On a machine where it cannot run, search must
    return the fused order — never an error. This is the contract `_rerank` already relied on for
    the torch path and it must hold identically for ONNX.

    DELIBERATE-BREAK (applied, failed, restored): letting `cross_encoder()` propagate the
    ImportError instead of returning None fails this with the ImportError.
    """
    import builtins
    real = builtins.__import__

    def no_ort(name, *a, **k):
        if name == "onnxruntime":
            raise ImportError("simulated: onnxruntime absent")
        return real(name, *a, **k)

    monkeypatch.setattr(builtins, "__import__", no_ort)
    onnx_rerank._reset_for_tests()
    try:
        assert onnx_rerank.available() is False
        assert onnx_rerank.cross_encoder() is None
    finally:
        monkeypatch.undo()
        onnx_rerank._reset_for_tests()


def test_the_weights_are_loaded_offline_and_never_fetched(monkeypatch):
    """THE FROZEN APP MUST WORK WITH NO NETWORK. `embed.py` shipped the opposite bug — it reached
    the hub on every cold load even when cached, so offline first launch hung.

    Asserts the mechanism (`local_files_only=True`), not merely that a cached load succeeds — a
    load can succeed *because* the developer's machine is online, which is precisely the false
    pass that let the embedder bug ship.

    DELIBERATE-BREAK (applied, failed, restored): removing `local_files_only=True` from
    `_resolve_weights` fails this.
    """
    seen = {}

    def spy(repo, filename, **kw):
        seen.update(kw, repo=repo, filename=filename)
        return "/nonexistent/model.onnx"

    import huggingface_hub
    monkeypatch.setattr(huggingface_hub, "hf_hub_download", spy)
    try:
        onnx_rerank._resolve_weights()
    except Exception:
        pass
    assert seen.get("local_files_only") is True, (
        "the reranker may reach the network on load — offline launch can hang")


def test_the_bundled_tokenizer_matches_transformers_exactly():
    """We tokenize with `tokenizers` alone, NOT `transformers`.

    `AutoTokenizer.from_pretrained` is the idiomatic call, but `transformers` is a large dependency
    the sidecar does not otherwise need, while `tokenizers` is already bundled for model2vec. That
    trade is only sound if the two produce identical tensors — a subtly different tokenization
    (a wrong pad id, a different max_length, a missing token_type_ids) would silently degrade
    ranking in a way that looks like a mediocre model rather than a bug.

    Skips where transformers is absent, which is most CI and the frozen app — this test exists to
    catch drift on a developer machine, before it ships.

    DELIBERATE-BREAK (applied, failed, restored): hardcoding `enable_truncation(max_length=128)`
    instead of reading `max_position_embeddings` fails this on the long passage, which truncates
    to a different width.
    """
    tf = pytest.importorskip("transformers", reason="no transformers to compare against")
    at = tf.AutoTokenizer.from_pretrained(onnx_rerank.MODEL_REPO)
    tok = onnx_rerank._load_tokenizer()

    q = "how do plants turn sunlight into energy"
    passages = ["Photosynthesis converts light into chemical energy in chloroplasts.",
                "short", "x" * 1200, "a moderately sized passage about parking infrastructure"]
    ref = at([q] * len(passages), passages, padding=True, truncation=True, return_tensors="np")
    encs = tok.encode_batch([(q, p) for p in passages])

    assert np.array_equal(np.array([e.ids for e in encs]), ref["input_ids"])
    assert np.array_equal(np.array([e.attention_mask for e in encs]), ref["attention_mask"])
    assert np.array_equal(np.array([e.type_ids for e in encs]), ref["token_type_ids"])


def test_the_bundle_manifest_stages_files_under_real_names_in_the_right_snapshot(tmp_path):
    """THE PACKAGING GUARD, and it exists because both of its assertions were once false.

    The reranker weights are bundled into the frozen app's HF cache. The first version of this
    logic lived inline in cg-sidecar.spec and carried two bugs, neither of which raised:

      1. one `dirname` too many made the revision the literal string "snapshots", so files landed
         in .../snapshots/snapshots/ and offline lookup found nothing;
      2. the HF cache keeps content in blobs/<hash> with snapshots/ as symlinks, and PyInstaller
         preserves the SOURCE basename — so the bundle contained a file named
         "ee57fbe4d1569835..." instead of "model_O2.onnx".

    The built app reported `reranked: false` — identical to its behaviour before the reranker
    existed. A packaging failure that is indistinguishable from the feature being absent is the
    most expensive kind, and it cost a full build cycle to find. Hence a test.

    DELIBERATE-BREAK (applied, failed, restored): restoring the extra `os.path.dirname` around
    `_resolve("config.json")` fails the snapshot assertion with 'snapshots'.
    """
    try:
        manifest = onnx_rerank.bundle_manifest(str(tmp_path))
    except Exception as exc:
        pytest.skip(f"reranker weights not cached on this machine: {exc}")

    dests = {os.path.basename(src): dest for src, dest in manifest}

    # BUG 2: real filenames, never blob hashes.
    assert "model_O2.onnx" in dests, f"weights bundled under the wrong name: {list(dests)}"
    assert "tokenizer.json" in dests and "config.json" in dests

    # BUG 1: a real revision sha, never the literal "snapshots".
    parts = dests["config.json"].split(os.sep)
    snapshot = parts[parts.index("snapshots") + 1]
    assert snapshot != "snapshots", "the snapshot revision resolved to the literal 'snapshots'"
    assert len(snapshot) >= 32 and all(c in "0123456789abcdef" for c in snapshot), (
        f"{snapshot!r} does not look like a commit sha")
    assert parts.count("snapshots") == 1, f"doubled path segment: {dests['config.json']}"

    # The nested onnx/ directory has to survive, or hf_hub_download("onnx/model_O2.onnx") misses.
    assert dests["model_O2.onnx"].endswith(os.path.join(snapshot, "onnx"))

    # refs/main is how the offline lookup picks a snapshot at all.
    assert any(d.endswith(os.sep + "refs") for _, d in manifest), (
        "refs/main not bundled — offline resolution fails even with the weights present")

    # And the staged files must be real, non-empty copies rather than dangling symlinks.
    for src, _ in manifest:
        assert os.path.isfile(src) and os.path.getsize(src) > 0, f"empty staged file: {src}"


def test_the_chosen_model_is_the_fp32_build_on_purpose():
    """A size-minded future edit will reach for the 23 MB int8 file. The two tests above already
    fail if it does, but this one states the intent at the point of the constant so the failure is
    legible rather than mysterious."""
    assert onnx_rerank.MODEL_FILE == "onnx/model_O2.onnx", (
        "MODEL_FILE changed. The quantized builds are 4x smaller and were rejected for "
        "measured cause: they are not padding-invariant and they reorder results. See the "
        "measurement table in canongraph/onnx_rerank.py before changing this.")
