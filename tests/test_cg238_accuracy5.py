"""cg238 - Overview accuracy, round 5. Invented data only (plant and tree names). For every rule: the
cases it must change AND the ordinary documents on which it must NOT fire."""
import pytest

from canongraph.overview import factsheet as F, pnl as PL
from tests.test_cg167_overview import S  # noqa: F401
from tests.test_cg185_overview_pnl import _wb

TY = 2026


def _run(S):
    return PL.pnl(F.store_of(S), None, today_year=TY)


def _line(res, lid):
    return next((ln for ln in res["lines"] if ln["id"] == lid), None)


# ── item 1: a statement with the years down the rows ───────────────────────────────────────

def _merged(tmp_path, name, rows, merges=(), sheet="Annual figures"):
    import openpyxl
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = sheet
    for r in rows:
        ws.append(list(r))
    for m in merges:
        ws.merge_cells(m)
    p = tmp_path / name
    wb.save(p)
    return str(p)


def test_years_down_the_rows_unit_in_the_title_merged_group_headers(S, tmp_path):  # noqa: F811
    rows = [["Birchfield Pumps - income statement, in thousands of EUR"], [],
            ["", "Revenue and margin", None, None, "Operating costs", None, None],
            ["Year", "Net sales", "Cost of goods sold", "Gross profit", "Marketing", "G&A", "EBITDA"],
            [2022, 1000, -600, 400, -50, -60, 120], [2023, 1100, -640, 460, -55, -62, 150],
            [2024, 1200, -700, 500, -60, -64, 170]]
    S.ingest_file(_merged(tmp_path, "Birchfield model.xlsx", rows, ["B3:D3", "E3:G3"]))
    res = _run(S)
    assert [p["id"] for p in res["periods"]] == ["FY2022", "FY2023", "FY2024"]
    c = _line(res, "net_sales")["cells"]["FY2023"]
    assert c["value"] == 1100 and c["unit"] == "EUR k" and c["cell"] == "Annual figures!B6"
    assert c["basis"] == "actual" and c["sheet"] == "Annual figures"
    assert _line(res, "ebitda")["cells"]["FY2024"]["cell"] == "Annual figures!G7"
    assert _line(res, "g_and_a")["cells"]["FY2022"]["value"] == -60


@pytest.mark.parametrize("title,unit", [("Alder Mills (in Mio.)", "m"), ("Alder Mills, EUR k", "EUR k"),
                                        ("Alder Mills (000)", "k"), ("Aulne SA - en milliers d'euros", "EUR k"),
                                        ("Alder GmbH, Angaben in Tsd. EUR", "EUR k")])
def test_the_unit_comes_from_the_title_in_other_wordings(S, tmp_path, title, unit):  # noqa: F811
    rows = [[title], ["Geschäftsjahr", "EBITDA", "Umsatzerlöse", "Materialaufwand", "Rohertrag", "Personalaufwand"],
            ["FY2023", 90, 900, -500, 400, -200], ["FY2024", 100, 950, -520, 430, -210]]
    S.ingest_file(_merged(tmp_path, "Alder.xlsx", rows, sheet="GuV"))
    res = _run(S)
    assert _line(res, "net_sales")["cells"]["FY2024"]["unit"].endswith(unit)
    assert _line(res, "net_sales")["cells"]["FY2024"]["value"] == 950


def test_columns_with_their_own_unit_keep_it_over_the_title(S, tmp_path):  # noqa: F811
    rows = [["Hazel Works - figures in thousands"], ["Year", "Net sales (EUR m)", "EBITDA (EUR m)", "EBIT (EUR m)", "Gross profit (EUR m)"],
            [2023, 12.5, 2.1, 1.4, 5.5], [2024, 13.1, 2.4, 1.6, 5.9]]
    S.ingest_file(_merged(tmp_path, "Hazel.xlsx", rows, sheet="Summary"))
    res = _run(S)
    assert _line(res, "net_sales")["cells"]["FY2024"]["unit"] == "EUR m"


def test_a_cell_written_with_its_own_scale_does_not_take_the_titles(S, tmp_path):  # noqa: F811
    rows = [["Hazel Works - in thousands"], ["Year", "Net sales", "EBITDA", "EBIT", "Gross profit"],
            [2023, "€1.5m", "€0.2m", "€0.1m", "€0.6m"], [2024, "€1.7m", "€0.3m", "€0.2m", "€0.7m"]]
    S.ingest_file(_merged(tmp_path, "Hazel.xlsx", rows, sheet="Summary"))
    res = _run(S)
    assert _line(res, "net_sales")["cells"]["FY2024"]["unit"] in (None, "EUR", "€")


def test_budget_and_forecast_years_keep_their_basis(S, tmp_path):  # noqa: F811
    rows = [["Spruce - EUR k"], ["Period", "Net sales", "Gross profit", "EBITDA", "EBIT"],
            ["2024A", 500, 200, 80, 60], ["2025A", 550, 220, 90, 70], ["2026B", 600, 250, 100, 80]]
    S.ingest_file(_merged(tmp_path, "Spruce.xlsx", rows, sheet="Plan"))
    res = _run(S)
    assert [p["basis"] for p in res["periods"]] == ["actual", "actual", "budget"]


@pytest.mark.parametrize("name,rows", [
    ("headcount", [["Headcount by year"], ["Year", "Plant A", "Plant B", "Plant C", "Plant D"],
                   [2022, 40, 50, 60, 10], [2023, 42, 51, 61, 11], [2024, 43, 52, 62, 12]]),
    ("capex", [["Capex schedule, EUR k"], ["Year", "Maintenance capex", "Growth capex", "IT capex", "Land"],
               [2023, 100, 50, 20, 0], [2024, 110, 60, 25, 10], [2025, 120, 70, 30, 10]]),
    ("loan", [["Loan amortisation"], ["Year", "Opening balance", "Interest", "Principal", "Closing balance"],
              [2024, 1000, 50, 100, 900], [2025, 900, 45, 100, 800], [2026, 800, 40, 100, 700]]),
    ("country", [["Sales by country, EUR k"], ["Year", "Germany", "France", "Spain", "Italy"],
                 [2023, 400, 300, 200, 100], [2024, 420, 310, 210, 110], [2025, 440, 320, 220, 120]]),
    ("revenue and ebitda only", [["Key figures, EUR k"], ["Year", "Revenue", "EBITDA", "Employees"],
                                 [2023, 400, 40, 30], [2024, 420, 45, 31], [2025, 440, 50, 32]]),
])
def test_a_table_of_years_that_is_no_statement_is_not_read(S, tmp_path, name, rows):  # noqa: F811
    S.ingest_file(_merged(tmp_path, f"{name}.xlsx", rows, sheet="Data"))
    assert _run(S) is None


def test_a_column_of_ids_is_not_a_period_column(S, tmp_path):  # noqa: F811
    rows = [["Ledger"], ["Id", "Net sales", "Gross profit", "EBITDA", "EBIT"],
            [2031, 5, 4, 3, 2], [2010, 5, 4, 3, 2], [2044, 5, 4, 3, 2]]
    S.ingest_file(_merged(tmp_path, "ledger.xlsx", rows, sheet="Data"))
    assert _run(S) is None


def test_the_ordinary_orientation_is_unchanged(S, tmp_path):  # noqa: F811
    from tests.test_cg185_overview_pnl import PNL_ROWS
    S.ingest_file(_wb(tmp_path, "Sorrel model.xlsx", {"P&L": PNL_ROWS}))
    res = _run(S)
    assert _line(res, "net_sales")["cells"]["FY2024"]["cell"] == "P&L!C5"


# ── items 2 and 5: people named in tables, and whose people ────────────────────────────────

from canongraph.overview import people as PE  # noqa: E402


def _people(S, tmp_path, name, rows, sheet="Team", company=("Birchfield Pumps GmbH",), avoid=("Cedar Holding AG",)):
    S.ingest_file(_merged(tmp_path, name, rows, sheet=sheet))
    return PE.table_people(F.store_of(S), [], [], list(company), avoid=list(avoid))


@pytest.mark.parametrize("sheet,rows", [
    ("Management team", [["Name", "Position", "Since", "Location"], ["Anna Birke", "Chief Executive Officer", 2015, "Linz"],
                         ["Tomas Eiche", "Chief Financial Officer", 2018, "Linz"], ["Rosa Linde", "Head of Operations", 2020, "Graz"]]),
    ("Organisation", [["Title", "Name", "Reports to", "Function"], ["Managing Director", "Peter Ahorn", "", "Management"],
                      ["Finance Director", "Ute Buche", "Peter Ahorn", "Finance"], ["Plant Manager", "Karl Erle", "Peter Ahorn", "Operations"]]),
    ("Leitung", [["Mitarbeiter", "Funktion", "Gesellschaft"], ["Dr. Hans Ulme", "Geschäftsführer", "Birchfield Pumps GmbH"],
                 ["Eva Kiefer", "Leiterin Vertrieb", "Birchfield Pumps GmbH"]]),
])
def test_a_management_table_gives_the_people_cited_to_their_rows(S, tmp_path, sheet, rows):  # noqa: F811
    got = _people(S, tmp_path, "Birchfield org.xlsx", rows, sheet=sheet)
    assert len(got) == len(rows) - 1
    assert all(g["where"].startswith(sheet) and g["doc_id"] == "Birchfield org.xlsx" for g in got)
    assert got[0]["role"] and got[0]["name"].split()[0] in rows[1][0] + rows[1][1]


@pytest.mark.parametrize("sheet,rows", [
    ("Customer contacts", [["Name", "Position", "Customer"], ["Ida Esche", "Purchasing Manager", "Hornbeam Ltd"], ["Paul Kiefer", "Head of Quality", "Hornbeam Ltd"]]),
    ("Vendor contacts", [["Name", "Role", "Vendor"], ["Ida Esche", "Account Manager", "Rowan Soft"], ["Paul Kiefer", "Support Lead", "Rowan Soft"]]),
    ("Working group", [["Name", "Role", "Firm"], ["Ida Esche", "Partner", "Sorrel Partners"], ["Paul Kiefer", "Associate", "Hawthorn LLP"]]),
    ("Signatories", [["Name", "Title", "Date"], ["Ida Esche", "Director", "2026-01-02"], ["Paul Kiefer", "Chief Executive Officer", "2026-01-02"]]),
    ("Attendees", [["Name", "Role", "Organisation"], ["Ida Esche", "Director", "Birchfield Pumps GmbH"], ["Paul Kiefer", "Manager", "Birchfield Pumps GmbH"]]),
    ("Group board", [["Name", "Position"], ["Ida Esche", "Chairwoman"], ["Paul Kiefer", "Chief Executive Officer"]]),
    ("Contacts", [["Name", "Role", "Company"], ["Ida Esche", "Partner", "Cedar Holding AG"], ["Paul Kiefer", "Manager", "Sorrel Partners"]]),
    ("Experts", [["Name", "Role"], ["Ida Esche", "Industry expert"], ["Paul Kiefer", "Market expert"]]),
])
def test_other_parties_lists_are_not_the_companys_people(S, tmp_path, sheet, rows):  # noqa: F811
    assert _people(S, tmp_path, "list.xlsx", rows, sheet=sheet) == []


def test_ordinary_tables_with_a_name_and_a_role_but_no_people_context_are_not_read(S, tmp_path):  # noqa: F811
    assert _people(S, tmp_path, "tasks.xlsx", [["Name", "Role"], ["Ida Esche", "Reviewer"], ["Paul Kiefer", "Approver"]], sheet="Tasks") == []
    # a product list: names that are not people's names
    assert _people(S, tmp_path, "prod.xlsx", [["Name", "Title", "Reports to"], ["Pump 100", "Hydraulic pump", "x"], ["Valve 22 Pro", "Valve", "y"]], sheet="Team") == []
    # a roster of departments under "function" is not a list of titles
    assert _people(S, tmp_path, "dep.xlsx", [["Name", "Function"], ["Ida Esche", "Finance"], ["Paul Kiefer", "Finance"]], sheet="Team") == []


def test_a_row_with_another_organisation_is_left_out(S, tmp_path):  # noqa: F811
    got = _people(S, tmp_path, "mix.xlsx", [["Name", "Position", "Company"], ["Ida Esche", "Chief Executive Officer", "Birchfield Pumps GmbH"],
                                            ["Paul Kiefer", "Group CFO", "Cedar Holding AG"]], sheet="Leadership")
    assert [g["name"] for g in got] == ["Ida Esche"]


def test_table_people_merge_with_the_models_and_the_newest_title_stands(S, tmp_path):  # noqa: F811
    facts = {"key_people": {"kind": "people", "items": [
        {"name": "Anna Birke", "role": "CEO", "org": "Birchfield Pumps", "document": "Memo.docx", "doc_id": "m", "where": "p.2", "quote": "q"}]}}
    rows = [{"name": "Anna Birke", "role": "CEO", "org": None, "document": "t.xlsx", "doc_id": "t", "where": "A2", "quote": "Anna Birke | CEO"},
            {"name": "Rosa Linde", "role": "Head of Operations", "org": None, "document": "t.xlsx", "doc_id": "t", "where": "A3", "quote": "x"}]
    out = PE.key_people(S, facts, with_calls=False, rows=rows, company=["Birchfield Pumps GmbH"])
    assert sorted(p["name"] for p in out) == ["Anna Birke", "Rosa Linde"]
    assert len([p for p in out if p["name"] == "Anna Birke"][0]["places"]) == 2


@pytest.mark.parametrize("p,other", [
    ({"name": "A B", "role": "Group CFO", "org": None}, True),
    ({"name": "A B", "role": "Chief Financial Officer", "org": "Cedar Holding AG"}, True),
    ({"name": "A B", "role": "Partner", "org": "Sorrel Partners"}, True),
    ({"name": "A B", "role": "Chairman of the Group", "org": None}, True),
    ({"name": "A B", "role": "Industry expert", "org": None}, True),
    # ordinary: must stay the company's
    ({"name": "A B", "role": "Chief Financial Officer", "org": "Birchfield Pumps"}, False),
    ({"name": "A B", "role": "Chief Financial Officer", "org": None}, False),
    ({"name": "A B", "role": "Head of Group Reporting", "org": None}, False),
    ({"name": "A B", "role": "Head of Customer Service", "org": "Management"}, False),
    ({"name": "A B", "role": "Senior Data Analyst", "org": None}, False),
    ({"name": "A B", "role": "Quality Consultant", "org": "Birchfield"}, False),
    ({"name": "A B", "role": "Managing Director", "org": "Birchfield Pumps GmbH, Management Board"}, False),
])
def test_whose_person(p, other):
    assert PE.is_other_person(p, ["Birchfield Pumps GmbH"]) is other


def test_other_people_are_listed_apart_never_among_the_management(S):  # noqa: F811
    facts = {"key_people": {"kind": "people", "items": [
        {"name": "Anna Birke", "role": "Chief Executive Officer", "org": "Birchfield Pumps", "document": "M", "doc_id": "m", "where": None, "quote": "q"},
        {"name": "Gerd Zeder", "role": "Chief Financial Officer", "org": "Cedar Holding AG", "document": "M", "doc_id": "m", "where": None, "quote": "q"}]}}
    others = []
    out = PE.key_people(S, facts, with_calls=False, company=["Birchfield Pumps GmbH"], others=others)
    assert [p["name"] for p in out] == ["Anna Birke"]
    assert [(p["name"], p["org"]) for p in others] == [("Gerd Zeder", "Cedar Holding AG")]


# ── item 3: customers from a customer list; customer contracts are not vendors ────────────

from canongraph.overview import contracts as CT, page as PG  # noqa: E402


def _find(S, tmp_path, files, names=()):
    for name, sheet, rows in files:
        S.ingest_file(_merged(tmp_path, name, rows, sheet=sheet))
    return CT.find(F.store_of(S), customer_names=list(names))


@pytest.mark.parametrize("sheet,rows,expect", [
    ("Top customers", [["Customer", "Share of net sales (%)", "Country"], ["Hornbeam Ltd", 18, "UK"], ["Customer A", 12, "DE"], ["Others", 70, ""]],
     {"Hornbeam Ltd": "18", "Customer A": "12"}),
    ("Kundenliste", [["Kunde", "Branche", "Umsatzanteil %"], ["Ulmer Maschinen", "Bau", 22.5], ["Esche AG", "Landwirtschaft", 9]],
     {"Ulmer Maschinen": "22.5", "Esche AG": "9"}),
    ("Customer base", [["Name", "Revenue (EUR m)", "Segment"], ["Quince Works", 14.2, "Rental"], ["Total", 14.2, ""]],
     {"Quince Works": None}),
])
def test_a_customer_list_in_any_document_feeds_customers(S, tmp_path, sheet, rows, expect):  # noqa: F811
    got = _find(S, tmp_path, [("Annex.xlsx", sheet, rows)])
    names = {r["fields"]["name"]: r["fields"].get("share") for r in got["customers"]}
    assert names == expect
    r0 = got["customers"][0]
    assert r0["where"].startswith(sheet) and r0["doc_id"] == "Annex.xlsx" and r0["quote"]
    assert got["vendors"] == []


def test_an_anonymised_customer_is_never_matched_to_a_named_one(S, tmp_path):  # noqa: F811
    got = _find(S, tmp_path, [("Annex.xlsx", "Top customers", [["Customer", "Share (%)"], ["Customer A", 12], ["Customer B", 9], ["Hornbeam Ltd", 5]])])
    prose = [{"fid": "x", "fields": {"name": "Hornbeam Ltd", "what": "pumps"}, "document": "M", "doc_id": "m", "quote": "q"}]
    m = CT.merge_customers(prose, got["customers"])
    assert sorted(r["fields"]["name"] for r in m) == ["Customer A", "Customer B", "Hornbeam Ltd"]
    assert [r for r in m if r["fields"]["name"] == "Hornbeam Ltd"][0]["fields"]["what"] == "pumps"


@pytest.mark.parametrize("sheet,rows", [
    ("Customer contacts", [["Name", "Role", "Customer"], ["Ida Esche", "Purchasing Manager", "Hornbeam Ltd"], ["Paul Kiefer", "Head of Quality", "Quince Works"]]),
    ("Customer complaints", [["Customer", "Complaint", "Date"], ["Hornbeam Ltd", "late", "2025-01-01"], ["Quince Works", "noise", "2025-02-01"]]),
    ("Customer satisfaction", [["Name", "Score"], ["Hornbeam Ltd", 8], ["Quince Works", 7]]),
    ("Prospect pipeline", [["Customer", "Stage"], ["Hornbeam Ltd", "offer"], ["Quince Works", "lead"]]),
    ("Staff", [["Name", "Customer segment"], ["Ida Esche", "Rental"], ["Paul Kiefer", "Retail"]]),
])
def test_other_tables_that_mention_customers_are_not_customer_lists(S, tmp_path, sheet, rows):  # noqa: F811
    assert _find(S, tmp_path, [("Other.xlsx", sheet, rows)])["customers"] == []


REG = [["Counterparty", "Contract type", "What", "Start", "End of term", "Notice deadline", "Annual cost (EUR k)"],
       ["Hornbeam Ltd", "Customer framework agreement", "Pumps", "2022-01-01", "2028-12-31", "2028-06-30", None],
       ["Rowan Soft", "Software licence", "ERP", "2023-01-01", "2027-03-31", "2026-12-31", 120],
       ["Quince Works", "Sales contract", "Valves", "2024-01-01", "2029-06-30", "2029-03-31", None]]


def test_a_register_with_both_sides_gives_each_row_to_its_side(S, tmp_path):  # noqa: F811
    got = _find(S, tmp_path, [("Contracts.xlsx", "Register", REG)])
    assert [r["fields"]["name"] for r in got["vendors"]] == ["Rowan Soft"]
    assert got["vendors"][0]["fields"]["renewal"] == "2027-03-31"            # the end of the term, never the notice date
    cu = {r["fields"]["name"]: r for r in got["customers"]}
    assert set(cu) == {"Hornbeam Ltd", "Quince Works"}
    assert "2028-12-31" in cu["Hornbeam Ltd"]["fields"]["contract"] and "2028-06-30" not in cu["Hornbeam Ltd"]["fields"]["contract"]
    assert cu["Hornbeam Ltd"]["cells"]["renewal"]["where"].startswith("Register")


def test_a_counterparty_in_the_customer_list_is_a_customer_and_a_vendor_in_both(S, tmp_path):  # noqa: F811
    rows = [["Counterparty", "Type", "End date"], ["Hornbeam Ltd", "Framework agreement", "2028-12-31"],
            ["Hornbeam Ltd", "Software licence", "2027-01-31"], ["Rowan Soft", "Maintenance", "2027-05-31"]]
    got = _find(S, tmp_path, [("Contracts.xlsx", "Register", rows)], names=["Hornbeam Ltd"])
    assert sorted(r["fields"]["name"] for r in got["customers"]) == ["Hornbeam Ltd"]
    assert sorted((r["fields"]["name"], r["fields"]["renewal"]) for r in got["vendors"]) == [
        ("Hornbeam Ltd", "2027-01-31"), ("Rowan Soft", "2027-05-31")]


@pytest.mark.parametrize("rows,title", [
    ([["Vendor", "Type", "Annual cost (EUR k)", "Renewal date"], ["Rowan Soft", "Licence", 10, "2027-01-01"], ["Hornbeam Ltd", "Maintenance", 5, "2027-02-01"]], "Vendors"),
    ([["Supplier", "What it supplies", "Annual cost (EUR k)", "End date"], ["Rowan Soft", "ERP", 10, "2027-01-01"], ["Hornbeam Ltd", "Steel", 5, "2027-02-01"]], "Contracts"),
    ([["Counterparty", "Description", "Annual cost (EUR k)", "End date"], ["Rowan Soft", "ERP", 10, "2027-01-01"], ["Birke GmbH", "Steel", 5, "2027-02-01"]], "Contracts"),
])
def test_a_register_with_no_such_column_and_no_customer_list_stays_vendors(S, tmp_path, rows, title):  # noqa: F811
    # also with a customer of the same name present: a vendor register ("Vendor"/"Supplier" header) is not re-sorted
    got = _find(S, tmp_path, [("Reg.xlsx", title, rows)], names=["Hornbeam Ltd"] if title != "Contracts" or rows[0][0] == "Supplier" else [])
    assert got["customers"] == []
    assert len(got["vendors"]) == 2


def test_a_notice_date_is_never_the_renewal(S, tmp_path):  # noqa: F811
    rows = [["Vendor", "Annual cost (EUR k)", "Termination notice date", "Contract end"], ["Rowan Soft", 10, "2026-09-30", "2027-03-31"]]
    got = _find(S, tmp_path, [("Reg.xlsx", "Vendors", rows)])
    assert got["vendors"][0]["fields"]["renewal"] == "2027-03-31"
    rows = [["Vendor", "Annual cost (EUR k)", "Auto renewal", "Expiry"], ["Rowan Soft", 10, "yes", "2027-03-31"]]
    got = _find(S, tmp_path, [("Reg2.xlsx", "Vendors", rows)])
    assert got["vendors"][0]["fields"]["renewal"] == "2027-03-31"


def test_customers_reach_the_page_with_their_contract(S, tmp_path):  # noqa: F811
    got = _find(S, tmp_path, [("Contracts.xlsx", "Register", REG)])
    page = PG.customers(got["customers"])
    assert {c["name"] for c in page} == {"Hornbeam Ltd", "Quince Works"}
    assert all("contract" in c for c in page)


# ── item 4: a correction wins ──────────────────────────────────────────────────────────────

KEYS2 = [{"doc_id": "a", "name": "Memorandum.docx", "priority": 0}, {"doc_id": "b", "name": "Answers log.xlsx", "priority": 6},
         {"doc_id": "c", "name": "Errata note.docx", "priority": 5}]


def _rev(doc, value, period, quote, basis="actual", start=0, qid="revenue"):
    return doc, {"id": qid, "value": value, "period": period, "basis": basis, "quote": quote, "start": start}


def _tile(*pairs, qid="revenue"):
    recs = {}
    for doc, a in pairs:
        recs.setdefault(doc, {"answers": []})["answers"].append(a)
    return F.merge("deal", KEYS2, recs)[qid]


@pytest.mark.parametrize("quote,doc", [
    ("The figure of EUR 1,075m for FY2025 net sales on page 12 should read EUR 1,082m.", "b"),
    ("Erratum: FY2025 net sales is corrected to EUR 1,082m, replacing EUR 1,075m.", "c"),
    ("A: The correct figure is EUR 1,082m; EUR 1,075m was stated in error.", "b"),
])
def test_a_correction_wins_and_the_old_figure_stays_reachable(quote, doc):
    f = _tile(_rev("a", "EUR 1,075m", "FY2025", "Net sales reached EUR 1,075m in FY2025"),
              _rev(doc, "EUR 1,082m", "FY2025", quote, start=3))
    assert f["value"] == "EUR 1,082m" and f["doc_id"] == doc
    assert f["values"] == [] and f["also"] == []
    assert [c["value"] for c in f["corrected_by"]] == ["EUR 1,075m"] and f["corrected_by"][0]["by"] == KEYS2[1 if doc == "b" else 2]["name"]
    assert PG.fact(f, "revenue")["corrected_by"][0]["value"] == "1,075m" or PG.fact(f, "revenue")["corrected_by"][0]["value"].startswith("1")


@pytest.mark.parametrize("a_quote,b_quote,b_period,b_basis,a_basis", [
    # a confirmation
    ("Net sales reached EUR 1,075m in FY2025", "Q: Net sales? A: Confirmed, EUR 1,075m in FY2025", "FY2025", "actual", "actual"),
    # a question that quotes a figure
    ("Net sales reached EUR 1,075m in FY2025", "Q: Should net sales read EUR 1,082m for FY2025? A: We will check.", "FY2025", "actual", "actual"),
    # another period
    ("Net sales reached EUR 1,075m in FY2025", "FY2026 net sales should read EUR 1,142m, replacing EUR 1,100m", "FY2026", "actual", "actual"),
    # a forecast update is not a correction of an actual
    ("Net sales reached EUR 1,075m in FY2025", "The forecast was updated: net sales of EUR 1,200m are expected in FY2025, replacing EUR 1,150m", "FY2025", "forecast", "actual"),
    # no cue at all: a different value is a rival value, exactly as before
    ("Net sales reached EUR 1,075m in FY2025", "Net sales were EUR 1,082m in FY2025", "FY2025", "actual", "actual"),
])
def test_what_is_not_a_correction_changes_nothing(a_quote, b_quote, b_period, b_basis, a_basis):
    f = _tile(_rev("a", "EUR 1,075m", "FY2025", a_quote, a_basis), _rev("b", "EUR 1,082m" if "1,082" in b_quote else ("EUR 1,075m" if "1,075" in b_quote else "EUR 1,142m"),
                                                                         b_period, b_quote, b_basis, start=3))
    assert "corrected_by" not in f
    assert f["value"] == "EUR 1,075m" or b_period != "FY2025"


def test_an_adjusted_figure_does_not_correct_a_reported_one():
    f = _tile(_rev("a", "EUR 100m", "FY2025", "EBITDA was EUR 100m in FY2025", qid="ebitda"),
              _rev("b", "EUR 108m", "FY2025", "Adjusted EBITDA should read EUR 108m, replacing EUR 100m, in FY2025", start=2, qid="ebitda"), qid="ebitda")
    assert "corrected_by" not in f and f["value"] == "EUR 100m"


def test_a_restatement_inside_one_document_still_works_as_before():
    f = _tile(_rev("a", "EUR 1,027m", "FY2024", "FY2024 net sales were EUR 1,027m, restated from EUR 1,018m"),
              _rev("b", "EUR 1,018m", "FY2024", "FY2024 net sales EUR 1,018m", start=2))
    assert f["value"] == "EUR 1,027m"


def _pn(value, unit="EUR m"):
    cell = {"value": value, "raw": str(value), "unit": unit, "basis": "actual", "scope": None, "label": "Net sales", "period": "FY2025",
            "document": "Model.xlsx", "doc_id": "m", "table": "xt", "sheet": "P&L", "page": None, "cell": "P&L!F5", "char_start": 1, "char_end": 4}
    prev = {**cell, "value": 1000, "period": "FY2024", "cell": "P&L!E5"}
    return {"periods": [{"id": "FY2024", "year": 2024, "part": "FY", "basis": "actual"}, {"id": "FY2025", "year": 2025, "part": "FY", "basis": "actual"}],
            "lines": [{"id": "net_sales", "label": "Net sales", "group": "revenue", "cells": {"FY2024": prev, "FY2025": cell}, "yoy": {}, "yoy_computed": True}]}


def _fin(value, quote, period="FY2025", metric="Net sales", unit="EUR m", doc="b"):
    return {"id": "t_financials", "fields": {"metric": metric, "period": period, "value": value, "unit": unit}, "quote": quote,
            "document": "Errata note.docx", "doc_id": doc, "start": 10, "end": 90}


def test_a_pnl_cell_is_corrected_only_when_the_correction_names_the_old_figure():
    from canongraph.overview import pnl as PL2
    pn = PL2.apply_corrections(_pn(1075), [_fin("1,082", "FY2025 net sales should read EUR 1,082m instead of EUR 1,075m.")])
    c = pn["lines"][0]["cells"]["FY2025"]
    assert c["value"] == 1082 and c["doc_id"] == "b" and c["corrected_by"][0]["value"] == 1075 and "also" not in c
    assert pn["lines"][0]["yoy"]["FY2025"] == pytest.approx(0.082)
    out = PG._pnl_fact("net_sales", c, "FY2025")
    assert out["source"]["quote"].startswith("FY2025 net sales should read") and out["corrected_by"][0]["by"] == "Errata note.docx"


@pytest.mark.parametrize("answer", [
    # cg239: "names no old figure" now corrects the same line and year, as for the tiles (one rule): see test_cg239_review
    _fin("1,082", "FY2025 net sales should read EUR 1,082m instead of EUR 1,090m."),                      # a different old figure
    _fin("1,082", "FY2024 net sales should read EUR 1,082m instead of EUR 1,075m.", period="FY2024"),     # another year: its cell is 1000
    _fin("1,082", "Should net sales read EUR 1,082m instead of EUR 1,075m for FY2025?"),                  # a question
    _fin("1,075", "FY2025 net sales are confirmed at EUR 1,075m."),                                      # a confirmation
    _fin("1,082", "FY2025 EBITDA should read EUR 1,082m instead of EUR 1,075m.", metric="EBITDA"),        # another line
])
def test_pnl_cells_the_correction_does_not_concern_are_left_alone(answer):
    from canongraph.overview import pnl as PL2
    pn = PL2.apply_corrections(_pn(1075), [answer])
    assert pn["lines"][0]["cells"]["FY2025"]["value"] == 1075 and "corrected_by" not in pn["lines"][0]["cells"]["FY2025"]


def test_a_pnl_correction_in_another_scale_is_compared_in_base_units():
    from canongraph.overview import pnl as PL2
    pn = PL2.apply_corrections(_pn(1075000, "EUR k"), [_fin("1,082", "FY2025 net sales should read EUR 1,082m instead of EUR 1,075m.")])
    assert pn["lines"][0]["cells"]["FY2025"]["value"] == 1082000


def test_a_key_measure_is_corrected_the_same_way():
    from canongraph.overview import kpi as KM2
    base = {"_raw": {"rows": [{"_id": "otd-1", "key": KM2.key_of("On-time delivery"), "label": "On-time delivery", "unit": "%", "from": "table",
                                "cells": {"FY2025": {"id": "km:otd-1:FY2025", "slot": "km|otd-1|FY2025", "value": "93.5", "unit": "%", "period": "FY2025",
                                                     "basis": "actual", "source": {"document": "Databook.xlsx", "doc_id": "d", "where": "A1", "quote": "x"}}},
                                "also": []}], "tables": [], "left_out": {}}}
    keys = [{"doc_id": "d", "name": "Databook.xlsx", "priority": 3}, {"doc_id": "b", "name": "Errata note.docx", "priority": 5}]
    ans = {"id": "key_measures", "name": "On-time delivery", "value": "94.1", "unit": "%", "period": "FY2025", "basis": "actual",
           "quote": "On-time delivery for FY2025 should read 94.1% instead of 93.5%.", "start": 0}
    out = KM2.combine(base, {"b": {"answers": [ans]}}, keys, today_year=2026)
    cell = out["rows"][0]["cells"]["FY2025"]
    assert cell["value"] == "94.1" and cell["corrected_by"][0]["value"] == "93.5" and not cell.get("also")
    ans2 = {**ans, "value": "94.1", "quote": "On-time delivery for FY2025 was 94.1%."}
    # cg239: a plain figure of an ERRATA note is a correction everywhere (as for the tiles): the rival case is another document
    keys2 = [keys[0], {"doc_id": "b", "name": "Management presentation.pdf", "priority": 5}]
    cell2 = KM2.combine(base, {"b": {"answers": [ans2]}}, keys2, today_year=2026)["rows"][0]["cells"]["FY2025"]
    assert cell2["value"] == "93.5" and "corrected_by" not in cell2 and cell2["also"][0]["value"] == "94.1"


def test_an_errata_note_is_a_key_document_role():
    from canongraph.overview import keydocs as K
    for name in ("Linden Errata.docx", "Corrigendum to the memorandum.pdf", "Berichtigung Jahresabschluss.docx"):
        assert K.role_of(name, "")[0] == "errata"
    for name in ("Linden Information Memorandum.docx", "Delivery notes.xlsx", "Terror report.docx"):
        assert K.role_of(name, "")[0] != "errata"


# ── item 6: whose document (another division; the parent group's report) ─────────────────────

from canongraph.overview import subject as SJ, build as BD2  # noqa: E402

SUBJ_REC = {"answers": [{"id": "company_name", "value": "Birchfield Pumps GmbH"}, {"id": "owner_seller", "value": "Cedar Holding AG"}]}


def _ctx(docs, extra_recs=None):
    reg = [{"doc_id": n, "name": n, "head": h} for n, h in docs]
    recs = {"Birchfield Information Memorandum.docx": SUBJ_REC, **(extra_recs or {})}
    return SJ.analyse(reg + [{"doc_id": "Birchfield Information Memorandum.docx", "name": "Birchfield Information Memorandum.docx",
                              "head": "Birchfield Pumps GmbH is sold by Cedar Holding AG. " * 3}], recs, None, {}, "Project Fir")


@pytest.mark.parametrize("name,head", [
    ("Hazel Bakery Division Report.docx", "Hazel Bakery is a division of Cedar. " + "Hazel Bakery sells bread. " * 6),
    ("Fennel Division Annual Report.pdf", "Fennel makes dough. " + "Fennel grew. " * 6),
    ("Annual report of the Quince Dairy business unit.docx", "Quince Dairy results. " + "Quince Dairy margin. " * 6),
])
def test_another_divisions_document_is_set_aside(name, head):
    ctx = _ctx([(name, head)])
    assert name in ctx.other_ids()


@pytest.mark.parametrize("name,head", [
    ("Birchfield Pumps Division Report.docx", "Birchfield Pumps division results. " * 6),                # the subject is in the title
    ("Sales Division Review.xlsx", "Sales division results. " * 8),                                       # a department
    ("Finance Operations Division.docx", "Finance operations. " * 8),
    ("Division of labour.docx", "Division of labour. " * 8),
    ("Hazel Bakery Division Report.docx", "Hazel Bakery. Birchfield Pumps GmbH is mentioned here. " + "Hazel Bakery sells. " * 6),   # the subject is in the opening
    ("Hazel Division notes.docx", "Hazel notes. " * 3),                                                    # named too few times
    ("Hazel Bakery Division supply agreement.docx", "Hazel Bakery supply agreement. " * 8),                # a contract
])
def test_ordinary_documents_are_not_set_aside_as_another_division(name, head):
    assert name not in _ctx([(name, head)]).other_ids()


def test_the_parent_groups_report_is_kept_but_its_figures_never_feed_the_page():
    name = "Cedar Group Annual Report 2025.pdf"
    ctx = _ctx([(name, "Cedar Group annual report. Cedar Holding AG reported revenue. " * 5), ("Cedar Group TSA agreement.docx", "Cedar Group transition service agreement. " * 5),
                ("Birchfield sale by Cedar Group.docx", "Birchfield Pumps GmbH sale. " * 5)])
    assert name not in ctx.other_ids() and name in ctx.group and name in ctx.table_excluded()
    assert "Cedar Group TSA agreement.docx" not in ctx.group and "Birchfield sale by Cedar Group.docx" not in ctx.group
    recs = {name: {"answers": [{"id": "revenue", "value": "EUR 6,840m", "period": "FY2025", "quote": "q"}, {"id": "owner_seller", "value": "Cedar Holding AG", "quote": "q"},
                               {"id": "t_sites", "fields": {"city": "Elm"}, "quote": "q"}, {"id": "t_systems", "fields": {"name": "X"}, "quote": "q"},
                               {"id": "t_vendors", "fields": {"name": "V"}, "quote": "q"}]}}
    kept = [a["id"] for a in BD2.restrict_group(recs, ctx.group)[name]["answers"]]
    assert kept == ["owner_seller", "t_vendors"]


def test_a_key_document_answered_as_the_parent_is_not_another_company():
    name = "Cedar annual report.pdf"
    ctx = _ctx([(name, "Cedar reports. " * 5)], {name: {"answers": [{"id": "company_name", "value": "Cedar Holding AG"}]}})
    assert name not in ctx.other_ids() and name in ctx.group


# ── item 7 (the part done): header words in Spanish and Italian ───────────────────────────

@pytest.mark.parametrize("title,unit_ends", [("Cuenta de resultados, en miles de euros", "k"), ("Conto economico, in migliaia di euro", "k"),
                                              ("Cuenta de resultados, en millones de euros", "m"), ("Conto economico, in milioni di euro", "m")])
def test_spanish_and_italian_unit_words_in_a_statement_title(S, tmp_path, title, unit_ends):  # noqa: F811
    rows = [[title], ["Año", "Ventas", "Beneficio bruto", "EBITDA", "EBIT"], [2023, 90, 40, 20, 10], [2024, 95, 42, 22, 12]]
    S.ingest_file(_merged(tmp_path, "Cuentas.xlsx", rows, sheet="Resultados"))
    res = _run(S)
    assert _line(res, "net_sales")["cells"]["FY2024"]["unit"].endswith(unit_ends)


def test_spanish_and_italian_people_and_customer_headers(S, tmp_path):  # noqa: F811
    got = _people(S, tmp_path, "Equipo.xlsx", [["Nombre", "Cargo", "Desde"], ["Marta Olmo", "Directora Financiera", 2019], ["Luis Haya", "Director de Operaciones", 2020]], sheet="Equipo directivo")
    assert [g["name"] for g in got] == ["Marta Olmo", "Luis Haya"]
    got = _people(S, tmp_path, "Team.xlsx", [["Nome", "Ruolo"], ["Elia Pino", "Direttore Generale"], ["Ada Quercia", "Responsabile Vendite"]], sheet="Organigramma")
    assert {"Elia Pino", "Ada Quercia"} <= {g["name"] for g in got}
    c = _find(S, tmp_path, [("Clientes.xlsx", "Principales clientes", [["Cliente", "Cuota (%)"], ["Hornos Roble SA", 14], ["Fresnos SL", 9]])])
    assert {r["fields"]["name"] for r in c["customers"]} == {"Hornos Roble SA", "Fresnos SL"}
