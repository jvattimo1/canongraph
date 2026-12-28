"""cg223: at most one project imports at a time (CG_IMPORT_PROJECTS_AT_ONCE, default 1, at most 4).

Invented data only. Worker children are fakes: nothing real is started or signalled."""
import os
import subprocess
from types import SimpleNamespace

import pytest

from canongraph import bgworker, extraction_jobs as X


class _Fake:
    n = 0

    def __init__(self, *a, **k):
        _Fake.n += 1
        self.pid = 40000 + _Fake.n
        self.code = None
        self.stdin = SimpleNamespace(write=lambda b: None, flush=lambda: None)

    def poll(self):
        return self.code


@pytest.fixture
def world(tmp_path, monkeypatch):
    home = tmp_path / "home"
    home.mkdir()
    monkeypatch.setenv("CANONGRAPH_HOME", str(home))
    monkeypatch.delenv("CG_IMPORT_PROJECTS_AT_ONCE", raising=False)
    started = []

    def popen(argv, **kw):
        p = _Fake()
        started.append((argv[-1], p))
        return p
    monkeypatch.setattr(subprocess, "Popen", popen)
    monkeypatch.setattr(bgworker, "argv", lambda lane, profile: ["stub", profile])
    monkeypatch.setattr(bgworker, "watch", lambda r: None)
    # cg336: an earlier test in the same process may have left the real supervisor thread running. It reads the
    # module's globals every two seconds, so it would see THESE patched books and start workers of its own
    # (an extra start, or one between two lines of a test) whenever a loaded machine let a tick land mid-test.
    # Its passes do nothing while this world stands.
    monkeypatch.setattr(bgworker, "_supervise_pass", lambda stores, watched: None)
    monkeypatch.setattr(bgworker, "_report_exits", lambda: None)
    monkeypatch.setattr(bgworker, "_sample_rss", lambda: None)
    monkeypatch.setattr(bgworker, "_forget_recycled", lambda: None)
    monkeypatch.setattr(bgworker, "_PROCS", {})
    monkeypatch.setattr(bgworker, "_DYING", {})
    monkeypatch.setattr(bgworker, "_WATCH", {})
    monkeypatch.setattr(bgworker, "_STARTS", {})
    monkeypatch.setattr(bgworker, "_GATE_STORES", {})
    monkeypatch.setattr(bgworker, "_clear_earlier", lambda k: True)
    monkeypatch.setattr(bgworker, "_lock_free", lambda path: True)
    projs = {}
    for name in ("Larch", "Alder"):
        d = home / name
        d.mkdir()
        dd = os.path.realpath(str(d))
        js = X.JobStore(os.path.join(dd, "extraction_jobs.sqlite"))
        projs[name] = SimpleNamespace(data_dir=dd, name=name, js=js)
        bgworker._WATCH[dd] = projs[name]
    (home / "config.json").write_text('{"active": "Larch"}')

    def screen(name):
        (home / "config.json").write_text('{"active": "%s"}' % name)
    return SimpleNamespace(p=projs, started=started, screen=screen, home=home)


def _rows(p, n=3):
    p.js.add_imports([f"/invented/{p.name}-{i}.md" for i in range(n)])


def _drain(p):
    p.js._exec("UPDATE import_item SET state='searchable'")


def test_the_limit_is_one_by_default_and_at_most_four(monkeypatch):
    monkeypatch.delenv("CG_IMPORT_PROJECTS_AT_ONCE", raising=False)
    assert bgworker.import_limit() == 1
    for raw, want in (("2", 2), ("9", 4), ("0", 1), ("x", 1), ("-3", 1)):
        monkeypatch.setenv("CG_IMPORT_PROJECTS_AT_ONCE", raw)
        assert bgworker.import_limit() == want


def test_a_second_project_waits_while_the_first_has_rows_then_starts(world):
    L, A = world.p["Larch"], world.p["Alder"]
    _rows(L)
    _rows(A)
    assert bgworker.ensure(L, "ingest")                      # Larch is on screen
    assert bgworker.ensure(A, "ingest") is None              # Alder waits; its rows stay queued
    assert [n for n, _ in world.started] == ["Larch"]
    assert A.js.imports_pending() == 3                       # durable, untouched
    assert bgworker.waiting_for(A) == "Larch"
    assert bgworker.waiting_note(A) == {"project": "Larch", "files": 3}
    _drain(L)                                                # Larch's queues are empty
    assert bgworker.waiting_for(A) is None
    assert bgworker.ensure(A, "ingest")
    assert [n for n, _ in world.started] == ["Larch", "Alder"]


def test_opening_the_waiting_project_starts_it_at_once(world):
    L, A = world.p["Larch"], world.p["Alder"]
    _rows(L)
    _rows(A)
    assert bgworker.ensure(L, "ingest")
    assert bgworker.ensure(A, "ingest") is None
    world.screen("Alder")
    assert bgworker.ensure(A, "ingest")                      # on screen: always runs
    assert [n for n, _ in world.started] == ["Larch", "Alder"]
    # and nothing was stopped to make room
    assert all(p.poll() is None for _, p in world.started)


def test_the_setting_raises_the_limit(world, monkeypatch):
    L, A = world.p["Larch"], world.p["Alder"]
    _rows(L)
    _rows(A)
    monkeypatch.setenv("CG_IMPORT_PROJECTS_AT_ONCE", "2")
    assert bgworker.ensure(L, "ingest")
    assert bgworker.ensure(A, "ingest")
    assert [n for n, _ in world.started] == ["Larch", "Alder"]


def test_a_project_with_a_worker_but_no_rows_does_not_hold_the_others_back(world):
    L, A = world.p["Larch"], world.p["Alder"]
    _rows(L)
    assert bgworker.ensure(L, "ingest")
    _drain(L)                                                # the worker lingers, idle
    _rows(A)
    assert bgworker.ensure(A, "ingest")


def test_the_lane_a_running_worker_is_never_stopped_to_enforce_the_limit(world):
    L, A = world.p["Larch"], world.p["Alder"]
    _rows(A)
    world.screen("Alder")
    assert bgworker.ensure(A, "ingest")                      # Alder started first
    _rows(L)
    world.screen("Larch")                                    # the person opens Larch
    assert bgworker.ensure(L, "ingest")                      # it runs (on screen) beside Alder
    assert all(p.poll() is None for _, p in world.started)
    assert len(world.started) == 2


def test_nothing_is_lost_across_a_restart(world):
    L, A = world.p["Larch"], world.p["Alder"]
    _rows(L)
    _rows(A)
    assert bgworker.ensure(L, "ingest")
    assert bgworker.ensure(A, "ingest") is None
    world.p["Alder"].js.close()
    reopened = X.JobStore(os.path.join(A.data_dir, "extraction_jobs.sqlite"))
    assert reopened.imports_pending() == 3                   # still queued after a "restart"
    bgworker._PROCS.clear()                                  # the engine restarted: no children
    bgworker._GATE_STORES.clear()
    assert bgworker.ensure(L, "ingest")                      # the person's project first
    assert bgworker.ensure(A, "ingest") is None              # Alder still waits behind it
    assert bgworker.waiting_note(A) == {"project": "Larch", "files": 3}


def test_the_import_status_says_who_a_project_waits_for(world, monkeypatch):
    from canongraph import import_queue
    L, A = world.p["Larch"], world.p["Alder"]
    _rows(L)
    _rows(A)
    bgworker.ensure(L, "ingest")
    bgworker.ensure(A, "ingest")
    S = SimpleNamespace(_job_store=lambda: A.js, _spotter_enabled=lambda: False,
                        _resolved=lambda: A)
    snap = import_queue._snapshot(S, 0, None)
    assert snap["waiting_for"] == {"project": "Larch", "files": 3}
    _drain(L)
    assert "waiting_for" not in import_queue._snapshot(S, 0, None)
