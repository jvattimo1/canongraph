"""cg213 item 5 - vendor and contract lists read from the tables (no model). Invented workbooks."""
import pytest

from canongraph.overview import build as BD, contracts as CT, page as PG
from tests.test_cg167_overview import S, Fake, _on  # noqa: F401
from tests.test_cg186_overview_sites import _put


def _cols(*pairs):
    import re
    return [{"label": l, "name": re.sub(r"[^a-z0-9]+", "_", l.lower()).strip("_"), "type": t} for l, t in pairs]


@pytest.mark.parametrize("cols,title,kind,expect", [
    (_cols(("Vendor", "TEXT"), ("What it supplies", "TEXT"), ("Annual cost (EUR k)", "INTEGER"), ("Renewal date", "DATE")),
     "Contracts", "vendors", {"amount": "annual_cost_eur_k", "end": "renewal_date"}),
    (_cols(("Supplier", "TEXT"), ("Service", "TEXT"), ("Annual spend (USD m)", "REAL"), ("Contract end", "DATE")),
     "Spend", "vendors", {"amount": "annual_spend_usd_m", "end": "contract_end"}),
    (_cols(("Counterparty agreement", "TEXT"), ("Fee", "REAL")), "Agreements", None, None),
])
def test_a_contract_list_is_told_by_its_headers(cols, title, kind, expect):
    cl = CT.classify(cols, title)
    if kind is None:
        assert cl is None or cl["kind"] == "vendors"
        return
    assert cl["kind"] == kind and all(cl[k] == v for k, v in expect.items())


@pytest.mark.parametrize("cols,title", [
    (_cols(("Application", "TEXT"), ("Site", "TEXT"), ("Vendor", "TEXT"), ("Owner", "TEXT")), "Applications"),
    (_cols(("Product", "TEXT"), ("Supplier", "TEXT"), ("Go-live", "TEXT"), ("Owner", "TEXT")), "Systems")])
def test_an_application_list_with_a_vendor_column_is_not_a_contract_list(cols, title):
    assert CT.classify(cols, title) is None


def test_a_customer_list_is_not_a_vendor_list():
    cl = CT.classify(_cols(("Customer", "TEXT"), ("Share of net sales (%)", "REAL"), ("Contract expiry", "DATE")), "Customers")
    assert cl["kind"] == "customers"
    cl = CT.classify(_cols(("Client", "TEXT"), ("Annual revenue (EUR m)", "REAL"), ("Contract end", "DATE")), "Clients")
    assert cl["kind"] == "customers"


def test_same_vendor_under_two_spellings():
    assert CT.same_vendor("SAP SE", "SAP") and CT.same_vendor("Siemens AG", "Siemens Digital Industries")
    assert not CT.same_vendor("Oracle", "Orange") and CT.same_vendor("Cisco", "Cisco Systems and Co")


LIST1 = [["Vendor", "What it supplies", "Annual cost (EUR k)", "Renewal date", "Owner"],
         ["Acme Software GmbH", "ERP licences", 4200, "2027-03-31", "IT"],
         ["Birch Cloud Ltd", "Hosting", 910, "2026-12-01", "IT"]]
LIST2 = [["Supplier", "Service", "Annual spend (USD m)", "Contract end"],
         ["Cobalt Telecom", "Network", 1.5, "2028-06-30"],
         ["Dune Analytics", "BI licences", 0.4, "2027-01-15"]]


@pytest.mark.parametrize("name,rows,first,cost,unit,end,cell", [
    ("c1.xlsx", LIST1, "Acme Software GmbH", "4200", "EUR k", "2027-03-31", "C2"),
    ("c2.xlsx", LIST2, "Cobalt Telecom", "1.5", "USD m", "2028-06-30", "C2")])
def test_each_row_gives_vendor_what_cost_unit_end_with_cells(S, tmp_path, name, rows, first, cost, unit, end, cell):
    _put(S, tmp_path, name, {"Contracts": rows})
    got = CT.find(S._store())["vendors"]
    r = next(x for x in got if x["fields"]["name"] == first)
    assert r["fields"]["annual_cost"] == cost and r["fields"]["renewal"] == end and r["unit"] == unit
    assert r["cells"]["annual_cost"]["where"].endswith(cell) and r["cells"]["annual_cost"]["document"] == name
    v = PG.vendors([r])[0]
    assert v["annual_cost"]["value"] == cost and v["annual_cost"]["unit"] == unit
    assert v["annual_cost"]["source"]["where"].endswith(cell) and v["renewal"]["value"] == end


def test_the_application_list_gives_no_vendor_rows(S, tmp_path):
    _put(S, tmp_path, "apps.xlsx", {"Apps": [["Application", "Site", "Vendor"], ["Ledger", "Graz", "Acme"], ["Planner", "Lyon", "Birch"]]})
    assert CT.find(S._store())["vendors"] == []


def test_a_document_of_another_company_or_an_older_version_is_left_out(S, tmp_path):
    _put(S, tmp_path, "c1.xlsx", {"Contracts": LIST1})
    assert CT.find(S._store(), excluded_docs=["c1.xlsx"])["vendors"] == []
    assert CT.find(S._store(), older_docs=["c1.xlsx"])["vendors"] == []


def test_the_table_wins_and_the_same_vendor_is_one_row():
    prose = [{"fid": "f1", "fields": {"name": "Acme Software", "purpose": "ERP vendor", "annual_cost": "9"}, "quote": "q", "doc_id": "d", "document": "D"},
             {"fid": "f2", "fields": {"name": "Zeta Corp", "purpose": "CRM"}, "quote": "q", "doc_id": "d", "document": "D"}]
    tab = [{"fid": "ct_1", "fields": {"name": "Acme Software GmbH", "annual_cost": "4200", "renewal": "2027-03-31"}, "quote": "x", "doc_id": "t", "document": "T", "unit": "EUR k", "cells": {}}]
    out = CT.merge_vendors(prose, tab)
    assert [r["fields"]["name"] for r in out] == ["Acme Software GmbH", "Zeta Corp"]
    assert out[0]["fields"]["annual_cost"] == "4200" and out[0]["fields"]["purpose"] == "ERP vendor" and out[0]["doc_id"] == "t"
