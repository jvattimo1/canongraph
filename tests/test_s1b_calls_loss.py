"""s1b: a call is never silently lost or doubled. Every name here is invented."""
import json
import logging
import os
import subprocess
import time

import pytest

from canongraph import bgworker, private_fs
from canongraph.calls import jobs, recording as REC, sorting, stt, sttmodels as M, transcribe
from canongraph.calls.model import Segment, Transcript
from tests.test_cg154_calls_to_sort import S, SID, SID2, _fake_build, make_session, _manifest  # noqa: F401


def _state(sid):
    return REC.manifest(sid)["state"]


def _pending_ids():
    return [r["id"] for r in REC.pending_sessions()]


# ── B1: a recording whose job ends badly is not lost ─────────────────────────────────────────

def test_b1_a_cancelled_queued_recording_goes_back_to_the_list(S, monkeypatch):
    monkeypatch.setattr(jobs, "_ensure_worker", lambda *a, **k: None)     # the job stays queued
    make_session(SID)
    out = REC.finish(S, SID)
    assert _state(SID) == "submitted" and SID not in _pending_ids()
    assert jobs.cancel(out["job"]["id"])
    assert _state(SID) == "stopped" and SID in _pending_ids()
    jobs.clear_finished()
    assert SID in _pending_ids()


def test_b1_a_recording_that_waits_too_long_for_memory_goes_back(S, monkeypatch):
    monkeypatch.setenv("CG_STT_WAIT_MIN", "0")
    monkeypatch.setattr(M, "memory_check", lambda *a, **k: {"ok": False, "available_gb": 1.0, "needed_gb": 4.0})
    _fake_build(monkeypatch)
    make_session(SID)
    out = REC.finish(S, SID)
    assert jobs.wait_idle(30)
    end = time.monotonic() + 5
    while _state(SID) != "stopped" and time.monotonic() < end:
        time.sleep(0.02)
    assert jobs.get(out["job"]["id"])["code"] == "low_memory"
    assert _state(SID) == "stopped" and SID in _pending_ids()


def test_b1_an_unexpected_error_in_the_transcription_puts_the_recording_back(S, monkeypatch):
    def boom(sid, progress=None, cancel=None, recognizer=None):
        raise RuntimeError("model blew up")
    monkeypatch.setattr(REC, "build_transcript", boom)
    make_session(SID)
    out = REC.finish(S, SID)
    assert jobs.wait_idle(30)
    end = time.monotonic() + 5
    while _state(SID) != "stopped" and time.monotonic() < end:
        time.sleep(0.02)
    assert jobs.get(out["job"]["id"])["code"] == "engine_error"
    assert _state(SID) == "stopped" and SID in _pending_ids()


def test_b1_a_submitted_recording_with_no_live_job_is_listed(S, monkeypatch):
    monkeypatch.setattr(jobs, "_ensure_worker", lambda *a, **k: None)
    make_session(SID, state="submitted", job_id="0123456789ab")         # its job is gone
    make_session(SID2, state="submitted")                                # never got a job id
    assert SID in _pending_ids() and SID2 in _pending_ids()


def test_b1_a_submitted_recording_with_an_active_job_is_not_listed(S, monkeypatch):
    monkeypatch.setattr(jobs, "_ensure_worker", lambda *a, **k: None)
    make_session(SID)
    REC.finish(S, SID)
    assert _state(SID) == "submitted" and SID not in _pending_ids()


# ── B2: two recordings with one file name are two calls ──────────────────────────────────────

def _fake_files(monkeypatch, seen):
    texts = iter(["Monday: the larch order is confirmed for twelve units.",
                  "Thursday: Birch will review the alder budget on Friday."])

    def fake(path, name=None, progress=None, cancel=None, qos=None, recognizer=None, do_diarize=True):
        seen.append(name)
        t = next(texts)
        tr = Transcript(title="Recording", started_at="2026-11-20", date_basis="file name", duration_s=40.0,
                        platform="Recording", format="audio",
                        segments=[Segment("Speaker 1", 1.0, 20.0, t, [(1.0, t)]),
                                  Segment("Speaker 2", 21.0, 40.0, "Understood, thank you.", [(21.0, "Understood, thank you.")])])
        return tr, {"audio_s": 40.0, "seconds": 1.0, "x_realtime": 40.0, "speakers": 2, "words": 20,
                    "diarized": True, "diarization_error": None}
    monkeypatch.setattr(transcribe, "transcribe_file", fake)


def _media(tmp_path, folder, name="Recording.m4a"):
    d = tmp_path / folder
    d.mkdir(exist_ok=True)
    p = d / name
    p.write_bytes(os.urandom(64))
    return str(p)


def test_b2_two_same_named_recordings_are_two_documents(S, monkeypatch, tmp_path):
    seen = []
    _fake_files(monkeypatch, seen)
    a = jobs.submit(S, _media(tmp_path, "mon"))
    assert jobs.wait_idle(30)
    b = jobs.submit(S, _media(tmp_path, "thu"))
    assert jobs.wait_idle(30)
    ja, jb = jobs.get(a["id"]), jobs.get(b["id"])
    assert ja["state"] == "done" and jb["state"] == "done", (ja, jb)
    assert ja["doc_id"] != jb["doc_id"]
    ids = [d["doc_id"] for d in S.list_documents(limit=500)["documents"]]
    assert ja["doc_id"] in ids and jb["doc_id"] in ids
    assert seen == ["Recording.m4a", "Recording.m4a"]               # the visible title stays the file name
    assert ja["name"] == "Recording.m4a"


def test_b2_two_same_named_unsorted_recordings_file_as_two_documents(S, monkeypatch, tmp_path):
    seen = []
    _fake_files(monkeypatch, seen)
    a = jobs.submit(S, _media(tmp_path, "mon"), unsorted=True)
    assert jobs.wait_idle(30)
    b = jobs.submit(S, _media(tmp_path, "thu"), unsorted=True)
    assert jobs.wait_idle(30)
    ra = sorting.file(S, a["id"], ["tidewater"])
    rb = sorting.file(S, b["id"], ["tidewater"])
    da = ra["results"][0]["doc_id"]
    db = rb["results"][0]["doc_id"]
    assert da != db


def test_b2_an_old_job_keeps_the_id_it_had():
    assert jobs.doc_id_of({"name": "Recording.m4a"}) == "Recording.m4a"
    assert jobs.doc_id_of({"name": "Recording.m4a", "doc_name": "Recording.m4a · abc123"}) == "Recording.m4a · abc123"


# ── finding 1: a job another live process runs is left to it ─────────────────────────────────

def _write_rows(rows, age=1200):   # a file untouched for 20 minutes unless a test says otherwise (L4)
    q = jobs.queue_dir()
    q.mkdir(parents=True, exist_ok=True)
    (q / "jobs.json").write_text(json.dumps(rows))
    if age:
        old = time.time() - age
        os.utime(q / "jobs.json", (old, old))


def _row(jid, state="transcribing", owner=None, **kw):
    q = jobs.queue_dir() / jid
    q.mkdir(parents=True, exist_ok=True)
    f = q / "Larch call.m4a"
    f.write_bytes(b"x")
    r = {"id": jid, "name": "Larch call.m4a", "state": state, "progress": 0.4, "stage": "Transcribing",
         "created_at": time.time(), "staged": str(f), "profile": None, "origin": "calls"}
    if owner is not None:
        r["owner"] = owner
    r.update(kw)
    return r


def _dead_pid():
    p = subprocess.Popen(["/usr/bin/true"])
    p.wait()
    return p.pid


def _hold_worker(monkeypatch):
    monkeypatch.setattr(jobs, "_ensure_worker", lambda *a, **k: None)


def test_f1_a_job_running_in_another_live_process_is_not_queued_here(S, monkeypatch):
    _hold_worker(monkeypatch)
    pid = os.getppid()
    _write_rows([_row("aaaaaaaaaaa1", owner={"pid": pid, "start": jobs._start_of(pid)})])
    jobs.reset()
    jobs.recover()
    assert "aaaaaaaaaaa1" not in jobs._JOBS or jobs._JOBS["aaaaaaaaaaa1"]["state"] != "queued"
    jobs._save(True)
    rows = json.loads((jobs.queue_dir() / "jobs.json").read_text())
    kept = [r for r in rows if r["id"] == "aaaaaaaaaaa1"]
    assert kept and kept[0]["state"] == "transcribing"             # still its row, as its owner wrote it


def test_f1_a_job_whose_owner_is_gone_is_queued_again(S, monkeypatch):
    _hold_worker(monkeypatch)
    _write_rows([_row("aaaaaaaaaaa2", owner={"pid": _dead_pid(), "start": 1704067200})])
    jobs.reset()
    jobs.recover()
    assert jobs._JOBS["aaaaaaaaaaa2"]["state"] == "queued"


def test_f1_a_reused_pid_is_not_a_live_owner(S, monkeypatch):
    _hold_worker(monkeypatch)
    pid = os.getppid()
    _write_rows([_row("aaaaaaaaaaa3", owner={"pid": pid, "start": 978307200})])
    jobs.reset()
    jobs.recover()
    assert jobs._JOBS["aaaaaaaaaaa3"]["state"] == "queued"


def test_f1_a_job_this_process_owned_and_a_legacy_row_are_queued_again(S, monkeypatch):
    _hold_worker(monkeypatch)
    _write_rows([_row("aaaaaaaaaaa4", owner={"pid": os.getpid(), "start": jobs._own_epoch()}),
                 _row("aaaaaaaaaaa5")])
    jobs.reset()
    jobs.recover()
    assert jobs._JOBS["aaaaaaaaaaa4"]["state"] == "queued" and jobs._JOBS["aaaaaaaaaaa5"]["state"] == "queued"


def test_f1_a_running_job_carries_its_owner(S, monkeypatch, tmp_path):
    seen = {}

    def fake(path, name=None, progress=None, cancel=None, qos=None, recognizer=None, do_diarize=True):
        with jobs._LOCK:
            seen.update({k: dict(j) for k, j in jobs._JOBS.items()})
        raise stt.Cancelled()
    monkeypatch.setattr(transcribe, "transcribe_file", fake)
    job = jobs.submit(S, _media(tmp_path, "x"))
    assert jobs.wait_idle(30)
    row = seen[job["id"]]          # rows other tests left in the shared file may be held too
    assert row["owner"]["pid"] == os.getpid()


# ── finding 3: a corrupt jobs.json is set aside, never overwritten ───────────────────────────

def _bad_files():
    return sorted(p.name for p in jobs.queue_dir().glob("jobs.json.bad-*"))


def test_f3_a_corrupt_file_is_set_aside_on_load(S, caplog):
    q = jobs.queue_dir()
    q.mkdir(parents=True, exist_ok=True)
    (q / "jobs.json").write_text('[{"id": "aaaaaaaaaaa6", "state": "que')
    jobs.reset()
    with caplog.at_level(logging.WARNING, logger="canongraph"):
        jobs.recover()
    assert len(_bad_files()) == 1
    assert (q / _bad_files()[0]).read_text().startswith('[{"id"')
    warned = [r.getMessage() for r in caplog.records if r.levelno >= logging.WARNING]
    assert warned and not any(str(q) in w or "jobs.json" in w for w in warned)


def test_f3_a_save_never_overwrites_an_unreadable_file(S):
    q = jobs.queue_dir()
    q.mkdir(parents=True, exist_ok=True)
    (q / "jobs.json").write_text("not json at all")
    jobs.reset()
    jobs._save(True)
    bad = _bad_files()
    assert len(bad) == 1 and (q / bad[0]).read_text() == "not json at all"
    assert json.loads((q / "jobs.json").read_text()) == []


def test_f3_write_private_flushes_and_syncs_before_the_rename(tmp_path, monkeypatch):
    calls = []
    real_fsync, real_replace = os.fsync, os.replace
    monkeypatch.setattr(private_fs, "_sync_to_disk", lambda fd: (calls.append("fsync"), real_fsync(fd))[1])
    monkeypatch.setattr(os, "replace", lambda a, b: (calls.append(("replace", os.path.basename(a))), real_replace(a, b))[1])
    private_fs.write_private(tmp_path / "x.json", "[1]", durable=True)
    private_fs.write_private(tmp_path / "x.json", "[2]", durable=True)
    assert calls[0] == "fsync" and calls[1][0] == "replace"
    names = [c[1] for c in calls if isinstance(c, tuple)]
    assert len(set(names)) == 2                                   # one temp name per writer
    assert (tmp_path / "x.json").read_text() == "[2]"


# ── finding 5: staged copies that belong to no job are swept ─────────────────────────────────

def _old(path, days):
    t = time.time() - days * 86400
    for p in [*path.rglob("*"), path]:
        os.utime(p, (t, t))


def test_f5_old_folders_of_no_job_are_swept_and_live_ones_are_not(S, monkeypatch):
    _hold_worker(monkeypatch)
    monkeypatch.setattr(jobs, "_SWEEP_ORPHANS", True)
    q = jobs.queue_dir()
    q.mkdir(parents=True, exist_ok=True)
    mine = _row("bbbbbbbbbbb1", state="failed", error="x", finished_at=time.time())
    _write_rows([mine])
    orphan_old = q / "bbbbbbbbbbb2"
    orphan_new = q / "bbbbbbbbbbb3"
    for d in (orphan_old, orphan_new):
        d.mkdir()
        (d / "copy.m4a").write_bytes(b"x")
    to_sort = q / "to-sort"
    to_sort.mkdir()
    (to_sort / "keep.json").write_text("{}")
    other = q / "rename-0123456789"
    other.mkdir()
    for d in (orphan_old, q / "bbbbbbbbbbb1", to_sort, other):
        _old(d, 9)
    _old(orphan_new, 2)
    jobs.reset()
    jobs.recover()
    assert not orphan_old.exists()
    assert orphan_new.exists() and (q / "bbbbbbbbbbb1").exists()
    assert to_sort.exists() and other.exists()


def test_f5_nothing_is_swept_when_the_queue_file_cannot_be_read(S, monkeypatch):
    q = jobs.queue_dir()
    q.mkdir(parents=True, exist_ok=True)
    (q / "jobs.json").write_text("garbage")
    d = q / "bbbbbbbbbbb4"
    d.mkdir()
    (d / "copy.m4a").write_bytes(b"x")
    _old(d, 30)
    jobs.reset()
    jobs.recover()
    assert d.exists()


# ═══ round 2 ═════════════════════════════════════════════════════════════════════════════════

def _all_rows():
    return json.loads((jobs.queue_dir() / "jobs.json").read_text())


def _rows():
    return [r for r in _all_rows() if "removed" not in r]       # the tombstones are read apart


def _tombs():
    return {r["removed"] for r in _all_rows() if "removed" in r}


def _live_owner():
    pid = os.getppid()
    return {"pid": pid, "start": jobs._start_of(pid)}


# ── H1: no path drops a row it does not hold ─────────────────────────────────────────────────

def test_h1_a_dead_owners_running_row_is_taken_over_by_a_live_engines_save(S, monkeypatch):
    _hold_worker(monkeypatch)
    jobs.recover()
    jobs._save(True)
    _write_rows(_rows() + [_row("ccccccccccc1", "transcribing", owner={"pid": _dead_pid(), "start": 1704067200})])
    jobs._save(True)
    (row,) = [r for r in _rows() if r["id"] == "ccccccccccc1"]
    assert row["state"] == "queued" and "owner" not in row
    assert jobs._JOBS["ccccccccccc1"]["state"] == "queued"           # this engine runs it


def test_h1_a_foreign_queued_row_is_written_back_as_it_is(S, monkeypatch):
    _hold_worker(monkeypatch)
    jobs.recover()
    jobs._save(True)
    mine = _row("ccccccccccc2", "queued", owner=_live_owner())
    _write_rows([mine])
    jobs._save(True)
    (row,) = _rows()
    assert row == mine and "ccccccccccc2" not in jobs._JOBS          # still its engine's: not loaded here


def test_h1_a_row_with_no_usable_id_is_kept(S, monkeypatch):
    _hold_worker(monkeypatch)
    jobs.recover()
    jobs._save(True)
    _write_rows([{"name": "Alder.m4a", "state": "queued"}])
    jobs._save(True)
    assert _rows() == [{"name": "Alder.m4a", "state": "queued"}]


def test_h1_a_failed_queuing_leaves_no_row(S, monkeypatch, tmp_path):
    _hold_worker(monkeypatch)
    monkeypatch.setattr(jobs, "_ensure_worker", lambda *a, **k: (_ for _ in ()).throw(RuntimeError("boom")))
    with pytest.raises(RuntimeError):
        jobs.submit(S, _media(tmp_path, "x"))
    jobs._save(True)
    assert _rows() == []


def _staged_orphan(name, days=30):
    d = jobs.queue_dir() / name
    d.mkdir(parents=True, exist_ok=True)
    (d / "copy.m4a").write_bytes(b"x")
    _old(d, days)
    return d


def test_h1_the_sweep_runs_only_in_the_engine_that_serves_the_page(S, monkeypatch):
    _hold_worker(monkeypatch)
    monkeypatch.setattr(jobs, "_SWEEP_ORPHANS", False)
    _write_rows([])
    d = _staged_orphan("dddddddddd01")
    jobs.reset()
    jobs.recover()
    assert d.exists()                                                # an AI app's engine never deletes
    monkeypatch.setattr(jobs, "_SWEEP_ORPHANS", True)
    jobs.reset()
    jobs.recover()
    assert not d.exists()


def test_h1_the_sweep_keeps_a_folder_a_row_names_by_its_copy_or_a_kept_transcript(S, monkeypatch):
    _hold_worker(monkeypatch)
    monkeypatch.setattr(jobs, "_SWEEP_ORPHANS", True)
    q = jobs.queue_dir()
    q.mkdir(parents=True, exist_ok=True)
    by_copy = _staged_orphan("dddddddddd02")
    kept = _staged_orphan("dddddddddd03")
    (q / "to-sort" / "dddddddddd03").mkdir(parents=True)
    row = _row("dddddddddd09", "failed", error="x", finished_at=time.time(), staged=str(by_copy / "copy.m4a"))
    _write_rows([row])
    jobs.reset()
    jobs.recover()
    assert by_copy.exists() and kept.exists()


def test_h1_a_dead_owners_row_that_a_listing_sees_is_taken_over(S, monkeypatch):
    _hold_worker(monkeypatch)
    jobs.recover()
    _write_rows([_row("ccccccccccc5", "saving", owner={"pid": _dead_pid(), "start": 1704067200})])
    jobs.jobs()
    assert jobs._JOBS["ccccccccccc5"]["state"] == "queued"


# ── L2: a queued row is claimed before it runs ───────────────────────────────────────────────

def test_l2_a_claim_stamps_the_owner_on_the_row(S, monkeypatch):
    _hold_worker(monkeypatch)
    _write_rows([_row("eeeeeeeeeee1", "queued")])
    jobs.reset()
    jobs.recover()
    assert jobs._claim(jobs._JOBS["eeeeeeeeeee1"]) is True
    (row,) = _rows()
    assert row["owner"]["pid"] == os.getpid()


def test_l2_a_row_another_live_engine_claimed_first_is_not_run_here(S, monkeypatch):
    _hold_worker(monkeypatch)
    _write_rows([_row("eeeeeeeeeee2", "queued")])
    jobs.reset()
    jobs.recover()
    job = jobs._JOBS["eeeeeeeeeee2"]
    _write_rows([dict(_row("eeeeeeeeeee2", "queued"), owner=_live_owner())])      # the peer claims it after we loaded it
    assert jobs._claim(job) is False
    assert "eeeeeeeeeee2" not in jobs._JOBS
    jobs._save(True)
    assert _rows()[0]["owner"] == _live_owner()                      # and its row is still the peer's


def test_l2_a_queued_row_with_a_live_owner_is_not_loaded_on_start(S, monkeypatch):
    _hold_worker(monkeypatch)
    _write_rows([_row("eeeeeeeeeee3", "queued", owner=_live_owner())])
    jobs.reset()
    jobs.recover()
    assert "eeeeeeeeeee3" not in jobs._JOBS


# ── M1: Finish on a recording whose job is over queues a new transcription ───────────────────

@pytest.mark.parametrize("ended", ["cancelled", "failed", "missing"])
def test_m1_finish_on_a_stuck_recording_queues_again(S, monkeypatch, ended):
    _hold_worker(monkeypatch)
    make_session(SID)
    out = REC.finish(S, SID)
    jid = out["job"]["id"]
    with jobs._LOCK:
        if ended == "missing":
            jobs._JOBS.pop(jid)
            _write_rows([])
        else:
            jobs._JOBS[jid]["state"] = ended
    REC.set_state(SID, "submitted", job_id=jid)
    assert SID in _pending_ids()
    again = REC.finish(S, SID, title="Alder weekly")
    assert again["job"]["id"] != jid and again["job"]["state"] == "queued"
    assert _state(SID) == "submitted" and SID not in _pending_ids()


def test_m1_finish_on_an_active_job_or_a_recording_waiting_to_be_filed_returns_the_job(S, monkeypatch):
    _hold_worker(monkeypatch)
    make_session(SID)
    out = REC.finish(S, SID)
    assert REC.finish(S, SID)["job"]["id"] == out["job"]["id"]


# ── M2: a retry racing a release, and discard ────────────────────────────────────────────────

def test_m2_a_release_after_a_retry_leaves_the_recording_submitted(S, monkeypatch):
    _hold_worker(monkeypatch)
    make_session(SID)
    jid = REC.finish(S, SID)["job"]["id"]
    with jobs._LOCK:
        jobs._JOBS[jid]["state"] = "cancelled"
    jobs.retry(S, jid)
    jobs._release_session(SID, jid)
    assert _state(SID) == "submitted" and SID not in _pending_ids()


def test_m2_discard_refuses_while_the_job_is_active(S, monkeypatch):
    _hold_worker(monkeypatch)
    make_session(SID)
    REC.finish(S, SID)
    with pytest.raises(REC.RecordingError) as e:
        REC.discard(SID)
    assert e.value.code == "busy"
    assert REC.session_dir(SID).exists()


def test_l3_a_release_after_a_discard_does_not_bring_the_folder_back(S, monkeypatch):
    _hold_worker(monkeypatch)
    make_session(SID)
    jid = REC.finish(S, SID)["job"]["id"]
    jobs.cancel(jid)
    d = REC.root() / SID
    assert REC.discard(SID)
    jobs._release_session(SID, jid)
    with pytest.raises(REC.RecordingError):
        REC.set_state(SID, "stopped")
    assert not d.exists()


# ── M3: a bad file is set aside without wiping what this process holds ───────────────────────

def test_m3_after_a_set_aside_the_whole_list_is_written(S, monkeypatch):
    _hold_worker(monkeypatch)
    jobs.recover()
    with jobs._LOCK:
        jobs._JOBS["ccccccccccc3"] = {"id": "ccccccccccc3", "name": "Fern.m4a", "state": "to_sort",
                                      "unsorted": True, "filed": [], "created_at": time.time()}
        jobs._JOBS["ccccccccccc4"] = {"id": "ccccccccccc4", "name": "Oak.m4a", "state": "done",
                                      "created_at": time.time()}
    jobs._save(True)
    (jobs.queue_dir() / "jobs.json").write_text('[{"id": "cccc')
    jobs._save(True)
    assert {r["id"] for r in _rows()} == {"ccccccccccc3", "ccccccccccc4"}
    assert len(_bad_files()) == 1


def test_m3_a_read_error_is_not_a_bad_file(S, monkeypatch, caplog):
    _hold_worker(monkeypatch)
    jobs.recover()
    jobs._save(True)
    before = (jobs.queue_dir() / "jobs.json").read_text()
    real = type(jobs._state_file()).read_text

    def broken(self, *a, **k):
        if self.name == "jobs.json":
            raise OSError(24, "Too many open files")
        return real(self, *a, **k)
    with monkeypatch.context() as m, caplog.at_level(logging.WARNING, logger="canongraph"):
        m.setattr(type(jobs._state_file()), "read_text", broken)
        jobs._save(True)
    assert _bad_files() == []                                        # nothing was set aside
    assert (jobs.queue_dir() / "jobs.json").read_text() == before
    assert any("skipped" in r.getMessage() for r in caplog.records)


def test_m3_a_read_error_on_load_sets_nothing_aside_and_loads_later(S, monkeypatch):
    _hold_worker(monkeypatch)
    _write_rows([_row("ccccccccccc6", "failed", error="x", finished_at=time.time())])
    real = type(jobs._state_file()).read_text

    def broken(self, *a, **k):
        if self.name == "jobs.json":
            raise OSError(5, "I/O error")
        return real(self, *a, **k)
    jobs.reset()
    with monkeypatch.context() as m:
        m.setattr(type(jobs._state_file()), "read_text", broken)
        jobs.recover()
    assert _bad_files() == [] and "ccccccccccc6" not in jobs._JOBS
    jobs.recover()
    assert "ccccccccccc6" in jobs._JOBS


# ── M4: the id is the file name plus a hash of the audio ─────────────────────────────────────

def test_m4_the_same_recording_added_twice_keeps_one_document_id(S, monkeypatch, tmp_path):
    seen = []
    _fake_files(monkeypatch, seen)
    p = _media(tmp_path, "mon")
    a = jobs.submit(S, p)
    assert jobs.wait_idle(30)
    b = jobs.submit(S, p)
    assert jobs.wait_idle(30)
    assert jobs.get(a["id"])["doc_id"] == jobs.get(b["id"])["doc_id"]
    assert jobs.get(a["id"])["doc_id"].startswith("Recording.m4a")


def test_m4_the_id_does_not_carry_the_job_id(S, monkeypatch, tmp_path):
    _hold_worker(monkeypatch)
    out = jobs.submit(S, _media(tmp_path, "mon"))
    assert out["id"][:6] not in jobs.doc_id_of(jobs._JOBS[out["id"]])


# ── L1: owners compare by pid plus an epoch start, no ps inside a lock ───────────────────────

def test_l1_the_start_time_is_asked_in_utc_and_is_an_epoch(monkeypatch):
    seen = {}

    def fake_run(cmd, **kw):
        seen["env"] = kw["env"]

        class R:
            stdout = "Mon Jan  1 00:00:00 2024\n"
        return R()
    monkeypatch.setattr(jobs.subprocess, "run", fake_run)
    assert jobs._read_start(4242) == 1704067200
    assert seen["env"]["TZ"] == "UTC"


def test_l1_another_pids_start_is_cached_and_own_start_is_read_once(monkeypatch):
    calls = []
    monkeypatch.setattr(jobs, "_read_start", lambda pid: (calls.append(pid), 1704067200)[1])
    monkeypatch.setattr(jobs, "_START_CACHE", {})
    monkeypatch.setattr(jobs, "_SELF_START", [])
    jobs._start_of(4243)
    jobs._start_of(4243)
    jobs._own_epoch()
    jobs._own_epoch()
    assert calls.count(4243) == 1 and calls.count(os.getpid()) == 1


def test_l1_a_save_runs_no_ps_inside_the_locks(S, monkeypatch):
    _hold_worker(monkeypatch)
    jobs.recover()
    jobs._save(True)
    _write_rows([_row("ccccccccccc7", "queued", owner=_live_owner())])
    monkeypatch.setattr(jobs, "_START_CACHE", {})
    held = []
    real = jobs._read_start
    monkeypatch.setattr(jobs, "_read_start", lambda pid: (held.append(jobs._LOCK.held()), real(pid))[1])
    jobs._save(True)
    assert held and not any(held)


# ── L5: a full sync on the queue file and the recording's record only ────────────────────────

def test_l5_durable_writes_use_the_full_sync_and_plain_writes_none(tmp_path, monkeypatch):
    import fcntl
    calls = []
    monkeypatch.setattr(fcntl, "F_FULLFSYNC", 51, raising=False)
    real = fcntl.fcntl
    monkeypatch.setattr(fcntl, "fcntl", lambda fd, op, *a: calls.append(op) if op == 51 else real(fd, op, *a))
    monkeypatch.setattr(os, "fsync", lambda fd: calls.append("fsync"))
    private_fs.write_private(tmp_path / "a.json", "[1]")
    assert calls == []
    private_fs.write_private(tmp_path / "a.json", "[2]", durable=True)
    assert calls == [51]


def test_l5_the_queue_file_and_a_recordings_record_are_written_durably(S, monkeypatch):
    _hold_worker(monkeypatch)
    seen = []
    real = private_fs.write_private

    def spy(path, data, durable=False):
        seen.append((os.path.basename(str(path)), durable))
        return real(path, data, durable=durable)
    monkeypatch.setattr(jobs, "write_private", spy)
    monkeypatch.setattr(REC, "write_private", spy)
    jobs.recover()
    jobs._save(True)
    make_session(SID)
    REC.set_state(SID, "stopped")
    assert ("jobs.json", True) in seen and ("session.json", True) in seen


# ── a real pre-upgrade row: no owner, no doc_name ────────────────────────────────────────────

def test_a_pre_upgrade_row_runs_to_a_call_under_its_file_name(S, monkeypatch):
    seen = []
    _fake_files(monkeypatch, seen)
    row = _row("ffffffffff01", "queued")
    row.pop("origin")
    row.update(name="Recording.m4a", keep_audio=False, error=None, code=None, doc_id=None)
    assert "owner" not in row and "doc_name" not in row
    _write_rows([row])
    jobs.reset()
    jobs.recover()
    assert jobs.wait_idle(30)
    j = jobs.get("ffffffffff01")
    assert j["state"] == "done" and j["doc_id"] == "Recording.m4a"


# ═══ round 3: one merge rule (revisions and tombstones) ═══════════════════════════════════════

def _prow(jid, state, owner=None, **kw):
    r = _row(jid, state, owner=owner)
    r["name"] = "Juniper call.m4a"
    r.update(kw)
    return r


def test_r3_a_peers_job_that_failed_is_not_erased_by_our_save(S, monkeypatch):
    _hold_worker(monkeypatch)
    _write_rows([_prow("f00000000001", "queued", owner=_live_owner())])
    jobs.reset()
    jobs.recover()
    assert "f00000000001" not in jobs._JOBS
    _write_rows([_prow("f00000000001", "failed", owner=_live_owner(), error="boom", finished_at=time.time())])
    jobs._save(True)
    assert [r["id"] for r in _rows()] == ["f00000000001"]
    jobs._save(True)                                                  # and the peer's next save keeps it too
    assert [r["id"] for r in _rows()] == ["f00000000001"]


def test_r3_a_peers_call_waiting_to_be_filed_is_not_erased_by_our_save(S, monkeypatch):
    _hold_worker(monkeypatch)
    _write_rows([_prow("f00000000002", "transcribing", owner=_live_owner())])
    jobs.reset()
    jobs.recover()
    _write_rows([_prow("f00000000002", "to_sort", owner=_live_owner(), unsorted=True, filed=[],
                       suggestions=[], finished_at=time.time())])
    jobs._save(True)
    assert [r["id"] for r in _rows()] == ["f00000000002"]
    assert jobs._JOBS["f00000000002"]["state"] == "to_sort"          # taken in, so the list shows it


def test_r3_a_retry_is_not_undone_by_a_peers_stale_copy(S, monkeypatch):
    _hold_worker(monkeypatch)
    _write_rows([_prow("f00000000003", "failed", error="boom", finished_at=time.time())])
    jobs.reset()
    jobs.recover()
    assert jobs.retry(S, "f00000000003")["state"] == "queued"
    _write_rows([_prow("f00000000003", "failed", owner=_live_owner(), error="boom", finished_at=time.time())])
    claimed = jobs._claim(jobs._JOBS["f00000000003"])
    st = (jobs.get("f00000000003") or {}).get("state")
    assert claimed or st == "queued", (claimed, st)
    assert claimed and [r["state"] for r in _rows()] == ["queued"]


def test_r3_a_peer_that_dies_mid_run_is_picked_up_by_a_listing(S, monkeypatch):
    _hold_worker(monkeypatch)
    p = subprocess.Popen(["/bin/sleep", "60"])
    try:
        time.sleep(1.2)
        owner = {"pid": p.pid, "start": jobs._start_of(p.pid)}
        _write_rows([_prow("f00000000004", "transcribing", owner=owner)])
        jobs.reset()
        jobs.recover()
        assert "f00000000004" not in jobs._JOBS
    finally:
        p.kill()
        p.wait()
    jobs.jobs()                                                       # the file did not change
    assert jobs._JOBS["f00000000004"]["state"] == "queued"


def test_r3_a_newer_copy_wins_row_by_row_and_a_tie_keeps_the_disk_copy(S, monkeypatch):
    _hold_worker(monkeypatch)
    _write_rows([_prow("f00000000005", "to_sort", unsorted=True, filed=[], suggestions=[], rev=3,
                       finished_at=time.time())])
    jobs.reset()
    jobs.recover()
    _write_rows([_prow("f00000000005", "done", unsorted=True, filed=[{"project": "larch", "doc_id": "d"}],
                       suggestions=[], rev=4, finished_at=time.time())])
    jobs._save(True)                                                  # a peer filed it: ours is stale
    assert jobs._JOBS["f00000000005"]["state"] == "done" and _rows()[0]["rev"] == 4
    with jobs._LOCK:
        jobs._JOBS["f00000000005"]["stage"] = "Filed"                 # a change made here is a new revision
    jobs._save(True)
    assert _rows()[0]["rev"] == 5 and _rows()[0]["stage"] == "Filed"


def test_r3_a_removal_on_purpose_is_a_tombstone_every_engine_honours(S, monkeypatch):
    _hold_worker(monkeypatch)
    _write_rows([_prow("f00000000006", "failed", error="x", finished_at=time.time())])
    jobs.reset()
    jobs.recover()
    jobs.remove("f00000000006")
    jobs._save(True)
    assert _rows() == [] and _tombs() == {"f00000000006"}
    # another engine that still holds the row writes it back: the tombstone beats it
    rows = _all_rows() + [_prow("f00000000006", "failed", error="x", finished_at=time.time())]
    _write_rows(rows)
    jobs._save(True)
    assert _rows() == [] and "f00000000006" not in jobs._JOBS
    # the other direction: removed there, held here
    _write_rows([_prow("f00000000007", "failed", error="x", finished_at=time.time())])
    jobs.reset()
    jobs.recover()
    _write_rows([{"removed": "f00000000007", "at": time.time()}])
    jobs._save(True)
    assert _rows() == [] and "f00000000007" not in jobs._JOBS


def test_r3_tombstones_are_kept_30_days_and_at_most_500(S, monkeypatch):
    _hold_worker(monkeypatch)
    now = time.time()
    old = [{"removed": f"o{n:011d}", "at": now - 31 * 86400} for n in range(3)]
    many = [{"removed": f"n{n:011d}", "at": now - n} for n in range(520)]
    _write_rows(old + many)
    jobs.reset()
    jobs.recover()
    jobs._save(True)
    tombs = _tombs()
    assert len(tombs) == 500 and not any(t.startswith("o") for t in tombs)


def test_r3_the_cap_on_finished_rows_is_a_tombstone(S, monkeypatch):
    _hold_worker(monkeypatch)
    rows = [_prow(f"c{n:011d}", "done", created_at=1000.0 + n, finished_at=2000.0 + n)
            for n in range(jobs.MAX_KEPT_FINISHED + 3)]
    _write_rows(rows)
    jobs.reset()
    jobs.recover()
    jobs._save(True)
    assert len(_rows()) == jobs.MAX_KEPT_FINISHED and len(_tombs()) == 3
    jobs._save(True)
    assert len(_rows()) == jobs.MAX_KEPT_FINISHED                     # a second save does not bring them back


def test_rv3_the_cap_never_removes_a_failed_call_whose_copy_can_still_be_retried(S, monkeypatch):
    _hold_worker(monkeypatch)
    rows = [_prow(f"c{n:011d}", "failed", error="x", created_at=1000.0 + n, finished_at=2000.0 + n)
            for n in range(jobs.MAX_KEPT_FINISHED + 3)]
    _write_rows(rows)
    jobs.reset()
    jobs.recover()
    jobs._save(True)
    assert len(_rows()) == jobs.MAX_KEPT_FINISHED + 3 and not _tombs()


def test_r3_discard_of_a_call_waiting_to_be_filed_writes_a_tombstone(S, monkeypatch):
    from tests.test_cg154_calls_to_sort import _unsorted_call
    j = _unsorted_call(S, monkeypatch)
    assert sorting.discard(j["id"])
    assert j["id"] in _tombs() and j["id"] not in {r["id"] for r in _rows()}


# ── M2/M3 ────────────────────────────────────────────────────────────────────────────────────

def test_r3_the_sweep_does_nothing_while_a_set_aside_file_is_there(S, monkeypatch):
    _hold_worker(monkeypatch)
    monkeypatch.setattr(jobs, "_SWEEP_ORPHANS", True)
    q = jobs.queue_dir()
    q.mkdir(parents=True, exist_ok=True)
    _write_rows([_prow("bbbbbbbbbbb8", "failed", error="x", finished_at=time.time())])
    (q / "jobs.json.bad-20260101-000000").write_text("[")
    d = q / "bbbbbbbbbbb9"
    d.mkdir()
    (d / "copy.m4a").write_bytes(b"x")
    _old(d, 30)
    jobs.reset()
    jobs.recover()
    assert d.exists()


# ── L1 ───────────────────────────────────────────────────────────────────────────────────────

def test_r3_a_process_that_cannot_read_its_start_stamps_a_token(S, monkeypatch):
    monkeypatch.setattr(jobs, "_SELF_START", [None])
    st = jobs._owner_stamp()
    assert st["pid"] == os.getpid() and st["start"] is None and isinstance(st["token"], str) and st["token"]


def test_r3_a_token_stamp_is_dead_when_the_pid_is_gone_or_runs_another_command(S, monkeypatch):
    pid = os.getppid()
    row = _prow("f00000000008", "transcribing", owner={"pid": pid, "start": None, "token": "t0"})
    monkeypatch.setattr(jobs, "_comm_of", lambda p, cached_only=False: "cg-sidecar")
    assert jobs._owned_by_other_live(row) is True
    monkeypatch.setattr(jobs, "_comm_of", lambda p, cached_only=False: "cg-sidecar" if p == os.getpid() else "Safari")
    assert jobs._owned_by_other_live(row) is False
    row["owner"]["pid"] = _dead_pid()
    assert jobs._owned_by_other_live(row) is False


def test_r3_a_stamp_with_no_start_and_no_token_is_dead_after_a_day(S):
    pid = os.getppid()
    fresh = _prow("f00000000009", "transcribing", owner={"pid": pid, "start": None})
    assert jobs._owned_by_other_live(fresh) is True
    stale = _prow("f0000000000a", "transcribing", owner={"pid": pid, "start": None},
                  started_at=time.time() - 25 * 3600)
    assert jobs._owned_by_other_live(stale) is False


# ── L2 ───────────────────────────────────────────────────────────────────────────────────────

def test_r3_no_ps_call_runs_while_the_job_lock_is_held(S, monkeypatch):
    _write_rows([_prow("f0000000000b", "transcribing", owner=_live_owner())])
    monkeypatch.setattr(jobs, "_START_CACHE", {})
    seen = []
    monkeypatch.setattr(jobs, "_read_start", lambda pid: seen.append(pid) or 1704067200)
    with jobs._LOCK:
        jobs._warm_owners()
    assert seen == []


# ── L3 ───────────────────────────────────────────────────────────────────────────────────────

def test_r3_a_discard_landing_mid_way_leaves_the_job_cancelled(S, monkeypatch):
    make_session(SID)
    monkeypatch.setattr(jobs, "_ensure_worker", lambda *a, **k: None)
    out = REC.finish(S, SID)
    job = jobs._JOBS[out["job"]["id"]]

    def cancelled(sid, progress=None, cancel=None, recognizer=None):
        raise stt.Cancelled()
    monkeypatch.setattr(REC, "build_transcript", cancelled)
    real = REC.set_state

    def gone(sid, state, **kw):                                       # the person discarded the recording meanwhile
        raise REC.RecordingError("no such recording", "not_found")
    monkeypatch.setattr(REC, "set_state", gone)
    jobs._run_session(S, job, jobs.threading.Event(), None)
    monkeypatch.setattr(REC, "set_state", real)
    assert jobs.get(job["id"])["state"] == "cancelled"


# ── L4 ───────────────────────────────────────────────────────────────────────────────────────

def test_r3_a_row_with_no_owner_is_taken_over_only_after_ten_quiet_minutes(S, monkeypatch):
    _hold_worker(monkeypatch)
    _write_rows([_prow("f0000000000c", "transcribing")], age=30)       # an older engine wrote it a moment ago
    jobs.reset()
    jobs.recover()
    assert "f0000000000c" not in jobs._JOBS
    jobs._save(True)
    assert [r["id"] for r in _rows()] == ["f0000000000c"]              # left as written
    real = time.time
    monkeypatch.setattr(jobs.time, "time", lambda: real() + 11 * 60)
    jobs.jobs()                                                        # the entry has not changed for ten minutes
    assert jobs._JOBS["f0000000000c"]["state"] == "queued"


# ── L5 ───────────────────────────────────────────────────────────────────────────────────────

def test_r3_the_content_tag_reads_the_size_and_the_two_ends_only(S, tmp_path):
    edge = 4 << 20
    a, b, c = (tmp_path / n for n in "abc")
    body = bytes(range(251)) * 100
    a.write_bytes(body * 0 + b"A" * edge + b"x" * edge + b"Z" * edge)
    b.write_bytes(b"A" * edge + b"y" * edge + b"Z" * edge)             # the middle differs
    c.write_bytes(b"B" * edge + b"x" * edge + b"Z" * edge)             # the start differs
    assert jobs._content_tag(str(a)) == jobs._content_tag(str(b))      # documented: the middle is not read
    assert jobs._content_tag(str(a)) != jobs._content_tag(str(c))
    d = tmp_path / "d"
    d.write_bytes(b"A" * edge + b"x" * (edge + 1) + b"Z" * edge)
    assert jobs._content_tag(str(a)) != jobs._content_tag(str(d))      # the size counts


# ── the ordinary path is unchanged ───────────────────────────────────────────────────────────

def test_r3_one_engine_records_stops_transcribes_and_files_with_the_same_states(S, monkeypatch, tmp_path):
    seen = []
    _fake_files(monkeypatch, [])
    real = jobs._save

    def spy(force=False):
        for j in jobs._JOBS.values():
            if not seen or seen[-1] != j["state"]:
                seen.append(j["state"])
        return real(force)
    monkeypatch.setattr(jobs, "_save", spy)
    out = jobs.submit(S, _media(tmp_path, "mon"))
    assert jobs.wait_idle(30)
    j = jobs.get(out["id"])
    assert j["state"] == "done" and j["doc_id"]
    assert [s for i, s in enumerate(seen) if i == 0 or s != seen[i - 1]] == ["queued", "transcribing", "saving", "done"]
    assert [r["state"] for r in _rows()] == ["done"] and _tombs() == set()
    # a recorded session: stop, queue, transcribe, file
    _fake_build(monkeypatch)
    make_session(SID)
    rec = REC.finish(S, SID)
    assert jobs.wait_idle(30)
    assert jobs.get(rec["job"]["id"])["state"] == "done" and _state(SID) == "done"


# ── review 3 ─────────────────────────────────────────────────────────────────────────────────

def _peer_touch(extra_id="b0000000000b"):
    """Another engine saves the file (adds a finished row of its own), so the stamp changes."""
    rows = _all_rows()
    rows.append(_row(extra_id, "done", finished_at=time.time()))
    _write_rows(rows, age=0)


def test_rv3_a_retry_is_not_undone_by_a_listing_that_lands_before_its_save(S, monkeypatch):
    monkeypatch.setattr(jobs, "_ensure_worker", lambda *a, **k: None)
    make_session(SID)
    out = REC.finish(S, SID)
    jid = out["job"]["id"]
    assert jobs.cancel(jid)
    assert jobs.get(jid)["state"] == "cancelled"
    real = REC.set_state

    def set_state_then_listing(sid, state, **kw):
        real(sid, state, **kw)
        if state == "submitted":
            _peer_touch()           # an AI app's engine saved meanwhile
            jobs.jobs()             # the Calls screen polls
    monkeypatch.setattr(REC, "set_state", set_state_then_listing)
    got = jobs.retry(S, jid)
    assert got and got["state"] in jobs.ACTIVE
    now = jobs.get(jid)["state"]
    on_disk = next(r["state"] for r in _rows() if r["id"] == jid)
    # a worker left alive by an earlier test may already have picked it up: what matters is that the
    # Retry stands (the job is active again), not that nothing has started it yet
    assert now in jobs.ACTIVE and on_disk in jobs.ACTIVE, (now, on_disk, REC.manifest(SID)["state"])


def test_rv3_an_old_versions_queued_row_is_listed_while_it_waits(S, monkeypatch):
    monkeypatch.setattr(jobs, "_ensure_worker", lambda *a, **k: None)
    _write_rows([_row("c0000000000c", "queued")], age=30)   # the old app quit 30 s ago for the update
    jobs.reset()
    jobs.recover()
    ids = [j["id"] for j in jobs.jobs()]
    assert "c0000000000c" in ids, "a queued call from before the update is not on the Calls screen for 10 minutes"


def test_rv3_equal_size_recordings_differing_only_in_the_middle_share_a_tag(tmp_path):
    edge = 4 << 20
    a, b = tmp_path / "a.wav", tmp_path / "b.wav"
    head, tail = b"\x00" * edge, b"\x00" * edge
    a.write_bytes(head + b"\x01" * 1024 + tail)
    b.write_bytes(head + b"\x02" * 1024 + tail)
    assert jobs._content_tag(str(a)) == jobs._content_tag(str(b))   # by design: documents the limit
