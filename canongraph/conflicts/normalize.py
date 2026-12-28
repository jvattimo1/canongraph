"""Claim VALUES, normalized so two statements can be compared honestly.

  numbers    "$38.4M", "38,400,000", "£3.2bn", "19%", "about 40%", "over 200", "c. 1,400 trucks"
             -> {value, low, high, unit, currency, magnitude, tol, qualifier}
  periods    "Q2 2026", "FY26", "H1 2026", "June 2026", "as of June 30, 2026", "2022", "LTM"
             -> a month interval (first, last) + a canonical label
  statuses   "in progress" / "ongoing" / "underway" -> in_progress; "done"/"completed" -> complete …

THE TOLERANCE MODEL (declared, not tuned):
  * SHOWN PRECISION: a number is only as exact as it is written. "38.4M" means [38.35M, 38.45M);
    "$38,412,000" means itself (±0.5); "38M" means [37.5M, 38.5M). Two values agree to shown
    precision when each lies within the OTHER's half-unit of its last shown digit.
  * APPROXIMATE QUALIFIERS widen it: about / approximately / around / roughly / circa / c. / ~ /
    nearly / almost -> ±10% of the value (and at least the shown-precision band).
  * BOUNDS are ranges: over / more than / above / exceeds / at least / north of -> [v, ∞);
    under / less than / below / up to / at most -> (-∞, v]. Two ranges that overlap agree.
  * CURRENCY is part of the unit. $ and £ figures are never compared numerically (no FX rate is
    invented): they are a different BASIS, so the verdict is different_scope, not conflict.
Deterministic regexes only; no model.
"""
from __future__ import annotations

import math
import re
from typing import Any, Dict, Optional, Tuple

_CUR_SYM = {"$": "USD", "US$": "USD", "£": "GBP", "€": "EUR", "¥": "JPY", "A$": "AUD",
            "C$": "CAD"}
_CUR_CODE = {"usd": "USD", "gbp": "GBP", "eur": "EUR", "jpy": "JPY", "aud": "AUD", "cad": "CAD",
             "dollars": "USD", "pounds": "GBP", "euros": "EUR"}
_MAG = {"k": 1e3, "thousand": 1e3, "m": 1e6, "mm": 1e6, "mn": 1e6, "million": 1e6,
        "b": 1e9, "bn": 1e9, "billion": 1e9, "t": 1e12, "tn": 1e12, "trillion": 1e12}
_APPROX = ("about", "approximately", "approx.", "approx", "around", "roughly", "circa", "c.",
           "~", "nearly", "almost", "some", "an estimated", "estimated")
_LOWER = ("over", "more than", "above", "exceeds", "exceeding", "at least", "north of",
          "upwards of", "in excess of", ">")
_UPPER = ("under", "less than", "below", "up to", "at most", "fewer than", "<")

NUMBER_RE = re.compile(
    r"(?P<qual>(?:about|approximately|approx\.?|around|roughly|circa|c\.|~|nearly|almost|"
    r"an estimated|estimated|over|more than|above|exceeds|exceeding|at least|north of|"
    r"upwards of|in excess of|under|less than|below|up to|at most|fewer than)\s+)?"
    r"(?:(?P<pcode>USD|GBP|EUR|JPY|AUD|CAD)\s?)?(?P<cur>US\$|A\$|C\$|[$£€¥])?\s?"
    r"(?P<num>\d{1,3}(?:,\d{3})+(?:\.\d+)?|\d+(?:\.\d+)?)"
    r"(?:\s?(?P<mag>thousand|million|billion|trillion|bn|mn|mm|tn|k|m|b|t)\b)?"
    r"\s?(?P<pct>%|per\s?cent|percent|pp|percentage points)?"
    r"(?:\s?(?P<code>USD|GBP|EUR|JPY|AUD|CAD|dollars|pounds|euros)\b)?",
    re.IGNORECASE)


def _half_unit(num: str) -> float:
    """Half a unit of the last SHOWN digit ("38.4" -> 0.05, "38" -> 0.5, "38,000" -> 0.5)."""
    if "." in num:
        return 0.5 * 10 ** -len(num.split(".", 1)[1])
    return 0.5


def parse_number(text: str) -> Optional[Dict[str, Any]]:
    """The first number in `text` (see the module docstring), or None."""
    for m in NUMBER_RE.finditer(text or ""):
        num = m.group("num")
        mag_raw = (m.group("mag") or "").lower()
        # a bare 4-digit year is not a quantity ("in 2022"), unless it carries a unit
        if re.fullmatch(r"(19|20)\d\d", num) and not (m.group("cur") or mag_raw or m.group("pct")
                                                    or m.group("code")):
            continue
        # "m"/"b"/"t" as a magnitude only right after a digit or currency (not "5 men")
        if mag_raw in ("m", "b", "t") and not m.group("cur") and \
                text[m.end("num"):m.start("mag")].strip():
            mag_raw = ""
        mag = _MAG.get(mag_raw, 1.0)
        base = float(num.replace(",", ""))
        value = round(base * mag, 6)
        tol = _half_unit(num) * mag
        qual = (m.group("qual") or "").strip().lower()
        low, high = value - tol, value + tol
        if qual in _APPROX or qual.rstrip(".") in ("approx", "c"):
            band = max(tol, 0.10 * abs(value))
            low, high, kind = value - band, value + band, "approximate"
        elif qual in _LOWER:
            low, high, kind = value, math.inf, "lower_bound"
        elif qual in _UPPER:
            low, high, kind = -math.inf, value, "upper_bound"
        else:
            kind = "exact" if not qual else qual
        cur = (_CUR_SYM.get(m.group("cur") or "")
               or _CUR_CODE.get((m.group("code") or m.group("pcode") or "").lower()))
        unit = "%" if m.group("pct") and "point" not in (m.group("pct") or "").lower() and \
            (m.group("pct") or "").lower() != "pp" else ("pp" if m.group("pct") else None)
        return {"value": value, "low": low, "high": high, "tol": tol, "qualifier": kind,
                "currency": cur, "unit": unit or (cur and "currency") or None,
                "text": m.group(0).strip(), "span": (m.start(), m.end())}
    return None


def numbers_agree(a: Dict, b: Dict) -> Tuple[bool, str]:
    """Do two parsed numbers agree within the tolerance model? (agree, why)."""
    if a["value"] == b["value"] and a["qualifier"] == b["qualifier"] == "exact":
        return True, "the same value"
    # half-open rounding bands: "3M" is [2.5M, 3.5M), "4M" is [3.5M, 4.5M) — they do not meet
    if a["low"] < b["high"] and b["low"] < a["high"] or (
            a["low"] == b["low"] and a["high"] == b["high"]):
        if "approximate" in (a["qualifier"], b["qualifier"]):
            return True, "within the stated approximation"
        if "range" in (a["qualifier"], b["qualifier"]):
            return True, "within the stated range"
        if "bound" in a["qualifier"] or "bound" in b["qualifier"]:
            return True, "consistent with the stated bound"
        return True, "equal to the precision shown"
    # also agree when each is inside the other's rounding band measured at the COARSER precision
    coarse = max(a["tol"], b["tol"])
    if abs(a["value"] - b["value"]) < coarse:
        return True, "equal to the precision shown"
    return False, "different values"


def relative_gap(a: Dict, b: Dict) -> float:
    va, vb = a["value"], b["value"]
    den = max(abs(va), abs(vb))
    return min(1.0, abs(va - vb) / den) if den else 0.0


# ── periods ─────────────────────────────────────────────────────────────────────────────────

_MON = ("january", "february", "march", "april", "may", "june", "july", "august", "september",
        "october", "november", "december")
_MONTHS = {m: i + 1 for i, m in enumerate(_MON)}
_MONTHS.update({m[:3]: i + 1 for i, m in enumerate(_MON)})
_MONTHS["sept"] = 9
PERIOD_RE = re.compile(
    r"\b(?:(?P<ltm>LTM|TTM|last twelve months|trailing twelve months|year[- ]to[- ]date|YTD)"
    r"|Q(?P<q>[1-4])\s*(?:FY\s?)?(?P<qy>(?:19|20)\d\d|'\d\d)?"
    r"|H(?P<h>[12])\s*(?:FY\s?)?(?P<hy>(?:19|20)\d\d)?"
    r"|FY\s?(?P<fy>(?:19|20)\d\d|\d\d)[ABEFP]?"
    r"|(?:(?P<d1>\d{1,2})(?:st|nd|rd|th)?\s+)?(?P<mon>jan(?:uary)?|feb(?:ruary)?|mar(?:ch)?|"
    r"apr(?:il)?|may|june?|july?|aug(?:ust)?|sept?(?:ember)?|oct(?:ober)?|nov(?:ember)?|"
    r"dec(?:ember)?)\.?(?:\s+(?P<d2>\d{1,2})(?:st|nd|rd|th)?,?)?(?:\s+(?P<my>(?:19|20)\d\d))?"
    r"|(?P<y>(?:19|20)\d\d))\b", re.IGNORECASE)


def _ord(y: int, m: int) -> int:
    return y * 12 + m - 1


def _year(tok: Optional[str], ref_year: Optional[int]) -> Optional[int]:
    if not tok:
        return ref_year
    tok = tok.strip("'")
    return int(tok) if len(tok) == 4 else 2000 + int(tok)


_MON3 = r"jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec"
_YY = r"(?:19|20)\d\d|'?\d\d"
# the end of a period, written as a month, a date or a quarter: "Mar-25", "March 2025", "3/31/25",
# "03/25", "Q1-25", "Q1 2025", "31 Mar 25"
_PERIOD_END = (rf"(?:(?:\d{{1,2}}[\s-])?(?P<mon>{_MON3})[a-z]*\.?[\s/-]*(?P<y>{_YY})"
               rf"|(?P<nm>\d{{1,2}})/(?:(?:\d{{1,2}})/)?(?P<ny>{_YY})"
               rf"|Q(?P<q>[1-4])[\s/-]*(?:FY\s?)?(?P<qy>{_YY}))")
# twelve months to a stated end: "LTM Mar-25", "TTM 3/31/25", "12M Q1-25", "twelve months ended March 2025"
_LTM_TO = re.compile(
    r"\b(?:LTM|TTM|L12M|T12M|12\s?M(?:onths)?|(?:last|trailing)\s+(?:twelve|12)\s+months|(?:twelve|12)\s+months\s+"
    r"(?:end(?:ed|ing)|to))\s*(?:to\s+|ended\s+|ending\s+|at\s+)?" + _PERIOD_END + r"\b", re.IGNORECASE)
# a fiscal year named by its end: "FYE Dec-24", "YE 12/31/24", "Year ended December 31, 2024"
_YEAR_ENDED = re.compile(
    r"\b(?:FYE|YE|FY\s+end(?:ed|ing)|(?:fiscal\s+)?year\s+(?:end(?:ed|ing)|to))\s*'?\s*"
    rf"(?:(?P<mon>{_MON3})[a-z]*\.?[\s/-]*(?:\d{{1,2}},?\s+)?(?P<y>{_YY})"
    rf"|(?P<nm>\d{{1,2}})/(?:\d{{1,2}}/)?(?P<ny>{_YY}))[ABEFP]?\b", re.IGNORECASE)
# a year with a prefix or a status letter: "CY2024", "2024A", "FY'24", "2025B", "2024E"
_LETTER_YEAR = re.compile(r"(?<![\w/-])(?:(?:CY|FY)\s?'?(?P<y2>(?:19|20)\d\d|\d\d)[ABEFP]?|(?P<y1>(?:19|20)\d\d)[ABEFP])(?![\w/-])",
                          re.IGNORECASE)


# a fiscal year written across its two calendar years, named here by the year it ends in:
# "FY24/25", "FY2024/25B", "2024/25". Consecutive years only: "FY24/26" is two years.
_SPLIT_YEAR = re.compile(r"(?<![\w/-])(?:FY\s?'?(?P<a>(?:19|20)\d\d|\d\d)[/-](?P<b>(?:19|20)\d\d|\d\d)"
                         r"|(?P<c>(?:19|20)\d\d)/(?P<d>\d\d))[ABEFP]?(?![\w/-])", re.IGNORECASE)
# a month and a short year written tight, as a column does: "Jun25", "Dec-24A", "31-Dec-24".
# A space is not enough: "March 25" in a sentence is a day.
_TIGHT_MONTH = re.compile(rf"(?<![\w/-])(?:\d{{1,2}}-)?(?P<mon>{_MON3})-?(?P<y>\d\d)[ABEFP]?(?![\w/-])",
                          re.IGNORECASE)
# year to date with its end: "YTD Sep-25", "Sep-25 YTD"
_YTD_END = (rf"(?:(?P<mon>{_MON3})[a-z]*\.?[\s/-]*(?P<y>{_YY}))")
_YTD_TO = re.compile(rf"\b(?:YTD|year[- ]to[- ]date)\s*(?:to\s+)?{_YTD_END}\b", re.IGNORECASE)
_TO_YTD = re.compile(rf"\b{_YTD_END}\s+(?:YTD|year[- ]to[- ]date)\b", re.IGNORECASE)
# a quarter or half with its year, however it is written: "Q3-25", "3Q25", "H1 FY25", "1H25"
_PART_YEAR = re.compile(r"(?<![\w/-])(?:Q(?P<q1>[1-4])|(?P<q2>[1-4])Q|H(?P<h1>[12])|(?P<h2>[12])H)"
                        r"[\s/-]*(?P<fy>FY\s?)?'?(?P<y>(?:19|20)\d\d|\d\d)[ABEFP]?(?![\w/-])", re.IGNORECASE)


def _split_year(text: str) -> Optional[Tuple[int, "re.Match"]]:
    """(the year it ends in, the match) for "FY24/25", or None."""
    m = _SPLIT_YEAR.search(text)
    if not m:
        return None
    a, b = _year(m.group("a") or m.group("c"), None), _year(m.group("b") or m.group("d"), None)
    return (b, m) if b == a + 1 else None


def _part_year(text: str, fs: int) -> Optional[Dict[str, Any]]:
    """A quarter or half of a calendar year. Under a fiscal-year start the "FY" forms stay with
    the fiscal reading below."""
    m = _PART_YEAR.search(text)
    if not m or (fs != 1 and m.group("fy")):
        return None
    y = _year(m.group("y"), None)
    q = m.group("q1") or m.group("q2")
    if q:
        a = _ord(y, 3 * int(q) - 2)
        return {"label": f"{y}-Q{q}", "first": a, "last": a + 2, "text": m.group(0)}
    h = m.group("h1") or m.group("h2")
    a = _ord(y, 1 if h == "1" else 7)
    return {"label": f"{y}-H{h}", "first": a, "last": a + 5, "text": m.group(0)}


def _tight_month(text: str) -> Optional[Dict[str, Any]]:
    m = _TIGHT_MONTH.search(text)
    if not m:
        return None
    y, mo = _year(m.group("y"), None), _MONTHS[m.group("mon").lower()]
    a = _ord(y, mo)
    return {"label": f"{y}-{mo:02d}", "first": a, "last": a, "text": m.group(0)}


def _end_month(m: "re.Match") -> Optional[int]:
    """The month ordinal a `_PERIOD_END` match names."""
    g = m.groupdict()
    if g.get("mon"):
        return _ord(_year(g["y"], None), _MONTHS[g["mon"].lower()])
    if g.get("nm") and 1 <= int(g["nm"]) <= 12:
        return _ord(_year(g["ny"], None), int(g["nm"]))
    if g.get("q"):
        return _ord(_year(g["qy"], None), 3 * int(g["q"]))
    return None


# "Q3 FY26" / "H1 FY2026" right after the quarter/half letter (PERIOD_RE's calendar branches read
# only four-digit years there; the fiscal reading needs the explicit "FY" and takes "26" too).
_FY_AFTER = re.compile(r"\s*FY\s?'?((?:19|20)\d\d|\d\d)\b", re.IGNORECASE)


def _fiscal(kind: str, y: int, n: Optional[int], fy_start: int, text: str) -> Dict[str, Any]:
    """A single-year fiscal label under a non-January fiscal-year start (docdates.parse FISCAL
    RULE: FY2026 is the fiscal year ENDING in 2026). Labelled `FY2026`, `FY2026-Q3`, `FY2026-H1`."""
    from ..docdates import parse as _dp
    d = _dp.fiscal_date({"kind": kind, "year": y, "n": n}, fy_start)
    label = f"FY{y}" + (f"-Q{n}" if kind == "fq" else f"-H{n}" if kind == "fh" else "")
    return {"label": label, "first": d["from_month"], "last": d["to_month"], "text": text}


def parse_period(text: str, ref_year: Optional[int] = None,
                 fy_start: Optional[int] = None) -> Optional[Dict[str, Any]]:
    """The first period in `text`: {label, first, last} (month ordinals), or None.

    `fy_start` is the memory's fiscal-year start month (`docdates.fiscal`). None / 1 = the
    calendar reading this function always had ("FY26" = 2026, "Q3 FY26" = calendar Q3 2026);
    another month reads single-year FISCAL labels ("FY26", "Q3 FY26", "H1 FY26" — an explicit
    "FY") as the fiscal year ending in that year. Calendar periods ("Q3 2026") never move."""
    fs = int(fy_start or 1)
    ltm = _LTM_TO.search(text or "")
    last = _end_month(ltm) if ltm else None
    if last is not None:
        return {"label": f"LTM-{(last // 12)}-{last % 12 + 1:02d}", "first": last - 11, "last": last,
                "text": ltm.group(0)}
    ended = _YEAR_ENDED.search(text or "")
    last = _end_month(ended) if ended else None
    if last is not None:
        if last % 12 == 11:
            return {"label": f"FY{last // 12}", "first": last - 11, "last": last, "text": ended.group(0)}
        return {"label": f"FY{last // 12}-{last % 12 + 1:02d}", "first": last - 11, "last": last,
                "text": ended.group(0)}
    ytd = _YTD_TO.search(text or "") or _TO_YTD.search(text or "")
    if ytd:
        y, mo = _year(ytd.group("y"), None), _MONTHS[ytd.group("mon").lower()]
        return {"label": f"YTD-{y}-{mo:02d}", "first": _ord(y, 1), "last": _ord(y, mo),
                "text": ytd.group(0)}
    split = _split_year(text or "")
    if split:
        y, m = split
        if fs != 1:
            return _fiscal("fy", y, None, fs, m.group(0))
        return {"label": f"FY{y}", "first": _ord(y, 1), "last": _ord(y, 12), "text": m.group(0)}
    part = _part_year(text or "", fs)
    if part:
        return part
    year = _LETTER_YEAR.search(text or "")
    if year and fs == 1:
        y = _year(year.group("y1") or year.group("y2"), None)
        return {"label": f"FY{y}", "first": _ord(y, 1), "last": _ord(y, 12), "text": year.group(0)}
    tight = _tight_month(text or "")
    if tight:
        return tight
    for m in PERIOD_RE.finditer(text or ""):
        if m.group("ltm"):
            return {"label": "LTM" if "ytd" not in m.group("ltm").lower() and
                    "date" not in m.group("ltm").lower() else "YTD", "first": None, "last": None,
                    "text": m.group(0)}
        if m.group("q") and fs != 1:
            fm = _FY_AFTER.match(m.string, m.start() + 2)
            if fm:
                return _fiscal("fq", _year(fm.group(1), None), int(m.group("q")), fs,
                               m.string[m.start():fm.end()])
        if m.group("h") and fs != 1:
            fm = _FY_AFTER.match(m.string, m.start() + 2)
            if fm:
                return _fiscal("fh", _year(fm.group(1), None), int(m.group("h")), fs,
                               m.string[m.start():fm.end()])
        if m.group("q"):
            y = _year(m.group("qy"), ref_year)
            if y is None:
                return {"label": f"Q{m.group('q')}", "first": None, "last": None,
                        "text": m.group(0)}
            a = _ord(y, 3 * int(m.group("q")) - 2)
            return {"label": f"{y}-Q{m.group('q')}", "first": a, "last": a + 2, "text": m.group(0)}
        if m.group("h"):
            y = _year(m.group("hy"), ref_year)
            if y is None:
                return {"label": f"H{m.group('h')}", "first": None, "last": None,
                        "text": m.group(0)}
            a = _ord(y, 1 if m.group("h") == "1" else 7)
            return {"label": f"{y}-H{m.group('h')}", "first": a, "last": a + 5, "text": m.group(0)}
        if m.group("fy"):
            y = _year(m.group("fy"), ref_year)
            if fs != 1:
                return _fiscal("fy", y, None, fs, m.group(0))
            return {"label": f"FY{y}", "first": _ord(y, 1), "last": _ord(y, 12),
                    "text": m.group(0)}
        if m.group("mon"):
            mon = m.group("mon").lower().rstrip(".")
            if mon == "may" and not (m.group("my") or m.group("d1") or m.group("d2")):
                continue
            y = _year(m.group("my"), ref_year)
            if y is None:
                continue
            mo = _MONTHS.get(mon, _MONTHS.get(mon[:3]))
            a = _ord(y, mo)
            return {"label": f"{y}-{mo:02d}", "first": a, "last": a, "text": m.group(0)}
        if m.group("y"):
            y = int(m.group("y"))
            return {"label": str(y), "first": _ord(y, 1), "last": _ord(y, 12), "text": m.group(0)}
    return None


# ── statuses ────────────────────────────────────────────────────────────────────────────────

_STATUS = {
    "not_started": ("not started", "planned", "to do", "todo", "backlog", "not yet started"),
    "in_progress": ("in progress", "ongoing", "underway", "under way", "in flight", "active",
                    "running", "being implemented", "in development", "wip"),
    "blocked": ("blocked", "stalled", "stuck"),
    "on_hold": ("on hold", "paused", "suspended", "deferred", "halted", "postponed"),
    "complete": ("complete", "completed", "done", "finished", "delivered", "closed", "shipped",
                 "live", "launched", "resolved"),
    "cancelled": ("cancelled", "canceled", "abandoned", "dropped", "terminated", "withdrawn",
                  "shelved", "scrapped", "scrapped plans", "discontinued", "killed"),
    "approved": ("approved", "signed off", "signed", "agreed"),
    "rejected": ("rejected", "declined", "turned down"),
    "pending": ("pending", "awaiting approval", "under review", "in review"),
}
_STATUS_LOOKUP = {v: k for k, vs in _STATUS.items() for v in vs}
_STATUS_RX = {p: re.compile(rf"\b{re.escape(p)}\b") for p in _STATUS_LOOKUP}
_STATUS_PATTERNS = [(p, _STATUS_RX[p]) for p in sorted(_STATUS_LOOKUP, key=len, reverse=True)]


def normalize_status(text: str) -> Optional[str]:
    t = " ".join(str(text or "").casefold().split()).strip(" .")
    if t in _STATUS_LOOKUP:
        return _STATUS_LOOKUP[t]
    for phrase, rx in _STATUS_PATTERNS:
        # cg29: compiled once, and a phrase that is not a substring cannot match (same result)
        if phrase in t and rx.search(t):
            return _STATUS_LOOKUP[phrase]
    return None


def status_pattern(phrase: str):
    """The compiled `\b<phrase>\b` pattern for a status phrase (cached)."""
    return _STATUS_RX[phrase]
