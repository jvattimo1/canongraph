""""Older — may be out of date": a document well behind the newest documents about the same things.

THE RULE. A dated document D is badged OLDER when some other dated document N that shares at
least one named entity with D (the chunk→entity `mention` table: the linker's matches, the
extractor's evidence) is dated at least OLDER_MONTHS (12) after it, measured between the date
INTERVALS — N's first month minus D's last month — so a year-precise "2025" is never called older
than "Mar 2026" on the strength of its imprecision.

WHY THIS RULE
  * Relative to the memory, never to the calendar: a 2021 archive is not "out of date" on its
    own, only when the memory also holds something newer about the same company. No clock is read.
  * Relative to documents about the SAME things, so a 2019 contract about one supplier is not
    badged because of a 2026 board deck about something else — the badge is a claim that newer
    information on this subject exists, and the sentence names what it shares and how much newer.
  * 12 months (CG 2.7; was 18): one annual reporting cycle. A memory that keeps receiving new
    material is behind on a subject after a year; last quarter's board deck next to this
    quarter's is not badged. Override with CG_OLDER_MONTHS.
  * A document with no mentions yet (its extraction has not run) is compared with the memory's
    newest dated document instead — the same threshold, and the sentence says "in this memory".
  * Undated documents are never badged and never make another document older.

The badge is NOT the rule for which VALUE is current — docdates/recency.py decides that (the newer
source wins at ANY gap when the two intervals do not overlap and the property can change). This
gap also bounds the ranking's out-of-date rule (rank.py) and orders flows measured over an
unstated period (recency.decide).

Facts are never hidden by the badge; it is information (Library, citations, fact cards) and a
signal to ranking only through the date itself (rank.py).
"""
from __future__ import annotations

import os
from typing import Any, Dict, List, Optional, Set

from .parse import ym

OLDER_MONTHS_DEFAULT = 12
_NOT_SUBJECTS = ("metric", "dataset", "document", "topic", "date", "money", "percent")
_PREFER = ("organization", "company", "project", "product", "person")


def older_months() -> int:
    raw = os.getenv("CG_OLDER_MONTHS")
    try:
        v = int(raw) if raw not in (None, "") else OLDER_MONTHS_DEFAULT
    except ValueError:
        v = OLDER_MONTHS_DEFAULT
    return v if v > 0 else OLDER_MONTHS_DEFAULT


def superseded_by_date(da, db) -> Optional[str]:
    """Out-of-date ordering of two document date intervals ((from, to) month ordinals):
    'a_then_b' when b starts at least `older_months()` after a ends, 'b_then_a' for the reverse,
    None when either is undated or they are closer than that — the gap that badges a document
    "older". Since CG 2.7 this is NOT the newer-source-wins rule (docdates/recency.py decides that
    at any gap): it is the ranking's out-of-date rule (rank.py) and recency's flow guard."""
    if not da or not db:
        return None
    gap = older_months()
    if db[0] - da[1] >= gap:
        return "a_then_b"
    if da[0] - db[1] >= gap:
        return "b_then_a"
    return None


def _doc_entities(store) -> Dict[str, Set[str]]:
    out: Dict[str, Set[str]] = {}
    try:
        rows = store.query("SELECT DISTINCT m.doc_id AS doc_id, m.entity_id AS entity_id, "
                           "e.entity_type AS entity_type FROM mention m JOIN entity e "
                           "ON e.entity_id = m.entity_id")
    except Exception:  # noqa: BLE001 - no mention table (server backend): memory-wide rule
        return out
    for r in rows:
        if (r.get("entity_type") or "") in _NOT_SUBJECTS:
            continue
        out.setdefault(r["doc_id"], set()).add(r["entity_id"])
    return out


def _names(store, ids) -> Dict[str, Dict[str, Any]]:
    if not ids:
        return {}
    try:
        rows = store.entities_by_ids(list(ids))
    except Exception:  # noqa: BLE001
        return {}
    out = {}
    for e in rows:
        props = e.get("properties") or {}
        if isinstance(props, str):
            import json
            props = json.loads(props)
        out[e["entity_id"]] = {"name": props.get("name") or e.get("natural_key"),
                               "type": e.get("entity_type")}
    return out


def gap_words(months: int) -> str:
    if months >= 24:
        y = round(months / 12)
        return f"{y} years"
    if months >= 12:
        return "over a year" if months >= 13 else "a year"
    return f"{months} month{'s' * (months != 1)}"


def badges(store, dates: Dict[str, Optional[Dict]]) -> Dict[str, Dict[str, Any]]:
    """{doc_id: {older: True, months_behind, newest: {doc_id, display}, about?, sentence}} for
    every badged document; documents that are not older are absent."""
    threshold = older_months()
    dated = {d: v for d, v in dates.items() if v}
    if len(dated) < 2:
        return {}
    ents = _doc_entities(store)
    by_entity: Dict[str, List[str]] = {}
    for d, es in ents.items():
        if d in dated:
            for e in es:
                by_entity.setdefault(e, []).append(d)
    newest_all = max(dated, key=lambda d: (dated[d]["from_month"], dated[d]["to_month"], d))
    out: Dict[str, Dict[str, Any]] = {}
    pending_names: Dict[str, str] = {}
    for d, v in dated.items():
        mine = ents.get(d) or set()
        best = None                      # (from_month, other_doc, shared_entity)
        if mine:
            for e in mine:
                for o in by_entity.get(e, ()):
                    if o == d:
                        continue
                    f = dated[o]["from_month"]
                    if best is None or f > best[0] or (f == best[0] and o < best[1]):
                        best = (f, o, e)
        else:
            o = newest_all
            if o != d:
                best = (dated[o]["from_month"], o, None)
        if best is None:
            continue
        gap = best[0] - v["to_month"]
        if gap < threshold:
            continue
        info = {"older": True, "months_behind": gap,
                "newest": {"doc_id": best[1], "display": dated[best[1]].get("display")}}
        if best[2]:
            pending_names[d] = best[2]
            # the shared entity the newer document names most prominently: prefer an org/project
            shared = mine & (ents.get(best[1]) or set())
            info["_shared"] = sorted(shared)
        out[d] = info
    names = _names(store, {e for i in out.values() for e in i.get("_shared", [])})
    for d, info in out.items():
        shared = info.pop("_shared", None)
        about = None
        if shared:
            ranked = sorted(shared, key=lambda e: (
                _PREFER.index(names.get(e, {}).get("type")) if names.get(e, {}).get("type")
                in _PREFER else len(_PREFER), len(by_entity.get(e, ())) * -1, e))
            about = names.get(ranked[0], {}).get("name")
            if about:
                info["about"] = about
        v = dated[d]
        where = f"the newest documents about {about}" if about else \
            "the newest documents in this memory"
        info["sentence"] = (f"Dated {v.get('display')} — {gap_words(info['months_behind'])} older "
                            f"than {where} ({info['newest']['display']}).")
    return out


def age_label(d: Optional[Dict]) -> Optional[str]:
    if not d:
        return None
    y, m = ym(d["to_month"])
    return f"{y:04d}-{m:02d}"
