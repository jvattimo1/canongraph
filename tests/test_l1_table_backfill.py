"""Graph 2.0 L1: a memory imported BEFORE the table expansion gains records, typed links and
cell-cited figures from the tables it already stores — no files, no re-extraction — idempotently
and reversibly. Synthetic, invented names.

DELIBERATE-BREAK: `backfill.undo` not purging the run's events -> test_undo_restores_the_log
fails; `_expanded_docs` ignoring records -> test_a_second_run_changes_nothing fails."""
import json

import pytest

from canongraph import server as S
from canongraph import spotter as SP
from canongraph.tabular import backfill as BF
from canongraph.tabular import records as R
from tests.autonomy_fixtures import FakeModel
from tests.test_table_expand_e2e import _export, SECTORS, RESELLERS


@pytest.fixture()
def old_memory(tmp_path, monkeypatch):
    """A diligence memory whose pipeline export was imported with the expansion OFF (as every
    memory built before B3 was): the tables are stored, nothing is expanded."""
    stage = tmp_path / "docs"
    stage.mkdir()
    monkeypatch.setenv("CANONGRAPH_HOME", str(tmp_path / "cg"))
    for v in ("CG_TOPOLOGY", "CG_DATA_DIR", "CG_BACKEND", "CANONGRAPH_PROFILE", "CG_READ_ONLY",
              "CG_CONDUCTOR", "CG_TABLE_BACKFILL"):
        monkeypatch.delenv(v, raising=False)
    monkeypatch.setenv("CG_SPOTTER", "on")
    monkeypatch.setenv("CG_EXTRACTION_MODE", "inline")
    monkeypatch.setenv("CG_INGEST_ROOTS", str(stage))
    monkeypatch.setenv("CG_TABLE_EXPAND", "off")
    SP._reset_for_tests()
    monkeypatch.setattr(SP, "model", lambda: FakeModel())
    from canongraph import profile as P
    P.create_profile("old", topology_src="topologies/diligence.yaml")
    P.set_active_profile("old")
    S._reset_backend()
    p = str(stage / "pipeline.xlsx")
    _export(p)
    S.ingest_file(p)
    S.wait_for_extraction(300)
    monkeypatch.setenv("CG_TABLE_EXPAND", "on")        # the engine now takes the expansion
    yield S
    S._reset_backend()
    SP._reset_for_tests()


def _log(s):
    return [(e["event_id"], e["kind"]) for e in s.read_events()]


def test_an_old_memory_has_tables_and_no_records(old_memory):
    s = old_memory._store()
    assert R.find_records(s, [], limit=10)["count"] == 0
    assert BF.needed(old_memory) is True
    assert [d for d, _v in BF.candidates(old_memory)]


def test_backfill_gives_records_typed_links_and_cited_figures(old_memory):
    S_ = old_memory
    rep = BF.run(S_, use_model=False)
    assert rep["state"] == "done" and not rep["errors"], rep
    s = S_._store()
    got = R.find_records(s, [{"role": "partner", "name": RESELLERS[0]},
                             {"field": "Sector", "equals": SECTORS[0]}], limit=500)
    assert got["count"] > 0
    assert all(r["source"]["cell"].startswith("Pipeline!") for r in got["records"])
    assert R.find_records(s, [], limit=1000)["count"] == 36
    assert BF.needed(S_) is False                       # the memory now has B3 records


def test_a_second_run_changes_nothing(old_memory):
    S_ = old_memory
    BF.run(S_, use_model=False)
    s = S_._store()
    before = _log(s)
    rep = BF.run(S_, use_model=False)
    assert rep["state"] == "nothing_to_do"
    assert _log(s) == before
    # even when forced over every document, a repeat appends no records and no figures
    BF.run(S_, use_model=False, force=True)
    kinds = [k for _i, k in _log(s)[len(before):]]
    assert "table_records" not in kinds and "observation" not in kinds


def test_undo_restores_the_log(old_memory):
    S_ = old_memory
    s = S_._store()
    before = _log(s)
    rep = BF.run(S_, use_model=False)
    assert len(_log(s)) > len(before)
    out = BF.undo(S_)
    assert out["state"] == "undone" and out["removed"] > 0
    after = _log(S_._store())
    marker = [k for _i, k in after if k == "activity_undone"]
    assert len(marker) == 1
    assert [x for x in after if x[1] != "activity_undone"] == before
    assert R.find_records(S_._store(), [], limit=10)["count"] == 0
    assert BF.needed(S_) is True                        # it can be run again
    BF.run(S_, use_model=False)
    assert R.find_records(S_._store(), [], limit=1000)["count"] == 36
    assert rep["run_id"]


def test_it_does_nothing_when_the_schema_cannot_hold_the_expansion(old_memory, monkeypatch):
    monkeypatch.setenv("CG_TABLE_EXPAND", "off")
    assert BF.needed(old_memory) is False
    assert BF.run(old_memory, use_model=False)["state"] == "skipped"


def test_the_state_file_remembers_documents_that_expand_to_nothing(old_memory):
    S_ = old_memory
    BF.run(S_, use_model=False)
    st = BF.load_state(S_)
    assert st["done"] and st["runs"][0]["status"] == "done"
    assert set(st["runs"][0]["progress"].values()) == {"done"}
    assert "event_ids" not in st["runs"][0]          # M10: ids live in the log (the run tag)
    json.dumps(st)


def test_model_mapping_is_off_without_the_curator(old_memory):
    rep = BF.run(old_memory, use_model=True)
    assert rep["model_mapping"] == "off"


def test_auto_trigger_can_be_switched_off(old_memory, monkeypatch):
    monkeypatch.setenv("CG_TABLE_BACKFILL", "off")
    assert BF.auto_enabled() is False


def test_opening_a_memory_queues_one_worker_task(old_memory, tmp_path):
    from canongraph import extraction_jobs as XJ
    js = XJ.JobStore(str(tmp_path / "jobs.sqlite"))
    old_memory._queue_table_backfill(js)
    old_memory._queue_table_backfill(js)                # asked twice, queued once
    assert js.tasks_pending() == 1 and js.task_pending(BF.TASK)


def test_a_memory_that_already_has_records_queues_nothing(old_memory, tmp_path):
    from canongraph import extraction_jobs as XJ
    BF.run(old_memory, use_model=False)
    js = XJ.JobStore(str(tmp_path / "jobs2.sqlite"))
    old_memory._queue_table_backfill(js)
    assert js.tasks_pending() == 0


def test_the_worker_runs_the_task(old_memory, tmp_path):
    from canongraph import bgworker, extraction_jobs as XJ
    js = XJ.JobStore(str(tmp_path / "jobs3.sqlite"))
    tid = js.add_task(BF.TASK)
    bgworker._run_task(old_memory, js, {"task_id": tid, "kind": BF.TASK})
    assert R.find_records(old_memory._store(), [], limit=1000)["count"] == 36
    assert (js.get_control(BF.TASK) or {}).get("state") == "done"


# ── fix round 1: an interrupted run resumes and can be undone; undo takes back only its events ──

class _Killed(BaseException):
    """A worker killed mid-run (sleep-kill, app quit): not an Exception, so nothing catches it."""


def _kill_after_records(monkeypatch, S_):
    real = S_._refresh_table_figures
    calls = {"n": 0}

    def dies(*a, **kw):
        calls["n"] += 1
        raise _Killed()
    monkeypatch.setattr(S_, "_refresh_table_figures", dies)
    return real, calls


def test_a_run_killed_after_the_records_pass_resumes_on_the_next_run(old_memory, monkeypatch):
    """DELIBERATE-BREAK: candidates() filtering on "has records" again -> the resumed run is
    `nothing_to_do` and the figures never land."""
    S_ = old_memory
    real, _calls = _kill_after_records(monkeypatch, S_)
    with pytest.raises(_Killed):
        BF.run(S_, use_model=False)
    s = S_._store()
    assert R.find_records(s, [], limit=1000)["count"] == 36       # pass 1 landed
    st = BF.load_state(S_)
    assert st["runs"] and st["runs"][-1]["status"] == "running"   # recorded BEFORE writing
    assert BF.needed(S_) is True                                   # the next open queues it
    monkeypatch.setattr(S_, "_refresh_table_figures", real)
    rep = BF.run(S_, use_model=False)
    assert rep["state"] == "done" and rep["resumed"] and not rep["errors"], rep
    assert rep["run_id"] == st["runs"][-1]["run_id"]
    kinds = {e["kind"] for e in s.read_events()}
    assert "table_figures" in kinds or any(
        e["kind"] == "observation" for e in s.read_events())
    assert BF.needed(S_) is False
    assert BF.run(S_, use_model=False)["state"] == "nothing_to_do"


def test_every_event_of_a_run_carries_its_run_id(old_memory):
    S_ = old_memory
    s = S_._store()
    head = s.head_event_id()
    rep = BF.run(S_, use_model=False)
    new = [e for e in s.read_events() if e["event_id"] > head]
    assert new
    untagged = [(e["event_id"], e["kind"]) for e in new
                if ((e["payload"] or {}).get("_prov") or {}).get("run") != rep["run_id"]]
    assert untagged == []


def test_undo_after_a_partial_run_removes_only_that_runs_events(old_memory, monkeypatch):
    S_ = old_memory
    s = S_._store()
    before = _log(s)
    _kill_after_records(monkeypatch, S_)
    with pytest.raises(_Killed):
        BF.run(S_, use_model=False)
    assert len(_log(s)) > len(before)
    out = BF.undo(S_)
    assert out["state"] == "undone" and out["removed"] > 0, out
    after = _log(S_._store())
    assert [x for x in after if x[1] != "activity_undone"] == before
    assert R.find_records(S_._store(), [], limit=10)["count"] == 0
    assert BF.load_state(S_)["runs"][-1]["status"] == "undone"


def test_force_reruns_documents_that_already_have_records(old_memory):
    S_ = old_memory
    BF.run(S_, use_model=False)
    assert BF.candidates(S_) == []
    assert BF.candidates(S_, force=True)


def test_undo_never_takes_back_a_concurrent_imports_events(old_memory, monkeypatch):
    """I4: an import running beside the backfill (another lane) files under its own groups — even
    an `x:subject:` group — and keeps them when the backfill is undone.
    DELIBERATE-BREAK: undo collecting every `x:subject:*` group after head_before -> the foreign
    proposal is purged."""
    import threading
    from canongraph.autonomy import activity as A
    S_ = old_memory
    s = S_._store()
    real = S_._subject_refresh
    foreign = {}

    def concurrent_import():
        with A.scope(A.extraction_group("subject:foreign", s.head_event_id())):
            r = S_._propose_batch("document_extraction", [{
                "change": {"kind": "entity", "entity_type": "organization",
                           "properties": {"name": "Zephyrine Quillworks"}},
                "evidence": None, "rationale": None, "confidence": None, "score": None,
                "extra": {}}])
            foreign["r"] = (r.get("results") or [{}])[0]

    def subject_refresh_with_a_neighbour(*a, **kw):
        t = threading.Thread(target=concurrent_import)
        t.start()
        t.join()
        return real(*a, **kw)
    monkeypatch.setattr(S_, "_subject_refresh", subject_refresh_with_a_neighbour)
    BF.run(S_, use_model=False)
    pid = foreign["r"].get("proposal_id") or foreign["r"].get("id")
    assert pid, foreign
    BF.undo(S_)
    left = [e for e in S_._store().read_events()
            if (e["payload"] or {}).get("proposal_id") == pid and e["kind"] == "proposal_created"]
    assert left, "the concurrent import's finding was purged by the backfill undo"


def test_a_document_whose_findings_step_failed_is_retried_by_the_next_run(old_memory, monkeypatch):
    """C1: its records exist, so "has B3 output" must not hide it.
    DELIBERATE-BREAK: `_owed` ignored in candidates() -> the second run is `nothing_to_do`."""
    S_ = old_memory
    real = S_._refresh_table_figures

    def fails(*a, **kw):
        raise RuntimeError("transient")
    monkeypatch.setattr(S_, "_refresh_table_figures", fails)
    rep = BF.run(S_, use_model=False)
    assert rep["state"] == "done" and rep["errors"] == 1
    assert BF.needed(S_) is True
    monkeypatch.setattr(S_, "_refresh_table_figures", real)
    rep2 = BF.run(S_, use_model=False)
    assert rep2["state"] == "done" and rep2["documents"] == 1 and not rep2["errors"], rep2
    assert BF.needed(S_) is False
