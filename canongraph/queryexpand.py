"""Query-side handling for the keyword arm (cg71): fiscal-period normalisation and entity aliases.

A question says "FY25" and the document says "fiscal 2025"; the question says "last year" and the
document says "2025". Neither shares a token with the other, so BM25 cannot reach it and the dense
arm only sometimes does. This module returns EXTRA keyword terms (never replacing the query, never
touching the embedding query):

  * fiscal labels: FY25 / FY2025 / fy 25 / fiscal 2025 / fiscal year 2025 -> every sibling spelling,
    and a bare 20xx year -> its FY25 / FY2025 spellings; Q3 FY25 / 3Q25 / Q3 2025 -> sibling spellings;
  * months: March 2026 / Mar 2026 / Mar-26 / Mar26 -> the sibling spellings ("Mar 26" with a space
    is left alone: it may be the 26th). A year that is part of a month is not also expanded to its
    FY spellings: the month is the more exact period;
  * YTD <-> year to date. TTM / LTM / "last twelve months" are deliberately NOT made siblings:
    measured (cg99), they found nothing new and cost rank whenever a month was also named;
  * relative years: "last year" / "prior year" / "previous year" -> the year before `today`'s;
    "this year" / "current year" -> `today`'s - ONLY when the caller passes `today` explicitly
    (e.g. pinned to the memory's own period). Never the wall clock: in October 2026 "revenue last
    year" must not silently become "FY25" for a memory about 2019, nor ignore its fiscal calendar;
  * entity aliases: the surface forms (names, aliases) of every UNAMBIGUOUS entity the query names
    (canongraph/linker.py) that the query does not already contain.

Pure, deterministic, bounded (`MAX_EXTRA` terms). ON by default since cg99; `CG_QUERY_EXPAND=off`
turns it off. Measured on copies of two real projects, each question run with it off and on, top 8
(questions built mechanically from the documents' own sentences - a dev set, not a sealed one):
  * the period spelled differently from the document, few other shared words (n=193): the passage
    reached the top 8 in 145 -> 157; 24 questions better, 5 worse;
  * the period spelled as the document spells it (n=193): 1 better, 0 worse;
  * the same questions with more shared words (n=378), and questions naming no period (n=120):
    no real difference (4 better, 3 worse; 0 and 0).
"""
from __future__ import annotations

import datetime as _dt
import os
import re
from typing import Iterable, List, Optional

MAX_EXTRA = 10

_FY = re.compile(r"(?<![A-Za-z0-9])(?:fy|fiscal(?:\s+year)?)\s*['’]?\s*((?:19|20)?\d{2})(?!\d)", re.I)
_QFY = re.compile(r"(?<![A-Za-z0-9])(?:q([1-4])\s*(?:fy|fiscal)?\s*['’]?\s*((?:19|20)?\d{2})|([1-4])q\s*['’]?((?:19|20)?\d{2}))(?!\d)", re.I)
_YEAR = re.compile(r"(?<![\w$.,-])((?:19|20)\d{2})(?![\w%])")
_MONTHS = ("january", "february", "march", "april", "may", "june", "july", "august", "september",
           "october", "november", "december")
# a month name or its three letters ("Sept" too), then a four-digit year after a space, hyphen,
# slash or apostrophe, or a two-digit year written against it (Mar26, Mar-26, Mar'26)
_MONTH_YEAR = re.compile(
    r"(?<![A-Za-z0-9])(jan(?:uary)?|feb(?:ruary)?|mar(?:ch)?|apr(?:il)?|may|june?|july?|aug(?:ust)?|"
    r"sep(?:t(?:ember)?)?|oct(?:ober)?|nov(?:ember)?|dec(?:ember)?)\.?"
    r"(?:[\s/'’-]{0,3}((?:19|20)\d{2})|[/'’-]?(\d{2}))(?![\w%])", re.I)
_YTD = re.compile(r"(?<![A-Za-z0-9])(?:ytd|year[\s-]+to[\s-]+date)(?![A-Za-z0-9])", re.I)
_REL_LAST = re.compile(r"\b(?:last|prior|previous)\s+(?:fiscal\s+)?year\b", re.I)
_REL_THIS = re.compile(r"\b(?:this|current)\s+(?:fiscal\s+)?year\b", re.I)


def enabled() -> bool:
    return (os.getenv("CG_QUERY_EXPAND") or "on").strip().lower() not in ("0", "off", "false", "no")


def _year4(y: str) -> int:
    n = int(y)
    return n if n >= 100 else 2000 + n


def _year_forms(y: int) -> List[str]:
    return [f"FY{y % 100:02d}", f"FY{y}", f"fiscal {y}", str(y)]


def _quarter_forms(q: int, y: int) -> List[str]:
    return [f"Q{q} FY{y % 100:02d}", f"Q{q} {y}", f"Q{q} FY{y}", f"{q}Q{y % 100:02d}"]


def _month_forms(month: int, y: int) -> List[str]:
    full = _MONTHS[month - 1].capitalize()
    abbr = full[:3]
    out = [f"{abbr}{y % 100:02d}", f"{abbr} {y % 100:02d}", f"{abbr} {y}"]
    if full != abbr:
        out.append(f"{full} {y}")
    return out


def fiscal_terms(query: str, today: Optional[_dt.date] = None) -> List[str]:
    """Sibling spellings of the periods the query names (the query's own spellings are excluded)."""
    q = query or ""
    low = q.casefold()
    out: List[str] = []
    for m in _QFY.finditer(q):
        qn = int(m.group(1) or m.group(3))
        out += _quarter_forms(qn, _year4(m.group(2) or m.group(4)))
    for m in _FY.finditer(q):
        out += _year_forms(_year4(m.group(1)))
    in_month = []                  # where a month's own year sits: not also a fiscal year
    for m in _MONTH_YEAR.finditer(q):
        month = next(i for i, name in enumerate(_MONTHS, 1) if name.startswith(m.group(1).casefold()[:3]))
        out += _month_forms(month, _year4(m.group(2) or m.group(3)))
        in_month.append(m.span())
    if _YTD.search(q):
        out += ["YTD", "year to date"]
    for m in _YEAR.finditer(q):
        if any(a <= m.start() < b for a, b in in_month):
            continue
        out += _year_forms(int(m.group(1)))
    if today is not None:          # no anchor, no relative expansion (never the wall clock)
        if _REL_LAST.search(q):
            out += _year_forms(today.year - 1)
        if _REL_THIS.search(q):
            out += _year_forms(today.year)
    said = " " + " ".join(re.findall(r"\w+", low)) + " "    # as the keyword index reads it
    seen, res = set(), []
    for term in out:
        k = term.casefold()
        if k in seen or k in low or " " + " ".join(re.findall(r"\w+", k)) + " " in said:
            continue
        seen.add(k)
        res.append(term)
    return res


def alias_terms(query: str, dictionary) -> List[str]:
    """Names/aliases of the unambiguous entities `query` names, minus what the query already says."""
    if dictionary is None or not len(dictionary):
        return []
    from . import linker
    low = " ".join((query or "").casefold().split())
    ids = []
    for m in linker.link_query(query, dictionary):
        if not m.ambiguous:
            ids.append(m.entity_ids[0])
    out: List[str] = []
    for form in dictionary.forms_of(ids):
        phrase = " ".join(form)
        if len(phrase) < 3 or phrase in low:
            continue
        out.append(phrase)
    return out


def extra_terms(query: str, dictionary=None, today: Optional[_dt.date] = None,
                names=None) -> List[str]:
    """Extra keyword terms for `query` (fiscal first: they are the cheaper, higher-yield ones).
    `names`: e2, a callable query -> the other `same` forms of the names the query writes that the
    name book knows and that are not entities (canongraph/namebook.expansion_terms)."""
    if not enabled():
        return []
    terms = fiscal_terms(query, today)
    try:
        terms += alias_terms(query, dictionary)
    except Exception:  # noqa: BLE001 - a hint must never fail a search
        pass
    if names is not None:
        try:
            terms += list(names(query))
        except Exception:  # noqa: BLE001 - a hint must never fail a search
            pass
    seen, res = set(), []
    for t in terms:
        if t.casefold() not in seen:
            seen.add(t.casefold())
            res.append(t)
    return res[:MAX_EXTRA]
