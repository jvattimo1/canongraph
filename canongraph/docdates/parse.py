"""Date expressions -> a month interval with a precision.

A date is a closed month interval `(from_month, to_month)` as ordinals (year*12 + month-1, the
same encoding `autonomy.timescope` and `conflicts.normalize` use, so every consumer compares the
same way) plus, for a day-precise date, the ISO day. Precision is one of

    day · month · quarter · half · year

Recognised forms (deterministic regexes, most specific first; a span claimed by an earlier form
is never re-read by a later one):

    2025-09-14 · 2025_09_14 · 20250914 · 250914 (YYMMDD — FILE NAMES ONLY, see below)
    3 March 2026 · 3rd Mar 2026 · March 3, 2026 · Oct 9th, 2024 · 03/03/2026 (only when the
        day/month order is unambiguous: one side > 12)
    Q3 2025 · 2025 Q3 · 3Q25 · H1 2024 · 1H24          (calendar quarters / halves)
    Q3 FY26 · FY26 Q3 · H1 FY26                         (single-year fiscal quarters / halves)
    Q3 2025-26 · FY2025-26 · FY25/26 · 2025-26          (split-year FISCAL labels, see below)
    FY26 · FY2026                                       (a single-year fiscal label)
    Feb 2021 · November, 2023 · Aug-2022 · JUN 2026 · 2026-April · 2025-08 · 2023-11
    2025 (a bare year) · 2024–2026 (a range: its FIRST year, flagged `range`)

FISCAL RULE (documented, not guessed per document). A memory has a FISCAL-YEAR START month
(`docdates.fiscal`: a person's setting, else inferred from documents that state it, else January —
the calendar default). Every function here takes it as `fy_start` (default 1 = today's readings).
  * A SINGLE-YEAR label — "FY26", "FY2026", "Q3 FY26", "H1 FY26", "FY26 Q3" — names the fiscal
    year by the calendar year in which it ENDS. With the calendar default FY2026 is Jan–Dec 2026
    (and "Q3 FY26" calendar Q3 2026, exactly as before). With an April start FY2026 is Apr 2025 –
    Mar 2026; July: Jul 2025 – Jun 2026; October: Oct 2025 – Sep 2026. Q1 is the first three
    months from the start (H1 the first six): April-start Q3 FY26 = Oct–Dec 2025.
  * A SPLIT-YEAR label — "2025-26", "FY2025-26", "Q3 2025-26" — names a fiscal year that
    straddles two calendar years, i.e. the one ending in 2026. With a non-January start it uses
    that start (July: FY2025-26 = Jul 2025 – Jun 2026). With the calendar default (a January
    start cannot straddle) it keeps the April-to-March reading (UK, India, Japan, Hong Kong …: the
    common straddling convention): FY2025-26 = Apr 2025 – Mar 2026, Q3 = Oct–Dec 2025.
  * Calendar expressions never move: "Q3 2026", "2026 Q3", "3Q26", "H1 2026", years, months, days.
  * Every fiscal reading carries `fiscal_src` ({kind: fy|fq|fh, year: the END year, n?, split})
    so `docdates.fold` can re-map a stored date when the setting changes (`fiscal_date`).

US FILE-NAME DATES (FILE NAMES ONLY, like the compact code): "4.13.26", "4.13.2026", "4-13-26",
"4_13_26" are month.day.year (month first, as filed in US data rooms), two-digit years 2010-2039,
a real calendar day. A run glued to another number ("1.1.13.1", "1.2.5.2.13" outline prefixes,
"4.13.26.1", "2025-4-13-26") and a run after a version word ("v4.3.12", "Version 4.3.12") are
never dates. "9.30" (month.day, no year) is read by `find_month_day` only when the caller can
supply the year (the file's own metadata, or another dated stamp in the name).

COMPACT CODES: "250914" is read as YYMMDD (2025-09-14) and ONLY in file names, where such codes
are a filing convention; in body text a six-digit run is far more often an id, an amount or a
reference. Years 2010–2039 only, and the day must exist.
"""
from __future__ import annotations

import datetime as _dt
import re
from typing import Dict, List, Optional

PRECISIONS = ("day", "month", "quarter", "half", "year")
_RANK = {p: i for i, p in enumerate(PRECISIONS)}

_MONTH_NAMES = ["january", "february", "march", "april", "may", "june", "july", "august",
                "september", "october", "november", "december"]
_MONTHS = {m: i + 1 for i, m in enumerate(_MONTH_NAMES)}
_MONTHS.update({m[:3]: i + 1 for i, m in enumerate(_MONTH_NAMES)})
_MONTHS.update({"sept": 9})
_ABBR = [m[:3].title() for m in _MONTH_NAMES]

_MON = (r"(?:jan(?:uary)?|feb(?:ruary)?|mar(?:ch)?|apr(?:il)?|may|june?|july?|aug(?:ust)?|"
        r"sep(?:t(?:ember)?)?|oct(?:ober)?|nov(?:ember)?|dec(?:ember)?)")
_Y4 = r"(?:19[89]\d|20[0-4]\d)"
_S = r"[ \t\u00a0]"      # a space that never crosses a line
_NB = r"(?<![\d.])"          # not glued to a preceding number or version dot
_NA = r"(?![\d])"


def ordinal(year: int, month: int) -> int:
    return year * 12 + (month - 1)


def ym(o: int):
    y, m0 = divmod(int(o), 12)
    return y, m0 + 1


def _y(s: str) -> int:
    s = s.lstrip("'")
    return int(s) if len(s) == 4 else 2000 + int(s)


def _mk(start, end, text, a, b, precision, *, day=None, fiscal=None, rng=False, extra=None):
    d = {"start": start, "end": end, "text": text, "from_month": a, "to_month": b,
         "precision": precision, "day": day}
    if fiscal:
        d["fiscal"] = fiscal
    if rng:
        d["range"] = True
    d.update(extra or {})
    d["label"], d["display"] = labels(d)
    return d


def labels(d: Dict) -> tuple:
    """(machine label, human display) for a parsed date dict."""
    a, b, p = d["from_month"], d["to_month"], d["precision"]
    ya, ma = ym(a)
    yb, mb = ym(b)
    if p == "day" and d.get("day"):
        y, m, dd = (int(x) for x in d["day"].split("-"))
        return d["day"], f"{dd} {_ABBR[m - 1]} {y}"
    if p == "month":
        return f"{ya:04d}-{ma:02d}", f"{_ABBR[ma - 1]} {ya}"
    fy = d.get("fiscal")
    span = f"{_ABBR[ma - 1]}–{_ABBR[mb - 1]} {yb}" if ya == yb else \
        f"{_ABBR[ma - 1]} {ya}–{_ABBR[mb - 1]} {yb}"
    if p == "quarter":
        if fy:
            return f"{fy} {d['q']}", f"{d['q']} {fy} ({span})"
        return f"{ya:04d}-Q{(ma - 1) // 3 + 1}", f"Q{(ma - 1) // 3 + 1} {ya}"
    if p == "half":
        if fy:
            return f"{fy} {d['h']}", f"{d['h']} {fy} ({span})"
        return f"{ya:04d}-H{1 if ma == 1 else 2}", f"H{1 if ma == 1 else 2} {ya}"
    if fy:
        return fy, f"{fy} ({span})"
    return f"{ya:04d}", f"{ya}"


def _valid_day(y, m, d) -> Optional[str]:
    try:
        return _dt.date(y, m, d).isoformat()
    except ValueError:
        return None


def _fiscal_label(y: int) -> str:
    return f"FY{y}-{(y + 1) % 100:02d}"


FISCAL_KINDS = ("fy", "fq", "fh")


def _fiscal_bounds(kind: str, year: int, n: Optional[int], start: int, split: bool):
    """(first, last, precision) of a fiscal label under a fiscal-year start month. `year` is the
    calendar year the fiscal year ENDS in. A January start reads a split-year label April–March
    (a calendar year cannot straddle two); see the module docstring."""
    s = int(start or 1)
    if s == 1 and split:
        s = 4
    end = ordinal(year, 12) if s == 1 else ordinal(year, s - 1)
    a = end - 11
    if kind == "fq":
        a += 3 * (int(n) - 1)
        return a, a + 2, "quarter"
    if kind == "fh":
        a += 6 * (int(n) - 1)
        return a, a + 5, "half"
    return a, end, "year"


def _fiscal(m, kind: str, year: int, n: Optional[int], split: bool, start: int):
    """A parsed fiscal label as a date dict (with its `fiscal_src`)."""
    a, b, prec = _fiscal_bounds(kind, year, n, start, split)
    src = {"kind": kind, "year": year, "split": bool(split)}
    if n is not None:
        src["n"] = int(n)
    extra = {"fiscal_src": src}
    if kind == "fq":
        extra["q"] = f"Q{n}"
    elif kind == "fh":
        extra["h"] = f"H{n}"
    if split:
        fy = _fiscal_label(year - 1)
    elif int(start or 1) != 1:
        fy = f"FY{year}"
    else:
        fy = None                             # the calendar reading keeps its calendar label
    s0, e0, text = (m.start(), m.end(), m[0]) if m is not None else (0, 0, "")
    return _mk(s0, e0, text, a, b, prec, fiscal=fy, extra=extra)


def fiscal_date(src: Dict, start: int = 1) -> Optional[Dict]:
    """The date a recorded fiscal label (`fiscal_src`) names under `start` — how `docdates.fold`
    re-maps a stored date when the memory's fiscal-year start changes."""
    try:
        kind, year = src["kind"], int(src["year"])
    except (KeyError, TypeError, ValueError):
        return None
    if kind not in FISCAL_KINDS:
        return None
    return _fiscal(None, kind, year, src.get("n"), bool(src.get("split")), start)


# ── the forms, most specific first ──────────────────────────────────────────────────────────

def _f_iso_day(m):
    y, mo, d = int(m["y"]), int(m["m"]), int(m["d"])
    day = _valid_day(y, mo, d)
    return day and _mk(m.start(), m.end(), m[0], ordinal(y, mo), ordinal(y, mo), "day", day=day)


def _f_compact6(m):
    y, mo, d = 2000 + int(m["yy"]), int(m["m"]), int(m["d"])
    if not 2010 <= y <= 2039:
        return None
    day = _valid_day(y, mo, d)
    return day and _mk(m.start(), m.end(), m[0], ordinal(y, mo), ordinal(y, mo), "day", day=day,
                       extra={"code": "YYMMDD"})


_VERSION_WORD = re.compile(r"(?:\bv|\bver|\bversion|\brev|\brevision|\brelease|\bbuild)[ .\-_]*$",
                           re.IGNORECASE)


def _f_us_numeric(m):
    mo, d = int(m["m"]), int(m["d"])
    ys = m["y"]
    y = int(ys) if len(ys) == 4 else 2000 + int(ys)
    if not 2010 <= y <= 2039 or not 1 <= mo <= 12:
        return None
    if _VERSION_WORD.search(m.string[max(0, m.start() - 12):m.start()]):
        return None
    day = _valid_day(y, mo, d)
    return day and _mk(m.start(), m.end(), m[0], ordinal(y, mo), ordinal(y, mo), "day", day=day,
                       extra={"code": "M.D.Y"})


def _f_dmy_words(m):
    mo = _MONTHS.get(m["mon"].lower().rstrip("."))
    if not mo:
        return None
    y, d = int(m["y"]), int(m["d"])
    day = _valid_day(y, mo, d)
    return day and _mk(m.start(), m.end(), m[0], ordinal(y, mo), ordinal(y, mo), "day", day=day)


def _f_numeric(m):
    a, b, y = int(m["a"]), int(m["b"]), int(m["y"])
    if a > 12 and b <= 12:
        d, mo = a, b
    elif b > 12 and a <= 12:
        d, mo = b, a
    elif a == b:
        d, mo = a, b
    else:
        return None                          # 03/04/2026: day-first or month-first? Not guessed.
    day = _valid_day(y, mo, d)
    return day and _mk(m.start(), m.end(), m[0], ordinal(y, mo), ordinal(y, mo), "day", day=day)


def _f_fiscal_q(m, fy=1):
    y, y2, q = int(m["y"]), int(m["y2"]), int(m["q"])
    if y2 % 100 != (y + 1) % 100:
        return None
    return _fiscal(m, "fq", y + 1, q, True, fy)     # calendar default: Q1 = Apr–Jun of `y`


def _f_quarter(m, fy=1):
    y, q = _y(m["y"]), int(m["q"])
    if (m.groupdict().get("fy") or "").strip():
        return _fiscal(m, "fq", y, q, False, fy)    # "Q3 FY26": a fiscal quarter
    a = ordinal(y, 3 * q - 2)
    return _mk(m.start(), m.end(), m[0], a, a + 2, "quarter")


def _f_half(m, fy=1):
    y, h = _y(m["y"]), int(m["h"])
    if (m.groupdict().get("fy") or "").strip():
        return _fiscal(m, "fh", y, h, False, fy)    # "H1 FY26": a fiscal half
    a = ordinal(y, 1 if h == 1 else 7)
    return _mk(m.start(), m.end(), m[0], a, a + 5, "half")


def _f_fy_part(m, fy=1):
    """"FY26 Q3" / "FY2026 H1": the fiscal year first, then its quarter or half."""
    y = _y(m["y"])
    if m["q"]:
        return _fiscal(m, "fq", y, int(m["q"]), False, fy)
    return _fiscal(m, "fh", y, int(m["h"]), False, fy)


def _f_fiscal_year(m, fy=1):
    y, y2 = _y(m["y"]), int(m["y2"])
    if y2 % 100 != (y + 1) % 100:
        return None
    return _fiscal(m, "fy", y + 1, None, True, fy)


def _f_fy(m, fy=1):
    return _fiscal(m, "fy", _y(m["y"]), None, False, fy)


def _f_mon_year(m):
    mo = _MONTHS.get(m["mon"].lower().rstrip("."))
    if not mo:
        return None
    y = _y(m["y"])
    return _mk(m.start(), m.end(), m[0], ordinal(y, mo), ordinal(y, mo), "month")


def _f_iso_month(m):
    y, mo = int(m["y"]), int(m["m"])
    if not 1 <= mo <= 12:
        return None
    return _mk(m.start(), m.end(), m[0], ordinal(y, mo), ordinal(y, mo), "month")


def _f_split_year(m, fy=1):
    y, y2 = int(m["y"]), int(m["y2"])
    if y2 != (y + 1) % 100:
        return None
    return _fiscal(m, "fy", y + 1, None, True, fy)


def _f_year_range(m):
    y, y2 = int(m["y"]), int(m["y2"])
    if not y < y2 <= y + 15:
        return None
    return _mk(m.start(), m.end(), m[0], ordinal(y, 1), ordinal(y, 12), "year", rng=True,
               extra={"range_end": y2})


def _not_a_year(m) -> bool:
    """A four-digit run that is a code, a number or a phone group, not a year: "ISO 27001:2022",
    "+44 2071 234 567", "$2019", "No. 2019", "2019%"."""
    s = m.string
    before = s[max(0, m.start() - 14):m.start()]
    after = s[m.end():m.end() + 6]
    return bool(re.search(r"\d\s?[:/]\s?$|[$£€¥#%]\s?$|\bno\.?\s?$|(?:\+\d{1,3}|\(\d+\))[ \-]?(?:\d+[ \-])?$",
                          before, re.IGNORECASE)
                or re.match(r"[ \-]\d{3}\b|\s?%|[.,]\d|\s?(?:m|bn|k)\b", after, re.IGNORECASE))


def _f_year(m):
    if _not_a_year(m):
        return None
    y = int(m["y"])
    return _mk(m.start(), m.end(), m[0], ordinal(y, 1), ordinal(y, 12), "year")


_I = re.IGNORECASE
_FORMS = [
    (re.compile(rf"{_NB}(?P<y>{_Y4})[-_/.](?P<m>\d{{1,2}})[-_/.](?P<d>\d{{1,2}}){_NA}"),
     _f_iso_day, False),
    (re.compile(rf"{_NB}(?P<y>{_Y4})(?P<m>\d\d)(?P<d>\d\d){_NA}"), _f_iso_day, False),
    (re.compile(r"(?<![\d.])(?P<yy>[1-3]\d)(?P<m>[01]\d)(?P<d>[0-3]\d)(?![\d])"),
     _f_compact6, True),
    (re.compile(r"(?<![\d])(?<!\d[.\-_])(?P<m>\d{1,2})(?P<sep>[.\-_])(?P<d>\d{1,2})(?P=sep)"
                r"(?P<y>\d{4}|\d\d)(?!\d)(?![.\-_]\d)"), _f_us_numeric, True),
    (re.compile(rf"\b(?P<d>\d{{1,2}})(?:st|nd|rd|th)?[ \t\u00a0\-]+(?P<mon>{_MON})\.?,?[ \t\u00a0\-]+"
                rf"(?P<y>{_Y4})\b", _I), _f_dmy_words, False),
    (re.compile(rf"\b(?P<mon>{_MON})\.?[ \t\u00a0]+(?P<d>\d{{1,2}})(?:st|nd|rd|th)?,?[ \t\u00a0]+(?P<y>{_Y4})\b",
                _I), _f_dmy_words, False),
    (re.compile(rf"{_NB}(?P<a>\d{{1,2}})[/.](?P<b>\d{{1,2}})[/.](?P<y>{_Y4}){_NA}"),
     _f_numeric, False),
    (re.compile(rf"\bQ(?P<q>[1-4])[ \t\u00a0\-_]*(?:FY[ \t\u00a0]*)?(?P<y>{_Y4})[ \t\u00a0]*[-/–][ \t\u00a0]*(?P<y2>\d\d)\b", _I),
     _f_fiscal_q, False),
    (re.compile(rf"\bQ(?P<q>[1-4])[ \t\u00a0\-_']*(?P<fy>FY[ \t\u00a0]*'?)?(?P<y>{_Y4}|\d\d)\b", _I),
     _f_quarter, False),
    (re.compile(rf"\b(?P<y>{_Y4})[ \t\u00a0\-_]*Q(?P<q>[1-4])\b", _I), _f_quarter, False),
    (re.compile(r"\b(?P<q>[1-4])Q[ \t\u00a0\-_']*(?P<y>(?:19|20)\d\d|\d\d)\b", _I), _f_quarter, False),
    (re.compile(rf"\bH(?P<h>[12])[ \t\u00a0\-_']*(?P<fy>FY[ \t\u00a0]*'?)?(?P<y>{_Y4}|\d\d)\b", _I), _f_half,
     False),
    (re.compile(r"\b(?P<h>[12])H[ \t\u00a0\-_']*(?P<y>(?:19|20)\d\d|\d\d)\b", _I), _f_half, False),
    (re.compile(rf"\bFY[ \t\u00a0]*'?(?P<y>{_Y4}|\d\d)[ \t\u00a0\-_]*(?:Q(?P<q>[1-4])|H(?P<h>[12]))\b", _I),
     _f_fy_part, False),
    (re.compile(rf"\bFY[ \t\u00a0]*'?(?P<y>{_Y4}|\d\d)[ \t\u00a0]*[-/–][ \t\u00a0]*(?P<y2>\d\d(?:\d\d)?)\b", _I),
     _f_fiscal_year, False),
    (re.compile(rf"\bFY[ \t\u00a0]*'?(?P<y>{_Y4}|\d\d)\b", _I), _f_fy, False),
    (re.compile(rf"\b(?P<mon>{_MON})\.?[ \t\u00a0,\-_]*(?P<y>{_Y4}|'\d\d)(?![\d])", _I), _f_mon_year,
     False),
    (re.compile(rf"{_NB}(?P<y>{_Y4})[ \t\u00a0\-_]+(?P<mon>{_MON})\b", _I), _f_mon_year, False),
    (re.compile(rf"{_NB}(?P<y>{_Y4})[-_/.](?P<m>\d{{1,2}})(?!\d|\.\d)"), _f_iso_month, False),
    (re.compile(rf"{_NB}(?P<y>{_Y4})[ \t\u00a0]*[-/–][ \t\u00a0]*(?P<y2>\d\d)(?!\d|\.\d)"), _f_split_year, False),
    (re.compile(rf"{_NB}(?P<y>{_Y4})[ \t\u00a0]*[-–—][ \t\u00a0]*(?P<y2>{_Y4})(?!\d|\.\d)"), _f_year_range, False),
    (re.compile(rf"(?<![\d.A-Za-z])(?P<y>{_Y4})(?!\d|\.\d|[A-Za-z])"), _f_year, False),
]

# "Depot PlanNovember, 2023": slide/cell text glued without a space (PPTX runs).
_GLUED_MONTH = re.compile(
    r"(?<=[a-z])(?=(?:January|February|March|April|May|June|July|August|September|October|"
    r"November|December)\b)")


def unglue(text: str) -> str:
    """Insert a space where a capitalised month name is glued onto a lowercase word. Offsets move
    by the inserted spaces, so callers that need offsets into the original must not use this."""
    return _GLUED_MONTH.sub(" ", text or "")


_FISCAL_FORMS = (_f_fiscal_q, _f_quarter, _f_half, _f_fy_part, _f_fiscal_year, _f_fy,
                 _f_split_year)


def find(text: str, compact: bool = False, fy_start: int = 1) -> List[Dict]:
    """Every date expression in `text`, non-overlapping, most specific form first; in text order.
    `compact` also reads six-digit YYMMDD codes (file names only). `fy_start` is the memory's
    fiscal-year start month (1 = the calendar default; see FISCAL RULE)."""
    text = text or ""
    taken: List[tuple] = []
    out: List[Dict] = []
    for rx, fn, needs_compact in _FORMS:
        if needs_compact and not compact:
            continue
        for m in rx.finditer(text):
            a, b = m.start(), m.end()
            if any(a < y and x < b for x, y in taken):
                continue
            # "may" the verb, not the month
            if "mon" in m.groupdict() and (m["mon"] or "").lower() == "may" and \
                    fn is _f_mon_year and not re.match(r"[A-Z]", m["mon"]):
                continue
            d = fn(m, fy_start) if fn in _FISCAL_FORMS else fn(m)
            if not d:
                continue
            taken.append((a, b))
            out.append(d)
    out.sort(key=lambda d: d["start"])
    return out


_MONTH_DAY = re.compile(r"(?<![\w.\-])(?P<m>\d{1,2})\.(?P<d>\d{1,2})(?![\w%.\-]|\.\d)")


def find_month_day(text: str, year_hint: Optional[int] = None,
                   not_after: Optional[int] = None) -> List[Dict]:
    """"9.30" (month.day, no year) in a FILE NAME as a day-precise date. The year is `year_hint`
    (the file's metadata year, or another dated stamp in the name); when `not_after` (an ordinal
    month: the file's creation) would be passed, the year before is used - a file cannot be named
    for a day after it was made. Nothing is returned without a year. A bare "4.3" is far more
    often a number than a date, so the day must be 13-31, the token must stand alone (not glued to a letter, a percent,
    a second dot or number, or a version word) and be a real month and day."""
    if not year_hint:
        return []
    out: List[Dict] = []
    for m in _MONTH_DAY.finditer(text or ""):
        mo, d = int(m["m"]), int(m["d"])
        # day 13-31 only: "6.4" / "3.16 - Title" section and figure numbers are everywhere in
        # data-room names, and a day <= 12 cannot be told from them; never the name's first token
        if not 1 <= mo <= 12 or d < 13 or m.start() == 0 or _VERSION_WORD.search(text[max(0, m.start() - 12):m.start()]):
            continue
        y = int(year_hint)
        day = _valid_day(y, mo, d)
        if day and not_after is not None and ordinal(y, mo) > not_after:
            y -= 1
            day = _valid_day(y, mo, d)
        if not day or not 1990 <= y <= 2100:
            continue
        out.append(_mk(m.start(), m.end(), m[0], ordinal(y, mo), ordinal(y, mo), "day", day=day,
                       extra={"code": "M.D", "year_inferred": True}))
    return out


def parse_one(text: str, fy_start: int = 1) -> Optional[Dict]:
    """The single most specific date in a short string (a person's correction: "Feb 2021",
    "2021-02-15", "Q3 2025-26"). None when nothing parses."""
    got = find(text or "", compact=True, fy_start=fy_start)
    if not got:
        return None
    return sorted(got, key=lambda d: (_RANK[d["precision"]], d["start"]))[0]


def rank(precision: str) -> int:
    return _RANK.get(precision, len(PRECISIONS))


def public(d: Optional[Dict]) -> Optional[Dict]:
    """The stored/served shape of a date (no parse offsets)."""
    if not d:
        return None
    keep = ("label", "display", "from_month", "to_month", "precision", "day", "fiscal",
            "fiscal_src")
    return {k: d[k] for k in keep if d.get(k) is not None}


def from_iso_timestamp(stamp: str) -> Optional[Dict]:
    """A metadata timestamp — ISO 8601 ("2025-10-02T08:11:05Z") or a PDF date
    ("D:20210215103000+01'00'") — as a day-precise date. None when it cannot be read or is
    implausible (before 1990, or a well-known epoch placeholder)."""
    s = (stamp or "").strip()
    if s.startswith("D:"):
        s = s[2:]
    m = re.match(r"(\d{4})-?(\d{2})-?(\d{2})", s)
    if not m:
        return None
    y, mo, d = int(m[1]), int(m[2]), int(m[3])
    if y < 1990 or y > 2100 or (y, mo, d) in ((1980, 1, 1), (1904, 1, 1)):
        return None
    day = _valid_day(y, mo, d)
    if not day:
        return None
    return _mk(0, 0, stamp, ordinal(y, mo), ordinal(y, mo), "day", day=day)
