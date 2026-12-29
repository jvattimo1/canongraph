"""cg169 item 5 - journals of projects nobody holds, and of side databases. Invented folders."""
from canongraph import osport as fcntl
import os
import sqlite3
import subprocess
import sys

from canongraph import journals

MB = 1024 * 1024


def _sz(p):
    try:
        return os.path.getsize(p)
    except OSError:
        return 0       # the last connection closing removes an empty journal


def _big_wal(path, mb=3):
    """A database whose -wal stays big: a second connection pins the journal open."""
    c = sqlite3.connect(path)
    c.execute("PRAGMA journal_mode=WAL")
    c.execute("PRAGMA wal_autocheckpoint=0")
    c.execute("CREATE TABLE IF NOT EXISTS t (x BLOB)")
    for _ in range(mb):
        c.execute("INSERT INTO t VALUES (?)", (os.urandom(MB),))
    c.commit()
    assert os.path.getsize(path + "-wal") > mb * MB // 2
    return c            # kept open: the file stays; closing checkpoints it


def _leave_wal(path, mb=3):
    """Leave a big -wal behind (a process that died): copy the files while the writer is open."""
    c = _big_wal(path, mb)
    import shutil
    shutil.copy(path, path + ".keep")
    shutil.copy(path + "-wal", path + ".keep-wal")
    c.close()
    os.replace(path + ".keep", path)
    os.replace(path + ".keep-wal", path + "-wal")
    assert os.path.getsize(path + "-wal") > MB


def test_idle_project_journals_are_truncated_and_a_held_project_is_skipped(tmp_path):
    home = tmp_path / "home"
    idle, held = home / "larch", home / "birch"
    for d in (idle, held):
        d.mkdir(parents=True)
        _leave_wal(str(d / "log.sqlite"))
        _leave_wal(str(d / "chunk_vec.sqlite"))
    # "birch" is held open by ANOTHER process (a shared lock on its engine.lock)
    holder = subprocess.Popen([sys.executable, "-c",
        "import os,sys,time;from canongraph import osport as fcntl;fd=os.open(sys.argv[1],os.O_RDWR|os.O_CREAT);"
        "fcntl.flock(fd,fcntl.LOCK_SH);print('x',flush=True);time.sleep(60)",
        str(held / "engine.lock")], stdout=subprocess.PIPE, text=True)
    try:
        assert holder.stdout.readline().strip() == "x"
        out = journals.sweep_idle_projects(str(home), min_bytes=MB)
        assert {s["project"] for s in out["swept"]} == {"larch"} and out["skipped"] == 1
        for f in ("log.sqlite", "chunk_vec.sqlite"):
            assert _sz(str(idle / f) + "-wal") == 0
            assert _sz(str(held / f) + "-wal") > MB      # untouched
    finally:
        holder.kill()
        holder.wait()


def test_the_open_projects_side_databases_get_a_checkpoint_but_not_the_log(tmp_path):
    d = tmp_path / "proj"
    d.mkdir()
    for f in ("chunk_vec.sqlite", "extraction_jobs.sqlite", "log.sqlite"):
        _leave_wal(str(d / f))
    got = journals.checkpoint_side_databases(str(d), min_bytes=MB)
    assert {g["file"] for g in got} == {"chunk_vec.sqlite", "extraction_jobs.sqlite"}
    assert _sz(str(d / "chunk_vec.sqlite-wal")) == 0
    assert _sz(str(d / "log.sqlite-wal")) > MB           # the log store's own job


def test_a_small_journal_is_left_alone(tmp_path):
    d = tmp_path / "proj"
    d.mkdir()
    _leave_wal(str(d / "chunk_vec.sqlite"), mb=2)
    assert journals.checkpoint_side_databases(str(d), min_bytes=64 * MB) == []


def test_a_database_gone_since_it_was_listed_is_not_created_again(tmp_path):
    # cg169b: a project being deleted while the sweep runs: no empty database may appear
    p = str(tmp_path / "gone project" / "log.sqlite")
    os.makedirs(os.path.dirname(p))
    r = journals._truncate(p)
    assert r["busy"] == 1
    assert not os.path.exists(p)


def test_a_path_with_uri_characters_still_checkpoints(tmp_path):
    d = tmp_path / "a #1 ?x%20"
    d.mkdir()
    p = str(d / "log.sqlite")
    c = _big_wal(p, mb=2)
    try:
        r = journals._truncate(p)
        assert r["busy"] == 0 and r["after"] == 0 < r["before"]
    finally:
        c.close()
