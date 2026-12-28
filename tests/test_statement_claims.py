"""A financial statement read as figures: periods, measures, scale, and what may be compared."""
from types import SimpleNamespace as NS

from canongraph.conflicts import claims as C, detect as D, normalize as N
from canongraph.conflicts.scope import scope_of


def test_fiscal_years_with_a_status_letter_are_periods():
    assert N.parse_period("FY24A")["label"] == "FY2024"
    assert N.parse_period("FY25B")["label"] == "FY2025"
    assert "budget" in scope_of("FY25B", "revenue")["definition"]
    assert "forecast" in scope_of("FY25E", "revenue")["definition"]
    assert not scope_of("FY24A", "revenue")["definition"]


def test_twelve_months_to_a_month_keeps_the_month_however_it_is_written():
    a, b = N.parse_period("LTM Mar-25"), N.parse_period("the twelve months ended March 2025")
    assert a["label"] == b["label"] == "LTM-2025-03"
    assert a["last"] - a["first"] == 11
    assert N.parse_period("LTM")["label"] == "LTM"


def test_period_columns_and_other_columns():
    for h in ("FY2024", "FY24A", "2024", "LTM Mar-25", "FY25 Budget"):
        assert C._period_column(h), h
    for h in ("Revenue", "Region", "Notes 2024 review"):
        assert not C._period_column(h), h


def test_row_labels_name_one_measure_and_a_segment_only_when_it_is_one():
    assert C._row_measure("Net revenue")[:2] == ("revenue", None)
    assert C._row_measure("Total revenues")[:2] == ("revenue", None)
    assert C._row_measure("Adj. EBITDA")[:2] == ("ebitda_adjusted", None)
    assert C._row_measure("Diligence-adjusted EBITDA")[:2] == ("ebitda_adjusted", None)
    assert C._row_measure("Gross margin dollars")[0] == "gross_profit"
    assert C._row_measure("Clinics net sales")[:2] == ("revenue", "clinic")
    assert C._row_measure("FTEs (period end)")[:2] == ("headcount", None)
    assert C._row_measure("Weather") is None


def test_adjusted_is_the_measure_not_a_second_definition():
    assert not scope_of("Adjusted EBITDA for fiscal 2024", "ebitda_adjusted")["definition"]


def test_one_year_written_two_ways_is_one_period():
    a = dict(scope_of("FY2024", "revenue"))
    b = dict(scope_of("2024", "revenue"))
    C._one_year_label(a), C._one_year_label(b)
    assert a["period"] == b["period"] == "2024"


def claim(period, value, doc="a", basis="document_subject", kind="table"):
    return {"entity_id": "e", "aspect": "revenue", "doc_id": doc, "char_start": hash((doc, period)) % 999,
            "source_kind": kind, "value_text": value, "vtype": "number", "unit": "currency",
            "entity_basis": basis, "scope": {"period": period}}


def test_statement_cells_from_different_periods_are_not_compared():
    assert D._statement_periods_differ(claim("2023", "1", "a"), claim("2024", "2", "b"))
    assert not D._statement_periods_differ(claim("2024", "1", "a"), claim("2024", "2", "b"))
    assert not D._statement_periods_differ(claim("2023", "1", "a", kind="text"), claim("2024", "2", "b"))
    assert not D._statement_periods_differ(claim("2023", "1", "a", basis="named"), claim("2024", "2", "b"))


def test_a_stored_figure_needs_its_number_in_its_quote():
    good = {"vtype": "number", "value_text": "$48.0 million", "quote": "Revenue for fiscal 2024 was $48.0 million."}
    bad = {**good, "value_text": "$6.1 million"}
    row = {**good, "value_text": "2.8", "quote": "Capex 1.6 2.8 1.4"}
    flat = {**good, "value_text": "48,034", "quote": "Harbor Foods 48,034 6,136"}
    assert C._fact_stands(good) and not C._fact_stands(bad) and not C._fact_stands(row)
    assert not C._fact_stands(flat)


class Corpus:
    types = {"a": "organization", "b": "organization", "c": "organization"}

    def __init__(self, docs, subjects):
        self.docs, self._s = docs, subjects

    def links(self, text):
        return [NS(entity_ids=[k]) for k, n in (("a", "Alpha Holdings"), ("b", "Beta Foods"), ("c", "Gamma Foods"))
                if n in text]

    def subject(self, d):
        return self._s.get(d)


def test_two_names_are_one_company_only_where_a_sentence_says_so():
    docs = {"m": {"text": "Alpha Holdings is the parent company of Beta Foods."}, "n": {"text": "Beta Foods grew."}}
    assert C._stated_same_company(Corpus(docs, {"m": "b", "n": "b"})) == {"a": "b"}
    other = {"m": {"text": "Alpha Holdings and Beta Foods compete. Gamma Foods supplies both."}}
    assert C._stated_same_company(Corpus(other, {})) == {}
    three = {"m": {"text": "Alpha Holdings is the parent of Beta Foods and Gamma Foods."}}
    assert C._stated_same_company(Corpus(three, {})) == {}


def cell(period, value, doc):
    from canongraph.conflicts.normalize import parse_number
    return {"entity_id": "e", "aspect": "revenue", "doc_id": doc, "char_start": 1, "source_kind": "table",
            "value_text": value, "value": parse_number(value), "vtype": "number", "unit": "currency",
            "entity_basis": "document_subject", "scope": {"period": period}, "entity": "Harbor Foods"}


def test_a_cell_forty_documents_disagree_on_stays_linear():
    claims = [cell("2024", f"{1000 + i * 37:,}", f"d{i}") for i in range(40)]
    assert len(D.pairs(claims)) <= 39


def test_each_outlier_is_compared_with_the_value_most_sources_give():
    claims = [cell("2024", "5,583", d) for d in "abc"] + [cell("2024", "5,023", "d"), cell("2024", "6,100", "e")]
    got = sorted(sorted([a["value_text"], b["value_text"]]) for a, b in D.pairs(claims))
    assert got == [["5,023", "5,583"], ["5,583", "6,100"]]


def test_a_sentence_is_still_compared_with_each_value():
    prose = {**cell("2024", "9,000", "p"), "source_kind": "text", "entity_basis": "named"}
    assert len(D.pairs([cell("2024", "5,583", "a"), cell("2024", "5,023", "b"), prose])) == 3


def test_a_year_is_recognised_however_a_table_writes_it():
    for h in ("CY2024", "2024A", "FY'24", "FYE Dec-24", "YE 12/31/24", "FY 2024", "FY24A", "2024E"):
        p = N.parse_period(h)
        assert p and p["first"] == N._ord(2024, 1) and p["last"] == N._ord(2024, 12), h
        assert C._period_column(h), h


def test_a_fiscal_year_ending_mid_year_keeps_its_months():
    p = N.parse_period("FYE Jun-24")
    assert (p["first"], p["last"]) == (N._ord(2023, 7), N._ord(2024, 6))


def test_twelve_months_end_on_the_date_however_it_is_written():
    for h in ("LTM 3/31/25", "LTM Q1-25", "TTM Mar-25", "LTM 03/25", "12M Mar-25", "L12M Q1 2025"):
        assert N.parse_period(h)["label"] == "LTM-2025-03", h
        assert C._period_column(h), h


def test_plans_and_budgets_are_not_actuals():
    for h, d in (("2025B", "budget"), ("FY25 Bud.", "budget"), ("2025 Plan", "forecast"), ("2025E", "forecast")):
        assert d in scope_of(h, "revenue")["definition"], h
    assert not scope_of("2024A", "revenue")["definition"]


def test_a_date_in_a_sentence_is_not_a_year_with_a_letter():
    assert N.parse_period("the 3/31/25 balance") is None or N.parse_period("the 3/31/25 balance")["label"] != "FY2025"
    assert N.parse_period("model 2024B-X") is None or N.parse_period("model 2024B-X")["label"] != "FY2024"


def _money(v, **kw):
    return {"source_kind": "table", "entity_basis": "document_subject", "kind": "flow", "vtype": "number",
            "unit": "currency", "value": N.parse_number(str(v)), "value_text": str(v), "aspect": "revenue",
            "entity_id": "co", "doc_id": kw.pop("doc", "a"), "scope": {"period": "FY2024"},
            "scale_known": True, **kw}


def test_a_figure_with_no_stated_scale_is_not_compared():
    """Real statements: \"245\" in millions beside \"70,052\" in thousands. Break: compare them."""
    got = D.judge(_money(245, scale_known=False), _money(70052, doc="b"))
    assert got["verdict"] == "different_scope" and "scale" in got["reason"]


def test_a_schedule_among_several_is_not_the_whole_company():
    """One document giving a period two values holds parts, such as one schedule per country."""
    got = D.judge(_money(70052, section_scoped=True), _money(130997, doc="b"))
    assert got["verdict"] == "different_scope"


def test_two_stated_figures_still_conflict():
    assert D.judge(_money(70052), _money(71052, doc="b"))["verdict"] == "conflict"


def test_a_document_with_two_values_for_a_period_marks_them_all():
    claims = [_money(100), _money(200), _money(300, doc="b"), _money(300, doc="b")]
    C._mark_section_scoped(claims)
    assert [bool(c.get("section_scoped")) for c in claims] == [True, True, False, False]


def test_words_after_the_measure_are_part_of_what_is_measured():
    assert C._row_measure("Personnel costs direct")[:2] == ("personnel_cost", "direct")
    assert C._row_measure("EBITDA - Capex")[1] == "capex"
    assert C._row_measure("Total personnel costs")[:2] == ("personnel_cost", None)


def test_figures_far_apart_are_a_part_and_a_whole_not_a_disagreement():
    """Real statements: IT opex of 9.2 beside company opex of 20. Break: raise it as a conflict."""
    got = D.judge(_money("20m"), _money("9.2m", doc="b"))
    assert got["verdict"] == "different_scope" and "far apart" in got["reason"]
    assert D.judge(_money("20m"), _money("16m", doc="b"))["verdict"] == "conflict"


def test_a_label_about_another_measure_is_not_the_word_inside_it():
    """"Operating cash earnings" is not cash. Break: take the longest measure word in the label."""
    assert C._row_measure("Operating cash earnings") is None
    assert C._row_measure("Cash flow from operations") is None
    assert C._row_measure("Cash and cash equivalents")[0] == "cash"
    assert C._row_measure("Closing cash balance")[0] == "cash"
    assert C._row_measure("Clinics net sales")[:2] == ("revenue", "clinic")


def test_a_rate_or_a_covenant_basis_is_not_the_plain_measure():
    assert C._row_measure("Gross profit percentage") is None
    assert C._row_measure("Consolidated EBITDA per facility agreement") is None
    assert C._row_measure("Covenant EBITDA") is None
