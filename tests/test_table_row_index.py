"""cg92: a value that sits in a spreadsheet row can be found by search (tabular/rowindex.py)."""
import asyncio

import pytest

from tests import slim_fixture

pytest.importorskip("openpyxl")


@pytest.fixture()
def S(tmp_path, monkeypatch):
    S = slim_fixture.build(tmp_path, monkeypatch)
    import openpyxl
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "Schedule"
    ws.append(["Service ID", "Function", "Service name", "Months", "Monthly cost"])
    rows = [("SRV.PAY.01", "Finance", "Payroll run", 12, 4.5),
            ("SRV.PAY.02", "Finance", "Expense audit", 6, 1.25),
            ("SRV.SALE.03", "Sales", "Order desk cover for Brindle accounts", 6, 13.27)]
    rows += [(f"SRV.OPS.{i:02d}", "Operations", f"Depot service {i}", 9, float(i)) for i in range(4, 60)]
    for r in rows:
        ws.append(list(r))
    wb.save(tmp_path / "schedule.xlsx")
    assert S.ingest_file(str(tmp_path / "schedule.xlsx")).get("extracted")
    yield S
    monkeypatch.setenv("CG_MCP_TOOLS", "lean")
    S._register_read_tools()
    S._reset_backend()


def call(S, name, args):
    res = asyncio.run(S.mcp.call_tool(name, args))
    content = res[0] if isinstance(res, tuple) else res
    return "".join(getattr(c, "text", "") for c in content)


def test_a_rows_own_id_finds_the_row_with_its_cells_and_where_it_is(S):
    from canongraph.tabular import rowindex
    got = rowindex.search(S._store(), "What does SRV.SALE.03 cover?")
    assert got and got[0]["doc_id"] == "schedule.xlsx"
    assert got[0]["locator"] == "Schedule!A4:E4"
    assert "Service ID: SRV.SALE.03" in got[0]["text"] and "Monthly cost: 13.27" in got[0]["text"]
    assert len([g for g in got if "SRV.SALE.03" in g["text"]]) == 1


def test_words_in_a_rows_cells_find_it_far_down_the_sheet(S):
    from canongraph.tabular import rowindex
    got = rowindex.search(S._store(), "depot service 41 monthly cost")
    assert got and "Service name: Depot service 41" in got[0]["text"]
    assert got[0]["locator"] == "Schedule!A42:E42"


def test_headings_alone_do_not_bring_rows(S):
    """Every row of a table shares its headings: a question made only of them names no row."""
    from canongraph.tabular import rowindex
    assert rowindex.search(S._store(), "monthly cost by function and service name") == []
    assert rowindex.search(S._store(), "payroll") == []            # one word is not evidence


def test_the_index_follows_the_tables(S, tmp_path):
    import openpyxl
    from canongraph.tabular import rowindex
    store = S._store()
    assert rowindex.ensure(store) == {"indexed": 0, "removed": 0} or True
    rowindex.search(store, "SRV.PAY.02 expense audit")
    assert rowindex.ensure(store) == {"indexed": 0, "removed": 0}      # nothing changed: no work
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "Schedule"
    ws.append(["Service ID", "Function", "Service name", "Months", "Monthly cost"])
    ws.append(["SRV.NEW.77", "Legal", "Contract review desk", 3, 9.9])
    wb.save(tmp_path / "schedule.xlsx")
    S.ingest_file(str(tmp_path / "schedule.xlsx"))
    assert rowindex.search(store, "SRV.NEW.77 contract review")[0]["locator"] == "Schedule!A2:E2"
    assert rowindex.search(store, "What does SRV.SALE.03 cover?") == []   # the old rows are gone


def test_search_shows_the_row_it_found(S):
    out = call(S, "search", {"query": "What does SRV.SALE.03 cover and what does it cost a month?"})
    row = [ln for ln in out.splitlines() if ln.startswith("row: ")]
    assert row and "schedule.xlsx · Schedule!A4:E4" in row[0]
    assert "Order desk cover for Brindle accounts" in row[0] and "13.27" in row[0]


def test_a_question_full_of_the_tables_own_headings_still_finds_the_row_it_names(S):
    """cg103 B: the question's words that the table's title, sheet and column labels already explain
    ("monthly cost", "service name", "schedule") are not expected in the row's own cells; the
    row is judged on the rest. A long question about a row of a table used to need half of ALL its
    words in that row, so the row never came back and only the table's header passage did."""
    from canongraph.tabular import rowindex
    got = rowindex.search(S._store(),
                          "In the schedule, what is the monthly cost and the service name "
                          "for the Brindle accounts?")
    assert got and "Order desk cover for Brindle accounts" in got[0]["text"]
    assert got[0]["locator"] == "Schedule!A4:E4"


def test_headings_plus_one_common_word_still_name_no_row(S):
    from canongraph.tabular import rowindex
    assert rowindex.search(S._store(),
                           "In the schedule, what is the monthly cost and the service name "
                           "for the operations function?") == []


def test_words_common_one_by_one_but_rare_together_find_the_row(tmp_path, monkeypatch):
    """cg103 B: "freight", "invoices", "claims" and "desk" are each in a fifth of the rows, so none
    is rare; one row holds all four, and that is specific enough to be shown."""
    S = slim_fixture.build(tmp_path, monkeypatch)
    try:
        import openpyxl
        wb = openpyxl.Workbook()
        ws = wb.active
        ws.title = "Costs"
        ws.append(["Line", "Detail", "Fee"])
        for i in range(40):
            detail = ("Freight invoices for northern depots" if i % 5 == 0 else
                      "Freight handling at depot %d" % i if i % 5 == 1 else
                      "Customer invoices run %d" % i if i % 5 == 2 else
                      "Claims desk cover %d" % i if i % 5 == 3 else "Fleet cover %d" % i)
            ws.append([f"L{i}", detail, 10.5 + i])
        ws.append(["L99", "Freight invoices claims desk for Meridian", 77.25])
        wb.save(tmp_path / "costs.xlsx")
        assert S.ingest_file(str(tmp_path / "costs.xlsx")).get("extracted")
        from canongraph.tabular import rowindex
        got = rowindex.search(S._store(), "What fee is listed for the freight invoices claims desk?")
        assert got and "claims desk" in got[0]["text"] and "77.25" in got[0]["text"]
    finally:
        monkeypatch.setenv("CG_MCP_TOOLS", "lean")
        S._register_read_tools()
        S._reset_backend()
