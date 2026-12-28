"""real_check on a small invented project with several versions of some documents, so the
family-aware figures, the sibling / latest-version share, the miss breakdown and the phase
timing are exercised (round 2). Run:
    PYTHONPATH=$PWD python -m pytest -p no:cacheprovider -q -s tests/eval/test_real_check_families.py
"""
import json
import os
import sys

import pytest

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.join(REPO, "scripts", "eval"))

import real_check as rc  # noqa: E402
from tests.eval.connect import gen  # noqa: E402

ENV_KEYS = ["CANONGRAPH_HOME", "CG_BACKEND", "CG_DATA_DIR", "CG_TOPOLOGY", "CG_INGEST_ROOTS",
            "CG_EXTRACTION_MODE", "CG_SPOTTER", "CG_TOKENS", "CG_AUTH_TOKEN", "CANONGRAPH_PROFILE",
            "CG_READ_ONLY", "CG_QUESTION_LOG", "CG_USAGE_LOG"]


@pytest.fixture(scope="module")
def fam_project(tmp_path_factory):
    tmp = str(tmp_path_factory.mktemp("realcheckfam"))
    mp = pytest.MonkeyPatch()
    for k in ENV_KEYS:
        mp.setenv(k, "")
        mp.delenv(k)
    base = os.path.join(tmp, "base")
    truth = gen.build(base, 60, gen.DEFAULT_SEED, gen.DEFAULT_VARIANT_RATE)
    room = os.path.join(tmp, "room")
    os.makedirs(room)
    files = []
    days = ["twenty", "twenty-five", "thirty-five", "forty", "forty-five", "fifty", "fifty-five",
            "sixty", "sixty-five", "seventy", "seventy-five", "eighty"]
    # versions of one agreement: several documents each in a family of 12, of 5, and of 2-3, with
    # a small edit between versions (one clause word and one appended revision line); then
    # single-version contracts (no family) and a few one-passage notes
    plan = [(0, 12), (1, 5)] + [(i, 3 if i < 6 else 2) for i in range(2, 8)] + \
           [(i, 1) for i in range(8, 14)]
    for i, nver in plan:
        ct = truth["contracts"][i]
        with open(os.path.join(base, truth["contract_file"][ct["id"]]), encoding="utf-8") as fh:
            text = fh.read()
        if nver == 1:
            names = [(f"Services Agreement {ct['id']}.md", text)]
        else:
            names = []
            for n in range(1, nver + 1):
                body = text.replace("thirty days", days[n - 1] + " days", 1) \
                           .replace("reasonable skill and care",
                                    "reasonable skill and care" if n < 3 else "due skill and diligence")
                if n > 1:
                    body += f"\nRevision {n}: the schedule of fees was reissued.\n"
                names.append((f"Services Agreement {ct['id']} v{n}.md", body))
        for name, body in names:
            with open(os.path.join(room, name), "w", encoding="utf-8") as fh:
                fh.write(body)
            files.append(name)
    for k, line in enumerate(("Larch site access code was reset on Monday.",
                              "Sorrel vendor invoice 4471 is queried by finance.",
                              "Birch loading dock closes early on Fridays.")):
        name = f"Note {k + 1}.md"
        with open(os.path.join(room, name), "w", encoding="utf-8") as fh:
            fh.write(line + "\n")
        files.append(name)
    for d in truth["docs"]:
        if d["kind"] in ("meeting", "distractor") and len(files) < 64:
            with open(os.path.join(base, d["file"]), encoding="utf-8") as src, \
                    open(os.path.join(room, d["file"]), "w", encoding="utf-8") as dst:
                dst.write(src.read())
            files.append(d["file"])
    data = os.path.join(tmp, "data")
    mp.setenv("CANONGRAPH_HOME", os.path.join(tmp, "home"))
    mp.setenv("CG_BACKEND", "embedded")
    mp.setenv("CG_DATA_DIR", data)
    mp.setenv("CG_TOPOLOGY", "topologies/universal.yaml")
    mp.setenv("CG_INGEST_ROOTS", tmp)
    mp.setenv("CG_EXTRACTION_MODE", "inline")
    cwd = os.getcwd()
    os.chdir(REPO)
    import canongraph.server as S
    S._reset_backend()
    for f in files:
        S.ingest_file(os.path.join(room, f))
    S._reset_backend()
    rc.settle()
    try:
        yield {"data": data, "files": files}
    finally:
        S._reset_backend()
        os.chdir(cwd)
        mp.undo()


@pytest.fixture(scope="module")
def res(fam_project):
    r = rc.run_check(n=300, seed=11, subset_k=0)
    print("\n" + rc.render(r))
    print(json.dumps(r["retrieval"]["all"], indent=2, sort_keys=True))
    print(json.dumps(r["timing"], indent=2, sort_keys=True))
    return r


def test_family_figures_count_a_hit_on_another_version(res):
    rc.scrub(res)
    a = res["retrieval"]["all"]
    p = a["passage_query"]
    assert p["family_top1"] >= p["doc_top1"] and p["family_top5"] >= p["doc_top5"]
    assert p["family_top10"] >= p["doc_top10"]
    assert p["family_top1"] > p["doc_top1"], "versions of one document should take the first place"
    t = a["title_query"]
    assert t["family_top1"] >= t["doc_top1"]
    assert res["project_unchanged"] is True


def test_family_sizes_distinct_counts_and_latest_share(res):
    a = res["retrieval"]["all"]
    p = a["passage_query"]
    assert p["family_size_share"]["family_size_2_to_3"] > 0
    assert abs(sum(p["family_size_share"].values()) - 1.0) < 0.01
    assert 1 <= p["mean_distinct_families"] <= p["mean_distinct_documents"] <= 10
    assert p["mean_distinct_families"] < p["mean_distinct_documents"]
    assert p["sibling_first"] > 0 and 0 <= p["sibling_first_latest_share"] <= 1
    assert set(res["retrieval"]["by_family_size"]) <= set(rc.FAMILY_BANDS)
    big = res["retrieval"]["by_family_size"]["family_size_2_to_3"]
    assert big["passage_query"]["family_top1"] >= big["passage_query"]["doc_top1"]


def test_miss_breakdown_is_shares_of_the_misses(res):
    m = res["retrieval"]["all"]["passage_query"]["misses"]
    if m["n_passages"]:
        assert abs(m["chars_under_200"] + m["chars_200_to_800"] + m["chars_over_800"] - 1) < 0.01
    else:
        assert m["chars_under_200"] == m["chars_over_800"] == 0


def test_phase_timing_adds_up(res):
    tm = res["timing"]
    phases = {k: v for k, v in tm.items() if k.startswith("phase_")}
    assert {"phase_setup_open_s", "phase_idf_s", "phase_searches_s", "phase_family_reads_s",
            "phase_name_variants_s", "phase_other_s"} <= set(phases)
    assert all(v >= 0 for v in phases.values())
    assert abs(sum(phases.values()) - tm["run_seconds"]) < 1.0
    assert phases["phase_searches_s"] <= tm["run_seconds"]


# ── r1: the family-spread knobs, measured on this project (numbers only) ─────────────────────────

R1_CONFIGS = {
    "off": {"CG_SEARCH_ARM_FAMILY_CAP": "0", "CG_SEARCH_FAMILY_CAP": "0",
            "CG_SEARCH_FAMILY_SAME_TEXT": "0"},
    "default_0_0_1": {"CG_SEARCH_ARM_FAMILY_CAP": "0", "CG_SEARCH_FAMILY_CAP": "0",
                      "CG_SEARCH_FAMILY_SAME_TEXT": "1"},
    "experimental_0_2_1": {"CG_SEARCH_ARM_FAMILY_CAP": "0", "CG_SEARCH_FAMILY_CAP": "2",
                           "CG_SEARCH_FAMILY_SAME_TEXT": "1"},
}


def _line(name, a):
    p, t = a["passage_query"], a["title_query"]
    n, nt = a["n_passages"], a["n_titles"]

    def cnt(rate, den):
        return f"{round(rate * den)}/{den}"
    return (f"{name:15s} passage(n={n}) d@1/5/10 {cnt(p['doc_top1'], n)} {cnt(p['doc_top5'], n)} "
            f"{cnt(p['doc_top10'], n)} | f@1/5/10 {cnt(p['family_top1'], n)} "
            f"{cnt(p['family_top5'], n)} {cnt(p['family_top10'], n)} | p@10 "
            f"{cnt(p['passage_top10'], n)} | docs {p['mean_distinct_documents']} fams "
            f"{p['mean_distinct_families']} | sib-first {p['sibling_first']} latest "
            f"{round(p['sibling_first_latest_share'] * p['sibling_first'])}/{p['sibling_first']}"
            f"\n{'':15s} title(n={nt}) d@1/5/10 {cnt(t['doc_top1'], nt)} {cnt(t['doc_top5'], nt)} "
            f"{cnt(t['doc_top10'], nt)} | f@1/5/10 {cnt(t['family_top1'], nt)} "
            f"{cnt(t['family_top5'], nt)} {cnt(t['family_top10'], nt)} | docs "
            f"{t['mean_distinct_documents']} fams {t['mean_distinct_families']} | sib-first "
            f"{t['sibling_first']} latest "
            f"{round(t['sibling_first_latest_share'] * t['sibling_first'])}/{t['sibling_first']}")


def test_r1_family_knobs_table(fam_project, monkeypatch):
    rows = {}
    for name, env in R1_CONFIGS.items():
        for k, v in env.items():
            monkeypatch.setenv(k, v)
        r = rc.run_check(n=300, seed=11, subset_k=0)
        rows[name] = r["retrieval"]["all"]
        print("\n" + _line(name, rows[name]))
    off, same = rows["off"]["passage_query"], rows["default_0_0_1"]["passage_query"]
    assert off["mean_distinct_families"] <= same["mean_distinct_families"] + 1.0
