"""cg290 item 1: a worker never opens a project for writing inside the delete window. Invented data only."""
import json
import os
import sqlite3
import time
from types import SimpleNamespace

import pytest


@pytest.fixture()
def project(tmp_path, monkeypatch):
    h = tmp_path / "cg"
    monkeypatch.setenv("CANONGRAPH_HOME", str(h))
    for v in ("CG_TOPOLOGY", "CG_DATA_DIR", "CG_BACKEND", "CANONGRAPH_PROFILE"):
        monkeypatch.delenv(v, raising=False)
    import canongraph.server as S
    from canongraph import profile as P, writegate
    S._reset_backend()
    P.create_profile("Larch")
    P.set_active_profile("Larch")
    S._reset_backend()
    r = P.resolve_read_profile("Larch")
    yield SimpleNamespace(dd=os.path.realpath(r.data_dir), home=h)
    writegate.disarm()
    S._reset_backend()


def _events(dd):
    c = sqlite3.connect(os.path.join(dd, "log.sqlite"))
    try:
        return c.execute("SELECT COUNT(*) FROM event_log").fetchone()[0]
    finally:
        c.close()


def _foreign_mark(project):
    """A mark written by ANOTHER live process (the parent test runner), as a second engine would."""
    from canongraph import bgworker
    d = project.home / bgworker.MARK_DIR
    d.mkdir(parents=True, exist_ok=True)
    pid = os.getppid()
    p = d / f"{bgworker._mark_prefix(project.dd)}{pid}.json"
    p.write_text(json.dumps({"pid": pid, "start": bgworker._proc_start(pid), "at": time.time(),
                             "folder": "Larch"}))
    return p


def _run_worker_main(monkeypatch, S, run_extract):
    from canongraph import bgworker, enginelog
    import logging
    exits = []

    def fake_exit(code):
        exits.append(code)
        raise SystemExit(code)
    monkeypatch.setattr(os, "_exit", fake_exit)
    # main() writes the process environment and module state: put all of it back (see cg277 test)
    for var in ("CG_WORKER_LANE", "CG_EXTRACTION_MODE", "CG_SQLITE_BUSY_MS"):
        monkeypatch.setenv(var, os.environ.get(var, ""))
        if os.environ[var] == "":
            monkeypatch.delenv(var, raising=False)
    monkeypatch.setattr(bgworker, "_PROFILE", bgworker._PROFILE)
    monkeypatch.setattr(enginelog, "init", lambda *a, **k: None)
    monkeypatch.setattr(logging, "basicConfig", lambda *a, **k: None)
    monkeypatch.setattr(bgworker, "_read_stdin", lambda: None)
    monkeypatch.setattr(bgworker, "_watch_parent", lambda: None)
    monkeypatch.setattr(bgworker, "_watch_ceiling", lambda lane: None)
    monkeypatch.setattr(os, "nice", lambda n: 0)
    monkeypatch.setattr(bgworker, "take_lane_lock", lambda *a, **k: True)
    monkeypatch.setattr(bgworker, "run_extract", run_extract)
    with pytest.raises(SystemExit):
        bgworker.main(["--lane", "extract", "--profile", "Larch"])
    return exits


_N = [0]


def _write(S):
    _N[0] += 1
    nm = f"Larch Nursery {_N[0]}"
    S._store().append_event("entity", {"properties": {"name": nm}}, entity_type="organization",
                            entity_key=nm)


def test_a_mark_set_after_start_up_stops_the_next_write_and_the_worker_exits_0(project, monkeypatch):
    from canongraph import bgworker, writegate
    import canongraph.server as S
    monkeypatch.setattr(writegate, "CACHE_SECONDS", 0.0)
    seen = {}

    def run_extract(S_):
        _write(S_)                                  # the first write: no mark, goes through
        seen["before"] = _events(project.dd)
        _foreign_mark(project)                      # the delete starts HERE, after the start-up checks
        _write(S_)                                  # must not happen
        seen["after_write"] = True
        return "idle"
    exits = _run_worker_main(monkeypatch, S, run_extract)
    assert exits == [0]
    assert "after_write" not in seen
    assert _events(project.dd) == seen["before"]


def test_this_processs_own_mark_is_never_read_from_the_cache(project, monkeypatch):
    """The cache bounds the on-disk look only: a mark in this process's memory stops the very next write."""
    from canongraph import bgworker, writegate
    import canongraph.server as S
    assert writegate.CACHE_SECONDS == 1.0
    seen = {}

    def run_extract(S_):
        _write(S_)                                  # fills the cache with "not going"
        seen["before"] = _events(project.dd)
        bgworker.hold_project(project.dd)
        try:
            _write(S_)
            seen["wrote"] = True
        finally:
            bgworker.release_project(project.dd)
        return "idle"
    exits = _run_worker_main(monkeypatch, S, run_extract)
    assert exits == [0] and "wrote" not in seen
    assert _events(project.dd) == seen["before"]


def test_a_reopen_of_the_store_inside_the_window_leaves_before_opening(project, monkeypatch):
    from canongraph import bgworker, writegate
    from canongraph.backends import factory
    import canongraph.server as S
    monkeypatch.setattr(writegate, "CACHE_SECONDS", 0.0)
    seen = {}

    def run_extract(S_):
        S_._store()
        _foreign_mark(project)
        S_._reset_backend()                         # the next call REOPENS the store
        S_._store()
        seen["reopened"] = True
        return "idle"
    exits = _run_worker_main(monkeypatch, S, run_extract)
    assert exits == [0] and "reopened" not in seen


def test_an_ordinary_engine_is_never_stopped(project):
    """Not armed (not a worker): a mark never stops a write here (the actions run in engines)."""
    from canongraph import bgworker, writegate
    import canongraph.server as S
    assert writegate._ARMED is None
    bgworker.hold_project(project.dd)
    try:
        _write(S)
    finally:
        bgworker.release_project(project.dd)
    assert _events(project.dd) >= 1


def test_the_cost_per_write_is_bounded(project, monkeypatch):
    """100 writes inside one second: ONE look at the mark folder (and no `stat` of it), not one per write."""
    from canongraph import bgworker, writegate
    import canongraph.server as S
    S._store()
    S._seed_process_target("Larch") if hasattr(S, "_seed_process_target") else None
    bgworker.arm_write_gate(S, "extract")
    mark_dir = bgworker._mark_dir()
    calls = {"listdir": 0, "stat": 0, "open": 0}
    real_listdir, real_stat = os.listdir, os.stat

    def listdir(p=".", *a, **k):
        if os.fspath(p) == mark_dir:
            calls["listdir"] += 1
        return real_listdir(p, *a, **k)

    def stat(p, *a, **k):
        if isinstance(p, (str, bytes, os.PathLike)) and mark_dir in os.fsdecode(p):
            calls["stat"] += 1
        return real_stat(p, *a, **k)
    monkeypatch.setattr(os, "listdir", listdir)
    monkeypatch.setattr(os, "stat", stat)
    t0 = time.monotonic()
    for _ in range(100):
        _write(S)
    took = time.monotonic() - t0
    n_windows = int(took / writegate.CACHE_SECONDS) + 1
    assert calls["listdir"] <= n_windows and calls["stat"] <= n_windows, (calls, took)
    # and with the cache off, it is exactly one listdir per write, never more
    monkeypatch.setattr(writegate, "CACHE_SECONDS", 0.0)
    calls.update(listdir=0, stat=0)
    for _ in range(20):
        _write(S)
    assert calls["listdir"] <= 20 and calls["stat"] == 0, calls
    writegate.disarm()
