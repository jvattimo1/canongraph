"""cg187 — the independent review of cg185/cg185b (the Overview's P&L read from the tables): one test
per confirmed defect. Invented workbooks only (Larch, Sorrel)."""
import pytest

from canongraph.overview import pnl as PL
from tests.test_cg167_overview import S  # noqa: F401
from tests.test_cg185_overview_pnl import TY, _line, _run, _wb


# ── which row stands for a line ───────────────────────────────────────────────────────────

def test_segment_rows_with_the_same_label_never_stand_for_the_company_the_total_does(S, tmp_path):  # noqa: F811
    rows = [["Sorrel income statement"], ["EUR k"], [], ["Line", "FY2024A", "FY2025A"],
            ["Segment North"], ["Net sales", 60, 70], ["EBITDA", 6, 7],
            ["Segment South"], ["Net sales", 40, 50], ["EBITDA", 4, 5],
            ["Total net sales", 100, 120], ["Cost of goods sold", -60, -70], ["Gross profit", 40, 50],
            ["Total EBITDA", 10, 12]]
    S.ingest_file(_wb(tmp_path, "Sorrel model.xlsx", {"P&L": rows}))
    res = _run(S)
    assert _line(res, "net_sales")["cells"]["FY2025"]["value"] == 120       # not the first segment's 70
    assert _line(res, "ebitda")["cells"]["FY2025"]["value"] == 12


def test_an_of_which_row_never_takes_the_line_from_its_total():
    labels = ["Cost of sales", "of which depreciation", "Gross profit", "Depreciation and amortisation", "EBIT"]
    assert PL.map_rows(labels, [1] * 5) == ["cogs", None, "gross_profit", "d_and_a", "ebit"]
    assert PL.map_rows(["Opex", "thereof IT", "Marketing"], [1, 1, 1])[1] == "it"   # alone, a component stands


def test_a_heading_row_without_numbers_is_not_the_line():
    assert PL.map_rows(["Revenue", "Product A", "Total revenue"], [0, 1, 1]) == [None, None, "net_sales"]


# ── the change on the year ────────────────────────────────────────────────────────────────

def test_a_cost_written_negative_changes_with_the_same_sign_as_one_written_positive(S, tmp_path):  # noqa: F811
    rows = [["EUR k"], ["Line", "FY2024A", "FY2025A"], ["Revenue", 100, 120], ["COGS", -50, -60],
            ["Gross profit", 50, 60], ["EBITDA", 10, 12], ["D&A", -5, -6], ["Net income", -100, -50]]
    S.ingest_file(_wb(tmp_path, "Larch model.xlsx", {"P&L": rows}))
    res = _run(S)
    assert _line(res, "cogs")["yoy"]["FY2025"] == pytest.approx(0.2)         # the cost grew by a fifth
    assert _line(res, "d_and_a")["yoy"]["FY2025"] == pytest.approx(0.2)
    assert _line(res, "net_sales")["yoy"]["FY2025"] == pytest.approx(0.2)
    assert _line(res, "net_income")["yoy"]["FY2025"] == pytest.approx(0.5)   # a loss halved: a profit line keeps its sign


def test_a_staff_cost_row_is_never_read_as_headcount(S, tmp_path):  # noqa: F811
    rows = [["EUR k"], ["Costs", "FY2024A", "FY2025A"], ["Staff", 1200, 1300], ["IT", 5, 6], ["HR", 3, 4],
            ["Marketing", 5, 6]]
    S.ingest_file(_wb(tmp_path, "Larch costs.xlsx", {"Costs": rows}))
    assert _line(_run(S), "headcount") is None
    assert PL.line_of_label("Staff") is None and PL.line_of_label("Number of staff") == "headcount"


# ── Reading off ───────────────────────────────────────────────────────────────────────────

def test_reading_switched_off_after_a_build_hides_the_passage_lines_of_the_pnl(S, tmp_path):  # noqa: F811
    import json
    from canongraph import reading
    from canongraph.overview import build as BD
    from tests.test_cg167_overview import Fake
    from tests.test_cg185_overview_pnl import _with_workbook
    _with_workbook(S, tmp_path)
    base = BD.collect(S, Fake())
    fin = base["sec"]["financials"]
    p0 = fin["periods"][0]
    # what `page.financials` adds for a line the tables lack: a model's answer quoted from a passage
    fin["metrics"].append({"id": "m:backlog", "label": "Order backlog", "unit": "EUR m", "group": "other",
                           "line": None, "from": "passage", "cells": {p0: {
                               "id": "f_backlog", "value": "77.7", "period": p0,
                               "source": {"document": "Larch information memorandum.md",
                                          "doc_id": "Larch information memorandum.md", "where": "p.1",
                                          "quote": "backlog"}}}})
    assert "Order backlog" in json.dumps(BD.present(S, base)["financials"])
    reading.change_settings(S, engine="off")
    fin = BD.present(S, base)["financials"]
    assert fin and fin["metrics"] and all(m["from"] == "table" for m in fin["metrics"])
    assert "Order backlog" not in json.dumps(fin)


# ── the person's choice ───────────────────────────────────────────────────────────────────

def test_the_route_stores_only_one_of_the_projects_own_statements(S, tmp_path):  # noqa: F811
    from starlette.testclient import TestClient
    from canongraph.overview import personal as PS, view as V
    from tests.test_cg167_overview import Fake, _on
    from tests.test_cg185_overview_pnl import _two_perimeters
    _on(S)
    _two_perimeters(S, tmp_path)
    c = TestClient(S.build_rest_app())
    ok = {"doc_id": "Larch segment.xlsx", "sheet": "P&L"}
    assert c.post("/v1/overview/pnl-source", json=ok).status_code == 409          # nothing built to choose from
    assert V.build_now(S, Fake())
    for body in ({"doc_id": "Larch segment.xlsx", "sheet": "free text the person never saw"},
                 {"doc_id": "Larch segment.xlsx", "sheet": ["P&L"]}, {"doc_id": 7}):
        assert c.post("/v1/overview/pnl-source", json=body).status_code == 400, body
    rows = S._store().query("SELECT payload FROM event_log WHERE kind = ?", ("overview_fact",))
    assert not any("free text" in r["payload"] or '"pnl_source"' in r["payload"] for r in rows)
    assert c.post("/v1/overview/pnl-source", json=ok).status_code == 200
    assert PS.pnl_source(S._store()) == ok
    V.join(S)


def test_redacting_the_chosen_document_goes_back_to_automatic_not_to_a_replaced_choice(S, tmp_path):  # noqa: F811
    from canongraph.overview import personal as PS
    from tests.test_cg167_overview import _on
    from tests.test_cg185_overview_pnl import _two_perimeters
    _on(S)
    _two_perimeters(S, tmp_path)
    PS.set_pnl_source(S, "Larch model.xlsx", "P&L")
    PS.set_pnl_source(S, "Larch segment.xlsx", "P&L")                     # the person changed their mind
    assert PS.pnl_source(S._store())["doc_id"] == "Larch segment.xlsx"
    S.forget_document("Larch segment.xlsx")
    assert PS.pnl_source(S._store()) is None                              # automatic, not the replaced choice


# ── filling a line the statement lacks ────────────────────────────────────────────────────

def test_a_statement_with_no_currency_is_never_filled_from_another_table(S, tmp_path):  # noqa: F811
    stm = [["Line", "FY2024A", "FY2025A"], ["Revenue", 100, 120], ["COGS", -60, -70], ["Gross profit", 40, 50],
           ["EBITDA", 10, 14]]
    S.ingest_file(_wb(tmp_path, "Larch model.xlsx", {"P&L": stm}))
    S.ingest_file(_wb(tmp_path, "Larch costs.xlsx", {"Costs": [["Costs", "FY2024A", "FY2025A"], ["IT", 5000, 6000],
                                                                  ["HR", 3000, 4000], ["Marketing", 5000, 6000]]}))
    res = _run(S)
    assert res["spine"]["doc_id"] == "Larch model.xlsx"
    assert _line(res, "it") is None and res["left_out"]["filled_cells"] == 0
