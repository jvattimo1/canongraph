"""The RECENCY RULE (CG 2.7): when does a newer source's value replace an older one by itself?

ONE decision, used by the conflicts engine (verdict `change_over_time`, `basis: newer_source`),
the contradiction radar, the autonomy review (`newer_source_wins`, automatic dated history) and
the property history's current value.

NEWER WINS BY DEFAULT when BOTH hold:
  1. the two values' date INTERVALS do not overlap — a clear before/after at ANY gap ("Mar 2026"
     then "May 2026"; "Q2 2026" then "Aug 2026"). A value's interval is the period its own
     sentence binds it to when there is one, else its document's "as of" date (docdates.fold).
     Overlapping intervals ("Q2 2026" and "May 2026"; "FY2025" and "FY2025"; the same month) are
     the SAME period — the sources disagree, and that stays a CONFLICT for a person.
  2. the property is CHANGEABLE (ARR, headcount, fleet, customers, price, role, owner, status,
     stage, employer …) — see `fixed_reason` for what is not.

It STAYS A CONFLICT for a person when:
  * the intervals overlap (above), or either side is undated;
  * the value is a FIXED FACT (`fixed_reason`): an event's date (founded, closing, date of birth —
    any `date`-valued claim), an identifier or a legal/registered name. Derived from the topology's
    property description where it says so ("year founded", "registration number", "never
    changes"), else from a small explicit list of property names (`FIXED_NAMES`);
  * the change is a STATUS moving backwards out of a terminal state (complete / cancelled /
    approved / rejected → in progress, pending, not started …): a finished project does not become
    unfinished, so one of the two sources is wrong (`status_regression`);
  * the NEWER source is materially less reliable than the older one — source reliability
    (conflicts/reliability.py, from people's resolutions): newer weight at least `RELIABILITY_GAP`
    (0.25) below the older's;
  * a person or an agent wrote the OLDER (held) value and the newer one is only an extractor's —
    never overwritten automatically (when a person or agent stands behind BOTH, the dates decide);
  * (conflicts engine) the NEWER value is itself disputed by a source from the same period
    (conflicts/detect._disputed_updates) — then it is not a clear change;
  * a PERIOD MEASURE with no period stated in either sentence: a flow (revenue, EBITDA, funding)
    or a ratio/average over a period (a margin, retention, churn, growth, an average ticket or
    deal size — `is_period_measure`). Two documents a few months apart most likely report the
    SAME fiscal period, so a difference is a disagreement; only the older-document gap
    (`staleness.older_months`, 12 months) orders them. Point-in-time values (ARR run-rate,
    headcount, customers, fleet, backlog, cash, a price, a role, a status) are not affected.

What "newer wins" does: the newer value is current, the older one is kept as dated history, and
the change is surfaced as an UPDATE ("updated from X (Mar 2026) to Y (May 2026) · Keep older") —
information with a one-click revert, never a blocking conflict. Nothing is deleted.

Pure and deterministic: no clock, no store; callers pass the intervals, trusts and weights.
"""
from __future__ import annotations

import re
from typing import Any, Dict, Optional, Sequence, Tuple

RELIABILITY_GAP = 0.25

# Property names that name a FIXED fact (normalised: lower-case, spaces/hyphens → "_"). A topology
# property description can add to this (see `_FIXED_DESC`); nothing can remove from it.
FIXED_NAMES = frozenset({
    "founded", "founded_year", "year_founded", "founding_date", "founded_on", "founded_in",
    "established", "incorporated", "incorporation_date", "date_of_incorporation", "inception",
    "date_of_birth", "dob", "birth_date", "birthdate", "born", "birth_year", "place_of_birth",
    "legal_name", "registered_name", "registration_number", "company_number", "registered_number",
    "company_registration_number", "crn", "vat_number", "vat_id", "tax_id", "tin", "ein", "lei",
    "duns", "duns_number", "isin", "cusip", "sedol", "ssn", "passport_number", "national_id",
    "national_insurance_number", "nin",
})
_FIXED_DESC = re.compile(
    r"\b(?:year\s+(?:founded|established|incorporated)|founding\s+(?:year|date)|"
    r"(?:date|year)\s+(?:it\s+was\s+|of\s+)?(?:founded|founding|establish(?:ed|ment)|"
    r"incorporat(?:ed|ion)|registered|registration|birth)|"
    r"when\s+(?:it\s+was\s+)?(?:founded|established|incorporated)|date\s+of\s+birth|birth\s*date|"
    r"legal\s+name|registered\s+name|registration\s+number|company\s+number|"
    r"(?:tax|vat)\s+(?:id|number)|identifier|never\s+changes?|does\s+not\s+change|fixed\s+(?:fact|value|attribute))\b",
    re.IGNORECASE)

# statuses (conflicts.normalize canonical values) a thing does not leave by moving backwards
_TERMINAL = frozenset({"complete", "cancelled", "approved", "rejected"})
_OPEN = frozenset({"not_started", "in_progress", "blocked", "on_hold", "pending"})


def _norm_prop(prop: Optional[str]) -> str:
    p = str(prop or "")
    if p.startswith("prop:"):
        p = p[5:]
    return re.sub(r"[\s\-]+", "_", p.strip().lower())


_PERIOD_MEASURE = re.compile(
    r"(?:^|_)(?:margin|margins|retention|nrr|ndr|grr|churn|attrition|growth|average|avg|mean|per|"
    r"conversion|utili[sz]ation|yield|same_store)(?:_|$)")


def is_period_measure(prop: Optional[str], kind: Optional[str] = None) -> bool:
    """A value measured OVER a period (a flow, or a ratio/average of flows) rather than at a
    point in time."""
    return kind == "flow" or bool(_PERIOD_MEASURE.search(_norm_prop(prop)))


def interval_order(a: Optional[Sequence[int]], b: Optional[Sequence[int]]) -> Optional[str]:
    """'a_then_b' when a's interval ends before b's starts, 'b_then_a' for the reverse, None when
    either is missing or they OVERLAP (the same period). Month ordinals, inclusive."""
    if not a or not b or a[0] is None or b[0] is None:
        return None
    if a[1] < b[0]:
        return "a_then_b"
    if b[1] < a[0]:
        return "b_then_a"
    return None


def fixed_reason(prop: Optional[str], description: Optional[str] = None,
                 vtype: Optional[str] = None) -> Optional[str]:
    """Why a property is a FIXED fact (a sentence), or None when it can change."""
    p = _norm_prop(prop)
    if vtype == "date":
        return "an event's date does not change — two dates for it cannot both be right"
    if p in FIXED_NAMES:
        return f"{p.replace('_', ' ')} is a fixed fact — it does not change over time"
    if description and _FIXED_DESC.search(description):
        return f"{p.replace('_', ' ') or 'this property'} is a fixed fact (per its description)"
    return None


def description_of(topo, entity_type: Optional[str], prop: Optional[str]) -> Optional[str]:
    """The topology's description of `prop` on `entity_type` (None when absent)."""
    if topo is None or not entity_type:
        return None
    p = _norm_prop(prop)
    for e in getattr(topo, "entities", []) or []:
        if getattr(e, "key", None) == entity_type:
            return (getattr(e, "property_descriptions", {}) or {}).get(p)
    return None


def status_regression(old_value: Any, new_value: Any) -> bool:
    """A newer status that moves BACK out of a terminal state (complete → in progress)."""
    from ..conflicts.normalize import normalize_status
    o = normalize_status(str(old_value or "").replace("_", " "))
    n = normalize_status(str(new_value or "").replace("_", " "))
    return bool(o and n and o in _TERMINAL and n in _OPEN)


def decide(a_iv: Optional[Sequence[int]], b_iv: Optional[Sequence[int]], *,
           prop: Optional[str] = None, vtype: Optional[str] = None, kind: Optional[str] = None,
           description: Optional[str] = None, values: Tuple[Any, Any] = (None, None),
           trusts: Tuple[Optional[str], Optional[str]] = (None, None),
           weights: Tuple[float, float] = (1.0, 1.0),
           bound: Tuple[bool, bool] = (False, False)) -> Dict[str, Any]:
    """The rule for two values a (first) and b (second).

    Returns {"order": 'a_then_b'|'b_then_a'|None, "update": bool, "held": reason|None}:
    `update` True means the newer one wins by itself (the older kept as history); `held` says why
    an ordered pair still goes to a person (None when unordered — then it is simply the same
    period, or undated)."""
    order = interval_order(a_iv, b_iv)
    out: Dict[str, Any] = {"order": order, "update": False, "held": None}
    if order is None:
        return out
    old, new = (0, 1) if order == "a_then_b" else (1, 0)
    why = fixed_reason(prop, description, vtype)
    if why:
        out["held"] = why
        return out
    if is_period_measure(prop, kind) and not (bound[0] or bound[1]):
        from .staleness import older_months
        ivs = (a_iv, b_iv)
        if ivs[new][0] - ivs[old][1] < older_months():
            out["held"] = ("a measure over a period, with no period stated — documents this close "
                           "are most likely reporting the same one")
            return out
    if status_regression(values[old], values[new]):
        out["held"] = (f"a status does not move back from {values[old]!s} to {values[new]!s} — "
                       "one of the sources is wrong")
        return out
    if trusts[old] in ("confirmed", "agent") and trusts[new] not in ("confirmed", "agent"):
        out["held"] = ("the older value was confirmed by a person" if trusts[old] == "confirmed"
                       else "the older value was written by an agent") + \
            " — it is never replaced automatically"
        return out
    try:
        wo, wn = float(weights[old]), float(weights[new])
    except (TypeError, ValueError):
        wo, wn = 1.0, 1.0
    if wo - wn >= RELIABILITY_GAP:
        out["held"] = ("the newer source has been found wrong or outdated more often than the "
                       "older one")
        return out
    out["update"] = True
    return out
