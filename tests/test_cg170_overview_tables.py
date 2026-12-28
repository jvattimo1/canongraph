"""cg170 — the Overview's fact tables with a scripted fake Claude: rows with their own quote, the checks
that drop a bad row, the offline gazetteer, the one line, key documents of a project that is not a deal.
Invented names only (Larch, Alder, Sorrel)."""
import json

from canongraph.overview import build as BD, factsheet as F, geo, keydocs as K, page as PG
from canongraph.overview import questions as Q
from tests.test_cg167_overview import S, Fake, GOOD, _ans, _deal, _facts_payloads, _on  # noqa: F401

TB = """# Sorrel Pumps information memorandum

## Financial summary

| Metric | FY2023 | FY2024 | FY2025 |
Revenue (EUR m) 30.1 34.5 38.2
EBITDA (EUR m) 4.0 4.9 5.8
EBITDA margin (%) 13.3 14.2 15.2

## Systems

The company runs SAP S/4HANA (ERP) on-premises and Quillon (CRM) in the cloud.
Reporting is done in Power BI, hosted by Alder Hosting.

## Sites

Sorrel Pumps has its head office in Graz, Austria, with 120 employees.
Its plant in Springfield, USA employs 80 people.
A sales office in Lyon, France has 15 staff.

## Customers

Brandt Motors accounts for 18% of revenue. Orchid Water is the second customer.

## Vendors

Steel is bought from Alder Steel under a contract of EUR 2.4m per year, renewing on 31 March 2027.
Cleaning is supplied by Birch Services at a cost of about EUR 0.1m a year.
"""


def _row(tid, quote, **fields):
    return {"id": tid, "fields": fields, "quote": quote}


ROWS = [
    _row("t_financials", "Revenue (EUR m) 30.1 34.5 38.2", metric="Revenue", period="FY2025", value="38.2",
         unit="EUR m", basis="actual"),
    _row("t_financials", "Revenue (EUR m) 30.1 34.5 38.2", metric="Revenue", period="FY2024", value="34.5",
         unit="EUR m", basis="actual"),
    _row("t_financials", "Revenue (EUR m) 30.1 34.5 38.2", metric="Revenue", period="FY2023", value="30.1",
         unit="EUR m", basis="actual"),
    _row("t_financials", "EBITDA (EUR m) 4.0 4.9 5.8", metric="EBITDA", period="FY2025", value="5.8",
         unit="EUR m", basis="actual"),
    _row("t_financials", "EBITDA (EUR m) 4.0 4.9 5.8", metric="EBITDA", period="FY2031", value="5.8",
         unit="EUR m", basis="actual"),                                   # a year the document never has
    _row("t_financials", "EBITDA (EUR m) 4.0 4.9 5.8", metric="EBITDA", period="FY2024", value="4.7",
         unit="EUR m"),                                                   # a number not in the quote
    _row("t_systems", "The company runs SAP S/4HANA (ERP) on-premises", category="erp", name="SAP S/4HANA",
         vendor="SAP", hosting="on-premises"),
    _row("t_systems", "Quillon (CRM) in the cloud", category="crm", name="Quillon", hosting="Cloud"),
    _row("t_systems", "Reporting is done in Power BI, hosted by Alder Hosting", category="data", name="Power BI",
         hosting="hosted by a third party"),
    _row("t_sites", "head office in Graz, Austria, with 120 employees", city="Graz", country="Austria",
         kind="head office", what="Head office", headcount="120"),
    _row("t_sites", "plant in Springfield, USA employs 80 people", city="Springfield", country="USA",
         kind="plant", what="Pump plant", headcount="80"),
    _row("t_sites", "A sales office in Lyon, France has 15 staff", city="Lyon", country="France",
         kind="office", what="Sales", headcount="15"),
    _row("t_customers", "Brandt Motors accounts for 18% of revenue", name="Brandt Motors", share="18%",
         basis="revenue"),
    _row("t_customers", "Orchid Water is the second customer", name="Orchid Water"),
    _row("t_customers", "Orchid Water is the second customer", name="Larch Corp"),   # name not in quote
    _row("t_vendors", "Steel is bought from Alder Steel under a contract of EUR 2.4m per year, renewing on "
        "31 March 2027", name="Alder Steel", purpose="Steel", annual_cost="EUR 2.4m", renewal="31 March 2027"),
    _row("t_vendors", "Cleaning is supplied by Birch Services at a cost of about EUR 0.1m a year",
         name="Birch Services", purpose="Cleaning", annual_cost="EUR 0.3m"),     # cost not in the quote
]


def _deal_tables(S):
    S.ingest_document("Sorrel information memorandum.md", TB, source="Sorrel information memorandum.md")
    S.ingest_document("Sorrel management presentation.md", "# Sorrel management presentation\n\nSorrel Pumps.",
                      source="Sorrel management presentation.md")


def _build(S, rows=ROWS, **kw):
    _on(S)
    _deal_tables(S)
    script = {"Sorrel information memorandum.md": rows, "Sorrel management presentation.md": []}
    return BD.build(S, caller=Fake(script=script, **kw))


def test_table_rows_with_their_own_quote_and_the_bad_ones_dropped_by_kind(S):
    ov = _build(S)
    rec = next(p for p in _facts_payloads(S) if "information" in p["doc_id"])
    assert rec["dropped"] == {"year_not_found": 1, "number_not_in_quote": 2, "name_not_in_quote": 1}
    got = [a for a in rec["answers"] if a["id"].startswith("t_")]
    assert len(got) == len(ROWS) - 4
    doc = F.document(S, rec["doc_id"])
    for a in got:
        assert F._norm(a["quote"]) in F._norm(doc["full"])
    names = [r["fields"]["name"] for r in ov["tables"]["t_vendors"]]
    assert names == ["Alder Steel"]                        # the cost quote lacks 0.3: the row is dropped
    assert [c["name"] for c in ov["customers"]] == ["Brandt Motors", "Orchid Water"]


def test_a_group_with_no_rows_is_absent(S):
    ov = _build(S)
    assert "t_products" not in ov["tables"] and ov["products"] == []
    names = [t["id"] for t in ov["page"]["tabs"]]
    assert "glance" in names and "financials" in names and "technology" in names
    assert not any(b["key"] == "products" for t in ov["page"]["tabs"] for b in t["blocks"] if b.get("key"))


def test_financials_are_metric_by_year_with_units_and_marks(S):
    ov = _build(S)
    fin = ov["financials"]
    assert fin["periods"] == ["FY2023", "FY2024", "FY2025"]
    rev = next(m for m in fin["metrics"] if m["label"] == "Revenue")
    assert rev["unit"] == "EUR m" and rev["cells"]["FY2025"]["value"] == "38.2"
    assert rev["cells"]["FY2025"]["source"]["quote"] and rev["cells"]["FY2025"]["basis"] == "actual"
    eb = next(m for m in fin["metrics"] if m["label"] == "EBITDA")
    assert eb["cells"]["FY2024"] is None and eb["cells"]["FY2025"]["value"] == "5.8"


def test_systems_hosting_and_category(S):
    ov = _build(S)
    by = {s["name"]: s for s in ov["technology"]}
    assert by["SAP S/4HANA"]["hosting"] == "on-premises" and by["SAP S/4HANA"]["category"] == "erp"
    assert by["Quillon"]["hosting"] == "cloud"
    assert by["Power BI"]["hosting"] == "third-party" and by["Power BI"]["category"] == "data"


def test_sites_get_coordinates_offline_only_when_certain(S):
    ov = _build(S)
    by = {s["name"]: s for s in ov["locations"]}
    assert abs(by["Graz"]["lat"] - 47.08) < 0.1 and abs(by["Graz"]["lon"] - 15.41) < 0.1
    assert abs(by["Lyon"]["lat"] - 45.76) < 0.2
    assert by["Springfield"]["lat"] is None and by["Springfield"]["lon"] is None   # many of that name
    assert by["Springfield"]["headcount"]["value"] == "80"                          # still listed
    assert by["Graz"]["headcount"]["unit"] == "FTE"


def test_gazetteer_rules():
    assert geo.locate("Vienna", "AT")["lat"] > 48
    assert geo.locate("Munchen", "Germany") is not None
    assert geo.locate("Springfield", "United States") is None
    assert geo.locate("Nowhereville", "France") is None
    assert geo.locate("Graz", "Atlantis") is None


def test_customer_share_and_vendor_renewal(S):
    ov = _build(S)
    b = ov["customers"][0]
    assert b["share"]["value"] == "18" and b["share"]["unit"] == "%"
    assert ov["customers"][1]["share"] is None
    v = ov["vendors"][0]
    assert v["annual_cost"]["value"] == "2.4" and v["renewal"]["value"] == "31 March 2027"


def test_split_value():
    assert PG.split_value("EUR 41.2m") == ("41.2", "EUR m")
    assert PG.split_value("18%") == ("18", "%")
    assert PG.split_value("1,840", "FTE") == ("1,840", "FTE")
    assert PG.split_value("SAP") == ("SAP", None)


def test_tables_are_asked_in_the_same_call_as_the_questions(S):
    _on(S)
    _deal_tables(S)
    fake = Fake(script={})
    BD.build(S, caller=fake)
    p = next(x for x in fake.prompts if "<document-" in x)
    for tid in Q.TABLE_IDS:
        assert tid in p
    assert "company_name" in p


# ── the one line ─────────────────────────────────────────────────────────────────────────

def test_one_line_is_short_and_traceable(S):
    _on(S)
    _deal(S)
    long = "x " * 100
    fake = Fake(summary=[{"text": long, "facts": ["f1"]},
                         {"text": "Larch Fasteners GmbH makes industrial fasteners.", "facts": ["f1"]}])
    ov = BD.build(S, caller=fake)
    line = ov["one_line"]
    assert line["value"] == "Larch Fasteners GmbH makes industrial fasteners." and len(line["value"]) <= 160
    assert ov["summary"]["dropped"] == {"too_long": 1}
    assert line["facts"] and all(i in {f["fid"] for f in ov["facts"].values() if "fid" in f} |
                                 {it["fid"] for f in ov["facts"].values() for it in f.get("items", [])}
                                 for i in line["facts"])
    assert ov["at_a_glance"]["line"] == line["value"]


def test_a_line_naming_no_fact_is_dropped(S):
    _on(S)
    _deal(S)
    ov = BD.build(S, caller=Fake(summary=[{"text": "A fine company.", "facts": []}]))
    # cg213: the model's line is dropped (counted), and the line is composed by rule from checked facts
    assert ov["summary"]["dropped"] == {"no_fact": 1}
    assert ov["one_line"] and ov["one_line"]["value"].startswith("Larch Fasteners GmbH")


# ── key documents of a project that is not a deal ────────────────────────────────────────

def test_project_documents_get_roles_by_name_and_by_title(S):
    for n in ("Alder project plan.md", "Alder status report week 4.md", "Alder SteerCo pack.md",
              "Alder requirements list.md", "Alder SOW.md"):
        S.ingest_document(n, f"# {n}\n\n" + "Alder warehouse rollout details and dates. " * 12, source=n)
    S.ingest_document("Alder 0007.md", "# Steering Committee Pack\n\n" + "Alder decisions of the month. " * 12,
                      source="Alder 0007.md")
    for i in range(8):
        S.ingest_document(f"Alder noise {i}.md", "# Noise\n\n" + "Alder big unrelated text. " * 400,
                          source=f"Alder noise {i}.md")
    got = K.choose(S._store())
    roles = {k["role"] for k in got["key"]}
    assert got["layout"] == "general"
    assert {"project_plan", "status_report", "steering", "requirements", "engagement"} <= roles
    assert next(k for k in got["key"] if k["name"] == "Alder 0007.md" or k["role"] == "steering")


def test_a_title_alone_gives_the_role():
    assert K.role_of("Alder 0007.pdf", "Steering Committee Pack - week 9")[0] == "steering"
    assert K.role_of("Alder 0008.docx", "Project Status Report")[0] == "status_report"
    assert K.role_of("Alder 0009.docx", "Statement of Work")[0] == "engagement"
    assert K.role_of("Alder 0010.docx", "Requirements list for the portal")[0] == "requirements"
