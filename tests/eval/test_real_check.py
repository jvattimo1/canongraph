"""scripts/eval/real_check.py on the invented project of tests/eval/connect/gen.py.

The check must write nothing into the project, put only numbers, booleans and fixed labels in its
output, be deterministic, and count name variants in the direction the generator's truth says.
Run: PYTHONPATH=$PWD python -m pytest -p no:cacheprovider -q -s tests/eval/test_real_check.py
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
def project(tmp_path_factory):
    """The invented project at default size, imported once into a throwaway memory."""
    tmp = str(tmp_path_factory.mktemp("realcheck"))
    mp = pytest.MonkeyPatch()
    for k in ENV_KEYS:
        mp.setenv(k, "")
        mp.delenv(k)
    room = os.path.join(tmp, "room")
    truth = gen.build(room, gen.DEFAULT_SIZE, gen.DEFAULT_SEED, gen.DEFAULT_VARIANT_RATE)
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
    for d in truth["docs"]:
        S.ingest_file(os.path.join(room, d["file"]))
    S._reset_backend()
    rc.settle()
    try:
        yield {"truth": truth, "data": data, "tmp": tmp}
    finally:
        S._reset_backend()
        os.chdir(cwd)
        mp.undo()


@pytest.fixture(scope="module")
def first_run(project):
    res = rc.run_check(n=300, seed=7, subset_k=20)
    print("\n" + rc.render(res))
    print(json.dumps(res, indent=2, sort_keys=True))
    return res


def _strip_timing(res):
    r = dict(res)
    for k in ("timing", "engine_cache_files_written", "files_checked"):
        r.pop(k)
    return r


def test_runs_and_output_is_numbers_only(project, first_run):
    rc.scrub(first_run)
    text = json.dumps(first_run)
    assert "/Users/" not in text and "/tmp" not in text and "/var" not in text
    assert first_run["project_unchanged"] is True
    assert first_run["size"]["documents"] == len(project["truth"]["docs"])
    ret = first_run["retrieval"]
    a = ret["all"]
    assert a["n_passages"] > 0 and a["n_titles"] > 0
    p = a["passage_query"]
    assert 0 <= p["doc_top1"] <= p["doc_top5"] <= p["doc_top10"] <= 1
    assert 0 <= p["passage_top5"] <= p["passage_top10"] <= 1
    assert "subset_first_k_documents" in ret
    assert ret["subset_first_k_documents"]["n_documents"] <= 20
    assert first_run["timing"]["search_ms_p90"] >= first_run["timing"]["search_ms_median"] > 0


def test_two_runs_give_identical_numbers(project, first_run):
    again = rc.run_check(n=300, seed=7, subset_k=20)
    assert json.dumps(_strip_timing(again), sort_keys=True) == \
        json.dumps(_strip_timing(first_run), sort_keys=True)


def _files(folder):
    """Every file's size and time, without SQLite's `-shm` and an EMPTY `-wal`: they come and go with a
    connection that only reads. A journal that holds anything was written to, and stays in."""
    return {k: v for k, v in rc.snapshot(folder).items()
            if not (k.endswith("-shm") or (k.endswith("-wal") and v[0] == 0))}


def test_run_writes_nothing_into_the_project(project):
    before = _files(project["data"])
    rc.run_check(n=40, seed=3)
    assert _files(project["data"]) == before


def test_settle_flag_reports_a_number(project):
    res = rc.run_check(n=10, seed=1, settle_first=True)
    assert res["settle_files_changed"] == 0 and res["project_unchanged"] is True


def test_the_guard_fails_when_the_check_writes(project, monkeypatch):
    real = rc.retrieval

    def writes(*a, **k):
        with open(os.path.join(project["data"], "stray.txt"), "w") as fh:
            fh.write("x")
        return real(*a, **k)
    monkeypatch.setattr(rc, "retrieval", writes)
    try:
        with pytest.raises(rc.ProjectChanged) as e:
            rc.run_check(n=10, seed=1)
        assert "stray" not in str(e.value) and project["data"] not in str(e.value)
    finally:
        os.remove(os.path.join(project["data"], "stray.txt"))


def test_guard_sees_size_and_time_changes(tmp_path):
    f = tmp_path / "a.bin"
    f.write_text("one")
    before = rc.snapshot(str(tmp_path))
    rc.assert_unchanged(before, rc.snapshot(str(tmp_path)))
    f.write_text("three")
    with pytest.raises(rc.ProjectChanged):
        rc.assert_unchanged(before, rc.snapshot(str(tmp_path)))


def test_exempt_files_are_counted_and_the_rest_is_strict():
    b = {"log.sqlite": (10, 1), "derived/x.json": (5, 1)}
    a = {"log.sqlite": (10, 1), "derived/x.json": (6, 2), "derived/y.json": (1, 1),
         "log.sqlite-wal": (3, 3)}
    rc.assert_unchanged(b, a)
    assert rc.exempt_changes(b, a) == 3
    with pytest.raises(rc.ProjectChanged):
        rc.assert_unchanged(b, {"log.sqlite": (11, 1), "derived/x.json": (5, 1)})
    with pytest.raises(rc.ProjectChanged):
        rc.assert_unchanged(b, {"log.sqlite": (10, 1), "derived/x.json": (5, 1), "other": (1, 1)})


def test_out_must_be_outside_the_project(project):
    with pytest.raises(ValueError):
        rc.run_check(n=5, out_path=os.path.join(project["data"], "out.json"))


def test_scrub_allows_numbers_labels_and_refuses_the_rest():
    ok = {"retrieval": {"all": {"n_passages": 3, "passage_query": {"doc_top1": 0.5}}},
          "project_unchanged": True, "names": {"strict_group_sizes": {"size_1": 2}}}
    assert rc.scrub(ok) is ok
    for bad in ({"retrieval": "Larch Systems"}, {"Larch": 1}, {"seed": float("nan")},
                {"seed": None}, {"seed": ["Alder"]}, {"seed": {"names": "/Users/x"}},
                {"seed": b"x"}):
        with pytest.raises(rc.ScrubError) as e:
            rc.scrub(bad)
        assert "Larch" not in str(e.value) and "Alder" not in str(e.value)


def test_passage_query_takes_the_rarest_terms_in_original_order():
    df = {"alpha": 50, "bravo": 1, "charlie": 2, "delta": 40, "echo": 3, "foxtrot": 1,
          "golf": 4, "hotel": 5, "india": 6, "juliet": 45}
    text = ("alpha bravo 12345 charlie delta ab echo foxtrot golf hotel india juliet bravo")
    q = rc.passage_query(text, df, 100).split()
    assert len(q) == 8 and "12345" not in q and "ab" not in q
    assert q == ["bravo", "charlie", "delta", "echo", "foxtrot", "golf", "hotel", "india"]
    assert "alpha" not in q and "juliet" not in q
    assert rc.passage_query("one 22 33", df, 100) == ""


def test_title_query_drops_extension_and_dates():
    assert rc.title_query("Larch-Services_2026-03-04.v2.docx") == "Larch Services v2"
    assert rc.title_query("alder notes 20260304.pdf") == "alder notes"
    assert rc.title_stem("Larch Services v2 final.docx") == rc.title_stem("Larch Services.docx")
    assert rc.doc_kind("a.XLSX") == "spreadsheet" and rc.doc_kind("call transcript.txt") == "transcript"


def test_normalisations():
    s = rc.strict_key
    assert s("Larch Systems Ltd") == s("larch  systems") == s("Larch-Systems, LLC".replace(",", ""))
    assert s("Quill, Maren") == s("Maren Quill")
    assert s("Fern Ledger") != s("Fern Router")
    assert rc.loose_key("Fern Ledger") == rc.loose_key("Fern Router") == "fern"
    st = rc.group_stats(["Fern Ledger", "Fern-Ledger", "Fern Router", "Quill, Maren", "Maren Quill"])
    assert (st["strings"], st["strict_groups"], st["loose_groups"]) == (5, 3, 2)
    assert st["ambiguous_groups_gap"] == 1
    assert sum(st["strict_group_sizes"].values()) == 3


def test_name_column_detection():
    assert rc.name_column(["Larch Systems", "Alder Works Ltd", "Quill, Maren", "Birch Yard"])
    assert not rc.name_column(["2027-01-01", "2027-02-01", "2027-03-01"])
    assert not rc.name_column(["Open", "Closed", "Open", "Open", "Closed"])
    assert not rc.name_column(["CT-0101", "CT-0102", "CT-0103"])


def test_variant_counts_follow_the_truth(project, first_run):
    truth = project["truth"]
    tabs = [m for m in truth["mentions"]
            if m["doc"].startswith(truth["register_file"]) or m["doc"].startswith(truth["inventory_file"])]
    strings = {m["text"] for m in tabs}
    ents = {m["entity"] for m in tabs}
    variants = {m["text"] for m in tabs if m["kind"]}
    assert variants, "the generator wrote no variant in the tables"
    names = first_run["names"]
    assert names["name_columns"] >= 3
    # every string the tables hold is seen (the engine may add its own records on top)
    assert names["by_source"]["table_columns"]["strings"] == len(strings)
    allx = names["all_sources"]
    assert allx["strings"] >= len(strings)
    # direction: loose merges at least as much as strict, strict never splits more than strings
    assert allx["loose_groups"] <= allx["strict_groups"] <= allx["strings"]
    # strict cannot merge two different entities, so it keeps at least one group per entity
    assert allx["strict_groups"] >= len(ents)
    # the variants (suffix, hyphen, Last-First) collapse under strict: fewer groups than strings
    expected = rc.group_stats(strings)
    assert expected["strict_groups"] < expected["strings"]
    assert allx["strict_groups"] < allx["strings"]
    assert allx["strict_collapsed_share"] > 0
    assert allx["loose_collapsed_share"] >= allx["strict_collapsed_share"]
    assert allx["ambiguous_groups_gap"] == allx["strict_groups"] - allx["loose_groups"] >= 0


def test_new_round2_numbers_are_present_and_numbers_only(first_run):
    rc.scrub(first_run)
    p = first_run["retrieval"]["all"]["passage_query"]
    for k in ("family_top1", "family_top5", "family_top10", "mean_distinct_documents",
              "mean_distinct_families", "sibling_first_latest_share", "misses",
              "family_size_share"):
        assert k in p
    assert p["family_top1"] >= p["doc_top1"] and p["family_top10"] >= p["doc_top10"]
    tm = first_run["timing"]
    assert tm["phase_searches_s"] <= tm["run_seconds"] + 0.05
    assert abs(sum(v for k, v in tm.items() if k.startswith("phase_")) - tm["run_seconds"]) < 1.0
