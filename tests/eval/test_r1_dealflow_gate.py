"""r1 gate on the deal-flow sample (50 rendered documents, no model): the family knobs must not change
what `search` returns for a corpus whose documents are single-version, and recall@1/5/10 over the
dealflow questions (gold = the cited files that are in the sample) must not drop.

Run: PYTHONPATH=$PWD python -m pytest -p no:cacheprovider -q -s tests/eval/test_r1_dealflow_gate.py
"""
import glob
import os
import shutil

import pytest
import yaml

import canongraph.server as S

HERE = os.path.dirname(os.path.abspath(__file__))
SAMPLE = os.path.join(HERE, "dealflow", "sample")
QUESTIONS = os.path.join(HERE, "dealflow", "questions.yaml")
KNOBS = ("CG_SEARCH_ARM_FAMILY_CAP", "CG_SEARCH_FAMILY_CAP", "CG_SEARCH_FAMILY_SAME_TEXT")


@pytest.fixture(scope="module")
def corpus(tmp_path_factory):
    from canongraph import profile as P
    tmp = str(tmp_path_factory.mktemp("r1dealflow"))
    mp = pytest.MonkeyPatch()
    mp.setenv("CANONGRAPH_HOME", os.path.join(tmp, "home"))
    for var in ("CG_TOPOLOGY", "CG_DATA_DIR", "CG_BACKEND", "CANONGRAPH_PROFILE") + KNOBS:
        mp.delenv(var, raising=False)
    stage = os.path.join(tmp, "stage")
    os.makedirs(stage)
    mp.setenv("CG_INGEST_ROOTS", os.path.realpath(stage))
    mp.setenv("CG_EMBEDDER", "model2vec")
    mp.setenv("CG_RERANK_DEFAULT", "off")
    mp.setenv("CG_SPOTTER", "off")
    mp.setenv("CG_CONDUCTOR", "off")
    P.create_profile("rm", topology_src="topologies/universal.yaml")
    P.set_active_profile("rm")
    S._reset_backend()
    files = sorted(p for p in glob.glob(os.path.join(SAMPLE, "**", "*"), recursive=True)
                   if os.path.isfile(p) and f"{os.sep}_text{os.sep}" not in p)
    for p in files:
        dst = os.path.join(stage, os.path.basename(p))
        shutil.copy(p, dst)
        S.ingest_file(dst)
    from canongraph.doclayer import fold as DL
    DL.layer(S._store())
    try:
        yield {os.path.basename(p) for p in files}
    finally:
        S._reset_backend()
        mp.undo()


def _questions(have):
    out = []
    for q in yaml.safe_load(open(QUESTIONS)):
        gold = {os.path.basename(c["file"]) for c in q.get("citations") or []} & have
        if gold:
            out.append((q["question"], gold))
    return out


def _run(qs, monkeypatch, env):
    for k in KNOBS:
        monkeypatch.setenv(k, (env or {}).get(k, "0"))
    lists, hits = [], {1: 0, 5: 0, 10: 0}
    for text, gold in qs:
        r = S.search(text, top_k=10)
        srcs = [os.path.basename(p.get("source") or p.get("doc_id") or "") for p in r["passages"]]
        lists.append([(p["chunk_id"], p["score"]) for p in r["passages"]])
        first = next((i for i, s in enumerate(srcs, 1) if s in gold), None)
        for k in hits:
            if first is not None and first <= k:
                hits[k] += 1
    return lists, hits


def test_dealflow_sample_is_unchanged_and_recall_holds(corpus, monkeypatch):
    qs = _questions(corpus)
    assert len(qs) >= 20
    from canongraph import diversify as D
    fam_docs = 0
    lk = D.family_lookup(S._store())
    if lk is not None:
        fam_docs = sum(1 for d in S._store().query("SELECT doc_id FROM document") if lk(d["doc_id"]))
    off_lists, off = _run(qs, monkeypatch, None)
    on_lists, on = _run(qs, monkeypatch, {"CG_SEARCH_ARM_FAMILY_CAP": str(D.DEFAULT_ARM_FAMILY_CAP),
                                          "CG_SEARCH_FAMILY_CAP": str(D.DEFAULT_FAMILY_CAP),
                                          "CG_SEARCH_FAMILY_SAME_TEXT": str(D.DEFAULT_SAME_TEXT)})
    same = sum(1 for a, b in zip(off_lists, on_lists) if a == b)
    print(f"\ndealflow sample: {len(qs)} questions; documents in a family: {fam_docs}; "
          f"recall@1/5/10 off {off[1]}/{off[5]}/{off[10]} on {on[1]}/{on[5]}/{on[10]} "
          f"(of {len(qs)}); identical result lists {same}/{len(qs)}")
    assert on[1] >= off[1] and on[5] >= off[5] and on[10] >= off[10]
    if fam_docs == 0:
        assert on_lists == off_lists


def test_questions_without_a_family_document_in_the_answer_are_identical(corpus, monkeypatch):
    from canongraph import diversify as D
    lk = D.family_lookup(S._store())
    assert lk is not None
    qs = _questions(corpus)
    off_lists, _ = _run(qs, monkeypatch, None)
    on_lists, _ = _run(qs, monkeypatch, {"CG_SEARCH_ARM_FAMILY_CAP": str(D.DEFAULT_ARM_FAMILY_CAP),
                                         "CG_SEARCH_FAMILY_CAP": str(D.DEFAULT_FAMILY_CAP),
                                         "CG_SEARCH_FAMILY_SAME_TEXT": str(D.DEFAULT_SAME_TEXT)})
    doc_of = {r["chunk_id"]: r["doc_id"] for r in S._store().query(
        "SELECT chunk_id, doc_id FROM document_chunk")}
    clean = [i for i, ls in enumerate(off_lists)
             if not any(lk(doc_of.get(c)) for c, _s in ls)]
    print(f"\nquestions with no family document in the top 10: {len(clean)}/{len(qs)}; "
          f"identical: {sum(1 for i in clean if off_lists[i] == on_lists[i])}/{len(clean)}")

    # A question whose answer holds no family document can still differ by a passage or two: the
    # family cap in the ARM frees pool slots that another document's passage then takes (a measured
    # 10 of 11 here are identical; the eleventh swaps one non-family passage for another).
    same = sum(1 for i in clean if off_lists[i] == on_lists[i])
    assert same == len(clean)        # the arm cap is off by default: only answer-side steps run
    # without the arm cap only the answer-side steps run, and they cannot touch such a list
    nz_lists, _ = _run(qs, monkeypatch, {"CG_SEARCH_ARM_FAMILY_CAP": "0",
                                         "CG_SEARCH_FAMILY_CAP": str(D.DEFAULT_FAMILY_CAP),
                                         "CG_SEARCH_FAMILY_SAME_TEXT": str(D.DEFAULT_SAME_TEXT)})
    assert all(off_lists[i] == nz_lists[i] for i in clean)


def test_share_of_evaluation_questions_that_switch_the_family_steps_off():
    from canongraph import diversify as D
    from tests.eval import corpus as C
    deal = [q["question"] for q in yaml.safe_load(open(QUESTIONS))]
    office = [q["query"] for q in C.SEARCH_QUERIES] + [q["question"] for q in C.TTA_QUESTIONS]
    for name, qs in (("deal-flow", deal), ("office corpus", office)):
        off = sum(1 for q in qs if D.pins_a_version(q))
        print(f"\n{name}: {off}/{len(qs)} questions switch the family steps off")
        assert off <= len(qs) // 2
    from canongraph.doclayer import rank as R
    from canongraph.docdates import rank as DR
    old = [q for q in deal if R.looks_back(q) or R._VERSION.search(q) or DR.query_is_dated(q)]
    print(f"\ndeal-flow with the round 1 rule: {len(old)}/{len(deal)}")
