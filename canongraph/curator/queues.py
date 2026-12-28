"""Two queues (cg34): DOUBTS for the curator, NEEDS YOU for the person.

The owner: "input should still be there for the user but just where it is actual conflicts that
need input, not something the AI should be able to figure out."

With the curator ON for a memory, an undecided item is a QUESTION FOR THE PERSON only when the
curator has read it and held it:
  (a) a genuine disagreement the dates, reliability and documents cannot settle,
  (b) a material item (above the materiality bar),
  (c) an item the curator marked unsure after reading the full context,
  (d) a schema change (always the person's to accept — the curator files or recommends it),
  and anything in a stratum whose audited agent accuracy fell below the bar (paused).
Everything else undecided is a DOUBT — the curator's queue. By default nothing reaches Needs you
until the curator has looked at it.

Graph 2.0 D2 (canongraph/spine.py), FIX ROUND 1 I2: a finding that can only ever add to
MENTIONS — an entity of a type that is not in the memory's spine, a relationship that is not a
spine relation — is HANDLED, not hidden: the review-volume pass (autonomy/volume.py
`mention_pass`) accepts it as a mention-level fact when its evidence passes the gates, or sets it
aside ("Set aside", decidable, restored when it earns a place). Until that pass has run it is
routed like any finding, so every count here equals its list. A merge / alias about non-spine
names is an identity decision like any other (the curator's doubts with the curator on).
Conflicts about mentions are counted apart (`conflicts_mentions`), exactly as the conflicts list
filters them (conflicts/service.py `about_mention`).

With the curator OFF (the default, or no agent available) everything undecided is the person's,
exactly as before: the split never hides work from anyone.
"""
from __future__ import annotations

from typing import Any, Dict, Iterable, Optional, Set

PERSON, DOUBTS = "person", "doubts"


def enabled(S) -> bool:
    """Is the two-queue split on for the active memory (the person turned the curator on)?"""
    try:
        from .store import CuratorStore
        return bool(CuratorStore(getattr(S._resolved(), "data_dir", None)).settings()
                    .get("enabled"))
    except Exception:  # noqa: BLE001 - no data dir, no store: one queue
        return False


def held_ids(fold) -> Dict[str, Dict[str, Any]]:
    """item id -> the agent's LATEST decision, for items it held or was unsure of (not applied).
    A conflict group's decision (`cfg:…`) is spread onto each member conflict id."""
    out: Dict[str, Dict[str, Any]] = {}
    for iid, p in fold.agent_reviews.items():
        if p.get("applied"):
            continue
        out[iid] = p
        for m in p.get("member_ids") or []:
            out[m] = p
    return out


def reviewed_ids(fold) -> Set[str]:
    out: Set[str] = set()
    for iid, p in fold.agent_reviews.items():
        out.add(iid)
        out.update(p.get("member_ids") or [])
    return out


def route_proposal(row: Dict[str, Any], fold, on: bool, spec=None) -> str:
    """PERSON or DOUBTS. (`spec` is accepted for older callers; a finding about mentions is routed
    like any other until the mention pass handles it — I2: nothing waits where no list shows it.)"""
    if not on:
        return PERSON
    pid = row.get("proposal_id")
    p = fold.agent_reviews.get(pid)
    if p is not None and not p.get("applied"):
        return PERSON
    return DOUBTS


def route_conflict(c: Dict[str, Any], held: Dict[str, Dict[str, Any]], on: bool) -> str:
    if not on:
        return PERSON
    return PERSON if c.get("id") in held else DOUBTS


def split_rows(rows: Iterable[Dict[str, Any]], fold, on: bool, queue: Optional[str],
               S_store=None):
    """`rows` filtered to `queue` (person | doubts | None = both), each annotated with `queue`."""
    out = []
    for r in rows:
        q = route_proposal(r, fold, on) if (r.get("status") or "pending") == "pending" else None
        if q is not None:
            r["queue"] = q
        if queue in (PERSON, DOUBTS) and q != queue:
            continue
        out.append(r)
    return out


def counts(S) -> Dict[str, Any]:
    """{enabled, person, doubts, conflicts_person, conflicts_doubts} for the active memory."""
    from ..autonomy.logfold import cached
    s = S._store()
    fold = cached(s)
    on = enabled(S)
    pending = []
    try:
        pending = s.query("SELECT proposal_id FROM proposal WHERE status = 'pending'")
    except Exception:  # noqa: BLE001
        pass
    routed = [route_proposal(r, fold, on) for r in pending]
    person = sum(1 for q in routed if q == PERSON)
    out = {"enabled": on, "person": person, "doubts": sum(1 for q in routed if q == DOUBTS)}
    try:
        from ..conflicts import service as _cs
        with _cs.any_stale():
            idx = (_cs._read_index(S) if _cs.enabled() else None) or {}
        held = held_ids(fold)
        cp = cd = cm = 0
        about = _cs.about_mention(S)
        for c in idx.get("conflicts") or []:
            if c.get("status") != "open" or c.get("verdict") != "conflict":
                continue
            if about(c):
                # D2 / I1: a disagreement about a mention — out of the default list and of these
                # counts alike; the list's "about mentions" filter shows exactly these
                cm += 1
                continue
            if route_conflict(c, held, on) == PERSON:
                cp += 1
            else:
                cd += 1
        out.update(conflicts_person=cp, conflicts_doubts=cd, conflicts_mentions=cm)
    except Exception:  # noqa: BLE001
        out.update(conflicts_person=None, conflicts_doubts=None)
    # cg39 — ONE number for "how many doubts does the curator have": the findings AND the
    # conflicts it has not read. The banner, the Home line and the health row all show this; the
    # per-screen slices (`doubts` = findings, `conflicts_doubts` = conflicts) stay for the lists.
    out["doubts_total"] = out["doubts"] + int(out.get("conflicts_doubts") or 0)
    return out
