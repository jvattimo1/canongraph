"""Precision-first (cg36): which extraction PATHS may write to the graph without a person?

A PATH is (extractor, kind, what, where):
  extractor  gliner2 | pattern | table            (the engine's own extractors)
  kind       entity | relationship
  what       the entity's class (doctypes.profiles.type_class: person, organization, …) or the
             relationship key (works_at, located_in, for_account, …)
  where      wb (a spreadsheet's tables are its content: a pipeline export, a model, a census)
             | prose (everything else)

MEASURED, NOT GUESSED. `MEASURED` holds hand-judged counts (right, n) — no names, no content:
  * docs/cg2/SOURCE_R1.md: 316 live engine-written facts sampled across extractor x kind x
    document type from a copy of a real 313-document diligence memory, every one judged against
    its cited passage;
  * docs/cg2/GRAPH_REVIEW_R4.md: table nodes 49/50 and table edges 26/26 on a 42-document folder
    (the seed the table stratum already used, autonomy/policy.SEEDS).

THE RULE. A path is CLEARED when its measured precision is at least the bar (`CG_PRECISION_BAR`,
default 0.95 — the plan's scorecard for automatically written facts) over at least `MIN_N`
judged facts. A stratum with fewer judgements falls back to the next coarser one (what -> any,
then where -> any). A finding on a path that is not cleared is NEVER written automatically —
neither `auto` nor `tentative` (`policy.gates_pass`); it waits as a pending finding, which is the
curator's doubts queue (cg34 `curator/queues.py`) when the curator is on, and Needs you
otherwise. Corroboration does not lift it: in the sample, facts two documents stated were no more
often right (gliner2 entities 0.59 corroborated vs 0.61 single).

The same predicate can bring an existing memory in line (admission.plan, part 6, OPT-IN with
`CG_PRECISION_RETRO=on` — see `retro_enabled`): an engine-written node or edge whose every source
is a path below the bar leaves the graph view with the reversible `demotion` marker; it stays
searchable and comes back when a person confirms it or the bar changes. The gate is OFF by default (A2) until the
per-path bar is computed from the gold rig (C3); `CG_PRECISION_GATE=on` enables it.
"""
from __future__ import annotations

import os
from typing import Any, Dict, Iterable, Optional, Tuple

DEFAULT_BAR = 0.95
MIN_N = 5
ENGINE_EXTRACTORS = ("gliner2", "pattern", "table")

# (extractor, kind, what, where) -> (right, n). "*" = any. Counts only.
MEASURED: Dict[Tuple[str, str, str, str], Tuple[int, int]] = {
    # GLiNER2, entities (SOURCE_R1 sample)
    ("gliner2", "entity", "person", "prose"): (15, 17),
    ("gliner2", "entity", "organization", "prose"): (16, 35),
    ("gliner2", "entity", "organization", "wb"): (22, 24),
    ("gliner2", "entity", "location", "prose"): (7, 11),
    ("gliner2", "entity", "metric", "prose"): (8, 16),
    ("gliner2", "entity", "product", "prose"): (5, 8),
    ("gliner2", "entity", "technology", "prose"): (5, 5),
    ("gliner2", "entity", "service", "prose"): (3, 5),
    ("gliner2", "entity", "event", "prose"): (1, 6),
    ("gliner2", "entity", "other", "prose"): (5, 10),
    ("gliner2", "entity", "*", "wb"): (23, 28),
    ("gliner2", "entity", "*", "*"): (90, 149),
    # GLiNER2, relationships
    ("gliner2", "relationship", "located_in", "prose"): (7, 13),
    ("gliner2", "relationship", "works_at", "prose"): (7, 18),
    ("gliner2", "relationship", "*", "wb"): (0, 4),
    ("gliner2", "relationship", "*", "*"): (17, 40),
    # prose patterns
    ("pattern", "entity", "*", "*"): (3, 8),
    ("pattern", "relationship", "measures", "*"): (3, 29),
    ("pattern", "relationship", "works_at", "*"): (2, 5),
    ("pattern", "relationship", "*", "*"): (8, 37),
    # the table mapper (SOURCE_R1 sample; GRAPH_REVIEW_R4 folded into the aggregates)
    ("table", "entity", "organization", "*"): (11, 11),
    ("table", "entity", "other", "*"): (14, 14),
    ("table", "entity", "service", "*"): (3, 12),
    ("table", "entity", "location", "*"): (2, 5),
    ("table", "entity", "*", "*"): (32 + 49, 50 + 50),
    ("table", "relationship", "located_in", "*"): (10, 10),
    ("table", "relationship", "owned_by", "*"): (7, 7),
    ("table", "relationship", "for_account", "*"): (5, 5),
    ("table", "relationship", "owns", "*"): (4, 6),
    ("table", "relationship", "uses", "*"): (0, 4),
    ("table", "relationship", "*", "*"): (26 + 26, 32 + 26),
}


def enabled() -> bool:
    return (os.getenv("CG_PRECISION_GATE") or "off").strip().lower() not in (
        "0", "off", "false", "no")


def retro_enabled() -> bool:
    """Part 6 of the admission pass (hide what was ALREADY written on a below-bar path) is OPT-IN
    (`CG_PRECISION_RETRO=on`). Measured on a copy of a real 313-document memory it hid 4,401 of
    7,035 live nodes and, with them, most of the table edges that end on those nodes (live edges
    7,668 -> 810; lone-node share 0.49 -> 0.66): existing memories keep what they have until the
    curator or a person reviews it (docs/cg2/SOURCE_R1.md)."""
    return enabled() and (os.getenv("CG_PRECISION_RETRO") or "off").strip().lower() in (
        "1", "on", "true", "yes")


def bar() -> float:
    try:
        v = float(os.getenv("CG_PRECISION_BAR") or DEFAULT_BAR)
        return v if 0.0 < v <= 1.0 else DEFAULT_BAR
    except ValueError:
        return DEFAULT_BAR


def measured(extractor: str, kind: str, what: str, where: str
             ) -> Optional[Tuple[Tuple[str, str, str, str], int, int]]:
    """The most specific stratum with at least MIN_N judgements: (key, right, n), or None."""
    for key in ((extractor, kind, what, where), (extractor, kind, what, "*"),
                (extractor, kind, "*", where), (extractor, kind, "*", "*")):
        got = MEASURED.get(key)
        if got and got[1] >= MIN_N:
            return key, got[0], got[1]
    return None


def verdict(extractor: Optional[str], kind: str, what: str, where: str) -> Dict[str, Any]:
    """{cleared, precision?, n?, path, reason?} for one source of a finding. A path that is not
    the engine's own (a person, an agent, the local model) is outside the gate (cleared)."""
    if not enabled() or extractor not in ENGINE_EXTRACTORS:
        return {"cleared": True, "path": None}
    got = measured(extractor, kind, what, where)
    path = "/".join((extractor, kind, what, where))
    if got is None:
        return {"cleared": False, "path": path, "precision": None, "n": 0,
                "reason": f"no measured precision for {path} — it waits for review"}
    key, right, n = got
    p = right / n
    out = {"cleared": p >= bar(), "path": path, "measured_as": "/".join(key),
           "precision": round(p, 3), "n": n}
    if not out["cleared"]:
        out["reason"] = (f"{_say(extractor, kind, what)} are measured at {p:.0%} right "
                         f"({right} of {n} judged), below the {bar():.0%} bar for writing "
                         "automatically — it waits for review")
    return out


def _say(extractor: str, kind: str, what: str) -> str:
    who = {"gliner2": "the extraction model's", "pattern": "the prose patterns'",
           "table": "the table reader's"}.get(extractor, extractor)
    if kind == "entity":
        return f"{who} {what if what != 'other' else ''} names".replace("  ", " ")
    return f"{who} '{what.replace('_', ' ')}' relations"


def where_of(doc_type: Optional[Dict[str, Any]]) -> str:
    return "wb" if doc_type and doc_type.get("has_tables") else "prose"


def finding_verdict(extractor: Optional[str], kind: str, what: str,
                    doc_types: Iterable[Optional[Dict[str, Any]]]) -> Dict[str, Any]:
    """A finding is cleared when ANY of its evidence documents puts it on a cleared path (a
    table-read name stated again in prose is the table's)."""
    best = None
    for dt in list(doc_types) or [None]:
        v = verdict(extractor, kind, what, where_of(dt))
        if v["cleared"]:
            return v
        best = best or v
    return best or {"cleared": True, "path": None}
