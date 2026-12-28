"""24 Dec 2026 audit - the table row index: a row is in it once, whoever builds it and however it is
interrupted; a very large table respects the time limit; a removed spreadsheet leaves no words."""
import threading
import time

import pytest

from canongraph.backends.sqlite_log_store import SqliteLogStore
from canongraph.tabular import project, rowindex, service


def _payload(doc, n_tables, n_rows, word="yard"):
    return {"doc_id": doc, "document_version_id": f"{doc}-v1", "tables": [
        {"table_id": f"{doc}-t{k}", "sql_name": f"xt_{doc}_{k}", "title": f"Depot{k}", "sheet": f"Depot{k}",
         "row_count": n_rows, "columns": [{"name": "id", "label": "ID", "type": "TEXT"},
                                          {"name": "service", "label": "Service", "type": "TEXT"}],
         "rows": [[f"DEP{k}.SRV.{i:05d}", f"{word} job {i}"] for i in range(n_rows)]}
        for k in range(n_tables)]}


def _put(store, payload):
    with store._lock:
        store._conn.execute("BEGIN")
        project.apply(store._conn, payload)
        store._conn.execute("COMMIT")


def _counts(store):
    with store._lock:
        c = store._conn
        return (c.execute(f"SELECT COUNT(*) FROM {rowindex.FTS}").fetchone()[0],
                c.execute(f"SELECT COUNT(DISTINCT sql_name || ':' || row) FROM {rowindex.FTS}").fetchone()[0])


@pytest.fixture()
def path(tmp_path):
    return str(tmp_path / "log.sqlite")


def test_a_process_that_ends_part_way_leaves_no_duplicates(path, monkeypatch):
    s = SqliteLogStore(path)
    _put(s, _payload("a", 2, 900))
    monkeypatch.setattr(rowindex, "SLICE_ROWS", 200)
    real, calls = rowindex._index_slice, []

    def dies(conn, name, t):
        calls.append(name)
        out = real(conn, name, t)
        if len(calls) == 3:
            raise KeyboardInterrupt            # after its rows went in, before they were saved
        return out
    monkeypatch.setattr(rowindex, "_index_slice", dies)
    with pytest.raises(KeyboardInterrupt):
        rowindex.ensure(s)
    s.close()
    monkeypatch.setattr(rowindex, "_index_slice", real)
    s = SqliteLogStore(path)
    assert 0 < _counts(s)[0] < 1800           # the finished steps were kept
    rowindex.ensure(s)
    assert _counts(s) == (1800, 1800)


def test_two_programs_opening_one_project_index_each_row_once(path, monkeypatch):
    a, b = SqliteLogStore(path), SqliteLogStore(path)
    _put(a, _payload("a", 8, 600))
    monkeypatch.setattr(rowindex, "SLICE_ROWS", 250)
    ts = [threading.Thread(target=rowindex.ensure, args=(s,)) for s in (a, b)]
    [t.start() for t in ts]
    [t.join(60) for t in ts]
    rowindex.ensure(a)
    assert _counts(a) == (4800, 4800)
    assert len(rowindex.search(b, "DEP3.SRV.00008")) == 1


def _older_version_writes(c):
    """What a connector from before 24 Dec does on every search: its own tables, its own rows."""
    c.execute("CREATE VIRTUAL TABLE IF NOT EXISTS table_row_fts USING fts5(text, ctx, sql_name UNINDEXED, row UNINDEXED)")
    c.execute("CREATE TABLE IF NOT EXISTS table_row_fts_meta (sql_name TEXT PRIMARY KEY, table_id TEXT, "
              "row_count INTEGER, columns TEXT)")
    c.execute("INSERT INTO table_row_fts VALUES ('DEP0.SRV.00008', '', 'xt_a_0', 8)")
    c.execute("INSERT OR REPLACE INTO table_row_fts_meta VALUES ('xt_a_0', '', 1, '')")


def test_an_older_connector_still_running_cannot_spoil_the_index(path):
    s = SqliteLogStore(path)
    _put(s, _payload("a", 3, 50))
    for _ in range(3):
        _older_version_writes(s._conn)
        rowindex.ensure(s)
    assert _counts(s) == (150, 150)
    assert rowindex.ensure(s) == {"indexed": 0, "removed": 0}
    assert len(rowindex.search(s, "DEP0.SRV.00008")) == 1


def test_the_earlier_index_goes_once_the_new_one_is_whole(path):
    s = SqliteLogStore(path)
    _put(s, _payload("a", 1, 50))
    _older_version_writes(s._conn)
    rowindex._OLD_SEEN.discard(id(s))
    assert len(rowindex.search(s, "DEP0.SRV.00008")) == 1
    end = time.monotonic() + 20
    while time.monotonic() < end:
        with s._lock:                      # looking without it can hold the drop up
            if not rowindex._has(s._conn, "table_row_fts"):
                break
        time.sleep(0.05)
        rowindex.search(s, "DEP0.SRV.00008")          # one that was busy is dropped after the next search
    assert not rowindex._has(s._conn, "table_row_fts") and not rowindex._has(s._conn, "table_row_fts_meta")
    assert _counts(s) == (50, 50)


def test_replacing_a_large_spreadsheet_does_not_hold_the_project(path):
    s = SqliteLogStore(path)
    _put(s, _payload("a", 1, 60000))
    _put(s, _payload("b", 1, 20000))
    rowindex.ensure(s)
    t0 = time.monotonic()
    with s._lock:
        s._conn.execute("BEGIN")
        rowindex.forget_tables(s._conn, ["xt_b_0"])
        s._conn.execute("COMMIT")
    assert time.monotonic() - t0 < 1.5            # 3 seconds and more while each word was rewritten at once
    assert _counts(s) == (60000, 60000)


def test_a_changed_table_is_replaced_and_a_late_one_never_doubles(path):
    s = SqliteLogStore(path)
    _put(s, _payload("a", 2, 30))
    rowindex.ensure(s)
    new = _payload("a", 2, 20, word="harbour")
    for t in new["tables"]:
        t["table_id"] += "x"
    _put(s, new)
    rowindex.ensure(s)
    assert _counts(s) == (40, 40)
    assert s._conn.execute(f"SELECT COUNT(*) FROM {rowindex.FTS} WHERE {rowindex.FTS} MATCH 'yard'").fetchone()[0] == 0


def test_one_very_large_table_respects_the_time_limit(path, monkeypatch):
    s = SqliteLogStore(path)
    _put(s, _payload("a", 1, 3000))
    monkeypatch.setattr(rowindex, "SLICE_ROWS", 100)
    real = rowindex._index_slice
    monkeypatch.setattr(rowindex, "_index_slice", lambda *a: (time.sleep(0.05), real(*a))[1])
    t0 = time.monotonic()
    out = rowindex.ensure(s, budget_s=0.3)
    assert out["left"] == 1 and time.monotonic() - t0 < 1.2         # all of it would take 1.5 s and more
    part = _counts(s)[0]
    assert 0 < part < 3000
    monkeypatch.setattr(rowindex, "_index_slice", real)
    rowindex.ensure(s)
    assert _counts(s) == (3000, 3000)


def test_a_removed_spreadsheet_leaves_no_words(path):
    s = SqliteLogStore(path)
    _put(s, _payload("a", 1, 20, word="Quillfeather"))
    _put(s, _payload("b", 1, 20))
    rowindex.ensure(s)
    for t in project.catalog(s._conn):
        service._value_terms(s, t)
    service._vt_save(s)
    late = dict(service._VT_PENDING)
    assert s._conn.execute(f"SELECT COUNT(*) FROM {project.VALUE_TERMS}").fetchone()[0] == 2 and not late.get(id(s))
    with s._lock:
        s._conn.execute("BEGIN")
        project._drop_doc(s._conn, "a")
        s._conn.execute("COMMIT")
    # words worked out before the removal and saved after it do not bring them back
    service._VT_PENDING[id(s)] = [("xt_a_0", "a-v1", "quillfeather")]
    service._vt_save(s)
    s.secure_scrub()
    s.close()
    raw = b"".join(p.read_bytes() for p in __import__("pathlib").Path(path).parent.iterdir() if p.is_file())
    assert b"quillfeather" not in raw.lower()
    s = SqliteLogStore(path)
    rowindex.ensure(s)                          # the index went whole; the next search makes it again
    assert _counts(s) == (20, 20)


def test_words_an_older_version_left_behind_go_at_the_next_open(path):
    s = SqliteLogStore(path)
    _put(s, _payload("b", 1, 5))
    s._conn.execute(f"CREATE TABLE {project.VALUE_TERMS} (sql_name TEXT PRIMARY KEY, version TEXT, terms TEXT)")
    s._conn.execute(f"INSERT INTO {project.VALUE_TERMS} VALUES ('xt_gone_0', '', 'quillfeather')")
    s.close()
    s = SqliteLogStore(path)
    service._VT_LOADED.discard(id(s))          # Python may give the new store the closed one's id
    service._value_terms(s, project.catalog(s._conn)[0])
    assert s._conn.execute(f"SELECT COUNT(*) FROM {project.VALUE_TERMS} WHERE sql_name = 'xt_gone_0'").fetchone()[0] == 0


@pytest.mark.parametrize("lost", [("FTS",), ("FTS", "VOCAB"), ("META",), ("SPANS",)])
def test_half_an_index_is_made_again(path, lost):
    s = SqliteLogStore(path)
    _put(s, _payload("a", 2, 30))
    rowindex.ensure(s)
    for t in lost:                                  # a removal cut short left some of its tables behind
        s._conn.execute(f"DROP TABLE {getattr(rowindex, t)}")
    assert len(rowindex.search(s, "DEP1.SRV.00008")) == 1
    assert _counts(s) == (60, 60)


def test_an_interrupted_removal_keeps_the_index_whole(path, monkeypatch):
    s = SqliteLogStore(path)
    _put(s, _payload("a", 1, 30))
    rowindex.ensure(s)
    monkeypatch.setattr(rowindex, "OLD", ("x y",))      # not a name: the last drop fails
    with pytest.raises(Exception):
        rowindex.drop_all(s._conn)
    assert _counts(s) == (30, 30) and not s._conn.in_transaction
