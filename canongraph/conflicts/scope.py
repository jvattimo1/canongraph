"""Scope keys: two claims conflict ONLY when they are about the same thing, measured the same way.

A comparable claim is (entity, aspect, scope), scope = {period, segment, geography, definition,
basis}. Everything here is read DETERMINISTICALLY from the claim's own sentence (and, for a table
cell, its column header / table title), with small declared lexicons — no model.

ASPECTS carry a KIND that decides what a difference over time means:
  flow   a quantity OF a period (revenue, net loss, EBITDA, bookings): Q2 and Q3 revenue are two
         different numbers — different periods are DIFFERENT SCOPE, never a conflict;
  stock  a level AT a point in time (ARR, headcount, customers, cash, price, share): two dated
         values are a CHANGE OVER TIME; undated ones that differ are a conflict;
  state  a single current value (role, status, headquarters, CEO): as stock.
DEFINITIONS split an aspect: gross vs net, adjusted vs reported, recurring vs total, constant
currency, pro forma, GAAP vs non-GAAP. A definition stated on ONE side only is still a
difference in scope ("net revenue" vs "revenue" is not provably the same figure) — the
conservative reading, because a false `conflict` costs trust and a `different_scope` is still
shown to the user.
"""
from __future__ import annotations

import re
from typing import Any, Dict, List, Optional, Tuple

from .normalize import parse_period

# canonical aspect -> (kind, value type, surface forms). Longest surface wins when matching.
ASPECTS: Dict[str, Tuple[str, str, Tuple[str, ...]]] = {
    "arr": ("stock", "number", ("annual recurring revenue", "arr", "annualised recurring revenue",
                                "annualized recurring revenue", "recurring revenue run-rate")),
    "revenue": ("flow", "number", ("revenue", "revenues", "sales", "turnover", "top line")),
    "recurring_revenue": ("flow", "number", ("recurring revenue",)),
    "net_loss": ("flow", "number", ("net loss",)),
    "net_income": ("flow", "number", ("net income", "net profit", "profit")),
    "ebitda": ("flow", "number", ("ebitda",)),
    "gross_margin": ("stock", "number", ("gross margin",)),
    "ebitda_margin": ("stock", "number", ("ebitda margin",)),
    "nrr": ("stock", "number", ("net revenue retention", "nrr", "net dollar retention", "ndr")),
    "growth": ("flow", "number", ("growth", "growing", "grew")),
    "churn": ("stock", "number", ("churn", "attrition")),
    "headcount": ("stock", "number", ("employees", "headcount", "staff", "people", "engineers",
                                      "full-time employees", "ftes")),
    "customers": ("stock", "number", ("customers", "clients", "accounts")),
    "share": ("stock", "number", ("of recurring revenue", "of revenue", "market share",
                                  "share of revenue")),
    "valuation": ("stock", "number", ("valuation", "enterprise value", "purchase price",
                                      "price", "valued at")),
    "cash": ("stock", "number", ("cash", "cash balance", "runway")),
    "fleet": ("stock", "number", ("trucks", "vehicles", "fleet")),
    "funding": ("flow", "number", ("raised", "funding round", "series a", "series b")),
    "founded": ("state", "date", ("founded", "established", "incorporated")),
    "close_date": ("state", "date", ("close", "closing", "expected to close", "completion")),
}
_SURFACE = sorted(((s, a) for a, (_k, _t, ss) in ASPECTS.items() for s in ss),
                  key=lambda x: -len(x[0]))

DEFINITIONS = {
    "gross": r"\bgross\b", "net": r"\bnet\b(?! revenue retention| loss| income| profit)",
    "adjusted": r"\badjusted\b", "reported": r"\breported\s+(?:basis|figures?|numbers?)\b|\bas reported\b", "recurring": r"\brecurring\b",
    "total": r"\btotal\b", "organic": r"\borganic\b", "pro_forma": r"\bpro[- ]forma\b",
    "gaap": r"\b(?<!non-)gaap\b", "non_gaap": r"\bnon-gaap\b",
    "constant_currency": r"\bconstant[- ]currency\b", "run_rate": r"\brun[- ]rate\b",
    "bookings": r"\bbookings\b", "billings": r"\bbillings\b", "budget": r"\bbudget(?:ed)?\b|\bbud\b|(?<![\w/-])(?:(?:cy|fy)\s?'?)?\d{2,4}b\b",
    "forecast": r"\b(?:forecast|fcst|projected|projection|proj|expected|target(?:ed)?|plan(?:ned)?)\b|(?<![\w/-])(?:(?:cy|fy)\s?'?)?\d{2,4}[efp]\b",
    # cg31: contracted / committed ARR is not ARR; a potential / "up to" figure is not an actual
    "contracted": r"\b(?:contracted|committed)\b",
    "potential": r"\b(?:potential|up to|could|upside|addressable|opportunity)\b",
}
# a definition word that is part of the aspect itself is not a qualifier of it
_ASPECT_OWN = {"recurring_revenue": {"recurring"}, "arr": {"recurring"}, "nrr": set(),
               "gross_margin": {"gross"}, "net_loss": set(), "net_income": set(),
               "ebitda_adjusted": {"adjusted"},
               # cg49: a standalone IT cost IS a run-rate, planned (budgeted) by nature — "the
               # $6.4M IT run-rate" and "a $6.9M IT operating budget" are one figure, two views
               "it_run_rate_cost": {"run_rate", "budget"},
               "one_time_separation_cost": {"forecast"}}

SEGMENT_RE = re.compile(
    r"\b(?:in|for|from|within|across)\s+(?:the\s+|its\s+)?"
    r"(?P<seg>(?:[A-Za-z][\w&-]*\s+){0,3}?[A-Za-z][\w&-]*)\s+"
    r"(?:segment|division|business unit|business|unit|product line|vertical|channel)\b",
    re.IGNORECASE)
SEGMENT_WORDS = ("enterprise", "smb", "mid-market", "small-carrier", "small carrier",
                 "public sector", "consumer")
INCLUDING_RE = re.compile(r"\b(?:including|incl\.?|inclusive of|plus)\s+(?P<inc>[\w -]{3,30}?)"
                          r"(?=[,.;)]|$)", re.IGNORECASE)
EXCLUDING_RE = re.compile(r"\b(?:excluding|ex-|excl\.?|net of)\s+(?P<ex>[\w -]{3,30}?)(?=[,.;)]|$)",
                          re.IGNORECASE)
GEOS = ("north america", "europe", "emea", "apac", "asia", "latin america", "united states",
        "us", "usa", "uk", "united kingdom", "germany", "france", "canada", "global",
        "worldwide", "international", "domestic")
BASIS_RE = {
    "estimate": r"\b(?:estimated|estimate|approximately|roughly)\b",
    "unaudited": r"\bunaudited\b", "audited": r"\baudited\b",
    "annualised": r"\bannuali[sz]ed\b",
}


def aspects_in(text: str) -> List[Tuple[str, int, int]]:
    """Every aspect a sentence names, longest surface first, non-overlapping, in text order —
    "sales of £198M and adjusted EBITDA of £27.5M" is two claims, not one."""
    low = text.lower()
    taken: List[Tuple[int, int]] = []
    out = []
    for surf, asp in _SURFACE:
        for m in re.finditer(rf"(?<![\w-]){re.escape(surf)}(?![\w-])", low):
            if any(m.start() < b and a < m.end() for a, b in taken):
                continue
            taken.append((m.start(), m.end()))
            out.append((asp, m.start(), m.end()))
    return sorted(out, key=lambda x: x[1])


def aspect_in(text: str) -> Optional[Tuple[str, int, int]]:
    """(aspect, start, end) of the longest aspect surface in `text`, or None."""
    low = text.lower()
    best = None
    for surf, asp in _SURFACE:
        for m in re.finditer(rf"(?<![\w-]){re.escape(surf)}(?![\w-])", low):
            if best is None or (m.end() - m.start()) > (best[2] - best[1]):
                best = (asp, m.start(), m.end())
            break
    return best


def aspect_kind(aspect: str) -> str:
    return (ASPECTS.get(aspect) or ("state", "text", ()))[0]


def scope_of(sentence: str, aspect: Optional[str] = None, ref_year: Optional[int] = None,
             extra: str = "", fy_start: Optional[int] = None) -> Dict[str, Any]:
    """The scope keys a sentence (plus `extra` — a table header/title) gives its claim.
    `fy_start`: the memory's fiscal-year start month (`normalize.parse_period`)."""
    text = f"{sentence} {extra}".strip()
    low = text.lower()
    per = parse_period(text, ref_year, fy_start)
    own = _ASPECT_OWN.get(aspect or "", set())
    defs = sorted(d for d, rx in DEFINITIONS.items() if re.search(rx, low) and d not in own)
    seg = None
    m = SEGMENT_RE.search(text)
    if m:
        seg = " ".join(m.group("seg").lower().split())
    else:
        for w in SEGMENT_WORDS:
            if re.search(rf"\b{re.escape(w)}\b", low):
                seg = w
                break
    ex = EXCLUDING_RE.search(text)
    inc = INCLUDING_RE.search(text)
    geo = next((g for g in GEOS if re.search(rf"\b{re.escape(g)}\b", low)), None)
    basis = sorted(b for b, rx in BASIS_RE.items() if re.search(rx, low))
    out = {"period": per["label"] if per else None,
           "period_first": per["first"] if per else None,
           "period_last": per["last"] if per else None,
           "definition": defs or None, "segment": seg, "geography": geo,
           "excluding": " ".join(ex.group("ex").lower().split()) if ex else None,
           "including": " ".join(inc.group("inc").lower().split()) if inc else None,
           "basis": basis or None}
    return out


def scope_difference(a: Dict[str, Any], b: Dict[str, Any], kind: str) -> Optional[str]:
    """Why two scopes are NOT the same thing (a sentence), or None when they match.

    Periods: for a FLOW aspect, two stated periods that differ are different scope. For stock /
    state aspects a period difference is handled by the verdict (change over time), not here."""
    for key, label in (# percentage shares (conflicts/shares.py) first: a share of a different
                       # whole, or a different part's share, is a different measure altogether
                       ("share_of", "a share of a different whole"),
                       ("partition", "a different part's share"),
                       ("definition", "defined differently"), ("segment", "a different segment"),
                       ("geography", "a different geography"),
                       ("excluding", "a different perimeter (one excludes something)"),
                       ("including", "a different perimeter (one includes something more)")):
        va, vb = a.get(key), b.get(key)
        if va != vb and (va or vb):
            return f"{label}: {va or 'unspecified'} vs {vb or 'unspecified'}"
    if kind == "flow":
        pa, pb = a.get("period"), b.get("period")
        if pa and pb and pa != pb:
            return f"different periods: {pa} vs {pb}"
        if bool(pa) != bool(pb) and (a.get("period_first") is not None or
                                     b.get("period_first") is not None):
            return f"one figure is for {pa or pb}, the other names no period"
    return None
