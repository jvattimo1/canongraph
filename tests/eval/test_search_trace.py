"""scripts/eval/search_trace.py on the invented project of tests/eval/connect/gen.py.

The trace must put every query in exactly one class, agree with a plain search about what was
found, leave the engine's functions as it found them, write nothing into the project and print
numbers and fixed labels only.
Run: PYTHONPATH=$PWD python -m pytest -p no:cacheprovider -q -s tests/eval/test_search_trace.py
"""
import json
import os
import sys

import pytest

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.join(REPO, "scripts", "eval"))

import real_check as rc  # noqa: E402
import search_trace as tr  # noqa: E402
from tests.eval.connect import gen  # noqa: E402

ENV_KEYS = ["CANONGRAPH_HOME", "CG_BACKEND", "CG_DATA_DIR", "CG_TOPOLOGY", "CG_INGEST_ROOTS",
            "CG_EXTRACTION_MODE", "CG_SPOTTER", "CG_TOKENS", "CG_AUTH_TOKEN", "CANONGRAPH_PROFILE",
            "CG_READ_ONLY", "CG_QUESTION_LOG", "CG_USAGE_LOG"]
SIZE = 24


@pytest.fixture(scope="module")
def project(tmp_path_factory):
    tmp = str(tmp_path_factory.mktemp("searchtrace"))
    mp = pytest.MonkeyPatch()
    for k in ENV_KEYS:
        mp.setenv(k, "")
        mp.delenv(k)
    room = os.path.join(tmp, "room")
    truth = gen.build(room, SIZE, gen.DEFAULT_SEED, gen.DEFAULT_VARIANT_RATE)
    mp.setenv("CANONGRAPH_HOME", os.path.join(tmp, "home"))
    mp.setenv("CG_BACKEND", "embedded")
    mp.setenv("CG_DATA_DIR", os.path.join(tmp, "data"))
    mp.setenv("CG_TOPOLOGY", "topologies/universal.yaml")
    mp.setenv("CG_INGEST_ROOTS", tmp)
    mp.setenv("CG_EXTRACTION_MODE", "inline")
    cwd = os.getcwd()
    os.chdir(REPO)
    import canongraph.server as S
    S._reset_backend()
    for d in truth["docs"]:
        S.ingest_file(os.path.join(room, d["file"]))
    S._reset_backend()
    rc.settle()
    try:
        yield {"truth": truth, "tmp": tmp}
    finally:
        S._reset_backend()
        os.chdir(cwd)
        mp.undo()


@pytest.fixture(scope="module")
def traced(project):
    res = tr.run_trace(n=60, seed=7)
    print("\n" + tr.render(res))
    return res


def test_every_query_lands_in_exactly_one_class(traced):
    for qk in ("passage_query", "title_query"):
        a = traced[qk]["all"]
        assert a["n"] > 0
        for target in tr.TARGETS:
            for cut in ("cut_5", "cut_10"):
                assert sum(a[target][cut]["classes"].values()) == a["n"]
            for s in tr.STAGES:
                assert sum(a[target]["place"][s].values()) == a["n"]
            assert sum(a[target]["arms"].values()) == a["n"]
        # a family holds its document, so it is found at least as often
        assert a["family"]["cut_10"]["classes"]["found"] >= a["document"]["cut_10"]["classes"]["found"]
        parts = sum(g["n"] for g in traced[qk]["by_length"].values())
        assert parts == a["n"]


def test_found_agrees_with_the_plain_check(project, traced):
    """The watched search is the same search: the found counts equal real_check's own."""
    import canongraph.server as S
    try:
        P = rc.Project(S)
        raw = rc.run_searches(P, rc.choose_sample(P.docs, P.chunks_of, 60, 7), [])
    finally:
        S._reset_backend()
    a = traced["passage_query"]["all"]
    assert a["n"] == len(raw["passage"])
    assert a["document"]["cut_10"]["classes"]["found"] == sum(1 for r in raw["passage"] if 0 < r["r_doc"] <= 10)
    assert a["document"]["cut_5"]["classes"]["found"] == sum(1 for r in raw["passage"] if 0 < r["r_doc"] <= 5)
    assert a["family"]["cut_10"]["classes"]["found"] == sum(1 for r in raw["passage"] if 0 < r["r_fam"] <= 10)
    assert traced["title_query"]["all"]["n"] == len(raw["title"])


def test_numbers_only_and_nothing_written(project, traced):
    tr.scrub(traced)
    text = json.dumps(traced)
    assert "/Users/" not in text and "/tmp" not in text and "/var" not in text
    assert traced["project_unchanged"] is True
    for d in project["truth"]["docs"]:
        assert d["file"] not in text


def test_the_watch_puts_the_engine_back(project):
    import canongraph.server as S
    try:
        before = (S._rrf_fuse, S._rerank, type(S._store()).keyword_search, type(S._graph()).vector_search)
        with tr.Watch(S) as W:
            assert S._rrf_fuse is not before[0]
            got = W.search("contract renewal notice", top_k=5)
            assert got["final"] and "fused" in got and "keyword_read" in got and "vector_read" in got
        after = (S._rrf_fuse, S._rerank, type(S._store()).keyword_search, type(S._graph()).vector_search)
        assert before == after
    finally:
        S._reset_backend()


def _p(**kw):
    p = {s: 0 for s in tr.STAGES}
    p.update(kw)
    return p


def test_classify_names_the_first_stage_that_lost_the_target():
    c = tr.classify
    assert c(_p(keyword_read=3, keyword_capped=3, fused=2, reranked=1, final=1), 10, True) == "found"
    assert c(_p(), 10, True) == "in_no_arm"
    assert c(_p(keyword_read=70), 10, True) == "lost_at_arm_cap"
    assert c(_p(graph=4, fused=30, reranked=25), 10, True) == "rerank_did_not_promote"
    assert c(_p(vector_read=50, vector_capped=50), 10, True) == "lost_at_fusion"
    assert c(_p(keyword_read=2, keyword_capped=2, fused=3, reranked=22, final=0), 10, True) == "rerank_demoted"
    assert c(_p(keyword_read=2, keyword_capped=2, fused=3, reranked=4, final=12), 10, True) == "lost_after_rerank"
    assert c(_p(keyword_read=2, keyword_capped=2, fused=8, reranked=7, final=7), 5, True) == "rerank_did_not_promote"
    # no cross-encoder: the fused order is the ranking
    assert c(_p(keyword_read=2, keyword_capped=2, fused=3, final=0), 10, False) == "lost_after_rerank"
    assert c(_p(keyword_read=20, keyword_capped=20, fused=14, final=0), 10, False) == "lost_at_fusion"


def test_scrub_refuses_text_and_lists():
    with pytest.raises(rc.ScrubError):
        tr.scrub({"n": "a file name.pdf"})
    with pytest.raises(rc.ScrubError):
        tr.scrub({"some document": 1})
    with pytest.raises(rc.ScrubError):
        tr.scrub({"n": [1]})
    assert tr.scrub({"n": 3, "check": "search_trace_v1"})
