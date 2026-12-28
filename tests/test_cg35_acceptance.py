"""cg35 — the end-to-end acceptance harness's own logic (scripts/e2e_acceptance.py): the value
matching an agent's answer is scored with, the scorecard's judgement, the import-queue health, and
the extended fictional data room. The full pipeline runs in the release gate's `acceptance` stage
(it needs an engine and minutes); these are the parts that can be wrong silently.

DELIBERATE BREAKS (applied, the named test seen to FAIL, reverted):
  * number_matches: the scale loop `(1.0, 1e3, 1e6, 1e-3, 1e-6)` → `(1.0,)`   → test_numbers_scale
  * judge: `value <= ok` → `value < ok`                                        → test_judge_edges
  * queue_health: `max(per_path.values())` → `len(per_path) and 1`             → test_queue_health
"""
import os
import sys

import pytest

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(REPO, "scripts"))
sys.path.insert(0, os.path.join(REPO, "scripts", "eval"))

import e2e_acceptance as E  # noqa: E402


def test_numbers_in_reads_money_and_scales():
    got = E.numbers_in("ARR was $55.6m; savings of $180,609 a month; 2,167k a year; 216 staff")
    assert 55.6e6 in got and 180609 in got and 2167e3 in got and 216 in got


def test_numbers_scale():
    assert E.number_matches(55_600_000, E.numbers_in("ARR of $55.6M"))
    assert E.number_matches(55_600_000, E.numbers_in("| ARR ($m) | 55.6 |"))
    assert E.number_matches(180609, E.numbers_in("Total 180608.645"))
    assert not E.number_matches(180609, E.numbers_in("Total 170,000"))
    assert not E.number_matches(216, E.numbers_in("229 employees"))


def test_text_matches_needs_every_text_and_one_number():
    item = {"text": ["Sealynk"], "numbers": [4_500_000]}
    assert E.text_matches(item, "Sealynk | Line rental | $4,500k")
    assert not E.text_matches(item, "Acme Data | Feeds | $4,500k")
    assert not E.text_matches(item, "Sealynk | Line rental | $1,150k")
    assert E.text_matches({"text": ["90 days"]}, "with 90  days written notice")


def test_doc_ok_patterns():
    assert E._doc_ok({"docs": ["Cost Savings"]}, "x/2.24 Cost Savings Summary.xlsx")
    assert not E._doc_ok({"docs": ["Census"]}, "board pack.pdf")
    assert E._doc_ok({}, "anything.pdf") and not E._doc_ok({}, None)


def test_judge_edges():
    assert E.judge("needs_you", 50) == "PASS"
    assert E.judge("needs_you", 51) == "WARN"
    assert E.judge("needs_you", 151) == "FAIL"
    assert E.judge("qa_score", 0.9) == "PASS" and E.judge("qa_score", 0.5) == "FAIL"
    assert E.judge("open_conflicts", 3) == "MANUAL"
    assert E.judge("lone_share", None) == "N/A"
    assert E.judge("searchable_s", 50, budget=40) == "WARN"


def test_queue_health():
    snap = {"items": [
        {"path": "/r/a.xlsx", "state": "done", "attempts": 1},
        {"path": "/r/b.docx", "state": "failed", "reason_code": "damaged", "attempts": 1},
        {"path": "/r/b.docx", "state": "failed", "reason_code": "damaged", "attempts": 3},
        {"path": "/r/c.pdf", "state": "failed", "reason_code": "no_text", "attempts": 1}],
        "counts": {}}
    q = E.queue_health(snap, ["b.docx"], private=False)
    assert q["rows_per_path_max"] == 2 and q["attempts_max"] == 3
    assert q["failures_by_reason"] == {"damaged": 2, "no_text": 1}
    assert q["unexpected_failures"] == 1 and q["unexpected_failed_files"] == ["c.pdf"]
    priv = E.queue_health(snap, [], private=True)
    assert "unexpected_failed_files" not in priv            # a real folder: counts only


def test_score_rows_cover_the_scorecard():
    rep = {"files": 20, "import": {"searchable_s": 12.0}, "reimport": {"seconds": 1.2},
           "queues_after": {"needs_you": 12, "open_conflicts": 2}, "queues_before": {},
           "graph": {"lone_share": 0.05}, "qa": {"score": 0.95, "questions": 20},
           "latency": {"status": {"p95": 0.2, "p50": 0.1, "n": 4, "non_200": 0}},
           "decisions": {"p95": 0.05, "n": 6}, "db_mb_per_input_mb": 4.0,
           "queue": {"rows_per_path_max": 1, "unexpected_failures": 0},
           "extraction": {"settled": True, "seconds": 9}, "health": {"status": "ok",
                                                                      "problems": []}}
    rows = E.score(rep, E.Room("fictional", "/x", kind="fictional"))
    assert {r["key"] for r in rows} == set(E.SCORECARD)
    by = {r["key"]: r["status"] for r in rows}
    assert by["fact_precision"] == "N/A" and by["open_conflicts"] == "MANUAL"
    assert all(v == "PASS" for k, v in by.items() if k not in ("fact_precision",
                                                                "open_conflicts"))
    assert E.verdict([{"scorecard": rows}]) == "PASS"


def test_the_extended_room(tmp_path):
    pytest.importorskip("docx")
    pytest.importorskip("pptx")
    import acceptance_room as AR
    t = AR.build(str(tmp_path))
    files = set(os.listdir(tmp_path))
    assert set(t["files"].values()) <= files and set(t["extra_files"].values()) <= files
    assert t["expected_failures"] == sorted([AR.EXTRA["damaged"], AR.EXTRA["unsupported"]])
    plan, copy = t["files"]["plan"], AR.EXTRA["plan_copy"]
    assert open(tmp_path / plan, "rb").read() == open(tmp_path / copy, "rb").read()
    assert t["copies"] == {plan: [copy]}
    import zipfile
    with pytest.raises(zipfile.BadZipFile):
        zipfile.ZipFile(tmp_path / AR.EXTRA["damaged"])
    ids = {q["id"] for q in t["prose_qa"]}
    assert {"ceo", "headcount_latest", "arr_q3"} <= ids


def test_qa_file_must_live_outside_the_repo(tmp_path):
    inside = os.path.join(REPO, "qa.json")
    with pytest.raises(SystemExit):
        E.main(["--fast", "--qa", inside, "--out", str(tmp_path)])


def test_sample_folder_is_stratified_seeded_and_keeps_the_qa_docs(tmp_path):
    import collections
    import e2e_acceptance as E
    names = ([f"a{i}.pdf" for i in range(40)] + [f"b{i}.docx" for i in range(20)]
             + [f"c{i}.xlsx" for i in range(10)] + ["d.png", "e.jpg", "needle-report.pdf"])
    for n in names:
        (tmp_path / n).write_text("x")
    kept, total = E.sample_folder(str(tmp_path), 20, 3, [{"docs": ["NEEDLE"]}])
    left = sorted(p.name for p in tmp_path.iterdir())
    assert total == len(names) and kept == len(left) and 18 <= kept <= 26
    assert "needle-report.pdf" in left
    kinds = collections.Counter(n.rsplit(".", 1)[-1] for n in left)
    assert kinds["pdf"] and kinds["docx"] and kinds["xlsx"] and kinds["png"] and kinds["jpg"]
