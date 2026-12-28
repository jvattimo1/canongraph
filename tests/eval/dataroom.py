"""A FICTIONAL private-equity diligence data room, generated (CG 3.0, cg30/sheets).

Every company, product, person and number here is INVENTED (seeded, deterministic). It mirrors the
shape of a real data room's finance folder — the shapes that broke CanonGraph on real workbooks:

  Management Accounts FY26.xlsx   many tabs: a cover, a contents list, a P&L by division (a fiscal
                                  year heading over twelve month DATES, division sections, total
                                  rows), an OPEX tab (function sections + subtotals + a grand
                                  total), revenue by product with an R&D allocation block SIDE BY
                                  SIDE, a balance sheet, a hidden calc sheet, and twelve monthly
                                  trial-balance tabs (per-entity numeric blocks behind spacer
                                  columns) — the "60-tab trial balance" in miniature
  Business Plan Model v7.xlsx     scenario inputs, and a COST SAVINGS tab: title rows, a blank
                                  row under the header, phase sections, subtotal rows, a grand
                                  total after blank rows, and a status summary block beside it.
                                  Its <definedNames> are deliberately BROKEN (a print-titles entry
                                  of #N/A — the failure measured on real management accounts)
  ARR Cube May-26.xlsx            ARR by customer x product x month (long form), and a pivot
  Employee Census Jun-26.xlsx     department, team, location, base salary, currency
  Contractor List.xlsm            agency contractors (a macro-enabled workbook name)
  Data Costs Review.pptx          a deck whose slide holds the data-costs table
  Board Pack Q4 FY26.pdf          KPI prose

`build(dest)` writes the files and returns the TRUTH every gold answer is computed from.
"""
from __future__ import annotations

import datetime as dt
import io
import os
import random
import zipfile
from typing import Any, Dict, List

COMPANY = "Halvard Maritime Analytics"
PRODUCTS = [("Tidewatch", "Maritime Data"), ("PortSense", "Maritime Data"),
            ("CargoLens", "Maritime Data"), ("FleetPulse", "Risk & Compliance"),
            ("ComplianceDesk", "Risk & Compliance")]
DIVISIONS = ["Maritime Data", "Risk & Compliance"]
DEPARTMENTS = ["Engineering", "Product", "Data Operations", "Sales", "Marketing",
               "Customer Success", "Finance", "People"]
FUNCTIONS = ["Technology", "Sales & Marketing", "General & Administrative", "Data Acquisition"]
MONTHS = [dt.date(2025, 4, 30), dt.date(2025, 5, 31), dt.date(2025, 6, 30), dt.date(2025, 7, 31),
          dt.date(2025, 8, 31), dt.date(2025, 9, 30), dt.date(2025, 10, 31),
          dt.date(2025, 11, 30), dt.date(2025, 12, 31), dt.date(2026, 1, 31),
          dt.date(2026, 2, 28), dt.date(2026, 3, 31)]
CUBE_MONTHS = [dt.date(2025, 12, 31), dt.date(2026, 1, 31), dt.date(2026, 2, 28),
               dt.date(2026, 3, 31), dt.date(2026, 4, 30), dt.date(2026, 5, 31)]
_FIRST = ["Arlo", "Brin", "Cael", "Dova", "Elske", "Fenn", "Garro", "Hesta", "Iver", "Jessa",
          "Kell", "Liora", "Marek", "Nessa", "Orrin", "Pella", "Quill", "Rhosyn", "Soren", "Tamsin"]
_LAST = ["Ashgrove", "Brackwater", "Coldharbour", "Dunmere", "Eastholt", "Fallowmere",
         "Greywick", "Hollins", "Ironvale", "Juniper", "Kestrel", "Larchmont", "Mossley",
         "Northcote", "Oakhurst", "Pendry"]
_CUSTOMER_A = ["Blue", "North", "Harbor", "Anchor", "Gull", "Keel", "Tide", "Coral", "Drift",
               "Ember", "Fjord", "Gale"]
_CUSTOMER_B = ["Line", "Shipping", "Tankers", "Bulk", "Ferries", "Logistics", "Marine",
               "Carriers", "Navigation", "Freight"]
SUPPLIERS = [("Sextant Data Co", "AIS positions"), ("Meridian Registry", "Vessel registry"),
             ("Brightwater Weather", "Weather"), ("Portolan Feeds", "Port calls"),
             ("Ledgerline Sanctions", "Sanctions lists"), ("Seaward Imagery", "Satellite imagery")]


def _money(rng, lo, hi, step=100):
    return float(rng.randrange(lo // step, hi // step) * step)


def _save(wb) -> bytes:
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


def break_defined_names(data: bytes) -> bytes:
    """Write a malformed print-titles defined name (value #N/A) into xl/workbook.xml — the entry
    that makes openpyxl refuse the whole workbook ("could not assign names")."""
    bad = (b'<definedNames><definedName name="_xlnm.Print_Titles" localSheetId="0">#N/A'
           b'</definedName><definedName name="Plan_Total">#REF!</definedName></definedNames>')
    zin = zipfile.ZipFile(io.BytesIO(data))
    out = io.BytesIO()
    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as z:
        for it in zin.infolist():
            body = zin.read(it.filename)
            if it.filename == "xl/workbook.xml":
                if b"<definedNames" in body:
                    import re
                    body = re.sub(rb"<definedNames>.*?</definedNames>|<definedNames/>", b"", body,
                                  flags=re.S)
                body = body.replace(b"</sheets>", b"</sheets>" + bad)
            z.writestr(it, body)
    return out.getvalue()


# ── the workbooks ─────────────────────────────────────────────────────────────────────────────

def management_accounts(rng, truth) -> bytes:
    from openpyxl import Workbook
    wb = Workbook()
    ws = wb.active
    ws.title = "Cover"
    ws["B2"] = f"{COMPANY} — Management Accounts"
    ws["B3"] = "Financial year ending 31 March 2026"
    ws["B5"] = "Prepared by the Finance team. Unaudited."
    ct = wb.create_sheet("Contents")
    ct.append(["Tab", "Description"])
    for tab, desc in [("P&L by Division", "Monthly P&L by division"),
                      ("OPEX", "Operating expenses by function"),
                      ("Revenue by Product", "Annual revenue and R&D allocation by product"),
                      ("Balance Sheet", "Consolidated balance sheet")]:
        ct.append([tab, desc])

    # P&L by division: a fiscal-year heading over month DATES, a units row, division sections
    pl = wb.create_sheet("P&L by Division")
    pl["A1"] = f"{COMPANY} — P&L by division"
    pl["A2"] = "USD"
    pl.cell(row=4, column=3, value="FY26")
    for j, m in enumerate(MONTHS):
        c = pl.cell(row=5, column=3 + j, value=dt.datetime(m.year, m.month, m.day))
        c.number_format = "mmm-yy"
    pl.cell(row=5, column=15, value="FY26 Total")
    r = 7
    rev_by_div = {}
    for div in DIVISIONS:
        pl.cell(row=r, column=1, value=div)
        r += 1
        lines = {}
        base = 900_000 if div == "Maritime Data" else 520_000
        rev = [round(base * (1 + 0.012 * j) + rng.randrange(-20000, 20000), 2) for j in range(12)]
        cogs = [round(-v * (0.31 + rng.random() * 0.02), 2) for v in rev]
        lines["Revenue"] = rev
        lines["Cost of sales"] = cogs
        lines["Gross margin"] = [round(a + b, 2) for a, b in zip(rev, cogs)]
        for name in ("Revenue", "Cost of sales"):
            pl.cell(row=r, column=2, value=name)
            for j, v in enumerate(lines[name]):
                pl.cell(row=r, column=3 + j, value=v).number_format = "#,##0"
            pl.cell(row=r, column=15, value=round(sum(lines[name]), 2)).number_format = "#,##0"
            r += 1
        pl.cell(row=r, column=2, value=f"Total gross margin — {div}")
        for j, v in enumerate(lines["Gross margin"]):
            pl.cell(row=r, column=3 + j, value=v).number_format = "#,##0"
        pl.cell(row=r, column=15, value=round(sum(lines["Gross margin"]), 2))
        r += 2
        rev_by_div[div] = round(sum(rev), 2)
    truth["fy26_revenue_by_division"] = rev_by_div

    # OPEX by function: sections, subtotals, a grand total after blank rows
    ox = wb.create_sheet("OPEX")
    ox["A1"] = "Operating expenses by function — FY26 (USD)"
    ox.append([])
    ox.append(["Function", "Cost line", "FY26 Budget", "FY26 Actual", "Variance"])
    lines_by_fn = {
        "Technology": ["Cloud hosting", "Software licences", "Engineering salaries"],
        "Sales & Marketing": ["Sales salaries", "Events", "Digital marketing"],
        "General & Administrative": ["Finance salaries", "Rent", "Legal & professional"],
        "Data Acquisition": ["Data licences", "Data engineering"],
    }
    opex_actual = {}
    grand_b = grand_a = 0.0
    for fn, cost_lines in lines_by_fn.items():
        ox.append([fn])
        tb = ta = 0.0
        for cl in cost_lines:
            b = _money(rng, 150_000, 1_400_000)
            a = round(b * (0.9 + rng.random() * 0.2), 2)
            ox.append([None, cl, b, a, round(a - b, 2)])
            tb += b
            ta += a
        ox.append([f"Total {fn}", None, tb, round(ta, 2), round(ta - tb, 2)])
        ox.append([])
        opex_actual[fn] = round(ta, 2)
        grand_b += tb
        grand_a += ta
    ox.append([])
    ox.append(["Total operating expenses", None, grand_b, round(grand_a, 2),
               round(grand_a - grand_b, 2)])
    truth["opex_by_function_actual"] = opex_actual
    truth["opex_total_actual"] = round(grand_a, 2)

    # Revenue by product, with an R&D allocation block beside it (its own label column)
    rp = wb.create_sheet("Revenue by Product")
    rp["A1"] = "Revenue by product (USD)"
    rp["G1"] = "R&D allocation by product — FY26"
    rp.append([])
    hdr = ["Product", "Business unit", "FY24", "FY25", "FY26"]
    for j, h in enumerate(hdr):
        rp.cell(row=3, column=1 + j, value=h)
    for j, h in enumerate(["Product", "R&D allocation %", "R&D cost"]):
        rp.cell(row=3, column=7 + j, value=h)
    rev_fy26 = {}
    rd = {}
    total_rd = 2_400_000.0
    shares = [0.34, 0.22, 0.18, 0.16, 0.10]
    for i, ((p, bu), sh) in enumerate(zip(PRODUCTS, shares)):
        fy24 = _money(rng, 900_000, 3_000_000)
        fy25 = round(fy24 * (1.05 + rng.random() * 0.15), 2)
        fy26 = round(fy25 * (1.04 + rng.random() * 0.12), 2)
        for j, v in enumerate([p, bu, fy24, fy25, fy26]):
            rp.cell(row=4 + i, column=1 + j, value=v)
        rp.cell(row=4 + i, column=7, value=p)
        c = rp.cell(row=4 + i, column=8, value=sh)
        c.number_format = "0%"
        rp.cell(row=4 + i, column=9, value=round(total_rd * sh, 2)).number_format = '"$"#,##0'
        rev_fy26[p] = fy26
        rd[p] = round(total_rd * sh, 2)
    rp.cell(row=9, column=1, value="Total")
    rp.cell(row=9, column=5, value=round(sum(rev_fy26.values()), 2))
    rp.cell(row=9, column=7, value="Total")
    rp.cell(row=9, column=9, value=round(sum(rd.values()), 2))
    truth["fy26_revenue_by_product"] = rev_fy26
    truth["rd_by_product"] = rd

    bs = wb.create_sheet("Balance Sheet")
    bs.append(["Balance sheet at 31 March 2026 (USD)"])
    bs.append([])
    bs.append(["Line", "31-Mar-25", "31-Mar-26"])
    for line in ["Cash", "Trade receivables", "Intangible assets", "Trade payables",
                 "Deferred revenue", "Borrowings"]:
        bs.append([line, _money(rng, 500_000, 9_000_000), _money(rng, 500_000, 9_000_000)])

    calc = wb.create_sheet("Calc")
    calc.sheet_state = "hidden"
    calc.append(["Assumption", "Value"])
    calc.append(["FX GBP/USD", 1.27])
    calc.append(["FX EUR/USD", 1.08])

    # twelve monthly trial-balance tabs: accounts x per-entity numeric blocks, spacer columns
    entities = ["HMA UK", "HMA US", "HMA Nordics"]
    for m in MONTHS:
        tb = wb.create_sheet(f"TB {m.strftime('%b-%y')}")
        for k, e in enumerate(entities):
            tb.cell(row=1, column=3 + k * 5, value=e)
            for j, h in enumerate(["TB", "Recharges", "Allocations", "Closing TB"]):
                tb.cell(row=2, column=3 + k * 5 + j, value=h)
        for a in range(80):
            tb.cell(row=3 + a, column=1, value=4000 + a * 10)
            tb.cell(row=3 + a, column=2, value=f"Account {4000 + a * 10}")
            for k in range(len(entities)):
                v = _money(rng, 1_000, 400_000)
                rc = _money(rng, 0, 20_000)
                tb.cell(row=3 + a, column=3 + k * 5, value=v)
                tb.cell(row=3 + a, column=4 + k * 5, value=rc)
                tb.cell(row=3 + a, column=5 + k * 5, value=0)
                tb.cell(row=3 + a, column=6 + k * 5, value=v + rc)
    truth["management_accounts_tabs"] = len(wb.sheetnames)
    return _save(wb)


def business_plan(rng, truth) -> bytes:
    from openpyxl import Workbook
    wb = Workbook()
    si = wb.active
    si.title = "Scenario Inputs"
    si.append(["Scenario inputs — FY27-FY29 plan"])
    si.append([])
    si.append(["Scenario", "Revenue growth %", "Gross churn %", "Price uplift %",
               "Hiring freeze"])
    scen = {"Base": (0.14, 0.07, 0.03, "No"), "Upside": (0.21, 0.05, 0.05, "No"),
            "Downside": (0.06, 0.11, 0.0, "Yes")}
    for k, (g, c, p, h) in scen.items():
        si.append([k, g, c, p, h])
        for col in (2, 3, 4):
            si.cell(row=si.max_row, column=col).number_format = "0.0%"
    truth["base_revenue_growth_pct"] = 14.0

    cs = wb.create_sheet("COST SAVINGS")
    cs["A1"] = f"{COMPANY} — cost savings programme"
    hdr = ["ID", "Action", "Function", "Phase", "Owner role", "Headcount reduction", "Status",
           "Annual saving ($)", "Run-rate ($/month)"]
    for j, h in enumerate(hdr):
        cs.cell(row=3, column=1 + j, value=h)
    actions = {
        "Phase 1 — Quick wins": [("Consolidate cloud accounts", "Technology"),
                                 ("Renegotiate data licences", "Data Acquisition"),
                                 ("Cancel unused software seats", "Technology"),
                                 ("Reduce events budget", "Sales & Marketing")],
        "Phase 2 — Structural": [("Merge regional sales teams", "Sales & Marketing"),
                                 ("Offshore data operations", "Data Acquisition"),
                                 ("Single finance shared service", "General & Administrative"),
                                 ("Sublet second office floor", "General & Administrative")],
        "Phase 3 — Platform": [("Retire legacy ingestion stack", "Technology"),
                               ("Automate customer onboarding", "Technology"),
                               ("Replace weather data supplier", "Data Acquisition")],
    }
    statuses = ["Committed", "Committed", "Pending", "In progress", "Identified"]
    r = 5
    n = 0
    savings: List[Dict[str, Any]] = []
    for phase, acts in actions.items():
        cs.cell(row=r, column=1, value=phase)
        r += 1
        p_hc = p_sav = p_rr = 0
        for act, fn in acts:
            n += 1
            st = statuses[(n * 3) % len(statuses)]
            hc = rng.choice([0, 0, 1, 2, 3])
            sav = _money(rng, 40_000, 420_000, 1000)
            rr = round(sav / 12, 2)
            row = [f"CS-{n:02d}", act, fn, phase.split(" — ")[0], "Function lead", hc, st, sav, rr]
            for j, v in enumerate(row):
                c = cs.cell(row=r, column=1 + j, value=v)
                if j in (7, 8):
                    c.number_format = '"$"#,##0'
            savings.append({"id": row[0], "action": act, "function": fn,
                            "phase": row[3], "headcount": hc, "status": st, "annual": sav,
                            "run_rate": rr})
            p_hc += hc
            p_sav += sav
            p_rr += rr
            r += 1
        # an unlabelled subtotal row after a blank row (the shape measured on a real summary)
        r += 1
        cs.cell(row=r, column=6, value=p_hc)
        cs.cell(row=r, column=8, value=p_sav)
        cs.cell(row=r, column=9, value=round(p_rr, 2))
        r += 2
    r += 2
    cs.cell(row=r, column=2, value="Total programme")
    cs.cell(row=r, column=6, value=sum(s["headcount"] for s in savings))
    cs.cell(row=r, column=8, value=sum(s["annual"] for s in savings))
    cs.cell(row=r, column=9, value=round(sum(s["run_rate"] for s in savings), 2))
    # a status summary SIDE BY SIDE (column K onwards, its own label column)
    cs.cell(row=3, column=11, value="Status")
    cs.cell(row=3, column=12, value="Actions")
    cs.cell(row=3, column=13, value="Annual saving ($)")
    for i, st in enumerate(["Committed", "In progress", "Pending", "Identified"]):
        sel = [s for s in savings if s["status"] == st]
        cs.cell(row=4 + i, column=11, value=st)
        cs.cell(row=4 + i, column=12, value=len(sel))
        cs.cell(row=4 + i, column=13, value=sum(s["annual"] for s in sel))
    truth["savings"] = savings
    return break_defined_names(_save(wb))


def arr_cube(rng, truth) -> bytes:
    from openpyxl import Workbook
    wb = Workbook()
    ws = wb.active
    ws.title = "Cube"
    ws["A1"] = "ARR cube — monthly, by customer and product (USD)"
    ws.append([])
    ws.append(["Customer", "Product", "Business unit", "Region", "Month", "ARR ($)"])
    customers = sorted({f"{rng.choice(_CUSTOMER_A)} {rng.choice(_CUSTOMER_B)}"
                        for _ in range(80)})[:40]
    rows = []
    for cu in customers:
        prods = rng.sample(PRODUCTS, rng.randint(1, 3))
        region = rng.choice(["EMEA", "Americas", "APAC"])
        for p, bu in prods:
            base = _money(rng, 8_000, 160_000)
            for k, m in enumerate(CUBE_MONTHS):
                arr = round(base * (1 + 0.01 * k), 2)
                rows.append((cu, p, bu, region, m, arr))
    for cu, p, bu, region, m, arr in rows:
        ws.append([cu, p, bu, region, dt.datetime(m.year, m.month, m.day), arr])
        ws.cell(row=ws.max_row, column=5).number_format = "yyyy-mm-dd"
        ws.cell(row=ws.max_row, column=6).number_format = '"$"#,##0'
    may = [x for x in rows if x[4] == CUBE_MONTHS[-1]]
    by_p: Dict[str, float] = {}
    by_bu: Dict[str, float] = {}
    by_cu: Dict[str, float] = {}
    for cu, p, bu, _r, _m, arr in may:
        by_p[p] = round(by_p.get(p, 0) + arr, 2)
        by_bu[bu] = round(by_bu.get(bu, 0) + arr, 2)
        by_cu[cu] = round(by_cu.get(cu, 0) + arr, 2)
    truth["arr_may26_by_product"] = by_p
    truth["arr_may26_by_bu"] = by_bu
    truth["arr_may26_total"] = round(sum(by_p.values()), 2)
    truth["arr_may26_top_customer"] = max(by_cu.items(), key=lambda x: x[1])
    pv = wb.create_sheet("Pivot")
    pv["A1"] = "ARR by product — trailing six months"
    pv.cell(row=3, column=2, value="FY26 Q4")
    pv.cell(row=3, column=5, value="FY27 Q1")
    pv.cell(row=4, column=1, value="Product")
    for j, m in enumerate(CUBE_MONTHS):
        pv.cell(row=4, column=2 + j, value=dt.datetime(m.year, m.month, m.day))
    for i, (p, _bu) in enumerate(PRODUCTS):
        pv.cell(row=5 + i, column=1, value=p)
        for j, m in enumerate(CUBE_MONTHS):
            pv.cell(row=5 + i, column=2 + j,
                    value=round(sum(x[5] for x in rows if x[1] == p and x[4] == m), 2))
    nt = wb.create_sheet("Notes")
    nt["A1"] = "ARR is annualised contracted recurring revenue at month end."
    return _save(wb)


def census(rng, truth) -> bytes:
    from openpyxl import Workbook
    wb = Workbook()
    ws = wb.active
    ws.title = "Census"
    ws.append(["Employee ID", "Name", "Department", "Team", "Location", "Base salary",
               "Currency", "FTE", "Start date"])
    sizes = {"Engineering": 34, "Product": 9, "Data Operations": 18, "Sales": 16,
             "Marketing": 7, "Customer Success": 12, "Finance": 6, "People": 4}
    loc_cur = [("London", "GBP"), ("Boston", "USD"), ("Oslo", "EUR")]
    hc: Dict[str, int] = {}
    pay: Dict[str, float] = {}
    n = 0
    for dep, k in sizes.items():
        for i in range(k):
            n += 1
            loc, cur = loc_cur[(n + i) % 3]
            sal = _money(rng, 42_000, 165_000, 500)
            ws.append([f"E{1000 + n}", f"{rng.choice(_FIRST)} {rng.choice(_LAST)}", dep,
                       f"{dep} {1 + i % 3}", loc, sal, cur, 1.0,
                       dt.datetime(2019 + n % 7, 1 + n % 12, 1)])
            hc[dep] = hc.get(dep, 0) + 1
            pay[f"{dep}|{cur}"] = pay.get(f"{dep}|{cur}", 0) + sal
    truth["headcount_by_department"] = hc
    truth["payroll_by_department_currency"] = pay
    truth["headcount_total"] = n
    return _save(wb)


def contractors(rng, truth) -> bytes:
    from openpyxl import Workbook
    wb = Workbook()
    ws = wb.active
    ws.title = "Contractors"
    ws.append(["Contractor ID", "Agency", "Department", "Role", "Day rate", "Currency",
               "Start", "End", "Status"])
    active: Dict[str, int] = {}
    for i in range(22):
        dep = rng.choice(["Engineering", "Data Operations", "Product", "Finance"])
        st = "Active" if i % 4 else "Ended"
        ws.append([f"C-{200 + i}", rng.choice(["Tidecrest Talent", "Northbank Interim",
                                                 "Lanternfish Partners"]), dep,
                   rng.choice(["Data engineer", "QA analyst", "Interim controller",
                               "Product designer"]),
                   float(rng.randrange(450, 950, 25)), "GBP",
                   dt.datetime(2025, 1 + i % 12, 1), dt.datetime(2026, 1 + i % 12, 28), st])
        if st == "Active":
            active[dep] = active.get(dep, 0) + 1
    truth["active_contractors_by_department"] = active
    return _save(wb)


def data_costs_deck(rng, truth) -> bytes:
    from pptx import Presentation
    from pptx.util import Inches
    prs = Presentation()
    s1 = prs.slides.add_slide(prs.slide_layouts[5])
    s1.shapes.title.text = "Data costs review — FY26"
    s2 = prs.slides.add_slide(prs.slide_layouts[5])
    s2.shapes.title.text = "Third-party data suppliers"
    rows = []
    for sup, kind in SUPPLIERS:
        rows.append((sup, kind, _money(rng, 60_000, 900_000, 1000)))
    tbl = s2.shapes.add_table(len(rows) + 1, 4, Inches(0.5), Inches(1.5), Inches(9),
                              Inches(3)).table
    for j, h in enumerate(["Supplier", "Data type", "Annual cost ($)", "Contract end"]):
        tbl.cell(0, j).text = h
    for i, (sup, kind, cost) in enumerate(rows, start=1):
        tbl.cell(i, 0).text = sup
        tbl.cell(i, 1).text = kind
        tbl.cell(i, 2).text = f"${int(cost):,}"
        tbl.cell(i, 3).text = f"2027-0{1 + i % 9}-30"
    truth["data_costs"] = {s: c for s, _k, c in rows}
    buf = io.BytesIO()
    prs.save(buf)
    return buf.getvalue()


def board_pack_pdf(truth) -> bytes:
    lines = [f"{COMPANY} - Board pack, Q4 FY26",
             "KPI summary",
             f"ARR at 31 May 2026 was ${truth['arr_may26_total']:,.0f}.",
             "Net revenue retention for the year was 108%.",
             f"Group headcount at the end of June 2026 was {truth['headcount_total']}.",
             "Gross margin improved to 68% on lower cloud hosting costs.",
             "The cost savings programme is tracked in the business plan model."]
    truth["board_nrr"] = "108%"
    return _pdf(lines)


def _pdf(lines: List[str]) -> bytes:
    """A minimal one-page PDF with a real text layer (Helvetica)."""
    def esc(s):
        return s.replace("\\", "\\\\").replace("(", "\\(").replace(")", "\\)")
    content = "BT /F1 12 Tf 72 740 Td 16 TL\n" + "".join(f"({esc(x)}) Tj T*\n" for x in lines) \
        + "ET\n"
    objs = ["<< /Type /Catalog /Pages 2 0 R >>",
            "<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
            "<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] /Resources << /Font << /F1 4 "
            "0 R >> >> /Contents 5 0 R >>",
            "<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>",
            f"<< /Length {len(content.encode('latin-1'))} >>\nstream\n{content}endstream"]
    out = io.BytesIO()
    out.write(b"%PDF-1.4\n")
    offs = []
    for i, o in enumerate(objs, start=1):
        offs.append(out.tell())
        out.write(f"{i} 0 obj\n{o}\nendobj\n".encode("latin-1"))
    xref = out.tell()
    out.write(f"xref\n0 {len(objs) + 1}\n0000000000 65535 f \n".encode())
    for o in offs:
        out.write(f"{o:010d} 00000 n \n".encode())
    out.write(f"trailer\n<< /Size {len(objs) + 1} /Root 1 0 R >>\nstartxref\n{xref}\n%%EOF\n"
              .encode())
    return out.getvalue()


FILES = {
    "mgmt": "Halvard - Management Accounts FY26.xlsx",
    "plan": "Halvard - Business Plan Model v7.xlsx",
    "cube": "Halvard - ARR Cube May-26.xlsx",
    "census": "Halvard - Employee Census Jun-26.xlsx",
    "contractors": "Halvard - Contractor List.xlsm",
    "deck": "Halvard - Data Costs Review.pptx",
    "board": "Halvard - Board Pack Q4 FY26.pdf",
}


def build(dest: str, seed: int = 30) -> Dict[str, Any]:
    """Write the data room into `dest`; return the truth (and `files`: key -> file name)."""
    os.makedirs(dest, exist_ok=True)
    rng = random.Random(seed)
    truth: Dict[str, Any] = {"files": dict(FILES)}
    blobs = {"mgmt": management_accounts(rng, truth), "plan": business_plan(rng, truth),
             "cube": arr_cube(rng, truth), "census": census(rng, truth),
             "contractors": contractors(rng, truth), "deck": data_costs_deck(rng, truth)}
    blobs["board"] = board_pack_pdf(truth)
    for k, b in blobs.items():
        with open(os.path.join(dest, FILES[k]), "wb") as fh:
            fh.write(b)
    return truth
