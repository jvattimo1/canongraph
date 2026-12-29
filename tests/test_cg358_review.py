"""cg358 - independent review of the cg355 link-use counter and the map read's usage fields.

Each test here failed against cg355 as written (or pins a claim that already held); names are invented."""
from __future__ import annotations

from canongraph import osport as fcntl
import json
import os
import threading
import time
from datetime import datetime, timedelta

import pytest

from canongraph import cards as C, linkuse as LU, projectmap as PM, session_log
from canongraph import profile as P

NAMES = ("Larch", "Alder", "Sorrel", "Linden")


@pytest.fixture()
def home(tmp_path, monkeypatch):
    monkeypatch.setenv("CANONGRAPH_HOME", str(tmp_path / "home"))
    monkeypatch.setenv("CG_SUPPORT_DIR", str(tmp_path / "support"))
    for v in ("CG_TOPOLOGY", "CG_DATA_DIR", "CG_BACKEND", "CANONGRAPH_PROFILE", "CG_READ_ONLY", "CG_TOKENS", "CG_AUTH_TOKEN"):
        monkeypatch.delenv(v, raising=False)
    C._CACHE.clear()
    LU.reset_for_tests()
    for n in NAMES:
        P.create_profile(n, topology_src="canongraph/topologies/universal.yaml")
    P.set_active_profile("Larch")
    yield tmp_path
    C._CACHE.clear()
    LU.reset_for_tests()


def _on_disk():
    return json.loads(LU.path().read_text(encoding="utf-8"))["days"]


# ── 1. never changes or slows a reply ───────────────────────────────────────────────────────────

def test_a_due_flush_never_runs_on_the_reply_thread(home, monkeypatch):
    """F1: record() wrote the file synchronously on the question's thread whenever a flush was due
    (always on the first question of a process). A slow disk then slowed the reply."""
    seen = []
    real = LU._write

    def slow(days):
        seen.append(threading.get_ident())
        time.sleep(0.8)
        real(days)

    monkeypatch.setattr(LU, "_write", slow)
    LU._LAST_FLUSH[0] = 0.0                                           # due
    t0 = time.monotonic()
    LU.record("Larch", "Alder")
    assert time.monotonic() - t0 < 0.3                                # the reply did not wait on the disk
    LU.flush()                                                        # an explicit flush waits for the one in flight
    assert seen and threading.get_ident() not in seen
    assert _on_disk() and list(_on_disk().values())[0] == {"Larch\u0000Alder": 1}


def test_a_lock_held_by_another_process_neither_hangs_nor_loses_counts(home):
    LU.path().parent.mkdir(parents=True, exist_ok=True)
    fd = os.open(str(LU.lock_path()), os.O_RDWR | os.O_CREAT, 0o600)
    try:
        fcntl.flock(fd, fcntl.LOCK_EX)                                # "the other process" holds it
        LU._LAST_FLUSH[0] = time.time()
        LU.record("Larch", "Alder")
        t0 = time.monotonic()
        LU.flush()
        assert time.monotonic() - t0 < 5
        assert not LU.path().exists()                                 # nothing written past the lock
    finally:
        fcntl.flock(fd, fcntl.LOCK_UN)
        os.close(fd)
    LU.flush()
    assert list(_on_disk().values())[0] == {"Larch\u0000Alder": 1}    # kept, then written


def test_a_huge_file_is_not_read_and_is_replaced(home):
    LU.path().parent.mkdir(parents=True, exist_ok=True)
    with open(LU.path(), "wb") as f:
        f.truncate(LU.MAX_BYTES + 1)                                  # sparse: big on paper, cheap here
    assert LU.counts() == ({}, None)
    LU.record("Larch", "Alder")
    LU.flush()
    assert LU.path().stat().st_size < 4096


def test_counts_while_another_thread_records_never_raises(home):
    stop = threading.Event()

    def spam():
        i = 0
        while not stop.is_set():
            LU._LAST_FLUSH[0] = time.time()
            LU.record("Larch", "Alder", now=time.time() - (i % 80) * 86400)
            i += 1

    t = threading.Thread(target=spam)
    t.start()
    try:
        for _ in range(300):
            LU.counts(30)
    finally:
        stop.set()
        t.join()


# ── 2. what is stored and where: cleaned on delete, rename, archive ─────────────────────────────

def _seed():
    LU.record("Larch", "Alder")
    LU.record("Alder", "Sorrel")
    LU.record("Sorrel", "Linden")
    LU.flush()


def _keys():
    return {k for pairs in _on_disk().values() for k in pairs} | {k for pairs in LU._PENDING.values() for k in pairs}


def test_a_deleted_project_leaves_the_counter(home):
    _seed()
    LU._LAST_FLUSH[0] = time.time()
    LU.record("Linden", "Alder")                                      # still only in memory
    P.delete_profile("Alder")
    assert not any("Alder" in k.split("\u0000") for k in _keys())
    assert "Sorrel\u0000Linden" in _keys()


def test_a_dropped_project_leaves_the_counter(home):
    """drop_project is what archive, restore and a fresh create call."""
    _seed()
    C.drop_project("Sorrel")
    assert _keys() == {"Larch\u0000Alder"}


def test_a_renamed_project_keeps_its_counts_under_the_new_name(home):
    _seed()
    LU.record("Larch", "Aspen")                                       # a stale count for the new name
    LU.flush()
    P.rename_profile("Alder", "Aspen")
    days = _on_disk()
    (pairs,) = days.values()
    assert pairs == {"Larch\u0000Aspen": 1, "Aspen\u0000Sorrel": 1, "Sorrel\u0000Linden": 1}


# ── 2b. a walled pair is never reported ─────────────────────────────────────────────────────────

def test_a_walled_pair_is_not_reported_on_the_map(home):
    C.link("Larch", "Alder")
    LU.record("Larch", "Alder")
    assert {(u["a"], u["b"]) for u in PM.read("Larch")["link_use"]} == {("Alder", "Larch")}
    C.set_share("Alder", "off")
    assert PM.read("Larch")["link_use"] == []


# ── 4. counted where content crosses ────────────────────────────────────────────────────────────

class _S:
    def __init__(self, got):
        self.got = got

    def _active_name(self):
        return "Larch"

    def _embedder(self):
        return None

    def _question_vec(self, q):
        return None

    def _search_keyword_cross(self, q, k, names, vec=None):
        return {"passages": self.got.get(names[0], [])}


def test_a_bare_name_with_nothing_from_the_project_is_not_counted(home, monkeypatch):
    monkeypatch.setattr(C, "related", lambda *a, **k: [("Alder", {"kind": "Internal"}, "linked")])
    out = C.notes(_S({}), "anything")
    assert len(out) == 1 and "\n" not in out[0]                       # only the head line, no content
    assert LU.counts() == ({}, None)


# ── 5. bounds and the clock ─────────────────────────────────────────────────────────────────────

def test_a_day_far_in_the_future_is_dropped(home):
    now = time.time()
    LU.record("Larch", "Alder", now=now + 400 * 86400)                # the clock was wrong, then put back
    LU.record("Larch", "Alder", now=now)
    LU.flush(now)
    assert list(_on_disk()) == [datetime.fromtimestamp(now).date().isoformat()]
    assert LU.counts(30, now=now)[0] == {("Larch", "Alder"): 1}


def test_pairs_per_day_are_bounded(home):
    now = time.time()
    LU._LAST_FLUSH[0] = now
    for i in range(LU.MAX_PAIRS_PER_DAY + 50):
        LU.record(f"R{i}", "Alder", now=now)
    LU.record("Larch", "Alder", now=now)
    LU.record("Larch", "Alder", now=now)
    LU.flush(now)
    (pairs,) = _on_disk().values()
    assert len(pairs) == LU.MAX_PAIRS_PER_DAY and pairs["Larch\u0000Alder"] == 2   # the busiest are kept


# ── 6. last_used ────────────────────────────────────────────────────────────────────────────────

def test_last_used_never_follows_a_link_out_of_the_folder(home, tmp_path):
    outside = tmp_path / "elsewhere.sqlite"
    outside.write_bytes(b"")
    os.symlink(outside, os.path.join(P.profile_dir("Alder"), session_log.FILENAME))
    assert PM.last_used("Alder") is None


def test_last_used_of_a_name_that_is_not_a_project_is_none(home):
    os.makedirs(os.path.join(P.profile_dir("Ghost")), exist_ok=True)
    open(os.path.join(P.profile_dir("Ghost"), session_log.FILENAME), "wb").close()
    assert PM.last_used("Ghost") is None                              # no topology: not a project
    assert PM.last_used("Nowhere") is None
    assert PM.last_used("../Larch") is None                           # a bad name never raises
    assert not os.path.exists(P.profile_dir("Nowhere"))               # and nothing is created
