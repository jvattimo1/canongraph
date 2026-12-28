"""cg103 A: the first data rows of a sheet block are not lost. Fictional workbooks only.

A block whose first rows are TEXT only (item codes, descriptions, "n/a") and whose figures start
further down was read with those rows as extra heading rows: the first rows of the body were in
neither the passages nor the table store (only a plain `read` of the sheet showed them).
"""
import io

import openpyxl

from canongraph.extract.workbook import extract as extract_xlsx


def _tables(fill):
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "Schedule"
    fill(ws)
    buf = io.BytesIO()
    wb.save(buf)
    return extract_xlsx(buf.getvalue(), "t.xlsx").tables


def _schedule(ws, text_rows=7):
    ws.cell(2, 2, "Harbor Foods Exhibit A")
    ws.cell(3, 3, "Draft, subject to review")
    for k, h in enumerate(["Category", "Service", "Description", "Term", "Fee"]):
        ws.cell(5, 3 + k, h)
    # a small side table that makes the sheet's rows irregular
    ws.cell(6, 12, "Item")
    ws.cell(6, 13, "Monthly")
    r = 7
    for n in range(text_rows):                       # text-only rows: no figure in any cell
        code = ["101", "102", "201a", "201b", "202", "203", "204"][n % 7]
        ws.cell(r, 2, code)
        ws.cell(r, 3, "Fleet systems")
        ws.cell(r, 4, f"Service {code}")
        ws.cell(r, 5, "Provide basic support for the fleet " * 3)
        if n != 1:
            ws.cell(r, 6, "12 months")
        ws.cell(r, 7, f"${5000 + 100 * n} per month")
        r += 1 if n != 1 else 2                       # a blank-ish gap after the second row
    for n in range(4):                                # then rows that do carry a figure
        ws.cell(r, 2, f"30{n}")
        ws.cell(r, 3, "Depots")
        ws.cell(r, 4, f"Depot service {n}")
        ws.cell(r, 5, "Provide yard support")
        ws.cell(r, 6, 12 + n)
        ws.cell(r, 7, 1000.5 * (n + 1))
        r += 1


def test_text_only_first_rows_are_body_rows_not_heading_rows():
    tabs = _tables(_schedule)
    main = max(tabs, key=lambda t: len(t["rows"]))
    assert main["header_rows"] == 1
    assert main["src_rows"][0] == 7
    flat = [str(c) for row in main["rows"] for c in row if c is not None]
    for code in ("101", "102", "201a", "201b"):
        assert code in flat


def test_a_stacked_two_row_heading_over_figures_is_still_heading():
    def fill(ws):
        ws.cell(1, 1, "Region")
        for k, q in enumerate(["Q1", "Q2", "Q3"]):
            ws.cell(1, 2 + k, "FY2025")
            ws.cell(2, 2 + k, q)
        ws.cell(2, 1, "Name")
        for r in range(3, 9):
            ws.cell(r, 1, f"Depot {r}")
            for k in range(3):
                ws.cell(r, 2 + k, 10.5 * r + k)
    t = _tables(fill)[0]
    assert t["header_rows"] == 2
