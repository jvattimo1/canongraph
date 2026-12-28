"""A row quoted as read() prints it is accepted when a cell holds a line break or ends in an inch mark."""
import openpyxl
import pytest

import canongraph.server as S
from canongraph import mirror, slim
from canongraph.templates import service as V


@pytest.fixture
def book(tmp_path, monkeypatch):
    monkeypatch.setenv("CANONGRAPH_HOME", str(tmp_path / "home"))
    from canongraph import profile as P
    P.create_profile("larch")
    S.use_profile("larch")
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "Parts"
    ws.append(["Item", "Note", "Size"])
    ws.append(["Bolt", "Zinc\nplated", 'M8 24"'])
    f = tmp_path / "Larch parts.xlsx"
    wb.save(f)
    assert not S.ingest_file(str(f)).get("error")
    return "Larch parts.xlsx"


def test_a_line_break_in_a_cell_does_not_split_the_row():
    assert mirror._grid_text({2: {1: "Bolt", 2: "Zinc \r\n plated"}}, 2) == "A2: Bolt | B2: Zinc plated\n"


def test_the_row_as_read_shows_it_is_accepted(book):
    shown = next(ln for ln in slim.read(doc=book, at="Parts").split("\n") if ln.startswith("A2:"))
    assert shown == 'A2: Bolt | B2: Zinc plated | C2: M8 24"'
    check = V._Checker(S._store())
    for q in (shown, f'"{shown}"', f"\u201c{shown}\u201d", 'C2: M8 24"'):
        assert check({"doc": book, "loc": "Parts!A2:C2", "quote": q}) is None, q
    assert check({"doc": book, "loc": "Parts!A2:C2", "quote": 'C2: M8 25"'})
