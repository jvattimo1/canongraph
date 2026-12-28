"""cg214 - independent review of cg213: defects found on documents that are not the eval room.
Invented data only; each test fails without its fix."""
from canongraph.overview import factsheet as F


# ── deal type: a closed-list word must not be read into a quote that says the opposite ─────

def test_a_majority_stake_is_never_shown_as_a_minority_stake():
    assert F.deal_type_of("majority stake", "the acquisition of a majority stake in Ostra Pumps") != "minority stake"
    assert F.deal_type_of("minority stake", "Fenwick Capital buys a 70% majority stake from the previous owners") is None
    assert F.deal_type_of("minority stake", "a minority stake of 25% offered to a growth investor") == "minority stake"


def test_listing_in_another_sense_is_not_an_ipo():
    assert F.deal_type_of("IPO", "the vendor listing of all supply contracts is attached") is None
    assert F.deal_type_of("IPO", "a stock exchange listing on Euronext in 2027") == "IPO"
    assert F.deal_type_of("IPO", "an initial public offering is being prepared") == "IPO"


# ── contract lists: a customer list stays out; an amount is an annual cost only when it says so ──

from canongraph.overview import contracts as CT  # noqa: E402


def _cols(*pairs):
    import re
    return [{"label": l, "name": re.sub(r"[^a-z0-9]+", "_", l.lower()).strip("_"), "type": t} for l, t in pairs]


def test_a_customer_contract_list_named_so_in_its_title_is_not_a_vendor_list():
    cl = CT.classify(_cols(("Contract", "TEXT"), ("Annual value (EUR k)", "REAL"), ("End date", "DATE")), "Top customer contracts")
    assert cl is None or cl["kind"] == "customers"
    cl = CT.classify(_cols(("Agreement", "TEXT"), ("Fee p.a. (CHF k)", "REAL"), ("Expiry", "DATE")), "Kundenverträge", "Kunden")
    assert cl is None or cl["kind"] == "customers"


def test_an_amount_that_is_not_annual_is_not_shown_as_an_annual_cost():
    for cols in (_cols(("Supplier", "TEXT"), ("Invoice no", "TEXT"), ("Amount (EUR)", "REAL"), ("Invoice date", "DATE")),
                 _cols(("Vendor", "TEXT"), ("Total contract value (EUR k)", "REAL"), ("Term end", "DATE")),
                 _cols(("Supplier", "TEXT"), ("Monthly fee (EUR)", "REAL"), ("Renewal", "DATE")),
                 _cols(("Supplier", "TEXT"), ("Part", "TEXT"), ("Unit price (EUR)", "REAL"))):
        cl = CT.classify(cols, "Purchasing")
        assert cl is None or cl.get("amount") is None, cols


def test_an_annual_amount_is_read_in_english_german_and_french():
    for cols in (_cols(("Vendor", "TEXT"), ("Annual cost (EUR k)", "REAL"), ("Renewal date", "DATE")),
                 _cols(("Lieferant", "TEXT"), ("Jährliche Kosten (TEUR)", "REAL"), ("Vertragsende", "DATE")),
                 _cols(("Fournisseur", "TEXT"), ("Coût annuel (k€)", "REAL"), ("Date d'échéance", "DATE")),
                 _cols(("Supplier", "TEXT"), ("Spend p.a. (GBP m)", "REAL"))):
        cl = CT.classify(cols, "Contracts")
        assert cl and cl["kind"] == "vendors" and cl["amount"], cols
    assert CT.unit_of("Jährliche Kosten (TEUR)") == "EUR k"


def test_a_cost_taken_from_a_passage_keeps_the_passage_as_its_source():
    prose = [{"fid": "f1", "fields": {"name": "Ostra Hosting", "purpose": "hosting", "annual_cost": "EUR 0.3m"},
              "quote": "Ostra Hosting costs EUR 0.3m a year", "doc_id": "memo", "document": "Memo.pdf", "where": "p. 4"}]
    tab = [{"fid": "ct_1", "fields": {"name": "Ostra Hosting GmbH", "renewal": "2027-06-30"}, "quote": "Ostra Hosting GmbH | 2027-06-30",
            "doc_id": "list", "document": "List.xlsx", "where": "A2", "cells": {}}]
    from canongraph.overview import page as PG
    v = PG.vendors(CT.merge_vendors(prose, tab))[0]
    assert v["renewal"]["value"] == "2027-06-30"
    assert v["annual_cost"] is None or v["annual_cost"]["source"]["doc_id"] == "memo"


# ── the one line composed by rule ─────────────────────────────────────────────────────────

from canongraph.overview import summary as SM  # noqa: E402


def _line(qid, value, period=None):
    return {"fid": qid, "qid": qid, "value": value, "period": period, "quote": f"{value} {period or ''}", "doc_id": "d"}


def test_the_rule_line_does_not_write_the_company_name_twice():
    for name, what in (("Ostra Pumps GmbH", "Ostra Pumps designs and builds dosing pumps"),
                       ("Vellin SAS", "Vellin conçoit des capteurs industriels")):
        r = SM.by_rule([_line("company_name", name), _line("what_it_does", what), _line("revenue", "EUR 84m", "FY2025")])
        first = what.split()[0]
        assert r and r["text"].count(first) == 1, r


def test_the_rule_line_never_states_a_plan_figure_or_a_bare_number_as_the_years_revenue():
    r = SM.by_rule([_line("company_name", "Ostra Pumps GmbH"), _line("what_it_does", "builds dosing pumps"),
                    _line("revenue", "EUR 95m", "2026 budget")])
    assert r and "95" not in r["text"]
    r = SM.by_rule([_line("company_name", "Ostra Pumps GmbH"), _line("what_it_does", "builds dosing pumps"),
                    _line("revenue", "84", "FY2025")])
    assert r and "84" not in r["text"]


# ── the scorer: a year in the one line must be the year of a key figure ─────────────────────

def test_the_scorer_marks_a_one_line_figure_with_the_wrong_year_wrong():
    import importlib.util
    import os
    import sys
    here = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "scripts", "eval", "overview")

    def load(name):
        # by path, under its own name: another eval round has a module called `score` too, and a
        # plain `import score` took whichever the test run had imported first
        spec = importlib.util.spec_from_file_location("cg214_" + name, os.path.join(here, name + ".py"))
        sys.path.insert(0, here)
        try:
            mod = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(mod)
        finally:
            sys.path.remove(here)
        return mod
    MR = load("make_room")
    SC = load("score")
    key = MR.build(None)
    line = "Linden Hydraulics GmbH develops hydraulic pumps, EUR 1,075m in {}"
    ok = SC.one_line_section(key, {"one_line": {"value": line.format(2025)}}, [])
    bad = SC.one_line_section(key, {"one_line": {"value": line.format(2022)}}, [])
    assert ok.right and not ok.wrong
    assert bad.wrong and not bad.right
