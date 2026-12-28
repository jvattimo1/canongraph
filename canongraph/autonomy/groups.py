"""Needs you, grouped (cg32): the pending findings by (kind, type, document), so a person decides a
PATTERN once — "every `person` finding from the board pack" — after reading a sample of it.

D13 still holds: a group decision is a decision about a set the person can SEE and COUNT. The group
carries its explicit `ids` (the app sends them, in chunks of the bulk cap, to the ordinary
`/v1/proposals/accept|reject`), a deterministic sample (hash order — the same sample on every load)
with the quotes, and the count. Findings that dispute a held value, dated histories, identity and
schema decisions, and acceptances a person undid are never in a group's `ids`: they are listed as
`one_by_one` — each is its own decision (autonomy/agent_review.HOLD_CATEGORIES).
"""
from __future__ import annotations

import hashlib
import os
from typing import Any, Dict, List, Optional


def _rank(pid: str) -> str:
    return hashlib.sha256(f"canongraph-group-sample|{pid}".encode()).hexdigest()


def groups(S, sample: int = 3, min_size: int = 1, limit: int = 200,
           kind: Optional[str] = None) -> Dict[str, Any]:
    from .agent_review import HOLD_CATEGORIES
    from .features import Context
    from .needs import Needs
    s = S._store()
    rows = s.proposals(status="pending", limit=10 ** 7)
    ctx = Context.shared(S)
    nd = Needs(S, ctx=ctx)
    docs = {}
    try:
        for d in s.current_documents():
            docs[d["doc_id"]] = os.path.basename(str(d.get("source") or d["doc_id"]))
    except Exception:  # noqa: BLE001
        pass
    out: Dict[tuple, Dict[str, Any]] = {}
    for r in rows:
        ch = r.get("change") or {}
        k = ch.get("kind")
        if kind and k != kind:
            continue
        d0 = next((e.get("doc_id") for e in r.get("evidence") or [] if isinstance(e, dict)
                   and e.get("doc_id")), "")
        key = (k or "", ch.get("entity_type") or ch.get("rel_key") or "", d0 or "")
        g = out.setdefault(key, {"key": "|".join(key), "kind": key[0], "type": key[1],
                                 "doc_id": key[2] or None,
                                 "document": docs.get(key[2], key[2] or None),
                                 "count": 0, "ids": [], "one_by_one": [], "categories": {},
                                 "_rows": []})
        g["count"] += 1
        try:
            need = nd.of(r)
        except Exception:  # noqa: BLE001
            need = None
        cat = (need or {}).get("category") or "other"
        g["categories"][cat] = g["categories"].get(cat, 0) + 1
        if k not in ("entity", "relationship") or cat in HOLD_CATEGORIES:
            g["one_by_one"].append(r["proposal_id"])
        else:
            g["ids"].append(r["proposal_id"])
            g["_rows"].append(r)
    res = []
    for g in out.values():
        if g["count"] < min_size:
            continue
        picked = sorted(g.pop("_rows"), key=lambda r: _rank(r["proposal_id"]))[:max(0, sample)]
        for r in picked:
            r["evidence"] = S._quoted(s, r.get("evidence") or [])
        g["sample"] = picked
        g["bulk"] = bool(g["ids"])
        res.append(g)
    res.sort(key=lambda g: (-len(g["ids"]), -g["count"], g["key"]))
    total = sum(g["count"] for g in res)
    return {"groups": res[:max(1, int(limit))], "group_count": len(res), "pending": total,
            "bulk_cap": getattr(S, "_BULK_DECISION_MAX", 200)}
