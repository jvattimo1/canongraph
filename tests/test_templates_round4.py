"""A total sent with the rows is told by its figures as well as its label; a cell inside a table being
filled, repeated headings and bracketed headings. Invented data only."""
import pytest

pytest.importorskip("pptx")
pytest.importorskip("docx")
openpyxl = pytest.importorskip("openpyxl")

from canongraph.templates import fill as FILL  # noqa: E402
from tests.test_templates_round3 import _book, _cells, _deck, _fill, _memo  # noqa: E402

THREE = [["BP", 100], ["Shell", 200], ["Ito", 300]]     # sent before a total; alone, Ito adds up


@pytest.mark.parametrize("last", [["Total USD", 600], ["TOTAL EUR", "600"], ["Total 2026", 600],
                                  ["Total of above", 600], ["Overall total", {"value": 600}], ["Sum", 600],
                                  ["All", 600], ["Total vendors", 600], [None, 600],
                                  {"Cost": 600, "Vendor": "Total"}])
def test_a_total_sent_last_is_left_out_whatever_it_is_called(tmp_path, last):
    rep, wb, values = _fill(_book(tmp_path), {"table:T1": {"rows": THREE + [last]}}, tmp_path)
    assert rep["ok"] and values["Data!B5"] == 600, rep
    assert any("left out" in n for n in rep["notes"])


@pytest.mark.parametrize("name", ["Everything", "Ito"])
def test_a_last_row_under_another_name_that_adds_up_is_left_out_and_reported(tmp_path, name):
    rep, wb, values = _fill(_book(tmp_path), {"table:T1": {"rows": THREE[:2] + [[name, 300]]}}, tmp_path)
    assert not rep["ok"] and values["Data!B5"] == 300 and any(name in w for w in rep["warnings"]), rep


def test_a_total_labelled_in_the_second_column_is_left_out(tmp_path):
    path = _book(tmp_path, hdr=("Ref", "Cost", "Note"), rows=(("A", 1, "x"), ("B", 2, "y"), ("C", 3, "z")))
    rows = [["r1", 100], ["r2", 200], ["r3", 300], [None, 600, "Total"]]
    rep, wb, values = _fill(path, {"table:T1": {"rows": rows}}, tmp_path)
    assert rep["ok"] and values["Data!B5"] == 600, rep


def test_a_total_label_whose_figures_are_not_the_sum_is_a_problem(tmp_path):
    rep, _, _ = _fill(_book(tmp_path), {"table:T1": {"rows": THREE + [["Total USD", 650]]}}, tmp_path)
    assert not rep["ok"] and any("Total USD" in w for w in rep["warnings"]), rep


def test_a_vendor_called_total_between_others_stays(tmp_path):
    rows = [["BP", 100], ["Total", 200], ["Shell", 350]]
    rep, wb, values = _fill(_book(tmp_path), {"table:T1": {"rows": rows}}, tmp_path)
    assert rep["ok"] and values["Data!B5"] == 650 and wb["Data"]["A3"].value == "Total", rep


def test_a_subtotal_in_the_middle_is_never_dropped_silently(tmp_path):
    rows = [["BP", 100], ["Shell", 200], ["Subtotal", 300], ["Ito", 300]]
    rep, wb, _ = _fill(_book(tmp_path), {"table:T1": {"rows": rows}}, tmp_path)
    assert not rep["ok"] and any("Subtotal" in w for w in rep["warnings"]), rep
    assert [wb["Data"][f"A{r}"].value for r in range(2, 6)] == ["BP", "Shell", "Subtotal", "Ito"]


def test_two_like_figures_are_not_called_a_total_and_dropped(tmp_path):
    rep, wb, _ = _fill(_book(tmp_path), {"table:T1": {"rows": [["BP", 100], ["Shell", 100]]}}, tmp_path)
    assert wb["Data"]["A3"].value == "Shell" and rep["ok"], rep


def test_an_average_under_the_table_is_not_a_total(tmp_path):
    def extra(wb, ws):
        ws["A5"], ws["B5"] = "Average", "=AVERAGE(B2:B4)"
    rep, wb, _ = _fill(_book(tmp_path, extra, total=False), {"table:T1": {"rows": THREE[:2] + [["Total", 300]]}},
                       tmp_path)
    assert not rep["ok"] and wb["Data"]["A4"].value == "Total", rep


@pytest.mark.parametrize("cell_first", [False, True])
@pytest.mark.parametrize("key", ["Data!B3", "pick", "Data!A2:B3"])
def test_a_cell_inside_a_table_being_filled_is_a_problem(tmp_path, cell_first, key):
    from tests.test_templates_round3 import _name
    path = _book(tmp_path, lambda wb, ws: _name(wb, "pick", "Data!$B$3"))
    rows = [["BP", 100], ["Shell", 200], ["Ito", 310]]
    fields = [("table:T1", {"rows": rows}), (key, [["x", 999]] if ":" in key else 999)]
    rep, wb, values = _fill(path, dict(reversed(fields) if cell_first else fields), tmp_path)
    assert not rep["ok"] and any(key in w and "T1" in w for w in rep["warnings"]), rep
    assert values["Data!B5"] == 610


def test_named_rows_into_repeated_headings_are_a_problem(tmp_path):
    def extra(wb, ws):
        ws["C1"] = "Cost"
    path = _book(tmp_path, extra, hdr=("Vendor", "Cost", "Cost2"), rows=(("A", 1, 2), ("B", 3, 4)), total=False)
    rep, wb, _ = _fill(path, {"table:T1": {"rows": [{"Vendor": "X", "Cost": 5}]}}, tmp_path)
    assert not rep["ok"] and any("Cost" in w and "more than one" in w for w in rep["warnings"]), rep
    assert wb["Data"]["B2"].value is None and wb["Data"]["C2"].value is None
    rep, wb, _ = _fill(path, {"table:T1": {"rows": [["X", 5, 6]]}}, tmp_path)
    assert rep["ok"] and (wb["Data"]["B2"].value, wb["Data"]["C2"].value) == (5, 6), rep


@pytest.mark.parametrize("make", [_deck, _memo])
def test_repeated_and_bracketed_headings_in_a_deck_or_memo(tmp_path, make):
    cells = [["Vendor", "Cost", "Cost"], ["A", "1", "2"]]
    path, kind, key = make(tmp_path, cells)
    out = str(tmp_path / f"o.{kind}")
    rep, _ = FILL.fill(path, kind, {"fields": {key: {"rows": [{"Vendor": "X", "Cost": 5}]}}}, out, None)
    assert not rep["ok"] and any("more than one" in w for w in rep["warnings"]) and _cells(out)[1] == ["X", "", ""]
    path, kind, key = make(tmp_path, [["Vendor", "Cost [USD]", "Share [%]"], ["A", "1", "2"]])
    rows = {"rows": [{"Vendor": "X", "Cost [USD]": 5, "Share [%]": 6}], "cites": ["f.md · p.1"]}
    rep, _ = FILL.fill(path, kind, {"fields": {key: rows}}, out, None)
    assert rep["ok"] and _cells(out)[1] == ["X", "5", "6"], (rep, _cells(out))
