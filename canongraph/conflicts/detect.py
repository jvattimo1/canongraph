"""Detectors, verdicts and materiality.

DETECTORS
  property   two claims about the same (entity, aspect) from different documents — text-mined
             numbers, graph facts (single-valued, numeric, dates, statuses), in any combination
  relation   an EXCLUSIVE relationship (topology `exclusive: true`: one target per source at a
             time — works_at, part_of, targets …) holding two different targets as current
  table      a table cell vs a prose claim about the same (entity, aspect) — `property` with one
             side from a table; reported as its own detector because its evidence is a cell
  text       two passages about the same entity that never became comparable facts, judged by
             the local model (conflicts/text.py) — only with the model; recorded as events

VERDICTS (one per pair, with a reason):
  same_value        equal (after normalization)
  rounding          equal to the precision shown / within a stated approximation or bound
  different_scope   different period (for a flow), definition, segment, geography, perimeter or
                    currency — surfaced, never flagged
  change_over_time  dated and ordered — at least one side's date bound by its OWN sentence;
                    or (`basis: newer_source`) THE RECENCY RULE (docdates/recency.py, CG 2.7):
                    when the two values' date intervals do not overlap — a clear before/after at
                    ANY gap — and the property can change, the newer value is current and the
                    older one is kept as history (`current` names the winning side; `update`
                    says "updated from X (Mar 2026) to Y (May 2026)"). It stays a conflict for a
                    person when the intervals overlap (the same period), the value is a fixed
                    fact (founded, legal name, an identifier, any event date), a status moves
                    back out of a terminal state, the newer source is materially less reliable,
                    a person or agent wrote the older value, or a flow's period is unstated and
                    the documents are under a year apart (`held` says which). Time-scoped values
                    ("FY24 revenue" vs "FY26 revenue") are different_scope first.
  conflict          the same thing, measured the same way, two values, from documents of the
                    same (or unknown) date

MATERIALITY (0..1, a RANKING, not a probability) =
  0.35·relative gap (numbers; 0.6 for a textual disagreement)
+ 0.20·centrality (the entity's degree in the graph, log-scaled)
+ 0.15·trust (a side a person confirmed or an agent wrote weighs more — it is contradicted)
+ 0.15·recency (the newer side's document date within the last 24 months)
+ 0.15·metric (a financial / table figure)
× source reliability (the less reliable side's weight, conflicts/reliability.py).
"""
from __future__ import annotations

import hashlib
import json
import math
import re
from typing import Any, Dict, List, Optional, Tuple

from ..contradictions import values_agree
from . import aspects as AS
from . import claims as C
from . import classify as K1
from . import normalize as N
from .display import format_value
from .scope import scope_difference

VERDICTS = ("conflict", "change_over_time", "different_scope", "rounding", "same_value")
_TRUST_W = {"confirmed": 1.0, "agent": 0.8, "auto": 0.6, "tentative": 0.4, "proposed": 0.3,
            None: 0.3}


def conflict_id(a: Dict, b: Dict) -> str:
    x, y = sorted([a["id"], b["id"]])
    return "cf:" + hashlib.sha256(f"{x}|{y}".encode()).hexdigest()[:16]


def _period_of(c: Dict) -> Tuple[Optional[int], Optional[int], bool]:
    """(first, last, bound) — the claim's own sentence period, else its document's date.

    cg31: a FORECAST is dated by when it was made (its document), not by the period it is about:
    "Q2 ARR forecast $X" (made in November) and "$Y" (made in February) are a forecast revised,
    the later one current — not two answers for Q2."""
    sc = c.get("scope") or {}
    if "forecast" in (sc.get("definition") or ()) and c.get("doc_date"):
        d = c["doc_date"]
        return d[0], d[1], False
    if sc.get("period_first") is not None:
        return sc["period_first"], sc["period_last"], True
    d = c.get("doc_date")
    if d:
        return d[0], d[1], False
    return None, None, False


def _ordered(a: Dict, b: Dict) -> Optional[str]:
    """'a_then_b' / 'b_then_a' when the two are dated, ordered, and at least one is bound."""
    fa, la, ba = _period_of(a)
    fb, lb, bb = _period_of(b)
    if fa is None or fb is None or not (ba or bb):
        return None
    if la < fb:
        return "a_then_b"
    if lb < fa:
        return "b_then_a"
    return None


def judge(a: Dict, b: Dict) -> Dict[str, Any]:
    """The verdict for two claims about the same (entity, aspect)."""
    kind = a.get("kind") or "state"
    diff = scope_difference(a.get("scope") or {}, b.get("scope") or {}, kind)
    if a["vtype"] == "number" and b["vtype"] == "number":
        va, vb = a["value"], b["value"]
        for c in (a, b):
            if _is_statement(c) and c.get("scale_known") is False:
                return {"verdict": "different_scope",
                        "reason": "a table figure with no stated scale: not compared"}
            if c.get("section_scoped"):
                return {"verdict": "different_scope",
                        "reason": "one of several schedules in its document: may be a part, not the whole"}
        if (va.get("currency") and vb.get("currency") and va["currency"] != vb["currency"]):
            return {"verdict": "different_scope",
                    "reason": f"different currencies ({va['currency']} vs {vb['currency']}) — "
                              "not converted, no exchange rate is assumed"}
        if (va.get("unit") == "%") != (vb.get("unit") == "%"):
            return {"verdict": "different_scope", "reason": "one is a percentage, the other is not"}
        if diff:
            return {"verdict": "different_scope", "reason": diff}
        ok, why = N.numbers_agree(va, vb)
        part = _part_of_whole(a, b) or _named_part(a, b) or _cash_flow_vs_balance(a, b)
        if not ok and part:
            return {"verdict": "different_scope", "reason": part}
        if ok:
            return {"verdict": "same_value" if why == "the same value" else "rounding",
                    "reason": why}
        gap = N.relative_gap(va, vb)
        if (_is_statement(a) or _is_statement(b)) and _far_apart(va, vb):
            return {"verdict": "different_scope", "gap": gap,
                    "reason": "too far apart for one measure of one company: likely a part and a whole"}
        if kind in ("stock", "state"):
            o = _ordered(a, b)
            if o:
                return {"verdict": "change_over_time", "order": o,
                        "reason": "dated and ordered — a change over time", "gap": gap}
        elif kind == "flow":
            pa, pb = (a.get("scope") or {}).get("period"), (b.get("scope") or {}).get("period")
            if not pa and not pb and _doc_years_differ(a, b):
                return {"verdict": "different_scope",
                        "reason": "neither states its period and the documents are from "
                                  "different years — probably different periods", "gap": gap}
        return {"verdict": "conflict", "gap": gap,
                "reason": f"{shown(va['text'], a)} vs {shown(vb['text'], b)} — the same "
                          "measure, scope and period"}
    # text / status / date values
    ta, tb = str(a.get("value_text")), str(b.get("value_text"))
    if a["vtype"] == "status":
        sa, sb = N.normalize_status(ta), N.normalize_status(tb)
        if sa and sa == sb:
            return {"verdict": "same_value", "reason": f"both mean {sa}"}
    elif a["vtype"] == "date":
        fy = int(a.get("fy_start") or 1)
        pa, pb = N.parse_period(ta, None, fy), N.parse_period(tb, None, fy)
        if pa and pb and pa["label"] == pb["label"]:
            return {"verdict": "same_value", "reason": "the same date"}
        if pa and pb and pa["first"] is not None and pb["first"] is not None and (
                pa["first"] <= pb["last"] and pb["first"] <= pa["last"]):
            return {"verdict": "rounding", "reason": "the same date at different precision"}
    if values_agree(ta, tb):
        return {"verdict": "same_value", "reason": "the same value"}
    if a["vtype"] == "text" and _names_more_fully(ta, tb):
        return {"verdict": "same_value", "reason": "one names the other more fully"}
    if diff:
        return {"verdict": "different_scope", "reason": diff}
    if a["vtype"] == "date":
        # the VALUE is the date (founded, closing): two dates for one event cannot both be right
        return {"verdict": "conflict", "reason": f"{ta} vs {tb} for the same event"}
    o = _history_order(a, b)
    if o:
        return {"verdict": "change_over_time", "order": o,
                "reason": "dated and ordered — a change over time"}
    return {"verdict": "conflict", "reason": f"{ta!r} vs {tb!r}"}


_PARTS = re.compile(r"\s*(?:/|&|\+|,|;|\band\b|\s[-–—]\s|\n)\s*", re.IGNORECASE)


# cg49: two figures neither of which NAMES whose it is (both read as the document's subject) that
# are this many times apart are a part and a whole — a team's headcount and the company's, one
# site's and all sites' — far more often than two sources disagreeing about one figure
PART_OF_WHOLE_RATIO = 5.0


def _part_of_whole(a: Dict, b: Dict) -> Optional[str]:
    unnamed = ("document_subject", "graph")      # read as the subject, or a fact filed on it
    if a.get("entity_basis") not in unnamed or b.get("entity_basis") not in unnamed or \
            "document_subject" not in (a.get("entity_basis"), b.get("entity_basis")):
        return None
    x, y = (a.get("value") or {}).get("value"), (b.get("value") or {}).get("value")
    if not isinstance(x, (int, float)) or not isinstance(y, (int, float)) or x <= 0 or y <= 0:
        return None
    ratio = max(x, y) / min(x, y)
    if ratio < PART_OF_WHOLE_RATIO:
        return None
    return (f"{ratio:.0f}x apart and neither names whose figure it is — probably a part and a "
            "whole (a team, a site or a segment vs the company)")


# cg49b: the SMALLER figure's sentence says it is a part — an acquired portfolio, a segment, a
# subsidiary, "of which" — of what the larger one counts
_PART_CUE = re.compile(r"\bacquired\b|\bacquisition of\b|\b(?:a|the|an)\s+(?:\w+\s+)?"
                       r"(?:portfolio|book|group|subset|cohort|batch) of\b|\bof which\b|"
                       r"\bsegment\b|\bdivision\b|\bsubsidiar(?:y|ies)\b|\bbusiness unit\b",
                       re.IGNORECASE)


def _named_part(a: Dict, b: Dict) -> Optional[str]:
    x, y = (a.get("value") or {}).get("value"), (b.get("value") or {}).get("value")
    if not isinstance(x, (int, float)) or not isinstance(y, (int, float)) or x == y:
        return None
    small = a if abs(x) < abs(y) else b
    if _PART_CUE.search(str(small.get("quote") or "")):
        return ("the smaller figure is stated for a part (an acquired portfolio, a segment, a "
                "subsidiary) of what the other counts")
    return None


# cash GENERATED or USED over a period is a cash flow; cash HELD is a balance
_CASH_FLOW = re.compile(r"\b(?:generated|used in|spent|burn(?:ed|t)?|outflow|inflow)\b|"
                        r"\bfrom (?:operating|investing|financing)\b|\boperating activities\b",
                        re.IGNORECASE)


def _cash_flow_vs_balance(a: Dict, b: Dict) -> Optional[str]:
    if "cash" not in str(a.get("aspect") or "").casefold():
        return None
    fa, fb = (bool(_CASH_FLOW.search(str(c.get("quote") or ""))) for c in (a, b))
    if fa != fb:
        return "one is cash generated or used over a period, the other cash held — a flow vs a balance"
    return None


def _names_more_fully(ta: str, tb: str) -> bool:
    """cg31: two text values where one is a fuller statement of the other — "Head of Sales" /
    "Head of Sales Operations", "Chief Financial Officer" / "CFO / CRO" (one of its parts
    agrees). Not a disagreement."""
    def words(s):
        return [w for w in re.findall(r"[a-z0-9]+", s.casefold()) if w not in ("of", "the", "and")]
    wa, wb = words(ta), words(tb)
    if not wa or not wb:
        return False
    short, long_ = (wa, wb) if len(wa) <= len(wb) else (wb, wa)
    if len(short) >= 2 and all(w in long_ for w in short):
        return True
    if len(short) == 1 and len(long_) > 1 and short[0] in (long_[0], long_[-1]) and \
            len(short[0]) > 3:
        return True                       # "Director" / "Managing Director"
    pa = [p for p in _PARTS.split(ta) if p and p.strip()]
    pb = [p for p in _PARTS.split(tb) if p and p.strip()]
    if len(pa) == 1 and len(pb) == 1:
        return False
    return any(values_agree(x, y) for x in pa for y in pb)


def _interval(c: Dict):
    """A claim's interval for the recency rule: the period its own sentence binds, else its
    document's date. (first, last, bound)."""
    f, l, bound = _period_of(c)
    return ((f, l) if f is not None else None), bound


def newer_wins(a: Dict, b: Dict, v: Dict, displays=None, ctx: Optional[Dict] = None) -> Dict:
    """THE RECENCY RULE (docdates/recency.py) on a CONFLICT between two sources: when their
    intervals do not overlap and the property can change, the newer value is current and the
    older is kept as history — verdict `change_over_time`, `basis: newer_source`, `update`.
    Otherwise it stays a conflict; an ordered pair that is held for a person says why (`held`).

    `ctx`: {"topo", "types": {entity_id: type}, "reliability"} — optional (no topology
    description, neutral reliability without it)."""
    if v.get("verdict") != "conflict":
        return v
    from ..docdates import recency
    ctx = ctx or {}
    fam = family_update(a, b, v, displays, ctx)
    if fam is not None:
        return fam
    ia, ba = _interval(a)
    ib, bb = _interval(b)
    prop = str(a.get("aspect") or "")
    et = (ctx.get("types") or {}).get(a.get("entity_id"))
    rel = ctx.get("reliability")
    weights = (rel.weight(a.get("doc_id")), rel.weight(b.get("doc_id"))) if rel else (1.0, 1.0)
    d = recency.decide(ia, ib, prop=prop, vtype=a.get("vtype"), kind=a.get("kind"),
                       description=recency.description_of(ctx.get("topo"), et, prop),
                       values=(a.get("value_text"), b.get("value_text")),
                       trusts=(a.get("trust"), b.get("trust")), weights=weights, bound=(ba, bb))
    if not d["update"]:
        return {**v, "held": d["held"]} if d.get("held") else v
    o = d["order"]
    disp = displays or (lambda c: None)
    old, new = (a, b) if o == "a_then_b" else (b, a)
    od, nd = _when(old, disp), _when(new, disp)
    when = f" ({nd} vs {od})" if od and nd else ""
    return {**v, "verdict": "change_over_time", "basis": "newer_source", "order": o,
            "current": 1 if o == "a_then_b" else 0, "was": v.get("reason"),
            "update": {"from": {"value": old.get("value_text"),
                                "display": shown(old.get("value_text"), old), "date": od,
                                "doc_id": old.get("doc_id")},
                       "to": {"value": new.get("value_text"),
                              "display": shown(new.get("value_text"), new), "date": nd,
                              "doc_id": new.get("doc_id")},
                       "sentence": (f"updated from {shown(old.get('value_text'), old)}"
                                    + (f" ({od})" if od else "")
                                    + f" to {shown(new.get('value_text'), new)}"
                                    + (f" ({nd})" if nd else ""))},
            "reason": (f"the newer source{when} updates the older — "
                       f"{shown(new.get('value_text'), new)} is current, "
                       f"{shown(old.get('value_text'), old)} kept as "
                       "history")}


FAMILY_HELD = ("the older version's value was confirmed by a person or written by an agent — "
               "a newer version never replaces it automatically")


def family_update(a: Dict, b: Dict, v: Dict, displays=None,
                  ctx: Optional[Dict] = None) -> Optional[Dict]:
    """cg36 (canongraph/families): two sides from two MEMBERS of one document family (versions,
    copies, repeated exports) are not two sources disagreeing — the newer member wins, the older
    value is dated history. The same `change_over_time` / `basis: newer_source` update as the
    recency rule (every reader already shows it as "updated from X to Y · Keep older"), plus
    `family` naming the family. A value a person confirmed or an agent wrote in the OLDER member
    is never replaced automatically (held, as the recency rule holds it). None when the two are
    not one family's members (or families are off)."""
    fn = (ctx or {}).get("family")
    if fn is None:
        return None
    try:
        fam = fn(a.get("doc_id"), b.get("doc_id"))
    except Exception:  # noqa: BLE001 - families decorate; never fail the index on them
        fam = None
    if not fam:
        return None
    o = "b_then_a" if fam["newer"] == a.get("doc_id") else "a_then_b"
    old, new = (a, b) if o == "a_then_b" else (b, a)
    if old.get("trust") in ("confirmed", "agent") and new.get("trust") not in ("confirmed",
                                                                                 "agent"):
        return {**v, "held": FAMILY_HELD, "family": {"family_id": fam["family_id"],
                                                     "kind": fam.get("kind")}}
    disp = displays or (lambda c: None)
    od, nd = _when(old, disp), _when(new, disp)
    what = "copy" if fam.get("kind") == "copies" else "version"
    return {**v, "verdict": "change_over_time", "basis": "newer_source", "order": o,
            "current": 1 if o == "a_then_b" else 0, "was": v.get("reason"),
            "family": {"family_id": fam["family_id"], "kind": fam.get("kind")},
            "update": {"from": {"value": old.get("value_text"),
                                "display": shown(old.get("value_text"), old), "date": od,
                                "doc_id": old.get("doc_id")},
                       "to": {"value": new.get("value_text"),
                              "display": shown(new.get("value_text"), new), "date": nd,
                              "doc_id": new.get("doc_id")},
                       "sentence": (f"updated from {shown(old.get('value_text'), old)}"
                                    + (f" ({od})" if od else "")
                                    + f" to {shown(new.get('value_text'), new)}"
                                    + (f" ({nd})" if nd else "")
                                    + f" — a newer {what} of the same document")},
            "reason": (f"a newer {what} of the same document — "
                       f"{shown(new.get('value_text'), new)} is current, "
                       f"{shown(old.get('value_text'), old)} kept as history")}


def _when(c: Dict, disp) -> Optional[str]:
    """How to say WHEN a claim holds: the period its sentence binds, else its document's date."""
    sc = c.get("scope") or {}
    if sc.get("period_first") is not None and sc.get("period") and \
            "forecast" not in (sc.get("definition") or ()):
        return str(sc["period"])
    return disp(c)                      # a forecast is WHEN it was made (cg31)


def _doc_years_differ(a, b) -> bool:
    da, db = a.get("doc_date"), b.get("doc_date")
    return bool(da and db and divmod(da[1], 12)[0] != divmod(db[1], 12)[0])


def _history_order(a: Dict, b: Dict) -> Optional[str]:
    """For text values: a date the QUOTE binds to the value (autonomy.timescope), else ordered
    periods with at least one bound (see `_ordered`)."""
    from ..autonomy import timescope as T
    fy = int(a.get("fy_start") or 1)
    sa = T.scope_in(a.get("quote") or "", str(a.get("value_text")), a.get("doc_date"), fy)
    sb = T.scope_in(b.get("quote") or "", str(b.get("value_text")), b.get("doc_date"), fy)
    if sa or sb:
        fa = sa or _doc_scope(a)
        fb = sb or _doc_scope(b)
        h = T.order_as_history(fa, fb)
        if h:
            return "a_then_b" if h == ("a", "b") else "b_then_a"
    return None


def _doc_scope(c):
    d = c.get("doc_date")
    if not d:
        return None
    return {"as_of": "doc", "from_month": d[0], "to_month": d[1]}


# ── materiality ─────────────────────────────────────────────────────────────────────────────

def materiality(a: Dict, b: Dict, v: Dict, corpus, reliability) -> Dict[str, Any]:
    gap = v.get("gap")
    g = min(1.0, gap / 0.25) if isinstance(gap, (int, float)) else 0.6
    deg = corpus.degree.get(a["entity_id"], 0)
    maxdeg = max(corpus.degree.values(), default=1) or 1
    cent = math.log2(1 + deg) / math.log2(1 + maxdeg) if maxdeg else 0.0
    tr = max(_TRUST_W.get(a.get("trust"), 0.3), _TRUST_W.get(b.get("trust"), 0.3))
    newest = max((c.get("doc_date") or (0, 0))[1] for c in (a, b))
    latest = max(((d.get("date") or (0, 0))[1] for d in corpus.docs.values()), default=newest)
    rec = max(0.0, 1.0 - (latest - newest) / 24.0) if newest else 0.3
    metric = 1.0 if (a.get("vtype") == "number" or "table" in (a.get("source_kind"),
                                                                 b.get("source_kind"))) else 0.3
    base = 0.35 * g + 0.20 * cent + 0.15 * tr + 0.15 * rec + 0.15 * metric
    w = min(reliability.weight(a.get("doc_id")), reliability.weight(b.get("doc_id")))
    return {"score": round(base * (0.5 + 0.5 * w), 4),
            "parts": {"gap": round(g, 3), "centrality": round(cent, 3), "trust": tr,
                      "recency": round(rec, 3), "metric": metric, "reliability": round(w, 3)}}


STATEMENT_MAX_RATIO = 1.5


# ── the property / table detector ────────────────────────────────────────────────────────────

def _far_apart(a: Dict, b: Dict) -> bool:
    """Two accounts of one company's measure for one period differ by a restatement or an
    adjustment. Half as much again is a segment beside the group, or a cost centre beside the total."""
    lo, hi = sorted((abs(a.get("value") or 0), abs(b.get("value") or 0)))
    return lo > 0 and hi / lo >= STATEMENT_MAX_RATIO


def _is_statement(c: Dict) -> bool:
    return c.get("entity_basis") == "document_subject" and c.get("source_kind") == "table"


def _statement_periods_differ(a: Dict, b: Dict) -> bool:
    """Two statement cells from different columns are a time series, not a finding."""
    if not _is_statement(a) or not _is_statement(b):
        return False
    pa, pb = (a.get("scope") or {}).get("period"), (b.get("scope") or {}).get("period")
    return bool(pa and pb and pa != pb)


def _one_per_value(claims: List[Dict]) -> Tuple[List[Dict], set]:
    """(claims to compare, ids of the anchors). A figure repeated across a project's statements is
    compared once per value, and each value only with the one most sources give (the anchor), so
    the work grows with the number of figures, not with its square: forty packs disagreeing about
    one cell are forty findings at most, never 780. Every other claim is left as it was."""
    groups: Dict[Tuple, List[List[Dict]]] = {}
    rest: List[Dict] = []
    for c in claims:
        val = c.get("value") if isinstance(c.get("value"), dict) else None
        if not _is_statement(c) or val is None or c.get("vtype") != "number":
            rest.append(c)
            continue
        sc = c.get("scope") or {}
        key = (sc.get("period"), sc.get("segment"), str(sc.get("definition")))
        kinds = groups.setdefault(key, [])
        for kind in kinds:
            if N.numbers_agree(val, kind[0]["value"])[0]:
                kind.append(c)
                break
        else:
            kinds.append([c])
    out, anchors = list(rest), set()
    for kinds in groups.values():
        kinds.sort(key=len, reverse=True)
        anchors.add(id(kinds[0][0]))
        out.extend(k[0] for k in kinds)
    return out, anchors


# cg196 - BOUNDS. On 3 Dec 2026 a new project of large workbooks sent this miner into every pair
# of values of a few huge groups: the worker held 56 GB and ran for hours. A disagreement between
# sources is a handful of documents stating one thing differently; a group of thousands of claims
# is a column of data, and its pairs are noise. So the work is bounded, and what was left out is
# counted (`CAPPED`) and logged, never silently dropped:
MAX_GROUP_RAW = 1000        # claims of one (entity, aspect) above which the group is not compared
MAX_GROUP_CLAIMS = 80       # distinct claims of one group compared pairwise (the first, in order)
MAX_PAIRS = 300_000         # pairs handed on in one build
MAX_RIVALS = 50             # same-period rivals of one claim looked at in `_disputed_updates`
CAPPED: Dict[str, int] = {"groups_skipped": 0, "groups_cut": 0, "claims_left_out": 0, "pairs_cut": 0}


def pairs(claims: List[Dict]) -> List[Tuple[Dict, Dict]]:
    """Every cross-document pair of claims about the same (entity, aspect), deduplicated: two
    claims that state the same value from the same document span are one. Bounded (see above)."""
    groups: Dict[Tuple[str, str], List[Dict]] = {}
    for c in claims:
        groups.setdefault((c["entity_id"], c["aspect"]), []).append(c)
    CAPPED.update(groups_skipped=0, groups_cut=0, claims_left_out=0, pairs_cut=0)
    out = []
    for key, cs in groups.items():
        if len(cs) > MAX_GROUP_RAW:
            CAPPED["groups_skipped"] += 1
            CAPPED["claims_left_out"] += len(cs)
            continue
        seen, uniq = set(), []
        for c in sorted(cs, key=lambda c: (c["doc_id"] or "", c.get("char_start") or 0,
                                           c["source_kind"])):
            k = (c["doc_id"], c.get("char_start"), str(c["value_text"]).casefold())
            if k in seen:
                continue
            seen.add(k)
            uniq.append(c)
        uniq, anchors = _one_per_value(uniq)
        if len(uniq) > MAX_GROUP_CLAIMS:
            CAPPED["groups_cut"] += 1
            CAPPED["claims_left_out"] += len(uniq) - MAX_GROUP_CLAIMS
            uniq = uniq[:MAX_GROUP_CLAIMS]
        for i, a in enumerate(uniq):
            for b in uniq[i + 1:]:
                if _is_statement(a) and _is_statement(b) and id(a) not in anchors and id(b) not in anchors:
                    continue
                if a["doc_id"] == b["doc_id"] and not same_document_pair(a, b):
                    continue
                if a["vtype"] != b["vtype"]:
                    continue
                if _statement_periods_differ(a, b):
                    continue
                # CG 2.8 aspect model: a count is never compared with an amount, a duration
                # with a count … (conflicts/aspects.units_compatible)
                if a["vtype"] == "number" and not AS.units_compatible(a.get("unit"),
                                                                      b.get("unit"))[0]:
                    continue
                # a share of an UNRELATED whole ("30% of bookings" vs "80% of tickets") is a
                # different measure, not the same measure in a different scope (a share of
                # revenue vs of recurring revenue stays a pair: different_scope)
                if not _wholes_related(a.get("scope") or {}, b.get("scope") or {}):
                    continue
                # two table rows sharing a name but naming different organizations are two
                # things (two deals), not one thing two sources disagree about
                if not AS.same_subject(a, b):
                    continue
                if len(out) >= MAX_PAIRS:
                    CAPPED["pairs_cut"] = 1
                    return out
                out.append((a, b))
    return out


# cg49: one document stating one figure twice, a few percent apart ("$6.4M run-rate" on one
# page, "$6.5M run-rate" on another) is an inconsistency worth a person's look; further apart, two
# statements in one document are far more often two different things than one mistake
SAME_DOC_MAX_GAP = 0.10


def same_document_pair(a: Dict, b: Dict) -> bool:
    """Two PROSE claims of one document worth comparing: different sentences, both amounts of
    money, neither naming a period, the values within SAME_DOC_MAX_GAP of each other."""
    if a["source_kind"] != "text" or b["source_kind"] != "text":
        return False
    if a.get("vtype") != "number" or b.get("vtype") != "number":
        return False
    if a.get("char_start") == b.get("char_start"):
        return False
    va, vb = a.get("value") or {}, b.get("value") or {}
    if not (va.get("currency") and vb.get("currency")) or "%" in (va.get("unit"), vb.get("unit")):
        return False
    if (a.get("scope") or {}).get("period") or (b.get("scope") or {}).get("period"):
        return False
    # cg49b: only a measure the measure dictionary names (one key, curated) — a phrase the miner
    # derived ("includes remuneration", "increase") names different things in one document
    if not _dictionary_measure(a.get("aspect")):
        return False
    # a change ("decreased by £X") or progress so far is not a second statement of the figure
    if any(K1.is_change(c) or K1.is_partial(c) for c in (a, b)):
        return False
    x, y = va.get("value"), vb.get("value")
    if not isinstance(x, (int, float)) or not isinstance(y, (int, float)) or x <= 0 or y <= 0:
        return False
    return abs(x - y) / max(x, y) <= SAME_DOC_MAX_GAP


def _dictionary_measure(aspect) -> bool:
    try:
        from ..observations import measures as OM
        ids = {m for m, _u, _c, _s in OM._SEED}
    except Exception:  # noqa: BLE001
        return False
    return str(aspect or "") in ids


def _wholes_related(sa: Dict, sb: Dict) -> bool:
    """Two shares' wholes are related when both are stated and share a word."""
    if "share_of" not in sa and "share_of" not in sb:
        return True
    wa, wb = sa.get("share_of"), sb.get("share_of")
    if not wa or not wb or "unspecified" in (wa, wb):
        return wa == wb
    return bool(set(str(wa).split("_")) & set(str(wb).split("_")))


def shown(text, claim) -> str:
    """A stated value as a person reads it (conflicts/display.py); the exact one stays in `value`."""
    return format_value(text, claim)


def side(c: Dict, corpus, reliability) -> Dict[str, Any]:
    doc = corpus.docs.get(c.get("doc_id")) or {}
    d = doc.get("date")
    from ..autonomy.timescope import _label
    return {"claim_id": c["id"], "value": c["value_text"],
            "display": shown(c["value_text"], c), "quote": c.get("quote"),
            "doc_id": c.get("doc_id"), "document": doc.get("source"),
            "document_date": _label(*d) if d else None,
            "document_date_display": doc.get("date_display"), "chunk_id": c.get("chunk_id"),
            "char_start": c.get("char_start"), "char_end": c.get("char_end"),
            "source_kind": c["source_kind"], "entity_basis": c.get("entity_basis"),
            "trust": c.get("trust"), "scope": {k: v for k, v in (c.get("scope") or {}).items()
                                               if v and not k.startswith("period_")},
            "reliability": reliability.of(c.get("doc_id")),
            **({"cell": c["cell"]} if c.get("cell") else {}),
            **({"proposal_id": c["proposal_id"]} if c.get("proposal_id") else {})}


def compare_all(claims: List[Dict], corpus, reliability) -> List[Dict[str, Any]]:
    out, seen = [], set()
    disp = lambda c: (corpus.docs.get(c.get("doc_id")) or {}).get("date_display")  # noqa: E731
    ctx = recency_ctx(corpus, reliability)
    judged = []
    for a, b in pairs(claims):
        # cg36: a `dataset` node is one table of one document ("Table 2" on a sheet); two
        # documents' "Table 2" share a name, not an identity — their row counts and column counts
        # are never two sources disagreeing (hand-judged: every such finding on a real memory
        # was spurious, docs/cg2/SOURCE_R1.md)
        if corpus.types.get(a.get("entity_id")) == "dataset":
            continue
        # the same two values from the same two documents is ONE finding, however many
        # claim miners saw it (a graph fact and the text it came from)
        # (for one period: the same two numbers across two years are not that finding)
        key = (a["entity_id"], a["aspect"], tuple(sorted(
            [(a["doc_id"], str(a["value_text"]).casefold(), str((a.get("scope") or {}).get("period"))),
             (b["doc_id"], str(b["value_text"]).casefold(), str((b.get("scope") or {}).get("period")))])))
        if key in seen:
            continue
        seen.add(key)
        judged.append((a, b, newer_wins(a, b, judge(a, b), disp, ctx)))
    _disputed_updates(judged)
    for a, b, v in judged:
        detector = "table" if "table" in (a["source_kind"], b["source_kind"]) else "property"
        mat = materiality(a, b, v, corpus, reliability)
        out.append({"id": conflict_id(a, b), "detector": detector,
                    "entity_id": a["entity_id"], "entity": a.get("entity"),
                    "aspect": a["aspect"].replace("prop:", ""), "verdict": v["verdict"],
                    "compares": AS.compares(a.get("entity"), a["aspect"], a, b),
                    "reason": v["reason"], **({"order": v["order"]} if v.get("order") else {}),
                    **({"basis": v["basis"], "current": v["current"]} if v.get("basis")
                       else {}),
                    **({"family": v["family"]} if v.get("family") else {}),
                    **_update_block(v, a, b, corpus),
                    "materiality": mat["score"], "materiality_parts": mat["parts"],
                    "vtype": a.get("vtype"),
                    "sides": [side(a, corpus, reliability), side(b, corpus, reliability)]})
        k1(out[-1], a, b, v, corpus)
    _cap_fan_out(out, judged)
    return out


# cg49b: one sentence that "disagrees" with many others for one measure is far more often about
# something else (a deal's closing vs every contract's completion date) than wrong many times:
# its first few disagreements stay open, the rest are folded into them
FAN_OUT_CAP = 2


def _cap_fan_out(out: List[Dict], judged: List[Tuple[Dict, Dict, Dict]]) -> None:
    by_sent: Dict[Tuple, List[int]] = {}
    for i, (f, (a, b, _v)) in enumerate(zip(out, judged)):
        if f.get("verdict") != "conflict" or f.get("klass", "genuine") != "genuine" or \
                f.get("klass_code") == "protected":
            continue
        for c in (a, b):
            by_sent.setdefault((c.get("entity_id"), c.get("aspect"), c.get("doc_id"),
                                c.get("char_start")), []).append(i)
    folded = set()
    for key, idx in by_sent.items():
        live = [i for i in idx if i not in folded]
        if len(live) <= FAN_OUT_CAP:
            continue
        live.sort(key=lambda i: (-out[i]["materiality"], out[i]["id"]))
        for i in live[FAN_OUT_CAP:]:
            folded.add(i)
            out[i].update({"klass": "different_basis", "auto": True, "klass_code": "fan_out",
                           "klass_reason": f"one sentence disagrees with {len(live)} others for "
                                           "this measure — most likely it is about something "
                                           "else; its first disagreements stay open"})


def k1(f: Dict, a: Dict, b: Dict, v: Dict, corpus) -> Dict:
    """Graph 2.0 K1: the finding's CLASS (conflicts/classify.py) and each side's two dates, when
    the index build gave the corpus its document facts and authority setting (`corpus._k1`).
    A class that names a winning side sets `current` (an update keeps the one it has)."""
    ctx = getattr(corpus, "_k1", None)
    if ctx is None:
        return f
    from . import classify as K
    info, st = ctx
    k = K.classify_pair(a, b, v, info, st)
    f.update({x: k[x] for x in ("klass", "klass_reason", "auto", "klass_code") if x in k})
    if k.get("current") in (0, 1) and f.get("current") not in (0, 1):
        f["current"] = k["current"]
    for sd, c in zip(f["sides"], (a, b)):
        sd.update(K.side_dates(c, info.get(c.get("doc_id"))))
    return f


DISPUTED_NEWER = ("a source from the newer value's own period still states the older value — "
                  "the change is disputed; a person decides")


def _disputed_updates(judged: List[Tuple[Dict, Dict, Dict]]) -> None:
    """An update is only clear when no source from the NEWER value's own period still states the
    OLDER value: a May CIM's "$55.0M ARR" after a March "$52.3M" is not a change when the Q2
    finance pack (which overlaps May) still says $52.3M. Such an update goes back to being a
    conflict (in place). (A same-period dispute about the new value alone — 1,400 vs 1,320
    trucks in Q1 2026 after 850 in 2021 — leaves the update standing: whichever is right, 850
    is history.)"""
    def ident(c):
        return (c["entity_id"], c["aspect"], c.get("doc_id"),
                " ".join(str(c.get("value_text")).casefold().split()))
    rivals: Dict[Tuple, List[Dict]] = {}
    for a, b, v in judged:
        # a SAME-PERIOD conflict: both dated, intervals overlapping (an undated side says nothing
        # about when)
        if v.get("verdict") == "conflict" and _interval(a)[0] and _interval(b)[0]:
            for x, y in ((a, b), (b, a)):
                rv = rivals.setdefault(ident(x), [])
                if len(rv) < MAX_RIVALS:        # cg196: a claim with thousands of rivals is not looked through
                    rv.append(y)
    for i, (a, b, v) in enumerate(judged):
        if v.get("basis") != "newer_source":
            continue
        new, old = (b, a) if v.get("current") == 1 else (a, b)
        if any(_same_value(r, old) for r in rivals.get(ident(new), ())):
            judged[i] = (a, b, {"verdict": "conflict", "reason": v.get("was") or v["reason"],
                                "held": DISPUTED_NEWER, **({"gap": v["gap"]} if "gap" in v
                                                           else {})})


def _same_value(x: Dict, y: Dict) -> bool:
    if x.get("vtype") == "number" and y.get("vtype") == "number":
        try:
            return bool(N.numbers_agree(x["value"], y["value"])[0])
        except Exception:  # noqa: BLE001
            return False
    return values_agree(str(x.get("value_text")), str(y.get("value_text")))


def recency_ctx(corpus, reliability) -> Dict:
    try:
        topo = corpus.S._topo()
    except Exception:  # noqa: BLE001
        topo = None
    ctx = {"topo": topo, "types": corpus.types, "reliability": reliability}
    fam = getattr(corpus, "_family_fn", None)
    if fam is None:
        try:
            from ..families import fold as _ff, service as _fs
            store = corpus.s
            fam = (lambda a, b: _fs.pair(store, a, b)) if _ff.enabled() else False
        except Exception:  # noqa: BLE001
            fam = False
        try:
            corpus._family_fn = fam
        except Exception:  # noqa: BLE001
            pass
    if fam:
        ctx["family"] = fam
    return ctx


def _update_block(v: Dict, a: Dict, b: Dict, corpus) -> Dict:
    """`update` (newer-source changes, with each side's document name) and `held` (why an
    ordered pair is still a person's call)."""
    out: Dict[str, Any] = {}
    if v.get("update"):
        u = {k: dict(x) if isinstance(x, dict) else x for k, x in v["update"].items()}
        for k in ("from", "to"):
            did = u[k].get("doc_id")
            u[k]["document"] = (corpus.docs.get(did) or {}).get("source")
        out["update"] = u
    if v.get("held"):
        out["held"] = v["held"]
    return out


# ── the exclusive-relationship detector ──────────────────────────────────────────────────────

_PAST = ("former ", "formerly", "previously", "used to", "prior to", "was at", "had been",
         "resigned", "until ")


def _doc_class(corpus, doc_id: str):
    """The source-authority class of one document (K1), from the index build's facts when it has
    them, else from its name."""
    ctx = getattr(corpus, "_k1", None)
    if ctx is not None:
        return (ctx[0].get(doc_id) or {}).get("cls")
    from . import authority as _AU
    d = corpus.docs.get(doc_id) or {}
    return _AU.source_class(d.get("source") or doc_id, (d.get("text") or "")[:400], None)


def relations(S, corpus, reliability) -> List[Dict[str, Any]]:
    """Two targets for one source on an EXCLUSIVE relationship, both stated as current."""
    exclusive = {r.key for r in S._topo().relationships if getattr(r, "exclusive", False)}
    if not exclusive:
        return []
    from ..autonomy import trust as _t
    by_src: Dict[Tuple[str, str], List[Dict]] = {}
    for pid, p in corpus.fold.proposals.items():
        ch = p.get("change") or {}
        if ch.get("kind") != "relationship" or ch.get("rel_key") not in exclusive:
            continue
        res = corpus.fold.resolutions.get(pid) or {}
        if res.get("status") == "rejected":
            continue
        frm = _t._endpoint_id(corpus.s, ch.get("from_type"), ch.get("from_key"))
        to = _t._endpoint_id(corpus.s, ch.get("to_type"), ch.get("to_key"))
        if not frm or not to:
            continue
        trust = _t.resolution_trust(corpus.fold, pid) if res.get("status") == "accepted" \
            else "proposed"
        # one claim per DOCUMENT stating it: the proposal's own evidence and every later
        # sighting (a second document's identical finding dedupes onto the same proposal)
        seen_docs = set()
        for ev in list(p.get("evidence") or []) + list(p.get("sightings") or []):
            if not isinstance(ev, dict) or ev.get("doc_id") not in corpus.docs or \
                    ev["doc_id"] in seen_docs:
                continue
            seen_docs.add(ev["doc_id"])
            text = corpus.docs[ev["doc_id"]]["text"]
            a, b = ev.get("char_start"), ev.get("char_end")
            quote = text[a:b] if isinstance(a, int) and isinstance(b, int) else ""
            low = quote.lower()
            tname = str(corpus.names.get(to, ch["to_key"])).lower()
            if ch["rel_key"] in K1.EMPLOYER_RELS and not K1.employer_evidence(
                    {"entity": corpus.names.get(frm, ch["from_key"]),
                     "value_text": corpus.names.get(to, ch["to_key"]), "quote": quote},
                    _doc_class(corpus, ev["doc_id"]))[0]:
                continue          # K1b: not employer evidence (a CRM column, a header, a label)
            # past for THIS target: a generic past marker, or "from <target>" / "left <target>"
            past = any(w in low for w in _PAST) or bool(re.search(
                rf"\b(?:from|left|leaving|departed|quit|ex-)\s+(?:the\s+)?{re.escape(tname)}", low))
            by_src.setdefault((ch["rel_key"], frm), []).append({
                "id": f"rel:{pid}:{ev['doc_id']}", "entity_id": frm,
                "entity": corpus.names.get(frm, ch["from_key"]), "aspect": ch["rel_key"],
                "kind": "state", "vtype": "relation",
                "value_text": corpus.names.get(to, ch["to_key"]), "target": to, "past": past,
                "doc_id": ev["doc_id"], "char_start": a, "char_end": b,
                "chunk_id": ev.get("chunk_id"), "quote": quote, "source_kind": "fact",
                "doc_date": corpus.docs[ev["doc_id"]]["date"], "trust": trust,
                "proposal_id": pid, "scope": {},
                "row_orgs": C.row_orgs(corpus, ev["doc_id"], a, b, {frm}),
                "fy_start": getattr(corpus, "fy_start", 1) or 1})
    out = []
    for (rk, frm), cs in by_src.items():
        for i, a in enumerate(cs):
            for b in cs[i + 1:]:
                if a["target"] == b["target"]:
                    continue
                # CG 2.8: like the property detector, a conflict is two SOURCES disagreeing. One
                # document giving one name two CURRENT targets (two rows of a pipeline table for
                # two deals that share a name) says the name covers two things, not that a
                # source contradicts another. (One document's past and current target is still
                # history: "works at X … previously worked at Y".)
                if a["doc_id"] == b["doc_id"] and not (a["past"] or b["past"]):
                    continue
                if not AS.same_subject(a, b):
                    continue
                if a["past"] or b["past"]:
                    v = {"verdict": "change_over_time",
                         "order": "a_then_b" if a["past"] else "b_then_a",
                         "reason": f"one {rk.replace('_', ' ')} is stated as past"}
                else:
                    o = _history_order(a, b)
                    v = ({"verdict": "change_over_time", "order": o,
                          "reason": "dated and ordered — a change over time"} if o else
                         {"verdict": "conflict",
                          "reason": f"{rk.replace('_', ' ')} is exclusive (one at a time) and both "
                                    f"{shown(a['value_text'], a)} and {shown(b['value_text'], b)} are stated as current"})
                    v = newer_wins(a, b, v, lambda c: (corpus.docs.get(c.get("doc_id")) or {})
                                   .get("date_display"), recency_ctx(corpus, reliability))
                mat = materiality(a, b, v, corpus, reliability)
                out.append({"id": conflict_id(a, b), "detector": "relation", "entity_id": frm,
                            "entity": a["entity"], "aspect": rk, "verdict": v["verdict"],
                            "compares": f"{a['entity']} · {rk.replace('_', ' ')} (one at a "
                                        "time) · two documents",
                            "reason": v["reason"],
                            **({"order": v["order"]} if v.get("order") else {}),
                            **({"basis": v["basis"], "current": v["current"]}
                               if v.get("basis") else {}),
                            **({"family": v["family"]} if v.get("family") else {}),
                            **_update_block(v, a, b, corpus),
                            "materiality": mat["score"], "materiality_parts": mat["parts"],
                            "sides": [side(a, corpus, reliability),
                                      side(b, corpus, reliability)]})
                k1(out[-1], a, b, v, corpus)
    return out
