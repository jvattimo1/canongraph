"""cg296 — independent review of cg290 (write gate, reserved names, the doc_id index). Invented data only."""
import os

import pytest


def test_a_failed_read_of_this_processs_start_time_is_not_kept_for_ever(monkeypatch):
    """A `ps` that failed once (stubbed Popen in a test, a timeout under swap) left every later mark
    of this process without its start time (and made the cg277 mark test depend on test order)."""
    from canongraph import bgworker
    monkeypatch.setattr(bgworker, "_OWN_START", [])
    real = bgworker._proc_start
    monkeypatch.setattr(bgworker, "_proc_start", lambda pid: None)
    assert bgworker._own_start() is None
    monkeypatch.setattr(bgworker, "_proc_start", real)
    assert bgworker._own_start()                    # read again, and now kept
    assert bgworker._OWN_START and bgworker._OWN_START[0] == bgworker._own_start()


class _Left(Exception):
    pass


def test_a_worker_never_claims_queues_or_settles_a_file_inside_the_delete_window(tmp_path):
    """cg290 gated `JobStore._exec` only: `claim_import` (the start of every ingest step),
    `finish_import`, `add_imports`, `add_task` and `start_rebuild` wrote straight to the connection."""
    from canongraph import extraction_jobs as X, writegate
    path = str(tmp_path / "extraction_jobs.sqlite")
    js = X.JobStore(path)
    js.add_imports([str(tmp_path / "oak.txt")])
    writegate.arm(lambda: True, lambda: (_ for _ in ()).throw(_Left()))
    try:
        for call in (lambda: js.claim_import("host:1"),
                     lambda: js.add_imports([str(tmp_path / "elm.txt")]),
                     lambda: js.add_task("refresh", {"tree": "birch"}),
                     lambda: js.finish_import(1, "done", doc_id="oak"),
                     lambda: js.start_rebuild(1, ["oak"])):
            writegate._LEAVING = False                 # each call on its own: the leave raised
            writegate._SET, writegate._AT = False, 0.0
            with pytest.raises(_Left):
                call()
    finally:
        writegate.disarm()
    import sqlite3
    c = sqlite3.connect(path)
    try:
        assert c.execute("SELECT state, owner FROM import_item").fetchall() == [("queued", None)]
        assert c.execute("SELECT COUNT(*) FROM task").fetchone()[0] == 0
        assert c.execute("SELECT COUNT(*) FROM graph_rebuild").fetchone()[0] == 0
    finally:
        c.close()


def test_a_second_thread_does_not_begin_its_write_while_the_first_one_is_leaving(tmp_path):
    """The leave takes a moment (its log line, then `os._exit`). Another thread that asked in that
    moment was let through and began its write inside the window."""
    import threading
    from canongraph import extraction_jobs as X, writegate
    js = X.JobStore(str(tmp_path / "extraction_jobs.sqlite"))
    js.add_imports([str(tmp_path / "willow.txt")])
    inside, go_on = threading.Event(), threading.Event()

    def leave():                                     # the first thread, on its way out
        inside.set()
        go_on.wait(10)
        raise _Left()
    writegate.arm(lambda: True, leave)
    out = {}

    def first():
        try:
            js.claim_import("host:1")
        except _Left:
            out["first"] = "left"
    t = threading.Thread(target=first)
    t.start()
    try:
        assert inside.wait(10)
        try:
            out["second"] = js.claim_import("host:2")     # another thread of the same worker
        except writegate.ProjectGoingAway:
            out["second"] = "refused"
    finally:
        go_on.set()
        t.join(10)
        writegate.disarm()
    assert out == {"first": "left", "second": "refused"}
    import sqlite3
    c = sqlite3.connect(str(tmp_path / "extraction_jobs.sqlite"))
    try:
        assert c.execute("SELECT state FROM import_item").fetchall() == [("queued",)]
    finally:
        c.close()


def test_an_existing_project_whose_name_starts_with_a_dot_opens_lists_archives_and_comes_back(tmp_path, monkeypatch):
    """Only NEW uses of such a name are refused. A project named `.rowan` from before cg290 can be
    archived; its restore is bringing back the same project, not a new name, so it is not refused
    (it was: archived, it could never come back)."""
    import shutil
    from canongraph import profile as P, project_archive as A
    from tests.test_cg259_archive import StubS, make_project, wait
    h = tmp_path / "cg"
    monkeypatch.setenv("CANONGRAPH_HOME", str(h))
    for v in ("CG_TOPOLOGY", "CG_DATA_DIR", "CG_BACKEND", "CANONGRAPH_PROFILE"):
        monkeypatch.delenv(v, raising=False)
    monkeypatch.setattr(A, "_fault", lambda p: None)
    monkeypatch.setattr(A, "_JOB", None)
    P.create_profile("Open")
    P.set_active_profile("Open")
    make_project("rowan")
    shutil.move(str(h / "rowan"), str(h / ".rowan"))          # as an older version could leave it
    assert ".rowan" in P.list_profiles()
    assert P.resolve_read_profile(".rowan").data_dir          # opens
    with pytest.raises(P.ProfileError):
        P.create_profile(".birch")                            # a NEW use is refused
    A.start_archive(StubS(), ".rowan")
    assert wait().get("state") == "done", A.status()
    assert ".rowan" not in P.list_profiles()
    listed = A.list_archived()                                # it was a hidden file: never listed
    assert [r["name"] for r in listed] == [".rowan"]
    A.start_restore(StubS(), listed[0]["id"])
    assert wait().get("state") == "done", A.status()
    assert "rowan" in P.list_profiles() and ".rowan" not in P.list_profiles()   # back, without the dot


def test_an_existing_dot_project_can_be_renamed_away_and_still_opens(tmp_path, monkeypatch):
    import shutil
    from canongraph import profile as P
    h = tmp_path / "cg"
    monkeypatch.setenv("CANONGRAPH_HOME", str(h))
    for v in ("CG_TOPOLOGY", "CG_DATA_DIR", "CG_BACKEND", "CANONGRAPH_PROFILE"):
        monkeypatch.delenv(v, raising=False)
    P.create_profile("hazel")
    shutil.move(str(h / "hazel"), str(h / ".hazel"))
    assert ".hazel" in P.list_profiles() and P.resolve_read_profile(".hazel").data_dir
    P.set_active_profile(".hazel")                            # an existing name is still used
    P.rename_profile(".hazel", "hazel")
    assert "hazel" in P.list_profiles() and ".hazel" not in P.list_profiles()


def test_the_conductor_job_store_is_gated_too(tmp_path):
    """`conductor_jobs.sqlite` lives in the project folder and the extract worker writes it."""
    from canongraph import writegate
    from canongraph.conductor.jobs import ConductorJobStore
    js = ConductorJobStore(str(tmp_path / "conductor_jobs.sqlite"))
    writegate.arm(lambda: True, lambda: (_ for _ in ()).throw(_Left()))
    try:
        with pytest.raises(_Left):
            js.create("model_pass", {"doc_id": "notes/oak.md"})
    finally:
        writegate.disarm()
    assert js.all() == []


def test_a_worker_that_leaves_for_a_delete_hands_its_job_back_uncounted(monkeypatch):
    from canongraph import bgworker
    handed = []

    class JS:
        def hand_back(self, owner):
            handed.append(owner)
            return 1
    monkeypatch.setattr(bgworker, "_HAND_BACK", [JS(), "host:7"])
    monkeypatch.setattr(bgworker, "_bye", lambda *a, **k: None)
    monkeypatch.setattr(os, "_exit", lambda code: (_ for _ in ()).throw(SystemExit(code)))
    with pytest.raises(SystemExit) as e:
        bgworker._leave_now("extract")
    assert e.value.code == 0 and handed == ["host:7"]
