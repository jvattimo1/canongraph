"""cg152 — the extract worker no longer wastes an import on whole-project passes it already did.

Measured on a large import: `table_backfill` ran on every worker start (it took every document
still waiting for extraction for an "old" one and expanded its tables itself), `derive` ran dozens
of times, and while either ran no document was extracted. Invented data only.

DELIBERATE-BREAK: `candidates()` ignoring `_pending_extraction` -> test_documents_waiting_...
fails; `_records_pass` not skipping "records" -> test_a_restart_... fails; `claim_task` ignoring
`defer_kinds` -> test_extraction_goes_first fails."""
import collections
import os

import pytest

from canongraph import bgworker, derived, extraction_jobs as XJ
from canongraph.tabular import backfill as BF, records as R
from tests.test_l1_table_backfill import old_memory, _Killed  # noqa: F401  (fixture)
from tests.test_table_expand_e2e import _export


def _second_old_document(S_, monkeypatch):
    """Another document imported before the expansion existed (so it has tables, no records)."""
    stage = os.environ["CG_INGEST_ROOTS"]
    monkeypatch.setenv("CG_TABLE_EXPAND", "off")
    p = os.path.join(stage, "pipeline_two.xlsx")
    _export(p, n=12, bump=7)
    S_.ingest_file(p)
    S_.wait_for_extraction(300)
    monkeypatch.setenv("CG_TABLE_EXPAND", "on")


def _queue_all(S_, js, state=XJ.QUEUED):
    for d, v in BF.candidates(S_):
        js.enqueue(d, v)
        if state != XJ.QUEUED:
            js.mark(d, v, state)


def test_documents_waiting_for_extraction_are_not_backfill_candidates(old_memory, tmp_path):
    S_ = old_memory
    js = S_._job_store()
    old = [d for d, _v in BF.candidates(S_)]
    assert old and BF.needed(S_) is True
    _queue_all(S_, js)                                   # an import: extraction still to come
    assert BF.candidates(S_) == [] and BF.needed(S_) is False
    q = XJ.JobStore(str(tmp_path / "q.sqlite"))
    S_._queue_table_backfill(q)
    assert q.tasks_pending() == 0
    # running counts as waiting too
    for d, v in [(d, S_._current_version_id(d)) for d in old]:
        js.claim(d, v, "t:1")
    assert BF.needed(S_) is False
    for d, v in [(d, S_._current_version_id(d)) for d in old]:
        js.finish(d, v, XJ.DONE)                         # extraction ends without expanding
    assert [d for d, _v in BF.candidates(S_)] == old     # a genuinely old document: still one
    S_._queue_table_backfill(q)
    S_._queue_table_backfill(q)
    assert q.tasks_pending() == 1                        # ... once
    BF.run(S_, use_model=False)
    assert BF.needed(S_) is False


def test_a_document_extracted_after_the_expansion_is_never_taken_for_an_old_one(old_memory):
    S_ = old_memory
    d, v = BF.candidates(S_)[0]
    BF.note_expanded(S_, d, v)                           # what extraction does at its table step
    assert BF.candidates(S_) == [] and BF.needed(S_) is False
    BF.note_expanded(S_, d, "a-newer-version")           # a new version is not covered
    assert [x for x, _ in BF.candidates(S_)] == [d]


def _normal(s):
    out = collections.Counter(e["kind"] for e in s.read_events())
    out["records"] = R.find_records(s, [], limit=5000)["count"]
    out["entities"] = s.query("SELECT COUNT(*) AS n FROM entity")[0]["n"]
    out["observations"] = s.query("SELECT COUNT(*) AS n FROM observation")[0]["n"]
    return out


def test_a_restart_in_the_middle_resumes_without_redoing_finished_documents(old_memory,
                                                                           monkeypatch):
    S_ = old_memory
    _second_old_document(S_, monkeypatch)
    s = S_._store()
    docs = [d for d, _v in BF.candidates(S_)]
    assert len(docs) == 2
    real = S_._refresh_table_figures
    seen = []

    def dies_on_second(doc_id, **kw):
        seen.append(doc_id)
        if len(seen) == 2:
            raise _Killed()
        return real(doc_id, **kw)
    monkeypatch.setattr(S_, "_refresh_table_figures", dies_on_second)
    with pytest.raises(_Killed):
        BF.run(S_, use_model=False)
    first = seen[0]
    st = BF.load_state(S_)
    assert st["done"].get(first)                          # saved at once, not at a batch of 20
    monkeypatch.setattr(S_, "_refresh_table_figures", real)
    planned = []
    real_plan = S_._expanded_table_plan
    monkeypatch.setattr(S_, "_expanded_table_plan",
                        lambda d, *a, **kw: planned.append(d) or real_plan(d, *a, **kw))
    rep = BF.run(S_, use_model=False)
    assert rep["state"] == "done" and rep["resumed"] and not rep["errors"], rep
    assert first not in planned                           # the finished document is not re-read
    interrupted = _normal(S_._store())
    # the same end state as an uninterrupted run over the same memory
    BF.undo(S_)
    BF.run(S_, use_model=False)
    clean = _normal(S_._store())
    clean.pop("activity_undone", None)
    interrupted.pop("activity_undone", None)
    assert interrupted == clean


def test_a_document_that_went_to_extraction_after_the_run_began_is_left_to_it(old_memory,
                                                                            monkeypatch):
    S_ = old_memory
    _second_old_document(S_, monkeypatch)
    real = S_._refresh_table_figures
    state = {"n": 0}

    def dies(doc_id, **kw):
        state["n"] += 1
        raise _Killed()
    monkeypatch.setattr(S_, "_refresh_table_figures", dies)
    with pytest.raises(_Killed):
        BF.run(S_, use_model=False)
    monkeypatch.setattr(S_, "_refresh_table_figures", real)
    js = S_._job_store()
    for d in BF.load_state(S_)["runs"][-1]["docs"]:
        js.enqueue(d, S_._current_version_id(d))          # a new import re-queues them
    rep = BF.run(S_, use_model=False)
    assert rep["state"] == "done" and rep["documents"] == 0, rep
    assert BF.needed(S_) is False


def test_derive_is_not_asked_again_when_nothing_changed(old_memory, monkeypatch):
    S_ = old_memory
    monkeypatch.setattr(bgworker, "ensure", lambda *a, **k: None)
    monkeypatch.setenv("CG_EXTRACTION_MODE", "process")  # the desktop engine: only it has a worker
    js = S_._job_store()
    n0 = js.tasks_pending()
    import shutil
    shutil.rmtree(derived._dir(S_._store()), ignore_errors=True)   # no recent saved view
    derived._REQUESTED.clear()
    derived.request(S_, "conflicts_index")
    assert js.tasks_pending() == n0 + 1
    derived._REQUESTED.clear()                           # an engine restart forgets its memory
    derived.request(S_, "conflicts_index")
    assert js.tasks_pending() == n0 + 1                  # still queued: not asked twice
    t = js.claim_task("w:1")
    derived._REQUESTED.clear()
    derived.request(S_, "conflicts_index")               # while it runs: not asked again
    assert js.task_pending("derive", {"name": "conflicts_index"})
    js.finish_task(t["task_id"], "done")
    derived._REQUESTED.clear()
    derived.request(S_, "conflicts_index")               # and a restart after it ended
    assert js.tasks_pending() == n0                      # asked recently: nothing new
    derived._REQUESTED.clear()
    monkeypatch.setenv("CG_EXTRACTION_MODE", "process")
    derived.request(S_, "conflicts_index", force=True)   # a person's decision still asks now
    assert js.tasks_pending() == n0 + 1


def test_derive_builds_the_schema_plan_once_per_log_position(old_memory, monkeypatch):
    S_ = old_memory
    calls = []
    real = S_.auto_schema_plan
    monkeypatch.setattr(S_, "auto_schema_plan",
                        lambda save=True: calls.append(1) or real(save=save))
    derived.build(S_, "schema_auto_plan")
    derived.build(S_, "schema_auto_plan")
    assert len(calls) == 1


def test_extraction_goes_first_and_the_heavy_task_is_late_but_never_starved(tmp_path):
    js = XJ.JobStore(str(tmp_path / "j.sqlite"))
    js.add_task("table_backfill")
    js.add_task("derive", {"name": "conflicts_index"})
    js.add_task("subject_refresh")
    kinds, wait = bgworker._heavy_deferral()
    got = js.claim_task("w:1", kinds, wait)
    assert got["kind"] == "subject_refresh"              # a person's action is not deferred
    assert js.claim_task("w:1", kinds, wait) is None     # the whole-project passes wait
    assert js.claim_task("w:1", kinds, 0.0)["kind"] == "table_backfill"   # bound passed
    assert js.claim_task("w:1")["kind"] == "derive"      # nothing deferred: in order


def test_the_worker_defers_only_while_documents_are_waiting(old_memory):
    S_ = old_memory
    js = XJ.JobStore(None)
    assert bgworker._defer_heavy(js, []) is False        # queue empty: run now
    assert bgworker._defer_heavy(js, ["doc-a"]) is True  # a batch's own passes still to run
    js.enqueue("doc-b", "v1")
    assert bgworker._defer_heavy(js, []) is True
    js.set_paused(True)
    assert bgworker._defer_heavy(js, []) is False        # paused: nothing extracts, run them
