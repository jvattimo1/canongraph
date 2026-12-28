"""24 Dec: reading a table reuses a connection (the layout of thousands of tables is read once), sees every
later change, and leaves none open when the project closes."""
from __future__ import annotations

import threading

import pytest

from canongraph.tabular import service as TS
from canongraph.tabular import sql as TQ
from tests.test_cg167_overview import S  # noqa: F401


def _csv(S, name, *rows):  # noqa: F811
    S.ingest_document(name, "Item,Cost\n" + "\n".join(f"{a},{b}" for a, b in rows) + "\n")


@pytest.fixture
def opened(S, monkeypatch):  # noqa: F811
    n = []
    real = TQ._connect_ro
    monkeypatch.setattr(TQ, "_connect_ro", lambda p: n.append(1) or real(p))
    _csv(S, "costs.csv", ("Rent", 10), ("Power", 20))
    n.clear()
    return n


def _table(store, doc="costs.csv"):
    ts = TS.list_tables(store, doc)
    return ts[0]["sql_name"] if ts else None


def test_one_connection_serves_many_reads_and_sees_new_tables(S, opened):  # noqa: F811
    store = S._store()
    if _table(store) is None:
        pytest.skip("this build does not table a csv sent as text")
    for _ in range(20):
        assert len(TS.read_rows(store, _table(store))["rows"]) == 2
    assert len(opened) == 1
    _csv(S, "costs.csv", ("Rent", 10), ("Power", 20), ("Water", 30))
    assert len(TS.read_rows(store, _table(store))["rows"]) == 3
    _csv(S, "more.csv", ("Desk", 5))
    assert TS.read_rows(store, _table(store, "more.csv"))["rows"][0]["values"][1] in ("Desk", 5)


def test_a_failed_read_keeps_no_connection_and_closing_leaves_none(S, opened):  # noqa: F811
    store = S._store()
    with pytest.raises(TQ.TableQueryError):
        TS.query(store, "SELECT nothing_there FROM xt_missing")
    assert not store.__dict__.get("_tab_idle")
    with TS.read_conn(store) as conn:
        conn.execute("SELECT 1").fetchall()
        inside = conn
    assert len(store.__dict__["_tab_idle"]) == 1
    with TS.read_conn(store) as conn:
        assert conn is inside
        store.close_readers()
    assert not store.__dict__["_tab_idle"]
    with pytest.raises(Exception):
        inside.execute("SELECT 1")


def test_threads_never_share_one(S, opened):  # noqa: F811
    store, seen, gate = S._store(), [], threading.Barrier(6)

    def go():
        with TS.read_conn(store) as conn:
            seen.append(id(conn))
            gate.wait(10)
    ts = [threading.Thread(target=go) for _ in range(6)]
    [t.start() for t in ts], [t.join() for t in ts]
    assert len(set(seen)) == 6 and len(store.__dict__["_tab_idle"]) <= TS.MAX_IDLE_CONNS
