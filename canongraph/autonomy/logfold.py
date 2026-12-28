"""ONE pass over the event log that everything in earned autonomy reads: proposals and their
resolutions (with the fact event each acceptance appended), direct fact writes, verification
markers, spot-check answers, policy transitions, scorer results and undo markers.

PURE AND DETERMINISTIC. `fold(events)` is a function of the events alone — no clock, no model, no
store — so a rebuilt memory folds to exactly the same states. `cached(store)` memoizes it on the
store keyed by the log head and length, which is sound because every change to the log (an append,
or a purge, which appends its own marker) moves one of the two.

PAIRING A FACT WITH ITS DECISION. Every accept path in the server appends the fact event and its
`proposal_resolved` in ONE `append_events` call, fact first (server._resolve_proposal,
server._accept_batch), so the fact is the event immediately before the decision. That adjacency is
what tells "an agent wrote this directly" (trust `agent`) from "this landed because a proposal was
accepted" (trust from the decision). A fact event not adjacent to an acceptance is a direct write.
"""
from __future__ import annotations

import threading
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional, Tuple

FACT_KINDS = ("entity", "relationship")


@dataclass
class Fold:
    proposals: Dict[str, Dict[str, Any]] = field(default_factory=dict)     # pid -> created payload+
    resolutions: Dict[str, Dict[str, Any]] = field(default_factory=dict)   # pid -> LATEST decision
    fact_for: Dict[str, Dict[str, Any]] = field(default_factory=dict)      # pid -> its fact event
    direct_facts: List[Dict[str, Any]] = field(default_factory=list)       # unpaired fact events
    verifications: List[Dict[str, Any]] = field(default_factory=list)
    spotchecks: Dict[str, Dict[str, Any]] = field(default_factory=dict)    # pid -> FIRST answer
    spotcheck_events: List[Dict[str, Any]] = field(default_factory=list)
    policy_events: List[Dict[str, Any]] = field(default_factory=list)
    scored: Dict[str, Dict[str, Any]] = field(default_factory=dict)        # pid -> latest score
    undone: Dict[str, Dict[str, Any]] = field(default_factory=dict)        # pid -> undo marker
    upgrades: Dict[str, Dict[str, Any]] = field(default_factory=dict)      # pid -> latest upgrade
    vetoed: Dict[str, Dict[str, Any]] = field(default_factory=dict)        # pid -> veto marker
    veto_events: List[Dict[str, Any]] = field(default_factory=list)
    settings: Dict[str, Any] = field(default_factory=dict)                 # latest per-memory
    undo_events: List[Dict[str, Any]] = field(default_factory=list)
    # cg32 (autonomy/volume.py): pid -> the marker that set it aside (while it is set aside);
    # pid -> a person's restore (pinned: the policy never sets it aside again)
    set_aside: Dict[str, Dict[str, Any]] = field(default_factory=dict)
    pinned: Dict[str, Dict[str, Any]] = field(default_factory=dict)
    set_aside_events: List[Dict[str, Any]] = field(default_factory=list)
    # cg32 (autonomy/agent_review.py): item id -> the LATEST agent decision; every decision in
    # order; item id -> the FIRST person's audit of it
    agent_reviews: Dict[str, Dict[str, Any]] = field(default_factory=dict)
    agent_review_events: List[Dict[str, Any]] = field(default_factory=list)
    audits: Dict[str, Dict[str, Any]] = field(default_factory=dict)
    audit_events: List[Dict[str, Any]] = field(default_factory=list)
    head: int = 0


def fold(events: List[Dict[str, Any]]) -> Fold:
    f = Fold()
    prev: Optional[Dict[str, Any]] = None
    pending_fact: Optional[Dict[str, Any]] = None
    for ev in events:
        kind = ev.get("kind")
        p = ev.get("payload") or {}
        eid = ev.get("event_id") or 0
        f.head = max(f.head, eid)
        if kind in FACT_KINDS:
            # Held until we see whether the NEXT event is the acceptance that appended it.
            if pending_fact is not None:
                f.direct_facts.append(pending_fact)
            pending_fact = ev
            prev = ev
            continue
        if kind == "proposal_resolved" and p.get("status") == "accepted" and pending_fact is not None \
                and prev is pending_fact:
            f.fact_for[p.get("proposal_id")] = pending_fact
            pending_fact = None
        elif pending_fact is not None:
            f.direct_facts.append(pending_fact)
            pending_fact = None
        prev = ev
        if kind == "proposal_created":
            pid = p.get("proposal_id")
            if pid and pid not in f.proposals:                 # first creation wins (as the row)
                f.proposals[pid] = {**p, "event_id": eid, "ts": ev.get("ts")}
        elif kind == "proposal_resolved":
            pid = p.get("proposal_id")
            if pid:
                f.resolutions[pid] = {**p, "event_id": eid}
                f.set_aside.pop(pid, None)
        elif kind == "proposal_retired":
            pid = p.get("proposal_id")
            f.proposals.pop(pid, None)
            f.resolutions.pop(pid, None)
            f.fact_for.pop(pid, None)
        elif kind == "verification":
            f.verifications.append({**p, "event_id": eid})
        elif kind == "spotcheck_answered":
            f.spotcheck_events.append({**p, "event_id": eid})
            f.spotchecks.setdefault(p.get("proposal_id"), {**p, "event_id": eid})
        elif kind == "autonomy_policy_changed":
            f.policy_events.append({**p, "event_id": eid})
        elif kind == "finding_sighted":
            pid = p.get("proposal_id")
            if pid in f.proposals:
                if p.get("ended"):
                    # CG 2.6: a sighting stating the value as OVER — history, not corroboration
                    f.proposals[pid].setdefault("ended_sightings", []).append(
                        {"evidence": p.get("evidence") or [], "ended": p["ended"],
                         "event_id": eid})
                else:
                    f.proposals[pid].setdefault("sightings", []).extend(p.get("evidence") or [])
        elif kind == "autonomy_setting":
            f.settings.update({k: v for k, v in p.items() if k in (
                "tentative", "set_aside", "known", "agent_review")})
            if "tentative" in p:
                f.settings["tentative_event"] = {**p, "event_id": eid}
        elif kind == "proposal_set_aside":
            f.set_aside_events.append({**p, "event_id": eid, "kind": kind})
            for pid in p.get("proposal_ids") or []:
                if (f.resolutions.get(pid) or {}).get("status") in ("accepted", "rejected"):
                    continue
                f.set_aside[pid] = {"event_id": eid, "actor": p.get("actor"),
                                    "activity": p.get("activity"), "at": p.get("at"),
                                    "reason": (p.get("reasons") or {}).get(pid),
                                    # cg34: the endpoint policy's own sentence (which end, why)
                                    "detail": (p.get("details") or {}).get(pid)}
        elif kind == "proposal_restored":
            f.set_aside_events.append({**p, "event_id": eid, "kind": kind})
            for pid in p.get("proposal_ids") or []:
                f.set_aside.pop(pid, None)
                if p.get("by_person"):
                    f.pinned[pid] = {**p, "event_id": eid}
        elif kind == "agent_reviewed":
            row = {**p, "event_id": eid, "ts": ev.get("ts")}
            f.agent_review_events.append(row)
            f.agent_reviews[p.get("id")] = row
        elif kind == "agent_review_audited":
            row = {**p, "event_id": eid}
            f.audit_events.append(row)
            f.audits.setdefault(p.get("id"), row)
        elif kind == "fact_vetoed":
            f.veto_events.append({**p, "event_id": eid})
            for pid in p.get("proposal_ids") or []:
                f.vetoed[pid] = {**p, "event_id": eid}
        elif kind == "trust_upgraded":
            f.upgrades[p.get("proposal_id")] = {**p, "event_id": eid}
        elif kind == "finding_scored":
            f.scored[p.get("proposal_id")] = {**p, "event_id": eid}
        elif kind == "activity_undone":
            f.undo_events.append({**p, "event_id": eid})
            for pid in p.get("proposal_ids") or []:
                f.undone[pid] = {**p, "event_id": eid}
    if pending_fact is not None:
        f.direct_facts.append(pending_fact)
    return f


_LOCK = threading.Lock()


def _log_signature(store) -> Tuple[int, int]:
    try:
        fast = getattr(store, "log_signature", None)
        if fast is not None:
            return fast()
        rows = store.query("SELECT COALESCE(MAX(event_id), 0) AS h, COUNT(*) AS n FROM event_log")
        return int(rows[0]["h"]), int(rows[0]["n"])
    except Exception:  # noqa: BLE001 - a store without a SQL surface just never caches
        return (-1, -1)


def cached(store) -> Fold:
    """The fold of `store`'s log, recomputed only when the log changed. cg156: ONE fold at a time
    per store (`lastgood.flight`): during an import every caller missed the cache together and each
    refolded the whole log side by side."""
    sig = _log_signature(store)
    with _LOCK:
        hit = getattr(store, "_autonomy_fold", None)
        if hit is not None and hit[0] == sig and sig != (-1, -1):
            return hit[1]
    if sig == (-1, -1):
        return _build(store)
    from .. import lastgood
    return lastgood.flight(store, "logfold", lambda: _build(store))


def _build(store) -> Fold:
    sig = _log_signature(store)
    with _LOCK:
        hit = getattr(store, "_autonomy_fold", None)
        if hit is not None and hit[0] == sig and sig != (-1, -1):
            return hit[1]
    shared = getattr(store, "events_light_shared", None)
    if shared is not None:
        events = shared()           # cg263: read-only; no private copy of 125,000 rows
    else:
        try:
            events = store.read_events(light=True)    # cg43: the fold ignores whole-table payloads
        except TypeError:                             # a store without the light read
            events = store.read_events()
    f = fold(events)
    with _LOCK:
        try:
            store._autonomy_fold = (sig, f)
        except Exception:  # noqa: BLE001 - slotted/foreign store objects just do not cache
            pass
    return f
