"""What earned autonomy adds to the review queue's reconcile verbs — so an automatic acceptance can
never ENTRENCH itself.

  corroborate  (was "noop"/already known) the finding restates a value the graph holds ONLY on the
               engine's word — every source of it is `auto` and there is one independent source.
               This finding is a second, INDEPENDENT source: it confirms, it is not redundant.
  repeats      (was "noop") the same, but from the SAME source (a copy, a version, the same
               document) — it adds nothing, and it must not read as "known" either.
  history      (was "conflict") the two values of a single-valued property are time-scoped and
               ordered: "CFO in Q2 2026", then "COO since July 2026". Suggested as a history,
               never applied as a winner.
  conflict     unchanged — but when the value it disputes is `auto`, the row says `reopens` (the
               automatic acceptance(s) it puts back in front of a person) and the auto value shows
               as contested in describe_entity until someone decides.

Annotation only, like the rest of reconcile: nothing is hidden, suppressed or decided here.
"""
from __future__ import annotations

from typing import Any, Dict, Optional

from . import trust as _trust

CORROBORATE = "corroborate"
REPEATS = "repeats"
HISTORY = "history"


def adjust(ctx, row: Dict, change: Dict, verdict: Dict) -> Dict:
    from .. import reconcile as _rec
    verb = verdict.get("verb")
    pid = row.get("proposal_id")
    if verb == _rec.CONFLICT and pid in ctx.fold.proposals:
        f = ctx.features(pid)
        out = dict(verdict)
        hist = {k: c for k, c in (f.get("conflicts") or {}).items() if c.get("history")}
        reo = sorted({x for c in (f.get("conflicts") or {}).values() for x in
                      (c.get("reopens") or [])})
        held = {k: c["held"] for k, c in (f.get("conflicts") or {}).items() if c.get("held")}
        if held:
            # CG 2.7: the dates order the two values, but the recency rule holds the pair for a
            # person (docdates/recency.py) — say why
            out["held"] = held
        if reo:
            out["reopens"] = reo
            out["reason"] = verdict.get("reason", "") + (
                " — the value it disputes was accepted automatically, so this re-opens it")
        if hist and not f.get("conflict"):
            out["verb"] = HISTORY
            out["history"] = {k: {"previous": c["known"] if c["history"] == "known_then_incoming"
                                  else c["incoming"],
                                  "current": c["incoming"] if c["history"] ==
                                  "known_then_incoming" else c["known"],
                                  "known_scope": c.get("known_scope"),
                                  "incoming_scope": c.get("incoming_scope")}
                              for k, c in hist.items()}
            if all(c.get("history_basis") == "newer_source" for c in hist.values()):
                out["basis"] = "newer_source"
                out["reason"] = ("one document is dated well after the other — the newer "
                                 "source's value is current, the older kept as history (" +
                                 ", ".join(sorted(hist)) + ")")
            else:
                out["reason"] = ("the two values are dated and do not overlap — a history "
                                 "(" + ", ".join(sorted(hist)) + "), suggested rather than applied")
        return out
    if verb == _rec.NOOP and pid in ctx.fold.proposals:
        f = ctx.features(pid)
        if f.get("ends_existing"):
            ends = sorted(k for k, c in (f.get("conflicts") or {}).items() if c.get("ends"))
            return {**verdict, "verb": _rec.CONFLICT, "ends": ends,
                    "reason": ("states a value the graph holds as current as OVER (former / "
                               "until): " + ", ".join(ends) + " — a person decides")}
        known = ctx.existing_entity(change)
        if known is None:
            return verdict
        eid = known["entity_id"]
        srcs = list(ctx.trust.entities.get(eid, []))
        for k, v in (change.get("properties") or {}).items():
            if k != "name":
                srcs += ctx.trust.value_sources(eid, k, v)
        if not srcs or eid in ctx.trust.verified_entities:
            return verdict
        if any(s["trust"] not in _trust.UNREVIEWED for s in srcs):
            return verdict                 # a person or an agent stands behind it: known
        if _trust.independent_sources(ctx.s, srcs) >= 2:
            return verdict                 # already independently corroborated: known
        mine = [e for e in (ctx.fold.proposals[pid].get("evidence") or [])
                if isinstance(e, dict)]
        both = ctx.sources.independent_count(
            [e for s in srcs for e in (s.get("evidence") or [])] + mine)["independent"]
        if both >= 2:
            return {**verdict, "verb": CORROBORATE,
                    "reason": ("matches a fact the engine accepted on one source — this finding "
                               "is a second, independent source for it")}
        return {**verdict, "verb": REPEATS,
                "reason": ("repeats a fact the engine accepted on one source, from the same source "
                           "— not an independent confirmation")}
    return verdict


def contested(ctx, entity_id: Optional[str] = None) -> Dict[str, Dict[str, list]]:
    """{entity_id: {prop: [pending proposal ids disputing the current value]}} — every pending
    entity finding, whoever proposed it. Dated, ordered disagreements are histories, not disputes
    (see `suggested_history`). `entity_id` (cg31): only that entity's — the same entries, without
    evaluating every other pending finding (a dossier needs one entity)."""
    return {eid: d["contested"] for eid, d in _disputes(ctx, entity_id).items()
            if d["contested"]}


def suggested_history(ctx, entity_id: Optional[str] = None) -> Dict[str, Dict[str, list]]:
    """{entity_id: {prop: [{value, time_scope, proposal_id, order}]}} — pending findings that
    would extend a single-valued property's HISTORY rather than contradict it."""
    return {eid: d["history"] for eid, d in _disputes(ctx, entity_id).items() if d["history"]}


def _disputes(ctx, entity_id: Optional[str] = None) -> Dict[str, Dict[str, Dict[str, list]]]:
    """Every pending entity finding's disagreement, by the entity it is about. With `entity_id`
    only the findings whose entity IS that one are evaluated: an entry depends only on its own
    finding, and the entity is resolved first (cheap, cached) instead of after the features."""
    attr = "_disputes" if entity_id is None else f"_disputes:{entity_id}"
    hit = getattr(ctx, "_disputes", None)
    if hit is not None:
        return hit if entity_id is None else {k: v for k, v in hit.items() if k == entity_id}
    hit = getattr(ctx, attr, None)
    if hit is not None:
        return hit
    out: Dict[str, Dict[str, Dict[str, list]]] = {}
    for pid, p in ctx.fold.proposals.items():
        if (ctx.fold.resolutions.get(pid) or {}).get("status") in ("accepted", "rejected"):
            continue
        if (p.get("change") or {}).get("kind") != "entity":
            continue
        if entity_id is not None:
            known = ctx.existing_entity(p.get("change") or {})
            if not known or known["entity_id"] != entity_id:
                continue
        f = ctx.features(pid)
        if not f.get("conflicts"):
            continue
        known = ctx.existing_entity(p.get("change") or {})
        if not known:
            continue
        row = out.setdefault(known["entity_id"], {"contested": {}, "history": {}})
        sv = ctx.sv.get((p.get("change") or {}).get("entity_type"), set())
        for k, c in f["conflicts"].items():
            if c.get("history"):
                row["history"].setdefault(k, []).append(
                    {"value": c["incoming"], "time_scope": c.get("incoming_scope"),
                     "proposal_id": pid, "order": c["history"],
                     "known_scope": c.get("known_scope")})
            elif k in sv or c.get("reopens"):
                row["contested"].setdefault(k, []).append(pid)
    setattr(ctx, attr, out)
    return out
