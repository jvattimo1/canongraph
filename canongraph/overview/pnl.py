"""cg185 — the Overview's P&L, read from the tables themselves. NO call to a model.

The engine keeps every spreadsheet / CSV / ruled-PDF table as a typed SQL table with a catalog row and
the source cell of every value (`canongraph/tabular/`). A P&L that sits in a workbook is therefore
read here from its cells: `pnl(store, keys) -> {periods, lines, tables, left_out} | None`, every
number cited to its cell. Deterministic (the same store gives the same bytes) and cheap (the catalog,
one label column per candidate table, and the cells of the tables used); `build.collect` runs it once
per build, never on a GET.

  * PERIODS. `parse_period` reads a column header: a full year (`2024`, `FY24`, `FY 2024/25`,
    `2024A`, `Budget 2025`, `Ist 2024`), a last-twelve-months column (`LTM Jun-25`), or a part
    (`H1 2025`, `Q3 2025`, `Dec-24`, `YTD`). {year, part: FY|LTM|H1|H2|Q1..Q4|month|YTD, basis:
    actual|budget|forecast|None}. No marker = actual for a year that is over, unknown otherwise
    (shown without a basis label; never guessed). Only FY and LTM columns feed the page; the rest are
    counted (`left_out.partial_periods`).
  * LINES. A fixed list (`LINES`, with a group each). A row label becomes a line through a lexicon of
    generic accounting terms (`LEXICON`: English, German, French and a little Spanish/Italian) on the
    normalised label; a label matching two lines, or none, is not mapped; ratio rows ("% of sales",
    "margin", "growth") and adjusted figures are never taken for the amount.
  * CELLS. {value (as stored), raw (as written), document, doc_id, table, sheet, page, cell address,
    char span, unit, basis, scope}. The unit is read from the title, the headers and the row label
    ("EUR k", "$m", "in thousands"); unknown stays None. A cell is taken from the best table that has
    it; another table's different value is kept as `also` with its own citation.
  * YOY is `(b - a) / |a|` for consecutive shown years of one unit and one basis family, worked out
    here (`yoy_computed`), not stated by any document.
"""
from __future__ import annotations

import re
import unicodedata
from datetime import date
from typing import Any, Dict, Iterable, List, Optional, Sequence, Tuple

MAX_YEARS = 5
MIN_LINES_FOR_TABLE = 3        # matched lines for a table to count as a P&L
MIN_LINES_FOR_YEAR = 3         # lines a year needs to be shown
MAX_ALSO = 3
MAX_TABLE_ROWS = 1500          # a P&L is not a ledger
LABEL_COLUMNS = 3              # leading text columns tried as the line label

# ── lines ────────────────────────────────────────────────────────────────────────────────

# (id, label, group), in display order
LINES: Tuple[Tuple[str, str, str], ...] = (
    ("net_sales", "Net sales", "revenue"),
    ("cogs", "Cost of goods sold", "cost"),
    ("gross_profit", "Gross profit", "profit"),
    ("sales", "Sales", "opex"),
    ("marketing", "Marketing", "opex"),
    ("sales_marketing", "Sales and marketing", "opex"),
    ("r_and_d", "R&D", "opex"),
    ("g_and_a", "G&A", "opex"),
    ("it", "IT", "opex"),
    ("finance", "Finance", "opex"),
    ("hr", "HR", "opex"),
    ("personnel", "Personnel costs", "opex"),
    ("operations", "Operations", "opex"),
    ("other_opex", "Other operating expenses", "opex"),
    ("total_opex", "Total operating expenses", "opex"),
    ("ebitda", "EBITDA", "profit"),
    ("d_and_a", "Depreciation and amortisation", "profit"),
    ("ebit", "EBIT", "profit"),
    ("net_income", "Net income", "profit"),
    ("capex", "Capex", "other"),
    ("headcount", "Headcount", "other"),
)
LINE_ORDER = {i: n for n, (i, _l, _g) in enumerate(LINES)}
LINE_INFO = {i: (lab, grp) for i, lab, grp in LINES}
# cg187: lines that are a cost (their change on the year is a change of its size, whatever the sign)
COST_LINES = frozenset({i for i, _l, g in LINES if g in ("cost", "opex")} | {"d_and_a", "capex"})
FUNCTION_LINES = ("marketing", "r_and_d", "g_and_a", "it", "hr", "finance", "operations")
# a statement has each of these once: a second one at the same standing starts another statement
BLOCK_LINES = ("net_sales", "gross_profit", "ebitda", "ebit", "net_income", "total_opex")

# Generic accounting vocabulary only, per line. Natural spelling: the same normaliser folds both.
LEXICON: Dict[str, Tuple[str, ...]] = {
    "net_sales": (
        "net sales", "sales", "revenue", "revenues", "net revenue", "net revenues", "turnover",
        "net turnover", "sales revenue", "sales revenues", "revenue from sales", "operating revenue",
        "operating revenues", "net sales revenue", "total net sales", "total sales",
        "umsatz", "umsatzerlöse", "umsatzerlose", "nettoumsatz", "nettoumsatzerlöse", "erlöse",
        "umsatzerlöse netto", "gesamtumsatz", "betriebsleistung",
        "chiffre d'affaires", "chiffre d'affaires net", "ventes", "ventes nettes",
        "produits d'exploitation", "ventas", "ventas netas", "ingresos", "cifra de negocios",
        "fatturato", "ricavi", "ricavi netti"),
    "cogs": (
        "cost of goods sold", "cost of sales", "cost of revenue", "cost of revenues", "cost of goods",
        "cogs", "cost of products sold", "cost of materials", "materials cost", "material costs",
        "direct costs", "direct cost", "cost of services", "cost of sales and services",
        "materialaufwand", "wareneinsatz", "herstellungskosten", "herstellkosten", "umsatzkosten",
        "materialkosten", "aufwendungen für roh-, hilfs- und betriebsstoffe",
        "coût des ventes", "coût d'achat des marchandises vendues", "achats consommés",
        "coût de revient", "costo del venduto", "costo de ventas", "coste de ventas"),
    "gross_profit": (
        "gross profit", "gross result", "gross income", "gross profit on sales",
        "rohertrag", "rohgewinn", "bruttoergebnis", "bruttoergebnis vom umsatz", "bruttogewinn",
        "marge brute", "résultat brut", "utile lordo", "beneficio bruto"),
    "sales": (
        "sales expenses", "sales expense", "sales costs", "sales cost", "selling expenses",
        "selling expense", "selling costs", "selling cost", "selling", "sales department",
        "sales and distribution", "distribution costs", "distribution expenses",
        "vertrieb", "vertriebskosten", "vertriebsaufwand", "vertriebsaufwendungen",
        "frais commerciaux", "coûts commerciaux", "frais de vente"),
    "marketing": (
        "marketing", "marketing expenses", "marketing costs", "marketing expense", "marketing cost",
        "advertising", "advertising and promotion", "advertising expenses",
        "marketingkosten", "werbung", "werbekosten", "werbeaufwand", "publicité",
        "frais de marketing", "frais de publicité"),
    "sales_marketing": (
        "sales and marketing", "sales & marketing", "selling and marketing", "marketing and sales",
        "s&m", "sales and marketing expenses", "vertrieb und marketing", "marketing und vertrieb",
        "vente et marketing", "marketing et ventes"),
    "r_and_d": (
        "research and development", "r&d", "r & d", "research & development", "r&d expenses",
        "r&d costs", "research and development expenses", "research and development costs",
        "development costs", "product development", "research",
        "forschung und entwicklung", "f&e", "fue", "f+e", "entwicklungskosten", "entwicklung",
        "forschungskosten", "recherche et développement", "r et d", "frais de r&d",
        "investigación y desarrollo", "ricerca e sviluppo"),
    "g_and_a": (
        "general and administrative", "g&a", "general & administrative", "general and administrative expenses",
        "administrative expenses", "administration", "admin", "general administration",
        "administration costs", "administrative costs", "general expenses", "general and admin",
        "verwaltungskosten", "verwaltung", "allgemeine verwaltungskosten", "verwaltungsaufwand",
        "verwaltungsaufwendungen", "allgemeine verwaltung",
        "frais généraux", "frais administratifs", "frais généraux et administratifs",
        "frais d'administration", "gastos generales", "gastos de administración"),
    "it": (
        "it", "it costs", "it cost", "it expenses", "it expense", "information technology",
        "it department", "it and digital", "it & digital", "it services", "information systems",
        "edv", "edv kosten", "it kosten", "it-kosten", "informatik", "informatique",
        "systèmes d'information", "frais informatiques"),
    "finance": (
        "finance", "finance department", "finance function", "finance and accounting",
        "finance & accounting", "accounting", "accounting and finance", "finance and controlling",
        "finance & controlling", "controlling", "finanzen", "finanzwesen", "rechnungswesen",
        "finanzabteilung", "finances", "comptabilité", "service financier"),
    "hr": (
        "hr", "human resources", "hr costs", "hr cost", "hr expenses", "hr department", "hr function",
        "personnel department", "people and culture", "personalabteilung", "personalwesen",
        "ressources humaines", "recursos humanos", "risorse umane"),
    "personnel": (
        "personnel costs", "personnel cost", "personnel expenses", "personnel expense", "staff costs",
        "staff cost", "staff expenses", "employee costs", "employee cost", "employee benefits expense",
        "employee benefit expenses", "employee expenses", "payroll", "payroll costs", "wages and salaries",
        "salaries and wages", "wages", "salaries", "labour costs", "labor costs", "compensation expense",
        "personalaufwand", "personalkosten", "personalaufwendungen", "löhne und gehälter",
        "lohn- und gehaltskosten", "lohnkosten", "gehälter", "frais de personnel", "charges de personnel",
        "masse salariale", "salaires et traitements", "gastos de personal", "costo del personale",
        "costes de personal"),
    "operations": (
        "operations", "operations costs", "operations cost", "operational costs", "operational expenses",
        "production costs", "production cost", "production", "logistics", "logistics costs",
        "supply chain", "manufacturing costs", "manufacturing overhead",
        "betrieb", "produktion", "produktionskosten", "fertigung", "fertigungskosten", "logistik",
        "logistikkosten", "frais de production", "coûts de production", "logistique"),
    "other_opex": (
        "other operating expenses", "other operating expense", "other expenses", "other expense",
        "other costs", "other cost", "other opex", "other operating costs", "miscellaneous expenses",
        "other overheads", "other overhead",
        "sonstige betriebliche aufwendungen", "sonstige aufwendungen", "sonstiger aufwand",
        "übrige aufwendungen", "sonstige kosten",
        "autres charges", "autres charges d'exploitation", "autres frais", "otros gastos",
        "altri costi"),
    "total_opex": (
        "operating expenses", "opex", "operating expense", "operating costs", "operating cost",
        "total operating expenses", "total opex", "total operating costs",
        "betriebsaufwand", "betriebliche aufwendungen", "betriebskosten", "gesamte betriebsaufwendungen",
        "charges d'exploitation", "charges opérationnelles", "frais d'exploitation",
        "gastos operativos", "costi operativi"),
    "ebitda": (
        "ebitda", "ebitda reported", "reported ebitda",
        "earnings before interest taxes depreciation and amortisation",
        "earnings before interest taxes depreciation and amortization",
        "earnings before interest, taxes, depreciation and amortisation",
        "earnings before interest, taxes, depreciation and amortization",
        "operating profit before depreciation and amortisation",
        "operating profit before depreciation and amortization",
        "ebitda in", "ebe", "excédent brut d'exploitation",
        "résultat avant intérêts impôts dépréciations et amortissements"),
    "d_and_a": (
        "depreciation and amortisation", "depreciation and amortization", "d&a", "d & a", "da",
        "depreciation", "amortisation", "amortization", "depreciation & amortisation",
        "depreciation & amortization", "depreciation, amortisation and impairment",
        "depreciation and impairment", "abschreibungen", "abschreibungen auf sachanlagen",
        "abschreibungen und amortisationen", "planmäßige abschreibungen",
        "amortissements", "dotations aux amortissements", "dotations aux amortissements et dépréciations",
        "amortizaciones", "ammortamenti"),
    "ebit": (
        "ebit", "operating profit", "operating income", "operating result", "operating profit ebit",
        "profit from operations", "earnings before interest and taxes", "earnings before interest and tax",
        "betriebsergebnis", "operatives ergebnis", "ergebnis der betriebstätigkeit",
        "résultat d'exploitation", "résultat opérationnel", "resultado de explotación",
        "risultato operativo"),
    "net_income": (
        "net income", "net profit", "net result", "net earnings", "profit for the year",
        "profit for the period", "profit after tax", "net income loss", "net profit loss",
        "result for the period", "result for the year", "earnings after tax", "net profit for the year",
        "jahresüberschuss", "jahresergebnis", "periodenergebnis", "konzernergebnis", "nettoergebnis",
        "ergebnis nach steuern", "jahresüberschuss fehlbetrag",
        "résultat net", "résultat de l'exercice", "bénéfice net", "resultado neto", "utile netto"),
    "capex": (
        "capex", "capital expenditure", "capital expenditures", "capital investment",
        "capital investments", "investment in fixed assets", "investments in fixed assets",
        "purchase of property plant and equipment", "purchases of property plant and equipment",
        "investitionen", "sachinvestitionen", "investitionen in sachanlagen", "investissements",
        "dépenses d'investissement", "inversiones"),
    "headcount": (
        "headcount", "head count", "employees", "number of employees", "fte", "ftes", "total fte",
        "fte employees", "employees fte", "average number of employees", "average headcount",
        "average employees", "number of staff", "workforce",
        "mitarbeiter", "anzahl mitarbeiter", "mitarbeiterzahl", "beschäftigte",
        "anzahl der mitarbeiter", "durchschnittliche mitarbeiterzahl",
        "effectifs", "effectif", "nombre d'employés", "nombre de salariés", "plantilla",
        "dipendenti"),
}

# ── normalising a row label ──────────────────────────────────────────────────────────────

_RATIO = re.compile(
    r"%|\bpercent|\bpct\b|\bmargins?\b|\bgrowth\b|\bwachstum\b|\bcroissance\b|\bratio\b|\bquote\b|"
    r"\bquota\b|\byoy\b|\by\s?o\s?y\b|\byear on year\b|\bvariance\b|\bdelta\b|\bchange\b|"
    r"\bper (?:employee|share|fte|head|unit)\b|\bdays\b|\bturnover (?:rate|ratio)\b|\bshare of\b|"
    r"\bin ?% of\b|\bas a\b|\bindex\b|\brate\b|\bconversion\b|\bgrowing\b")
_QUALIFIER = re.compile(
    r"\badjusted\b|\badj\b|\bunderlying\b|\bnormali[sz]ed\b|\bpro ?forma\b|\bbereinigt|\bajust|"
    r"\bexcl\b|\bexcluding\b|\bexcept\b|\bbefore exceptional|\bone[- ]?offs?\b|\brun[- ]?rate\b|"
    r"\bpre[- ]?ifrs\b|\blike[- ]for[- ]like\b|\blfl\b|\borganic\b|\bpr[eé]vision\b|\bnormalis")
_TOTAL = re.compile(r"\b(?:total|totals|gesamt|gesamte|summe|sum|subtotal|sub total|net total)\b")
_LEAD = re.compile(r"^(?:\s|[\W_]|\d+[.)]|less|plus|add|minus|of which|thereof|davon|dont|abzgl|zzgl|"
                   r"abzüglich|zuzüglich)+", re.I)
_BRACKET = re.compile(r"[\(\[]([^\)\]]*)[\)\]]")
_FOOT = re.compile(r"[¹²³⁴⁵⁶⁷⁸⁹⁰*†‡]+")


def _fold(s: Any) -> str:
    t = unicodedata.normalize("NFKD", str(s or "").casefold().replace("ß", "ss"))
    return "".join(ch for ch in t if not unicodedata.combining(ch))


def _clean(s: str) -> str:
    """A folded label as plain words: '&' is 'and', punctuation is a space, digits at the end (a
    footnote) and the words total / gesamt / summe are dropped."""
    s = s.replace("&", " and ").replace("+", " and ")
    s = re.sub(r"[^a-z0-9% ]+", " ", s)
    s = _TOTAL.sub(" ", s)
    s = re.sub(r"\s\d{1,2}\s*$", " ", s + " ")
    return " ".join(s.split())


def _norm_phrase(p: str) -> str:
    return _clean(_fold(p))


_PHRASES: Dict[str, str] = {}
for _line, _ps in LEXICON.items():
    for _p in _ps:
        _k = _norm_phrase(_p)
        assert _PHRASES.get(_k, _line) == _line, f"lexicon phrase {_p!r} is on two lines"
        _PHRASES[_k] = _line


def is_ratio_label(label: Any) -> bool:
    return bool(_RATIO.search(_fold(label)))


def line_candidates(label: Any) -> List[str]:
    """The lines a row label may be (sorted, distinct): [] = none, 2+ = ambiguous. Ratio rows and
    adjusted figures give []."""
    f = _fold(label)
    if not f.strip() or _RATIO.search(f) or _QUALIFIER.search(_FOOT.sub(" ", f)):
        return []
    f = _FOOT.sub(" ", f)
    parts = [_BRACKET.sub(" ", f)] + [m.group(1) for m in _BRACKET.finditer(f)]
    found = set()
    for p in parts:
        p = _LEAD.sub("", _clean(p)).strip()
        if p in _PHRASES:
            found.add(_PHRASES[p])
    return sorted(found)


def line_of_label(label: Any) -> Optional[str]:
    """The one line a label stands for, or None (none or ambiguous). A bare 'Sales' is net sales."""
    c = line_candidates(label)
    return c[0] if len(c) == 1 else None


def _is_bare_sales(label: Any) -> bool:
    f = _fold(label)
    parts = [_BRACKET.sub(" ", _FOOT.sub(" ", f))]
    return any(_LEAD.sub("", _clean(p)).strip() in ("sales", "umsatz") for p in parts) and \
        line_candidates(label) == ["net_sales"]


_COMPONENT = re.compile(r"^[\W_\d]*(?:of which|thereof|whereof|davon|dont)\b")


def _tier(label: Any) -> int:
    """cg187: how a row stands for its line: 0 a component ('of which ...'), 2 a total, 1 plain."""
    f = _fold(label).strip()
    if _COMPONENT.match(f):
        return 0
    return 2 if _TOTAL.search(f) else 1


def map_rows(labels: Sequence[Any], numeric: Optional[Sequence[Any]] = None) -> List[Optional[str]]:
    """The line of each row label of one table (None = not mapped). A bare 'Sales' is the sales
    FUNCTION when the table gives its revenue another name, or lists function costs and neither cost
    of sales nor gross profit. cg187: a line is taken from ONE row: a total row before a plain one
    before a component ('of which ...'); a line repeated at the same standing marks a second
    statement in the sheet, and only the first block is read (see below).
    `numeric`: which rows hold a number (a heading row without one is not a candidate)."""
    cand = [line_candidates(x) for x in labels]
    out: List[Optional[str]] = [c[0] if len(c) == 1 else None for c in cand]
    if numeric is not None:
        out = [o if numeric[i] else None for i, o in enumerate(out)]
    bare = [i for i, x in enumerate(labels) if out[i] == "net_sales" and _is_bare_sales(x)]
    if bare:
        other_rev = any(o == "net_sales" and i not in bare for i, o in enumerate(out))
        have = {o for o in out if o}
        funcs = len(have & set(FUNCTION_LINES))
        as_function = other_rev or (funcs >= 2 and not ({"cogs", "gross_profit"} & have))
        if as_function:
            for i in bare:
                out[i] = "sales"
    def by_line() -> Dict[str, List[int]]:
        got: Dict[str, List[int]] = {}
        for i, o in enumerate(out):
            if o is not None:
                got.setdefault(o, []).append(i)
        return got

    # A sheet that repeats a RESULT line (net sales, gross profit, EBITDA, EBIT, net income, total
    # operating expenses) at the same standing holds several statements one under another (segments
    # with no total, actual above budget, two currencies). Taking each line's first row could mix
    # them: block one has no EBITDA, so EBITDA came from block two. Only the FIRST block is read:
    # everything from the first repeated result row down is left out. Whether that block is the
    # company's is decided where statements are compared (its net sales against the stated revenue
    # and the other documents), not here.
    cut: Optional[int] = None
    for o, idx in by_line().items():
        if o not in BLOCK_LINES or len(idx) < 2:
            continue
        top = max(_tier(labels[i]) for i in idx)
        same = [i for i in idx if _tier(labels[i]) == top]
        if len(same) > 1 and (cut is None or same[1] < cut):
            cut = same[1]
    if cut is not None:
        for i in range(cut, len(out)):
            out[i] = None
    # Within the block: a total row before a plain one before a component. A COST line that still
    # has two rows of the same standing (personnel under cost of sales and again under
    # administration) has no single row that is its amount: it stays unmapped.
    for o, idx in by_line().items():
        if len(idx) < 2:
            continue
        top = max(_tier(labels[i]) for i in idx)
        keep = [i for i in idx if _tier(labels[i]) == top]
        for i in idx:
            if i != keep[0] or len(keep) > 1:
                out[i] = None
    return out


# ── periods ──────────────────────────────────────────────────────────────────────────────

_MONTHS = {"jan": 1, "feb": 2, "mar": 3, "apr": 4, "may": 5, "mai": 5, "jun": 6, "jul": 7, "aug": 8,
           "sep": 9, "sept": 9, "oct": 10, "okt": 10, "nov": 11, "dec": 12, "dez": 12,
           "janv": 1, "fev": 2, "mars": 3, "avr": 4, "juin": 6, "juil": 7, "aout": 8, "mrz": 3,
           "ene": 1, "dic": 12}
_MON_RX = r"(?:jan|feb|mar|apr|may|mai|jun|jul|aug|sep|sept|oct|okt|nov|dec|dez|janv|fev|avr|juin|juil|aout|mrz|ene|dic|mars)[a-z]*"
_BASIS_WORDS = (
    ("actual", r"actuals?|act|ist|r[eé]el(?:le)?s?|reported"),
    ("budget", r"budget(?:ed)?|bud|plan|soll|planned"),
    ("forecast", r"forecast|fcst|fc|prognose|pr[eé]vision|estimate[ds]?|est|projected|proj|outlook|"
                 r"estimated|expected"),
)
_FLAG = {"a": "actual", "b": "budget", "p": "budget", "f": "forecast", "e": "forecast"}
_YEAR_MIN, _YEAR_MAX = 1990, 2060


def _year2(s: str) -> Optional[int]:
    n = int(s)
    if len(s) == 4:
        return n if _YEAR_MIN <= n <= _YEAR_MAX else None
    return 2000 + n if n < 70 else 1900 + n


def _basis_in(t: str) -> Tuple[Optional[str], str]:
    """(basis named by a word in `t`, `t` without that word)."""
    for b, rx in _BASIS_WORDS:
        m = re.search(rf"(?<![a-z]){rx}(?![a-z])", t)
        if m:
            return b, (t[:m.start()] + " " + t[m.end():]).strip()
    return None, t


def parse_period(label: Any, today_year: Optional[int] = None) -> Optional[Dict[str, Any]]:
    """{year, part, basis, id} for a column header that names a period, else None. `part` is FY,
    LTM, H1, H2, Q1..Q4, month or YTD. See the module docstring for the grammar."""
    if label is None:
        return None
    raw = str(label).strip()
    if not raw or len(raw) > 48:
        return None
    ty = today_year or date.today().year
    t = " ".join(_fold(raw).replace("_", " ").split())
    t = re.sub(r"[\(\)\[\]]", " ", t)
    t = " ".join(t.split())
    basis, t2 = _basis_in(t)

    def out(year, part, b, pid):
        if b is None and part in ("FY", "LTM") and year is not None and year < ty:
            b = "actual"
        return {"year": year, "part": part, "basis": b, "id": pid, "label": raw}

    # year to date
    if re.search(r"\bytd\b|\byear to date\b|\bkumuliert\b", t):
        ym = re.search(r"(?<!\d)(\d{4}|\d{2})(?!\d)", t2)
        return out(_year2(ym.group(1)) if ym else None, "YTD", basis, "YTD")
    # last twelve months
    if re.search(r"\b(?:ltm|ttm|l12m|last twelve months|last 12 months)\b", t):
        mm = re.search(rf"({_MON_RX})[\s./'-]*(\d{{4}}|\d{{2}})", t2)
        ym = re.search(r"(?<!\d)(\d{4})(?!\d)", t2)
        year = _year2(mm.group(2)) if mm else (_year2(ym.group(1)) if ym else None)
        if year is None:
            return None
        pid = f"LTM {mm.group(1)[:3].title()}-{str(year)[2:]}" if mm else f"LTM {year}"
        return out(year, "LTM", basis, pid)
    # halves, quarters
    h = re.search(r"(?<![a-z0-9])(?:h|hy|s)([12])(?![0-9])|(?<![0-9])([12])h(?![a-z])|\b([12])(?:st|nd) half\b|"
                  r"\bhalbjahr\s*([12])\b|\b([12])\.? halbjahr\b|\bsemestre\s*([12])\b", t2)
    q = re.search(r"(?<![a-z0-9])q([1-4])(?![0-9])|(?<![0-9])([1-4])q(?![a-z])|\b([1-4])(?:st|nd|rd|th) quarter\b|"
                  r"\bquarter\s*([1-4])\b|\b([1-4])\.? quartal\b|\btrimestre\s*([1-4])\b", t2)
    if h or q:
        m = h or q
        n = next(g for g in m.groups() if g)
        rest = (t2[:m.start()] + " " + t2[m.end():])
        ym = re.search(r"(?<!\d)(\d{4})(?!\d)", rest) or re.search(r"(?:fy|[/'\s-])\s*(\d{2})(?!\d)", rest)
        year = _year2(ym.group(1)) if ym else None
        return out(year, ("H" if h else "Q") + n, basis, ("H" if h else "Q") + n)
    # a month: Dec-24, Dec 2024, 2024-12, 12/2024
    m = re.fullmatch(rf"({_MON_RX})[\s./'-]*(\d{{4}}|\d{{2}})", t2)
    if m:
        return out(_year2(m.group(2)), "month", basis, "month")
    m = re.fullmatch(r"(\d{4})\s*[-/.]\s*(\d{1,2})", t2)
    if m and 1 <= int(m.group(2)) <= 12 and not (len(m.group(2)) == 2 and int(m.group(2)) == (int(m.group(1)) + 1) % 100):
        return out(_year2(m.group(1)), "month", basis, "month")
    m = re.fullmatch(r"(\d{1,2})\s*[-/.]\s*(\d{4})", t2)
    if m and 1 <= int(m.group(1)) <= 12:
        return out(_year2(m.group(2)), "month", basis, "month")
    # a full year: [FY|GJ|CY] 2024 | 2024/25 | FY24, with a trailing flag (2024A) or a basis word
    flag = None
    core = t2
    fm = re.fullmatch(r"(.*?\d)\s*([abpfe])", core)
    if fm:
        flag, core = _FLAG[fm.group(2)], fm.group(1)
    fm = re.fullmatch(r"([abpfe])\s*(.*)", core) if flag is None and re.fullmatch(r"[abpfe]\s*(?:fy)?\s*\d.*", core) else None
    if fm and re.search(r"\d", fm.group(2)):
        flag, core = _FLAG[fm.group(1)], fm.group(2)
    m = re.fullmatch(r"(?:(fy|gj|cy|year|jahr|geschaeftsjahr|exercice|ex|ejercicio)\.?\s*)?'?(\d{4}|\d{2})"
                     r"(?:\s*[/-]\s*(\d{4}|\d{2}))?", core.strip())
    if not m:
        return None
    pre, a, b2 = m.group(1), m.group(2), m.group(3)
    if len(a) == 2 and not (pre or flag or basis):
        return None
    year = _year2(a)
    if b2:
        y2 = _year2(b2)
        if year is None or y2 is None:
            return None
        if y2 not in (year + 1,):
            return None
        year = y2
    if year is None:
        return None
    return out(year, "FY", basis or flag, f"FY{year}")


# ── units ────────────────────────────────────────────────────────────────────────────────

_CURW = r"eur|usd|gbp|chf|sek|nok|dkk|pln|jpy|cad|aud|czk|huf|ron|cny|inr|brl|mxn|zar"
_CURS = {"€": "EUR", "$": "USD", "£": "GBP", "¥": "JPY"}
_CUR_ANY = re.compile(rf"(?<![a-z])[tk]?({_CURW})(?![a-z])|([€$£¥])|\b(euros?|dollars?|pounds?)\b")
_CUR_WORD = {"euro": "EUR", "euros": "EUR", "dollar": "USD", "dollars": "USD", "pound": "GBP", "pounds": "GBP"}
_C = rf"(?:{_CURW}|[€$£¥]|euros?|dollars?)"
_SC_BN = re.compile(rf"(?<![a-z0-9]){_C}\s?(?:bn|b)(?![a-z])|\bbillions?\b|\bmrd\b|\bmilliards?\b|[€$£]\s?bn\b")
_SC_M = re.compile(rf"(?<![a-z0-9])(?:m|mn|mio|mm)\.?\s?{_C}(?![a-z])|(?<![a-z0-9]){_C}\s?(?:m|mn|mio|mm)(?![a-z0-9])|"
                   rf"[€$£¥]\s?(?:m|mn)(?![a-z])|\bmillions?\b|\bmio\b|\bmillionen\b|\bmln\b|\(\s?m\s?\)|\bin m\b|\bmillones\b|\bmilioni\b")
_SC_K = re.compile(rf"(?<![a-z0-9])[tk]\s?{_C}(?![a-z])|(?<![a-z0-9]){_C}\s?[tk](?![a-z0-9])|[€$£¥]\s?k(?![a-z])|"
                   r"\bthousands?\b|\btsd\b|\btausend\b|'000|’000|\b000s?\b|\(\s?k\s?\)|\bin k\b|\bmilliers\b|"
                   r"\bmiles de\b|\bmigliaia\b")


def unit_of(*texts: Any, fallback_currency: Optional[str] = None) -> Optional[str]:
    """"EUR k", "USD m", "EUR", "k" or None, from the first of `texts` that says something. Never
    assumed: nothing stated is None."""
    cur: Optional[str] = None
    scale: Optional[str] = None
    for tx in texts:
        t = _fold(tx)
        if not t.strip():
            continue
        if cur is None:
            m = _CUR_ANY.search(t)
            if m:
                cur = (m.group(1) or "").upper() or _CURS.get(m.group(2) or "") or _CUR_WORD.get(m.group(3) or "")
        if scale is None:
            for s, rx in (("bn", _SC_BN), ("m", _SC_M), ("k", _SC_K)):
                if rx.search(t):
                    scale = s
                    break
        if cur and scale:
            break
    cur = cur or fallback_currency
    if cur and scale:
        return f"{cur} {scale}"
    return cur or scale


_SCALE_X = {"k": 1e3, "m": 1e6, "bn": 1e9}


def _scale_of(unit: Optional[str]) -> Optional[float]:
    if not unit:
        return None
    last = unit.split()[-1]
    return _SCALE_X.get(last)


def _currency_of(unit: Optional[str]) -> Optional[str]:
    if not unit:
        return None
    first = unit.split()[0]
    return None if first in _SCALE_X else first


# ── scope ────────────────────────────────────────────────────────────────────────────────

_GROUP = re.compile(r"\bconsolidated\b|\bgroup\b|\bkonzern\b|\bgruppe\b|\bgroupe\b|\bkonsolidiert")
_SEGMENT = re.compile(r"\bsegments?\b|\bregions?\b|\bregional\b|\bdivisions?\b|\bdivisional\b|\bbusiness units?\b|"
                      r"\bgeograph|\bcountr(?:y|ies)\b|\bentit(?:y|ies)\b|\bsubsidiar|\bbereich\b|\bsparte\b|"
                      r"\bsegmente\b|\bby (?:product|customer|market)\b")


def scope_of(*texts: Any) -> Optional[str]:
    t = _fold(" ".join(str(x or "") for x in texts))
    if _SEGMENT.search(t):
        return "segment"
    if _GROUP.search(t):
        return "group"
    return None


# ── reading the tables ───────────────────────────────────────────────────────────────────

class _Table:
    def __init__(self, t):
        self.t = t
        self.used = False


def _is_num(v: Any) -> bool:
    return isinstance(v, (int, float)) and not isinstance(v, bool) and v == v and abs(v) != float("inf")


def _version(t: Dict[str, Any]) -> int:
    m = re.search(r":v(\d+)$", str(t.get("document_version_id") or ""))
    return int(m.group(1)) if m else 0


def _scan(store, conn, t: Dict[str, Any], today_year: int) -> Tuple[Optional[_Table], Dict[str, int]]:
    """Is this catalog table a P&L? (its period columns, its label column, its rows' lines)."""
    cols = t["columns"]
    stats = {"has_periods": 0}
    from . import state as _ST
    if _ST.illustrative(t.get("sheet"), t.get("title"), t.get("caption")):
        return None, stats                       # cg228: a sheet headed as an illustration or example is no statement
    pcols: List[Tuple[Dict[str, Any], Dict[str, Any]]] = []
    for c in cols:
        p = parse_period(c.get("label"), today_year)
        if p is not None and c.get("type") in ("REAL", "INTEGER"):
            pcols.append((c, p))
    if len({c["name"] for c, _p in pcols}) < 2:
        tbt = _scan_transposed(conn, t, today_year)         # cg238: the years run down the rows
        if tbt is not None:
            stats["has_periods"] = 1
        return tbt, stats
    stats["has_periods"] = 1
    first_p = min(cols.index(c) for c, _p in pcols)
    pnames = {c["name"] for c, _p in pcols}
    lcands = [c for c in cols[:first_p] if c.get("type") == "TEXT" and c["name"] not in pnames][:LABEL_COLUMNS]
    if not lcands or int(t.get("row_count") or 0) > MAX_TABLE_ROWS:
        return None, stats
    sel = ", ".join(['"_row"'] + [f'"{c["name"]}"' for c in lcands])
    pcol_sql = " OR ".join(f'"{c["name"]}" IS NOT NULL' for c, _p in pcols)
    kind = any(r[1] == "_kind" for r in conn.execute(f'PRAGMA table_info("{t["sql_name"]}")'))
    rows = conn.execute(f'SELECT {sel}, ' + ('"_kind"' if kind else "NULL") +
                        f', ({pcol_sql}) FROM "{t["sql_name"]}" ORDER BY "_row" LIMIT {MAX_TABLE_ROWS}').fetchall()
    best = None
    for j, lc in enumerate(lcands):
        labels = [r[1 + j] for r in rows]
        mp = map_rows(labels, [bool(r[-1]) for r in rows])
        n = len({m for m in mp if m})
        if best is None or n > best[0]:
            best = (n, lc, mp, labels)
    n, lc, mp, labels = best
    if n < MIN_LINES_FOR_TABLE:
        return None, stats
    tb = _Table(t)
    tb.label_col = lc
    tb.periods = pcols
    tb.rowmap = {}
    unmatched = ratio = 0
    for r, line, lab in zip(rows, mp, labels):
        has_num = bool(r[-1])
        if line:
            tb.rowmap[int(r[0])] = (line, str(lab))
        elif has_num and str(lab or "").strip():
            unmatched += 1
    tb.matched = len(tb.rowmap)
    tb.unmatched = unmatched
    tb.lines = {m for m in mp if m}
    return tb, stats


# ── a statement laid out the other way: the years down the rows, the lines across (cg238) ──

MAX_TRANSPOSED_ROWS = 80       # a table of years is short; a ledger with a date column is not one
MIN_LINES_TRANSPOSED = 4       # a statement says its net sales and a result, over at least four lines
_OWN_SCALE = re.compile(r"\d\s*(?:k|m|mm|mn|b|bn|mio|mrd|tsd)\.?\s*$", re.I)


def _period_of_value(v: Any, ty: int) -> Optional[Dict[str, Any]]:
    """The period a row's first cell names ('2024', 'FY2024A', 2024.0), else None."""
    if v is None or isinstance(v, bool):
        return None
    if isinstance(v, float):
        if v != v or v != int(v):
            return None
        v = int(v)
    return parse_period(str(v), ty)


def _header_line(label: Any) -> Optional[Tuple[str, Optional[str], bool]]:
    """(line, basis named in the header, written with a prefix) for the header of a LINE column, or
    None. A header that is a line ('Net sales', 'EBITDA (EUR m)') is the line; 'Net sales Budget' is
    that line on the budget basis; a header another heading was carried onto ('Domestic Net sales')
    is the line only as a last resort (the caller drops it when it is not alone)."""
    f = _fold(label)
    if not f.strip() or _RATIO.search(f):
        return None
    c = line_candidates(label)
    if len(c) == 1:
        return c[0], None, False
    if c:
        return None
    b, rest = _basis_in(" ".join(re.sub(r"[^a-z0-9%&' ]+", " ", f).split()))
    if b and rest:
        c = line_candidates(rest)
        if len(c) == 1:
            return c[0], b, False
    words = " ".join(re.sub(r"[^a-z0-9%&' ]+", " ", f).split()).split()
    for i in range(1, min(3, len(words) - 1) + 1):
        c = line_candidates(" ".join(words[i:]))
        if len(c) == 1:
            return c[0], None, True
    return None


def _scan_transposed(conn, t: Dict[str, Any], today_year: int) -> Optional[_Table]:
    """cg238: a P&L whose YEARS run down the rows and whose LINES run across the columns. The period
    column is one of the first two columns and is a column of periods (a year column is in order); the
    line columns are numeric columns whose header is an accounting line. It must read as a STATEMENT
    (net sales, a result line and at least four lines): a table of years by anything else (headcount,
    a capex schedule, a loan amortisation, sales by country) names no such lines and is not read."""
    cols = t["columns"]
    if len(cols) < MIN_LINES_TRANSPOSED + 1 or not 2 <= int(t.get("row_count") or 0) <= MAX_TRANSPOSED_ROWS:
        return None
    for k in (0, 1):
        pc = cols[k]
        if pc.get("type") not in ("INTEGER", "REAL", "TEXT"):
            continue
        rows = conn.execute(f'SELECT "_row", "{pc["name"]}" FROM "{t["sql_name"]}" ORDER BY "_row"').fetchall()
        vals = [(int(r[0]), r[1]) for r in rows if r[1] is not None and str(r[1]).strip() != ""]
        per = [(ri, _period_of_value(v, today_year)) for ri, v in vals]
        got = [(ri, p) for ri, p in per if p is not None]
        if len([1 for _ri, p in got if p["part"] in ("FY", "LTM") and p["year"]]) < 2 or len(got) < 0.75 * len(vals):
            continue
        if pc["type"] in ("INTEGER", "REAL"):
            ys = [p["year"] for _ri, p in got]
            if len(got) != len(vals) or not (ys == sorted(set(ys)) or ys == sorted(set(ys), reverse=True)):
                continue
        line_cols = [c for j, c in enumerate(cols) if j != k and c.get("type") in ("REAL", "INTEGER")
                     and c.get("unit") != "%"]
        labels = [c.get("label") for c in line_cols]
        direct = map_rows(labels, [True] * len(labels))
        colmap: Dict[str, Tuple[str, Optional[str], str]] = {}
        for c, d in zip(line_cols, direct):
            if d:
                colmap[c["name"]] = (d, None, str(c.get("label")))
        have = {v[0] for v in colmap.values()}
        extra: Dict[Tuple[str, Optional[str]], List[Tuple[Dict[str, Any], bool]]] = {}
        for c, d in zip(line_cols, direct):
            if d or not str(c.get("label") or "").strip():
                continue
            h = _header_line(c.get("label"))
            if h and h[0] not in have:
                extra.setdefault((h[0], h[1]), []).append((c, h[2]))
        for (ln, b), items in extra.items():
            if len(items) != 1:
                continue                      # two columns for one line: nothing says which is the amount
            c, pre = items[0]
            if pre and sum(1 for (l2, _b2) in extra if l2 == ln) > 1:
                continue
            colmap[c["name"]] = (ln, b, str(c.get("label")))
        lines = {v[0] for v in colmap.values()}
        stmt = {ln for ln in lines if LINE_INFO.get(ln, ("", "other"))[1] != "other"}   # cg239: headcount and capex are no statement lines
        if (len(stmt) < MIN_LINES_TRANSPOSED or "net_sales" not in lines
                or not lines & {"ebitda", "ebit", "gross_profit"}):
            continue
        tb = _Table(t)
        tb.transposed = True
        tb.label_col = pc
        tb.colmap = colmap
        tb.rowperiods = {ri: p for ri, p in got}
        tb.periods = [({"name": f"row{ri}", "label": p["label"]}, p) for ri, p in got]
        tb.rowmap = {}
        tb.matched = len(colmap)
        tb.unmatched = sum(1 for c in line_cols if c["name"] not in colmap and str(c.get("label") or "").strip())
        tb.lines = lines
        return tb
    return None


def _read_table_transposed(store, tb: _Table) -> None:
    """tb.cells for a statement with the years down the rows: one cell per (line column, year row),
    each cited to its real cell. The unit is the column's own (its header, or what its cells state);
    the sheet's title or caption gives it only when the column says nothing; a cell written with its
    own scale ('1.2m') is in base units and the title's scale is never put on it."""
    t = tb.t
    tb.cells = {}
    rows = {ri: p for ri, p in tb.rowperiods.items() if p["part"] in ("FY", "LTM") and p["year"]}
    if not rows:
        return
    ucol = {c["name"]: c.get("unit") for c in t["columns"]}
    # cg239: a table called a budget, plan or forecast ("Budget by year") states that basis for every row
    # that names none (its rows are never actuals)
    ttl = _fold(" ".join(str(x or "") for x in (t.get("title"), t.get("caption"), t.get("sheet"))))
    title_basis = next((b for b, rx in _BASIS_WORDS[1:] if re.search(rf"(?<![a-z0-9])(?:{rx})(?![a-z0-9])", ttl)), None)
    names = list(tb.colmap)
    got = _read_cited(store, t, [tb.label_col["name"]] + names, set(rows))
    for ri, p in sorted(rows.items()):
        row = got.get(ri)
        if row is None:
            continue
        for name, (line, bo, lab) in tb.colmap.items():
            v = row["values"].get(name)
            if not _is_num(v):
                continue
            cit = row["cites"].get(name) or {}
            addr, page = _cell_addr(cit)
            raw = cit.get("raw")
            if _OWN_SCALE.search(str(raw or "")):
                unit = unit_of(lab, ucol.get(name))
                unit = _currency_of(unit) if unit else None
            else:
                unit = unit_of(lab, ucol.get(name), t.get("title"), t.get("caption"), t.get("sheet"))
            if line == "headcount":
                unit = "FTE" if "fte" in _fold(lab) else "employees"
            basis = bo or p["basis"] or title_basis
            tb.cells.setdefault((line, p["year"], p["part"], basis), {
                "value": float(v) if isinstance(v, float) else v,
                "raw": raw if raw is not None else _fmt(v),
                "document": tb.document, "doc_id": t["doc_id"], "table": t["sql_name"],
                "sheet": t.get("sheet"), "page": page if page is not None else t.get("page"),
                "cell": addr, "char_start": cit.get("char_start"), "char_end": cit.get("char_end"),
                "unit": unit, "basis": basis, "scope": tb.scope, "label": lab, "period": p["id"]})


def _cell_addr(c: Dict[str, Any]) -> Tuple[Optional[str], Optional[int]]:
    return c.get("cell") or None, c.get("page")


def fmt(v: Any) -> str:
    return _fmt(v)


def _fmt(v: Any) -> str:
    if isinstance(v, float) and v == int(v) and abs(v) < 1e15:
        return str(int(v))
    if isinstance(v, float):
        return ("%.6f" % v).rstrip("0").rstrip(".")
    return str(v)




# ── one statement is the spine (cg185b) ──────────────────────────────────────────────────

BASIS_ORDER = {"actual": 0, None: 1, "budget": 2, "forecast": 3}
TOL_GROUP = 0.005        # two statements say the same net sales within 0.5% (after scale)
TOL_ANCHOR = 0.01        # a statement matches the stated revenue within 1% (after scale)


def _norm_value(c: Dict[str, Any]) -> Tuple[Optional[float], Optional[str]]:
    """(value in the unit's base scale or None when the scale is unknown, its currency)."""
    s = _scale_of(c.get("unit"))
    return (c["value"] * s if s else None), _currency_of(c.get("unit"))


def _same(a: Dict[str, Any], b: Dict[str, Any], tol: float) -> Optional[bool]:
    """Do two cells say the same number within `tol`? None = cannot be told (a scale unknown on one
    side only, or two currencies): never a guess."""
    na, ca = _norm_value(a)
    nb, cb = _norm_value(b)
    if ca and cb and ca != cb:
        return None
    if na is not None and nb is not None:
        return abs(na - nb) <= tol * max(abs(na), abs(nb), 1e-9)
    if na is None and nb is None and a.get("unit") == b.get("unit"):
        return abs(a["value"] - b["value"]) <= tol * max(abs(a["value"]), abs(b["value"]), 1e-9)
    return None


def _read_table(store, tb: _Table) -> None:
    """tb.cells: {(line, year, part, basis): cell}, the first row of a line standing."""
    t = tb.t
    tb.cells = {}
    if getattr(tb, "transposed", False):
        return _read_table_transposed(store, tb)
    full_cols = [(c, p) for c, p in tb.periods if p["part"] in ("FY", "LTM") and p["year"]]
    if not full_cols:
        return
    hdr_unit = unit_of(t.get("title"), t.get("caption"), t.get("sheet"), tb.label_col.get("label"),
                       fallback_currency=next((c.get("unit") for c, _p in full_cols if c.get("unit")), None))
    got = _read_cited(store, t, [tb.label_col["name"]] + [c["name"] for c, _p in full_cols], set(tb.rowmap))
    for ri, (line, lab) in sorted(tb.rowmap.items()):
        row = got.get(ri)
        if row is None:
            continue
        for c, p in full_cols:
            v = row["values"].get(c["name"])
            if not _is_num(v):
                continue
            cit = row["cites"].get(c["name"]) or {}
            addr, page = _cell_addr(cit)
            unit = unit_of(lab, c.get("label"), fallback_currency=None) or hdr_unit
            if line == "headcount":
                unit = "FTE" if "fte" in _fold(lab) else "employees"
            tb.cells.setdefault((line, p["year"], p["part"], p["basis"]), {
                "value": float(v) if isinstance(v, float) else v,
                "raw": cit.get("raw") if cit.get("raw") is not None else _fmt(v),
                "document": tb.document, "doc_id": t["doc_id"], "table": t["sql_name"],
                "sheet": t.get("sheet"), "page": page if page is not None else t.get("page"),
                "cell": addr, "char_start": cit.get("char_start"), "char_end": cit.get("char_end"),
                "unit": unit, "basis": p["basis"], "scope": tb.scope, "label": lab, "period": p["id"]})


# ── a COMMON-SIZE table is never a statement of money (cg242) ────────────────────────────

# the table's own words say its numbers are shares of revenue
_SHARE_OF_REVENUE = re.compile(
    r"(?i)common[- ]size|%\s*(?:of|vom|der|du|de|des)\s*(?:net\s+|total\s+)?(?:revenues?|sales|turnover|umsatz|umsatzerl\w*|"
    r"chiffre d.affaires)|percent(?:age)?\s+of\s+(?:net\s+|total\s+)?(?:revenues?|sales|turnover)|"
    r"(?:share|proportion)\s+of\s+(?:net\s+|total\s+)?(?:revenues?|sales|turnover)|"
    r"(?:in|as)\s*%\s*(?:of\s+)?(?:net\s+|total\s+)?(?:revenues?|sales|turnover)|prozent\s+(?:vom|des)\s+umsatz\w*|"
    r"en\s*%\s*(?:du\s+)?(?:ca|chiffre d.affaires)")
# cg245: an INDEX table ("Index (2019 = 100)", "basis 100", "indexiert") is no statement of money either
_INDEX_WORDS = re.compile(r"(?i)(?<![^\W_])(?:index(?:ed)?|indices|indexiert|indice|base\s*100|basis\s*100|"
                          r"(?:19|20)\d{2}\s*=\s*100(?:\.0+)?)(?![^\W_])")
COMMON_PERIODS = 3          # a revenue line of 100 needs this many periods to be called common-size
COMMON_TOL = 1e-9


def common_size(tb: "_Table") -> Optional[str]:
    """Why this table is COMMON-SIZE (its numbers are percentages of revenue, not money), or None. The
    reasons (strong evidence only):
      revenue_is_100   the net sales line is 100 (or 1.00) in EVERY period it states, at least three
                       periods, in a table of at least three lines: a table in which revenue is the
                       base. A five-year summary where revenue happens to be 100 in one year is not.
      says_share       the table's title, sheet, caption or label header says its numbers are a share of
                       revenue / sales (common size, % of revenue ...) and no cell is above 100.
      percent_unit     (cg282) every cell of the table carries the unit "%" and none is above 100.
      costs_sum_100    no net sales line, three or more lines of shares whose values sum to 100 in at
                       least two periods (a cost structure) and no cell above 100.
    A table of money beside it (the company's own margin table next to its P&L) is a different table."""
    cells = getattr(tb, "cells", None) or {}
    if not cells:
        return None
    t = tb.t
    lines = {k[0] for k in cells}
    ns = [c["value"] for k, c in cells.items() if k[0] == "net_sales" and _is_num(c["value"])]
    words = " ".join(str(x or "") for x in (t.get("title"), t.get("caption"), t.get("sheet"),
                                              (getattr(tb, "label_col", None) or {}).get("label")))
    # cg245: a table that states a money unit ("EUR k", "in thousands") is money, whatever its values: a small company
    # with flat sales of 100 (thousand) a year is not a table of shares (its own words saying "% of sales" still win)
    money_unit = not _SHARE_OF_REVENUE.search(words) and any(
        _currency_of(c.get("unit")) or _scale_of(c.get("unit")) for c in cells.values() if c.get("unit") not in (None, "%"))
    if not money_unit and _INDEX_WORDS.search(words) and any(abs(abs(c["value"]) - 100.0) < COMMON_TOL
                                                             for c in cells.values() if _is_num(c["value"])):
        return "index"
    if not money_unit and len(lines) >= 3 and len(ns) >= COMMON_PERIODS and (
            all(abs(abs(v) - 100.0) < COMMON_TOL for v in ns) or all(abs(abs(v) - 1.0) < COMMON_TOL for v in ns)):
        return "revenue_is_100"
    vals = [c["value"] for c in cells.values() if _is_num(c["value"])]
    if not vals or len(lines) < 3:
        return None
    small = max(abs(v) for v in vals) <= 100.5
    # cg282: every cell is a percentage (its own unit says so): a table of shares, whatever its title says
    if small and all(c.get("unit") == "%" for c in cells.values() if _is_num(c["value"])):
        return "percent_unit"
    if small and _SHARE_OF_REVENUE.search(words):
        return "says_share"
    if not ns and small and not money_unit:
        by_col: Dict[Tuple[int, str, Any], float] = {}
        for (ln, y, part, b), c in cells.items():
            if _is_num(c["value"]) and ln not in ("headcount", "capex"):
                by_col[(y, part, b)] = by_col.get((y, part, b), 0.0) + c["value"]
        if sum(1 for v in by_col.values() if abs(v - 100.0) <= 1.0) >= 2 and \
                all(0 <= c["value"] <= 100 for c in cells.values() if _is_num(c["value"])):
            return "costs_sum_100"
    return None


def common_size_scan(store, doc_ids: Iterable[str], today_year: Optional[int] = None) -> Dict[str, Dict[str, Any]]:
    """{doc_id: {"common": [reasons], "money": n}} for the given documents: how many of their
    statement-shaped tables are common-size and how many are money statements. No call."""
    from ..tabular import service as TS
    want = set(doc_ids)
    out: Dict[str, Dict[str, Any]] = {}
    if not want or not TS.supports_tables(store):
        return out
    ty = today_year or date.today().year
    with TS.read_conn(store) as conn:
        for t in TS.list_tables(store):
            if t["doc_id"] not in want:
                continue
            try:
                tb, _st = _scan(store, conn, t, ty)
                if tb is None:
                    continue
                tb.scope = scope_of(t.get("sheet"), t.get("caption"))
                tb.document = str(t.get("source") or t["doc_id"])
                tb.version = _version(t)
                _read_table(store, tb)
            except Exception:  # noqa: BLE001 - a table that cannot be read gives no evidence
                continue
            rec = out.setdefault(t["doc_id"], {"common": [], "money": 0})
            why = common_size(tb)
            if why:
                rec["common"].append(why)
            elif _is_statement(tb) or tb.cells:
                rec["money"] += 1
    return out


def _net_at(tb: _Table, year: int) -> Optional[Dict[str, Any]]:
    got = [c for (ln, y, part, b), c in tb.cells.items() if ln == "net_sales" and y == year and part == "FY"]
    got.sort(key=lambda c: BASIS_ORDER[c["basis"]])
    return got[0] if got else None


def _is_statement(tb: _Table) -> bool:
    return ("net_sales" in tb.lines and bool(tb.lines & {"ebitda", "ebit", "gross_profit"})
            and tb.matched >= 4 and any(k[0] == "net_sales" for k in tb.cells))


def _years(tb: _Table) -> int:
    return len({(y, part) for (_l, y, part, _b) in tb.cells})


def _rank_d(tb: _Table, kd: Dict[str, Any]):
    k = kd.get(tb.t["doc_id"])
    return (0 if k else 1, int(k.get("priority") if k and k.get("priority") is not None else 9),
            -tb.matched, -_years(tb), -tb.version, tb.t["sql_name"])


def _cluster(tbs: List[_Table], year: int) -> List[List[_Table]]:
    """Statements grouped by their net sales for `year` (within 0.5% after scale); a statement with no
    comparable value stands alone."""
    groups: List[Tuple[Optional[Dict[str, Any]], List[_Table]]] = []
    for tb in sorted(tbs, key=lambda x: x.t["sql_name"]):
        c = _net_at(tb, year)
        for rep, members in groups:
            if c is not None and rep is not None and _same(rep, c, TOL_GROUP):
                members.append(tb)
                break
        else:
            groups.append((c, [tb]))
    return [m for _r, m in groups]


def _spine_choice(found: List[_Table], kd, facts, choice, older, ty) -> Dict[str, Any]:
    """Pick the one table the P&L is read from. Returns {tb, group (tables of its perimeter), how,
    statements, ...}."""
    ok = [tb for tb in found if tb.t["doc_id"] not in older]
    stm = [tb for tb in ok if _is_statement(tb)]
    out: Dict[str, Any] = {"statements": stm, "tables": ok}
    if not stm:
        pool = sorted([tb for tb in ok if tb.cells] or ok or found, key=lambda x: x.rank)
        out.update(tb=pool[0], group=[pool[0]], how="rank", statement=False, ref_year=None, groups=[])
        return out
    # the perimeter groups, by the net sales of the latest actual full year held by 2+ statements
    yrs: Dict[int, int] = {}
    for tb in stm:
        for y in {y for (ln, y, part, b) in tb.cells if ln == "net_sales" and part == "FY"
                  and b in ("actual", None) and (b == "actual" or y < ty)}:
            yrs[y] = yrs.get(y, 0) + 1
    ref = max((y for y, n in yrs.items() if n >= 2), default=max(yrs) if yrs else None)
    groups = _cluster(stm, ref) if ref else [[tb] for tb in sorted(stm, key=lambda x: x.t["sql_name"])]
    by_tb = {id(tb): g for g in groups for tb in g}
    out.update(statement=True, ref_year=ref, groups=groups)

    def best(tbs):
        return sorted(tbs, key=lambda x: _rank_d(x, kd))[0]
    if choice:
        mine = [tb for tb in ok if tb.t["doc_id"] == choice.get("doc_id")
                and (not choice.get("sheet") or tb.t.get("sheet") == choice.get("sheet"))]
        if mine:
            pick = best([tb for tb in mine if _is_statement(tb)] or mine)
            out.update(tb=pick, group=by_tb.get(id(pick), [pick]), how="choice",
                       statement=_is_statement(pick))
            return out
    anch = []
    for f in facts or []:
        if f.get("year") is None or f.get("value") is None:
            continue
        fc = {"value": float(f["value"]), "unit": f.get("unit")}
        if _scale_of(fc["unit"]) is None:
            continue
        for tb in stm:
            c = _net_at(tb, int(f["year"]))
            if c is not None and _same(fc, c, TOL_ANCHOR):
                anch.append((tb, f))
    if anch:
        pick = best([tb for tb, _f in anch])
        f = next(f for tb, f in anch if tb is pick)
        out.update(tb=pick, group=by_tb[id(pick)], how="anchor",
                   anchor={"matched": True, "fact": f.get("fid"), "period": f"FY{f['year']}",
                           "document": f.get("document")})
        return out
    def docs(g):
        return len({tb.t["doc_id"] for tb in g})
    topbest = {id(g): best(g) for g in groups}
    g = sorted(groups, key=lambda g: (-docs(g), -len(g), 0 if any(tb.t["doc_id"] in kd for tb in g) else 1,
                                      topbest[id(g)].rank))[0]
    pick = best(g)
    out.update(tb=pick, group=g, how="consensus",
               consensus={"documents": docs(g), "of": len({tb.t["doc_id"] for tb in stm})})
    return out


def _columns(cells: Dict[Tuple, Dict[str, Any]]):
    """(shown columns [(year, part)], chosen basis per column, id per column) from one table's cells:
    the best basis that has enough lines, the five latest columns."""
    by_col: Dict[Tuple[int, str], Dict[Optional[str], set]] = {}
    for (line, y, part, b) in cells:
        by_col.setdefault((y, part), {}).setdefault(b, set()).add(line)
    chosen: Dict[Tuple[int, str], Optional[str]] = {}
    for col, bases in by_col.items():
        ok = [b for b, ls in bases.items() if len(ls) >= MIN_LINES_FOR_YEAR]
        if ok:
            chosen[col] = sorted(ok, key=lambda b: BASIS_ORDER[b])[0]
    shown = sorted(chosen, key=lambda c: (c[0], 0 if c[1] == "FY" else 1))[-MAX_YEARS:]
    pid: Dict[Tuple[int, str], str] = {}
    for (y, part) in shown:
        if part == "FY":
            pid[(y, part)] = f"FY{y}"
        else:
            c = next((v for k, v in sorted(cells.items(), key=lambda kv: str(kv[0]))
                      if k[1] == y and k[2] == part), None)
            pid[(y, part)] = (c or {}).get("period") or f"LTM {y}"
    return shown, chosen, pid


# ── forecast years from the base-case model (cg228) ──────────────────────────────────────

MAX_FORECAST_YEARS = 3
TIE_SHARE = 0.8          # of the (line, year) cells two statements share, this many are equal within rounding
TIE_LINES = 3            # ... over at least this many different lines
_SCENARIO_NAME = re.compile(
    r"(?i)(?<![a-z0-9])(?:downside|upside|sensitivit\w*|stress\w*|bear|bull|worst|best[- ]case|low[- ]case|high[- ]case|"
    r"budget\w*|szenario|scenario|case|alternative|simulation|what[- ]?if|pessimistic|optimistic)(?![a-z0-9])")
_BASE_NAME = re.compile(r"(?i)(?<![a-z0-9])(?:base|basis|basisfall|base[- ]case|central|reference)(?![a-z0-9])")


def _scenario_table(tb: "_Table") -> bool:
    """A table of a downside, upside, sensitivity, stress, budget or other scenario (by its sheet, title,
    caption or document name); a sheet that says "base case" is the base case."""
    t = tb.t
    txt = " ".join(str(x or "") for x in (t.get("sheet"), t.get("title"), t.get("caption"), tb.document))
    if not _SCENARIO_NAME.search(txt):
        return False
    return not _BASE_NAME.search(txt) or bool(re.search(r"(?i)downside|upside|sensitiv|stress|budget", txt))


def _abs_cell(c: Dict[str, Any]) -> Dict[str, Any]:
    return {**c, "value": abs(c["value"])}


def _in_statement_unit(mc: Dict[str, Any], sp: "_Table", line_id: str) -> Optional[Dict[str, Any]]:
    """cg232: a model's forecast cell in the statement's own unit for that line (the line shows ONE
    unit: a cell in thousands among cells in millions reads a thousand times too large). The model's
    figure as written is kept beside it; a scale that cannot be told gives no cell."""
    target = next((c.get("unit") for k, c in sp.cells.items() if k[0] == line_id and c.get("unit")), None)
    if not target or mc.get("unit") == target:
        return mc
    sm, st = _scale_of(mc.get("unit")), _scale_of(target)
    if not sm or not st:
        return None
    return {**mc, "value": mc["value"] * sm / st, "unit": target, "value_as_written": mc["value"],
            "unit_as_written": mc.get("unit")}


def forecast_extension(found: List["_Table"], sp: "_Table", shown_cols, chosen, older: set, ty: int
                       ) -> Tuple[Optional[Dict[str, Any]], Optional[Dict[str, Any]]]:
    """(extension, left_out). When the statement shows no forecast year and the base-case model (the
    newest version, never a superseded one, a scenario or a budget) has the same lines for later
    years AND ties to the statement on the years they share (the same line and year, the same value
    within rounding, for at least TIE_SHARE of the shared cells over at least TIE_LINES lines), the
    later years: {"table": the model, "cols": [(year, "FY")], "basis": {col: the model's own basis}}.
    No tie: no extension, and `left_out` names the model that has forecast years (a sentence, not
    a figure). Never fills a hole in an actual year (only years after the statement's last)."""
    if any(chosen.get(c) == "forecast" for c in shown_cols):
        return None, None
    last = max((y for y, part in shown_cols if part == "FY"), default=None)
    if last is None:
        return None, None
    sp_lines = {k[0] for k in sp.cells}
    cands = [tb for tb in found if tb is not sp and tb.t["doc_id"] not in older and tb.cells
             and _is_statement(tb) and not _scenario_table(tb)]
    best = None
    note = None
    for tb in sorted(cands, key=lambda x: (-x.version, x.rank)):
        later: Dict[int, Dict[Optional[str], set]] = {}
        for (ln, y, part, b), c in tb.cells.items():
            if part != "FY" or y <= last or ln not in sp_lines or b in ("budget", "actual"):
                continue
            if b is None and y < ty:
                continue                            # a past year with no flag is an actual: no hole is filled
            later.setdefault(y, {}).setdefault(b, set()).add(ln)
        years = sorted(y for y, bs in later.items() if any(len(ls) >= MIN_LINES_FOR_YEAR for ls in bs.values()))
        if not years:
            continue
        shared = ties = 0
        tie_lines: set = set()
        for col in shown_cols:
            y, part = col
            if part != "FY":
                continue
            b = chosen[col]
            for ln in sp_lines:
                a = sp.cells.get((ln, y, part, b))
                if a is None:
                    continue
                m = next((tb.cells[(ln, y, part, mb)] for mb in ("actual", None, b) if (ln, y, part, mb) in tb.cells), None)
                if m is None:
                    continue
                shared += 1
                if _same(_abs_cell(a), _abs_cell(m), TOL_GROUP):
                    ties += 1
                    tie_lines.add(ln)
        if shared and ties / shared >= TIE_SHARE and len(tie_lines) >= TIE_LINES:
            cols, bmap = [], {}
            for y in years[:MAX_FORECAST_YEARS]:
                bs = [b for b, ls in later[y].items() if len(ls) >= MIN_LINES_FOR_YEAR]
                bmap[(y, "FY")] = sorted(bs, key=lambda b: BASIS_ORDER[b])[0]
                cols.append((y, "FY"))
            best = {"table": tb, "cols": cols, "basis": bmap, "ties": ties, "shared": shared}
            break
        note = note or {"document": tb.document, "doc_id": tb.t["doc_id"], "sheet": tb.t.get("sheet"),
                        "years": [f"FY{y}" for y in years[:MAX_FORECAST_YEARS]]}
    return best, (note if best is None else None)


def pnl(store, keys: Optional[Sequence[Dict[str, Any]]] = None, *, today_year: Optional[int] = None,
        facts: Optional[Sequence[Dict[str, Any]]] = None, choice: Optional[Dict[str, Any]] = None,
        older_docs: Optional[Iterable[str]] = None,
        excluded_docs: Optional[Iterable[str]] = None) -> Optional[Dict[str, Any]]:
    """The P&L of ONE statement of the project's tables, or None when no table qualifies.
    `keys`: key documents ({doc_id, name, priority}). `facts`: the revenue the key documents state
    ([{value, unit, year, fid, document}], the anchor). `choice`: {doc_id, sheet} the person chose.
    `older_docs`: documents that are an older version of another (never the spine or an alternative).
    `excluded_docs` (cg201): documents about another company; their tables are not candidates
    (`left_out.other_company_tables`). See the module docstring and `_spine_choice`."""
    from ..tabular import service as TS
    if not TS.supports_tables(store):
        return None
    ty = today_year or date.today().year
    kd = {k["doc_id"]: k for k in (keys or []) if k.get("doc_id")}
    older = set(older_docs or ())
    other_docs = {str(d) for d in excluded_docs or ()}
    n_other = 0
    found: List[_Table] = []
    n_with_periods = 0
    with TS.read_conn(store) as conn:
        for t in TS.list_tables(store):
            if t["doc_id"] in other_docs:
                n_other += 1
                continue
            try:
                tb, st = _scan(store, conn, t, ty)
            except Exception:  # noqa: BLE001 - a table that cannot be read is not a P&L
                continue
            n_with_periods += st["has_periods"]
            if tb is not None:
                found.append(tb)
    if not found:
        return None
    for tb in found:
        t = tb.t
        tb.scope = scope_of(t.get("sheet"), t.get("caption"))
        k = kd.get(t["doc_id"])
        tb.document = (k or {}).get("name") or str(t.get("source") or t["doc_id"]).replace("\\", "/").rsplit("/", 1)[-1]
        full_years = {p["year"] for _c, p in tb.periods if p["part"] in ("FY", "LTM") and p["year"]}
        tb.version = _version(t)
        tb.rank = (0 if k else 1, int((k or {}).get("priority") if (k or {}).get("priority") is not None else 9),
                   0 if tb.scope is None else 1, 1 if t.get("hidden") else 0, -tb.matched, -len(full_years),
                   -tb.version, t["sql_name"])
        try:
            _read_table(store, tb)
        except Exception:  # noqa: BLE001
            tb.cells = {}
    n_common = sum(1 for tb in found if common_size(tb))
    found = [tb for tb in found if not common_size(tb)]       # cg242: a table of shares of revenue is never a statement of money
    if not found:
        return None
    found.sort(key=lambda x: x.rank)
    pick = _spine_choice(found, kd, facts, choice, older, ty)
    sp: _Table = pick["tb"]
    if not sp.cells:
        return None
    shown_cols, chosen, pid = _columns(sp.cells)
    if not shown_cols:
        return None
    fx, fx_note = forecast_extension(found, sp, shown_cols, chosen, older, ty)      # cg228
    fc_set: set = set()
    fm: Optional[_Table] = None
    if fx:
        fm, fc_set = fx["table"], set(fx["cols"])
        for col in fx["cols"]:
            shown_cols = shown_cols + [col]
            chosen[col] = "forecast"
            pid[col] = f"FY{col[0]}"
    grp_ids = {id(tb) for tb in pick["group"]}
    # perimeters: a table with a net sales of its own that differs from the spine's is another one
    def other_perimeter(tb: _Table) -> bool:
        mine = [c for (ln, _y, _p, _b), c in tb.cells.items() if ln == "net_sales"]
        if not mine:
            return False
        if id(tb) in grp_ids:
            return False
        for (ln, y, part, b), c in sp.cells.items():
            if ln != "net_sales":
                continue
            o = tb.cells.get(("net_sales", y, part, b))
            if o is not None and _same(c, o, TOL_GROUP):
                return False
        return True

    def cur(c):
        return _currency_of(c.get("unit"))
    sp_lines = {k[0] for k in sp.cells}
    sp_cur = next((cur(c) for c in sp.cells.values() if cur(c)), None)
    others = [tb for tb in found if tb is not sp and tb.t["doc_id"] not in older]
    fill_tables: Dict[str, int] = {}
    unconfirmed: set = set()                 # lines only a table of unknown perimeter could give
    unconf_src: Dict[str, _Table] = {}       # ... and the best table that states each (cg185c: shown apart)
    neg_costs = any(c["value"] < 0 for (ln, _y, _p, _b), c in sp.cells.items()
                    if ln in COST_LINES and ln != "cogs")      # the statement writes its costs negative

    def cur_ok(tb: _Table, line_id: str) -> bool:
        return any(((line_id, y, part, chosen[(y, part)]) in tb.cells
                    and cur(tb.cells[(line_id, y, part, chosen[(y, part)])]) == sp_cur) for (y, part) in shown_cols)

    lines_out: List[Dict[str, Any]] = []
    contributing: Dict[str, str] = {sp.t["sql_name"]: "spine"}
    for line_id, label, group in LINES:
        cells: Dict[str, Optional[Dict[str, Any]]] = {}
        src_tb: Optional[_Table] = sp if line_id in sp_lines else None
        # cost of sales the statement does not give but whose two ends it does: worked out from them
        derive = line_id == "cogs" and src_tb is None and {"net_sales", "gross_profit"} <= sp_lines
        if src_tb is None and not derive:        # a line the statement lacks: the next best table that may give it
            def klass(x: _Table) -> int:
                # same document; or another document of the statement's perimeter (a statement of
                # its group, or any table stating the same net sales); else the scope is unknown
                if x.t["doc_id"] == sp.t["doc_id"]:
                    return 0
                if id(x) in grp_ids or (any(k[0] == "net_sales" for k in x.cells) and not other_perimeter(x)):
                    return 1
                return 2
            order = sorted(others, key=lambda x: (klass(x), x.rank))
            for tb in order:
                if sp_cur is None:              # cg187: no currency on the statement = no "same currency"
                    break
                if other_perimeter(tb) or not any(k[0] == line_id for k in tb.cells):
                    continue
                if klass(tb) == 2:
                    # A table of ANOTHER document that states no net sales: nothing says it covers
                    # the same business as the statement (a group-wide cost report beside a
                    # carve-out's P&L). Its number is not put into this P&L; it is counted.
                    unconfirmed.add(line_id)
                    if (line_id not in unconf_src and sp_cur is not None and cur_ok(tb, line_id)):
                        unconf_src[line_id] = tb
                    continue
                if not any(((line_id, y, part, chosen[(y, part)]) in tb.cells
                            and cur(tb.cells[(line_id, y, part, chosen[(y, part)])]) == sp_cur)
                           for (y, part) in shown_cols):
                    continue
                src_tb = tb
                break
        for col in shown_cols:
            y, part = col
            b = chosen[col]
            if derive:
                ns_c, gp_c = sp.cells.get(("net_sales", y, part, b)), sp.cells.get(("gross_profit", y, part, b))
                cells[pid[col]] = None
                if ns_c is not None and gp_c is not None and ns_c["unit"] == gp_c["unit"]:
                    v = round(ns_c["value"] - gp_c["value"], 6)
                    v = -v if neg_costs else v
                    cells[pid[col]] = {
                        "value": v, "raw": _fmt(v), "document": sp.document, "doc_id": sp.t["doc_id"],
                        "table": sp.t["sql_name"], "sheet": sp.t.get("sheet"), "page": None, "cell": None,
                        "char_start": None, "char_end": None, "unit": ns_c["unit"], "basis": b, "scope": sp.scope,
                        "label": "Net sales minus gross profit", "period": pid[col], "computed": True,
                        "computed_from": ["net_sales", "gross_profit"],
                        "computed_cells": [x for x in (ns_c.get("cell"), gp_c.get("cell")) if x]}
                continue
            if col in fc_set:                      # cg228: a forecast year of the base-case model, cited to its cell
                mc = fm.cells.get((line_id, y, part, fx["basis"][col])) if line_id in sp_lines else None
                if mc is not None and cur(mc) != sp_cur:
                    mc = None
                if mc is not None:
                    mc = _in_statement_unit(mc, sp, line_id)    # cg232: a model in thousands under a statement in millions
                cells[pid[col]] = ({**mc, "basis": "forecast", "forecast_from_model": True,
                                    "forecast_basis": mc.get("basis")} if mc else None)
                continue
            c = src_tb.cells.get((line_id, y, part, b)) if src_tb is not None else None
            if c is not None and src_tb is not sp and cur(c) != sp_cur:
                c = None
            cell = dict(c) if c else None
            if cell is not None:
                if src_tb is not sp:
                    cell["filled_from_other_table"] = True
                    cell["fill"] = "same_document" if src_tb.t["doc_id"] == sp.t["doc_id"] else "same_perimeter"
                    fill_tables[src_tb.t["sql_name"]] = fill_tables.get(src_tb.t["sql_name"], 0) + 1
                    contributing.setdefault(src_tb.t["sql_name"], "filled")
                # another basis of the same year in the same table, and the same cell in another
                # document of the SAME perimeter, are the alternatives; nothing else is
                also: List[Dict[str, Any]] = []
                for ob in sorted((k[3] for k in src_tb.cells if k[:3] == (line_id, y, part) and k[3] != b),
                                 key=lambda bb: BASIS_ORDER[bb]):
                    also.append(_alt(src_tb.cells[(line_id, y, part, ob)]))
                if src_tb is sp:
                    for o in sorted((x for x in others if id(x) in grp_ids and x.t["doc_id"] != sp.t["doc_id"]),
                                    key=lambda x: x.rank):
                        oc = o.cells.get((line_id, y, part, b))
                        if oc is not None and _differs(cell, oc):
                            also.append(_alt(oc))
                            contributing.setdefault(o.t["sql_name"], "alternative")
                seen_v: set = set()
                dedup = []
                for a in also:
                    k3 = (_fmt(a["value"]), a["table"], a["basis"])
                    if k3 not in seen_v:
                        seen_v.add(k3)
                        dedup.append(a)
                if dedup:
                    cell["also"] = dedup[:MAX_ALSO]
            cells[pid[col]] = cell
        if any(cells.values()):
            yoy, yb = _yoy([(pid[c], c, chosen[c], cells[pid[c]]) for c in shown_cols],
                           magnitude=line_id in COST_LINES)
            ln: Dict[str, Any] = {"id": line_id, "label": label, "group": group, "cells": cells, "yoy": yoy,
                                  "yoy_computed": True}
            if yb:
                ln["yoy_basis"] = yb
            lines_out.append(ln)
    if not lines_out:
        return None
    have = {ln["id"] for ln in lines_out}
    other_costs: List[Dict[str, Any]] = []
    for line_id in sorted((i for i in unconf_src if i not in have), key=lambda i: LINE_ORDER[i]):
        tb = unconf_src[line_id]
        cells2: Dict[str, Optional[Dict[str, Any]]] = {}
        for col in shown_cols:
            c = tb.cells.get((line_id, col[0], col[1], chosen[col]))
            cells2[pid[col]] = dict(c) if c is not None and cur(c) == sp_cur else None
        if not any(cells2.values()):
            continue
        yoy2, yb2 = _yoy([(pid[c], c, chosen[c], cells2[pid[c]]) for c in shown_cols],
                         magnitude=line_id in COST_LINES)
        row: Dict[str, Any] = {"id": line_id, "label": LINE_INFO[line_id][0], "group": LINE_INFO[line_id][1],
                               "cells": cells2, "yoy": yoy2, "yoy_computed": True,
                               "source": {"document": tb.document, "doc_id": tb.t["doc_id"], "sheet": tb.t.get("sheet")}}
        if yb2:
            row["yoy_basis"] = yb2
        other_costs.append(row)
        contributing.setdefault(tb.t["sql_name"], "other_costs")
    if fm is not None and any(c and c.get("forecast_from_model") for ln in lines_out for c in ln["cells"].values()):
        contributing.setdefault(fm.t["sql_name"], "forecast")
    periods = [{"id": pid[c], "label": pid[c], "year": c[0], "part": c[1], "basis": chosen[c], "unit": None}
               for c in shown_cols]
    for p in periods:
        us = {(ln["cells"][p["id"]] or {}).get("unit") for ln in lines_out
              if ln["cells"].get(p["id"]) and ln["id"] != "headcount"}
        p["unit"] = next(iter(us)) if len(us) == 1 else None
    tabs = []
    for tb in found:
        role = contributing.get(tb.t["sql_name"])
        if role is None:
            continue
        tabs.append({"sql_name": tb.t["sql_name"], "document": tb.document, "doc_id": tb.t["doc_id"],
                     "sheet": tb.t.get("sheet"), "matched": tb.matched, "unmatched": tb.unmatched, "role": role})
    tabs.sort(key=lambda x: x["sql_name"])
    stm_all: List[_Table] = pick["statements"]
    stm_list = []
    seen_ds = set()
    for tb in sorted(stm_all, key=lambda x: _rank_d(x, kd)):
        key = (tb.t["doc_id"], tb.t.get("sheet"))
        if key in seen_ds:
            continue
        seen_ds.add(key)
        stm_list.append({"doc_id": tb.t["doc_id"], "document": tb.document, "sheet": tb.t.get("sheet"),
                         "lines": tb.matched, "years": _years(tb), "chosen": tb is sp or key == (sp.t["doc_id"], sp.t.get("sheet"))})
    other_perims = [tb for tb in stm_all if id(tb) not in grp_ids]
    spine: Dict[str, Any] = {"table": sp.t["sql_name"], "document": sp.document, "doc_id": sp.t["doc_id"],
                             "sheet": sp.t.get("sheet"), "statement": bool(pick["statement"]),
                             "how": pick["how"], "candidates": max(0, len(stm_all) - (1 if sp in stm_all else 0))}
    if pick.get("anchor"):
        spine["anchor"] = pick["anchor"]
    if pick.get("consensus"):
        spine["consensus"] = pick["consensus"]
    n_filled = sum(1 for ln in lines_out for c in ln["cells"].values() if c and c.get("filled_from_other_table"))
    return {"periods": periods, "lines": lines_out, "tables": tabs, "spine": spine, "statements": stm_list,
            "other_costs": other_costs,
            "left_out": {"other_company_tables": n_other, "common_size_tables": n_common, "partial_periods": sum(1 for c, p in sp.periods if p["part"] not in ("FY", "LTM")),
                         "unmapped_rows": sp.unmatched + sum(t["unmatched"] for t in tabs if t["role"] == "filled"),
                         "forecast_elsewhere": fx_note,
                         "forecast_from": ({"document": fm.document, "doc_id": fm.t["doc_id"], "sheet": fm.t.get("sheet"),
                                            "years": [f"FY{y}" for y, _p in fx["cols"]]} if fx else None),
                         "other_perimeters": len(other_perims), "filled_cells": n_filled,
                         # lines the statement lacks that only a table of unknown perimeter states
                         "unconfirmed_lines": sorted(unconfirmed - {ln["id"] for ln in lines_out
                                                                    if any(ln["cells"].values())},
                                                     key=lambda i: LINE_ORDER[i])},
            "stats": {"with_periods": n_with_periods, "qualifying": len(found), "statements": len(stm_all),
                      "groups": [len({tb.t["doc_id"] for tb in g}) for g in pick["groups"]],
                      "ref_year": pick.get("ref_year"), "how": pick["how"], "used": len(tabs),
                      "filled_tables": len(fill_tables)}}


_EXPLICIT_NEG = re.compile(r"^[-−–](?:[$€£¥]\s*)?\d")
_EXPLICIT_BRACKETED = re.compile(r"^\(\s*(?:[$€£¥]\s*)?\d[\d.,]*\s*\)$")
_EXPLICIT_POS = re.compile(r"^\+\d")


def _explicit_sign(value: Any) -> Optional[bool]:
    """s1a: the sign the extracted VALUE itself carries (never the quote around it): True when it begins with a
    minus (hyphen-minus, U+2212, en dash) directly before a digit or a currency symbol and a digit, or is one
    bracketed number; False when it begins with a plus directly before a digit; None for anything else."""
    v = str(value if value is not None else "").strip()
    if _EXPLICIT_NEG.match(v) or _EXPLICIT_BRACKETED.match(v):
        return True
    if _EXPLICIT_POS.match(v):
        return False
    return None



def apply_corrections(pn: Optional[Dict[str, Any]], answers: Sequence[Dict[str, Any]]) -> Optional[Dict[str, Any]]:
    """cg238: a later document's correction of a P&L cell wins. `answers`: the key documents' `t_financials`
    answers ({fields: metric, period, value, unit}, quote, document, doc_id, start, end). A correction counts
    here only when it NAMES the old figure and that figure is the cell's (within rounding): the cell then
    shows the corrected figure cited to the correcting sentence, the old cell kept under `corrected_by`
    (never a rival `also`). Another year, another line, a different old figure, a question, a confirmation
    or a forecast figure change nothing."""
    if not pn or not answers:
        return pn
    from . import factsheet as F
    for a in answers:
        fl = a.get("fields") or {}
        old = F.correction_of({**a, "value": fl.get("value"), "period": fl.get("period")})
        if old is None or F.asked_not_stated({**a, "value": fl.get("value")}) or \
                F.is_forecast({**a, "period": fl.get("period"), "basis": fl.get("basis")}):
            continue
        line = line_of_label(fl.get("metric"))
        per = parse_period(fl.get("period"), date.today().year)
        new = sorted(F._readings_of_value(fl.get("value")))
        if not line or per is None or per["part"] != "FY" or not per["year"] or not new:
            continue
        ln = next((x for x in pn["lines"] if x["id"] == line), None)
        pid = f"FY{per['year']}"
        cell = (ln or {}).get("cells", {}).get(pid) if ln else None
        if not cell or cell.get("computed") or cell.get("not_stated"):
            continue
        sc_cell = _scale_of(cell.get("unit")) or 1.0
        sc_ans = _scale_of(unit_of(fl.get("unit"), fl.get("value"))) or sc_cell
        if cell.get("doc_id") == a.get("doc_id") or F._stale(a.get("document"), cell.get("document")):
            continue                                          # cg239: the same document, or an errata older than the statement
        if old and not any(abs(r * sc_ans - abs(cell["value"]) * sc_cell) <= 0.005 * max(abs(r * sc_ans), 1e-9) for r in old):
            continue
        stated = None if line in COST_LINES else _explicit_sign(fl.get("value"))   # s1a: only off a cost line
        sign_flips = (stated is True and cell["value"] > 0) or (stated is False and cell["value"] < 0)
        if not old and (cell.get("corrected_by") or
                        (any(abs(r * sc_ans - abs(cell["value"]) * sc_cell) <= 0.005 * max(abs(r * sc_ans), 1e-9) for r in new)
                         and not sign_flips)):                  # s1a: 3.0 -> -3.0 changes only the sign: not a confirmation
            continue                                         # cg239: one rule with the tiles: an explicit correction naming no old figure replaces the year's cell, never a confirmation or an earlier correction
        v = new[0] * sc_ans / sc_cell
        # s1a: the correction's magnitude takes the cell's sign (as before); an explicitly signed extracted
        # value off a cost line ("-1.2", "(1.2)", "+0.4") sets it instead
        v = abs(v)
        if stated is None:
            stated = cell["value"] < 0
        if stated:
            v = -v
        v = round(v, 6)
        fixed = {k: cell.get(k) for k in ("unit", "basis", "scope", "label", "period")}
        fixed.update(value=v, raw=str(fl.get("value")), document=a.get("document"), doc_id=a.get("doc_id"), table=None,
                     sheet=None, page=None, cell=None, char_start=a.get("start"), char_end=a.get("end"),
                     quote=a.get("quote"), corrected_by=[{**_alt(cell), "by": a.get("document"), "by_doc_id": a.get("doc_id")}])
        ln["cells"][pid] = fixed
        seq = []
        for p in pn["periods"]:
            seq.append((p["id"], (p["year"], p["part"]), p["basis"], ln["cells"].get(p["id"])))
        ln["yoy"], yb = _yoy(seq, magnitude=line in COST_LINES)
        if yb:
            ln["yoy_basis"] = yb
    return pn


def _read_cited(store, t: Dict[str, Any], columns: List[str], want: set) -> Dict[int, Dict[str, Any]]:
    """{table row: {values: {column: value}, cites: {column: citation}}} for the wanted rows, through
    the tabular service (`read_rows(cite=True)`), page by page."""
    from ..tabular import service as TS
    out: Dict[int, Dict[str, Any]] = {}
    offset = 0
    while True:
        res = TS.read_rows(store, t["sql_name"], columns=columns, limit=500, offset=offset, cite=True)
        cols = res["columns"]
        for r in res["rows"]:
            vals = dict(zip(cols, r["values"]))
            ri = int(vals["_row"])
            if ri in want:
                out[ri] = {"values": vals, "cites": {c["column"]: c for c in r.get("citations") or []}}
        offset += len(res["rows"])
        if not res.get("has_more") or not res["rows"] or offset >= MAX_TABLE_ROWS:
            break
    return out


def _alt(c: Dict[str, Any]) -> Dict[str, Any]:
    keep = ("value", "raw", "document", "doc_id", "table", "sheet", "page", "cell", "char_start", "char_end",
            "unit", "basis", "scope", "label")
    return {k: c.get(k) for k in keep}


def _differs(a: Dict[str, Any], b: Dict[str, Any]) -> bool:
    """Do two cells for one line, year and basis say different things? Units are brought to one
    scale when both are known (5% allowed, a table in millions is rounded)."""
    if a["unit"] == b["unit"]:
        return _fmt(a["value"]) != _fmt(b["value"])
    r = _same(a, b, 0.05)
    return (not r) if r is not None else _fmt(a["value"]) != _fmt(b["value"])


def _yoy(seq: List[Tuple[str, Tuple[int, str], Optional[str], Optional[Dict[str, Any]]]],
         magnitude: bool = False) -> Tuple[Dict[str, Optional[float]], Dict[str, str]]:
    """({period: (b - a) / |a|}, {period: "budget vs actual"} where the two bases differ). Against
    the column of the year before, whatever its basis, when the unit is the same; none for an LTM
    column, a missing cell, a unit that differs or a zero base. cg187 `magnitude` (a cost line): a
    cost written as a negative number changes by its size, so -100 -> -120 is +20% as 100 -> 120 is
    (the sign of the change no longer depends on how the sheet writes its costs)."""
    out: Dict[str, Optional[float]] = {}
    labels: Dict[str, str] = {}
    by_year = {c[0]: (pid, b, cell) for pid, c, b, cell in seq if c[1] == "FY"}
    for pid, (y, part), b, cell in seq:
        v = None
        if part == "FY" and cell is not None and (y - 1) in by_year:
            _ppid, pb, pcell = by_year[y - 1]
            if pcell is not None and pcell["unit"] == cell["unit"] and pcell["value"] not in (0, None):
                a, bv = pcell["value"], cell["value"]
                if magnitude and a < 0 and bv <= 0:
                    a, bv = -a, -bv
                v = round((bv - a) / abs(a), 6)
                if b != pb:
                    labels[pid] = f"{b or 'not stated'} vs {pb or 'not stated'}"
        out[pid] = v
    return out, labels
