from canongraph.embed import LocalEmbedder
import pytest

# The sentence-transformers embedder is an opt-in extra (torch): the app does not ship it and the
# CI install leaves it out, so the tests that load it run only where it is installed.
import importlib.util as _ilu  # noqa: E402
_HAS_ST = _ilu.find_spec("sentence_transformers") is not None


@pytest.mark.skipif(not _HAS_ST, reason="needs sentence-transformers (the st extra): not shipped, not in the CI install")
def test_embed_returns_384_dim_vectors():
    e = LocalEmbedder()
    assert e.dim == 384
    vecs = e.embed(["hello world", "another sentence"])
    assert len(vecs) == 2
    assert all(len(v) == 384 for v in vecs)
    assert all(isinstance(x, float) for x in vecs[0])

@pytest.mark.skipif(not _HAS_ST, reason="needs sentence-transformers (the st extra): not shipped, not in the CI install")
def test_embed_is_deterministic():
    e = LocalEmbedder()
    assert e.embed(["repeatable"])[0] == e.embed(["repeatable"])[0]
