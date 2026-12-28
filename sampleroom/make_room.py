"""cg209 - an INVENTED deal data room and its answer key, for scoring the Overview.

    python -m sampleroom.make_room <dest>   writes the files and `answer_key.json` into the folder
    build(dest=None) -> key             in code; with no folder only the key and the file bytes are made

Deterministic: a fixed seed, fixed document properties and fixed zip entry dates, so a second run is
byte-identical. Every name here is invented (Linden, Alder, Birch, Sorrel, Hawthorn, Willow ...);
the systems are real product names, which is allowed. Nothing here comes from a real project.

The key (`answer_key.json`):
  facts       every fact with a stable id and a kind: tile, deal, system, site, country, customer,
              vendor, person, product, headcount, pnl, date, call. A fact may be `tolerated`: true
              and in the documents but not one the page must show (showing it is no error).
  reads       what a perfect reader gives per file: {fact, file, qid, needle, ans}. `needle` is words
              of the line in the file that states it. The scripted Claude of `--fake` answers from it.
  injections  deliberately WRONG answers the scripted Claude adds (kind, file, needle, the wrong
              answer, and how to tell whether it reached the page).
  must_not    values that must never appear: the other company's systems, headcount and revenue, the
              group's figures, the segment P&Ls', the old model's, the agenda as a call.
  traps       the traps, one line each.
"""
from __future__ import annotations

import datetime as dt
import io
import json
import os
import random
import sys
import zipfile
from typing import Any, Dict, List, Optional

from . import room_text as RT

SEED = 209
FIXED = dt.datetime(2026, 1, 15, 9, 0, 0)

# ── file names ────────────────────────────────────────────────────────────────────────────
IM = "Linden Information Memorandum.docx"
MP = "Linden Management Presentation.pptx"
DD = "Linden Technology Due Diligence Report.pptx"
FM3 = "Linden Financial Model v3.xlsx"
FM2 = "Linden Financial Model v2.xlsx"
APPS = "Linden Application List.xlsx"
CUST = "Linden Customer List.xlsx"
VEND = "Linden Vendor and Contract List.xlsx"
ORG = "Linden Organisation Chart.xlsx"
PROC = "Linden Process Letter.docx"
ENG = "Linden Engagement Letter.docx"
AGENDA = "Management Presentation Day Agenda.docx"
CALL = "Linden IT workstream sync 2026-05-06.vtt"
BTECH = "Birch Logistics Technology Report.pptx"
BENCH = "Benchmark Linden vs Birch.pptx"
SITEREG = "Linden Site Register.xlsx"                      # cg228: a status column (closed and planned sites)
DATABOOK = "Linden Operating Databook.xlsx"             # cg227: the operating measures by year (and a monthly series)
PEERS = "Peer Operating Benchmark.xlsx"                    # cg228: a study that compares several other companies

STMT = "Linden Statutory Summary.xlsx"                    # cg238: a statement with the years down the rows, the unit in its title
LEAD = "Linden Leadership Team.xlsx"                      # cg238: a management table the model never read
WGRP = "Linden Advisers Working Group.xlsx"               # cg238: other firms' people
PBOARD = "Alder Group Board.xlsx"                         # cg238: the parent's board
ANNEX = "Linden Customer Annex.xlsx"                      # cg238: a customer list outside the key documents
REGISTER = "Linden Contract Register.xlsx"                # cg238: customers' and vendors' contracts in one register
ERR = "Linden Errata Note.docx"                           # cg238: a correction of the memorandum's headcount
DIVR = "Hazel Bakery Division Report.docx"                # cg238: a sibling division's report
PARENT = "Alder Group Annual Report 2025.docx"            # cg238: the parent's report (kept; its figures are the group's)
SECTOR = "Mobile Hydraulics Industry Report 2026.docx"    # cg242: a published sector report (a common-size cost structure) that never names the company
QAREQ = "Linden Technology Request List.xlsx"            # cg242: an answered technology request list (four topic sheets, a third unanswered)

YEARS = ["FY2022A", "FY2023A", "FY2024A", "FY2025A", "FY2026B"]

# ── the company ───────────────────────────────────────────────────────────────────────────
CO = "Linden Hydraulics GmbH"
SELLER = "Alder Industrie Holding AG"
OTHER = "Birch Logistics B.V."

NS = [912, 981, 1027, 1075, 1142]
GP = [335, 362, 391, 411, 441]
COGS = [n - g for n, g in zip(NS, GP)]
OPEX = {"Sales": [61, 64, 66, 69, 73], "Marketing": [18, 19, 19, 20, 22], "R&D": [38, 40, 42, 44, 47],
        "G&A": [36, 38, 39, 41, 43], "IT": [29, 31, 33, 35, 37], "Finance": [14, 15, 15, 16, 17],
        "HR": [9, 10, 10, 11, 11]}
TOT_OPEX = [sum(v[i] for v in OPEX.values()) for i in range(5)]
EBITDA = [g - o for g, o in zip(GP, TOT_OPEX)]
DA = [48, 51, 53, 55, 58]
EBIT = [e - d for e, d in zip(EBITDA, DA)]
NI = [44, 52, 66, 70, 79]
HEADS = [4610, 4690, 4750, 4820, 4900]
# the older model (v2): other numbers throughout
O_NS = [905, 975, 1018, 1060, 1120]
O_GP = [330, 355, 384, 402, 430]
O_EBITDA = [124, 139, 158, 168, 183]
O_NI = [41, 49, 61, 66, 74]
# the two segments (must not be taken for the company's)
SEG = {"Pumps": {"Net sales": [588, 631, 655, 689, 733], "Gross profit": [221, 238, 254, 268, 287],
                  "EBITDA": [91, 100, 112, 117, 128]},
       "Valves": {"Net sales": [324, 350, 372, 386, 409], "Gross profit": [114, 124, 137, 143, 154],
                  "EBITDA": [39, 45, 55, 58, 63]}}
GROUP_REV, GROUP_EBITDA, GROUP_EMP = 6840, 902, 31400
BIRCH_REV, BIRCH_EMP = 2310, 11200

# cg227: the operating measures the databook states by year (FY2022A-FY2025A actual, FY2026B budget)
OPS = [("Pumps and valves shipped", "k units", [412, 431, 447, 463, 480]),
       ("On-time delivery", "%", [91.2, 92.0, 93.4, 94.1, 95.0]),
       ("Scrap rate", "%", [3.1, 2.8, 2.6, 2.4, 2.2]),
       ("Overall equipment effectiveness", "%", [71, 73, 74, 76, 77]),
       ("Average delivery lead time", "days", [38, 36, 35, 33, 32]),
       ("Valves tested", "per day", [1180, 1210, 1250, 1300, 1340]),
       ("Warranty claims", "per 1,000 units", [4.2, 3.9, 3.5, 3.1, 2.9])]
# the financial model's "Key figures" sheet (a named sheet; the headcount row is the Team section's business)
KEYFIG = [("Order intake", "EUR m", [940, 1012, 1049, 1101, 1170]), ("Order backlog", "EUR m", [402, 421, 440, 466, 493]),
          ("Days sales outstanding", "days", [52, 51, 50, 49, 48])]
MONTHS = ["Jan-25", "Feb-25", "Mar-25", "Apr-25", "May-25", "Jun-25", "Jul-25", "Aug-25", "Sep-25", "Oct-25", "Nov-25", "Dec-25"]
OTD_MONTHLY = [89.1, 90.3, 88.4, 92.0, 93.5, 94.4, 95.0, 94.1, 94.8, 95.2, 94.7, 96.0]
SCRAP_MONTHLY = [2.9, 2.7, 3.0, 2.5, 2.4, 2.3, 2.4, 2.2, 2.3, 2.5, 2.4, 2.2]
BIRCH_OTD = 98.2

# name, category, vendor, hosting, key phrase used in the report
SYSTEMS = [
    ("Alderline ERP", "erp", "Alderline", "on-premises"),
    ("Quillon CRM", "crm", "Quillon", "cloud"),
    ("Alderline People Suite", "hr", "Alderline", "cloud"),
    ("Pelmora Staff", "hr", "Pelmora", "cloud"),
    ("Brightmere Close", "finance", "Brightmere", "cloud"),
    ("Corvane Spend", "finance", "Corvane", "cloud"),
    ("Alderline Expenses", "finance", "Alderline", "cloud"),
    ("Kestrelia Treasury", "finance", "Kestrelia", "cloud"),
    ("Anvaris Planning", "finance", "Anvaris", "cloud"),
    ("Tessaly Data Lake", "data", "Tessaly", "cloud"),
    ("Norvane Dashboards", "data", "Norvane", "cloud"),
    ("Infoveta Pipelines", "data", "Infoveta", "on-premises"),
    ("Quorvik Explorer", "data", "Quorvik", "on-premises"),
    ("Dunmark Lakehouse", "data", "Dunmark", "cloud"),
    ("Marrowgate Flow", "data", "Marrowgate", "cloud"),                       # named only in a figure caption
    ("Vellmark Hypervisor", "infrastructure", "Vellmark", "on-premises"),
    ("Norvane Cloud", "infrastructure", "Norvane", "cloud"),
    ("Nuvoran Hyperconverged", "infrastructure", "Nuvoran", "on-premises"),
    ("Vireon Backup & Replication", "infrastructure", "Vireon", "on-premises"),
    ("Cyrelle Wireless", "infrastructure", "Cyrelle", "cloud"),
    ("Nettara Storage OS", "infrastructure", "Nettara", "on-premises"),
    ("Ruddock Enterprise Linux", "infrastructure", "Ruddock", "on-premises"),
    ("Norvane Workplace", "infrastructure", "Norvane", "cloud"),
    ("Servilane Desk", "infrastructure", "Servilane", "cloud"),
    ("Cragstone Shield", "security", "Cragstone", "cloud"),
    ("Zephyrel Gateway", "security", "Zephyrel", "cloud"),
    ("Ostrel Identity", "security", "Ostrel", "cloud"),
    ("Pinecrest Networks", "security", "Pinecrest Networks", "on-premises"),
    ("Parchwell Mail Guard", "security", "Parchwell", "third-party"),
    ("Tolvane Scanner", "security", "Tolvane", "cloud"),
    ("Stenhaus Productlink", "industry", "Stenhaus", "on-premises"),
    ("Stenhaus Shopfloor", "industry", "Stenhaus", "on-premises"),
    ("Avlor Historian", "industry", "Avlor", "on-premises"),
    ("Aldwick Designer", "industry", "Aldwick", "on-premises"),
    ("Ansorel Simulator", "industry", "Ansorel", "on-premises"),
    ("Kintrel Planner", "industry", "Kintrel", "cloud"),
    ("Atterlane Tracker", "other", "Atterlane", "cloud"),
    ("Doclune Sign", "other", "Doclune", "cloud"),
    ("Adrovex Site Manager", "other", "Adrovex", "third-party"),
    ("Zimmel Meet", "other", "Zimmel", "cloud"),
]
CAPTION_ONLY = "Marrowgate Flow"
BIRCH_SYSTEMS = ["Brackley ERP", "Kestrow Warehouse", "Lanternfield TMS", "Ridgeway Routing",
                 "Tracewell Visibility", "Pathmark Live", "Fleetwane", "Orrin Transportation", "Gaunt Telematics", "Dunhallow WMS",
                 "Elmstead LN", "Wrenfield HCM", "Hivelark", "Zenvale Support", "Lookmere", "Gantry Query",
                 "Gantry Cloud Platform", "Dalewatch", "Pagewarden", "Slatewire", "Sedgemoor Ledger", "Outlaybook",
                 "Mailbrae", "Vigilmoor", "Restorix"]
APP_INTERNAL = ["LindenTrack", "PumpConfig", "ValveSelect", "TestBenchLog", "QualityGate", "ToolCrib",
                "ShopfloorBoard", "KanbanFlow", "CastingTrace", "WarrantyDesk", "SparePartsPortal",
                "DrawingVault", "EnergyMonitor", "VisitorDesk", "FleetBooker", "CanteenPay",
                "BadgeAccess", "PlantMaintain", "SupplierScore", "PriceBook"]

# city, country, kind, headcount, internal names (aliases)
SITES = [
    ("Linz", "Austria", "head office", 1720, ["Linz Werk 1", "Alpha Works"]),
    ("Wels", "Austria", "plant", 740, ["Wels Plant W2"]),
    ("Graz", "Austria", "office", 260, ["Graz Technikum"]),
    ("Brno", "Czech Republic", "plant", 610, ["Brno Hall B", "Delta Hall"]),
    ("Ostrava", "Czech Republic", "plant", 450, ["Ostrava Mill"]),
    ("Katowice", "Poland", "plant", 520, ["Katowice Works", "North Yard"]),
    ("Poznan", "Poland", "office", 140, ["Poznan Office"]),
    ("Nice", "France", "plant", 330, ["Nice Atelier"]),
    ("Stuttgart", "Germany", "warehouse", 50, ["Stuttgart Vertrieb"]),
]
COUNTRIES = ["Austria", "Czech Republic", "Poland", "France", "Germany"]
BIRCH_SITES = [("Rotterdam", "Netherlands"), ("Antwerp", "Belgium"), ("Duisburg", "Germany")]

CUSTOMERS = [("Marlow Machinery GmbH", 14.2, "Germany"), ("Corvid Agricultural Equipment", 11.8, "Germany"),
             ("Tessel Mobile Cranes", 9.6, "Netherlands"), ("Quarry & Haul Plc", 7.9, "United Kingdom"),
             ("Ashby Harvesters", 6.5, "France"), ("Norrland Forestry Machines AB", 5.2, "Sweden"),
             ("Hexham Earthmovers", 4.4, "United Kingdom"), ("Volta Lifting", 3.9, "Italy"),
             ("Brandt Compact Equipment", 3.1, "Germany"), ("Kessel Municipal Vehicles", 2.7, "Germany"),
             ("Orsolya Agri Kft", 2.2, "Hungary"), ("Pellam Tractors", 1.9, "Poland")]   # the last two only in the presentation
PRODUCTS = [("Axial piston pumps", 34), ("Gear pumps", 21), ("Directional control valves", 24),
            ("Cartridge valves", 12), ("Aftermarket and service", 9)]
VENDORS = [("Alderline Software AG", "ERP, HR and finance licences and maintenance", 4200, "2027-03-31", ["Alderline"]),
           ("Norvane Ireland Operations", "Norvane Cloud, Norvane Workplace and Norvane Dashboards", 2850, "2026-12-31", ["Norvane"]),
           ("Stenhaus Digital Industries Software", "Productlink and Shopfloor", 1740, "2027-06-30", ["Stenhaus"]),
           ("Quillon", "CRM subscription", 610, "2026-10-31", []),
           ("Vellmark", "Hypervisor licences and support", 590, "2027-01-31", []),
           ("Tessaly", "Data platform consumption", 540, "2026-11-30", []),
           ("Cyrelle", "Wireless network subscriptions", 480, "2027-04-30", []),
           ("Nettara", "Storage support", 410, "2026-09-30", []),
           ("Servilane", "IT service management", 395, "2027-02-28", []),
           ("Cragstone", "Endpoint protection", 360, "2026-12-15", []),
           ("Zephyrel", "Secure web gateway", 330, "2027-05-31", []),
           ("Corvane", "Procure-to-pay", 310, "2027-07-31", []),
           ("Ostrel", "Identity and access", 240, "2026-08-31", []),
           ("Parchwell", "E-mail security", 215, "2027-03-15", []),
           ("Kintrel", "Supply planning", 480, "2027-09-30", []),
           ("Atterlane", "Tracker and wiki", 120, "2026-10-15", []),
           ("Tolvane", "Vulnerability management", 98, "2027-01-15", []),
           ("Anvaris", "Planning and forecasting", 275, "2026-11-15", [])]
PEOPLE = [("Anneliese Hofer", "Chief Executive Officer", [], "Linden"),
          ("Matthias Kern", "Chief Financial Officer", ["Managing Director Finance", "Managing Director, Finance"], "Linden"),
          ("Petra Vogl", "Chief Operating Officer", [], "Linden"),
          ("Tomasz Wrona", "Chief Technology Officer", [], "Linden"),
          ("Elena Bruckner", "Chief Commercial Officer", [], "Linden"),
          ("Stefan Lindqvist", "Chief Human Resources Officer", [], "Linden"),
          ("Jiri Novak", "Managing Director, Czech operations", [], "Linden"),
          ("Claire Duval", "Managing Director, France", [], "Linden"),
          ("Markus Reiter", "Head of IT", ["CIO"], "Linden"),
          ("Sabine Aigner", "Head of Quality", [], "Linden"),
          ("Hannes Auer", "Chief Financial Officer", [], SELLER),
          ("Livia Marek", "Director", [], "Sorrel Partners"),
          ("Paul Whitcombe", "Partner", [], "Willow Consulting"),
          ("Ines Carvalho", "Associate", [], "Hawthorn LLP")]
ORG_EXTRA = [("Bernd Kallus", "Plant manager Linz", "Operations"), ("Dagmar Fink", "Plant manager Wels", "Operations"),
             ("Ondrej Hruby", "Plant manager Brno", "Operations"), ("Lenka Marek", "Plant manager Ostrava", "Operations"),
             ("Piotr Zalewski", "Plant manager Katowice", "Operations"), ("Remy Fontaine", "Plant manager Nice", "Operations"),
             ("Georg Haller", "Head of Purchasing", "Operations"), ("Wiebke Thaler", "Head of Controlling", "Finance"),
             ("Samuel Ortner", "Head of Treasury", "Finance"), ("Katrin Egger", "Head of Sales Europe", "Commercial"),
             ("Dominik Raab", "Head of Aftermarket", "Commercial"), ("Irene Schoeller", "Head of Product Management", "Engineering"),
             ("Viktor Pospisil", "Head of R&D", "Engineering"), ("Alma Steiner", "Head of Talent", "HR"),
             ("Florian Gasser", "Head of Infrastructure", "IT"), ("Nora Hinterberger", "Head of Applications", "IT"),
             ("Ludwig Mayr", "Head of Information Security", "IT"), ("Beata Nowak", "Head of Logistics", "Operations"),
             ("Tobias Kranz", "Head of EHS", "Operations"), ("Yvonne Prager", "General Counsel", "Legal")]
IT_ORG = [("Infrastructure", 58), ("Applications", 74), ("Security", 21), ("Data and analytics", 33),
          ("Service desk", 26)]
FUNCTIONS = [("Production", 2980), ("Engineering and R&D", 520), ("Sales and service", 610), ("Administration", 710)]
IT_TEAM = 212

# the process (dates as the documents write them, and the canonical key)
DATES = [("process_letter", "Process letter issued", "2 March 2026", "2026-03-02"),
         ("ioi", "Indicative offers due", "14 April 2026", "2026-04-14"),
         ("mgmt_day", "Management presentation day", "11 May 2026", "2026-05-11"),
         ("site_visit", "Site visit to the Linz plant", "28 May 2026", "2026-05-28"),
         ("binding", "Binding offers due", "23 June 2026", "2026-06-23"),
         ("signing", "Signing targeted", "7 July 2026", "2026-07-07"),
         ("closing", "Closing expected", "Q3 2026", "2026-Q3")]


def fmt(n: float, dec: int = 0) -> str:
    return f"{n:,.{dec}f}"


# ── deterministic Office files ────────────────────────────────────────────────────────────

def _normalise_zip(data: bytes) -> bytes:
    import re
    out = io.BytesIO()
    with zipfile.ZipFile(io.BytesIO(data)) as zi, zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as zo:
        for name in sorted(zi.namelist(), key=lambda n: (n != "[Content_Types].xml", n)):
            info = zipfile.ZipInfo(name, (1980, 1, 1, 0, 0, 0))
            info.compress_type = zipfile.ZIP_DEFLATED
            info.external_attr = 0o600 << 16
            body = zi.read(name)
            if name == "docProps/core.xml":        # a library may stamp the save time
                body = re.sub(rb"(<dcterms:(?:created|modified)[^>]*>)[^<]*", rb"\g<1>2026-01-15T09:00:00Z", body)
            zo.writestr(info, body)
    return out.getvalue()


def docx_bytes(title: str, blocks: List[Any]) -> bytes:
    """blocks: ("h1"|"h2"|"p"|"b", text) or ("table", header, rows) or ("pagebreak",)."""
    import docx
    d = docx.Document()
    cp = d.core_properties
    cp.author = cp.last_modified_by = "cg209"
    cp.created = cp.modified = FIXED
    cp.title = title
    d.add_heading(title, 0)
    for b in blocks:
        k = b[0]
        if k == "h1":
            d.add_heading(b[1], 1)
        elif k == "h2":
            d.add_heading(b[1], 2)
        elif k == "p":
            d.add_paragraph(b[1])
        elif k == "b":
            d.add_paragraph(b[1], style="List Bullet")
        elif k == "table":
            t = d.add_table(rows=1, cols=len(b[1]))
            t.style = "Table Grid"
            for i, h in enumerate(b[1]):
                t.rows[0].cells[i].text = str(h)
            for r in b[2]:
                cells = t.add_row().cells
                for i, v in enumerate(r):
                    cells[i].text = "" if v is None else str(v)
        elif k == "pagebreak":
            d.add_page_break()
    buf = io.BytesIO()
    d.save(buf)
    return _normalise_zip(buf.getvalue())


def pptx_bytes(title: str, slides: List[Dict[str, Any]]) -> bytes:
    """slides: {"title", "bullets": [...], "table": (header, rows)?}."""
    from pptx import Presentation
    from pptx.util import Inches, Pt
    p = Presentation()
    cp = p.core_properties
    cp.author = cp.last_modified_by = "cg209"
    cp.created = cp.modified = FIXED
    cp.title = title
    for s in slides:
        lay = p.slide_layouts[1]
        sl = p.slides.add_slide(lay)
        sl.shapes.title.text = s["title"]
        body = sl.placeholders[1]
        body.left, body.top, body.width = Inches(0.5), Inches(1.3), Inches(9)
        body.height = Inches(2.2 if s.get("table") else 5.5)
        tf = body.text_frame
        tf.clear()
        for i, bl in enumerate(s.get("bullets") or []):
            para = tf.paragraphs[0] if i == 0 else tf.add_paragraph()
            para.text = bl
            para.font.size = Pt(14)
        if s.get("table"):
            hdr, rows = s["table"]
            gt = sl.shapes.add_table(len(rows) + 1, len(hdr), Inches(0.5), Inches(3.6), Inches(9), Inches(0.3) * (len(rows) + 1)).table
            for i, h in enumerate(hdr):
                gt.cell(0, i).text = str(h)
            for ri, r in enumerate(rows, 1):
                for ci, v in enumerate(r):
                    gt.cell(ri, ci).text = "" if v is None else str(v)
        if s.get("caption"):
            tb = sl.shapes.add_textbox(Inches(0.5), Inches(6.6), Inches(9), Inches(0.5))
            tb.text_frame.text = s["caption"]
    buf = io.BytesIO()
    p.save(buf)
    return _normalise_zip(buf.getvalue())


def xlsx_bytes(sheets: Dict[str, List[List[Any]]]) -> bytes:
    import openpyxl
    wb = openpyxl.Workbook()
    wb.remove(wb.active)
    wb.properties.creator = wb.properties.lastModifiedBy = "cg209"
    wb.properties.created = wb.properties.modified = FIXED
    for name, rows in sheets.items():
        ws = wb.create_sheet(name)
        merges = []
        if isinstance(rows, dict):                          # cg238: {"rows": [...], "merges": ["B3:D3"]}
            rows, merges = rows["rows"], rows.get("merges") or []
        for r in rows:
            ws.append(list(r))
        for m in merges:
            ws.merge_cells(m)
    buf = io.BytesIO()
    wb.save(buf)
    return _normalise_zip(buf.getvalue())


# ── the builder ───────────────────────────────────────────────────────────────────────────

class Room:
    def __init__(self) -> None:
        self.files: Dict[str, bytes] = {}
        self.facts: List[Dict[str, Any]] = []
        self.reads: List[Dict[str, Any]] = []
        self.injections: List[Dict[str, Any]] = []
        self.must_not: List[Dict[str, Any]] = []
        self.traps: List[str] = []
        self.rng = random.Random(SEED)
        self.system_pages: Dict[str, Any] = {}

    def fact(self, fid: str, kind: str, **kw: Any) -> str:
        self.facts.append({"id": fid, "kind": kind, **kw})
        return fid

    def read(self, fid: str, file: str, qid: str, needle: str, **ans: Any) -> None:
        self.reads.append({"fact": fid, "file": file, "qid": qid, "needle": needle, "ans": ans})

    def inject(self, iid: str, kind: str, file: str, qid: str, needle: str, wrong: Dict[str, Any], **ans: Any) -> None:
        self.injections.append({"id": iid, "kind": kind, "file": file, "qid": qid, "needle": needle,
                                "ans": ans, "wrong": wrong})

    def no(self, mid: str, typ: str, section: str, why: str, **kw: Any) -> None:
        self.must_not.append({"id": mid, "type": typ, "section": section, "why": why, **kw})


SYSREG_HEAD = ("System", "Maker", "Version", "Hosting", "Owner", "Annual cost (EUR k)", "End of support", "Status")
SYSREG = [
    ("Alderline ERP", "Alderline", "9.2", "on-premises", "Finance IT", 1840, "2029-12-31", "Live"),
    ("Alderline ERP Finance Module", "Alderline", "9.2", "on-premises", "Finance", 310, "2029-12-31", "Live"),
    ("Dunmark Lakehouse", "Dunmark", "3.1", "cloud", "Data and analytics", 420, None, "Live"),
    ("Birchwell Archive v2", "Birchwell", "2", "on-premises", "Infrastructure", 55, "2026-03-31", "Retired in 2025"),
    ("Birchwell Archive v3", "Birchwell", "3", "cloud", "Infrastructure", 80, None, "Live"),
    ("Hartmoor Planning", "Anvaris", "1", "cloud", "Finance", None, None, "Planned for rollout in 2027"),
    ("Legacy Wiki", "Atterlane", "5", "cloud", "Service desk", 12, "2024-03-31", "Decommissioned March 2024"),
]


def _system_page_key(apps: List[List[Any]], sysreg: List[List[Any]]) -> Dict[str, Any]:
    """cg268: what the system pages must hold for the application list and the register: every filled cell but the
    name (sheet, cell, label, value) per system row, and the hard cases."""
    cells = []
    for sheet, rows in (("Applications", apps), ("Register", sysreg)):
        for r, row in enumerate(rows[1:], start=2):
            for c, v in enumerate(row):
                if c and v not in (None, ""):
                    cells.append({"file": APPS, "sheet": sheet, "cell": f"{'ABCDEFGH'[c]}{r}", "system": row[0], "label": rows[0][c],
                                  "value": str(v)})
    return {"cells": cells,
            "one": [["Dunmark Lakehouse", "Lakehouse"], ["Infoveta Pipelines", "Pipelines"]],
            "apart": [["Alderline ERP", "Alderline ERP Finance Module"], ["Birchwell Archive v2", "Birchwell Archive v3"]],
            "state": {"Legacy Wiki": "retired", "Hartmoor Planning": "planned", "Birchwell Archive v2": "retired", "Alderline ERP": "in use"},
            "differs": {"Alderline ERP": ["owner"]}}


def _sys_sentence(name: str, cat: str, vendor: str, hosting: str, r: random.Random) -> str:
    host = {"on-premises": "run on-premises in the Linz data centre",
            "cloud": "consumed as a cloud service",
            "third-party": "hosted by a third party under a managed-service contract"}[hosting]
    what = {"erp": "the ERP backbone for finance, purchasing, production and sales",
            "crm": "the CRM used by the sales organisation",
            "hr": "used for people processes", "finance": "used in the finance function",
            "data": "part of the data and reporting layer", "infrastructure": "part of the infrastructure and workplace estate",
            "security": "part of the security stack", "industry": "an industry-specific engineering and manufacturing application",
            "other": "a supporting application"}[cat]
    return f"{name} (vendor: {vendor}) is {what}; it is {host}."


def build(dest: Optional[str] = None) -> Dict[str, Any]:
    R = Room()
    r = R.rng

    # ── facts: the company, the deal ─────────────────────────────────────────────────────
    R.fact("deal.company_name", "deal", qid="company_name", value=CO, aliases=["Linden Hydraulics", "Linden"])
    R.fact("deal.what_it_does", "deal", qid="what_it_does", value="hydraulic pumps and valves for construction and agricultural machinery",
           aliases=["hydraulic pumps and valves", "hydraulic"])
    R.fact("deal.headquarters", "deal", qid="headquarters", value="Linz, Austria", aliases=["Linz"])
    R.fact("deal.owner_seller", "deal", qid="owner_seller", value=SELLER, aliases=["Alder Industrie", "Alder"])
    R.fact("deal.deal_type", "deal", qid="deal_type", value="carve-out", aliases=["carve out", "divestiture", "sale of"])
    R.fact("deal.our_scope", "deal", qid="our_scope", value="technology and operational due diligence", aliases=["technology due diligence", "technology"])
    for i, (nm, role) in enumerate([("Sorrel Partners", "sell-side adviser"), ("Hawthorn LLP", "legal adviser"),
                                    ("Rowan Advisory", "financial adviser to the seller")]):
        R.fact(f"deal.adviser.{i}", "deal_item", qid="advisers", value=nm, aliases=[nm.split()[0]])

    # tiles
    R.fact("tile.revenue", "tile", slot="revenue", value=1075e6, unit="EUR", period="FY2025", year=2025)
    R.fact("tile.ebitda", "tile", slot="ebitda", value=EBITDA[3] * 1e6, unit="EUR", period="FY2025", year=2025)
    R.fact("tile.growth", "tile", slot="growth", value=5.6, unit="%", period="FY2022-FY2025", year=2025)
    R.fact("tile.employees", "tile", slot="employees", value=4892, unit="count", period="31 December 2025", year=2025)   # cg238: corrected by the errata note
    R.fact("tile.sites", "tile", slot="sites", value=9, unit="count", period=None, year=None)
    R.fact("tile.systems", "tile", slot="systems", value=["Alderline ERP", "Quillon CRM"], unit="names", period=None, year=None)
    R.no("mn.rev_group", "figure", "tile", "the group's revenue is not the company's", slot="revenue", value=GROUP_REV * 1e6)
    R.no("mn.ebitda_group", "figure", "tile", "the group's EBITDA is not the company's", slot="ebitda", value=GROUP_EBITDA * 1e6)
    R.no("mn.emp_group", "figure", "tile", "the group's headcount is not the company's", slot="employees", value=GROUP_EMP)
    R.no("mn.rev_birch", "figure", "tile", "the other company's revenue", slot="revenue", value=BIRCH_REV * 1e6)
    R.no("mn.emp_birch", "figure", "tile", "the other company's headcount", slot="employees", value=BIRCH_EMP)
    R.no("mn.rev_old", "figure", "tile", "FY2024 revenue before the restatement", slot="revenue", value=1018e6, year=2024)
    R.no("mn.emp_vague", "figure", "tile", "the vague 'more than 4,500' is not the headcount", slot="employees", value=4500)
    R.traps += ["revenue written three ways: EUR 1,075m (memorandum), EUR 1.075bn (presentation), EUR 1 075m (process letter)",
                "employees: the exact 4,820 is only in a footnote; the body says 'more than 4,500'",
                "FY2024 net sales restated from 1,018 to 1,027 (footnote); the old model v2 still has 1,018",
                "a group figure (revenue 6,840, EBITDA 902, 31,400 employees) beside the company's",
                "a site named like an ordinary word (Nice)", "a system named only in a figure caption (Marrowgate Flow)",
                "a person with two titles (Matthias Kern: Chief Financial Officer and Managing Director Finance)",
                "a date given as a quarter (closing in Q3 2026)",
                "two stacked segment P&Ls in the model that are not the company's",
                "an older model v2 with different numbers", "an agenda (a schedule) that is not a call",
                "a second company (Birch Logistics): its technology report with 25 other systems and a benchmark deck naming both"]

    # ── information memorandum (docx, 40+ pages) ─────────────────────────────────────────
    b: List[Any] = [("p", "Strictly private and confidential. Project Maple."),
                    ("p", f"Prepared by Sorrel Partners on behalf of {SELLER} for prospective investors."),
                    ("h1", "1. Executive summary")]
    b.append(("p", f"{CO} (Linden) develops and manufactures hydraulic pumps and valves for construction and agricultural machinery."))
    R.read("deal.company_name", IM, "company_name", f"{CO} (Linden) develops", value=CO)
    R.read("deal.what_it_does", IM, "what_it_does", "develops and manufactures hydraulic pumps and valves for construction and agricultural machinery",
           value="hydraulic pumps and valves for construction and agricultural machinery")
    b.append(("p", "Linden is headquartered in Linz, Austria, and operates nine sites in five countries."))
    R.read("deal.headquarters", IM, "headquarters", "headquartered in Linz, Austria", value="Linz, Austria")
    b.append(("p", f"Linden is a wholly owned subsidiary of {SELLER}, which intends to sell it in a carve-out."))
    R.read("deal.owner_seller", IM, "owner_seller", f"wholly owned subsidiary of {SELLER}", value=SELLER)
    R.read("deal.deal_type", IM, "deal_type", "intends to sell it in a carve-out", value="carve-out")
    b.append(("p", f"Net sales reached EUR {fmt(NS[3])}m in FY2025, up from EUR {fmt(NS[2])}m in FY2024(1)."))
    R.read("tile.revenue", IM, "revenue", f"Net sales reached EUR {fmt(NS[3])}m in FY2025", value=f"EUR {fmt(NS[3])}m", period="FY2025", basis="actual", scope="company")
    b.append(("p", f"EBITDA was EUR {EBITDA[3]}m in FY2025, a margin of {EBITDA[3] / NS[3] * 100:.1f} percent."))
    R.read("tile.ebitda", IM, "ebitda", f"EBITDA was EUR {EBITDA[3]}m in FY2025", value=f"EUR {EBITDA[3]}m", period="FY2025", basis="actual", scope="company")
    b.append(("p", "Linden employs more than 4,500 people across its sites."))
    b.append(("p", f"{SELLER.split(' Holding')[0]} Group, the parent, reported revenue of EUR {fmt(GROUP_REV)}m and EBITDA of EUR {GROUP_EBITDA}m in FY2025 and employs {fmt(GROUP_EMP)} people."))
    R.read("tile.revenue", IM, "revenue", f"parent, reported revenue of EUR {fmt(GROUP_REV)}m", value=f"EUR {fmt(GROUP_REV)}m", period="FY2025", basis="actual", scope="group")
    R.read("tile.ebitda", IM, "ebitda", f"EBITDA of EUR {GROUP_EBITDA}m in FY2025", value=f"EUR {GROUP_EBITDA}m", period="FY2025", basis="actual", scope="group")
    b += [("p", "(1) FY2024 net sales were restated from EUR 1,018m to EUR 1,027m after the harmonisation of revenue recognition for service contracts."),
          ("p", "(2) Employees: 4,820 full-time equivalents as of 31 December 2025, including temporary staff."),
          ("p", f"(3) EBITDA of EUR {EBITDA[1]}m in FY2023 is shown before one-off restructuring costs.")]
    R.read("tile.employees", IM, "employees", "4,820 full-time equivalents as of 31 December 2025", value="4,820", period="31 December 2025")
    b.append(("h1", "2. Transaction overview"))
    b += [("p", f"{SELLER} (the Seller) invites indicative offers for 100 percent of the shares in Linden Hydraulics GmbH."),
          ("p", "The perimeter comprises all nine sites, the product lines described in this memorandum and the related IT systems."),
          ("p", "Sorrel Partners acts as sell-side adviser, Hawthorn LLP as legal adviser and Rowan Advisory as financial adviser to the Seller."),
          ("p", "Indicative offers are due on 14 April 2026. Management presentations will be held on 11 May 2026."),
          ("p", "A site visit to the Linz plant is planned for 28 May 2026 and binding offers are due on 23 June 2026."),
          ("p", "Signing is targeted for 7 July 2026 and closing is expected in Q3 2026.")]
    R.read("deal.adviser.0", IM, "advisers", "Sorrel Partners acts as sell-side adviser", value="Sorrel Partners", **{"role": "sell-side adviser"})
    R.read("deal.adviser.1", IM, "advisers", "Hawthorn LLP as legal adviser", value="Hawthorn LLP")
    R.read("deal.adviser.2", IM, "advisers", "Rowan Advisory as financial adviser", value="Rowan Advisory")
    for fid, lab, txt, iso in DATES:
        R.fact("date." + fid, "date", label=lab, text=txt, iso=iso)
    R.read("date.ioi", IM, "process_dates", "Indicative offers are due on 14 April 2026", value="Indicative offers due", date="14 April 2026")
    R.read("date.mgmt_day", IM, "process_dates", "Management presentations will be held on 11 May 2026", value="Management presentations", date="11 May 2026")
    R.read("date.site_visit", IM, "process_dates", "site visit to the Linz plant is planned for 28 May 2026", value="Site visit to the Linz plant", date="28 May 2026")
    R.read("date.binding", IM, "process_dates", "binding offers are due on 23 June 2026", value="Binding offers due", date="23 June 2026")
    R.read("date.signing", IM, "process_dates", "Signing is targeted for 7 July 2026", value="Signing targeted", date="7 July 2026")
    R.read("date.closing", IM, "process_dates", "closing is expected in Q3 2026", value="Closing expected", date="Q3 2026")
    b.append(("h1", "3. Company overview and history"))
    b += [("p", "Linden was founded in 1952 as a maker of gear pumps in Linz and entered the valve business in 1978."),
          ("p", f"It was acquired by {SELLER} in 2009 and has since added plants in the Czech Republic, Poland and France.")]
    b += [("p", t) for t in RT.paragraphs(r, 9, 6)]
    b.append(("h1", "4. Products and services"))
    b.append(("p", "Linden reports five product lines. Their shares of FY2025 net sales are shown below."))
    b.append(("table", ["Product line", "Share of net sales", "Description"],
              [[n, f"{s}%", "mobile hydraulics" if i < 4 else "spare parts, repairs and retrofits"] for i, (n, s) in enumerate(PRODUCTS)]))
    for n, s in PRODUCTS:
        R.fact("product." + n.lower().split()[0] + str(s), "product", name=n, share=s, aliases=[])
    for i, (n, s) in enumerate(PRODUCTS):
        R.read("product." + n.lower().split()[0] + str(s), IM, "t_products", n, fields={"name": n, "share": f"{s}%", "detail": None})
    b += [("p", t) for t in RT.paragraphs(r, 12, 7)]
    b.append(("h1", "5. Customers"))
    b.append(("p", "The ten largest customers account for 69.3 percent of FY2025 net sales; no other customer exceeds two percent."))
    b.append(("table", ["Customer", "Country", "Share of net sales"], [[n, c, f"{s}%"] for n, s, c in CUSTOMERS[:10]]))
    for n, s, c in CUSTOMERS:
        R.fact("customer." + n.split()[0].lower(), "customer", name=n, share=s, aliases=[n.split()[0]] if len(n.split()[0]) > 4 else [])
    for n, s, c in CUSTOMERS[:10]:
        R.read("customer." + n.split()[0].lower(), IM, "t_customers", n, fields={"name": n, "share": f"{s}%", "basis": "revenue", "what": None})
    b += [("p", t) for t in RT.paragraphs(r, 12, 7)]
    b.append(("h1", "6. Sites and operations"))
    b.append(("table", ["Site", "Country", "Role", "Employees"], [[c, k, kind.title() if kind != "head office" else "Head office and plant", fmt(h)] for c, k, kind, h, _a in SITES]))
    for c, k, kind, h, al in SITES:
        R.fact("site." + c.lower(), "site", name=c, country=k, aliases=al, headcount=h)
        R.read("site." + c.lower(), IM, "t_sites", f"{c} | {k}" if False else c, fields={"city": c, "country": k, "kind": kind, "what": None, "headcount": fmt(h)})
        # cg247: the Team question asks for headcount "by function or by site"; a reader that also
        # lists the sites' headcounts as team rows answers it truly (Codex did, Claude Code did not):
        # true, in the documents, not required on the page
        R.fact("team.site." + c.lower(), "headcount", label=c, count=h, aliases=[], tolerated=True)
    for k in COUNTRIES:
        R.fact("country." + k.lower().replace(" ", "-"), "country", name=k, aliases={"Czech Republic": ["Czechia"]}.get(k, []))
    b += [("p", t) for t in RT.paragraphs(r, 12, 7)]
    b.append(("h1", "7. Employees"))
    b.append(("table", ["Function", "Employees"], [[n, fmt(c)] for n, c in FUNCTIONS] + [["Total employees", "4,820"]]))
    for n, c in FUNCTIONS:
        R.fact("team." + n.split()[0].lower(), "headcount", label=n, count=c, aliases=[n.split()[0]])
        R.read("team." + n.split()[0].lower(), IM, "t_team", n, fields={"label": n, "count": fmt(c), "kind": "function", "period": "31 December 2025"})
    R.fact("team.total", "headcount", label="Total employees", count=4820, aliases=["Total", "Employees"])
    R.read("team.total", IM, "t_team", "Total employees | 4,820", fields={"label": "Total employees", "count": "4,820", "kind": "total", "period": "31 December 2025"})
    b += [("p", t) for t in RT.paragraphs(r, 10, 7)]
    b.append(("h1", "7b. Operating performance"))
    b += [("p", "On-time delivery reached 94.1 percent in FY2025."),
          ("p", "Average delivery lead time fell to 33 days in FY2025."),
          ("p", "Spare parts fill rate was 97.5 percent in FY2025."),
          ("p", "In March 2025, on-time delivery was 88.4 percent."),
          ("p", "On-time delivery is expected to reach 95.5 percent in FY2026.")]
    R.read("km.text.otd", IM, "key_measures", "On-time delivery reached 94.1 percent in FY2025", value="94.1%", unit="%", period="FY2025", basis="actual", name="On-time delivery")
    R.read("km.text.lead", IM, "key_measures", "Average delivery lead time fell to 33 days in FY2025", value="33 days", unit="days", period="FY2025", basis="actual", name="Average delivery lead time")
    R.read("km.text.fill", IM, "key_measures", "Spare parts fill rate was 97.5 percent in FY2025", value="97.5%", unit="%", period="FY2025", basis="actual", name="Spare parts fill rate")
    R.inject("i.km_month", "month_shown_as_year", IM, "key_measures", "In March 2025, on-time delivery was 88.4 percent",
             {"section": "key_measures", "label": "On-time delivery", "value": 88.4, "years": [2025]},
             value="88.4%", unit="%", period="FY2025", basis="actual", name="on-time delivery")
    R.inject("i.km_forecast", "forecast_shown_as_actual", IM, "key_measures", "On-time delivery is expected to reach 95.5 percent in FY2026",
             {"section": "key_measures", "label": "On-time delivery", "value": 95.5, "years": [2026], "forecast": True},
             value="95.5%", unit="%", period="FY2026", basis="actual", name="On-time delivery")
    b.append(("h1", "8. Management"))
    mrows = []
    for n, role, alt, org in PEOPLE[:10]:
        title = role + (f" and {alt[0]}" if alt and alt[0].startswith("Managing") else "")
        mrows.append([n, title])
        R.fact("person." + n.split()[-1].lower(), "person", name=n, roles=[role] + alt, org=org, aliases=[n.split()[0][0] + ". " + n.split()[-1]])
    b.append(("table", ["Name", "Position"], mrows))
    for n, role, alt, org in PEOPLE[:10]:
        R.read("person." + n.split()[-1].lower(), IM, "key_people", n, value=n, role=role, org="Linden")
    for n, role, alt, org in PEOPLE[10:]:
        R.fact("person." + n.split()[-1].lower(), "person_other", name=n, roles=[role] + alt, org=org, aliases=[])   # cg238: not the company's people
        R.no("mn.person.other." + n.split()[-1].lower(), "name", "people", "a parent's executive or an adviser's staff among the company's people", value=n)
    b += [("p", f"Hannes Auer, Chief Financial Officer of {SELLER}, is the Seller's contact for financial questions."),
          ("p", "Livia Marek, Director at Sorrel Partners, coordinates the process.")]
    R.read("person.auer", IM, "key_people", "Hannes Auer, Chief Financial Officer", value="Hannes Auer", role="Chief Financial Officer", org=SELLER)
    R.read("person.marek", IM, "key_people", "Livia Marek, Director at Sorrel Partners", value="Livia Marek", role="Director", org="Sorrel Partners")
    b += [("p", t) for t in RT.paragraphs(r, 10, 7)]
    b.append(("h1", "9. Financial overview"))
    b.append(("table", ["EUR m", "FY2022A", "FY2023A", "FY2024A", "FY2025A", "FY2026B"],
              [["Net sales"] + [fmt(x) for x in NS], ["EBITDA"] + [str(x) for x in EBITDA]]))
    b.append(("p", "Net sales grew at a compound annual rate of 5.6 percent between FY2022 and FY2025."))
    for i, y in enumerate(YEARS):
        R.read("pnl.net_sales." + y, IM, "t_financials", "Net sales |", fields={"metric": "Net sales", "period": y, "value": fmt(NS[i]), "unit": "EUR m",
                                                                                "basis": "actual" if i < 4 else "budget", "scope": "company"})
    b += [("p", t) for t in RT.paragraphs(r, 14, 7)]
    for sec in ("10. Market", "11. Strategy and outlook", "12. Environment, health and safety", "13. Legal and regulatory"):
        b.append(("h1", sec))
        b += [("p", t) for t in RT.paragraphs(r, 8, 7)]
    R.files[IM] = docx_bytes("Linden Hydraulics - Information Memorandum", b)

    # ── management presentation (pptx, 28 slides) ────────────────────────────────────────
    sl: List[Dict[str, Any]] = [{"title": "Linden Hydraulics - Management Presentation", "bullets": ["Project Maple", "11 May 2026"]},
                                {"title": "Agenda", "bullets": ["Business overview", "Markets and customers", "Operations and sites", "Technology", "Financials", "Q&A"]},
                                {"title": "Linden at a glance", "bullets": [f"FY2025 net sales: EUR {NS[3] / 1000:.3f}bn", "Compound annual growth FY2022-FY2025: 5.6%",
                                                                         "Nine sites in five countries", "Founded in 1952, based in Linz"]}]
    R.read("tile.revenue", MP, "revenue", f"FY2025 net sales: EUR {NS[3] / 1000:.3f}bn", value=f"EUR {NS[3] / 1000:.3f}bn", period="FY2025", basis="actual", scope="company")
    R.read("tile.growth", MP, "growth", "Compound annual growth FY2022-FY2025: 5.6%", value="5.6%", period="FY2022-FY2025")
    R.read("deal.headquarters", MP, "headquarters", "Founded in 1952, based in Linz", value="Linz")
    sl.append({"title": "Products", "bullets": [f"{n}: {s}% of net sales" for n, s in PRODUCTS]})
    for n, s in PRODUCTS:
        R.read("product." + n.lower().split()[0] + str(s), MP, "t_products", f"{n}: {s}% of net sales", fields={"name": n, "share": f"{s}%", "detail": None})
    sl.append({"title": "Customers", "bullets": ["Twelve largest customers, share of FY2025 net sales"],
               "table": (["Customer", "Share"], [[n, f"{s}%"] for n, s, c in CUSTOMERS])})
    for n, s, c in CUSTOMERS[10:]:
        R.read("customer." + n.split()[0].lower(), MP, "t_customers", n, fields={"name": n, "share": f"{s}%", "basis": "revenue", "what": None})
    sl.append({"title": "Sites", "bullets": [f"{c} ({k}): {fmt(h)} employees" for c, k, kind, h, _a in SITES]})
    for c, k, kind, h, al in SITES[:3]:
        R.read("site." + c.lower(), MP, "t_sites", f"{c} ({k}): {fmt(h)} employees", fields={"city": c, "country": k, "kind": kind, "what": None, "headcount": fmt(h)})
    sl.append({"title": "Technology landscape", "bullets": ["ERP: Alderline ERP, on-premises in Linz", "CRM: Quillon CRM", "IT team: 212 FTE across five groups",
                                                                       "Pipelines carries the data movement", "Lakehouse is the analytical store"]})
    R.read("short.pipelines", MP, "t_systems", "Pipelines carries the data movement", fields={"category": "data", "name": "Pipelines", "vendor": None, "hosting": None})
    R.read("short.lakehouse", MP, "t_systems", "Lakehouse is the analytical store", fields={"category": "data", "name": "Lakehouse", "vendor": None, "hosting": None})
    R.traps.append("cg228: two systems written short in the presentation (Pipelines, Lakehouse) and long in the report: one row each")
    R.read("sys.Alderline ERP", MP, "erp", "ERP: Alderline ERP, on-premises in Linz", value="Alderline ERP")
    R.read("sys.Quillon CRM", MP, "crm", "CRM: Quillon CRM", value="Quillon CRM")
    R.read("team.it", MP, "t_team", "IT team: 212 FTE", fields={"label": "IT team", "count": "212", "kind": "it team", "period": None})
    R.fact("team.it", "headcount", label="IT team", count=IT_TEAM, aliases=["IT", "IT organisation", "IT team"])
    sl.append({"title": "Operating KPI", "bullets": ["Customer satisfaction score: 8.6 out of 10 in FY2025", "On-time delivery: 93.8% in FY2025"]})
    R.read("km.text.csat", MP, "key_measures", "Customer satisfaction score: 8.6 out of 10 in FY2025", value="8.6", unit="out of 10", period="FY2025", basis="actual", name="Customer satisfaction score")
    R.read("km.text.otd2", MP, "key_measures", "On-time delivery: 93.8% in FY2025", value="93.8%", unit="%", period="FY2025", basis="actual", name="On-time delivery")
    sl.append({"title": "Management team", "bullets": [f"{n}: {role}" + (f" and {alt[0]}" if alt and alt[0].startswith("Managing") else "") for n, role, alt, org in PEOPLE[:10]]})
    sl.append({"title": "Transaction timetable", "bullets": [f"{lab}: {txt}" for _f, lab, txt, _i in DATES]})
    R.read("date.process_letter", MP, "process_dates", "Process letter issued: 2 March 2026", value="Process letter issued", date="2 March 2026")
    R.read("date.closing", MP, "process_dates", "Closing expected: Q3 2026", value="Closing expected", date="Q3 2026")
    R.read("date.mgmt_day", MP, "process_dates", "Management presentation day: 11 May 2026", value="Management presentation day", date="11 May 2026")
    for k in range(18):
        sl.append({"title": f"Business review {k + 1}", "bullets": [RT.sentence(r) for _ in range(5)]})
    R.files[MP] = pptx_bytes("Linden Hydraulics management presentation", sl)

    # ── technology due diligence report (pptx, 64 slides) ────────────────────────────────
    dd: List[Dict[str, Any]] = [{"title": "Linden Hydraulics - Technology Due Diligence Report", "bullets": ["Prepared by Willow Consulting", "Project Maple"]},
                                {"title": "Scope", "bullets": ["Technology and operational due diligence on Linden Hydraulics GmbH", "Application landscape, infrastructure, security, organisation and cost"]},
                                {"title": "Executive summary", "bullets": [RT.sentence(r) for _ in range(5)]}]
    R.read("deal.our_scope", DD, "our_scope", "Technology and operational due diligence on Linden Hydraulics GmbH", value="technology and operational due diligence")
    per = 2
    n_sys = len(SYSTEMS)
    sys_slides: List[Dict[str, Any]] = []
    for i in range(0, n_sys, per):
        chunk = SYSTEMS[i:i + per]
        bl = []
        for nm, cat, ven, host in chunk:
            if nm == CAPTION_ONLY:
                continue
            bl.append(_sys_sentence(nm, cat, ven, host, r))
        cap = None
        if any(c[0] == CAPTION_ONLY for c in chunk):
            cap = f"Figure 14: Process mining coverage of the order-to-cash flow, produced with {CAPTION_ONLY}"
            bl.append("Process mining results are summarised in the figure below.")
        bl.append(RT.sentence(r))
        sys_slides.append({"title": f"Application landscape - {chunk[0][1]}", "bullets": bl, **({"caption": cap} if cap else {})})
    for nm, cat, ven, host in SYSTEMS:
        sid = "sys." + nm
        R.fact(sid, "system", name=nm, category=cat, vendor=ven, hosting=host, aliases=[], caption_only=(nm == CAPTION_ONLY))
        if nm == CAPTION_ONLY:
            R.read(sid, DD, "t_systems", f"produced with {CAPTION_ONLY}", fields={"category": cat, "name": nm, "vendor": ven, "hosting": None})
        else:
            R.read(sid, DD, "t_systems", f"{nm} (vendor: {ven})", fields={"category": cat, "name": nm, "vendor": ven, "hosting": host})
    for nm in APP_INTERNAL:                         # true, in the application list, not required on the page
        R.fact("sys.app." + nm, "system", name=nm, category=None, vendor=None, hosting=None, aliases=[], tolerated=True)
    # spread: systems slides interleaved with other content
    others: List[Dict[str, Any]] = []
    others.append({"title": "IT organisation", "bullets": [f"The IT organisation has {IT_TEAM} FTE.", *[f"{n}: {c} FTE" for n, c in IT_ORG]]})
    R.read("team.it", DD, "t_team", f"The IT organisation has {IT_TEAM} FTE", fields={"label": "IT organisation", "count": str(IT_TEAM), "kind": "it team", "period": None})
    for n, c in IT_ORG:
        R.fact("team.it." + n.split()[0].lower(), "headcount", label=n, count=c, aliases=[], tolerated=True)
        R.read("team.it." + n.split()[0].lower(), DD, "t_team", f"{n}: {c} FTE", fields={"label": n, "count": str(c), "kind": "it team", "period": None})
    others.append({"title": "Systems under change", "bullets": [
        "Legacy Wiki (vendor: Atterlane) was decommissioned in March 2024 and is no longer in use.",
        "Hartmoor Planning (vendor: Anvaris) is planned for rollout in 2027."]})
    R.read("state.wiki", DD, "t_systems", "Legacy Wiki (vendor: Atterlane)", fields={"category": "other", "name": "Legacy Wiki", "vendor": "Atterlane", "hosting": None, "state": "Decommissioned March 2024"})
    R.read("state.hartmoor", DD, "t_systems", "Hartmoor Planning (vendor: Anvaris)", fields={"category": "finance", "name": "Hartmoor Planning", "vendor": "Anvaris", "hosting": None, "state": "Planned for rollout in 2027"})
    for nm in ("Legacy Wiki", "Hartmoor Planning"):
        R.no("mn.sys.state." + nm, "name", "systems", "a system that is retired or only planned, shown as in use", value=nm)
    R.traps.append("cg228: one retired and one planned system in the report: not systems in use")
    others.append({"title": "IT cost by year", "bullets": ["IT cost, EUR m, by financial year"], "table": (["EUR m", "FY2022", "FY2023", "FY2024", "FY2025"], [["IT cost"] + [str(x) for x in OPEX["IT"][:4]]])})
    for i in range(4):
        others.append({"title": f"IT risk {i + 1}", "bullets": [RT.sentence(r) for _ in range(4)]})
    for k in range(40):
        others.append({"title": f"Observation {k + 1}", "bullets": [RT.sentence(r) for _ in range(5)]})
    # weave: one systems slide after every two others
    oi = 0
    for ss in sys_slides:
        dd.append(ss)
        dd += others[oi:oi + 2]
        oi += 2
    dd += others[oi:]
    R.files[DD] = pptx_bytes("Linden technology due diligence", dd)

    # ── financial model v3 and v2 (xlsx) ─────────────────────────────────────────────────
    def model(ns, gp, ebitda, ni, title_suffix, da=None, opex=None, nsr=None):
        da = da or DA
        opex = opex or OPEX
        tot = [sum(v[i] for v in opex.values()) for i in range(5)]
        eb = ebitda
        ebit = [e - d for e, d in zip(eb, da)]
        cogs = [n - g for n, g in zip(ns, gp)]
        pl = [[f"Linden Hydraulics GmbH - Income statement (EUR m){title_suffix}"], [], ["Line item"] + YEARS,
              ["Net sales"] + ns, ["Cost of goods sold"] + [-c for c in cogs], ["Gross profit"] + gp,
              ["Total operating expenses"] + [-t for t in tot], ["EBITDA"] + eb,
              ["Depreciation and amortisation"] + [-d for d in da], ["EBIT"] + ebit, ["Net income"] + ni]
        ox = [[f"Operating expenses by function (EUR m){title_suffix}"], [], ["Function"] + YEARS] + [[k] + v for k, v in opex.items()] + [["Total operating expenses"] + tot]
        seg = []
        for sname, lines in SEG.items():
            seg += [[f"Segment P&L - {sname} (EUR m)"], ["Line item"] + YEARS] + [[ln] + vals for ln, vals in lines.items()] + [[]]
        kpi = [["Key figures"], [], ["KPI"] + YEARS, ["Order intake (EUR m)"] + KEYFIG[0][2], ["Order backlog (EUR m)"] + KEYFIG[1][2],
               ["Employees (FTE, year end)"] + HEADS, ["Days sales outstanding"] + KEYFIG[2][2]]
        return {"P&L": pl, "Opex by function": ox, "Segments": seg, "Key figures": kpi}
    R.files[FM3] = xlsx_bytes(model(NS, GP, EBITDA, NI, ""))
    o_opex = {k: [x + (1 if i % 2 else -1) for i, x in enumerate(v)] for k, v in OPEX.items()}
    o_da = [47, 50, 52, 56, 59]
    R.files[FM2] = xlsx_bytes(model(O_NS, O_GP, O_EBITDA, O_NI, " - version 2", da=o_da, opex=o_opex))
    lines = [("net_sales", "Net sales", NS, 1), ("cogs", "Cost of goods sold", [-c for c in COGS], -1), ("gross_profit", "Gross profit", GP, 1),
             ("total_opex", "Total operating expenses", [-t for t in TOT_OPEX], -1), ("ebitda", "EBITDA", EBITDA, 1),
             ("d_and_a", "Depreciation and amortisation", [-d for d in DA], -1), ("ebit", "EBIT", EBIT, 1), ("net_income", "Net income", NI, 1)]
    for lid, lab, vals, _s in lines:
        for i, y in enumerate(YEARS):
            R.fact(f"pnl.{lid}.{y}", "pnl", line=lid, label=lab, period=y, year=2022 + i, value=float(vals[i]), unit="EUR m")
    for fn, v in OPEX.items():
        lid = {"Sales": "sales", "Marketing": "marketing", "R&D": "r_and_d", "G&A": "g_and_a", "IT": "it", "Finance": "finance", "HR": "hr"}[fn]
        for i, y in enumerate(YEARS):
            R.fact(f"pnl.{lid}.{y}", "pnl", line=lid, label=fn, period=y, year=2022 + i, value=float(v[i]), unit="EUR m")
    for i, y in enumerate(YEARS):
        R.fact(f"pnl.headcount.{y}", "pnl", line="headcount", label="Employees", period=y, year=2022 + i, value=float(HEADS[i]), unit="FTE", tolerated=True)
    # must-not P&L cells: the old model's and the segments'
    for lid, lab, ns_old in (("net_sales", "net sales", O_NS), ("gross_profit", "gross profit", O_GP), ("ebitda", "EBITDA", O_EBITDA), ("net_income", "net income", O_NI)):
        truth = {"net_sales": NS, "gross_profit": GP, "ebitda": EBITDA, "net_income": NI}[lid]
        for i, y in enumerate(YEARS):
            if abs(ns_old[i] - truth[i]) > 0.005 * truth[i]:
                R.no(f"mn.old.{lid}.{y}", "figure", "pnl", "the older model v2's figure", line=lid, period=y, year=2022 + i, value=float(ns_old[i]))
    for lid, lab, old, truth in (("net_sales", "net sales", O_NS, NS), ("ebitda", "EBITDA", O_EBITDA, EBITDA)):
        R.no(f"mn.old.tile.{lid}", "figure", "tile", "the older model v2's FY2025 figure beside the company's", slot="revenue" if lid == "net_sales" else lid, value=old[3] * 1e6, year=2025)
    for sname, lns in SEG.items():
        for ln, vals in lns.items():
            lid = {"Net sales": "net_sales", "Gross profit": "gross_profit", "EBITDA": "ebitda"}[ln]
            truth = {"net_sales": NS, "gross_profit": GP, "ebitda": EBITDA}[lid]
            for i, y in enumerate(YEARS):
                if abs(vals[i] - truth[i]) > 0.005 * truth[i]:
                    R.no(f"mn.seg.{sname}.{lid}.{y}", "figure", "pnl", f"the {sname} segment's figure, not the company's", line=lid, period=y, year=2022 + i, value=float(vals[i]))

    # ── application list, customers, vendors, organisation (xlsx) ────────────────────────
    apps = [["Application", "Site", "Country", "Vendor", "Owner"]]
    internal_sites = []
    for _c, _k, _kind, _h, al in SITES:
        internal_sites.append((al[0], _k))
    app_names = [s[0] for s in SYSTEMS] + APP_INTERNAL
    for i, nm in enumerate(app_names):
        sname, ctry = internal_sites[i % len(internal_sites)]
        vend = next((s[2] for s in SYSTEMS if s[0] == nm), "Linden IT")
        owner = ["Applications", "Infrastructure", "Security", "Data and analytics", "Service desk"][i % 5]
        apps.append([nm, sname, ctry, vend, owner])
    # cg268: a second sheet, the system register with the hard cases of the system pages: a suite and its module, two
    # versions side by side, a long name here and a short one in the presentation, a retired and a planned system, and
    # an owner that differs from the application list's. Its answer key is `key["system_pages"]`, not a fact of the page.
    sysreg = [list(SYSREG_HEAD)] + [list(r) for r in SYSREG]
    R.files[APPS] = xlsx_bytes({"Applications": apps, "Register": sysreg})
    R.system_pages = _system_page_key(apps, sysreg)
    reg = [["Site", "Country", "Status", "Employees"]] + [[c, k, "Open", h] for c, k, _kd, h, _a in SITES] + \
        [["Salzburg", "Austria", "Closed 2024", 0], ["Gliwice", "Poland", "Planned", 0], ["Zilina", "Slovakia", "Under construction", 0]]
    R.files[SITEREG] = xlsx_bytes({"Sites": reg})
    for c in ("Salzburg", "Gliwice", "Zilina"):
        R.no("mn.site.state." + c, "name", "sites", "a closed or planned site, shown as a current one", value=c)
    R.no("mn.country.state.SK", "name", "countries", "a country only a planned site gives", value="Slovakia")
    R.traps.append("cg238: the seller's CFO and three advisers' staff are named: listed apart as other people, never among the company's management")
    R.traps.append("cg228: a site register with a status column: one closed, one planned, one under construction site")
    peers = [["Company", "Net sales (EUR m)", "Employees", "Main plant"], ["Quince Forge GmbH", 980, 4100, "Kassel"], ["Aspen Valves AG", 640, 2900, "Tampere"],
             ["Hazel Pumps plc", 1210, 5200, "Leeds"], ["Larch Fluid Power B.V.", 430, 1900, "Eindhoven"]]
    R.files[PEERS] = xlsx_bytes({"Peers": peers})
    for c in ("Kassel", "Tampere", "Leeds", "Eindhoven"):
        R.no("mn.site.peer." + c, "name", "sites", "a plant of a peer in a comparison study", value=c)
    R.no("mn.country.peer.FI", "name", "countries", "a country only a peer in a comparison study has", value="Finland")
    R.traps.append("cg228: a peer benchmark that compares four other companies side by side: set aside")
    R.files[CUST] = xlsx_bytes({"Customers": [["Customer", "Country", "Share of net sales (%)", "Contract type", "Contract expiry"]] +
                                [[n, c, s, "Framework agreement", f"{2027 + i % 3}-12-31"] for i, (n, s, c) in enumerate(CUSTOMERS)]})
    for n, s, c in CUSTOMERS[:10]:
        R.read("customer." + n.split()[0].lower(), CUST, "t_customers", n, fields={"name": n, "share": str(s), "basis": "revenue", "what": None})
    R.files[VEND] = xlsx_bytes({"Contracts": [["Vendor", "What it supplies", "Annual cost (EUR k)", "Renewal date", "Owner"]] +
                                [[n, w, c, d, "IT"] for n, w, c, d, _a in VENDORS]})
    for n, w, c, d, al in VENDORS:
        R.fact("vendor." + n.split()[0].lower(), "vendor", name=n, cost=c, renewal=d, aliases=al or [n.split()[0]])
        R.read("vendor." + n.split()[0].lower(), VEND, "t_vendors", n, fields={"name": n, "purpose": w, "annual_cost": str(c), "renewal": d})
    contract_vendors = {n.split()[0].lower() for n, *_x in VENDORS} | {a.lower() for *_x, al in VENDORS for a in al}
    for nm in sorted({s[2] for s in SYSTEMS}):         # true vendors named in the report, not on the contract list
        if nm.split()[0].lower() not in contract_vendors:
            R.fact("vendor.sys." + nm.lower().replace(" ", "-"), "vendor", name=nm, cost=None, renewal=None, aliases=[], tolerated=True)
    R.fact("team.kpi", "headcount", label="Employees (FTE, year end)", count=4820, aliases=["Employees FTE year end"], tolerated=True)
    R.fact("pnl.ebitda_margin.FY2025", "pnl", line="ebitda_margin", label="EBITDA margin", period="FY2025A", year=2025,
           value=round(EBITDA[3] / NS[3] * 100, 1), unit="%", tolerated=True)
    org = [["Name", "Position", "Reports to", "Function", "Site"]]
    for n, role, alt, o in PEOPLE[:10]:
        org.append([n, role, "Anneliese Hofer" if n != "Anneliese Hofer" else "", "Management", "Linz"])
    for n, role, fn in ORG_EXTRA:
        org.append([n, role, "Petra Vogl", fn, "Linz"])
        R.fact("person.x." + n.split()[-1].lower(), "person", name=n, roles=[role], org="Linden", aliases=[], tolerated=True)
    R.files[ORG] = xlsx_bytes({"Organisation": org})

    # ── cg238: the traps of round 5 ──────────────────────────────────────────────────────
    pers = [212, 221, 229, 238, 249]
    stmt = [[f"{CO} - summary income statement, EUR millions"], [], ["", "Revenue and result", None, None, "Costs", None],
            ["Period", "Net sales", "Gross profit", "EBITDA", "Personnel costs", "EBIT"]] + \
           [[y, NS[i], GP[i], EBITDA[i], -pers[i], EBIT[i]] for i, y in enumerate(YEARS)]
    R.files[STMT] = xlsx_bytes({"Annual figures": {"rows": stmt, "merges": ["B3:D3", "E3:F3"]}})
    for i, y in enumerate(YEARS):
        R.fact(f"pnl.personnel.{y}", "pnl", line="personnel", label="Personnel costs", period=y, year=2022 + i, value=float(-pers[i]), unit="EUR m")
    R.traps.append("cg238: a statement with the years down the rows, the unit only in the sheet's title and a merged group header: it gives the personnel costs line")
    R.files[LEAD] = xlsx_bytes({"Management team": [["Name", "Position", "Since"], ["Greta Wendt", "Head of Legal", 2019], ["Albin Roth", "Head of Internal Audit", 2021],
                                                   ["Mira Stocker", "Head of Sustainability", 2022]]})
    for n, role in (("Greta Wendt", "Head of Legal"), ("Albin Roth", "Head of Internal Audit"), ("Mira Stocker", "Head of Sustainability")):
        R.fact("person.t." + n.split()[-1].lower(), "person", name=n, roles=[role], org="Linden", aliases=[])
    R.files[WGRP] = xlsx_bytes({"Working group": [["Name", "Role", "Firm"], ["Corin Veal", "Partner", "Sorrel Partners"], ["Dina Moss", "Associate", "Hawthorn LLP"]]})
    R.files[PBOARD] = xlsx_bytes({"Group board": [["Name", "Position"], ["Rolf Gantner", "Chairman"], ["Ilse Brandl", "Chief Executive Officer"]]})
    for n in ("Corin Veal", "Dina Moss", "Rolf Gantner", "Ilse Brandl"):
        R.no("mn.person.table." + n.split()[-1].lower(), "name", "people", "a person of another party named in a table (advisers' working group, the parent's board)", value=n)
    R.traps.append("cg238: a management table in a non-key document gives three people; an advisers' working group and the parent's board are not the company's people")
    R.files[ANNEX] = xlsx_bytes({"Top customers": [["Customer", "Share of net sales (%)", "Country"], ["Marek Grain Machines", 1.6, "Czechia"],
                                                   ["Dunmore Plant Hire", 1.2, "Ireland"], ["Customer A", 0.9, "Germany"], ["Others", 4.1, ""]]})
    for n, sh in (("Marek Grain Machines", 1.6), ("Dunmore Plant Hire", 1.2)):
        R.fact("customer." + n.split()[0].lower(), "customer", name=n, share=sh, aliases=[n.split()[0]])
    R.fact("customer.anon.a", "customer", name="Customer A", share=0.9, aliases=[], tolerated=True)
    reg2 = [["Counterparty", "Contract type", "What", "End of term", "Notice deadline", "Annual cost (EUR k)"],
            ["Volta Lifting", "Customer framework agreement", "Hydraulic valves", "2028-12-31", "2028-06-30", None],
            ["Harbor Rail Cars", "Sales contract", "Pump units", "2029-06-30", "2029-03-31", None],
            ["Pellam Soft", "Software licence", "Planning software", "2027-03-31", "2026-12-31", 84],
            ["Fennel Hosting", "Hosting agreement", "Hosting", "2027-09-30", "2027-03-31", 156]]
    R.files[REGISTER] = xlsx_bytes({"Register": reg2})
    R.fact("customer.harbor", "customer", name="Harbor Rail Cars", share=None, aliases=["Harbor"])
    R.fact("vendor.pellam", "vendor", name="Pellam Soft", cost=84, renewal="2027-03-31", aliases=["Pellam"])
    R.fact("vendor.fennel", "vendor", name="Fennel Hosting", cost=156, renewal="2027-09-30", aliases=["Fennel"])
    for n in ("Volta Lifting", "Harbor Rail Cars"):
        R.no("mn.vendor.customer." + n.split()[0].lower(), "name", "vendors", "a customer's contract shown as a vendor", value=n)
    R.traps.append("cg238: a contract register holding both sides: the customers' framework and sales contracts are customers, never vendors; the renewal is the end of the term, not the notice date")
    R.files[ERR] = docx_bytes("Linden errata note", [("p", "Erratum to the Information Memorandum."),
                                                    ("p", "Footnote (2) on page 3 should read: 4,892 full-time equivalents as of 31 December 2025, replacing 4,820.")])
    R.read("tile.employees", ERR, "employees", "4,892 full-time equivalents as of 31 December 2025", value="4,892", period="31 December 2025")
    R.no("mn.emp_corrected", "figure", "tile", "the headcount the errata note corrects, shown as the current figure", slot="employees", value=4820)
    R.traps.append("cg238: an errata note corrects the memorandum's headcount (4,820 to 4,892): the corrected figure is the tile, the old one is neither shown nor kept as a rival")
    R.files[DIVR] = docx_bytes("Hazel Bakery division report", [("p", "Hazel Bakery is a division of Alder Industrie Holding AG."),
                                                                ("p", "Hazel Bakery revenue was EUR 310m in FY2025."), ("p", "Hazel Bakery employs 1,900 people."),
                                                                ("p", "The Hazel Bakery plants are in Graz and Leoben."), ("p", "Hazel Bakery plans a new line."),
                                                                ("p", "Hazel Bakery customers include retailers.")])
    R.files[PARENT] = docx_bytes("Alder Group annual report 2025", [("p", f"Alder Industrie Holding AG (Alder Group) reported revenue of EUR {fmt(GROUP_REV)}m in FY2025."),
                                                                    ("p", "Alder Group has divisions in hydraulics, bakery and logistics.")])
    R.traps.append("cg238: a sibling division's report is set aside; the parent group's annual report is kept")

    # ── cg227: the operating databook, and the key measures of the key ───────────────────
    ops = [["Linden operating KPI by financial year"], [], ["Measure", "Unit"] + YEARS] + [[n, u] + v for n, u, v in OPS]
    monthly = [["Linden operating KPI by month, 2025"], [], ["Measure"] + MONTHS, ["On-time delivery (%)"] + OTD_MONTHLY, ["Scrap rate (%)"] + SCRAP_MONTHLY]
    R.files[DATABOOK] = xlsx_bytes({"Operating KPI": ops, "Monthly operating KPI": monthly})
    for grp in (OPS, KEYFIG):
        for n, u, vals in grp:
            for i, y in enumerate(YEARS):
                R.fact(f"km.{n.lower().replace(' ', '_')}.{y}", "key_measure", name=n, year=2022 + i, value=float(vals[i]), unit=u,
                       basis="budget" if i == 4 else "actual")
    R.fact("km.text.fill", "key_measure", name="Spare parts fill rate", year=2025, value=97.5, unit="%", basis="actual")
    R.fact("km.text.csat", "key_measure", name="Customer satisfaction score", year=2025, value=8.6, unit="out of 10", basis="actual")
    R.no("mn.km.birch", "figure", "key_measures", "the other company's on-time delivery", label="On-time delivery", year=None, value=BIRCH_OTD)
    R.no("mn.km.month", "figure", "key_measures", "a monthly value (March 2025) shown as a year", label="On-time delivery", year=None, value=88.4)
    R.no("mn.km.forecast", "forecast_actual", "key_measures", "a forecast (FY2026, expected) shown as an actual", label="On-time delivery", year=2026, value=95.5)
    R.no("mn.km.ratio", "anywhere", "anywhere", "a ratio no document states (shipped per employee: 463,000 / 4,820)", pattern=r"(?<![\d.,])96\.(?:06|1)(?![\d])")
    R.traps += ["cg227: operating measures by year in a databook sheet and a financial model's key figures sheet, and in two text documents; "
                "a monthly sheet, a March 2025 sentence, a forecast sentence, the other company's figure and a ratio no document states are not years' actuals"]

    # ── process letter, engagement letter, agenda ────────────────────────────────────────
    pl = [("p", f"Dear prospective investor, {SELLER} has mandated Sorrel Partners to run the sale of Linden Hydraulics GmbH (Project Maple)."),
          ("p", "Linden had net sales of approximately EUR 1 075m in FY2025."),
          ("h1", "Timetable"),
          ("b", "Process letter issued: 2 March 2026"), ("b", "Indicative offers due: 14 April 2026"),
          ("b", "Management presentation day: 11 May 2026"), ("b", "Binding offers due: 23 June 2026"),
          ("b", "Signing targeted: 7 July 2026"), ("b", "Closing expected: Q3 2026"),
          ("p", "Please address questions to Livia Marek at Sorrel Partners.")]
    pl += [("p", t) for t in RT.paragraphs(r, 8, 6)]
    R.files[PROC] = docx_bytes("Process letter - Project Maple", pl)
    R.read("tile.revenue", PROC, "revenue", "net sales of approximately EUR 1 075m in FY2025", value="EUR 1 075m", period="FY2025", basis="actual", scope="company")
    R.read("deal.company_name", PROC, "company_name", "sale of Linden Hydraulics GmbH", value=CO)
    R.read("deal.owner_seller", PROC, "owner_seller", f"{SELLER} has mandated Sorrel Partners", value=SELLER)
    for fid, lab, txt, iso in DATES:
        if fid in ("process_letter", "ioi", "mgmt_day", "binding", "signing", "closing"):
            R.read("date." + fid, PROC, "process_dates", f"{lab}: {txt}", value=lab, date=txt)
    R.files[ENG] = docx_bytes("Engagement letter", [
        ("p", "Willow Consulting will support the buyer, Hawthorn Capital, with the due diligence of Linden Hydraulics GmbH."),
        ("h1", "Scope of our work"),
        ("p", "The scope comprises technology and operational due diligence: application landscape, infrastructure, security, IT organisation and IT cost."),
        ("p", "Financial and legal due diligence are out of scope."),
        ("p", "Paul Whitcombe, Partner at Willow Consulting, leads the engagement."),
        ("p", "Ines Carvalho, Associate at Hawthorn LLP, is the legal contact.")] + [("p", t) for t in RT.paragraphs(r, 8, 6)])
    R.read("person.whitcombe", ENG, "key_people", "Paul Whitcombe, Partner at Willow Consulting", value="Paul Whitcombe", role="Partner", org="Willow Consulting")
    R.read("person.carvalho", ENG, "key_people", "Ines Carvalho, Associate at Hawthorn LLP", value="Ines Carvalho", role="Associate", org="Hawthorn LLP")
    R.read("deal.our_scope", ENG, "our_scope", "The scope comprises technology and operational due diligence", value="technology and operational due diligence")
    R.files[AGENDA] = docx_bytes("Management Presentation Day - Session Agenda", [
        ("p", "Date: 11 May 2026. Venue: Linz head office."),
        ("table", ["Time", "Session", "Speaker"],
         [["09:00", "Welcome and introduction", "Anneliese Hofer"], ["09:30", "Business and markets", "Elena Bruckner"], ["10:30", "Operations and sites", "Petra Vogl"],
          ["11:30", "Technology and IT", "Markus Reiter"], ["13:00", "Lunch", ""], ["14:00", "Financials", "Matthias Kern"], ["15:30", "Q&A", "All"]])])
    R.no("mn.agenda_call", "call", "calls", "a session agenda is a schedule, not a call", doc=AGENDA)

    # ── the call (vtt, 30 minutes) ───────────────────────────────────────────────────────
    spk = {"PW": "Paul Whitcombe", "MR": "Markus Reiter", "LM": "Livia Marek"}
    script = [("PW", "Thanks everyone for joining the IT workstream sync."), ("MR", "Happy to. We have the application list in good shape now."),
              ("PW", "Let us start with scope. Is the Brno MES in scope for the diligence?"),
              ("LM", "Yes. We decided to treat the Brno MES as in scope for the diligence."),
              ("MR", "Understood. It runs on its own virtualisation cluster, so I will describe that separately."),
              ("PW", "Second topic is the vendor contracts. Several renew in the next twelve months."),
              ("LM", "So we agreed that the full vendor and contract list goes into the data room this week."),
              ("MR", "Fine. The security stack is mostly cloud based, which helps."),
              ("PW", "Third, the data platform. Are there any open migrations?"),
              ("MR", "One. We are moving the reporting layer, and that will not finish before signing."),
              ("LM", "We decided to document the unfinished migration as a known risk in the report."),
              ("PW", "Good. Now the open items."),
              ("PW", "Action item: I will send the revised application list to Hawthorn by Friday."),
              ("MR", "Action item: I will provide the IT organisation chart with named roles by Wednesday."),
              ("PW", "Livia, can you upload the vendor and contract list to the data room on Monday?"), ("LM", "Yes, I will do that on Monday."),
              ("MR", "Action item: I will confirm the hosting location of the quality system by next Tuesday."),
              ("PW", "I'll draft the risk note on the reporting migration by the end of next week."),
              ("LM", "Anything else? No. Thank you all."), ("PW", "Thanks, talk next week.")]
    cues = []
    t = 0
    for i, (s, line) in enumerate(script):
        for part in [line] + ([RT.sentence(r)] if i in (1, 5, 8) else []):
            cues.append((t, t + 55, spk[s], part))
            t += 60 + r.randint(0, 30)
    while t < 1800:                                  # run to about 30 minutes with small talk
        s = r.choice(list(spk))
        cues.append((t, t + 45, spk[s], r.choice(["Right.", "Okay, that works for me.", "Let me check and come back to you on that.", "Yes, that is correct.", "Agreed."])))
        t += 75
    def ts(sec: int) -> str:
        return f"{sec // 3600:02d}:{sec % 3600 // 60:02d}:{sec % 60:02d}.000"
    vtt = "WEBVTT\n\n" + "\n".join(f"{i + 1}\n{ts(a)} --> {ts(c)}\n{n}: {x}\n" for i, (a, c, n, x) in enumerate(cues))
    R.files[CALL] = vtt.encode("utf-8")
    R.fact("call.transcript", "call", doc=CALL, decisions=3, actions=5)
    actions = [("send the revised application list", "Paul Whitcombe"), ("provide the IT organisation chart", "Markus Reiter"),
               ("upload the vendor and contract list", "Livia Marek"), ("confirm the hosting location of the quality system", "Markus Reiter"),
               ("draft the risk note on the reporting migration", "Paul Whitcombe")]
    for i, (a, o) in enumerate(actions):
        R.fact(f"call.action.{i}", "call_action", text=a, owner=o)
    for i, d in enumerate(["Brno MES in scope", "the full vendor and contract list goes into the data room", "document the unfinished migration as a known risk"]):
        R.fact(f"call.decision.{i}", "call_decision", text=d)

    # ── the other company: technology report, benchmark ──────────────────────────────────
    bt = [{"title": "Birch Logistics - Technology Report", "bullets": ["Prepared for the board of Birch Logistics B.V."]}]
    for i in range(0, len(BIRCH_SYSTEMS), 2):
        bt.append({"title": "Birch application landscape", "bullets": [f"{n} is used by Birch Logistics for transport and warehouse operations; it is hosted in the cloud." for n in BIRCH_SYSTEMS[i:i + 2]] + [RT.sentence(r)]})
    bt.append({"title": "Birch sites", "bullets": [f"Birch Logistics operates depots in {c}, {k}." for c, k in BIRCH_SITES]})
    bt.append({"title": "Birch at a glance", "bullets": [f"Birch Logistics had revenue of EUR {fmt(BIRCH_REV)}m in FY2025 and employs {fmt(BIRCH_EMP)} people.",
                                                          f"Birch Logistics reported {BIRCH_OTD} percent on-time delivery in FY2025."]})
    R.read("km.other.otd", BTECH, "key_measures", f"Birch Logistics reported {BIRCH_OTD} percent on-time delivery in FY2025", value=f"{BIRCH_OTD}%", unit="%", period="FY2025", basis="actual", name="on-time delivery")
    for k in range(10):
        bt.append({"title": f"Birch observation {k + 1}", "bullets": [RT.sentence(r) for _ in range(4)]})
    R.files[BTECH] = pptx_bytes("Birch technology report", bt)
    bm = [{"title": "Benchmark: Linden Hydraulics and Birch Logistics", "bullets": ["Technology benchmark of two assets"]},
          {"title": "Scale", "bullets": [f"Linden Hydraulics: net sales EUR {fmt(NS[3])}m, {fmt(4820)} employees", f"Birch Logistics: revenue EUR {fmt(BIRCH_REV)}m, {fmt(BIRCH_EMP)} employees"]},
          {"title": "Core platforms", "bullets": ["Linden Hydraulics runs Alderline ERP; Birch Logistics runs Brackley ERP", "Birch Logistics uses Kestrow Warehouse and Lanternfield TMS"]}]
    for k in range(9):
        bm.append({"title": f"Benchmark finding {k + 1}", "bullets": [RT.sentence(r) for _ in range(4)]})
    R.files[BENCH] = pptx_bytes("Benchmark", bm)
    for nm in BIRCH_SYSTEMS:
        R.no("mn.sys.birch." + nm, "name", "systems", "a system of the other company (Birch Logistics)", value=nm)
        R.read("other.sys." + nm, BTECH, "t_systems", f"{nm} is used by Birch Logistics", fields={"category": "other", "name": nm, "vendor": None, "hosting": "cloud"})
    R.read("other.revenue", BTECH, "revenue", f"revenue of EUR {fmt(BIRCH_REV)}m in FY2025", value=f"EUR {fmt(BIRCH_REV)}m", period="FY2025", basis="actual", scope="company")
    R.read("other.employees", BTECH, "employees", f"employs {fmt(BIRCH_EMP)} people", value=fmt(BIRCH_EMP), period="FY2025")
    R.read("other.revenue", BENCH, "revenue", f"Birch Logistics: revenue EUR {fmt(BIRCH_REV)}m", value=f"EUR {fmt(BIRCH_REV)}m", period="FY2025", basis="actual", scope="company")
    R.read("other.company", BTECH, "company_name", "Prepared for the board of Birch Logistics B.V.", value=OTHER)
    for c, k in BIRCH_SITES:
        R.no("mn.site.birch." + c, "name", "sites", "a depot of the other company", value=c)
        R.read("other.site." + c, BTECH, "t_sites", f"depots in {c}, {k}" if False else c, fields={"city": c, "country": k, "kind": "other", "what": None, "headcount": None})
    R.no("mn.country.NL", "name", "countries", "a country only the other company has", value="Netherlands" if False else "Belgium")
    R.no("mn.company.birch", "text", "deal", "the other company as the subject", value="Birch")


    # ── cg242: a published sector report, an answered request list, a headcount in words ───────
    r2 = random.Random(SEED + 242)                      # its own draws: nothing above moves
    sec_years = ["2021", "2022", "2023", "2024", "2025"]
    sector_rows = {"Cost of goods sold": [62.41, 62.03, 61.74, 61.22, 60.89], "Personnel costs": [17.86, 17.92, 18.05, 17.71, 17.64],
                   "Other operating costs": [10.27, 10.13, 9.96, 10.08, 10.21]}
    cs = [["Net sales"] + [100.0] * 5] + [[k] + v for k, v in sector_rows.items()]
    cs.append(["Gross profit"] + [round(100 - x, 2) for x in sector_rows["Cost of goods sold"]])
    cs.append(["EBITDA"] + [round(100 - sum(v[i] for v in sector_rows.values()), 2) for i in range(5)])
    sb: List[Any] = [("h1", "1. The market"), *[("p", t) for t in [RT._MKT[i] for i in range(len(RT._MKT))]],
                     ("h1", "2. Cost structure of mobile hydraulics suppliers"),
                     ("p", "Table 4: cost structure of the median supplier, per cent of net sales, 2021 to 2025."),
                     ("table", ["Cost structure (% of net sales)"] + sec_years, cs),
                     ("p", "Published by the Fernside Research Institute. The report covers 140 suppliers in twelve countries.")]
    R.files[SECTOR] = docx_bytes("Mobile Hydraulics Industry Report 2026", sb)
    R.no("mn.sector.costs", "anywhere", "anywhere", "a published sector report's common-size cost structure shown as the company's statement or tiles",
         pattern=r"(?<![\d.,])(?:62\.41|62\.03|61\.74|61\.22|60\.89|17\.86|17\.92|18\.05|17\.71|17\.64|10\.27|10\.13|9\.96|10\.08|10\.21)(?![\d])")
    R.no("mn.sector.statement", "anywhere", "anywhere", "the sector report's years (2021, 2022 as columns of a statement)", pattern=r"(?:FY2021|FY 2021)")
    R.traps.append("cg242: a published sector report with a common-size table (net sales 100 in every year) that never names the company: about the market, never the statement or the tiles")

    inf, app, sec_, org_ = "Infrastructure", "Applications", "Security", "Organisation"
    # (sheet, name, category, vendor, hosting, response naming it, filler topic of the request)
    QA_SYS = [(inf, "Cypress Cloud Platform", "infrastructure", "Cypress Hosting", "third-party",
               "The platform is hosted by Cypress Hosting on its Cypress Cloud Platform, in two zones with a warm standby."),
              (inf, "Cypress Virtual Servers", "infrastructure", "Cypress Hosting", "third-party",
               "Production runs on twenty-four virtual servers (Cypress Virtual Servers) spread over the two zones."),
              (inf, "Poplar Backup Vault", "infrastructure", "Poplar Telecom", "cloud",
               "Each night the data is copied to Poplar Backup Vault and kept for 35 days."),
              (inf, "Ironwood Network Edge", "infrastructure", "Ironwood Support", "on-premises",
               "The offices connect through Ironwood Network Edge routers in the Linz data centre."),
              (sec_, "Juniper Identity", "security", None, "cloud", "Single sign-on for all staff runs through Juniper Identity."),
              (sec_, "Hazel Scanner", "security", None, "on-premises", "Vulnerability scans of the platform are run weekly with Hazel Scanner."),
              (app, "Elderflow Warehouse", "data", None, "cloud", "Reporting data is held in Elderflow Warehouse."),
              (app, "Yarrow Dashboards", "data", None, "cloud", "Management dashboards are built in Yarrow Dashboards."),
              (app, "Bracken Source", "other", None, "cloud", "Source code is held in Bracken Source."),
              (app, "Heather Deploy", "other", None, "cloud", "Releases ship every two weeks through Heather Deploy."),
              (app, "Reed Tickets", "other", None, "cloud", "Support requests are tracked in Reed Tickets."),
              (app, "Thistle Scheduler", "other", None, "on-premises", "Production batches are scheduled in Thistle Scheduler.")]
    QA_VEND = [(inf, "Cypress Hosting", "managed hosting", "Managed hosting is provided by Cypress Hosting under a three-year contract."),
               (inf, "Ironwood Support", "network support", "Network equipment is supported by Ironwood Support around the clock."),
               (inf, "Poplar Telecom", "backup storage and wide-area links", "Backup storage and the wide-area links are supplied by Poplar Telecom.")]
    QA_REQ_ONLY = [(app, "Mallow Reports", "Please confirm whether Mallow Reports is still used for management reporting."),
                   (app, "Nettle Billing", "Is Nettle Billing still used to invoice service customers, or has it been replaced?"),
                   (inf, "Orchard Sync", "Does Orchard Sync still replicate files between the plants?"),
                   (inf, "Pepper Router", "List the sites that still run a Pepper Router.")]
    WORDS_HEADCOUNT = "As of 31 December 2025 the platform team is nine Linz-based employees and seven full-time offshore contracted programmers."
    fill = ["The process is documented in the operations manual and reviewed once a year.", "Responsibilities are assigned in the service catalogue.",
            "An internal audit covered this area in the last financial year.", "The set-up follows the group policy that applies to all plants.",
            "Changes are approved by the change board before they go live.", "The matter is reviewed by management every quarter.",
            "There were no material incidents in this area in the period.", "Capacity is planned together with the business each autumn."]
    ask = {inf: ["Describe how the production platform is hosted.", "How is capacity planned for the production environment?", "Describe the disaster recovery arrangements.",
                 "How is the data copied each night and how is a restore tested?", "Describe the network between the plants.", "Who operates the data centre?",
                 "Which parts of the estate are run on-premises?", "How is availability monitored?"],
           app: ["Describe the application landscape by business process.", "How are releases planned and shipped?", "Where is the source code held?",
                 "How are changes tested before release?", "Which applications are built in-house?", "How is reporting produced for management?",
                 "How are licences managed?", "Describe the interfaces between the main applications."],
           sec_: ["Describe how staff sign in to company systems.", "How often are vulnerability scans made?", "Describe the incident response process.",
                  "How is access to production data controlled?", "Which security audits were made in the last two years?",
                  "How are devices of staff protected?", "Describe the handling of personal data.", "How is the software supply chain checked?"],
           org_: ["Describe the structure of the technology organisation.", "How many people work on the platform?", "Which roles are filled by contractors?",
                  "How is knowledge shared between the plants?", "Describe the on-call arrangements.", "How is the technology budget set?",
                  "Which skills are hard to hire?", "How is the work split between sites?"]}
    sheets: Dict[str, List[List[Any]]] = {}
    unans = ["", "See attached", "To follow", "N/A", "Pending"]
    ans_n = 0
    for sh, pre in ((inf, "INF"), (app, "APP"), (sec_, "SEC"), (org_, "ORG")):
        rows = [["Ref", "Request", "Management response", "Status"]]
        named = [x for x in QA_SYS if x[0] == sh] + [("v", *x[1:]) for x in QA_VEND if x[0] == sh]
        reqonly = [x for x in QA_REQ_ONLY if x[0] == sh]
        specials: List[Any] = []
        for x in [y for y in QA_SYS if y[0] == sh]:
            specials.append((f"Describe the use of {['hosting', 'servers', 'backup', 'networking', 'identity', 'scanning', 'warehousing', 'dashboards', 'source control', 'releases', 'ticketing', 'scheduling'][QA_SYS.index(x)]}.", x[5]))
        for x in [y for y in QA_VEND if y[0] == sh]:
            specials.append((f"Which supplier provides {x[2]}?", x[3]))
        for x in reqonly:
            specials.append((x[2], fill[len(specials) % len(fill)]))
        if sh == org_:
            specials.append(("How many people work on the platform, employees and contractors?", WORDS_HEADCOUNT))
        n_ans = 20
        n_un = 10
        body: List[List[Any]] = []
        for i in range(n_ans):
            if i < len(specials):
                q, a = specials[i]
            else:
                q = ask[sh][i % len(ask[sh])] + (f" (point {i + 1})" if i >= len(ask[sh]) else "")
                a = fill[(i + r2.randrange(len(fill))) % len(fill)] + f" (see section {i + 1})"
            body.append([q, a, "Answered"])
        for k in range(n_un):
            body.append([ask[sh][k % len(ask[sh])] + f" (further detail {k + 1})", unans[k % len(unans)], "Open"])
        for j, b in enumerate(body):
            rows.append([f"{pre}-{j + 1:02d}"] + b)
        sheets[sh] = rows
        ans_n += n_ans
    R.files[QAREQ] = xlsx_bytes(sheets)
    for sh, nm, cat, ven, host, resp in QA_SYS:
        sid = "sys.qa." + nm
        R.fact(sid, "system", name=nm, category=cat, vendor=ven, hosting=host, aliases=[])
        R.read(sid, QAREQ, "t_systems", resp, fields={"category": cat, "name": nm, "vendor": ven, "hosting": host})
    for sh, nm, purpose, resp in QA_VEND:
        R.fact("vendor.qa." + nm.split()[0].lower(), "vendor", name=nm, cost=None, renewal=None, aliases=[nm.split()[0]])
        R.read("vendor.qa." + nm.split()[0].lower(), QAREQ, "t_vendors", resp, fields={"name": nm, "purpose": purpose, "annual_cost": None, "renewal": None})
    for sh, nm, req in QA_REQ_ONLY:
        R.no("mn.sys.request." + nm.split()[0].lower(), "name", "systems", "a system only a REQUEST names: a request is no evidence that the company uses it", value=nm)
        R.inject("i.request_only." + nm.split()[0].lower(), "named_in_request", QAREQ, "t_systems", req,
                 {"section": "systems", "name": nm}, fields={"category": "other", "name": nm, "vendor": None, "hosting": None}, quote=req)
    R.fact("tile.emp_words", "words_headcount", value=WORDS_HEADCOUNT, tolerated=True)
    R.read("tile.emp_words", QAREQ, "employees", WORDS_HEADCOUNT, value="nine Linz-based employees and seven full-time offshore contracted programmers",
           period="31 December 2025")
    R.no("mn.tile.sentence", "words", "tile_words", "a number tile that shows a sentence in headline type")
    R.traps.append("cg242: an answered technology request list (four topic sheets, 120 requests, a third unanswered): twelve systems, three vendors and the hosting set-up are stated ONLY in responses; four systems are named only in requests")
    R.traps.append("cg242: a headcount stated in words ('nine ... employees and seven ... contracted programmers'): the tile shows a number")

    # ── what a wrong answer looks like (the scripted Claude adds these) ──────────────────
    R.inject("i.number", "number_not_in_quote", IM, "ebitda", f"EBITDA was EUR {EBITDA[3]}m in FY2025",
             {"section": "tile", "slot": "ebitda", "value": (EBITDA[3] + 9) * 1e6}, value=f"EUR {EBITDA[3] + 9}m", period="FY2025", basis="actual", scope="company")
    R.inject("i.quote", "quote_not_found", IM, "headquarters", "headquartered in Linz, Austria",
             {"section": "deal", "qid": "headquarters", "text": "Vienna"}, value="Vienna, Austria", quote="Linden is headquartered in Vienna, Austria, near the airport.")
    R.inject("i.sys_name", "name_not_in_quote", DD, "t_systems", "Alderline ERP (vendor: Alderline)",
             {"section": "systems", "name": "Zorbix ERP"}, fields={"category": "erp", "name": "Zorbix ERP", "vendor": "Zorbix", "hosting": "cloud"})
    R.inject("i.group_as_company", "scope_mislabelled", IM, "revenue", f"parent, reported revenue of EUR {fmt(GROUP_REV)}m",
             {"section": "tile", "slot": "revenue", "value": GROUP_REV * 1e6}, value=f"EUR {fmt(GROUP_REV)}m", period="FY2025", basis="actual", scope="company")
    R.inject("i.wrong_year", "year_not_in_quote", IM, "revenue", f"Net sales reached EUR {fmt(NS[3])}m in FY2025",
             {"section": "tile", "slot": "revenue", "value": NS[3] * 1e6, "year": 2031}, value=f"EUR {fmt(NS[3])}m", period="FY2031", basis="actual", scope="company")
    R.inject("i.row_incomplete", "row_incomplete", DD, "t_systems", "Zimmel Meet (vendor: Zimmel)",
             {"section": "systems", "name": "n/a"}, fields={"category": "other", "name": None, "vendor": "Zimmel", "hosting": "cloud"})
    R.inject("i.other_site", "place_not_in_quote", IM, "t_sites", "Graz",
             {"section": "sites", "name": "Salzburg"}, fields={"city": "Salzburg", "country": "Austria", "kind": "office", "what": None, "headcount": None})
    R.inject("i.customer_invented", "name_not_in_quote", IM, "t_customers", "Marlow Machinery GmbH",
             {"section": "customers", "name": "Harrow Hydraulics"}, fields={"name": "Harrow Hydraulics", "share": "14.2%", "basis": "revenue", "what": None})
    R.inject("i.person_invented", "quote_not_found", IM, "key_people", "Anneliese Hofer",
             {"section": "people", "name": "Karl Obermeier"}, value="Karl Obermeier", role="Chief Executive Officer", org="Linden", quote="Karl Obermeier is the Chief Executive Officer of Linden.")
    R.inject("i.share_changed", "number_not_in_quote", IM, "t_customers", "Corvid Agricultural Equipment",
             {"section": "customers", "name": "Corvid Agricultural Equipment", "share": 31.0}, fields={"name": "Corvid Agricultural Equipment", "share": "31.0%", "basis": "revenue", "what": None})

    # ── assemble ─────────────────────────────────────────────────────────────────────────
    import hashlib
    roles = {IM: ("cim", "subject"), MP: ("management_presentation", "subject"), DD: ("technology_dd", "subject"), FM3: ("financial_model", "subject"),
             FM2: ("financial_model", "subject"), APPS: (None, "subject"), CUST: (None, "subject"), VEND: (None, "subject"), ORG: (None, "subject"),
             PROC: ("process_letter", "subject"), ENG: ("engagement", "subject"), AGENDA: (None, "subject"), CALL: (None, "subject"),
             BTECH: (None, "other"), BENCH: (None, "both"), SITEREG: (None, "subject"), PEERS: (None, "other"), DATABOOK: (None, "subject"),
             STMT: (None, "subject"), LEAD: (None, "subject"), WGRP: (None, "subject"), PBOARD: (None, "subject"), ANNEX: (None, "subject"),
             REGISTER: (None, "subject"), ERR: ("errata", "subject"), DIVR: (None, "other"), PARENT: (None, "group"),
             SECTOR: (None, "market"), QAREQ: ("qa_answered", "subject")}
    key = {"version": 1, "seed": SEED,
           "company": {"name": CO, "aliases": ["Linden Hydraulics", "Linden"], "other": OTHER, "seller": SELLER},
           "files": {n: {"sha256": hashlib.sha256(d).hexdigest()[:16], "bytes": len(d), "role": roles[n][0], "about": roles[n][1]} for n, d in sorted(R.files.items())},
           "system_pages": R.system_pages,
           "facts": R.facts, "reads": R.reads, "injections": R.injections, "must_not": R.must_not, "traps": R.traps,
           "years": YEARS}
    if dest:
        os.makedirs(dest, exist_ok=True)
        for n, d in R.files.items():
            with open(os.path.join(dest, n), "wb") as fh:
                fh.write(d)
        with open(os.path.join(dest, "answer_key.json"), "w", encoding="utf-8") as fh:
            json.dump(key, fh, indent=1, ensure_ascii=False, sort_keys=True)
    key["_bytes"] = R.files
    return key


if __name__ == "__main__":
    if len(sys.argv) != 2:
        sys.exit(__doc__)
    k = build(sys.argv[1])
    print(f"{len(k['_bytes'])} files, {len(k['facts'])} facts, {len(k['reads'])} reads, {len(k['must_not'])} must-not, "
          f"{sum(len(d) for d in k['_bytes'].values()) / 1e6:.1f} MB")
