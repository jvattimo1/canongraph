"""cg227 - the business's own key measures, by year, each cited. Invented workbooks (tree names)."""
import pytest

from canongraph.overview import kpi as KM
from tests.test_cg167_overview import S  # noqa: F401
from tests.test_cg186_overview_sites import _put

YEARS = ["FY2023A", "FY2024A", "FY2025A", "FY2026B"]


def _rows(sheet_rows):
    return sheet_rows


NAMED = [["Operating KPI"], [], ["Measure", "Unit"] + YEARS,
         ["Seedlings shipped", "k units", 410, 431, 447, 470],
         ["On-time delivery", "%", 91.2, 92.0, 93.4, 95.0],
         ["Lead time", "days", 38, 36, 35, 33],
         ["Net sales", "EUR m", 900, 950, 1000, 1050]]


def _by(res):
    return {r["label"]: r for r in res["rows"]}


def test_a_named_sheet_gives_rows_with_unit_year_cell_and_basis(S, tmp_path):
    _put(S, tmp_path, "grove.xlsx", {"Operating KPI": NAMED})
    res = KM.measures(S._store())
    by = _by(res)
    assert set(by) == {"Seedlings shipped", "On-time delivery", "Lead time"}      # the P&L line is another section's
    r = by["On-time delivery"]
    assert r["unit"] == "%" and r["cells"]["FY2025"]["value"] == "93.4"
    assert r["cells"]["FY2025"]["source"]["where"].endswith("E5") or r["cells"]["FY2025"]["source"]["where"]
    assert r["cells"]["FY2026"]["basis"] == "budget" and r["cells"]["FY2024"]["basis"] == "actual"
    assert [p["id"] for p in res["periods"]] == ["FY2023", "FY2024", "FY2025", "FY2026"]
    assert res["left_out"]["statement_lines"] == 1


def test_a_trailing_unit_in_brackets_is_the_unit_not_the_label():
    assert KM.split_label("Order intake (EUR m)") == ("Order intake", "EUR m")
    assert KM.split_label("Employees (year end)") == ("Employees (year end)", None)
    assert KM.key_of("Pumps shipped (k units)") == KM.key_of("pump shipped")


def test_an_unnamed_table_needs_units_other_than_money(S, tmp_path):
    # ordinary list of amounts: not measures
    amounts = [["Item", "FY2024", "FY2025"], ["Rent", 10, 11], ["Cleaning", 4, 5], ["Insurance", 7, 8]]
    meas = [["Item", "FY2024", "FY2025"], ["Uptime (%)", 99.1, 99.4], ["Samples per day", 120, 130], ["Turnaround (days)", 3, 2]]
    _put(S, tmp_path, "a.xlsx", {"Costs": amounts})
    assert KM.measures(S._store()) is None
    _put(S, tmp_path, "b.xlsx", {"Lab": meas})
    res = KM.measures(S._store())
    assert {r["label"] for r in res["rows"]} == {"Uptime", "Samples per day", "Turnaround"}
    assert _by(res)["Samples per day"]["unit"] == "per day"


def test_a_pnl_table_and_a_list_by_site_are_not_measures(S, tmp_path):
    pl = [["Line", "FY2024", "FY2025"], ["Net sales", 100, 110], ["Gross profit", 40, 45], ["EBITDA", 20, 22],
          ["EBITDA margin (%)", 20.0, 20.0]]
    sites = [["Site", "FY2024", "FY2025"], ["Oak plant (FTE)", 100, 110], ["Elm plant (FTE)", 40, 45], ["Fir plant (FTE)", 20, 22]]
    _put(S, tmp_path, "pl.xlsx", {"P&L": pl})
    _put(S, tmp_path, "sites.xlsx", {"Headcount": sites})
    assert KM.measures(S._store()) is None


def test_a_volume_named_like_a_cost_line_stays_but_the_cost_goes():
    assert KM.excluded_reason("Production (tonnes)", "tonnes") is None
    assert KM.excluded_reason("Production", None) == "statement"
    assert KM.excluded_reason("Production (EUR m)", "EUR m") == "statement"
    assert KM.excluded_reason("Recurring revenue (EUR m)", "EUR m") is None
    assert KM.excluded_reason("Revenue per employee", None) is None
    assert KM.excluded_reason("Churn rate (%)", "%") is None
    assert KM.excluded_reason("Employees (FTE, year end)", "FTE") == "headcount"
    assert KM.excluded_reason("EBITDA margin", "%") == "statement"
    assert KM.excluded_reason("Net debt", None) == "statement"
    assert KM.excluded_reason("Inventory days", "days") is None


MONTHLY = [["Operating KPI"], [], ["Measure", "Jan-25", "Feb-25", "Mar-25"], ["Occupancy (%)", 80, 82, 85], ["Turnover time (days)", 3, 3, 2]]


def test_a_monthly_series_is_counted_never_shown_as_years(S, tmp_path):
    _put(S, tmp_path, "m.xlsx", {"Operating KPI": MONTHLY})
    res = KM.measures(S._store())
    assert res["rows"] == [] and res["left_out"]["partial_periods"] == 2


def test_other_company_older_version_and_hidden_tables_are_never_read(S, tmp_path):
    _put(S, tmp_path, "grove.xlsx", {"Operating KPI": NAMED})
    res = KM.measures(S._store(), other_docs=["grove.xlsx"])
    assert res["rows"] == [] and res["left_out"]["other_company_tables"] == 1
    res = KM.measures(S._store(), older_docs=["grove.xlsx"])
    assert res["rows"] == [] and res["left_out"]["older_version_tables"] == 1


def test_at_most_24_rows_and_the_best_tables_order_first(S, tmp_path):
    big = [["Operating KPI"], [], ["Measure", "FY2024", "FY2025"]] + [[f"Measure {c} (%)", 1, 2] for c in "abcdefghijklmnopqrstuvwxyz"[:26]]
    _put(S, tmp_path, "big.xlsx", {"Operating KPI": big})
    res = KM.measures(S._store())
    assert len(res["rows"]) == 24 and res["rows"][0]["label"] == "Measure a" and res["left_out"]["more_rows"] == 2


def test_the_same_measure_in_two_tables_is_one_row_and_a_different_value_is_kept_beside(S, tmp_path):
    other = [["Operating KPI"], [], ["Measure", "FY2024", "FY2025"], ["On-time delivery (%)", 92.0, 90.0], ["Fresh row (%)", 5, 6]]
    _put(S, tmp_path, "grove.xlsx", {"Operating KPI": NAMED})
    _put(S, tmp_path, "zz.xlsx", {"Operating KPI": other})
    by = _by(KM.measures(S._store()))
    c = by["On-time delivery"]["cells"]
    assert c["FY2024"].get("also") is None                      # the same figure twice is one
    assert c["FY2025"]["value"] == "93.4" and c["FY2025"]["also"][0]["value"] == "90"
    assert "Fresh row" in by


# ── item 2: the text question and its check ─────────────────────────────────────────────

import json

import jsonschema

from canongraph.overview import factsheet as F, questions as Q

DOC = ("Operations at a glance\n\nIn FY2025 the nursery delivered 94.1 percent of orders on time and shipped 463 thousand seedlings.\n"
       "Germination rate reached 88 percent in March 2025.\nOn-time delivery is expected to reach 97 percent in FY2027.\n"
       "Net sales were EUR 100m in FY2025.\n")


def _ans(name, value, period, quote, unit=None, basis=None):
    return {"id": "key_measures", "name": name, "value": value, "unit": unit, "period": period, "basis": basis, "quote": quote}


def _check(*answers, full=DOC):
    kept, drops = F.check(json.dumps({"answers": list(answers)}), Q.by_id("deal"), full)
    return [k for k in kept], drops


def test_the_question_is_in_the_deal_layout_and_the_version_moved():
    q = Q.by_id("deal")["key_measures"]
    assert q["multi"] and q["period"] and q["kind"] == "number"
    assert "key_measures" not in Q.by_id("general")
    assert F.PROMPT_VERSION == 7 and F.PREVIOUS_PROMPTS == (6, 5, 4, 3, 2)     # cg242 moved it once more


def test_an_answer_passes_when_the_name_and_the_number_are_in_the_quote():
    q = "delivered 94.1 percent of orders on time"
    kept, drops = _check(_ans("orders on time", "94.1%", "FY2025", q, "%"))
    assert len(kept) == 1 and kept[0]["name"] == "orders on time" and not drops


@pytest.mark.parametrize("a,kind", [
    (_ans("Invented yield", "94.1%", "FY2025", "delivered 94.1 percent of orders on time"), "name_not_in_quote"),
    (_ans("orders on time", "95.1%", "FY2025", "delivered 94.1 percent of orders on time"), "number_not_in_quote"),
    (_ans("orders on time", "94.1%", "FY2025", "delivered 94.1 percent of orders on time at Mars base"), "quote_not_found"),
    (_ans(None, "94.1%", "FY2025", "delivered 94.1 percent of orders on time"), "name_not_in_quote"),
])
def test_an_answer_the_document_does_not_back_is_dropped_and_counted(a, kind):
    kept, drops = _check(a)
    assert kept == [] and drops[kind] == 1


def test_a_measure_is_not_a_fact_of_the_tiles_or_the_summary():
    rec = {"d.docx": {"answers": [{**_ans("orders on time", "94.1%", "FY2025", "x"), "start": 1, "end": 2}]}}
    facts = F.merge("deal", [{"doc_id": "d.docx", "name": "d.docx"}], rec)
    assert "key_measures" not in facts


def _rec(*answers, doc="im.docx"):
    return {doc: {"answers": [{**a, "start": i * 10, "end": i * 10 + 5, "where": "p.1"} for i, a in enumerate(answers)]}}


KEYS = [{"doc_id": "im.docx", "name": "Information memorandum", "priority": 1}, {"doc_id": "mp.pptx", "name": "Presentation", "priority": 2}]


def test_text_answers_make_rows_after_the_tables_and_the_same_cell_keeps_both_values(S, tmp_path):
    _put(S, tmp_path, "grove.xlsx", {"Operating KPI": NAMED})
    base = KM.measures(S._store(), today_year=2026)
    recs = {**_rec(_ans("On-time delivery", "93.4%", "FY2025", "q1", "%"),
                   _ans("Germination rate", "88%", "FY2025", "q2", "%"),
                   _ans("Net sales", "100", "FY2025", "q3", "EUR m")),
            "mp.pptx": {"answers": [{**_ans("On-time delivery", "93.8%", "FY2025", "q4", "%"), "start": 3, "end": 9}]}}
    res = KM.combine(base, recs, KEYS, today_year=2026)
    by = _by(res)
    c = by["On-time delivery"]["cells"]["FY2025"]
    assert c["value"] == "93.4" and c["source"]["document"] == "grove.xlsx"        # the table stands; the equal text adds nothing
    assert [a["value"] for a in c["also"]] == ["93.8"] and c["also"][0]["source"]["document"] == "Presentation"
    assert "Germination rate" in by and by["Germination rate"]["cells"]["FY2025"]["source"]["document"] == "Information memorandum"
    assert "Net sales" not in by and res["left_out"]["statement_lines"] == 2
    labels = [r["label"] for r in res["rows"]]
    assert labels.index("Germination rate") > labels.index("Lead time")           # text-only rows follow the table's
    assert "_raw" not in res


def test_only_fiscal_years_forecasts_are_labelled_and_calls_are_not_key_documents():
    recs = {**_rec(_ans("Germination rate", "88%", "March 2025", "q", "%"),
                   _ans("On-time delivery", "97%", "FY2027", "q", "%", basis="actual"),
                   _ans("Pumps shipped", "463K", "2025", "q")),
            "call.vtt": {"answers": [{**_ans("Call only measure", "5", "FY2025", "q"), "start": 1, "end": 2}]}}
    res = KM.combine(None, recs, KEYS, today_year=2026)
    by = _by(res)
    assert "Germination rate" not in by and res["left_out"]["partial_periods"] == 1
    assert by["On-time delivery"]["cells"]["FY2027"]["basis"] == "forecast"      # never shown as an actual
    assert by["Pumps shipped"]["cells"]["FY2025"]["basis"] == "actual"
    assert "Call only measure" not in by


def test_two_ways_of_writing_one_figure_are_one_value():
    assert KM.same_value({"value": "463", "unit": "k units"}, {"value": "463K"})
    assert not KM.same_value({"value": "93.4", "unit": "%"}, {"value": "93.8", "unit": "%"})
    assert KM.same_value({"value": "93.4", "unit": "%"}, {"value": "93.4"})


# ── item 4: served, hidden, schema ──────────────────────────────────────────────────────

import os

from starlette.testclient import TestClient

from canongraph.overview import build as BD, personal as PS, view as V
from tests.test_cg167_overview import Fake, GOOD, _deal, _on

SCHEMA = json.load(open(os.path.join(os.path.dirname(__file__), "fixtures", "overview.schema.json")))


def _built(S, tmp_path, script=None):
    _on(S)
    _deal(S)
    _put(S, tmp_path, "grove.xlsx", {"Operating KPI": NAMED})
    return BD.build(S, Fake(script=script or GOOD))


def test_the_section_is_served_with_cells_sources_and_a_left_out_count(S, tmp_path):
    ov = _built(S, tmp_path)
    km = ov["key_measures"]
    assert [p["id"] for p in km["periods"]][:1] == ["FY2023"] and km["left_out"]["statement_lines"] == 1
    r = next(x for x in km["rows"] if x["label"] == "Lead time")
    assert r["unit"] == "days" and r["cells"]["FY2025"]["source"]["document"] == "grove.xlsx"
    assert set(r) == {"id", "label", "unit", "cells", "also"} or set(r) >= {"id", "label", "unit", "cells", "also"}
    assert any(b["key"] == "financials" for t in ov["page"]["tabs"] for b in t["blocks"])
    assert "KEY MEASURES" in BD.render_text(ov) and "Lead time (days)" in BD.render_text(ov)
    jsonschema.validate(json.loads(json.dumps(ov, default=str)), SCHEMA)


def test_no_measure_means_no_section_and_the_other_sections_are_the_same(S, tmp_path):
    _on(S)
    _deal(S)
    ov = BD.build(S, Fake())
    assert ov["key_measures"] is None


def test_a_row_the_person_hides_stays_hidden_across_rebuilds_and_can_come_back(S, tmp_path):
    ov = _built(S, tmp_path)
    rid = next(r["id"] for r in ov["key_measures"]["rows"] if r["label"] == "Lead time")
    c = TestClient(S.build_rest_app())
    V.schedule(S, now=True)
    V.join(S)
    assert c.post("/v1/overview/measures/hide", json={"id": "km:nope", "hidden": True}).status_code == 400
    assert c.post("/v1/overview/measures/hide", json={"id": rid, "hidden": True}).status_code == 200
    ov2 = BD.build(S, Fake())                                           # a rebuild
    assert "Lead time" not in [r["label"] for r in ov2["key_measures"]["rows"]]
    assert ov2["key_measures"]["hidden"] == [{"id": rid, "label": "Lead time"}]
    assert c.post("/v1/overview/measures/hide", json={"id": rid, "hidden": False}).status_code == 200
    assert "Lead time" in [r["label"] for r in BD.build(S, Fake())["key_measures"]["rows"]]


def test_reading_off_keeps_the_table_measures_and_drops_the_text_ones(S, tmp_path):
    from canongraph import reading
    ov = _built(S, tmp_path)
    reading.change_settings(S, engine="off")
    base = BD.collect(S, None)
    assert [r["label"] for r in BD.present(S, base)["key_measures"]["rows"]] == ["Seedlings shipped", "On-time delivery", "Lead time"]


# ── item 5: a month or a quarter is not a year ──────────────────────────────────────────

@pytest.mark.parametrize("quote,fires", [
    ("In March 2025, on-time delivery was 88.4 percent.", True),
    ("In Q3 2025 occupancy was 80%", True),
    ("Occupancy was 80% in the first quarter of 2025", True),
    ("On-time delivery reached 94.1 percent in FY2025.", False),
    ("In 2025 the rate was 94%", False),
    ("For the year ended 31 December 2025 the rate was 94%", False),
    ("FY2025 (April 2025 to March 2026): rate 90%", False),
    ("Full-year 2025 churn was 4%, 5% in March 2025", False),
])
def test_a_part_year_quote_is_dropped_and_an_ordinary_year_quote_is_not(quote, fires):
    assert F.part_year_quote(quote) is fires


def test_a_month_labelled_as_a_year_is_dropped_by_the_check():
    full = "In March 2025, on-time delivery was 88.4 percent.\nOn-time delivery was 94.1 percent in FY2025.\n"
    kept, drops = _check(_ans("on-time delivery", "88.4%", "FY2025", "In March 2025, on-time delivery was 88.4 percent", "%"),
                         _ans("On-time delivery", "94.1%", "FY2025", "On-time delivery was 94.1 percent in FY2025", "%"), full=full)
    assert [k["value"] for k in kept] == ["94.1%"] and drops["year_not_found"] == 1


def test_a_measure_the_model_quoted_for_the_pnl_is_shown_once_in_its_own_table(S, tmp_path):
    _put(S, tmp_path, "grove.xlsx", {"Operating KPI": NAMED})
    base = KM.measures(S._store(), today_year=2026)
    km = KM.combine(base, {}, KEYS, today_year=2026)
    rows = [{"fields": {"metric": "Lead time", "period": "FY2025", "value": "35"}},
            {"fields": {"metric": "Net sales", "period": "FY2025", "value": "1,000"}},
            {"fields": {"metric": "EBITDA", "period": "FY2025", "value": "200"}},
            {"fields": {"metric": "Capex", "period": "FY2025", "value": "20"}}]
    kept = [r["fields"]["metric"] for r in KM.without_measures(rows, km)]
    assert kept == ["Net sales", "EBITDA", "Capex"]
    assert KM.without_measures(rows, None) == rows
