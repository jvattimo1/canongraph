"""cg260 — independent review of cg259 (archive a project). Each test here failed before its fix.
Invented data only; temporary homes; stub engine; the other processes are ones these tests start."""
import os
import subprocess
import sys
import textwrap
import time

import pytest

from canongraph import engine_lock
from canongraph import profile as P
from canongraph import project_archive as A

from tests.test_cg259_archive import StubS, make_project, wait, leftovers  # noqa: F401
from tests.test_cg259_archive import tree as _tree


def tree(d):
    return {k: v for k, v in _tree(d).items() if k != "engine.lock"}   # made by the probe itself


@pytest.fixture()
def home(tmp_path, monkeypatch):
    h = tmp_path / "cg"
    monkeypatch.setenv("CANONGRAPH_HOME", str(h))
    monkeypatch.setattr(A, "_fault", lambda p: None)
    monkeypatch.setattr(A, "_JOB", None)
    P.create_profile("Open")
    P.set_active_profile("Open")
    return h


def _child(code: str, home) -> subprocess.Popen:
    env = dict(os.environ, CANONGRAPH_HOME=str(home),
               PYTHONPATH=os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
    return subprocess.Popen([sys.executable, "-c", textwrap.dedent(code)], env=env,
                            stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)


def _await(path, proc, timeout=30):
    t0 = time.time()
    while not os.path.exists(path):
        if proc.poll() is not None:
            raise AssertionError(proc.stderr.read())
        if time.time() - t0 > timeout:
            raise AssertionError("child never got ready")
        time.sleep(0.02)


# ── an engine that opens the project while it is being archived ────────────────────────────────

def test_project_opened_in_this_process_during_the_job_is_not_removed(home, monkeypatch):
    """A request of this engine opening the project after the job's reset (a watched folder's
    ingest, a cross-project read) holds its files: the folder must not be deleted under it."""
    d = make_project("Acme")
    before = tree(d)
    held = []

    def hook(p):
        if p == "after_rename_archive":
            held.append(engine_lock.hold(d))
    monkeypatch.setattr(A, "_fault", hook)
    A.start_archive(StubS(), "Acme")
    st = wait()
    try:
        assert st["state"] == "failed", st
        assert os.path.isdir(d) and tree(d) == before
        assert A.list_archived() == [] and leftovers() == []
    finally:
        for h in held:
            engine_lock.release(h)


def test_project_opened_by_another_engine_during_the_job_is_not_removed(home, monkeypatch, tmp_path):
    """An AI app's engine (another process) opens the project between the job's in-use probe and
    the move: what it writes would go into the folder being deleted. The job must give way."""
    d = make_project("Acme")
    before = tree(d)
    ready, done = str(tmp_path / "ready"), str(tmp_path / "done")
    procs = []

    def hook(p):
        if p == "after_rename_archive":
            procs.append(_child(f"""
                import os, time
                from canongraph import engine_lock
                h = engine_lock.hold({d!r})
                open({ready!r}, "w").close()
                while not os.path.exists({done!r}):
                    time.sleep(0.02)
                """, home))
            _await(ready, procs[0])
    monkeypatch.setattr(A, "_fault", hook)
    A.start_archive(StubS(), "Acme")
    st = wait()
    open(done, "w").close()
    for p in procs:
        p.wait(30)
    assert st["state"] == "failed", st
    assert os.path.isdir(d) and tree(d) == before
    assert A.list_archived() == [] and leftovers() == []


# ── deleting an archive whose job has not finished ──────────────────────────────────────────────

def test_delete_archive_refuses_while_another_process_is_archiving_it(home, tmp_path):
    """Another engine's job has a verified archive (sidecar `pending`) and is about to remove the
    folder: deleting that archive now would leave neither."""
    d = make_project("Acme")
    before = tree(d)
    ready, go = str(tmp_path / "ready"), str(tmp_path / "go")
    child = _child(f"""
        import os, sys, time, json
        sys.path.insert(0, {os.path.dirname(os.path.abspath(__file__))!r})
        from canongraph import project_archive as A
        from test_cg259_archive import StubS
        def hook(p):
            if p == "after_rename_archive":
                open({ready!r}, "w").close()
                while not os.path.exists({go!r}):
                    time.sleep(0.02)
        A._fault = hook
        A.start_archive(StubS(), "Acme")
        while A.status().get("state") == "running":
            time.sleep(0.02)
        print(json.dumps(A.status(), default=str))
        """, home)
    _await(ready, child)
    aid = [n[:-5] for n in os.listdir(A.archive_dir()) if n.endswith(".json")][0]
    try:
        with pytest.raises(A.ArchiveError):
            A.delete_archive(aid)
    finally:
        open(go, "w").close()
        out, err = child.communicate(timeout=60)
    assert '"state": "done"' in out, (out, err)
    assert not os.path.exists(d)
    # the promise: the archive is there and restores to exactly the folder
    assert [r["id"] for r in A.list_archived()] == [aid]
    A.start_restore(StubS(), aid)
    assert wait()["state"] == "done"
    assert tree(d) == before


def test_delete_archive_refuses_a_pending_archive(home, monkeypatch):
    """A crash left a verified archive with its sidecar `pending` and the folder in place: the
    start-up repair decides about it; a delete must not."""
    class Crash(BaseException):
        pass

    d = make_project("Acme")

    def die(p):
        if p == "after_rename_archive":
            raise Crash()
    monkeypatch.setattr(A, "_fault", die)
    A.start_archive(StubS(), "Acme")
    for t in __import__("threading").enumerate():
        if t.name == "cg-archive-job":
            t.join(30)
    monkeypatch.setattr(A, "_JOB", None)
    aid = [n[:-5] for n in os.listdir(A.archive_dir()) if n.endswith(".json")][0]
    with pytest.raises(A.ArchiveError):
        A.delete_archive(aid)
    assert os.path.exists(A._file_path(aid)) and os.path.isdir(d)
