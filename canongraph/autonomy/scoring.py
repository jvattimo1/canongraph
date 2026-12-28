"""The local model's check of a finding: "does this quote state this claim?" — A yes / B no /
C unclear — scored in one forward pass (`llm.score`) and recorded as a `finding_scored` event.

Runs in the MODEL'S lane, never on the extraction path: the graph never waits on the model.
VETO AFTER (2.1): the fast lane writes gate-passing findings as TENTATIVE at once; this check then
runs first thing in the model lane (before the slow filling pass), and a TENTATIVE fact the model
reads as more likely NOT stated (p(no) >= 0.5) is demoted out of the graph back to Needs you
(`engine.apply_vetoes`, one undoable activity entry). `auto` still waits for the check: it is
granted only after it. The score only ever vetoes; it never accepts anything.
"""
from __future__ import annotations

from datetime import datetime, timezone
from typing import Any, Dict, List, Optional

from .. import llm

LABELS = {"A": "yes", "B": "no", "C": "unclear"}
TASK = "claim_supported"
_QUOTE_CAP = 700


def claim_sentence(change: Dict, topo=None) -> str:
    """The finding as one plain claim a reader (or the model) can check against a quote."""
    kind = change.get("kind")
    if kind == "entity":
        props = change.get("properties") or {}
        name = change.get("entity_key") or props.get("name") or ""
        et = change.get("entity_type") or "thing"
        desc = ""
        for e in getattr(topo, "entities", []) or []:
            if e.key == et and getattr(e, "description", None):
                desc = f" ({' '.join(str(e.description).split())})"
        noun = et.replace("_", " ")
        parts = [f"{name} is {'an' if noun[:1] in 'aeiou' else 'a'} {noun}{desc}."]
        for k, v in props.items():
            if k == "name" or v in (None, ""):
                continue
            parts.append(f"{name}'s {k.replace('_', ' ')} is {v}.")
        return " ".join(parts)
    if kind == "relationship":
        rk = change.get("rel_key") or ""
        desc = ""
        for r in getattr(topo, "relationships", []) or []:
            if r.key == rk and getattr(r, "description", None):
                desc = f" ({' '.join(str(r.description).split())})"
        return f"{change.get('from_key')} {rk.replace('_', ' ')} {change.get('to_key')}{desc}."
    return ""


def prompt_for(change: Dict, quote: str, topo=None) -> str:
    q = " ".join((quote or "").split())[:_QUOTE_CAP]
    return (f"Quote:\n\"{q}\"\n\nClaim: {claim_sentence(change, topo)}\n\n"
            "Does the quote state the claim? Answer with one letter: "
            "A = yes, the quote states it; B = no; C = unclear.")


def score_finding(change: Dict, quote: str, topo=None) -> Optional[Dict[str, Any]]:
    r = llm.score(prompt_for(change, quote, topo), list(LABELS))
    if r is None:
        return None
    return {**r, "probs": {LABELS[k]: v for k, v in r["probs"].items()}}


def score_pending(S, doc_id: Optional[str] = None, limit: int = 200) -> Dict[str, Any]:
    """Score the pending (and auto-accepted, not yet scored) extractor findings — of one document
    when `doc_id` is given — and record each answer as a `finding_scored` event. Returns counts.
    A model that stops answering stops the pass; what was scored so far is kept (each answer is
    its own complete event)."""
    from .features import Context, extractor_of
    if not llm.configured():
        return {"ran": False, "reason": "local model off"}
    ctx = Context(S)
    topo = S._topo()
    events, scored, failed = [], 0, 0
    for pid, p in sorted(ctx.fold.proposals.items(), key=lambda kv: kv[1]["event_id"]):
        if len(events) >= limit:
            break
        if pid in ctx.fold.scored or extractor_of(p) not in ("gliner2", "model"):
            continue
        res = ctx.fold.resolutions.get(pid)
        if res and res.get("status") == "rejected":
            continue
        ev = [e for e in (p.get("evidence") or []) if isinstance(e, dict)]
        if doc_id and doc_id not in {e.get("doc_id") for e in ev}:
            continue
        quote = " … ".join(dict.fromkeys(x for x in (ctx.sentence(e) for e in ev) if x))
        if not quote:
            continue
        r = score_finding(p.get("change") or {}, quote, topo)
        if r is None:
            failed += 1
            break
        scored += 1
        events.append({"kind": "finding_scored", "actor": "conductor", "payload": {
            "proposal_id": pid, "task": TASK, "probs": r["probs"], "mass": r["mass"],
            "missing": r["missing"],
            "model": {"model_id": r["model_id"], "model_sha256": r["model_sha256"],
                      "prompt_sha256": r["prompt_sha256"]},
            "latency_ms": r["latency_ms"], "at": datetime.now(timezone.utc).isoformat()}})
    if events:
        from .engine import append_log_only
        append_log_only(S, events)
    return {"ran": True, "scored": scored, "failed": failed}
