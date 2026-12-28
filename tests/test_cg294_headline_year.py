"""cg294 item 3 - the headline's revenue and EBITDA are of ONE year: the latest actual year in which revenue is
stated; EBITDA of that same year with its sign, or "not stated"; a forecast only when there is no actual year.
Invented data (Hawthorn Enrollment Systems LLC)."""
from canongraph.overview import page as PG
from canongraph.overview import summary_table as ST


def _cell(v, doc="d1", forecast=False, not_stated=False):
    c = {"value": v, "unit": "USD", "document": "HES Financial Summary.docx", "doc_id": doc, "quote": f"row {v}"}
    if forecast:
        c["forecast"] = True
    if not_stated:
        c["not_stated"] = True
    return c


def _pnl(rows, forecast_years=(), ebitda_line=True):
    """rows: {year: (revenue, ebitda | None | 'TBD')}"""
    years = sorted(rows)
    periods = [{"id": f"FY{y}", "label": f"FY{y}", "year": y, "part": "FY",
                "basis": "forecast" if y in forecast_years else "actual", "unit": "USD"} for y in years]
    rev = {f"FY{y}": _cell(rows[y][0], forecast=y in forecast_years) for y in years}
    eb = {}
    for y in years:
        v = rows[y][1]
        eb[f"FY{y}"] = None if v is None else (_cell(0, not_stated=True) if v == "TBD" else _cell(v, forecast=y in forecast_years))
    lines = [{"id": "net_sales", "label": "Net sales", "group": "revenue", "cells": rev, "yoy": {}}]
    if ebitda_line:
        lines.append({"id": "ebitda", "label": "EBITDA", "group": "profit", "cells": eb, "yoy": {}})
    return {"periods": periods, "lines": lines, "spine": {"doc_id": "d1", "document": "HES Financial Summary.docx"}}


def _tiles(pnl, facts=None):
    return {t["key"]: t["fact"] for t in PG.tiles(facts or {}, {}, True, None, pnl)}


def test_revenue_and_ebitda_of_the_last_actual_year_not_the_forecast():
    t = _tiles(_pnl({2024: (412300, -61500), 2025: (538700, -118200), 2026: (2150000, 410000)}, forecast_years=(2026,)))
    assert t["revenue"]["period"] == "FY2025" and t["revenue"]["value"] == "538,700"
    assert t["ebitda"]["period"] == "FY2025" and t["ebitda"]["value"] == "-118,200"      # a loss stays negative
    assert not t["revenue"].get("forecast") and not t["ebitda"].get("forecast")


def test_the_last_complete_actual_year_comes_before_a_later_year_without_its_ebitda():
    # the extension year states revenue but its EBITDA is "to be determined": the headline is the last year
    # that states both, never one year's revenue beside "not stated" when a complete year exists
    t = _tiles(_pnl({2025: (538700, -118200), 2026: (601400, "TBD"), 2027: (2150000, 410000)}, forecast_years=(2027,)))
    assert t["revenue"]["period"] == "FY2025" and t["revenue"]["value"] == "538,700"
    assert t["ebitda"]["period"] == "FY2025" and t["ebitda"]["value"] == "-118,200"


def test_ebitda_not_stated_in_any_actual_year_is_said_so_never_another_years_number():
    t = _tiles(_pnl({2025: (538700, None), 2026: (601400, "TBD"), 2027: (2150000, 410000)}, forecast_years=(2027,)))
    assert t["revenue"]["period"] == "FY2026" and t["revenue"]["value"] == "601,400"
    assert t["ebitda"]["period"] == "FY2026" and t["ebitda"]["value"] == "not stated"


def test_ebitda_missing_in_that_year_or_no_such_line_is_not_stated():
    t = _tiles(_pnl({2025: (538700, None), 2026: (601400, 5)}, forecast_years=(2026,)))
    assert t["revenue"]["period"] == "FY2025" and t["ebitda"]["value"] == "not stated" and t["ebitda"]["period"] == "FY2025"
    t = _tiles(_pnl({2025: (538700, 1)}, ebitda_line=False))
    assert t["ebitda"]["value"] == "not stated"


def test_only_forecast_years_both_tiles_are_the_same_forecast_year_and_say_forecast():
    t = _tiles(_pnl({2026: (601400, 1000), 2027: (2150000, 410000)}, forecast_years=(2026, 2027)))
    assert t["revenue"]["period"] == t["ebitda"]["period"] == "FY2027"
    assert t["revenue"]["forecast"] and t["ebitda"]["forecast"]


def test_the_summary_table_reader_gives_the_same_headline(monkeypatch):
    text = ("Hawthorn Enrollment Systems LLC summary\nYear Revenue Gross Profit EBITDA\n"
            "2024 $ 412,300 $188,900 (-$61,500)\n2025 $ 538,700 $247,100 (-$118,200)\n"
            "2026* $601,400* $265,800* TBD\n2027 Forecast $ 2,150,000 $1,290,000 $ 410,000\n*Extension\n")
    monkeypatch.setattr(ST, "_candidates", lambda *a, **k: [("d1", "HES Financial Summary.pdf", text)])
    pn = ST.read(None, [{"doc_id": "d1"}])
    assert pn is not None
    t = _tiles(pn)
    # the extension year's EBITDA is "TBD": the headline is the last year that states both
    assert t["revenue"]["period"] == "FY2025" and t["ebitda"]["period"] == "FY2025" and t["ebitda"]["value"] == "-118,200"


def test_no_statement_the_quoted_answers_follow_the_same_rule():
    def f(fid, value, period, basis=None):
        d = {"fid": fid, "id": fid, "label": "x", "kind": "number", "value": value, "unit": "USD", "period": period,
             "quote": f"{value} in {period}", "doc_id": "d1", "document": "HES Memo.pdf"}
        if basis:
            d["basis"] = basis
        return d
    facts = {"revenue": f("r1", "538700", "FY2025"), "ebitda": f("e1", "410000", "FY2027", "forecast")}
    t = _tiles(None, facts)
    assert t["revenue"]["period"] == "FY2025" and t["ebitda"]["value"] == "not stated"
    facts = {"revenue": dict(f("r1", "2150000", "FY2027", "forecast"), values=[f("r2", "538700", "FY2025")]),
             "ebitda": dict(f("e1", "410000", "FY2027", "forecast"), values=[f("e2", "-118200", "FY2025")])}
    t = _tiles(None, facts)
    assert t["revenue"]["value"] == "538700" and t["ebitda"]["value"] == "-118200"      # quoted: as the document writes them


def test_the_one_line_uses_the_headline_year():
    pn = _pnl({2025: (538700, -118200), 2026: (2150000, 410000)}, forecast_years=(2026,))
    h = PG.headline_facts({}, pn)
    assert h["revenue"]["period"] == "FY2025" and h["revenue"]["fid"] == "pnl:net_sales:FY2025"
    assert h["ebitda"]["value"] == "-118,200"


def test_a_budget_year_is_a_forecast_too():
    pn = _pnl({2025: (538700, -118200), 2026: (601400, 5)})
    pn["periods"][1]["basis"] = "budget"
    pn["periods"][1]["id"] = pn["periods"][1]["label"] = "FY2026B"
    for ln in pn["lines"]:
        ln["cells"]["FY2026B"] = ln["cells"].pop("FY2026")
    t = _tiles(pn)
    assert t["revenue"]["period"] == "FY2025" and t["ebitda"]["value"] == "-118,200"
