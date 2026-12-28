"""A project with many spreadsheet rows answers its first search in seconds.

On a real project of 2.9 million rows the first search of a session indexed every row before it
replied and never came back. This is that case at a size a test can build: tens of thousands of
rows nobody has indexed yet, a first search with a time limit, and an index that is finished
afterwards without the search having waited for it."""
import time

import pytest

from tests import slim_fixture

pytest.importorskip("openpyxl")

SHEETS, ROWS = 40, 2500              # 100,000 rows: far more than one search's time limit can index
FIRST_SEARCH_LIMIT_S = 12.0          # generous for a loaded machine; the old behaviour was minutes


@pytest.fixture(scope="module")
def S(tmp_path_factory):
    tmp = tmp_path_factory.mktemp("large")
    mp = pytest.MonkeyPatch()
    S = slim_fixture.build(tmp, mp)
    import openpyxl
    wb = openpyxl.Workbook(write_only=True)
    for n in range(SHEETS):
        ws = wb.create_sheet(f"Depot{n}")
        ws.append(["Service ID", "Service name", "Monthly cost"])
        for i in range(1, ROWS + 1):
            ws.append([f"DEP{n}.SRV.{i:05d}", f"Yard service {n}-{i}", float(i % 97)])
    wb.save(tmp / "depots.xlsx")
    assert S.ingest_file(str(tmp / "depots.xlsx")).get("extracted")
    yield S
    mp.setenv("CG_MCP_TOOLS", "lean")
    S._register_read_tools()
    S._reset_backend()
    mp.undo()


def _rows_indexed(store):
    from canongraph.tabular import rowindex
    with store._lock:
        try:
            return store._conn.execute(f"SELECT COALESCE(SUM(row_count), 0) FROM {rowindex.META}").fetchone()[0]
        except Exception:                                      # noqa: BLE001 - no index yet
            return 0


def test_the_first_search_comes_back_before_the_index_is_built(S, monkeypatch):
    from canongraph.tabular import rowindex
    store = S._store()
    assert _rows_indexed(store) == 0, "the fixture must start with rows nobody indexed"
    monkeypatch.setattr(rowindex, "_finish_later", lambda st: None)   # count only what the search did
    monkeypatch.setattr(rowindex, "SEARCH_BUDGET_S", 0.1)     # the limit is what is tested: a fast machine
    t0 = time.perf_counter()                                  # indexes all of this within the real one
    rowindex.search(store, "DEP7.SRV.00042 yard service")   # the row lookup every AI-app search makes
    took = time.perf_counter() - t0
    assert took < FIRST_SEARCH_LIMIT_S, f"the first search took {took:.1f} s"
    done = _rows_indexed(store)
    assert done < SHEETS * ROWS, "the search indexed every row before it replied"


def test_the_index_is_finished_afterwards_and_then_finds_a_row(S):
    from canongraph.tabular import rowindex
    store = S._store()
    deadline = time.time() + 240
    while time.time() < deadline:
        left = rowindex.ensure(store, budget_s=5).get("left", 0)
        if not left:
            break
    assert _rows_indexed(store) >= SHEETS * ROWS
    t0 = time.perf_counter()
    hits = rowindex.search(store, "DEP7.SRV.00042")
    assert time.perf_counter() - t0 < 5.0
    assert "DEP7.SRV.00042" in str(hits)
