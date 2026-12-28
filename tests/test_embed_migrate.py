"""Switching a memory's embedder (canongraph/embed_migrate.py), and the document/query split at the
two call sites that matter: the Projector embeds DOCUMENTS (framed with title > heading path), and
`search` embeds the QUERY.

All on fake embedders — no model weights — through the real embedded server path.
"""
import pytest
from starlette.testclient import TestClient

import canongraph.embed_migrate as EM
import canongraph.server as S

CALLS = {"documents": [], "query": []}


class _Base:
    dim = 4
    tag = "d4"

    def _vec(self, t):
        h = sum(map(ord, t))
        return [float(h % 13) + 1.0, float(h % 7) + 1.0, float(len(t) % 5) + 1.0, 1.0] + \
            [0.5] * (self.dim - 4)

    def embed(self, texts):
        return [self._vec(t) for t in texts]

    def identity(self):
        return {"provider": "fake", "model": self.tag, "dim": self.dim}


class Dim4(_Base):
    """Symmetric fake that records what each side is asked to embed."""
    contextualize_documents = True

    def embed_documents(self, texts):
        CALLS["documents"].extend(texts)
        return self.embed(texts)

    def embed_query(self, texts):
        CALLS["query"].extend(texts)
        return self.embed(texts)


class Dim8(_Base):
    dim = 8
    tag = "d8"


class Broken(_Base):
    dim = 6
    tag = "broken"

    def embed(self, texts):
        raise RuntimeError("model exploded")


@pytest.fixture()
def mem(tmp_path, monkeypatch):
    monkeypatch.setenv("CANONGRAPH_HOME", str(tmp_path / "cg"))
    for v in ("CG_TOPOLOGY", "CG_DATA_DIR", "CG_BACKEND", "CANONGRAPH_PROFILE", "CG_READ_ONLY",
              "CANONGRAPH_LOCK_MEMORIES", "CG_AUTH_TOKEN", "CG_TOKENS", "CG_DEFAULT_EMBEDDER"):
        monkeypatch.delenv(v, raising=False)
    monkeypatch.setenv("CG_EMBEDDER", "tests.test_embed_migrate:Dim4")
    from canongraph import profile as P
    P.create_profile("mig")
    P.set_active_profile("mig")
    S._reset_backend()
    EM._reset_for_tests()
    CALLS["documents"].clear()
    CALLS["query"].clear()
    yield P
    S._reset_backend()
    EM._reset_for_tests()


# ── the two call sites ─────────────────────────────────────────────────────────────────────────

def test_documents_are_embedded_with_their_title_and_queries_as_queries(mem):
    """DELIBERATE-BREAK (applied, failed, restored): reverting search to `_embedder().embed(...)`
    left CALLS['query'] empty and failed the last assertion."""
    S.ingest_document("gx", "Either party may end this agreement with ninety days notice.",
                      source="Globex supply agreement.pdf")
    embedded = CALLS["documents"]
    assert embedded and embedded[0].startswith("Globex supply agreement\n\n")
    # The STORED chunk — what search returns and citations slice — carries no framing.
    rows = S._store().document_chunks(S._store().document_versions("gx")[-1]["document_version_id"])
    assert not rows[0]["text"].startswith("Globex")
    S.search("notice period for the Globex deal")
    assert CALLS["query"] == ["notice period for the Globex deal"]


def test_embed_cache_keys_include_the_framing_but_purge_by_raw_chunk(tmp_path):
    from canongraph.embed_cache import EmbedCache
    from canongraph.embed import render_with_context
    cache = EmbedCache(str(tmp_path / "c.sqlite"), "id")
    seen = []

    def fn(texts):
        seen.extend(texts)
        return [[1.0] for _ in texts]

    cache.embed_cached(["body"], fn, contexts=["Title A"], render=render_with_context)
    cache.embed_cached(["body"], fn, contexts=["Title B"], render=render_with_context)
    cache.embed_cached(["body"], fn)                                  # unframed: its own key
    assert seen == ["Title A\n\nbody", "Title B\n\nbody", "body"]
    cache.embed_cached(["body"], fn, contexts=["Title A"], render=render_with_context)
    assert len(seen) == 3                                             # cache hit
    # An empty context is the PRE-EXISTING key, so no already-cached vector is invalidated.
    assert cache._key("body", "") == cache._key("body")
    assert cache.purge(["body"]) == 3                                 # redaction finds all three


# ── which embedder a memory opens with ─────────────────────────────────────────────────────────

def test_preferred_name_follows_the_recorded_bundled_embedder(tmp_path, monkeypatch):
    """DELIBERATE-BREAK (applied, failed, restored): returning None for provider 'onnx' in
    embedder_name_for failed the first assertion."""
    from canongraph import profile as P
    monkeypatch.setenv("CANONGRAPH_HOME", str(tmp_path / "cg"))
    monkeypatch.delenv("CG_EMBEDDER", raising=False)
    monkeypatch.delenv("CG_DEFAULT_EMBEDDER", raising=False)
    P.create_profile("follow")
    root = P.resolve_read_profile("follow").root
    P.write_embedder_meta(root, {"provider": "onnx", "model": "BAAI/bge-small-en-v1.5",
                                 "dim": 384})
    assert EM.preferred_name(root) == "onnx:bge-small-en-v1.5"
    P.write_embedder_meta(root, {"provider": "model2vec", "model": "minishlab/potion-base-8M",
                                 "dim": 256})
    assert EM.preferred_name(root) == "model2vec"
    # A CUSTOM identity is never imported from profile.json: that would be code execution by
    # configuration file.
    P.write_embedder_meta(root, {"provider": "fake", "model": "x", "dim": 4,
                                 "spec": "evil.module:Thing"})
    assert EM.preferred_name(root) is None
    # CG_EMBEDDER always wins.
    monkeypatch.setenv("CG_EMBEDDER", "model2vec")
    assert EM.preferred_name(root) is None


def test_a_new_memory_takes_cg_default_embedder(tmp_path, monkeypatch):
    monkeypatch.delenv("CG_EMBEDDER", raising=False)
    monkeypatch.setenv("CG_DEFAULT_EMBEDDER", "onnx:arctic-embed-xs")
    assert EM.preferred_name(str(tmp_path)) == "onnx:arctic-embed-xs"    # nothing recorded
    assert EM.preferred_name(lambda: (_ for _ in ()).throw(RuntimeError())) == \
        "onnx:arctic-embed-xs"                                            # unresolvable


# ── the in-engine migration ────────────────────────────────────────────────────────────────────

def test_migration_reembeds_records_and_swaps_the_live_engine(mem):
    """DELIBERATE-BREAK (applied, failed, restored): skipping `_swap_engine_embedder` left the
    live engine on the dim-4 embedder (queries would be embedded by the OLD model against a
    dim-8 index) and failed the `S._embedder().dim == 8` assertion."""
    for i in range(3):
        S.ingest_document(f"d{i}", f"Document number {i} talks about topic {i}. " * 5)
    root = S._resolved().root
    status = EM.start_migration("tests.test_embed_migrate:Dim8", wait=True)
    assert status["state"] == "done", status.get("error")
    assert status["total"] and status["done"] >= status["total"]
    assert mem.read_embedder_meta(root)["dim"] == 8
    assert mem.read_migration(root)["status"] == "committed"
    assert S._embedder().dim == 8
    res = S.search("topic 1")
    assert res["passages"], res


def test_a_failed_migration_leaves_the_marker_and_the_old_record(mem):
    S.ingest_document("d", "Some text worth indexing. " * 4)
    root = S._resolved().root
    before = mem.read_embedder_meta(root)
    status = EM.start_migration("tests.test_embed_migrate:Broken", wait=True)
    assert status["state"] == "failed" and "model exploded" in status["error"]
    assert mem.read_embedder_meta(root) == before
    assert mem.read_migration(root)["status"] == "migrating"


def test_rest_routes_start_and_report(mem):
    client = TestClient(S.build_rest_app())
    assert client.get("/v1/embeddings/migrate/status").json()["state"] == "idle"
    r = client.post("/v1/embeddings/migrate", json={"to": "tests.test_embed_migrate:Dim8"})
    assert r.status_code == 202, r.text
    if EM._THREAD is not None:
        EM._THREAD.join(timeout=30)
    assert client.get("/v1/embeddings/migrate/status").json()["state"] == "done"


def test_rest_start_is_memory_admin_gated(mem, monkeypatch):
    monkeypatch.setenv("CANONGRAPH_LOCK_MEMORIES", "1")
    client = TestClient(S.build_rest_app())
    r = client.post("/v1/embeddings/migrate", json={"to": "tests.test_embed_migrate:Dim8"})
    assert r.status_code == 403
    assert EM.migration_status()["state"] == "idle"
