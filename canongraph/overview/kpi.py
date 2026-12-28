"""cg227 - the business's own KEY MEASURES (its industry's operating figures), by year, each cited.

The P&L (`pnl.py`) answers the money. A laboratory group reports samples per day and turnaround time,
a parking operator reports spaces and occupancy, a software company recurring revenue and churn. No
fixed list can know every industry, so the page shows the measures THE DOCUMENTS present as key
measures, by year, each cited to its cell or sentence, and nothing it cannot cite. Nothing is
computed here: no ratio, no growth, no average that no document states.

  * FROM TABLES, no model call (`measures`). A table is a CANDIDATE when
      NAMED    its sheet, caption or heading says it holds key measures (`_NAMED`: key performance
               indicators, key figures / measures / metrics, operating or operational metrics /
               statistics / data, performance indicators, Kennzahlen, indicateurs cles, ...: a closed,
               tested list) or its label column is headed so (`_HEAD`), or
      UNNAMED  it is a label-by-year table whose rows are not statement lines and that states a unit
               other than money alone for at least two rows and at least half of them (so a plain
               list of amounts is not one), is not a list by site / function / department and has no
               three statement lines (that would be a P&L).
    Rows: the label as written (a trailing unit in brackets moved to the unit), the unit as written
    (%, days, per day, k units, a currency), one value per FISCAL YEAR with its cell. A monthly,
    quarterly, half-year, year-to-date or last-twelve-months column is never shown as a year: it is
    counted (`left_out.partial_periods`, one per row that has such values). Rows that are another
    section's business are left out and counted (`left_out.statement_lines`): a P&L or balance-sheet
    line, a margin or revenue growth, headcount. A table of a document set aside as another company's
    (or a comparison study) or of an older version is never read (`left_out.other_company_tables`,
    `older_version_tables`: counted from the catalog alone). At most `MAX_ROWS` rows, the best table's
    own order first, then measures only other tables have.
  * FROM TEXT (`combine`): the answers to the fact sheet's `key_measures` question (already checked:
    the number and the words are in the quote, the quote is in the document at the place given). The
    same measure and year is ONE cell; a second key document's different value is kept beside it
    (`also`), never averaged, never the newer one silently. A measure only a call states is not shown
    (calls are not key documents).
  * A forecast, budget or future year is labelled so (`basis`), never shown as an actual.
"""
from __future__ import annotations

import hashlib
import re
import unicodedata
from datetime import date
from typing import Any, Dict, Iterable, List, Optional, Sequence, Tuple

from . import pnl as PNL

MAX_ROWS = 24
MAX_YEARS = 5
MAX_TABLE_ROWS = 1500
MAX_ALSO = 3
MIN_ROWS_UNNAMED = 3
MIN_UNIT_ROWS = 2

# ── which tables ─────────────────────────────────────────────────────────────────────────

# a closed list, folded text (lower case, no accents, punctuation to spaces)
_NAMED = re.compile(
    r"(?<![a-z0-9])(?:"
    r"key performance (?:indicators?|measures?|metrics?)|performance (?:indicators?|metrics?|measures?)|"
    r"kpi\w*|key (?:figures?|measures?|metrics?|numbers?|indicators?|operating \w+|operational \w+)|"
    r"(?:operating|operational|business|industry) (?:metrics?|statistics?|stats|data|indicators?|measures?|figures?|kpi\w*)|"
    r"operating and (?:financial|operational) (?:metrics?|data|statistics?)|"
    r"kennzahl(?:en)?|kennziffer(?:n)?|betriebskennzahlen|leistungskennzahlen|betriebsdaten|"
    r"indicateurs? cles?|indicateurs? de performance|indicateurs? operationnels?|chiffres cles|donnees operationnelles"
    r")(?![a-z0-9])")
# the label column's own header (folded): the table is a list of measures
_HEAD = re.compile(r"(?<![a-z0-9])(?:kpi\w*|key (?:measures?|figures?|metrics?)|indicators?|performance indicators?|"
                   r"kennzahl(?:en)?|kennziffer(?:n)?|indicateurs?)(?![a-z0-9])")
# a list BY something is not a list of measures (an unnamed table with such a label column is left alone)
_LISTBY = frozenset(("site sites location locations plant plants country countries region regions function functions "
                     "department departments division divisions segment segments business unit entity entities company "
                     "companies subsidiary subsidiaries product products customer customers supplier suppliers vendor "
                     "vendors facility facilities branch branches office offices team teams").split())
# cg237: tables of ANOTHER KIND that carry units by year but are not measured results of the business.
# Named or not: the assumptions, inputs or drivers of a model (growth %, inflation % by year: a forecast
# input shown as a measured result is the worst case), and a scenario (downside, upside, sensitivity,
# stress, budget: `pnl._SCENARIO_NAME`, a sheet that says "base case" excepted).
_ASSUMPTIONS = re.compile(r"(?<![a-z0-9])(?:assumptions?|inputs?|drivers?|annahmen|pramissen|hypotheses?|"
                          r"parametres?|parameters?|planungsannahmen|"
                          # and other companies' figures: a benchmark, peers, comparables, competitors, the market
                          r"benchmark\w*|peers?|peer group|comparables?|comps|competitors?|competition|"
                          r"wettbewerb\w*|vergleich\w*|concurren\w*|market|markt|marche)(?![a-z0-9])")
# Unnamed only (a table its own name does not call key measures): a covenant, tax, price, salary, survey,
# variance, valuation, capex or financing table.
_OTHER_KIND = re.compile(r"(?<![a-z0-9])(?:covenants?|tax\w*|steuer\w*|impots?|pricing|price list|prices|prix|preis\w*|"
                         r"tariffs?|salar\w*|gehalt\w*|pay|bands?|grades?|survey|questionnaire|responses?|umfrage|"
                         r"enquete|variance|abweichung|vs|versus|valuation|dcf|wacc|capex|investments?|"
                         r"financing|debt|leverage|sensitivity)(?![a-z0-9])")
# Unnamed only: a ROW that is a model input, a rate or a covenant ratio, not a measured result
_NOT_MEASURE_ROW = re.compile(r"(?<![a-z0-9])(?:growth|increase|inflation|indexation|escalation|discount rate|wacc|"
                              r"interest rate|tax rate|leverage|interest cover|cover ratio|gearing|headroom|dscr|"
                              r"covenant|wachstum|inflation|croissance)(?![a-z0-9])")
_UNIT_HEAD = frozenset(("unit", "units", "uom", "einheit", "unite", "unit of measure", "measure unit"))

# statement lines whose label is ONLY a statement line when its row has no unit of its own
_FUNCTION_LINES = frozenset(("sales", "marketing", "sales_marketing", "r_and_d", "g_and_a", "it", "finance", "hr",
                             "personnel", "operations", "other_opex"))
_MARGIN = re.compile(r"(?<![a-z0-9])(?:margins?|marge|marges|cagr|umsatzrendite|ebitda marge)(?![a-z0-9])|"
                     r"(?<![a-z0-9])(?:revenue|sales|net sales|turnover|ebitda|ebit|profit|income|umsatz)\s+growth(?![a-z0-9])|"
                     r"(?<![a-z0-9])growth of (?:revenue|sales|ebitda|net sales)(?![a-z0-9])")
_BALANCE = re.compile(
    r"^(?:total )?(?:cash(?: and cash equivalents)?|trade receivables|receivables|accounts receivable|inventor(?:y|ies)|"
    r"trade payables|payables|accounts payable|net debt|gross debt|debt|borrowings|bank debt|equity|shareholders equity|"
    r"assets|liabilities|working capital|net working capital|goodwill|fixed assets|intangible assets|provisions|"
    r"pension provisions|capital employed)$")
_HEADCOUNT_UNIT = re.compile(r"(?<![a-z0-9])(?:fte|ftes|employees?|headcount|staff|people|heads|mitarbeiter\w*|effectifs?)(?![a-z0-9])")
_CURRENCY = re.compile(r"(?<![a-z])(?:eur|usd|gbp|chf|sek|nok|dkk|pln|jpy|cad|aud|czk|huf|cny|inr|brl)(?![a-z])|[€$£¥]")
_MONEY_WORDS = frozenset(("k", "m", "mn", "mm", "bn", "b", "million", "billion", "thousand", "mio", "mrd", "tsd", "t",
                          "in", "of", "tk", "teur", "keur"))
_PER = re.compile(r"(?<![a-z0-9])(per (?:day|week|month|year|hour|shift|site|unit|\d[\d,]*\s?\w+|1 ?000 \w+|1,000 \w+|\w+))(?![a-z0-9])")
_TIME = re.compile(r"(?<![a-z0-9])(days?|hours?|weeks?|months?|minutes?|seconds?)(?![a-z0-9])")


def fold(s: Any) -> str:
    t = unicodedata.normalize("NFKD", str(s or ""))
    t = "".join(c for c in t if not unicodedata.combining(c)).casefold().replace("&", " and ")
    return re.sub(r"[^a-z0-9%]+", " ", t).strip()


_TRAIL_BRACKET = re.compile(r"\s*[\(\[]([^\)\]]*)[\)\]]\s*$")


def split_label(label: Any) -> Tuple[str, Optional[str]]:
    """("Order intake", "EUR m") from "Order intake (EUR m)": the label without a trailing bracketed
    unit, and the bracket's first part as the unit when it reads like one. A bracket that is words
    ("Employees (year end)") stays in the label."""
    text = " ".join(str(label or "").split())
    m = _TRAIL_BRACKET.search(text)
    if not m or not text[:m.start()].strip():
        return text, None
    inner = m.group(1).strip()
    first = inner.split(",")[0].strip()
    if first and _unit_like(first):
        return text[:m.start()].strip(), first
    return text, None


def _unit_like(u: str) -> bool:
    f = fold(u)
    if not f or len(f) > 30:
        return False
    if "%" in u or _CURRENCY.search(f) or _PER.search(f) or _TIME.fullmatch(f) or _HEADCOUNT_UNIT.search(f):
        return True
    toks = f.split()
    return (len(toks) <= 3 and bool(set(toks) & {"k", "m", "mn", "bn", "units", "unit", "pcs", "pieces", "tonnes", "tons",
                                                  "t", "kg", "mwh", "gwh", "kwh", "sqm", "m2", "sq", "ft", "km", "miles",
                                                  "percent", "pct", "pp", "bps", "score", "points", "count", "number",
                                                  "samples", "tests", "spaces", "beds", "rooms", "stores", "sites",
                                                  "vehicles", "orders", "tickets", "users", "customers", "licences",
                                                  "licenses", "seats", "hours", "days", "ratio", "x", "times"}))


def row_unit(label: Any, unit_cell: Any = None) -> Tuple[str, Optional[str]]:
    """(label without its bracketed unit, the unit as the table writes it): a Unit column first, then
    the label's trailing bracket, then words of the label ("per day", "days", "%")."""
    base, bracket = split_label(label)
    cell = " ".join(str(unit_cell or "").split())
    if cell and len(cell) <= 30:
        return base, cell
    if bracket:
        return base, bracket
    f = fold(base)
    if "%" in str(base) or re.search(r"(?<![a-z0-9])(?:percent|percentage|pct)(?![a-z0-9])", f):
        return base, "%"
    m = _PER.search(f)
    if m:
        return base, m.group(1)
    m = _TIME.search(f)
    if m and re.match(r"^(?:days?|hours?|weeks?|months?)\b", f):
        return base, m.group(1)
    if m and re.search(r"(?:time|duration|lead time|turnaround|tat|cycle|period|dso|dpo|dio)$", f):
        return base, m.group(1)
    return base, None


def money_only(unit: Optional[str]) -> bool:
    """A unit that is a currency (with a scale) and nothing else: "EUR m", "$k", "USD". None is not money."""
    if not unit:
        return False
    f = fold(unit)
    if not _CURRENCY.search(unit.casefold()) and not _CURRENCY.search(f):
        return False
    rest = _CURRENCY.sub(" ", f)
    return all(w in _MONEY_WORDS for w in rest.split())


def key_of(label: Any) -> str:
    """The measure's identity: the label folded (case, accents, punctuation, a trailing unit in
    brackets, a plural)."""
    base, _u = split_label(label)
    words = []
    for w in fold(base).split():
        if len(w) > 3 and w.endswith("s") and not w.endswith(("ss", "us", "is")):
            w = w[:-1]
        words.append(w)
    return " ".join(words)


# cg237: a label that is ONLY a headcount ("Staff (average)", "Number of employees at year end"), and a
# statement line written as a ratio ("Cost of materials ratio", "Capex in % of sales", "Equity ratio")
_HEAD_WORDS = frozenset(("staff", "employee", "employees", "headcount", "fte", "ftes", "workforce", "personnel",
                         "mitarbeiter", "mitarbeitende", "beschaftigte", "effectif", "effectifs", "salaries"))
_HEAD_QUALIFIERS = frozenset(("number", "no", "of", "average", "avg", "total", "year", "end", "closing", "period",
                              "in", "at", "the", "full", "time", "equivalent", "equivalents", "permanent", "count",
                              "anzahl", "durchschnitt", "durchschnittlich", "nombre", "moyen", "moyenne", "fin"))
_RATIO_TAIL = re.compile(r"\s+(?:ratio|quote|quota|in % of (?:net )?(?:sales|revenue|turnover)|"
                         r"as % of (?:net )?(?:sales|revenue|turnover)|% of (?:net )?(?:sales|revenue|turnover)|"
                         r"in percent of (?:net )?(?:sales|revenue))$")


def _headcount_label(f: str) -> bool:
    words = set(f.split())
    return bool(words & _HEAD_WORDS) and not (words - _HEAD_WORDS - _HEAD_QUALIFIERS)


def excluded_reason(label: Any, unit: Optional[str]) -> Optional[str]:
    """Why a row is another section's business, or None: "statement" (a P&L or balance-sheet line, a
    margin, revenue growth) or "headcount". A function-cost name ("Production", "Sales") with a unit
    of its own that is not money is a volume, not a cost line, and stays."""
    base, _b = split_label(label)
    f = fold(base)
    if unit and _HEADCOUNT_UNIT.search(fold(unit)):
        return "headcount"
    line = PNL.line_of_label(base)
    if line == "headcount" or _headcount_label(f):
        return "headcount"
    if _MARGIN.search(f):
        return "statement"
    core = _RATIO_TAIL.sub("", f)
    if core != f and core and (PNL.line_of_label(core) or _BALANCE.match(core)):
        return "statement"
    if _BALANCE.match(f):
        return "statement"
    if line:
        own_unit = bool(unit) and not money_only(unit)
        if own_unit:
            return None                       # "Sales (k units)", "Production (tonnes)": a volume
        return "statement"
    return None


# ── reading one table ────────────────────────────────────────────────────────────────────

def _parts(t: Dict[str, Any]) -> List[str]:
    """The names a table carries apart from its document's file name: sheet, caption, title heading."""
    title = str(t.get("title") or "")
    heads = [h.strip() for h in title.split("›")[1:]]
    return [str(t.get("sheet") or ""), str(t.get("caption") or "")] + heads


def is_named(t: Dict[str, Any], label_header: Any = None) -> bool:
    from . import state as ST
    if any(_NAMED.search(fold(p)) for p in _parts(t) if p):
        return True
    return bool(label_header and _HEAD.search(fold(label_header)))


def other_kind(t: Dict[str, Any], label_header: Any, named: bool) -> bool:
    """cg237: a table of another kind (assumptions of a model, a scenario; when its name does not say key
    measures also a covenant, tax, price, salary, survey or variance table): never read as measures."""
    names = [fold(p) for p in _parts(t) + [str(label_header or "")] if p]
    if any(_ASSUMPTIONS.search(n) for n in names):
        return True
    txt = " ".join(str(x or "") for x in (t.get("sheet"), t.get("title"), t.get("caption"), _docname(t)))
    if PNL._SCENARIO_NAME.search(txt) and (not PNL._BASE_NAME.search(txt) or
                                           re.search(r"(?i)downside|upside|sensitiv|stress|budget", txt)):
        return True
    return not named and any(_OTHER_KIND.search(n) for n in names)


def _docname(t: Dict[str, Any]) -> str:
    return str(t.get("source") or t["doc_id"]).replace("\\", "/").rsplit("/", 1)[-1]


def _period_cols(t: Dict[str, Any], today_year: int) -> List[Tuple[Dict[str, Any], Dict[str, Any]]]:
    out = []
    for c in t["columns"]:
        p = PNL.parse_period(c.get("label"), today_year)
        if p is not None and c.get("type") in ("REAL", "INTEGER"):
            out.append((c, p))
    return out


def _label_cols(t: Dict[str, Any], pcols) -> List[Dict[str, Any]]:
    cols = t["columns"]
    names = {c["name"] for c, _p in pcols}
    first = min(cols.index(c) for c, _p in pcols)
    return [c for c in cols[:first] if c.get("type") == "TEXT" and c["name"] not in names
            and fold(c.get("label") or c["name"]) not in _UNIT_HEAD][:PNL.LABEL_COLUMNS]


def _unit_col(t: Dict[str, Any], pcols) -> Optional[Dict[str, Any]]:
    names = {c["name"] for c, _p in pcols}
    return next((c for c in t["columns"] if c.get("type") == "TEXT" and c["name"] not in names
                 and fold(c.get("label") or c["name"]) in _UNIT_HEAD), None)


def _read_rows(store, t: Dict[str, Any], columns: List[str]) -> List[Dict[str, Any]]:
    from ..tabular import service as TS
    out: List[Dict[str, Any]] = []
    offset = 0
    while offset < MAX_TABLE_ROWS:
        res = TS.read_rows(store, t["sql_name"], columns=columns, limit=500, offset=offset,
                           include_totals=False, cite=True)
        cols = res["columns"]
        for r in res["rows"]:
            vals = dict(zip(cols, r["values"]))
            if vals.get("_kind") not in (None, ""):
                continue                              # a total or a section line
            out.append({"values": vals, "cites": {c["column"]: c for c in r.get("citations") or []}})
        offset += len(res["rows"])
        if not res.get("has_more") or not res["rows"]:
            break
    return out


def _where(c: Dict[str, Any], t: Dict[str, Any]) -> Optional[str]:
    cell, page = PNL._cell_addr(c)
    if cell:
        return cell
    page = page if page is not None else t.get("page")
    return f"p.{page}" if page else t.get("sheet")


def scan(store, t: Dict[str, Any], today_year: int) -> Optional[Dict[str, Any]]:
    """One catalog table as a table of key measures, or None. {table, named, rows: [{key, label, unit,
    cells: {year: {value, raw, basis, where, cite...}}, partial}], statement, headcount, partial}.
    `rows` holds the kept rows only (excluded ones are counted)."""
    from . import state as ST
    if t.get("hidden") or ST.illustrative(t.get("sheet"), t.get("title"), t.get("caption")):
        return None
    pcols = _period_cols(t, today_year)
    if len({c["name"] for c, _p in pcols}) < 2 or int(t.get("row_count") or 0) > MAX_TABLE_ROWS:
        return None
    lcols = _label_cols(t, pcols)
    if not lcols:
        return None
    ucol = _unit_col(t, pcols)
    full = [(c, p) for c, p in pcols if p["part"] == "FY" and p["year"]]
    part = [(c, p) for c, p in pcols if not (p["part"] == "FY" and p["year"])]
    lc = lcols[0]
    head = lc.get("label") or lc["name"]
    named = is_named(t, head)
    if other_kind(t, head, named):
        return None
    cols = [lc["name"]] + ([ucol["name"]] if ucol else []) + [c["name"] for c, _p in pcols]
    got = _read_rows(store, t, cols)
    raw_rows = []
    for g in got:
        v = g["values"]
        label = " ".join(str(v.get(lc["name"]) or "").split())
        if not label or not re.search(r"[^\W\d_]", label):
            continue
        if not any(PNL._is_num(v.get(c["name"])) for c, _p in pcols):
            continue
        base, unit = row_unit(label, v.get(ucol["name"]) if ucol else None)
        raw_rows.append((g, label, base, unit))
    if not raw_rows:
        return None
    reasons = [excluded_reason(label, unit) or (None if named or not _NOT_MEASURE_ROW.search(fold(base)) else "other")
               for _g, label, base, unit in raw_rows]
    kept = [r for r, why in zip(raw_rows, reasons) if why is None]
    n_stmt = sum(1 for w in reasons if w == "statement")
    n_head = sum(1 for w in reasons if w == "headcount")
    if _LISTBY & set(fold(head).split()):
        return None                                    # a list by site / function / ... (named or not): not measures
    if not named:
        if sum(1 for ln in (PNL.line_of_label(b) for _g, _l, b, _u in raw_rows) if ln) >= PNL.MIN_LINES_FOR_TABLE:
            return None                                # three statement lines: a P&L
        units = [r for r in kept if r[3] and not money_only(r[3])]
        if len(kept) < MIN_ROWS_UNNAMED or len(units) < MIN_UNIT_ROWS or len(units) * 2 < len(kept):
            return None
        if len({fold(r[3]) for r in units}) < 2:
            return None                                # cg237: one unit for every row is a breakdown of one
            #                                            thing (by country, band, product) or a list of rates
    n_other = sum(1 for w in reasons if w == "other")
    if not kept:
        return None
    rows: List[Dict[str, Any]] = []
    for g, label, base, unit in kept:
        v, cites = g["values"], g["cites"]
        cells: Dict[int, Dict[str, Any]] = {}
        # cg237: the actual of a year before its budget or forecast (a budget-versus-actual table), and a
        # year after this one whose column names no basis is a forecast, never shown as an actual
        for c, p in sorted(full, key=lambda cp: PNL.BASIS_ORDER.get(cp[1]["basis"], 9)):
            x = v.get(c["name"])
            if not PNL._is_num(x):
                continue
            cit = cites.get(c["name"]) or {}
            basis = p["basis"] if p["basis"] or p["year"] <= today_year else "forecast"
            cells.setdefault(p["year"], {
                "value": float(x) if isinstance(x, float) else x,
                "raw": cit.get("raw") if cit.get("raw") is not None else PNL.fmt(x),
                "basis": basis, "where": _where(cit, t),
                "char_start": cit.get("char_start"), "char_end": cit.get("char_end")})
        has_part = any(PNL._is_num(v.get(c["name"])) for c, _p in part)
        rows.append({"key": key_of(base), "label": base, "unit": unit, "cells": cells, "partial": has_part})
    return {"table": t, "named": named, "rows": rows, "statement": n_stmt, "headcount": n_head,
            "other": n_other if not named else 0,
            "partial": sum(1 for r in rows if r["partial"]), "years": len({y for r in rows for y in r["cells"]}),
            "version": PNL._version(t)}


# ── the section ──────────────────────────────────────────────────────────────────────────

def _fact(r: Dict[str, Any], cell: Dict[str, Any], t: Dict[str, Any], document: str, year: int) -> Dict[str, Any]:
    rid = "km:" + r["_id"]
    pid = f"FY{year}"
    out: Dict[str, Any] = {
        "id": f"{rid}:{pid}", "slot": f"km|{r['_id']}|{pid}", "value": PNL.fmt(cell["value"]), "period": pid,
        "source": {"document": document, "doc_id": t["doc_id"], "where": cell["where"],
                   "quote": f"{r['label']}: {cell['raw']}", "char_start": cell["char_start"], "char_end": cell["char_end"]}}
    if r.get("unit"):
        out["unit"] = r["unit"]
    if cell.get("basis"):
        out["basis"] = cell["basis"]
    return out


def _id_of(key: str) -> str:
    """cg237: a hash of the folded name only, so the id (kept in a "not a key measure" note after a
    redaction) carries no word of a document."""
    return "m" + hashlib.sha1(key.encode()).hexdigest()[:12]


def _scale(unit: Optional[str], value: Any) -> Optional[float]:
    """The number in its base scale when the unit or the written number carries one ("k units", "463K"),
    so two ways of writing one figure compare equal."""
    try:
        if isinstance(value, str):
            m = re.fullmatch(r"\s*(-?[\d.,]+)\s*([KMBkmb]?)\s*", value)
            if not m:
                return None
            n = float(m.group(1).replace(",", ""))
            n *= {"": 1.0, "k": 1e3, "m": 1e6, "b": 1e9}[m.group(2).lower()]
        else:
            n = float(value)
    except (ValueError, TypeError):
        return None
    toks = set(fold(unit).split())
    if toks & {"bn", "billion", "mrd"}:
        n *= 1e9
    elif toks & {"m", "mn", "million", "mio", "mm"}:
        n *= 1e6
    elif toks & {"k", "thousand", "tsd"}:
        n *= 1e3
    return n


def same_value(a: Dict[str, Any], b: Dict[str, Any]) -> bool:
    """Do two cells state one figure (within rounding), unit scales brought together?"""
    ua, ub = a.get("unit"), b.get("unit")
    if ua and ub and fold(ua) != fold(ub) and not ({"k", "m", "bn", "thousand", "million", "billion"} & (set(fold(ua).split()) ^ set(fold(ub).split()))):
        return False
    na, nb = _scale(ua, a.get("value")), _scale(ub, b.get("value"))
    if na is None or nb is None:
        return str(a.get("value")) == str(b.get("value"))
    return abs(na - nb) <= 1e-4 * max(abs(na), abs(nb), 1e-9)


def _alt(f: Dict[str, Any]) -> Dict[str, Any]:
    out = {"value": f["value"], "source": f["source"]}
    for k in ("unit", "basis"):
        if f.get(k):
            out[k] = f[k]
    return out


def _put(row: Dict[str, Any], pid: str, f: Dict[str, Any]) -> None:
    """Put a cell into a row: the first source stands; another source's different figure is kept beside it."""
    cur = row["cells"].get(pid)
    if cur is None:
        row["cells"][pid] = f
        return
    if same_value(cur, f) or any(same_value(a, f) for a in cur.get("also") or []):
        return
    if (cur["source"].get("doc_id"), cur["source"].get("where"), cur["source"].get("char_start")) == \
            (f["source"].get("doc_id"), f["source"].get("where"), f["source"].get("char_start")):
        return
    alts = cur.setdefault("also", [])
    if len(alts) < MAX_ALSO:
        alts.append(_alt(f))


def measures(store, keys: Optional[Sequence[Dict[str, Any]]] = None, other_docs: Iterable[str] = (),
             older_docs: Iterable[str] = (), *, today_year: Optional[int] = None) -> Optional[Dict[str, Any]]:
    """The key measures of the project's tables: {periods, rows, tables, left_out} or None. `keys`: the
    key documents ({doc_id, name, priority}). `other_docs`: documents set aside as another company's or
    as a comparison study: their tables are never read. `older_docs`: older versions of a document:
    never read. Never raises: a table that cannot be read is skipped."""
    ty = today_year or date.today().year
    try:
        from ..tabular import service as TS
        if not TS.supports_tables(store):
            return None
        catalog = TS.list_tables(store)
    except Exception:  # noqa: BLE001
        return None
    kd = {k["doc_id"]: k for k in (keys or []) if k.get("doc_id")}
    other, older = {str(d) for d in other_docs or ()}, {str(d) for d in older_docs or ()}
    n_other = n_older = 0
    found: List[Dict[str, Any]] = []
    for t in sorted(catalog, key=lambda x: (x["doc_id"], str(x.get("sheet") or ""), x["sql_name"])):
        if t["doc_id"] in other or t["doc_id"] in older:
            # counted from the catalog alone (its cells are never read): a table with two year columns
            try:
                if len({c["name"] for c, _p in _period_cols(t, ty)}) >= 2:
                    if t["doc_id"] in other:
                        n_other += 1
                    else:
                        n_older += 1
            except Exception:  # noqa: BLE001
                pass
            continue
        try:
            s = scan(store, t, ty)
        except Exception:  # noqa: BLE001
            continue
        if s is not None:
            found.append(s)
    left = {"partial_periods": sum(s["partial"] for s in found), "statement_lines": sum(s["statement"] for s in found),
            "headcount_rows": sum(s["headcount"] for s in found), "not_measures": sum(s.get("other", 0) for s in found),
            "other_company_tables": n_other,
            "older_version_tables": n_older, "repeated_rows": 0, "earlier_years": 0, "more_rows": 0}
    found = [s for s in found if any(r["cells"] for r in s["rows"])] if found else found
    if not found:
        if any(left[k] for k in _LEFT_KEYS):
            return {"periods": [], "rows": [], "tables": [], "left_out": left}
        return None

    def rank(s: Dict[str, Any]):
        k = kd.get(s["table"]["doc_id"])
        return (0 if s["named"] else 1, 0 if k else 1, int((k or {}).get("priority") if (k or {}).get("priority") is not None else 9),
                -sum(1 for r in s["rows"] if r["cells"]), -s["years"], -s["version"], s["table"]["sql_name"])
    found.sort(key=rank)
    rows: Dict[str, Dict[str, Any]] = {}
    order: List[str] = []
    used: List[Dict[str, Any]] = []
    for s in found:
        t = s["table"]
        k = kd.get(t["doc_id"])
        document = (k or {}).get("name") or _docname(t)
        added = 0
        seen: set = set()
        for r in s["rows"]:
            if not r["cells"]:
                continue
            if r["key"] in seen:
                # cg237: one label twice in ONE table is two measures (of two sites, segments, products)
                # the label alone cannot tell apart: the first stands, the next is counted, never shown
                # as another document's value of the first
                left["repeated_rows"] = left.get("repeated_rows", 0) + 1
                continue
            seen.add(r["key"])
            row = rows.get(r["key"])
            if row is None:
                row = {"_id": _id_of(r["key"]), "key": r["key"], "label": r["label"], "unit": r["unit"], "cells": {},
                       "also": [], "from": "table"}
                rows[r["key"]] = row
                order.append(r["key"])
            elif r["label"] != row["label"] and r["label"] not in row["also"] and len(row["also"]) < MAX_ALSO:
                row["also"].append(r["label"])
            if not row.get("unit") and r["unit"]:
                row["unit"] = r["unit"]
            for year, cell in sorted(r["cells"].items()):
                _put(row, f"FY{year}", _fact(row, cell, t, document, year))
            added += 1
        if added:
            used.append({"document": document, "doc_id": t["doc_id"], "sheet": t.get("sheet"), "rows": added,
                         "role": "named" if s["named"] else "found"})
    raw = [rows[k] for k in order]
    out = _finish(raw, used, dict(left), ty)
    out["_raw"] = {"rows": raw, "tables": used, "left_out": left}         # `combine` caps once, after the text is in
    return out


def _finish(rows: List[Dict[str, Any]], used: List[Dict[str, Any]], left: Dict[str, Any], ty: int) -> Dict[str, Any]:
    """Periods (the newest `MAX_YEARS` fiscal years), the 24-row cap, the page's row shape."""
    years = sorted({int(p[2:]) for r in rows for p in r["cells"]})
    shown = years[-MAX_YEARS:]
    left["earlier_years"] = len(years) - len(shown)
    keep = {f"FY{y}" for y in shown}
    out_rows = []
    for r in rows:
        cells = {p: f for p, f in r["cells"].items() if p in keep}
        if not cells:
            continue
        out_rows.append({**r, "cells": cells})
    left["more_rows"] = max(0, len(out_rows) - MAX_ROWS)
    out_rows = out_rows[:MAX_ROWS]
    periods = []
    for y in shown:
        pid = f"FY{y}"
        bases = {(r["cells"][pid].get("basis")) for r in out_rows if pid in r["cells"]}
        periods.append({"id": pid, "label": pid, "year": y, "part": "FY", "basis": next(iter(bases)) if len(bases) == 1 else None})
    rows_out = []
    for r in out_rows:
        rows_out.append({"id": "km:" + r["_id"], "label": r["label"], "unit": r.get("unit"),
                         "cells": {p["id"]: r["cells"].get(p["id"]) for p in periods},
                         "also": list(r.get("also") or []), "from": r.get("from", "table"), "key": r["key"]})
    return {"periods": periods, "rows": rows_out, "tables": used, "left_out": left}


# ── the text answers, merged into the same list ──────────────────────────────────────────

_NOT_YEAR = re.compile(r"(?i)\b(?:jan|feb|mar|apr|may|jun|jul|aug|sep|sept|oct|nov|dec)[a-z]*\b|\bq[1-4]\b|\bh[12]\b|"
                       r"\bquarter\b|\bmonth\w*\b|\bytd\b|\bltm\b|\bweek\w*\b")
_LEFT_KEYS = ("partial_periods", "statement_lines", "headcount_rows", "not_measures", "other_company_tables",
              "older_version_tables", "repeated_rows")


def _answer_period(a: Dict[str, Any], ty: int) -> Optional[Tuple[int, Optional[str]]]:
    """(fiscal year, basis) of a text answer, or None when its period is not a fiscal year (a month, a
    quarter, a half, year to date). A future year, or a quote that looks ahead, is a forecast, never an actual."""
    from . import factsheet as F
    period = str(a.get("period") or "")
    p = PNL.parse_period(period, ty)
    if p is not None and p["part"] == "FY" and p["year"]:
        year, basis = p["year"], p["basis"]
    elif p is not None:
        return None
    else:
        ys = set(F._years_in(period))
        if len(ys) != 1 or _NOT_YEAR.search(period):
            return None
        year, basis = next(iter(ys)), None
    stated = str(a.get("basis") or "").casefold()
    if stated in ("budget", "forecast"):
        basis = stated
    if F.is_forecast(a) or year > ty:
        basis = basis if basis in ("budget", "forecast") else "forecast"
    elif basis is None and year < ty:
        basis = "actual"
    return year, basis


# cg237: a text answer that is not the business's own measured result: a target or an ambition, a
# market's, a competitor's or a peer's figure, a covenant or a threshold. Read from the quote (and the
# name), every build, so answers kept under an earlier check are held to it too.
_NOT_OWN_QUOTE = re.compile(
    r"(?i)\b(?:targets?|targeted|targeting|aims?|aimed|aiming|ambitions?|ambitious|goals?|objectives?|"
    r"aspires?|aspiration\w*|intends?|plans? to|seeks? to|strives? to|wants? to|"
    r"competitors?|competition|peers?|peer group|benchmarks?|industry average|market average|sector average|"
    r"covenants?|thresholds?|must not exceed|not to exceed|at least|no more than|"
    r"ziel\w*|anvisiert\w*|angestrebt\w*|wettbewerb\w*|objectifs?|vise\w*|concurren\w*)\b")
_MARKET = re.compile(r"(?i)\b(?:market|markt|march(?:é|e))\b")
_SHARE = re.compile(r"(?i)\b(?:share|anteil|part)\b|marktanteil")


def not_own_measure(a: Dict[str, Any]) -> bool:
    """A text answer that states a target, a market's, a competitor's or a covenant's figure."""
    q, name = str(a.get("quote") or ""), str(a.get("name") or "")
    if _NOT_OWN_QUOTE.search(q):
        return True
    if _MARKET.search(name) and not _SHARE.search(name):
        return True                                   # "market growth", "market volume": not the company's
    return bool(re.search(r"(?i)\b(?:the|this|our) market (?:grow|grew|is|was|size|volume|reach|expand)", q)) and \
        not _SHARE.search(name)


_YEAR_END = re.compile(r"(?i)\b(?:31(?:st)?\.?\s*(?:december|dec\.?|dezember|décembre|diciembre|dicembre)|31[./]12[./]?|"
                       r"year[- ]end|end of (?:the )?(?:year|fy|fiscal year|financial year)?|jahresende|fin d'année)\s*,?\s*(?:fy\s*)?(\d{4})\b")


def _corrected_period(row: Optional[Dict[str, Any]], corr: set, a: Dict[str, Any], unit: Any) -> Optional[Tuple[int, Optional[str]]]:
    """cg239: the fiscal year a correction is for when its period is no fiscal year: the one cell of the
    measure whose figure the correction names, else a date at the year's end ("31 December 2025")."""
    if row is not None and corr:
        hits = [p for p, c in row["cells"].items() if any(same_value(c, {"value": str(r), "unit": unit}) for r in corr)]
        if len(hits) == 1:
            return int(hits[0][2:]), row["cells"][hits[0]].get("basis")
    m = _YEAR_END.search(str(a.get("period") or ""))
    return (int(m.group(1)), "actual") if m else None


def _km_replaces(c: Dict[str, Any], corr: set, cell: Dict[str, Any], unit: Any) -> bool:
    """`F.replaces` for a key-measure cell (the old figure matched with its unit as well)."""
    from . import factsheet as F
    src = cell.get("source") or {}
    o = {"value": cell.get("value"), "doc_id": src.get("doc_id"), "document": src.get("document"), "quote": src.get("quote")}
    if corr and any(same_value(cell, {"value": str(r), "unit": unit}) for r in corr) and o["doc_id"] != c.get("doc_id"):
        return not F._stale(c.get("document"), o["document"]) and not same_value(cell, {"value": str(c.get("value")), "unit": unit})
    return F.replaces(c, o, corr)


def combine(base: Optional[Dict[str, Any]], recs: Dict[str, Dict[str, Any]], keys: Sequence[Dict[str, Any]],
            *, today_year: Optional[int] = None) -> Optional[Dict[str, Any]]:
    """The table rows (`measures`) and the text answers of the key documents as ONE list. The same measure
    (`key_of`) and year is one cell: the table's figure stands, a key document's different figure is kept
    beside it (`also`), never averaged. A text-only measure follows the table rows. Answers whose period
    is not a fiscal year, or whose name is a statement line, are counted and not shown. Returns the
    section (no `_raw`) or None when nothing is left."""
    import copy
    from . import page as PG
    ty = today_year or date.today().year
    order = {k["doc_id"]: (k.get("priority", 9), i) for i, k in enumerate(keys)}
    names = {k["doc_id"]: k["name"] for k in keys}
    answers: List[Dict[str, Any]] = []
    for did, rec in recs.items():
        if did not in order:
            continue                                  # only the key documents (a call is never one)
        for a in rec.get("answers") or []:
            if a.get("id") == "key_measures":
                answers.append({**a, "doc_id": did, "document": names.get(did, did)})
    answers.sort(key=lambda a: (order[a["doc_id"]], int(a.get("start") or 0)))
    raw = copy.deepcopy((base or {}).get("_raw") or {"rows": [], "tables": [], "left_out": {}})
    left = {k: 0 for k in _LEFT_KEYS + ("earlier_years", "more_rows")}
    left.update(raw["left_out"])
    rows: Dict[str, Dict[str, Any]] = {r["key"]: r for r in raw["rows"]}
    order_keys: List[str] = [r["key"] for r in raw["rows"]]
    used = list(raw["tables"])
    corrections: Dict[Tuple[str, str], Tuple[Dict[str, Any], set]] = {}
    for a in answers:
        name = " ".join(str(a.get("name") or "").split())
        if not name:
            continue
        num, unit = PG.split_value(a.get("value"), a.get("unit"))
        if not re.search(r"\d", num or ""):
            continue
        label, own_unit = row_unit(name, None)
        unit = unit or own_unit
        why = excluded_reason(name, unit)
        if why:
            left["headcount_rows" if why == "headcount" else "statement_lines"] += 1
            continue
        if not_own_measure(a):
            left["not_measures"] += 1
            continue
        from . import factsheet as F
        if F.asked_not_stated(a):                  # cg239: a figure asked in a question is no figure
            left["not_measures"] += 1
            continue
        corr = F.correction_of(a)
        pr = None if F.part_year_quote(a.get("quote")) else _answer_period(a, ty)
        if pr is None and corr is not None:      # cg239: a correction dated at the year's end, or naming a cell's figure
            pr = _corrected_period(rows.get(key_of(label)), corr, a, unit)
        if pr is None:
            left["partial_periods"] += 1
            continue
        year, basis = pr
        key = key_of(label)
        row = rows.get(key)
        if row is None:
            row = {"_id": _id_of(key), "key": key, "label": label, "unit": unit, "cells": {}, "also": [], "from": "text"}
            rows[key] = row
            order_keys.append(key)
        if not row.get("unit") and unit:
            row["unit"] = unit
        pid = f"FY{year}"
        f: Dict[str, Any] = {"id": f"km:{row['_id']}:{pid}", "slot": f"km|{row['_id']}|{pid}",
                             "value": num, "period": pid, "source": PG.source(a)}
        if unit:
            f["unit"] = unit
        if basis:
            f["basis"] = basis
        cur = row["cells"].get(pid)
        held = corrections.get((key, pid))
        if cur is not None and corr is not None and _km_replaces(a, corr, cur, unit):
            # cg238/cg239: a later document corrects the figure: it is the cell, the old figure stays reachable
            f["corrected_by"] = [{**{k: cur[k] for k in ("value", "unit") if cur.get(k)}, "by": a["document"], "source": cur["source"]}]
            row["cells"][pid] = f
            corrections[(key, pid)] = (a, corr)
        elif cur is not None and held is not None and corr is None and _km_replaces(held[0], held[1], f, unit):
            # cg239: the corrected figure read AFTER its correction is not a rival either
            cur.setdefault("corrected_by", []).append({**{k: f[k] for k in ("value", "unit") if f.get(k)}, "by": held[0]["document"], "source": f["source"]})
        else:
            _put(row, pid, f)
            if corr is not None and row["cells"].get(pid) is f:
                corrections[(key, pid)] = (a, corr)
        if not any(u["doc_id"] == a["doc_id"] for u in used):
            used.append({"document": a["document"], "doc_id": a["doc_id"], "sheet": None, "rows": 1, "role": "text"})
    out = _finish([rows[k] for k in order_keys], used, left, ty)
    if not out["rows"] and not any(out["left_out"].get(k) for k in _LEFT_KEYS):
        return None
    return out


def without_measures(rows: List[Dict[str, Any]], km: Optional[Dict[str, Any]],
                     hidden: Iterable[str] = ()) -> List[Dict[str, Any]]:
    """The model's passage rows for the P&L (`t_financials`) minus those that are a key measure the
    section lists under the same name and are no statement line ("Order intake", "Order backlog"): a
    measure is not a P&L line (every year of it goes: a year the key measures do not show is not a P&L
    figure either). Revenue, EBITDA and every other statement line stay. cg237: never for a row the
    person called "not a key measure" (`hidden` row ids): it stays where it was."""
    gone = set(hidden or ())
    have = {r["key"] for r in (km or {}).get("rows") or [] if r.get("key") and r.get("id") not in gone}
    if not have:
        return rows
    out = []
    for r in rows:
        fl = r.get("fields") or {}
        m = str(fl.get("metric") or "")
        if m and key_of(m) in have and not PNL.line_of_label(m) and not excluded_reason(m, fl.get("unit")):
            continue
        out.append(r)
    return out
