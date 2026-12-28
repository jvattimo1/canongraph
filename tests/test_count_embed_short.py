"""cg129: count_embed cut to its first K steps must equal the 20-step graph's first K steps, bit for
bit, and the model must route to it only when it can (n <= K)."""
import os

import pytest

np = pytest.importorskip("numpy")
pytest.importorskip("tokenizers")

from canongraph import gliner_onnx as G  # noqa: E402
from tests.test_gliner_onnx import _model  # noqa: E402


def _routing_model(count, short_steps=4):
    calls = {"full": 0, "short": 0}
    m = _model(hot_word=1, count=count)
    full = m._count_embed

    def f(x):
        calls["full"] += 1
        return full(x)

    def s(x):
        calls["short"] += 1
        return full(x)[:short_steps]

    m._count_embed, m._count_embed_short, m.short_steps = f, s, short_steps
    return m, calls


def _run(m):
    return m.extract("Yesterday Dana joined", m.create_schema().entities({"person": "a human"}),
                     threshold=0.6, include_spans=True, include_confidence=True)


@pytest.mark.parametrize("count,short,full", [(1, 1, 0), (4, 1, 0), (5, 0, 1), (19, 0, 1)])
def test_short_graph_is_used_only_up_to_its_step_count(count, short, full):
    m, calls = _routing_model(count)
    _run(m)
    assert (calls["short"], calls["full"]) == (short, full)


def test_without_a_short_graph_everything_uses_the_full_one():
    m = _model(hot_word=1, count=1)
    assert m.short_steps == 0 and m._count_embed_short is None
    assert _run(m)["entities"]["person"]


def test_short_and_full_paths_give_the_same_extraction():
    a, _ = _routing_model(2)
    b, _ = _routing_model(2, short_steps=0)
    assert _run(a) == _run(b)


def test_the_optional_file_is_staged_only_when_present(tmp_path):
    for f in G.REQUIRED_FILES:
        (tmp_path / f).write_bytes(b"x")
    assert G.SHORT_COUNT_FILE not in [os.path.basename(s) for s, _ in G.bundle_manifest(str(tmp_path))]
    (tmp_path / G.SHORT_COUNT_FILE).write_bytes(b"x")
    assert G.SHORT_COUNT_FILE in [os.path.basename(s) for s, _ in G.bundle_manifest(str(tmp_path))]


@pytest.mark.skipif(not G.files_present(), reason="exported ONNX files not on this machine")
@pytest.mark.parametrize("k", [1, 4])
def test_surgery_output_is_bit_identical_to_the_first_k_steps_of_the_full_graph(tmp_path, k):
    ort = pytest.importorskip("onnxruntime")
    onnx = pytest.importorskip("onnx")
    import importlib.util
    spec = importlib.util.spec_from_file_location(
        "truncate_count_embed",
        os.path.join(os.path.dirname(__file__), "..", "scripts", "truncate_count_embed.py"))
    T = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(T)
    src = os.path.join(G.model_dir(), "count_embed.onnx")
    out = str(tmp_path / "short.onnx")
    onnx.save(T.truncate(onnx.load(src), k), out)
    prov = ["CPUExecutionProvider"]
    full, short = ort.InferenceSession(src, providers=prov), ort.InferenceSession(out, providers=prov)
    rng = np.random.default_rng(7)
    for m in (1, 2, 5, 33):
        x = (rng.standard_normal((m, 768)) * 3).astype(np.float32)
        a = full.run(None, {"pc_emb": x})[0][:k]
        b = short.run(None, {"pc_emb": x})[0]
        assert b.shape == (k, m, 768) and np.array_equal(a, b)
