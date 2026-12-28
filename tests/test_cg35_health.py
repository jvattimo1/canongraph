"""cg35 — the health monitor (canongraph/health.py): one test per signal, each with a deliberate
break, plus the route and the fixes.

The signals are computed from the files beside a memory, so most tests build a synthetic data dir:
a real `extraction_jobs.sqlite` (the JobStore's own schema) and a minimal `log.sqlite` holding the
three tables the monitor reads (`document`, `document_version`, `event_log`).

DELIBERATE BREAKS (each applied to canongraph/health.py, the named test seen to FAIL, reverted):
  * probe_database: `ratio >= th["db_ratio_alert"]` → `ratio > 10**9`, and separately
    `ratio >= th["db_ratio_warn"]` → `ratio > 10**9`                            → test_database_ratio
  * probe_database: growth `content_same and` → `False and`                    → test_database_growth
  * probe_imports: the loop HAVING clause `COUNT(*) >= ?` → `COUNT(*) >= 10**9` → test_retry_loop_rows
  * probe_imports: `qage > th["queue_age_min"] * 60` → `qage > 10**9`           → test_import_queue_age
  * probe_extraction: `old[-1]["head"] == head` → `True`                        → test_stall_needs_a_still_log
  * probe_extraction: `age > th["backlog_age_h"] * 3600` → `age > 10**9`        → test_backlog_age
  * probe_sources: `not os.path.isdir(r)` → `False`                             → test_sources_unreachable
  * probe_memory: `v > th["rss_mb"]` → `v > 10**9`                              → test_memory_rss
  * probe_saturation: the delta → the running total                            → test_saturation_is_a_delta
  * probe_models: `reason or recent >= 3` → `recent >= 3`                       → test_models_unavailable
"""
import json
import os
import sqlite3
import time
from datetime import datetime, timedelta, timezone

import pytest

from canongraph import extraction_jobs as X
from canongraph import health as H


def _iso(seconds_ago: float) -> str:
    return (datetime.now(timezone.utc) - timedelta(seconds=seconds_ago)).isoformat()


@pytest.fixture()
def dd(tmp_path):
    d = tmp_path / "mem"
    d.mkdir()
    c = sqlite3.connect(d / "log.sqlite")
    c.executescript("""
        CREATE TABLE document (doc_id TEXT PRIMARY KEY, source TEXT, text TEXT NOT NULL);
        CREATE TABLE document_version (document_version_id TEXT PRIMARY KEY, doc_id TEXT);
        CREATE TABLE event_log (event_id INTEGER PRIMARY KEY, kind TEXT);
    """)
    c.execute("INSERT INTO document VALUES ('a.md', 'a.md', ?)", ("word " * 200,))
    c.execute("INSERT INTO document_version VALUES ('v1', 'a.md')")
    c.execute("INSERT INTO event_log (kind) VALUES ('x')")
    c.commit()
    c.close()
    js = X.JobStore(str(d / "extraction_jobs.sqlite"))
    js.close()
    return str(d)


def _js(dd):
    return X.JobStore(os.path.join(dd, "extraction_jobs.sqlite"))


def _sig(snap, key):
    return next(s for s in snap["signals"] if s["key"] == key)


def _collect(dd, hist=None, **kw):
    return H.collect(dd, hist or H.History(), rss=lambda pids: {}, **kw)


def test_a_healthy_memory_is_ok(dd):
    snap = _collect(dd)
    assert snap["status"] == "ok", snap["problems"]
    assert {s["key"] for s in snap["signals"]} == {
        "database", "import_failures", "retry_loop", "import_queue", "stalled", "backlog",
        "sources", "memory", "saturation", "models"}


# ── database ────────────────────────────────────────────────────────────────────────────────

def test_database_ratio(dd, monkeypatch):
    with open(os.path.join(dd, "log.sqlite"), "ab") as fh:     # bloat: 3 MB for 1 KB of text
        fh.truncate(3 * H.MB)
    monkeypatch.setenv("CG_HEALTH_DB_MIN_MB", "1")
    s = _sig(_collect(dd), "database")
    assert s["level"] == "alert" and s["fix"] == "compact_database", s
    assert s["value"]["ratio"] > 600
    monkeypatch.setenv("CG_HEALTH_DB_RATIO_ALERT", "1000000")    # below the alert line: a warning
    assert _sig(_collect(dd), "database")["level"] == "warn"
    monkeypatch.setenv("CG_HEALTH_DB_MIN_MB", "100")            # small memories never flagged
    assert _sig(_collect(dd), "database")["level"] == "ok"


def test_database_wal_not_checkpointed(dd, monkeypatch):
    with open(os.path.join(dd, "log.sqlite-wal"), "wb") as fh:
        fh.truncate(2 * H.MB)
    monkeypatch.setenv("CG_HEALTH_WAL_MB", "1")
    s = _sig(_collect(dd), "database")
    assert s["level"] == "warn" and "journal" in s["title"], s


def test_database_growth(dd, monkeypatch):
    hist = H.History()
    now = time.time()
    first = _collect(dd, hist, now=now - 1800)                     # 30 min ago: the baseline
    assert _sig(first, "database")["level"] == "ok"
    with open(os.path.join(dd, "log.sqlite"), "ab") as fh:
        fh.truncate(4 * H.MB)
    monkeypatch.setenv("CG_HEALTH_GROWTH_MB_H", "1")
    s = _sig(_collect(dd, hist, now=now), "database")
    assert s["level"] == "alert" and "on its own" in s["title"], s
    # the same growth WITH new content is not an anomaly
    hist2 = H.History()
    _collect(dd, hist2, now=now - 1800)
    c = sqlite3.connect(os.path.join(dd, "log.sqlite"))
    c.execute("INSERT INTO document VALUES ('b.md', 'b.md', 'more text')")
    c.execute("INSERT INTO document_version VALUES ('v2', 'b.md')")
    c.commit()
    c.close()
    with open(os.path.join(dd, "log.sqlite"), "ab") as fh:
        fh.truncate(8 * H.MB)
    assert "on its own" not in _sig(_collect(dd, hist2, now=now), "database")["title"]


# ── imports ─────────────────────────────────────────────────────────────────────────────────

def _fail(js, path, code="damaged", failure="permanent"):
    r = js.add_imports([path])[0]
    js.claim_import("t:1")
    js.finish_import(r["import_id"], "failed", reason="x", result={"reason_code": code},
                     failure=failure)
    return r["import_id"]


def test_import_failures_by_reason(dd, monkeypatch):
    js = _js(dd)
    for i in range(4):
        _fail(js, f"/docs/f{i}.docx", "damaged")
    _fail(js, "/docs/busy.pdf", "file_busy", "transient")
    monkeypatch.setenv("CG_HEALTH_FAILURES", "3")
    s = _sig(_collect(dd), "import_failures")
    assert s["level"] == "warn" and s["value"]["by_reason"] == {"damaged": 4, "file_busy": 1}
    assert s["fix"] == "retry_failed" and s["value"]["retryable"] == 1


def test_retry_loop_rows(dd):
    """The 32k-row storm: one path, a new row per attempt (what cg33 stopped — a regression of it
    must be loud)."""
    js = _js(dd)
    for i in range(6):
        js.add_imports(["/docs/broken.xlsx"], req_doc_id=f"d{i}")
    assert _sig(_collect(dd), "retry_loop")["level"] == "alert"


def test_retry_loop_attempts_only_count_failures(dd):
    js = _js(dd)
    # a healthy file read 12 times (edited and re-read) is NOT a loop
    for _ in range(12):
        r = js.add_imports(["/docs/edited.md"])[0]
        js.claim_import("t:1")
        js.finish_import(r["import_id"], "searchable", doc_id="edited.md")
    assert _sig(_collect(dd), "retry_loop")["level"] == "ok"
    # a failed row with 12 attempts is
    with js._lock:
        js._conn.execute("UPDATE import_item SET state='failed', attempts=12")
    assert _sig(_collect(dd), "retry_loop")["level"] == "alert"


def test_import_queue_age(dd):
    js = _js(dd)
    js.add_imports(["/docs/a.pdf", "/docs/b.pdf"])
    assert _sig(_collect(dd), "import_queue")["level"] == "ok"     # just queued
    with js._lock:
        js._conn.execute("UPDATE import_item SET requested_at=?", (_iso(3 * 3600),))
    s = _sig(_collect(dd), "import_queue")
    assert s["level"] == "warn" and s["value"]["queued"] == 2 and s["fix"] == "restart_worker"


def test_import_queue_growth(dd):
    js = _js(dd)
    hist = H.History()
    now = time.time()
    for i in range(5):
        js.add_imports([f"/docs/g{i}.md"])
        snap = _collect(dd, hist, now=now - 1500 + i * 300)
    assert _sig(snap, "import_queue")["title"] == "The import queue keeps growing"


# ── extraction ──────────────────────────────────────────────────────────────────────────────

def _running(dd, started_ago):
    js = _js(dd)
    js.enqueue("a.md", "v1")
    js.claim("a.md", "v1", "t:1")
    with js._lock:
        js._conn.execute("UPDATE extraction_job SET started_at=?", (_iso(started_ago),))


def test_stall_needs_a_still_log(dd):
    _running(dd, 40 * 60)
    hist = H.History()
    now = time.time()
    _collect(dd, hist, now=now - 25 * 60)          # 25 min ago the log head was the same
    s = _sig(_collect(dd, hist, now=now), "stalled")
    assert s["level"] == "alert" and s["fix"] == "restart_worker", s
    # the log MOVED since then: slow, not stuck
    hist2 = H.History()
    _collect(dd, hist2, now=now - 25 * 60)
    c = sqlite3.connect(os.path.join(dd, "log.sqlite"))
    c.execute("INSERT INTO event_log (kind) VALUES ('y')")
    c.commit()
    c.close()
    assert _sig(_collect(dd, hist2, now=now), "stalled")["level"] == "ok"


def test_stall_without_history_needs_twice_the_threshold(dd):
    _running(dd, 25 * 60)
    assert _sig(_collect(dd), "stalled")["level"] == "ok"
    _running(dd, 50 * 60)
    assert _sig(_collect(dd), "stalled")["level"] == "alert"


def test_backlog_age(dd):
    js = _js(dd)
    js.enqueue("a.md", "v1")
    assert _sig(_collect(dd), "backlog")["level"] == "ok"
    with js._lock:
        js._conn.execute("UPDATE extraction_job SET requested_at=?", (_iso(9 * 3600),))
    assert _sig(_collect(dd), "backlog")["level"] == "warn"
    js.set_paused(True)                              # paused: said, never flagged
    s = _sig(_collect(dd), "backlog")
    assert s["level"] == "ok" and s["title"] == "Extraction is paused"


# ── sources, memory, saturation, models ─────────────────────────────────────────────────────

def test_sources_unreachable(dd, tmp_path):
    root = tmp_path / "watched"
    root.mkdir()
    c = sqlite3.connect(os.path.join(dd, "document_sources.sqlite"))
    c.execute("CREATE TABLE document_source (doc_id TEXT PRIMARY KEY, path TEXT, root TEXT, "
              "state TEXT, sha256 TEXT, watch_id TEXT, updated_at REAL)")
    c.execute("INSERT INTO document_source VALUES ('a.md', ?, ?, 'present', NULL, 'w1', 0)",
              (str(root / "a.md"), str(root)))
    c.commit()
    c.close()
    assert _sig(_collect(dd), "sources")["level"] == "ok"
    root.rmdir()                                      # the drive went away
    s = _sig(_collect(dd), "sources")
    assert s["level"] == "warn" and s["fix"] == "reconnect_source" and \
        s["value"]["unreachable"] == 1


def test_memory_rss(dd, monkeypatch):
    monkeypatch.setenv("CG_HEALTH_RSS_MB", "1000")
    procs = {"engine": 1, "extract worker": 2}
    s = H.collect(dd, H.History(), procs=procs, rss=lambda p: {1: 400.0, 2: 1500.0})
    m = _sig(s, "memory")
    assert m["level"] == "warn" and m["fix"] == "restart_worker" and "extract worker" in m["detail"]
    s = H.collect(dd, H.History(), procs=procs, rss=lambda p: {1: 1500.0, 2: 10.0})
    assert _sig(s, "memory")["fix"] == "pause_extraction"


def test_rss_of_reads_this_process():
    got = H.rss_of([os.getpid()])
    assert got.get(os.getpid(), 0) > 1


def test_saturation_is_a_delta(dd):
    hist = H.History()
    s1 = _collect(dd, hist, lane_stats={"busy": 5, "heavy": 10})
    assert _sig(s1, "saturation")["level"] == "warn"
    s2 = _collect(dd, hist, lane_stats={"busy": 5, "heavy": 12})   # nothing new refused
    assert _sig(s2, "saturation")["level"] == "ok"


def test_models_unavailable(dd):
    s = _sig(_collect(dd, model_reason="ImportError: onnxruntime"), "models")
    assert s["level"] == "alert"
    js = _js(dd)                                   # or: imports failing because of it
    for i in range(3):
        iid = js.add_imports([f"/docs/m{i}.md"])[0]["import_id"]
        js.claim_import("t:1")
        js.finish_import(iid, "failed", reason="RuntimeError: ONNX embedder unavailable",
                         result={"reason_code": "engine_error"}, failure="transient")
    assert _sig(_collect(dd), "models")["level"] == "alert"


def test_lanes_stats_sum_the_middleware_counters():
    from canongraph import lanes
    a = lanes.LanesMiddleware(lambda *a: None)
    before = lanes.stats()["busy"]
    a.stats["busy"] += 2
    assert lanes.stats()["busy"] == before + 2


# ── the route, the monitor, the fixes ───────────────────────────────────────────────────────

@pytest.fixture()
def engine(tmp_path, monkeypatch):
    monkeypatch.setenv("CANONGRAPH_HOME", str(tmp_path / "home"))
    for v in ("CG_TOPOLOGY", "CG_DATA_DIR", "CG_BACKEND", "CANONGRAPH_PROFILE", "CG_TOKENS",
              "CG_AUTH_TOKEN", "CG_READ_ONLY"):
        monkeypatch.delenv(v, raising=False)
    monkeypatch.setenv("CG_EXTRACTION_MODE", "inline")
    from canongraph import server as S
    S._reset_backend()
    H._MONITOR = None
    S.ingest_document("note.md", "Halvard Maritime Analytics builds Tidewatch.", source="note.md")
    yield S
    S._reset_backend()
    H._MONITOR = None


def test_route_serves_the_last_snapshot_never_computes(engine, monkeypatch):
    from starlette.testclient import TestClient
    calls = []
    real = H.collect
    monkeypatch.setattr(H, "collect", lambda *a, **k: calls.append(1) or real(*a, **k))
    monkeypatch.setattr(H.Monitor, "ensure", lambda self: None)     # no timer in this test
    cl = TestClient(engine.build_rest_app())
    r = cl.get("/v1/health").json()
    assert r["status"] == "starting" and not calls
    H.monitor(engine).tick()                                           # the timer's work
    r = cl.get("/v1/health").json()
    assert r["status"] in ("ok", "warn", "alert") and len(r["signals"]) == 10
    assert len(calls) == 1                                             # the GET computed nothing


def test_health_is_a_light_route():
    from canongraph import lanes
    assert not lanes.is_heavy("GET", "/v1/health")


def test_fix_retry_failed_and_pause(engine):
    from starlette.testclient import TestClient
    js = engine._job_store()
    _fail(js, "/nowhere/x.docx", "damaged")
    cl = TestClient(engine.build_rest_app())
    r = cl.post("/v1/health/fix", json={"action": "retry_failed"})
    assert r.status_code == 200 and r.json()["retried"] == 1
    r = cl.post("/v1/health/fix", json={"action": "pause_extraction"}).json()
    assert r["paused"] is True and js.paused()
    assert cl.post("/v1/health/fix", json={"action": "rm -rf"}).status_code == 400


def test_fix_compact_queues_a_worker_task_in_process_mode(engine, monkeypatch):
    from canongraph import bgworker
    monkeypatch.setattr(engine, "_process_mode", lambda: True)
    started = []
    monkeypatch.setattr(bgworker, "ensure", lambda r, lane: started.append(lane))
    out = H.fix(engine, "compact_database")
    js = engine._job_store()
    assert out["queued"] and js.task_pending("vacuum") and started == ["extract"]


def test_the_vacuum_task_runs_in_the_worker(engine):
    from canongraph import bgworker
    js = engine._job_store()
    tid = js.add_task("vacuum")
    task = js.claim_task("t:1")
    assert task["task_id"] == tid
    bgworker._run_task(engine, js, task)
    assert js.get_control("vacuum")["state"] == "done"
    row = js._conn.execute("SELECT state FROM task WHERE task_id=?", (tid,)).fetchone()
    assert row["state"] == "done"


def test_restart_worker_without_worker_processes_says_so(engine):
    assert H.fix(engine, "restart_worker")["restarted"] == 0


def test_fix_is_write_gated(engine, monkeypatch):
    from starlette.testclient import TestClient
    monkeypatch.setenv("CG_AUTH_TOKEN", "secret")
    monkeypatch.setenv("CG_READ_ONLY", "1")
    try:
        cl = TestClient(engine.build_http_app())
        r = cl.post("/api/v1/health/fix", headers={"Authorization": "Bearer secret"},
                    json={"action": "pause_extraction"})
        assert r.status_code == 403
        assert not engine._job_store().paused()
        r = cl.get("/api/v1/health", headers={"Authorization": "Bearer secret"})
        assert r.status_code == 200
    finally:
        # build_http_app under CG_READ_ONLY drops the MCP write tools process-wide: put them back
        # (a later test file would otherwise find no write tool registered)
        monkeypatch.delenv("CG_READ_ONLY", raising=False)
        engine._register_write_tools()


def test_content_is_reread_at_most_every_ten_minutes(dd):
    """The one costly read (every document's text) is not redone on every tick of an import."""
    hist = H.History()
    now = time.time()
    first = _sig(_collect(dd, hist, now=now), "database")["value"]["content_bytes"]
    c = sqlite3.connect(os.path.join(dd, "log.sqlite"))
    c.execute("INSERT INTO document VALUES ('b.md', 'b.md', ?)", ("more " * 500,))
    c.execute("INSERT INTO document_version VALUES ('v2', 'b.md')")
    c.commit()
    c.close()
    assert _sig(_collect(dd, hist, now=now + 60), "database")["value"]["content_bytes"] == first
    later = _sig(_collect(dd, hist, now=now + 700), "database")["value"]["content_bytes"]
    assert later == first + len("more " * 500)
