"""cg282 - a small INVENTED room for the Financials source defect (plant and tree names only).

The company is Tamarack Fieldworks Inc. (route planning software for field crews). The room holds:

  * an information memorandum (PDF) whose text carries a four-row financial summary in running text: years down
    the side, revenue / gross profit / EBITDA (or operating income) across, dollars with spaces, negatives in
    brackets with a minus sign, asterisks for an extended year, "TBD", a forecast row, "*Extension";
  * a short summary document (docx) that repeats the same figures as sentences;
  * a PURCHASED industry report about the market (PDF): a five-year cost-structure table as a share of revenue
    (net sales are 100 in every year) and market-size figures in currency;
  * a few technology documents.

`build(dest)` writes the files to `dest/files/` and the answer key to `dest/answer_key.json` (the shape
`scripts/eval/overview/score.py --room-dir` reads) and returns the key. Deterministic: same bytes every time.
"""
from __future__ import annotations

import io
import json
import os
import zipfile
from typing import Any, Dict, List, Optional

from tests._pdf_synth import make_pdf

CO = "Tamarack Fieldworks Inc."
IM = "Tamarack Fieldworks Information Memorandum.pdf"
SUMMARY = "Tamarack Fieldworks Financial Summary.docx"
REPORT = "Route Planning Software in the US Industry Report.pdf"
TECH = "Tamarack Fieldworks Technology Overview.docx"
APPS = "Tamarack Fieldworks Application Inventory.xlsx"
HOST = "Tamarack Fieldworks Hosting and Security Notes.docx"

# the company's own summary (dollars): year, revenue, gross profit, EBITDA / operating income, what the row is
ROWS = [
    (2024, 412300, 188900, -61500, ""),
    (2025, 538700, 247100, -118200, ""),
    (2026, 601400, 265800, None, "extension"),      # the year is an extension: revenue and gross profit starred, EBITDA TBD
    (2027, 2150000, 1290000, 410000, "forecast"),
]
# the industry's cost structure, % of revenue, 2022 - 2026
SHARES = [
    ("Net sales", [100.0] * 5),
    ("Cost of goods sold", [54.1, 53.8, 53.2, 52.9, 52.4]),
    ("Gross profit", [45.9, 46.2, 46.8, 47.1, 47.6]),
    ("Marketing", [6.2, 6.4, 6.1, 6.3, 6.0]),
    ("Personnel", [21.4, 21.9, 22.3, 22.0, 22.6]),
    ("Net income", [8.3, 8.6, 8.9, 9.1, 9.4]),
]
MARKET = [(2022, 3.1), (2023, 3.4), (2024, 3.7), (2025, 3.9), (2026, 4.2)]


def _usd(v: int) -> str:
    return f"{v:,}"


def _prose(n: int, topic: str) -> List[str]:
    return [f"{topic}: management reviews item {i + 1} each quarter and records the outcome in the shared plan."
            for i in range(n)]


def _lines(items: List[str], top: float = 720, pitch: float = 14) -> List[Any]:
    return [(s, 10, False, 72, top - i * pitch) for i, s in enumerate(items)]


def im_pdf() -> bytes:
    """Four pages: the company, the technology, the summary table in running text (one line each), the closing."""
    p1 = [(f"{CO} - Information Memorandum", 18, True, 72, 740)] + _lines([
        f"{CO} (the Company) makes route planning software for field service crews.",
        "The Company is headquartered in Asheville, North Carolina, and employs 38 people.",
        "Its customers are regional utilities and landscaping groups across the United States.",
    ] + _prose(8, "Operations"), top=710)
    p2 = [("Technology", 14, True, 72, 740)] + _lines(
        ["The platform runs on Postgres and a Python service tier hosted in a public cloud."] + _prose(8, "Technology"), top=715)
    hdr = ["THREE-YEAR FINANCIAL SUMMARY & 2027 FORECAST",
           "Year Revenue Gross Profit EBITDA (or Operating",
           "Income)"]
    body = []
    for y, rev, gp, eb, kind in ROWS:
        star = "*" if kind == "extension" else ""
        ys = f"{y}{star}" + (" Forecast" if kind == "forecast" else "")
        rs = f"$ {_usd(rev)}" if kind != "extension" else f"${_usd(rev)}{star}"
        gs = f"${_usd(gp)}{star}"
        if eb is None:
            es = "TBD"
        elif eb < 0:
            es = f"(-${_usd(-eb)})"
        else:
            es = f"$ {_usd(eb)}"
        body.append(f"{ys} {rs} {gs} {es}")
    body.append("*Extension")
    p3 = [("Financial summary", 14, True, 72, 740)] + _lines(hdr + body + [""] + _prose(6, "Finance"), top=715)
    p4 = [("Process", 14, True, 72, 740)] + _lines(["Indicative offers are due after the management meetings."] + _prose(6, "Process"), top=715)
    return make_pdf([p1, p2, p3, p4])


def report_pdf() -> bytes:
    """A purchased industry report: cost structure as a share of revenue (positioned cells), market size in dollars."""
    xs = [260, 320, 380, 440, 500]
    p1 = [("Route Planning Software in the US - Industry Report", 18, True, 72, 740)] + _lines([
        "This purchased report describes the US market for route planning software and the average cost structure of its companies.",
        "Industry revenue reached $4.2 billion in 2026 and is forecast to grow 4.1 percent a year.",
        "The market was $3.1 billion in 2022, $3.4 billion in 2023, $3.7 billion in 2024 and $3.9 billion in 2025.",
        "Largest segments: utilities $1.4 billion, landscaping $0.9 billion, waste hauling $0.7 billion.",
    ] + _prose(5, "Market"), top=715)
    rows: List[Any] = [("Industry cost structure (% of revenue)", 12, True, 72, 700)]
    y = 680
    rows += [(str(yr), 10, True, x, y) for yr, x in zip(range(2022, 2027), xs)]
    for label, vals in SHARES:
        y -= 16
        rows.append((label, 10, False, 72, y))
        rows += [(f"{v:.1f}", 10, False, x, y) for v, x in zip(vals, xs)]
    p2 = rows + _lines(["Source: industry survey of 214 companies; shares of revenue, averages by year."], top=y - 30)
    mk: List[Any] = [("Market size (US$ billion)", 12, True, 72, 700)]
    y = 680
    for yr, v in MARKET:
        mk.append((str(yr), 10, False, 72, y))
        mk.append((f"${v:.1f} billion", 10, False, 260, y))
        y -= 16
    return make_pdf([p1, p2, mk])


def _docx(title: str, paras: List[str]) -> bytes:
    def p(t: str) -> str:
        t = t.replace("&", "&amp;").replace("<", "&lt;")
        return f"<w:p><w:r><w:t xml:space=\"preserve\">{t}</w:t></w:r></w:p>"
    body = "".join(p(t) for t in [title] + paras)
    doc = ("<?xml version=\"1.0\" encoding=\"UTF-8\" standalone=\"yes\"?>"
           "<w:document xmlns:w=\"http://schemas.openxmlformats.org/wordprocessingml/2006/main\"><w:body>" + body + "</w:body></w:document>")
    ct = ("<?xml version=\"1.0\" encoding=\"UTF-8\"?><Types xmlns=\"http://schemas.openxmlformats.org/package/2006/content-types\">"
          "<Default Extension=\"rels\" ContentType=\"application/vnd.openxmlformats-package.relationships+xml\"/>"
          "<Default Extension=\"xml\" ContentType=\"application/xml\"/>"
          "<Override PartName=\"/word/document.xml\" ContentType=\"application/vnd.openxmlformats-officedocument.wordprocessingml.document.main+xml\"/></Types>")
    rels = ("<?xml version=\"1.0\" encoding=\"UTF-8\"?><Relationships xmlns=\"http://schemas.openxmlformats.org/package/2006/relationships\">"
            "<Relationship Id=\"rId1\" Type=\"http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument\" Target=\"word/document.xml\"/></Relationships>")
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
        for n, d in (("[Content_Types].xml", ct), ("_rels/.rels", rels), ("word/document.xml", doc)):
            zi = zipfile.ZipInfo(n, (2020, 1, 1, 0, 0, 0))
            z.writestr(zi, d)
    return buf.getvalue()


def summary_docx() -> bytes:
    paras = []
    for y, rev, gp, eb, kind in ROWS:
        tag = " (forecast)" if kind == "forecast" else (" (extension year)" if kind == "extension" else "")
        if eb is None:
            e = "EBITDA/operating income to be determined"
        elif eb < 0:
            e = f"EBITDA/operating income -${_usd(-eb)}"
        else:
            e = f"EBITDA/operating income ${_usd(eb)}"
        paras.append(f"{y}{tag}: Revenue ${_usd(rev)}; gross profit ${_usd(gp)}; {e}.")
    return _docx(f"{CO} - financial summary", [f"{CO} summarises its results for the information memorandum."] + paras)


def tech_docx() -> bytes:
    return _docx(f"{CO} - technology overview", [
        f"{CO} runs its route planning engine on a Python service tier with a Postgres database.",
        "The handheld tool for crews is written in Kotlin and Swift and talks to the service tier over HTTPS."] + _prose(6, "Engineering"))


def host_docx() -> bytes:
    return _docx(f"{CO} - hosting and security notes", [
        "All production services run in one public cloud region with a nightly backup to a second region.",
        "Access to production needs two-factor sign-in; access reviews happen every quarter."] + _prose(6, "Security"))


def apps_xlsx() -> bytes:
    import openpyxl
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "Applications"
    ws.append(["Application", "Purpose", "Hosting", "Owner"])
    for r in (["Route engine", "plans daily routes", "public cloud", "Engineering"],
              ["Crew app", "handheld tool for crews", "app stores", "Engineering"],
              ["Billing portal", "invoices customers", "public cloud", "Finance"]):
        ws.append(r)
    buf = io.BytesIO()
    wb.save(buf)
    return _norm_zip(buf.getvalue())


def _norm_zip(data: bytes) -> bytes:
    src = zipfile.ZipFile(io.BytesIO(data))
    out = io.BytesIO()
    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as z:
        for n in sorted(src.namelist()):
            z.writestr(zipfile.ZipInfo(n, (2020, 1, 1, 0, 0, 0)), src.read(n))
    return out.getvalue()


def key() -> Dict[str, Any]:
    facts: List[Dict[str, Any]] = [
        {"id": "deal.company_name", "kind": "deal", "qid": "company_name", "value": CO, "aliases": ["Tamarack Fieldworks", "Tamarack"]},
        {"id": "deal.headquarters", "kind": "deal", "qid": "headquarters", "value": "Asheville, North Carolina", "aliases": ["Asheville"]},
    ]
    # the company's own statement: revenue, gross profit and EBITDA for the three stated years and the forecast; the
    # extension year's EBITDA is "TBD" (not stated): the key has no fact for it, so a shown number there is wrong
    for y, rev, gp, eb, kind in ROWS:
        for line, label, v in (("net_sales", "Revenue", rev), ("gross_profit", "Gross Profit", gp), ("ebitda", "EBITDA (or Operating Income)", eb)):
            if v is None:                       # "TBD": the page must say not stated, never a number
                facts.append({"id": f"pnl.{line}.{y}", "kind": "pnl", "line": line, "label": label, "period": str(y), "year": y,
                              "value": None, "unit": "USD", "not_stated": True})
                continue
            facts.append({"id": f"pnl.{line}.{y}", "kind": "pnl", "line": line, "label": label, "period": str(y), "year": y,
                          "value": float(v), "unit": "USD"})
    return {
        "version": 2, "seed": 0, "years": ["2024", "2025", "2026", "2027"],
        "company": {"name": CO, "aliases": ["Tamarack Fieldworks", "Tamarack"], "other": "", "others": []},
        "docs": {"call": "none.vtt", "agenda": "none.docx", "not_calls": [], "older": []},
        "files": {IM: {"role": "cim", "about": "subject"}, SUMMARY: {"role": None, "about": "subject", "scenario": True},
                  TECH: {"role": None, "about": "subject", "scenario": True}, HOST: {"role": None, "about": "subject", "scenario": True},
                  APPS: {"role": None, "about": "subject", "scenario": True}, REPORT: {"role": None, "about": "market"}},
        "facts": facts,
        "reads": [
            {"fact": "deal.company_name", "file": IM, "qid": "company_name", "needle": f"{CO} (the Company) makes route planning",
             "ans": {"value": CO}},
            {"fact": "deal.headquarters", "file": IM, "qid": "headquarters", "needle": "headquartered in Asheville, North Carolina",
             "ans": {"value": "Asheville, North Carolina"}},
        ],
        "injections": [], "traps": ["a purchased industry report's cost structure (net sales 100 in every year) beside the company's own summary table"],
        "must_not": [
            {"id": f"mn.share.{ln}.{yr}", "type": "figure", "section": "pnl", "line": ln, "year": yr, "value": v * 1e-6,
             "why": "the industry's share of revenue is not the company's figure"}
            for ln, vals in (("cogs", SHARES[1][1]), ("marketing", SHARES[3][1]), ("personnel", SHARES[4][1]), ("net_income", SHARES[5][1]))
            for yr, v in zip(range(2022, 2027), vals)],
    }


def build(dest: Optional[str] = None) -> Dict[str, Any]:
    k = key()
    if dest:
        files = os.path.join(dest, "files")
        os.makedirs(files, exist_ok=True)
        for n, data in ((IM, im_pdf()), (SUMMARY, summary_docx()), (REPORT, report_pdf()), (TECH, tech_docx()),
                        (HOST, host_docx()), (APPS, apps_xlsx())):
            with open(os.path.join(files, n), "wb") as fh:
                fh.write(data)
        with open(os.path.join(dest, "answer_key.json"), "w", encoding="utf-8") as fh:
            json.dump(k, fh, ensure_ascii=False, indent=1)
    return k
