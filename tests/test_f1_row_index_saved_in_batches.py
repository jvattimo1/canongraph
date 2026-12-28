"""The table row index is built in saved batches and a search gives it a short time limit.

A project with thousands of tables used to be indexed in one unsaved step inside the first search:
the search did not come back, and a session that ended first kept nothing, so the next one began
again from nothing."""
import threading

import pytest

from tests import slim_fixture

pytest.importorskip("openpyxl")


@pytest.fixture()
def S(tmp_path, monkeypatch):
    S = slim_fixture.build(tmp_path, monkeypatch)
    import openpyxl
    wb = openpyxl.Workbook()
    wb.remove(wb.active)
    for n in range(6):
        ws = wb.create_sheet(f"Depot{n}")
        ws.append(["Service ID", "Service name", "Monthly cost"])
        for i in range(1, 12 + n):
            ws.append([f"DEP{n}.SRV.{i:02d}", f"Yard service {n}-{i}", float(i)])
    wb.save(tmp_path / "depots.xlsx")
    assert S.ingest_file(str(tmp_path / "depots.xlsx")).get("extracted")
    yield S
    monkeypatch.setenv("CG_MCP_TOOLS", "lean")
    S._register_read_tools()
    S._reset_backend()


def _indexed(store):
    from canongraph.tabular import rowindex
    with store._lock:
        return store._conn.execute(f"SELECT COUNT(*) FROM {rowindex.META}").fetchone()[0]


def test_a_spent_time_limit_stops_the_work_and_says_what_is_left(S):
    from canongraph.tabular import rowindex
    store = S._store()
    out = rowindex.ensure(store, budget_s=0)
    assert out["indexed"] == 0 and out["left"] >= 6
    assert _indexed(store) == 0
    done = rowindex.ensure(store)
    assert done["indexed"] == out["left"] and "left" not in done
    assert rowindex.ensure(store) == {"indexed": 0, "removed": 0}


def test_each_batch_is_saved_so_a_later_call_goes_on_from_there(S, monkeypatch):
    from canongraph.tabular import rowindex
    store = S._store()
    monkeypatch.setattr(rowindex, "SLICE_ROWS", 40)           # one or two tables to a step
    ticks = iter([0.0, 0.0, 0.0, 100.0, 100.0, 100.0, 100.0])
    monkeypatch.setattr(rowindex.time, "monotonic", lambda: next(ticks, 100.0))
    first = rowindex.ensure(store, budget_s=10)
    assert first["indexed"] >= 1 and first["left"] >= 1
    assert _indexed(store) == first["indexed"]               # saved, not waiting on a later step
    monkeypatch.undo()
    second = rowindex.ensure(store)
    assert second["indexed"] == first["left"]                # only what was left, not all again


def test_a_search_does_not_wait_for_the_whole_index(S, monkeypatch):
    from canongraph.tabular import rowindex
    store = S._store()
    monkeypatch.setattr(rowindex, "SEARCH_BUDGET_S", 0)
    started = threading.Event()
    real = rowindex._finish_later
    monkeypatch.setattr(rowindex, "_finish_later", lambda st: (started.set(), real(st)))
    rowindex.search(store, "DEP3.SRV.04 yard service")       # comes back at once, rows or not
    assert started.is_set()                                   # the rest is being done behind it
    for th in threading.enumerate():
        if th.name == "table-row-index":
            th.join(30)
    got = rowindex.search(store, "DEP3.SRV.04 yard service")
    assert got and got[0]["locator"].startswith("Depot3!")
