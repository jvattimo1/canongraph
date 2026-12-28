"""A workbook table grows only when every reference to its sheet can be shown to be right afterwards;
otherwise the extra rows are refused and the cell that stopped it is named. The finished file is
computed and compared with totals worked by hand. Invented data only."""
import zipfile

import pytest

openpyxl = pytest.importorskip("openpyxl")

from openpyxl.formatting.rule import FormulaRule  # noqa: E402
from openpyxl.styles import PatternFill  # noqa: E402
from openpyxl.utils import get_column_letter as col  # noqa: E402
from openpyxl.worksheet.datavalidation import DataValidation  # noqa: E402
from openpyxl.worksheet.table import Table  # noqa: E402

from canongraph.templates import calc, fill as FILL  # noqa: E402

ROWS = (("A", 100), ("B", 200), ("C", 300))


def _book(tmp_path, hdr=("Vendor", "Cost"), rows=ROWS, total=True, extra=None, sheet="Data", post=None):
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = sheet
    ws.append(list(hdr))
    for r in rows:
        ws.append(list(r))
    ws.add_table(Table(displayName="T1", ref=f"A1:{col(len(hdr))}{len(rows) + 1}"))
    if total:
        ws.append(["Total", f"=SUM(B2:B{len(rows) + 1})"])
    if extra:
        extra(wb, ws)
    p = str(tmp_path / "t.xlsx")
    wb.save(p)
    if post:
        post(p)
    return p


def _grow(path, tmp_path, n=6, width=2):
    out = str(tmp_path / "o.xlsx")
    spec = {"fields": {"table:T1": {"rows": [[f"V{i}", 100 * i] + [None] * (width - 2) for i in range(1, n + 1)]}}}
    rep, _ = FILL.fill(path, "xlsx", spec, out, None)
    wb = openpyxl.load_workbook(out)
    return rep, wb, calc.evaluate(wb)["values"]


def _refused(rep, wb, cell, sheet="Data", fit=3, of=6):
    assert not rep["ok"], rep
    said = " | ".join(rep["overflow"])
    assert f"only {fit} of {of} rows fit" in said and cell in said, said
    assert wb[sheet].tables["T1"].ref.endswith(str(fit + 1))


@pytest.mark.parametrize("formula", ["=B{r}/SUM(B$2:B$4)", "=B{r}/B$5"])
def test_a_share_of_total_is_right_for_old_and_new_rows(tmp_path, formula):
    p = _book(tmp_path, ("Vendor", "Cost", "Share"),
              [(n, v, formula.format(r=i)) for i, (n, v) in enumerate(ROWS, 2)])
    rep, wb, values = _grow(p, tmp_path, width=3)
    assert rep["ok"], rep
    shares = [values[f"Data!C{r}"] for r in range(2, 8)]
    assert shares == pytest.approx([100 * i / 2100 for i in range(1, 7)])
    assert sum(shares) == pytest.approx(1) and values["Data!B8"] == 2100


def test_a_rank_covers_every_row(tmp_path):
    p = _book(tmp_path, ("Vendor", "Cost", "Rank"),
              [(n, v, f"=RANK(B{i},$B$2:$B$4)") for i, (n, v) in enumerate(ROWS, 2)], total=False)
    rep, wb, _ = _grow(p, tmp_path, n=5, width=3)
    assert rep["ok"], rep
    assert [wb["Data"][f"C{r}"].value for r in range(2, 7)] == [f"=RANK(B{r},$B$2:$B$6)" for r in range(2, 7)]


def test_a_total_that_names_each_cell_refuses(tmp_path):
    def extra(wb, ws):
        ws["B5"] = "=B2+B3+B4"
    rep, wb, values = _grow(_book(tmp_path, extra=extra), tmp_path)
    _refused(rep, wb, "Data!B5")
    assert values["Data!B5"] == 600 and wb["Data"]["A5"].value == "Total"


def test_rules_that_point_below_the_table_follow_their_cells(tmp_path):
    def extra(wb, ws):
        ws["A8"], ws["A9"], ws["A10"], ws["B12"] = "List", "x", "y", 150
        other = wb.create_sheet("In")
        dv = DataValidation(type="list", formula1="Data!$A$9:$A$10")
        other.add_data_validation(dv)
        dv.add("B2")
        ws.conditional_formatting.add("B2:B4", FormulaRule(formula=["B2>$B$12"],
                                                           fill=PatternFill("solid", bgColor="FF0000")))
    rep, wb, values = _grow(_book(tmp_path, extra=extra), tmp_path)
    assert rep["ok"], rep
    ws = wb["Data"]
    assert wb["In"].data_validations.dataValidation[0].formula1 == "Data!$A$12:$A$13" and ws["A12"].value == "x"
    cf = list(ws.conditional_formatting)[0]
    assert str(cf.sqref) == "B2:B7" and cf.rules[0].formula == ["B2>$B$15"] and ws["B15"].value == 150
    assert values["Data!B8"] == 2100


def test_accented_sheet_names_follow_and_other_workbooks_do_not(tmp_path):
    def extra(wb, ws):
        s = wb.create_sheet("Sum")
        s["A1"], s["A2"], s["A3"] = "=Übersicht!B5", "='Übersicht'!B5", "=[1]Übersicht!B9"
    rep, wb, values = _grow(_book(tmp_path, extra=extra, sheet="Übersicht"), tmp_path)
    assert [wb["Sum"][a].value for a in ("A1", "A2", "A3")] == \
        ["=Übersicht!B8", "='Übersicht'!B8", "=[1]Übersicht!B9"], rep
    assert values["Sum!A1"] == values["Sum!A2"] == 2100
    assert not rep["formula_errors"]


def test_fill_down_formulas_on_another_sheet_refuse(tmp_path):
    def extra(wb, ws):
        s = wb.create_sheet("Sum")
        for i in range(2, 6):
            s[f"B{i}"] = f"=Data!B{i}"

    def post(path):
        z = zipfile.ZipFile(path)
        parts = {n: z.read(n) for n in z.namelist()}
        z.close()
        s = parts["xl/worksheets/sheet2.xml"].decode()
        s = s.replace("<f>Data!B2</f>", '<f t="shared" ref="B2:B5" si="0">Data!B2</f>')
        for i in (3, 4, 5):
            s = s.replace(f"<f>Data!B{i}</f>", '<f t="shared" si="0"/>')
        parts["xl/worksheets/sheet2.xml"] = s.encode()
        with zipfile.ZipFile(path, "w") as out:
            for n, b in parts.items():
                out.writestr(n, b)
    rep, wb, values = _grow(_book(tmp_path, extra=extra, post=post), tmp_path)
    _refused(rep, wb, "Sum!B2")
    assert values["Data!B5"] == 600


def test_whole_row_and_column_references(tmp_path):
    def extra(wb, ws):
        ws["F2"], ws["F3"] = "=SUM(5:5)", "=SUM(B:B)"
    rep, wb, _ = _grow(_book(tmp_path, extra=extra), tmp_path)
    assert wb["Data"]["F2"].value == "=SUM(8:8)" and wb["Data"]["F3"].value == "=SUM(B:B)", rep
    assert not rep["formula_errors"]                                  # a whole column is not a #NAME?


@pytest.mark.parametrize("formula, where", [
    ("=B3", "Sum!A1"),                       # one cell inside the data
    ("=SUM(Data!B2:B3)", "Sum!A1"),          # part of the column
    ("=SUM(Data:Sum!B2:B4)", "Sum!A1"),      # across sheets
    ("=OFFSET(Data!B2,0,0,3,1)", "Sum!A1"),  # a reference built from numbers
])
def test_anything_else_refuses(tmp_path, formula, where):
    def extra(wb, ws):
        wb.create_sheet("Sum")["A1"] = formula.replace("=B3", "=Data!B3")
    rep, wb, _ = _grow(_book(tmp_path, extra=extra), tmp_path)
    _refused(rep, wb, where)


def test_a_column_whose_formulas_differ_refuses(tmp_path):
    p = _book(tmp_path, ("Vendor", "Cost", "Dbl"), (("A", 100, "=B2*2"), ("B", 200, "=B3*3"), ("C", 300, "=B4*2")))
    rep, wb, _ = _grow(p, tmp_path, width=3)
    _refused(rep, wb, "Data!C3")


def test_a_shorter_list_empties_the_typed_cells_and_keeps_the_formulas(tmp_path):
    p = _book(tmp_path, ("Vendor", "Cost", "Dbl"), (("A", 100, "=B2*2"), ("B", 200, "=B3*2"), ("C", 300, "=B4*2")))
    rep, wb, values = _grow(p, tmp_path, n=1, width=3)
    ws = wb["Data"]
    assert rep["ok"], rep
    assert ws["A3"].value is None and ws["B3"].value is None and ws["C3"].value == "=B3*2"
    assert values["Data!B5"] == 100


def test_a_percent_sent_to_a_column_of_points_stays_points(tmp_path):
    def extra(wb, ws):
        for i in range(2, 5):
            ws[f"B{i}"].number_format = '0.0"%"'
    p = _book(tmp_path, ("V", "Rate"), (("A", 3.5), ("B", 4.0), ("C", 5.0)), total=False, extra=extra)
    out = str(tmp_path / "o.xlsx")
    rep, _ = FILL.fill(p, "xlsx", {"fields": {"table:T1": {"rows": [["X", "4.2%"], ["Y", "n/a"], ["Z", "-"]]}}},
                       out, None)
    assert [c.value for c in openpyxl.load_workbook(out)["Data"]["B"]] == ["Rate", 4.2, "n/a", "-"]
    assert rep["ok"], rep


def test_a_wrong_figure_in_a_cell_is_listed_but_is_not_a_failure(tmp_path):
    def extra(wb, ws):
        ws["E1"], ws["E2"] = 1, "{{fee}}"
    c = [{"doc": "a", "loc": "p.1", "quote": "the fee is $398,000"}]
    out = str(tmp_path / "o.xlsx")
    rep, _ = FILL.fill(_book(tmp_path, extra=extra), "xlsx", {"fields": {
        "Data!E1": {"value": 893000, "cites": c}, "fee": {"value": 894000, "cites": c}}}, out, None)
    assert len(rep["figures_not_in_quote"]) == 2 and rep["ok"], rep


def test_a_field_in_a_table_header_renames_the_column_too(tmp_path):
    p = _book(tmp_path, ("Vendor", "{{yr}}"))
    out = str(tmp_path / "o.xlsx")
    FILL.fill(p, "xlsx", {"fields": {"yr": "FY26"}}, out, None)
    assert openpyxl.load_workbook(out)["Data"].tables["T1"].column_names == ["Vendor", "FY26"]
