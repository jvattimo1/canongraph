"""cg197: no background job may take the Mac down. A hard memory ceiling for every lane worker,
what hit it is not run again, and never two workers for one lane of one project.

Invented data only. Nothing here allocates memory: the ceiling is patched low (a 1 MB limit) or
`sysmem.footprint_mb` is patched. Child-process scenarios run in `subprocess` so a mistake fails
the test instead of exiting the test run."""
import os
import signal
import subprocess
import sys
import textwrap
import time
from types import SimpleNamespace

import pytest

from canongraph import bgworker, derived, extraction_jobs as X

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
GB = 1024.0


# ── item 1: the ceiling's value ───────────────────────────────────────────────────────────────

def _on_mac(monkeypatch, gb):
    from canongraph import sysmem
    monkeypatch.delenv("CG_WORKER_CEILING_MB", raising=False)
    monkeypatch.delenv("CG_WORKER_RECYCLE_MB", raising=False)
    monkeypatch.delenv("CG_EXTRACT_MEM_BUDGET_MB", raising=False)
    monkeypatch.delenv("CG_EXTRACT_MEM_SHARE", raising=False)
    monkeypatch.setattr(sysmem, "system", lambda: {"physical": gb * 1024 ** 3})


def test_ceiling_on_a_36_gb_mac_is_twice_the_recycle_limit_and_at_least_12_gb(monkeypatch):
    _on_mac(monkeypatch, 36)
    assert bgworker.ceiling_limit_mb("extract") == pytest.approx(18 * GB)    # 2 x 9 GB
    assert bgworker.ceiling_limit_mb("ingest") == pytest.approx(12 * GB)     # 2 x 4.5 GB -> floor


def test_ceiling_on_a_16_gb_mac_is_at_most_60_percent_of_memory(monkeypatch):
    _on_mac(monkeypatch, 16)
    for lane in ("extract", "ingest"):
        assert bgworker.ceiling_limit_mb(lane) == pytest.approx(0.6 * 16 * GB)


def test_ceiling_env_overrides_and_zero_turns_it_off(monkeypatch):
    _on_mac(monkeypatch, 36)
    monkeypatch.setenv("CG_WORKER_CEILING_MB", "777")
    assert bgworker.ceiling_limit_mb("extract") == 777
    monkeypatch.setenv("CG_WORKER_CEILING_MB", "0")
    assert bgworker.ceiling_limit_mb("extract") is None
    assert bgworker._watch_ceiling("extract") is None


def test_ceiling_with_unknown_memory_falls_back_to_the_floor(monkeypatch):
    from canongraph import sysmem
    _on_mac(monkeypatch, 36)
    monkeypatch.setattr(sysmem, "system", lambda: {})
    monkeypatch.setattr(bgworker, "recycle_limit_mb", lambda lane: None)
    assert bgworker.ceiling_limit_mb("extract") == 12 * GB


# ── item 1: a worker over it leaves within 10 s while its main thread is busy ─────────────────

def _run_child(code, tmp_path, env=None, timeout=60):
    e = dict(os.environ, PYTHONPATH=REPO, CG_LOG_DIR=str(tmp_path / "logs"),
             CANONGRAPH_HOME=str(tmp_path / "home"))
    e.update(env or {})
    return subprocess.run([sys.executable, "-c", textwrap.dedent(code), str(tmp_path)],
                          capture_output=True, text=True, timeout=timeout, env=e)


def test_a_busy_worker_over_the_ceiling_leaves_fails_its_task_and_logs(tmp_path):
    code = '''
        import os, sys, time
        from canongraph import bgworker, enginelog, extraction_jobs as X, sysmem
        root = sys.argv[1]
        enginelog.init("worker-extract")
        js = X.JobStore(os.path.join(root, "jobs.sqlite"))
        tid = js.add_task("derive", {"name": "conflicts_index"})
        task = js.claim_task(X.owner_id())
        from canongraph.conflicts import service             # loaded in a real worker by now: the record has a deadline
        sysmem.footprint_mb = lambda pid=None: 5000.0        # "the worker holds 5 GB"
        bgworker._doing_set(what="task", js=js, task_id=task["task_id"], kind="derive",
                            payload={"name": "conflicts_index"}, sig=[7, 7, 0, 7, 7])
        bgworker._watch_ceiling("extract", every=0.1)
        while True:                       # the main thread is in a tight Python loop
            sum(range(10000))
    '''
    t0 = time.monotonic()
    r = _run_child(code, tmp_path, env={"CG_WORKER_CEILING_MB": "1000"}, timeout=30)
    assert time.monotonic() - t0 < 10
    assert r.returncode == bgworker.CEILING_EXIT, r.stderr[-800:]
    js = X.JobStore(str(tmp_path / "jobs.sqlite"))
    row = js._row("SELECT state, reason FROM task WHERE task_id=1")
    assert (row["state"], row["reason"]) == ("failed", "memory_ceiling")
    assert js.ceiling_blocked("derive", {"name": "conflicts_index"}, [7, 7, 0, 7, 7]) == "same_project"
    log = (tmp_path / "logs" / "engine-worker-extract.log").read_text()
    line = next(ln for ln in log.splitlines() if " memory_ceiling " in ln)
    for part in ("lane=extract", "footprint_mb=5000", "limit_mb=1000", "task=derive",
                 "name=conflicts_index"):
        assert part in line
    assert "worker_stop" in log and "footprint_mb=5000" in log      # item 4: beside rss_mb
    assert "rss_mb=" in log


def test_a_reading_that_fails_is_not_a_reason_to_stop(tmp_path):
    code = '''
        import os, sys, time
        from canongraph import bgworker, sysmem
        def boom(pid=None): raise OSError("no reading")
        sysmem.footprint_mb = boom
        t = bgworker._watch_ceiling("extract", every=0.05)
        time.sleep(0.6)
        print("alive", t.is_alive())
    '''
    r = _run_child(code, tmp_path, env={"CG_WORKER_CEILING_MB": "1"})
    assert r.returncode == 0 and "alive True" in r.stdout, r.stderr[-500:]


# ── item 1: the supervisor restarts the lane outside the crash back-off ───────────────────────

class _Dead:
    def __init__(self, code, pid=4242):
        self._code, self.pid = code, pid
        self._cg_started = time.monotonic()
        self._cg_t0 = time.monotonic()

    def poll(self):
        return self._code


def test_supervisor_forgets_a_ceiling_exit_like_a_recycle(monkeypatch, tmp_path):
    key = (str(tmp_path), "extract")
    proc = _Dead(bgworker.CEILING_EXIT)
    monkeypatch.setattr(bgworker, "_PROCS", {key: proc})
    monkeypatch.setattr(bgworker, "_STARTS", {key[0]: [proc._cg_started]})
    seen = []
    from canongraph import enginelog
    monkeypatch.setattr(enginelog, "event", lambda name, **kw: seen.append((name, kw)))
    bgworker._forget_recycled()
    assert bgworker._PROCS == {}                          # replaced at once
    assert ("worker_restart", {"lane": "extract", "pid": 4242, "why": "memory_ceiling"}) in seen
    assert bgworker._restart_allowed(key[0])              # one ceiling: no wait


def test_a_lane_that_hits_the_ceiling_again_and_again_is_backed_off(monkeypatch, tmp_path):
    """cg198: a ceiling hit outside any marked unit (model load, the batch passes that
    `batch_pending` hands on) or on every document of an 8 GB Mac would otherwise restart the lane,
    reloading its models, for ever."""
    dd = str(tmp_path)
    key = (dd, "extract")
    monkeypatch.setattr(bgworker, "_STARTS", {dd: []})
    from canongraph import enginelog
    monkeypatch.setattr(enginelog, "event", lambda name, **kw: None)
    for i in range(3):
        proc = _Dead(bgworker.CEILING_EXIT, pid=5000 + i)
        bgworker._STARTS[dd].append(proc._cg_started)
        monkeypatch.setattr(bgworker, "_PROCS", {key: proc})
        bgworker._forget_recycled()
        assert bgworker._PROCS == {}
    assert not bgworker._restart_allowed(dd)              # the crash back-off spaces them out
    # a recycle is still never counted
    monkeypatch.setattr(bgworker, "_STARTS", {dd: []})
    for i in range(3):
        proc = _Dead(bgworker.RECYCLE_EXIT, pid=6000 + i)
        bgworker._STARTS[dd].append(proc._cg_started)
        monkeypatch.setattr(bgworker, "_PROCS", {key: proc})
        bgworker._forget_recycled()
    assert bgworker._restart_allowed(dd)


def test_restart_reasons_are_named():
    assert bgworker._restart_why(bgworker.RECYCLE_EXIT) == "recycle"
    assert bgworker._restart_why(bgworker.CEILING_EXIT) == "memory_ceiling"
    assert bgworker._restart_why(0) == "idle"
    assert bgworker._restart_why(1) == "error"
    assert bgworker._restart_why(-9) == "error"
    assert bgworker._exit_words(bgworker.CEILING_EXIT)["why"] == "memory_ceiling"


# ── item 2: what hit the ceiling is not simply run again ──────────────────────────────────────

SIG_A = [10, 10, 0, 10, 10]
SIG_B = [11, 11, 0, 11, 11]
DERIVE = {"name": "conflicts_index"}


def test_a_task_is_not_queued_again_on_the_same_signature_once_after_a_change_then_stops(tmp_path):
    js = X.JobStore(str(tmp_path / "jobs.sqlite"))
    build = X.build_id("derive", DERIVE)
    cur = [SIG_A]
    js.sig_provider = lambda: cur[0]
    assert js.add_task("derive", DERIVE) > 0
    js.finish_task(js.claim_task("me")["task_id"], "failed", "memory_ceiling")
    js.ceiling_note("derive", DERIVE, SIG_A, build)
    assert js.add_task("derive", DERIVE) == 0                      # same project: not again
    assert js.task_pending("derive", DERIVE) is False
    cur[0] = SIG_B                                                 # the project changed
    assert js.add_task("derive", DERIVE) > 0                       # once more
    js.finish_task(js.claim_task("me")["task_id"], "failed", "memory_ceiling")
    assert js.ceiling_note("derive", DERIVE, SIG_B, build) == 2
    assert js.add_task("derive", DERIVE) == 0
    cur[0] = [12, 12, 0, 12, 12]
    assert js.add_task("derive", DERIVE) > 0                       # a third try
    js.finish_task(js.claim_task("me")["task_id"], "failed", "memory_ceiling")
    assert js.ceiling_note("derive", DERIVE, cur[0], build) == 3
    cur[0] = [13, 13, 0, 13, 13]
    assert js.add_task("derive", DERIVE) == 0                      # three: not until updated
    assert js.ceiling_blocked("derive", DERIVE, cur[0]) == "needs_update"
    # an updated app (another build id) tries again; another payload is unaffected
    assert js.ceiling_blocked("derive", DERIVE, cur[0], build="other-build") is None
    assert js.add_task("derive", {"name": "schema_auto_plan"}) > 0


def test_a_task_that_finishes_forgets_its_record(tmp_path):
    js = X.JobStore(str(tmp_path / "jobs.sqlite"))
    js.ceiling_note("vacuum", None, SIG_A, X.build_id("vacuum"))
    js.ceiling_clear("vacuum", None)
    assert js.ceiling_blocked("vacuum", None, SIG_A) is None


def test_derived_request_does_not_queue_or_start_a_worker_when_blocked(tmp_path, monkeypatch):
    js = X.JobStore(str(tmp_path / "jobs.sqlite"))
    js.sig_provider = lambda: SIG_A
    store = SimpleNamespace(log_signature=lambda: tuple(SIG_A))
    S = SimpleNamespace(_resolved=lambda: SimpleNamespace(data_dir=str(tmp_path), name="p"),
                        _store=lambda: store, _job_store=lambda: js)
    started = []
    monkeypatch.setattr(bgworker, "ensure", lambda r, lane: started.append(lane))
    monkeypatch.setenv("CG_EXTRACTION_MODE", "process")
    derived._REQUESTED.clear()
    js.ceiling_note("derive", DERIVE, SIG_A, X.build_id("derive", DERIVE))
    derived.request(S, "conflicts_index", force=True)
    assert started == [] and not js.task_pending("derive", DERIVE)
    assert derived.too_large(S, "conflicts_index") is True
    store.log_signature = lambda: tuple(SIG_B)                      # the project changed
    assert derived.too_large(S, "conflicts_index") is False
    js.sig_provider = lambda: SIG_B
    derived.request(S, "conflicts_index", force=True)
    assert started == ["extract"] and js.task_pending("derive", DERIVE)


def test_the_reader_of_a_failed_derived_view_gets_too_large_in_plain_words(monkeypatch):
    from canongraph.conflicts import service, rest
    monkeypatch.setattr(derived, "too_large", lambda S, name: True)
    with pytest.raises(service.TooLarge):
        service._display_base(SimpleNamespace(), SimpleNamespace(), tuple(SIG_A), None)
    # and it is not "building": no retry, a message a person can read
    monkeypatch.setattr(derived, "stale_reads_ok", lambda: True)

    def compute():
        raise service.TooLarge()
    body = rest._screen(compute, lambda: rest._issues_building("open"))
    assert body["building"] is False and body["unavailable"] is True
    assert "retry_after" not in body
    assert body["message"] == "Not available: too large to compute on this Mac."
    # while a view that is only being built still says building
    def compute2():
        raise service.Building()
    assert rest._screen(compute2, lambda: rest._issues_building("open"))["building"] is True


def test_an_extraction_job_that_hit_the_ceiling_fails_with_the_reason_and_is_not_looped(tmp_path):
    js = X.JobStore(str(tmp_path / "jobs.sqlite"))
    js.enqueue("larch.md", "v1")
    assert js.claim("larch.md", "v1", X.owner_id())
    bgworker._mark_what_hit_the_ceiling(
        {"what": "document", "js": js, "doc_id": "larch.md", "version": "v1"})
    row = js.get("larch.md")
    assert row["state"] == X.FAILED and row["reason"].startswith("memory_ceiling")
    assert row["starts"] == 1                                      # counted against the document
    js.recover()
    assert js.next_queued() is None                                # nothing re-queues it
    assert js.claim("larch.md", "v1", "other") is False


def test_an_import_row_that_hit_the_ceiling_fails_readably_and_is_not_looped(tmp_path):
    js = X.JobStore(str(tmp_path / "jobs.sqlite"))
    js.add_imports([str(tmp_path / "ash.xlsx")])
    item = js.claim_import(X.owner_id())
    bgworker._mark_what_hit_the_ceiling(
        {"what": "import", "js": js, "import_id": item["import_id"]})
    row = js.get_import(item["import_id"])
    assert row["state"] == "failed" and "more memory" in row["reason"]
    assert row["failure"] == "permanent"
    assert js.requeue_due() == 0 and js.claim_import("o") is None
    js.recover_imports()
    assert js.claim_import("o") is None


def test_run_task_records_what_it_is_doing_and_clears_it(tmp_path, monkeypatch):
    js = X.JobStore(str(tmp_path / "jobs.sqlite"))
    js.add_task("derive", DERIVE)
    task = js.claim_task("me")
    seen = {}
    monkeypatch.setattr(derived, "build", lambda S, name: seen.update(dict(bgworker._DOING)))
    S = SimpleNamespace(_store=lambda: SimpleNamespace(log_signature=lambda: tuple(SIG_A)))
    bgworker._run_task(S, js, task)
    assert seen["what"] == "task" and seen["kind"] == "derive" and seen["sig"] == SIG_A
    assert bgworker._DOING == {}


# ── item 3: never two workers for one lane of one project ─────────────────────────────────────

class _Stubborn:
    """A killed worker that has not died yet (a process with tens of GB swapped out)."""
    pid = 987654
    stdin = None

    def __init__(self):
        self.dead = False

    def poll(self):
        return 0 if self.dead else None

    def wait(self, timeout=None):
        if not self.dead:
            raise subprocess.TimeoutExpired("stub", timeout)

    def kill(self):
        pass


def test_stop_that_cannot_kill_blocks_a_second_worker_until_the_first_is_gone(tmp_path, monkeypatch):
    """The first cause: `stop()` killed a worker that did not die, forgot it, and the next
    `ensure` started another beside it."""
    dd = os.path.realpath(str(tmp_path))
    resolved = SimpleNamespace(data_dir=dd, name="p")
    key = (dd, "extract")
    monkeypatch.setattr(bgworker, "watch", lambda r: None)
    stub = _Stubborn()
    monkeypatch.setattr(bgworker, "_PROCS", {key: stub})
    monkeypatch.setattr(bgworker, "_DYING", {})
    bgworker.stop(dd, timeout=0.2)
    assert bgworker._PROCS == {} and bgworker._DYING[key] == [stub]
    spawned = []

    class P:
        pid = 1

        def __init__(self, *a, **k):
            spawned.append(a)
            self.stdin = SimpleNamespace(write=lambda b: None, flush=lambda: None)

        def poll(self):
            return None
    monkeypatch.setattr(subprocess, "Popen", P)
    monkeypatch.setattr(bgworker, "_clear_earlier",
                        lambda k, _orig=bgworker._clear_earlier: _orig(k, 0.1, 0.1))
    assert bgworker.ensure(resolved, "extract") is None            # the first is still exiting
    assert spawned == []
    stub.dead = True
    assert bgworker.ensure(resolved, "extract") == 1               # now exactly one is started
    assert len(spawned) == 1


_STUB = '''
import os, sys, time
sys.path.insert(0, sys.argv[1])
from canongraph import bgworker
ok = bgworker.take_lane_lock(sys.argv[2], "extract", wait=float(sys.argv[3]) if len(sys.argv) > 3 else 0.5)
print("LOCK", ok, flush=True)
if ok:
    while True:
        time.sleep(0.2)
'''


def _stub(tmp_path):
    p = tmp_path / "stub_worker.py"
    p.write_text(_STUB)
    return str(p)


def _alive(pid):
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    try:                                   # a zombie is gone for this purpose
        out = subprocess.run(["ps", "-o", "stat=", "-p", str(pid)], capture_output=True,
                             text=True).stdout.strip()
        return bool(out) and not out.startswith("Z")
    except Exception:  # noqa: BLE001
        return True


def test_a_worker_of_another_engine_process_is_never_killed_and_no_second_one_starts(tmp_path, monkeypatch):
    """The second cause: another engine (the app's, an AI app's MCP engine, or one the app
    restarted around) holds the lane. cg198: it is never signalled (two engines would kill each
    other's worker in a loop, and the pid in the file may be stale); no second worker starts
    while it holds the lane, and one starts once the lane is free."""
    dd = os.path.realpath(str(tmp_path))
    stub = _stub(tmp_path)
    first = subprocess.Popen([sys.executable, stub, REPO, dd], stdout=subprocess.PIPE, text=True)
    spawned = []
    try:
        assert first.stdout.readline().strip() == "LOCK True"        # alive and holding the lane
        monkeypatch.setattr(bgworker, "watch", lambda r: None)
        monkeypatch.setattr(bgworker, "_PROCS", {})
        monkeypatch.setattr(bgworker, "_DYING", {})
        monkeypatch.setattr(bgworker, "_LANE_HELD_SEEN", {}, raising=False)
        # a supervisor thread left by an earlier test in the same process must have nothing to
        # watch here: with `argv` patched below, its `ensure` for ANOTHER test's project would
        # start this test's stub and be counted as a second worker (seen once in a combined run)
        monkeypatch.setattr(bgworker, "_WATCH", {})
        monkeypatch.setattr(bgworker, "argv", lambda lane, profile: [sys.executable, stub, REPO, dd, "5"])
        real = _popen_with_stdout(subprocess.Popen)

        def popen(argv, **kw):
            if stub not in argv:                                     # `ps` from `_alive`
                return orig_popen(argv, **kw)
            p = real(argv, **kw)
            spawned.append(p)
            return p
        orig_popen = subprocess.Popen
        monkeypatch.setattr(subprocess, "Popen", popen)
        t0 = time.monotonic()
        assert bgworker.ensure(SimpleNamespace(data_dir=dd, name="p"), "extract") is None
        assert time.monotonic() - t0 < 2.0                          # and it did not wait on it
        assert spawned == []
        time.sleep(0.5)
        assert first.poll() is None and _alive(first.pid)            # never signalled
        first.kill()
        first.wait(10)
        pid = bgworker.ensure(SimpleNamespace(data_dir=dd, name="p"), "extract")
        assert pid and len(spawned) == 1                             # the lane is free: one starts
        assert spawned[0].stdout.readline().strip() == b"LOCK True"
    finally:
        for p in [first, *spawned]:
            if p is not None and p.poll() is None:
                p.kill()
                p.wait(10)


def test_a_stale_pid_in_the_lock_file_is_never_signalled(tmp_path, monkeypatch):
    """The pid in the file is what the LAST holder wrote; a new holder rewrites it only after it
    took the lock, so for a moment (and after a pid is reused) the file names another process."""
    dd = os.path.realpath(str(tmp_path))
    stub = _stub(tmp_path)
    holder = subprocess.Popen([sys.executable, stub, REPO, dd], stdout=subprocess.PIPE, text=True)
    bystander = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(60)"])
    try:
        assert holder.stdout.readline().strip() == "LOCK True"
        with open(bgworker.lock_path(dd, "extract"), "w") as fh:     # stale: an unrelated process
            fh.write(str(bystander.pid))
        monkeypatch.setattr(bgworker, "_PROCS", {})
        monkeypatch.setattr(bgworker, "_DYING", {})
        monkeypatch.setattr(bgworker, "_LANE_HELD_SEEN", {}, raising=False)
        assert bgworker._clear_earlier((dd, "extract"), 0.2, 0.2) is False
        time.sleep(0.3)
        assert bystander.poll() is None and holder.poll() is None
    finally:
        for p in (holder, bystander):
            if p.poll() is None:
                p.kill()
                p.wait(10)


def _popen_with_stdout(real):
    def make(argv, **kw):
        kw["stdout"] = subprocess.PIPE
        kw["text"] = False
        p = real(argv, **kw)
        return p
    return make


def test_a_second_worker_that_cannot_take_the_lane_does_not_run(tmp_path):
    dd = os.path.realpath(str(tmp_path))
    stub = _stub(tmp_path)
    first = subprocess.Popen([sys.executable, stub, REPO, dd], stdout=subprocess.PIPE, text=True)
    try:
        assert first.stdout.readline().strip() == "LOCK True"
        r = subprocess.run([sys.executable, stub, REPO, dd, "0.3"], capture_output=True, text=True,
                           timeout=30)
        assert "LOCK False" in r.stdout
        assert bgworker._holder_pid(bgworker.lock_path(dd, "extract")) == first.pid
    finally:
        first.kill()
        first.wait(10)
    assert bgworker._lock_free(bgworker.lock_path(dd, "extract"))     # the kernel dropped it


# ── item 3: a worker whose parent is gone leaves within 10 s, even in a tight loop ────────────

def test_an_orphaned_busy_worker_leaves_within_10_seconds(tmp_path):
    middle_code = textwrap.dedent('''
        import os, subprocess, sys, time
        child = subprocess.Popen([sys.executable, "-c", sys.argv[2]],
                                 env=dict(os.environ, CG_PARENT_PID=str(os.getpid()),
                                          CG_PARENT_POLL_S="0.2"),
                                 stdin=subprocess.DEVNULL)
        print(child.pid, flush=True)
        time.sleep(600)
    ''')
    worker_code = textwrap.dedent('''
        import sys
        sys.path.insert(0, %r)
        from canongraph import bgworker
        bgworker._watch_parent()
        while True:                      # busy: a tight Python loop on the main thread
            sum(range(10000))
    ''' % REPO)
    middle = subprocess.Popen([sys.executable, "-c", middle_code, "x", worker_code],
                              stdout=subprocess.PIPE, text=True)
    pid = None
    try:
        pid = int(middle.stdout.readline())
        time.sleep(1.0)
        assert _alive(pid)                                          # busy while the parent lives
        middle.send_signal(signal.SIGKILL)                          # the API process dies
        middle.wait(10)
        t0 = time.monotonic()
        while _alive(pid) and time.monotonic() - t0 < 10:
            time.sleep(0.1)
        assert not _alive(pid), "the orphaned worker is still running"
    finally:
        if pid and _alive(pid):
            os.kill(pid, signal.SIGKILL)
        if middle.poll() is None:
            middle.kill()


def test_exit_now_uses_os_exit():
    import inspect
    assert "os._exit(" in inspect.getsource(bgworker._exit_now)
    assert "os._exit(" in inspect.getsource(bgworker._ceiling_exit)


def test_a_worker_under_a_onefile_bootloader_does_not_think_its_parent_is_gone(monkeypatch):
    """cg198: under PyInstaller --onefile the worker's interpreter is the child of its own
    bootloader, so its ppid is never CG_PARENT_PID (desktop/sidecar.py says why a getppid()
    watchdog broke there once). Only a reparent to launchd (ppid 1) or a dead parent means gone."""
    import threading
    left = []
    monkeypatch.setattr(bgworker, "_STOP", threading.Event())
    monkeypatch.setattr(bgworker, "_exit_now", lambda why="parent_gone": left.append(why))
    monkeypatch.setenv("CG_PARENT_PID", str(os.getpid()))        # the engine: alive
    monkeypatch.setenv("CG_PARENT_POLL_S", "0.05")
    ppid = [os.getpid() + 100000]                                # the worker's own bootloader
    monkeypatch.setattr(bgworker.os, "getppid", lambda: ppid[0])
    try:
        bgworker._watch_parent()
        time.sleep(0.4)
        assert left == []                                        # a healthy worker stays
        ppid[0] = 1                                              # reparented to launchd
        t0 = time.monotonic()
        while not left and time.monotonic() - t0 < 3:
            time.sleep(0.05)
        assert left                                              # and that one leaves
    finally:
        bgworker._STOP.set()


def test_the_schema_plan_that_hit_the_ceiling_is_not_pending_for_ever(tmp_path, monkeypatch):
    """cg198: the other derived view a worker builds. Before, its reader said `pending` ("being
    worked out in the background") for ever after the build hit the ceiling."""
    from starlette.testclient import TestClient
    monkeypatch.setenv("CANONGRAPH_HOME", str(tmp_path / "home"))
    for v in ("CG_TOPOLOGY", "CG_DATA_DIR", "CG_BACKEND", "CANONGRAPH_PROFILE", "CG_READ_ONLY",
              "CG_TOKENS", "CG_AUTH_TOKEN", "CG_SPOTTER", "CG_EXTRACTION_MODE"):
        monkeypatch.delenv(v, raising=False)
    from canongraph import profile as P
    import canongraph.server as Srv
    P.create_profile("h", topology_src="canongraph/topologies/universal.yaml")
    P.set_active_profile("h")
    Srv._reset_backend()
    try:
        Srv.ingest_document("a.md", "Brindle Analytics reported revenue of $4M.", source="a.md")
        monkeypatch.setattr(derived, "request", lambda S_, name, force=False: None)
        monkeypatch.setenv("CG_EXTRACTION_MODE", "process")
        cl = TestClient(Srv.build_rest_app())
        assert cl.get("/v1/schema/auto").json().get("pending") is True       # nothing tried yet
        payload = {"name": "schema_auto_plan"}
        Srv._job_store().ceiling_note("derive", payload, Srv._log_signature_now(),
                                      X.build_id("derive", payload))
        got = cl.get("/v1/schema/auto").json()
        assert not got.get("pending") and got.get("too_large") is True
        assert got["note"] == derived.TOO_LARGE
    finally:
        Srv._reset_backend()


def test_a_refused_graph2_migration_does_not_say_started(tmp_path, monkeypatch):
    """cg198: `add_task` returns 0 when it refuses; `graph2.start` answered started: True, task 0."""
    from canongraph import graph2
    js = X.JobStore(str(tmp_path / "jobs.sqlite"))
    js.sig_provider = lambda: SIG_A
    payload = {"op": "undo"}
    js.ceiling_note(graph2.TASK, payload, SIG_A, X.build_id(graph2.TASK, payload))
    ensured = []
    S = SimpleNamespace(_process_mode=lambda: True, _job_store=lambda: js,
                        _store=lambda: object(), _resolved=lambda: None)
    monkeypatch.setattr(graph2, "live_migration", lambda st: {"id": 1})
    monkeypatch.setattr(bgworker, "ensure", lambda r, lane: ensured.append(lane))
    got = graph2.start(S, "undo")
    assert got["started"] is False and got["state"] == "too_large" and ensured == []
