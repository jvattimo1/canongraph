"""Spot-checks: the ONLY calibration data earned autonomy trusts.

THE ENGINE PICKS THE SAMPLE. The population is the recent findings that `on` mode WOULD accept
(`policy.on_eligible`) — pending or already auto-accepted — so the precision that promotes a type
is measured on exactly what promotion would let through. The order is fixed by a hash of each
proposal id (no correctness signal can leak into it), stratified: types with the fewest answers
first, and within a type, round-robin across source documents so one long document cannot fill a
type's sample. The same request returns the same cards until they are answered, so skipping a hard
card by asking again does not reshuffle the sample; `unsure` is recorded and excluded from the
precision, never silently dropped. An answer is accepted only for a card the engine is currently
serving (`SERVE_WINDOW`) — the user can answer, never choose.

WHAT AN ANSWER DOES, besides being counted: it is also a person's judgement of that finding. A
pending finding answered `right` is accepted (trust `confirmed`); `wrong` rejects it. An
auto-accepted finding answered `right` becomes `confirmed`; answered `wrong`, its acceptance is
undone (fact and decision purged, as activity undo does) and the proposal rejected. Then the
type's statistics are re-folded and any promotion/demotion is appended as an event.

Bulk accepts and bulk rejects never reach this module.
"""
from __future__ import annotations

import hashlib
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional, Tuple

from . import engine, policy
from .. import deferred as _deferred
from ..events_view import lean_events
from .features import Context
from .scoring import claim_sentence
from .trust import resolution_trust

VERDICTS = ("right", "wrong", "unsure")
CALIBRATING, TENTATIVE_BUCKET = "calibrating", "tentative"
RECENT_WINDOW = 500
SERVE_WINDOW = 50
_CONTEXT = 220


def _rank(pid: str) -> str:
    return hashlib.sha256(f"canongraph-spotcheck|{pid}".encode()).hexdigest()


def population(ctx: Context) -> Dict[Tuple[str, str], List[Dict[str, Any]]]:
    """{stratum: [features]} of unanswered, on-eligible findings (most recent RECENT_WINDOW)."""
    from .features import extractor_of
    rows = []
    for pid, p in ctx.fold.proposals.items():
        if pid in ctx.fold.spotchecks or extractor_of(p) not in (
                ("gliner2",) + policy.CALIBRATED_EXTRACTORS):
            continue
        res = ctx.fold.resolutions.get(pid) or {}
        # cg32: an AGENT's decision (autonomy/agent_review.py) is not a person's — the finding
        # stays in the sample, so the agent's rejections cannot bias the extractor's precision
        by_agent = (res.get("review") or {}).get("by") == "agent"
        if res.get("status") == "rejected" and not by_agent:
            continue
        if res.get("status") == "accepted" and not res.get("auto_accepted") and not by_agent:
            continue                       # a person already decided it
        rows.append(pid)
    rows.sort(key=lambda x: ctx.fold.proposals[x]["event_id"])
    out: Dict[Tuple[str, str], List[Dict[str, Any]]] = {}
    for pid in rows[-RECENT_WINDOW:]:
        f = ctx.features(pid)
        # An ACCEPTED finding's own values are in the graph now, so "changes an existing value"
        # cannot be read off it; its eligibility is judged on everything else.
        if (ctx.fold.resolutions.get(pid) or {}).get("status") in ("accepted", "rejected"):
            f = {**f, "changes_existing": False, "conflict": False, "history": False,
                 "ends_exist": True}
        if policy.on_eligible(f):
            out.setdefault(tuple(f["stratum"]) + (CALIBRATING,), []).append(
                {**f, "_bucket": CALIBRATING})
        elif resolution_trust(ctx.fold, pid) == "tentative":
            # Round 3: a TENTATIVE fact below the `on` threshold is in the graph unguaranteed, so
            # it must be reachable by a check too — in its OWN stratum, and its answer does not
            # calibrate (it is not the population `on` would accept; counting it would bias the
            # precision that promotes a type). The answer still settles the fact.
            out.setdefault(tuple(f["stratum"]) + (TENTATIVE_BUCKET,), []).append(
                {**f, "_bucket": TENTATIVE_BUCKET})
    return out


def next_cards(S, n: int = 5, ctx: Optional[Context] = None) -> List[Dict[str, Any]]:
    ctx = ctx or Context(S)
    pop = population(ctx)
    # answers so far per (kind, type, bucket): the least-checked strata go first
    answered: Dict[Tuple, int] = {}
    for ev in ctx.fold.spotcheck_events:
        b = CALIBRATING if ev.get("calibrates", True) else TENTATIVE_BUCKET
        k = policy._ev_key(ev) + (b,)
        answered[k] = answered.get(k, 0) + 1
    queues = {}
    for key, fs in pop.items():
        by_doc: Dict[str, List[Dict]] = {}
        for f in sorted(fs, key=lambda f: _rank(f["proposal_id"])):
            by_doc.setdefault((f.get("doc_ids") or [""])[0], []).append(f)
        docs = sorted(by_doc, key=lambda d: _rank(d))
        seq = []
        while any(by_doc[d] for d in docs):
            for d in docs:
                if by_doc[d]:
                    seq.append(by_doc[d].pop(0))
        queues[key] = seq
    strata = sorted(queues, key=lambda k: (answered.get(k, 0), k))
    picked: List[Dict] = []
    while len(picked) < n and any(queues[k] for k in strata):
        for k in strata:
            if queues[k] and len(picked) < n:
                picked.append(queues[k].pop(0))
    return [{**card(ctx, f), "calibrates": f["_bucket"] == CALIBRATING} for f in picked]


def card(ctx: Context, f: Dict[str, Any]) -> Dict[str, Any]:
    p = ctx.fold.proposals[f["proposal_id"]]
    change = p.get("change") or {}
    ev = [e for e in (p.get("evidence") or []) if isinstance(e, dict)]
    best = max(ev, key=lambda e: len(ctx.quote(e)), default={})
    text = (ctx.sources.docs.get(best.get("doc_id")) or {}).get("text") or ""
    # The quote is the SENTENCE, and the context is what surrounds THAT sentence — so
    # context_before + quote + context_after is contiguous document text with no overlap (gap 5:
    # the context used to be taken around the extracted span, repeating half the quote).
    bounds = ctx.sentence_bounds(best) if best else None
    a, b = bounds if bounds else (best.get("char_start"), best.get("char_end"))
    quote = text[a:b] if bounds else ctx.quote(best)
    res = ctx.fold.resolutions.get(f["proposal_id"]) or {}
    status = ((resolution_trust(ctx.fold, f["proposal_id"]) or "auto")
              if res.get("status") == "accepted" else
              "agent_rejected" if res.get("status") == "rejected" else "pending")
    return {"id": f"sc:{f['proposal_id']}", "proposal_id": f["proposal_id"],
            "kind": f["stratum"][0], "type": f["stratum"][1], "stratum": list(f["stratum"]),
            "claim": claim_sentence(change),
            "change": change, "quote": quote,
            "context_before": text[max(0, a - _CONTEXT):a] if isinstance(a, int) else "",
            "context_after": text[b:b + _CONTEXT] if isinstance(b, int) else "",
            "doc_id": best.get("doc_id"),
            # pending, the trust the engine (or an agent) gave it, or an agent's rejection
            "status": status, "score": f.get("score"), "extractor": f.get("extractor"),
            "question": "Does the quote say this?"}


def answer(S, card_id: str, verdict: str, actor: str) -> Dict[str, Any]:
    if verdict not in VERDICTS:
        raise ValueError(f"verdict must be one of {VERDICTS}")
    pid = card_id[3:] if isinstance(card_id, str) and card_id.startswith("sc:") else card_id
    ctx = Context(S)
    if pid in ctx.fold.spotchecks:
        return {"recorded": False, "already_answered": True, "proposal_id": pid,
                "verdict": ctx.fold.spotchecks[pid].get("verdict")}
    serving = {c["proposal_id"]: c for c in next_cards(S, SERVE_WINDOW, ctx)}
    if pid not in serving:
        raise ValueError("that card is not one the engine is serving — spot-checks answer the "
                         "engine's sample, they cannot choose it")
    c = serving[pid]
    engine.append_log_only(S, [{"kind": "spotcheck_answered", "actor": actor, "payload": {
        "proposal_id": pid, "verdict": verdict, "kind": c["kind"], "type": c["type"],
        # cg32: a table finding's answer calibrates the table stratum, not GLiNER2's
        **({"extractor": c["extractor"]} if c.get("extractor") in policy.CALIBRATED_EXTRACTORS
           else {}),
        "answered_by": actor, "answered_at": datetime.now(timezone.utc).isoformat(),
        "was": c["status"], "doc_id": c.get("doc_id"),
        # Round 3: whether this answer measures the population `on` would accept (and so feeds
        # the type's precision), or only settles a below-threshold tentative fact.
        "calibrates": bool(c.get("calibrates", True))}}])
    effect = None
    if verdict == "right" and c["status"] == "pending":
        S.accept_proposal(pid, actor=actor)
        effect = "accepted"
    elif verdict == "wrong" and c["status"] == "pending":
        S.reject_proposal(pid, reason="spot-check: wrong", actor=actor)
        effect = "rejected"
    elif verdict == "right" and c["status"] == "agent_rejected":
        # cg32: the agent rejected a finding a person now says is right
        from .agent_review import _reopen_rejection
        _reopen_rejection(S, pid, actor)
        S.accept_proposal(pid, actor=actor)
        effect = "reopened_and_accepted"
    elif verdict == "wrong" and c["status"] == "agent_rejected":
        effect = "rejection_confirmed"
    elif verdict == "right":
        effect = "confirmed"
    elif verdict == "wrong":
        _undo_one(S, pid, actor)
        S.reject_proposal(pid, reason="spot-check: wrong (auto-acceptance undone)", actor=actor)
        effect = "undone_and_rejected"
    changed = engine.apply_transitions(S)
    swept = engine.sweep(S) if any(t["cause"] == "promotion" for t in changed) else None
    from .logfold import cached
    f = cached(S._store())
    st = policy.state_for(tuple(c.get("stratum") or (c["kind"], c["type"])),
                          policy.modes(f.policy_events),
                          engine.stat_rows(S, f))
    return {"recorded": True, "proposal_id": pid, "verdict": verdict, "effect": effect,
            "policy": st, "transitions": changed,
            "swept": {k: swept[k] for k in ("evaluated", "auto_accepted")} if swept else None}


def _undo_one(S, pid: str, actor: str) -> None:
    from .logfold import fold as _fold
    s = S._store()
    with _deferred.section(S, s):
        f = _fold(lean_events(s))
        res = f.resolutions.get(pid)
        fact = f.fact_for.get(pid)
        ids = [x for x in ((fact or {}).get("event_id"), (res or {}).get("event_id")) if x]
        if not ids:
            return
        s.purge_events(ids, "activity_undone", {
            "group_id": f"spotcheck:{pid}", "proposal_ids": [pid], "actor": actor,
            "at": datetime.now(timezone.utc).isoformat(), "event_count": len(ids)})
    _deferred.rebuild_or_defer(S, "spotcheck", proposals=[pid])
