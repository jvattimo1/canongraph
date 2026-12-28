"""The sweep: decide every pending extractor finding against the policy, and accept the eligible
ones through the ORDINARY accept path, recorded as trust `auto`.

WHEN IT RUNS. After each spotter pass (the new document may be the second independent source a
waiting finding needed), after the model lane scores findings, and after a spot-check answer
changes a type's mode. Entities first, then relationships — an edge may auto-accept only once both
its endpoints are in the graph, so the graph is re-read between the two phases.

WHY A SWEEP IS NOT A BULK DECISION (D13). Each acceptance is decided for ONE finding by a standing
per-type policy the user never set from document content, and each is recorded with its own
reason, rule, mode and statistics on its own `proposal_resolved`. A document can make a finding
corroborated only by being an independent source — copies and versions are collapsed first.

THE ACCEPT PATH. `server._accept_batch` — one append of every (fact, decision) pair, the same
`validate_change`, NEVER_AUTO_ACCEPT_KINDS re-check and first-decision-wins as a human accept, with
a per-proposal fallback when one fact is refused. Only the decision's `trust`/`policy`/`activity`
fields differ from a D9 acceptance.
"""
from __future__ import annotations

from typing import Any, Dict, Iterable, List, Optional

from . import activity as _activity, policy
from .. import deferred as _deferred
from ..events_view import FullById, lean_events
from .features import Context, extractor_of

# Findings the sweep may accept: the bundled GLiNER2 extractor's, and (CG 2.4) the table mapper's
# (canongraph/tabular/mapper.py — cell-cited findings read from a table row). The local model's
# fill proposals stay never-auto (conductor/fill.py's promise, and its measured ~65% filling
# precision) — but a model finding from an INDEPENDENT document still counts as a corroborating
# source.
#
# THE TABLE MAPPER'S TRUST, DECIDED ONCE HERE: its findings go through the SAME policy as GLiNER2's,
# with one difference that follows from where calibration comes from. A cell is a strong citation
# (the name and every value are in the quoted row), but the ROLE the mapper inferred for a column
# (Owner is a person, Account an organization, the pair is `owned_by`) is a heuristic nobody has
# spot-checked. The prose patterns (canongraph/relpatterns.py, extractor "pattern") are the same
# case: a verified one-sentence quote, a deterministic reading nobody has spot-checked yet. So a
# table or pattern finding that passes every gate is written TENTATIVE (usable, labelled
# unreviewed, half weight in the graph arm, undoable as part of its extraction's activity group),
# upgraded to `auto` only by a second independent source; it is never accepted on a calibrated score
# (`on` mode is earned per GLiNER2's spot-checks, and `policy.decide` keeps it to that extractor),
# and the local model never vetoes it (scoring reads GLiNER2 and model findings only).
EXTRACTORS = ("gliner2", "table", "pattern")
SWEEP_CAP = 2000


def append_log_only(S, events: List[Dict], store=None) -> List[int]:
    """Append events that change no projection (spot-check answers, policy transitions, scores)
    and advance the projection watermark past them, so `/ready` never reports lag for them.
    cg181: with `store` (a background job's), nothing here resolves the open project: the events go
    to `store`, and the projector runs only if the one already built is that store's (a project
    opened later catches its projection up at open)."""
    if not events:
        return []
    s = store if store is not None else S._store()
    with _deferred.section(S, s):
        ids = s.append_events(events)
        s.apply_incremental(floor=S._demote_floor())
        if store is None:
            S._projector().project()
        else:
            p = getattr(S, "_PROJ", None)
            if p is not None and getattr(p, "store", None) is s:
                p.project()
    return ids


def sightings(store, landed) -> List[Dict]:
    """`finding_sighted` events for re-proposals (deduped by their content-addressed id) whose
    evidence cites a document the original proposal does not — so the second document still
    counts as a source. `landed` is `[(change, payload, deduped)]` from `_propose_batch`."""
    from .logfold import cached
    fold = None
    out = []
    for _c, payload, deduped in landed:
        if not deduped:
            continue
        ev = [e for e in (payload.get("evidence") or []) if isinstance(e, dict)
              and e.get("doc_id") and e.get("chunk_id")]
        if not ev:
            continue
        if fold is None:
            fold = cached(store)
        known = fold.proposals.get(payload["proposal_id"]) or {}
        seen = {e.get("doc_id") for e in (known.get("evidence") or []) + (known.get("sightings")
                                                                           or [])}
        new = [e for e in ev if e["doc_id"] not in seen]
        if new:
            sp = {"proposal_id": payload["proposal_id"], "evidence": new}
            # CG 2.6: the same value stated as OVER in the new document ("the former CFO") is
            # not a corroborating source for it being current — the sighting carries which
            # properties it ENDS, and the trust fold keeps it out of the source count.
            ts = ((payload.get("signals") or {}).get("time_scope") or {})
            ended = {k: v for k, v in ts.items() if isinstance(v, dict) and v.get("ended")}
            if ended:
                sp["ended"] = ended
            out.append({"kind": "finding_sighted", "actor": "extractor", "payload": sp})
    return out


EXTRACTOR_ID = "gliner2"


def model_can_veto() -> bool:
    """A local model is configured and its per-document lane (which scores findings) is on."""
    try:
        from ..conductor import jobs as _cj
        return bool(_cj.enabled_for_documents())
    except Exception:  # noqa: BLE001
        return False


def tentative_mode(S, fold=None) -> Dict[str, Any]:
    from .logfold import cached
    fold = fold or cached(S._store())
    return policy.tentative_mode(fold.settings.get("tentative"), model_can_veto())


def set_switch(S, key: str, value: str, actor: str) -> Dict[str, Any]:
    """cg32 — a person's per-memory review-volume switch (`set_aside`, `known`, `agent_review`):
    on / off. Callers gate it (admin). Turning a pass on runs it at once; turning set-aside OFF
    brings every finding the policy set aside back to Needs you (one undoable entry)."""
    from datetime import datetime, timezone
    from . import volume as _vol
    if key not in ("set_aside", "known", "agent_review") or value not in ("on", "off"):
        raise ValueError("switch must be set_aside|known|agent_review and value on|off")
    append_log_only(S, [{"kind": "autonomy_setting", "actor": actor, "payload": {
        key: value, "actor": actor, "at": datetime.now(timezone.utc).isoformat()}}])
    out: Dict[str, Any] = {key: value}
    if key == "set_aside" and value == "off":
        from .logfold import cached
        f = cached(S._store())
        ids = [pid for pid, m in f.set_aside.items() if m.get("actor") == _vol.SET_ASIDE_ACTOR]
        out["restored"] = _vol.restore(S, ids, actor)["restored"] if ids else 0
    elif key == "set_aside":
        out["pass"] = _vol.set_aside_pass(S)
    elif key == "known" and value == "on":
        out["pass"] = _vol.known_pass(S)
    return out


def set_tentative(S, value: str, actor: str) -> Dict[str, Any]:
    """A person's per-memory choice: on / off / auto. Callers gate it (admin). Sweeps at once so
    turning it on takes effect on the findings already waiting."""
    from datetime import datetime, timezone
    if value not in ("on", "off", "auto"):
        raise ValueError("tentative must be 'on', 'off' or 'auto'")
    append_log_only(S, [{"kind": "autonomy_setting", "actor": actor, "payload": {
        "tentative": value, "actor": actor, "at": datetime.now(timezone.utc).isoformat()}}])
    swept = sweep(S)
    return {"tentative": tentative_mode(S), "swept": {k: swept[k] for k in (
        "evaluated", "auto_accepted", "tentative")}}


def stat_rows(S, fold) -> Dict:
    """This memory's spot-check statistics combined with the machine-wide pool (other memories'
    answers for the same extractor — canongraph/autonomy/calibration.py). Syncs this memory's
    answers into the pool first (idempotent). A pool that cannot be read degrades to local only."""
    from . import calibration
    pool = None
    if calibration.pooling_enabled():
        try:
            mid = calibration.memory_identity(S._resolved())
            calibration.sync(mid, [e for e in fold.spotcheck_events
                                   if e.get("calibrates") is not False], EXTRACTOR_ID)
            pool = calibration.pooled(mid, EXTRACTOR_ID)
        except Exception:  # noqa: BLE001 - calibration is advisory to the pool, never fatal
            pool = None
    return policy.stats(fold.spotcheck_events, pool)


def _pending_extractor_findings(ctx: Context, kind: str,
                                only: Optional[Iterable[str]] = None) -> List[str]:
    only = set(only) if only is not None else None
    out = []
    for pid, p in ctx.fold.proposals.items():
        if only is not None and pid not in only:
            continue
        if (ctx.fold.resolutions.get(pid) or {}).get("status") in ("accepted", "rejected"):
            continue
        if (p.get("change") or {}).get("kind") != kind:
            continue
        if extractor_of(p) not in EXTRACTORS:
            continue
        out.append(pid)
    out.sort(key=lambda x: ctx.fold.proposals[x]["event_id"])
    return out[:SWEEP_CAP]


OLDER_HISTORY = "older_history"


def older_history_plan(ctx: Context, pid: str, f: Dict) -> Optional[tuple]:
    """(properties to leave out, {prop: {value, time_scope, order}}) when a pending finding from an
    OLDER source should be recorded as DATED HISTORY by the engine (CG 2.7), else None.

    Only when every disagreement is a history in which the finding is the EARLIER value
    (`features.older_history`: the recency rule, or its quote dates it earlier), it passes every
    other gate (verified quote, a name, no veto …), and it adds nothing new — each other property
    already agrees with the graph. Nothing current moves: the entity fact lands without the
    disputed properties and the decision carries `history_record` (autonomy/history.py's shape),
    so property_history shows the older value, dated. Undone like any engine acceptance (the
    activity feed's exact undo), which sends it back to Review."""
    if not f.get("older_history") or f.get("change_kind") != "entity":
        return None
    ok, _why = policy.gates_pass({**f, "history": False, "changes_existing": False})
    if not ok:
        return None
    p = ctx.fold.proposals.get(pid) or {}
    change = p.get("change") or {}
    known = ctx.existing_entity(change)
    if known is None:
        return None
    from ..contradictions import values_agree
    from .features import _IDENTITY, _is_empty
    conflicts = f.get("conflicts") or {}
    held = known.get("properties") or {}
    for k, val in (change.get("properties") or {}).items():
        if k in _IDENTITY or _is_empty(val) or k in conflicts:
            continue
        if _is_empty(held.get(k)) or not values_agree(held.get(k), val):
            return None                  # it would add or change something: a person's call
    record = {k: {"value": c["incoming"], "time_scope": c.get("incoming_scope"),
                  "order": "earlier", "basis": c.get("history_basis") or "time_scope"}
              for k, c in conflicts.items()}
    return sorted(conflicts), record


def evaluate(S, only: Optional[Iterable[str]] = None, kinds=("entity", "relationship"),
             ctx: Optional[Context] = None) -> List[Dict[str, Any]]:
    """The policy's verdict for each pending extractor finding, WITHOUT accepting anything —
    what the review surface and the evaluation read. `[{proposal_id, features, state, verdict}]`."""
    ctx = ctx or Context(S)
    mode_rows = policy.modes(ctx.fold.policy_events)
    stat_rows_ = stat_rows(S, ctx.fold)
    out = []
    for kind in kinds:
        for pid in _pending_extractor_findings(ctx, kind, only):
            f = ctx.features(pid)
            st = policy.state_for(f["stratum"], mode_rows, stat_rows_)
            out.append({"proposal_id": pid, "features": f, "state": st,
                        "verdict": policy.decide(f, st)})
    return out


def _policy_block(v: Dict, f: Dict, st: Dict, rule: Optional[str] = None) -> Dict:
    return {"mode": v.get("mode"), "rule": rule or v.get("rule"), "reason": v.get("reason"),
            "override": v.get("override"), "stratum": list(f.get("stratum") or ()),
            "min_independent": f.get("min_independent"), "score": f.get("score"),
            "policy_score": f.get("policy_score"),
            "precision_lower": round(st.get("lower") or 0.0, 4), "spotchecks": st.get("n", 0)}


def sweep(S, only: Optional[Iterable[str]] = None, upgrade_after: bool = True) -> Dict[str, Any]:
    """Decide and write. Per pending GLiNER2 finding: `auto` when the policy accepts it,
    `tentative` when it only passes the gates (round 2), otherwise it stays in the queue. Then
    every TENTATIVE fact the policy would now accept is upgraded to `auto` (a `trust_upgraded`
    event). Returns `{evaluated, auto_accepted, tentative, upgraded, by_rule, results}`."""
    report = {"evaluated": 0, "auto_accepted": 0, "tentative": 0, "upgraded": 0, "by_rule": {},
              "results": [], "transitions": [], "history_recorded": 0}
    if not policy.enabled():
        return report
    # Another memory's answers may have moved the pooled prior since this memory last looked:
    # promotions/demotions are re-evaluated first (each an event carrying the pool in force).
    try:
        report["transitions"] = apply_transitions(S)
    except Exception:  # noqa: BLE001
        pass
    only = list(only) if only is not None else None
    tmode = tentative_mode(S)
    report["tentative_mode"] = tmode
    for kind in ("entity", "relationship"):
        rows = evaluate(S, only, kinds=(kind,))
        report["evaluated"] += len(rows)
        to_accept = []
        hist_ctx = None
        for r in rows:
            v, f, st = r["verdict"], r["features"], r["state"]
            hist_plan = None
            if v["auto"]:
                trust, rule, threshold = "auto", v["rule"], (
                    policy.on_threshold() if v["rule"] == "calibrated" else None)
                why = v["reason"]
            else:
                t = policy.tentative(f, st, tmode)
                if t["tentative"]:
                    trust, rule, threshold, why = "tentative", "tentative", None, t["reason"]
                else:
                    if hist_ctx is None:
                        hist_ctx = Context(S)
                    hist_plan = older_history_plan(hist_ctx, r["proposal_id"], f)
                    if hist_plan is None:
                        continue
                    trust, rule, threshold = "auto", OLDER_HISTORY, None
                    why = ("an older source's value — recorded as dated history (" +
                           ", ".join(sorted(hist_plan[1])) + "); the current value is unchanged")
            res = {"proposal_id": r["proposal_id"], "deduped": False, "auto_accepted": False,
                   "auto_accept_reason": why, "trust": trust}
            payload = {"confidence": _conf(f.get("policy_score"))}
            block = _policy_block({**v, "reason": why}, f, st, rule)
            if f.get("newer_source_wins") and not hist_plan:
                block["newer_source"] = True          # it replaced an older source's value
            extra = {"trust": trust, "activity": _activity.current(), "policy": block}
            if hist_plan:
                extra.update(drop_properties=hist_plan[0], history_record=hist_plan[1])
                res["history_recorded"] = sorted(hist_plan[1])
            to_accept.append((res, payload, why, threshold, extra))
            report["results"].append(res)
        if to_accept:
            out = {"auto_accepted": 0}
            S._accept_batch(to_accept, out)
            for (res, _p, _w, _t, extra) in to_accept:
                if res.get("auto_accepted"):
                    key = "tentative" if extra["trust"] == "tentative" else "auto_accepted"
                    if extra.get("history_record"):
                        key = "history_recorded"
                    report[key] += 1
                    rule = extra["policy"]["rule"]
                    report["by_rule"][rule] = report["by_rule"].get(rule, 0) + 1
    report["upgraded"] = upgrade(S) if upgrade_after else 0
    return report


def sweep_all(S, only: Optional[Iterable[str]] = None) -> Dict[str, Any]:
    """`sweep` over EVERY pending extractor finding, not only the oldest `SWEEP_CAP` of each kind.

    One document can file more than a sweep decides (a table of a thousand rows files thousands),
    and a plain sweep, oldest first, would leave the newest waiting behind the cap — or behind
    older findings that stay pending forever. So the pending findings are taken in batches of
    `SWEEP_CAP`: every entity batch first, then every relationship batch (an edge is decided once
    its endpoints can be in the graph). Each batch is an ordinary `sweep` — same policy, same
    events — and the reports are summed. With no more than `SWEEP_CAP` of each kind pending this
    is exactly one `sweep`."""
    ctx = Context(S)
    only_set = set(only) if only is not None else None
    todo = {}
    for kind in ("entity", "relationship"):
        pids = [pid for pid, p in ctx.fold.proposals.items()
                if (only_set is None or pid in only_set)
                and (ctx.fold.resolutions.get(pid) or {}).get("status") not in ("accepted",
                                                                                 "rejected")
                and (p.get("change") or {}).get("kind") == kind
                and extractor_of(p) in EXTRACTORS]
        pids.sort(key=lambda x: ctx.fold.proposals[x]["event_id"])
        todo[kind] = pids
    if all(len(v) <= SWEEP_CAP for v in todo.values()):
        return sweep(S, only)
    total: Dict[str, Any] = {"evaluated": 0, "auto_accepted": 0, "tentative": 0, "upgraded": 0,
                             "by_rule": {}, "results": [], "transitions": [], "rounds": 0}
    for kind in ("entity", "relationship"):
        pids = todo[kind]
        for i in range(0, len(pids), SWEEP_CAP):
            rep = sweep(S, pids[i:i + SWEEP_CAP], upgrade_after=False)
            total["rounds"] += 1
            for k in ("evaluated", "auto_accepted", "tentative", "upgraded"):
                total[k] += rep.get(k, 0)
            for k, v in (rep.get("by_rule") or {}).items():
                total["by_rule"][k] = total["by_rule"].get(k, 0) + v
            total["results"].extend(rep.get("results") or [])
            total["transitions"].extend(rep.get("transitions") or [])
            if "tentative_mode" in rep:
                total["tentative_mode"] = rep["tentative_mode"]
    total["upgraded"] = upgrade(S)            # once, after every batch is decided
    return total


def upgrade(S) -> int:
    """Upgrade every TENTATIVE fact the policy would accept now — corroborated by a second
    independent source, or of a type that has earned autonomy. One `trust_upgraded` event each,
    carrying the rule and the statistics in force. Spot-checked facts are already `confirmed`."""
    from .trust import TENTATIVE, resolution_trust
    ctx = Context(S)
    mode_rows = policy.modes(ctx.fold.policy_events)
    rows = stat_rows(S, ctx.fold)
    events = []
    for pid in sorted(ctx.fold.resolutions, key=lambda x: ctx.fold.resolutions[x]["event_id"]):
        if resolution_trust(ctx.fold, pid) != TENTATIVE:
            continue
        f = ctx.features(pid)
        st = policy.state_for(f["stratum"], mode_rows, rows)
        v = policy.decide(f, st)
        if not v["auto"]:
            continue
        events.append({"kind": "trust_upgraded", "actor": "policy:autonomy", "payload": {
            "proposal_id": pid, "to": "auto", "rule": v["rule"], "reason": v["reason"],
            "policy": _policy_block(v, f, st),
            **({"activity": _activity.current()} if _activity.current() else {})}})
    append_log_only(S, events)
    return len(events)


def _conf(x) -> Optional[float]:
    try:
        v = float(x)
    except (TypeError, ValueError):
        return None
    return v if 0.0 <= v <= 1.0 else None


def apply_transitions(S, actor: str = "policy:autonomy") -> List[Dict]:
    """Append the promotions/demotions the spot-check statistics now call for. Idempotent: a
    transition is only emitted when the CURRENT mode differs from what the statistics say."""
    from datetime import datetime, timezone
    from .logfold import cached
    f = cached(S._store())
    rows = policy.transitions(policy.modes(f.policy_events), stat_rows(S, f))
    now = datetime.now(timezone.utc).isoformat()
    events = [{"kind": "autonomy_policy_changed", "actor": actor,
               "payload": {**t, "actor": actor, "at": now}} for t in rows]
    append_log_only(S, events)
    return rows


def set_override(S, kind: str, typ: str, override: Optional[str], actor: str) -> Dict:
    """A person's per-type override — `review` (always review), `trust` (on, uncalibrated, on
    their word) or None (clear) — recorded as an `autonomy_policy_changed` event. Callers gate it
    (the REST route is admin-only). A `trust` override sweeps at once."""
    from datetime import datetime, timezone
    if kind not in ("entity", "relationship") or not typ:
        raise ValueError("kind must be entity|relationship and type a type key")
    if override not in (policy.REVIEW, policy.TRUST, None):
        raise ValueError("override must be 'review', 'trust' or None")
    append_log_only(S, [{"kind": "autonomy_policy_changed", "actor": actor, "payload": {
        "kind": kind, "type": typ, "cause": "override", "override": override, "actor": actor,
        "at": datetime.now(timezone.utc).isoformat()}}])
    swept = sweep(S) if override == policy.TRUST else None
    return {"kind": kind, "type": typ, "override": override,
            "swept": {k: swept[k] for k in ("evaluated", "auto_accepted")} if swept else None}


def apply_vetoes(S, doc_id: Optional[str] = None, actor: str = "policy:local-model") -> Dict:
    """VETO AFTER (2.1). Tentative facts are written at once; the local model's check runs later
    in its own lane. Every TENTATIVE fact the model now reads as not stated (p(no) >= the veto
    bar) is DEMOTED: its fact and acceptance are purged (so the graph no longer holds it) and one
    `fact_vetoed` marker records them verbatim — an activity entry a person can undo exactly. The
    finding is pending again, and Needs you files it as `vetoed`, naming the model.

    Only TENTATIVE facts: a person's (`confirmed`), an agent's and an earned `auto` acceptance are
    never demoted by the model — `auto` already waited for the check. A fact a person restored
    after a veto (undo) is never vetoed again."""
    from datetime import datetime, timezone
    from .features import Context
    from .logfold import fold as _fold
    from .trust import TENTATIVE, resolution_trust
    s = S._store()
    if not hasattr(s, "purge_events"):
        return {"vetoed": 0}
    with _deferred.section(S, s):
        events = lean_events(s)   # cg230: lean; a heavy row is read when asked
        by_id = FullById(s, events)
        f = _fold(events)
        ctx = Context(S, s)
        ctx.fold = f
        purge, restore, pids, doubts, docs = [], [], [], [], set()
        spared = 0
        grounded = _grounded_endpoints(f)
        for pid, res in sorted(f.resolutions.items(), key=lambda kv: kv[1]["event_id"]):
            if pid in f.vetoed or pid not in f.scored or resolution_trust(f, pid) != TENTATIVE:
                continue
            p = f.proposals.get(pid) or {}
            ev_docs = {e.get("doc_id") for e in p.get("evidence") or [] if isinstance(e, dict)}
            if doc_id and doc_id not in ev_docs:
                continue
            if not ctx.features(pid).get("scorer_veto"):
                continue
            ch = p.get("change") or {}
            if ch.get("kind") == "entity" and (
                    ch.get("entity_type"), _key(ch.get("entity_key"))) in grounded:
                # CG 2.5: the model doubts the EXTRACTOR's reading of this name, but a table
                # cell or a prose pattern — which the model does not score — states a relation
                # that needs this node. Vetoing it would orphan (and so drop) that grounded
                # relation: measured on a real folder, the veto took prose edges from ~60 to 5.
                spared += 1
                continue
            fact = f.fact_for.get(pid)
            for e in ([fact] if fact else []) + [res]:
                purge.append(e["event_id"])
                src = by_id[e["event_id"]]
                restore.append({"kind": src["kind"], "entity_type": src.get("entity_type"),
                                "entity_key": src.get("entity_key"), "payload": src["payload"]})
            up = f.upgrades.get(pid)
            if up:
                purge.append(up["event_id"])
            pids.append(pid)
            doubts.append({"proposal_id": pid,
                           "p_no": (f.scored[pid].get("probs") or {}).get("no")})
            docs |= {d for d in ev_docs if d}
        if not pids:
            return {"vetoed": 0, **({"spared_grounded": spared} if spared else {})}
        names = {}
        try:
            names = {d["doc_id"]: d.get("source") or d["doc_id"] for d in s.current_documents()}
        except Exception:  # noqa: BLE001
            pass
        where = ", ".join(sorted(names.get(d, d) for d in docs)) or "a document"
        n = len(pids)
        marker = {"actor": actor, "proposal_ids": pids, "restore": restore, "doubts": doubts,
                  "doc_ids": sorted(docs), "at": datetime.now(timezone.utc).isoformat(),
                  "title": (f"The local model doubted {n} fact{'s' * (n != 1)} from {where} — "
                            "moved to Needs you")}
        s.purge_events(purge, "fact_vetoed", marker)
    _deferred.rebuild_or_defer(S, "veto", force=True, proposals=pids)
    return {"vetoed": n, "proposal_ids": pids, **({"spared_grounded": spared} if spared else {})}


def _key(name) -> str:
    return " ".join(str(name or "").split()).casefold()


# Extractors whose findings the local model does not score: their relations are grounded in a
# cell or a fixed construction, and a veto must not orphan them (apply_vetoes).
UNSCORED_GROUNDED = ("table", "pattern")


def _grounded_endpoints(f) -> set:
    """(type, casefolded name) of every endpoint of an ACCEPTED, not-vetoed relationship whose
    extractor is one the model does not score (a table row, a prose pattern)."""
    from .features import extractor_of
    out = set()
    for pid, res in f.resolutions.items():
        if res.get("status") != "accepted" or pid in f.vetoed:
            continue
        p = f.proposals.get(pid) or {}
        if extractor_of(p) not in UNSCORED_GROUNDED:
            continue
        ch = res.get("applied_change") or p.get("change") or {}
        if ch.get("kind") != "relationship":
            continue
        out.add((ch.get("from_type"), _key(ch.get("from_key"))))
        out.add((ch.get("to_type"), _key(ch.get("to_key"))))
    return out


def restore_vetoed(S, marker_event_id: int, group_id: str, actor: str) -> Dict:
    """Undo a veto: re-append the purged fact and acceptance events verbatim (the fact is back,
    TENTATIVE, and — a person having overruled the model — is never vetoed again), then an
    `activity_undone` marker naming the group so the entry reads as undone."""
    from datetime import datetime, timezone
    from .logfold import fold as _fold
    s = S._store()
    with _deferred.section(S, s):
        f = _fold(lean_events(s))
        m = next((v for v in f.veto_events if v["event_id"] == marker_event_id), None)
        if m is None:
            raise ValueError("no such veto")
        if any(u.get("group_id") == group_id for u in f.undo_events):
            return {"group_id": group_id, "undone": 0, "reason": "already undone"}
        live = [pid for pid in m.get("proposal_ids") or []
                if (f.resolutions.get(pid) or {}).get("status") not in ("accepted", "rejected")]
        restore = [e for e in m.get("restore") or []
                   if (e.get("payload") or {}).get("proposal_id", None) in (None, *live)
                   or e["kind"] != "proposal_resolved"]
        # keep fact/decision PAIRS for proposals still pending (a person may have decided since)
        pairs, i = [], 0
        while i < len(restore):
            e = restore[i]
            if e["kind"] in ("entity", "relationship") and i + 1 < len(restore) and \
                    restore[i + 1]["kind"] == "proposal_resolved":
                if restore[i + 1]["payload"].get("proposal_id") in live:
                    pairs += [restore[i], restore[i + 1]]
                i += 2
                continue
            if e["kind"] == "proposal_resolved" and e["payload"].get("proposal_id") in live:
                pairs.append(e)
            i += 1
        if pairs:
            s.append_events(pairs, canonicalize=False)
        s.purge_events([], "activity_undone", {
            "group_id": group_id, "proposal_ids": [], "actor": actor,
            "at": datetime.now(timezone.utc).isoformat(), "event_count": 0,
            "title": m.get("title"), "restored": len(pairs) // 2})
    _deferred.rebuild_or_defer(S, "veto-restore", proposals=live)
    return {"group_id": group_id, "restored": len(pairs) // 2, "proposal_ids": live}
