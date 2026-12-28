"""cg185 — the Overview's P&L, read from the tables themselves (no call to a model). Invented
workbooks only (Larch, Sorrel, Alder)."""
import json
import os

import pytest

from canongraph.overview import build as BD, factsheet as F, pnl as PL, view as V
from tests.test_cg167_overview import S, Fake, GOOD, _deal, _on  # noqa: F401

TY = 2026      # "today" for the tests: a year that is over is actual


def _wb(tmp_path, name, sheets):
    """sheets: {sheet name: [rows]}"""
    import openpyxl
    wb = openpyxl.Workbook()
    wb.remove(wb.active)
    for sn, rows in sheets.items():
        ws = wb.create_sheet(sn)
        for r in rows:
            ws.append(list(r))
    p = tmp_path / name
    wb.save(p)
    return str(p)


def _csv(tmp_path, name, text):
    p = tmp_path / name
    p.write_text(text)
    return str(p)


def _run(S, today=TY, keys=None):
    return PL.pnl(F.store_of(S), keys, today_year=today)


def _line(res, lid):
    return next((ln for ln in res["lines"] if ln["id"] == lid), None)


PNL_ROWS = [
    ["Sorrel Pumps - Income statement"], ["EUR k"], [],
    ["Line item", "FY2023A", "FY2024A", "FY2025B"],
    ["Net sales", 1000, 1100, 1250],
    ["Cost of goods sold", -600, -650, -700],
    ["Gross profit", 400, 450, 550],
    ["Gross margin %", 0.4, 0.409, 0.44],
    ["EBITDA", 100, 120, 160],
    ["EBITDA as % of sales", 10, 10.9, 12.8],
]


# ── the period grammar ────────────────────────────────────────────────────────────────────

@pytest.mark.parametrize("label,year,part,basis", [
    ("2024", 2024, "FY", "actual"), ("FY24", 2024, "FY", "actual"), ("FY2024", 2024, "FY", "actual"),
    ("FY 2024/25", 2025, "FY", "actual"), ("2024A", 2024, "FY", "actual"), ("2025B", 2025, "FY", "budget"),
    ("2026F", 2026, "FY", "forecast"), ("2025E", 2025, "FY", "forecast"), ("Budget 2025", 2025, "FY", "budget"),
    ("Forecast 2026", 2026, "FY", "forecast"), ("Actual 2024", 2024, "FY", "actual"),
    ("2027", 2027, "FY", None), ("2026", 2026, "FY", None), ("Ist 2024", 2024, "FY", "actual"),
    ("LTM Jun-25", 2025, "LTM", "actual"), ("H1 2025", 2025, "H1", None), ("Q3 2025", 2025, "Q3", None), ("1H25", 2025, "H1", None),
    ("Dec-24", 2024, "month", None), ("2024-12", 2024, "month", None), ("YTD", None, "YTD", None),
])
def test_period_grammar(label, year, part, basis):
    p = PL.parse_period(label, TY)
    assert p and (p["year"], p["part"], p["basis"]) == (year, part, basis)


@pytest.mark.parametrize("label", ["Line item", "Total", "24", "1500", "Notes", "", "EUR k", "Q5 2025"])
def test_not_a_period(label):
    assert PL.parse_period(label, TY) is None


# ── lines ─────────────────────────────────────────────────────────────────────────────────

def test_labels_map_to_lines_generic_vocabulary_only():
    m = PL.line_of_label
    assert m("Net sales (EUR k)") == "net_sales" and m("Total revenue") == "net_sales"
    assert m("Umsatzerlöse") == "net_sales" and m("Materialaufwand") == "cogs" and m("Rohertrag") == "gross_profit"
    assert m("Personalaufwand") == "personnel" and m("Human resources") == "hr" and m("Chiffre d'affaires") == "net_sales"
    assert m("Research & Development") == "r_and_d" and m("G&A") == "g_and_a" and m("EBIT") == "ebit"
    assert m("Operating profit (EBIT)") == "ebit" and m("Net sales 1") == "net_sales"
    assert m("Gross margin %") is None and m("EBITDA margin") is None and m("Revenue growth") is None
    assert m("Revenue as % of sales") is None and m("Adjusted EBITDA") is None
    assert m("Misc things") is None


def test_an_ambiguous_label_is_not_mapped():
    assert PL.line_candidates("Gross profit (EBITDA)") == ["ebitda", "gross_profit"]
    assert PL.line_of_label("Gross profit (EBITDA)") is None


def test_the_lexicon_has_no_phrase_on_two_lines_and_every_line_has_terms():
    assert set(PL.LEXICON) == {i for i, _l, _g in PL.LINES}
    assert all(len(v) >= 4 for v in PL.LEXICON.values())


def test_bare_sales_is_revenue_or_the_sales_function_by_its_table():
    assert PL.map_rows(["Sales", "Cost of sales", "Gross profit", "R&D", "G&A"])[0] == "net_sales"
    assert PL.map_rows(["Revenue", "Sales", "Marketing", "IT"])[1] == "sales"
    assert PL.map_rows(["Sales", "Marketing", "IT", "HR"])[0] == "sales"
    # a line is read once; a second "Revenue" at the same standing starts another statement, so the
    # EBITDA that follows it belongs to that block and is not read (cg185c: was ["net_sales", None, "ebitda"])
    assert PL.map_rows(["Revenue", "Revenue", "EBITDA"]) == ["net_sales", None, None]
    assert PL.map_rows(["Revenue", "EBITDA", "Revenue"]) == ["net_sales", "ebitda", None]


# ── the tables ────────────────────────────────────────────────────────────────────────────

def test_a_pnl_sheet_gives_the_lines_with_cells_basis_and_unit(S, tmp_path):  # noqa: F811
    S.ingest_file(_wb(tmp_path, "Sorrel model.xlsx", {"P&L": PNL_ROWS}))
    res = _run(S)
    assert [p["id"] for p in res["periods"]] == ["FY2023", "FY2024", "FY2025"]
    assert [p["basis"] for p in res["periods"]] == ["actual", "actual", "budget"]
    ns = _line(res, "net_sales")
    c = ns["cells"]["FY2024"]
    assert c["value"] == 1100 and c["unit"] == "EUR k" and c["basis"] == "actual"
    assert c["cell"] == "P&L!C5" and c["sheet"] == "P&L" and c["doc_id"] == "Sorrel model.xlsx"
    assert c["document"] == "Sorrel model.xlsx" and c["table"].startswith("xt_") and c["char_start"] is not None
    assert ns["cells"]["FY2025"]["basis"] == "budget" and ns["cells"]["FY2025"]["cell"] == "P&L!D5"
    assert _line(res, "cogs")["cells"]["FY2023"]["value"] == -600
    assert [ln["id"] for ln in res["lines"]] == ["net_sales", "cogs", "gross_profit", "ebitda"]
    assert {k: res["left_out"][k] for k in ("partial_periods", "unmapped_rows")} == {"partial_periods": 0, "unmapped_rows": 2}   # the two ratio rows
    assert res["tables"][0]["matched"] == 4 and res["tables"][0]["unmatched"] == 2


def test_a_ratio_row_and_a_percent_of_sales_row_are_not_taken_for_amounts(S, tmp_path):  # noqa: F811
    S.ingest_file(_wb(tmp_path, "Sorrel model.xlsx", {"P&L": PNL_ROWS}))
    res = _run(S)
    assert _line(res, "gross_profit")["cells"]["FY2024"]["value"] == 450
    assert _line(res, "ebitda")["cells"]["FY2024"]["value"] == 120


FUNCS = [["Function costs", "FY2024A", "FY2025A"], ["IT", 50, 55], ["Finance", 30, 33], ["HR", 20, 22],
         ["Sales", 80, 90], ["Marketing", 25, 20], ["R&D", 60, 66], ["G&A", 40, 41]]


def test_a_function_cost_table_fills_those_lines(S, tmp_path):  # noqa: F811
    S.ingest_file(_wb(tmp_path, "Alder costs.xlsx", {"Costs by function": [["EUR m"]] + FUNCS}))
    res = _run(S)
    got = {ln["id"]: ln["cells"]["FY2025"]["value"] for ln in res["lines"]}
    assert got == {"sales": 90, "marketing": 20, "r_and_d": 66, "g_and_a": 41, "it": 55, "finance": 33, "hr": 22}
    assert _line(res, "it")["cells"]["FY2025"]["unit"] == "EUR m"


def test_german_labels_map(S, tmp_path):  # noqa: F811
    rows = [["GuV in TEUR", "2023", "2024"], ["Umsatzerlöse", 900, 950], ["Materialaufwand", -400, -420],
            ["Rohertrag", 500, 530], ["Personalaufwand", -200, -210], ["Abschreibungen", -30, -31],
            ["Jahresüberschuss", 60, 70]]
    S.ingest_file(_wb(tmp_path, "Larch GuV.xlsx", {"GuV": rows}))
    res = _run(S)
    assert [ln["id"] for ln in res["lines"]] == ["net_sales", "cogs", "gross_profit", "personnel", "d_and_a", "net_income"]
    assert _line(res, "net_sales")["cells"]["FY2024"]["unit"] == "EUR k"


def test_quarters_are_left_out_and_counted(S, tmp_path):  # noqa: F811
    rows = [["Line item", "FY2024A", "FY2025A", "Q1 2025", "Q2 2025", "Dec-25"],
            ["Revenue", 100, 120, 28, 30, 11], ["COGS", -60, -70, -17, -18, -6],
            ["Gross profit", 40, 50, 11, 12, 5], ["EBITDA", 10, 14, 3, 3, 1]]
    S.ingest_file(_wb(tmp_path, "Sorrel quarterly.xlsx", {"P&L": rows}))
    res = _run(S)
    assert [p["id"] for p in res["periods"]] == ["FY2024", "FY2025"]
    assert res["left_out"]["partial_periods"] == 3
    assert not any("Q1" in json.dumps(ln) for ln in res["lines"])


def test_negative_numbers_in_parentheses(S, tmp_path):  # noqa: F811
    csv = ("Line item,FY2024A,FY2025A\nRevenue,\"1,000\",\"1,200\"\nCOGS,(600),(700)\nGross profit,400,500\n"
           "EBITDA,(50),120\n")
    S.ingest_file(_csv(tmp_path, "Alder pnl.csv", csv))
    res = _run(S)
    assert _line(res, "cogs")["cells"]["FY2024"]["value"] == -600
    assert _line(res, "ebitda")["cells"]["FY2024"]["value"] == -50
    assert _line(res, "net_sales")["cells"]["FY2025"]["value"] == 1200


def test_one_period_column_or_two_matching_labels_does_not_qualify(S, tmp_path):  # noqa: F811
    S.ingest_file(_wb(tmp_path, "a.xlsx", {"P&L": [["Line", "FY2025A"], ["Revenue", 1], ["COGS", 2],
                                                    ["Gross profit", 3], ["EBITDA", 4]]}))
    S.ingest_file(_wb(tmp_path, "b.xlsx", {"P&L": [["Line", "FY2024A", "FY2025A"], ["Revenue", 1, 2],
                                                    ["EBITDA", 3, 4], ["Staff lunch", 5, 6]]}))
    assert _run(S) is None


def test_a_table_of_the_same_perimeter_in_another_document_gives_also(S, tmp_path):  # noqa: F811
    a = [["Line", "FY2024A", "FY2025A"], ["Revenue", 100, 120], ["COGS", -60, -70], ["Gross profit", 40, 50],
         ["EBITDA", 10, 14]]
    b = [["Line", "FY2024A", "FY2025A"], ["Revenue", 100, 120], ["COGS", -60, -70], ["Gross profit", 40, 50],
         ["EBITDA", 10, 15]]
    S.ingest_file(_wb(tmp_path, "Sorrel model.xlsx", {"P&L": a}))
    S.ingest_file(_wb(tmp_path, "Sorrel board pack.xlsx", {"P&L": b}))
    keys = [{"doc_id": "Sorrel board pack.xlsx", "name": "Sorrel board pack.xlsx", "priority": 0}]
    res = _run(S, keys=keys)
    c = _line(res, "ebitda")["cells"]["FY2025"]
    assert c["value"] == 15 and c["doc_id"] == "Sorrel board pack.xlsx"          # the key document first
    assert [x["value"] for x in c["also"]] == [14] and c["also"][0]["doc_id"] == "Sorrel model.xlsx"
    assert c["also"][0]["cell"] == "P&L!C5"
    assert "also" not in _line(res, "ebitda")["cells"]["FY2024"]               # the same value: no also
    assert "also" not in _line(res, "net_sales")["cells"]["FY2025"]
    assert len(res["tables"]) == 2


def test_a_table_of_another_perimeter_is_never_an_alternative(S, tmp_path):  # noqa: F811
    a = [["Line", "FY2024A", "FY2025A"], ["Revenue", 100, 120], ["COGS", -60, -70], ["Gross profit", 40, 50],
         ["EBITDA", 10, 14]]
    b = [["Line", "FY2024A", "FY2025A"], ["Revenue", 100, 125], ["COGS", -60, -70], ["Gross profit", 40, 55],
         ["EBITDA", 10, 14]]
    S.ingest_file(_wb(tmp_path, "Sorrel model.xlsx", {"P&L": a}))
    S.ingest_file(_wb(tmp_path, "Sorrel board pack.xlsx", {"P&L": b}))
    res = _run(S)
    assert all("also" not in c for ln in res["lines"] for c in ln["cells"].values() if c)
    assert res["spine"]["candidates"] == 1 and res["left_out"]["other_perimeters"] == 1


def test_a_group_table_ranks_below_an_unmarked_one_and_carries_its_scope(S, tmp_path):  # noqa: F811
    rows = [["Line", "FY2024A", "FY2025A"], ["Revenue", 500, 600], ["COGS", -300, -350], ["Gross profit", 200, 250],
            ["EBITDA", 50, 70]]
    other = [["Line", "FY2024A", "FY2025A"], ["Revenue", 100, 120], ["COGS", -60, -70], ["Gross profit", 40, 50],
             ["EBITDA", 10, 14]]
    S.ingest_file(_wb(tmp_path, "a.xlsx", {"Consolidated P&L": rows}))
    res = _run(S)
    assert _line(res, "net_sales")["cells"]["FY2025"]["scope"] == "group"       # alone: used, scope carried
    S.ingest_file(_wb(tmp_path, "b.xlsx", {"P&L": other}))
    res = _run(S)
    c = _line(res, "net_sales")["cells"]["FY2025"]
    assert c["value"] == 120 and c["scope"] is None and "also" not in c         # a tie of perimeters goes to rank


def test_actual_before_budget_for_the_same_year_and_the_other_stays_reachable(S, tmp_path):  # noqa: F811
    rows = [["Line", "Actual 2025", "Budget 2025", "Actual 2024"], ["Revenue", 120, 130, 100],
            ["COGS", -70, -75, -60], ["Gross profit", 50, 55, 40], ["EBITDA", 14, 16, 10]]
    S.ingest_file(_wb(tmp_path, "Sorrel model.xlsx", {"P&L": rows}))
    res = _run(S)
    assert [p["id"] for p in res["periods"]] == ["FY2024", "FY2025"]
    c = _line(res, "net_sales")["cells"]["FY2025"]
    assert c["value"] == 120 and c["basis"] == "actual"
    assert [(x["value"], x["basis"]) for x in c["also"]] == [(130, "budget")]


def test_yoy_values_and_the_cases_with_none(S, tmp_path):  # noqa: F811
    rows = [["Line", "FY2023A", "FY2024A", "FY2025A", "FY2026B"], ["Revenue", 100, 110, 99, 120],
            ["COGS", -60, -66, -60, -70], ["Gross profit", 40, 44, 39, 50], ["EBITDA", 0, 10, None, 20]]
    S.ingest_file(_wb(tmp_path, "Sorrel model.xlsx", {"P&L": rows}))
    res = _run(S)
    ns = _line(res, "net_sales")
    assert ns["yoy"] == {"FY2023": None, "FY2024": 0.1, "FY2025": -0.1, "FY2026": pytest.approx(0.212121)}
    assert ns["yoy_basis"] == {"FY2026": "budget vs actual"}                      # labelled, not hidden
    assert ns["yoy_computed"] is True
    eb = _line(res, "ebitda")
    assert eb["yoy"]["FY2024"] is None                       # the base is 0
    assert eb["yoy"]["FY2025"] is None and eb["cells"]["FY2025"] is None
    assert _line(res, "cogs")["yoy"]["FY2024"] == pytest.approx(0.1)      # cg187: a cost of 60 -> 66 grew 10%


# ── the Overview page ─────────────────────────────────────────────────────────────────────

MODEL = "Larch financial model.xlsx"
LARCH_ROWS = [["Larch income statement"], ["EUR k"], [], ["Line item", "FY2023A", "FY2024A", "FY2025A"],
              ["Net sales", 7351, 8100, 8800], ["Cost of goods sold", -4400, -4800, -5100],
              ["Gross profit", 2951, 3300, 3700], ["IT", 150, 160, 170], ["EBITDA", 900, 1100, 1300]]


def _with_workbook(S, tmp_path):  # noqa: F811
    _on(S)
    _deal(S)
    S.ingest_file(_wb(tmp_path, MODEL, {"P&L": LARCH_ROWS}))


def test_the_overview_serves_the_pnl_when_a_workbook_has_one(S, tmp_path):  # noqa: F811
    _with_workbook(S, tmp_path)
    fake = Fake()
    ov = BD.build(S, caller=fake)
    fin = ov["financials"]
    assert fin["periods"] == ["FY2023", "FY2024", "FY2025"]
    rows = {m["line"]: m for m in fin["metrics"] if m["from"] == "table"}
    assert list(rows) == ["net_sales", "cogs", "gross_profit", "it", "ebitda"]
    c = rows["net_sales"]["cells"]["FY2023"]
    assert c["value"] == "7351" and c["unit"] == "EUR k" and c["source"]["where"] == "P&L!B5"
    assert c["source"]["document"] == MODEL and c["slot"] == "pnl|net_sales|FY2023"
    assert rows["net_sales"]["yoy"]["FY2024"] == pytest.approx(0.101891, abs=1e-5)
    assert rows["net_sales"]["group"] == "revenue" and rows["it"]["group"] == "opex"
    # the passage metrics fill only the lines the tables did not give: revenue and EBITDA are in the tables
    assert not [m for m in fin["metrics"] if m["from"] == "passage" and m.get("line") in ("net_sales", "ebitda")]
    assert fin["pnl"]["tables"][0]["document"] == MODEL and fin["pnl"]["unmapped_rows"] == 0
    assert any(b["key"] == "financials" for t in ov["page"]["tabs"] for b in t["blocks"] if b.get("key"))


def test_a_project_without_such_a_workbook_serves_todays_metrics_unchanged(S):  # noqa: F811
    _on(S)
    _deal(S)
    ov = BD.build(S, caller=Fake())
    fin = ov["financials"]
    assert fin is None or ("pnl" not in fin and "columns" not in fin
                           and all("from" not in m and "group" not in m for m in fin["metrics"]))
    # the same bytes as the passage-only builder gives
    from canongraph.overview import page as PG
    assert fin == PG.financials(ov["tables"].get("t_financials") or [], None, ov["facts"])     # cg242: or the quoted revenue and result, labelled as such


def test_a_correction_applies_to_a_pnl_cell(S, tmp_path):  # noqa: F811
    from canongraph.overview import personal as PS
    _with_workbook(S, tmp_path)
    base = BD.collect(S, Fake())
    cid = "pnl:net_sales:FY2024"
    assert cid in base["cells"] and base["cells"][cid]["slot"] == "pnl|net_sales|FY2024"
    PS.correct(S, cid, "8200", "per the CFO", index=base["cells"])
    ov = BD.present(S, base)
    got = next(m for m in ov["financials"]["metrics"] if m["line"] == "net_sales")["cells"]["FY2024"]
    assert got["value"] == "8200" and got["corrected"]["original"]["value"] == "8100"


def _stored_text(S):
    s = S._store()
    base = os.path.join(os.path.dirname(os.path.abspath(s.db_path)), "derived")
    out = []
    for root, _d, files in os.walk(base):
        for f in files:
            with open(os.path.join(root, f), errors="replace") as fh:
                out.append(fh.read())
    return "\n".join(out)


def test_after_redacting_the_workbook_no_cell_of_it_remains(S, tmp_path):  # noqa: F811
    _with_workbook(S, tmp_path)
    assert V.build_now(S, Fake())
    assert "7351" in _stored_text(S)                                       # the saved base holds the P&L
    assert V.saved(S)["pnl"]["periods"]
    S.forget_document(MODEL)
    assert V.saved(S) is None and "7351" not in _stored_text(S)           # drops with everything derived
    assert V.build_now(S, Fake())                                         # the rebuild
    base = V.saved(S)
    assert base["pnl"] is None
    assert "7351" not in json.dumps(base) and MODEL not in json.dumps(base["sec"]["financials"])
    ov = BD.present(S, base)
    assert "7351" not in json.dumps(ov) and "pnl:" not in json.dumps(ov["financials"])
    assert "7351" not in _stored_text(S)


def test_the_pnl_is_in_the_build_and_never_computed_by_a_read(S, tmp_path, monkeypatch):  # noqa: F811
    _with_workbook(S, tmp_path)
    assert V.build_now(S, Fake())

    def boom(*a, **k):
        raise AssertionError("the P&L was read on a GET")
    monkeypatch.setattr(PL, "pnl", boom)
    ov = V.read(S)
    assert [m["line"] for m in ov["financials"]["metrics"] if m["from"] == "table"][0] == "net_sales"


def test_deterministic_two_runs_equal_bytes(S, tmp_path):  # noqa: F811
    _with_workbook(S, tmp_path)
    S.ingest_file(_wb(tmp_path, "Larch board pack.xlsx", {"P&L": LARCH_ROWS[3:5] + [["COGS", 1, 2, 3], ["EBITDA", 4, 5, 6]]}))
    a = json.dumps(_run(S), sort_keys=True)
    b = json.dumps(_run(S), sort_keys=True)
    assert a == b and a != "null"


# ── cg185b: one statement is the spine ────────────────────────────────────────────────────

def _stm(rev25, ebitda=14, extra=(), unit="EUR k", title="Income statement"):
    rows = [[title], [unit], [], ["Line", "FY2024A", "FY2025A"], ["Revenue", rev25 - 20, rev25],
            ["COGS", -60, -70], ["Gross profit", 40, rev25 - 70], ["EBITDA", 10, ebitda]]
    return rows + [list(r) for r in extra]


def _two_perimeters(S, tmp_path):  # noqa: F811
    """X (net sales 120): two documents. Y (net sales 600): one document, a segment P&L with more lines."""
    S.ingest_file(_wb(tmp_path, "Larch model.xlsx", {"P&L": _stm(120)}))
    S.ingest_file(_wb(tmp_path, "Larch board pack.xlsx", {"P&L": _stm(120, 15)}))
    S.ingest_file(_wb(tmp_path, "Larch segment.xlsx", {"P&L": _stm(600, 90, extra=[["IT", 5, 6], ["HR", 7, 8],
                                                                              ["Marketing", 9, 9]])}))


def _facts(value, unit="EUR k", year=2025):
    return [{"value": value, "unit": unit, "year": year, "fid": "f_rev", "document": "Larch IM.pdf"}]


def _docs(res):
    return {c["doc_id"] for ln in res["lines"] for c in ln["cells"].values() if c}


def test_the_stated_revenue_anchors_the_spine_and_no_cell_comes_from_the_other_perimeter(S, tmp_path):  # noqa: F811
    _two_perimeters(S, tmp_path)
    res = PL.pnl(F.store_of(S), None, today_year=TY, facts=_facts(600))
    assert res["spine"]["doc_id"] == "Larch segment.xlsx" and res["spine"]["how"] == "anchor"
    assert res["spine"]["anchor"] == {"matched": True, "fact": "f_rev", "period": "FY2025", "document": "Larch IM.pdf"}
    assert _docs(res) == {"Larch segment.xlsx"} and res["spine"]["candidates"] == 2
    assert res["left_out"]["other_perimeters"] == 2 and res["spine"]["statement"] is True
    # a unit unknown on either side is no anchor
    res = PL.pnl(F.store_of(S), None, today_year=TY, facts=_facts(600, unit=None))
    assert res["spine"]["how"] == "consensus" and "anchor" not in res["spine"]
    res = PL.pnl(F.store_of(S), None, today_year=TY, facts=_facts(5000))        # matches nothing
    assert res["spine"]["how"] == "consensus"


def test_without_a_fact_the_perimeter_held_by_more_documents_wins_not_the_biggest_table(S, tmp_path):  # noqa: F811
    _two_perimeters(S, tmp_path)
    res = _run(S)
    assert res["spine"]["how"] == "consensus" and res["spine"]["consensus"] == {"documents": 2, "of": 3}
    assert _docs(res) <= {"Larch model.xlsx", "Larch board pack.xlsx"}
    assert _line(res, "net_sales")["cells"]["FY2025"]["value"] == 120          # not the segment's 600
    assert sorted(res["stats"]["groups"]) == [1, 2]
    keys = [{"doc_id": "Larch board pack.xlsx", "name": "Larch board pack.xlsx", "priority": 0}]
    assert _run(S, keys=keys)["spine"]["doc_id"] == "Larch board pack.xlsx"   # within the group: key document


def test_function_costs_come_from_the_same_documents_cost_sheet_and_are_marked(S, tmp_path):  # noqa: F811
    S.ingest_file(_wb(tmp_path, "Larch model.xlsx", {"P&L": _stm(120), "Costs": [
        ["EUR k"], ["Costs by function", "FY2024A", "FY2025A"], ["IT", 50, 55], ["Finance", 30, 33], ["HR", 20, 22],
        ["Marketing", 25, 20]]}))
    res = _run(S)
    assert res["spine"]["sheet"] == "P&L"
    it = _line(res, "it")["cells"]["FY2025"]
    assert it["value"] == 55 and it["filled_from_other_table"] is True and it["sheet"] == "Costs"
    assert it["cell"] == "Costs!C3" and "filled_from_other_table" not in _line(res, "net_sales")["cells"]["FY2025"]
    assert res["left_out"]["filled_cells"] == 8 and {t["role"] for t in res["tables"]} == {"spine", "filled"}


def test_a_table_with_a_different_net_sales_never_fills_a_line(S, tmp_path):  # noqa: F811
    S.ingest_file(_wb(tmp_path, "Larch model.xlsx", {"P&L": _stm(120)}))
    S.ingest_file(_wb(tmp_path, "Larch other entity.xlsx", {"P&L": [
        ["Line", "FY2024A", "FY2025A"], ["Revenue", 11, 12], ["IT", 1, 2], ["HR", 3, 4], ["Marketing", 5, 6]]}))
    res = _run(S)
    assert _line(res, "it") is None and _line(res, "marketing") is None
    assert all(not c.get("filled_from_other_table") for ln in res["lines"] for c in ln["cells"].values() if c)


def test_a_cost_table_in_a_currency_that_differs_does_not_fill(S, tmp_path):  # noqa: F811
    S.ingest_file(_wb(tmp_path, "Larch model.xlsx", {"P&L": _stm(120)}))
    S.ingest_file(_wb(tmp_path, "Larch costs.xlsx", {"Costs": [["USD m"], ["Costs", "FY2024A", "FY2025A"],
                                                                  ["IT", 5, 6], ["HR", 3, 4], ["Marketing", 5, 6]]}))
    assert _line(_run(S), "it") is None


def test_the_persons_choice_wins_and_survives_a_rebuild_and_null_clears_it(S, tmp_path):  # noqa: F811
    from canongraph.overview import personal as PS
    _on(S)
    _two_perimeters(S, tmp_path)
    assert V.build_now(S, Fake())
    assert V.saved(S)["pnl"]["spine"]["how"] == "consensus"
    names = {(x["doc_id"], x["sheet"]) for x in V.saved(S)["pnl"]["statements"]}
    assert ("Larch segment.xlsx", "P&L") in names and len(names) == 3
    PS.set_pnl_source(S, "Larch segment.xlsx", "P&L")
    assert V.build_now(S, Fake())                                                # a rebuild follows
    sp = V.saved(S)["pnl"]["spine"]
    assert sp["doc_id"] == "Larch segment.xlsx" and sp["how"] == "choice"
    fin = BD.present(S, V.saved(S))["financials"]
    assert fin["pnl"]["spine"]["doc_id"] == "Larch segment.xlsx"
    assert [s["chosen"] for s in fin["pnl"]["statements"] if s["doc_id"] == "Larch segment.xlsx"] == [True]
    assert V.build_now(S, Fake()) and V.saved(S)["pnl"]["spine"]["how"] == "choice"     # survives
    PS.set_pnl_source(S, None)
    assert PS.pnl_source(S._store()) is None
    assert V.build_now(S, Fake()) and V.saved(S)["pnl"]["spine"]["how"] == "consensus"
    PS.set_pnl_source(S, "Larch model.xlsx", None)                               # a choice of a whole document
    assert PS.pnl_source(S._store()) == {"doc_id": "Larch model.xlsx", "sheet": None}


def test_the_choice_is_dropped_when_its_document_is_redacted(S, tmp_path):  # noqa: F811
    from canongraph.overview import personal as PS
    _on(S)
    _two_perimeters(S, tmp_path)
    PS.set_pnl_source(S, "Larch segment.xlsx", "P&L")
    assert PS.pnl_source(S._store())
    S.forget_document("Larch segment.xlsx")
    assert PS.pnl_source(S._store()) is None
    rows = S._store().query("SELECT payload FROM event_log WHERE kind = ?", ("overview_fact",))
    assert not any("Larch segment.xlsx" in r["payload"] for r in rows)
    assert V.build_now(S, Fake()) and V.saved(S)["pnl"]["spine"]["how"] == "consensus"


def test_a_choice_of_a_document_that_does_not_exist_is_not_followed(S, tmp_path):  # noqa: F811
    _two_perimeters(S, tmp_path)
    res = PL.pnl(F.store_of(S), None, today_year=TY, choice={"doc_id": "gone.xlsx", "sheet": None})
    assert res["spine"]["how"] == "consensus"


def test_older_versions_are_never_the_spine_or_an_alternative(S, tmp_path):  # noqa: F811
    _two_perimeters(S, tmp_path)
    res = PL.pnl(F.store_of(S), None, today_year=TY, older_docs=["Larch model.xlsx", "Larch board pack.xlsx"])
    assert res["spine"]["doc_id"] == "Larch segment.xlsx" and res["spine"]["candidates"] == 0


def test_the_pnl_is_shown_with_reading_off_and_nothing_model_made_is(S, tmp_path):  # noqa: F811
    _deal(S)                                                       # Reading stays off
    S.ingest_file(_wb(tmp_path, MODEL, {"P&L": LARCH_ROWS}))
    ov = BD.build(S, caller=Fake())
    assert ov["needs_reading"] and not ov["tiles"] and not ov["technology"]
    fin = ov["financials"]
    assert fin and [m["line"] for m in fin["metrics"]][0] == "net_sales"
    assert all(m["from"] == "table" for m in fin["metrics"])


def test_a_corrected_cell_leaves_no_yoy_worked_from_the_old_value(S, tmp_path):  # noqa: F811
    from canongraph.overview import personal as PS
    _with_workbook(S, tmp_path)
    base = BD.collect(S, Fake())
    ns = lambda ov: next(m for m in ov["financials"]["metrics"] if m["line"] == "net_sales")  # noqa: E731
    assert ns(BD.present(S, base))["yoy"]["FY2024"] is not None
    PS.correct(S, "pnl:net_sales:FY2024", "9000", None, index=base["cells"])
    m = ns(BD.present(S, base))
    assert m["yoy"]["FY2024"] is None and m["yoy"]["FY2025"] is None and m["yoy"]["FY2023"] is None
    assert next(x for x in BD.present(S, base)["financials"]["metrics"] if x["line"] == "cogs")["yoy"]["FY2025"] is not None


def test_ltm_columns_get_no_yoy_and_a_gap_year_gets_none(S, tmp_path):  # noqa: F811
    rows = [["Line", "FY2023A", "FY2025A", "LTM Mar-26"], ["Revenue", 100, 120, 130], ["COGS", -60, -70, -75],
            ["Gross profit", 40, 50, 55], ["EBITDA", 10, 14, 16]]
    S.ingest_file(_wb(tmp_path, "Larch model.xlsx", {"P&L": rows}))
    res = _run(S)
    assert [p["id"] for p in res["periods"]] == ["FY2023", "FY2025", "LTM Mar-26"]
    assert set(_line(res, "net_sales")["yoy"].values()) == {None}


def test_no_statement_falls_back_to_the_best_table_and_says_so(S, tmp_path):  # noqa: F811
    rows = [["Costs", "FY2024A", "FY2025A"], ["IT", 5, 6], ["HR", 3, 4], ["Marketing", 5, 6], ["Finance", 1, 2]]
    S.ingest_file(_wb(tmp_path, "Larch costs.xlsx", {"Costs": rows}))
    res = _run(S)
    assert res["spine"]["statement"] is False and res["spine"]["how"] == "rank"
    assert _line(res, "it")["cells"]["FY2025"]["value"] == 6


def test_the_route_sets_and_clears_the_choice(S, tmp_path):  # noqa: F811
    from starlette.testclient import TestClient
    from canongraph.overview import personal as PS
    _on(S)
    _two_perimeters(S, tmp_path)
    assert V.build_now(S, Fake())                     # cg187: a choice is one of the built P&L's statements
    c = TestClient(S.build_rest_app())
    r = c.post("/v1/overview/pnl-source", json={"doc_id": "Larch segment.xlsx", "sheet": "P&L"})
    assert r.status_code == 200 and PS.pnl_source(S._store()) == {"doc_id": "Larch segment.xlsx", "sheet": "P&L"}
    V.join(S)
    assert c.post("/v1/overview/pnl-source", json={"doc_id": None}).status_code == 200
    assert PS.pnl_source(S._store()) is None
    V.join(S)


# ── cg185c: the rules the orchestrator wrote by hand ──────────────────────────────────────

def test_a_sheet_that_repeats_a_result_line_is_read_only_down_to_the_repeat():
    labels = ["Net sales", "COGS", "Gross profit", "Net sales", "COGS", "EBITDA"]
    # the second "Net sales" (same standing) starts another statement: nothing from it is read, EBITDA
    # included (the earlier test expected a lone EBITDA after a repeated "Revenue" to stand; it is in the
    # second block, so it no longer does)
    assert PL.map_rows(labels, [1] * 6) == ["net_sales", "cogs", "gross_profit", None, None, None]
    assert PL.map_rows(["Revenue", "Revenue", "EBITDA"]) == ["net_sales", None, None]


def test_two_segment_blocks_with_no_total_only_block_one_is_read(S, tmp_path):  # noqa: F811
    rows = [["EUR k"], ["Line", "FY2024A", "FY2025A"],
            ["Revenue", 60, 70], ["COGS", -30, -35], ["Gross profit", 30, 35],
            ["Revenue", 40, 50], ["COGS", -20, -25], ["Gross profit", 20, 25], ["EBITDA", 9, 11]]
    S.ingest_file(_wb(tmp_path, "Sorrel segments.xlsx", {"P&L": rows}))
    res = _run(S)
    assert _line(res, "net_sales")["cells"]["FY2025"]["value"] == 70
    assert _line(res, "gross_profit")["cells"]["FY2025"]["value"] == 35
    assert _line(res, "ebitda") is None                 # a line only block two has is not taken from it


def test_an_actual_block_above_a_budget_block_reads_the_actual_one(S, tmp_path):  # noqa: F811
    rows = [["EUR k"], ["Line", "FY2024A", "FY2025A"], ["Actual"],
            ["Revenue", 100, 120], ["COGS", -60, -70], ["Gross profit", 40, 50], ["EBITDA", 10, 14],
            ["Budget"], ["Revenue", 105, 130], ["COGS", -62, -75], ["Gross profit", 43, 55], ["EBITDA", 12, 17]]
    S.ingest_file(_wb(tmp_path, "Larch model.xlsx", {"P&L": rows}))
    res = _run(S)
    assert _line(res, "net_sales")["cells"]["FY2025"]["value"] == 120
    assert _line(res, "ebitda")["cells"]["FY2025"]["value"] == 14


def test_a_cost_under_two_functions_is_unmapped_and_the_rest_of_the_statement_stays(S, tmp_path):  # noqa: F811
    rows = [["EUR k"], ["Line", "FY2024A", "FY2025A"], ["Revenue", 100, 120], ["COGS", -60, -70],
            ["Personnel costs", -10, -11], ["Gross profit", 40, 50], ["G&A", -8, -9],
            ["Personnel costs", -5, -6], ["EBITDA", 10, 14]]
    S.ingest_file(_wb(tmp_path, "Larch model.xlsx", {"P&L": rows}))
    res = _run(S)
    assert _line(res, "personnel") is None
    assert [ln["id"] for ln in res["lines"]] == ["net_sales", "cogs", "gross_profit", "g_and_a", "ebitda"]


def test_a_total_block_last_is_the_statement_and_there_is_no_second_block(S, tmp_path):  # noqa: F811
    rows = [["EUR k"], ["Line", "FY2024A", "FY2025A"],
            ["Net sales", 60, 70], ["Net sales", 40, 50], ["Total net sales", 100, 120],
            ["COGS", -60, -70], ["Gross profit", 40, 50], ["EBITDA", 10, 14]]
    S.ingest_file(_wb(tmp_path, "Larch model.xlsx", {"P&L": rows}))
    res = _run(S)
    assert _line(res, "net_sales")["cells"]["FY2025"]["value"] == 120
    assert _line(res, "ebitda")["cells"]["FY2025"]["value"] == 14 and _line(res, "cogs")["cells"]["FY2025"]["value"] == -70


def test_the_filler_policy_same_document_same_perimeter_never_unknown_scope(S, tmp_path):  # noqa: F811
    S.ingest_file(_wb(tmp_path, "Larch model.xlsx", {"P&L": _stm(120), "Costs": [
        ["EUR k"], ["Costs", "FY2024A", "FY2025A"], ["IT", 50, 55], ["Finance", 30, 33], ["HR", 20, 22]]}))
    # another document of the same perimeter: it states the same net sales
    S.ingest_file(_wb(tmp_path, "Larch board pack.xlsx", {"Sales": [
        ["EUR k"], ["Line", "FY2024A", "FY2025A"], ["Revenue", 100, 120], ["Marketing", 25, 20],
        ["R&D", 60, 66], ["Sales", 80, 90]]}))
    # another document that states no net sales: the scope is unknown
    S.ingest_file(_wb(tmp_path, "Larch group costs.xlsx", {"Costs": [
        ["EUR k"], ["Costs", "FY2024A", "FY2025A"], ["IT", 500, 550], ["Finance", 300, 330], ["HR", 200, 220],
        ["Procurement", 5, 6], ["Cost of goods sold", -1, -2], ["Personnel costs", -7, -8]]}))
    res = _run(S)
    it = _line(res, "it")["cells"]["FY2025"]
    assert it["value"] == 55 and it["fill"] == "same_document"           # not the unknown table's 550
    mk = _line(res, "marketing")["cells"]["FY2025"]
    assert mk["value"] == 20 and mk["fill"] == "same_perimeter" and mk["doc_id"] == "Larch board pack.xlsx"
    assert _line(res, "personnel") is None and _line(res, "cogs")["cells"]["FY2025"]["value"] == -70
    assert res["left_out"]["unconfirmed_lines"] == ["personnel"]
    assert all(c["doc_id"] != "Larch group costs.xlsx" for ln in res["lines"] for c in ln["cells"].values() if c)


def test_cost_of_sales_is_worked_out_from_net_sales_and_gross_profit(S, tmp_path):  # noqa: F811
    rows = [["EUR k"], ["Line", "FY2024A", "FY2025A"], ["Revenue", 100, 120], ["Gross profit", 40, 50],
            ["G&A", -8, -9], ["EBITDA", 10, 14]]
    S.ingest_file(_wb(tmp_path, "Larch model.xlsx", {"P&L": rows}))
    res = _run(S)
    c = _line(res, "cogs")["cells"]["FY2025"]
    assert c["value"] == -70 and c["computed"] is True and c["computed_from"] == ["net_sales", "gross_profit"]
    assert c["unit"] == "EUR k" and c["computed_cells"] == ["P&L!C3", "P&L!C4"]       # cites both cells
    assert [ln["id"] for ln in res["lines"]][:3] == ["net_sales", "cogs", "gross_profit"]
    # the statement writes its costs positive: so does the worked-out line
    rows = [["EUR k"], ["Line", "FY2024A", "FY2025A"], ["Revenue", 100, 120], ["Gross profit", 40, 50],
            ["G&A", 8, 9], ["EBITDA", 10, 14]]
    S.ingest_file(_wb(tmp_path, "Alder model.xlsx", {"P&L": rows}))
    res = PL.pnl(F.store_of(S), [{"doc_id": "Alder model.xlsx", "name": "Alder model.xlsx", "priority": 0}], today_year=TY)
    assert _line(res, "cogs")["cells"]["FY2025"]["value"] == 70


def test_cost_of_sales_is_not_worked_out_when_the_statement_has_a_row_or_a_side_is_missing(S, tmp_path):  # noqa: F811
    S.ingest_file(_wb(tmp_path, "Larch model.xlsx", {"P&L": _stm(120)}))
    assert "computed" not in _line(_run(S), "cogs")["cells"]["FY2025"]            # the row is read as written
    rows = [["EUR k"], ["Line", "FY2024A", "FY2025A"], ["Revenue", 77, 99], ["G&A", -8, -9], ["IT", -3, -4],
            ["EBITDA", 10, 14]]
    S.ingest_file(_wb(tmp_path, "Sorrel model.xlsx", {"P&L": rows}))
    res = PL.pnl(F.store_of(S), [{"doc_id": "Sorrel model.xlsx", "name": "x", "priority": 0}], today_year=TY)
    assert res["spine"]["doc_id"] == "Sorrel model.xlsx" and _line(res, "cogs") is None


def test_function_costs_of_unknown_scope_are_given_apart_and_never_in_the_statement(S, tmp_path):  # noqa: F811
    S.ingest_file(_wb(tmp_path, "Larch model.xlsx", {"P&L": _stm(120)}))
    S.ingest_file(_wb(tmp_path, "Larch group costs.xlsx", {"Costs": [
        ["EUR k"], ["Costs", "FY2024A", "FY2025A"], ["IT", 500, 550], ["Finance", 300, 330], ["HR", 200, 220],
        ["Procurement", 5, 6]]}))
    S.ingest_file(_wb(tmp_path, "Larch usd costs.xlsx", {"Costs": [
        ["USD k"], ["Costs", "FY2024A", "FY2025A"], ["Marketing", 1, 2], ["R&D", 3, 4], ["G&A", 5, 6]]}))
    res = _run(S)
    assert _line(res, "it") is None and _line(res, "finance") is None            # not in the statement
    oc = {r["id"]: r for r in res["other_costs"]}
    assert set(oc) == {"it", "finance", "hr"}                                    # same currency only
    assert oc["it"]["cells"]["FY2025"]["value"] == 550 and oc["it"]["cells"]["FY2025"]["unit"] == "EUR k"
    assert oc["it"]["cells"]["FY2025"]["cell"] == "Costs!C3"
    assert oc["it"]["source"] == {"document": "Larch group costs.xlsx", "doc_id": "Larch group costs.xlsx", "sheet": "Costs"}
    assert oc["it"]["yoy"]["FY2025"] == pytest.approx(0.1)
    assert {"it", "finance", "hr"} <= set(res["left_out"]["unconfirmed_lines"]) - set()


def test_the_page_serves_other_costs_apart_from_the_pnl_metrics(S, tmp_path):  # noqa: F811
    _on(S)
    _deal(S)
    S.ingest_file(_wb(tmp_path, MODEL, {"P&L": LARCH_ROWS}))
    S.ingest_file(_wb(tmp_path, "Larch group costs.xlsx", {"Costs": [
        ["EUR k"], ["Costs", "FY2023A", "FY2024A", "FY2025A"], ["Finance", 300, 310, 330], ["HR", 200, 210, 220],
        ["Marketing", 1, 2, 3]]}))
    fin = BD.build(S, caller=Fake())["financials"]
    assert "finance" not in {m["line"] for m in fin["metrics"]}
    rows = {m["line"]: m for m in fin["other_costs"]["metrics"]}
    assert set(rows) == {"finance", "hr", "marketing"}
    f = rows["finance"]["cells"]["FY2025"]
    assert f["value"] == "330" and f["slot"] == "pnlx|finance|FY2025" and f["source"]["where"] == "Costs!D3"
    assert rows["finance"]["source"]["document"] == "Larch group costs.xlsx"
    assert fin["pnl"]["tables"] and all("group costs" not in t["document"] for t in fin["pnl"]["tables"])
