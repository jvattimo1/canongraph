"""cg165 — the last document of a large import never finished.

1. One gate for model reads in a process (canongraph/readgate.py): nested / parallel
   `extract_many` / `read_many` calls never run more encoder reads at once than the width.
2. A restart resumes: answers reach the content cache as they are produced, so a worker replaced
   mid-document leaves them for the next one.
3. A document that keeps taking the worker down finishes anyway (`starts`, narrow -> slices ->
   remembered answers only -> closed), with a plain-words note.
4. `worker_exit` / `worker_stop` lines: why a worker was replaced.
5. `/v1/graph2`: the first decisions-at-risk count never holds a request; a saved count serves
   across a restart, never across a rewrite.
E. A run from source never writes to the app's log folder unless asked.

Invented data only; fake encoders, no model weights.

DELIBERATE BREAKS (applied, the named test failed, restored):
  * gliner_onnx: `self._encoder = encoder` (no gate) -> every test using `_fake` (the
    constructor no longer gates); test_without_the_gate_the_same_reads_overlap shows the same
    reads ungated reach a peak above the width.
  * spotter._raw_many: cache written only after `_model_read` returns (no sink) ->
    test_a_restart_reads_only_what_was_never_answered (second run 40 encoder calls).
  * extraction_jobs.enqueue: `starts=0` unconditionally -> test_starts_survive_a_requeue_*.
  * server._read_plan: always "normal" -> the three plan tests through `_run_spotter_for_job`.
  * bgworker.ensure without `_log_exit` -> test_a_replaced_worker_always_has_its_exit_line.
  * graph2.decisions_at_risk without the allow_building branch -> test_first_count_never_holds.
  * enginelog.log_dir without the frozen check -> test_a_source_run_never_logs_to_the_app_folder.
"""
import json
import os
import socket
import subprocess
import sys
import threading
import time

import pytest

from canongraph import extract_cache as XC
from canongraph import extraction_jobs as XJ
from canongraph import readgate as RG
from canongraph import spotter as SP


@pytest.fixture(autouse=True)
def _clean():
    SP._reset_for_tests()
    yield
    SP._reset_for_tests()


# ── 1. one gate ───────────────────────────────────────────────────────────────────────────────

def _fake(delay=0.01, die_after=None):
    """A GLiNER2Onnx with a fake encoder (tests/test_cg31_extract_perf) that counts the encoder
    calls in flight; `die_after`: raise after that many calls (a simulated kill)."""
    from tests.test_cg31_extract_perf import _model
    m = _model()
    assert getattr(m._encoder, "_cg_gated", False), "GLiNER2Onnx must gate its encoder"
    inner = m._encoder.__wrapped__
    st = {"now": 0, "peak": 0, "calls": 0}
    lock = threading.Lock()

    class Killed(BaseException):
        pass

    def enc(ids, mask=None):
        with lock:
            st["calls"] += 1
            if die_after is not None and st["calls"] > die_after:
                raise Killed()
            st["now"] += 1
            st["peak"] = max(st["peak"], st["now"])
        try:
            time.sleep(delay)
            return inner(ids, mask)
        finally:
            with lock:
                st["now"] -= 1
    m._encoder = RG.gated(enc)
    return m, st, Killed


def _schema(m):
    from tests.test_cg31_extract_perf import _schema as s
    return s(m)


TEXTS = [f"Dana joined Acme number {i}" if i % 2 else f"Marcus leads the team at Acme {i}"
         for i in range(40)]


def _nested_reads(m, width_env, monkeypatch):
    monkeypatch.setenv("CG_SPOTTER_PARALLEL", str(width_env))
    monkeypatch.setattr(SP, "model", lambda: m)
    s = _schema(m)
    s.build()
    out = {}

    def doc(k):
        # a document pass: its own pool of `width` threads, each an extract_many over a slice
        from concurrent.futures import ThreadPoolExecutor
        w = SP.parallel_width()
        parts = [TEXTS[i::w] for i in range(w)]
        with ThreadPoolExecutor(max_workers=w) as ex:
            out[("doc", k)] = list(ex.map(lambda p: SP.extract_many(p, s, threshold=0.6), parts))

    def probe(k):
        # a whole-memory probe at the same time (its own `read_many` pool)
        out[("probe", k)] = SP.read_many(TEXTS, s, 0.6, width=3)
    ts = [threading.Thread(target=doc, args=(k,)) for k in range(2)] + \
        [threading.Thread(target=probe, args=(k,)) for k in range(2)]
    for t in ts:
        t.start()
    for t in ts:
        t.join(60)
    return out


def test_nested_reads_never_exceed_the_width(monkeypatch):
    m, st, _k = _fake()
    _nested_reads(m, 2, monkeypatch)
    assert st["calls"] >= 4 * len(TEXTS)
    assert st["peak"] <= 2, st
    assert RG.stats()["peak"] <= 2


def test_without_the_gate_the_same_reads_overlap(monkeypatch):
    """The test above can fail: the same work with the gate bypassed runs more than 2 at once."""
    m, st, _k = _fake()
    raw = m._encoder.__wrapped__
    m._encoder = raw                               # ungated
    _nested_reads(m, 2, monkeypatch)
    assert st["peak"] > 2


def test_the_gate_follows_the_width_and_output_is_unchanged(monkeypatch):
    m, st, _k = _fake(delay=0)
    monkeypatch.setattr(SP, "model", lambda: m)
    s = _schema(m)
    monkeypatch.setenv("CG_SPOTTER_PARALLEL", "1")
    one = SP.extract_many(TEXTS[:8], s, threshold=0.6)
    assert RG.stats()["capacity"] == 1
    monkeypatch.setenv("CG_SPOTTER_PARALLEL", "4")
    assert SP.parallel_width() == 4 and RG.stats()["capacity"] == 4
    with RG.narrow(1):
        many = SP.read_many(TEXTS[:8], s, 0.6, width=4)
    assert json.dumps(many, sort_keys=True) == json.dumps(
        [SP._raw(t, s, 0.6) for t in TEXTS[:8]], sort_keys=True)
    assert one and all(r["available"] for r in one)


def test_narrow_limits_while_it_lasts():
    RG.resize(4)
    peak = {"n": 0, "now": 0}
    lock = threading.Lock()

    def work():
        with RG.slot():
            with lock:
                peak["now"] += 1
                peak["n"] = max(peak["n"], peak["now"])
            time.sleep(0.02)
            with lock:
                peak["now"] -= 1
    with RG.narrow(1):
        ts = [threading.Thread(target=work) for _ in range(6)]
        [t.start() for t in ts]
        [t.join(10) for t in ts]
    assert peak["n"] == 1


# ── 2. a restart resumes ──────────────────────────────────────────────────────────────────────

def test_a_restart_reads_only_what_was_never_answered(tmp_path, monkeypatch):
    """Kill mid-document (an exception the reader cannot catch), then read again: the second run
    asks the encoder only for the chunks the first never answered."""
    monkeypatch.setattr(SP, "CACHE_FLUSH_EVERY", 8)
    m1, st1, Killed = _fake(delay=0, die_after=20)
    monkeypatch.setattr(SP, "model", lambda: m1)
    s = _schema(m1)
    cache = XC.Cache(str(tmp_path / XC.FILE))
    with pytest.raises(Killed):
        SP.extract_many(TEXTS, s, threshold=0.6, cache=cache)
    assert st1["calls"] == 21
    # a hard kill (SIGKILL) skips the final flush: at most CACHE_FLUSH_EVERY - 1 answers are lost
    m2, st2, _k = _fake(delay=0)
    monkeypatch.setattr(SP, "model", lambda: m2)
    stats = {}
    got = SP.extract_many(TEXTS, _schema(m2), threshold=0.6, cache=cache, stats=stats)
    assert st2["calls"] <= len(TEXTS) - 16, st2
    assert stats["chunks_reused"] >= 16
    assert all(r["available"] for r in got)


def test_answers_are_flushed_while_a_slice_is_read(tmp_path, monkeypatch):
    """Without the final flush (a SIGKILL), the answers flushed during the read survive."""
    monkeypatch.setattr(SP, "CACHE_FLUSH_EVERY", 5)
    m, st, Killed = _fake(delay=0, die_after=12)
    monkeypatch.setattr(SP, "model", lambda: m)
    cache = XC.Cache(str(tmp_path / XC.FILE))
    seen = []
    real = cache.put_many
    monkeypatch.setattr(cache, "put_many", lambda items: (seen.append(len(items)), real(items)))
    with pytest.raises(Killed):
        SP.extract_many(TEXTS, _schema(m), threshold=0.6, cache=cache)
    assert seen[:2] == [5, 5]                    # flushed during the read, before the kill


# ── 3. starts ────────────────────────────────────────────────────────────────────────────────

def test_starts_count_each_claim_and_survive_a_requeue_of_the_same_version(tmp_path):
    js = XJ.JobStore(str(tmp_path / "j.sqlite"))
    js.enqueue("d", "v1")
    assert js.claim("d", "v1", XJ.owner_id())
    assert js.get("d")["starts"] == 1
    js.enqueue("d", "v1")                         # re-queued while running (attempts resets)
    assert js.get("d")["attempts"] == 0 and js.get("d")["starts"] == 1
    assert js.claim("d", "v1", XJ.owner_id())
    assert js.get("d")["starts"] == 2
    js.enqueue("d", "v2")                         # a new version starts over
    assert js.get("d")["starts"] == 0
    assert js.claim("d", "v2", XJ.owner_id())
    js.finish("d", "v2", XJ.DONE)
    js.enqueue("d", "v2")                         # a finished job asked again starts over
    assert js.get("d")["starts"] == 0


def test_starts_survive_a_requeue_by_recover(tmp_path):
    js = XJ.JobStore(str(tmp_path / "j.sqlite"))
    js.enqueue("d", "v1")
    assert js.claim("d", "v1", f"{socket.gethostname()}:999999")    # a dead owner
    js.recover()
    assert js.get("d")["state"] == XJ.QUEUED and js.get("d")["starts"] == 1
    assert js.claim("d", "v1", XJ.owner_id())
    assert js.get("d")["starts"] == 2


def test_the_plan_by_start():
    from canongraph import server as S
    assert S._read_plan(1)["mode"] == "normal"
    assert S._read_plan(2)["mode"] == "narrow"
    p3, p4 = S._read_plan(3), S._read_plan(S.MAX_READ_STARTS)
    assert p3["mode"] == p4["mode"] == "slices"
    assert p3["model"] is True and p4["model"] is False


@pytest.fixture()
def mem(tmp_path, monkeypatch):
    from canongraph import server as S
    monkeypatch.setenv("CANONGRAPH_HOME", str(tmp_path / "cg"))
    for v in ("CG_TOPOLOGY", "CG_DATA_DIR", "CG_BACKEND", "CANONGRAPH_PROFILE", "CG_READ_ONLY",
              "CG_AUTO_ACCEPT_MIN", "CG_AUTH_TOKEN", "CG_TOKENS", "CG_EXTRACT_CACHE"):
        monkeypatch.delenv(v, raising=False)
    monkeypatch.setenv("CG_SPOTTER", "on")
    monkeypatch.setenv("CG_EXTRACTION_MODE", "inline")
    from canongraph import profile as P
    P.create_profile("xj165", topology_src="topologies/tech-diligence.yaml")
    P.set_active_profile("xj165")
    S._reset_backend()
    yield S
    S._reset_backend()


class _Counting:
    """A stand-in model (one text at a time) that counts reads and concurrency."""

    def __init__(self):
        self.calls, self.now, self.peak = 0, 0, 0
        self._l = threading.Lock()

    def create_schema(self):
        return self

    def __getattr__(self, name):
        return lambda *a, **k: self

    def extract(self, text, schema, **kw):
        with self._l:
            self.calls += 1
            self.now += 1
            self.peak = max(self.peak, self.now)
        time.sleep(0.002)
        with self._l:
            self.now -= 1
        i = text.find("Harbor Analytics")
        ents = {"organization": ([{"text": "Harbor Analytics", "start": i, "end": i + 16,
                                   "confidence": 0.99}] if i >= 0 else [])}
        return {"entities": ents, "relation_extraction": {}}


def _long_doc(S, n=40):
    paras = [f"Section {i}: Harbor Analytics reported item {i} in its annual review. " * 4
             + "filler words. " * 70 for i in range(n)]
    S.ingest_document("big.md", "\n\n".join(paras), source="big.md")
    js = S._job_store()
    ver = S._current_version_id("big.md")
    return js, ver


def _wipe_cache(S):
    from canongraph import extract_cache as _xc
    c = _xc.for_data_dir(S._resolved().data_dir)
    if c is not None:
        c.wipe()


def _start_as(js, ver, starts):
    js.enqueue("big.md", ver)
    js._exec("UPDATE extraction_job SET starts=? WHERE doc_id='big.md'", (starts - 1,))
    assert js.claim("big.md", ver, XJ.owner_id())
    assert js.get("big.md")["starts"] == starts


def test_second_start_reads_one_at_a_time(mem, monkeypatch):
    m = _Counting()
    monkeypatch.setattr(SP, "model", lambda: m)
    monkeypatch.setenv("CG_SPOTTER_PARALLEL", "4")
    js, ver = _long_doc(mem)
    m.calls = m.peak = 0
    _wipe_cache(mem)
    _start_as(js, ver, 2)
    rep = mem._run_spotter_for_job(js, "big.md", ver)
    assert rep["ran"] and rep["starts"] == 2 and "read_in_part" not in rep
    assert m.calls > 3 and m.peak == 1
    assert js.get("big.md")["state"] == XJ.DONE


def test_third_start_reads_in_slices_and_stops_on_memory(mem, monkeypatch):
    m = _Counting()
    monkeypatch.setattr(SP, "model", lambda: m)
    monkeypatch.setattr(mem, "READ_SLICE_CHUNKS", 4)
    js, ver = _long_doc(mem)
    total = len(mem._store().document_chunks(ver))
    assert total > 8
    checks = []
    monkeypatch.setattr(mem, "_memory_ok", lambda: (checks.append(1), len(checks) < 2)[1])
    m.calls = 0
    _wipe_cache(mem)
    _start_as(js, ver, 3)
    rep = mem._run_spotter_for_job(js, "big.md", ver)
    part = rep["read_in_part"]
    assert part == {"read": 8, "of": part["of"], "starts": 3} and part["of"] > 8
    row = js.get("big.md")
    assert row["state"] == XJ.DONE
    assert row["reason"].startswith(f"Read in part: 8 of {part['of']} sections.")
    assert "big.md" not in row["reason"]          # the app names the file; the note is words
    # the 4th start: no model read; what earlier starts answered still counts
    m.calls = 0
    _start_as(js, ver, mem.MAX_READ_STARTS)
    rep = mem._run_spotter_for_job(js, "big.md", ver)
    assert m.calls == 0
    assert rep["read_in_part"]["read"] == 8
    assert js.get("big.md")["state"] == XJ.DONE


def test_past_the_last_start_the_job_closes_without_running(mem, monkeypatch):
    m = _Counting()
    monkeypatch.setattr(SP, "model", lambda: m)
    js, ver = _long_doc(mem, n=6)
    m.calls = 0
    _start_as(js, ver, mem.MAX_STARTS + 1)
    rep = mem._run_spotter_for_job(js, "big.md", ver)
    assert rep["ran"] is False and m.calls == 0
    row = js.get("big.md")
    assert row["state"] == XJ.DONE and row["reason"].startswith("Not read:")
    # searchable all the same
    assert mem._store().get_document("big.md")


# ── 4. why a worker was replaced ──────────────────────────────────────────────────────────────

@pytest.fixture()
def elog(tmp_path, monkeypatch):
    from canongraph import enginelog
    enginelog.shutdown()
    monkeypatch.setenv("CG_LOG_DIR", str(tmp_path / "logs"))
    assert enginelog.init("engine")
    yield tmp_path / "logs" / "engine.log"
    enginelog.shutdown()


def test_a_killed_worker_gets_one_exit_line_with_signal_age_rss_and_job(tmp_path, elog):
    from canongraph import bgworker as B
    dd = tmp_path / "mem"
    dd.mkdir()
    proc = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(30)"])
    time.sleep(0.5)
    try:
        js = XJ.JobStore(str(dd / "extraction_jobs.sqlite"))
        js.enqueue("secret-file-name.pdf", "v1")
        assert js.claim("secret-file-name.pdf", "v1", f"{socket.gethostname()}:{proc.pid}")
        js.close()
        key = (os.path.realpath(str(dd)), "extract")
        proc._cg_t0 = time.monotonic() - 42
        with B._PLOCK:
            B._PROCS[key] = proc
        B._sample_rss()
        assert getattr(proc, "_cg_rss_mb", None)
        proc.kill()
        proc.wait(10)
        B._report_exits()
        B._report_exits()                          # once only
    finally:
        with B._PLOCK:
            B._PROCS.pop(key, None)
        if proc.poll() is None:
            proc.kill()
    lines = [ln for ln in elog.read_text().splitlines() if " worker_exit " in ln]
    assert len(lines) == 1, lines
    ln = lines[0]
    assert "signal=SIGKILL" in ln and "why=killed_by_os_or_other_process" in ln
    assert "code=-9" in ln and "lane=extract" in ln
    assert " age_s=4" in ln                       # 42-43 s
    assert "rss_mb=-1" not in ln
    assert f"job={XJ.log_id('secret-file-name.pdf')}" in ln
    assert "secret" not in ln


def test_a_replaced_worker_always_has_its_exit_line(tmp_path, elog, monkeypatch):
    """`ensure` replacing a dead worker before the supervisor's tick still logs its exit."""
    from canongraph import bgworker as B
    dd = tmp_path / "mem2"
    dd.mkdir()
    proc = subprocess.Popen([sys.executable, "-c", "import sys; sys.exit(3)"])
    proc.wait(10)
    key = (os.path.realpath(str(dd)), "extract")
    with B._PLOCK:
        B._PROCS[key] = proc

    class R:
        data_dir = str(dd)
        name = "nope"
    monkeypatch.setattr(B.subprocess, "Popen", lambda *a, **k: (_ for _ in ()).throw(OSError("x")))
    try:
        B.ensure(R(), "extract")
    finally:
        with B._PLOCK:
            B._PROCS.pop(key, None)
    lines = [ln for ln in elog.read_text().splitlines() if " worker_exit " in ln]
    assert len(lines) == 1 and "code=3" in lines[0] and "why=error" in lines[0]
    assert "job=none" in lines[0]


def test_exit_words():
    from canongraph import bgworker as B
    assert B._exit_words(B.RECYCLE_EXIT)["why"] == "recycle"
    assert B._exit_words(0)["why"] == "stopped_or_idle"
    assert B._exit_words(-15)["signal"] == "SIGTERM"


def test_the_worker_writes_its_own_last_line(elog, monkeypatch):
    from canongraph import bgworker as B
    monkeypatch.setenv("CG_WORKER_LANE", "extract")
    B._bye("idle")
    assert any(" worker_stop " in ln and "why=idle" in ln and "lane=extract" in ln
               for ln in elog.read_text().splitlines())


def test_rss_of_another_process_without_ps(monkeypatch):
    from canongraph import sysmem
    if sys.platform != "darwin":
        pytest.skip("libproc is macOS")
    proc = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(30)"])
    time.sleep(0.5)
    try:
        def no_child(*a, **k):
            raise AssertionError("spawned a child")
        monkeypatch.setattr(subprocess, "run", no_child)
        monkeypatch.setattr(subprocess, "check_output", no_child)
        # a process that has just started (or a Mac short on memory) can show under 1 MB for a
        # moment: wait for a real figure rather than depend on how fast it started
        end = time.monotonic() + 10
        mb = sysmem.rss_mb(proc.pid)
        while (mb is None or mb <= 1) and time.monotonic() < end:
            time.sleep(0.1)
            mb = sysmem.rss_mb(proc.pid)
        assert mb is not None and 1 < mb < 2000
    finally:
        proc.kill()
        proc.wait(5)


# ── 5. /v1/graph2 ─────────────────────────────────────────────────────────────────────────────

def test_first_count_never_holds_a_request_and_a_saved_count_survives_a_restart(mem, monkeypatch):
    from canongraph import derived, graph2 as G, lastgood
    mem.ingest_document("a.md", "Harbor Analytics is a company.", source="a.md")
    s = mem._store()
    monkeypatch.setattr(derived, "stale_reads_ok", lambda: True)
    gate = threading.Event()
    computed = []

    def slow(S):
        gate.wait(20)
        computed.append(1)
        return 7
    monkeypatch.setattr(G, "_decisions_at_risk", slow)
    t0 = time.monotonic()
    assert G.decisions_at_risk(mem, allow_building=True) is None       # building, at once
    assert time.monotonic() - t0 < 1.0
    gate.set()
    deadline = time.monotonic() + 20
    while time.monotonic() < deadline and G.decisions_at_risk(mem, allow_building=True) is None:
        time.sleep(0.05)
    assert G.decisions_at_risk(mem, allow_building=True) == 7
    assert derived.load_any(s, G.DAR_NAME)[1]["n"] == 7
    # a restart: nothing in memory; the saved count is served at once, the count made behind
    lastgood.drop(s)
    gate.clear()
    t0 = time.monotonic()
    assert G.decisions_at_risk(mem, allow_building=True) == 7
    assert time.monotonic() - t0 < 1.0
    gate.set()
    time.sleep(0.3)
    # a rewrite of the log (a redaction rewrites rows): the saved count is never served across it
    lastgood.drop(s)
    gate.clear()
    # (made by ANOTHER process's connection: a rewrite by this process is its own write, which
    # cg165b counts exactly at once - see tests/test_cg165b_review.py)
    import sqlite3
    with s._lock:
        path = s._conn.execute("PRAGMA database_list").fetchone()[2]
    other = sqlite3.connect(path, timeout=30)
    other.execute("UPDATE event_log SET payload = payload WHERE event_id = "
                  "(SELECT MIN(event_id) FROM event_log)")
    other.commit()
    other.close()
    assert G.decisions_at_risk(mem, allow_building=True) is None
    gate.set()


def test_status_says_building(mem, monkeypatch):
    from canongraph import graph2 as G
    monkeypatch.setattr(G, "assess", lambda S, stale_ok=False: {"migrated": True})
    monkeypatch.setattr(G, "decisions_at_risk", lambda S, allow_building=False: None)
    out = G.status(mem)
    assert out["decisions_at_risk"] is None and out["decisions_at_risk_state"] == "building"
    monkeypatch.setattr(G, "decisions_at_risk", lambda S, allow_building=False: 3)
    out = G.status(mem)
    assert out["decisions_at_risk"] == 3 and "decisions_at_risk_state" not in out


# ── E. the app's log folder ──────────────────────────────────────────────────────────────────

def test_a_source_run_never_logs_to_the_app_folder(monkeypatch):
    from canongraph import enginelog
    monkeypatch.delenv("CG_LOG_DIR", raising=False)
    monkeypatch.delenv("CG_ENGINE_LOG", raising=False)
    monkeypatch.delattr(sys, "frozen", raising=False)
    assert "Library/Logs/CanonGraph" not in enginelog.log_dir()
    assert enginelog.log_dir() != enginelog.app_log_dir()
    monkeypatch.setenv("CG_ENGINE_LOG", "app")
    assert enginelog.log_dir() == enginelog.app_log_dir()
    monkeypatch.delenv("CG_ENGINE_LOG")
    monkeypatch.setattr(sys, "frozen", True, raising=False)
    assert enginelog.log_dir() == enginelog.app_log_dir()
    monkeypatch.setenv("CG_LOG_DIR", "/tmp/x-cg165")
    assert enginelog.log_dir() == "/tmp/x-cg165"
