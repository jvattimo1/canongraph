"""cg250: the supervisor works from a list of memories it took a moment earlier. A memory that
`stop()` dropped in between (delete, rename, "restart worker") must not get a worker again.
Invented data only; worker children are fakes. The order is forced by calling one supervisor pass
with the list taken BEFORE the stop, exactly what a supervisor held up by a slow memory does."""
import os
import subprocess
from types import SimpleNamespace

import pytest

from canongraph import bgworker, extraction_jobs as X


class _Fake:
    n = 0

    def __init__(self):
        _Fake.n += 1
        self.pid = 60000 + _Fake.n
        self.code = None
        self.stdin = SimpleNamespace(write=lambda b: None, flush=lambda: None, close=lambda: None)

    def poll(self):
        return self.code

    def wait(self, t=None):
        self.code = 0
        return 0


@pytest.fixture
def world(tmp_path, monkeypatch):
    home = tmp_path / "home"
    home.mkdir()
    monkeypatch.setenv("CANONGRAPH_HOME", str(home))
    monkeypatch.delenv("CG_IMPORT_PROJECTS_AT_ONCE", raising=False)
    started = []

    def popen(argv, **kw):
        p = _Fake()
        started.append(argv[-1])
        return p
    monkeypatch.setattr(subprocess, "Popen", popen)
    monkeypatch.setattr(bgworker, "argv", lambda lane, profile: ["stub", profile])
    for name, val in (("_PROCS", {}), ("_DYING", {}), ("_WATCH", {}), ("_STARTS", {}),
                      ("_GATE_STORES", {})):
        monkeypatch.setattr(bgworker, name, val)
    monkeypatch.setattr(bgworker, "_clear_earlier", lambda k: True)
    monkeypatch.setattr(bgworker, "_lock_free", lambda path: True)
    monkeypatch.setattr(bgworker, "watch", lambda r: bgworker._WATCH.__setitem__(
        os.path.realpath(r.data_dir), r))
    d = home / "Larch"
    d.mkdir()
    dd = os.path.realpath(str(d))
    js = X.JobStore(os.path.join(dd, "extraction_jobs.sqlite"))
    js.add_imports(["/invented/larch-1.md", "/invented/larch-2.md"])
    larch = SimpleNamespace(data_dir=dd, name="Larch", js=js)
    return SimpleNamespace(p=larch, started=started)


def test_a_memory_stop_dropped_is_not_started_again_from_the_supervisors_old_list(world):
    L = world.p
    bgworker._WATCH[os.path.realpath(L.data_dir)] = L
    old_list = list(bgworker._WATCH.items())          # the supervisor looks at its memories ...
    bgworker.stop(L.data_dir)                         # ... the person deletes the memory ...
    bgworker._supervise_pass({}, old_list)            # ... and the supervisor gets to it
    assert world.started == []
    assert bgworker._PROCS == {}
    assert os.path.realpath(L.data_dir) not in bgworker._WATCH


def test_a_memory_still_watched_is_started_from_the_supervisors_list(world):
    L = world.p
    bgworker._WATCH[os.path.realpath(L.data_dir)] = L
    bgworker._supervise_pass({}, list(bgworker._WATCH.items()))
    assert world.started == ["Larch"]


def test_a_list_from_an_earlier_set_of_memories_starts_nothing_in_a_new_one(world, monkeypatch):
    """The same property in the tests' own terms: a supervisor left running by an earlier test
    holds that test's memories; with the books swapped for this test's it must start nothing."""
    L = world.p
    bgworker._WATCH[os.path.realpath(L.data_dir)] = L
    old_list = list(bgworker._WATCH.items())
    monkeypatch.setattr(bgworker, "_WATCH", {})
    monkeypatch.setattr(bgworker, "_PROCS", {})
    bgworker._supervise_pass({}, old_list)
    assert world.started == [] and bgworker._PROCS == {}
