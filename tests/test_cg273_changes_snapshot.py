"""cg273 (review of cg272) - the figure pass of a change card reads ONE moment.

cg272 reads an import's figures a page at a time by keyset on (doc_id, rowid). A rebuild of the
projection (`replay`: one transaction that deletes every observation row and inserts them again)
renumbers the rowids. Committed by another connection between two pages, it made the next page
start at the wrong row of the current document: figures counted twice or not at all, although
the rows before and after the rebuild are the same. The old way read the import's rows in one
statement and so gave the same card. The pass now runs on one read transaction (a snapshot).
Every name and figure invented."""
import json
import sqlite3

from tests.autonomy_fixtures import mem  # noqa: F401
from tests import cg272_changes_old as OLD
from tests.test_cg272_changes_streamed import scenario
from canongraph import changes as NEW


def _rebuild(path):
    """What a replay does to the figures, from another connection: same rows, new rowids."""
    c = sqlite3.connect(path, isolation_level=None)
    try:
        c.execute("BEGIN IMMEDIATE")
        cols = [r[1] for r in c.execute("PRAGMA table_info(observation)")]
        rows = c.execute(f"SELECT {','.join(cols)} FROM observation ORDER BY rowid DESC").fetchall()
        c.execute("DELETE FROM observation")
        c.executemany(f"INSERT INTO observation ({','.join(cols)}) VALUES "
                      f"({','.join('?' * len(cols))})", rows)
        c.execute("COMMIT")
    finally:
        c.close()


def _with_rebuild_after_first_page(st, fn, marker):
    real, done = st.query, []

    def spy(sql, params=()):
        out = real(sql, params)
        if not done and marker in sql:
            done.append(1)
            _rebuild(st.db_path)
        return out
    st.query = spy
    try:
        return fn(), done
    finally:
        st.__dict__.pop("query", None)


def _cards(S, mod):
    return [mod.what_changed(S, import_id=i["id"], limit=200, build_index=False)
            for i in OLD.imports(OLD.arrivals(S._store()))]


def test_a_rebuild_between_two_pages_changes_no_card(mem, monkeypatch):
    S = mem
    st = scenario(S, slots=60)
    monkeypatch.setattr(NEW, "PAGE_ROWS", 4)
    ref = json.dumps(_cards(S, NEW), default=str)
    assert ref == json.dumps(_cards(S, OLD), default=str)
    for imp in OLD.imports(OLD.arrivals(st)):
        want = NEW.what_changed(S, import_id=imp["id"], limit=200, build_index=False)
        got, done = _with_rebuild_after_first_page(
            st, lambda: NEW.what_changed(S, import_id=imp["id"], limit=200, build_index=False),
            "ORDER BY doc_id, rowid LIMIT")
        if done:
            assert got["counts"] == want["counts"], imp["id"]
            assert json.dumps(got, default=str) == json.dumps(want, default=str)
        # the old way, the same rebuild after its read of the import's rows: the same card
        old, done = _with_rebuild_after_first_page(
            st, lambda: OLD.what_changed(S, import_id=imp["id"], limit=200, build_index=False),
            "FROM observation WHERE doc_id IN")
        assert json.dumps(old, default=str) == json.dumps(want, default=str)


def test_the_snapshot_is_released_and_a_writer_is_not_blocked(mem, monkeypatch):
    """The read transaction ends with the pass (WAL: a writer commits beside it meanwhile)."""
    S = mem
    st = scenario(S, slots=20)
    monkeypatch.setattr(NEW, "PAGE_ROWS", 3)
    got, done = _with_rebuild_after_first_page(
        st, lambda: NEW.list_imports(S), "ORDER BY doc_id, rowid LIMIT")
    assert done and got["imports"]
    # nothing left open: a writer takes the write lock and checkpoints the whole log at once
    c = sqlite3.connect(st.db_path, isolation_level=None)
    try:
        c.execute("BEGIN IMMEDIATE")
        c.execute("COMMIT")
        busy, _log, _done = c.execute("PRAGMA wal_checkpoint(TRUNCATE)").fetchone()
        assert busy == 0
    finally:
        c.close()


def test_a_table_without_the_version_column_answers_as_the_old_way(mem, monkeypatch):
    """`_versions_of` (is the row that retired this one of the import?) had no `SELECT *` answer:
    on a table without `document_version_id` it read nothing, and figures a re-reading of the same
    import replaced were counted again."""
    S = mem
    st = scenario(S, slots=40)
    with st._lock:
        st._conn.execute("ALTER TABLE observation DROP COLUMN document_version_id")
        st._conn.commit()
    monkeypatch.setattr(NEW, "PAGE_ROWS", 6)
    for imp in OLD.imports(OLD.arrivals(st)):
        o = OLD.what_changed(S, import_id=imp["id"], limit=200, build_index=False)
        n = NEW.what_changed(S, import_id=imp["id"], limit=200, build_index=False)
        assert json.dumps(o, default=str) == json.dumps(n, default=str), imp["id"]
    assert json.dumps(OLD.list_imports(S), default=str) == json.dumps(NEW.list_imports(S),
                                                                       default=str)
