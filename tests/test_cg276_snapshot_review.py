"""cg276 (review of cg273's `SqliteLogStore.snapshot()`) - the snapshot ends, does not block and
does not leak. Every name and figure invented.

What a snapshot must never do: keep a read transaction open after its block (a reader left in the
journal stops it from being rewound - the cg157 defect), hold up a writer, or leave a connection
behind. Checked at the store (a table of its own) and through `what_changed`."""
import gc
import os
import sqlite3
import threading
import time

import pytest

from tests.autonomy_fixtures import mem  # noqa: F401
from tests.test_cg272_changes_streamed import scenario
from canongraph import changes as NEW
from canongraph.backends.sqlite_log_store import SqliteLogStore


def _fds() -> int:
    gc.collect()
    return len(os.listdir("/dev/fd"))


def _warm(st) -> int:
    """Descriptors after one snapshot: SQLite parks the descriptor of a closed connection while
    another connection of this process holds a lock on the same file, and reuses it for the next
    open - one, not one per snapshot (the loop below checks that)."""
    with st.snapshot():
        _count(st)
    _no_reader_left(st.db_path)
    return _fds()


def _snap_conn(st):
    """The calling thread's snapshot connection, or None."""
    s = getattr(st, "_snap", None)
    box = getattr(s, "box", None)
    if box is not None:
        return box.conn
    return getattr(s, "conn", None)


def _no_reader_left(path) -> bool:
    """A TRUNCATE checkpoint that waits for no one succeeds only with no reader in the journal."""
    c = sqlite3.connect(path, isolation_level=None)
    try:
        c.execute("PRAGMA busy_timeout=0")
        busy, _log, _done = c.execute("PRAGMA wal_checkpoint(TRUNCATE)").fetchone()
        return busy == 0
    finally:
        c.close()


def _write(path, n=1, blob=0):
    c = sqlite3.connect(path, isolation_level=None)
    try:
        c.execute("PRAGMA busy_timeout=0")      # a writer that would wait fails at once
        c.execute("BEGIN IMMEDIATE")
        c.executemany("INSERT INTO t (x, pad) VALUES (?, ?)", [(i, b"\0" * blob) for i in range(n)])
        c.execute("COMMIT")
    finally:
        c.close()


@pytest.fixture
def st(tmp_path):
    s = SqliteLogStore(str(tmp_path / "snap.db"))
    s._conn.execute("CREATE TABLE t (x INTEGER, pad BLOB)")
    s._conn.executemany("INSERT INTO t (x) VALUES (?)", [(i,) for i in range(10)])
    yield s
    s.close()


def _count(st) -> int:
    return st.query("SELECT COUNT(*) AS n FROM t")[0]["n"]


# ── the store ──────────────────────────────────────────────────────────────────────────────

def test_a_writer_commits_beside_a_snapshot_and_the_snapshot_does_not_see_it(st):
    with st.snapshot():
        assert _count(st) == 10                 # the first read takes the moment
        _write(st.db_path, 5)                   # busy_timeout=0: it would fail if it waited
        assert _count(st) == 10
        assert not _no_reader_left(st.db_path)  # the reader is in the journal while the block runs
    assert _count(st) == 15
    assert _snap_conn(st) is None
    assert _no_reader_left(st.db_path)


def test_a_snapshot_during_a_long_write_neither_waits_nor_sees_it(st):
    w = sqlite3.connect(st.db_path, isolation_level=None)
    try:
        w.execute("BEGIN IMMEDIATE")
        w.execute("INSERT INTO t (x) VALUES (99)")
        t0 = time.monotonic()
        with st.snapshot():
            assert _count(st) == 10
        assert time.monotonic() - t0 < 1.0
        w.execute("COMMIT")
    finally:
        w.close()
    assert _count(st) == 11


def test_two_snapshots_at_once_each_keep_their_own_moment(st):
    seen, go, errors = {}, threading.Event(), []

    def first():
        try:
            with st.snapshot():
                a = _count(st)
                go.wait(5)
                seen["first"] = (a, _count(st))
        except Exception as e:  # noqa: BLE001
            errors.append(e)

    t = threading.Thread(target=first)
    t.start()
    time.sleep(0.2)
    _write(st.db_path, 3)
    with st.snapshot():
        seen["second"] = _count(st)
        go.set()
        t.join(5)
        seen["second_again"] = _count(st)
    assert not errors
    assert seen == {"first": (10, 10), "second": 13, "second_again": 13}
    assert _no_reader_left(st.db_path)


def test_nested_blocks_share_the_outer_one_and_end_with_it(st):
    with st.snapshot():
        outer = _snap_conn(st)
        with st.snapshot():
            assert _snap_conn(st) is outer
            _count(st)
        assert _snap_conn(st) is outer and outer.in_transaction
    assert _snap_conn(st) is None
    assert _no_reader_left(st.db_path)


def test_an_exception_in_the_block_ends_the_transaction_and_closes_the_connection(st):
    before = _warm(st)
    with pytest.raises(RuntimeError):
        with st.snapshot():
            _count(st)
            raise RuntimeError("boom")
    assert _snap_conn(st) is None
    assert _no_reader_left(st.db_path)
    assert _fds() <= before


def test_a_generator_abandoned_inside_the_block_releases_it_when_collected(st):
    def pages():
        with st.snapshot():
            for _ in range(3):
                yield _count(st)
    g = pages()
    assert next(g) == 10
    del g
    gc.collect()
    assert _snap_conn(st) is None
    assert _no_reader_left(st.db_path)
    assert _count(st) == 10


def test_close_readers_and_close_during_a_snapshot(st):
    """A project switch (`close_readers`) or a shutdown (`close`) on another thread: the block
    goes on reading its moment and its connection closes when the block ends."""
    before = _warm(st)
    with st.snapshot():
        _count(st)
        conn = _snap_conn(st)
        st.close_readers()
        assert _count(st) == 10
    assert _snap_conn(st) is None
    with pytest.raises(sqlite3.ProgrammingError):
        conn.execute("SELECT 1")                # closed
    assert _no_reader_left(st.db_path)
    assert _fds() <= before


def test_the_journal_grows_under_a_snapshot_and_rewinds_after_it(st):
    """The size the journal reaches is what the writers commit while the block is held; the next
    checkpoint after it brings the file back to nothing."""
    st.checkpoint("TRUNCATE")
    with st.snapshot():
        _count(st)
        for _ in range(20):
            _write(st.db_path, 50, blob=4096)   # about 0.2 MB a commit, 4 MB in all
        held = st.checkpoint("TRUNCATE", 50)
        assert held["busy"] and held["wal_bytes_after"] > 4_000_000
    out = st.checkpoint("TRUNCATE", 50)
    assert not out["busy"] and out["wal_bytes_after"] == 0


def test_a_thousand_snapshots_leave_no_descriptor_behind(st):
    before = _warm(st)
    for _ in range(1000):
        with st.snapshot():
            _count(st)
    assert _fds() <= before


def test_an_in_memory_store_and_a_store_without_snapshot(tmp_path):
    m = SqliteLogStore(":memory:")
    try:
        m._conn.execute("CREATE TABLE t (x INTEGER, pad BLOB)")
        with m.snapshot():
            assert _snap_conn(m) is None        # one connection: nothing to snapshot
            assert m.query("SELECT COUNT(*) AS n FROM t")[0]["n"] == 0
    finally:
        m.close()

    class Bare:
        pass
    with NEW._one_moment(Bare()):
        pass


# ── through the digest ─────────────────────────────────────────────────────────────────────

def test_an_exception_in_the_figure_pass_leaves_no_reader(mem, monkeypatch):
    S = mem
    st = scenario(S, slots=20)
    monkeypatch.setattr(NEW, "PAGE_ROWS", 3)
    seen = []

    def boom(store, ids):
        seen.append(_snap_conn(store) is not None and _snap_conn(store).in_transaction)
        raise RuntimeError("boom")
    monkeypatch.setattr(NEW, "_versions_of", boom)
    with pytest.raises(RuntimeError):
        NEW.what_changed(S, limit=50, build_index=False)
    assert seen == [True]                       # it ran inside the snapshot
    assert _snap_conn(st) is None
    assert _no_reader_left(st.db_path)


def test_a_project_switch_mid_pass_gives_the_same_card_and_leaves_nothing_open(mem, monkeypatch):
    S = mem
    st = scenario(S, slots=20)
    monkeypatch.setattr(NEW, "PAGE_ROWS", 3)
    want = NEW.what_changed(S, limit=200, build_index=False)
    real, done = st.query, []

    def spy(sql, params=()):
        out = real(sql, params)
        if not done and "ORDER BY doc_id, rowid LIMIT" in sql:
            done.append(1)
            st.close_readers()                  # what `_retire_store` does on a switch
        return out
    st.query = spy
    try:
        got = NEW.what_changed(S, limit=200, build_index=False)
    finally:
        st.__dict__.pop("query", None)
    assert done and got["counts"] == want["counts"]
    assert _snap_conn(st) is None
    assert _no_reader_left(st.db_path)


def test_five_hundred_digests_leave_no_descriptor_behind(mem, monkeypatch):
    S = mem
    st = scenario(S, slots=10)
    monkeypatch.setattr(NEW, "PAGE_ROWS", 4)
    for _ in range(5):
        NEW.what_changed(S, limit=20, build_index=False)
    before = _fds()
    for _ in range(500):
        NEW.what_changed(S, limit=20, build_index=False)
    after = _fds()
    assert after - before <= 1, (before, after)
    assert _no_reader_left(st.db_path)


def test_a_snapshot_ended_on_another_thread_does_not_leave_this_thread_on_a_closed_connection(st):
    """cg276 fix: a generator holding a snapshot that is closed (or collected) on another thread
    ran the block's end there, clearing THAT thread's slot: the thread that opened it kept the
    closed connection, and every later SELECT it sent through `query` failed ("Cannot operate on a
    closed database") - a pool thread poisoned for good."""
    def pages():
        with st.snapshot():
            yield _count(st)
            yield _count(st)
    g = pages()
    assert next(g) == 10
    t = threading.Thread(target=g.close)
    t.start()
    t.join(5)
    assert _snap_conn(st) is None
    _write(st.db_path, 2)
    assert _count(st) == 12
    assert _no_reader_left(st.db_path)
