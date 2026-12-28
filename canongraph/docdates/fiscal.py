"""The memory's fiscal-year START month (cg27): how "FY26", "Q3 FY26" and "FY2025-26" are read.

THE SETTING, IN ORDER
  1. a PERSON's setting — the latest `fiscal_year_set` event (`POST /v1/settings/fiscal-year`);
     `start_month: null` clears it back to automatic;
  2. INFERRED — what the memory's documents STATE ("fiscal year ending 31 March", "financial year
     ended 30 June 2025", "our fiscal year begins July 1", "FY runs April to March", "for the year
     ended 31 December 2025"). Each current document casts one vote (its most-stated start;
     ties to the first statement in its text); the most-voted start wins, ties to the start whose
     first vote came first in the log (a later document never flips a settled reading). The
     other starts are kept as `candidates`;
  3. the DEFAULT — January (the calendar year), `basis: "default"`.

WHERE INFERENCE IS RECORDED: at ingest, on the version's `document_dated` event
(`fiscal_year: {start_month, evidence} | null`) — the same batch, so replay reproduces it without
the text, a new version re-decides it and redaction purges it with the document. A document
dated before cg27 (no `fiscal_year` key) is inferred from its text on read, deterministically.

WHAT IS A STATEMENT: a FISCAL / FINANCIAL / ACCOUNTING year (or "FY" / "FYE") that ends, begins or
runs between named months, or "the year ended/to <day> <Month>" (the accounts convention — it
needs the DAY: "the year ended in March with record sales" is prose). Not a statement: a
quarter, a half year, "three months ended", "FY26 plan", a span that is not twelve months.

Deterministic regexes, no model, no clock. `docdates.fold` applies the setting to every document
date that came from a fiscal label (see `parse` FISCAL RULE); everything reading dates follows.
"""
from __future__ import annotations

import re
from datetime import datetime, timezone
from typing import Any, Dict, Iterable, List, Optional, Tuple

from .events import FISCAL_KIND

MONTH_NAMES = ["January", "February", "March", "April", "May", "June", "July", "August",
               "September", "October", "November", "December"]
_MONTHS = {m.lower(): i + 1 for i, m in enumerate(MONTH_NAMES)}
_MONTHS.update({m[:3].lower(): i + 1 for i, m in enumerate(MONTH_NAMES)})
_MONTHS["sept"] = 9

_SCAN_CHARS = 200_000
_MON = (r"(?:jan(?:uary)?|feb(?:ruary)?|mar(?:ch)?|apr(?:il)?|may|june?|july?|aug(?:ust)?|"
        r"sept?(?:ember)?|oct(?:ober)?|nov(?:ember)?|dec(?:ember)?)")
_DAY = r"\d{1,2}(?:st|nd|rd|th)?"


def _date_m(g: str, day_required: bool = False) -> str:
    """A month (named group `g`), optionally with a day before or after it, or "the last
    Saturday of September" (a 52/53-week year)."""
    last = r"(?:the\s+last\s+\w+\s+(?:of|in)\s+)"
    if day_required:
        return (rf"(?:{_DAY}\s+(?:of\s+)?(?P<{g}>{_MON})\b|(?P<{g}b>{_MON})\.?\s+{_DAY}\b)")
    return (rf"(?:{last}|(?:the\s+)?{_DAY}\s+(?:of\s+)?)?(?P<{g}>{_MON})\b\.?(?:\s+{_DAY}\b)?")


_FISCAL = r"(?:fiscal|financial|accounting)[\s-]+year"
_YEAR_TAG = r"(?:\s+(?:(?:19|20)\d\d|FY\s?'?\d{2,4}))?"
_END = r"end(?:s|ed|ing)?"
_BEGIN = r"(?:begins?|began|beginning|starts?|started|starting|commences?|commenced|commencing)"
_I = re.IGNORECASE

# (regex, which month the match names: "end" | "start")
_RULES: List[Tuple["re.Pattern", str]] = [
    # "fiscal year ending 31 March", "financial year ended 30 June 2025", "fiscal year ends in
    # September", "fiscal year-end is 31 December", "fiscal year end: March 31"
    (re.compile(rf"\b{_FISCAL}{_YEAR_TAG}[\s-]+{_END}(?:\s+(?:is|was|of|falls))?(?:\s+(?:on|in|at))?"
                rf"\s*[:\-–]?\s*{_date_m('m')}", _I), "end"),
    # "FYE June 30", "FY ends 31 March", "FY2026 ended 31 March 2026"
    (re.compile(rf"\b(?:FYE|FY(?:\s?'?\d{{2,4}})?\s+{_END}|FY\s+year[\s-]end)(?:\s+(?:is|on|in))?"
                rf"\s*[:\-–]?\s*{_date_m('m')}", _I), "end"),
    # "our fiscal year begins July 1", "FY starts in April"
    (re.compile(rf"\b(?:{_FISCAL}|FY){_YEAR_TAG}\s+{_BEGIN}(?:\s+(?:on|in))?\s*{_date_m('m')}",
                _I), "start"),
    # "the year ended 31 December 2025", "for the year to 31 March" — the DAY is required, and
    # never a half year
    (re.compile(rf"(?<![\w-])(?<!half\s)(?<!half-)(?<!half)year\s+(?:{_END}|to)\s+(?:on\s+)?"
                rf"{_date_m('m', day_required=True)}", _I), "end"),
]
# "FY runs April to March", "the fiscal year runs from 1 October to 30 September"
_RUNS = re.compile(rf"\b(?:{_FISCAL}|FY){_YEAR_TAG}\s+(?:runs|ran|running|is|spans|covers)?\s*"
                   rf"(?:from\s+)?{_date_m('a')}\s+(?:to|through|thru|until|-|–)\s+{_date_m('b')}",
                   _I)


def _month(m, g: str) -> Optional[int]:
    tok = m.groupdict().get(g) or m.groupdict().get(g + "b")
    return _MONTHS.get(tok.lower().rstrip(".")) if tok else None


def statements(text: str) -> List[Dict[str, Any]]:
    """Every fiscal-year statement in `text`, in text order: [{start_month, evidence, at}]."""
    t = (text or "")[:_SCAN_CHARS]
    out, taken = [], []

    def add(m, start: int):
        a, b = m.start(), m.end()
        if any(a < y and x < b for x, y in taken):
            return
        taken.append((a, b))
        out.append({"start_month": start, "evidence": " ".join(m.group(0).split())[:80],
                    "at": a})

    for m in _RUNS.finditer(t):
        a, b = _month(m, "a"), _month(m, "b")
        if a and b and b == (a + 10) % 12 + 1:            # a twelve-month span
            add(m, a)
    for rx, which in _RULES:
        for m in rx.finditer(t):
            mo = _month(m, "m")
            if not mo:
                continue
            add(m, mo if which == "start" else mo % 12 + 1)
    out.sort(key=lambda s: s["at"])
    return out


def infer(text: str) -> Optional[Dict[str, Any]]:
    """The fiscal-year start ONE document states: {start_month, evidence} — its most-stated start,
    ties to the first — or None."""
    got = statements(text)
    if not got:
        return None
    counts: Dict[int, int] = {}
    for s in got:
        counts[s["start_month"]] = counts.get(s["start_month"], 0) + 1
    best = max(counts.values())
    win = next(s for s in got if counts[s["start_month"]] == best)
    return {"start_month": win["start_month"], "evidence": win["evidence"]}


def resolve_setting(user_events: Iterable[Dict], inferred: Iterable[Tuple[str, str, Optional[Dict]]]
                    ) -> Dict[str, Any]:
    """The setting in force. `user_events`: `fiscal_year_set` payloads in log order;
    `inferred`: (doc_id, document name, {start_month, evidence} | None) per current document, in
    log order. Pure."""
    votes: Dict[int, List[Tuple[str, str, Dict]]] = {}
    order: List[int] = []
    for doc_id, name, got in inferred:
        if not got or not isinstance(got.get("start_month"), int):
            continue
        sm = got["start_month"]
        if sm not in votes:
            votes[sm] = []
            order.append(sm)
        votes[sm].append((doc_id, name, got))
    ranked = sorted(order, key=lambda sm: (-len(votes[sm]), order.index(sm)))
    inf = None
    if ranked:
        doc_id, name, got = votes[ranked[0]][0]
        inf = {"start_month": ranked[0], "doc_id": doc_id, "document": name,
               "evidence": got.get("evidence")}
    user = None
    for p in user_events:
        user = p if p.get("start_month") is not None else None
    if user is not None:
        out: Dict[str, Any] = {"start_month": int(user["start_month"]), "basis": "user",
                               "set_by": user.get("actor"), "set_at": user.get("at")}
    elif inf is not None:
        out = {"start_month": inf["start_month"], "basis": "inferred"}
    else:
        return {"start_month": 1, "basis": "default"}
    if inf is not None:
        out["inferred"] = inf
    if len(ranked) > 1:
        out["candidates"] = [{"start_month": sm, "documents": len(votes[sm]),
                              "doc_ids": [v[0] for v in votes[sm]][:5]} for sm in ranked]
    return out


def setting(store) -> Dict[str, Any]:
    """The setting in force for this memory (cached with the document dates on the log head)."""
    from . import fold as _fold
    return _fold.fiscal_setting(store)


def start_month(store) -> int:
    """Just the month (1 = the calendar default) — what `parse` / `timescope` / `normalize`
    take as `fy_start`. Never raises: a store that cannot say reads as the calendar year."""
    try:
        return int(setting(store).get("start_month") or 1)
    except Exception:  # noqa: BLE001
        return 1


def set_event(start: Optional[int], actor: str) -> Dict[str, Any]:
    if start is not None and (isinstance(start, bool) or not isinstance(start, int)
                              or not 1 <= start <= 12):
        raise ValueError("start_month must be 1..12 or null (automatic)")
    return {"kind": FISCAL_KIND, "actor": actor,
            "payload": {"start_month": start, "actor": actor, "basis": "user",
                        "at": datetime.now(timezone.utc).isoformat()}}


# ── REST ────────────────────────────────────────────────────────────────────────────────────

async def rest_fiscal_year(request):
    """GET /api/v1/settings/fiscal-year -> {start_month, basis: default|user|inferred,
    inferred?: {start_month, doc_id, document, evidence}, candidates?, set_by?, set_at?}.
    POST {start_month: 1..12 | null} — null = back to automatic. ADMIN (like the autonomy
    settings): it re-dates every document dated by a fiscal label."""
    import asyncio
    from starlette.responses import JSONResponse
    from .. import server as S
    if request.method == "POST":
        S._memory_admin_gate("change the fiscal year")
        body = await S._rest_body(request)
        if "start_month" not in body:
            raise S._RestError(400, "'start_month' (1..12, or null for automatic) is required")
        try:
            ev = set_event(body.get("start_month"), S._actor() or "user")
        except ValueError as exc:
            raise S._RestError(400, str(exc))
        from ..autonomy.engine import append_log_only
        await asyncio.to_thread(append_log_only, S, [ev])
    from .. import lastgood
    if request.method == "POST":      # the person just changed it: the answer must show it
        return JSONResponse(await asyncio.to_thread(lambda: setting(S._store())))
    return JSONResponse(await asyncio.to_thread(
        lastgood.route, S, "fiscal-year", (), lambda: setting(S._store())))


def routes():
    from starlette.routing import Route
    return [Route("/v1/settings/fiscal-year", rest_fiscal_year, methods=["GET", "POST"])]
