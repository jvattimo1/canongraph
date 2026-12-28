"""Figure test set: fictional financial PDFs with known cells, planted conflicts and decoys.

    python scripts/eval/figset/make.py --out DIR     (needs reportlab on PYTHONPATH; not an app dep)

Every company, number and document here is invented. Each world is one project of six PDFs that
state the same underlying financials in different scales, labels and table layouts. Eight GENUINE
conflicts are planted per world by overriding one document's value; DECOYS are pairs that look like
conflicts and are not (another period, basis, company, segment, or the same number rounded).

Two worlds are DEV and may be looked at while building. Two are HELD-OUT: score them only once,
after the method is frozen, or the score says nothing.

Writes DIR/<split>/<world>/docs/*.pdf and DIR/<split>/<world>/gold.json.
"""
from __future__ import annotations

import argparse
import json
import os
import random
import textwrap
from typing import Any, Dict, List, Optional, Tuple

from reportlab.lib.pagesizes import landscape, letter
from reportlab.pdfgen import canvas

WORLDS = [
    {"split": "dev", "key": "brightwater", "name": "Brightwater Cold Chain, Inc.", "short": "Brightwater",
     "alias": "BCC Holdings", "line": "refrigerated freight", "seed": 8401, "base": 48210,
     "seg": ("Northeast", "Midwest"), "peer": ("Tarnwick Logistics", 61340)},
    {"split": "dev", "key": "fennimore", "name": "Fennimore Dental Supply LLC", "short": "Fennimore",
     "alias": "FDS Group", "line": "dental consumables", "seed": 8402, "base": 132750,
     "seg": ("Clinics", "Distributors"), "peer": ("Morvane Medical", 98120)},
    {"split": "heldout", "key": "halloway", "name": "Halloway Packaging Corp.", "short": "Halloway",
     "alias": "HPC Topco", "line": "corrugated packaging", "seed": 8403, "base": 76480,
     "seg": ("Food", "Industrial"), "peer": ("Pellam Box Company", 54210)},
    {"split": "heldout", "key": "quillon", "name": "Quillon Water Services, Inc.", "short": "Quillon",
     "alias": "QWS Parent", "line": "municipal water services", "seed": 8404, "base": 27940,
     "seg": ("Contracted", "Project"), "peer": ("Ashgrove Utilities", 33870)},
]

PERIODS = ("FY22", "FY23", "FY24", "LTM", "FY25B")
LTM_END = "Mar-25"
# how each document writes a period
PLABEL = {
    "cim": {"FY22": "FY2022", "FY23": "FY2023", "FY24": "FY2024", "LTM": f"LTM {LTM_END}"},
    "qoe": {"FY22": "2022", "FY23": "2023", "FY24": "2024", "LTM": f"LTM {LTM_END}"},
    "lender": {"FY22": "FY22A", "FY23": "FY23A", "FY24": "FY24A", "LTM": f"LTM {LTM_END}", "FY25B": "FY25B"},
    "kpi": {"FY22": "FY22", "FY23": "FY23", "FY24": "FY24", "FY25B": "FY25 Budget"},
    "board": {"FY23": "FY2023", "FY24": "FY2024"},
    "peers": {"FY24": "FY2024"},
}
# how each document names a measure
LABEL = {
    "revenue": {"cim": "Net revenue", "qoe": "Total revenues", "lender": "Revenue", "kpi": "Net sales", "board": "Revenue"},
    "gross_profit": {"cim": "Gross profit", "qoe": "Gross margin dollars", "lender": "Gross profit"},
    "gross_margin": {"cim": "Gross margin %", "qoe": "Gross margin %", "lender": "GM %", "kpi": "Gross margin %"},
    "ebitda": {"cim": "Reported EBITDA", "qoe": "EBITDA, as reported", "lender": "EBITDA (reported)"},
    "adj_ebitda": {"cim": "Adjusted EBITDA", "qoe": "Diligence-adjusted EBITDA", "lender": "Adj. EBITDA", "board": "Adjusted EBITDA"},
    "capex": {"cim": "Capital expenditures", "qoe": "Capex", "lender": "Capex"},
    "cash": {"cim": "Cash and equivalents", "lender": "Cash", "board": "Cash"},
    "customers": {"cim": "Active customers", "kpi": "Customers (ending)"},
    "nrr": {"cim": "Net revenue retention", "kpi": "NRR"},
    "headcount": {"kpi": "FTEs (period end)", "cim": "Headcount"},
    "seg_a": {"kpi": None}, "seg_b": {"kpi": None},
}
# The held-out worlds write measures and periods in words the dev worlds never use, and these were
# fixed before any tuning, so a good held-out score means more than having learned the dev labels.
HELDOUT_LABEL = {
    "revenue": {"cim": "Total net revenue", "qoe": "Net revenues", "lender": "Sales", "kpi": "Turnover", "board": "Net revenue"},
    "gross_profit": {"cim": "Gross income", "qoe": "Gross profit ($)", "lender": "Gross profit"},
    "gross_margin": {"cim": "Gross margin (%)", "qoe": "Gross profit margin", "lender": "GP %", "kpi": "Gross margin (%)"},
    "ebitda": {"cim": "EBITDA", "qoe": "Unadjusted EBITDA", "lender": "EBITDA"},
    "adj_ebitda": {"cim": "Adjusted EBITDA (management)", "qoe": "EBITDA, as adjusted", "lender": "Adj EBITDA", "board": "Adjusted EBITDA"},
    "capex": {"cim": "Capital expenditure", "qoe": "CapEx", "lender": "Capital spend"},
    "cash": {"cim": "Cash & cash equivalents", "lender": "Cash on hand", "board": "Cash"},
    "customers": {"cim": "Number of customers", "kpi": "Customer count"},
    "nrr": {"cim": "Net dollar retention", "kpi": "NDR"},
    "headcount": {"kpi": "Total employees", "cim": "Employees"},
    "seg_a": {"kpi": None}, "seg_b": {"kpi": None},
}
HELDOUT_PLABEL = {
    "cim": {"FY22": "FYE Dec-22", "FY23": "FYE Dec-23", "FY24": "FYE Dec-24", "LTM": "LTM 3/31/25"},
    "qoe": {"FY22": "CY2022", "FY23": "CY2023", "FY24": "CY2024", "LTM": "TTM Mar-25"},
    "lender": {"FY22": "2022A", "FY23": "2023A", "FY24": "2024A", "LTM": "LTM Q1-25", "FY25B": "2025B"},
    "kpi": {"FY22": "FY 2022", "FY23": "FY 2023", "FY24": "FY 2024", "FY25B": "2025 Plan"},
    "board": {"FY23": "2023", "FY24": "2024"},
    "peers": {"FY24": "FY2024"},
}
UNIT = {"revenue": "usd", "gross_profit": "usd", "ebitda": "usd", "adj_ebitda": "usd", "capex": "usd",
        "cash": "usd", "seg_a": "usd", "seg_b": "usd", "gross_margin": "pct", "nrr": "pct",
        "customers": "count", "headcount": "count"}
STYLES = ["ruled", "borderless", "two_tier", "dollar_col", "footnote", "wrap_label", "subheads",
          "narrow", "split_page", "side_by_side"]
UNIT_AT = ["caption", "page_note", "column_note"]
DEV_LABEL, DEV_PLABEL = LABEL, PLABEL


def truth(w: Dict[str, Any]) -> Dict[Tuple[str, str], float]:
    """The world's underlying figures, in dollars / percent / count."""
    r = random.Random(w["seed"])
    t: Dict[Tuple[str, str], float] = {}
    rev = float(w["base"]) * 1000
    growth = {"FY22": 0.84, "FY23": 0.92, "FY24": 1.0, "LTM": 1.03, "FY25B": 1.09}
    gm = 0.27 + r.random() * 0.14
    em = 0.10 + r.random() * 0.08
    split = 0.55 + r.random() * 0.2
    for i, p in enumerate(PERIODS):
        k = 1000
        v = round(rev * growth[p] * (1 + r.uniform(-.008, .008)) / k) * k
        t["revenue", p] = v
        g = gm + i * .004
        t["gross_profit", p] = round(v * g / k) * k
        t["gross_margin", p] = round(t["gross_profit", p] / v * 100, 1)
        t["ebitda", p] = round(v * (em - .018) / k) * k
        t["adj_ebitda", p] = round(v * (em + i * .003) / k) * k
        t["capex", p] = round(v * (.03 + r.random() * .012) / k) * k
        t["cash", p] = round(v * (.05 + r.random() * .03) / k) * k
        t["customers", p] = float(round(v / 1000 / (22 + r.random() * 3)))
        t["nrr", p] = round(93 + r.random() * 12, 1)
        t["headcount", p] = float(round(v / 1000 / (105 + r.random() * 12)))
        t["seg_a", p] = round(v * split / k) * k
        t["seg_b", p] = v - t["seg_a", p]
    return t


def planted(w: Dict[str, Any], t) -> List[Dict[str, Any]]:
    """Eight genuine conflicts: (metric, period, keep_doc, other_doc, multiplier on other_doc)."""
    r = random.Random(w["seed"] + 1)
    spec = [("adj_ebitda", "FY24", "cim", "qoe", .90, "table/table, one basis"),
            ("revenue", "FY24", "cim", "lender", 1.014, "different scale"),
            ("nrr", "FY24", "kpi", "cim", None, "percent"),
            ("capex", "FY23", "cim", "lender", 1.55, "different scale"),
            ("headcount", "FY24", "kpi", "board", 1.06, "prose vs table"),
            ("gross_margin", "FY24", "cim", "lender", None, "percent, different label"),
            ("cash", "FY24", "cim", "board", .85, "prose, company alias"),
            ("adj_ebitda", "LTM", "lender", "board", 1.12, "prose vs table, millions")]
    out = []
    for i, (m, p, keep, other, mult, note) in enumerate(spec):
        base = t[m, p]
        if mult is None:
            val = round(base + r.choice([-1, 1]) * r.uniform(1.6, 2.6), 1)
        elif UNIT[m] == "count":
            val = float(round(base * mult))
        else:
            val = round(base * mult / 1000) * 1000.0
        out.append({"id": f"g{i + 1}", "metric": m, "period": p, "keep_doc": keep, "other_doc": other,
                    "keep_value": base, "other_value": val, "unit": UNIT[m], "note": note})
    return out


class Doc:
    """One PDF: a canvas, a cursor, and the gold cells it wrote."""

    def __init__(self, path: str, key: str, w, size, title: str, cells: List[Dict[str, Any]]):
        self.c = canvas.Canvas(path, pagesize=size, pageCompression=1)
        self.c.setTitle(title)
        self.key, self.w, self.size, self.title, self.cells = key, w, size, title, cells
        self.file = os.path.basename(path)
        self.y = size[1] - 60
        self.lm = 54
        self.page_note: Optional[str] = None
        self._furniture()

    def _furniture(self):
        c, (W, H) = self.c, self.size
        c.setFont("Helvetica", 7.5)
        c.drawString(self.lm, H - 30, self.title)
        c.drawRightString(W - self.lm, 24, f"Strictly confidential  |  {self.c.getPageNumber()}")

    def page(self):
        if self.page_note:
            self.c.setFont("Helvetica-Oblique", 7.5)
            self.c.drawString(self.lm, 38, self.page_note)
            self.page_note = None
        self.c.showPage()
        self.y = self.size[1] - 60
        self._furniture()

    def need(self, h):
        if self.y - h < 60:
            self.page()

    def heading(self, s):
        self.need(40)
        self.c.setFont("Helvetica-Bold", 13)
        self.c.drawString(self.lm, self.y, s)
        self.y -= 20

    def para(self, s, width=None):
        chars = width or int((self.size[0] - 2 * self.lm) / 4.6)
        for ln in textwrap.wrap(s, chars):
            self.need(14)
            self.c.setFont("Helvetica", 9.5)
            self.c.drawString(self.lm, self.y, ln)
            self.y -= 12.5
        self.y -= 7

    def save(self):
        self.page()
        self.c.save()


def fmt(v: float, unit: str, scale: str, neg_paren=True) -> str:
    if unit == "pct":
        return f"{v:.1f}%"
    if unit == "count":
        return f"{v:,.0f}"
    if scale == "k":
        s = f"{abs(v) / 1000:,.0f}"
    elif scale == "m":
        s = f"{abs(v) / 1e6:,.1f}"
    else:
        s = f"{abs(v):,.0f}"
    return f"({s})" if v < 0 and neg_paren else s


UNIT_TEXT = {"k": "$ in thousands", "m": "$ in millions", "d": "in US dollars"}


def table(d: Doc, tid: str, caption: str, rows: List[Tuple[str, str, Optional[str]]], periods: List[str],
          get, scale: str, style: str, unit_at: str, company: str, x0: Optional[float] = None,
          width: Optional[float] = None, y0: Optional[float] = None) -> float:
    """Draw one table. rows = (metric, label, section-or-None). Records a gold cell for each value."""
    c = d.c
    W = d.size[0]
    x0 = d.lm if x0 is None else x0
    width = (W - 2 * d.lm) if width is None else width
    fs = 8.5
    rh = 13.0
    labw = width * (.42 if style != "narrow" else .30)
    pl = [PLABEL[d.key][p] for p in periods]
    if style == "narrow":
        colw = max(30.0, min(32.0, (width - labw) / len(periods)))   # gaps narrower than a wide space
    else:
        colw = (width - labw) / len(periods)
    dollar = style == "dollar_col"
    if style == "split_page" and x0 == d.lm:
        while d.y > 60 + 4 * rh + 26:
            d.para(FILLER[d.y.__hash__() % len(FILLER)].format(co=d.w["short"], line=d.w["line"]))
    if y0 is None:
        d.need(rh * (len(rows) + 3) + 24 if style != "split_page" else 40)
        y = d.y
    else:
        y = y0
    head_unit = f" ({UNIT_TEXT[scale]})" if unit_at == "caption" else ""
    c.setFont("Helvetica-Bold", 9.5)
    c.drawString(x0, y, caption + head_unit)
    y -= 15
    if unit_at == "page_note":
        d.page_note = f"Note: figures {UNIT_TEXT[scale]} unless otherwise stated."

    def header(y):
        if style == "two_tier":
            c.setFont("Helvetica-Bold", fs)
            c.drawCentredString(x0 + labw + colw * len(periods) / 2, y, "Fiscal year ended December 31,")
            y -= rh - 2
        c.setFont("Helvetica-Bold", fs)
        if unit_at == "column_note":
            c.drawString(x0, y, f"({scale.replace('k', '$000s').replace('m', '$m').replace('d', '$')})")
        else:
            c.drawString(x0, y, "Metric" if style in ("ruled", "borderless") else "")
        for i, lab in enumerate(pl):
            c.drawRightString(x0 + labw + colw * (i + 1), y, lab)
        if style in ("ruled", "two_tier"):
            c.setLineWidth(.6)
            c.line(x0, y - 3, x0 + width, y - 3)
        return y - rh

    y = header(y)
    last_section = None
    foot = None
    for mi, (metric, label, section) in enumerate(rows):
        if y < 62:
            d.page()
            y = d.y
            y = header(y)
        if section and section != last_section and style == "subheads":
            c.setFont("Helvetica-Bold", fs)
            c.drawString(x0, y, section)
            y -= rh
            last_section = section
        c.setFont("Helvetica", fs)
        lab = label
        indent = 8 if style == "subheads" else 0
        if style == "wrap_label" and mi % 2 == 0:
            lab2 = "(see basis of preparation)"
            c.drawString(x0 + indent, y, lab)
            yn = y - (rh - 3)
            c.drawString(x0 + indent, yn, lab2)
        else:
            c.drawString(x0 + indent, y, lab)
            yn = None
        for i, p in enumerate(periods):
            v = get(metric, p)
            if v is None:
                c.drawRightString(x0 + labw + colw * (i + 1), y, "—")
                continue
            u = UNIT[metric]
            s = fmt(v, u, scale)
            shown = s
            if style == "footnote" and metric == "adj_ebitda" and p == "FY24":
                shown = s + "(1)"
                foot = "(1) Adjusted for non-recurring items; see reconciliation."
            right = x0 + labw + colw * (i + 1)
            c.drawRightString(right, y, shown)
            if dollar and u == "usd":
                c.drawString(right - colw + 8, y, "$")
            d.cells.append({"doc": d.key, "file": d.file, "table": tid, "style": style, "unit_at": unit_at,
                            "page": c.getPageNumber(), "metric": metric, "label": label, "period": p,
                            "period_label": PLABEL[d.key][p], "shown": s, "value": float(v), "unit": u,
                            "scale": scale if u == "usd" else None, "company": company, "prose": False})
        if style == "ruled":
            c.setLineWidth(.2)
            c.line(x0, y - 3, x0 + width, y - 3)
        y = (yn if yn is not None else y) - rh
    if foot:
        c.setFont("Helvetica", 7.5)
        c.drawString(x0, y, foot)
        y -= rh
    if y0 is None:
        d.y = y - 14
    return y


FILLER = [
    "{co} operates in {line}, serving recurring accounts under multi-year agreements with annual price review.",
    "Management believes the {line} market remains fragmented, with regional operators competing on service levels.",
    "The company has invested in scheduling, billing and customer systems over the review period.",
    "Working capital follows a seasonal pattern, with collections strongest at the end of the second quarter.",
    "Customer concentration has declined as {co} added accounts outside its original service area.",
]


def build(w: Dict[str, Any], out: str, labels: Optional[Tuple[dict, dict]] = None) -> Dict[str, Any]:
    global LABEL, PLABEL
    LABEL, PLABEL = (HELDOUT_LABEL, HELDOUT_PLABEL) if w["split"] == "heldout" else (DEV_LABEL, DEV_PLABEL)
    if labels:
        LABEL, PLABEL = labels
    t = truth(w)
    gens = planted(w, t)
    over = {(g["other_doc"], g["metric"], g["period"]): g["other_value"] for g in gens}
    root = os.path.join(out, w["split"], w["key"], "docs")
    os.makedirs(root, exist_ok=True)
    cells: List[Dict[str, Any]] = []
    co = w["name"]
    r = random.Random(w["seed"] + 2)
    styles = STYLES[:]
    r.shuffle(styles)
    # side_by_side is drawn pairwise below; every other style is dealt in turn
    deal = [s for s in styles if s != "side_by_side"]
    units = UNIT_AT[:] * 8
    r.shuffle(units)
    nxt = iter(deal * 4)
    nun = iter(units)

    def get(doc):
        return lambda m, p: over.get((doc, m, p), t.get((m, p)))

    def lab(m, doc):
        return LABEL[m].get(doc) or LABEL[m][next(iter(LABEL[m]))]

    def rows(doc, ms, section=None):
        return [(m, lab(m, doc), section) for m in ms]

    def filler(d, n=2):
        for s in r.sample(FILLER, n):
            d.para(s.format(co=w["short"], line=w["line"]))

    # 1 CIM
    d = Doc(os.path.join(root, f"{w['short']} Confidential Information Memorandum.pdf"), "cim", w, letter,
            f"{co} - Confidential Information Memorandum", cells)
    d.heading("Financial overview")
    d.para(f"{co} (\"{w['short']}\" or the \"Company\") is a provider of {w['line']}. "
           f"This section summarises historical results prepared by management.")
    filler(d)
    per = ["FY22", "FY23", "FY24", "LTM"]
    table(d, "cim.pl", "Summary income statement", rows("cim", ["revenue", "gross_profit", "gross_margin"], "Results")
          + rows("cim", ["ebitda", "adj_ebitda"], "Earnings"), per, get("cim"), "k", next(nxt), next(nun), co)
    filler(d)
    table(d, "cim.kpi", "Operating metrics", rows("cim", ["customers", "nrr", "headcount"]), ["FY22", "FY23", "FY24"],
          get("cim"), "k", next(nxt), next(nun), co)
    d.heading("Cash and investment")
    filler(d, 1)
    table(d, "cim.cf", "Cash and capital spending", rows("cim", ["capex", "cash"]), ["FY22", "FY23", "FY24"],
          get("cim"), "k", next(nxt), next(nun), co)
    d.save()

    # 2 QoE
    d = Doc(os.path.join(root, f"{w['short']} Quality of Earnings Report.pdf"), "qoe", w, letter,
            f"Quality of earnings report - {w['short']}", cells)
    d.heading("Executive summary")
    d.para(f"We were engaged to perform financial due diligence on {co}. Our analysis covers the periods shown below.")
    filler(d)
    table(d, "qoe.pl", "Quality of earnings summary", rows("qoe", ["revenue", "gross_profit", "gross_margin"], "Sales")
          + rows("qoe", ["ebitda", "adj_ebitda"], "Earnings"), ["FY22", "FY23", "FY24"], get("qoe"), "k", next(nxt), next(nun), co)
    filler(d)
    table(d, "qoe.cx", "Capital spending", rows("qoe", ["capex"]) + rows("qoe", ["revenue"]), ["FY22", "FY23", "FY24"],
          get("qoe"), "k", next(nxt), next(nun), co)
    d.save()

    # 3 lender deck, landscape, side by side tables, $ millions
    d = Doc(os.path.join(root, f"{w['short']} Lender Presentation.pdf"), "lender", w, landscape(letter), f"{w['short']} lender presentation", cells)
    d.heading("Financial summary")
    W = d.size[0]
    half = (W - 2 * d.lm - 28) / 2
    y0 = d.y
    d.need(150)
    table(d, "lender.pl", "Income statement", rows("lender", ["revenue", "gross_profit", "gross_margin", "ebitda", "adj_ebitda"]),
          ["FY22", "FY23", "FY24"], get("lender"), "m", "side_by_side", "caption", co, x0=d.lm, width=half, y0=y0)
    table(d, "lender.cs", "Budget and run-rate", rows("lender", ["revenue", "adj_ebitda"]), ["LTM", "FY25B"], get("lender"),
          "m", "side_by_side", "caption", co, x0=d.lm + half + 28, width=half, y0=y0)
    d.y = y0 - 130
    d.page()
    d.heading("Liquidity and investment")
    table(d, "lender.cf", "Capital spending and cash", rows("lender", ["capex", "cash"]), ["FY22", "FY23", "FY24"],
          get("lender"), "m", next(nxt), next(nun), co)
    d.save()

    # 4 KPI pack, with budget and segments
    LABEL["seg_a"]["kpi"], LABEL["seg_b"]["kpi"] = f"{w['seg'][0]} net sales", f"{w['seg'][1]} net sales"
    d = Doc(os.path.join(root, f"{w['short']} KPI Pack.pdf"), "kpi", w, landscape(letter), f"{w['short']} monthly KPI pack", cells)
    d.heading("Commercial metrics")
    table(d, "kpi.ops", "Key performance indicators", rows("kpi", ["customers", "nrr", "headcount", "gross_margin"]),
          ["FY22", "FY23", "FY24"], get("kpi"), "k", next(nxt), next(nun), co)
    table(d, "kpi.seg", "Net sales by segment", rows("kpi", ["seg_a", "seg_b", "revenue"]), ["FY23", "FY24", "FY25B"],
          get("kpi"), "k", next(nxt), next(nun), co)
    d.save()

    # 5 board memo: prose. Uses the company alias and the sentence forms found in memos.
    g = get("board")
    d = Doc(os.path.join(root, f"{w['short']} Board Memo.pdf"), "board", w, letter, f"Memorandum to the board of {w['alias']}", cells)
    d.heading("Results for the year")
    prose = [("revenue", "FY24", "Revenue for fiscal 2024 was ${v} million.", "m"),
             ("adj_ebitda", "FY24", "Adjusted EBITDA for fiscal 2024 was ${v} million.", "m"),
             ("adj_ebitda", "LTM", f"Adjusted EBITDA for the twelve months ended March 2025 reached ${{v}} million.", "m"),
             ("headcount", "FY24", "We ended fiscal 2024 with {v} full-time employees.", "c"),
             ("cash", "FY24", f"{w['alias']} held ${{v}} million of cash at December 31, 2024.", "m")]
    d.para(f"{w['alias']} is the parent company of {co}, and this memorandum reports on the group as one business.")
    filler(d, 1)
    for m, p, tpl, kind in prose:
        v = g(m, p)
        s = f"{v / 1e6:,.1f}" if kind == "m" else f"{v:,.0f}"
        d.para(tpl.format(v=s) + " " + FILLER[hash(m) % 1 + 2])
        cells.append({"doc": "board", "file": d.file, "table": None, "style": "prose", "unit_at": "inline",
                      "page": d.c.getPageNumber(), "metric": m, "label": LABEL[m].get("board") or m, "period": p,
                      "period_label": p, "shown": s, "value": float(v), "unit": UNIT[m], "scale": "m" if kind == "m" else None,
                      "company": co, "prose": True})
    table(d, "board.tbl", "Headline results", rows("board", ["revenue", "adj_ebitda"]), ["FY23", "FY24"], g, "k", next(nxt), next(nun), co)
    d.save()

    # 6 peers: rows are companies, not measures
    d = Doc(os.path.join(root, f"{w['short']} Peer Benchmarking.pdf"), "peers", w, landscape(letter), "Peer benchmarking", cells)
    d.heading("Peer benchmarking")
    peer, peer_rev = w["peer"]
    peer_rev *= 1000.0
    c = d.c
    y = d.y
    c.setFont("Helvetica-Bold", 9.5)
    c.drawString(d.lm, y, f"Scale and profitability, FY2024 ({UNIT_TEXT['k']})")
    y -= 16
    c.setFont("Helvetica-Bold", 8.5)
    for i, h in enumerate(("Company", "Revenue", "Adj. EBITDA")):
        c.drawString(d.lm, y, h) if i == 0 else c.drawRightString(d.lm + 200 + i * 110, y, h)
    y -= 13
    peer_e = round(peer_rev * .13 / 1000) * 1000.0
    for name, rv, e in ((w["short"], t["revenue", "FY24"], t["adj_ebitda", "FY24"]), (peer, peer_rev, peer_e)):
        c.setFont("Helvetica", 8.5)
        c.drawString(d.lm, y, name)
        for i, (m, v) in enumerate((("revenue", rv), ("adj_ebitda", e)), 1):
            s = fmt(v, "usd", "k")
            c.drawRightString(d.lm + 200 + i * 110, y, s)
            cells.append({"doc": "peers", "file": d.file, "table": "peers.t", "style": "entity_rows", "unit_at": "caption",
                          "page": c.getPageNumber(), "metric": m, "label": name, "period": "FY24", "period_label": "FY2024",
                          "shown": s, "value": v, "unit": "usd", "scale": "k",
                          "company": co if name == w["short"] else peer, "prose": False})
        y -= 13
    d.y = y - 14
    filler(d, 1)
    d.save()

    peer_row = {"metric": "revenue", "period": "FY24", "a": t["revenue", "FY24"], "b": peer_rev}
    decoys = [
        {"id": "d_period", "why": "same measure, another year", "metric": "revenue", "a": t["revenue", "FY22"], "b": t["revenue", "FY23"]},
        {"id": "d_basis", "why": "reported vs adjusted", "metric": "adj_ebitda", "a": t["ebitda", "FY23"], "b": t["adj_ebitda", "FY23"]},
        {"id": "d_ltm", "why": "fiscal year vs LTM", "metric": "revenue", "a": t["revenue", "FY23"], "b": t["revenue", "LTM"]},
        {"id": "d_budget", "why": "budget vs actual", "metric": "revenue", "a": t["revenue", "FY23"], "b": t["revenue", "FY25B"]},
        {"id": "d_entity", "why": "another company", **{k: peer_row[k] for k in ("metric", "a", "b")}},
        {"id": "d_segment", "why": "segment vs total", "metric": "revenue", "a": t["seg_a", "FY23"], "b": t["revenue", "FY23"]},
    ]
    gold = {"world": w["key"], "split": w["split"], "company": co, "short": w["short"], "alias": w["alias"],
            "peer": peer, "cells": cells, "conflicts": gens, "decoys": decoys, "seg": list(w["seg"])}
    with open(os.path.join(out, w["split"], w["key"], "gold.json"), "w", encoding="utf-8") as f:
        json.dump(gold, f, indent=1)
    return {"world": w["key"], "cells": len(cells), "docs": len(os.listdir(root))}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", required=True)
    ap.add_argument("--exam", help="a sealed vocabulary file; builds only its worlds, labels unseen")
    a = ap.parse_args()
    if a.exam:
        exam = json.load(open(a.exam, encoding="utf-8"))
        label = {**exam["label"], "seg_a": {"kpi": None}, "seg_b": {"kpi": None}}
        for w in exam["worlds"]:
            print(build({**w, "peer": tuple(w["peer"]), "seg": tuple(w["seg"])}, a.out, (label, exam["plabel"])))
        return
    for w in WORLDS:
        print(build(w, a.out))


if __name__ == "__main__":
    main()
