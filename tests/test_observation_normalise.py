"""Graph 2.0 A5 — measure dictionary + period/basis normaliser.

Table-driven. Every phrasing is generic (measure names and period strings only, no company,
person, product or industry vocabulary). GOLD_* tables have the SHAPE of the gold label files'
phrasings (one row per distinct gold phrasing; domain words replaced by neutral stand-ins of the
same form); the gold itself is checked at test time only, from $CANONGRAPH_GOLD_DIR when set
(`test_every_gold_phrasing_normalises`), so no gold vocabulary is committed. Expected values were
reviewed by hand, then frozen; a wrong dictionary entry shows as a changed expectation."""
from types import SimpleNamespace

import pytest

from canongraph.backends.sqlite_log_store import SqliteLogStore
from canongraph.docdates import fiscal
from canongraph.observations import measures as M
from canongraph.observations import periods as P
from canongraph.observations import service as OS


GOLD_MEASURES = [
    ('acquisition price', 'price:acquisition'),
    ('active customers', 'customers'),
    ('adjusted net debt', 'net_debt_adjusted'),
    ('adjusted NWC', 'nwc_adjusted'),
    ('annual fee', 'annual_fee'),
    ('annual fee increase', 'annual_fee:increase'),
    ('ARR', 'arr'),
    ('ARR growth', 'arr_growth'),
    ('average employees', 'headcount:average'),
    ('bookings', 'bookings'),
    ('capital raised', 'capital_raised'),
    ('capitalised development', 'capitalised_development'),
    ('CARR', 'carr'),
    ('CARR growth', 'carr_growth'),
    ('cash', 'cash'),
    ('churn company acquired', 'churn:company_acquired'),
    ('churn company shutdown', 'churn:company_shutdown'),
    ('churn pricing', 'churn:pricing'),
    ('churn product', 'churn:product'),
    ('churn regulation', 'churn:regulation'),
    ('churn service no longer required', 'churn:service_no_longer_required'),
    ('churn to competitor', 'churn:competitor'),
    ('churn unknown', 'churn:unknown'),
    ('churned ARR', 'churned_arr'),
    ('closed won ARR', 'closed_won_arr'),
    ('cloud services', 'cloud_service'),
    ('competitive score', 'competitive_score'),
    ('consolidated network devices', 'consolidated_network_device'),
    ('contractors', 'contractors'),
    ('contractors India', 'contractors:india'),
    ('contractors sw engineering', 'contractors:sw_engineering'),
    ('countries authorised as reseller', 'country_authorised_as_reseller'),
    ('countries served', 'country_served'),
    ('Customer A contract value', 'contract_value:customer'),
    ('customer application user limit', 'customers:application_user_limit'),
    ('dashboards', 'dashboard'),
    ('data pipelines', 'data_pipeline'),
    ('devices active per month', 'device_active_month'),
    ('devices deployed', 'device_deployed'),
    ('devices managed', 'device_managed'),
    ('devices scored', 'device_scored'),
    ('devices with installed hardware', 'device_with_installed_hardware'),
    ('EBITDA', 'ebitda'),
    ('EBITDA (R&D capitalised)', 'ebitda:rd_capitalised'),
    ('EBITDA (R&D expensed)', 'ebitda:rd_expensed'),
    ('EBITDA margin', 'ebitda_margin'),
    ('employees', 'headcount'),
    ('engineers', 'engineer'),
    ('enterprise value', 'enterprise_value'),
    ('error rate reduction', 'error_rate_reduction'),
    ('estimated revenue', 'revenue:estimated'),
    ('ETL pipelines', 'etl_pipeline'),
    ('facility size', 'facility_size'),
    ('funds under management', 'aum'),
    ('G&A', 'ga_expense'),
    ('gross margin', 'gross_margin'),
    ('gross profit', 'gross_profit'),
    ('gross retention', 'grr'),
    ('headcount', 'headcount'),
    ('headcount operations', 'headcount:operation'),
    ('headcount sales & marketing', 'headcount:sales_marketing'),
    ('headcount sw engineering', 'headcount:sw_engineering'),
    ('headcount UK - London', 'headcount:uk_london'),
    ('interest costs', 'interest_costs'),
    ('jurisdictions', 'jurisdiction'),
    ('key supplier contracts', 'key_supplier_contract'),
    ('licensed countries', 'licensed_country'),
    ('locations', 'location'),
    ('loss for the year', 'net_loss'),
    ('market size', 'market_size'),
    ('monthly recurring revenue', 'mrr'),
    ('MRR', 'mrr'),
    ('net debt', 'net_debt'),
    ('net retention', 'nrr'),
    ('network size', 'network_size'),
    ('networks deployed', 'network_deployed'),
    ('new ARR', 'new_arr'),
    ('new bookings', 'new_bookings'),
    ('new logo bookings', 'new_logo_bookings'),
    ('new revenue target', 'revenue:new'),
    ('on-site devices', 'on_site_device'),
    ('open pipeline ARR', 'open_pipeline_arr'),
    ('open pipeline opportunities FY27', 'pipeline_value:opportunity'),
    ('operating loss', 'operating_loss'),
    ('opportunities qualified', 'opportunity_qualified'),
    ('partners integrated', 'partner_integrated'),
    ('pipeline created ARR', 'pipeline_created_arr'),
    ('premium growth', 'premium_growth'),
    ('premiums', 'premiums'),
    ('products assessed', 'product_assessed'),
    ('public bodies served', 'public_body_served'),
    ('public sector revenue', 'revenue:public_sector'),
    ('qualification stage pipeline', 'qualification_stage_pipeline'),
    ('regions', 'region'),
    ('retail company customers', 'customers:retail_company'),
    ('revenue', 'revenue'),
    ('revenue growth', 'revenue_growth'),
    ('rule of 40', 'rule_of_40'),
    ('Sales & Marketing spend', 'sales_marketing_spend'),
    ('service fee per unit', 'service_fee_unit'),
    ('share capital %', 'ownership'),
    ('share of services revenue', 'revenue:share_service'),
    ('shareholding in holdco', 'ownership:holdco'),
    ('sites', 'site'),
    ('state-agency customers', 'customers:state_agency'),
    ('status reports daily', 'status_report_daily'),
    ('team size', 'headcount'),
    ('total bookings', 'bookings'),
    ('total new bookings', 'new_bookings'),
    ('total pipeline created ARR', 'pipeline_created_arr'),
    ('total premiums', 'premiums'),
    ('total share options', 'share_options'),
    ('total shares', 'shares'),
    ('underlying operating profit', 'operating_profit_adjusted'),
    ('win rate', 'win_rate'),
]

GOLD_PERIODS = [
    ('2018', 'FY18'),
    ('2021', 'FY21'),
    ('2023', 'FY23'),
    ('2023-06', '2023-06'),
    ('2024-03', '2024-03'),
    ('2024-07..2026-06', '2024-07..2026-06'),
    ('2025-01', '2025-01'),
    ('2025-03', '2025-03'),
    ('2025-03-31', '2025-03-31'),
    ('2025-04', '2025-04'),
    ('2026', 'FY26'),
    ('2026-01', '2026-01'),
    ('2026-03', '2026-03'),
    ('2026-03-31', '2026-03-31'),
    ('2026-04', '2026-04'),
    ('2026-05', '2026-05'),
    ('2026-06', '2026-06'),
    ('2026-06-19', '2026-06-19'),
    ('2026-07-01', '2026-07-01'),
    ('2026-07-03', '2026-07-03'),
    ('2027-03', '2027-03'),
    ('FY24', 'FY24'),
    ('FY25', 'FY25'),
    ('FY26', 'FY26'),
    ('FY26 Q2', 'FY26-Q2'),
    ('FY26 Q3', 'FY26-Q3'),
    ('FY26 Q4', 'FY26-Q4'),
    ('FY27', 'FY27'),
    ('FY28', 'FY28'),
    ('FY31', 'FY31'),
    ('LTM Apr-25', '2024-05..2025-04'),
    ('year 1', 'Y1'),
    ('year 2', 'Y2'),
    ('year 3', 'Y3'),
    ('YTD Apr-25', '2025-01..2025-04'),
]

PERIODS_BY_FY_START = [
    ('FY25', 'FY25', 'FY25', 'FY25'),
    ('FY 2025', 'FY25', 'FY25', 'FY25'),
    ("FY'25", 'FY25', 'FY25', 'FY25'),
    ('FY2025-26', '2025-04..2026-03', 'FY26', 'FY26'),
    ('FY25/26', '2025-04..2026-03', 'FY26', 'FY26'),
    ('FY2025/26', '2025-04..2026-03', 'FY26', 'FY26'),
    ('2025-26', '2025-04..2026-03', 'FY26', 'FY26'),
    ('2025/26', '2025-04..2026-03', 'FY26', 'FY26'),
    ('Q1 FY27', 'FY27-Q1', 'FY27-Q1', 'FY27-Q1'),
    ('Q1 FY2027', 'FY27-Q1', 'FY27-Q1', 'FY27-Q1'),
    ('Q1FY27', 'FY27-Q1', 'FY27-Q1', 'FY27-Q1'),
    ('FY27 Q1', 'FY27-Q1', 'FY27-Q1', 'FY27-Q1'),
    ('FY27Q1', 'FY27-Q1', 'FY27-Q1', 'FY27-Q1'),
    ('FY27-Q1', 'FY27-Q1', 'FY27-Q1', 'FY27-Q1'),
    ('1Q27', 'FY27-Q1', 'FY27-Q4', 'FY27-Q3'),
    ('Q3 2025-26', 'FY25-Q4', 'FY26-Q3', 'FY26-Q3'),
    ('H1 2026', 'FY26-H1', '2026-01..2026-06', 'FY26-H2'),
    ('1H26', 'FY26-H1', '2026-01..2026-06', 'FY26-H2'),
    ('H2 FY26', 'FY26-H2', 'FY26-H2', 'FY26-H2'),
    ('First half of FY26', 'FY26-H1', 'FY26-H1', 'FY26-H1'),
    ('second half 2025', 'FY25-H2', '2025-07..2025-12', 'FY26-H1'),
    ('first quarter of FY27', 'FY27-Q1', 'FY27-Q1', 'FY27-Q1'),
    ('April 2026', '2026-04', '2026-04', '2026-04'),
    ('Apr 2026', '2026-04', '2026-04', '2026-04'),
    ('Apr-26', '2026-04', '2026-04', '2026-04'),
    ('Apr/26', '2026-04', '2026-04', '2026-04'),
    ("Apr'26", '2026-04', '2026-04', '2026-04'),
    ('2026-04', '2026-04', '2026-04', '2026-04'),
    ('2026/04', '2026-04', '2026-04', '2026-04'),
    ('04/2026', '2026-04', '2026-04', '2026-04'),
    ('April, 2026', '2026-04', '2026-04', '2026-04'),
    ('LTM Apr-25', '2024-05..2025-04', '2024-05..2025-04', '2024-05..2025-04'),
    ('LTM April 2025', '2024-05..2025-04', '2024-05..2025-04', '2024-05..2025-04'),
    ('TTM Apr-25', '2024-05..2025-04', '2024-05..2025-04', '2024-05..2025-04'),
    ('Apr-25 LTM', '2024-05..2025-04', '2024-05..2025-04', '2024-05..2025-04'),
    ('last twelve months to 30 April 2025', '2024-05..2025-04', '2024-05..2025-04', '2024-05..2025-04'),
    ('trailing 12 months ending Apr 2025', '2024-05..2025-04', '2024-05..2025-04', '2024-05..2025-04'),
    ('YTD Apr-25', '2025-01..2025-04', '2025-04', '2024-07..2025-04'),
    ('YTD April 2025', '2025-01..2025-04', '2025-04', '2024-07..2025-04'),
    ('April 2025 YTD', '2025-01..2025-04', '2025-04', '2024-07..2025-04'),
    ('year to date April 2025', '2025-01..2025-04', '2025-04', '2024-07..2025-04'),
    ('FYTD Jul-25', '2025-01..2025-07', '2025-04..2025-07', '2025-07'),
    ('as at 31 March 2025', '2025-03-31', '2025-03-31', '2025-03-31'),
    ('as of 31/03/2025', '2025-03-31', '2025-03-31', '2025-03-31'),
    ('at 31 March 2025', '2025-03-31', '2025-03-31', '2025-03-31'),
    ('on 2025-03-31', '2025-03-31', '2025-03-31', '2025-03-31'),
    ('31-Mar-25', '2025-03-31', '2025-03-31', '2025-03-31'),
    ('31 Mar 25', '2025-03-31', '2025-03-31', '2025-03-31'),
    ('year ended 31 Dec 2024', 'FY24', 'CY2024', 'CY2024'),
    ('for the year ended 31 December 2024', 'FY24', 'CY2024', 'CY2024'),
    ('year to 31 March 2025', '2024-04..2025-03', 'FY25', '2024-04..2025-03'),
    ('financial year ended 31 March 2025', '2024-04..2025-03', 'FY25', '2024-04..2025-03'),
    ('fiscal year ending June 2025', '2024-07..2025-06', '2024-07..2025-06', 'FY25'),
    ('12 months to 31 March 2025', '2024-04..2025-03', 'FY25', '2024-04..2025-03'),
    ('twelve months ended Sep-25', '2024-10..2025-09', '2024-10..2025-09', '2024-10..2025-09'),
    ('six months ended 30 Jun 2025', 'FY25-H1', '2025-01..2025-06', 'FY25-H2'),
    ('nine months to Dec 2025', '2025-04..2025-12', '2025-04..2025-12', '2025-04..2025-12'),
    ('three months ended 31 March 2025', 'FY25-Q1', 'FY25-Q4', 'FY25-Q3'),
    ('quarter ended 30 June 2025', 'FY25-Q2', 'FY26-Q1', 'FY25-Q4'),
    ('half year ended 30 September 2025', '2025-04..2025-09', 'FY26-H1', '2025-04..2025-09'),
    ('FYE Mar-25', '2024-04..2025-03', 'FY25', '2024-04..2025-03'),
    ('FYE 31 March 2025', '2024-04..2025-03', 'FY25', '2024-04..2025-03'),
    ('run-rate', 'current', 'current', 'current'),
    ('current run rate', 'current', 'current', 'current'),
    ('2025', 'FY25', 'CY2025', 'CY2025'),
    ('CY2025', 'FY25', 'CY2025', 'CY2025'),
    ('CY25', 'FY25', 'CY2025', 'CY2025'),
    ('calendar year 2025', 'FY25', 'CY2025', 'CY2025'),
    ('calendar 2025', 'FY25', 'CY2025', 'CY2025'),
    ('fiscal 2025', 'FY25', 'FY25', 'FY25'),
    ('fiscal year 2025', 'FY25', 'FY25', 'FY25'),
    ('financial year 2024-25', '2024-04..2025-03', 'FY25', 'FY25'),
    ('2024-2026', '2024-01..2026-12', '2024-01..2026-12', '2024-01..2026-12'),
    ('Q4-25', 'FY25-Q4', 'FY26-Q3', 'FY26-Q2'),
    ('Q4 2025', 'FY25-Q4', 'FY26-Q3', 'FY26-Q2'),
    ('2025 Q4', 'FY25-Q4', 'FY26-Q3', 'FY26-Q2'),
    ('FY25A', 'FY25', 'FY25', 'FY25'),
    ('FY26E', 'FY26', 'FY26', 'FY26'),
    ('FY26B', 'FY26', 'FY26', 'FY26'),
    ('FY27F', 'FY27', 'FY27', 'FY27'),
    ('2025 actual', 'FY25', 'CY2025', 'CY2025'),
    ('FY26 budget', 'FY26', 'FY26', 'FY26'),
    ('Q2 FY26 forecast', 'FY26-Q2', 'FY26-Q2', 'FY26-Q2'),
    ('year 1', 'Y1', 'Y1', 'Y1'),
    ('Year 3', 'Y3', 'Y3', 'Y3'),
    ('Yr 2', 'Y2', 'Y2', 'Y2'),
    ('Y1', 'Y1', 'Y1', 'Y1'),
    ('year one', 'Y1', 'Y1', 'Y1'),
    ('Apr-25 to Mar-26', '2025-04..2026-03', 'FY26', '2025-04..2026-03'),
    ('April 2025 - March 2026', '2025-04..2026-03', 'FY26', '2025-04..2026-03'),
    ('FY24 to FY26', '2024-01..2026-12', '2023-04..2026-03', '2023-07..2026-06'),
    ('2024-07..2026-06', '2024-07..2026-06', '2024-07..2026-06', '2024-07..2026-06'),
    ('from Jan-25 to Jun-25', 'FY25-H1', '2025-01..2025-06', 'FY25-H2'),
    ('between Jan 2025 and Mar 2025', 'FY25-Q1', 'FY25-Q4', 'FY25-Q3'),
    ('LTM', 'LTM', 'LTM', 'LTM'),
    ('YTD', 'YTD', 'YTD', 'YTD'),
    ('TTM', 'LTM', 'LTM', 'LTM'),
    ('next quarter', 'next_quarter', 'next_quarter', 'next_quarter'),
]

GOLD_BASES = [("budget", "budget"), ("forecast", "forecast"), ("target", "target")]

SYNONYMS = [
    ("annual recurring revenue", "arr"), ("Annualised Recurring Revenue (ARR)", "arr"),
    ("annualized recurring revenue", "arr"), ("ARR FY25 actual", "arr"),
    ("ARR, Q1 FY27 budget", "arr"), ("Monthly Recurring Revenue", "mrr"),
    ("contracted ARR", "carr"), ("Recurring revenue", "recurring_revenue"),
    ("Total revenue", "revenue"), ("Net sales", "revenue"), ("Turnover", "revenue"),
    ("sales", "revenue"), ("Revenues", "revenue"), ("Adjusted EBITDA", "ebitda_adjusted"),
    ("EBITDA, adjusted", "ebitda_adjusted"), ("underlying EBITDA", "ebitda_adjusted"),
    ("Adj. EBITDA", "ebitda_adjusted"), ("EBITDA (adjusted)", "ebitda_adjusted"),
    ("EBITDA budget", "ebitda"), ("EBITDA margin %", "ebitda_margin"),
    ("Gross margin %", "gross_margin"), ("GM", "gross_margin"), ("NRR", "nrr"),
    ("net revenue retention", "nrr"), ("net dollar retention", "nrr"), ("GRR", "grr"),
    ("gross revenue retention", "grr"), ("Logo churn", "logo_churn"), ("churn rate", "churn"),
    ("Customer attrition", "logo_churn"), ("opex", "opex"), ("operating expenses", "opex"),
    ("S&M", "sales_marketing_spend"), ("sales and marketing", "sales_marketing_spend"),
    ("R&D spend", "rd_expense"), ("research and development", "rd_expense"),
    ("G and A", "ga_expense"), ("COGS", "cogs"), ("cost of sales", "cogs"),
    ("Headcount", "headcount"), ("FTE", "fte"), ("FTEs", "fte"),
    ("full-time equivalents", "fte"), ("CAC", "cac"), ("customer acquisition cost", "cac"),
    ("LTV", "ltv"), ("LTV/CAC", "ltv_cac"), ("CAC payback", "cac_payback"),
    ("pipeline value", "pipeline_value"), ("Pipeline", "pipeline_value"),
    ("win rate", "win_rate"), ("Win Rate %", "win_rate"), ("ACV", "acv"), ("TCV", "tcv"),
    ("annual contract value", "acv"), ("Price", "price"), ("Users", "users"), ("MAU", "mau"),
    ("Net debt", "net_debt"), ("Net working capital", "nwc"), ("Free cash flow", "free_cash_flow"),
    ("gross written premium", "premiums"), ("Enterprise value", "enterprise_value"),
    ("EV", "enterprise_value"), ("Funds under management", "aum"), ("AUM", "aum"),
    ("Cash and cash equivalents", "cash"), ("Burn rate", "burn"), ("runway", "runway"),
    ("NPS", "nps"), ("ARPU", "arpu"), ("deferred revenue", "deferred_revenue"),
    ("Capital expenditure", "capex"), ("headcount - engineering", "headcount:engineering"),
    ("Revenue - EMEA", "revenue:emea"), ("EMEA revenue", "revenue:emea"),
    ("revenue EMEA FY26 budget", "revenue:emea"), ("  ", ""), ("", ""),
    ("customer count", "customers"), ("number of employees", "headcount"),
    ("monthly recurring revenue FY25 actual", "mrr"), ("market cap", "equity_value"),
    ("bookings Q3 2025", "bookings"), ("new ARR (budget)", "new_arr"),
]

BASIS_CUES = [
    ("Actual", "actual"), ("Actuals", "actual"), ("reported", "actual"), ("Audited", "actual"),
    ("historical", "actual"), ("FY25A", "actual"), ("Budget", "budget"), ("budgeted", "budget"),
    ("Plan", "budget"), ("operating plan", "budget"), ("AOP", "budget"), ("FY26B", "budget"),
    ("Forecast", "forecast"), ("Fcst", "forecast"), ("projected", "forecast"),
    ("projections", "forecast"), ("Outlook", "forecast"), ("guidance", "forecast"),
    ("FY26E", "forecast"), ("FY27F", "forecast"), ("Target", "target"), ("goal", "target"),
    ("Pro forma", "pro_forma"), ("Pro-forma", "pro_forma"), ("proforma", "pro_forma"),
    ("pro_forma", "pro_forma"), ("Run rate", "run_rate"), ("Run-rate", "run_rate"),
    ("run_rate", "run_rate"), ("exit rate", "run_rate"), ("", None), ("estimate", None),
    ("something else", None), ("Adjusted", None),
]


# ── the tables ───────────────────────────────────────────────────────────────────────────────

@pytest.mark.parametrize("text,expected", GOLD_MEASURES)
def test_gold_measure_phrasings(text, expected):
    assert M.normalise_measure(text).measure == expected


@pytest.mark.parametrize("text,expected", GOLD_PERIODS)
def test_gold_period_phrasings(text, expected):
    assert P.normalise_period(text, 1).period == expected


@pytest.mark.parametrize("text,expected", GOLD_BASES)
def test_gold_basis_phrasings(text, expected):
    assert P.normalise_basis(text).basis == expected


@pytest.mark.parametrize("text,expected", SYNONYMS)
def test_measure_synonyms_land_in_one_slot(text, expected):
    assert M.normalise_measure(text).measure == expected


@pytest.mark.parametrize("text,y1,y4,y7", PERIODS_BY_FY_START)
def test_periods_by_fiscal_year_start(text, y1, y4, y7):
    assert [P.normalise_period(text, fy).period for fy in (1, 4, 7)] == [y1, y4, y7]


@pytest.mark.parametrize("text,expected", BASIS_CUES)
def test_basis_cue_words(text, expected):
    assert P.normalise_basis(text).basis == expected


# ── properties ───────────────────────────────────────────────────────────────────────────────

def test_the_brief_examples_share_a_slot():
    a = ("ARR FY25 actual", "", "")
    b = ("annual recurring revenue, year to 31 March 2025", "", "")
    assert M.normalise_measure(a[0]).measure == M.normalise_measure(b[0]).measure == "arr"
    assert P.normalise_period(a[0], 4).period == P.normalise_period(b[0], 4).period == "FY25"
    assert P.normalise_basis(a[0]).basis == "actual"


@pytest.mark.parametrize("a,b", [
    ("FY2025-26", "year ended 31 March 2026"), ("2025-26", "twelve months to Mar-26"),
    ("Q1 FY27", "quarter ended 30 June 2026"), ("H1 FY26", "six months to Sep-25"),
    ("FY25", "financial year ended 31 March 2025"), ("Apr-25", "April 2025"),
    ("LTM Apr-25", "twelve months ended 30 April 2025"), ("YTD Jun-25", "Apr-25 to Jun-25"),
    ("as at 31 March 2025", "2025-03-31"), ("1Q27", "Q1 2027")])
def test_different_phrasings_of_the_same_months_agree_at_an_april_year(a, b):
    assert P.normalise_period(a, 4).period == P.normalise_period(b, 4).period


def test_normalising_is_idempotent_on_its_own_output():
    for text, *_ in PERIODS_BY_FY_START:
        for fy in (1, 4, 7):
            p = P.normalise_period(text, fy)
            if p.resolved and p.kind not in ("relative", "current"):
                assert P.normalise_period(p.period, fy).period == p.period, (text, fy, p)
    for _t, m in GOLD_MEASURES:
        assert M.normalise_measure(m).measure == m or ":" in m or not M.normalise_measure(m).resolved


def test_anchorless_windows_use_as_of_when_given_and_stay_open_otherwise():
    assert P.normalise_period("LTM", 1).resolved is False
    assert P.normalise_period("LTM", 1, as_of="2025-04-30").period == "2024-05..2025-04"
    assert P.normalise_period("YTD", 1, as_of="2025-04-30").period == "2025-01..2025-04"
    assert P.normalise_period("YTD", 4, as_of="2025-04-30").period == "2025-04"


def test_unreadable_text_is_kept_as_a_stable_slug_never_dropped():
    p = P.normalise_period("next quarter", 1)
    assert (p.period, p.resolved) == ("next_quarter", False)
    m = M.normalise_measure("devices scored")
    assert (m.measure, m.resolved) == ("device_scored", False)


def test_two_different_cues_are_flagged_ambiguous_and_the_leftmost_wins():
    b = P.normalise_basis("actual vs budget")
    assert (b.basis, b.ambiguous) == ("actual", True)
    assert P.normalise_basis("FY25 budget").ambiguous is False


def test_adjusted_is_a_measure_qualifier_not_a_basis():
    b = P.normalise_basis("Adjusted")
    assert b.basis is None and b.qualifiers == frozenset({"adjusted"})
    assert M.normalise_measure("adjusted gross profit").measure == "gross_profit_adjusted"
    assert M.normalise_measure("gross profit, adjusted FY26 budget").measure == "gross_profit_adjusted"


def test_unit_and_currency_hints():
    assert M.hints("arr") == {"unit": "currency", "currency": True}
    assert M.hints("churn") == {"unit": "percent", "currency": False}
    assert M.hints("ebitda_adjusted:capitalised_rd")["currency"] is True
    assert M.hints("net_debt_adjusted") == {"unit": "currency", "currency": True}
    assert M.hints("device_scored") == {}


def test_every_seeded_measure_has_a_hint_and_resolves_to_itself():
    for mid in M.seeded():
        assert M.hints(mid)
        assert M.normalise_measure(mid.replace("_", " ")).measure == mid


def test_the_dictionary_is_large_enough():
    assert len(M.seeded()) >= 40


# ── the write path and the reads ─────────────────────────────────────────────────────────────

@pytest.fixture()
def log(tmp_path):
    s = SqliteLogStore(str(tmp_path / "log.sqlite"), resolution={"organization": ["name"]},
                       entity_types=["organization"])
    s.init_schema()
    yield s
    s.close()


def _org(log, name="Yarrow Co"):
    log.append_event("entity", {"properties": {"name": name}}, entity_type="organization",
                     entity_key=name)
    log.apply_incremental()
    return log.query("SELECT entity_id FROM entity WHERE json_extract(properties, '$.name')=?",
                     (name,))[0]["entity_id"]


def _src(doc="d1", **kw):
    return {"doc_id": doc, "quote": "ARR was 4.2", "char_start": 1, "char_end": 12, **kw}


def _april_year(log):
    ev = fiscal.set_event(4, "t")
    log.append_event(ev["kind"], ev["payload"])
    log.apply_incremental()


def test_writes_store_the_normalised_slot_and_keep_the_raw_labels(log):
    sid = _org(log)
    _april_year(log)
    OS.record_observation(log, sid, "Annual Recurring Revenue (ARR)", "year ended 31 March 2025",
                          "Actuals", 4.2, source=_src())
    r = log.query("SELECT measure, period, basis, measure_label, period_label, basis_label "
                  "FROM observation")[0]
    assert (r["measure"], r["period"], r["basis"]) == ("arr", "FY25", "actual")
    assert (r["measure_label"], r["period_label"], r["basis_label"]) == (
        "Annual Recurring Revenue (ARR)", "year ended 31 March 2025", "Actuals")


def test_a_caller_label_wins_otherwise_the_text_as_given_is_the_label(log):
    sid = _org(log)
    OS.record_observation(log, sid, "arr", "FY25", "actual", 1.0, source=_src(),
                          period_label="Q4 close")
    r = log.query("SELECT measure_label, period_label, basis_label FROM observation")[0]
    assert (r["measure_label"], r["period_label"], r["basis_label"]) == ("arr", "Q4 close", "actual")


def test_two_phrasings_of_one_figure_are_one_row_and_two_sources_conflict_in_one_slot(log):
    sid = _org(log)
    _april_year(log)
    OS.record_observation(log, sid, "ARR", "FY2024-25", "actual", 4.2, source=_src("d1"))
    OS.record_observation(log, sid, "annual recurring revenue", "year to 31 March 2025", "reported",
                          5.0, source=_src("d2"))
    at = OS.observation_at(log, sid, "ARR", "FY25")
    assert [s["basis"] for s in at["slots"]] == ["actual"]
    assert at["slots"][0]["conflict"] is True


def test_reads_accept_any_phrasing(log):
    sid = _org(log)
    _april_year(log)
    OS.record_observation(log, sid, "ARR", "FY25", "budget", 9.0, source=_src())
    for m, p, b in [("annual recurring revenue", "twelve months to Mar-25", "plan"),
                    ("ARR", "FY2024-25", "Budget"), ("annualised recurring revenue", "2024-25", None)]:
        at = OS.observation_at(log, sid, m, p, b)
        assert at["found"] and at["slots"][0]["value"] == 9.0, (m, p, b)
        assert (at["measure"], at["period"]) == ("arr", "FY25")
    assert OS.observations(log, sid, measure="ARR FY25 budget")["count"] == 1
    assert OS.observations(log, sid, measure="ARR FY25 actual")["count"] == 0
    assert OS.observations(log, sid, period="Q1 FY26")["count"] == 0


def test_a_basis_is_taken_from_the_period_or_measure_words_only_when_blank(log):
    sid = _org(log)
    OS.record_observation(log, sid, "revenue", "FY26 budget", "", 1.0, source=_src())
    OS.record_observation(log, sid, "revenue forecast", "FY27", "", 2.0, source=_src("d2"))
    OS.record_observation(log, sid, "revenue", "FY28E", "actual", 3.0, source=_src("d3"))
    got = {r["period"]: r["basis"] for r in log.query("SELECT period, basis FROM observation")}
    assert got == {"FY26": "budget", "FY27": "forecast", "FY28": "actual"}


def test_run_rate_is_a_valid_basis_and_an_unknown_one_is_still_refused(log):
    sid = _org(log)
    OS.record_observation(log, sid, "revenue", "run-rate", "run rate", 6.0, source=_src(),
                          doc_as_of="2025-04-30")
    OS.record_observation(log, sid, "revenue", "run-rate", "run rate", 7.0, source=_src("d2"))
    got = sorted((r["period"], r["basis"]) for r in log.query("SELECT period, basis FROM observation"))
    assert got == [("2025-04", "run_rate"), ("current@d2", "run_rate")]   # undated: its document
    with pytest.raises(ValueError):
        OS.record_observation(log, sid, "revenue", "FY25", "estimate", 1.0, source=_src())
    with pytest.raises(ValueError):
        OS.record_observation(log, sid, "revenue", "FY25", "", 1.0, source=_src())


def test_rows_written_before_normalising_are_still_found_by_their_raw_spelling(log):
    sid = _org(log)
    ev = OS.build_event(sid, "Total ARR", "Q1 FY99", "actual", 1.5, source=_src())
    log.append_events([ev])
    log.apply_incremental()
    assert OS.observations(log, sid, measure="Total ARR")["count"] == 1
    assert OS.observation_at(log, sid, "Total ARR", "Q1 FY99")["found"]


# ── FIX ROUND 1 (A5-review I1-I3, M1-M7) ──────────────────────────────────────────────────────

def _slots(log):
    return sorted((r["measure"], r["period"], r["basis"], r["value"], r["superseded_by"] is None)
                  for r in log.query("SELECT * FROM observation"))


def _set_fy(log, start):
    ev = fiscal.set_event(start, "t")
    log.append_event(ev["kind"], ev["payload"])
    log.apply_incremental()


def test_a_fiscal_year_change_re_slots_every_stored_observation_and_replay_agrees(log):
    """I1: the slot is DERIVED from the raw label and the setting in force, not frozen at write."""
    from canongraph.observations import store as OT
    sid = _org(log)
    OS.record_observation(log, sid, "revenue", "year ended 31 March 2025", "actual", 1.0,
                          source=_src())                    # January start: a span
    assert [s[1] for s in _slots(log)] == ["2024-04..2025-03"]
    _set_fy(log, 4)                                         # "set the year to April" after ingest
    assert [s[1] for s in _slots(log)] == ["FY25"]
    assert OS.observation_at(log, sid, "revenue", "FY25")["found"]
    assert OS.observation_at(log, sid, "revenue", "year ended 31 March 2025")["found"]
    OS.record_observation(log, sid, "revenue", "year to 31 March 2025", "actual", 2.0,
                          source=_src("d2"))
    at = OS.observation_at(log, sid, "revenue", "FY25")
    assert at["slots"][0]["conflict"] is True and len(at["slots"][0]["observations"]) == 2
    inc = OT.dump(log._conn)
    log.replay()
    assert OT.dump(log._conn) == inc                        # replay == incremental
    _set_fy(log, None)                                      # back to automatic (January)
    assert {s[1] for s in _slots(log)} == {"2024-04..2025-03"}
    inc = OT.dump(log._conn)
    log.replay()
    assert OT.dump(log._conn) == inc


def test_the_stored_row_keeps_the_raw_text_the_slot_is_derived_from(log):
    sid = _org(log)
    OS.record_observation(log, sid, "Annual Recurring Revenue", "Q1 FY27", "Actuals", 4.2,
                          source=_src())
    ev = log.query("SELECT payload FROM event_log WHERE kind='observation'")[0]["payload"]
    import json
    p = json.loads(ev) if isinstance(ev, str) else ev
    assert (p["measure"], p["period"], p["basis"]) == ("Annual Recurring Revenue", "Q1 FY27",
                                                       "actual")
    r = log.query("SELECT measure, period FROM observation")[0]
    assert (r["measure"], r["period"]) == ("arr", "FY27-Q1")


RELATIVE = [
    ("LTM", 1, "2025-04-30", "2024-05..2025-04"),
    ("TTM", 1, "2025-04", "2024-05..2025-04"),
    ("YTD", 4, "2025-06-30", "FY26-Q1"),
    ("next quarter", 1, "2025-04-30", "FY25-Q3"),
    ("next quarter", 4, "2025-04-30", "FY26-Q2"),
    ("last quarter", 1, "2025-04-30", "FY25-Q1"),
    ("previous quarter", 1, "2025-04-30", "FY25-Q1"),
    ("this quarter", 1, "2025-04-30", "FY25-Q2"),
    ("current quarter", 1, "2025-04-30", "FY25-Q2"),
    ("current year", 1, "2025-04-30", "FY25"),
    ("this year", 4, "2025-04-30", "FY26"),
    ("next year", 1, "2025-04-30", "FY26"),
    ("prior year", 1, "2025-04-30", "FY24"),
    ("last year", 4, "2025-04-30", "FY25"),
    ("next half", 1, "2025-04-30", "FY25-H2"),
    ("next twelve months", 1, "2025-04-30", "2025-05..2026-04"),
    ("NTM", 1, "2025-04-30", "2025-05..2026-04"),
    ("next month", 1, "2025-04-30", "2025-05"),
    ("last month", 1, "2025-04-30", "2025-03"),
    ("current", 1, "2025-04-30", "2025-04"),
    ("run-rate", 1, "2025-04-30", "2025-04"),
    ("current run rate", 1, "2025-04-30", "2025-04"),
]


@pytest.mark.parametrize("text,fy,as_of,expected", RELATIVE)
def test_relative_periods_anchor_to_the_documents_as_of_date(text, fy, as_of, expected):
    p = P.normalise_period(text, fy, as_of=as_of)
    assert (p.period, p.resolved) == (expected, True)


@pytest.mark.parametrize("text,token", [
    ("LTM", "LTM"), ("TTM", "LTM"), ("YTD", "YTD"), ("next quarter", "next_quarter"),
    ("current year", "this_year"), ("prior year", "last_year"), ("NTM", "NTM"),
    ("current", "current"), ("run-rate", "current")])
def test_without_an_anchor_a_relative_period_is_marked_unanchored(text, token):
    p = P.normalise_period(text, 1)
    assert (p.period, p.resolved, p.kind, p.relative) == (token, False, "unanchored", token)


def test_ltm_from_two_dated_documents_is_two_dated_slots_not_a_supersession(log):
    """I2: LTM in a 2025 deck and LTM in a 2026 deck are different figures."""
    from canongraph.observations import store as OT
    sid = _org(log)
    log._obs_resolver = SimpleNamespace(family=lambda d: ("f", {"d1": 1, "d2": 2}.get(d)),
                                        version=lambda d, v: None)
    OS.record_observation(log, sid, "revenue", "LTM", "actual", 10.0, source=_src("d1"),
                          doc_as_of="2025-04-30")
    OS.record_observation(log, sid, "revenue", "LTM", "actual", 12.0, source=_src("d2"),
                          doc_as_of="2026-04-30")
    assert _slots(log) == [("revenue", "2024-05..2025-04", "actual", 10.0, True),
                           ("revenue", "2025-05..2026-04", "actual", 12.0, True)]
    at = OS.observation_at(log, sid, "revenue", "twelve months ended 30 April 2025")
    assert at["slots"][0]["value"] == 10.0
    at = OS.observation_at(log, sid, "revenue", "LTM")       # every LTM figure, one slot each
    assert sorted((s["period"], s["value"]) for s in at["slots"]) == [
        ("2024-05..2025-04", 10.0), ("2025-05..2026-04", 12.0)]
    assert not any(s["conflict"] for s in at["slots"])
    inc = OT.dump(log._conn)
    log.replay()
    assert OT.dump(log._conn) == inc


def test_undated_relative_periods_never_pool_across_documents(log):
    from canongraph.observations import store as OT
    sid = _org(log)
    log._obs_resolver = SimpleNamespace(family=lambda d: ("f", {"d1": 1, "d2": 2}.get(d)),
                                        version=lambda d, v: None)
    OS.record_observation(log, sid, "revenue", "LTM", "actual", 5.0, source=_src("d1"))
    OS.record_observation(log, sid, "revenue", "LTM", "actual", 6.0, source=_src("d2"))
    rows = OS.observations(log, sid, measure="revenue")["observations"]
    assert sorted(o["value"] for o in rows) == [5.0, 6.0]          # both live: no supersession
    assert all(o.get("unanchored") is True for o in rows)
    at = OS.observation_at(log, sid, "revenue", "LTM")
    assert len(at["slots"]) == 2 and not any(s["conflict"] for s in at["slots"])
    # the same document read again still replaces its own reading
    OS.record_observation(log, sid, "revenue", "LTM", "actual", 7.0,
                          source=_src("d1", quote="LTM revenue 7"))
    assert sorted(o["value"] for o in OS.observations(log, sid, measure="revenue")["observations"]) \
        == [6.0, 7.0]
    inc = OT.dump(log._conn)
    log.replay()
    assert OT.dump(log._conn) == inc


DISTINCT = [
    ("MAU", "mau"), ("monthly active users", "mau"), ("DAU", "dau"), ("daily active users", "dau"),
    ("active users", "active_users"), ("seats", "seats"), ("licensed seats", "seats"),
    ("registered users", "registered_users"), ("users", "users"), ("number of users", "users"),
    ("logo churn", "logo_churn"), ("customer churn", "logo_churn"),
    ("customer attrition", "logo_churn"), ("revenue churn", "revenue_churn"),
    ("gross revenue churn", "gross_revenue_churn"), ("gross churn", "gross_revenue_churn"),
    ("net revenue churn", "net_revenue_churn"), ("net churn", "net_revenue_churn"),
    ("churn", "churn"), ("churn rate", "churn"),
    ("customers", "customers"), ("customer count", "customers"), ("clients", "clients"),
    ("number of clients", "clients"), ("logos", "logos"), ("customer logos", "logos"),
]


@pytest.mark.parametrize("text,expected", DISTINCT)
def test_distinct_figures_keep_distinct_measures(text, expected):
    assert M.normalise_measure(text).measure == expected


def test_a_parent_measure_names_its_children_for_query_expansion(log):
    assert {"mau", "dau", "active_users", "registered_users", "seats"} <= set(M.children("users"))
    assert {"logo_churn", "revenue_churn"} <= set(M.children("churn"))
    assert {"clients", "logos"} <= set(M.children("customers"))
    sid = _org(log)
    OS.record_observation(log, sid, "MAU", "FY25", "actual", 100.0, source=_src())
    OS.record_observation(log, sid, "users", "FY25", "actual", 300.0, source=_src("d2"))
    assert [o["value"] for o in OS.observations(log, sid, measure="users")["observations"]] == [300.0]
    got = OS.observations(log, sid, measure="users", include_children=True)["observations"]
    assert sorted(o["value"] for o in got) == [100.0, 300.0]


def test_the_dimension_qualifier_keeps_word_order():
    a = M.normalise_measure("headcount platform engineering").measure
    b = M.normalise_measure("headcount engineering platform").measure
    assert a == "headcount:platform_engineering" and b == "headcount:engineering_platform"


def test_an_explicit_basis_keeps_other_cue_words_in_the_measure(log):
    """M3: "new revenue target" recorded as an ACTUAL is the actual of a target-named figure."""
    sid = _org(log)
    OS.record_observation(log, sid, "new revenue target", "FY26", "actual", 1.0, source=_src())
    OS.record_observation(log, sid, "ARR actual", "FY26", "actual", 2.0, source=_src("d2"))
    assert sorted(r["measure"] for r in log.query("SELECT measure FROM observation")) == [
        "arr", "revenue:new_target"]
    assert M.normalise_measure("target customers", basis="actual").measure == "customers:target"
    assert M.normalise_measure("target customers").measure == "customers"


def test_normalise_measure_takes_no_fiscal_year_argument():
    import inspect
    assert "fy_start" not in inspect.signature(M.normalise_measure).parameters


@pytest.mark.parametrize("tok", ["news", "gas", "series", "analysis", "status"])
def test_stemming_leaves_words_that_only_look_plural(tok):
    assert M._stem(tok) == tok


def test_a_fiscal_read_failure_is_logged_not_silent(log, monkeypatch, caplog):
    import logging
    from canongraph.docdates import fold
    sid = _org(log)

    def boom(store):
        raise RuntimeError("dates unavailable")
    monkeypatch.setattr(fold, "fiscal_setting", boom)
    with caplog.at_level(logging.WARNING):
        OS.record_observation(log, sid, "revenue", "FY25", "actual", 1.0, source=_src())
    assert any("fiscal" in r.getMessage().lower() for r in caplog.records)


def test_an_adjusted_basis_column_qualifies_the_measure(log):
    """M7: "Adjusted" in the basis column is a measure qualifier; the basis comes from cues."""
    sid = _org(log)
    OS.record_observation(log, sid, "EBITDA", "FY25 actual", "Adjusted", 9.0, source=_src())
    r = log.query("SELECT measure, basis, basis_label FROM observation")[0]
    assert (r["measure"], r["basis"], r["basis_label"]) == ("ebitda_adjusted", "actual", "Adjusted")
    with pytest.raises(ValueError, match="qualifier"):
        OS.record_observation(log, sid, "EBITDA", "FY25", "Adjusted", 9.0, source=_src("d2"))


def _gold_phrasings():
    """Every measure / period / basis phrasing in the gold label files, read at test time from
    $CANONGRAPH_GOLD_DIR (never committed)."""
    import os
    import pathlib
    root = os.environ.get("CANONGRAPH_GOLD_DIR")
    if not root or not pathlib.Path(root).is_dir():
        return None
    import datetime
    import yaml
    found = {"measure": set(), "period": set(), "basis": set()}

    def walk(x):
        if isinstance(x, dict):
            for k, v in x.items():
                if k in found and isinstance(v, (str, int, datetime.date)) and str(v).strip():
                    found[k].add(str(v))
                walk(v)
        elif isinstance(x, list):
            for v in x:
                walk(v)
    for f in sorted(pathlib.Path(root).glob("*.yaml")):
        walk(yaml.safe_load(f.read_text()))
    return found


def test_every_gold_phrasing_normalises():
    """M1: the gold coverage check, against the scratch gold when present (skipped otherwise)."""
    got = _gold_phrasings()
    if got is None:
        pytest.skip("CANONGRAPH_GOLD_DIR not set: gold label files are not committed")
    assert got["measure"] and got["period"]
    for m in got["measure"]:
        assert M.normalise_measure(m).measure, m
    for p in got["period"]:
        assert P.normalise_period(p, 1).resolved, p
    for b in got["basis"]:
        assert P.normalise_basis(b).basis in OS.E.BASES, b


def test_an_inferred_fiscal_start_from_a_later_document_re_slots_too(log):
    """I1: the start a document STATES (no person's setting) moves the slots the same way."""
    from canongraph.observations import store as OT
    sid = _org(log)
    OS.record_observation(log, sid, "revenue", "year ended 31 March 2025", "actual", 1.0,
                          source=_src())
    assert [s[1] for s in _slots(log)] == ["2024-04..2025-03"]
    log.append_event("document", {"doc_id": "dx", "source": "dx",
                                  "text": "Results for the fiscal year ending 31 March 2025."})
    log.apply_incremental()
    assert fiscal.start_month(log) == 4
    assert [s[1] for s in _slots(log)] == ["FY25"]
    inc = OT.dump(log._conn)
    log.replay()
    assert OT.dump(log._conn) == inc


def test_rows_materialized_before_derivation_are_re_derived_at_the_next_batch(log):
    """A table built by A4 holds the text as given and no signature: the next batch end derives
    its slots, so two spellings of one figure written before A5 meet in one slot."""
    sid = _org(log)
    OS.record_observation(log, sid, "Total ARR", "Q1 FY27", "actual", 1.5, source=_src())
    log._conn.execute("UPDATE observation SET measure=measure_raw, period=period_raw, "
                      "measure_raw=NULL, period_raw=NULL")
    log._conn.execute("DELETE FROM observation_state")
    OS.record_observation(log, sid, "annual recurring revenue", "FY27-Q1", "actual", 1.5,
                          source=_src("d2"))
    assert {(r["measure"], r["period"]) for r in log.query("SELECT * FROM observation")} == {
        ("arr", "FY27-Q1")}


# ── FIX ROUND 1b: the anchor is the document's CURRENT date ──────────────────────────────────

def _doc(log, doc_id, text):
    log.append_event("document", {"doc_id": doc_id, "source": doc_id, "text": text})
    log.apply_incremental()


def _date(log, doc_id, y, m, actor="joe"):
    from canongraph.docdates.parse import ordinal
    o = ordinal(y, m)
    log.append_event("document_dated", {"doc_id": doc_id, "actor": actor, "date": {
        "label": f"{y}-{m:02d}", "display": f"{y}-{m:02d}", "from_month": o, "to_month": o,
        "precision": "month", "basis": "person"}})
    log.apply_incremental()


def _payload(log):
    import json
    p = log.query("SELECT payload FROM event_log WHERE kind='observation' ORDER BY event_id")
    return [json.loads(r["payload"]) if isinstance(r["payload"], str) else r["payload"] for r in p]


def test_re_dating_a_document_moves_its_anchored_relative_rows(log):
    from canongraph.observations import store as OT
    sid = _org(log)
    _doc(log, "dq", "Quarterly pack. Revenue table follows.")
    _date(log, "dq", 2025, 4)
    OS.record_observation(log, sid, "revenue", "LTM", "actual", 10.0,
                          source=_src("dq", quote="LTM revenue 10"))
    OS.record_observation(log, sid, "revenue", "FY24", "actual", 9.0,
                          source=_src("dq", quote="FY24 revenue 9"))
    assert [s[1] for s in _slots(log)] == ["2024-05..2025-04", "FY24"]
    _date(log, "dq", 2026, 4)                               # a person corrects the date
    assert [s[1] for s in _slots(log)] == ["2025-05..2026-04", "FY24"]
    assert OS.observation_at(log, sid, "revenue", "twelve months to April 2026")["found"]
    assert not OS.observation_at(log, sid, "revenue", "twelve months to April 2025")["found"]
    inc = OT.dump(log._conn)
    log.replay()
    assert OT.dump(log._conn) == inc


def test_record_observation_looks_up_the_documents_date_when_the_writer_omits_it(log):
    sid = _org(log)
    _doc(log, "dq", "Quarterly pack. Revenue table follows.")
    _date(log, "dq", 2025, 4)
    OS.record_observation(log, sid, "revenue", "LTM", "actual", 10.0, source=_src("dq"))
    assert _payload(log)[0]["doc_as_of"] == "2025-04"
    assert [s[1] for s in _slots(log)] == ["2024-05..2025-04"]


def test_an_explicit_doc_as_of_anchors_and_only_a_truly_undated_document_is_unanchored(log):
    sid = _org(log)
    _doc(log, "du", "A note with no date in it at all.")
    from canongraph.docdates import fold
    assert fold.date_of(log, "du") is None
    OS.record_observation(log, sid, "revenue", "LTM", "actual", 1.0, source=_src("du"))
    OS.record_observation(log, sid, "revenue", "YTD", "actual", 2.0, source=_src("du"),
                          doc_as_of="2023-12-31")
    assert "doc_as_of" not in _payload(log)[0]
    assert _payload(log)[1]["doc_as_of"] == "2023-12-31"
    assert sorted(s[1] for s in _slots(log)) == ["FY23", "LTM@du"]


# ── FIX ROUND 1c: a re-dated document re-derives only its own rows ───────────────────────────

def test_re_dating_one_document_among_fifty_re_derives_only_its_rows(log):
    from canongraph.observations import store as OT
    sid = _org(log)
    for i in range(50):
        _doc(log, f"d{i:02d}", f"Pack {i}. Revenue table follows.")
        _date(log, f"d{i:02d}", 2025, 4)
        OS.record_observation(log, sid, "revenue", "LTM", "actual", float(i),
                              source=_src(f"d{i:02d}"))
        OS.record_observation(log, sid, "EBITDA", "FY24", "actual", float(i),
                              source=_src(f"d{i:02d}", quote="EBITDA"))
    before = OT.stats["rederived"]
    _date(log, "d07", 2026, 4)                              # a person re-dates one document
    assert OT.stats["rederived"] - before == 2              # its two rows, not all 100
    got = {(r["doc_id"], r["period"]) for r in log.query(
        "SELECT doc_id, period FROM observation WHERE measure='revenue'")}
    assert ("d07", "2025-05..2026-04") in got and ("d08", "2024-05..2025-04") in got
    inc = OT.dump(log._conn)
    before = OT.stats["rederived"]
    _set_fy(log, 4)                                         # a fiscal change: every row
    assert OT.stats["rederived"] - before == 100
    inc = OT.dump(log._conn)
    log.replay()
    assert OT.dump(log._conn) == inc


def test_a_plain_batch_of_writes_re_derives_only_the_rows_it_inserted(log):
    from canongraph.observations import store as OT
    sid = _org(log)
    for i in range(5):
        OS.record_observation(log, sid, "revenue", "FY25", "actual", float(i),
                              source=_src(f"d{i}"))
    before = OT.stats["rederived"]
    OS.record_observation(log, sid, "revenue", "FY26", "actual", 1.0, source=_src("dz"))
    assert OT.stats["rederived"] - before == 1
