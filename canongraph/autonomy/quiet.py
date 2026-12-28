"""cg83 — no review queue. Answers come from documents and the graph is a map to them, so nothing
waits for a person to work through it. Every pending finding is routed to a quiet state:

  genuine disagreement   stays PENDING and is read on the Conflicts page (conflict, reopened,
                         history, changes_value) — information, never a task
  schema                 untouched (the Schema screen owns it)
  waiting / undone /     untouched (decided by the policy soon, or a person's own earlier call)
  type set to review
  uncertain merge        `possible_same`: SET ASIDE, the two stay apart. It surfaces only in context —
                         in answers (search / map / read / describe tell the agent) and as a "possibly
                         the same as ..." note on the entity with Merge / Keep apart
  low confidence         a finding that passes every evidence gate but has one source is KEPT
                         TENTATIVELY (accepted, trust `tentative`, rule `quiet_tentative`, one
                         undoable activity group); a stray node costs a stray node on a map. A
                         finding whose evidence fails a gate is SET ASIDE (`held_quiet`), findable and
                         restorable, never asked

`CG_NO_QUEUE=off` turns the routing off (the previous behaviour). Both passes record events under
an activity group, so Activity lists them and undoes them exactly. Nothing is deleted.
"""
from __future__ import annotations

import os
from typing import Any, Dict, List, Optional, Tuple

R_POSSIBLE_SAME = "possible_same"
R_HELD = "held_quiet"
TENTATIVE_RULE = "quiet_tentative"

REASONS = {
    R_POSSIBLE_SAME: "the two may be one thing, but the evidence could not settle it — they stay "
                     "apart, and the question shows only where either one is used (set aside, "
                     "restorable)",
    R_HELD: "its evidence does not pass the checks for writing it, so it is not part of the map — "
            "set aside, not deleted; it comes back by itself if another passage states it",
}

# categories (autonomy/needs.py) that are a genuine disagreement: read on the Conflicts page
GENUINE = ("conflict", "reopened", "history", "changes_value")
# untouched: decided soon by the policy, schema, a person's own earlier call or setting
LEAVE = GENUINE + ("schema", "waiting_scorer", "undone", "type_off")
TENTATIVE = ("single_source", "agent_proposal")


def enabled() -> bool:
    v = (os.getenv("CG_NO_QUEUE") or "").strip().lower()
    return v not in ("0", "off", "false", "no")


def classify(S, fold=None) -> Dict[str, Any]:
    """{possible_same: [pid], tentative: [pid], held: [pid], genuine: n, left: n} over the pending
    rows — a pure read of the log and the graph."""
    from .logfold import cached
    from .needs import Needs
    s = S._store()
    fold = fold or cached(s)
    out: Dict[str, Any] = {"possible_same": [], "tentative": [], "held": [], "genuine": 0, "left": 0}
    try:
        rows = s.proposals(status="pending", limit=10 ** 7)
    except Exception:  # noqa: BLE001
        return out
    if not rows:
        return out
    try:
        n = Needs(S)
    except Exception:  # noqa: BLE001
        return out
    for r in rows:
        pid = r.get("proposal_id")
        if not pid or pid in fold.pinned:
            continue
        try:
            got = n.of(r)
        except Exception:  # noqa: BLE001
            got = None
        cat = (got or {}).get("category")
        if not cat:
            continue
        kind = (r.get("change") or {}).get("kind")
        if cat in GENUINE:
            out["genuine"] += 1
        elif cat == "merge_or_alias":
            out["possible_same"].append(pid)
        elif cat in LEAVE:
            out["left"] += 1
        elif kind not in ("entity", "relationship"):
            out["left"] += 1
        elif cat in TENTATIVE:
            out["tentative"].append(pid)
        else:
            out["held"].append(pid)
    return out


def aside_plan(S, fold, status: Dict[str, str]) -> Dict[str, str]:
    """{pid: reason} for `plan_set_aside`: the uncertain merges and the evidence-failing findings.
    A row already set aside under one of these reasons stays so (and so is not restored)."""
    if not enabled():
        return {}
    c = classify(S, fold)
    out = {pid: R_POSSIBLE_SAME for pid in c["possible_same"]}
    out.update({pid: R_HELD for pid in c["held"]})
    for pid, st in status.items():
        if st == "set_aside" and (fold.set_aside.get(pid) or {}).get("reason") in REASONS:
            out.setdefault(pid, fold.set_aside[pid]["reason"])
    return out


def tentative_pass(S) -> Dict[str, Any]:
    """Keep tentatively every pending finding that passes the evidence gates with one source —
    ONE policy append, one activity group (`quiet:<head>`), undoable from the feed."""
    from . import activity as _activity
    from .logfold import cached
    from . import volume as _vol
    s = S._store()
    if not enabled():
        return {"accepted": 0, "skipped": "CG_NO_QUEUE=off"}
    if os.getenv("CG_READ_ONLY") == "1":
        return {"accepted": 0, "skipped": "read-only"}
    plan = classify(S, cached(s))["tentative"]
    if not plan:
        return {"accepted": 0}
    gid = f"quiet:{s.head_event_id()}"
    why = ("one source, quote verified, nothing disagrees — kept tentatively on the map (a wrong "
           "one is a stray node); a second source or a spot-check settles it")
    to_accept = []
    for pid in plan:
        res = {"proposal_id": pid, "deduped": False, "auto_accepted": False,
               "auto_accept_reason": why, "trust": "tentative"}
        block = {"mode": None, "rule": TENTATIVE_RULE, "reason": why, "override": None}
        to_accept.append((res, {"confidence": None}, why, None,
                          {"trust": "tentative", "activity": gid, "policy": block}))
    with _activity.scope(gid):
        S._accept_batch(to_accept, {"auto_accepted": 0})
    n = sum(1 for r, *_ in to_accept if r.get("auto_accepted"))
    return {"accepted": n, "group_id": gid if n else None}


def quiet_pass(S) -> Dict[str, Any]:
    """Both halves in order: keep what can be kept, then set aside the rest."""
    from . import volume as _vol
    rep: Dict[str, Any] = {}
    try:
        rep["tentative"] = tentative_pass(S)
    except Exception as exc:  # noqa: BLE001
        rep["tentative"] = {"error": f"{type(exc).__name__}: {exc}"}
    try:
        rep["set_aside"] = _vol.set_aside_pass(S)
    except Exception as exc:  # noqa: BLE001
        rep["set_aside"] = {"error": f"{type(exc).__name__}: {exc}"}
    return rep
