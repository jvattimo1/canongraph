"""The invented project the benchmark imports: "Project Teasel", a buyer's review of Orrinsby Cold
Chain, a refrigerated haulier. Every company, person, product, place-specific fact and figure is made
up. Nothing comes from a real project.

build(dest, size=0) writes the files and returns {file name: the text that was written into it}.
That text is the generator's own record, independent of CanonGraph's readers; run.py uses it to
check the answer key before anything is imported. The same seed gives the same content every time.
"""
from __future__ import annotations

import datetime as dt
import email.message
import io
import os
import random
import zipfile

from sampleroom.make_room import _normalise_zip, docx_bytes, pptx_bytes, xlsx_bytes
from tests._pdf_synth import body_lines, make_pdf
from tests._scan_synth import image_pdf, rasterise

SEED = 1224
STAMP = dt.datetime(2026, 2, 2, 9, 0, 0).timestamp()      # every file's modified time

BOILER = [
    "Each party keeps records in reasonable detail and makes them available on request.",
    "Notices are given in writing and take effect on the next working day.",
    "The parties meet each quarter to review performance and agree corrective steps.",
    "Any waiver must be in writing and applies only to the matter it names.",
    "Work outside the agreed scope is priced under the change procedure.",
    "Access to sites and systems is given as far as the work needs it.",
    "Personal data is handled under the data schedule and applicable law.",
    "A delay in acting is not a waiver of any right.",
    "Where the schedule and the body cannot be reconciled, the schedule prevails.",
    "Each party bears its own costs unless this section says otherwise.",
    "The reviewer should read this section together with the schedules.",
    "No change takes effect until both parties have signed it.",
]


def boiler(seed: int, n: int) -> list:
    r = random.Random(SEED * 1000 + seed)
    return [r.choice(BOILER) for _ in range(n)]


def wrap(text: str, width: int = 95) -> list:
    out, cur = [], ""
    for word in text.split():
        if cur and len(cur) + len(word) + 1 > width:
            out.append(cur)
            cur = word
        else:
            cur = (cur + " " + word).strip()
    return out + ([cur] if cur else [])


class Out:
    def __init__(self, dest: str) -> None:
        self.dest = dest
        self.text: dict = {}
        os.makedirs(dest, exist_ok=True)

    def put(self, name: str, data, source: str) -> None:
        path = os.path.join(self.dest, name)
        with open(path, "wb") as f:
            f.write(data if isinstance(data, bytes) else data.encode("utf-8"))
        os.utime(path, (STAMP, STAMP))
        self.text[name] = source

    def plain(self, name: str, body: str) -> None:
        self.put(name, body, body)


# ── PDF ───────────────────────────────────────────────────────────────────────────────────
def _pdf_pages(title: str, sections: list, filler: int, seed: int) -> list:
    """One page per section: (heading, [facts]). Facts sit between lines of ordinary clauses."""
    pages = []
    for i, (head, facts) in enumerate(sections, 1):
        lines = [(head, 14, True, 72, 720)]
        body = []
        for s in boiler(seed * 100 + i, filler):
            body += wrap(s)
        at = len(body) // 2
        for f in facts:
            body[at:at] = wrap(f)
            at += len(wrap(f))
        for s in boiler(seed * 100 + i + 50, filler):
            body += wrap(s)
        lines += body_lines(body[:38], top=690)
        lines.append((f"{title}   page {i}", 7, False, 72, 30))
        pages.append(lines)
    return pages


def pdf(o: Out, name: str, title: str, sections: list, filler: int = 6, seed: int = 1) -> None:
    src = title + "\n" + "\n".join(h + "\n" + "\n".join(f) for h, f in sections)
    o.put(name, make_pdf(_pdf_pages(title, sections, filler, seed)), src)


def pdfs(o: Out) -> None:
    title = "Orrinsby Cold Chain - Master Haulage Agreement with Pellworth Grocers"
    facts = {
        1: ["This agreement is dated 4 September 2023 between Orrinsby Cold Chain Ltd and Pellworth Grocers plc."],
        3: ["The initial term runs for four years from 1 January 2024 and renews for successive periods of twelve months."],
        5: ["Either party may end this agreement for convenience on not less than nine months' written notice."],
        7: ["The carrier's total liability in any contract year is capped at 125% of the charges paid in the preceding twelve months."],
        9: ["Chilled loads must be held between 1 and 5 degrees Celsius; a load outside that range for more than 30 minutes is rejected."],
        11: ["Pellworth Grocers may terminate on thirty days' notice if control of the carrier changes without its prior written consent."],
        13: ["Charges rise each April by the lower of 4% and the change in the published diesel index."],
        14: ["This agreement is governed by the law of England and Wales and disputes go to arbitration in Leeds."],
    }
    heads = ["Definitions", "Services", "Term", "Orders", "Ending the agreement", "Charges", "Liability", "Insurance",
             "Temperature control", "Audit", "Change of control", "Data", "Price review", "Law"]
    pdf(o, "Pellworth haulage agreement.pdf", title,
        [(f"{i}. {h}", facts.get(i, [])) for i, h in enumerate(heads, 1)], 10, 2)

    scan_text = ["Amendment Number 2 to the Pellworth agreement",
                 "The parties agree that the peak season surcharge is GBP 85 per load.",
                 "This amendment takes effect on 1 November 2025.",
                 "Signed for Orrinsby Cold Chain by Nadia Ferrol."]
    scan_src = make_pdf([[(scan_text[0], 18, True, 72, 720)] + body_lines(scan_text[1:], size=13, pitch=22)])
    o.put("Pellworth amendment 2 signed scan.pdf", image_pdf(rasterise(scan_src)), "\n".join(scan_text))

    pdf(o, "Hull depot lease.pdf", "Lease of the Hull depot",
        [("1. Parties", ["The landlord is Quaystone Estates and the tenant is Orrinsby Cold Chain Ltd."]),
         ("2. Term", ["The lease runs for fifteen years from 25 March 2019."]),
         ("3. Rent", ["The annual rent is GBP 412,500, payable quarterly in advance."]),
         ("4. Break", ["The tenant may break the lease on 25 March 2029 by giving twelve months' notice."]),
         ("5. Repairs", ["The tenant is responsible for the refrigeration plant, including compressors and the ammonia system."])], 8, 3)
    pdf(o, "Insurance summary 2025.pdf", "Insurance programme summary 2025",
        [("Goods in transit", ["Goods in transit cover with Wexcombe Insurance is limited to GBP 750,000 per vehicle."]),
         ("Property", ["The property policy number is WXP-55821-Q and the excess is GBP 25,000."]),
         ("Claims", ["Three spoilage claims were open at 30 September 2025 with a combined reserve of GBP 186,000."])], 6, 4)
    pdf(o, "Environmental survey Grimsby.pdf", "Environmental survey of the Grimsby site",
        [("Summary", ["The survey was carried out by Larkfield Environmental in June 2025."]),
         ("Refrigerants", ["The older cold store still runs on R404A gas, which must be replaced before 2030."]),
         ("Ground", ["Diesel contamination was found beside the fuel island; clean-up is estimated at GBP 140,000."])], 7, 5)
    pdf(o, "Food safety audit 2025.pdf", "Food safety audit certificate",
        [("Result", ["The Immingham site was graded AA at the audit of 17 October 2025.",
                     "Certificate reference FSA-IMM-20931."]),
         ("Findings", ["Two minor findings concerned door seals and the calibration of one temperature probe."])], 5, 6)
    pdf(o, "Board minutes March 2025.pdf", "Board minutes, 11 March 2025",
        [("Attendance", ["Present: Nadia Ferrol (chair), Tobias Wren, Ines Calloway and Marek Osei."]),
         ("Fleet", ["The board approved the lease of eighteen new refrigerated trailers from Brayholt Leasing."]),
         ("Trading", ["The board noted that the Skellan Frozen Foods contract was lost at the end of February."])], 5, 7)

    left = wrap("On time delivery across the network reached 96 percent in the autumn because the new Immingham cross dock opened two weeks early. Drivers were moved from Grimsby to cover the first fortnight.", 40)
    right = wrap("Driver turnover remained a worry. Twenty nine drivers left in the third quarter, many of them for supermarket fleets that pay a higher night rate.", 40)
    o.put("Staff newsletter autumn.pdf",
          make_pdf([[("Orrinsby staff newsletter, autumn", 16, True, 72, 720)]
                    + body_lines(left, x=60, top=680) + body_lines(right, x=330, top=680)]),
          " ".join(left) + "\n" + " ".join(right))


# ── Word ──────────────────────────────────────────────────────────────────────────────────
W = 'xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main"'


def _patch_docx(data: bytes, replace: list, footnote: str) -> bytes:
    """Put a tracked change and a footnote into a saved .docx."""
    out = io.BytesIO()
    with zipfile.ZipFile(io.BytesIO(data)) as zi, zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as zo:
        for name in zi.namelist():
            body = zi.read(name)
            if name == "word/document.xml":
                for old, new in replace:
                    assert old.encode() in body, old
                    body = body.replace(old.encode(), new.encode(), 1)
            if name == "[Content_Types].xml":
                body = body.replace(b"</Types>", b'<Override PartName="/word/footnotes.xml" ContentType="application/vnd.openxmlformats-officedocument.wordprocessingml.footnotes+xml"/></Types>')
            if name == "word/_rels/document.xml.rels":
                body = body.replace(b"</Relationships>", b'<Relationship Id="rId90" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/footnotes" Target="footnotes.xml"/></Relationships>')
            zo.writestr(name, body)
        zo.writestr("word/footnotes.xml", f'<?xml version="1.0"?><w:footnotes {W}><w:footnote w:id="2"><w:p><w:r><w:t>{footnote}</w:t></w:r></w:p></w:footnote></w:footnotes>')
    return _normalise_zip(out.getvalue())


def docx(o: Out, name: str, title: str, blocks: list, filler: int = 0, seed: int = 1) -> None:
    full, src = [], [title]
    for i, b in enumerate(blocks):
        full.append(b)
        if b[0] == "table":
            src += [" | ".join(b[1])] + [" | ".join(str(x) for x in r) for r in b[2]]
        else:
            src.append(b[1])
        if filler and b[0] == "p":
            full.append(("p", " ".join(boiler(seed * 100 + i, filler))))
    o.put(name, docx_bytes(title, full), "\n".join(src))


def words(o: Out) -> None:
    mark = "Provision marker."
    ins = ("The provision for the Dunmarrow spoilage claim is </w:t></w:r>"
           f'<w:del w:id="11" w:author="A" w:date="2025-10-01T00:00:00Z"><w:r><w:delText>GBP 90,000</w:delText></w:r></w:del>'
           f'<w:ins w:id="12" w:author="A" w:date="2025-10-02T00:00:00Z"><w:r><w:t>GBP 240,000</w:t></w:r></w:ins>'
           '<w:r><w:t xml:space="preserve">.')
    blocks = [
        ("h1", "1. Summary"), ("p", "Orrinsby Cold Chain is a refrigerated haulier based in Grimsby with depots at Hull and Immingham."),
        ("h1", "2. Customers"), ("p", "Pellworth Grocers is the largest customer and accounts for 31% of revenue."),
        ("p", "Dunmarrow Dairy is the second largest customer; its contract expires on 31 August 2026."),
        ("h1", "3. People"), ("p", "Headcount at 31 December 2025 was 486, of whom 212 are drivers."),
        ("h1", "4. Technology"), ("p", "The transport planning tool, Glasswort, was written in-house and only one developer, Marek Osei, understands it."),
        ("p", "Backups of the warehouse system have not been test-restored since 2023."),
        ("h1", "5. Pensions"), ("p", "The closed defined benefit scheme shows a deficit of GBP 3.8 million at the last valuation."),
        ("h1", "6. Litigation"), ("p", mark),
        ("h1", "7. Fleet"), ("p", "The average age of the tractor units is 5.4 years."),
        ("table", ["Depot", "Tractor units", "Trailers", "Pallet spaces"],
         [["Grimsby", "74", "118", "22,400"], ["Hull", "41", "63", "11,750"], ["Immingham", "29", "57", "16,900"]]),
        ("h1", "8. Working capital"), ("p", "Customers take 47 days to pay on average, against terms of 30 days."),
    ]
    buf = docx_bytes("Vendor due diligence report: Orrinsby Cold Chain",
                     [x for i, b in enumerate(blocks) for x in ([b, ("p", " ".join(boiler(800 + i, 5)))] if b[0] == "p" else [b])])
    foot = "The revenue share excludes a one-off Christmas contract worth GBP 1.3 million."
    buf = _patch_docx(buf, [(mark, ins), ("31% of revenue.</w:t></w:r>", '31% of revenue.</w:t></w:r><w:r><w:footnoteReference w:id="2"/></w:r>')], foot)
    src = "Vendor due diligence report: Orrinsby Cold Chain\n" + "\n".join(
        b[1] for b in blocks if b[0] != "table" and b[1] != mark)
    src += "\nThe provision for the Dunmarrow spoilage claim is GBP 240,000.\n" + foot
    src += "\n" + "\n".join(" | ".join(r) for r in [blocks[-3][1]] + blocks[-3][2])
    o.put("Orrinsby vendor due diligence.docx", buf, src)

    docx(o, "IT assessment.docx", "Technology assessment",
         [("h1", "Systems"), ("p", "The warehouse system is Tarnfield WMS version 7.2, hosted on two servers in the Grimsby comms room."),
          ("p", "Finance runs on Ledgerby, which the supplier will stop supporting in June 2027."),
          ("p", "Vehicle temperatures are recorded by ProbeLink sensors that upload every five minutes."),
          ("h1", "Security"), ("p", "Multi-factor sign-in covers office staff only; the three night shift supervisors share one administrator password."),
          ("p", "There is no written plan for recovering from a ransomware attack."),
          ("h1", "Cost"), ("p", "We estimate GBP 2.1 million to replace Glasswort with a packaged planning system over eighteen months.")], 6, 9)
    docx(o, "Management letter FY2025.docx", "Auditor's letter to management, FY2025",
         [("h1", "Findings"), ("p", "Fuel card transactions are not matched to vehicle journeys, so misuse would not be noticed."),
          ("p", "Purchase orders above GBP 50,000 were signed by one director only on seven occasions."),
          ("p", "The fixed asset register still lists eleven trailers that were sold in 2024.")], 5, 10)
    docx(o, "Process letter.docx", "Project Teasel process letter",
         [("p", "Indicative offers are due by noon on 13 March 2026."),
          ("p", "Offers should assume a cash free, debt free basis with a normal level of working capital."),
          ("p", "The sellers expect to sign the sale agreement in June 2026."),
          ("p", "All questions go through Mapleshaw Advisory, which is acting for the sellers.")], 4, 11)
    docx(o, "Interview operations director.docx", "Interview with Ines Calloway, operations director",
         [("p", "Ines Calloway said the biggest operational risk is losing the night trunking drivers."),
          ("p", "She wants a second cross dock at Doncaster so that southern loads stop travelling through Grimsby."),
          ("p", "Empty running is about 24 percent of kilometres and she believes 18 percent is achievable."),
          ("p", "Ines would not renew the Skellan contract even if asked, because it lost money.")], 3, 12)
    docx(o, "Employment terms summary.docx", "Summary of key employment terms",
         [("table", ["Name", "Role", "Notice period", "Retention bonus"],
           [["Nadia Ferrol", "Chief executive", "12 months", "GBP 150,000"],
            ["Tobias Wren", "Finance director", "6 months", "GBP 80,000"],
            ["Ines Calloway", "Operations director", "6 months", "none"],
            ["Marek Osei", "Lead developer", "1 month", "none"]]),
          ("p", "Drivers on night trunking receive an allowance of GBP 27 per shift.")], 3, 13)
    docx(o, "Board minutes April 2025.docx", "Board minutes, 15 April 2025",
         [("p", "The board agreed to delay the Doncaster cross dock until 2027."),
          ("p", "Tobias Wren reported that the bank covenant headroom had fallen to 12 percent."),
          ("p", "The board appointed Larkfield Environmental to survey the Grimsby site.")], 4, 14)


# ── Excel ─────────────────────────────────────────────────────────────────────────────────
YEARS = ["FY22", "FY23", "FY24", "FY25", "FY26"]
PNL = [("Revenue", [41200, 46850, 52310, 55940, 60200]), ("Fuel", [9800, 12100, 12650, 12900, 13400]),
       ("Driver wages", [13900, 15200, 17350, 18800, 19900]), ("Other costs", [12100, 13650, 15080, 16420, 17600]),
       ("EBITDA", [5400, 5900, 7230, 7820, 9300])]
CUSTOMERS = [("Pellworth Grocers", [11900, 14100, 16300, 17340]), ("Dunmarrow Dairy", [6200, 7050, 7900, 8420]),
             ("Skellan Frozen Foods", [5100, 5300, 4900, 910]), ("Harbrook Meats", [3400, 4100, 5250, 6105]),
             ("Ollerby Pharma", [900, 1800, 3150, 4480]), ("Other customers", [13700, 14500, 14810, 18685])]
SUPPLIERS = [("Brayholt Leasing", "Trailers", 3420), ("Castlebeck Fuels", "Diesel", 11870), ("Morrowgate Tyres", "Tyres", 640),
             ("Tarnfield Systems", "Software", 215), ("Coldwright Services", "Refrigeration maintenance", 905),
             ("Quaystone Estates", "Rent", 690)]
DEPOTS = ["Grimsby", "Hull", "Immingham"]


def fleet_rows() -> list:
    r = random.Random(SEED + 5)
    rows = []
    for i in range(240):
        kind = r.choice(["Tractor unit", "Refrigerated trailer", "Refrigerated trailer", "Rigid lorry", "Yard shunter"])
        rows.append([f"OCC-{3000 + i}", kind, r.choice(DEPOTS), r.randint(2015, 2025),
                     r.choice(["Owned", "Leased", "Leased"]), r.randint(12, 180) * 1000,
                     r.choice(["In service"] * 6 + ["Off road", "For disposal"])])
    return rows


def _xlsx(o: Out, name: str, sheets: dict) -> None:
    src = []
    for sheet, rows in sheets.items():
        rs = rows["rows"] if isinstance(rows, dict) else rows
        src.append(sheet)
        src += [" | ".join("" if v is None else str(v) for v in r) for r in rs]
    o.put(name, xlsx_bytes(sheets), "\n".join(src))


def excels(o: Out) -> None:
    head = [["Orrinsby Cold Chain - income statement, GBP thousands"], [],
            [None, "Actual", "Actual", "Actual", "Actual", "Budget"], ["GBP 000"] + YEARS]
    _xlsx(o, "Orrinsby financial databook.xlsx", {
        "P&L": head + [[n] + v for n, v in PNL],
        "Balance sheet": [["At 31 December 2025, GBP thousands"], [], ["Item", "Amount"], ["Fixed assets", 24310],
                          ["Trade debtors", 7205], ["Cash", 1840], ["Bank loans", 9600], ["Lease liabilities", 6420],
                          ["Trade creditors", 5315]],
        "Headcount": [["Depot", "Drivers", "Warehouse", "Office", "Total"], ["Grimsby", 121, 96, 48, 265],
                      ["Hull", 58, 49, 11, 118], ["Immingham", 33, 61, 9, 103], ["Total", 212, 206, 68, 486]],
    })
    rows = [["Customer"] + [f"{y} revenue GBP 000" for y in YEARS[:4]]] + [[n] + v for n, v in CUSTOMERS]
    rows.append(["Total"] + [sum(v[i] for _, v in CUSTOMERS) for i in range(4)])
    _xlsx(o, "Revenue by customer.xlsx", {"Customers": rows})
    _xlsx(o, "Fleet register.xlsx", {"Fleet": [["Asset ID", "Type", "Depot", "Year", "Tenure", "Cost GBP", "Status"]] + fleet_rows()})
    _xlsx(o, "Capital plan 2026.xlsx", {
        "2026": [["Project", "Depot", "Budget GBP 000"], ["Ammonia plant renewal", "Hull", 1250], ["R404A replacement", "Grimsby", 870],
                 ["Dock levellers", "Immingham", 190], ["Solar panels", "Grimsby", 540], ["Planning system", "Grimsby", 700]],
        "2027": [["Project", "Depot", "Budget GBP 000"], ["Doncaster cross dock", "Doncaster", 4200], ["Trailer replacement", "All", 2100]],
    })
    _xlsx(o, "Supplier spend 2025.xlsx", {"Spend": [["Supplier", "Category", "Spend 2025 GBP 000"]] + [list(s) for s in SUPPLIERS]})
    _xlsx(o, "Site register.xlsx", {"Sites": [["Site", "Postcode area", "Tenure", "Pallet spaces", "Site manager"],
                                               ["Grimsby", "DN31", "Freehold", 22400, "Aurel Bancroft"],
                                               ["Hull", "HU9", "Leasehold", 11750, "Priya Lund"],
                                               ["Immingham", "DN40", "Leasehold", 16900, "Ciaran Mott"]]})


# ── PowerPoint ────────────────────────────────────────────────────────────────────────────
def _deck(o: Out, name: str, title: str, slides: list, notes: dict | None = None, chart: tuple | None = None) -> None:
    from pptx import Presentation
    from pptx.chart.data import CategoryChartData
    from pptx.enum.chart import XL_CHART_TYPE
    from pptx.util import Inches
    prs = Presentation(io.BytesIO(pptx_bytes(title, slides)))
    src = [title]
    for i, s in enumerate(slides):
        src += [s["title"]] + list(s.get("bullets") or [])
        if s.get("table"):
            src += [" | ".join(str(x) for x in r) for r in [s["table"][0]] + list(s["table"][1])]
        if notes and i in notes:
            prs.slides[i].notes_slide.notes_text_frame.text = notes[i]
            src.append(notes[i])
    if chart:
        heading, cats, series = chart
        sl = prs.slides.add_slide(prs.slide_layouts[5])
        sl.shapes.title.text = heading
        data = CategoryChartData()
        data.categories = cats
        for sname, vals in series:
            data.add_series(sname, vals)
        sl.shapes.add_chart(XL_CHART_TYPE.COLUMN_CLUSTERED, Inches(1), Inches(2), Inches(7), Inches(4), data)
        src += [heading, " ".join(cats)] + [f"{n} " + " ".join(str(v) for v in vals) for n, vals in series]
    buf = io.BytesIO()
    prs.save(buf)
    o.put(name, _normalise_zip(buf.getvalue()), "\n".join(src))


def decks(o: Out) -> None:
    _deck(o, "Management presentation.pptx", "Orrinsby management presentation",
          [{"title": "Orrinsby at a glance", "bullets": ["Founded in 1987 in Grimsby", "About 520 employees", "Three depots and 144 tractor units"]},
           {"title": "Growth plan", "bullets": ["Open a Doncaster cross dock", "Double pharmaceutical revenue by 2028", "Appoint a chief information officer"]},
           {"title": "Capital spend", "bullets": ["Five year view"],
            "table": (["Item", "2026 plan", "2027 plan"], [["Trailers", "GBP 1.9m", "GBP 2.1m"], ["Refrigeration plant", "GBP 2.1m", "GBP 0.4m"], ["Software", "GBP 0.7m", "GBP 0.3m"]])},
           {"title": "Leadership team", "bullets": ["Nadia Ferrol, chief executive since 2016", "Tobias Wren, finance director", "Ines Calloway, operations director"]}],
          notes={1: "Speaker note: the pharmaceutical target depends on Ollerby Pharma renewing in 2027, which is not yet agreed."},
          chart=("Loads delivered (thousands)", ["FY23", "FY24", "FY25"], [("Chilled", (118.5, 131.2, 137.8)), ("Frozen", (64.3, 66.9, 59.4))]))
    _deck(o, "Steering committee December.pptx", "Steering committee, 9 December 2025",
          [{"title": "Status", "bullets": ["Commercial review is green", "Technology review is amber because no restore test evidence was provided", "Environmental review is red pending the fuel island survey"]},
           {"title": "Price adjustments under discussion", "table": (["Adjustment", "GBP m"], [["Pension deficit", "3.8"], ["Fuel island clean-up", "0.14"], ["Ledgerby replacement", "0.6"]]), "bullets": ["For discussion only"]},
           {"title": "Next steps", "bullets": ["Priya Lund to send the lease schedules by 16 December", "Draft report due 22 January 2026"]}])
    _deck(o, "Hundred day plan.pptx", "First hundred days after completion",
          [{"title": "Day 1 to 30", "bullets": ["Remove the shared administrator password", "Run a full restore test of the warehouse system"]},
           {"title": "Day 31 to 100", "bullets": ["Hire a second developer for Glasswort", "Agree the Dunmarrow renewal", "Renegotiate the Castlebeck fuel contract"]}])


# ── CSV, e-mail, Markdown, web ────────────────────────────────────────────────────────────
def incident_rows() -> list:
    r = random.Random(SEED + 9)
    rows = []
    for i in range(64):
        rows.append([f"TI-{700 + i}", f"2025-{r.randint(1, 12):02d}-{r.randint(1, 28):02d}", r.choice(DEPOTS),
                     r.choice(["Door left open", "Compressor fault", "Probe fault", "Loading delay"]),
                     r.randint(12, 190), r.choice(["Yes", "No", "No", "No"])])
    return rows


def csv_text(rows: list) -> str:
    return "".join(",".join(str(v) for v in r) + "\n" for r in rows)


def tables_text(o: Out) -> None:
    o.plain("Temperature incidents 2025.csv",
            csv_text([["Incident", "Date", "Depot", "Cause", "Minutes", "Load rejected"]] + incident_rows()))
    o.plain("Open issues.csv", csv_text([["Ref", "Issue", "Owner", "Due"],
                                         ["OI-01", "Confirm change of control consent from Pellworth", "Nadia Ferrol", "2026-01-30"],
                                         ["OI-02", "Provide restore test evidence", "Marek Osei", "2026-01-16"],
                                         ["OI-03", "Quote for fuel island clean-up", "Aurel Bancroft", "2026-02-06"],
                                         ["OI-04", "Reconcile headcount figures", "Tobias Wren", "2026-01-23"]]))
    o.plain("Fuel use by depot.csv", csv_text([["Depot", "Litres 2024", "Litres 2025"], ["Grimsby", 4812000, 4690500],
                                               ["Hull", 2105000, 2260400], ["Immingham", 1498000, 1633900]]))


def mail(o: Out, name: str, subject: str, sender: str, to: str, date: str, body: str, attach: tuple | None = None) -> None:
    m = email.message.EmailMessage()
    m["Subject"], m["From"], m["To"], m["Date"] = subject, sender, to, date
    m.set_content(body)
    if attach:
        m.add_attachment(attach[1].encode(), maintype="text", subtype="csv", filename=attach[0])
        m.set_boundary("cg-bench-boundary")
        o.text[f"{name}/{attach[0]}"] = attach[1]          # an attachment is imported as its own document
    o.put(name, m.as_bytes(), f"{subject}\n{sender}\n{to}\n{date}\n{body}")


def mails(o: Out) -> None:
    nf, tw, ic, mo, pl = ("Nadia Ferrol <nadia@orrinsby.example>", "Tobias Wren <tobias@orrinsby.example>",
                          "Ines Calloway <ines@orrinsby.example>", "Marek Osei <marek@orrinsby.example>",
                          "Priya Lund <priya@orrinsby.example>")
    mail(o, "Re Dunmarrow renewal.eml", "Re: Dunmarrow renewal", ic, nf, "Tue, 18 Nov 2025 08:14:00 +0000",
         "Nadia,\n\nDunmarrow will renew for two years if we hold the rate flat until April 2027.\n\nInes\n")
    mail(o, "Bank covenant.eml", "Covenant test at December", tw, nf, "Mon, 5 Jan 2026 17:40:00 +0000",
         "Nadia,\n\nFerncastle Bank has agreed to waive the December covenant test for a fee of GBP 18,000.\n\nTobias\n")
    mail(o, "Server room leak.eml", "Water in the comms room", mo, ic, "Fri, 7 Nov 2025 06:05:00 +0000",
         "Ines,\n\nThe roof above the Grimsby comms room leaked overnight. Both warehouse servers are dry but the backup unit is damaged and is out of use.\n\nMarek\n")
    mail(o, "Lease schedules.eml", "Lease schedules", pl, "Aster review team <review@mapleshaw.example>", "Mon, 15 Dec 2025 11:00:00 +0000",
         "Attached are the trailer lease schedules. The longest one ends in October 2031.\n\nPriya\n",
         ("trailer_leases.csv", "Lease,Lessor,Trailers,Ends\nBL-204,Brayholt Leasing,18,2031-10-31\nBL-187,Brayholt Leasing,12,2028-04-30\n"))
    mail(o, "Skellan debt.eml", "Skellan unpaid invoices", tw, ic, "Thu, 20 Nov 2025 14:22:00 +0000",
         "Ines,\n\nSkellan still owes us GBP 73,400 and has gone quiet. I have provided for half of it.\n\nTobias\n")


def markdown(o: Out) -> None:
    o.plain("Integration plan v1.md", "# Integration plan\nVersion 1, 14 October 2025\n\nCompletion is targeted for 30 April 2026.\nThe integration lead is Tobias Wren.\nThe one-off integration budget is GBP 900,000.\nThe Hull depot stays open.\n")
    o.plain("Integration plan v2.md", "# Integration plan\nVersion 2, 16 December 2025\n\nCompletion is targeted for 31 July 2026.\nThe integration lead is Ines Calloway.\nThe one-off integration budget is GBP 1.4 million.\nThe Hull depot closes in 2029 when the lease break falls due.\n")
    o.plain("Meeting note pricing.md", "# Pricing discussion\n2 December 2025\n\nCalder Vane Partners will not pay more than 6.5 times adjusted EBITDA.\nThe sellers indicated they are looking for at least 7.5 times.\n")
    o.plain("Risk list.md", "# Deal risks\n\n1. Loss of Pellworth Grocers after the change of control.\n2. Dependence on one developer for Glasswort.\n3. Ammonia plant at Hull near end of life.\n4. Driver shortage on night trunking.\n")
    o.plain("Questions for management.md", "# Questions for management\n\n- Why did frozen loads fall in FY25?\n- Has Pellworth given consent to the change of control?\n- When was the last restore test?\n- Who else can maintain Glasswort?\n")
    o.plain("Glossary.md", "# Glossary\n\n- **Trunking**: overnight movement of loads between depots.\n- **Cross dock**: a site where loads change vehicle without being stored.\n- **Tail lift**: a platform at the back of a lorry that raises pallets.\n")
    o.plain("Data room index.md", "# Data room index\n\nFolder 1 holds corporate documents. Folder 4 holds property. Folder 7 holds technology. The room closes on 27 March 2026.\n")


def web(o: Out, name: str, title: str, body: str, source: str) -> None:
    o.put(name, f"<html><head><title>{title}</title><style>p{{color:#222}}</style><script>var t='tracking';</script></head>"
                f"<body><nav>Home | Policies | Contact</nav><h1>{title}</h1>{body}</body></html>", title + "\n" + source)


def pages(o: Out) -> None:
    o.plain("Depot visit notes.txt", "Visit to the Hull depot, 4 November 2025\n\nThe ammonia compressor room smelled faintly and the gas detector had been unplugged.\nThe yard floods after heavy rain.\n")
    web(o, "Food safety policy.html", "Food safety policy",
        "<p>Vehicles are pre-cooled to 3 degrees before chilled goods are loaded.</p><table><tr><th>Check</th><th>How often</th></tr>"
        "<tr><td>Probe calibration</td><td>every 6 months</td></tr><tr><td>Trailer deep clean</td><td>every 2 weeks</td></tr></table>",
        "Vehicles are pre-cooled to 3 degrees before chilled goods are loaded.\nProbe calibration every 6 months\nTrailer deep clean every 2 weeks")
    web(o, "Intranet news.html", "Intranet news",
        "<p>The Immingham cross dock opened on 1 September 2025 and Ciaran Mott runs it.</p>",
        "The Immingham cross dock opened on 1 September 2025 and Ciaran Mott runs it.")
    web(o, "Supplier code.html", "Supplier code of conduct",
        "<p>Suppliers must report a data breach to Orrinsby within 24 hours.</p><p>Gifts above GBP 40 must be refused.</p>",
        "Suppliers must report a data breach to Orrinsby within 24 hours.\nGifts above GBP 40 must be refused.")


# ── calls ─────────────────────────────────────────────────────────────────────────────────
def _clock(s: int, sep: str = ".") -> str:
    return f"{s // 3600:02d}:{s % 3600 // 60:02d}:{s % 60:02d}{sep}000"


def _chat(seed: int, names: list, n: int) -> list:
    r = random.Random(SEED + seed)
    small = ["Let me check my notes on that.", "That makes sense to me.", "We can come back to it later in the week.",
             "Sorry, you cut out for a second.", "I will need to confirm with the team.", "Shall we move on to the next item?",
             "Yes, that is how I understand it too.", "Give me a moment to find the file."]
    return [(r.choice(names), r.choice(small)) for _ in range(n)]


def calls(o: Out) -> None:
    def vtt(name, turns):
        body, t = "WEBVTT\n\n", 5
        for who, said in turns:
            body += f"{_clock(t)} --> {_clock(t + 8)}\n<v {who}>{said}</v>\n\n"
            t += 27
        o.put(name, body, "\n".join(f"{w}: {s}" for w, s in turns))

    it = ["Priya Lund", "Marek Osei", "Aurel Bancroft"]
    vtt("IT workstream call 2025-11-12.vtt",
        [("Priya Lund", "Thanks for joining the technology call on Project Teasel.")] + _chat(1, it, 14) +
        [("Priya Lund", "Marek, how long would it take to move Glasswort off your own laptop build?"),
         ("Marek Osei", "About five months, if I get one contractor who knows the database."),
         ("Aurel Bancroft", "And what happens to planning if the server dies tonight?"),
         ("Marek Osei", "We would plan the routes on paper, and we could manage that for two days at most.")] + _chat(2, it, 14) +
        [("Priya Lund", "Who holds the source code?"),
         ("Marek Osei", "It sits in a private repository that only I can administer.")])
    st = ["Nadia Ferrol", "Tobias Wren", "Ines Calloway"]
    vtt("Trading update call 2026-01-08.vtt",
        _chat(3, st, 10) +
        [("Nadia Ferrol", "How did December trade?"),
         ("Tobias Wren", "December revenue was 5.6 million pounds, about four percent ahead of budget."),
         ("Ines Calloway", "We turned away two Christmas loads because we had no night drivers."),
         ("Nadia Ferrol", "So we agreed to offer a two thousand pound joining bonus for night drivers."),
         ("Ines Calloway", "I will draft the advert by Friday.")] + _chat(4, st, 10))
    turns = [("Interviewer", "How do you find working with Orrinsby?"),
             ("Sofie Aldane", "The drivers are excellent, but the invoices are wrong roughly one month in four."),
             ("Interviewer", "Would you consider moving your volume elsewhere?"),
             ("Sofie Aldane", "We priced Brackendale Transport last spring. They could not cover the Lincolnshire night runs."),
             ("Interviewer", "What would make you leave?"),
             ("Sofie Aldane", "A second rejected load in the same month would be enough to start a tender.")]
    srt = "".join(f"{i}\n{_clock(i * 9, ',')} --> {_clock(i * 9 + 7, ',')}\n{w}: {s}\n\n" for i, (w, s) in enumerate(turns, 1))
    o.put("Customer interview Harbrook Meats.srt", srt, "\n".join(f"{w}: {s}" for w, s in turns))
    txt = [("Tobias Wren", "0:04", "The pension trustees met yesterday about the deficit."),
           ("Øyvind Brekke", "0:19", "As your actuary I would suggest paying it down over seven years."),
           ("Tobias Wren", "0:41", "The trustees want five years."),
           ("Øyvind Brekke", "0:55", "Five years means about eight hundred thousand pounds a year.")]
    o.put("Pension call.txt", "Project Teasel pension call\n3 December 2025\n\n" + "".join(f"{w}  {t}\n{s}\n\n" for w, t, s in txt),
          "\n".join(f"{w}: {s}" for w, t, s in txt))


def foreign(o: Out) -> None:
    body = ("Aktennotiz vom 21. November 2025\n\nBetreff: Kühlaggregate der Firma Nordhagen Kältetechnik\n\n"
            "Die Firma Nordhagen Kältetechnik hat die Lieferzeit für die neuen Verdichter auf sechzehn Wochen erhöht.\n"
            "Der Preis je Verdichter beträgt 48.500 Euro ohne Montage.\n"
            "Die Gewährleistung läuft zwei Jahre ab Inbetriebnahme.\n")
    o.plain("Aktennotiz Kühlaggregate.txt", body)


# ── monthly reports: near-identical files, the usual thing that drowns a search ───────────
MONTHS = ["January", "February", "March", "April", "May", "June", "July", "August", "September", "October",
          "November", "December"]
MONTHLY = {  # month: (on time %, loads, note)
    1: (93.1, 16420, "Snow closed the A180 for two days."), 2: (94.0, 15210, "The Skellan contract ended this month."),
    3: (95.2, 16980, "Two new tail lift trailers arrived from Brayholt Leasing."), 4: (94.8, 16310, "Easter volumes were above forecast."),
    5: (95.6, 17050, "A compressor failed at Hull and was replaced by Coldwright Services."), 6: (93.9, 17400, "Heat caused more temperature alarms than usual."),
    7: (92.7, 17810, "Driver holidays were covered by agency staff."), 8: (94.4, 17220, "A trial of electric yard shunters started at Grimsby."),
    9: (96.0, 17630, "The Immingham cross dock opened."), 10: (96.3, 18240, "Ollerby Pharma added a Scottish route."),
    11: (95.1, 18870, "The comms room leak disrupted booking for a morning."), 12: (92.4, 19930, "Peak season; agency costs were GBP 212,000."),
}


def monthly(o: Out) -> None:
    for m, (otd, loads, note) in MONTHLY.items():
        o.plain(f"Operations report 2025-{m:02d}.md",
                f"# Operations report, {MONTHS[m - 1]} 2025\n\nOn time delivery: {otd}%\nLoads delivered: {loads}\n\n{note}\n\n"
                + " ".join(boiler(900 + m, 6)) + "\n")


def filler(o: Out, size: int) -> None:
    """`size` extra files of routine, unrelated office text, for speed at scale."""
    r = random.Random(SEED + 77)
    who = ["Gwen", "Idris", "Sana", "Pavel", "Lotte", "Mirek", "Noor", "Ewan"]
    topic = ["canteen rota", "car park resurfacing", "uniform order", "visitor badges", "stationery", "first aid kits",
             "meeting room booking", "recycling bins", "staff photographs", "vending machine"]
    for i in range(size):
        t = r.choice(topic)
        lines = [f"{r.choice(who)} raised the {t} on item {j}; {r.choice(who)} will follow up in week {r.randint(1, 52)}."
                 for j in range(1, r.randint(6, 14))]
        o.plain(f"filler {i:05d} {t}.md", f"# Note {i}: {t}\n\n" + "\n".join(lines) + "\n\n" + " ".join(boiler(2000 + i, 8)) + "\n")


def build(dest: str, size: int = 0, only: set | None = None) -> dict:
    """Write the project into `dest`. `only` keeps just those file names (the tiny test run)."""
    o = Out(dest)
    for make in (pdfs, words, excels, decks, tables_text, mails, markdown, pages, calls, foreign, monthly):
        make(o)
    if only is not None:
        for name in [n for n in o.text if n not in only]:
            if "/" not in name:
                os.remove(os.path.join(dest, name))
            del o.text[name]
    filler(o, size)
    return o.text
