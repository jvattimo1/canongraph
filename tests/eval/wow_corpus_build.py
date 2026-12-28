"""Build the synthetic "wow" corpus (CanonGraph 2.5): a fictional company's working documents.

    python -m tests.eval.wow_corpus_build          # (re)writes tests/eval/wow_corpus/*

WHY. The graph-quality work needs a LABELLED corpus that looks like what a person really drops in
— a sales-pipeline workbook, a board deck and its minutes, a technology portfolio, a competitor
mapping sheet, an SLA schedule and a due-diligence report — so that identity, typing, subject
anchoring, table mapping and edge precision can be measured without private data. Every name here
is invented. The gold (what a careful reader would put in the graph) is hand-written in
`tests/eval/wow_corpus_gold.json`, next to this file; `scripts/eval/graph_quality.py wow` scores a
fresh ingest against it.

The documents deliberately carry the traps a real folder has:
  * one company under several spellings — "Tern Ocean Analytics Limited", "Tern Ocean",
    "TernOcean", "TERN OCEAN" — and a PARENT that is a different entity ("Tern Ocean Holdings Ltd");
  * countries next to company names (a country is a place, not an organization), products and
    systems in company-shaped positions (a product is not an organization);
  * relations to the SUBJECT that are only implied — "our competitors", "the Company's CTO",
    a pipeline workbook whose rows are the subject's deals, a competitor sheet with no "company"
    column, metrics reported with no company named in their sentence;
  * tables in every container the parsers see: XLSX sheets (plus a pivot that must stay a
    table), a DOCX table, a PPTX table, a PPTX grouped shape, a PDF;
  * (2.6) a document that names the company only in its FILE NAME, and a deal-codename document
    whose text never names it.

The binaries are committed (the tests read them); this script is how they were made.
"""
from __future__ import annotations

import datetime as dt
import os
import zlib

HERE = os.path.dirname(os.path.abspath(__file__))
OUT = os.path.join(HERE, "wow_corpus")

SUBJECT_LONG = "Tern Ocean Analytics Limited"

PIPELINE = [
    # Opportunity, Account, Country, Owner, Product, Stage, Amount, Close Date
    ("HGS VesselWatch Renewal", "Harrowgate Shipping", "United Kingdom", "Oliver Pike",
     "VesselWatch", "Closed Won", 420000, dt.date(2026, 1, 15)),
    ("Mistral Fleet Expansion", "Mistral Tankers AS", "Norway", "Sana Qureshi", "VesselWatch",
     "Negotiation", 310000, dt.date(2026, 5, 30)),
    ("Kowloon Port Analytics", "Kowloon Bay Logistics", "Hong Kong", "Ben Achterberg", "PortPulse",
     "Proposal", 185000, dt.date(2026, 6, 30)),
    ("ARL Sanctions Upgrade", "Atlantic Reefer Lines", "Denmark", "Oliver Pike", "SanctionScreen",
     "Closed Won", 96000, dt.date(2025, 11, 20)),
    ("Baltic Ferries Pilot", "Baltic Ferries Group", "Sweden", "Sana Qureshi", "PortPulse",
     "Discovery", 60000, dt.date(2026, 9, 30)),
    ("Coral Sea Risk Feed", "Coral Sea Marine Insurance", "Singapore", "Ben Achterberg",
     "SanctionScreen", "Closed Lost", 140000, dt.date(2026, 2, 28)),
    ("Nordvik Offshore Monitoring", "Nordvik Offshore", "Norway", "Sana Qureshi", "VesselWatch",
     "Proposal", 230000, dt.date(2026, 7, 31)),
    ("Valletta Port Data", "Port of Valletta Authority", "Malta", "Oliver Pike", "PortPulse",
     "Negotiation", 150000, dt.date(2026, 4, 30)),
    ("Sundaland Compliance", "Sundaland Bunkering Pte Ltd", "Singapore", "Ben Achterberg",
     "SanctionScreen", "Closed Won", 88000, dt.date(2025, 12, 10)),
    ("Meridian Freight Tracking", "Meridian Freight", "Greece", "Oliver Pike", "VesselWatch",
     "Discovery", 75000, dt.date(2026, 10, 31)),
]

COMPETITORS = [
    # Competitor, HQ Country, Key Product, Overlap, Pricing
    ("Seaquell Systems", "Norway", "SeaquellTrack", "High", "Per vessel"),
    ("OrbitMarine", "Greece", "OrbitView", "Medium", "Subscription"),
    ("Tidecrest Data", "United States", "WaveAIS", "High", "Per API call"),
    ("Brightwake", "Singapore", "Brightwake Risk", "Low", "Subscription"),
]


def pipeline_xlsx(path: str) -> None:
    import openpyxl
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "Pipeline"
    ws.append(["Tern Ocean Analytics — Global Pipeline FY26"])
    ws.append([])
    ws.append(["Opportunity", "Account", "Country", "Owner", "Product", "Stage", "Amount (USD)",
               "Close Date"])
    for row in PIPELINE:
        ws.append(list(row))
    s2 = wb.create_sheet("By Stage")
    s2.append(["Stage", "Q1", "Q2", "Q3", "Q4"])
    s2.append(["Discovery", 0, 0, 60000, 75000])
    s2.append(["Proposal", 0, 185000, 230000, 0])
    s2.append(["Negotiation", 0, 460000, 0, 0])
    s2.append(["Total", 0, 645000, 290000, 75000])
    wb.save(path)


def competitors_xlsx(path: str) -> None:
    import openpyxl
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "Competitors"
    ws.append(["Competitor mapping — TernOcean data products"])
    ws.append([])
    ws.append(["Competitor", "HQ Country", "Key Product", "Overlap", "Pricing"])
    for row in COMPETITORS:
        ws.append(list(row))
    wb.save(path)


def board_deck_pptx(path: str) -> None:
    from pptx import Presentation
    from pptx.util import Inches, Pt
    prs = Presentation()
    s = prs.slides.add_slide(prs.slide_layouts[0])
    s.shapes.title.text = "Tern Ocean Analytics — Board Meeting, Q3 FY26"
    s.placeholders[1].text = "Southampton, 12 March 2026"

    s = prs.slides.add_slide(prs.slide_layouts[1])
    s.shapes.title.text = "Attendees"
    s.placeholders[1].text = ("Dana Whitfield, CEO\nMarcus Oyelaran, CFO\nElif Sandoval, CTO\n"
                              "Henrik Lund, Chair\nPriya Raman, Harbourline Capital")

    s = prs.slides.add_slide(prs.slide_layouts[1])
    s.shapes.title.text = "Q3 performance"
    s.placeholders[1].text = ("ARR reached $24.1M, up 19% year on year.\n"
                              "Net revenue retention was 108%.\n"
                              "Gross margin is 71%.\n"
                              "Logo churn fell to 6.2%.")

    # A TABLE slide — python-pptx sees it as a table shape, not a text frame.
    s = prs.slides.add_slide(prs.slide_layouts[5])
    s.shapes.title.text = "Top customers by ARR"
    rows = [("Customer", "ARR (USD)", "Segment", "Country"),
            ("Harrowgate Shipping", "2,100,000", "Shipowner", "United Kingdom"),
            ("Atlantic Reefer Lines", "1,650,000", "Shipowner", "Denmark"),
            ("Sundaland Bunkering Pte Ltd", "980,000", "Bunkering", "Singapore"),
            ("Lysander Marine Insurance", "870,000", "Insurance", "United Kingdom")]
    tbl = s.shapes.add_table(len(rows), 4, Inches(0.5), Inches(1.6), Inches(9), Inches(3)).table
    for i, r in enumerate(rows):
        for j, v in enumerate(r):
            tbl.cell(i, j).text = v

    s = prs.slides.add_slide(prs.slide_layouts[1])
    s.shapes.title.text = "Competitive landscape"
    s.placeholders[1].text = ("Our main competitors are Seaquell, OrbitMarine and Tidecrest Data.\n"
                              "We win against Brightwake on data coverage.")

    # A GROUPED shape — its text lives one level down.
    s = prs.slides.add_slide(prs.slide_layouts[5])
    s.shapes.title.text = "Decisions requested"
    grp = s.shapes.add_group_shape()
    for k, line in enumerate(["The Board approved the FY27 budget.",
                              "The Board agreed to open a sales office in Singapore."]):
        tb = grp.shapes.add_textbox(Inches(0.5), Inches(1.6 + k), Inches(9), Inches(0.8))
        tb.text_frame.text = line
        tb.text_frame.paragraphs[0].runs[0].font.size = Pt(20)
    prs.save(path)


def _docx_table(doc, rows):
    t = doc.add_table(rows=len(rows), cols=len(rows[0]))
    for i, r in enumerate(rows):
        for j, v in enumerate(r):
            t.cell(i, j).text = v
    return t


def minutes_docx(path: str) -> None:
    import docx
    d = docx.Document()
    d.add_heading(f"{SUBJECT_LONG} — Minutes of the Board Meeting (Q3 FY26)", 1)
    d.add_paragraph("Present: Dana Whitfield (CEO), Marcus Oyelaran (CFO), Henrik Lund (Chair), "
                    "Priya Raman (Harbourline Capital). In attendance: Elif Sandoval (CTO), "
                    "Rachel Osei (Grayfield Advisory).")
    d.add_heading("1. CEO update", 2)
    d.add_paragraph("Dana Whitfield reported that ARR reached $24.1M. The Company signed "
                    "Harrowgate Shipping to a three-year renewal of VesselWatch.")
    d.add_heading("2. Finance", 2)
    d.add_paragraph("The CFO, Marcus Oyelaran, presented the FY27 budget. Gross margin is 71%.")
    d.add_heading("3. Technology", 2)
    d.add_paragraph("Elif Sandoval leads the Platform Unification project, which moves VesselWatch "
                    "and PortPulse onto one data platform on AWS.")
    d.add_heading("4. Group structure", 2)
    d.add_paragraph(f"{SUBJECT_LONG} is a wholly-owned subsidiary of Tern Ocean Holdings Ltd. "
                    "Harbourline Capital invested in Tern Ocean Holdings Ltd in 2021.")
    d.add_heading("5. Decisions", 2)
    d.add_paragraph("The Board approved the FY27 budget. The Board agreed to open a sales office "
                    "in Singapore.")
    d.add_paragraph("Actions: Marcus Oyelaran to circulate the revised forecast by 30 April 2026.")
    d.save(path)


def tech_portfolio_docx(path: str) -> None:
    import docx
    d = docx.Document()
    d.add_heading("TernOcean Technology Portfolio 2026", 1)
    d.add_paragraph("TernOcean's products run on Amazon Web Services (AWS). Our core data platform "
                    "is built on PostgreSQL and Apache Kafka, and our analytics warehouse runs on "
                    "Snowflake.")
    d.add_paragraph("Technologies we use: Python, Go, React and Terraform.")
    d.add_paragraph("Monitoring is handled by Datadog.")
    d.add_paragraph("The engineering team is led by Elif Sandoval, CTO of Tern Ocean.")
    d.add_heading("Systems in use", 2)
    _docx_table(d, [("System", "Category", "Vendor", "Status"),
                    ("VesselWatch", "Product", "Tern Ocean", "Live"),
                    ("PortPulse", "Product", "Tern Ocean", "Live"),
                    ("SanctionScreen", "Product", "Tern Ocean", "Beta"),
                    ("Kubernetes", "Container orchestration", "CNCF", "Live"),
                    ("Salesforce", "CRM", "Salesforce", "Live"),
                    ("Zendesk", "Customer support", "Zendesk", "Live"),
                    ("Jira", "Issue tracking", "Atlassian", "Live")])
    d.save(path)


def sla_docx(path: str) -> None:
    import docx
    d = docx.Document()
    d.add_heading("Schedule 3 — Service Level Agreement", 1)
    d.add_paragraph(f"This Schedule forms part of the Master Subscription Agreement between "
                    f"{SUBJECT_LONG} (“Tern Ocean” or the “Supplier”) and "
                    "Harrowgate Shipping Limited (the “Customer”).")
    d.add_paragraph("The Supplier shall meet the following service levels for each service.")
    _docx_table(d, [("Service", "Availability", "Support Response", "Service Credit"),
                    ("VesselWatch", "99.9%", "4 hours", "5%"),
                    ("PortPulse", "99.5%", "8 hours", "5%"),
                    ("SanctionScreen", "99.9%", "2 hours", "10%")])
    d.add_paragraph("Support requests are handled through Zendesk.")
    d.save(path)


DD_LINES = [
    "Project Albatross - Technology Due Diligence on Tern Ocean Analytics",
    "Prepared by Grayfield Advisory for Harbourline Capital, February 2026.",
    "",
    "1. Overview",
    "Tern Ocean Analytics Limited (the Company) is headquartered in Southampton, United Kingdom,",
    "with offices in Oslo and Singapore.",
    "The Company was founded in 2014 by Dana Whitfield.",
    "Rachel Osei, Partner at Grayfield Advisory, led the review.",
    "",
    "2. Team",
    "The Company's CTO, Elif Sandoval, joined from Seaquell Systems in 2019.",
    "Engineering headcount is 48.",
    "",
    "3. Market",
    "The Company competes with Seaquell, Orbit Marine and Tidecrest Data.",
    "Key customers include Harrowgate Shipping, Atlantic Reefer Lines and Lysander Marine",
    "Insurance.",
    "Norway and Singapore are the fastest-growing markets.",
    "",
    "4. Technology",
    "Tern Ocean's platform is hosted on AWS and uses PostgreSQL.",
    "",
    "5. Risks",
    "The Company relies on a single data supplier, Oceanfeed AIS.",
]


def _pdf(lines, path: str) -> None:
    """A minimal, valid one-page PDF with Helvetica text — no PDF library needed."""
    y = 780
    ops = ["BT", "/F1 11 Tf", "13 TL", f"50 {y} Td"]
    for ln in lines:
        esc = ln.replace("\\", "\\\\").replace("(", "\\(").replace(")", "\\)")
        ops.append(f"({esc}) Tj T*")
    ops.append("ET")
    stream = zlib.compress("\n".join(ops).encode("latin-1"))
    objs = [
        b"<< /Type /Catalog /Pages 2 0 R >>",
        b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
        b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 842] /Contents 4 0 R "
        b"/Resources << /Font << /F1 5 0 R >> >> >>",
        b"<< /Length " + str(len(stream)).encode() + b" /Filter /FlateDecode >>\nstream\n"
        + stream + b"\nendstream",
        b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica /Encoding /WinAnsiEncoding >>",
    ]
    out = bytearray(b"%PDF-1.4\n")
    offs = []
    for i, o in enumerate(objs, start=1):
        offs.append(len(out))
        out += f"{i} 0 obj\n".encode() + o + b"\nendobj\n"
    xref = len(out)
    out += f"xref\n0 {len(objs) + 1}\n0000000000 65535 f \n".encode()
    for o in offs:
        out += f"{o:010d} 00000 n \n".encode()
    out += (f"trailer\n<< /Size {len(objs) + 1} /Root 1 0 R >>\nstartxref\n{xref}\n%%EOF\n"
            .encode())
    with open(path, "wb") as fh:
        fh.write(bytes(out))


def codename_docx(path: str) -> None:
    """CG 2.6: a deal-codename document. Its text never names the company; its file name and
    title carry only the codename (the due-diligence report's title ties the two)."""
    import docx
    d = docx.Document()
    d.add_heading("Project Albatross — Integration Plan", 1)
    d.add_paragraph("Day-one priorities were agreed with Harbourline Capital.")
    d.add_heading("Workstreams", 2)
    for line in ["Data platform consolidation onto Snowflake",
                 "Renewal of the Oceanfeed AIS data licence",
                 "Sales office opening in Singapore"]:
        d.add_paragraph(line, style="List Bullet")
    d.add_paragraph("Oceanfeed AIS will be asked for a three-year term.")
    d.save(path)


CUSTOMER_HEALTH = [
    # Customer, ARR (USD), Health
    ("Harrowgate Shipping", 2100000, "Green"),
    ("Atlantic Reefer Lines", 1650000, "Amber"),
    ("Kestrel Bulk Carriers", 410000, "Green"),
]


def customer_health_xlsx(path: str) -> None:
    """CG 2.6: names the company ONLY in its file name ("TernOcean …"); the sheet's own title
    does not."""
    import openpyxl
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "Health"
    ws.append(["Customer health review — Q3 FY26"])
    ws.append([])
    ws.append(["Customer", "ARR (USD)", "Health"])
    for row in CUSTOMER_HEALTH:
        ws.append(list(row))
    wb.save(path)


FILES = {
    "TernOcean Sales Pipeline FY26.xlsx": pipeline_xlsx,
    "Board Meeting Q3 FY26.pptx": board_deck_pptx,
    "Board Minutes Q3 FY26.docx": minutes_docx,
    "TernOcean Technology Portfolio 2026.docx": tech_portfolio_docx,
    "Competitor Mapping - Data Products.xlsx": competitors_xlsx,
    "Schedule 3 - SLA.docx": sla_docx,
    "Tech Due Diligence Report.pdf": lambda p: _pdf(DD_LINES, p),
    # CG 2.6 — a codename document and a file-name-only subject document
    "Project Albatross - Integration Plan.docx": codename_docx,
    "TernOcean Customer Health Q3.xlsx": customer_health_xlsx,
}


def build(out: str = OUT) -> None:
    os.makedirs(out, exist_ok=True)
    for name, fn in FILES.items():
        fn(os.path.join(out, name))


if __name__ == "__main__":
    build()
    print(f"wrote {len(FILES)} documents to {OUT}")
