"""The search hook: among passages the ranker judged EQUALLY relevant, the document the question
is about comes first.

Two preferences, both read from the document layer (`fold.layer`), both applied inside a BAND of
comparable relevance exactly like the recency tie-break (docdates/rank.py) — so a clearly better
match stays ahead however old it is, and nothing is dropped:

  PERIOD    the question names a period ("the Q4 2025-26 board pack", "FY25 EBITDA", "March 2026"):
            a passage from a document whose period covered OVERLAPS it comes first; one whose
            STATED period lies elsewhere comes last. Only a document that states its period is
            demoted (a day-dated document may well discuss another year). When the question
            also asks for the latest ("the most recent board pack ... for March 2027") the
            period is a topic of the answer, not of the document: it can promote, never demote.
  LATEST    unless the question looks back ("originally", "previously", "at the time"), a passage
            from a family version a newer member replaces comes after the newer member's; and when
            the question asks for the latest / most recent / current one, the last document of a
            SERIES (board packs by quarter, accounts by year) comes before the earlier ones.

`CG_DOCLAYER_RANK=off` (or `CG_DOCLAYER=off`) restores the previous order. The hook only
re-orders; it reads no text and calls no model.
"""
from __future__ import annotations

import os
import re
from typing import Any, Callable, Dict, List, Optional, Tuple

from . import fold as F
from . import period as PER

# "current" is a recency cue only before the nouns that name a document or its state: "current
# ratio" / "current assets" are accounting terms, not a request for the newest version
_RECENT = re.compile(r"\b(?:latest|most\s+recent(?:ly)?|newest|currently|up[\s-]to[\s-]date|"
                     r"current\s+(?:version|one|edition|issue|pack|report|draft|release|status|"
                     r"state|policy|plan|owner|position|figures?)|"
                     r"last\s+(?:version|issue|report|pack|edition|evaluation|update)|"
                     r"final\s+(?:version|evaluation))\b", re.IGNORECASE)
_VERSION = re.compile(r"\b(?:versions?|drafts?|revisions?|editions?|supersed\w+|replac\w+|v\d+)\b",
                      re.IGNORECASE)
_PAST = re.compile(r"\b(?:originally|original|previous(?:ly)?|former(?:ly)?|historic(?:al|ally)?|"
                   r"at\s+the\s+time|back\s+in|in\s+the\s+past|used\s+to|prior|earliest|oldest)\b",
                   re.IGNORECASE)


def enabled() -> bool:
    return F.enabled() and (os.getenv("CG_DOCLAYER_RANK") or "on").strip().lower() not in (
        "0", "off", "false", "no")


def wants_latest(query: str) -> bool:
    return bool(_RECENT.search(query or ""))


def looks_back(query: str) -> bool:
    return bool(_PAST.search(query or ""))


def question_periods(query: str, fy: int = 1) -> List[Tuple[int, int]]:
    """Every month interval the question names (a date, a month, a quarter, a fiscal year)."""
    from ..docdates import parse as DP
    out = []
    for d in DP.find(query or "", fy_start=fy):
        if d.get("from_month") is not None:
            out.append((int(d["from_month"]), int(d["to_month"])))
    return out


def tier(node: Optional[Dict[str, Any]], periods: List[Tuple[int, int]], latest: bool,
         back: bool, versioned: bool = True) -> Tuple[int, int]:
    """(period tier, latest tier); larger comes first."""
    if not node:
        return (0, 0)
    pt = 0
    p = node.get("period")
    if periods and p:
        if any(PER.overlap(p, a, b) for a, b in periods):
            pt = 2 if p["basis"] != "as_of" else 1
        elif p["basis"] != "as_of" and not latest:
            pt = -1
    lt = 0
    if not back:
        # a plain question ("what is the plan") has no cue: an older version may be the only
        # one holding the answer, so versions are told apart only when the question cares
        if (latest or versioned or periods) and node.get("family_kind") == "versions" \
                and not node.get("latest"):
            lt -= 1
        if latest and node.get("series_latest") is not None:
            lt += 1 if node["series_latest"] else -1
    return (pt, lt)


def prefer(ranked: List[Dict[str, Any]], node_of: Callable[[Dict[str, Any]], Optional[Dict]],
           query: str, fy: int, reranked: bool, comparable: Callable[[float, float, bool], bool],
           score_key: str = "score") -> Tuple[List[Dict[str, Any]], int]:
    """(re-ordered list, how many passages moved). Pure; stable; a band whose passages tie on
    both preferences keeps its order. Always a permutation of `ranked`."""
    out, moved, _extra = prefer_k(ranked, node_of, query, fy, reranked, comparable, score_key)
    return out, moved


def prefer_k(ranked: List[Dict[str, Any]], node_of: Callable[[Dict[str, Any]], Optional[Dict]],
             query: str, fy: int, reranked: bool, comparable: Callable[[float, float, bool], bool],
             score_key: str = "score", top_k: Optional[int] = None
             ) -> Tuple[List[Dict[str, Any]], int, int]:
    """(re-ordered list, passages moved, extra): `extra` is how many passages the ranker had inside
    the first `top_k` that the re-order pushed past it. The caller cuts at `top_k + extra`, so a
    passage the ranker returned (it may be the only one holding a term) is never dropped by the hook."""
    if len(ranked) < 2:
        return ranked, 0, 0
    periods = question_periods(query, fy)
    latest, back = wants_latest(query), looks_back(query)
    versioned = bool(_VERSION.search(query or ""))
    keys = [tier(node_of(p), periods, latest, back, versioned) for p in ranked]
    if all(k == (0, 0) for k in keys):
        return ranked, 0, 0
    out: List[Dict[str, Any]] = []
    i, n = 0, len(ranked)
    while i < n:
        lead = float(ranked[i].get(score_key) or 0.0)
        j = i + 1
        while j < n and comparable(lead, float(ranked[j].get(score_key) or 0.0), reranked):
            j += 1
        band = sorted(range(i, j), key=lambda k: (-keys[k][0], -keys[k][1], k))
        out.extend(ranked[k] for k in band)
        i = j
    moved = sum(1 for a, b in zip(ranked, out) if a is not b)
    extra = 0
    if top_k is not None and top_k < len(out):
        inside = {id(p) for p in out[:top_k]}
        extra = sum(1 for p in ranked[:top_k] if id(p) not in inside)
    return out, moved, extra
