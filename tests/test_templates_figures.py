"""The figures in a built file are the ones asked for: totals survive a longer list, merged cells do
not move labels, percentages keep their unit, numbers and dates go in as numbers and dates.
Invented data only."""
import datetime
import json
import os

import pytest

pytest.importorskip("pptx")
pytest.importorskip("docx")
openpyxl = pytest.importorskip("openpyxl")

from canongraph import panel_export as PE  # noqa: E402
from canongraph.templates import calc, fill as FILL, structure as ST  # noqa: E402


def _fill(path, kind, spec, tmp_path, name="out"):
    out = str(tmp_path / f"{name}.{kind}")
    rep, _book = FILL.fill(path, kind, spec, out, None)
    return out, rep


def _model(tmp_path, *, chart=True, merged_below=False, total=True):
    from openpyxl.chart import BarChart, Reference
    from openpyxl.styles import Font
    from openpyxl.worksheet.table import Table
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "Vendors"
    ws.append(["Vendor", "FY25", "FY26", "Change"])
    for i in range(2, 5):
        ws.append([f"V{i}", 100 * i, 110 * i, f"=C{i}-B{i}"])
    if total:
        ws.append(["Total", "=SUM(B2:B4)", "=SUM(C2:C4)", "=C5-B5"])
        ws["A5"].font = Font(bold=True)
    if merged_below:
        ws.merge_cells("A7:D7")
        ws["A7"] = "Basis: invented"
    ws.add_table(Table(displayName="Lines", ref="A1:D4"))
    if chart:
        c = BarChart()
        c.add_data(Reference(ws, min_col=2, max_col=3, min_row=1, max_row=4), titles_from_data=True)
        c.set_categories(Reference(ws, min_col=1, min_row=2, max_row=4))
        ws.add_chart(c, "G2")
    s = wb.create_sheet("Summary")
    s["A1"], s["B1"] = "Total FY26", "=Vendors!C5" if total else "=SUM(Vendors!C2:C4)"
    p = str(tmp_path / "model.xlsx")
    wb.save(p)
    return p


SEVEN = [[f"Vendor {i}", i * 1000, i * 1100] for i in range(1, 8)]


def test_a_longer_list_moves_the_total_down_and_copies_the_column_formula(tmp_path):
    out, rep = _fill(_model(tmp_path), "xlsx", {"fields": {"table:Lines": {"rows": SEVEN}}}, tmp_path)
    assert rep["ok"], rep
    wb = openpyxl.load_workbook(out)
    ws = wb["Vendors"]
    assert ws.tables["Lines"].ref == "A1:D8"
    assert [ws.cell(9, c).value for c in (1, 2, 3, 4)] == ["Total", "=SUM(B2:B8)", "=SUM(C2:C8)", "=C9-B9"]
    assert ws["D8"].value == "=C8-B8" and ws["A9"].font.b
    assert wb["Summary"]["B1"].value == "=Vendors!C9"
    assert calc.evaluate(wb)["values"]["Summary!B1"] == 30800
    import zipfile
    chart = zipfile.ZipFile(out).read([n for n in zipfile.ZipFile(out).namelist() if "charts/chart" in n][0])
    assert b"$B$2:$B$8" in chart and b"$B$2:$B$4" not in chart


def test_when_rows_cannot_move_the_extra_ones_are_refused(tmp_path):
    out, rep = _fill(_model(tmp_path, merged_below=True), "xlsx", {"fields": {"table:Lines": {"rows": SEVEN}}},
                     tmp_path)
    assert not rep["ok"] and any("only 3 of 7 rows fit" in o and "merged" in o for o in rep["overflow"])
    ws = openpyxl.load_workbook(out)["Vendors"]
    assert ws["A5"].value == "Total" and ws["B5"].value == "=SUM(B2:B4)" and ws["A4"].value == "Vendor 3"


def test_a_longer_list_with_nothing_below_extends_the_formulas_over_it(tmp_path):
    out, rep = _fill(_model(tmp_path, total=False, chart=False), "xlsx",
                     {"fields": {"table:Lines": {"rows": SEVEN}}}, tmp_path)
    wb = openpyxl.load_workbook(out)
    assert wb["Summary"]["B1"].value == "=SUM(Vendors!C2:C8)" and wb["Vendors"]["D8"].value == "=C8-B8", rep


def test_spare_sample_rows_are_emptied_not_summed(tmp_path):
    from openpyxl.worksheet.table import Table
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "Data"
    for r in (["Item", "Cost"], ["Sample A", 100], ["Sample B", 200], ["Total", "=SUM(B2:B3)"]):
        ws.append(r)
    ws.add_table(Table(displayName="Costs", ref="A1:B3"))
    p = str(tmp_path / "mini.xlsx")
    wb.save(p)
    out, rep = _fill(p, "xlsx", {"fields": {"table:Costs": {"rows": [["Hosting", 398000]]}}}, tmp_path)
    got = openpyxl.load_workbook(out)["Data"]
    assert got["A3"].value is None and got["B3"].value is None, rep
    assert any("emptied" in x for x in rep["left_as_in_template"])

    # "398,000" is a number in a column of numbers; {value, cites} works as in the other formats
    out, rep = _fill(p, "xlsx", {"fields": {"table:Costs": {"rows": [
        ["Hosting", "398,000"], ["Payroll", {"value": 104900, "cites": ["fees.md · p.1"]}]]}}}, tmp_path, "n")
    got = openpyxl.load_workbook(out)["Data"]
    assert [got["B2"].value, got["B3"].value] == [398000, 104900] and rep["ok"], rep
    assert rep["computed"]["Data!B4"] == 502900
    assert "Data!B3" in openpyxl.load_workbook(out)["Sources"]["E2"].value
    out, rep = _fill(p, "xlsx", {"fields": {"table:Costs": {"rows": [["Hosting", "about 4m"]]}}}, tmp_path, "t")
    assert not rep["ok"] and any("text in a column of numbers" in w for w in rep["warnings"])


def test_iso_dates_go_into_date_cells_as_dates(tmp_path):
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "Cover"
    ws["A1"], ws["B1"] = "As of", datetime.date(2020, 1, 1)
    ws["B1"].number_format = "d mmm yyyy"
    ws["B2"] = "{{asof}}"
    ws["B2"].number_format = "d mmm yyyy"
    ws["B3"] = "{{ref}}"
    p = str(tmp_path / "d.xlsx")
    wb.save(p)
    assert {"cell": "B1", "value": "2020-01-01"} in ST.read_structure(p)["sheets"][0]["inputs"]
    out, rep = _fill(p, "xlsx", {"fields": {"Cover!B1": "2026-12-24", "asof": "2027-06-30", "ref": "2027-06-30"}},
                     tmp_path)
    got = openpyxl.load_workbook(out)["Cover"]
    assert got["B1"].value == datetime.datetime(2026, 12, 24) and got["B2"].value == datetime.datetime(2027, 6, 30)
    assert got["B3"].value == "2027-06-30"                              # not a date cell: left as written


def test_word_merged_cells_keep_each_label_on_its_row(tmp_path):
    import docx
    d = docx.Document()
    t = d.add_table(3, 3)
    for j, x in enumerate(("Area", "Item", "Cost")):
        t.cell(0, j).text = x
    t.cell(1, 0).merge(t.cell(2, 0)).text = "Group"
    p = str(tmp_path / "vm.docx")
    d.save(p)
    out, rep = _fill(p, "docx", {"fields": {"table:0": {"rows": [["IT", "a", 1], ["HR", "b", 2], ["Ops", "c", 3]]}}},
                     tmp_path)
    assert [r.cells[0].text for r in docx.Document(out).tables[0].rows] == ["Area", "IT", "HR", "Ops"]
    assert any("merged" in n for n in rep["notes"]) and rep["ok"], rep


def test_values_for_cells_merged_across_columns_are_reported(tmp_path):
    import docx
    d = docx.Document()
    t = d.add_table(2, 3)
    t.cell(1, 1).merge(t.cell(1, 2))
    p = str(tmp_path / "gm.docx")
    d.save(p)
    out, rep = _fill(p, "docx", {"fields": {"table:0": {"rows": [["IT", "a", "b"]]}}}, tmp_path)
    assert not rep["ok"] and any("merged across columns" in w for w in rep["warnings"])
    assert docx.Document(out).tables[0].rows[1].cells[1].text == "a"


# ── percentages: the file says what the screen says ─────────────────────────────────────────

CASES = json.load(open(os.path.join(os.path.dirname(__file__), "fixtures", "percent_columns.json")))["columns"]


@pytest.mark.parametrize("case", CASES)
def test_a_percent_column_has_one_unit(tmp_path, case):
    run = {"title": "Churn", "display": {"type": "table", "options": {"columns": [
        {"key": "p", "label": "Churn", "format": "percent"}]}},
        "rows": [{"cells": {"p": v}, "cite": None} for v in case["values"]]}
    PE.write_csv(run, str(tmp_path / "p.csv"))
    got = [ln.split(",")[0] for ln in open(tmp_path / "p.csv", encoding="utf-8-sig").read().splitlines()[1:]]
    assert got == ["" if s is None else s for s in case["shown"]]
    PE.write_xlsx(run, str(tmp_path / "p.xlsx"), [])
    ws = openpyxl.load_workbook(tmp_path / "p.xlsx").active
    cells = [ws.cell(4 + i, 1).value for i in range(len(case["values"]))]
    assert [None if v is None else round(v * 100, 6) for v in cells] == \
        [None if s is None else float(s.rstrip("%")) for s in case["shown"]]


def test_typed_sample_figures_beside_a_formula_are_emptied(tmp_path):
    out, rep = _fill(_model(tmp_path), "xlsx", {"fields": {"table:Lines": {"rows": [["Only", 1, 2]]}}}, tmp_path)
    assert rep["ok"], rep
    assert not any("sample figures" in w for w in rep["warnings"])
