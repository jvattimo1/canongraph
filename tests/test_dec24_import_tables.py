"""24 Dec: headings and tables that lost their meaning, and formulas with no value. Invented data."""
import io

import openpyxl
import pytest

from canongraph.extract import from_bytes


def _xlsx(rows) -> bytes:
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "PL"
    for r in rows:
        ws.append(r)
    out = io.BytesIO()
    wb.save(out)
    return out.getvalue()


BODY = [["Revenue", 310, 342, 388, 401], ["EBITDA", 40, 44, 51, 57], ["Staff", 90, 95, 99, 104]]


@pytest.mark.parametrize("upper", [["Actual", "Actual", "Budget", "Budget"], ["Actual", None, "Budget", None],
                                   ["Actuals", "Actuals", "Forecast", "Pro forma"]])
def test_actual_and_budget_stay_on_the_column_names(upper):
    doc = from_bytes(_xlsx([[None] + upper, ["EUR m", "FY23", "FY24", "FY25", "FY26"]] + BODY), "a.xlsx")
    header = doc.tables[0]["header"]
    last = upper[3] or upper[2]
    assert header[1] == f"{upper[0]} FY23" and header[4] == f"{last} FY26"
    assert f"{upper[2]} FY25" in doc.text


def test_one_word_over_every_column_and_other_upper_rows_change_nothing():
    for upper in (["Budget"] * 4, ["North"] * 2 + ["South"] * 2):
        doc = from_bytes(_xlsx([[None] + upper, ["EUR m", "FY23", "FY24", "FY25", "FY26"]] + BODY), "a.xlsx")
        assert doc.tables[0]["header"][1:] == ["FY23", "FY24", "FY25", "FY26"]


def test_two_tables_in_one_csv_keep_their_own_headings():
    data = (b"Vessel,Calls\nPetrel,12\nGannet,9\n\nPort,Tonnes\nOslo,400\nBergen,250\n")
    doc = from_bytes(data, "a.csv")
    assert "Port: Oslo | Tonnes: 400" in doc.text and "Vessel: Port" not in doc.text
    assert [t["header"] for t in doc.tables] == [["Vessel", "Calls"], ["Port", "Tonnes"]]
    second = doc.tables[1]
    a, b = second["spans"][1][0]
    assert doc.text[a:b] == "Bergen" and second["src_rows"] == [6, 7]
    assert doc.meta["rows"] == 5                      # the blank row is counted, as before


@pytest.mark.parametrize("data", [
    b"Vessel,Calls\nPetrel,12\n\nGannet,9\nSkua,4\n",                      # a blank row in one table
    b"Vessel,Calls\nPetrel,12\n\nGannet,n/a\nSkua,4\n",
    b"Vessel,Type\nPetrel,Tug\n\nGannet,Barge\nSkua,Tug\n",
])
def test_a_blank_row_inside_one_table_does_not_split_it(data):
    doc = from_bytes(data, "a.csv")
    assert len(doc.tables) == 1 and doc.text.startswith("Vessel | ")
    assert "Vessel: Gannet" in doc.text


def test_formula_cells_without_a_saved_value_are_said():
    doc = from_bytes(_xlsx([["Item", "FY25"], ["Revenue", 100], ["Cost", 60], ["EBITDA margin", "=B2-B3"]]), "a.xlsx")
    assert "[1 formula cell on this sheet was saved without a value (B4)" in doc.text
    assert doc.meta["formulas_without_value"] == 1 and doc.meta["warnings"]
    plain = from_bytes(_xlsx([["Item", "FY25"], ["Revenue", 100]]), "a.xlsx")
    assert "formula" not in plain.text and "warnings" not in plain.meta
