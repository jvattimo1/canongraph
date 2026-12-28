"""The period a document COVERS, read from what the memory already holds — pure, no clock, no model.

A document has two dates that are easy to confuse:
  AS OF     the date it is current to / was made (docdates: metadata, cover, file name, a person)
  COVERS    the span it describes ("Q4 2025-26", "year ended 31 March 2025", "May 2026")

Order of evidence (the first that holds):
  1. A PERSON's date correction (docdates basis `user`): the corrected date IS the period, at the
     precision the person gave ("Feb 2021" -> that month, "2025-26" -> that year, "2021-02-15" ->
     that day's month). Correcting the date therefore moves the period.
  2. A coarse period the document's file name or title line state ("Board pack - Q4 2025-26",
     "Annual report ... year ended 31 March 2025" -> FY25). It wins over the document's date: a
     pack dated for its May meeting and named for Q4 covers Q4; the date stays the as-of.
  3. The document's STATED date, when it is a span (month, quarter, half, year): the span itself.
  4. The as-of day's month, when the date was stated in the document itself (cover, file name,
     text): the document describes the moment it is dated.
  A date that only comes from file METADATA (when the file was saved) says nothing about what the
  document covers: no period.

`basis` says which: `user` | `stated` | `name` | `as_of`.
"""
from __future__ import annotations

import os
import re
from typing import Any, Dict, Optional

from ..docdates import parse as DP
from ..observations import periods as PD

# a bare year ("Strategy 2030", "Project 2024 plan", "2025 Annual Report") is a number in a name, not
# a period the document covers; a year counts only with a cue: a fiscal label (FY25, 2024-25), a
# quarter / half / month beside it, or words that say it ("as at", "year ended", "calendar")
_YEAR_CUE = re.compile(r"(?:as\s+(?:at|of)|year\s+(?:ended|ending)|(?:period\s+)?(?:ended|ending)|"
                       r"fiscal(?:\s+year)?|calendar(?:\s+year)?|\bCY|\bFY)\s*$", re.IGNORECASE)


_ANY_YEAR_CUE = re.compile(r"as\s+(?:at|of)|year\s+(?:ended|ending)|\bended\b|\bending\b|\bfiscal|"
                           r"\bcalendar|\bLTM\b|\bFY|\bCY", re.IGNORECASE)


def _cued(d: Dict[str, Any], text: str) -> bool:
    if d.get("precision") != "year":
        return True                                    # a month / quarter / half carries its own cue
    if str(d.get("label") or "").upper().startswith("FY"):
        return True                                    # FY25, FY2024-25
    return bool(_YEAR_CUE.search(text[max(0, int(d.get("start") or 0) - 24):int(d.get("start") or 0)]))


COARSE = ("month", "quarter", "half", "year", "span", "window")
STATED_BASES = ("title", "filename", "text", "user")


def _stem(source: Optional[str]) -> str:
    from ..families import names as N
    return N.base(source).replace("_", " ")


def _out(a: int, b: int, kind: str, basis: str, fy: int, day: Optional[str] = None) -> Dict[str, Any]:
    ya, ma = DP.ym(a)
    yb, mb = DP.ym(b)
    return {"label": PD.label(a, b, day if a == b else None, fy), "start": int(a), "end": int(b),
            "from": f"{ya:04d}-{ma:02d}", "to": f"{yb:04d}-{mb:02d}", "kind": kind,
            "basis": basis}


def from_date(date: Optional[Dict[str, Any]], fy: int = 1) -> Optional[Dict[str, Any]]:
    """The period a docdates date itself gives (rules 1, 2 and 4), or None."""
    if not date or date.get("from_month") is None:
        return None
    a, b = int(date["from_month"]), int(date["to_month"])
    prec = date.get("precision")
    base = date.get("basis")
    if base == "user":
        kind = "day" if prec == "day" else PD._kind(a, b, None)
        return _out(a, b, kind, "user", fy, date.get("day"))
    if prec in ("month", "quarter", "half", "year", "range", "span") or b > a:
        if base in ("title", "filename") and prec == "year" and not str(
                date.get("label") or "").upper().startswith("FY"):
            return None                                # a bare year in a name / title: just a number
        if base in STATED_BASES:
            return _out(a, b, PD._kind(a, b, None), "stated", fy)
        return None
    if base in STATED_BASES:
        return _out(a, b, "day", "as_of", fy, date.get("day"))
    return None


_YEARISH = re.compile(r"(?:19|20)\d\d|\bFY\s?\d{2}|\bQ[1-4]\b", re.IGNORECASE)
TITLE_LINE_MAX = 100


def _title_line(lead: Optional[str]) -> str:
    for ln in (lead or "").splitlines():
        ln = ln.strip()
        if ln:
            return ln if len(ln) <= TITLE_LINE_MAX and _YEARISH.search(ln) else ""
    return ""


def from_text(source: Optional[str], lead: Optional[str], fy: int = 1) -> Optional[Dict[str, Any]]:
    """A coarse period the file name or the title line state (rule 3), or None. Only the NAME and
    a short first line that carries a year / fiscal label are read: a year somewhere in the body
    is not what the document covers."""
    for text in (_stem(source), _title_line(lead)):
        if not text.strip():
            continue
        try:
            # the date grammar first (one grammar for "Q4 2025-26", "FY26", "2024-25", "May 2026"):
            # the most specific span that is not a single day
            hits = [d for d in DP.find(text, compact=False, fy_start=fy)
                    if d.get("precision") != "day" and d.get("from_month") is not None
                    and _cued(d, text)]
            if hits:
                d = sorted(hits, key=lambda d: (DP.rank(d["precision"]), d["start"]))[0]
                a, b = int(d["from_month"]), int(d["to_month"])
                return _out(a, b, PD._kind(a, b, None), "name", fy)
            # then the shapes accounts use: "year ended 31 March 2025", "LTM Apr-25"
            p, _rest = PD.find_period(text, fy, None)
        except Exception:  # noqa: BLE001 - a reading that fails reads nothing
            p = None
        if p is not None and p.kind == "year" and not _ANY_YEAR_CUE.search(text):
            p = None                                   # a bare year: just a number in the name
        if p is not None and p.resolved and p.start is not None and p.kind in COARSE:
            return _out(p.start, p.end, p.kind, "name", fy)
    return None


def derive(date: Optional[Dict[str, Any]], source: Optional[str], lead: Optional[str],
           fy: int = 1) -> Optional[Dict[str, Any]]:
    """The period covered, in the order of the module docstring: a person's date, then a period
    the name / title line state (a board pack dated for its May meeting and named for Q4 covers
    Q4), then the date's own span, then the as-of month."""
    got = from_date(date, fy)
    if got is not None and got["basis"] == "user":
        return got
    return from_text(source, lead, fy) or got


def overlap(p: Optional[Dict[str, Any]], a: int, b: int) -> bool:
    return bool(p) and int(p["start"]) <= b and a <= int(p["end"])
