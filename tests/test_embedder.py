import pytest

from canongraph.embed import STEmbedder, LocalEmbedder, Model2VecEmbedder, MODEL2VEC_MODEL

# The sentence-transformers embedder is an opt-in extra (torch): the app does not ship it and the
# CI install leaves it out, so the tests that load it run only where it is installed.
import importlib.util as _ilu  # noqa: E402
_HAS_ST = _ilu.find_spec("sentence_transformers") is not None


def test_stembedder_identity_without_loading_torch():
    # identity() must be available WITHOUT loading the sentence-transformers model (no torch
    # import in CI) — dim/model are hardcoded, version read via importlib.metadata.
    ident = STEmbedder().identity()
    assert ident["provider"] == "sentence-transformers"
    assert ident["model"] == "all-MiniLM-L6-v2"
    assert ident["dim"] == 384
    assert ident["normalize"] is False
    assert "version" in ident and isinstance(ident["version"], str)


def test_localembedder_is_stembedder_alias():
    assert LocalEmbedder is STEmbedder
    assert STEmbedder.dim == 384


def test_model2vec_embed_and_identity():
    # NOTE: this actually loads the model2vec model — lightweight and no-torch, acceptable in CI.
    e = Model2VecEmbedder()
    vecs = e.embed(["hello world", "goodbye"])
    assert len(vecs) == 2
    assert all(len(v) == e.dim for v in vecs)
    assert all(isinstance(x, float) for x in vecs[0])
    ident = e.identity()
    assert ident["provider"] == "model2vec"
    assert ident["model"] == MODEL2VEC_MODEL
    assert ident["dim"] == e.dim
    assert ident["normalize"] is True
    assert isinstance(ident["version"], str)


def test_make_embedder_default_is_model2vec(monkeypatch):
    from canongraph.embed import make_embedder
    monkeypatch.delenv("CG_EMBEDDER", raising=False)
    assert type(make_embedder()).__name__ == "Model2VecEmbedder"


@pytest.mark.skipif(not _HAS_ST, reason="needs sentence-transformers (the st extra): not shipped, not in the CI install")
def test_make_embedder_explicit_st():
    from canongraph.embed import make_embedder
    assert type(make_embedder("st")).__name__ == "STEmbedder"


@pytest.mark.skipif(not _HAS_ST, reason="needs sentence-transformers (the st extra): not shipped, not in the CI install")
def test_make_embedder_env_selects_st(monkeypatch):
    from canongraph.embed import make_embedder
    monkeypatch.setenv("CG_EMBEDDER", "st")
    assert type(make_embedder()).__name__ == "STEmbedder"


def test_make_embedder_unknown_raises():
    from canongraph.embed import make_embedder
    with pytest.raises(ValueError):
        make_embedder("bogus")


def test_server_embedder_uses_make_embedder(monkeypatch):
    import canongraph.server as S
    monkeypatch.setenv("CG_EMBEDDER", "model2vec")
    S._reset_backend()
    try:
        assert type(S._embedder()).__name__ == "Model2VecEmbedder"
    finally:
        S._reset_backend()


def test_backend_build_records_embedder_identity(tmp_path, monkeypatch):
    """Building the backend for a fresh non-adhoc profile records the current embedder's
    identity into profile.json (so mixed-embedder opens can later be refused)."""
    import canongraph.server as S
    from canongraph import profile as P
    monkeypatch.setenv("CANONGRAPH_HOME", str(tmp_path / "cg"))
    for v in ("CG_TOPOLOGY", "CG_DATA_DIR", "CG_BACKEND", "CANONGRAPH_PROFILE"):
        monkeypatch.delenv(v, raising=False)
    monkeypatch.setenv("CG_EMBEDDER", "model2vec")
    P.create_profile("work"); P.set_active_profile("work")
    S._reset_backend()
    try:
        log, graph = S._backend()
        ident = P.read_embedder_meta(P.profile_dir("work"))
        assert ident is not None
        assert ident["provider"] == "model2vec"
        assert ident["model"] == MODEL2VEC_MODEL
        assert ident["dim"] == 256
    finally:
        log.close(); graph.close(); S._reset_backend()


@pytest.mark.skipif(not _HAS_ST, reason="needs sentence-transformers (the st extra): not shipped, not in the CI install")
def test_mixed_embedder_open_refused_with_migrate_prompt(tmp_path, monkeypatch):
    """A profile that recorded model2vec (256) refuses to open under CG_EMBEDDER=st (384),
    with a message pointing at `canongraph embeddings migrate` — the legible layer atop the
    Kùzu dim guard."""
    import canongraph.server as S
    from canongraph import profile as P
    monkeypatch.setenv("CANONGRAPH_HOME", str(tmp_path / "cg"))
    for v in ("CG_TOPOLOGY", "CG_DATA_DIR", "CG_BACKEND", "CANONGRAPH_PROFILE"):
        monkeypatch.delenv(v, raising=False)
    P.create_profile("work"); P.set_active_profile("work")
    # Record a model2vec identity WITHOUT building the graph (simulate a prior model2vec build).
    P.write_embedder_meta(P.profile_dir("work"),
                          {"provider": "model2vec", "model": MODEL2VEC_MODEL,
                           "version": "x", "dim": 256, "normalize": True})
    monkeypatch.setenv("CG_EMBEDDER", "st")
    S._reset_backend()
    try:
        with pytest.raises(Exception) as ei:
            S._backend()
        assert "embeddings migrate" in str(ei.value)
    finally:
        S._reset_backend()


# --- custom embedder injection (CG_EMBEDDER="pkg.module:attr") ---

class DummyEmbedder:
    """Minimal custom embedder implementing only the required subset of the contract
    (.dim, .embed, .identity — no identity_string, which the adapter must synthesize)."""
    dim = 4

    def embed(self, texts):
        return [[0.5] * 4 for _ in texts]

    def identity(self):
        return {"provider": "dummy", "model": "dummy-4", "version": "0", "normalize": False}


class OtherDummyEmbedder:
    """Same DIMENSION as DummyEmbedder, different MODEL — and therefore a completely different
    vector space. This is the swap a dim-only open guard cannot see."""
    dim = 4

    def embed(self, texts):
        return [[0.25] * 4 for _ in texts]

    def identity(self):
        return {"provider": "dummy", "model": "dummy-4-other", "version": "0", "normalize": False}


class NotAnEmbedder:
    """Missing .embed — the adapter must reject it with a legible error."""
    def identity(self):
        return {"provider": "x", "model": "y"}


def test_make_embedder_custom_spec():
    from canongraph.embed import make_embedder
    e = make_embedder("tests.test_embedder:DummyEmbedder")
    assert e.dim == 4
    vecs = e.embed(["a", "b"])
    assert len(vecs) == 2 and all(len(v) == 4 for v in vecs)
    assert all(isinstance(x, float) for x in vecs[0])


def test_custom_spec_env_selected(monkeypatch):
    from canongraph.embed import make_embedder
    monkeypatch.setenv("CG_EMBEDDER", "tests.test_embedder:DummyEmbedder")
    assert make_embedder().identity()["provider"] == "dummy"


def test_custom_identity_carries_spec_and_dim():
    # The spec is folded into identity() so the embedder-migration guard can tell two
    # different custom embedders apart even when they report the same provider/model.
    from canongraph.embed import make_embedder
    ident = make_embedder("tests.test_embedder:DummyEmbedder").identity()
    assert ident["spec"] == "tests.test_embedder:DummyEmbedder"
    assert ident["dim"] == 4


def _profile_with_recorded_embedder(tmp_path, monkeypatch, identity):
    """An isolated profile whose profile.json already records `identity`, without building a graph
    — the shape a prior run under that embedder leaves behind."""
    import canongraph.server as S
    from canongraph import profile as P
    monkeypatch.setenv("CANONGRAPH_HOME", str(tmp_path / "cg"))
    for v in ("CG_TOPOLOGY", "CG_DATA_DIR", "CG_BACKEND", "CANONGRAPH_PROFILE"):
        monkeypatch.delenv(v, raising=False)
    P.create_profile("work"); P.set_active_profile("work")
    P.write_embedder_meta(P.profile_dir("work"), identity)
    S._reset_backend()
    return S


def test_same_dimension_model_swap_is_refused(tmp_path, monkeypatch):
    """A DIFFERENT MODEL AT THE SAME DIMENSION is the dangerous swap, precisely because nothing
    downstream complains about it.

    Two 384-dim models produce vectors of the identical shape and completely unrelated meaning. A
    dim-only guard waves the swap through; the store's `_meta` dim guard agrees; the chunk text is
    unchanged so the projection's diff finds NOTHING to re-embed and discards the new vectors. From
    then on queries are embedded by model B and ranked against a corpus embedded by model A —
    silent, unbounded retrieval degradation with no error and no prompt to migrate. Refusing at
    open, with the `embeddings migrate` hint, is the only place this is visible."""
    import pytest
    from canongraph.embed import make_embedder
    recorded = make_embedder("tests.test_embedder:DummyEmbedder").identity()
    S = _profile_with_recorded_embedder(tmp_path, monkeypatch, recorded)
    monkeypatch.setenv("CG_EMBEDDER", "tests.test_embedder:OtherDummyEmbedder")
    S._reset_backend()
    try:
        with pytest.raises(Exception) as ei:
            S._backend()
        msg = str(ei.value)
        assert "embeddings migrate" in msg
        assert "dummy-4-other" in msg and "dummy-4" in msg   # names BOTH sides, not just the dim
    finally:
        S._reset_backend()


def test_a_package_version_bump_alone_does_not_refuse_the_profile(tmp_path, monkeypatch):
    """The counterweight. `version` is the embedding LIBRARY's package version, not the model's
    identity, so folding it into the guard would turn a routine `pip install -U` into a profile
    that refuses to open and demands a full re-embed. Provider/model/spec/dim decide the vector
    space; the package version does not."""
    from canongraph.embed import make_embedder
    recorded = dict(make_embedder("tests.test_embedder:DummyEmbedder").identity(),
                    version="0.0.1-ancient")
    S = _profile_with_recorded_embedder(tmp_path, monkeypatch, recorded)
    monkeypatch.setenv("CG_EMBEDDER", "tests.test_embedder:DummyEmbedder")
    S._reset_backend()
    try:
        log, graph = S._backend()          # opens without complaint
        log.close(); graph.close()
    finally:
        S._reset_backend()


def test_custom_identity_string_synthesized():
    from canongraph.embed import make_embedder
    e = make_embedder("tests.test_embedder:DummyEmbedder")
    assert e.identity_string() == "dummy:dummy-4:0:4"


def test_custom_spec_bad_module():
    from canongraph.embed import make_embedder
    with pytest.raises(RuntimeError) as ei:
        make_embedder("no.such.module:Thing")
    assert "no.such.module" in str(ei.value)


def test_custom_spec_bad_attr():
    from canongraph.embed import make_embedder
    with pytest.raises(RuntimeError) as ei:
        make_embedder("tests.test_embedder:Nope")
    assert "Nope" in str(ei.value)


def test_custom_spec_missing_interface():
    from canongraph.embed import make_embedder
    with pytest.raises(TypeError) as ei:
        make_embedder("tests.test_embedder:NotAnEmbedder")
    assert ".embed()" in str(ei.value)


def test_custom_spec_malformed():
    from canongraph.embed import make_embedder
    with pytest.raises(ValueError):
        make_embedder("not-a-spec:")
