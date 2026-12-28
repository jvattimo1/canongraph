"""A workbook, deck or memo is right or says it is not: total rows sent twice, inputs after a table grows,
ranges, references the growth rule cannot show to be right, leftover sample cells. Invented data only."""
import pytest

pytest.importorskip("pptx")
pytest.importorskip("docx")
openpyxl = pytest.importorskip("openpyxl")

from openpyxl.utils import get_column_letter as col  # noqa: E402
from openpyxl.workbook.defined_name import DefinedName  # noqa: E402
from openpyxl.worksheet.table import Table  # noqa: E402

from canongraph.templates import calc, fill as FILL  # noqa: E402

ROWS = (("A", 100), ("B", 200), ("C", 300))


def _book(tmp_path, extra=None, hdr=("Vendor", "Cost"), rows=ROWS, total=True, table=True):
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "Data"
    ws.append(list(hdr))
    for r in rows:
        ws.append(list(r))
    if table:
        ws.add_table(Table(displayName="T1", ref=f"A1:{col(len(hdr))}{len(rows) + 1}"))
    if total:
        ws.append(["Total", f"=SUM(B2:B{len(rows) + 1})"])
    if extra:
        extra(wb, ws)
    p = str(tmp_path / "t.xlsx")
    wb.save(p)
    return p


def _name(wb, n, ref):
    wb.defined_names[n] = DefinedName(n, attr_text=ref)


def _fill(path, fields, tmp_path):
    out = str(tmp_path / "o.xlsx")
    rep, _ = FILL.fill(path, "xlsx", {"fields": fields}, out, None)
    wb = openpyxl.load_workbook(out)
    return rep, wb, calc.evaluate(wb)["values"]


def R(n):
    return {"rows": [[f"V{i}", 100 * i] for i in range(1, n + 1)]}


@pytest.mark.parametrize("inside", [False, True])
def test_a1_a_sent_total_row_is_left_out_where_the_template_totals(tmp_path, inside):
    def extra(wb, ws):
        if inside:
            ws.tables["T1"].ref = "A1:B5"
    rows = {"rows": [["X", 100], ["Y", 200], ["Z", 300], ["Total", 600]]}
    rep, wb, values = _fill(_book(tmp_path, extra), {"table:T1": rows}, tmp_path)
    ws = wb["Data"]
    assert rep["ok"] and values["Data!B5"] == 600 and ws["A6"].value is None, rep
    assert any("Total" in n for n in rep["notes"])


def test_a1_a_total_row_with_nothing_to_total_it_is_a_problem(tmp_path):
    rep, _, _ = _fill(_book(tmp_path, total=False), {"table:T1": {"rows": [["X", 1], ["Total", 1]]}}, tmp_path)
    assert not rep["ok"] and any("Total" in w for w in rep["warnings"])


def test_a2_inputs_land_where_they_were_named_whatever_the_order(tmp_path):
    def extra(wb, ws):
        ws["A8"], ws["B8"], ws["A9"], ws["B9"] = "Rate", 0.05, "Fee", 10
        _name(wb, "fee", "Data!$B$9")
    c = [{"doc": "a", "loc": "p.1", "quote": "rate 0.07"}]
    rep, wb, _ = _fill(_book(tmp_path, extra), {"table:T1": R(6), "fee": 99,
                                                "Data!B8": {"value": 0.07, "cites": c}}, tmp_path)
    ws = wb["Data"]
    assert rep["ok"] and ws["A11"].value == "Rate" and ws["B11"].value == 0.07 and ws["B12"].value == 99, rep
    assert wb["Sources"]["E2"].value == "Data!B11"


@pytest.mark.parametrize("key", ["Data!A2:B4", "costs"])
def test_a3_a_range_takes_no_more_rows_than_it_has_and_keeps_none_of_the_sample(tmp_path, key):
    path = _book(tmp_path, lambda wb, ws: _name(wb, "costs", "Data!$A$2:$B$4"), table=False)
    rep, wb, values = _fill(path, {key: R(6)}, tmp_path)
    assert not rep["ok"] and any("only 3 of 6" in o for o in rep["overflow"]), rep
    assert wb["Data"]["A5"].value == "Total" and values["Data!B5"] == 600
    rep, wb, values = _fill(path, {key: R(2)}, tmp_path)
    assert rep["ok"] and values["Data!B5"] == 300 and wb["Data"]["A4"].value is None, rep


def _on_sum(formula, names=()):
    def extra(wb, ws):
        for n, ref in names:
            _name(wb, n, ref)
        wb.create_sheet("Sum")["A1"] = formula
    return extra


@pytest.mark.parametrize("formula, names", [
    ("=INDEX(Data!B:B,5)", ()),
    ("=SUM(OFFSET(start,1,0,3,1))", (("start", "Data!$B$1"),)),
    ("=SUM(INDEX(Data!B:B,2):INDEX(Data!B:B,4))", ()),
    ('=INDIRECT("Data!B"&5)', ()),
    ("=CHOOSE(1,Data!B5)", ()),
    ("=ROW(Data!B5)", ()),
    ("=MEDIAN(T1[Cost])", ()),
    ("=SUM(nowhere)", ()),
    ("=INDEX(first,1)", (("first", "Data!$B$2:$B$4"),)),
    ("=SUM(Data!B2:Data!B4)", ()),
])
def test_a4_a_formula_outside_the_short_list_refuses_and_is_named(tmp_path, formula, names):
    rep, wb, _ = _fill(_book(tmp_path, _on_sum(formula, names)), {"table:T1": R(6)}, tmp_path)
    said = " ".join(rep["overflow"])
    assert not rep["ok"] and ("Sum!A1" in said or "nowhere" in said or "first" in said), rep
    assert "only 3 of 6" in said and "at most 3 rows" in said and wb["Data"].tables["T1"].ref == "A1:B4"


def test_a4_the_short_list_still_grows(tmp_path):
    def extra(wb, ws):
        ws["C5"], ws["D5"] = "=COUNTA(A2:A4)", '=SUMIF(A2:A4,"V6",B2:B4)'
        ws["D6"], ws["D7"] = "=SUMPRODUCT((B2:B4>150)*B2:B4)", "=ROUND(AVERAGE(B2:B4)/B5,4)"
        wb.create_sheet("Sum")["A1"] = '=IFERROR(VLOOKUP("V5",Data!A2:B4,2,FALSE),0)+SUM(T1[Cost])'
    rep, wb, _ = _fill(_book(tmp_path, extra), {"table:T1": R(6)}, tmp_path)
    assert rep["ok"], rep
    ws = wb["Data"]
    assert [ws[a].value for a in ("C8", "D8", "D9")] == \
        ["=COUNTA(A2:A7)", '=SUMIF(A2:A7,"V6",B2:B7)', "=SUMPRODUCT((B2:B7>150)*B2:B7)"]
    assert "Data!A2:B7" in wb["Sum"]["A1"].value


def test_a4_a_pivot_table_below_refuses(tmp_path):
    import re
    import zipfile
    path = _book(tmp_path, lambda wb, ws: ws.__setitem__("A9", "p"))
    z = zipfile.ZipFile(path)
    parts = {n: z.read(n) for n in z.namelist()}
    z.close()
    rels = parts["xl/worksheets/_rels/sheet1.xml.rels"].decode()
    kind = re.search(r'Type="([^"]+)/table"', rels)[1]
    main = re.search(rb'xmlns="([^"]+)"', parts["xl/worksheets/sheet1.xml"])[1].decode()
    parts["xl/worksheets/_rels/sheet1.xml.rels"] = rels.replace(
        "</Relationships>", f'<Relationship Id="rId99" Type="{kind}/pivotTable" '
        'Target="../pivotTables/pivotTable1.xml"/></Relationships>').encode()
    parts["xl/pivotTables/pivotTable1.xml"] = (
        f'<pivotTableDefinition xmlns="{main}" name="P" cacheId="1"><location ref="A8:B12" firstHeaderRow="1" '
        'firstDataRow="1" firstDataCol="1"/></pivotTableDefinition>').encode()
    with zipfile.ZipFile(path, "w") as z:
        for n, b in parts.items():
            z.writestr(n, b)
    out = str(tmp_path / "o.xlsx")
    rep, _ = FILL.fill(path, "xlsx", {"fields": {"table:T1": R(6)}}, out, None)
    assert not rep["ok"] and "pivot" in " ".join(rep["overflow"]), rep


def test_a5_a_workbook_row_keeps_nothing_and_says_what_it_could_not_place(tmp_path):
    hdr, rows = ("Vendor", "Cost", "Dbl"), (("A", 100, "=B2*2"), ("B", 200, "=B3*2"), ("C", 300, "=B4*2"))
    path = _book(tmp_path, hdr=hdr, rows=rows)
    rep, wb, _ = _fill(path, {"table:T1": {"rows": [["X"], {"vendor": "Y", "cost": 6}, ["Z", 1]]}}, tmp_path)
    ws = wb["Data"]
    assert rep["ok"] and ws["B2"].value is None and (ws["A3"].value, ws["B3"].value) == ("Y", 6), rep
    for bad in ([{"Vendor": "X", "Costs": 5}], [["X", 10, 5]], [["X", 10, None, "more"]]):
        rep, wb, _ = _fill(path, {"table:T1": {"rows": bad}}, tmp_path)
        assert not rep["ok"] and wb["Data"]["C2"].value == "=B2*2", (bad, rep)


def _deck(tmp_path, cells):
    from pptx import Presentation
    from pptx.util import Inches
    p = Presentation()
    s = p.slides.add_slide(p.slide_layouts[5])
    s.shapes.title.text = "T"
    g = s.shapes.add_table(len(cells), 3, Inches(1), Inches(2), Inches(6), Inches(1))
    g.name = "t"
    for i, r in enumerate(cells):
        for j, v in enumerate(r):
            g.table.cell(i, j).text = v
    p.save(tmp_path / "d.pptx")
    return str(tmp_path / "d.pptx"), "pptx", "table:t"


def _memo(tmp_path, cells):
    import docx
    d = docx.Document()
    t = d.add_table(len(cells), 3)
    for i, r in enumerate(cells):
        for j, v in enumerate(r):
            t.cell(i, j).text = v
    t.cell(1, 1).add_paragraph("(was 90)")
    d.save(tmp_path / "m.docx")
    return str(tmp_path / "m.docx"), "docx", "table:0"


def _cells(path):
    if path.endswith("pptx"):
        from pptx import Presentation
        t = next(x for x in Presentation(path).slides[0].shapes if x.has_table).table
    else:
        import docx
        t = docx.Document(path).tables[0]
    return [[c.text for c in r.cells] for r in t.rows]


SAMPLE = [["Vendor", "Cost", "Share"], ["A", "100\n(was 90)", "25%"], ["B", "300", "75%"], ["Total", "400", "100%"]]


@pytest.mark.parametrize("make", [_deck, _memo])
def test_a5_a_deck_or_memo_row_keeps_nothing_of_the_sample(tmp_path, make):
    path, kind, key = make(tmp_path, SAMPLE)
    out = str(tmp_path / f"o.{kind}")
    rows = [["X", 5], {"Vendor": "Y", "share": "1%"}, ["Total"]]
    rep, _ = FILL.fill(path, kind, {"fields": {key: {"rows": rows}}}, out, None)
    assert rep["ok"] and _cells(out)[1:] == [["X", "5", ""], ["Y", "", "1%"], ["Total", "", ""]], (rep, _cells(out))
    for bad in ([{"Vendor": "X", "Costs": 5}], [["X", 5, "1%", "EXTRA"]]):
        rep, _ = FILL.fill(path, kind, {"fields": {key: {"rows": bad}}}, out, None)
        assert not rep["ok"], (bad, rep)


def test_a8_a_percent_string_under_a_percent_heading_with_no_format_is_reported(tmp_path):
    path = _book(tmp_path, hdr=("V", "Growth %"), rows=(("A", 0.8), ("B", 0.5)), total=False)
    rep, _, _ = _fill(path, {"table:T1": {"rows": [["X", "4.2%"]]}}, tmp_path)
    assert not rep["ok"] and any("Growth %" in w for w in rep["warnings"]), rep


@pytest.mark.parametrize("page", ["<{{x}}>", "</{{x}}>"])
def test_a9_a_field_that_would_make_a_tag_is_not_filled(tmp_path, page):
    (tmp_path / "p.html").write_text(page)
    rep, _ = FILL.fill(str(tmp_path / "p.html"), "text", {"fields": {"x": "img src=x onerror=alert(1)"}},
                       str(tmp_path / "o.html"), None)
    assert (tmp_path / "o.html").read_text() == page and not rep["ok"]


def test_a10_a_value_in_the_hidden_part_of_a_merged_cell_is_not_ok(tmp_path):
    def extra(wb, ws):
        ws["D1"] = 5
        ws.merge_cells("D1:E1")
    rep, _, _ = _fill(_book(tmp_path, extra), {"Data!E1": 77}, tmp_path)
    assert not rep["ok"] and any("D1" in w for w in rep["warnings"]), rep
