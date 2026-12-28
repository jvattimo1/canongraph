"""Deterministic table expansion + spine admission (Graph Build 2.0, B3; Design §2.1 steps 4-5).

A mapped table (a mapping SPEC, tabular/mapspec.py — the model's when it verifies, else the
deterministic one) becomes three different things, because a spreadsheet holds three different kinds
of fact and only one of them is a node:

  FIGURES      every measure cell of a row or column that names something that matters becomes an
               OBSERVATION (observations/): subject, measure, period (from the table's axis), basis,
               unit and a citation down to the cell ("Sheet!C17" plus the cell's characters in the
               document text). A "Total" row is the subject's own figure (and, when the rows above it
               are numbers, a check that the mapping read the table right).
  RECORDS      the rows of a business export (opportunities, invoices, contract lines, census rows) are
               RECORDS with typed links — account, owner, partner, stage, loss reason, product, period —
               and numeric values (tabular/records.py). They are queryable and aggregable exactly and
               they are NOT graph nodes.
  SPINE NODES  an entity a column names becomes a node (a finding through `propose`, like every
               extractor's) only when it matters: it is listed in a short table (admission `all`),
               it ranks in the top N by size (`top_n_by`), the memory already has it (`only_existing`
               or any admission), it carries a role (a person whose title is a leadership title), or it
               is a segment the tables report figures for. Everything else stays a link of a record.

Nothing here writes or calls a model; the same table and spec always expand to the same output. A row
the spec marks (`skip_rows`, total / section rows) is never a record or a node; labels such as "Total",
"% of Total", "(000s $)" or "Check" never are either.

THE MAPPING GATE (`verify_spec`). A mapping a model produced is only used after it has been checked
against the table's own rows: the measure columns must hold numbers, the period axis must parse, the
entity columns must hold names, and where the table has a total row or column the rows must add up to
it. A mapping that fails is dropped for the deterministic spec and the reason is reported.

OUTPUT (`expand_table` -> dict): `observations`, `records`, `entities` (admitted spine entities with the
cells that name them), `rows` (for the subject pass), `report`.
"""
from __future__ import annotations

import fnmatch
import os
import re
from typing import Any, Callable, Dict, Iterable, List, Optional, Sequence, Tuple

from . import mapper as M
from . import mapspec as MS
from . import profile as P

EXTRACTOR = "table"
VERSION = 1
MAX_RECORD_FIELDS = 60
TOP_N_DEFAULT = 25
MIN_SHARE = 0.005          # ... or reach an entity under this share of it
COVERAGE = 0.90            # a ranked admission stops once the admitted cover this share of the size
LONG_TABLE = 60            # a table longer than this admits by rank, not wholesale
LEADERSHIP = re.compile(
    r"\b(chief|ceo|cfo|coo|cto|cio|cro|cmo|chro|ciso|president|chair(man|woman|person)?|"
    r"managing\s+director|general\s+counsel|founder|co-?founder|executive\s+director|"
    r"non-?executive|director\s+of\s+\w+|head\s+of|partner|owner)\b", re.IGNORECASE)
_BU_HEADS = {"segment", "business unit", "division", "bu", "line of business", "business line"}
_NUM = (int, float)
_MEASURE_TAIL = re.compile(r"^.*\b(amount|price|value|cost|ratio|rate|balance|unallocated|allocated|"
                          r"number|count|average)\s*$", re.IGNORECASE)
_JUNK_LABEL = re.compile(
    r"^\s*(?:%.*|.*%\s*$|\(.*\)|check|checks|memo|notes?|n/?a|tbc|tbd|other|others|none|unknown|"
    r"variance|difference|diff|delta|average|avg|mean|median|min|max|count|sum|k[p]is?(\s*/\s*metrics)?|"
    r"(?:up|down)sell|cross-?sell|churn|expansion|contraction|renewals?|uplift|attrition|"
    r"[-–—_=*#\s.]*|\d[\d\s.,%$£€()-]*)\s*$", re.IGNORECASE)
_SHARE_CLASS = re.compile(r"^\s*[A-Za-z]\d?(?:-\d)?\s+(?:shares?|options?|preferred|ordinary)\b.*$"
                          r"|^.*\b(?:shares?|options?|preferred|ordinary|warrants?)\s*$"
                          r"|^\s*fully\s+diluted\b.*$", re.IGNORECASE)
_UNITS_LABEL = re.compile(r"^\s*\(?\s*[$£€¥]?\s*(?:000s?|m|k|mm|bn|thousands?|millions?)?\s*[$£€¥]?\s*\)?\s*$",
                          re.IGNORECASE)
_STAGE_HEADS = {"stage", "status", "deal stage", "opportunity stage", "sales stage",
                "stage category", "stage class", "outcome", "result"}
_WON = re.compile(r"\b(closed[\s/-]*won|won|signed|booked|live|active|customer)\b", re.IGNORECASE)
_LOST = re.compile(r"\b(lost|abort|aborted|dead|withdrawn|cancel)", re.IGNORECASE)
_TITLE_HEADS = {"job title", "title", "role", "position", "job role", "designation"}

# role -> relation key candidates, in preference order (first one the memory declares wins)
ROLE_RELS: Dict[str, List[str]] = {
    "customer": ["customer_of"], "vendor": ["supplier_of", "vendor_of"],
    "competitor": ["competitor_of"], "partner": ["partner_of"],
    "investor": ["invested_in", "shareholder_of", "investor_in"],
    "owner": ["works_at"], "contact": ["works_at"], "officer": ["works_at"],
    "company": [],
}


def enabled(topo=None) -> bool:
    """On for a memory whose schema can hold the expansion's output: a diligence-style schema
    (`business_unit` segments) or a deal-flow / pipeline schema (an `opportunity` row type). For
    the latter the rows of an export become RECORDS (and figures), not `opportunity` nodes: the
    exact `query` tool reads them, and the deals themselves stay what the prose and the spine make
    them. `CG_TABLE_EXPAND=on|off` forces it."""
    v = (os.getenv("CG_TABLE_EXPAND") or "auto").strip().lower()
    if v in ("0", "off", "false", "no"):
        return False
    if v in ("1", "on", "true", "yes"):
        return True
    keys = {e.key for e in getattr(topo, "entities", []) or [] if not getattr(e, "retired", False)}
    return "business_unit" in keys or "opportunity" in keys


# ── a table, read through its profile ────────────────────────────────────────────────────────

def slug(s: Any) -> str:
    return re.sub(r"[^a-z0-9]+", "_", str(s).casefold()).strip("_")[:40] or "x"


def num_of(v: Any) -> Optional[float]:
    """The number a cell holds: a number as typed, or text that is exactly one number ("275",
    "$38.5M", "(300)") — never a range, a "+" or a figure with a caveat ("800+", "$25-30M [x]")."""
    if isinstance(v, bool):
        return None
    if isinstance(v, _NUM):
        return v if v == v else None
    if isinstance(v, str) and v.strip():
        from .model import parse_cell
        val, kind, _unit = parse_cell(v)
        if kind in ("int", "real") and isinstance(val, _NUM):
            return val
    return None


def _clean(v: Any) -> str:
    return " ".join(str(v).split()) if v is not None else ""


class Tab:
    """One payload table with its spec, profile and citation helpers."""

    def __init__(self, t: Dict[str, Any], spec: Dict[str, Any], prof: Dict[str, Any]):
        self.t, self.spec, self.prof = t, spec, prof
        self.rows: List[List[Any]] = t.get("rows") or []
        self.cols = prof["cols"]
        self.labels = [c["label"] for c in self.cols]
        self.idx: Dict[str, int] = {}
        for j, lab in enumerate(self.labels):
            self.idx.setdefault(lab, j)
        self.src_rows = t.get("src_rows") or []
        self.src_cols = t.get("src_cols") or []
        self.spans = t.get("spans") or []
        self.kinds = t.get("row_kinds") or []
        self.sheet = t.get("sheet")

    def col(self, label: Optional[str]) -> Optional[int]:
        return self.idx.get(label) if label is not None else None

    def val(self, i: int, j: int) -> Any:
        r = self.rows[i]
        return r[j] if j < len(r) else None

    def addr(self, i: int, j: int) -> str:
        c = self.src_cols[j] if j < len(self.src_cols) else None
        r = self.src_rows[i] if i < len(self.src_rows) else None
        a = f"{c}{r}" if c and r else None
        return f"{self.sheet}!{a}" if self.sheet and a else a or f"r{i + 1}c{j + 1}"

    def span(self, i: int, j: int) -> Optional[Tuple[int, int]]:
        sp = self.spans[i] if i < len(self.spans) else None
        if sp and j < len(sp) and sp[j]:
            return int(sp[j][0]), int(sp[j][1])
        return None

    def row_span(self, i: int) -> Optional[Tuple[int, int]]:
        sp = [s for s in (self.spans[i] if i < len(self.spans) else None) or [] if s]
        return (min(s[0] for s in sp), max(s[1] for s in sp)) if sp else None

    def src_row(self, i: int) -> Optional[int]:
        return self.src_rows[i] if i < len(self.src_rows) else None


_LEGAL_TAIL = re.compile(r"^(ltd|inc|llc|plc|limited|gmbh|corp|corporation|co|sa|ag|bv|nv|pte|pty|lp|llp|"
                         r"l\.p\.|s\.a\.)\.?$", re.IGNORECASE)


def entity_name(v: Any, etype: Optional[str] = None) -> str:
    """The name a cell gives its entity: a descriptor in brackets or after a slash ("Acme Data
    (Registry, Screening)", "Cedarline (Orbis) / Relay Provider") is not part of the name.
    Persons and names that end in a legal suffix are left as written."""
    s = _clean(v)
    if etype == "person" or not s:
        return s
    head, sep, tail = s.partition(" / ")
    if sep and len(head) >= 3:
        s = head.strip()
    m = re.match(r"^(.{3,}?)\s*\((.*?)\)\s*(.*)$", s)
    if m and not (m.group(3) and _LEGAL_TAIL.match(m.group(3).strip())):
        # a short tag ("(TF)", "(UK)") is part of how the company writes its name; a descriptor is
        # longer, or has words after it
        if len(m.group(2)) > 4 or "," in m.group(2) or m.group(3):
            s = m.group(1).strip()
    return s


_ORG_WORDS = re.compile(r"\b(fund|funds|capital|partner(?:s)?|holdings|ltd|limited|llp|lp|l\.p\.|inc|llc|plc|"
                       r"ventures|trust|group|bank|corp|corporation|gmbh|company|co|sa|ag|spv|gp|"
                       r"investments?|equity|management|advisors?|partnership)\b", re.IGNORECASE)


RECORD_NAME_WORDS = 14            # a record column's own names ("ERP Cost Accounting, Master Data, ...")
_CONNECTORS = {"&", "and", "of", "the", "for", "to", "-", "–", "/", "+", "in", "on", "with"}


def lead_name(s: str) -> Optional[str]:
    """A cell that runs a NAME into a sentence ("Berth & Harbour Services Support harbour tolls,
    berths and mooring processes."): the leading run of capitalised words (connectors such as
    "&", "and", "of" inside it), when at least two words long and followed by at least three more
    words that start lowercase. None when the cell does not read that way."""
    toks = str(s or "").split()
    run: List[str] = []
    for k, w in enumerate(toks):
        core = w.strip(",;:()\"'")
        if core[:1].isupper() or core[:1].isdigit() or (core.casefold() in _CONNECTORS and run):
            run.append(w)
            continue
        rest = toks[k:]
        if len(rest) < 3 or not core[:1].islower():
            return None
        while run and run[-1].strip(",;:").casefold() in _CONNECTORS:
            run.pop()
        name = " ".join(run).rstrip(",;:-– ")
        return name if len(name.split()) >= 2 else None
    return None


def record_name(name: str, etype: Optional[str]) -> Optional[str]:
    """The entity name a RECORD column's cell gives its row (the table lists these things, one per
    row): the cell as written when it reads as a name of up to RECORD_NAME_WORDS words, else the
    name it runs into a sentence (`lead_name`), else None."""
    if not name or is_junk_label(name):
        return None
    if M.entity_value_ok(name, etype or "", max_words=RECORD_NAME_WORDS):
        return name
    lead = lead_name(name)
    if lead and not is_junk_label(lead) and M.entity_value_ok(lead, etype or "",
                                                             max_words=RECORD_NAME_WORDS):
        return lead
    return None


def value_type(etype: Optional[str], role: Optional[str], name: str) -> Optional[str]:
    """The type of one cell of an entity column. A column of shareholders / investors (or one a
    mapping typed `fund`: a cap table's holders) lists funds and people together; a cell that reads
    as a personal name (and carries no company word) is a person. Any other column keeps the
    column's type."""
    if ((etype == "organization" and role == "investor") or etype == "fund") and name \
            and not _ORG_WORDS.search(name) and M.entity_value_ok(name, "person") \
            and 2 <= len(name.split()) <= 4:
        return "person"           # a cap table's individual, typed `fund` by its column (fix (b))
    return etype


# ── chart-of-accounts / statement line items (L1 fix round 1, scope addition (a)) ─────────────
# A general-ledger, P&L or balance-sheet row names a LINE of the subject's accounts ("Bank Charges",
# "Salaries", "Deferred Income", "Employers N.I.", "Debtors Control Account", "Cost of sales –
# <product>", "<bank> bank accounts"), never an organization: its figures are the subject's, under
# the line's own measure. Generic accounting vocabulary only, anchored on the whole label (or on
# its head before a " – " / ":" qualifier), so a company named "Harbor Bank" or "Ridge Capital" is
# untouched.
_LINE_WORD = (
    r"(?:accru(?:als?|ed(?:\s+\w+)?)|prepayments?|prepaid(?:\s+\w+)?|deferred(?:\s+\w+)?|"
    r"(?:trade\s+|other\s+|sundry\s+)?(?:debtors?|creditors?|receivables?|payables?)|"
    r"bank(?:\s+(?:charges?|fees?|interest(?:\s+(?:paid|received|payable|receivable))?"
    r"(?:\s*/\s*(?:paid|received))?|loans?|overdrafts?|balances?|accounts?))|"
    r"interest(?:\s+(?:paid|received|payable|receivable|income|expense|charges?))?"
    r"(?:\s*/\s*(?:paid|received))?|"
    r"salar(?:y|ies)|wages?|payroll(?:\s+\w+)?|pensions?(?:\s+costs?)?|bonus(?:es)?|commissions?|"
    r"employers?'?s?\s*(?:n\.?\s?i\.?|national\s+insurance|pension|contributions?)|"
    r"national\s+insurance|social\s+security|staff\s+(?:costs?|welfare|training)|"
    r"depreciation|amorti[sz]ation|impairment|donations?|subscriptions?|rent(?:\s+and\s+rates)?|"
    r"rates|utilities|light\s+(?:and|&)\s+heat|insurance|travel(?:ling)?(?:\s+(?:and|&)\s+"
    r"subsistence)?|subsistence|entertain(?:ing|ment)|telephone(?:\s+(?:and|&)\s+\w+)?|postage|"
    r"stationery|printing(?:\s+(?:and|&)\s+stationery)?|(?:legal|professional|audit|accountancy|"
    r"consultancy|consulting|bank|directors?'?)\s*(?:(?:and|&)\s+\w+\s+)?(?:fees?|remuneration)|"
    r"bad\s+debts?|provisions?(?:\s+for\s+\w+(?:\s+\w+)?)?|vat(?:\s+\w+)?|"
    r"(?:corporation|income|deferred)\s+tax|taxation|paye(?:\s*/\s*ni)?|dividends?(?:\s+\w+)?|"
    r"retained\s+(?:earnings|profits?)|share\s+(?:capital|premium)|(?:other\s+)?reserves?|"
    r"cash(?:\s+at\s+bank(?:\s+and\s+in\s+hand)?|\s+in\s+hand)?|petty\s+cash|inventor(?:y|ies)|"
    r"stocks?|work\s+in\s+progress|wip|(?:fixed|intangible|tangible|current|net)\s+assets?|"
    r"(?:current|long[-\s]term|net)\s+liabilities|goodwill|cost\s+of\s+(?:sales|goods\s+sold|"
    r"revenue)|cogs|gross\s+(?:profit|margin)|operating\s+(?:profit|loss|expenses?|costs?)|"
    r"net\s+(?:profit|loss|income)|turnover|sales|revenues?|other\s+(?:income|expenses?|"
    r"operating\s+income)|sundry(?:\s+\w+)?|sundries|miscellaneous(?:\s+\w+)?|general\s+"
    r"(?:expenses?|overheads?)|overheads?|admin(?:istrative)?\s+expenses?|marketing(?:\s+costs?)?|"
    r"advertising|repairs(?:\s+(?:and|&)\s+maintenance)?|motor\s+expenses?|hire\s+purchase|"
    r"finance\s+(?:leases?|costs?|charges?)|leases?|loans?|directors?'?\s+(?:loans?|current\s+"
    r"accounts?)|suspense(?:\s+account)?|control\s+account|opening\s+balance|closing\s+balance|"
    r"write[-\s]?offs?|exchange\s+(?:gains?|losses?|differences?)|foreign\s+exchange|"
    r"accumulated\s+\w+|capital\s+expenditure|capex|opex|ebitda|ebit)")
_LINE_ITEM = re.compile(rf"^\s*{_LINE_WORD}(?:\s+(?:control\s+)?(?:account|a/c))?\s*$", re.IGNORECASE)
_LINE_TAIL = re.compile(r"\b(?:bank|current|savings|deposit|control|suspense|loan|nominal)\s+"
                        r"(?:accounts?|a/cs?)\s*$", re.IGNORECASE)
_LINE_QUAL = re.compile(r"\s+[-–—:]\s+|\s*:\s*")
_LINE_CODE = re.compile(r"^\s*\d{3,6}\s*[-–—.:]?\s+")        # a nominal code before the name


def is_line_item(v: Any) -> bool:
    """Is this label a chart-of-accounts / P&L / balance-sheet LINE ("Bank Charges", "Employers
    N.I.", "Cost of sales – Harbor Licences", "Lakemere bank accounts", "NA / Other") rather than the
    name of a thing? A label ending in a legal suffix ("… Ltd") is a name."""
    s = _clean(v)
    if not s:
        return False
    s = _LINE_CODE.sub("", s)
    last = s.split()[-1] if s.split() else ""
    if _LEGAL_TAIL.match(last.strip(".,")):
        return False
    if _LINE_ITEM.match(s) or _LINE_TAIL.search(s):
        return True
    head = _LINE_QUAL.split(s, maxsplit=1)[0]
    if head != s and _LINE_ITEM.match(head):
        return True
    parts = [x for x in re.split(r"\s*/\s*", s) if x]
    return len(parts) > 1 and all(_JUNK_LABEL.match(x) for x in parts)     # "NA / Other"


def line_item_column(values: Iterable[Any]) -> bool:
    """A column whose cells are mostly statement lines (a trial balance's account names, a P&L's
    line labels): at least 3 of them and 30% — the column lists lines, not organizations."""
    vals = [v for v in values if isinstance(v, str) and _clean(v)]
    hits = sum(1 for v in vals if is_line_item(v))
    return hits >= 3 and hits >= 0.3 * len(vals)


def is_junk_label(v: Any) -> bool:
    s = _clean(v)
    if not s:
        return True
    return bool(_JUNK_LABEL.match(s) or _UNITS_LABEL.match(s) or M._TOTALISH.match(s)
                or _SHARE_CLASS.match(s) or _MEASURE_TAIL.match(s)
                or s.casefold() in M.GENERIC_VALUES)


def _skip_row(tab: Tab, i: int, label: str) -> Optional[str]:
    """Why row `i` is not a record: 'total' (a total row), 'section' (a heading row), 'skip' (the
    spec marks it), or None."""
    kind = tab.kinds[i] if i < len(tab.kinds) else None
    if kind == "total":
        return "total"
    if kind == "section":
        return "section"
    lab = _clean(label)
    for pat in tab.spec.get("skip_rows") or []:
        if lab and fnmatch.fnmatchcase(lab.casefold(), str(pat).casefold()):
            return "total" if str(pat).casefold().startswith(("total", "grand", "sub")) else "skip"
    if lab and M._TOTALISH.match(lab):
        return "total"
    return None


_GRAND = re.compile(r"^\s*(grand\s+total|totals?)\s*[:\-–]?\s*(\(.*\))?\s*$", re.IGNORECASE)
_NOT_GRAND = re.compile(r"^\s*(sub-?\s*total|sum|average|avg|mean|median|overall|all\s+\w+)\b",
                        re.IGNORECASE)
_TOTAL_HEAD = re.compile(r"^\s*totals?\b\s*(?:of\s+)?", re.IGNORECASE)


def total_role(label: str, total_labels: Sequence[str]) -> Optional[Tuple[str, Optional[str]]]:
    """What a total-like row (or column) label is FOR THE SUBJECT, given every total-like label of
    its table: `("grand", None)` the grand total (the subject's own figure for the table's
    measure), `("measure", m)` the total of a named measure ("Total revenue"), or None — a subtotal
    belongs to its group, an average / sum / "All regions" row is a key figure of nothing, and
    with several "Total <group>" rows and no grand total none of them is the subject's."""
    lab = _clean(label)
    if not lab or _NOT_GRAND.match(lab):
        return None
    if _GRAND.match(lab):
        return ("grand", None)
    if not _TOTAL_HEAD.match(lab):
        return None
    rest = _TOTAL_HEAD.sub("", lab, count=1)
    if rest and _is_measure_label(rest):
        return ("measure", _measure_of(rest))
    plain = [x for x in total_labels if _TOTAL_HEAD.match(_clean(x)) and not _NOT_GRAND.match(_clean(x))]
    if any(_GRAND.match(_clean(x)) for x in total_labels) or len(plain) != 1:
        return None
    return ("grand", None)


# ── the mapping gate ─────────────────────────────────────────────────────────────────────────

def _close(a: float, b: float) -> bool:
    return abs(a - b) <= max(0.01 * max(abs(a), abs(b)), 0.51)


_CURRENCIES = {"USD", "GBP", "EUR", "JPY", "CHF", "AUD", "CAD"}


def _stated_unit(*texts: Any) -> Optional[str]:
    """The currency (or "%") a heading / caption states, or None."""
    for x in texts:
        u = MS._unit_of(str(x or ""), None)
        if u:
            return u
    return None


def _norm_unit(u: Any) -> Optional[str]:
    if u in (None, ""):
        return None
    u = str(u).strip()
    if u.casefold() in ("percent", "pct", "%"):
        return "%"
    return MS._CURRENCY_UNIT.get(u, u.upper())


def stated_scale(*texts: Any) -> int:
    """The scale a heading / caption / sheet name STATES with a scale marker ("($000s)", "'000",
    "(k$)", "$m", "in thousands", "(k)", "mn", "millions", "bn"), else 1 (one vocabulary, shared with
    the deterministic spec: mapspec._scale_of). A bare number ("Top 1000 accounts") is no marker."""
    return MS._scale_of(*texts)


def _is_money(measure: Optional[str], *units: Optional[str]) -> bool:
    """Is this a monetary figure (a caption's "$m" scales it), not a count, %, ratio or score?"""
    from ..observations.measures import normalise_measure
    if any(u in _CURRENCIES or u == "CURRENCY" for u in units if u):
        return True
    if any(u == "%" for u in units if u):
        return False
    if measure:
        m = normalise_measure(str(measure).replace("_", " "))
        return bool(m.resolved and m.unit == "currency")
    return False


def _measure_base(name: Any) -> Optional[str]:
    """The base measure a name or heading resolves to ("Won ARR ($)" -> closed_won_arr), or None."""
    from ..observations.measures import normalise_measure
    if not name:
        return None
    m = normalise_measure(str(name).replace("_", " "))
    return m.measure.split(":")[0] if m.resolved and m.measure else None


def _measures_agree(stated: Optional[str], given: Optional[str]) -> bool:
    if not stated or not given:
        return True
    return stated == given or bool(set(stated.split("_")) & set(given.split("_")))


def _periods_agree(a: str, b: str) -> bool:
    from ..observations.periods import normalise_period
    pa, pb = normalise_period(a), normalise_period(b)
    if not (pa and pa.resolved and pb and pb.resolved):
        return True                                  # nothing to contradict
    x, y = pa.period, pb.period
    return x == y or x.startswith(y) or y.startswith(x)


def _semantic_problems(spec: Dict[str, Any], det: Optional[Dict[str, Any]], tab: "Tab",
                       prof: Dict[str, Any]) -> List[str]:
    """What a mapping says that the table itself contradicts: a currency, scale or measure its
    headings / caption state otherwise, a period that overrides the table's own date column or the
    period its caption / sheet names."""
    probs: List[str] = []
    caption = prof.get("caption") or ""
    context = " ".join(str(x or "") for x in (caption, tab.t.get("title"), tab.sheet))
    units = prof.get("col_units") or []
    for m in spec.get("measures") or []:
        if m.get("columns") == "periods":
            lab = next((c["label"] for c in tab.cols if not c["period"]
                        and re.search(r"[$£€¥%]|000|thousand|million", c["label"], re.I)), "")
            col_unit = next((units[c["i"]] for c in tab.cols if c["period"] and c["i"] < len(units)
                             and units[c["i"]]), None)
            stated_measure = _measure_base(caption)
            what = "the period columns"
        else:
            j = tab.col(m.get("column"))
            if j is None:
                continue
            lab = tab.labels[j]
            col_unit = units[j] if j < len(units) else None
            stated_measure = _measure_base(lab)
            what = f"measure column {lab!r}"
        stated_u = _norm_unit(col_unit) if col_unit else _stated_unit(lab, context)
        given_u = _norm_unit(m.get("unit"))
        if given_u == "CURRENCY" and stated_u in _CURRENCIES:
            given_u = stated_u                   # "a currency": the heading says which
        if stated_u and given_u and stated_u != given_u and (
                stated_u in _CURRENCIES or given_u in _CURRENCIES or "%" in (stated_u, given_u)):
            probs.append(f"{what}: the mapping's currency/unit {given_u} contradicts the heading's {stated_u}")
        # the column's own heading first; a caption / title / sheet scale only for money columns
        want = stated_scale(lab, col_unit)
        own_u = _norm_unit(col_unit) if col_unit else _stated_unit(lab)
        if want == 1 and _is_money(stated_measure or m.get("measure"), given_u, own_u):
            want = stated_scale(context)
        try:
            given_scale = float(m.get("scale") or 1)
        except (TypeError, ValueError):
            given_scale = 1.0
        if given_scale != float(want):
            probs.append(f"{what}: the mapping's scale x{given_scale:g} contradicts the heading's "
                         f"x{want:g}")
        given_measure = _measure_base(m.get("measure")) if m.get("measure") else None
        if not _measures_agree(stated_measure, given_measure):
            probs.append(f"{what}: the mapping's measure {m.get('measure')!r} contradicts the "
                         f"heading's {stated_measure!r}")
    per = spec.get("period") or {}
    dper = (det or {}).get("period") or {}
    if dper.get("axis") == "column" and per.get("axis") not in ("column", "columns"):
        probs.append(f"the period: the table has a date column ({dper.get('column')!r}) the mapping "
                     f"overrides with {per.get('period') or per.get('axis')!r}")
    if per.get("axis") == "sheet" and per.get("period"):
        from ..observations.periods import normalise_period
        for text in (caption, tab.t.get("title"), tab.sheet, prof.get("table_period")):
            pt = normalise_period(str(text)) if text else None
            if pt is not None and pt.resolved and not _periods_agree(str(per["period"]), str(text)):
                probs.append(f"the period {per['period']!r} contradicts the table's own "
                             f"({pt.period}, from {str(text)[:40]!r})")
                break
    return probs


def verify_spec(spec: Dict[str, Any], t: Dict[str, Any], prof: Optional[Dict[str, Any]] = None,
                det: Optional[Dict[str, Any]] = None) -> List[str]:
    """Problems found when a mapping spec is checked against the table's own rows and headings
    (empty = it reads the table right): number-ness of the measure columns; the currency, scale and
    measure each measure column's heading (or the caption / sheet) states; the period axis (a
    period column must parse, a sheet period must not override the table's own date column or
    contradict the period its caption / sheet names); the entity columns; and the total rows
    reconciling, on the mapping's own measure columns, with the rows they sum. `det` is the
    deterministic spec of the table (what its own headings say); computed when not given."""
    prof = prof or P.profile_table(t)
    tab = Tab(t, spec, prof)
    probs: List[str] = []
    n = len(tab.rows)
    if n == 0 or spec.get("kind") in ("layout", "ignore", "glossary"):
        return probs
    if det is None:
        det = MS.build_spec(prof, t.get("rows"), None)
    probs += _semantic_problems(spec, det, tab, prof)

    def numeric_share(j: int) -> Tuple[int, int]:
        vals = [tab.val(i, j) for i in range(n) if tab.kinds[i:i + 1] != ["total"]]
        vals = [v for v in vals if v not in (None, "")]
        return sum(num_of(v) is not None for v in vals), len(vals)

    for m in spec.get("measures") or []:
        if m.get("columns") == "periods":
            continue
        j = tab.col(m.get("column"))
        if j is None:
            probs.append(f"measure column {m.get('column')!r} is not in the table")
            continue
        num, tot = numeric_share(j)
        if tot and num < 0.8 * tot:
            probs.append(f"measure column {m.get('column')!r} is not numeric ({num}/{tot})")
    for lab, ent in (spec.get("entity_columns") or {}).items():
        j = tab.col(lab)
        if j is None:
            probs.append(f"entity column {lab!r} is not in the table")
            continue
        vals = [tab.val(i, j) for i in range(n)]
        vals = [v for v in vals if isinstance(v, str) and v.strip()]
        ok = sum(M.entity_value_ok(v, ent.get("type")) or is_junk_label(v) for v in vals)
        if vals and ok < 0.6 * len(vals):
            probs.append(f"entity column {lab!r} does not hold names of {ent.get('type')}")
    rc = spec.get("record_column")
    if rc is not None and tab.col(rc) is None:
        probs.append(f"record column {rc!r} is not in the table")
    per = spec.get("period") or {}
    if per.get("axis") == "column":
        j = tab.col(per.get("column"))
        if j is None:
            probs.append("the period column is not in the table")
        else:
            vals = [tab.val(i, j) for i in range(n) if tab.val(i, j) not in (None, "")]
            okp = sum(1 for v in vals if _period_text(v) is not None)
            if vals and okp < 0.8 * len(vals):
                probs.append("the period column does not hold periods")
    if per.get("axis") == "columns" and not prof.get("periods") and not prof.get("month_numbers"):
        probs.append("period columns named, none found")
    # totals reconcile: a row LABELLED total against the block of data rows directly above it (or,
    # for a total at the top, directly below it), per numeric measure column. A key-figure row
    # ("Churn", "Logos") is not a sum and is never judged.
    kinds = tab.kinds

    def data_row(i: int) -> bool:
        return not (i < len(kinds) and kinds[i] in ("total", "section"))

    def label_of(i: int) -> str:
        return next((_clean(v) for v in tab.rows[i][:3] if isinstance(v, str) and v.strip()), "")
    totals = [i for i in range(n) if M._TOTALISH.match(label_of(i) or "-")]
    # judged on the columns the MAPPING reads as figures (all numeric columns when it names none
    # or reads the period columns): a total that does not foot on a column the mapping leaves
    # alone says nothing about the mapping
    spec_cols = {tab.col(m.get("column")) for m in spec.get("measures") or [] if m.get("column")}
    spec_cols.discard(None)
    if any(m.get("columns") == "periods" for m in spec.get("measures") or []):
        spec_cols |= {c["i"] for c in tab.cols if c["period"]}
    checked = failed = 0
    for ti in totals[:2]:
        block = []
        k = ti - 1
        while k >= 0 and data_row(k) and not M._TOTALISH.match(label_of(k) or "-"):
            block.append(k)
            k -= 1
        if len(block) < 2:
            k = ti + 1
            block = []
            while k < n and data_row(k) and not M._TOTALISH.match(label_of(k) or "-"):
                block.append(k)
                k += 1
        if len(block) < 2:
            continue
        for j, c in enumerate(tab.cols):
            low = tab.labels[j].casefold()
            if spec_cols and j not in spec_cols:
                continue
            if c["derived"] or c["placeholder"] or "%" in low or "rate" in low or "avg" in low \
                    or "average" in low or c["kind"] not in ("N",):
                continue
            tv = tab.val(ti, j)
            vals = [tab.val(i, j) for i in block]
            if not isinstance(tv, _NUM) or isinstance(tv, bool):
                continue
            if not all(isinstance(v, _NUM) for v in vals if v not in (None, "")):
                continue
            checked += 1
            # the total sums the rows nearest to it — all of the block, or its last few (key
            # figures above the data are in the block but not in the sum)
            run, hit = 0.0, False
            for m_, v in enumerate(vals, 1):
                run += v if isinstance(v, _NUM) else 0
                if m_ >= 2 and _close(run, tv):
                    hit = True
                    break
            if not hit:
                failed += 1
    if checked >= (1 if spec_cols else 2) and failed > 0.5 * checked:
        probs.append(f"the total row does not reconcile with its rows ({failed}/{checked} columns)")
    return probs


def _period_text(v: Any) -> Optional[str]:
    """A cell that names a period (a date, a quarter, a month, a year) -> the text to normalise."""
    if v is None or isinstance(v, bool):
        return None
    if isinstance(v, _NUM):
        if isinstance(v, float) and not v.is_integer():
            return None
        n = int(v)
        return str(n) if 1990 <= n <= 2100 else None
    s = _clean(v)
    if not s:
        return None
    if re.fullmatch(r"\d{4}-\d{2}(-\d{2})?([ T].*)?", s):
        return s[:10]
    return s if P.period_of(s) else None


def choose_spec(det: Dict[str, Any], cached: Dict[str, Any], t: Dict[str, Any],
                prof: Dict[str, Any]) -> Tuple[Dict[str, Any], Optional[str]]:
    """`(spec, reason)`: the cached (model / person) mapping of this layout when it verifies against
    the table's rows, else the deterministic spec and why the mapping was refused. A PERSON's
    mapping is an edit that wins (B2): it is never refused — it is used, and what the gate found
    comes back as the reason (a warning for the table panel)."""
    from . import model_map
    spec = model_map.apply_cached(cached, det) if cached else det
    if spec is det or spec.get("source") == "deterministic":
        return det, None
    probs = verify_spec(spec, t, prof, det=det)
    if probs and spec.get("source") == "person":
        return spec, "; ".join(probs[:3])
    if probs:
        return det, "; ".join(probs[:3])
    return spec, None


# ── observations ─────────────────────────────────────────────────────────────────────────────

def _scale_name(scale: Any) -> Optional[str]:
    try:
        s = float(scale)
    except (TypeError, ValueError):
        return None
    return {1000.0: "thousand", 1e6: "million", 1e9: "billion"}.get(s)


class _Ctx:
    """What the expansion may ask of the memory: `known(type, name)` — the memory has this thing
    already (from any document); `node(type, name)` — it is already a NODE of the spine (not only
    a mention); `others(type, name)` — how many OTHER documents' (not this document's family's)
    table records name it."""

    def cap(self, etype: Optional[str]) -> int:
        return int(self.caps.get(etype or "", MS.ADMISSION_ALL_MAX))

    def __init__(self, known: Optional[Callable[[str, str], bool]] = None,
                 subject: Optional[str] = None, doc_period: Optional[str] = None,
                 types: Optional[set] = None, rels: Optional[Dict[str, Tuple[str, str]]] = None,
                 others: Optional[Callable[[str, str], int]] = None,
                 node: Optional[Callable[[str, str], bool]] = None,
                 caps: Optional[Dict[str, int]] = None,
                 vocab: Optional[Dict[str, Dict[str, Any]]] = None,
                 row_rels: Optional[Dict[str, str]] = None):
        self.caps = dict(caps or {})              # G1: per-type admit cap (spine.admit_cap)
        # cg46 row links (tabular/rowlinks.py): the memory's system names, and per row type the
        # topology's relation to a system
        self.vocab = vocab or {}
        self.row_rels = row_rels or {}
        self.known = known or (lambda t, n: False)
        self.node = node or (lambda t, n: False)
        self.others = others or (lambda t, n: 0)
        self.subject = subject
        self.doc_period = doc_period
        self.types = types
        self.rels = rels or {}


def _measure_of(label: str, spec_measure: Optional[str] = None) -> Optional[str]:
    from ..observations.measures import normalise_measure
    if spec_measure:
        return MS.unit_free(spec_measure)
    m = normalise_measure(label)
    return MS.unit_free(m.measure) if m.resolved else None


_LABEL_NOTE = re.compile(
    r"\s*[\(\[]\s*(?:[$£€¥%]|[$£€¥]?\s*(?:000s?|k|m|mm|mn|bn|thousands?|millions?|billions?)\s*[$£€¥]?|"
    r"usd|gbp|eur|fte|x|(?:fiscal\s+|calendar\s+)?(?:year|period|quarter|month)[- ]?end|ye|eop|"
    r"avg|average|ttm|ltm|in\s+(?:thousands?|millions?)|[$£€¥]\s*in\s+(?:thousands?|millions?))"
    r"\s*[\)\]]\s*$", re.IGNORECASE)


def split_label_note(label: str) -> Tuple[str, Optional[str], int]:
    """A row label with its trailing unit / scale / basis note split off: "Revenue ($k)" ->
    ("Revenue", None, 1000), "Gross margin (%)" -> ("Gross margin", "%", 1), "Headcount (year-end)"
    -> ("Headcount", None, 1). Financial sheets annotate nearly every line this way; the note is
    not part of the measure's name. Returns (core label, unit, scale); (label, None, 1) when
    there is no such note."""
    s = _clean(label)
    unit, scale = None, 1
    for _ in range(2):
        m = _LABEL_NOTE.search(s)
        if not m:
            break
        note = m.group(0)
        if "%" in note:
            unit = "%"
        scale = max(scale, stated_scale(note))
        s = s[:m.start()].rstrip(" -–—:,")
    return (s or _clean(label)), unit, scale


def _is_measure_label(label: str) -> bool:
    """Is this row label a measure ("MRR", "Net revenue", "Headcount") and nothing else? The
    measure dictionary resolves any phrase that STARTS with a known word ("Axis Assured" reads as
    `clients:axis_assured`); a label counts only when the whole phrase is the measure."""
    from ..observations.measures import normalise_measure
    s = _clean(label)
    if not s or len(s.split()) > 3:
        return False
    m = normalise_measure(s)
    return bool(m.resolved) and ":" not in m.measure


def _basis_of(spec: Dict[str, Any], *texts: str) -> str:
    from ..observations.periods import normalise_basis
    b = normalise_basis(*[t for t in texts if t]).basis
    return b or spec.get("basis") or "actual"


def _obs(tab: Tab, subject: Any, measure: str, period: str, basis: str, value: Any, i: int, j: int,
         *, unit: Optional[str], scale: Any, label: str, total: bool = False) -> Optional[Dict[str, Any]]:
    value = num_of(value)
    if value is None:
        return None
    if not measure or not period:
        return None
    sp = tab.span(i, j)
    return {"subject": subject, "measure": measure, "period": period, "basis": basis,
            "value": value, "unit": unit, "scale": _scale_name(scale), "cell": tab.addr(i, j),
            "span": list(sp) if sp else None, "label": label, "total": total, "row": i + 1,
            "col": j}


def _table_period(tab: Tab, ctx: _Ctx) -> str:
    per = tab.spec.get("period") or {}
    if per.get("axis") == "sheet" and per.get("period"):
        return str(per["period"])
    cap = tab.prof.get("caption") or ""
    from ..observations.periods import normalise_period
    for text in (cap, tab.sheet or ""):
        p = normalise_period(text) if text else None
        if p is not None and p.resolved:
            return p.period
    return ctx.doc_period or "current"


def _unit(m: Dict[str, Any]) -> Optional[str]:
    u = m.get("unit")
    u = "%" if u == "percent" else u
    if u in (None, "", "count", "COUNT"):
        # a heading that says months / days / years makes it a duration, not a count
        return MS.duration_unit(m.get("column")) or u
    return u


# ── the expansion of one table ───────────────────────────────────────────────────────────────

_PERSON_HEADS = {"display name", "name", "full name", "employee name", "staff name", "employee",
                 "staff member", "person", "contact name", "shareholder name"}
_CONTEXT_ROLES = [
    (re.compile(r"competit|rival"), "competitor"),
    (re.compile(r"supplier|vendor|supply"), "vendor"),
    (re.compile(r"customer|client|retention|churn|logos?\b|renewals?"), "customer"),
    (re.compile(r"cap\s*table|shareholder|investor"), "investor"),
]
_PRODUCT_HEADS = re.compile(r"^\s*(?:products?|product\s+(?:names?|lines?|famil(?:y|ies)|groups?|"
                            r"categor(?:y|ies))|solutions?|offerings?|modules?|skus?|services?|"
                            r"service\s+lines?|brands?|apps?|applications?)\s*$", re.IGNORECASE)
_STRONG_ORG_HEADS = re.compile(r"\b(suppliers?|vendors?|customers?|clients?|partner(?:s)?|resellers?|"
                               r"distributors?|investors?|shareholders?|competitors?|"
                               r"counterpart(?:y|ies))\b", re.IGNORECASE)
_CODE_HEADS = re.compile(r"\b(id|no|number|code|tax|reg|registration|ref|reference)\b|#", re.IGNORECASE)
_ORG_HEADS = re.compile(r"\b(suppliers?|vendors?|customers?|clients?|partner(?:s)?|resellers?|"
                       r"distributors?|investors?|shareholders?|competitors?|counterpart(?:y|ies)|"
                       r"company|companies|accounts?)\b", re.IGNORECASE)


def refine_spec(spec: Dict[str, Any], t: Dict[str, Any], prof: Dict[str, Any],
                cap: Optional[int] = None) -> Dict[str, Any]:
    """The spec with the entity columns the heading lexicon cannot see added — a column of personal
    names headed "Display name", a record column headed "Supplier / Contract" whose cells are
    organizations. The spec itself is untouched (a copy is returned); a model mapping that already
    names these columns is left as it is."""
    if spec.get("kind") not in ("record_list", "pivot", "layout", "wide_time_series") \
            or spec.get("headerless"):
        return spec
    ents = dict(spec.get("entity_columns") or {})
    rows = t.get("rows") or []
    changed = False
    for c in prof["cols"]:
        lab, j = c["label"], c["i"]
        if lab in ents or c["period"] or c["derived"] or c["placeholder"] or c["kind"] not in ("T", "M"):
            continue
        vals = [r[j] for r in rows[:P.SAMPLE_ROWS] if j < len(r) and isinstance(r[j], str) and r[j].strip()]
        strong = bool(_STRONG_ORG_HEADS.search(lab))
        if len(vals) < 3 or len(set(v.casefold() for v in vals)) < (0.7 if strong else 0.9) * len(vals):
            continue
        if _CODE_HEADS.search(lab) or sum(bool(re.search(r"\d{3,}", v)) for v in vals) > 0.2 * len(vals):
            continue                                  # a column of numbers / identifiers
        h = M.norm_header(lab)
        if h in _PERSON_HEADS and not any(e.get("type") == "person" for e in ents.values()) \
                and sum(M.entity_value_ok(v, "person") for v in vals) >= 0.7 * len(vals):
            ents[lab] = {"type": "person", "role": "contact", "rel": "works_at", "to": "SUBJECT"}
            changed = True
        elif _ORG_HEADS.search(lab) and (lab == spec.get("record_column") or len(vals) >= 3) \
                and sum(M.entity_value_ok(v, "organization") for v in vals) >= 0.7 * len(vals):
            role = M.norm_header(_ORG_HEADS.search(lab).group(1))
            role = {"companies": "company", "counterparties": "counterparty"}.get(role, role.rstrip("s")
                                                                                    if role not in ("business",) else role)
            role = {"supplier": "vendor", "client": "customer", "account": "customer",
                    "reseller": "partner", "distributor": "partner", "shareholder": "investor",
                    "counterparty": "company"}.get(role, role)
            e = {"type": "organization", "role": role}
            if role in MS.ROLE_REL:
                e.update(rel=MS.ROLE_REL[role], to="SUBJECT")
            ents[lab] = e
            changed = True
    # a generic "Company" / "Name" column takes its role from what the sheet says it lists
    ctxt = " ".join(str(x or "") for x in (prof.get("sheet"), prof.get("caption"))).casefold()
    for lab, e in list(ents.items()):
        if e.get("role") in ("company", None) and e.get("type") == "organization" and not e.get("rel"):
            for pat, role in _CONTEXT_ROLES:
                if pat.search(ctxt):
                    ents[lab] = dict(e, role=role, **({"rel": MS.ROLE_REL[role], "to": "SUBJECT"}
                                                      if role in MS.ROLE_REL else {}))
                    changed = True
                    break
    # post-processing of EVERY mapping (the model's too) — L1 fix round 1, scope addition:
    #  (a) a column of chart-of-accounts / statement lines is not a column of organizations: its
    #      rows are the subject's line items (their figures are the subject's), never nodes;
    #  (b) a column headed as products is products, whatever type a mapping gave it.
    for lab, e in list(ents.items()):
        if e.get("type") not in ("organization", "fund"):
            continue                      # a segment called "Insurance" is a segment
        j = next((c["i"] for c in prof["cols"] if c["label"] == lab), None)
        if j is None:
            continue
        if line_item_column(r[j] for r in rows if j < len(r)):
            del ents[lab]
            changed = True
        elif e.get("type") == "organization" and _PRODUCT_HEADS.match(M.norm_header(lab) or ""):
            ents[lab] = {k: v for k, v in e.items() if k not in ("role", "rel", "to")} \
                | {"type": "product"}
            changed = True
    if not changed:
        return spec
    out = dict(spec)
    out["entity_columns"] = ents
    if (out.get("admission") or {}).get("only_existing"):
        # the spec was built without these columns: admit by the same rule it uses for others
        added = [lab for lab in ents if lab not in (spec.get("entity_columns") or {})]
        distinct = 0
        for lab in added:
            j = next((c["i"] for c in prof["cols"] if c["label"] == lab), None)
            if j is not None:
                distinct = max(distinct, len({str(r[j]).casefold() for r in rows
                                              if j < len(r) and isinstance(r[j], str)}))
        if added and distinct <= (cap or MS.ADMISSION_ALL_MAX) and len(rows) <= 400:
            out["admission"] = {"all": True}
        elif added and out.get("measures") and out["measures"][0].get("column"):
            out["admission"] = {"top_n_by": out["measures"][0]["column"], "n": MS.ADMISSION_TOP_N}
    if out.get("kind") == "layout":
        out["kind"] = "record_list"
        out["reasons"] = list(out.get("reasons") or []) + ["a column of names (B3 refinement)"]
    return out


def expand_table(t: Dict[str, Any], spec: Dict[str, Any], prof: Optional[Dict[str, Any]] = None,
                 ctx: Optional[_Ctx] = None) -> Dict[str, Any]:
    ctx = ctx or _Ctx()
    prof = prof or P.profile_table(t)
    spec = refine_spec(spec, t, prof, cap=max([MS.ADMISSION_ALL_MAX, *ctx.caps.values()]))
    tab = Tab(t, spec, prof)
    out: Dict[str, Any] = {"observations": [], "records": [], "entities": {}, "rows": [],
                           "row_links": [],
                           "report": {"sql_name": t.get("sql_name"), "sheet": t.get("sheet"),
                                      "kind": spec.get("kind"), "source": spec.get("source"),
                                      "rows": len(tab.rows)}}
    rep = out["report"]
    kind = spec.get("kind")
    if prof.get("headerless") or kind in ("glossary", "layout", "ignore") or not tab.rows:
        rep["mode"] = "skipped"
        rep["reason"] = f"kind {kind}" + (" (headerless)" if prof.get("headerless") else "")
        return out
    if kind == "wide_time_series" and spec.get("period", {}).get("axis") == "columns":
        _wide(tab, ctx, out)
    elif kind == "key_value":
        _key_value(tab, ctx, out)
    else:
        _rows(tab, ctx, out)
    rep["observations"] = len(out["observations"])
    rep["records"] = len(out["records"])
    rep["entities"] = sum(1 for e in out["entities"].values() if e["admitted"])
    if out["row_links"]:
        rep["row_links"] = len(out["row_links"])
    return out


def _label_column(tab: Tab) -> Optional[int]:
    """The column that names each row: the first entity column, else the leftmost text column whose
    values are mostly distinct short labels."""
    spec = tab.spec
    for lab in spec.get("entity_columns") or {}:
        j = tab.col(lab)
        if j is not None:
            return j
    rc = tab.col(spec.get("record_column"))
    if rc is not None:
        return rc
    for c in tab.cols:
        j = c["i"]
        if c["period"] or c["derived"] or c["placeholder"] or c["kind"] not in ("T", "M"):
            continue
        vals = [_clean(r[j]) for r in tab.rows if j < len(r) and isinstance(r[j], str) and _clean(r[j])]
        if len(vals) >= max(2, int(0.5 * len(tab.rows))) and len(set(v.casefold() for v in vals)) \
                >= 0.8 * len(vals):
            return j
    return None


def _entity_type_of(tab: Tab, j: int) -> Optional[str]:
    ent = (tab.spec.get("entity_columns") or {}).get(tab.labels[j])
    if ent:
        return ent.get("type")
    if tab.labels[j].casefold() in _BU_HEADS:
        return "business_unit"
    if tab.spec.get("kind") == "wide_time_series" and _UNITS_LABEL.match(tab.labels[j] or "") \
            and 2 <= len(tab.rows) <= 25:
        return "business_unit"        # a short matrix of named rows under a units cell: segments
    grp = (tab.spec.get("group_columns") or {}).get(tab.labels[j])
    return grp if grp == "business_unit" else None


def _wide(tab: Tab, ctx: _Ctx, out: Dict[str, Any]) -> None:
    """Rows named by a label column, a figure per period column (an ARR cube, a bookings matrix)."""
    spec, prof = tab.spec, tab.prof
    rep = out["report"]
    per_cols = [c for c in tab.cols if c["period"]]
    jl = _label_column(tab)
    if not per_cols or jl is None:
        rep["mode"] = "skipped"
        rep["reason"] = "wide table without a label column or period columns"
        return
    m0 = (spec.get("measures") or [{}])[0]
    default_measure = _measure_of(prof.get("caption") or "", m0.get("measure"))
    unit, scale = _unit(m0), m0.get("scale") or 1
    etype = _entity_type_of(tab, jl) or ((spec.get("entity_columns") or {}).get(tab.labels[jl]) or {}).get("type")
    rep["mode"] = "wide"
    rep["label_column"] = tab.labels[jl]
    # which rows are subjects
    cands: Dict[str, Dict[str, Any]] = {}
    plan: List[Tuple[int, Any, str, bool]] = []          # (row, subject, measure, total)
    row_note: Dict[int, Tuple[Optional[str], int, str]] = {}  # row -> (unit, scale, name) its label states
    labels = [(_clean(tab.val(i, jl)) if isinstance(tab.val(i, jl), str) else "") for i in range(len(tab.rows))]
    total_labels = [lab for i, lab in enumerate(labels) if _skip_row(tab, i, lab) == "total"]
    for i in range(len(tab.rows)):
        lab = labels[i]
        why = _skip_row(tab, i, lab)
        if why == "section" or (not lab and why is None):
            continue
        if etype and why is None:
            lab = entity_name(lab, etype) or lab
        if why == "total":
            role = total_role(lab, total_labels)
            meas = default_measure if role and role[0] == "grand" else (role or (None, None))[1]
            if meas:
                plan.append((i, "@SUBJECT", meas, True))
            continue
        if why == "skip":
            continue
        # a key figure ("MRR", "Churn") before the junk filter: some measures read like junk. A
        # unit / scale note in the label ("Revenue ($k)", "Headcount (year-end)") is not part of
        # the measure's name
        core, note_unit, note_scale = split_label_note(lab)
        if core != lab and _is_measure_label(core) and len(core.split()) <= 4:
            plan.append((i, "@SUBJECT", _measure_of(core) or default_measure or slug(core), False))
            row_note[i] = (note_unit, note_scale, core)
            continue
        if _is_measure_label(lab) and len(lab.split()) <= 4:
            plan.append((i, "@SUBJECT", _measure_of(lab) or default_measure or slug(lab), False))
            continue
        if etype != "business_unit" and is_line_item(lab):
            plan.append((i, "@SUBJECT", _measure_of(lab) or slug(lab), False))
            continue                      # a line of the subject's accounts, never a node
        if is_junk_label(lab):
            continue
        vt = value_type(etype, ((spec.get("entity_columns") or {}).get(tab.labels[jl]) or {}).get("role"), lab)
        if etype and vt != etype:
            continue                      # a person among funds: a link of the row, not a node
        if etype and M.entity_value_ok(lab, etype):
            e = cands.setdefault(lab.casefold(), {"name": lab, "rows": [], "sum": 0.0})
            e["rows"].append(i)
            # size = the last twelve periods' worth (a year of a monthly cube; a cap table's columns)
            e["sum"] += sum(abs(v) for v in (tab.val(i, c["i"]) for c in per_cols[-12:])
                            if isinstance(v, _NUM) and not isinstance(v, bool))
    d = (spec.get("entity_columns") or {}).get(tab.labels[jl]) or {}
    admitted = _admit(tab, ctx, etype, cands, out, jl, wide=True, role=d.get("role"))
    for key, e in cands.items():
        if key in admitted:
            ent = out["entities"].get((etype, key))
            if ent is not None:
                ent["rel_keys"] = _rel_keys(d, ctx, etype)
                if ent["rel_keys"] and e["rows"]:
                    i0 = e["rows"][0]
                    out["rows"].append({"row": i0 + 1, "type": etype, "name": e["name"],
                                        "span": tab.span(i0, jl), "column": tab.labels[jl],
                                        "rel_keys": ent["rel_keys"], "when": None, "row_ok": True,
                                        "row_span": tab.row_span(i0)})
            for i in e["rows"]:
                plan.append((i, (etype, e["name"]), default_measure or "", False))
    for i, subject, measure, total in plan:
        if not measure:
            continue
        for c in per_cols:
            j = c["i"]
            r_unit, r_scale, r_name = row_note.get(i, (None, 1, None))
            ob = _obs(tab, subject, measure, c["period"], _basis_of(spec, tab.labels[j]),
                      tab.val(i, j), i, j, unit=r_unit or unit,
                      scale=r_scale if r_scale > 1 else scale, label=r_name or tab.labels[j],
                      total=total)
            if ob:
                out["observations"].append(ob)
    rep["subjects"] = len(admitted)


def _key_value(tab: Tab, ctx: _Ctx, out: Dict[str, Any]) -> None:
    """Two columns: a label and its value -> the subject's figures when the label is a measure."""
    rep = out["report"]
    rep["mode"] = "key_value"
    if len(tab.cols) < 2:
        return
    jl = next((c["i"] for c in tab.cols if c["kind"] in ("T", "M")), 0)
    jv = next((c["i"] for c in tab.cols if c["i"] != jl and c["kind"] == "N"), None)
    if jv is None:
        return
    period = _table_period(tab, ctx)
    for i in range(len(tab.rows)):
        lab = _clean(tab.val(i, jl)) if isinstance(tab.val(i, jl), str) else ""
        if not lab or not _is_measure_label(lab) or _NOT_GRAND.match(lab):
            continue
        ob = _obs(tab, "@SUBJECT", _measure_of(lab) or slug(lab), period, _basis_of(tab.spec, lab),
                  tab.val(i, jv), i, jv, unit=None, scale=1, label=lab)
        if ob:
            out["observations"].append(ob)


def _admit(tab: Tab, ctx: _Ctx, etype: Optional[str], cands: Dict[str, Dict[str, Any]],
           out: Dict[str, Any], jcol: int, wide: bool = False,
           role: Optional[str] = None, title_of: Optional[Callable[[int], str]] = None) -> set:
    """The spine admission of one entity column: which of the distinct values become nodes."""
    spec = tab.spec
    adm = spec.get("admission") or {"only_existing": True}
    ents = out["entities"]
    if not etype or not cands:
        return set()
    n = len(cands)
    # 'places' and groupings are links of records, never nodes of their own
    if etype in ("place", "category", "dataset", "document"):
        return set()
    if etype in ("organization", "fund"):
        # a chart-of-accounts line in a column of names ("Bank Charges") is never a node
        cands = {k: e for k, e in cands.items() if not is_line_item(e["name"])}
        if not cands:
            return set()
    chosen: set = set()
    mode = "only_existing"
    if adm.get("all") and n <= ctx.cap(etype) and etype not in ("product", "technology", "service"):
        # a short list admits what RECURS in it (two records or more) or CARRIES A FIGURE; a
        # single unfigured mention stays a link of its record (recurrence across documents is
        # judged below, for every mode)
        # (Graph 2.0 D2: the SAME rule the derived spine admission applies — spine.table_admits;
        # what is filed here is a candidate, whether it is a node is decided there, from the
        # standing records and figures, so a mapping change withdraws it)
        from ..spine import table_admits
        chosen = {k for k, e in cands.items()
                  if table_admits(len(e["rows"]), bool(e.get("figs") or e["sum"]))}
        mode = "all"
    elif etype == "business_unit" and n <= 20 and role != "group":
        chosen, mode = set(cands), "segments"
    elif adm.get("top_n_by") or (adm.get("only_existing") and (wide or n > LONG_TABLE)
                                 and any(e["sum"] for e in cands.values())):
        top = int(adm.get("n") or TOP_N_DEFAULT) if adm.get("top_n_by") else TOP_N_DEFAULT
        ranked = sorted(cands.items(), key=lambda kv: (-kv[1]["sum"], -len(kv[1]["rows"]), kv[0]))
        # the top N, but no further than where the entities already cover most of the table's
        # size: a cap table's handful of large holders, not all fifty
        total = sum(e["sum"] for _k, e in ranked if e["sum"] > 0) or 1.0
        chosen, cum = set(), 0.0
        for k, e in ranked[:top]:
            if e["sum"] <= 0 or (len(chosen) >= 3 and (cum / total >= COVERAGE
                                                        or e["sum"] / total < MIN_SHARE)):
                break
            chosen.add(k)
            cum += e["sum"]
        mode = "top_n"
    if etype == "person":
        # a person is a node when the table gives them a role that matters, or the memory has them
        keep = set()
        for k, e in cands.items():
            titles = [title_of(i) for i in e["rows"]] if title_of else []
            if any(LEADERSHIP.search(tx or "") for tx in titles):
                keep.add(k)
                e["title"] = next(tx for tx in titles if LEADERSHIP.search(tx or ""))
            elif k in chosen and mode == "all" and n <= 15 and title_of is not None and any(titles):
                keep.add(k)
                e["title"] = next(tx for tx in titles if tx)
        chosen = keep
    for k, e in cands.items():
        # recurrence across documents: the memory already has it (from any document), or another
        # document's tables name it. Asked only of what the table did not admit on its own. A
        # person is a node by role or by the memory, never by being listed twice (a sales owner
        # in every export).
        # A DATASET column (more distinct names than a list: records.LINK_COLUMN_MAX — a dump's
        # customer column, a whitespace grid) is no evidence of anything beyond its rows: it names
        # nearly everything another export or the memory names. Filing from it by "known" makes a
        # SIGHTING of the memory's own finding in this document, which admits by recurrence; by
        # "recurs" it files thousands (L1 fix: 2,700 filed and 820 existing organizations made
        # nodes on a real room). Its top by size (`top_n`) is still filed, and so is a thing that
        # is ALREADY a node of the spine (its rows and cited edges join a node; nothing enters);
        # the rest stay records.
        listy = n <= ctx.cap(etype)
        why = mode if k in chosen else None
        if why is None and ctx.known(etype, e["name"]) and (listy or ctx.node(etype, e["name"])):
            why = "known"
        if why is None and etype != "person" and listy and ctx.others(etype, e["name"]) >= 1:
            why = "recurs"
        if why is not None:
            ents[(etype, k)] = {"type": etype, "name": e["name"], "rows": e["rows"][:50],
                                "admitted": True, "why": why,
                                "count": len(e["rows"]), "sum": e["sum"], "title": e.get("title"),
                                "role": role, "column": jcol}
            chosen.add(k)
    return chosen


# row-oriented tables: records, summary rows, series columns --------------------------------------

def _stage_col(tab: Tab) -> Optional[int]:
    best = None
    for c in tab.cols:
        h = M.norm_header(c["label"])
        if h in _STAGE_HEADS or h.endswith(" stage") or h == "stage category":
            if h == "stage category":
                return c["i"]
            best = best if best is not None else c["i"]
    return best


def _title_col(tab: Tab) -> Optional[int]:
    for c in tab.cols:
        if M.norm_header(c["label"]) in _TITLE_HEADS:
            return c["i"]
    return None


def _row_matches(tab: Tab, i: int, when: Dict[str, str]) -> bool:
    for lab, want in (when or {}).items():
        j = tab.col(lab)
        if j is None or want.casefold() not in _clean(tab.val(i, j)).casefold():
            return False
    return True


def _is_time_rows(tab: Tab, jl: int) -> bool:
    vals = [tab.val(i, jl) for i in range(len(tab.rows)) if tab.val(i, jl) not in (None, "")]
    return len(vals) >= 2 and sum(_period_text(v) is not None for v in vals) >= 0.7 * len(vals)


def _rows(tab: Tab, ctx: _Ctx, out: Dict[str, Any]) -> None:
    spec, prof = tab.spec, tab.prof
    rep = out["report"]
    n = len(tab.rows)
    ent_cols = [(tab.col(lab), lab, d) for lab, d in (spec.get("entity_columns") or {}).items()
                if tab.col(lab) is not None]
    rc = tab.col(spec.get("record_column"))
    groups = [(tab.col(lab), lab, kind) for lab, kind in (spec.get("group_columns") or {}).items()
              if tab.col(lab) is not None]
    jl = _label_column(tab)
    own = own_column(tab)
    measures = [(tab.col(m.get("column")), m) for m in spec.get("measures") or []
                if m.get("column") and tab.col(m.get("column")) is not None]
    period_default = _table_period(tab, ctx)
    pj = tab.col((spec.get("period") or {}).get("column")) if (spec.get("period") or {}).get("axis") == "column" else None

    def row_period(i: int) -> str:
        if pj is not None:
            pt = _period_text(tab.val(i, pj))
            if pt:
                return pt
        return period_default

    # ── time-down tables: periods in rows, series (segments, measures) in columns ───────────
    if jl is not None and not ent_cols and rc is None and _is_time_rows(tab, jl):
        _time_rows(tab, ctx, out, jl, row_period_text=lambda i: _period_text(tab.val(i, jl)))
        return

    record_like = rc is not None or bool(ent_cols) or (bool(groups) and n >= 15 and bool(measures))
    stage_j = _stage_col(tab)
    title_j = _title_col(tab)
    rep["mode"] = "records" if record_like else "summary"

    # ── spine entities of each entity column ────────────────────────────────────────────────
    ent_of: Dict[Tuple[int, int], Tuple[str, str]] = {}          # (row, col) -> (type, name)
    admitted_cols: Dict[int, set] = {}
    seen_label_types: Dict[int, Optional[str]] = {}
    cols_for_entities = list(ent_cols)
    if jl is not None and jl not in [c[0] for c in cols_for_entities]:
        et = _entity_type_of(tab, jl)
        if et:
            cols_for_entities.append((jl, tab.labels[jl], {"type": et, "role": "segment"}))
    # a group column of segments (a "Segment" / "Business Unit" column in a list of records) names
    # things that matter too: each distinct value is a candidate segment
    for gj, glab, gkind in groups:
        if gkind == "business_unit" and gj not in [c[0] for c in cols_for_entities]:
            cols_for_entities.append((gj, glab, {"type": "business_unit", "role": "segment"}))
    totals_rows: List[int] = []
    for j, lab, d in cols_for_entities:
        etype = d.get("type")
        when = d.get("when") or {}
        if not when and d.get("role") == "customer" and stage_j is not None:
            # an account in a pipeline is a customer once it has WON; a table of open deals has none
            when = {tab.labels[stage_j]: "won"}
        cands_t: Dict[str, Dict[str, Dict[str, Any]]] = {}
        for i in range(n):
            v = tab.val(i, j)
            if not isinstance(v, str):
                continue
            name = entity_name(v, etype)
            why = _skip_row(tab, i, name)
            if why:
                if why == "total":
                    totals_rows.append(i)
                continue
            vt = value_type(etype, d.get("role"), name)
            if j == own and vt == etype:
                # the table's own rows: a longer name, or a name run into its description
                name = record_name(name, vt) or ""
                if not name:
                    continue
            elif is_junk_label(name) or not M.entity_value_ok(name, vt):
                continue
            ent_of[(i, j)] = (vt, name)
            if when and not _row_matches(tab, i, when):
                continue
            e = cands_t.setdefault(vt, {}).setdefault(name.casefold(), {"name": name, "rows": [], "sum": 0.0,
                                                                       "figs": 0})
            e["rows"].append(i)
            if measures:
                x = num_of(tab.val(i, measures[0][0]))
                e["sum"] += x if x is not None else 0
                e["figs"] += sum(1 for jm, _m in measures if num_of(tab.val(i, jm)) is not None)
        adm_set: set = set()
        for vt, cands in cands_t.items():
            got = _admit(tab, ctx, vt, cands, out, j, role=d.get("role"),
                         title_of=(lambda i, _j=title_j: _clean(tab.val(i, _j))) if title_j is not None else None)
            adm_set |= got
            for key in got:
                ent = out["entities"].get((vt, key))
                if ent is not None:
                    ent["rel_keys"] = _rel_keys(d, ctx, vt)
                    ent["when"] = when or None
        admitted_cols[j] = adm_set
        seen_label_types[j] = etype
    # subject-pass rows: the first admitted cell of each entity, with the row's stage
    done_rows: set = set()
    for (i, j), (etype, name) in sorted(ent_of.items()):
        if name.casefold() in admitted_cols.get(j, set()):
            if (etype, name.casefold(), j) in done_rows:
                continue
            ent0 = out["entities"].get((etype, name.casefold()))
            if ent0 is not None and ent0.get("when") and not _row_matches(tab, i, ent0["when"]):
                continue                  # the first row that QUALIFIES (a won deal) is the citation
            done_rows.add((etype, name.casefold(), j))
            ent = out["entities"].get((etype, name.casefold()))
            if ent is None or not ent.get("rel_keys"):
                continue
            sp = tab.span(i, j)
            out["rows"].append({"row": i + 1, "type": etype, "name": name, "span": sp,
                                "column": tab.labels[j], "rel_keys": ent["rel_keys"],
                                "when": ent.get("when"), "row_ok": (not ent.get("when")
                                                                      or _row_matches(tab, i, ent["when"])),
                                "row_span": tab.row_span(i)})

    # ── figures of summary rows: the row's entity, or the subject for a total row ───────────
    if not record_like or (jl is not None and not rc and not ent_cols):
        _summary_rows(tab, ctx, out, jl, measures, row_period, admitted_cols, totals_rows)
    # ── figures of a record table's primary entity: one row per entity, a figure per measure ──
    if record_like and measures:
        _row_figures(tab, out, ent_of, admitted_cols, measures, row_period)
    # ── the systems a row's own name / description names (cg46, tabular/rowlinks.py) ───────
    if record_like and own is not None and ctx.vocab:
        etype = ((spec.get("entity_columns") or {}).get(tab.labels[own]) or {}).get("type")
        rk = ctx.row_rels.get(etype or "")
        if etype and rk:
            from . import rowlinks as RL
            out["row_links"] = RL.plan(tab, own, etype, rk, ctx.vocab, ent_of,
                                       admitted_cols.get(own, set()))
    # ── records ──────────────────────────────────────────────────────────────────────────────
    if record_like:
        _records(tab, ctx, out, rc, ent_cols, groups, measures, row_period, stage_j)


_COUNTERPARTY_ROLES = frozenset(ROLE_RELS) - {"company"}


def own_column(tab: "Tab") -> Optional[int]:
    """The column that names the thing each ROW is (a TSA schedule's "Service Name"): the spec's
    record column, else the leftmost entity column that is not a counterparty link (no relation to
    the subject, no customer / vendor / partner / owner role). None when there is none."""
    rc = tab.col(tab.spec.get("record_column"))
    if rc is not None:
        return rc
    best = None
    for lab, d in (tab.spec.get("entity_columns") or {}).items():
        j = tab.col(lab)
        if j is None or d.get("rel") or (d.get("role") or "") in _COUNTERPARTY_ROLES:
            continue
        if best is None or j < best:
            best = j
    return best


def _row_figures(tab: Tab, out: Dict[str, Any], ent_of, admitted_cols, measures, row_period) -> None:
    """In a table of records whose first admitted entity column holds each entity once — or once
    per PERIOD (a customer's revenue per fiscal year) — the numbers on a row are that entity's
    figures for the row's period (a competitor's scores, a supplier's annual value).

    Where the entity repeats within a period the answer depends on what the column IS:
      * the table's RECORD column (each row is a line OF that thing: a TSA schedule listing one
        service on two lines) — every row's numbers are the entity's figures, each a PART
        (`part` = the row's record cell): separate observations on the one node, each citing its
        own row, siblings that never supersede or conflict with each other, and that a sum over
        observations counts once each (observations/store.readings). No total is written beside
        them, so nothing is counted twice;
      * any other column (an account on several deals) — the numbers stay the records' own."""
    n = len(tab.rows)
    rc = own_column(tab)
    for j, adm in admitted_cols.items():
        names = [ent_of.get((i, j)) for i in range(n)]
        filled = [(x[1].casefold(), row_period(i)) for i, x in enumerate(names) if x]
        if not adm or not filled:
            continue
        counts: Dict[Tuple[str, str], int] = {}
        for k in filled:
            counts[k] = counts.get(k, 0) + 1
        if len(counts) != len(filled) and j != rc:
            continue
        for i, x in enumerate(names):
            if not x or x[1].casefold() not in adm:
                continue
            part = tab.addr(i, j) if counts.get((x[1].casefold(), row_period(i)), 0) > 1 else None
            for jm, m in measures[:12]:
                meas = _measure_of(tab.labels[jm], m.get("measure"))
                ob = _obs(tab, x, meas or "", row_period(i), _basis_of(tab.spec, tab.labels[jm]),
                          tab.val(i, jm), i, jm, unit=_unit(m), scale=m.get("scale") or 1,
                          label=tab.labels[jm])
                if ob:
                    if part:
                        ob["part"] = part
                    out["observations"].append(ob)
        return


def _rel_keys(d: Dict[str, Any], ctx: _Ctx, etype: str) -> List[str]:
    out = []
    for k in ([d["rel"]] if d.get("rel") else []) + ROLE_RELS.get(d.get("role") or "", []):
        ends = ctx.rels.get(k)
        if ends and ends[0] == etype and k not in out:
            out.append(k)
    if etype == "business_unit" and "unit_of" in ctx.rels and "unit_of" not in out:
        out.append("unit_of")
    return out


def _summary_rows(tab, ctx, out, jl, measures, row_period, admitted_cols, totals_rows) -> None:
    """A small block of labelled rows with measure columns: each row's figures belong to the row's
    entity (when it is a node) and a total row's to the subject."""
    spec = tab.spec
    if jl is None:
        return
    etype = _entity_type_of(tab, jl)
    if not measures:
        measures = [(c["i"], {"column": c["label"], "measure": _measure_of(c["label"]), "unit": None, "scale": 1})
                    for c in tab.cols if c["i"] != jl and c["kind"] == "N" and not c["derived"]
                    and not c["placeholder"] and not c["period"]]
    adm = admitted_cols.get(jl, set())
    cats = [tab.col(lab) for lab in (spec.get("group_columns") or {}) if tab.col(lab) is not None
            and tab.col(lab) != jl]
    # a measure column headed by a PERIOD ("FY2023") is that period's figure of the measure the
    # label column's heading or the caption names ("Revenue ($000s) | FY2023 | FY2024"), at the
    # scale and currency that heading states
    from ..observations.periods import normalise_period
    head_measure = _measure_base(tab.labels[jl]) or _measure_base(tab.prof.get("caption") or "")
    head_ctx = " ".join(str(x or "") for x in (tab.labels[jl], tab.prof.get("caption")))
    col_period: Dict[int, str] = {}
    fixed: List[Tuple[int, Dict[str, Any]]] = []
    for j, m in measures:
        pr = normalise_period(tab.labels[j]) if not m.get("measure") else None
        if pr is not None and pr.resolved and head_measure and not _measure_of(tab.labels[j]):
            col_period[j] = pr.period
            m = dict(m, measure=head_measure, scale=m.get("scale") if (m.get("scale") or 1) != 1
                     else MS._scale_of(head_ctx), unit=m.get("unit") or MS._unit_of(head_ctx, None))
        fixed.append((j, m))
    measures = fixed
    labels = [(_clean(tab.val(i, jl)) if isinstance(tab.val(i, jl), str) else "") for i in range(len(tab.rows))]
    total_labels = [lab for i, lab in enumerate(labels) if _skip_row(tab, i, lab) == "total"]
    last_label = ""
    for i in range(len(tab.rows)):
        lab = _clean(tab.val(i, jl)) if isinstance(tab.val(i, jl), str) else ""
        qual = ""
        if cats:
            qual = next((slug(tab.val(i, c)) for c in cats if isinstance(tab.val(i, c), str)
                         and _clean(tab.val(i, c))), "")
            if not lab and qual and last_label:
                lab = last_label                      # a merged label cell: the rows below share it
        why = _skip_row(tab, i, lab)
        if why in ("section", "skip") or not lab:
            continue
        trole = None
        if why == "total":
            trole = total_role(lab, total_labels)
            if trole is None:
                continue                  # a subtotal, an average, a group total: not the subject's
            subject = "@SUBJECT"
        elif etype and lab.casefold() in adm:
            subject = (etype, lab)
        elif _is_measure_label(lab):
            subject = "@SUBJECT"          # a key figure, read before the junk filter ("Churn")
        elif etype != "business_unit" and is_line_item(lab):
            subject = "@SUBJECT"          # a line of the subject's accounts ("Bank Charges")
        elif is_junk_label(lab):
            continue
        else:
            continue
        if not why:
            last_label = lab
        line = subject == "@SUBJECT" and not why and not _is_measure_label(lab)
        for j, m in measures:
            meas = _measure_of(tab.labels[j], m.get("measure"))
            if subject == "@SUBJECT" and not why and _is_measure_label(lab):
                meas = _measure_of(lab) or meas
            elif line:
                meas = _measure_of(lab) or slug(lab)
            elif trole and trole[0] == "measure":
                meas = trole[1] or meas
            if not meas:
                continue
            if qual:
                meas = f"{meas}:{qual}"
            per = col_period.get(j)
            if per is None and line:
                pr = normalise_period(tab.labels[j])
                per = pr.period if pr is not None and pr.resolved else None
            ob = _obs(tab, subject, meas, per or row_period(i),
                      _basis_of(spec, tab.labels[j], lab),
                      tab.val(i, j), i, j, unit=_unit(m), scale=m.get("scale") or 1,
                      label=tab.labels[j], total=(why == "total"))
            if ob:
                out["observations"].append(ob)


def _time_rows(tab: Tab, ctx: _Ctx, out: Dict[str, Any], jl: int, row_period_text) -> None:
    """Periods down the rows, a figure per column. A column whose heading is a measure is the
    SUBJECT's measure; a column headed by a name is that thing's figure for the table's measure
    (a segment's pipeline per quarter) — written when the memory has the thing (or it is a
    segment code)."""
    spec = tab.spec
    rep = out["report"]
    rep["mode"] = "time_rows"
    cap_measure = _measure_of(tab.prof.get("caption") or "", None)
    meas_by_col = {tab.col(m.get("column")): m for m in spec.get("measures") or [] if m.get("column")}
    total_cols = [c["label"] for c in tab.cols if M._TOTALISH.match(c["label"])]
    for c in tab.cols:
        j = c["i"]
        if j == jl or c["kind"] != "N" or c["derived"] or c["placeholder"]:
            continue
        lab = c["label"]
        m = meas_by_col.get(j, {})
        if M._TOTALISH.match(lab):
            role = total_role(lab, total_cols)
            if role is None:
                continue
            subject, meas = "@SUBJECT", (cap_measure if role[0] == "grand" else role[1])
        elif _is_measure_label(lab):
            subject, meas = "@SUBJECT", _measure_of(lab, m.get("measure"))
        elif cap_measure and not is_junk_label(lab) and re.fullmatch(r".{1,40}", lab):
            subject, meas = ("business_unit?", lab), cap_measure
        else:
            continue
        if not meas:
            continue
        for i in range(len(tab.rows)):
            if (tab.kinds[i] if i < len(tab.kinds) else None) in ("total", "section"):
                continue
            pt = row_period_text(i)
            if not pt:
                continue
            ob = _obs(tab, subject, meas, pt, _basis_of(spec, lab), tab.val(i, j), i, j,
                      unit=_unit(m), scale=m.get("scale") or 1, label=lab,
                      total=subject == "@SUBJECT" and bool(M._TOTALISH.match(lab)))
            if ob:
                out["observations"].append(ob)


def _records(tab, ctx, out, rc, ent_cols, groups, measures, row_period, stage_j) -> None:
    spec = tab.spec
    n = len(tab.rows)
    skip_cols = {c["i"] for c in tab.cols if c["derived"] or c["placeholder"]}
    seen_keys: Dict[str, int] = {}
    keys: List[Optional[str]] = []
    for i in range(n):
        k = _clean(tab.val(i, rc)) if rc is not None and isinstance(tab.val(i, rc), str) else None
        keys.append(k or None)
        if k:
            seen_keys[k.casefold()] = seen_keys.get(k.casefold(), 0) + 1
    link_cols = [(j, lab, d.get("type"), d.get("role") or slug(lab), d.get("rel"))
                 for j, lab, d in ent_cols]
    link_cols += [(j, lab, kind, slug(lab), None) for j, lab, kind in groups
                  if j not in [c[0] for c in link_cols]]
    pending: List[Tuple[str, Dict[str, Any]]] = []
    for i in range(n):
        label = keys[i] or next((_clean(tab.val(i, j)) for j, *_ in link_cols
                                 if isinstance(tab.val(i, j), str)), "")
        if _skip_row(tab, i, label):
            continue
        links = []
        for j, lab, etype, role, rel in link_cols:
            v = tab.val(i, j)
            name = entity_name(v, etype) if isinstance(v, str) else ""
            if not name or is_junk_label(name) or name.casefold() in M.GENERIC_VALUES:
                continue
            links.append({"role": role, "rel": rel, "type": value_type(etype, role, name) or "category",
                          "name": name, "column": lab})
        fields: Dict[str, Any] = {}
        for c in tab.cols[:MAX_RECORD_FIELDS]:
            j = c["i"]
            if j in skip_cols or c["period"]:
                continue
            v = tab.val(i, j)
            if v in (None, ""):
                continue
            fields[c["label"]] = v if isinstance(v, _NUM) else _clean(v)
        if not fields:
            continue
        values = []
        for j, m in measures:
            v = tab.val(i, j)
            v = num_of(v)
            if v is not None:
                values.append({"column": tab.labels[j], "measure": _measure_of(tab.labels[j], m.get("measure")),
                               "value": v, "unit": _unit(m), "scale": _scale_name(m.get("scale") or 1)})
        period = row_period(i)
        key = keys[i]
        ent_links = [ln for ln in links if ln["type"] != "category"] or links
        tup = "|".join(f"{ln['role']}={ln['name'].casefold()}" for ln in ent_links)
        if key and seen_keys.get(key.casefold(), 0) == 1:
            base = "rec:" + key.casefold()
        elif key or tup:
            base = f"rec:{(key or '').casefold()}|{tup}|{period}"
        else:
            base = f"row:{tab.sheet}:{i + 1}"
        sp = tab.row_span(i)
        pending.append((base, {
            "row": i + 1, "src_row": tab.src_row(i), "cell": tab.addr(i, 0), "key": key,
            "identity": base, "period": period, "span": list(sp) if sp else None,
            "fields": fields, "links": links, "values": values}))
    # IDENTITY. A unique record key is the identity; without one, the entity tuple + period. Rows
    # that share that (two invoices of one supplier on one date, two deals of one account in one
    # quarter, bankers of one firm) are DIFFERENT records: each is told apart by a hash of its
    # descriptive content (every field but the measure values, which a re-export may update), and
    # rows identical in that too by their ordinal among themselves. Neither depends on the row's
    # position, so a re-export that reorders or inserts rows keeps every identity, and a collapse
    # across documents never pairs one row with another's.
    import hashlib
    import json as _json
    measure_cols = {tab.labels[j] for j, _m in measures}
    sizes: Dict[str, int] = {}
    for base, _r in pending:
        sizes[base] = sizes.get(base, 0) + 1
    nth: Dict[str, int] = {}
    for base, r in pending:
        if sizes[base] > 1:
            desc = {k: v for k, v in r["fields"].items() if k not in measure_cols}
            h = hashlib.sha1(_json.dumps(desc, sort_keys=True, default=str).encode()).hexdigest()[:10]
            ident = f"{base}#{h}"
            nth[ident] = nth.get(ident, 0) + 1
            r["identity"] = ident if nth[ident] == 1 else f"{ident}~{nth[ident]}"
        out["records"].append(r)
    # a record column that repeats is not an identity on its own: identity above folds the links and
    # period in; the report says how many keys repeat
    out["report"]["repeated_keys"] = sum(1 for v in seen_keys.values() if v > 1)


# ── a document ───────────────────────────────────────────────────────────────────────────────

def _chunk_evidence(loc, doc_id: str, tab: Tab, chunks: Sequence[Dict[str, Any]]) -> Optional[Dict[str, Any]]:
    """A citation for a cell the document text does not contain (long tables are clipped in the
    text): the chunk where the table starts, named without slicing it. The cell address rides in
    the finding's `signals.table`."""
    ts = tab.t.get("text_span")
    if ts and loc.chunks:
        c = loc.chunk_for(int(ts[0]), int(ts[0]) + 1)
        if c is not None:
            return {"chunk_id": c.get("chunk_id"), "doc_id": doc_id}
    c = loc.chunks[0] if loc.chunks else (chunks[0] if chunks else None)
    return {"chunk_id": c.get("chunk_id"), "doc_id": doc_id} if c and c.get("chunk_id") else None


def row_lines_of(tab: Tab, text: str) -> List[Optional[Tuple[int, int]]]:
    out: List[Optional[Tuple[int, int]]] = []
    for i in range(len(tab.rows)):
        sp = [s for s in (tab.spans[i] if i < len(tab.spans) else None) or [] if s]
        ln = M._row_line(text, [tuple(s) for s in sp])
        out.append(ln)
    return out


def plan_document(doc_id: str, text: str, chunks: Sequence[Dict[str, Any]],
                  ptables: Sequence[Dict[str, Any]], topo, cache: Optional[Dict[str, Any]] = None,
                  known: Optional[Callable[[str, str], bool]] = None,
                  subject: Optional[str] = None, doc_period: Optional[str] = None,
                  budget_rows: int = 200000,
                  others: Optional[Callable[[str, str], int]] = None,
                  node: Optional[Callable[[str, str], bool]] = None,
                  vocab: Optional[Dict[str, Dict[str, Any]]] = None) -> Dict[str, Any]:
    """Plan every table of one document from its stored payload tables.

    Returns `{entities, relations, owned, tables, missing_row_types, anchors, records,
    observations, mapping_checks}` — the first five in the shape `mapper.plan_tables` produces
    (proposal kwargs with `_extractor`/`_table`; `owned` the text spans prose extraction must not
    read), plus the spec-driven `anchors` rows for the subject pass, the `records` event payload
    (None when there are none) and the `observations` to write once their subjects exist.

    `vocab` (tabular/rowlinks.vocabulary): the memory's system names; with it, a record table's rows
    are linked to the systems their name / description cells name (`relations`, plus a `system`
    finding for a name that is not a live system node yet)."""
    types, rels = M._declared(topo)
    loc = M._Locator(chunks)
    from ..spine import admit_caps
    from . import rowlinks as RL
    row_rels = {}
    if vocab:
        for et in sorted(types):
            rk = RL.relation_for(topo, et)
            if rk:
                row_rels[et] = rk
    ctx = _Ctx(known=known, subject=subject, doc_period=doc_period, types=types, rels=rels,
               others=others, node=node, caps=admit_caps(topo), vocab=vocab, row_rels=row_rels)
    rel_items: Dict[Tuple[str, str, str, str, str], Dict[str, Any]] = {}
    ents: Dict[Tuple[str, str], Dict[str, Any]] = {}
    owned: List[Tuple[int, int]] = []
    reports: List[Dict[str, Any]] = []
    anchors: List[Dict[str, Any]] = []
    observations: List[Dict[str, Any]] = []
    rec_tables: List[Dict[str, Any]] = []
    checks: List[Dict[str, Any]] = []
    deferred: Dict[Tuple[str, str], Dict[str, Any]] = {}
    for t in ptables:
        prof = P.profile_table(t)
        det = MS.build_spec(prof, t.get("rows"), topo)
        spec, why = choose_spec(det, cache or {}, t, prof)
        if why:
            checks.append({"sql_name": t.get("sql_name"), "signature": det.get("signature"),
                           **({"warning": why} if spec.get("source") == "person" else {"refused": why})})
        tab = Tab(t, spec, prof)
        # ownership: every body row line that is in the text (mapped or not)
        lines = row_lines_of(tab, text)
        for ln in lines:
            if ln:
                owned.append(M._whole_lines(text, ln))
        first = next((ln for ln in lines if ln), None)
        if first:
            hl = M._header_line(text, first, [c["label"] for c in prof["cols"]])
            if hl:
                owned.append(hl)
        if len(tab.rows) > budget_rows:
            reports.append({"sql_name": t.get("sql_name"), "rows": len(tab.rows), "mode": "skipped",
                            "reason": "too many rows"})
            continue
        ex = expand_table(t, spec, prof, ctx)
        rep = ex["report"]
        if why:
            rep["mapping_warning" if spec.get("source") == "person" else "mapping_refused"] = why
        reports.append(rep)
        for ob in ex["observations"]:
            observations.append({**ob, "sql_name": t.get("sql_name"), "sheet": t.get("sheet"),
                                 "signature": spec.get("signature"), "title": t.get("title")})
        if ex["records"]:
            rec_tables.append({"sql_name": t.get("sql_name"), "sheet": t.get("sheet"),
                               "title": t.get("title"), "signature": spec.get("signature"),
                               "spec_source": spec.get("source"),
                               "record_column": spec.get("record_column"), "records": ex["records"]})
        tref = {"table": t.get("sql_name"), "title": t.get("title"), "sheet": t.get("sheet")}
        fallback_ev = _chunk_evidence(loc, doc_id, tab, chunks)
        for (etype, key), e in sorted(ex["entities"].items()):
            if not e["admitted"]:
                continue
            ev = None
            used = None
            cited = False
            for i in e["rows"]:
                sp = tab.span(i, e["column"])
                if sp:
                    ev, used = loc.evidence(doc_id, sp[0], sp[1]), i
                    if ev:
                        break
            if ev is None:
                used = e["rows"][0] if e["rows"] else None
                ev = fallback_ev
                cited = used is not None            # cited by its cell address, not by text
            if ev is None:
                continue
            props = {"name": e["name"]}
            if e.get("title") and etype == "person":
                tj = _title_col(tab)
                rl = tab.row_span(used) if used is not None else None
                if tj is not None and rl and rl[1] - rl[0] <= M.ROW_QUOTE_MAX:
                    rev = loc.evidence(doc_id, rl[0], rl[1])
                    if rev:
                        props["role"] = e["title"][:80]
                        ev = rev
            k = (etype, e["name"].casefold())
            cur = ents.get(k)
            cell = tab.addr(used, e["column"]) if used is not None else None
            if _needs_owner(topo, etype):
                # a segment's identity is (owner, name): it is filed by the subject pass, which
                # knows whose segment it is (server._deferred_entity_items)
                if k not in deferred:
                    deferred[k] = {"type": etype, "name": e["name"], "evidence": [ev], "doc_id": doc_id,
                                   "cell_cited": cited, "rel_keys": list(e.get("rel_keys") or []),
                                   "table": {**tref, "row": tab.src_row(used) if used is not None else None,
                                             "cell": cell, "columns": [tab.labels[e["column"]]]}}
                continue
            if cur is None:
                ents[k] = {
                    "change": {"kind": "entity", "entity_type": etype, "entity_key": e["name"],
                               "properties": props},
                    "evidence": [ev], "confidence": None, "_basis": "extracted",
                    "_competing": None, "_text": e["name"], "_extractor": EXTRACTOR,
                    "_name_like": True, **({"_cell_cited": True} if cited else {}),
                    "_table": {**tref, "row": tab.src_row(used) if used is not None else None,
                               "cell": cell, "columns": [tab.labels[e["column"]]]},
                    "rationale": (f"Read from a table: the {tab.labels[e['column']]!r} column of "
                                  f"{t.get('title') or t.get('sql_name')!r} ({e['why']}: "
                                  f"{e['count']} row(s))")}
            elif props.get("role") and not cur["change"]["properties"].get("role"):
                cur["change"]["properties"].update(props)
                cur["evidence"] = [ev]
        # the subject pass's rows: admitted entity cells with the relation their column names
        rows = []
        for r in ex["rows"]:
            if not r["row_ok"] or _needs_owner(topo, r["type"]):
                continue                  # (a segment's edge is written directly, with its owner)
            i = r["row"] - 1
            sp = r["span"]
            ev = loc.evidence(doc_id, sp[0], sp[1]) if sp else None
            if ev is None:
                ev = fallback_ev
            if ev is None:
                continue
            rows.append({**r, "evidence": [ev], "cell": tab.addr(i, tab.col(r["column"]) or 0),
                         "src_row": tab.src_row(i)})
        if rows:
            anchors.append({"spec": True, "sql_name": t.get("sql_name"), "title": t.get("title"),
                            "sheet": t.get("sheet"), "rows": rows})
        _row_link_findings(ex.get("row_links") or [], tab, t, text, loc, doc_id, fallback_ev,
                           tref, ents, rel_items)
    records = None
    if rec_tables:
        records = {"doc_id": doc_id, "extractor": f"{EXTRACTOR}@expand{VERSION}", "tables": rec_tables}
    return {"entities": list(ents.values()), "relations": list(rel_items.values()),
            "owned": M.merge_spans(owned),
            "tables": reports, "missing_row_types": {}, "anchors": anchors, "records": records,
            "deferred_entities": list(deferred.values()),
            "observations": observations, "mapping_checks": checks}


def _row_link_findings(links, tab: Tab, t: Dict[str, Any], text: str, loc, doc_id: str,
                       fallback_ev, tref: Dict[str, Any], ents: Dict, rel_items: Dict) -> None:
    """A row's links to the systems its cells name (rowlinks.plan) as findings: the relation, and
    a `system` finding for a name that is not a live system node yet (the system door). Cited by
    the document text when it holds the cells, else by the cell address (checked here to hold both
    names: `names_checked`)."""
    for ln in links:
        i, j = ln["row"], ln["column"]
        ev, cited = None, False
        sp = tab.span(i, j)
        if sp:
            seg = text[sp[0]:sp[1]] if text and sp[1] <= len(text) else ""
            k = seg.casefold().find(ln["system"].casefold())
            if k >= 0:
                a, b = sp[0] + k, sp[0] + k + len(ln["system"])
                lo, hi = a, b
                osp = tab.span(i, ln["own"])
                if osp:
                    lo, hi = min(lo, osp[0]), max(hi, osp[1])
                    if hi - lo <= 4000:
                        ev = loc.evidence(doc_id, lo, hi)
        if ev is None:
            ev, cited = fallback_ev, True
        if ev is None:
            continue
        cell = tab.addr(i, j)
        sig_t = {**tref, "row": tab.src_row(i), "cell": cell,
                 "columns": list(dict.fromkeys([tab.labels[ln["own"]], tab.labels[j]])),
                 "names_checked": True}
        if not ln["live"]:
            k2 = ("system", ln["system"].casefold())
            if k2 not in ents:
                ents[k2] = {
                    "change": {"kind": "entity", "entity_type": "system", "entity_key": ln["system"],
                               "properties": {"name": ln["system"]}},
                    "evidence": [ev], "confidence": None, "_basis": "extracted", "_competing": None,
                    "_text": ln["system"], "_extractor": EXTRACTOR, "_name_like": True,
                    **({"_cell_cited": True} if cited else {}), "_table": sig_t,
                    "rationale": (f"A system the {tab.labels[j]!r} cell of "
                                  f"{t.get('title') or t.get('sql_name')!r} names (row "
                                  f"{tab.src_row(i)}), from the memory's own system names")}
        rkey = (ln["rel"], ln["name"].casefold(), ln["system"].casefold())
        if rkey in rel_items:
            continue
        rel_items[rkey] = {
            "change": {"kind": "relationship", "rel_key": ln["rel"], "from_type": ln["type"],
                       "from_key": ln["name"], "to_type": "system", "to_key": ln["system"]},
            "evidence": [ev], "confidence": None, "_basis": "extracted", "_competing": None,
            "_text": f"{ln['name']} {ln['system']}", "_extractor": EXTRACTOR, "_name_like": True,
            **({"_cell_cited": True} if cited else {}), "_table": sig_t,
            "rationale": (f"Read from a table: row {tab.src_row(i)} of "
                          f"{t.get('title') or t.get('sql_name')!r} is {ln['name']!r}, and its "
                          f"{tab.labels[j]!r} cell names the system {ln['system']!r}")}


def _needs_owner(topo, etype: str) -> bool:
    """Is a thing of this type identified by who OWNS it as well as its name (a segment)?"""
    try:
        e = topo.entity(etype)
        return bool(e and "owner" in (e.resolution_keys or []))
    except Exception:  # noqa: BLE001
        return False


def load_payload_tables(store, doc_id: str) -> List[Dict[str, Any]]:
    """The tables of the document's current `table_extracted` event, as the payload stores them
    (typed rows, heading rows, cell spans and addresses) — what the expansion reads."""
    import json
    from . import service
    if not service.supports_tables(store):
        return []
    with store._lock:
        rows = store._conn.execute(
            "SELECT payload FROM event_log WHERE kind='table_extracted' "
            "AND json_extract(payload, '$.doc_id') = ? ORDER BY event_id DESC LIMIT 1",
            (doc_id,)).fetchall()
    if not rows:
        return []
    payload = json.loads(rows[0][0])
    return payload.get("tables") or []
