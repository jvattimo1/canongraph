"""cg237 - independent review of the key measures (cg227): counter-examples, invented names (trees, plants)."""
import pytest

from canongraph.overview import kpi as KM
from tests.test_cg167_overview import S  # noqa: F401
from tests.test_cg186_overview_sites import _put

Y = ["FY2023", "FY2024", "FY2025"]


def _labels(res):
    return {r["label"] for r in (res or {}).get("rows") or []}


# ── check 1: tables of another kind ─────────────────────────────────────────────────────────

OTHER_KINDS = {
    "assumptions_future": ("Sheet1", [["Assumption", "2026", "2027", "2028"], ["Volume growth (%)", 5, 5, 4],
                                       ["Inflation (%)", 2, 2, 2], ["Price increase (%)", 3, 3, 3]]),
    "assumptions_past_item": ("Sheet1", [["Item"] + Y, ["Volume growth (%)", 5, 5, 4], ["Inflation (%)", 2, 2, 2],
                                         ["Price increase (%)", 3, 3, 3], ["Discount rate (%)", 9, 9, 9]]),
    "named_kpi_assumptions": ("KPI assumptions", [["Measure", "Unit"] + Y, ["Seedlings shipped", "k units", 410, 431, 447],
                                                  ["Yield", "%", 91, 92, 93], ["Lead time", "days", 38, 36, 35]]),
    "covenant": ("Sheet1", [["Item"] + Y, ["Net leverage (x)", 3.5, 3.2, 2.9], ["Interest cover (x)", 4.1, 4.5, 5.0],
                            ["Headroom (%)", 20, 25, 30]]),
    "tax": ("Sheet1", [["Item"] + Y, ["Effective tax rate (%)", 28, 27, 26], ["Statutory tax rate (%)", 30, 30, 30],
                       ["Cash tax rate (%)", 22, 23, 24]]),
    "price_list": ("Sheet1", [["Item"] + Y, ["Oak bench price (EUR per unit)", 300, 310, 320],
                              ["Elm chair price (EUR per unit)", 120, 125, 130], ["Fir table price (EUR per unit)", 500, 510, 520]]),
    "sensitivity": ("Sheet1", [["Case"] + Y, ["Volume -10% (%)", -8, -8, -8], ["Price -5% (%)", -12, -12, -12],
                               ["Energy cost +20% (%)", -3, -3, -3]]),
    "units_by_country": ("Sheet1", [["Item"] + Y, ["Spruceland (units)", 100, 110, 120], ["Birchia (units)", 50, 55, 60],
                                    ["Maple Isles (units)", 20, 25, 30]]),
    "salary_bands": ("Sheet1", [["Band"] + Y, ["Band A (EUR k)", 40, 41, 42], ["Band B (EUR k)", 60, 61, 62],
                                ["Band C pay rise (%)", 3, 3, 3], ["Band D pay rise (%)", 2, 2, 2]]),
    "survey": ("Survey results", [["Question"] + Y, ["Satisfied (%)", 80, 82, 85], ["Would recommend (%)", 70, 72, 75],
                                  ["Response rate (%)", 30, 35, 33]]),
    "downside_named": ("Downside case KPI", [["Measure", "Unit"] + Y, ["Seedlings shipped", "k units", 380, 390, 400],
                                             ["Yield", "%", 85, 86, 87], ["Lead time", "days", 45, 44, 43]]),
}


@pytest.mark.parametrize("case", sorted(OTHER_KINDS))
def test_a_table_of_another_kind_gives_no_key_measures(S, tmp_path, case):
    sheet, rows = OTHER_KINDS[case]
    _put(S, tmp_path, f"{case}.xlsx", {sheet: rows})
    assert _labels(KM.measures(S._store(), today_year=2026)) == set()


def test_an_unnamed_table_of_real_measures_in_mixed_units_still_counts(S, tmp_path):
    meas = [["Item"] + Y, ["Seedlings shipped (k units)", 410, 431, 447], ["Yield (%)", 91, 92, 93],
            ["Lead time (days)", 38, 36, 35], ["Nursery occupancy (%)", 80, 82, 84]]
    _put(S, tmp_path, "willow.xlsx", {"Sheet1": meas})
    assert _labels(KM.measures(S._store(), today_year=2026)) == {"Seedlings shipped", "Yield", "Lead time", "Nursery occupancy"}


def test_a_model_input_row_in_an_unnamed_measures_table_is_left_out_and_counted(S, tmp_path):
    meas = [["Item"] + Y, ["Seedlings shipped (k units)", 410, 431, 447], ["Yield (%)", 91, 92, 93],
            ["Lead time (days)", 38, 36, 35], ["Inflation (%)", 2, 2, 2]]
    _put(S, tmp_path, "aspen.xlsx", {"Sheet1": meas})
    res = KM.measures(S._store(), today_year=2026)
    assert _labels(res) == {"Seedlings shipped", "Yield", "Lead time"} and res["left_out"]["not_measures"] == 1


def test_a_base_case_kpi_sheet_is_still_read(S, tmp_path):
    rows = [["Measure", "Unit"] + Y, ["Seedlings shipped", "k units", 410, 431, 447], ["Yield", "%", 91, 92, 93]]
    _put(S, tmp_path, "rowan.xlsx", {"Base case KPI": rows})
    assert _labels(KM.measures(S._store(), today_year=2026)) == {"Seedlings shipped", "Yield"}


# ── check 2: periods and bases of table cells ───────────────────────────────────────────────

def _cells(res, label):
    r = next(r for r in res["rows"] if r["label"] == label)
    return {p: (c["value"], c.get("basis")) for p, c in r["cells"].items() if c}


def test_a_budget_column_before_the_actual_of_the_same_year_does_not_hide_the_actual(S, tmp_path):
    rows = [["Item", "Budget 2024", "Actual 2024", "Budget 2025", "Actual 2025"], ["Seedlings (k units)", 420, 400, 440, 430],
            ["Yield (%)", 92, 90, 93, 91], ["Lead time (days)", 35, 38, 34, 36]]
    _put(S, tmp_path, "poplar.xlsx", {"Sheet1": rows})
    res = KM.measures(S._store(), today_year=2026)
    assert _cells(res, "Yield") == {"FY2024": ("90", "actual"), "FY2025": ("91", "actual")}


def test_a_later_year_without_a_basis_word_is_a_forecast(S, tmp_path):
    rows = [["Measure", "Unit", "2024", "2025", "2026", "2027"], ["Seedlings shipped", "k units", 410, 431, 447, 470],
            ["Yield", "%", 91, 92, 93, 95]]
    _put(S, tmp_path, "hazel.xlsx", {"Operating KPI": rows})
    res = KM.measures(S._store(), today_year=2026)
    c = _cells(res, "Yield")
    assert c["FY2025"] == ("92", "actual") and c["FY2027"] == ("95", "forecast")
    assert c["FY2026"][1] != "actual"                  # the current year is not called an actual either


# ── check 3: the merge ──────────────────────────────────────────────────────────────────────

def test_one_label_twice_in_one_table_is_not_shown_as_two_documents_differing(S, tmp_path):
    rows = [["Measure", "Unit"] + Y, ["Oak nursery", None, None, None, None], ["Utilisation", "%", 80, 82, 84],
            ["Seedlings shipped", "k units", 200, 210, 220], ["Elm nursery", None, None, None, None],
            ["Utilisation", "%", 60, 61, 62], ["Seedlings shipped", "k units", 100, 105, 110]]
    _put(S, tmp_path, "linden.xlsx", {"Operating KPI": rows})
    res = KM.measures(S._store(), today_year=2026)
    u = next(r for r in res["rows"] if r["label"] == "Utilisation")
    assert u["cells"]["FY2025"]["value"] == "84" and not u["cells"]["FY2025"].get("also")
    assert res["left_out"]["repeated_rows"] == 2


# ── check 3: the P&L line the key measures list also has ────────────────────────────────────

GROVE = [["Operating KPI"], [], ["Measure", "Unit", "FY2024A", "FY2025A"], ["Order intake", "EUR m", 120, 130],
         ["Lead time", "days", 36, 35], ["Yield", "%", 91, 92]]
KEYS = [{"doc_id": "x", "name": "x", "priority": 1}]


def _fin(metric, period, value):
    return {"fields": {"metric": metric, "period": period, "value": value}}


def test_a_row_the_person_hid_from_key_measures_stays_in_the_pnl(S, tmp_path):
    _put(S, tmp_path, "grove.xlsx", {"Operating KPI": GROVE})
    km = KM.combine(KM.measures(S._store(), today_year=2026), {}, KEYS, today_year=2026)
    rid = next(r["id"] for r in km["rows"] if r["label"] == "Order intake")
    rows = [_fin("Order intake", "FY2025", "130")]
    assert KM.without_measures(rows, km, hidden={rid: "Order intake"}) == rows
    assert KM.without_measures(rows, km) == []


# ── check 4: the text answers ───────────────────────────────────────────────────────────────

from canongraph.overview import factsheet as F  # noqa: E402

TKEYS = [{"doc_id": "im.pdf", "name": "Information memorandum", "priority": 1}]


def _text(name, value, period, quote, unit="%"):
    return {"im.pdf": {"answers": [{"id": "key_measures", "name": name, "value": value, "unit": unit, "period": period,
                                    "quote": quote, "start": 10, "end": 20}]}}


@pytest.mark.parametrize("name,quote", [
    ("on-time delivery", "We aim for on-time delivery of 95% in 2025."),
    ("on-time delivery", "Our 2025 target for on-time delivery was 95%."),
    ("market growth", "Market growth in 2025 was 4%."),
    ("germination rate", "The germination rate of competitors was 81% in 2025."),
    ("germination rate", "The peer group germination rate averaged 79% in 2025."),
    ("interest cover", "The covenant requires interest cover of at least 3.0x in 2025."),
])
def test_a_target_a_market_or_another_company_figure_is_not_shown(name, quote):
    res = KM.combine(None, _text(name, "95", "2025", quote), TKEYS, today_year=2026)
    assert not (res or {}).get("rows")
    assert res["left_out"]["not_measures"] == 1


def test_the_company_own_measure_and_its_market_share_still_show():
    for name, quote in (("on-time delivery", "On-time delivery was 95% in 2025."),
                        ("market share", "Our market share was 12% in 2025.")):
        res = KM.combine(None, _text(name, "95", "2025", quote), TKEYS, today_year=2026)
        assert [r["label"] for r in res["rows"]] == [name]


@pytest.mark.parametrize("quote", [
    "Im März 2025 lag die Auslastung bei 88 %.",
    "Die Auslastung lag im ersten Quartal 2025 bei 88 %.",
    "En juin 2025, le taux d'occupation était de 88 %.",
    "Au premier trimestre 2025, le taux d'occupation était de 88 %.",
    "Auslastung im 1. Halbjahr 2025: 88 %",
])
def test_a_german_or_french_month_or_quarter_figure_is_not_a_year(quote):
    assert F.part_year_quote(quote) is True
    res = KM.combine(None, _text("Auslastung", "88", "2025", quote), TKEYS, today_year=2026)
    assert not res["rows"] and res["left_out"]["partial_periods"] == 1


@pytest.mark.parametrize("quote", [
    "Im Geschäftsjahr 2025 lag die Auslastung bei 88 %, im März 2025 bei 91 %.",
    "Sur l'exercice 2025, le taux d'occupation était de 88 %.",
    "Die Auslastung lag 2025 bei 88 %.",
])
def test_a_german_or_french_year_figure_still_counts(quote):
    assert F.part_year_quote(quote) is False


# ── check 5: another company's figures, a list by site under a KPI name ─────────────────────

@pytest.mark.parametrize("sheet,head", [("Peer KPI benchmark", "Measure"), ("KPI comparison with competitors", "Measure"),
                                        ("KPI by site", "Site"), ("Operating KPI", "Country")])
def test_a_kpi_sheet_of_peers_or_by_site_gives_no_key_measures(S, tmp_path, sheet, head):
    rows = [[head, "Unit"] + Y, ["Alder nursery", "%", 80, 82, 84], ["Birch nursery", "%", 70, 71, 72],
            ["Cedar nursery", "days", 30, 31, 32]]
    _put(S, tmp_path, "sorrel.xlsx", {sheet: rows})
    assert _labels(KM.measures(S._store(), today_year=2026)) == set()


# ── check 1 and 3: a key figures sheet ──────────────────────────────────────────────────────

@pytest.mark.parametrize("label,unit,why", [
    ("Staff (average)", None, "headcount"),
    ("Number of employees at year end", None, "headcount"),
    ("Cost of materials ratio", "%", "statement"),
    ("Personnel expenses in % of sales", "%", "statement"),
    ("Equity ratio", "%", "statement"),
    ("Staff turnover", "%", None),
    ("Employee satisfaction", "score", None),
    ("Revenue per employee", "EUR k", None),
    ("Utilisation rate", "%", None),
    ("Order intake", "EUR m", None),
])
def test_a_headcount_or_a_statement_ratio_is_another_section_and_a_measure_stays(label, unit, why):
    assert KM.excluded_reason(label, unit) == why


def test_a_german_table_headed_kennzahl_is_read(S, tmp_path):
    rows = [["Kennzahl", "Einheit", "GJ 2023", "GJ 2024", "GJ 2025"], ["Umsatzerlöse", "Mio. EUR", 100, 110, 120],
            ["EBITDA-Marge", "%", 20, 20, 20], ["Auslastung", "%", 80, 82, 84], ["Mitarbeiter", "FTE", 500, 520, 540],
            ["Durchlaufzeit", "Tage", 5, 4, 4]]
    _put(S, tmp_path, "eibe.xlsx", {"Tabelle1": rows})
    assert _labels(KM.measures(S._store(), today_year=2026)) == {"Auslastung", "Durchlaufzeit"}


# ── check 6: hide and come back across a redaction ──────────────────────────────────────────

def test_a_hidden_row_stays_hidden_when_one_of_its_documents_is_redacted_and_the_note_holds_no_words(S, tmp_path):
    from canongraph.overview import events as EV, factsheet as FS, personal as PS
    _put(S, tmp_path, "grove.xlsx", {"Operating KPI": GROVE})
    km = KM.combine(KM.measures(S._store(), today_year=2026), {}, KEYS, today_year=2026)
    rid = next(r["id"] for r in km["rows"] if r["label"] == "Lead time")
    assert "lead" not in rid.casefold()
    PS.measure_hide(S, rid, "Lead time", ["doc-oak", "doc-elm"], True)
    store = S._store()
    EV.forget_docs(store, ["doc-oak"])                       # a redaction of one of the row's documents
    assert rid in PS.measures_hidden(store)
    notes = FS.payloads(store, "measure_hide")
    assert notes and all("lead" not in str(n).casefold() and not n.get("doc_ids") for n in notes)
