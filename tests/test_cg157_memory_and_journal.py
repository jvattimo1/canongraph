"""cg157 — the extract worker's width by memory, lane-worker recycling, and the database journal.

Invented data only; no model is loaded (the width and recycling read fake memory figures).

DELIBERATE BREAKS (each applied, the named test seen to FAIL, reverted):
  * spotter.parallel_width: drop `width = min(cores, mem)` (cores only)
        -> test_width_is_bounded_by_the_memory_budget
  * spotter.parallel_width: `press == "critical"` branch removed
        -> test_width_steps_down_under_pressure
  * spotter._rss_cap: `_RSS_CAP = max(1, cur - 1)` -> `_RSS_CAP = cur`
        -> test_width_steps_down_at_document_boundaries_while_over_budget
  * bgworker._run_extract: the `_should_recycle` return removed
        -> test_extract_lane_recycles_after_a_document_when_over_its_limit
  * bgworker._forget_recycled: `_drop_start` call removed
        -> test_a_recycled_exit_does_not_count_toward_the_back_off
  * SqliteLogStore._transaction: the `self.maybe_checkpoint()` call removed
        -> test_journal_stays_bounded_with_a_writer_and_overlapping_readers (WAL > 150 MB)
  * health.fix: `busy = _import_running(js)` -> `busy = False`
        -> test_compact_during_an_import_empties_the_journal_and_says_the_vacuum_waits
"""
import os
import threading
import time

import pytest

from canongraph import bgworker, spotter, sysmem
from canongraph import extraction_jobs as X
from canongraph import health as H
from canongraph.backends.sqlite_log_store import SqliteLogStore

GB = 1024 * 1024 * 1024


@pytest.fixture
def extract_lane(monkeypatch):
    for k in ("CG_SPOTTER_PARALLEL", "CG_EXTRACT_MEM_BUDGET_MB", "CG_EXTRACT_MEM_SHARE",
              "CG_SPOTTER_CALL_MB", "CG_SPOTTER_BASE_MB", "CG_SWAP_WARN_SHARE",
              "CG_SWAP_CRITICAL_SHARE", "CG_WORKER_RECYCLE_MB", "CG_WORKER_RECYCLE_EVERY",
              "CG_SPOTTER_THREADS", "CG_ONNX_THREADS"):
        monkeypatch.delenv(k, raising=False)
    monkeypatch.setenv("CG_WORKER_LANE", "extract")
    monkeypatch.setattr(spotter, "_cores", lambda: 18)
    spotter._reset_for_tests()
    state = {"sys": {"physical": 36 * GB, "swap_used": 0, "swap_total": 0, "kernel_level": 1},
             "rss": 2000.0}
    monkeypatch.setattr(sysmem, "system", lambda fresh=False: dict(state["sys"]))
    monkeypatch.setattr(sysmem, "rss_mb", lambda pid=None: state["rss"])
    monkeypatch.setattr(sysmem, "footprint_mb", lambda pid=None: state["rss"])   # cg196: what the recycle reads
    yield state
    spotter._reset_for_tests()


# ── width ─────────────────────────────────────────────────────────────────────────────────────

def test_width_keeps_the_cores_width_when_memory_is_plentiful(extract_lane):
    assert spotter.parallel_width() == 6            # 25% of 36 GB fits 9 reads; the cores say 6
    d = spotter.width_decision()
    assert d["cores"] == 6 and d["memory"] == 9 and d["pressure"] == "ok"


def test_width_is_bounded_by_the_memory_budget(extract_lane):
    extract_lane["sys"]["physical"] = 16 * GB       # budget 4 GB: (4096 - 1400) // 850 = 3
    assert spotter.parallel_width() == 3
    extract_lane["sys"]["physical"] = 8 * GB        # budget 2 GB: below one read -> still 1
    assert spotter.parallel_width() == 1


def test_width_steps_down_under_pressure(extract_lane):
    extract_lane["sys"]["swap_used"] = 10 * GB      # >= 25% of 36 GB in swap: warn -> halved
    assert spotter.parallel_width() == 3
    extract_lane["sys"]["swap_used"] = 20 * GB      # >= 50%: critical -> 1
    assert spotter.parallel_width() == 1
    extract_lane["sys"]["swap_used"] = 0
    extract_lane["sys"]["kernel_level"] = 4         # the kernel's own critical level
    assert spotter.parallel_width() == 1
    extract_lane["sys"]["kernel_level"] = 2
    assert spotter.parallel_width() == 3


def test_width_steps_down_at_document_boundaries_while_over_budget(extract_lane):
    extract_lane["rss"] = 10_000.0                  # over the 9 GB budget at every boundary
    got = [spotter.parallel_width() for _ in range(8)]
    assert got == [5, 4, 3, 2, 1, 1, 1, 1]          # one step per document, never below 1
    extract_lane["rss"] = 2000.0                    # the arena keeps what it took: no step back up
    assert spotter.parallel_width() == 1


def test_env_override_and_other_processes(extract_lane, monkeypatch):
    extract_lane["sys"]["swap_used"] = 30 * GB
    monkeypatch.setenv("CG_SPOTTER_PARALLEL", "4")
    assert spotter.parallel_width() == 4            # the override still wins
    monkeypatch.delenv("CG_SPOTTER_PARALLEL")
    monkeypatch.setenv("CG_WORKER_LANE", "ingest")
    assert spotter.parallel_width() == 1
    assert spotter.probe_width() == 1


def test_probe_width_follows_the_memory_width(extract_lane):
    assert spotter.probe_width() == 3
    extract_lane["sys"]["swap_used"] = 20 * GB
    assert spotter.probe_width() == 1


def test_intra_op_threads_do_not_follow_the_memory_width(extract_lane):
    extract_lane["sys"]["swap_used"] = 20 * GB      # width 1 now; the sessions live on
    assert spotter.intra_op_threads() == 3          # 18 cores / the cores' width of 6


def test_a_failed_memory_reading_keeps_the_cores_width(extract_lane, monkeypatch):
    def boom(fresh=False):
        raise OSError("no sysctl")
    monkeypatch.setattr(sysmem, "system", boom)
    assert spotter.parallel_width() == 6


# ── sysmem ────────────────────────────────────────────────────────────────────────────────────

def test_parse_swapusage():
    got = sysmem.parse_swapusage(
        "total = 21504.00M  used = 20229.50M  free = 1274.50M  (encrypted)")
    assert got["total"] == 21504 * sysmem.MB and got["free"] == int(1274.5 * sysmem.MB)
    assert sysmem.parse_swapusage("") is None


def test_pressure_levels(monkeypatch):
    for k in ("CG_SWAP_WARN_SHARE", "CG_SWAP_CRITICAL_SHARE"):
        monkeypatch.delenv(k, raising=False)
    base = {"physical": 32 * GB, "swap_used": 0, "swap_total": 0, "kernel_level": None}
    assert sysmem.pressure(base) == "ok"
    assert sysmem.pressure({**base, "swap_used": 8 * GB}) == "warn"
    assert sysmem.pressure({**base, "swap_used": 16 * GB}) == "critical"
    assert sysmem.pressure({**base, "kernel_level": 2}) == "warn"
    assert sysmem.pressure({**base, "kernel_level": 4}) == "critical"
    assert sysmem.pressure({"physical": None, "swap_used": None, "kernel_level": None}) == "ok"


def test_rss_of_this_process_is_read():
    mb = sysmem.rss_mb()
    assert mb is None or mb > 1


# ── recycling ─────────────────────────────────────────────────────────────────────────────────

def test_should_recycle(extract_lane, monkeypatch):
    monkeypatch.setenv("CG_WORKER_RECYCLE_EVERY", "3")
    assert bgworker.recycle_limit_mb("extract") == pytest.approx(36 * 1024 * 0.25)
    assert bgworker.recycle_limit_mb("ingest") == pytest.approx(36 * 1024 * 0.125)
    assert not bgworker._should_recycle("extract", 2, rss=20_000)     # too soon
    assert not bgworker._should_recycle("extract", 3, rss=5_000)      # under its limit
    assert bgworker._should_recycle("extract", 3, rss=10_000)
    assert bgworker._should_recycle("ingest", 3, rss=5_000)
    monkeypatch.setenv("CG_WORKER_RECYCLE_MB", "0")
    assert not bgworker._should_recycle("extract", 99, rss=10 ** 6)  # switched off


class _FakeStore:
    def __init__(self, path):
        self.db_path = path
        self.checkpoints = 0

    def maybe_checkpoint(self):
        self.checkpoints += 1


class _FakeS:
    def __init__(self, js, store):
        self.js, self.store, self.read = js, store, []

    def _job_store(self):
        return self.js

    def _store(self):
        return self.store

    def _flush_linked(self):
        pass

    def _run_spotter_for_job(self, js, doc_id, version, conductor=True, batched=True):
        self.read.append(doc_id)
        js.finish(doc_id, version, X.DONE, report={"ran": True})

    def _after_extraction_batch(self, batch):
        pass

    def _run_import_item(self, js, item):
        self.read.append(item)


@pytest.fixture
def lane_js(tmp_path, monkeypatch):
    from canongraph import project
    monkeypatch.setattr(project, "PENDING_SINK", None)
    monkeypatch.setattr(bgworker, "_STOP", threading.Event())
    js = X.JobStore(str(tmp_path / "extraction_jobs.sqlite"))
    for i in range(6):
        js.enqueue(f"doc-{i}.md", None)
    yield js
    js.close()


def test_extract_lane_recycles_after_a_document_when_over_its_limit(extract_lane, lane_js,
                                                                     tmp_path, monkeypatch):
    monkeypatch.setenv("CG_WORKER_RECYCLE_EVERY", "2")
    monkeypatch.setenv("CG_BATCH_SETTLE", "0")
    monkeypatch.setattr(bgworker, "_idle_limit", lambda: 0.0)   # a broken lane still returns
    extract_lane["rss"] = 12_000.0
    S = _FakeS(lane_js, _FakeStore(str(tmp_path / "log.sqlite")))
    assert bgworker.run_extract(S) == "recycle"
    assert len(S.read) == 2                          # at the bound, not before
    assert S.store.checkpoints == 2                  # the journal is kept short between documents
    # the rest is still queued for the restarted worker, and the batch is handed over
    assert lane_js.counts().get(X.QUEUED) == 4
    assert sorted(lane_js.get_control("batch_pending")) == ["doc-0.md", "doc-1.md"]


def test_extract_lane_does_not_recycle_under_its_limit(extract_lane, lane_js, tmp_path,
                                                       monkeypatch):
    monkeypatch.setenv("CG_WORKER_RECYCLE_EVERY", "1")
    monkeypatch.setenv("CG_WORKER_IDLE_EXIT", "5")
    monkeypatch.setenv("CG_BATCH_SETTLE", "0")
    monkeypatch.setattr(bgworker, "_idle_limit", lambda: 0.0)
    extract_lane["rss"] = 3_000.0
    S = _FakeS(lane_js, _FakeStore(str(tmp_path / "log.sqlite")))
    assert bgworker.run_extract(S) is None
    assert len(S.read) == 6


def test_ingest_lane_recycles(extract_lane, tmp_path, monkeypatch):
    monkeypatch.setenv("CG_WORKER_RECYCLE_EVERY", "1")
    monkeypatch.setattr(bgworker, "_STOP", threading.Event())
    extract_lane["rss"] = 6_000.0                    # over the ingest lane's 4.5 GB

    class JS:
        def recover_imports(self):
            pass

        def claim_import(self, owner):
            return {"path": "/invented/a.md"}
    S = _FakeS(JS(), _FakeStore(str(tmp_path / "log.sqlite")))
    assert bgworker.run_ingest(S) == "recycle" and len(S.read) == 1


class _DeadProc:
    def __init__(self, code):
        self.code, self.pid = code, 4242

    def poll(self):
        return self.code


def test_a_recycled_exit_does_not_count_toward_the_back_off(monkeypatch):
    dd = "/invented/memory"
    monkeypatch.setattr(bgworker, "_PROCS", {})
    monkeypatch.setattr(bgworker, "_STARTS", {})
    now = time.monotonic()
    for i, code in enumerate((bgworker.RECYCLE_EXIT, bgworker.RECYCLE_EXIT, bgworker.RECYCLE_EXIT)):
        p = _DeadProc(code)
        p._cg_started = now - i
        bgworker._STARTS.setdefault(dd, []).append(p._cg_started)
        bgworker._PROCS[(dd, f"lane{i}")] = p
    crashed = _DeadProc(1)
    crashed._cg_started = now - 10
    bgworker._STARTS[dd].append(crashed._cg_started)
    bgworker._PROCS[(dd, "other")] = crashed
    assert not bgworker._restart_allowed(dd)         # four young starts: backing off
    bgworker._forget_recycled()
    assert bgworker._STARTS[dd] == [now - 10]        # only the crash still counts
    assert list(bgworker._PROCS) == [(dd, "other")]
    assert bgworker._restart_allowed(dd)


def test_vacuum_waits_behind_documents(tmp_path):
    js = X.JobStore(str(tmp_path / "extraction_jobs.sqlite"))
    try:
        js.add_task("vacuum")
        js.enqueue("doc.md", None)
        assert js.claim_task("t:1", *bgworker._heavy_deferral()) is None
        assert js.claim_task("t:1")["kind"] == "vacuum"     # nothing waiting: it runs
    finally:
        js.close()


# ── the journal ───────────────────────────────────────────────────────────────────────────────

def _ev(i):
    return {"kind": "entity", "entity_type": "organization", "entity_key": f"Invented Org {i}",
            "payload": {"properties": {"name": f"Invented Org {i}", "note": "n" * 300}}}


def _store(tmp_path):
    s = SqliteLogStore(str(tmp_path / "log.sqlite"), resolution={"organization": ["name"]},
                       entity_types=["organization"], relationships={})
    s.init_schema()
    return s


def _wal_under_load(tmp_path, seconds):
    s = _store(tmp_path)
    for i in range(150):
        s.append_events([_ev(i * 10 + k) for k in range(10)])
    stop = threading.Event()
    peak = [0]

    def writer():
        i = 100_000
        while not stop.is_set():
            s.append_events([_ev(i * 10 + k) for k in range(5)])
            i += 1

    def reader():
        # a slow read (the whole log, sorted three times over) — the readers overlap
        while not stop.is_set():
            s.query("SELECT e.event_id, length(e.payload) FROM event_log e, "
                    "(SELECT 1 UNION ALL SELECT 2 UNION ALL SELECT 3) x ORDER BY e.payload")

    ts = [threading.Thread(target=writer)]
    for k in range(3):
        ts.append(threading.Thread(target=reader))
    for t in ts:
        t.start()
        time.sleep(0.05)
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        peak[0] = max(peak[0], s.wal_bytes())
        time.sleep(0.05)
    stop.set()
    for t in ts:
        t.join()
    return s, peak[0]


def test_journal_stays_bounded_with_a_writer_and_overlapping_readers(tmp_path, monkeypatch):
    monkeypatch.setenv("CG_STORE_READERS", "1")
    monkeypatch.setenv("CG_WAL_CHECKPOINT_S", "0.2")
    monkeypatch.setenv("CG_WAL_TRUNCATE_MB", "8")
    s, peak = _wal_under_load(tmp_path, 4.0)
    try:
        # without the timed checkpoint this passes 300 MB in four seconds (measured)
        assert peak < 64 * 1024 * 1024, peak
        assert s._ckpt_last is not None
    finally:
        s.close()


def test_journal_size_limit_is_set(tmp_path, monkeypatch):
    monkeypatch.setenv("CG_WAL_SIZE_LIMIT_MB", "32")
    s = _store(tmp_path)
    try:
        assert s._conn.execute("PRAGMA journal_size_limit").fetchone()[0] == 32 * 1024 * 1024
    finally:
        s.close()


def test_checkpoint_truncates_and_reports(tmp_path):
    s = _store(tmp_path)
    try:
        for i in range(20):
            s.append_events([_ev(i)])
        assert s.wal_bytes() > 0
        out = s.checkpoint("TRUNCATE", 1000)
        assert out["busy"] is False and out["wal_bytes_after"] == 0
        with pytest.raises(ValueError):
            s.checkpoint("NOPE")
    finally:
        s.close()


def test_checkpoint_never_runs_inside_a_transaction(tmp_path):
    s = _store(tmp_path)
    try:
        with s.exclusive():
            assert s.checkpoint("TRUNCATE", 0)["skipped"] == "inside a transaction"
    finally:
        s.close()


def test_a_read_session_ends_its_read_transaction(tmp_path, monkeypatch):
    monkeypatch.setenv("CG_STORE_READERS", "1")
    s = _store(tmp_path)
    try:
        with s.read_session() as conn:
            conn.execute("BEGIN")
            conn.execute("SELECT COUNT(*) FROM event_log").fetchone()
            assert conn.in_transaction
        assert not conn.in_transaction
    finally:
        s.close()


# ── the health fix ────────────────────────────────────────────────────────────────────────────

class _Engine:
    def __init__(self, js, store, process):
        self.js, self.store, self.process = js, store, process

    def _job_store(self):
        return self.js

    def _store(self):
        return self.store

    def _process_mode(self):
        return self.process

    def _resolved(self):
        return None


@pytest.fixture
def no_monitor(monkeypatch):
    class M:
        def now(self):
            pass
    monkeypatch.setattr(H, "monitor", lambda S: M())


def test_compact_during_an_import_empties_the_journal_and_says_the_vacuum_waits(
        tmp_path, monkeypatch, no_monitor):
    s = _store(tmp_path)
    js = X.JobStore(str(tmp_path / "extraction_jobs.sqlite"))
    try:
        for i in range(20):
            s.append_events([_ev(i)])
        js.enqueue("doc.md", None)                   # an import is under way
        monkeypatch.setattr(bgworker, "ensure", lambda r, lane: None)
        out = H.fix(_Engine(js, s, True), "compact_database")
        assert out["journal_emptied"] is True and s.wal_bytes() == 0
        assert out["vacuum"] == "after_import" and out["queued"] is True
        assert "waits until the import has finished" in out["note"]
        assert js.task_pending("vacuum")
        out = H.fix(_Engine(js, s, False), "compact_database")     # no worker processes
        assert out["queued"] is False and "run Compact again" in out["note"]
    finally:
        js.close()
        s.close()


def test_compact_when_idle_queues_the_vacuum_as_before(tmp_path, monkeypatch, no_monitor):
    s = _store(tmp_path)
    js = X.JobStore(str(tmp_path / "extraction_jobs.sqlite"))
    try:
        monkeypatch.setattr(bgworker, "ensure", lambda r, lane: None)
        out = H.fix(_Engine(js, s, True), "compact_database")
        assert out["queued"] is True and "note" not in out and js.task_pending("vacuum")
    finally:
        js.close()
        s.close()


def test_compact_says_when_readers_kept_the_journal_busy(tmp_path, monkeypatch, no_monitor):
    s = _store(tmp_path)
    js = X.JobStore(str(tmp_path / "extraction_jobs.sqlite"))
    try:
        js.enqueue("doc.md", None)
        monkeypatch.setattr(bgworker, "ensure", lambda r, lane: None)
        monkeypatch.setattr(s, "checkpoint", lambda mode, wait_ms=None, blocking=True:
                            {"mode": mode, "busy": True})
        out = H.fix(_Engine(js, s, True), "compact_database")
        assert out["journal_emptied"] is False
        assert out["note"].startswith("The journal could not be emptied right now")
    finally:
        js.close()
        s.close()


def test_idle_work_follows_the_kernel_level_not_old_swap():
    from canongraph import sysmem
    G = 1024 ** 3
    high_swap = {"physical": 36 * G, "swap_used": 10 * G, "swap_total": 11 * G}
    assert sysmem.pressure({**high_swap, "kernel_level": 1}) == "warn"            # the worker's width: unchanged
    assert sysmem.pressed_for_idle_work({**high_swap, "kernel_level": 1}) is False
    assert sysmem.pressed_for_idle_work({**high_swap, "kernel_level": 2}) is True
    assert sysmem.pressed_for_idle_work({**high_swap, "kernel_level": None}) is True
    assert sysmem.pressed_for_idle_work({"physical": 36 * G, "swap_used": 20 * G, "swap_total": 21 * G, "kernel_level": 1}) is True
    assert sysmem.pressed_for_idle_work({"physical": 36 * G, "swap_used": 0, "swap_total": 0, "kernel_level": 1}) is False
