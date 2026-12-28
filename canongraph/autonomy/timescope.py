"""Time-scoped values: "CFO in Q2" and "COO since July" are BOTH right.

A single-valued property holds one value AT A TIME, not one value forever. When the quote that
states a value also dates it — "since July", "in Q2 2026", "as of June 2026", "2022" — the value is
recorded with `valid_from` (a start: "since …", "from …") or `as_of` (a point or period it was
true at). Two DIFFERENT values whose scopes are ordered and do not overlap are a HISTORY — the
later one current, the earlier one previous — not a contradiction. Values with no scope, or with
scopes that overlap, stay a CONFLICT for a person, exactly as before.

WHERE THE DATE COMES FROM, IN ORDER: the sentence that states the value (nearest date expression
to the value), then — only to complete a partial date ("since July", "Q2") or to date an unscoped
value when comparing — the DOCUMENT's own date, read from its header ("Date: 12 September 2026",
"Board Minutes, Q2 2026", "September 2026"). Deterministic regexes over text the log already holds;
no model, no clock (a relative phrase never resolves against today).

Periods are month intervals `(first_month, last_month)` as ordinals (year*12 + month-1), so every
scope — a year, a quarter, a month, an open-ended "since" — compares the same way.

CG 2.6 HARDENING (the audit — tests/test_temporal_audit.py pins each case):
  * FULL dates are read by ONE parser, `docdates.parse` (ISO days, "3 March 2026", split-year
    fiscal labels "Q3 2025-26" / "FY2025-26" = April–March, "H1 2024", guarded bare years — not
    "ISO 27001:2022", not a phone group, not "$2019m"); this module keeps only the PARTIAL forms
    ("since July", "in Q2") that need the document's date to complete.
  * A partial date completes to the latest occurrence NOT AFTER the document's own date: "Q4" in a
    Q1-2026 document is Q4 2025 (it used to be Q4 2026 — a start in the future).
  * A yearless month followed by a capitalised word is a NAME, not a month: "since Jan Kowalski
    left" dated nothing before it used to read as "since January".
  * The DOCUMENT's own date is the authoritative one (`docdates`: metadata, cover, file name,
    stated date — corrected by a person when needed) via `doc_interval(store, doc_id)`;
    `document_date(text)` remains for text-only callers and reads the cover + stated dates.
  * FISCAL labels follow the memory's fiscal-year start (cg27, `docdates.fiscal`): `scope_in`
    takes `fy_start` (default 1 = the calendar reading); `doc_interval` needs nothing — the
    document dates it reads are already re-mapped by `docdates.fold`.
  * ENDED values: "former CFO", "ex-CFO", "previously CFO", "CFO until 2023", "left as CFO in
    2023" scope the value as `ended` (with `valid_until` when dated). An ended value is HISTORY:
    never the current one, and ordered before any value that is not ended.
  * An open start ("CFO since 2022") is known true only up to the date of the document stating it
    (`asserted_to`): a later value that starts AFTER that document is a history; one that starts
    BEFORE it (the older document still asserting its value then) overlaps — a conflict.
"""
from __future__ import annotations

import copy
import functools
import re
from typing import Dict, Optional, Tuple

_MONTHS = {m: i + 1 for i, m in enumerate(
    ["january", "february", "march", "april", "may", "june", "july", "august", "september",
     "october", "november", "december"])}
_MONTHS.update({k[:3]: v for k, v in list(_MONTHS.items())})
_MONTHS["sept"] = 9
_MON = r"(?:jan(?:uary)?|feb(?:ruary)?|mar(?:ch)?|apr(?:il)?|may|june?|july?|aug(?:ust)?|" \
       r"sept?(?:ember)?|oct(?:ober)?|nov(?:ember)?|dec(?:ember)?)"
_YEAR = r"(?:19|20)\d\d"

# A date expression, most specific first. Named groups: q (quarter), fy, mon, year.
_DATE = re.compile(
    rf"(?:\bQ(?P<q>[1-4])(?:\s*(?:FY)?\s*(?P<qyear>{_YEAR}))?\b)"
    rf"|(?:\bFY\s?(?P<fy>{_YEAR}|\d\d)\b)"
    rf"|(?:\b(?:\d{{1,2}}\s+)?(?P<mon>{_MON})\.?(?:\s+\d{{1,2}},?)?(?:\s+(?P<myear>{_YEAR}))?\b)"
    rf"|(?:\b(?P<year>{_YEAR})\b)",
    re.IGNORECASE)
_SINCE_WORDS = ("since", "from", "starting", "effective", "beginning")
_PREFIX_WINDOW = 24

_HEADER_CHARS = 400


def _ordinal(year: int, month: int) -> int:
    return year * 12 + (month - 1)


def _label(a: int, b: Optional[int]) -> str:
    y, m = divmod(a, 12)
    if b is None:
        return f"{y:04d}-{m + 1:02d}"
    by, bm = divmod(b, 12)
    if (y, m) == (by, bm):
        return f"{y:04d}-{m + 1:02d}"
    if y == by and m % 3 == 0 and bm == m + 2:
        return f"{y:04d}-Q{m // 3 + 1}"
    if y == by and m == 0 and bm == 11:
        return f"{y:04d}"
    return f"{y:04d}-{m + 1:02d}..{by:04d}-{bm + 1:02d}"


def _complete_year(month_first: int, ref: Optional[Tuple[int, int]]) -> Optional[int]:
    """The year a yearless month/quarter (first month 1..12) belongs to: the latest occurrence
    that does not START after the document's own date ("since November" in a September 2026
    document is November 2025; "Q4" in a Q1-2026 document is Q4 2025)."""
    if ref is None:
        return None
    ry, rm0 = divmod(ref[1], 12)
    return ry if month_first <= rm0 + 1 else ry - 1


def _period(m: "re.Match", ref: Optional[Tuple[int, int]], fy_start: int = 1
            ) -> Optional[Tuple[int, int]]:
    """The month interval one PARTIAL date match names ("July", "Q2", "FY26"), completing a
    missing year from `ref` (the document's own (first, last) month interval). None when it
    cannot be dated. Full dates are read by `docdates.parse` (see `_dates`)."""
    if m.group("q"):
        q = int(m.group("q"))
        year = int(m.group("qyear")) if m.group("qyear") else _complete_year(3 * (q - 1) + 1, ref)
        if year is None:
            return None
        start = _ordinal(year, 3 * (q - 1) + 1)
        return start, start + 2
    if m.group("fy"):
        fy = m.group("fy")
        year = int(fy) if len(fy) == 4 else 2000 + int(fy)
        if int(fy_start or 1) != 1:
            from ..docdates import parse as _dp
            d = _dp.fiscal_date({"kind": "fy", "year": year}, fy_start)
            return d["from_month"], d["to_month"]
        return _ordinal(year, 1), _ordinal(year, 12)
    if m.group("mon"):
        mon = _MONTHS.get(m.group("mon").lower().rstrip("."))
        if mon is None:
            return None
        if m.group("myear"):
            year = int(m.group("myear"))
        else:
            year = _complete_year(mon, ref)
            if year is None:
                return None
        o = _ordinal(year, mon)
        return o, o
    if m.group("year"):
        y = int(m.group("year"))
        return _ordinal(y, 1), _ordinal(y, 12)
    return None


def document_date(text: str) -> Optional[Tuple[int, int]]:
    """The document's own date read from its TEXT alone — the cover/title lines and the dates it
    states as its own ("Date: …", "As at …", "Last updated: …"), by `docdates.resolve`'s rules.
    Returns a month interval, or None. Prefer `doc_interval(store, doc_id)`, which also knows the
    file's name and metadata and a person's correction."""
    from ..docdates import resolve as _resolve
    got = _resolve.resolve(text or "", None)
    return (int(got["from_month"]), int(got["to_month"])) if got else None


def doc_interval(store, doc_id: Optional[str], text: Optional[str] = None
                 ) -> Optional[Tuple[int, int]]:
    """THE document date every temporal path uses: the authoritative "as of" date of `doc_id`
    (canongraph/docdates — metadata, cover, file name, stated date, or a person's correction),
    falling back to `document_date(text)` when the store cannot say."""
    if store is not None and doc_id:
        try:
            from ..docdates import fold as _fold
            got = _fold.dates(store)
            if doc_id in got:
                d = got[doc_id]
                return (int(d["from_month"]), int(d["to_month"])) if d else None
        except Exception:  # noqa: BLE001 - a store without the log simply falls back to text
            pass
    return document_date(text or "") if text else None


# ── binding a date to a value ───────────────────────────────────────────────────────────────
#
# ⚠️ NEAREST IS NOT BOUND (2.1 round 2). The first version attached the date nearest the value, so
# "Daniel Ferreira is the Chief Financial Officer and joined from Cortland Freight in 2022" dated
# the ROLE to 2022 — the year he JOINED — and a real Sept-2026 CFO-vs-COO disagreement read as a
# history. A date now scopes a value only when the text BETWEEN them is one of a few shapes that
# syntactically attach it:
#
#   value … date   "COO since July" · "COO since the reorganisation in July" · "$38.4M at the end
#                  of June 2026" · "CFO (since 2022)" · "CFO as of Q2" · "COO from 2026"
#                  — a connector (since / from / as of / in / at the end of / during / for /
#                  effective / starting), optionally "the <≤3 words> in", nothing else: no
#                  "and", no second verb, no clause break.
#   date … value   "In July 2026 he became COO" · "Since 2022, CFO" · "Q2 2026 CFO"
#                  — only punctuation, or a subject of ≤ 2 words plus a role verb
#                  (became / was named / was appointed / was promoted to / took over as / has
#                  been / served as).
#   value-verb     "became COO in July", "was appointed CFO in 2022" — a role verb right before
#                  the value makes a trailing "in <date>" a START.
#
# Anything else — "…and joined from X in 2022", "…, presented the Q2 results" — scopes nothing.
# Deterministic regexes, no parser, and deliberately narrow: an unbound date is not lost (the
# document's own header date is the fallback when comparing values), a wrongly bound one turns a
# disagreement into a history nobody reviews.

# "COO of Harbor Analytics in July 2026": the role's OWN organization may sit between the value
# and its connector — "of|at" + up to four Capitalised words (no verb, no "and", no comma).
_ORG_TAIL = r"(?:\s*(?:of|at)\s+(?:[A-Z][\w&.'-]*\s+){1,4})?"
_CONNECT_AFTER = re.compile(
    r"^" + _ORG_TAIL + r"[\s,(]*(?i:(?P<since>since|from|starting(?:\s+in)?|effective(?:\s+from)?|"
    r"beginning(?:\s+in)?)(?:\s+the(?:\s+\w+){1,3}\s+(?:in|of))?"
    r"|(?P<until>until|till|through|to)"
    r"|(?:as\s+(?:of|at)|in|during|for|at\s+the\s+end\s+of|by)"
    r"(?:\s+the(?:\s+\w+){1,3}\s+(?:in|of))?)\s+$")
_ROLE_VERB = r"(?:became|becomes|was\s+named|was\s+appointed|was\s+promoted\s+to|took\s+over\s+as|" \
             r"has\s+been|had\s+been|served\s+as|serves\s+as|joined\s+as|was\s+made)"
_CONNECT_BEFORE = re.compile(
    rf"^[\s,:;)–—-]*(?:(?:\w+\s+){{0,2}}{_ROLE_VERB}\s+(?:the\s+|its\s+|their\s+|an?\s+)?)?$",
    re.IGNORECASE)
_VERB_BEFORE_VALUE = re.compile(rf"{_ROLE_VERB}\s+(?:the\s+|its\s+|their\s+|an?\s+)?$",
                                re.IGNORECASE)

# ── ENDED values (2.6): "former CFO", "ex-CFO", "previously the CFO", "is no longer CFO",
# "left as CFO in 2023", "stepped down as CFO", "CFO until 2023". Bound the same way dates are:
# the marker must sit RIGHT before the value (≤ an article) — "the former owner's CFO" does not end
# the CFO.
_ENDED_BEFORE = re.compile(
    r"(?:\b(?:former|formerly|previously|erstwhile|one-time|onetime|retired|no\s+longer|"
    r"(?:left|leaving|departed|resigned|stepped\s+down|retired)(?:\s+(?:the\s+\w+\s+|\w+\s+))?"
    r"\s+as)|\bex-?)\s*(?:the\s+|its\s+|their\s+|an?\s+)?$",
    re.IGNORECASE)
_NAME_AFTER = re.compile(r"\s+[A-Z][a-z]")          # "Jan Kowalski", "June Almeida", "April Ryan"


class _M:
    """A match-shaped span (start/end/group(0)) for a date read by docdates.parse."""
    __slots__ = ("_a", "_b", "_t")

    def __init__(self, a: int, b: int, t: str):
        self._a, self._b, self._t = a, b, t

    def start(self) -> int:
        return self._a

    def end(self) -> int:
        return self._b

    def group(self, i=0) -> str:
        return self._t


def _dates(sentence: str, doc_date, fy_start: int = 1):
    """(match, (first, last)) for every date in `sentence`, in text order: FULL dates from the one
    parser (docdates.parse — fiscal labels, ISO days, guarded years), then the PARTIAL forms only
    this module reads ("July", "Q2", completed from `doc_date`)."""
    from ..docdates import parse as _dp
    out, taken = [], []
    for d in _dp.find(sentence, fy_start=fy_start):
        a, b = d["from_month"], d["to_month"]
        if d.get("range"):
            b = _ordinal(int(d["range_end"]), 12)        # "(2019–2023)": the whole span
        out.append((_M(d["start"], d["end"], d["text"]), (a, b)))
        taken.append((d["start"], d["end"]))
    for m in _DATE.finditer(sentence):
        if any(m.start() < y and x < m.end() for x, y in taken):
            continue
        if m.group("year") or m.group("fy") or m.group("myear") or m.group("qyear"):
            continue                     # a full date the parser rejected (a code, a phone group)
        mon = m.group("mon")
        if mon:
            if mon.lower() == "may" or (mon.islower() and mon.lower() in ("march", "mar")):
                continue                 # "may" / "march" the verbs, not the months
            if _NAME_AFTER.match(sentence, m.end()):
                continue                 # "since Jan Kowalski left": a name, not January
        per = _period(m, doc_date, fy_start)
        if per is not None:
            out.append((m, per))
    out.sort(key=lambda x: x[0].start())
    return out


def _scope(m, per, start: bool, why: str, until: bool = False,
           doc_date: Optional[Tuple[int, int]] = None) -> Dict:
    text = m.group(0).strip()
    if until:
        return {"ended": True, "valid_until": _label(per[0], per[1]),
                "text": f"{why} {text}".strip(), "from_month": 0, "to_month": per[1]}
    if start:
        out = {"valid_from": _label(per[0], None), "text": f"{why} {text}".strip(),
               "from_month": per[0]}
        if doc_date is not None and doc_date[1] >= per[0]:
            out["asserted_to"] = doc_date[1]          # known true at least until its document
        return out
    return {"as_of": _label(per[0], per[1]), "text": f"{why} {text}".strip(),
            "from_month": per[0], "to_month": per[1]}


def _ended_marker(sentence: str, a: int) -> Optional[str]:
    m = _ENDED_BEFORE.search(sentence[max(0, a - 48):a])
    return " ".join(m.group(0).split()) if m else None


def scope_in(sentence: str, value: Optional[str] = None,
             doc_date: Optional[Tuple[int, int]] = None, fy_start: int = 1) -> Optional[Dict]:
    """`_scope_in`, memoized (cg31): the sweep asks it about the same quotes, values and document
    dates for every pending finding on every sweep (28,672 calls, 4-7 s of a 289-document
    memory's sweep). Pure; each caller gets its own copy, so the result is exactly the uncached
    one (tests/test_cg31_exact.py)."""
    try:
        key = (sentence, value, tuple(doc_date) if doc_date is not None else None, fy_start)
        hash(key)
    except TypeError:
        return _scope_in(sentence, value, doc_date, fy_start)
    got = _scope_in_memo(*key)
    return copy.deepcopy(got) if got is not None else None


@functools.lru_cache(maxsize=32_768)
def _scope_in_memo(sentence, value, doc_date, fy_start):
    return _scope_in(sentence, value, doc_date, fy_start)


def _scope_in(sentence: str, value: Optional[str] = None,
              doc_date: Optional[Tuple[int, int]] = None, fy_start: int = 1) -> Optional[Dict]:
    """The time scope the `sentence` gives `value`: a date BOUND to it (see above), as
    `valid_from` for a start ("since", "from", "became … in"), `ended` + `valid_until` for an end
    ("until 2023"; "former", "ex-", "left as … in 2023" even undated) or `as_of` otherwise. None
    when nothing temporal is bound to the value.

    With `value=None` the sentence itself is the claim, and its one date expression (the first)
    scopes it — used for short quotes that ARE the dated phrase ("since July 2026").

    `doc_date` completes a partial date ("since July" -> the document's year) and bounds an open
    start by the document that asserts it (`asserted_to`).

    `fy_start` is the memory's fiscal-year start month (`docdates.fiscal.start_month(store)`);
    the default 1 keeps the calendar reading of single-year fiscal labels ("Q3 FY26")."""
    if not sentence:
        return None
    if not value:
        for m, per in _dates(sentence, doc_date, fy_start):
            before = re.findall(r"[a-z]+", sentence[:m.start()].lower())
            if before and before[-1] in ("until", "till", "through"):
                return _scope(m, per, False, before[-1], until=True)
            start = bool(before) and before[-1] in _SINCE_WORDS or any(
                w in _SINCE_WORDS for w in before[-5:])
            return _scope(m, per, start, before[-1] if start and before[-1] in _SINCE_WORDS
                          else ("since …" if start else ""), doc_date=doc_date)
        return None
    low = sentence.lower()
    i = low.find(str(value).lower())
    if i < 0:
        return None
    a, b = i, i + len(str(value))
    ended = _ended_marker(sentence, a)
    verb_led = bool(_VERB_BEFORE_VALUE.search(sentence[max(0, a - 40):a]))
    best = None
    for m, per in _dates(sentence, doc_date, fy_start):
        if m.start() >= b:
            gap = sentence[b:m.start()]
            c = _CONNECT_AFTER.match(gap)
            if not c:
                continue
            until = bool(c.group("until")) or (bool(ended) and bool(
                re.search(r"\bin\s*$", gap, re.IGNORECASE)))
            start = not until and (bool(c.group("since")) or (verb_led and bool(
                re.search(r"\bin\s*$", gap, re.IGNORECASE))))
            cand = (m.start() - b, _scope(m, per, start, " ".join(gap.split()).strip("(, "),
                                          until=until, doc_date=doc_date))
        elif m.end() <= a:
            gap = sentence[m.end():a]
            if not _CONNECT_BEFORE.match(gap):
                continue
            prefix = sentence[max(0, m.start() - 12):m.start()].lower()
            until = bool(re.search(r"(until|till|through)\s*$", prefix))
            start = not until and (bool(re.search(r"(since|from|starting|effective)\s*$", prefix))
                                   or bool(re.search(_ROLE_VERB, gap, re.IGNORECASE)))
            cand = (a - m.end(), _scope(m, per, start, "until" if until else "", until=until,
                                        doc_date=doc_date))
        else:
            continue
        if best is None or cand[0] < best[0]:
            best = cand
    if ended:
        sc = best[1] if best else None
        if sc and sc.get("ended"):
            return sc
        # "former CFO" — ended, by the time its document was written at the latest
        out = {"ended": True, "text": ended, "from_month": 0,
               "to_month": doc_date[0] if doc_date else None}
        if sc and sc.get("valid_from"):
            out["from_month"] = sc["from_month"]
        return out
    return best[1] if best else None


def interval(scope: Optional[Dict]) -> Optional[Tuple[int, Optional[int]]]:
    """(first_month, last_month or None for open-ended) for a scope dict. An ENDED scope's last
    month is its `valid_until` (or its document's date); an open start is open here — see
    `order_as_history` for the `asserted_to` bound."""
    if not scope:
        return None
    if scope.get("ended"):
        return int(scope.get("from_month") or 0), (None if scope.get("to_month") is None
                                                   else int(scope["to_month"]))
    if "valid_from" in scope:
        return int(scope["from_month"]), None
    if "as_of" in scope:
        return int(scope["from_month"]), int(scope["to_month"])
    return None


def is_ended(scope: Optional[Dict]) -> bool:
    return bool(scope) and bool(scope.get("ended"))


def order_as_history(a: Optional[Dict], b: Optional[Dict]) -> Optional[Tuple[str, str]]:
    """Do two differently-valued scopes form a history? Returns ("a", "b") when a is previous and
    b current, ("b", "a") for the reverse, None when they overlap, either is unscoped, or neither
    is clearly first — in which case it is a CONFLICT for a person to settle.

    An ENDED value is always the previous one (it is stated as over); two ended values order by
    their ends. An open start is known true only up to the document asserting it (`asserted_to`):
    a value starting after that is later, one starting before it overlaps."""
    ea, eb = is_ended(a), is_ended(b)
    if ea != eb:
        return ("a", "b") if ea else ("b", "a")
    if ea and eb:
        ta, tb = (a or {}).get("to_month"), (b or {}).get("to_month")
        if ta is not None and tb is not None and ta != tb:
            return ("a", "b") if ta < tb else ("b", "a")
        return None
    ia, ib = interval(a), interval(b)
    if ia is None or ib is None:
        return None
    if ia[1] is None and ib[1] is None and ia[0] != ib[0]:
        # Two starts ("CFO since 2022", "COO since July 2026"): the later start ends the earlier —
        # unless the document asserting the EARLIER one is dated after the later start (it still
        # said so then: both claim to be current at once — a disagreement).
        early, late = (a, b) if ia[0] < ib[0] else (b, a)
        if early.get("asserted_to") is not None and early["asserted_to"] >= late["from_month"]:
            return None
        return ("a", "b") if ia[0] < ib[0] else ("b", "a")
    a_end = ia[1] if ia[1] is not None else (a.get("asserted_to") if a.get("asserted_to")
                                             is not None else float("inf"))
    b_end = ib[1] if ib[1] is not None else (b.get("asserted_to") if b.get("asserted_to")
                                             is not None else float("inf"))
    if a_end < ib[0]:
        return ("a", "b")
    if b_end < ia[0]:
        return ("b", "a")
    return None
