"""Why a pending proposal is in front of a PERSON — the policy's own reason, per row, so the review
surface stops inferring it (2.1 gap 4).

`needs_you(ctx, row) -> {category, reason}`, categories in the order a person should see them:

  conflict          disagrees with a value a person or an agent stands behind
  reopened          disagrees with a value only the ENGINE vouched for (auto / tentative) — that
                    value is back with you too
  history           dated values that suggest a change over time (record it, or apply it)
  merge_or_alias    an identity decision — always yours
  schema            a change to the memory's shape — always yours
  changes_value     would replace a value the graph holds (a non-single-valued property)
  vetoed            the local model (or the L2 verifier) reads the quote as not stating it
  coref_unverified  the quote says "she" / "the company"; a rule resolved it, unmeasured
  undone            its automatic acceptance was undone — the engine will not decide it again
  endpoint_pending  an edge whose endpoint is not in the graph yet
  shape             breaks the topology's declared shape (domain / range, cardinality, a required
                    property, a value type) — the curator's to read first (Graph 2.0 G3)
  below_gate        no verified quote, ambiguous type, a common noun, or endpoints far apart
  waiting_scorer    waiting for the local model's check (it will be decided without you)
  type_off          its type is set to always review
  single_source     passes every gate, one source, and the tentative tier is off (no model to
                    veto) — a second source, a spot-check or turning tentative on would settle it
  model_finding     proposed by the local model's filling pass (never written unseen)
  agent_proposal    proposed by an agent, below the memory's D9 confidence bar
Every category carries the policy's own sentence in `reason`.
"""
from __future__ import annotations

from typing import Any, Dict, Optional

from . import policy
from .features import extractor_of

ORDER = ("conflict", "reopened", "history", "merge_or_alias", "schema", "changes_value",
         "vetoed", "coref_unverified", "undone", "endpoint_pending", "shape", "below_gate",
         "waiting_scorer", "type_off", "single_source", "model_finding", "agent_proposal")


class Needs:
    def __init__(self, S, ctx=None):
        from .engine import stat_rows, tentative_mode
        from .features import Context
        self.S = S
        self.ctx = ctx or Context(S)
        self.modes = policy.modes(self.ctx.fold.policy_events)
        self.stats = stat_rows(S, self.ctx.fold)
        self.tmode = tentative_mode(S, self.ctx.fold)

    def of(self, row: Dict[str, Any]) -> Optional[Dict[str, str]]:
        if (row.get("status") or "pending") != "pending":
            return None
        change = row.get("change") or {}
        kind = change.get("kind")
        if kind in ("merge", "alias") or row.get("origin") == "duplicate":
            return _n("merge_or_alias", "merging or aliasing identities is always a person's call")
        if kind in ("extend", "schema_change") or row.get("origin") in ("drift",
                                                                       "topology_induction"):
            return _n("schema", "a change to the memory's shape is always a person's call")
        pid = row.get("proposal_id")
        p = self.ctx.fold.proposals.get(pid)
        if p is None or kind not in ("entity", "relationship"):
            return _n("below_gate", "not a finding the policy can weigh")
        f = self.ctx.features(pid)
        conflicts = f.get("conflicts") or {}
        reopens = any(c.get("reopens") for c in conflicts.values())
        if f.get("conflict"):
            if reopens:
                return _n("reopened", "disagrees with a value that was added automatically — that "
                                      "value is back with you until you decide")
            return _n("conflict", "disagrees with a value the memory holds — a disagreement is "
                                  "a person's call")
        if f.get("history"):
            return _n("history", "dated values suggest a change over time — record it as history "
                                 "or apply it; never picked for you")
        if f.get("changes_existing"):
            if reopens:
                return _n("reopened", "would replace a value only the engine vouched for — that "
                                      "value is back with you until you decide")
            return _n("changes_value", "would replace a value the graph already holds")
        if f.get("shape"):
            return _n("shape", f["shape"])
        if f.get("verifier_veto"):
            return _n("vetoed", policy.gates_pass(f)[1])
        ext = extractor_of(p)
        if ext == "model":
            return _n("model_finding", "proposed by the local model's filling pass — its findings "
                                       "are never written unseen")
        if ext == "agent":
            return _n("agent_proposal", "proposed by an agent without a confidence at or above "
                                        "this memory's bar")
        if f.get("undone"):
            return _n("undone", "its automatic acceptance was undone — it stays with a person")
        if f.get("scorer_veto"):
            return _n("vetoed", policy.gates_pass(f)[1])
        if f.get("coref"):
            return _n("coref_unverified", policy.gates_pass(f)[1])
        if kind == "relationship" and not f.get("far") and f.get("verified_quote") and \
                not f.get("ends_exist"):
            return _n("endpoint_pending", "an endpoint is not in the graph yet — accept it first")
        ok, why = policy.gates_pass(f)
        if not ok:
            if f.get("awaiting_scorer"):
                return _n("waiting_scorer", why)
            return _n("below_gate", why)
        st = policy.state_for(f["stratum"], self.modes, self.stats)
        if st.get("effective") == policy.OFF:
            return _n("type_off", f"{st['kind']} {st['type']!r} is set to always review")
        v = policy.decide(f, st)
        if v.get("auto"):
            return _n("waiting_scorer", "the policy will accept this on its next pass")
        return _n("single_source", v["reason"] + (
            "" if self.tmode.get("enabled") else f"; tentative writes are off ({self.tmode['reason']})"))


def _n(category: str, reason: str) -> Dict[str, str]:
    return {"category": category, "reason": reason, "rank": ORDER.index(category)}


SET_ASIDE_REASONS = {
    "one_off": "mentioned once, connected to nothing and carrying no value — set aside, not "
               "deleted; it comes back by itself if another passage, an edge or a value appears",
    "endpoint_never_filed": "one of its two ends was never filed as a node (a role, a label, a "
                            "one-off mention), so it cannot land — set aside, not deleted",
    "schema_automatic": "a change to the memory's shape the engine suggested by itself — the "
                        "schema grows automatically, so it is not a question for you (set aside, "
                        "restorable)",
    "table_figure": "a table row's figures differ from another table's, and only the engine "
                    "vouched for either — the tables keep both values, cited by cell; a series "
                    "of figures is not a question for you (set aside, restorable)",
    "not_a_name": "a project or contract written as a generic phrase ('cloud migration'), not "
                  "a named one — set aside, not deleted",
    "not_stated": "its quote does not clearly state it (the words between the names, a reference "
                  "like 'she' or 'the company', or the local model's doubt) — set aside, not "
                  "deleted; it comes back by itself when another document states it",
    "mention_level": "it can only ever be a mention (its type or relation is not part of the "
                     "graph's spine) and its evidence does not pass the checks for writing it — "
                     "set aside, not deleted; it comes back by itself if that changes",
}
try:  # cg83: the quiet states (no review queue)
    from .quiet import REASONS as _QUIET_REASONS
    SET_ASIDE_REASONS.update(_QUIET_REASONS)
except Exception:  # noqa: BLE001 - never breaks the read
    pass
try:  # cg80: the "same thing?" questions the self-resolve pass answered (canongraph/selfresolve)
    from ..selfresolve import SET_ASIDE_REASONS as _SR_REASONS
    SET_ASIDE_REASONS.update(_SR_REASONS)
except Exception:  # noqa: BLE001 - never breaks the read
    pass


def annotate(S, rows) -> None:
    """Attach `needs_you` to every pending row, in place. Never fails the read. cg32: a SET-ASIDE
    row carries `set_aside` {reason, code, at} (why the policy took it out of Needs you), and a
    pending row an agent reviewed carries `agent_review` {decision, reason, held, actor} — what
    the agent recommends and why it was left for a person."""
    rows = rows or []
    pending = [r for r in rows if (r.get("status") or "pending") == "pending"]
    aside = [r for r in rows if r.get("status") == "set_aside"]
    if not pending and not aside:
        return
    try:
        from .features import Context
        ctx = Context.shared(S, allow_own_stale=True)
    except Exception:  # noqa: BLE001
        return
    for r in aside:
        m = ctx.fold.set_aside.get(r.get("proposal_id")) or {}
        code = m.get("reason") or "one_off"
        r["set_aside"] = {"code": code, "reason": SET_ASIDE_REASONS.get(code, code),
                          "at": m.get("at"), "by": m.get("actor")}
        if m.get("detail"):
            r["set_aside"]["detail"] = m["detail"]
    for r in pending:
        ar = ctx.fold.agent_reviews.get(r.get("proposal_id"))
        if ar and not ar.get("applied"):
            r["agent_review"] = {k: ar.get(k) for k in ("decision", "reason", "held", "actor",
                                                          "ts", "confidence")}
    if not pending:
        return
    try:
        n = Needs(S, ctx=ctx)
    except Exception:  # noqa: BLE001
        return
    for r in pending:
        try:
            got = n.of(r)
        except Exception:  # noqa: BLE001
            got = None
        if got:
            r["needs_you"] = got
