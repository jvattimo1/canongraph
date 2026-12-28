"""The activity feed: what the engine did, in sentences, with an exact undo per group.

"Added 41 facts from Q2 Board Minutes · 3 need review · 2 auto-accepted facts re-opened" — trust
comes from visibility, not from asking. Every entry is DERIVED from the log (the fold), grouped:

  extract   one spotter pass over one document (its events carry `activity = x:<doc>:<n>`):
            findings filed, facts auto-accepted (including earlier findings this document was the
            second independent source for), findings still waiting, auto facts it re-opened
  sweep     acceptances made outside a pass (after a spot-check answer or the model's scoring)
  review    a person's consecutive review decisions
  agent     an agent's consecutive direct writes
  spotcheck consecutive spot-check answers
  policy    one autonomy transition (promotion, demotion, override)
  undo      one undo

UNDO IS EXACT. `undo(group)` PURGES the group's fact events and their acceptance decisions from
the log — the same sanctioned exception to append-only that `retract` and `redact` use — appends a
contentless `activity_undone` marker (the proposal ids it sent back to review, and the idem-key
hashes of what it purged, as a sync tombstone), and rebuilds. The memory is then byte-for-byte what
replaying the log without those events produces: the facts are gone, their citations are gone, and
the proposals are PENDING again, in the review queue. An undone finding is never auto-accepted
again (`features.undone`) — the person said no to the machine's judgement on it.
"""
from __future__ import annotations

import contextlib
import contextvars
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional

from . import logfold
from .. import deferred as _deferred
from ..events_view import FullById, lean_events

_CURRENT: contextvars.ContextVar = contextvars.ContextVar("canongraph_activity", default=None)

UNDOABLE_FACTS = ("entity", "relationship")
ADMISSION = "policy:admission"
REBUILD = "policy:rebuild"


def current() -> Optional[str]:
    return _CURRENT.get()


@contextlib.contextmanager
def scope(group_id: Optional[str]):
    token = _CURRENT.set(group_id)
    try:
        yield group_id
    finally:
        _CURRENT.reset(token)


# Passes that file findings under an `x:<pass id>:<head>` group instead of a document id. A person
# is told what the pass DID, never its id ("subject_links:organization:ecb5125aea4e0919").
PASS_LABELS = {"subject_links": "linking to the subject company"}


def pass_label(doc_id: Optional[str]) -> Optional[str]:
    """The readable source for an activity group's id: a known pass in words, a document id as it
    is (the caller maps it to a file name), a pass-looking id (`word:…:hex`) as its first word."""
    if not doc_id:
        return doc_id
    head = doc_id.split(":", 1)[0]
    if head in PASS_LABELS:
        return PASS_LABELS[head]
    return doc_id


def extraction_group(doc_id: str, head: int) -> str:
    return f"x:{doc_id}:{int(head)}"


# ── grouping ────────────────────────────────────────────────────────────────────────────────

def _classify(ev: Dict, fold: logfold.Fold) -> Optional[tuple]:
    """(group kind, explicit group id or None) for one event, or None when it is not activity."""
    k, p = ev.get("kind"), ev.get("payload") or {}
    act = p.get("activity") if isinstance(p, dict) else None
    # cg32 (autonomy/volume.py, agent_review.py): one entry per pass / per agent run
    if k in ("proposal_set_aside", "proposal_restored"):
        if act and str(act).startswith("identity:"):
            # cg80 (canongraph/selfresolve.py): the "same thing?" questions a self-resolve pass
            # answered belong to that pass's one entry
            return ("identity", act)
        if act:
            return ("set_aside", act)
        return ("restore", None)
    if k == "agent_reviewed":
        return ("agent_review", act or f"ar:{ev.get('event_id')}")
    if k == "agent_review_audited":
        return ("agent_audit", None)
    if k in ("proposal_created", "proposal_resolved", "trust_upgraded") and act:
        if str(act).startswith("known:"):
            return ("known", act)
        if str(act).startswith("ar:"):
            return ("agent_review", act)
        return ("extract" if str(act).startswith("x:") else "sweep", act)
    if k == "trust_upgraded":
        return ("sweep", None)
    if k == "proposal_resolved":
        return ("review" if not p.get("auto_accepted") else "sweep", None)
    if k in UNDOABLE_FACTS:
        return ("fact", None)
    if k == "spotcheck_answered":
        return ("spotcheck", None)
    if k == "autonomy_policy_changed":
        return ("policy", f"policy:{ev.get('event_id')}")
    if k == "activity_undone":
        return ("undo", f"undo:{ev.get('event_id')}")
    if k == "fact_vetoed":
        return ("veto", f"veto:{ev.get('event_id')}")
    if k == "consistency_reported":
        return ("consistency", f"consistency:{ev.get('event_id')}")
    if k in ("demotion", "promotion") and isinstance(p, dict) and p.get("actor") == ADMISSION:
        # CG 2.4 node admission (canongraph/admission.py): one pass is one entry.
        return ("admission", act or f"admission:{ev.get('event_id')}")
    if k == "names_folded" or (k == "merge" and isinstance(p, dict)
                                and p.get("via") == "names_folded" and act):
        # CG 2.8 (canongraph/partial_names.py): one identity pass is one entry
        return ("identity", act or f"identity:{ev.get('event_id')}")
    if k == "demotion" and isinstance(p, dict) and p.get("actor") == REBUILD:
        # CG 2.4 "Rebuild graph" (canongraph/regraph.py): one reconcile is one entry.
        return ("rebuild", act or f"rebuild:{ev.get('event_id')}")
    return None


def groups(events: List[Dict], fold: Optional[logfold.Fold] = None) -> List[Dict[str, Any]]:
    """Every activity group in the log, oldest first, with its event ids."""
    fold = fold or logfold.fold(events)
    st = _new_state()
    _advance(st, events, {fe.get("event_id") for fe in fold.fact_for.values()})
    return [st["out"][g] for g in st["order"]]


def _new_state() -> Dict[str, Any]:
    return {"out": {}, "order": [], "run_key": None, "run_id": None, "n": 0, "last": None,
            "agent_facts": set(), "skipped": set()}


def _advance(st: Dict[str, Any], events: List[Dict], paired: set) -> None:
    """Fold `events` (the ones after what `st` has seen, oldest first) into the grouping state."""
    out, order = st["out"], st["order"]
    run_key, run_id = st["run_key"], st["run_id"]
    for ev in events:
        st["n"] += 1
        st["last"] = ev.get("event_id")
        c = _classify(ev, None)
        if c is None:
            continue
        gkind, gid = c
        if gkind == "fact":
            if ev.get("event_id") in paired:
                st["skipped"].add(ev.get("event_id"))
                continue                  # belongs to the decision that follows it
            st["agent_facts"].add(ev.get("event_id"))
            gkind = "agent"
        if gid is None:
            actor = (ev.get("payload") or {}).get("resolved_by") or \
                ((ev.get("payload") or {}).get("_prov") or {}).get("actor") or \
                (ev.get("payload") or {}).get("answered_by") or "unknown"
            key = (gkind, actor)
            if key != run_key:
                run_key, run_id = key, f"{gkind}:{ev.get('event_id')}"
            gid = run_id
        else:
            run_key = None
        g = out.get(gid)
        if g is None:
            g = out[gid] = {"group_id": gid, "kind": gkind, "event_ids": [], "first_event_id":
                            ev.get("event_id"), "at": ev.get("ts")}
            order.append(gid)
        g["event_ids"].append(ev.get("event_id"))
        g["last_event_id"] = ev.get("event_id")
    st["run_key"], st["run_id"] = run_key, run_id


def groups_cached(store, events: List[Dict], fold: logfold.Fold) -> List[Dict[str, Any]]:
    """`groups(events, fold)`, INCREMENTAL (cg156): the grouping is a left fold over the log, so
    when only appends happened since the last call just the new events are folded in. Anything
    else - a rewrite (undo, redaction, purge), a fact grouped as an agent's write that the new fold
    pairs with a decision, a fact it no longer pairs - folds the whole log again. The groups are
    returned as copies (the state is kept)."""
    paired = {fe.get("event_id") for fe in fold.fact_for.values()}
    try:
        rw = store.log_signature()[2]
    except Exception:  # noqa: BLE001
        rw = None
    memo = getattr(store, "_activity_groups", None)
    st = None
    if memo is not None and memo[0] == rw and rw is not None:
        st0 = memo[1]
        n = st0["n"]
        if len(events) >= n and (n == 0 or events[n - 1].get("event_id") == st0["last"]) \
                and not (st0["agent_facts"] & paired) and st0["skipped"] <= paired:
            st = st0
    if st is None:
        st = _new_state()
        _advance(st, events, paired)
    elif len(events) > st["n"]:
        _advance(st, events[st["n"]:], paired)
    try:
        store._activity_groups = (rw, st)
    except Exception:  # noqa: BLE001
        pass
    return [{**st["out"][g], "event_ids": list(st["out"][g]["event_ids"])} for g in st["order"]]


def _undo_targets(g: Dict, events_by_id: Dict[int, Dict], fold: logfold.Fold) -> Dict[str, Any]:
    """The events an undo of this group purges: each ACCEPTED decision in the group plus the fact
    it appended, and each direct fact write. Never a merge/alias/schema event (none is groupable)."""
    purge, pids = [], []
    for eid in g["event_ids"]:
        ev = events_by_id.get(eid) or {}
        k, p = ev.get("kind"), ev.get("payload") or {}
        if k == "proposal_resolved" and p.get("status") == "accepted":
            pid = p.get("proposal_id")
            if (fold.resolutions.get(pid) or {}).get("event_id") != eid:
                continue                  # superseded decision
            fact = fold.fact_for.get(pid)
            if fact is not None:
                purge.append(fact["event_id"])
            purge.append(eid)
            pids.append(pid)
        elif k in UNDOABLE_FACTS:
            purge.append(eid)
        elif k == "trust_upgraded":
            # An upgrade in this group is undone with it: the fact goes back to TENTATIVE (or,
            # when its acceptance is purged too, the upgrade goes with it). Its proposal is
            # recorded as undone, so the policy never re-upgrades what a person took back.
            purge.append(eid)
            pids.append(p.get("proposal_id"))
    # ...and every upgrade of an acceptance being purged, wherever it was grouped: an upgrade
    # of a fact that no longer exists would otherwise linger in the log.
    for pid in set(pids):
        up = fold.upgrades.get(pid)
        if up and up.get("event_id"):
            purge.append(up["event_id"])
    return {"event_ids": sorted(set(purge)), "proposal_ids": sorted(set(pids))}


def feed(S, since: Optional[int] = None, limit: int = 50) -> Dict[str, Any]:
    """Newest-first entries with a sentence each. `since` keeps groups with any event after it."""
    s = S._store()
    # cg156: the light read (whole-table payloads are never activity) and an incremental grouping
    events = lean_events(s)       # cg263: read-only rows, shared with the store's memo
    fold = logfold.cached(s)
    by_id = {e["event_id"]: e for e in events}
    gs = groups_cached(s, events, fold)
    if since is not None:
        gs = [g for g in gs if (g.get("last_event_id") or 0) > int(since)]
    gs = gs[-int(limit):] if limit else gs
    docs = {}
    try:
        try:
            rows = s.query("SELECT doc_id, source FROM document")   # names only, not the text
        except Exception:  # noqa: BLE001 - a store without the SQL surface
            rows = s.current_documents()
        for d in rows:
            docs[d["doc_id"]] = d.get("source") or d["doc_id"]
    except Exception:  # noqa: BLE001
        pass
    shown = {(by_id[e].get("payload") or {}).get("proposal_id") for g in gs
             for e in g["event_ids"] if e in by_id and by_id[e]["kind"] == "proposal_created"}
    reopened = _reopened_by(S, among=shown)
    entries = [_describe(g, by_id, fold, docs, reopened) for g in reversed(gs)]
    return {"entries": entries, "head": fold.head, "count": len(entries)}


def _reopened_by(S, among: Optional[set] = None) -> Dict[str, List[str]]:
    """{pending proposal id: [auto acceptances it re-opens]} — findings that disagree with a value
    the graph holds only on the engine's word.

    `among` (cg31): only these proposal ids are wanted (the findings of the entries on the page).
    The policy still picks WHICH pending findings it evaluates (its first SWEEP_CAP, oldest first),
    so the answer for each id is exactly the whole evaluation's; only the others' features — every
    pending finding's corroboration, 30 s on a 5,000-entity memory — are no longer computed."""
    try:
        from .engine import evaluate, _pending_extractor_findings
        from .features import Context
        out = {}
        if among is not None:
            ctx = Context.shared(S, allow_own_stale=True)
            want = [p for p in _pending_extractor_findings(ctx, "entity") if p in among]
            rows = evaluate(S, only=want, kinds=("entity",), ctx=ctx) if want else []
        else:
            rows = evaluate(S, kinds=("entity",))
        for r in rows:
            reo = [pid for c in (r["features"].get("conflicts") or {}).values()
                   for pid in (c.get("reopens") or [])]
            if reo:
                out[r["proposal_id"]] = reo
        return out
    except Exception:  # noqa: BLE001 - the feed must render even if the policy cannot evaluate
        return {}


def _describe(g: Dict, by_id: Dict, fold: logfold.Fold, docs: Dict,
              reopened: Dict[str, List[str]]) -> Dict[str, Any]:
    kind = g["kind"]
    evs = [by_id[e] for e in g["event_ids"] if e in by_id]
    created = [e for e in evs if e["kind"] == "proposal_created"]
    accepted = [e for e in evs if e["kind"] == "proposal_resolved"
                and (e["payload"] or {}).get("status") == "accepted"]
    rejected = [e for e in evs if e["kind"] == "proposal_resolved"
                and (e["payload"] or {}).get("status") == "rejected"]
    targets = _undo_targets(g, by_id, fold)
    counts: Dict[str, Any] = {}
    title = ""
    if kind in ("extract", "sweep"):
        # `x:<doc_id>:<head>` — a doc id may itself contain ":" (a pass id does)
        doc = g["group_id"][2:].rsplit(":", 1)[0] if kind == "extract" else None
        name = docs.get(doc) or pass_label(doc)
        # A re-proposal of an existing finding appends a `proposal_created` too (it dedupes onto
        # the original row); only the FIRST creation makes it this group's finding.
        created_ids = {(e["payload"] or {}).get("proposal_id") for e in created
                       if (fold.proposals.get((e["payload"] or {}).get("proposal_id")) or {})
                       .get("event_id") == e["event_id"]}
        seen_again = {(e["payload"] or {}).get("proposal_id") for e in created} - created_ids
        waiting = sum(1 for pid in created_ids
                      if (fold.resolutions.get(pid) or {}).get("status") not in ("accepted",
                                                                               "rejected"))
        earlier = sum(1 for e in accepted
                      if (e["payload"] or {}).get("proposal_id") not in created_ids)
        reo = sum(1 for pid in created_ids if pid in reopened)
        tent = sum(1 for e in accepted if (e["payload"] or {}).get("trust") == "tentative")
        # CG 2.7: an older source's value recorded as dated history; a newer source's value that
        # replaced an older one (docdates/recency.py)
        hist = sum(1 for e in accepted if (e["payload"] or {}).get("history_record"))
        upd = sum(1 for e in accepted
                  if ((e["payload"] or {}).get("policy") or {}).get("newer_source"))
        auto = len(accepted) - tent - hist
        ups = [e for e in evs if e["kind"] == "trust_upgraded"]
        counts = {"findings": len(created_ids), "seen_again": len(seen_again),
                  "auto_accepted": len(accepted), "auto": auto, "tentative": tent,
                  "upgraded": len(ups), "corroborated_earlier": earlier,
                  "need_review": waiting, "reopened": reo, "history_recorded": hist,
                  "updated": upd}
        src = f" from {name}" if name else ""
        if tent and not auto:
            parts = [f"Added {tent} tentative fact{'s' * (tent != 1)}{src}"]
        elif tent:
            parts = [f"Added {auto + tent} facts{src} ({auto} auto · {tent} tentative)"]
        else:
            parts = [f"Added {auto} fact{'s' * (auto != 1)}{src}"]
        if upd:
            parts.append(f"{upd} value{'s' * (upd != 1)} updated by a newer source")
        if hist:
            parts.append(f"{hist} older value{'s' * (hist != 1)} recorded as history")
        if earlier:
            parts.append(f"{earlier} earlier finding{'s' * (earlier != 1)} confirmed by a second "
                         "source")
        if ups:
            parts.append(f"{len(ups)} tentative fact{'s' * (len(ups) != 1)} now confirmed by the "
                         "policy")
        parts.append(f"{waiting} need{'s' * (waiting == 1)} you")
        if reo:
            parts.append(f"{reo} unreviewed fact{'s' * (reo != 1)} re-opened")
        title = " · ".join(parts)
    elif kind == "review":
        counts = {"accepted": len(accepted), "rejected": len(rejected)}
        who = (evs[0]["payload"] or {}).get("resolved_by") if evs else None
        title = f"{who or 'You'} reviewed {len(accepted) + len(rejected)} findings · " \
                f"{len(accepted)} accepted · {len(rejected)} rejected"
    elif kind == "agent":
        actor = ((evs[0]["payload"] or {}).get("_prov") or {}).get("actor") if evs else None
        counts = {"facts": len(evs)}
        title = f"{actor or 'An agent'} wrote {len(evs)} fact{'s' * (len(evs) != 1)} directly"
    elif kind == "spotcheck":
        v = [(e["payload"] or {}).get("verdict") for e in evs]
        counts = {x: v.count(x) for x in ("right", "wrong", "unsure")}
        title = (f"Spot-checked {len(v)} finding{'s' * (len(v) != 1)} · {counts['right']} right"
                 f" · {counts['wrong']} wrong" + (f" · {counts['unsure']} unsure"
                                                  if counts["unsure"] else ""))
    elif kind == "policy":
        p = evs[0]["payload"] if evs else {}
        st = p.get("stats") or {}
        if p.get("cause") == "promotion":
            title = (f"{p.get('type')} {p.get('kind')}s now accept automatically — measured "
                     f"precision lower bound {st.get('lower')} over {st.get('n')} spot-checks")
        elif p.get("cause") == "demotion":
            title = (f"{p.get('type')} {p.get('kind')}s went back to needing a second source — "
                     f"lower bound fell to {st.get('lower')}")
        else:
            title = (f"{p.get('type')} {p.get('kind')}s set to "
                     f"{p.get('override') or 'automatic (override cleared)'} by {p.get('actor')}")
        counts = {"cause": p.get("cause")}
    elif kind == "consistency":
        p = evs[0]["payload"] if evs else {}
        name = docs.get(p.get("doc_id"), p.get("doc_id"))
        c = p.get("counts") or {}
        n, ch = c.get("conflict", 0), c.get("change_over_time", 0)
        title = (f"{name} disagrees with {n} thing{'s' * (n != 1)} you already know"
                 + (f" · {ch} change{'s' * (ch != 1)} over time" if ch else ""))
        counts = {"conflicts": n, "changes": ch, "doc_id": p.get("doc_id"),
                  "conflict_ids": p.get("conflict_ids") or []}
    elif kind == "admission":
        dems = [e for e in evs if e["kind"] == "demotion"]
        dem = len(dems)
        pro = sum(1 for e in evs if e["kind"] == "promotion")
        # CG 2.7: a demotion's reason says which rule kept it out (admission.quality_reason)
        from ..admission import ONE_OFF
        oneoff = sum(1 for e in dems if ((e.get("payload") or {}).get("reason") or ONE_OFF)
                     == ONE_OFF)
        unclear = dem - oneoff
        parts = []
        if oneoff:
            parts.append(f"Kept {oneoff} one-off mention{'s' * (oneoff != 1)} out of the graph "
                         "(still searchable)")
        if unclear:
            parts.append(f"{'Kept ' if not oneoff else ''}{unclear} unclear name"
                         f"{'s' * (unclear != 1)} out of the graph — acronyms never spelled out, "
                         "column headings and categories, ordinary words, technologies filed as "
                         "organizations (still searchable)")
        if pro:
            parts.append(f"{pro} earlier mention{'s' * (pro != 1)} back in the graph")
        title = " · ".join(parts) or "Node admission"
        counts = {"demoted": dem, "promoted": pro}
    elif kind == "rebuild":
        ne = sum(1 for e in evs if ((e["payload"] or {}).get("target") or {}).get("type")
                 == "entity")
        nr = len(evs) - ne
        title = (f"Rebuild set aside {ne} node{'s' * (ne != 1)} and {nr} edge{'s' * (nr != 1)} "
                 "the current extraction no longer finds (still searchable)")
        counts = {"entities": ne, "relationships": nr}
    elif kind == "identity":
        fe = next((e for e in evs if e["kind"] == "names_folded"), None)
        pairs = ((fe or {}).get("payload") or {}).get("pairs") or []
        live = sum(1 for e in evs if e["kind"] == "merge")
        n = live or len(pairs)          # merges undone one by one leave the entry's count
        apart = answered = 0
        for e in evs:
            if e["kind"] == "proposal_set_aside":
                for r in ((e["payload"] or {}).get("reasons") or {}).values():
                    if r == "different_things":
                        apart += 1
                    else:
                        answered += 1
        parts = []
        if n:
            parts.append(f"Folded {n} name{'s' * (n != 1)} the documents show are one (an "
                         "acronym and its expansion, a legal form, a stated alias, one "
                         "identifier)")
        if apart:
            parts.append(f"kept {apart} pair{'s' * (apart != 1)} apart that differ (a parent "
                         "and its subsidiary, two funds, two people)")
        if answered and not n:
            parts.append(f"answered {answered} “same thing?” question{'s' * (answered != 1)}")
        title = " · ".join(parts) or "Same-thing questions answered"
        counts = {"folded": n, "kept_apart": apart, "answered": answered}
    elif kind == "veto":
        p = evs[0]["payload"] if evs else {}
        n = len(p.get("proposal_ids") or [])
        title = p.get("title") or f"The local model doubted {n} facts — moved to Needs you"
        counts = {"vetoed": n}
    elif kind == "set_aside":
        aside = sum(len((e["payload"] or {}).get("proposal_ids") or []) for e in evs
                    if e["kind"] == "proposal_set_aside")
        back = sum(len((e["payload"] or {}).get("proposal_ids") or []) for e in evs
                   if e["kind"] == "proposal_restored")
        reasons: Dict[str, int] = {}
        for e in evs:
            if e["kind"] == "proposal_set_aside":
                for r in ((e["payload"] or {}).get("reasons") or {}).values():
                    reasons[r] = reasons.get(r, 0) + 1
        parts = []
        if aside:
            unclear = reasons.get("not_stated", 0)
            rest = aside - unclear
            if rest:
                parts.append(f"Set aside {rest} finding{'s' * (rest != 1)} that carry no "
                             "decision — mentioned once, connected to nothing, no value (still "
                             "findable under Set aside)")
            if unclear:
                parts.append(f"{'set' if rest else 'Set'} aside {unclear} finding{'s' * (unclear != 1)} the documents "
                             "do not clearly state (back by themselves when another document "
                             "states them)")
        if back:
            parts.append(f"{back} set-aside finding{'s' * (back != 1)} earned a place and "
                         f"{'are' if back != 1 else 'is'} back in Needs you")
        title = " · ".join(parts) or "Set aside"
        counts = {"set_aside": aside, "restored": back, "reasons": reasons}
    elif kind == "restore":
        n = sum(len((e["payload"] or {}).get("proposal_ids") or []) for e in evs)
        who = (evs[0]["payload"] or {}).get("actor") if evs else None
        title = (f"{who or 'You'} brought {n} set-aside finding{'s' * (n != 1)} back to "
                 "Needs you")
        counts = {"restored": n}
    elif kind == "known":
        n = len(accepted)
        title = (f"Matched {n} finding{'s' * (n != 1)} to what the memory already holds — "
                 "recorded as corroboration, nothing changed value")
        counts = {"accepted": n}
    elif kind == "agent_review":
        from . import agent_review as _ar
        counts = _ar.describe_counts(evs)
        title = _ar.describe_title(counts, evs)
    elif kind == "agent_audit":
        v = [(e["payload"] or {}).get("verdict") for e in evs]
        counts = {x: v.count(x) for x in ("right", "wrong", "unsure")}
        title = (f"Spot-checked {len(v)} agent decision{'s' * (len(v) != 1)} · "
                 f"{counts['right']} right · {counts['wrong']} wrong"
                 + (f" · {counts['unsure']} unsure" if counts["unsure"] else ""))
    elif kind == "undo":
        p = evs[0]["payload"] if evs else {}
        n = len(p.get("proposal_ids") or [])
        was = p.get("title") or _group_label(p.get("group_id"), docs)
        title = f"Undid: {was}" + (f" · {n} finding{'s' * (n != 1)} back in review" if n else "")
        counts = {"proposals": n}
    undoable = bool(targets["event_ids"]) and kind in ("extract", "sweep", "review", "agent",
                                                       "known")
    if kind == "set_aside":
        undoable = (any(e["kind"] == "proposal_set_aside" for e in evs)
                    and not any(u.get("group_id") == g["group_id"] for u in fold.undo_events))
    if kind == "agent_review":
        undoable = not any(u.get("group_id") == g["group_id"] for u in fold.undo_events) and \
            any((e["payload"] or {}).get("applied") for e in evs
                if e["kind"] == "agent_reviewed")
    if kind in ("admission", "rebuild"):
        undoable = (any(e["kind"] == "demotion" for e in evs)
                    and not any(u.get("group_id") == g["group_id"] for u in fold.undo_events))
    if kind == "veto":
        undoable = not any(u.get("group_id") == g["group_id"] for u in fold.undo_events)
    if kind == "identity":
        undoable = (any(e["kind"] in ("merge", "proposal_set_aside") for e in evs)
                    and not any(u.get("group_id") == g["group_id"] for u in fold.undo_events))
    extra: Dict[str, Any] = {}
    if kind == "identity":
        # cg80 review I5: each merge undoable on its own
        try:
            extra["merges"] = identity_merges(g, {e["event_id"]: e for e in evs})
        except Exception:  # noqa: BLE001
            extra["merges"] = []
    if kind == "agent_review":
        # the app's "agent reviewed" badge and its "spot-check N" flow
        extra = {"badge": "agent reviewed",
                 "actor": next(((e["payload"] or {}).get("actor") for e in evs
                                if e["kind"] == "agent_reviewed"), None)}
    return {"group_id": g["group_id"], "kind": kind, "title": title, "counts": counts, **extra,
            "at": g.get("at"), "first_event_id": g["first_event_id"],
            "last_event_id": g.get("last_event_id"), "event_ids": g["event_ids"],
            "undo": {"available": undoable, "event_ids": targets["event_ids"],
                     "proposal_ids": targets["proposal_ids"]}}


def _group_label(group_id, docs: Dict) -> str:
    """A human label for a group id, for undo markers written before titles were recorded."""
    gid = str(group_id or "")
    if gid.startswith("x:"):
        doc = gid.split(":", 2)[1]
        return f"the facts added from {docs.get(doc, doc)}"
    if gid.startswith("spotcheck:"):
        return "an automatic acceptance a spot-check found wrong"
    kind = gid.split(":", 1)[0]
    return {"review": "a set of review decisions", "agent": "an agent's direct writes",
            "sweep": "the policy's acceptances"}.get(kind, "an earlier change")


def _undo_admission(S, s, g: Dict, by_id: Dict, fold: logfold.Fold, actor: str) -> Dict[str, Any]:
    """Undo a node-admission pass or a rebuild's reconcile: every node (and edge) it demoted that
    is STILL demoted by that pass comes back (a `promotion` marker by the person — which the gates
    then never override), then the `activity_undone` marker. Called with the write lock held."""
    if any(u.get("group_id") == g["group_id"] for u in fold.undo_events):
        return {"group_id": g["group_id"], "undone": 0, "reason": "already undone"}
    from ..admission import latest_markers, marker_key
    last = latest_markers(s)
    now = datetime.now(timezone.utc).isoformat()
    back = []
    for eid in g["event_ids"]:
        ev = by_id.get(eid) or {}
        if ev.get("kind") != "demotion":
            continue
        tg = (ev.get("payload") or {}).get("target") or {}
        mk = last.get(marker_key(tg))
        if not mk or mk["event_id"] != eid:
            continue                        # promoted since, or demoted again by someone else
        back.append({"kind": "promotion", "actor": actor,
                     "payload": {"target": tg, "actor": actor, "at": now,
                                 "reason": "the admission pass was undone"}})
    if back:
        s.append_events(back)
    try:
        was = _describe(g, by_id, fold, {}, {})["title"]
    except Exception:  # noqa: BLE001
        was = None
    s.purge_events([], "activity_undone", {
        "group_id": g["group_id"], "proposal_ids": [], "actor": actor, "at": now,
        "event_count": 0, "restored": len(back), **({"title": was} if was else {})})
    return {"group_id": g["group_id"], "undone": len(back), "proposal_ids": []}


def _undo_set_aside(S, s, g: Dict, by_id: Dict, fold: logfold.Fold, actor: str) -> Dict[str, Any]:
    """cg32 — undo a set-aside pass: every finding it set aside that is STILL set aside by it comes
    back to Needs you, pinned (a person's restore — the policy never sets it aside again), then
    the `activity_undone` marker. Called with the write lock held."""
    if any(u.get("group_id") == g["group_id"] for u in fold.undo_events):
        return {"group_id": g["group_id"], "undone": 0, "reason": "already undone"}
    ids = sorted(pid for pid, m in fold.set_aside.items() if m.get("activity") == g["group_id"])
    now = datetime.now(timezone.utc).isoformat()
    try:
        was = _describe(g, by_id, fold, {}, {})["title"]
    except Exception:  # noqa: BLE001
        was = None
    if ids:
        s.append_events([{"kind": "proposal_restored", "actor": actor, "payload": {
            "proposal_ids": ids, "actor": actor, "by_person": True, "at": now,
            "undo_of": g["group_id"]}}])
    s.purge_events([], "activity_undone", {
        "group_id": g["group_id"], "proposal_ids": [], "actor": actor, "at": now,
        "event_count": 0, "restored": len(ids), **({"title": was} if was else {})})
    _deferred.rebuild_or_defer(S, "activity", proposals=ids)
    return {"group_id": g["group_id"], "undone": len(ids), "proposal_ids": ids}


def _undo_identity(S, s, g: Dict, by_id: Dict, fold: logfold.Fold, actor: str) -> Dict[str, Any]:
    """CG 2.8 — undo a partial-name fold pass (canongraph/partial_names.py): PURGE its merge
    events (the merged nodes come back as they were), keep its `names_folded` record so the pass
    never folds those pairs again, append the `activity_undone` marker and rebuild. Called with
    the write lock held."""
    if any(u.get("group_id") == g["group_id"] for u in fold.undo_events):
        return {"group_id": g["group_id"], "undone": 0, "reason": "already undone"}
    merges = [e for e in g["event_ids"] if (by_id.get(e) or {}).get("kind") == "merge"]
    try:
        was = _describe(g, by_id, fold, {}, {})["title"]
    except Exception:  # noqa: BLE001
        was = None
    # cg80: the questions the pass answered come back to Needs you, PINNED (a person's restore —
    # no pass sets them aside again); the merged pairs are never merged automatically again
    back = sorted(pid for pid, m in fold.set_aside.items() if m.get("activity") == g["group_id"])
    if back:
        s.append_events([{"kind": "proposal_restored", "actor": actor, "payload": {
            "proposal_ids": back, "actor": actor, "by_person": True,
            "at": datetime.now(timezone.utc).isoformat(), "undo_of": g["group_id"]}}])
    removed = s.purge_events(merges, "activity_undone", {
        "group_id": g["group_id"], "proposal_ids": [], "actor": actor,
        "at": datetime.now(timezone.utc).isoformat(), "event_count": len(merges),
        **({"title": was} if was else {}), **({"restored": len(back)} if back else {})})
    _deferred.rebuild_or_defer(S, "activity", **({"proposals": back} if back else {}))
    return {"group_id": g["group_id"], "undone": removed, "proposal_ids": back}


def undo_merge(S, group_id: str, merge_event_id: int, actor: str) -> Dict[str, Any]:
    """cg80 review I5 — undo ONE automatic merge of a self-resolve pass, keeping the others: purge
    that `merge` event (the two records come back as they were), bring back the question it
    answered (pinned), and append an `activity_undone` marker naming the pair (`pairs`), so no
    automatic path joins those two records again (selfresolve.Context.kept_apart). The pass's
    entry stays in Activity with its remaining merges."""
    s = S._store()
    if not hasattr(s, "purge_events"):
        raise ValueError("undo needs the embedded store (this backend cannot purge events)")
    eid = int(merge_event_id)
    with _deferred.section(S, s):
        events = lean_events(s)        # cg230: no document text; a heavy row is read when asked
        fold = logfold.fold(events)
        by_id = FullById(s, events)
        g = next((x for x in groups(events, fold) if x["group_id"] == group_id), None)
        if g is None or g["kind"] != "identity":
            raise ValueError(f"no automatic-merge activity {group_id!r}")
        ev = by_id.get(eid)
        if not ev or ev.get("kind") != "merge" or eid not in g["event_ids"]:
            raise ValueError("that merge is not in this entry (undone already?)")
        pair = _pair_for(g, by_id, eid)
        back = sorted(pid for pid in (pair.get("proposals") or [])
                      if (fold.set_aside.get(pid) or {}).get("activity") == group_id)
        now = datetime.now(timezone.utc).isoformat()
        if back:
            s.append_events([{"kind": "proposal_restored", "actor": actor, "payload": {
                "proposal_ids": back, "actor": actor, "by_person": True, "at": now,
                "undo_of": group_id}}])
        title = f"the merge of “{pair.get('short')}” into “{pair.get('long')}”"
        removed = s.purge_events([eid], "activity_undone", {
            "group_id": f"{group_id}#m{eid}", "proposal_ids": [], "actor": actor, "at": now,
            "event_count": 1, "title": title,
            "pairs": [{k: pair[k] for k in ("entity_type", "short", "long", "evidence")
                       if k in pair}],
            **({"restored": len(back)} if back else {})})
    _deferred.rebuild_or_defer(S, "activity", **({"proposals": back} if back else {}))
    return {"group_id": group_id, "undone": removed, "proposal_ids": back,
            "merge_event_id": eid}


def _pair_for(g: Dict, by_id: Dict, eid: int) -> Dict[str, Any]:
    """The `names_folded` pair a merge event of the group stands for."""
    for e in g["event_ids"]:
        fe = by_id.get(e) or {}
        if fe.get("kind") != "names_folded":
            continue
        p = fe.get("payload") or {}
        ids = [int(x) for x in p.get("fold_event_ids") or []]
        pairs = p.get("pairs") or []
        if eid in ids and ids.index(eid) < len(pairs):
            return dict(pairs[ids.index(eid)])
    mp = (by_id.get(eid) or {}).get("payload") or {}
    return {"entity_type": mp.get("entity_type"), "short": mp.get("loser_key"),
            "long": mp.get("winner_key"), "evidence": mp.get("evidence") or []}


def identity_merges(g: Dict, by_id: Dict) -> List[Dict[str, Any]]:
    """The merges of a self-resolve entry still in the log, each undoable on its own."""
    out = []
    for e in g["event_ids"]:
        ev = by_id.get(e) or {}
        if ev.get("kind") != "merge":
            continue
        pr = _pair_for(g, by_id, e)
        out.append({"event_id": e, "entity_type": pr.get("entity_type"),
                    "loser": pr.get("short"), "winner": pr.get("long"),
                    "kind": pr.get("kind"), "reason": pr.get("reason")})
    return out


_MOVED = "the log moved while undoing — try again"


def undo(S, group_id: str, actor: str) -> Dict[str, Any]:
    """Undo one activity group. The undo is planned from a read of the log and applied only if
    the log has not moved since; a background pass finishing in between used to send the person
    "try again". It is tried again here, a few times, before saying so (cg92)."""
    import time as _time
    for attempt in range(4):
        try:
            return _undo_once(S, group_id, actor)
        except ValueError as e:
            if str(e) != _MOVED or attempt == 3:
                raise
            _time.sleep(0.15 * (attempt + 1))
    raise ValueError(_MOVED)                              # not reached


def _undo_once(S, group_id: str, actor: str) -> Dict[str, Any]:
    """Purge one group's accepted facts and decisions; append the marker; rebuild."""
    s = S._store()
    if not hasattr(s, "purge_events"):
        raise ValueError("undo needs the embedded store (this backend cannot purge events)")
    with _deferred.section(S, s):
        # cg262: the head the plan was read at, from the LOG - the lean copy leaves the figures
        # out (cg241), so the fold's head stops at the last non-figure event, and a log that ends
        # in figures never matched it: every undo said "the log moved"
        head0 = s.head_event_id()
        events = lean_events(s)        # cg230: no document text; a heavy row is read when asked
        fold = logfold.fold(events)
        by_id = FullById(s, events)
        g = next((x for x in groups(events, fold) if x["group_id"] == group_id), None)
        if g is None:
            raise ValueError(f"no activity group {group_id!r}")
        if g["kind"] == "identity":
            return _undo_identity(S, s, g, by_id, fold, actor)
        if g["kind"] == "set_aside":
            return _undo_set_aside(S, s, g, by_id, fold, actor)
        if g["kind"] == "agent_review":
            agent_group = g
        else:
            agent_group = None
        veto_marker = g["first_event_id"] if g["kind"] == "veto" else None
        admission_res = (_undo_admission(S, s, g, by_id, fold, actor)
                         if g["kind"] in ("admission", "rebuild") else None)
        if agent_group is not None:
            admission_res = None
        elif admission_res is None and veto_marker is None:
            if g["kind"] not in ("extract", "sweep", "review", "agent", "known"):
                raise ValueError(f"a {g['kind']} entry has nothing to undo")
            t = _undo_targets(g, by_id, fold)
            if not t["event_ids"]:
                return {"group_id": group_id, "undone": 0, "proposal_ids": [],
                        "reason": "nothing in this group is still in the graph"}
    if agent_group is not None:
        from .agent_review import undo_run
        return undo_run(S, agent_group, actor)
    if admission_res is not None:
        if not admission_res.get("reason"):
            _deferred.rebuild_or_defer(S, "activity")
        return admission_res
    if veto_marker is not None:
        # Undo a VETO: put the demoted tentative facts back exactly (engine.restore_vetoed —
        # it takes the write lock itself and re-checks everything under it).
        from .engine import restore_vetoed
        return restore_vetoed(S, veto_marker, group_id, actor)
    with _deferred.section(S, s):
        if s.head_event_id() != head0 or (fold.head or 0) > head0:
            raise ValueError(_MOVED)
        # The undone entry's OWN sentence, captured before its events are purged — the feed then
        # reads "Undid: Added 17 facts from Overview.md", not an internal group id (gap 7).
        try:
            docs = {d["doc_id"]: d.get("source") or d["doc_id"] for d in s.current_documents()}
            was = _describe(g, by_id, fold, docs, {})["title"]
        except Exception:  # noqa: BLE001
            was = None
        marker = {"group_id": group_id, "proposal_ids": t["proposal_ids"], "actor": actor,
                  "at": datetime.now(timezone.utc).isoformat(), "event_count": len(t["event_ids"]),
                  **({"title": was} if was else {})}
        removed = s.purge_events(t["event_ids"], "activity_undone", marker)
    _deferred.rebuild_or_defer(S, "activity", proposals=t["proposal_ids"])
    return {"group_id": group_id, "undone": removed, "proposal_ids": t["proposal_ids"]}
