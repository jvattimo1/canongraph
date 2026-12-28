"""cg226: review of the cg223 import limit. Invented data only; worker children are fakes."""
import os
import subprocess
from types import SimpleNamespace

import pytest

from canongraph import bgworker, extraction_jobs as X


class _Fake:
    n = 0

    def __init__(self):
        _Fake.n += 1
        self.pid = 50000 + _Fake.n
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
    started, watched = [], []

    def popen(argv, **kw):
        p = _Fake()
        started.append((argv[-1], p))
        return p

    def watch(r):                       # what `watch` records, without a supervisor thread
        watched.append(r.name)
        bgworker._WATCH[os.path.realpath(r.data_dir)] = r
    monkeypatch.setattr(subprocess, "Popen", popen)
    monkeypatch.setattr(bgworker, "argv", lambda lane, profile: ["stub", profile])
    monkeypatch.setattr(bgworker, "watch", watch)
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
    (home / "config.json").write_text('{"active": "Larch"}')
    return SimpleNamespace(p=projs, started=started, watched=watched)


def _rows(p, n=3):
    p.js.add_imports([f"/invented/{p.name}-{i}.md" for i in range(n)])


def test_a_project_held_back_is_supervised_so_it_starts_when_the_other_drains(world):
    """A project whose rows were queued while it was not opened in this engine (a retry or an
    import into a named project after a restart, `ingest_file(profile=…)`) and that the limit
    holds back must still be supervised: otherwise nothing starts it when the other project
    drains, and its files wait until the person opens it."""
    L, A = world.p["Larch"], world.p["Alder"]
    _rows(L)
    assert bgworker.ensure(L, "ingest")                     # Larch, on screen, runs
    _rows(A)
    assert bgworker.ensure(A, "ingest") is None             # Alder is held back ...
    assert os.path.realpath(A.data_dir) in bgworker._WATCH  # ... and watched, so it is retried
    L.js._exec("UPDATE import_item SET state='searchable'")
    assert bgworker.ensure(A, "ingest")


def test_rows_a_paused_reading_will_not_take_do_not_hold_another_project_back(world):
    """Larch's Reading is paused with documents queued and its extract worker alive (a paused
    worker with a batch in hand never leaves: `_run_extract`). Those rows cannot run, so Larch is
    not "importing": Alder must not wait behind it for ever."""
    L, A = world.p["Larch"], world.p["Alder"]
    for i in range(4):
        L.js.enqueue(f"doc-{i}", "v1")
    L.js.set_paused(True)
    assert bgworker.ensure(L, "extract")                    # alive, paused, rows queued
    _rows(A)
    assert bgworker.waiting_for(A) is None
    assert bgworker.ensure(A, "ingest")


def test_a_paused_project_still_counts_the_document_being_read_and_its_files(world):
    L, A = world.p["Larch"], world.p["Alder"]
    L.js.enqueue("doc-1", "v1")
    L.js.set_paused(True)
    _rows(L, 2)                                             # files still being imported
    assert bgworker.ensure(L, "ingest")
    _rows(A)
    assert bgworker.waiting_for(A) == "Larch"
