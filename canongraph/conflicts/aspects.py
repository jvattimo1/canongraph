"""The ASPECT model (CG 2.8): two claims are compared only when they are LIKE — the same measure of
the same entity, at the same grain, in the same unit class. Deterministic and explainable: every
rule here returns a reason in words, and every finding can say in one line what it compares.

A claim's aspect is (entity, measure, unit, grain, scope):

  measure  the metric's label, normalized (conflicts/measures.py) — "Won ARR" is not "ARR": extra
           words that are not plain modifiers (total, annual, current …) make a different measure
  unit     the KIND of number: count | currency | amount (a magnitude with no currency, "30K") |
           percent | duration ("6 months") | quantity:<unit> ("4 GWh") | number (unknown)
  grain    entity (a figure about the entity itself) — table cells qualify only when the row's
           label column is the table's KEY (each row a different thing), never a grouping column
           (Segment, Region, Stage: those cells are per-item values of the group's members)
  scope    period / definition / segment / … (conflicts/scope.py)

Rejected outright (never a claim): numbers inside identifiers ("X9QR", "v2.1.0", "K.4.1"),
outline / section / list numbers ("5.4 Data Retention", a line starting "4 No …"), reference
numbers ("Rev 4", "page 12", "clause 4"), version numbers ("SAML 2.0"), date fragments
("2026-03-14"), and table columns whose heading is a topic rather than a measure ("Security",
"Hiring": a scorecard's dimensions).
"""
from __future__ import annotations

import re
from typing import Any, Dict, List, Optional, Sequence, Tuple

# ── junk numbers ─────────────────────────────────────────────────────────────────────────────

_REF_WORDS = (r"(?:section|sect|sec|clause|para|paragraph|chapter|ch|appendix|annex|schedule|"
              r"exhibit|item|note|page|pages|p|pp|slide|figure|fig|table|step|phase|tier|level|"
              r"version|ver|v|rev|revision|release|iso|nist|no|row|line|ref|id|article|art|"
              r"part|rule|question|gen|generation|ipv|http|tls|oauth|web|priority|rank|ranked|"
              r"top|option|scenario|wave|round|sprint)")
_REF_BEFORE = re.compile(rf"(?:\b{_REF_WORDS}\.?|[§#\[])\s*$", re.IGNORECASE)
_LEGAL_AFTER = re.compile(r"\s*(?:C\.\s?F\.\s?R|U\.\s?S\.\s?C|CFR|USC|FAR|DFARS)\b")
_DATE_TOKEN = re.compile(r"\d{4}-\d{1,2}-\d{1,2}|\d{1,2}/\d{1,2}/\d{2,4}|\d{1,2}:\d{2}")
_BULLETS = " \t\n-–—•*·>|:()[]"


def junk_number(text: str, start: int, end: int, *, unitless: bool = True) -> Optional[str]:
    """Why the number written at text[start:end] is NOT a quantity, or None.

    `unitless`: the number carries no currency, %, magnitude or qualifier (only those can be an
    outline / list / version number)."""
    tok = text[start:end].strip()
    end = start + len(text[start:end].rstrip())
    start = end - len(tok)          # NUMBER_RE may take a space before the number
    left = text[start - 1] if start > 0 else ""
    right = text[end] if end < len(text) else ""
    if left.isalnum() or left == "_" or right.isalpha() or right == "_":
        return "part of an identifier"
    # cg49: a footnote marker glued to a word or heading — "Sales(1)", "Net Sales(2)"
    if left == "(" and right == ")" and re.fullmatch(r"\d{1,2}", tok) and start >= 2 and \
            (text[start - 2].isalpha() or text[start - 2] in ")’'"):
        return "a footnote marker"
    if left == "." and start >= 2 and text[start - 2].isalnum():
        return "part of a dotted reference number"
    if re.match(r"\.\d", text[end:end + 2]):
        return "part of a dotted reference number"
    for m in _DATE_TOKEN.finditer(text[max(0, start - 11):end + 11]):
        a = max(0, start - 11) + m.start()
        if a <= start and end <= a + len(m.group(0)) + 0:
            return "part of a date or time"
    if left in "-/" and start >= 2 and text[start - 2].isdigit():
        return "part of a date or code"
    if _REF_BEFORE.search(text[max(0, start - 14):start]):
        return "a reference number (section, page, version, row …)"
    # cg31: a legal citation ("48 C.F.R. 33.2", "26 U.S.C."), a clause id ("3052.239-90"), the
    # "$'000" of a column heading
    if _LEGAL_AFTER.match(text, end):
        return "a legal citation"
    if re.match(r"-\d", text[end:end + 2]) and "." in tok:
        return "part of a clause or reference id"
    if re.fullmatch(r"0{3}", tok) and left in "’'‘$£€":
        return "a unit heading ($'000)"
    if not unitless:
        return None
    nxt = text[end:end + 2]
    if re.fullmatch(r"\d+\.\d+", tok):
        if re.match(r" [A-Z]", nxt):
            return "an outline / section number"
        prev = re.search(r"([A-Za-z][A-Za-z]*)\s$", text[max(0, start - 20):start])
        if tok.endswith(".0") or (prev and re.search(r"[a-z][A-Z]|^[A-Z][a-z]*[A-Z]",
                                                      prev.group(1))):
            return "a version number"
    if re.fullmatch(r"\d{1,3}", tok) and re.match(r"[:.)]\s+[A-Z]", text[end:end + 3]):
        return "a list label (\"1: …\", \"2) …\")"
    if re.fullmatch(r"\d{1,3}", tok) and not text[:start].strip(_BULLETS) and \
            re.match(r" [A-Z]", nxt):
        return "a list or row number"
    return None


# ── value units ──────────────────────────────────────────────────────────────────────────────

_DURATION = re.compile(r"\s*-?\s*(?:days?|weeks?|months?|years?|yrs?|hours?|hrs?|minutes?|mins?)"
                       r"\b", re.IGNORECASE)
_PHYS = re.compile(r"\s*(GWh|MWh|kWh|TWh|GW|MW|kW|tonnes?|tons?|kg|km|miles?|TEUs?|bbl|boe|"
                   r"sq\.? ?ft|m2|m²|litres?|liters?|gallons?)\b")
# measures that are counts by nature: a plain number stated for them is a count
COUNT_MEASURES = {"headcount", "customers", "fleet"}
_UNIT_WORDS = {"days", "weeks", "months", "years", "hours", "minutes", "times", "points",
               "percent", "dollars", "pounds", "euros", "units"}


def after_unit(text: str, end: int) -> Tuple[Optional[str], str]:
    """(unit class, unit text) a number's following words give it: duration / quantity."""
    m = _DURATION.match(text, end)
    if m:
        return "duration", m.group(0).strip()
    m = _PHYS.match(text, end)
    if m:
        return "quantity:" + m.group(1).lower(), m.group(1)
    return None, ""


def counted_noun(text: str, end: int, val: Optional[Dict[str, Any]] = None) -> Optional[str]:
    """The plural noun a bare number directly counts ("4 clients", "2400+ clients"), or None. A
    number with a currency, a % or a magnitude ("$48M reflects …") counts nothing."""
    if val and (val.get("currency") or val.get("unit") or re.search(
            r"\d\s?(?:k|m|mm|mn|bn|b|thousand|million|billion)\b", str(val.get("text") or ""),
            re.IGNORECASE)):
        return None
    m = re.match(r"\s*\+?\s*([a-z][a-z-]{2,})\b", text[end:end + 30])
    if not m:
        return None
    w = m.group(1)
    if w in _UNIT_WORDS or not w.endswith("s") or w.endswith("ss"):
        return None
    return w


def _singular(w: str) -> str:
    if len(w) > 4 and w.endswith("ies"):
        return w[:-3] + "y"
    if len(w) > 3 and w.endswith("s") and not w.endswith(("ss", "us", "is")):
        return w[:-1]
    return w


def noun_is_measure(noun: str, key: str, surfaces: Sequence[str]) -> bool:
    """Does the counted noun name THIS measure ("trucks" for fleet, "restaurants" for
    restaurant_count)?"""
    s = _singular(noun)
    return noun in surfaces or s in surfaces or s in key.split("_") or \
        any(_singular(x) == s for sf in surfaces for x in sf.split())


def text_unit(val: Dict[str, Any], key: str, counted: bool, after: Optional[str]) -> str:
    if val.get("unit") in ("%", "pp"):
        return "percent"
    if after:
        return after
    if val.get("currency"):
        return "currency"
    if counted or key in COUNT_MEASURES:
        return "count"
    if re.search(r"\d\s?(?:k|m|mm|mn|bn|b|thousand|million|billion)\b",
                 str(val.get("text") or ""), re.IGNORECASE):
        return "amount"
    return "number"


def value_unit(val: Dict[str, Any]) -> str:
    """The unit class of a graph fact's value (no surrounding words to read)."""
    if val.get("unit") in ("%", "pp"):
        return "percent"
    if val.get("currency"):
        return "currency"
    return "number"


_MONEYISH = {"currency", "amount"}


def units_compatible(a: str, b: str) -> Tuple[bool, str]:
    """Can numbers of unit classes a and b measure the same thing? (ok, why not)."""
    a, b = a or "number", b or "number"
    pair = {a, b}
    if a == b or pair <= _MONEYISH or pair == {"ratio", "percent"}:
        return True, ""
    if "number" in pair:
        other = next(iter(pair - {"number"}))
        if other in ("count", "currency", "amount", "ratio") or other.startswith("quantity:"):
            return True, ""
    return False, f"{unit_label(a)} vs {unit_label(b)}"


_UNIT_LABEL = {"count": "a count", "currency": "a currency amount", "amount": "an amount",
               "percent": "a percentage", "duration": "a duration", "number": "a number",
               "ratio": "a ratio"}


def unit_label(u: str) -> str:
    if u and u.startswith("quantity:"):
        return "a quantity in " + u.split(":", 1)[1]
    return _UNIT_LABEL.get(u or "number", u)


# ── derived measures are bound tightly in prose ───────────────────────────────────────────────

_BIND = re.compile(
    r"^\s*(?:\([^)]{0,20}\)\s*)?(?:(?:is|was|were|are|of|at|to|stood|totall?ed|totall?ing|"
    r"reached|came|in|amounted|hit|grew|fell|rose|now|currently|reported|remains?|remained|"
    r"increased|decreased|declined)\s+|[:=]\s*)*$", re.IGNORECASE)


def bound(sent: str, sa: int, sb: int, n0: int, n1: int) -> bool:
    """A number is TIGHTLY bound to a measure phrase: "<measure> was / of / is / : <number>" or
    "<number> <measure>". Used for derived (non-lexicon) measures, whose surfaces are ordinary
    words ("security", "deals") that a loose window would pair with any nearby number."""
    if n0 >= sb:
        gap = sent[sb:n0].strip()
        return not gap or (bool(_BIND.match(gap + " ")) and len(gap.split()) <= 4)
    return not sent[n1:sa].strip(" +")


_BREAKDOWN = re.compile(r"^\s*[-•*·]?\s*(?P<label>[A-Z][\w&'/ ]{0,40}?)(?:\s*[:|]|\s+[-–—])\s+")


def breakdown_label(sent: str, sa: int) -> Optional[str]:
    """The category a breakdown line's figures belong to ("Rival - 4 clients" ->
    "Rival"), when the line starts "<Label> - …" and the measure comes after the label."""
    m = _BREAKDOWN.match(sent)
    if not m or sa < m.end("label"):
        return None
    return m.group("label")


def same_subject(a: Dict, b: Dict) -> bool:
    """Two table-row claims about one name are about the same thing unless their rows name
    disjoint organizations (conflicts/claims.row_orgs)."""
    ra, rb = a.get("row_orgs"), b.get("row_orgs")
    return not (ra and rb and not (ra & rb))


# ── tables ───────────────────────────────────────────────────────────────────────────────────

_MEASURE_WORDS = {"count", "number", "no", "total", "amount", "value", "price", "cost", "costs",
                  "revenue", "revenues", "sales", "arr", "mrr", "ebitda", "margin", "rate",
                  "ratio", "score", "days", "months", "years", "hours", "size", "volume", "avg",
                  "average", "median", "min", "max", "sum", "share", "growth", "prob",
                  "probability", "units", "qty", "quantity", "headcount", "fte", "ftes",
                  "employees", "customers", "backlog", "debt", "cash", "profit", "income",
                  "loss", "spend", "budget", "capacity", "fee", "fees", "capex", "opex",
                  "bookings", "pipeline", "weighted", "variance", "percent", "pct", "index"}
_COUNT_HDR = re.compile(r"^\s*(?:#|no\.?\s|number of\b|count\b|total\s+\w+s\b)|\bcount\s*$",
                        re.IGNORECASE)


def header_measure(header: str, cell_type: str) -> Tuple[Optional[str], str]:
    """(unit class, why) when a numeric column heading is a MEASURE; (None, why not) when it is a
    topic or a name ("Resilience", "Hiring", a segment name) — its cells are not claims."""
    h = " ".join(str(header or "").replace("_", " ").split())
    low = h.lower()
    words = re.findall(r"[a-z][a-z'&-]*", low)
    if re.search(r"[$£€%]|\b(?:usd|gbp|eur)\b|\((?:\$|£|€)?\s*(?:m|k|bn|000s?)\)", low):
        unit = "percent" if "%" in low else "currency"
        return unit, "the heading names a unit"
    if _COUNT_HDR.search(low):
        return "count", "the heading names a count"
    if any(w in ("days", "months", "years", "hours") for w in words):
        return "duration", "the heading names a duration"
    if any(w in ("rate", "prob", "probability", "ratio", "share", "margin") for w in words):
        return "ratio", "the heading names a rate"
    if any(w in _MEASURE_WORDS for w in words):
        return "number", "the heading names a measure"
    if words and len(words) <= 3 and words[-1].endswith("s") and not words[-1].endswith("ss") \
            and (cell_type or "").upper() == "INTEGER":
        return "count", "a plural noun heading over whole numbers (a count)"
    return None, f"the heading {h!r} is a topic, not a measure"


def row_key_column(text_cols: List[Dict], rows: List[Dict]) -> Tuple[Optional[Dict], str]:
    """The column that names each row's entity: the table's FIRST text column, when it is a KEY
    (its values are distinct). A first column that repeats is a GROUPING (Segment, Region,
    Stage): its rows are items of the group, and their cells are not figures OF the group."""
    if not text_cols:
        return None, "no text column names the rows"
    c = text_cols[0]
    vals = [str(r.get(c["name"])).strip().casefold() for r in rows
            if isinstance(r.get(c["name"]), str) and str(r.get(c["name"])).strip()]
    if not vals:
        return None, "the label column is empty"
    distinct = len(set(vals))
    if len(vals) > 2 and distinct / len(vals) < 0.9:
        label = c.get("label") or c.get("header") or c["name"]
        return None, (f"the row label column {label!r} repeats ({len(vals)} rows, {distinct} "
                      "values) — a grouping, not each row's entity")
    return c, "the row label column is the table's key"


def label_names(label: str, start: int, end: int) -> bool:
    """The linked name covers most of the row label (the label IS the entity, not a sentence
    that mentions it)."""
    core = len(label.strip()) or 1
    return (end - start) / core >= 0.6


# ── one line: what a finding compares ─────────────────────────────────────────────────────────

_BASIS = {"table_row": "a table row", "named": "named in the sentence", "graph": "a graph fact",
          "document_subject": "the document's subject"}


def compares(entity: str, aspect: str, a: Dict, b: Dict) -> str:
    """One line: what measure of what entity a finding compares —
    "Ardent Robotics · arr · a currency amount · named in the sentence / a table row · 2026-Q2"."""
    parts = [str(entity), aspect.replace("prop:", "").replace("_", " ")]
    ua, ub = a.get("unit"), b.get("unit")
    if ua or ub:
        known = [u for u in (ua, ub) if u and u != "number"]
        parts.append(unit_label(known[0] if known else "number") if len(set(known)) <= 1
                     else f"{unit_label(known[0])} / {unit_label(known[1])}")
    ba = _BASIS.get(a.get("entity_basis"), "named in the sentence")
    bb = _BASIS.get(b.get("entity_basis"), "named in the sentence")
    parts.append(ba if ba == bb else f"{ba} / {bb}")
    pa, pb = (a.get("scope") or {}).get("period"), (b.get("scope") or {}).get("period")
    if pa or pb:
        parts.append(pa if pa == pb or not pb else (pb if not pa else f"{pa} vs {pb}"))
    return " · ".join(parts)


# ── cg31: the measure is the HEAD of its phrase ──────────────────────────────────────────────
#
# Adversarial review of a 330-document diligence memory (docs/cg2/INTERACTIVE_R1.md): one in
# eight "conflicts" paired a measure word that was not what the number measured — "Tax on
# foreign income N" read as income, "Net increase in cash N" as cash, "Interest on bank
# deposits N" as deposits, "potential revenue uplift of up to N%" as revenue, "<product> pipeline
# grew N%" as growth, "Sales & Marketing - N" as sales. A lexicon or derived measure surface is
# the measure only when it is the HEAD of its noun phrase: every word attached before it is a
# scope word (a modifier, a definition — gross, net, adjusted, forecast, contracted —, a period
# or a determiner) or part of a linked name, and the word after it does not make it a different
# measure (growth, uplift, margin, mix, per …) or part of a name ("Internal Revenue Code").

_PHRASE_STOP = re.compile(r"[.,;:|()\[\]•●▪◦*=+\n\t\u2022]|\s[-–—]\s|\d")
_ALLOWED_BEFORE = {
    # determiners / possessives
    "the", "a", "an", "its", "their", "our", "his", "her", "this", "that", "these", "those",
    "company", "company's", "group's", "business", "firm", "firm's",
    # plain modifiers and scope words (scope.DEFINITIONS reads them as the claim's definition)
    "total", "overall", "combined", "group", "annual", "annualised", "annualized", "current",
    "reported", "planned", "targeted", "expected", "estimated", "projected", "forecast",
    "forecasted", "budget", "budgeted", "quarterly", "monthly", "yearly", "gross", "net",
    "adjusted", "recurring", "organic", "pro", "forma", "pro-forma", "gaap", "non-gaap",
    "constant", "currency", "run-rate", "contracted", "committed", "underlying", "headline",
    "consolidated", "audited", "unaudited", "actual", "actuals", "cumulative", "approximately",
    "about", "around", "roughly", "nearly", "over", "almost", "some", "only", "just", "all",
    # periods
    "fy", "ytd", "ltm", "ttm", "qtd", "mtd", "qoq", "yoy", "mom", "h1", "h2", "q1", "q2", "q3",
    "q4", "january", "february", "march", "april", "may", "june", "july", "august",
    "september", "october", "november", "december", "jan", "feb", "mar", "apr", "jun", "jul",
    "aug", "sep", "sept", "oct", "nov", "dec", "year-end", "quarter-end", "month-end",
    "full-year", "half-year", "prior", "previous", "last", "latest", "this", "next",
    # segments and geographies (scope.SEGMENT_RE / GEOS read them as the claim's scope)
    "segment", "division", "unit", "region", "regional", "channel", "vertical", "enterprise",
    "smb", "mid-market", "consumer", "public", "sector", "global", "international", "domestic",
    "worldwide", "european", "american", "british", "german", "french", "asian", "emea",
    "apac", "latam", "us", "uk", "eu", "north", "south", "east", "west", "europe", "asia"}
# words that end the phrase (the measure's phrase starts after them): verbs and conjunctions
_PHRASE_BREAK = {"is", "was", "were", "are", "be", "been", "has", "have", "had", "and", "or",
                 "but", "while", "whereas", "with", "reported", "recorded", "generated",
                 "posted", "achieved", "reached", "grew", "rose", "fell", "delivered", "saw",
                 "produced", "made", "makes", "hit", "showed", "shows", "employs", "employed",
                 "operates", "had", "holds", "held", "raised", "paid", "spent", "booked",
                 "closed", "ended", "ending", "finished", "expects", "expected", "targets",
                 "says", "said", "noted", "notes", "reports", "records", "at", "as", "when",
                 "where", "which", "that", "whose", "than", "then", "so", "if", "because",
                 "since", "after", "before", "by", "vs", "versus"}
_DERIVATIVE_AFTER = {
    "uplift", "uplifts", "growth", "increase", "increases", "decrease", "decreases",
    "decline", "declines", "reduction", "reductions", "margin", "margins", "mix", "multiple",
    "multiples", "potential", "opportunity", "opportunities", "impact", "upside", "downside",
    "target", "targets", "guidance", "per", "contribution", "split", "breakdown", "bridge",
    "waterfall", "variance", "gap", "delta", "change", "changes", "movement", "leakage",
    "code", "service", "act", "department", "agency", "authority", "office", "team", "teams",
    "function", "director", "manager", "lead", "head", "support", "operations", "cycle",
    "process", "system", "tool", "platform", "report", "reports", "strategy", "plan", "model",
    "recognition", "policy", "policies", "schedule", "stream", "streams", "line", "lines",
    "quota", "pipeline", "forecast", "forecasts", "budget", "budgets", "plan", "share",
    "attainment", "coverage", "conversion", "per-share", "yield", "ratio", "rate", "rates",
    "cost", "costs", "tax", "taxes", "expense", "expenses", "receipts", "payments",
    "receivable", "receivables", "payable", "payables", "generated", "used", "equivalents"}


_MAGNITUDE = ("million", "millions", "billion", "billions", "thousand", "thousands", "mn", "bn")


def measure_phrase_reason(sent: str, sa: int, sb: int,
                          named: Sequence[Tuple[int, int]] = ()) -> Optional[str]:
    """Why the measure surface at sent[sa:sb] is NOT what a number near it measures, or None.
    `named`: (start, end) spans in the sentence that are linked names (always allowed)."""
    # after: "revenue uplift", "ARR growth", "Revenue Code", "Sales & Marketing", "sales/marketing"
    m = re.match(r"\s*([&/])\s*[A-Za-z]", sent[sb:sb + 4])
    if m:
        return f"part of a compound ({sent[sa:sb]} {m.group(1)} …)"
    m = re.match(r"[\s-]*([A-Za-z][A-Za-z'-]*)", sent[sb:sb + 40])
    if m and sent[sb:sb + 1] in (" ", "-") and m.group(1).lower() in _DERIVATIVE_AFTER:
        return f"\"{sent[sa:sb]} {m.group(1)}\" is a different measure"
    # before: walk back over the words attached to it
    i = sa
    while True:
        j = i
        while j > 0 and sent[j - 1] == " ":
            j -= 1
        if j == 0 or _PHRASE_STOP.match(sent[j - 1:j]) or _PHRASE_STOP.match(sent[max(0, j - 3):j]):
            return None
        k = j
        while k > 0 and (sent[k - 1].isalpha() or sent[k - 1] in "'’-&"):
            k -= 1
        w = sent[k:j]
        if not w or not any(ch.isalpha() for ch in w):
            return None
        if any(a <= k and j <= b for a, b in named):
            return None
        if w.endswith(("'s", "’s", "'", "’")):
            return None                    # a possessive owns the phrase ("Voltra Cells' …")
        lw = w.lower().strip("'’-")
        if lw in _PHRASE_BREAK:
            return None
        # cg49: the number's own magnitude ("$6.4 million IT burden", "$6.9 million of annual
        # technology operating expense") — the amount is stated FOR the measure, not a longer name
        before = sent[:k].rstrip()
        if lw in _MAGNITUDE and before[-1:].isdigit():
            return None
        if lw == "of" and (before[-1:].isdigit() or
                           re.search(r"\d\s*(?:%s)$" % "|".join(_MAGNITUDE), before.lower())):
            return None
        if lw in _ALLOWED_BEFORE:
            i = k
            continue
        return f"\"{w} … {sent[sa:sb]}\": the measure is part of a longer one"


# measures that are an AMOUNT of money: a percentage stated for one is a share, a growth rate or
# a margin of it, never the amount (the share miner reads real shares, "30% of revenue")
MONEY_MEASURES = {"arr", "revenue", "recurring_revenue", "net_loss", "net_income", "ebitda",
                  "valuation", "cash", "funding"}

# relative periods: resolved against the DOCUMENT's own period (cg31) — "ARR growth of $X in the
# quarter" in one quarter's board pack and "$Y in the quarter" in another's are two quarters
RELATIVE_PERIOD = re.compile(
    r"\b(?P<q>(?:in|for|during|over|this|the|current)\s+(?:the\s+)?quarter|qoq|q-o-q|"
    r"quarter[- ]on[- ]quarter|quarter[- ]over[- ]quarter|in[- ]quarter)\b|"
    r"\b(?P<m>(?:in|for|during|over|this|the|current)\s+(?:the\s+)?month|mom|m-o-m|"
    r"month[- ]on[- ]month|month[- ]over[- ]month|in[- ]month)\b|"
    r"\b(?P<ytd>ytd|year[- ]to[- ]date|fytd)\b|"
    r"\b(?P<y>this\s+(?:financial\s+|fiscal\s+)?year)\b", re.IGNORECASE)


def relative_period(text: str) -> Optional[str]:
    """The grain of a relative period phrase in `text` (quarter / month / ytd / year), or None."""
    m = RELATIVE_PERIOD.search(text or "")
    if not m:
        return None
    if m.group("q"):
        return "quarter"
    if m.group("m"):
        return "month"
    return "ytd" if m.group("ytd") else "year"


_COPULA_GAP = re.compile(
    r"^\s*(?:\([^)]{0,40}\)\s*|,[^,]{0,80},\s*)?(?:[:\-–—|(]\s*(?:status\s*[:\-]?\s*)?|"
    r"(?:(?:is|was|are|were|(?:has|have|had)\s+been|been|being|remains?|remained|now|"
    r"currently|still|already|fully|largely|officially|finally|formally|successfully)\s+)+)$",
    re.IGNORECASE)


def status_said_of(gap: str) -> bool:
    """cg31: a status phrase is said OF the entity only through a copula or a label ("Atlas is
    complete", "Atlas, the depot programme, is underway", "Atlas: on hold") — "the unit has
    completed an acceptance test" and "a complete view of the unit" are not its status."""
    return bool(_COPULA_GAP.match(gap or ""))
