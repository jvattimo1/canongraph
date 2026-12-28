"""Period and basis normaliser: many phrasings of "when" and "on what footing", one slot each.

A PERIOD becomes one canonical string, derived from the months it covers and the memory's
fiscal-year start (`docdates.fiscal.start_month`; 1 = calendar). So "FY2025-26", "2025-26",
"year ended 31 March 2026" and "twelve months to Mar-26" are ONE slot in a memory whose year
starts in April, and DIFFERENT only where the facts differ.

    a day                        2025-03-31          ("as at 31 March 2025")
    a month                      2026-04             ("April 2026", "Apr-26", "2026/04")
    a fiscal quarter / half      FY27-Q1, FY26-H1      ("Q1 FY27", "FY27 Q1", "1H FY27", "H1 2026" at a
                                                      January start)
    a fiscal year                FY25                ("FY25", "FY2024-25", "year ended 31 Mar 2025"
                                                      at a March year-end; two-digit, as the gold
                                                      and the documents write it; 4 digits outside
                                                      2000-2099)
    a calendar year (when the    CY2025              ("calendar 2025", "2025" at a non-January start)
      fiscal year is not)
    any other span of months     2024-05..2025-04    ("LTM Apr-25", "YTD Apr-25" -> 2025-01..2025-04
                                                      at a January start; "Jul-24 to Jun-26")
    a projection year            Y1, Y2              ("year 1", "Yr 2"; document-scoped in the store)
    run-rate / "now"             the as-of month     ("current", "to date"); `current` unanchored
    nothing recognisable         the phrase's own slug, resolved=False

The label is a function of (first month, last month, day?, fy_start) only (`label`), so every
phrasing of the same months lands in the same string. A trailing window is "the N months ending
at the named month" (LTM/TTM, "year ended", "six months to"); YTD runs from the start of the
fiscal year containing the named month. Month precision: a day inside a window or YTD counts as
its month.

RELATIVE phrases name no months of their own: LTM / TTM, YTD, NTM, next / last / this month,
quarter, half or (fiscal) year, current / to date / run-rate. With `as_of` (the source
document's date, an ISO date or month) they are ANCHORED to it ("LTM" in a deck dated 30 April
2025 -> 2024-05..2025-04; "next quarter" -> the fiscal quarter after April's; "current" -> the
as-of month) and carry `relative` = the phrase's token. Without it they are `kind="unanchored"`,
`resolved=False`, `period` = the token ("LTM", "next_quarter", "this_year", "current"): the
observation store then scopes such a slot to its document so two documents' "LTM" never pool
(observations/slot.py). A projection year ("year 1" -> Y1) cannot be anchored by a date and is
always document-scoped there too.

LIMITATION (A5 review M2): stock and flow are not unified. "ARR as at 31 March 2025" is the
slot `2025-03-31` and "ARR FY25" is `FY25`, although for a point-in-time measure they can be the
same figure; a reader asking for one does not see the other.

BASIS comes from cue words anywhere in the phrase (the measure, the period or a basis column):

    actual     actual(s), reported, audited, historical, FY25A
    budget     budget, plan, planned, AOP, FY26B
    forecast   forecast, fcst, projected, projection, outlook, guidance, FY26E, FY26F
    target     target, goal
    pro_forma  pro forma
    run_rate   run rate, exit rate

"adjusted / underlying / normalised" is not a basis; it is returned as a qualifier (it names a
different measure: adjusted EBITDA). Cue words are removed from the residue the measure
dictionary sees. Two different cues in one phrase ("actual vs budget") are `ambiguous` and the
leftmost wins; callers that must not guess check that flag. No cue -> `basis=None`.

Pure, deterministic, no clock, no model. Period expressions are read with `docdates.parse`
(one grammar for FY25, Q3 FY26, 2025-26, H1 2026, dates, months) plus the shapes accounts use
that a document date does not need (windows, YTD, month shorthand, "year 1").
"""
from __future__ import annotations

import re
from typing import Dict, FrozenSet, List, NamedTuple, Optional, Tuple

from ..docdates import parse as DP

_I = re.IGNORECASE


class Period(NamedTuple):
    period: str                 # canonical ("" for empty input)
    resolved: bool
    start: Optional[int]        # first month, ordinal (year*12 + month-1)
    end: Optional[int]          # last month
    kind: str                   # day|month|quarter|half|year|span|window|ytd|relative|unanchored|unresolved|empty
    relative: Optional[str] = None  # the RELATIVE phrase it was read from ("LTM", "next_quarter",
    #                                 "current", "Y1"), when it names no months of its own


class Basis(NamedTuple):
    basis: Optional[str]
    qualifiers: FrozenSet[str]
    cues: Tuple[str, ...]       # the cue words as written, in text order
    ambiguous: bool


# ── labels ───────────────────────────────────────────────────────────────────────────────────

def label(a: int, b: int, day: Optional[str] = None, fy_start: int = 1) -> str:
    """The canonical label of the month interval [a, b] (ordinals). A function of the months and
    the fiscal-year start only."""
    if day and a == b:
        return day
    s = int(fy_start or 1)
    ya, ma = DP.ym(a)
    yb, mb = DP.ym(b)
    if a == b:
        return f"{ya:04d}-{ma:02d}"
    n = b - a + 1
    off = (ma - s) % 12                         # months since the fiscal year began
    fy_end = DP.ym(a - off + 11)[0]
    fy = f"FY{fy_end % 100:02d}" if 2000 <= fy_end <= 2099 else f"FY{fy_end}"
    if n == 12:
        if off == 0:
            return fy
        if ma == 1:
            return f"CY{ya}"
    elif n == 6 and off % 6 == 0:
        return f"{fy}-H{off // 6 + 1}"
    elif n == 3 and off % 3 == 0:
        return f"{fy}-Q{off // 3 + 1}"
    return f"{ya:04d}-{ma:02d}..{yb:04d}-{mb:02d}"


def _kind(a: int, b: int, day: Optional[str]) -> str:
    n = b - a + 1
    return "day" if day and a == b else "month" if n == 1 else {3: "quarter", 6: "half",
                                                                12: "year"}.get(n, "span")


# ── basis ────────────────────────────────────────────────────────────────────────────────────

_CUES: List[Tuple[str, "re.Pattern"]] = [
    ("pro_forma", re.compile(r"\bpro[\s-]?forma\b", _I)),
    ("run_rate", re.compile(r"\b(?:run[\s-]?rate|exit[\s-]rate)\b", _I)),
    ("target", re.compile(r"\b(?:targets?|targeted|goals?)\b", _I)),
    ("budget", re.compile(r"\b(?:budgets?|budgeted|plans?|planned|aop)\b", _I)),
    ("forecast", re.compile(r"\b(?:forecasts?|forecasted|forecasting|fcst|fcast|projected|"
                            r"projections?|outlook|guidance)\b", _I)),
    ("actual", re.compile(r"\b(?:actuals?|reported|audited|historic(?:al)?)\b", _I)),
]
_QUAL = re.compile(r"\b(?:adjusted|adj|underlying|normali[sz]ed)\b", _I)
_SUFFIX = re.compile(r"(?i)\b((?:(?:fy|cy)\s?'?\d{2,4}(?:\s?[-/]\s?\d{2,4})?)|(?:19|20)\d\d)([abefp])\b"
                     r"(?![\w-])")
_SUFFIX_BASIS = {"a": "actual", "b": "budget", "e": "forecast", "f": "forecast", "p": "forecast"}
_BASIS_WORDS = {"actual": "actual", "actuals": "actual", "budget": "budget", "forecast": "forecast",
                "target": "target", "pro_forma": "pro_forma", "proforma": "pro_forma",
                "pro forma": "pro_forma", "run_rate": "run_rate", "run rate": "run_rate",
                "plan": "budget", "projected": "forecast"}


def _basis_from(text: str, only: Optional[str] = None) -> Tuple[Basis, str]:
    """(Basis, text with the cue words cut out). `only`: cut just the cues that say that basis
    (the others are kept as words: an explicit basis was given)."""
    found: List[Tuple[int, str, str]] = []                  # (position, basis, as written)
    t = text

    def suffix(m):
        found.append((m.start(), _SUFFIX_BASIS[m.group(2).lower()], m.group(2)))
        return m.group(1)
    t = _SUFFIX.sub(suffix, t)
    spans = []
    for name, rx in _CUES:
        for m in rx.finditer(t):
            found.append((m.start(), name, m.group(0)))
            if only is None or name == only:
                spans.append((m.start(), m.end()))
    for a, b in sorted(spans, reverse=True):
        t = t[:a] + " " + t[b:]
    quals = frozenset("adjusted" for _ in _QUAL.finditer(t))
    found.sort()
    kinds = []
    for _, name, _w in found:
        if name not in kinds:
            kinds.append(name)
    return (Basis(kinds[0] if kinds else None, quals, tuple(w for _, _n, w in found),
                  len(kinds) > 1), re.sub(r"\s+", " ", t).strip())


def normalise_basis(*texts: Optional[str]) -> Basis:
    """The basis the cue words of `texts` (a basis column, a period label, a measure label) say.
    The first text that carries a cue decides. A bare canonical word ("budget", "pro_forma")
    is a cue like any other."""
    for t in texts:
        if not t:
            continue
        b, _ = _basis_from(str(t).replace("_", " "))
        if b.basis or b.qualifiers:
            return b
    return Basis(None, frozenset(), (), False)


# ── atoms: one date expression -> months ─────────────────────────────────────────────────────

_MONTHS = DP._MONTHS
_MON_SHORT = re.compile(r"(?<![\w])(?P<w>[a-z]+)\.?(?P<sep>[\s\-/']*)(?P<y>\d{2})(?!\d)", _I)
_DAY_MON_YY = re.compile(r"(?<![\w])(?P<d>\d{1,2})(?:st|nd|rd|th)?[\s\-/]+(?P<w>[a-z]+)\.?[\s\-/']+"
                         r"(?P<y>\d{2})(?!\d)", _I)
_NUM_MY = re.compile(r"(?<![\d/.\-])(?P<m>0?[1-9]|1[0-2])\s?/\s?(?P<y>(?:19|20)\d\d)(?![\d/])")
_Atom = Tuple[int, int, int, int, Optional[str]]            # (text start, text end, a, b, day)


def _atoms(t: str, fy: int) -> List[_Atom]:
    cands: List[_Atom] = []
    for d in DP.find(t, fy_start=fy):
        a, b = d["from_month"], d["to_month"]
        if d.get("range") and d.get("range_end"):
            b = DP.ordinal(int(d["range_end"]), 12)
        cands.append((d["start"], d["end"], a, b, d.get("day")))
    for m in _DAY_MON_YY.finditer(t):
        mo = _MONTHS.get(m["w"].lower())
        y = 2000 + int(m["y"])
        day = DP._valid_day(y, mo, int(m["d"])) if mo else None
        if day:
            cands.append((m.start(), m.end(), DP.ordinal(y, mo), DP.ordinal(y, mo), day))
    for m in _MON_SHORT.finditer(t):
        mo = _MONTHS.get(m["w"].lower())
        if mo and re.search(r"[\-/']", m["sep"]):           # "Apr 26" is a day, not a year
            y = 2000 + int(m["y"])
            cands.append((m.start(), m.end(), DP.ordinal(y, mo), DP.ordinal(y, mo), None))
    for m in _NUM_MY.finditer(t):
        y, mo = int(m["y"]), int(m["m"])
        cands.append((m.start(), m.end(), DP.ordinal(y, mo), DP.ordinal(y, mo), None))
    cands.sort(key=lambda c: (c[0], -(c[1] - c[0])))
    out: List[_Atom] = []
    for c in cands:
        if out and c[0] < out[-1][1]:
            continue
        out.append(c)
    return out


def _full_atom(side: str, fy: int) -> Optional[_Atom]:
    side = side.strip(" ,.;:()")
    if not side:
        return None
    for at in _atoms(side, fy):
        if at[0] <= 1 and at[1] >= len(side) - 1:
            return at
    return None


# ── prep ─────────────────────────────────────────────────────────────────────────────────────

_ORD = {"first": 1, "1st": 1, "second": 2, "2nd": 2, "third": 3, "3rd": 3, "fourth": 4, "4th": 4}
_NUMW = {"one": 1, "two": 2, "three": 3, "four": 4, "five": 5, "six": 6, "nine": 9, "twelve": 12}


def _prep(t: str) -> str:
    t = (t or "").replace(" ", " ")
    t = re.sub(r"[‐-―−]", "-", t)
    t = re.sub(r"(?i)\b(first|1st|second|2nd|third|3rd|fourth|4th)\s+quarter(?:\s+of)?\b",
               lambda m: f"Q{_ORD[m.group(1).lower()]}", t)
    t = re.sub(r"(?i)\b(first|1st|second|2nd)\s+half(?:[\s-]year)?(?:\s+of)?\b",
               lambda m: f"H{_ORD[m.group(1).lower()]}", t)
    t = re.sub(r"(?i)\b(?:fiscal|financial|accounting)\s+(?:year\s+)?(?=(?:fy\s*)?'?\d)", "FY", t)
    t = re.sub(r"(?i)\b(?:calendar(?:\s+year)?|cy)\s*'?(\d{4})\b", r"\1", t)
    t = re.sub(r"(?i)\b(?:calendar(?:\s+year)?|cy)\s*'?(\d{2})\b", r"20\1", t)
    t = re.sub(r"(?i)\bfull[\s-]year\b", " ", t)
    return t


def _as_of_month(as_of: Optional[str]) -> Optional[int]:
    m = re.match(r"\s*((?:19|20)\d\d)-(\d{1,2})", as_of or "")
    return DP.ordinal(int(m.group(1)), int(m.group(2))) if m and 1 <= int(m.group(2)) <= 12 else None


# ── the handlers, most specific first ────────────────────────────────────────────────────────

_RANGE = re.compile(r"^(?:from\s+|between\s+|for\s+|in\s+)?(?P<l>.+?)\s*(?:\.\.|\s+to\s+|\s+through\s+"
                    r"|\s+until\s+|\s+-\s+|\s+and\s+)\s*(?P<r>.+)$", _I)
_CONN = r"(?:\s*(?:ended|ending|ends|end|to|on|at|as\s+at|as\s+of|of|in|:|-|,)\s*)*"
_WINDOW = re.compile(
    rf"(?:(?P<ltm>\bltm\b|\bttm\b|\bl12m\b|\bt12m\b|\b(?:last|trailing)\s+(?:12|twelve)[\s-]+months?)"
    rf"|(?P<fye>\bfye\b)"
    rf"|\b(?:(?P<n>\d{{1,2}}|one|three|six|nine|twelve)[\s-]+months?|(?P<u>year|quarter|"
    rf"half[\s-]?year|fiscal\s+year|financial\s+year))\s+(?:ended|ending|ends|end|to)\b)", _I)
_YTD = re.compile(r"\b(?:fytd|ytd|year[\s-]to[\s-]date)\b", _I)
_REL = re.compile(r"(?<![\w-])(?:year|yr|y)\s?-?(?P<n>\d{1,2}|one|two|three|four|five)\b(?!\s*"
                  r"(?:ended|ending|to)\b)(?![\d%.])", _I)
_CURRENT = re.compile(r"\b(?:current|latest|to\s+date|now|today|present)\b", _I)


def _adjacent(atoms: List[_Atom], lo: int, hi: int) -> Optional[_Atom]:
    """The atom right after position `hi` (<= 2 characters of connectors), else right before `lo`."""
    for at in atoms:
        if 0 <= at[0] - hi <= 2:
            return at
    for at in atoms:
        if 0 <= lo - at[1] <= 2:
            return at
    return None


def _try_window(t: str, atoms, fy) -> Optional[Tuple[int, int, int, int, str]]:
    for m in _WINDOW.finditer(t):
        # let the connectors after the cue be consumed
        tail = re.compile(_CONN).match(t, m.end())
        hi = tail.end() if tail else m.end()
        at = _adjacent(atoms, m.start(), hi)
        if not at:
            continue
        if m.group("ltm") or m.group("fye"):
            n = 12
        elif m.group("n"):
            w = m.group("n").lower()
            n = int(w) if w.isdigit() else _NUMW[w]
        else:
            u = m.group("u").lower()
            n = 3 if u == "quarter" else 6 if u.startswith("half") else 12
        b = at[3]
        lo = min(m.start(), at[0])
        hi2 = max(m.end(), at[1])
        return lo, hi2, b - n + 1, b, "window"
    return None


def _try_ytd(t: str, atoms, fy, as_of) -> Optional[Tuple[int, int, int, int, str]]:
    m = _YTD.search(t)
    if not m:
        return None
    tail = re.compile(_CONN).match(t, m.end())
    at = _adjacent(atoms, m.start(), tail.end() if tail else m.end())
    if at:
        b, lo, hi = at[3], min(m.start(), at[0]), max(m.end(), at[1])
    else:
        b = _as_of_month(as_of)
        lo, hi = m.start(), m.end()
        if b is None:
            return lo, hi, None, None, "ytd@"                # unanchored, but consumed
    a = b - ((DP.ym(b)[1] - int(fy or 1)) % 12)
    return lo, hi, a, b, ("ytd" if at else "ytd@")


def find_period(text: str, fy_start: int = 1, as_of: Optional[str] = None
                ) -> Tuple[Optional[Period], str]:
    """(Period | None, text with the period words cut out) for already basis-stripped text."""
    t = _prep(text)
    fy = int(fy_start or 1)
    if not t.strip():
        return None, ""
    # 1. an explicit range of two date expressions
    whole = t.strip()
    m = _RANGE.match(whole)
    if m:
        l, r = _full_atom(m.group("l"), fy), _full_atom(m.group("r"), fy)
        if l and r and l[2] <= r[3]:
            a, b = l[2], r[3]
            return Period(label(a, b, None, fy), True, a, b, "span"), ""
    atoms = _atoms(t, fy)
    # 2. windows ("LTM Apr-25", "year ended 31 March 2025", "six months to Sep-25")
    hit = _try_window(t, atoms, fy)
    kind = "window"
    if hit is None:
        hit = _try_ytd(t, atoms, fy, as_of)
    rel = None
    if hit is None:
        m = _LTM_BARE.search(t)
        if m:
            hit, rel = _anchor("LTM", m, as_of, lambda b: (b - 11, b))
    elif hit[4] == "ytd@":                                  # YTD read against `as_of`
        rel, hit = "YTD", hit[:4] + ("ytd",)
    if hit is not None:
        lo, hi, a, b, kind = hit
        rest = _cut(t, lo, hi)
        if a is None:
            return Period(rel, False, None, None, "unanchored", rel), rest
        k = _kind(a, b, None) if kind == "window" else "ytd"
        return Period(label(a, b, None, fy), True, a, b, kind if k == "span" else k, rel), rest
    # 3. a relative phrase ("next quarter", "current year", "NTM"), anchored to `as_of`
    if not atoms:
        got = _try_relative(t, fy, as_of)
        if got is not None:
            return got
    # 4. a projection year ("year 1")
    m = _REL.search(t)
    if m and not atoms:
        w = m.group("n").lower()
        n = int(w) if w.isdigit() else _NUMW[w]
        return Period(f"Y{n}", True, None, None, "relative", f"Y{n}"), _cut(t, m.start(), m.end())
    # 5. a plain date expression
    if atoms:
        lo, hi, a, b, day = atoms[0]
        return Period(label(a, b, day, fy), True, a, b, _kind(a, b, day)), _cut(t, lo, hi)
    m = _CURRENT.search(t)
    if m:
        return _current(fy, as_of), _cut(t, m.start(), m.end())
    return None, re.sub(r"\s+", " ", t).strip()


_LTM_BARE = re.compile(r"\b(?:ltm|ttm|l12m|t12m|(?:last|trailing)\s+(?:12|twelve)[\s-]+months?)\b", _I)
_RELATIVE = re.compile(
    r"\b(?:(?P<dir>next|following|coming|last|prior|previous|preceding|this|current)\s+"
    r"(?P<unit>month|quarter|qtr|half(?:[\s-]?year)?|(?:fiscal\s+|financial\s+)?year)\b"
    r"|(?P<ntm>ntm|(?:next|forward|coming)\s+(?:12|twelve)[\s-]+months?))", _I)
_DIR = {"next": 1, "following": 1, "coming": 1, "last": -1, "prior": -1, "previous": -1,
        "preceding": -1, "this": 0, "current": 0}


def _anchor(token, m, as_of, months):
    """A handler hit for relative phrase `m` anchored to `as_of` (a == None: unanchored)."""
    b = _as_of_month(as_of)
    if b is None:
        return (m.start(), m.end(), None, None, "window"), token
    a, z = months(b)
    return (m.start(), m.end(), a, z, "window"), token


def _try_relative(t: str, fy: int, as_of: Optional[str]) -> Optional[Tuple[Period, str]]:
    m = _RELATIVE.search(t)
    if not m:
        return None
    if m.group("ntm"):
        token, span = "NTM", (lambda b: (b + 1, b + 12))
    else:
        d = _DIR[m.group("dir").lower()]
        u = m.group("unit").lower()
        unit = "quarter" if u in ("quarter", "qtr") else "half" if u.startswith("half") else \
            "month" if u == "month" else "year"
        size = {"month": 1, "quarter": 3, "half": 6, "year": 12}[unit]
        token = f"{'next' if d > 0 else 'last' if d < 0 else 'this'}_{unit}"

        def span(b, size=size, d=d):
            off = (DP.ym(b)[1] - fy) % 12 % size          # months into the fiscal unit
            a = b - off + d * size
            return a, a + size - 1
    rest = _cut(t, m.start(), m.end())
    b = _as_of_month(as_of)
    if b is None:
        return Period(token, False, None, None, "unanchored", token), rest
    a, z = span(b)
    return Period(label(a, z, None, fy), True, a, z, _kind(a, z, None), token), rest


def _current(fy: int, as_of: Optional[str]) -> Period:
    """"current", "to date", a run-rate: the as-of month, else unanchored."""
    b = _as_of_month(as_of)
    if b is None:
        return Period("current", False, None, None, "unanchored", "current")
    return Period(label(b, b, None, fy), True, b, b, "month", "current")


def _cut(t: str, a: int, b: int) -> str:
    return re.sub(r"\s+", " ", t[:a] + " " + t[b:]).strip()


def strip(text: str, fy_start: int = 1, as_of: Optional[str] = None,
          only_basis: Optional[str] = None) -> Tuple[str, Optional[Period], Basis]:
    """(residue, Period | None, Basis): the phrase with its basis cues and period words removed.
    What the measure dictionary reads. `only_basis`: remove only that basis's cue words."""
    basis, t = _basis_from(_prep_dashes(text), only_basis)
    p, rest = find_period(t, fy_start, as_of)
    rest = re.sub(r"(?i)\b(?:as\s+at|as\s+of|for\s+the|for|during|from|between|in|at)\b\s*$", "", rest)
    rest = re.sub(r"(?i)^\s*(?:as\s+at|as\s+of|for\s+the|for|during|from|between)\b", " ", rest)
    return re.sub(r"\s+", " ", rest).strip(" ,.;:()-"), p, basis


def _prep_dashes(t: str) -> str:
    return (t or "").replace(" ", " ")


def _slug(text: str) -> str:
    return "_".join(re.findall(r"[a-z0-9]+", (text or "").lower()))


def normalise_period(text: str, fy_start: int = 1, as_of: Optional[str] = None) -> Period:
    """The canonical period of a phrase; basis cue words in it are ignored. Never raises."""
    if not (text or "").strip():
        return Period("", False, None, None, "empty")
    residue, p, basis = strip(text, fy_start, as_of)
    if p is not None:
        return p
    if basis.basis == "run_rate":
        return _current(int(fy_start or 1), as_of)
    return Period(_slug(residue) or _slug(text), False, None, None, "unresolved")
