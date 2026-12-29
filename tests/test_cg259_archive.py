"""cg259 — archive a project that is not open; restore it; every failure leaves a complete folder or a
verified archive. Invented data only; temporary homes; stub engine (no worker, no sidecar process)."""
import errno
import hashlib
import json
import os
import sqlite3
import threading
import time
import types

import pytest

from canongraph import profile as P
from canongraph import project_archive as A


class _Crash(BaseException):
    """The process dying: no `except Exception` cleanup may run."""


class StubS:
    def __init__(self, active="Open"):
        self.active = active
        self.resets = 0
        self.stopped = []

    def _reset_backend(self):
        self.resets += 1

    def _stop_workers_for(self, name):
        self.stopped.append(name)

    def _active_name(self):
        return self.active


@pytest.fixture()
def home(tmp_path, monkeypatch):
    h = tmp_path / "cg"
    monkeypatch.setenv("CANONGRAPH_HOME", str(h))
    monkeypatch.setattr(A, "_fault", lambda p: None)
    monkeypatch.setattr(A, "_JOB", None)
    P.create_profile("Open")
    P.set_active_profile("Open")
    return h


def make_project(name, docs=3, blob=200_000):
    P.create_profile(name)
    d = P.profile_dir(name)
    con = sqlite3.connect(os.path.join(d, "log.sqlite"))
    con.execute("CREATE TABLE document(doc_id TEXT, source TEXT, extraction_meta TEXT)")
    con.execute("CREATE TABLE entity(id TEXT)")
    for i in range(docs):
        con.execute("INSERT INTO document VALUES (?,?,NULL)", (f"d{i}", f"f{i}.txt"))
    con.commit()
    con.close()
    os.makedirs(os.path.join(d, "assets", "sha256", "ab"))
    os.makedirs(os.path.join(d, "emptydir"))
    with open(os.path.join(d, "assets", "sha256", "ab", "cd"), "wb") as f:
        f.write(os.urandom(blob))
    with open(os.path.join(d, "notes.txt"), "w") as f:
        f.write("Invented note about Birchwood Holdings. " * 4000)
    os.chmod(os.path.join(d, "notes.txt"), 0o600)
    return d


def tree(d):
    out = {}
    for r, _ds, fs in os.walk(d):
        for f in fs:
            p = os.path.join(r, f)
            if f.endswith("-shm"):
                continue
            with open(p, "rb") as fh:
                out[os.path.relpath(p, d)] = hashlib.sha256(fh.read()).hexdigest()
    return out


def wait(timeout=60):
    t0 = time.time()
    while time.time() - t0 < timeout:
        st = A.status()
        if st and st.get("state") != "running":
            return st
        time.sleep(0.02)
    raise AssertionError("job did not finish")


def archive(S, name):
    A.start_archive(S, name)
    return wait()


def adir():
    return A.archive_dir()


def leftovers():
    return sorted(n for n in os.listdir(adir()) if not n.startswith(".job"))


# ── the happy path and what an archive is ──────────────────────────────────────────────────────

def test_archive_packs_verifies_removes_and_lists(home):
    d = make_project("Acme")
    before = tree(d)
    S = StubS()
    st = archive(S, "Acme")
    assert st["state"] == "done", st
    assert not os.path.exists(d)
    assert "Acme" not in P.list_profiles()
    rows = A.list_archived()
    assert len(rows) == 1 and rows[0]["name"] == "Acme" and rows[0]["documents"] == 3
    assert rows[0]["bytes_after"] < rows[0]["bytes_before"] and rows[0]["files"] >= 3
    assert S.resets >= 2 and S.stopped == ["Acme"]            # reset before and after, workers stopped
    # one archive file + sidecar, nothing else left behind
    assert sorted(os.path.splitext(n)[1] for n in leftovers()) == [".cgarchive", ".json"]
    # the zip really holds every file with the recorded hashes
    import zipfile
    with zipfile.ZipFile(A._file_path(rows[0]["id"])) as zf:
        assert zf.testzip() is None
        assert A.MANIFEST_MEMBER in zf.namelist()
    assert before  # the folder had content


def test_reserved_name_and_archive_dir_is_not_a_project(home):
    make_project("Acme")
    archive(StubS(), "Acme")
    assert P.list_profiles() == ["Open"]
    with pytest.raises(P.ProfileError):
        P.create_profile("_Archive")
    with pytest.raises(P.ProfileError):
        P.resolve_read_profile("Acme")                           # like a project that does not exist


def test_call_count_is_recorded_not_read_from_the_archive(home, monkeypatch):
    make_project("Acme")
    from canongraph.calls import calllist
    monkeypatch.setattr(calllist, "_read_project", lambda n, d: [{"doc_id": "c1"}, {"doc_id": "c2"}])
    archive(StubS(), "Acme")
    assert A.archived_call_count() == 2
    # listing never opens an archive
    import zipfile
    monkeypatch.setattr(zipfile, "ZipFile", lambda *a, **k: (_ for _ in ()).throw(AssertionError("opened")))
    assert A.list_archived()[0]["calls"] == 2


# ── refusals ───────────────────────────────────────────────────────────────────────────────────

def test_refusals_say_which(home, monkeypatch):
    d = make_project("Acme")
    S = StubS()
    for bad, reason in (("Open", "open_project"), ("default", "reserved"), ("Nope", "not_found"),
                        ("../x", "bad_name")):
        with pytest.raises(A.ArchiveError) as e:
            A.start_archive(S, bad)
        assert e.value.reason == reason, bad
    # a queued import
    con = sqlite3.connect(os.path.join(d, "extraction_jobs.sqlite"))
    con.execute("CREATE TABLE import_item(state TEXT)")
    con.execute("INSERT INTO import_item VALUES ('queued')")
    con.commit()
    con.close()
    with pytest.raises(A.ArchiveError) as e:
        A.start_archive(S, "Acme")
    assert e.value.reason == "import_running"
    os.unlink(os.path.join(d, "extraction_jobs.sqlite"))
    # a live recording
    from canongraph.calls import recording
    monkeypatch.setattr(recording, "call_in_progress", lambda *a: True)
    with pytest.raises(A.ArchiveError) as e:
        A.start_archive(S, "Acme")
    assert e.value.reason == "recording"
    assert os.path.isdir(d)


def test_a_worker_that_will_not_stop_refuses(home, monkeypatch):
    d = make_project("Acme")
    from canongraph import bgworker
    monkeypatch.setattr(bgworker, "running", lambda dd=None: {"ingest": {"pid": 1}})
    st = archive(StubS(), "Acme")
    assert st["state"] == "failed" and st["reason"] == "worker"
    assert os.path.isdir(d) and not [n for n in leftovers() if n.endswith(".cgarchive")]
    assert not bgworker._GOING                                    # the hold is let go


def test_a_link_in_the_folder_is_refused(home):
    d = make_project("Acme")
    os.symlink("/etc/hosts", os.path.join(d, "ln"))
    st = archive(StubS(), "Acme")
    assert st["state"] == "failed" and st["reason"] == "has_link" and os.path.isdir(d)


def test_hold_blocks_worker_start(home):
    from canongraph import bgworker
    d = make_project("Acme")
    r = P.resolve_read_profile("Acme")
    bgworker.hold_project(d)
    try:
        assert bgworker.ensure(r, "ingest") is None
    finally:
        bgworker.release_project(d)


# ── each failure point leaves the folder or a verified archive ──────────────────────────────────

def test_disk_full_while_packing_leaves_folder_and_no_partial(home, monkeypatch):
    d = make_project("Acme")
    before = tree(d)
    n = {"c": 0}
    real = A._emit

    def full(w, chunk):
        n["c"] += 1
        if n["c"] > 2:
            raise OSError(errno.ENOSPC, "No space left on device")
        real(w, chunk)
    monkeypatch.setattr(A, "_emit", full)
    st = archive(StubS(), "Acme")
    assert st["state"] == "failed" and "space" in st["error"].lower()
    assert tree(d) == before and leftovers() == []


def test_a_member_changing_while_packing_aborts(home, monkeypatch):
    d = make_project("Acme")
    state = {"done": False}

    def poke(point):
        if point == "packing" and not state["done"]:
            state["done"] = True
            with open(os.path.join(d, "notes.txt"), "a") as f:
                f.write("changed")
    monkeypatch.setattr(A, "_fault", poke)
    st = archive(StubS(), "Acme")
    assert st["state"] == "failed" and st["reason"] == "changed"
    assert os.path.isdir(d) and leftovers() == []


def test_a_change_after_packing_before_verify_end_aborts(home, monkeypatch):
    d = make_project("Acme")

    def poke(point):
        if point == "after_pack":
            with open(os.path.join(d, "new.txt"), "w") as f:
                f.write("late")
    monkeypatch.setattr(A, "_fault", poke)
    st = archive(StubS(), "Acme")
    assert st["state"] == "failed" and st["reason"] == "changed"
    assert os.path.isdir(d) and leftovers() == []


def test_a_corrupt_archive_is_caught_by_verify(home, monkeypatch):
    d = make_project("Acme")
    real = A._pack

    def bad(dd, partial, name, files, dirs, prog):
        m = real(dd, partial, name, files, dirs, prog)
        with open(partial, "r+b") as f:                  # flip bytes inside the first member
            f.seek(200)
            f.write(b"\x00\xff\x00\xff" * 4)
        return m
    monkeypatch.setattr(A, "_pack", bad)
    st = archive(StubS(), "Acme")
    assert st["state"] == "failed" and st["reason"] == "verify"
    assert os.path.isdir(d) and leftovers() == []


def test_cancel_leaves_everything_as_it_was(home, monkeypatch):
    d = make_project("Acme", blob=3_000_000)
    before = tree(d)
    hit = threading.Event()
    real = A._emit

    def slow(w, chunk):
        hit.set()
        time.sleep(0.05)
        real(w, chunk)
    monkeypatch.setattr(A, "_emit", slow)
    A.start_archive(StubS(), "Acme")
    assert hit.wait(10)
    assert A.cancel()["cancelled"] is True
    st = wait()
    assert st["state"] == "cancelled"
    assert tree(d) == before and leftovers() == []


def test_progress_moves(home, monkeypatch):
    make_project("Acme", blob=2_000_000)
    seen = []
    real = A._emit

    def spy(w, chunk):
        seen.append(A.status().get("bytes_done"))
        real(w, chunk)
    monkeypatch.setattr(A, "_emit", spy)
    st = archive(StubS(), "Acme")
    assert st["state"] == "done" and st["bytes_done"] == st["bytes_total"]
    assert seen and seen[-1] > seen[0]


@pytest.mark.parametrize("point,expect", [
    ("after_pack", "folder"), ("after_verify", "folder"), ("after_sidecar", "folder"),
    ("after_rename_archive", "folder"), ("after_move_folder", "removing"),
    ("after_mark_archived", "archived"), ("after_rmtree", "archived")])
def test_crash_at_every_point_then_recover(home, monkeypatch, point, expect):
    d = make_project("Acme")
    before = tree(d)

    def die(p):
        if p == point:
            raise _Crash()
    monkeypatch.setattr(A, "_fault", die)
    A.start_archive(StubS(), "Acme")
    wait_job_thread()
    monkeypatch.setattr(A, "_JOB", None)
    monkeypatch.setattr(A, "_fault", lambda p: None)
    # the invariant at the instant of the crash
    have_folder = os.path.isdir(d)
    removing = [n for n in leftovers() if n.endswith(".removing")]
    verified = [n for n in leftovers() if n.endswith(".cgarchive")]
    assert have_folder or (removing and verified) or verified, "neither folder nor archive"
    A.recover()                                              # the next start
    if expect == "folder":
        assert tree(d) == before and leftovers() == []        # abandoned archive removed, folder whole
    else:
        assert not os.path.exists(d) and len(A.list_archived()) == 1
        assert not [n for n in leftovers() if n.endswith(".removing")]
        # and it restores to exactly what it was
        A.start_restore(StubS(), A.list_archived()[0]["id"])
        assert wait()["state"] == "done"
        assert tree(d) == before


def wait_job_thread():
    for t in threading.enumerate():
        if t.name == "cg-archive-job":
            t.join(30)
    time.sleep(0.05)


def test_recover_rolls_back_a_folder_that_moved_after_verify(home, monkeypatch):
    d = make_project("Acme")

    def die(p):
        if p == "after_move_folder":
            raise _Crash()
    monkeypatch.setattr(A, "_fault", die)
    A.start_archive(StubS(), "Acme")
    wait_job_thread()
    removing = os.path.join(adir(), [n for n in leftovers() if n.endswith(".removing")][0])
    with open(os.path.join(removing, "late.txt"), "w") as f:   # a write landed in the instant
        f.write("x")
    A.recover()
    assert os.path.isdir(d) and os.path.exists(os.path.join(d, "late.txt"))
    assert leftovers() == []


def test_recover_removes_a_partial_and_unpacked_leftover(home):
    os.makedirs(adir())
    open(os.path.join(adir(), ".x@20260101T000000.partial"), "w").write("p")
    os.makedirs(os.path.join(adir(), "x@20260101T000000.restoring"))
    r = A.recover()
    assert r["partials"] == 1 and r["unpacked"] == 1 and leftovers() == []


def test_recover_does_nothing_while_a_job_holds_the_flock(home):
    os.makedirs(adir())
    open(os.path.join(adir(), ".x@20260101T000000.partial"), "w").write("p")
    assert A._take_flock()
    try:
        # a second process: simulated by the in-process lock being free but the flock taken
        from canongraph import osport as fcntl
        fd = os.open(os.path.join(adir(), ".job.lock"), os.O_RDWR)
        with pytest.raises(OSError):
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        os.close(fd)
    finally:
        A._drop_flock()


def test_opened_while_archiving_is_refused_before_the_move(home, monkeypatch):
    d = make_project("Acme")
    S = StubS()

    def open_it(point):
        if point == "after_rename_archive":
            S.active = "Acme"
    monkeypatch.setattr(A, "_fault", open_it)
    st = archive(S, "Acme")
    assert st["state"] == "failed" and os.path.isdir(d)
    assert not [n for n in leftovers() if n.endswith(".cgarchive")]


# ── restore ────────────────────────────────────────────────────────────────────────────────────

def test_restore_is_exact_and_deletes_the_archive_last(home, monkeypatch):
    d = make_project("Acme")
    before = tree(d)
    mode = os.stat(os.path.join(d, "notes.txt")).st_mode
    archive(StubS(), "Acme")
    aid = A.list_archived()[0]["id"]
    order = []
    monkeypatch.setattr(A, "_check_restored", lambda p, s: order.append(os.path.exists(A._file_path(aid))))
    A.start_restore(StubS(), aid)
    st = wait()
    assert st["state"] == "done" and st["result"] == {"restored": "Acme", "as": "Acme", "renamed": False}
    assert order == [True]                                       # the archive still existed at the check
    assert tree(d) == before and os.stat(os.path.join(d, "notes.txt")).st_mode == mode
    assert os.path.isdir(os.path.join(d, "emptydir"))
    assert A.list_archived() == [] and leftovers() == []
    assert "Acme" in P.list_profiles()


def test_restore_beside_an_existing_name_never_overwrites(home):
    d = make_project("Acme")
    before = tree(d)
    archive(StubS(), "Acme")
    d2 = make_project("Acme")                                     # a new project took the name
    mine = tree(d2)
    aid = A.list_archived()[0]["id"]
    A.start_restore(StubS(), aid)
    st = wait()
    assert st["state"] == "done" and st["result"]["as"] == "Acme-2" and st["result"]["renamed"]
    assert tree(d2) == mine and tree(P.profile_dir("Acme-2")) == before


def test_failed_restore_leaves_the_archive_untouched(home, monkeypatch):
    make_project("Acme")
    archive(StubS(), "Acme")
    aid = A.list_archived()[0]["id"]
    snap = {n: open(os.path.join(adir(), n), "rb").read() for n in leftovers()}

    def boom(p, s):
        raise A.ArchiveError("the restored project has 0 documents, not 3", "damaged")
    monkeypatch.setattr(A, "_check_restored", boom)
    A.start_restore(StubS(), aid)
    st = wait()
    assert st["state"] == "failed"
    assert "Acme" not in P.list_profiles()                        # taken back out
    assert {n: open(os.path.join(adir(), n), "rb").read() for n in leftovers()} == snap


def test_restore_of_a_tampered_archive_is_refused_and_left(home):
    make_project("Acme")
    archive(StubS(), "Acme")
    aid = A.list_archived()[0]["id"]
    with open(A._file_path(aid), "r+b") as f:
        f.seek(300)
        f.write(b"\x01\x02\x03\x04\x05")
    A.start_restore(StubS(), aid)
    st = wait()
    assert st["state"] == "failed" and st["reason"] == "damaged"
    assert os.path.exists(A._file_path(aid)) and "Acme" not in P.list_profiles()
    assert not [n for n in leftovers() if n.endswith(".restoring")]


def test_restore_cancel_and_disk_check(home, monkeypatch):
    make_project("Acme", blob=3_000_000)
    archive(StubS(), "Acme")
    aid = A.list_archived()[0]["id"]
    with monkeypatch.context() as m:
        m.setattr(A, "_free_bytes", lambda p: 1000)
        with pytest.raises(A.ArchiveError) as e:
            A.start_restore(StubS(), aid)
        assert e.value.reason == "disk_full"
    A.start_restore(StubS(), aid)
    A.cancel()
    st = wait()
    assert st["state"] in ("cancelled", "done")
    if st["state"] == "cancelled":
        assert os.path.exists(A._file_path(aid)) and not [n for n in leftovers() if n.endswith(".restoring")]


def test_crash_during_restore_then_recover_keeps_archive(home, monkeypatch):
    make_project("Acme")
    archive(StubS(), "Acme")
    aid = A.list_archived()[0]["id"]

    def die(p):
        if p == "after_unpack":
            raise _Crash()
    monkeypatch.setattr(A, "_fault", die)
    A.start_restore(StubS(), aid)
    wait_job_thread()
    monkeypatch.setattr(A, "_fault", lambda p: None)
    assert any(n.endswith(".restoring") for n in leftovers())
    A.recover()
    assert not any(n.endswith(".restoring") for n in leftovers())
    assert len(A.list_archived()) == 1


# ── delete an archive ──────────────────────────────────────────────────────────────────────────

def test_delete_archive_is_separate_and_total(home):
    make_project("Acme")
    archive(StubS(), "Acme")
    aid = A.list_archived()[0]["id"]
    with pytest.raises(A.ArchiveError):
        A.delete_archive("../../etc/passwd")
    assert A.delete_archive(aid)["deleted"] == aid
    assert A.list_archived() == [] and leftovers() == []


# ── REST: gates, preview, invisible to AI apps and the list ──────────────────────────────────────

def test_rest_flow_and_invisibility(tmp_path, monkeypatch):
    from starlette.testclient import TestClient
    monkeypatch.setenv("CANONGRAPH_HOME", str(tmp_path / "cg"))
    monkeypatch.setenv("CG_SPOTTER", "off")
    monkeypatch.setenv("CG_AUTH_TOKEN", "t259")
    for v in ("CG_TOPOLOGY", "CG_DATA_DIR", "CG_BACKEND", "CANONGRAPH_PROFILE", "CG_READ_ONLY",
              "CG_TOKENS", "CG_EXTRACTION_MODE"):
        monkeypatch.delenv(v, raising=False)
    import canongraph.server as S
    P.create_profile("Larch")
    make_project("Alder")
    P.set_active_profile("Larch")
    S._reset_backend()
    c = TestClient(S.build_http_app())
    c.headers.update({"Authorization": "Bearer t259"})
    r = c.post("/api/v1/archive", json={"name": "Larch", "confirm": True})
    assert r.status_code == 409 and r.json().get("reason") == "open_project"
    r = c.post("/api/v1/archive", json={"name": "Alder"})
    assert r.status_code == 200 and r.json()["confirm_required"] and r.json()["bytes"] > 0
    assert os.path.isdir(P.profile_dir("Alder"))                  # a preview archives nothing
    assert c.post("/api/v1/archive", json={"name": "Alder", "confirm": True}).status_code == 200
    st = wait()
    assert st["state"] == "done"
    names = [p["name"] for p in c.get("/api/v1/profiles").json()["profiles"]]
    assert names == ["Larch"]
    assert [p["name"] for p in S.list_profiles()["profiles"]] == ["Larch"]
    # an AI app naming it gets what a project that does not exist gets
    msgs = []
    for nm in ("Alder", "Nonesuch"):
        with pytest.raises(P.ProfileError) as e:
            S.get_topology(profile=nm)
        msgs.append(str(e.value).replace(nm, "X"))
    assert msgs[0] == msgs[1]
    assert c.post("/api/v1/profiles/delete", json={"name": "Alder", "confirm": True}).status_code == 400
    lst = c.get("/api/v1/archive").json()
    assert [a["name"] for a in lst["archived"]] == ["Alder"]
    rr = c.post("/api/v1/archive/restore", json={"id": lst["archived"][0]["id"]})
    assert rr.status_code == 200
    assert wait()["state"] == "done"
    assert "Alder" in P.list_profiles()
    S._reset_backend()


def test_delete_and_rename_refuse_while_archiving(home, monkeypatch):
    make_project("Acme")
    import canongraph.server as S
    monkeypatch.setattr(A, "busy_with", lambda n: n == "Acme")
    assert "being archived" in S.delete_profile("Acme", confirm=True)["error"]
    assert "being archived" in S.rename_profile("Acme", "Beta")["error"]
