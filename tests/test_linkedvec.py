"""cg109: the vector arm in linked projects. Invented projects only; real (offline) embedder."""
import json
import os
import shutil

import pytest

from canongraph import cards as C, linkedvec as LV
from tests import linkedvec_fixture as F

PARA = [(f, qb) for f, _t, _qa, qb in F.LINKED if qb]
VERB = [(f, qa) for f, _t, qa, _qb in F.LINKED if qa]


@pytest.fixture()
def world(tmp_path, monkeypatch):
    srv = F.build(tmp_path, monkeypatch)
    yield srv
    srv._reset_backend()


@pytest.fixture(autouse=True)
def _env(monkeypatch):
    for v in ("CG_LINKED_VECTOR", "CG_LINKED_VECTOR_MAX", "CG_LINKED_RERANK"):
        monkeypatch.delenv(v, raising=False)


def _lines(out):
    return [ln for ln in out.splitlines() if ln.strip().startswith("[addon ·")]


def _found(world, q, src):
    from canongraph import slim
    return any(f"[addon · {src}]" in ln for ln in _lines(slim.search(q, fresh=True)))


def _count(world, pairs):
    return sum(_found(world, q, f) for f, q in pairs)


def _paraphrase_counts(monkeypatch, rerank):
    """(own-words found, paraphrased found) with the vector arm off, then on."""
    monkeypatch.setenv("CG_LINKED_RERANK", "on" if rerank else "off")
    monkeypatch.setenv("CG_LINKED_VECTOR", "off")
    before = _count(None, VERB), _count(None, PARA)
    monkeypatch.setenv("CG_LINKED_VECTOR", "on")
    after = _count(None, VERB), _count(None, PARA)
    return before, after


def test_the_vector_arm_alone_reaches_paraphrased_questions(world, monkeypatch):
    """Needs no model beyond the embedder, so it runs everywhere (CI has no reranker weights).
    Measured 6 -> 9 of 20 with the rerank off; a dead vector arm gives 0 gain."""
    (before_v, before_p), (after_v, after_p) = _paraphrase_counts(monkeypatch, rerank=False)
    assert before_v == after_v == len(VERB)               # own-words questions: no loss
    assert after_p >= before_p + 2 and after_p >= 8


def test_the_reranker_lifts_paraphrased_questions_further(world, monkeypatch):
    """The cross-encoder is a separate download: on a machine without its weights the rerank is a
    no-op (`_rerank` returns the fused order), so this gain is only asserted where it can happen.
    The same check the product uses (`_cross_encoder()` is None when no backend loads)."""
    if world._cross_encoder() is None:
        pytest.skip("cross-encoder weights not available locally")
    (before_v, before_p), (after_v, after_p) = _paraphrase_counts(monkeypatch, rerank=True)
    assert before_v == after_v == len(VERB)
    assert after_p >= before_p + 5 and after_p >= 14      # measured 6 -> 16 of 20


def test_home_results_are_unchanged(world, monkeypatch):
    def run():
        return [[p["chunk_id"] for p in world.search(q, top_k=5)["passages"]] for q in F.HOME_QS]
    monkeypatch.setenv("CG_LINKED_VECTOR", "off")
    off = run()
    monkeypatch.setenv("CG_LINKED_VECTOR", "on")
    assert run() == off and all(off)


def test_the_vector_arm_runs_and_borrowed_passages_are_labelled(world):
    vec = world._question_vec(PARA[0][1])
    out = world._search_keyword_cross(PARA[0][1], 2, ["addon"], vec=vec)
    assert out["search_mode"] == "hybrid" and out["profiles"] == ["addon"]
    assert len(out["passages"]) <= 2 and all(p["profile"] == "addon" for p in out["passages"])
    assert out["passages"][0]["source"] == PARA[0][0]


def test_without_a_vector_the_keyword_path_is_unchanged(world):
    out = world._search_keyword_cross("stamping line Ostrava", 2, ["addon"])
    assert out["search_mode"] == "keyword"
    assert world.search("Ostrava", profile="addon")["search_mode"] == "keyword"   # the public tool too


def test_slim_reply_keeps_its_caps(world):
    from canongraph import slim
    out = slim.search(PARA[3][1], fresh=True)
    assert len(_lines(out)) <= C.PASSAGES_EACH
    assert "other memory addon" in out


def test_off_switch_and_project_cap(world, monkeypatch):
    vec = world._question_vec(PARA[0][1])
    monkeypatch.setenv("CG_LINKED_VECTOR", "off")
    assert world._search_keyword_cross(PARA[0][1], 2, ["addon"], vec=vec)["search_mode"] == "keyword"
    monkeypatch.setenv("CG_LINKED_VECTOR", "on")
    monkeypatch.setenv("CG_LINKED_VECTOR_MAX", "0")
    assert world._search_keyword_cross(PARA[0][1], 2, ["addon"], vec=vec)["search_mode"] == "keyword"
    monkeypatch.setenv("CG_LINKED_VECTOR_MAX", "1")
    assert world._search_keyword_cross(PARA[0][1], 2, ["addon"], vec=vec)["search_mode"] == "hybrid"
    assert LV.enabled() and LV.max_projects() == 1


def test_a_missing_index_falls_back_to_keyword(world):
    from canongraph.profile import resolve_read_profile
    path = os.path.join(resolve_read_profile("addon").data_dir, LV.VEC_FILE)
    moved = path + ".away"
    shutil.move(path, moved)
    try:
        vec = world._question_vec("Which factory is closing a pressing operation?")
        out = world._search_keyword_cross("stamping line Ostrava", 2, ["addon"], vec=vec)
        assert out["search_mode"] == "keyword" and out["passages"]
    finally:
        shutil.move(moved, path)


def test_a_different_model_or_dimension_is_not_searched(world):
    me = world._embedder().identity()
    vec = world._question_vec("What did the audit find?")
    from canongraph.profile import resolve_read_profile
    r = resolve_read_profile("addon")
    assert LV.search(r.data_dir, me, me, vec, 5)                            # same space: works
    assert LV.search(r.data_dir, dict(me, model="another-model"), me, vec, 5) is None
    assert LV.search(r.data_dir, dict(me, dim=me["dim"] + 1), me, vec, 5) is None
    assert LV.search(r.data_dir, None, me, vec, 5) is None                  # nothing recorded
    assert LV.search(r.data_dir, me, me, vec[:-1], 5) is None               # stored dim differs
    assert LV.search(r.data_dir + "-nowhere", me, me, vec, 5) is None


def test_a_forgotten_passage_never_comes_back(tmp_path, monkeypatch):
    srv = F.build(tmp_path, monkeypatch)
    try:
        q, doc = PARA[0][1], PARA[0][0]
        vec = srv._question_vec(q)
        from canongraph.profile import resolve_read_profile
        r = resolve_read_profile("addon")
        before = LV.search(r.data_dir, srv._embedder().identity(), srv._embedder().identity(), vec, 20)
        assert srv._search_keyword_cross(q, 2, ["addon"], vec=vec)["passages"][0]["source"] == doc
        srv.redact(F.LINKED[0][0], profile="addon")
        # even when a lagging vector store still names the forgotten chunk, the log decides
        real = LV.search
        monkeypatch.setattr(LV, "search", lambda *a, **k: before)
        out = srv._search_keyword_cross(q, 5, ["addon"], vec=vec)
        assert all(p["source"] != doc for p in out["passages"])
        assert "Calder" not in json.dumps(out["passages"])
        monkeypatch.setattr(LV, "search", real)
        again = srv._search_keyword_cross(q, 5, ["addon"], vec=vec)
        assert "Calder" not in json.dumps(again["passages"])
    finally:
        srv._reset_backend()
