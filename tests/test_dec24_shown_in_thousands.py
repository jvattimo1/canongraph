"""24 Dec 2026 - a databook headed "USD'000" whose cells hold full dollars, shown in thousands by the
number format: the Overview (and every table answer) read 6,181,285 under "USD k", a thousand times
too large. A cell is now stored as it is shown, the way a percentage already was."""
import io

import pytest

from canongraph.extract import from_bytes
from canongraph.extract import workbook as W
from tests.test_cg154_calls_to_sort import S  # noqa: F401  (a project with its own folder)


@pytest.mark.parametrize("fmt,want", [
    ("#,##0", 1), ("General", 1), ("#,##0.00", 1), ("0.0%", 1), ("", 1), ("yyyy-mm-dd", 1),
    ("d, mmmm yyyy", 1), ("@", 1),
    ("#,##0,", 1000), ("#,", 1000), ("#,##0.0,", 1000), ("#,##0.0,,", 1_000_000),
    ('#,##0,;\\(#,##0,\\);"-"_)', 1000), ("_(* #,##0,_);_(* \\(#,##0,\\);_(* \"-\"", 1000),
    ('"$"#,##0,', 1000), ("[$€-2] #,##0.0,,", 1_000_000), ("[Red]#,##0,", 1000),
    # the format writes the scale itself: the full value stands
    ('#,##0.0,,"m"', 1), ('#,##0,"k"', 1), ("#,##0, \\k", 1), ('$#,##0.0,," million"', 1), ('#,##0,"000s"', 1),
    # ... in any language, before or after a currency code, quoted or bare
    ('#,##0,"TEUR"', 1), ('#,##0,"kEUR"', 1), ('#,##0,"KUSD"', 1), ('#,##0.0,,"MEUR"', 1), ('#,##0.0,,"EURm"', 1),
    ('#,##0.0,,"USDm"', 1), ('#,##0.0,,"mUSD"', 1), ('#,##0.0,," mln"', 1), ('#,##0.0,,"Mrd"', 1),
    ('#,##0.0,,"Mill."', 1), ('#,##0," thsd"', 1), ("#,##0,K", 1), ("#,##0.0,,M", 1),
    # a bare currency says nothing about the scale
    ('#,##0,"USD"', 1000), ('#,##0,\\ "EUR"', 1000),
    # one that chooses by size shows two cells of a column in two scales
    ("[>=1000000]#,##0.0,,;[>=1000]#,##0.0,;0", 1),
    # commas inside words are not scaling
    ('#,##0" units, net"', 1), ('"a,b,"0', 1),
])
def test_what_a_number_format_divides_by(fmt, want):
    assert W.format_scale(fmt) == want


def test_the_negative_section_is_read_for_a_negative_cell():
    f = "#,##0,;(#,##0.0,,)"
    assert W.format_scale(f) == 1000 and W.format_scale(f, negative=True) == 1_000_000
    assert W.format_scale('#,##0,;"-"', negative=True) == 1000      # no digits there: the first stands


def test_a_cell_is_the_number_the_reader_sees():
    f = '#,##0,;(#,##0,);"-"'
    assert W.cell_value(W.Cell(6181285.377518702, f)) == pytest.approx(6181.2853775187)
    assert W.cell_value(W.Cell(-1030073, f)) == pytest.approx(-1030.073)
    assert W.cell_value(W.Cell(0, f)) == 0
    assert W.cell_value(W.Cell(True, f)) is True
    assert W.cell_value(W.Cell(41200, "#,##0")) == 41200
    assert W.cell_text(W.Cell(6181285.377518702, '"$"#,##0,')) == "$6181.29"
    assert W.cell_text(W.Cell(6200000, '#,##0.0,,"m"')) == "6200000"


def _databook(fmt):
    from openpyxl import Workbook
    wb = Workbook()
    ws = wb.active
    ws.title = "Monthly IS"
    ws.append(["USD'000", "FY2023", "FY2024", "FY2025"])
    for lab, *vals in (("Net sales", 6181285.4, 9485503.6, 13263289.6),
                       ("Cost of goods sold", -1030073.7, -2044108.4, -2248288.9),
                       ("Gross profit", 5151211.7, 7441395.2, 11015000.7),
                       ("Marketing", -306661.9, -348775.3, -257017.7)):
        ws.append([lab, *vals])
    for row in ws.iter_rows(min_row=2, min_col=2):
        for c in row:
            c.number_format = fmt
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


@pytest.mark.parametrize("fmt,sales", [("#,##0,;(#,##0,)", 6181.2854), ("#,##0", 6181285.4)])
def test_the_table_agrees_with_its_heading(fmt, sales):
    doc = from_bytes(_databook(fmt), "databook.xlsx")
    t = next(t for t in doc.tables if any("FY2023" in str(h) for h in t["header"]))
    row = next(r for r in t["rows"] if r[0] == "Net sales")
    assert float(row[1]) == pytest.approx(sales)


def test_a_workbook_read_before_this_is_read_again_when_dropped_again():
    from canongraph.extract.office import parser_is_stale
    assert parser_is_stale("cg-xlsb", "biff12") and parser_is_stale("cg-xls", "biff8")
    assert parser_is_stale("openpyxl", "3.1.5+cg103n")
    assert not parser_is_stale("cg-xlsb", W._versioned("biff12"))


# -- what a project already holds ----------------------------------------------------------------------------

def _older(S, monkeypatch, tmp_path, name, data):
    """The file as the reader before this one stored it."""
    from canongraph.extract import office
    with monkeypatch.context() as m:
        m.setattr(office, "OFFICE_LAYOUT_REV", "cg103n")
        m.setattr(W, "scale_of", lambda f, neg: 1)
        p = tmp_path / name
        p.write_bytes(data)
        assert S.ingest_file(str(p))["extracted"]


def _sales(S, doc_id):
    from canongraph.tabular import project
    st = S._store()
    t = next(t for t in project.catalog(st._conn) if t["doc_id"] == doc_id)
    col = t["columns"][1]["name"]
    return st.query(f'SELECT "{col}" AS v FROM "{t["sql_name"]}" ORDER BY "_row" LIMIT 1')[0]["v"]


def test_only_the_spreadsheets_that_need_it_are_read_again_and_once(S, tmp_path, monkeypatch):
    from canongraph.tabular import shownscale
    monkeypatch.setattr("canongraph.idle.busy_reason", lambda *a, **k: None)
    _older(S, monkeypatch, tmp_path, "thousands.xlsx", _databook("#,##0,;(#,##0,)"))
    _older(S, monkeypatch, tmp_path, "plain.xlsx", _databook("#,##0"))
    assert _sales(S, "thousands.xlsx") == pytest.approx(6181285.4)
    before = {d: len(S._store().document_versions(d)) for d in ("thousands.xlsx", "plain.xlsx")}
    source = S._store().get_document("thousands.xlsx")["source"]
    out = shownscale.check_project(S)
    assert (out["again"], out["done"]) == (1, True)
    assert _sales(S, "thousands.xlsx") == pytest.approx(6181.2854)
    assert _sales(S, "plain.xlsx") == pytest.approx(6181285.4)
    after = {d: len(S._store().document_versions(d)) for d in before}
    assert after == {"thousands.xlsx": before["thousands.xlsx"] + 1, "plain.xlsx": before["plain.xlsx"]}
    assert S._store().get_document("thousands.xlsx")["source"] == source
    assert shownscale.check_project(S) == {"looked": 0, "again": 0, "done": True}


def _figures(head, fmt, title="Sheet1", rows=((6181285.4,), (9485503.6,), (13263289.6,))):
    from openpyxl import Workbook
    wb = Workbook()
    ws = wb.active
    ws.title = title
    ws.append(["Line", head])
    for i, (v,) in enumerate(rows):
        ws.append([f"Line {i}", v])
        ws.cell(row=i + 2, column=2).number_format = fmt
    buf = io.BytesIO()
    wb.save(buf)
    doc = from_bytes(buf.getvalue(), "x.xlsx")
    return float(doc.tables[0]["rows"][0][1]), (doc.meta or {}).get("cells_shown_scaled")


@pytest.mark.parametrize("head", ["Revenue (USD'000)", "$000s", "Revenue in thousands", "EUR k", "TEUR", "£k"])
def test_a_sheet_that_says_thousands_is_read_in_thousands(head):
    v, n = _figures(head, "#,##0,")
    assert v == pytest.approx(6181.2854) and n == 3


@pytest.mark.parametrize("head", ["Revenue (USD)", "Top 1000 accounts", "1,000 units", "Revenue $m", "Week"])
def test_a_sheet_that_does_not_say_so_keeps_the_full_value(head):
    v, n = _figures(head, "#,##0,")
    assert v == pytest.approx(6181285.4) and not n


def test_the_sheets_name_can_say_it_and_millions_are_their_own_word():
    assert _figures("Revenue", "#,##0,", title="P&L USD k")[0] == pytest.approx(6181.2854)
    assert _figures("Revenue $m", "#,##0.0,,")[0] == pytest.approx(6.1812854)
    assert _figures("Revenue $k", "#,##0.0,,")[0] == pytest.approx(6181285.4)


def _sheet(rows, fmt, cells, merge=None, title="Sheet1"):
    """`rows` as given; `cells` get `fmt`; the stored value of the first of them."""
    from openpyxl import Workbook
    from canongraph.extract.workbook import _settle_scales, cell_value, read_workbook
    wb = Workbook()
    ws = wb.active
    ws.title = title
    for row in rows:
        ws.append(row)
    for ref in cells:
        ws[ref].number_format = fmt
    if merge:
        ws.merge_cells(merge)
    buf = io.BytesIO()
    wb.save(buf)
    g = read_workbook(buf.getvalue()).sheets[0]
    _settle_scales(g)
    out = []
    for ref in cells:
        c, r = ws[ref].column, ws[ref].row
        out.append(cell_value(g.rows[r][c]))
    return out


FULL, K = 6181285.4, pytest.approx(6181.2854)


def test_another_columns_heading_says_nothing_about_this_one():
    assert _sheet([["Users (thousands)", "Revenue (USD)"], [12, FULL]], "#,##0,", ["B2"]) == [FULL]
    assert _sheet([["Site", "Users (thousands)", "Revenue (USD)"], ["A", 12, FULL]], "#,##0,", ["C2"]) == [FULL]
    assert _sheet([["Site", "Headcount > 10'000"], ["A", FULL]], "#,##0,", ["B2"]) == [FULL]
    assert _sheet([["Site", "Revenue (USD)"], ["A", FULL], ["Thousands of visitors came", None]],
                  "#,##0,", ["B2"]) == [FULL]


@pytest.mark.parametrize("word", ["T€", "in Tausend EUR", "TSEK", "en milliers d'euros", "miles de euros", "€ths",
                                  "EUR th", "SEK k", "kSEK", "FY24 000s", "USD'000", "US$000", "£'000s", "(k$)",
                                  "tkr", "en miles", "em milhares", "tis. Kč", "in 1000 EUR", "EUR 1,000", "USD (thous.)"])
def test_the_ways_a_heading_says_thousands(word):
    assert _sheet([["Site", word], ["A", FULL]], "#,##0,", ["B2"]) == [K]           # the column's heading
    assert _sheet([[word, 2024], ["Sales", FULL]], "#,##0,", ["B2"]) == [K]         # the corner
    assert _sheet([[word], ["Site", "Sales"], ["A", FULL]], "#,##0,", ["B3"]) == [K]  # a title above
    assert _sheet([["Site", "Unit", "Sales"], ["A", word, FULL]], "#,##0,", ["C2"]) == [K]   # its own row


@pytest.mark.parametrize("word", ["MSEK", "Millionen EUR", "$m", "EUR mn", "in millions"])
def test_the_ways_a_heading_says_millions(word):
    assert _sheet([["Site", word], ["A", FULL]], "#,##0.0,,", ["B2"]) == [pytest.approx(6.1812854)]


def test_a_heading_across_columns_and_the_undecided_ones_follow_the_sheet():
    rows = [["Site", "USD'000", None, "Units"], ["", "2023", "2024", "2024"], ["A", FULL, FULL, FULL]]
    assert _sheet(rows, "#,##0,", ["B3", "C3", "D3"], merge="B1:C1") == [K, K, K]     # as the file shows them
    rows = [["Line", "Actual USD'000", None], [None, "FY23", "FY24"], ["Sales", FULL, FULL], ["Costs", FULL, FULL]]
    assert _sheet(rows, "#,##0,", ["B3", "C3", "B4", "C4"]) == [K] * 4                # centred across, not merged


def test_stacked_tables_each_go_by_their_own_unit():
    rows = [["USD'000", "2024"], ["Sales", FULL], ["Cost", FULL], [None], ["USD", "2024"], ["Fee", FULL], ["Rent", FULL]]
    assert _sheet(rows, "#,##0,", ["B2", "B6", "B7"]) == [K, FULL, FULL]
    del rows[3]
    assert _sheet(rows, "#,##0,", ["B2", "B5", "B6"]) == [K, FULL, FULL]


@pytest.mark.parametrize("gap", ["n/a", "-", "nil", None, "tbc"])
def test_a_column_never_holds_two_scales(gap):
    rows = [["Line", "FY23 USD'000", "FY24 USD'000"], ["Sales", FULL, FULL], ["Grants", gap, gap], ["USD", gap, gap],
            ["Overheads"], ["Costs", FULL, FULL]]
    assert _sheet(rows, "#,##0,", ["B2", "C2", "B6", "C6"]) == [K] * 4
    rows[0] = ["USD'000", "FY23", "FY24"]
    assert _sheet(rows, "#,##0,", ["B2", "C2", "B6", "C6"]) == [K] * 4


def test_months_as_numbers_a_unit_row_and_a_note_below():
    rows = [["Amounts in USD'000", 1, 2, 3], ["Sales", FULL, FULL, FULL], ["Costs", FULL, FULL, FULL]]
    assert _sheet(rows, "#,##0,", ["B2", "C2", "D3"]) == [K] * 3
    rows = [["Site", "Qty", "Revenue"], [None, "000s", "USD"], ["A", 12, FULL], ["B", 13, FULL]]
    assert _sheet(rows, "#,##0,", ["C3", "C4"]) == [FULL] * 2
    rows = [["Site", "Sales"], ["A", FULL], ["B", FULL], [None], ["All figures in USD thousands"]]
    assert _sheet(rows, "#,##0,", ["B2", "B3"]) == [K] * 2


def test_the_text_says_which_way_the_figures_are_given():
    from openpyxl import Workbook
    def text(head):
        wb = Workbook()
        wb.active.append(["Line", head])
        for i in range(3):
            wb.active.append([f"Line {i}", FULL])
            wb.active.cell(row=i + 2, column=2).number_format = "#,##0,"
        buf = io.BytesIO()
        wb.save(buf)
        return from_bytes(buf.getvalue(), "x.xlsx").text
    assert "[figures the file shows in thousands are given as shown]" in text("USD'000")
    full = text("Umsatz")
    assert "[figures the file shows shortened are given in full]" in full and "thousand" not in full


def test_a_format_split_by_sign_divides_and_one_split_by_size_does_not():
    assert W.format_scale("[<0](#,##0,);#,##0,") == 1000
    assert W.format_scale("[>=1000000]#,##0.0,,;[>=1000]#,##0.0,;0") == 1


def test_a_unit_cell_in_the_heading_row_stands_through_section_lines():
    rows = [["Ref", "$'000", None, "Jan", "Feb"], [1, "Sales", None, FULL, FULL], [None, "Costs", "note"],
            [2, "Rent", None, FULL, FULL]]
    assert _sheet(rows, "#,##0,", ["D2", "E2", "D4", "E4"]) == [K] * 4
    rows = [[7, "$'000", "Jan"], [1, "Sales", FULL], [None, 5, None]]       # its column holds a number too
    assert _sheet(rows, "#,##0,", ["C2"]) == [K]


def test_a_dollar_column_beside_a_percent_one_is_in_the_sheets_thousands():
    rows = [["Line", "$'000", "Variance", None], [None, "Actual", "$", "%"], ["Sales", FULL, FULL, 0.1], ["Costs", FULL, FULL, 0.2]]
    assert _sheet(rows, "#,##0,", ["B3", "C3", "C4"]) == [K] * 3


@pytest.mark.parametrize("gap", [None, "-", "n/a", "undrawn"])
def test_a_list_by_currency_holds_one_scale(gap):
    rows = [["Currency", "Facility", "Amount USD'000"]] + [
        [cur, f"Term {i}", gap if i == 3 else FULL] for i, cur in enumerate(("USD", "EUR", "GBP", "EUR", "EUR", "USD", "CHF"))]
    assert _sheet(rows, "#,##0,", [f"C{i + 2}" for i in range(7) if i != 3]) == [K] * 6


@pytest.mark.parametrize("gap", [[], [[None]]])
def test_a_table_headed_in_plain_dollars_keeps_them(gap):
    one = [["Item", "FY23 USD'000", "FY24 USD'000"]] + [[f"Line {i}", FULL, FULL] for i in range(5)]
    two = [["Item", "FY23 USD", "FY24 USD"]] + [[f"Fee {i}", FULL, FULL] for i in range(5)]
    n = len(one) + len(gap)
    got = _sheet(one + gap + two, "#,##0,", ["B2", "C6", f"B{n + 2}", f"C{n + 6}"])
    assert got == [K, K, FULL, FULL] if gap else got[:2] == [K, K]
    # beside each other: found as two tables, the first one's caption is not the second one's
    side = [["Users in thousands", None, None, None, None], ["Site", "Users", None, "Office", "Revenue (USD)"]] + [
        [f"Site {i}", 10 + i, None, f"Office {i}", FULL] for i in range(5)]
    assert _sheet(side, "#,##0,", ["E3", "E7"]) == [FULL] * 2


def test_a_format_that_names_its_own_scale_is_said_too():
    from canongraph.extract.workbook import Cell, SheetGrid, _scale_note, _settle_scales
    g = SheetGrid(title="S", rows={1: {1: Cell("USD'000", "General")}, 2: {1: Cell(FULL, '#,##0,"k"')}})
    assert "given in full" in _scale_note(_settle_scales(g)) and g.rows[2][1].fmt == '#,##0,"k"'


def _word(note):
    import docx
    from docx.oxml import OxmlElement
    from docx.oxml.ns import qn
    d = docx.Document()
    d.add_paragraph("The lease runs to the quay.")
    if note:
        ins, r, t = OxmlElement("w:ins"), OxmlElement("w:r"), OxmlElement("w:t")
        ins.set(qn("w:id"), "9"), ins.set(qn("w:author"), "Tove Aas")
        t.text = "The deposit is 410."
        r.append(t), ins.append(r), d.add_paragraph()._p.append(ins)
    buf = io.BytesIO()
    d.save(buf)
    return buf.getvalue()


def test_a_word_file_whose_text_was_left_out_is_read_again_and_a_plain_one_is_not(S, tmp_path, monkeypatch):
    from canongraph.extract import office
    from canongraph.tabular import shownscale
    monkeypatch.setattr("canongraph.idle.busy_reason", lambda *a, **k: None)
    with monkeypatch.context() as m:
        m.setattr(office, "OFFICE_LAYOUT_REV", "cg103p")
        m.setattr(office, "_as_read", lambda el: None)
        for name, note in (("changed.docx", True), ("plain.docx", False)):
            (tmp_path / name).write_bytes(_word(note))
            assert S.ingest_file(str(tmp_path / name))["extracted"]
    st = S._store()
    assert "410" not in st.get_document("changed.docx")["text"]
    n = len(st.document_versions("plain.docx"))
    assert shownscale.check_project(S)["again"] == 1
    assert "The deposit is 410." in st.get_document("changed.docx")["text"]
    assert len(st.document_versions("plain.docx")) == n


def test_what_a_reader_could_not_read_is_on_the_import_result(S, tmp_path):
    from openpyxl import Workbook
    wb = Workbook()
    wb.active.append(["Site", "Fee"])
    wb.active.append(["Quay", "=1+1"])
    wb.save(tmp_path / "f.xlsx")
    assert "formula" in " ".join(S.ingest_file(str(tmp_path / "f.xlsx"))["warnings"])
