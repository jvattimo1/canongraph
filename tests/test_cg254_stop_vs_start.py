"""cg254 — no worker start lands after a stop for the same project.

1. At the level of the route the page calls: a supervisor pass that took its list of projects
   BEFORE a delete or rename reaches that project only AFTER the route stopped its workers (the
   order that used to restart a worker and refuse the delete "in use"). The delete/rename succeeds
   and no worker for the project is running or watched afterwards.
2. `ensure` from a request thread re-watched the project AFTER releasing `_PLOCK`: a `stop()` that
   came between the start and that re-watch (delete, rename, "restart worker") left the project
   in `_WATCH`, so the supervisor started it again.

Worker children are fakes that hold the project's `engine.lock` (shared), as a real worker's open
store does, so "in use" is what the route really probes. Invented data only."""
from canongraph import osport as fcntl
import os
import subprocess
import threading
from types import SimpleNamespace

import pytest
from starlette.testclient import TestClient

from canongraph import bgworker, extraction_jobs as X

TOKEN = "cg254-token"


class _Fake:
    n = 0

    def __init__(self, dd):
        _Fake.n += 1
        self.pid = 61000 + _Fake.n
        self.code = None
        self.stdin = SimpleNamespace(write=lambda b: None, flush=lambda: None, close=lambda: None)
        self.fd = os.open(os.path.join(dd, "engine.lock"), os.O_RDWR | os.O_CREAT, 0o600)
        fcntl.flock(self.fd, fcntl.LOCK_SH)          # what a real worker's open store holds

    def _end(self):
        if self.code is None:
            self.code = 0
            os.close(self.fd)

    def poll(self):
        return self.code

    def wait(self, t=None):
        self._end()
        return 0

    def kill(self):
        self._end()


@pytest.fixture()
def api(tmp_path, monkeypatch):
    monkeypatch.setenv("CANONGRAPH_HOME", str(tmp_path / "cg"))
    monkeypatch.setenv("CG_SPOTTER", "off")
    monkeypatch.setenv("CG_AUTH_TOKEN", TOKEN)
    for v in ("CG_TOPOLOGY", "CG_DATA_DIR", "CG_BACKEND", "CANONGRAPH_PROFILE", "CG_READ_ONLY",
              "CG_TOKENS", "CG_EXTRACTION_MODE", "CG_IMPORT_PROJECTS_AT_ONCE"):
        monkeypatch.delenv(v, raising=False)
    import canongraph.server as S
    from canongraph import profile as P
    P.create_profile("Larch")
    P.create_profile("Alder")
    P.set_active_profile("Larch")
    S._reset_backend()
    started = []
    procs = []

    def popen(argv, **kw):
        p = _Fake(os.path.realpath(P.resolve_read_profile(argv[-1]).data_dir))
        started.append(argv[-1])
        procs.append(p)
        return p
    monkeypatch.setattr(subprocess, "Popen", popen)
    monkeypatch.setattr(bgworker, "argv", lambda lane, profile: ["stub", profile])
    for name, val in (("_PROCS", {}), ("_DYING", {}), ("_WATCH", {}), ("_STARTS", {}),
                      ("_GATE_STORES", {})):
        monkeypatch.setattr(bgworker, name, val)
    monkeypatch.setattr(bgworker, "_clear_earlier", lambda k: True)
    monkeypatch.setattr(bgworker, "_lock_free", lambda path: True)

    def watch(r):                                    # the real one, minus the supervisor thread
        with bgworker._PLOCK:
            bgworker._WATCH[os.path.realpath(r.data_dir)] = r
    monkeypatch.setattr(bgworker, "watch", watch)
    client = TestClient(S.build_http_app())
    client.headers.update({"Authorization": f"Bearer {TOKEN}"})
    yield SimpleNamespace(client=client, S=S, P=P, started=started, procs=procs)
    for p in procs:
        p._end()
    S._reset_backend()


def _queue_imports(P, name):
    r = P.resolve_read_profile(name)
    dd = os.path.realpath(r.data_dir)
    js = X.JobStore(os.path.join(dd, "extraction_jobs.sqlite"))
    js.add_imports([f"/invented/{name.lower()}-1.md", f"/invented/{name.lower()}-2.md"])
    return r, dd, js


def _pass_waiting_on(monkeypatch, old_list, stores):
    """A supervisor pass over `old_list`, held just before it handles its first project."""
    reached, go = threading.Event(), threading.Event()

    def held(dd):
        reached.set()
        assert go.wait(20)
        return True
    monkeypatch.setattr(bgworker, "_restart_allowed", held)
    t = threading.Thread(target=bgworker._supervise_pass, args=(stores, old_list), daemon=True)
    t.start()
    assert reached.wait(20)
    return t, go


def _released_right_after_stop(monkeypatch, t, go):
    """The route's `stop()` returns, THEN the held pass reaches the project: before the in-use
    probe and the change on disk (the order that used to fail)."""
    real = bgworker.stop

    def stop(*a, **kw):
        n = real(*a, **kw)
        go.set()
        t.join(20)
        assert not t.is_alive()
        return n
    monkeypatch.setattr(bgworker, "stop", stop)


@pytest.mark.parametrize("verb", ["delete", "rename"])
def test_a_supervisor_pass_from_before_the_route_does_not_bring_the_project_back(api, monkeypatch,
                                                                               verb):
    r, dd, js = _queue_imports(api.P, "Alder")
    assert bgworker.ensure(r, "ingest")                     # Alder is importing: a worker runs
    assert api.started == ["Alder"] and dd in bgworker._WATCH
    api.procs[0].kill()                                     # ... and it has just ended
    old_list = list(bgworker._WATCH.items())                # the supervisor takes its list ...
    t, go = _pass_waiting_on(monkeypatch, old_list, {dd: js})
    _released_right_after_stop(monkeypatch, t, go)          # ... and reaches Alder after the stop
    try:
        if verb == "delete":
            res = api.client.post("/api/v1/profiles/delete", json={"name": "Alder",
                                                                   "confirm": True})
            assert res.status_code == 200, res.text
            assert res.json().get("deleted") == "Alder", res.text
        else:
            res = api.client.post("/api/v1/profiles/rename", json={"old": "Alder",
                                                                   "new": "Rowan"})
            assert res.status_code == 200, res.text
            assert res.json().get("renamed") == "Alder", res.text
    finally:
        js.close()
    assert api.started == ["Alder"]                         # nothing started after the stop
    assert bgworker.running(dd) == {}
    assert dd not in bgworker._WATCH


class _HookLock:
    """`_PLOCK` with a hook run once, in the armed thread, right after its outermost release."""

    def __init__(self):
        self._l = threading.RLock()
        self._depth = threading.local()
        self.hook = None
        self.hook_thread = None

    def __enter__(self):
        self._l.acquire()
        self._depth.n = getattr(self._depth, "n", 0) + 1
        return self

    def __exit__(self, *exc):
        self._depth.n -= 1
        self._l.release()
        if self._depth.n == 0 and self.hook and self.hook_thread == threading.get_ident():
            h, self.hook = self.hook, None
            h()
        return False


def test_a_stop_right_after_a_request_threads_start_leaves_the_project_unwatched(api,
                                                                                monkeypatch):
    r, dd, js = _queue_imports(api.P, "Alder")
    js.close()
    lock = _HookLock()
    monkeypatch.setattr(bgworker, "_PLOCK", lock)
    real_popen = subprocess.Popen

    def popen(argv, **kw):
        p = real_popen(argv, **kw)

        def a_delete_stops_it_now():
            t = threading.Thread(target=bgworker.stop, args=(dd,), daemon=True)
            t.start()
            t.join(20)
            assert not t.is_alive()
        lock.hook, lock.hook_thread = a_delete_stops_it_now, threading.get_ident()
        return p
    monkeypatch.setattr(subprocess, "Popen", popen)
    bgworker.ensure(r, "ingest")                            # an import's request thread
    assert api.started == ["Alder"] and lock.hook is None   # the stop ran, after the start
    assert bgworker.running(dd) == {}
    assert dd not in bgworker._WATCH, "stop() was undone: the supervisor would start it again"
