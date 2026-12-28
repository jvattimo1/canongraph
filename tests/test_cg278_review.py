"""cg278 — independent review of cg277: the defects found, each with a test that fails without its fix.
Invented data only (plants and trees), temporary homes."""
import os
import subprocess
import sys
import threading
import time

import pytest

from tests.test_cg277_leftovers import home, project, _wait, REPO  # noqa: F401


# ── 1. a mark that cannot be written refuses the action (never done unmarked) ─────────────────────────

def _block_marks(home_dir):
    """A FILE where the marks' folder goes: the mark cannot be written (as on a full or read-only disk)."""
    from canongraph import bgworker
    home_dir.mkdir(parents=True, exist_ok=True)
    (home_dir / bgworker.MARK_DIR).write_text("in the way")


def test_a_delete_whose_mark_cannot_be_written_is_refused_and_changes_nothing(project):
    import canongraph.server as S
    from canongraph import bgworker, profile as P
    _block_marks(project.home)
    out = S.delete_profile("Larch", confirm=True)
    assert "error" in out and "Larch" in P.list_profiles()
    assert "could not be marked" in out["error"] and str(project.home) not in out["error"]
    assert project.dd not in bgworker._GOING            # no in-memory mark left behind either


def test_a_rename_whose_mark_cannot_be_written_is_refused(project):
    import canongraph.server as S
    from canongraph import profile as P
    _block_marks(project.home)
    out = S.rename_profile("Larch", "Rowan")
    assert "error" in out and "Larch" in P.list_profiles() and "Rowan" not in P.list_profiles()


def test_an_archive_whose_mark_cannot_be_written_fails_with_plain_words(project, monkeypatch):
    import canongraph.server as S
    from canongraph import bgworker, project_archive as PA, profile as P
    _block_marks(project.home)

    def went_on(*a, **k):
        raise AssertionError("the archive went on unmarked")
    monkeypatch.setattr(S, "_stop_workers_for", went_on)
    with pytest.raises(PA.ArchiveError) as ei:
        PA._run_archive(S, "Larch", project.dd)
    assert "could not be marked" in str(ei.value) and "Larch" in P.list_profiles()
    assert project.dd not in bgworker._GOING


# ── 2. the whole-project checks of the start-up resume do not run under the supervisor's lock ──────────

def test_the_open_checks_do_not_hold_the_supervisors_lock_while_they_read_the_project(project, monkeypatch):
    import canongraph.server as S
    from canongraph import bgworker
    monkeypatch.setenv("CANONGRAPH_PROFILE", "Larch")
    S._reset_backend()
    S._store()
    inside, go = threading.Event(), threading.Event()

    def slow_needed(*a, **k):
        inside.set()
        go.wait(20)
        return False
    from canongraph.tabular import compact, backfill
    monkeypatch.setattr(compact, "needed", slow_needed)
    monkeypatch.setattr(backfill, "needed", lambda S_: False)
    monkeypatch.setattr(bgworker, "watch", lambda r: None)
    monkeypatch.setattr(bgworker, "ensure", lambda r, ln: None)
    r = S._resolved()
    t = threading.Thread(target=S._open_checks, args=(r, ""), kwargs={"opened": S._store()}, daemon=True)
    t.start()
    try:
        assert inside.wait(20), "the check never ran"
        got = []

        def take():
            ok = bgworker._PLOCK.acquire(timeout=2.0)
            got.append(ok)
            if ok:
                bgworker._PLOCK.release()
        u = threading.Thread(target=take, daemon=True)
        u.start()
        u.join(5)
        assert got == [True], "a request thread waited for a whole-project read under the supervisor's lock"
    finally:
        go.set()
        t.join(20)


def test_the_open_checks_still_queue_the_maintenance_task_when_it_is_needed(project, monkeypatch):
    import canongraph.server as S
    from canongraph import bgworker
    monkeypatch.setenv("CANONGRAPH_PROFILE", "Larch")
    S._reset_backend()
    S._store()
    from canongraph.tabular import compact, backfill
    monkeypatch.setattr(compact, "needed", lambda s: True)
    monkeypatch.setattr(backfill, "needed", lambda S_: False)
    monkeypatch.setattr(bgworker, "watch", lambda r: None)
    monkeypatch.setattr(bgworker, "ensure", lambda r, ln: None)
    S._open_checks(S._resolved(), "", opened=S._store())
    assert S._job_store().task_pending(compact.TASK)
    # and none while the project is going away
    S._job_store()
    with bgworker.going_away(project.dd):
        monkeypatch.setattr(S, "_queue_maintenance", lambda *a, **k: pytest.fail("queued while going away"))
        S._open_checks(S._resolved(), "", opened=S._store())


# ── 3. a mark this process did not make, under its own (reused) pid, is not trusted ─────────────────────

def test_a_stale_mark_under_this_processs_own_pid_does_not_block_its_workers(project):
    import json
    from canongraph import bgworker
    d = project.home / bgworker.MARK_DIR
    d.mkdir()
    # left by a crashed engine that had this pid before this process got it
    (d / f"{bgworker._mark_prefix(project.dd)}{os.getpid()}.json").write_text(
        json.dumps({"pid": os.getpid(), "start": "Thu Jan  1 00:00:00 1970", "at": time.time(), "folder": "Larch"}))
    assert project.dd not in bgworker._GOING
    assert not bgworker.going_on_disk(project.dd)
    assert not bgworker.is_going_away(project.dd)
    # this process's own mark still counts while it stands
    with bgworker.going_away(project.dd):
        assert bgworker.going_on_disk(project.dd)
    assert not bgworker.going_on_disk(project.dd)


# ── 4. two processes: a worker that already holds the project open when the mark is written ─────────────

_HOLDER = r'''
import os, sys, time
sys.path.insert(0, REPO)
from canongraph import engine_lock
h = engine_lock.hold(sys.argv[1])
open(sys.argv[2], "w").close()
while not os.path.exists(sys.argv[3]):
    time.sleep(0.05)
'''.replace("REPO", repr(REPO))


@pytest.mark.parametrize("action", ["delete", "rename", "archive"])
def test_an_action_refuses_while_another_process_already_holds_the_project_open(project, tmp_path, action):
    """The other order of the table: the worker (a long import) opened the store BEFORE the mark."""
    import canongraph.server as S
    from canongraph import bgworker, project_archive as PA, profile as P
    ready, stop = str(tmp_path / "ready"), str(tmp_path / "stop")
    child = subprocess.Popen([sys.executable, "-c", _HOLDER, project.dd, ready, stop],
                             env={**os.environ, "CANONGRAPH_HOME": str(project.home)})
    try:
        assert _wait(lambda: os.path.exists(ready), 60)
        if action == "delete":
            out = S.delete_profile("Larch", confirm=True)
            assert "in use" in out.get("error", "")
        elif action == "rename":
            out = S.rename_profile("Larch", "Rowan")
            assert "in use" in out.get("error", "")
        else:
            with pytest.raises(PA.ArchiveError) as ei:
                PA._run_archive(S, "Larch", project.dd)
            assert ei.value.reason == "in_use"
        assert "Larch" in P.list_profiles() and os.path.isdir(project.dd)
        assert not bgworker.going_on_disk(project.dd)          # the refusal took its mark away
        assert not (project.home / bgworker.MARK_DIR).exists()
    finally:
        open(stop, "w").close()
        child.wait(30)


# ── 5. a busy store is not read as "no figures" by the change digest ───────────────────────────────────

class _Busy:
    def query(self, sql, params=()):
        import sqlite3
        raise sqlite3.OperationalError("database is locked")


class _NoTable:
    def query(self, sql, params=()):
        import sqlite3
        raise sqlite3.OperationalError("no such table: observation")


def test_a_busy_store_surfaces_as_busy_from_every_observation_read():
    import sqlite3
    from canongraph import changes as C
    with pytest.raises(sqlite3.OperationalError):
        C._rows_by_id(_Busy(), ["o1"])
    with pytest.raises(sqlite3.OperationalError):
        C._slot_pages(_Busy(), [("s", "m", "p", "b")], ["d1"])
    with pytest.raises(sqlite3.OperationalError):
        list(C._mine_pages(_Busy(), ["d1"]))


def test_a_memory_with_no_figures_still_answers_empty():
    from canongraph import changes as C
    assert C._rows_by_id(_NoTable(), ["o1"]) == {}
    assert C._slot_pages(_NoTable(), [("s", "m", "p", "b")], ["d1"]) == []
    assert list(C._mine_pages(_NoTable(), ["d1"])) == []


# ── 6. the mark names the folder however its name is spelt in case ───────────────────────────────────

def test_a_mark_is_seen_by_an_engine_that_spells_the_project_in_another_case(project):
    from canongraph import bgworker
    other = os.path.join(os.path.dirname(project.dd), "larch")      # "Larch" as an AI app may have typed it
    assert other != project.dd
    with bgworker.going_away(project.dd):
        assert bgworker.going_on_disk(other)
    assert not bgworker.going_on_disk(other)
