"""cg119 - put back for review the prose relations the local tagger had auto-accepted before cg104
held them.

Before cg104 a relation the bundled tagger (GLiNER2) read in prose was written to the graph when the
policy allowed. A blind sample found 29 of 100 such edges right, so new ones are HELD
(`spotter.PROSE_RELATION_HELD`). Edges accepted before that change are still live in existing
projects. This is the one-time, per-project step that takes them back to the state the new default
would have left them in: pending, and (because the policy now holds them) set aside as unclear.

HOW IT DEMOTES. Through the existing veto path (`engine.apply_vetoes` / `engine.restore_vetoed`): the
fact and its acceptance are purged, ONE `fact_vetoed` marker carries them verbatim, the proposals are
pending again, and the marker is an Activity entry ("N links from the old tagger were put back for
review") whose Undo puts every one back exactly. Nothing else is deleted or rewritten.
`legacy_prose` on that marker makes `features` read the proposal as held, so the policy does not
accept it again until a second independent source states it.

ONE RUN PER PROJECT. A `legacy_prose_reviewed` event (non-materializing, like `consent_changed`: a
build that does not know it skips it on replay) records that the pass ran, with the counts. After
it, the pass never runs again, so an Undo is final.

WHAT IT TOUCHES: a relationship, accepted by `policy:auto-accept` (auto or tentative), whose proposal
was made by the tagger from prose (`signals.extractor == "gliner2"`, no table cell, no coreference),
that no other reading states (no table, pattern or agent mention of the same claim) and that has no
second independent source (what the policy calls corroborated). Anything else is left, and counted
with its reason: a person's accept, edit or spot-check, a table, Reading, pattern or agent edge, a
second source, a project imported from an archive, or provenance that does not say.
"""
from __future__ import annotations

import json
import logging
import os
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional

from .. import deferred as _deferred
from ..events_view import FullById, lean_events

_log = logging.getLogger("canongraph")

KIND = "legacy_prose_reviewed"
VERSION = 1
ACTOR = "policy:legacy-prose"
AUTO_ACTOR = "policy:auto-accept"

# the reasons an edge is left, in plain words (the keys are what the counts are filed under)
LEFT = {
    "not_from_prose": "made by a table, Reading, a pattern or an agent, not by the tagger from prose",
    "person": "a person accepted, edited or confirmed it",
    "second_source": "a second independent source or another reading states it too",
    "unclear": "how it was accepted is not recorded clearly enough to be sure",
    "imported": "this project was imported from an archive",
    "already_reviewed": "already put back, or undone by a person",
    "not_automatic": "not accepted automatically",
}


def enabled() -> bool:
    return (os.getenv("CG_LEGACY_PROSE") or "").strip().lower() not in ("0", "off", "false", "no")


def title(n: int) -> str:
    return (f"{n} link{'s' if n != 1 else ''} from the old tagger "
            f"{'were' if n != 1 else 'was'} put back for review")


# ── validation (registered in autonomy/events.py) ───────────────────────────────────────────

def validate(store, entity_type, entity_key, payload) -> None:
    if not isinstance(payload, dict):
        raise ValueError(f"{KIND} payload must be an object")
    if not isinstance(payload.get("version"), int) or isinstance(payload.get("version"), bool):
        raise ValueError(f"{KIND} requires payload.version (an integer)")
    for k in ("actor", "at"):
        if not isinstance(payload.get(k), str) or not payload[k].strip():
            raise ValueError(f"{KIND} requires payload.{k} (a non-empty string)")
    n = payload.get("demoted")
    if not isinstance(n, int) or isinstance(n, bool) or n < 0:
        raise ValueError(f"{KIND} requires payload.demoted (a count)")
    left = payload.get("left", {})
    if not isinstance(left, dict) or not all(isinstance(v, int) and not isinstance(v, bool)
                                             for v in left.values()):
        raise ValueError(f"{KIND} payload.left must map a reason to a count")


# ── the plan: a pure read ───────────────────────────────────────────────────────────────────

def _ran(S) -> Optional[Dict[str, Any]]:
    """The recorded run (the first), or None."""
    try:
        for r in S._store().query("SELECT payload FROM event_log WHERE kind=? ORDER BY event_id",
                                  (KIND,)):
            p = r["payload"]
            p = json.loads(p) if isinstance(p, str) else p
            if isinstance(p, dict):
                return p
    except Exception:  # noqa: BLE001
        _log.debug("could not read %s events", KIND, exc_info=True)
    return None


def _imported(S) -> bool:
    try:
        from ..profile import read_profile_meta
        dd = S._resolved().data_dir
        return bool(dd and (read_profile_meta(dd) or {}).get("imported_from"))
    except Exception:  # noqa: BLE001
        return False


def _is_prose(p: Dict) -> Optional[bool]:
    """True: made by the tagger from prose. False: made some other way. None: not recorded."""
    sig = p.get("signals")
    if not isinstance(sig, dict) or not sig.get("extractor"):
        return None
    if sig["extractor"] != "gliner2" or p.get("origin") != "document_extraction":
        return False
    if sig.get("cell_cited") or sig.get("table"):
        return False
    return True


def plan(S, events: Optional[List[Dict]] = None, fold=None) -> Dict[str, Any]:
    """{demote: [pid], left: {reason: n}, edges: n} - nothing is written."""
    from .features import Context
    from .logfold import fold as _fold
    from .trust import AUTO, TENTATIVE, resolution_trust
    s = S._store()
    events = events if events is not None else lean_events(s)
    f = fold or _fold(events)
    out: Dict[str, Any] = {"demote": [], "left": {}, "edges": 0}

    def leave(why: str) -> None:
        out["left"][why] = out["left"].get(why, 0) + 1

    imported = _imported(S)
    # the same claim proposed again by another reading (a pattern, a table row, an agent) is one
    # content-addressed proposal in the fold: the repeat creations are only in the log
    also: Dict[str, set] = {}
    for e in events:
        if e.get("kind") == "proposal_created":
            pl = e.get("payload") or {}
            x = (pl.get("signals") or {}).get("extractor")
            if x and pl.get("proposal_id"):
                also.setdefault(pl["proposal_id"], set()).add(x)
    ctx = None
    for pid, res in sorted(f.resolutions.items(), key=lambda kv: kv[1]["event_id"]):
        if res.get("status") != "accepted" or pid not in f.fact_for:
            continue
        p = f.proposals.get(pid) or {}
        if (p.get("change") or {}).get("kind") != "relationship" or \
                (f.fact_for[pid].get("kind") != "relationship"):
            continue
        out["edges"] += 1
        prose = _is_prose(p)
        if prose is False:
            leave("not_from_prose")
            continue
        if imported:
            leave("imported")
            continue
        if pid in f.vetoed or pid in f.undone:
            leave("already_reviewed")
            continue
        if not res.get("auto_accepted"):
            leave("person")
            continue
        trust = resolution_trust(f, pid)
        if trust not in (AUTO, TENTATIVE):
            leave("person")                      # confirmed, or an agent's own acceptance
            continue
        if prose is None or ((res.get("_prov") or {}).get("actor") != AUTO_ACTOR) or \
                (p.get("signals") or {}).get("basis") == "coref":
            leave("unclear")
            continue
        if ctx is None:
            ctx = Context(S, s)
            ctx.fold = f
        try:
            feats = ctx.features(pid)
        except Exception:  # noqa: BLE001 - unreadable: left, never guessed
            leave("unclear")
            continue
        others = ({x for c in feats.get("claims") or [] for x in c.get("extractors") or []}
                  | also.get(pid, set())) - {"gliner2"}
        if feats.get("corroborated") or others:
            leave("second_source")
            continue
        out["demote"].append(pid)
    return out


def summary(pl: Dict[str, Any]) -> Dict[str, Any]:
    return {"would_demote": len(pl["demote"]), "left": dict(pl["left"]),
            "left_total": sum(pl["left"].values()), "edges": pl["edges"],
            "left_reasons": {k: LEFT[k] for k in pl["left"]}}


# ── busy checks ─────────────────────────────────────────────────────────────────────────────

def import_running(S) -> bool:
    """A document import (or its reading) is queued or running in this project."""
    try:
        js = S._job_store()
        c = js.counts()
        return bool((c.get("queued") or 0) + (c.get("running") or 0)) or js.imports_pending() > 0
    except Exception:  # noqa: BLE001 - cannot tell: do not run now
        return True


# ── the one run ─────────────────────────────────────────────────────────────────────────────

def run(S, dry_run: bool = False) -> Dict[str, Any]:
    """Counts only when `dry_run`. Otherwise demote once per project and record it. Never raises
    for a state it can name; returns `{state: done|skipped|ran|dry_run, ...}`."""
    from ..spotter import prose_relations_auto
    ran = _ran(S)
    if ran is not None:
        return {"state": "done", "demoted": ran.get("demoted", 0), "left": ran.get("left") or {},
                "at": ran.get("at")}
    if not enabled():
        return {"state": "skipped", "reason": "switched off (CG_LEGACY_PROSE=off)"}
    if prose_relations_auto():
        return {"state": "skipped", "reason": "CG_TAGGER_RELATIONS=auto keeps these links"}
    if dry_run:
        return {"state": "dry_run", **summary(plan(S))}
    if os.getenv("CG_READ_ONLY") == "1" or not hasattr(S._store(), "purge_events"):
        return {"state": "skipped", "reason": "read-only"}
    if import_running(S):
        return {"state": "skipped", "reason": "an import is running", "retry": True}
    return _apply(S)


def _apply(S) -> Dict[str, Any]:
    from .engine import append_log_only
    from .logfold import fold as _fold
    s = S._store()
    now = datetime.now(timezone.utc).isoformat()
    pids: List[str] = []
    left: Dict[str, int] = {}
    with _deferred.section(S, s):
        if _ran(S) is not None:                                  # another process got here first
            return {"state": "done"}
        events = lean_events(s)
        f = _fold(events)
        pl = plan(S, events, f)
        left = dict(pl["left"])
        by_id = FullById(s, events)
        purge, restore, doubts, docs = [], [], [], set()
        for pid in pl["demote"]:
            fact, res = f.fact_for.get(pid), f.resolutions.get(pid)
            if fact is None or res is None:
                continue
            for e in (fact, res):
                purge.append(e["event_id"])
                src = by_id[e["event_id"]]
                restore.append({"kind": src["kind"], "entity_type": src.get("entity_type"),
                                "entity_key": src.get("entity_key"), "payload": src["payload"]})
            up = f.upgrades.get(pid)
            if up:
                purge.append(up["event_id"])
            pids.append(pid)
            doubts.append({"proposal_id": pid,
                           "why": "read in prose by the local tagger alone, before such links "
                                  "were held"})
            docs |= {e.get("doc_id") for e in (f.proposals.get(pid) or {}).get("evidence") or []
                     if isinstance(e, dict) and e.get("doc_id")}
        if pids:
            s.purge_events(purge, "fact_vetoed", {
                "actor": ACTOR, "legacy_prose": True, "proposal_ids": pids, "restore": restore,
                "doubts": doubts, "doc_ids": sorted(docs), "at": now, "title": title(len(pids))})
    if pids:
        _deferred.rebuild_or_defer(S, "veto", force=True, proposals=pids)
    append_log_only(S, [{"kind": KIND, "actor": ACTOR, "payload": {
        "version": VERSION, "actor": ACTOR, "at": now, "demoted": len(pids), "left": left}}])
    return {"state": "ran", "demoted": len(pids), "left": left,
            "title": title(len(pids)) if pids else None}
