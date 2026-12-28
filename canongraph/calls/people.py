"""Who was on the call, against who the memory already knows.

EXACT OR ALIAS ONLY, NEVER A GUESS. A speaker is matched to an existing person when their whole
name is one of that person's surface forms (their name, their identity key, a recorded alias —
the same dictionary the linker uses for passages). A name that belongs to two entities is reported
`ambiguous` and links to neither; a name nobody has is simply unresolved. Nothing here writes: a
person who is not in the memory yet stays a name on the call (the extraction pass may propose
them, and a person decides), and two people are never merged because their names look alike.

An organisation comes from the label ("Dana Kline (Harbor Foods)") or, failing that, the e-mail
domain ("dana@harborfoods.example" -> "harborfoods"). A free-mail domain says nothing about an
employer and is ignored. A domain resolves to an existing organisation only when it is that
organisation's name with the spaces taken out.
"""
from __future__ import annotations

import re
from typing import Any, Dict, List, Optional

from .. import linker

FREE_MAIL = {"gmail", "googlemail", "outlook", "hotmail", "live", "yahoo", "icloud", "me", "aol",
             "proton", "protonmail", "msn", "gmx", "fastmail", "hey"}


def domain_label(email: Optional[str]) -> Optional[str]:
    """"dana@harborfoods.example" -> "harborfoods"; None for free mail / no address."""
    if not email or "@" not in email:
        return None
    host = email.rsplit("@", 1)[1].lower().strip(".")
    parts = host.split(".")
    if len(parts) < 2:
        return None
    label = parts[-2] if len(parts[-1]) > 1 and len(parts) >= 2 else parts[0]
    if len(parts) >= 3 and parts[-2] in ("co", "com", "org", "ac", "gov") and len(parts[-1]) == 2:
        label = parts[-3]
    return None if label in FREE_MAIL else label


def _whole(matches, text: str):
    """The match that covers all of `text` (ignoring edge punctuation), else None."""
    t = text.strip()
    for m in matches:
        if m.surface.strip().casefold() == t.casefold():
            return m
    return None


def _org_by_domain(d, label: str) -> Optional[str]:
    hits = {eid for toks, ids in d.forms.items() for eid in ids
            if d.types.get(eid) == "organization" and "".join(toks) == label}
    return next(iter(hits)) if len(hits) == 1 else None


def resolve_participants(d, participants: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """Each participant dict with `match` ('exact' | 'ambiguous' | None), `entity_id`,
    `entity_type`, and the organisation it names (`org`, `org_domain`, `org_entity_id`)."""
    out: List[Dict[str, Any]] = []
    for p in participants:
        row = dict(p)
        row.update({"match": None, "entity_id": None})
        name = str(p.get("name") or "").strip()
        if d is not None and name:
            m = _whole(linker.link_query(name, d), name)
            if m is not None:
                people = [e for e in m.entity_ids if d.types.get(e) == "person"]
                if len(people) == 1 and len(m.entity_ids) == 1:
                    row.update({"match": "exact", "entity_id": people[0], "entity_type": "person"})
                elif m.entity_ids:
                    row["match"] = "ambiguous"
                    row["candidates"] = list(m.entity_ids)[:5]
        label = domain_label(p.get("email"))
        if label:
            row["org_domain"] = label
        org = p.get("org")
        if d is not None and org:
            m = _whole(linker.link_query(org, d), org)
            if m is not None and len(m.entity_ids) == 1:
                row["org_entity_id"] = m.entity_ids[0]
        elif d is not None and label:
            oid = _org_by_domain(d, label)
            if oid:
                row["org_entity_id"] = oid
        out.append(row)
    return out
