"""cg232 - independent review of cg228: realistic documents on which a setting-aside rule fired wrongly.
Invented names only."""
import pytest
from tests.test_cg228_accuracy4 import _found, _names_of, _put
from tests.test_cg167_overview import S  # noqa: F401

# ── compare.py: a company's own lists are not a comparison study ──────────────────────────────
OWN_LISTS = {
    "vendor_company": ("Vendor register.xlsx", {"Vendors": [["Company", "Service", "Annual spend", "Term"],
        ["Sorrel Software GmbH", "Ledger", 120, 3], ["Hazel Cleaning Ltd", "Cleaning", 80, 2],
        ["Quince Security AG", "Guards", 60, 1], ["Aspen Energy plc", "Power", 200, 5]]}),
    "vendor_supplier": ("Supplier list.xlsx", {"S": [["Supplier", "Category", "Spend 2025"],
        ["Sorrel Software GmbH", "IT", 120], ["Hazel Cleaning Ltd", "FM", 80], ["Quince Security AG", "FM", 60]]}),
    "customers_company": ("Top customers.xlsx", {"Top 10": [["Company", "Revenue 2025", "Share"],
        ["Sorrel Park GmbH", 34, 0.19], ["Hazel Mobility AG", 9, 0.11], ["Quince Garages Ltd", 21, 0.15], ["Aspen Lots plc", 16, 0.12]]}),
    "legal_entities": ("Legal entities.xlsx", {"Entities": [["Company", "Country", "Shareholding %", "Employees"],
        ["Larch Parking B.V.", "Netherlands", 100, 40], ["Birch Garages GmbH", "Germany", 100, 300],
        ["Rowan Parking SAS", "France", 80, 120], ["Elm Lots Ltd", "United Kingdom", 100, 90]]}),
    "group_company": ("Group structure.xlsx", {"G": [["Group company", "Revenue", "EBITDA"],
        ["Birch Garages GmbH", 50, 7], ["Rowan Parking SAS", 30, 4], ["Elm Lots Ltd", 20, 2]]}),
    "consolidation": ("Consolidation FY2025.xlsx", {"Conso": [["EUR m", "Larch Parking B.V.", "Birch Garages GmbH", "Rowan Parking SAS", "Eliminations", "Consolidated"],
        ["Revenue", 40, 50, 30, -5, 115], ["EBITDA", 5, 7, 4, 0, 16], ["Net income", 2, 3, 1, 0, 6]]}),
    "consolidation_short": ("Segment bridge.xlsx", {"Conso": [["EUR m", "Birch Garages", "Rowan Parking", "Elm Lots"],
        ["Revenue", 50, 30, 20], ["EBITDA", 7, 4, 2]]}),
    "teaser_peers": ("Project Larch teaser.xlsx", {"Selected peers": [["Company", "EV/EBITDA", "Revenue growth"],
        ["Sorrel Park GmbH", 9.5, 0.04], ["Hazel Mobility AG", 8.1, 0.06], ["Quince Garages Ltd", 10.2, 0.03]]}),
    "cap_table": ("Cap table.xlsx", {"Cap": [["Shareholder", "Shares", "%"], ["Oak Capital Partners", 600, 0.6],
        ["Maple Ventures", 300, 0.3], ["Management", 100, 0.1]]}),
    "advisers": ("Working group list.xlsx", {"WGL": [["Firm", "Role", "Contact", "Phone"], ["Oak Advisory LLP", "M&A", "A B", 1234],
        ["Hawthorn Legal LLP", "Legal", "C D", 5678], ["Juniper Audit LLP", "FDD", "E F", 9012]]}),
    "operator_sites": ("Operator contracts.xlsx", {"Contracts": [["Operator", "Car parks", "Fee"], ["Sorrel Park GmbH", 12, 3],
        ["Hazel Mobility AG", 4, 1], ["Quince Garages Ltd", 7, 2]]}),
}


@pytest.mark.parametrize("key", list(OWN_LISTS))
def test_a_companys_own_list_of_companies_is_not_set_aside_as_a_comparison(S, tmp_path, key):
    name, sheets = OWN_LISTS[key]
    _put(S, tmp_path, name, sheets)
    assert _names_of(S, _found(S)) == {}


def test_a_peer_table_under_a_plain_company_header_still_counts_when_the_sheet_says_peers(S, tmp_path):
    _put(S, tmp_path, "Operating study.xlsx", {"Peer set": [["Company", "Net sales", "Employees"], ["Quince Forge GmbH", 980, 4100],
                                                              ["Aspen Valves AG", 640, 2900], ["Hazel Pumps plc", 1210, 5200]]})
    assert _names_of(S, _found(S)) == {"Operating study.xlsx": "tables"}


# ── state.py / sites.py: a column about something else does not close or plan a site ─────────
import datetime as dt
from canongraph.overview import state as STATE
from tests.test_cg228_accuracy4 import SITES, TODAY, _cities

SITE_B = [["Munich", "Germany"], ["Lyon", "France"], ["Graz", "Austria"], ["Vienna", "Austria"]]
def _site_tab(extra_head, vals):
    return [["Site", "Country", extra_head]] + [b + [v] for b, v in zip(SITE_B, vals)]

SITE_REGISTERS = {
    "planned_capex": _site_tab("Planned capex (EUR k)", [250, 120, 80, 40]),
    "expected_headcount": _site_tab("Expected headcount 2027", [45, 30, 20, 12]),
    "audit_status": _site_tab("Audit status", ["Closed", "Open", "Closed", "Closed"]),
    "project_status": _site_tab("Project status", ["Closed", "Closed", "In progress", "Closed"]),
    "leaseback": _site_tab("Sale and leaseback", ["Yes", "No", "Yes", "No"]),
    "lease_status": _site_tab("Lease status", ["Renewal planned", "Active", "Expired", "Under negotiation"]),
    "lease_start": _site_tab("Lease start", [dt.datetime(2027, 1, 1), dt.datetime(2015, 1, 1), dt.datetime(2027, 3, 1), dt.datetime(2010, 1, 1)]),
    "temp_closed": _site_tab("Status", ["Open", "Temporarily closed", "Open", "Open"]),
    "ownership": _site_tab("Ownership", ["Owned", "Sold and leased back", "Leased", "Owned"]),
    "close_date_lease": _site_tab("Lease end / close", [dt.datetime(2030, 1, 1), dt.datetime(2031, 1, 1), dt.datetime(2029, 1, 1), dt.datetime(2032, 1, 1)]),
    "status_leaseback": _site_tab("Status", ["Open", "Sold and leased back", "Open", "Open"]),
}

@pytest.mark.parametrize("key", list(SITE_REGISTERS))
def test_a_column_about_something_else_keeps_every_site_current(S, tmp_path, key):
    _put(S, tmp_path, "Site register.xlsx", {"Sites": SITE_REGISTERS[key]})
    r = SITES.find(S._store(), today=TODAY)
    assert _cities(r) == {"Munich", "Lyon", "Graz", "Vienna"} and r["closed"] == []

def test_a_register_whose_every_site_is_closed_still_lists_them_in_the_closed_group(S, tmp_path):
    _put(S, tmp_path, "Disposed sites.xlsx", {"Sites": _site_tab("Status", ["Closed 2023", "Sold", "Closed", "Closed"])})
    r = SITES.find(S._store(), today=TODAY)
    assert _cities(r) == set() and {c["name"] for c in r["closed"]} == {"Munich", "Lyon", "Graz", "Vienna"}


def test_sold_and_leased_back_and_temporarily_closed_are_still_in_use():
    assert STATE.site_state_of_quote("The Lyon plant was sold and leased back in 2021.") is None
    assert STATE.site_state_of_text("Sold and leased back") == "open"
    assert STATE.site_state_of_text("Temporarily closed") == "open"
    assert STATE.site_state_of_quote("The Lyon plant was sold in 2021.") == "closed"


# ── factsheet.py / state.py: a system in use today stays a system in use ───────────────────────
from canongraph.overview import factsheet as F
from tests.test_cg228_accuracy4 import KEYS, _names, _srow, _tables


@pytest.mark.parametrize("state", ["To be retired in 2028", "Legacy - to be replaced", "Legacy", "Upgrade planned", "Planned upgrade to v12",
                                   "Phase-out planned 2027", "End of life", "EOL, still running", "Retiring", "Live since 2019",
                                   "Go-live 2021", "In production, migration planned", "Will be replaced by Hartmoor Planning in 2027",
                                   "Rolled out; roll-out to further sites planned"])
def test_a_system_that_will_be_retired_or_upgraded_is_in_use_today(state):
    t = _tables(_srow("a", "Oakmoor Reports", state))
    assert _names(t["t_systems"]) == ["Oakmoor Reports"] and "t_systems_closed" not in t


@pytest.mark.parametrize("state,cls", [("Decommissioned 2024", "retired"), ("Legacy, decommissioned in 2023", "retired"),
                                       ("Retired", "retired"), ("Planned", "planned"), ("Pilot", "planned"), ("In implementation", "planned")])
def test_a_system_retired_or_only_planned_is_still_set_apart(state, cls):
    t = _tables(_srow("a", "Oakmoor Reports", state))
    assert t["t_systems_closed"][0]["state_class"] == cls


@pytest.mark.parametrize("quote", ["Quillon CRM went live in 2023 and the old system was decommissioned.",
                                   "Quillon CRM replaced Sorrel Desk, which was retired in 2023.",
                                   "Alderline ERP is to be replaced by Hartmoor Planning in 2028.",
                                   "Alderline ERP is end-of-life and will be retired once Hartmoor Planning is live."])
def test_a_quote_about_another_systems_retirement_or_a_future_one_keeps_the_row(quote):
    t = _tables(_srow("a", "Quillon CRM" if quote.startswith("Q") else "Alderline ERP", None, quote))
    assert len(t["t_systems"]) == 1 and "t_systems_closed" not in t


@pytest.mark.parametrize("doc", ["Larch Tech DD proposal.pdf", "Willowbank support renewal offer.pdf", "Hosting contract renewal - quotation.pdf",
                                 "IT strategy proposal 2026.pptx", "Aspen licence renewal quote.pdf"])
def test_an_advisers_proposal_or_a_renewal_offer_does_not_remove_the_system(doc):
    keys = [{"doc_id": "v", "name": doc, "priority": 0}]
    t = F.merge_tables(keys, {"v": {"answers": [_srow("v", "Aspen Suite")[1]]}})
    assert _names(t["t_systems"]) == ["Aspen Suite"] and "t_systems_closed" not in t


# ── systems.py: two makers' products of one kind are two systems ──────────────────────────────
from canongraph.overview import systems as SY


def _sysrow(name, doc, vendor=None, category=None):
    return {"fields": {"name": name, "vendor": vendor, "category": category}, "doc_id": doc, "document": doc,
            "where": "p.1", "quote": name}


def test_another_makers_product_of_the_same_kind_is_not_merged():
    rows = [_sysrow("Hazel Payroll Cloud", "list.xlsx", vendor="Hazel", category="hr"), _sysrow("Hazel Time", "list.xlsx", vendor="Hazel"),
            _sysrow("Oak Payroll", "report.pptx", vendor="Oak", category="hr"), _sysrow("Oak Rostering", "report.pptx", vendor="Oak")]
    assert sorted(r["fields"]["name"] for r in SY.merge_short_names(rows, rows)) == \
        ["Hazel Payroll Cloud", "Hazel Time", "Oak Payroll", "Oak Rostering"]


def test_two_vendor_cells_that_differ_keep_two_systems():
    rows = [_sysrow("Hazel Payroll Cloud", "list.xlsx", vendor="Hazel", category="hr"),
            _sysrow("Payroll", "report.pptx", vendor="Rowan Services", category="hr")]
    assert len(SY.merge_short_names(rows, rows)) == 2


def test_the_same_maker_long_and_short_still_merges():
    rows = [_sysrow("Hazel Payroll Cloud", "list.xlsx", vendor="Hazel", category="hr"), _sysrow("Hazel Time", "list.xlsx", vendor="Hazel"),
            _sysrow("Hazel Payroll", "report.pptx", vendor="Hazel", category="hr")]
    got = SY.merge_short_names(rows, rows)
    assert sorted(r["fields"]["name"] for r in got) == ["Hazel Payroll Cloud", "Hazel Time"]


# ── pnl.py / text.py: forecast years from a model in another scale, and labelled in the text ────
from canongraph.overview import text as TX
from tests.test_cg228_accuracy4 import _anchor, _both, _cols, _wb


def _model_in_thousands(tmp_path):
    full = ("Net sales", "Cost of goods sold", "Gross profit", "Sales", "EBITDA", "EBIT")
    years = ("FY2023A", "FY2024A", "FY2025A", "FY2026F", "FY2027F", "FY2028F")
    rows = [["Model"], ["EUR k"], [], ["Line item"] + list(years)]
    for lab in ("Net sales", "Gross profit", "EBITDA", "EBIT", "Sales"):
        i = full.index(lab)
        rows.append([lab] + [(1000 + 100 * n - 150 * i) * 1000 for n, _y in enumerate(years)])
    return _wb(tmp_path, "Model v3.xlsx", {"Base case": rows})


def test_a_model_in_thousands_gives_its_forecast_in_the_statements_millions(S, tmp_path):
    res = _both(S, tmp_path, _anchor(tmp_path), _model_in_thousands(tmp_path))
    assert _cols(res)[-1] == ("FY2028", "forecast")
    ns = next(ln for ln in res["lines"] if ln["id"] == "net_sales")
    c = ns["cells"]["FY2027"]
    assert c["value"] == 1400 and c["unit"] == "EUR m" and c["value_as_written"] == 1400000
    assert {(x or {}).get("unit") for x in ns["cells"].values()} == {"EUR m"}


def test_the_session_text_says_which_years_are_forecast():
    ov = {"header": {"project": "P"}, "financials": {"periods": ["FY2025", "FY2026"], "metrics": [
        {"label": "Net sales", "unit": "EUR m", "cells": {
            "FY2025": {"value": "1,200", "basis": "actual", "source": {"document": "Annual report.xlsx", "where": "B5"}},
            "FY2026": {"value": "1,300", "basis": "forecast", "source": {"document": "Model v3.xlsx", "where": "E5"}}}}]}}
    line = next(ln for ln in TX.lines(ov) if ln.startswith("- Net sales"))
    assert "FY2026 forecast 1,300" in line and "FY2025 1,200" in line and "Annual report" in line and "Model v3" not in line


# ── state.py: "example" alone does not make a page an illustration ─────────────────────────────
import json as _json
from canongraph.overview import questions as Q


@pytest.mark.parametrize("heading", ["Example customers", "Examples of our sites", "Selected customer examples", "Beispielhafte Kunden",
                                     "Exemples de clients"])
def test_a_page_headed_example_customers_keeps_its_figures(heading):
    quote = "Revenue of EUR 500m in 2025"
    full = f"Intro text about the company.\n\nSlide 4\n\n{heading}\n\n{quote}\n\nSlide 5\n\nOther"
    reply = _json.dumps({"answers": [{"id": "revenue", "value": "EUR 500m", "period": "2025", "basis": "actual", "quote": quote}]})
    kept, drops = F.check(reply, Q.by_id("deal"), full)
    assert len(kept) == 1 and not drops.get("illustrative")


@pytest.mark.parametrize("heading", ["Worked example", "Example calculation of savings", "Sample data", "Rechenbeispiel"])
def test_an_example_calculation_is_still_an_illustration(heading):
    assert STATE.illustrative(heading)


# ── calls/digest.py: a question, reported speech, a feeling or a capability is no action item ───
from canongraph.calls import digest as DG
from tests.test_cg228_accuracy4 import _turns


@pytest.mark.parametrize("text", ["I've got that feeling the churn is higher than they say.", "Should I send it to the whole group?",
                                  "Shall we review the numbers again?", "He said I'll send it, but nothing came.",
                                  "We can handle twice the volume in Graz.", "We can run the plant at ninety percent.",
                                  "Can we check the margin bridge?"])
def test_a_question_reported_speech_a_feeling_or_a_capability_is_no_action_item(text):
    _dec, acts = DG.call_cues(_turns(("Joris", text)))
    assert acts == []


@pytest.mark.parametrize("text", ["I'll send the bridge by Friday.", "We can send the revised plan by Friday.", "Let me check that and come back.",
                                  "Next steps: Mara to send the lease list."])
def test_a_real_commitment_is_still_an_action_item(text):
    _dec, acts = DG.call_cues(_turns(("Joris", text)))
    assert len(acts) == 1


# ── people.py: a second title that cannot be dated is kept, not lost ─────────────────────────
from canongraph.overview import people as PE


@pytest.mark.parametrize("stamps", [{}, {"a": ((2026, 1, 5), None), "b": ((2026, 1, 5), None)}, {"a": ((2026, 1, 5), None), "b": (None, None)}])
def test_a_person_with_two_titles_that_cannot_be_ordered_keeps_both(stamps):
    items = [{"name": "Mara Quist", "role": r, "org": "Larch", "doc_id": d, "document": d, "where": "p.1", "quote": "Mara Quist"}
             for r, d in (("Chief Financial Officer", "a"), ("Managing Director", "b"))]
    out = PE.from_facts({"key_people": {"kind": "people", "items": items}}, stamps)
    assert len(out) == 1 and out[0]["role"] == "Chief Financial Officer" and out[0]["also_roles"] == ["Managing Director"]


# ── factsheet.py: the company's figure "with its subsidiaries" is the company's ───────────────
@pytest.mark.parametrize("quote", ["Consolidated revenue of Larch and its subsidiaries reached EUR 500m",
                                   "Group revenue, including all subsidiaries, was EUR 500m",
                                   "Der Konzernumsatz einschliesslich der Tochtergesellschaften betrug EUR 500m"])
def test_a_figure_for_the_company_with_its_subsidiaries_stands(quote):
    from tests.test_cg228_accuracy4 import _num, _rev
    f = _rev(None, _num("a", "EUR 500m", quote), _num("b", "EUR 120m", "Revenue was EUR 120m", start=3))
    assert f["value"] == "EUR 500m"


# ── sites.py: a small ordinary-word town is placed only in the country its own row names ───────
def test_a_small_town_is_not_placed_in_another_country_than_its_row_names():
    from canongraph.overview import geo
    ents = geo.places_named("march", pop=True)
    iso = next(x[0] for x in ents)
    other = "de" if iso != "de" else "fr"
    assert SITES.place_by_name("March plant", [{iso}], small_ok=True) is not None
    assert SITES.place_by_name("March plant", [{other}, {iso}], small_ok=True) is None


# ── ask.py / summary.py: a fact-sheet prompt change does not re-ask the person's questions ─────
def test_the_persons_questions_and_the_summary_keep_their_keys_across_a_fact_sheet_prompt_change(monkeypatch):
    import hashlib
    from canongraph.overview import ask as A, summary as SU
    want_q = hashlib.sha256(_json.dumps([4, "Who is the landlord?", "value"]).encode()).hexdigest()[:16]
    lines = [{"qid": "revenue", "value": "EUR 5m", "period": "FY2025", "quote": "q", "doc_id": "d"}]
    body = [["revenue", "EUR 5m", "FY2025", "q", "d"]]
    want_s = hashlib.sha256(_json.dumps([4, body], ensure_ascii=False).encode()).hexdigest()[:20]
    for v in (4, 5, 6):
        monkeypatch.setattr(F, "PROMPT_VERSION", v)
        assert A.qhash("Who is the landlord?", "value") == want_q
        assert SU.version(lines) == want_s


def test_a_rollout_tracker_by_site_keeps_its_sites_current(S, tmp_path):
    rows = [["Site", "Country", "System", "Go-live status"], ["Munich", "Germany", "Hazel Payroll", "Planned"],
            ["Lyon", "France", "Hazel Payroll", "Live"], ["Graz", "Austria", "Hazel Payroll", "Planned"], ["Vienna", "Austria", "Hazel Payroll", "Closed"]]
    _put(S, tmp_path, "Site rollout.xlsx", {"Sites": rows})
    r = SITES.find(S._store(), today=TODAY)
    assert _cities(r) == {"Munich", "Lyon", "Graz", "Vienna"} and r["closed"] == []
