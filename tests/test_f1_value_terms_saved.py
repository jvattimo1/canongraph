"""A table's value terms are saved in the project, so a new session does not read every table again."""
import sqlite3
import threading

from canongraph.tabular import service as tab


class Store:
    def __init__(self, conn):
        self._conn, self._lock = conn, threading.RLock()


def _project():
    conn = sqlite3.connect(":memory:", check_same_thread=False)
    conn.execute('CREATE TABLE "xt_depots" ("_row" INTEGER, "c_region" TEXT, "c_cost" REAL)')
    conn.executemany('INSERT INTO "xt_depots" VALUES (?,?,?)',
                     [(1, "Northfield", 3.0), (2, "Harrowgate", 4.5)])
    conn.execute("CREATE TABLE table_catalog (sql_name TEXT PRIMARY KEY)")   # as every real project has
    conn.execute("INSERT INTO table_catalog VALUES ('xt_depots')")
    conn.commit()
    t = {"sql_name": "xt_depots", "document_version_id": "v1",
         "columns": [{"name": "c_region", "type": "TEXT"}, {"name": "c_cost", "type": "REAL"}]}
    return conn, t


def test_terms_worked_out_once_are_read_back_by_a_new_session(monkeypatch):
    conn, t = _project()
    first = Store(conn)
    got = tab._value_terms(first, t)
    assert got and any("north" in w for w in got)
    tab._vt_save(first)
    assert conn.execute(f"SELECT COUNT(*) FROM {tab._VT_TABLE}").fetchone()[0] == 1

    second = Store(conn)                               # a new session on the same project

    class NoRead:
        def __getattr__(self, name):
            return getattr(conn, name)

        def execute(self, sql, *a):
            assert "xt_depots" not in sql, "the table was read again"
            return conn.execute(sql, *a)
    second._conn = NoRead()
    assert tab._value_terms(second, t) == got


def test_a_new_version_of_the_table_is_read_again():
    conn, t = _project()
    a = Store(conn)
    tab._value_terms(a, t)
    tab._vt_save(a)
    conn.execute('INSERT INTO "xt_depots" VALUES (3, "Quillmere", 1.0)')
    b = Store(conn)
    newer = dict(t, document_version_id="v2")
    assert any("quill" in w for w in tab._value_terms(b, newer))


def test_a_project_that_cannot_be_written_still_answers():
    conn, t = _project()
    ro = Store(conn)

    class ReadOnly:
        def __getattr__(self, name):
            return getattr(conn, name)

        def execute(self, sql, *a):
            if sql.lstrip().upper().startswith(("CREATE", "INSERT")):
                raise sqlite3.OperationalError("attempt to write a readonly database")
            return conn.execute(sql, *a)

        def executemany(self, sql, *a):
            raise sqlite3.OperationalError("attempt to write a readonly database")
    ro._conn = ReadOnly()
    assert tab._value_terms(ro, t)
    tab._vt_save(ro)                                    # does not raise


def test_read_only_mode_saves_nothing(monkeypatch):
    conn, t = _project()
    s = Store(conn)
    monkeypatch.setenv("CG_READ_ONLY", "1")
    assert tab._value_terms(s, t)
    tab._vt_save(s)
    assert not conn.execute("SELECT name FROM sqlite_master WHERE name = ?", (tab._VT_TABLE,)).fetchall()
    monkeypatch.delenv("CG_READ_ONLY")
    tab._vt_save(s)                                    # kept for the next writable moment
    assert conn.execute(f"SELECT COUNT(*) FROM {tab._VT_TABLE}").fetchone()[0] == 1
