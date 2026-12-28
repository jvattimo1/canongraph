"""cg148 — extraction: small documents first (never starving a big one), the worker keeps the Mac
awake while it has work, and each job records wall vs awake time. Invented data only."""
import sys
from datetime import datetime, timedelta, timezone

import pytest

from canongraph import awake, bgworker
from canongraph import extraction_jobs as XJ
from canongraph import extract_priority as XP
from canongraph import server as S

from tests.test_extraction_jobs import FakeModel, mem, _clean_spotter  # noqa: F401
from canongraph import spotter as SP


def _age(js, doc_id, minutes):
    t = (datetime.now(timezone.utc) - timedelta(minutes=minutes)).isoformat()
    js._exec("UPDATE extraction_job SET requested_at=? WHERE doc_id=?", (t, doc_id))


def _order(js):
    out = []
    while True:
        r = js.next_queued()
        if r is None:
            return out
        out.append(r["doc_id"])
        js.claim(r["doc_id"], r["version_id"], "me:1")


@pytest.fixture
def js(tmp_path, monkeypatch):
    monkeypatch.delenv("CG_EXTRACT_PRIORITY", raising=False)
    monkeypatch.delenv("CG_EXTRACT_AGE_CHUNKS_PER_MIN", raising=False)
    return XJ.JobStore(str(tmp_path / "jobs.sqlite"))


def test_small_documents_run_before_a_giant_one_requested_first(js):
    js.enqueue("giant", "v", work_est=1313)
    js.enqueue("sheet", "v", work_est=118)
    for i, n in enumerate((30, 5, 12)):
        js.enqueue(f"small{i}", "v", work_est=n)
    assert _order(js) == ["small1", "small2", "small0", "sheet", "giant"]


def test_unknown_size_sits_between_small_and_large_and_equal_sizes_keep_request_order(js):
    js.enqueue("a", "v", work_est=20)
    js.enqueue("unknown", "v")
    js.enqueue("b", "v", work_est=20)
    js.enqueue("big", "v", work_est=500)
    assert _order(js) == ["a", "b", "unknown", "big"]


def test_a_large_job_that_has_waited_long_enough_is_not_starved(js):
    js.enqueue("giant", "v", work_est=1313)
    js.enqueue("small", "v", work_est=10)
    _age(js, "giant", 60)                       # 60 min * 3 chunks/min: still behind
    assert js.next_queued()["doc_id"] == "small"
    _age(js, "giant", 8 * 60)                   # 8 h: its credit passes 1313 chunks
    assert js.next_queued()["doc_id"] == "giant"


def test_the_age_credit_is_tunable_and_can_be_switched_off(js, monkeypatch):
    js.enqueue("giant", "v", work_est=1313)
    js.enqueue("small", "v", work_est=10)
    _age(js, "giant", 600)
    monkeypatch.setenv("CG_EXTRACT_AGE_CHUNKS_PER_MIN", "0")
    assert js.next_queued()["doc_id"] == "small"


def test_priority_classes_still_come_first_when_on_and_size_orders_within_a_class(js, monkeypatch):
    sub = XP.classify("Strategy Overview.pdf")["priority"]
    js.enqueue("big-ordinary", "v", priority=XP.classify("x.pdf")["priority"], work_est=10)
    js.enqueue("huge-subject", "v", priority=sub, work_est=900)
    js.enqueue("small-subject", "v", priority=sub, work_est=50)
    js.enqueue("small-policy", "v", priority=XP.classify("Leave Policy.pdf")["priority"], work_est=1)
    monkeypatch.setenv("CG_EXTRACT_PRIORITY", "on")
    assert _order(js) == ["small-subject", "huge-subject", "big-ordinary", "small-policy"]


def test_a_document_somebody_asked_for_jumps_the_queue_even_with_classes_off(js):
    js.enqueue("small", "v", work_est=1)
    js.enqueue("asked", "v", priority=XP.ASKED_BAND * XP.CLASS_STEP, work_est=1313)
    assert js.next_queued()["doc_id"] == "asked"


def test_old_job_tables_gain_the_size_column(tmp_path):
    import sqlite3
    p = str(tmp_path / "old.sqlite")
    c = sqlite3.connect(p)
    c.execute("CREATE TABLE extraction_job (doc_id TEXT PRIMARY KEY, version_id TEXT, state TEXT "
              "NOT NULL, requested_at TEXT, started_at TEXT, finished_at TEXT, owner TEXT, "
              "attempts INTEGER NOT NULL DEFAULT 0, reason TEXT, report TEXT)")
    c.execute("INSERT INTO extraction_job (doc_id, state, requested_at) VALUES "
              "('d','queued','2026-01-01T00:00:00+00:00')")
    c.commit()
    c.close()
    assert XJ.JobStore(p).next_queued()["work_est"] == 0


# ── the worker keeps the Mac awake while it has work ────────────────────────────────────────

class _Proc:
    def __init__(self, argv):
        self.argv, self.alive = argv, True

    def poll(self):
        return None if self.alive else 0

    def terminate(self):
        self.alive = False

    def wait(self, timeout=None):
        return 0


@pytest.fixture
def fake_caffeinate(monkeypatch):
    made = []
    monkeypatch.setattr(sys, "platform", "darwin")
    monkeypatch.setattr(awake.subprocess, "Popen", lambda argv, **kw: made.append(_Proc(argv)) or made[-1])
    monkeypatch.setattr(awake.shutil, "which", lambda n: "/usr/bin/caffeinate")
    monkeypatch.delenv("CG_KEEP_AWAKE", raising=False)
    monkeypatch.setattr(awake, "_HELD", 0)
    monkeypatch.setattr(awake, "_PROC", None)
    return made


def test_stay_awake_holds_while_busy_and_releases_when_idle(fake_caffeinate):
    import os
    stay = bgworker._StayAwake()
    stay.set(True)
    stay.set(True)                                   # re-entrant: still one caffeinate
    assert len(fake_caffeinate) == 1 and awake.active()
    assert fake_caffeinate[0].argv[-2:] == ["-w", str(os.getpid())]   # tied to THIS process
    stay.set(False)
    assert not fake_caffeinate[0].alive and not awake.active()
    stay.set(False)                                  # releasing twice is harmless
    stay.set(True)
    assert len(fake_caffeinate) == 2 and fake_caffeinate[1].alive
    stay.set(False)


def test_run_extract_releases_the_assertion_when_the_lane_dies(fake_caffeinate, monkeypatch):
    class Boom(Exception):
        pass

    def fake_inner(S_, stay):
        stay.set(True)
        raise Boom()
    monkeypatch.setattr(bgworker, "_run_extract", fake_inner)
    with pytest.raises(Boom):
        bgworker.run_extract(object())
    assert not fake_caffeinate[0].alive


# ── wall vs awake time on every job ─────────────────────────────────────────────────────────

def test_stopwatch_reports_the_time_the_mac_slept(monkeypatch):
    mono, wall = [100.0], [5000.0]
    monkeypatch.setattr(awake.time, "monotonic", lambda: mono[0])
    monkeypatch.setattr(awake.time, "time", lambda: wall[0])
    w = awake.Stopwatch()
    mono[0] += 24 * 60                               # 24 min awake
    wall[0] += 24 * 60 + 4.5 * 3600                  # ... and 4.5 h asleep on the wall clock
    st = w.stats()
    assert st == {"wall_s": 24 * 60 + 16200.0, "awake_s": 1440.0, "asleep_s": 16200.0}


def test_a_finished_job_and_the_status_carry_wall_awake_and_asleep(mem, monkeypatch):
    monkeypatch.setattr(SP, "model", lambda: FakeModel())
    mem.ingest_document("w.md", "Maya Okonkwo met Daniel Ferreira.", source="w.md")
    assert mem.wait_for_extraction(30)
    body = mem.extraction_status()
    d = body["documents"][0]
    assert d["wall_s"] is not None and d["awake_s"] is not None and d["asleep_s"] is not None
    assert d["wall_s"] >= d["awake_s"] >= 0
    assert {"wall_s", "awake_s", "asleep_s"} <= set(body)
    row = mem._job_store().get("w.md")
    assert row["work_est"] >= 1 and "asleep_s" in row["report"]
