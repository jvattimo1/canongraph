"""cg31 — one QUESTION per (entity, measure), not one card per pair of claims.

A person sees "Dana Reyes — role: 3 values from 3 documents" once, with every value, its sources
and their dates, and a RECOMMENDED answer with its reason; answering it resolves every pairwise
finding underneath in one batch (conflicts/service.resolve_many — undone together).

Values that say the same thing ("Chief Business Officer" / "CBO", "Principal" / "Principal
Consultant", $41.0M / $41M) are ONE value with several wordings. The recommendation is advice,
deterministic and explained:

  * a fixed fact (a date of an event, an identifier, "founded"): the value the most independent
    documents state, then the most reliable;
  * a changeable one: the value of the NEWEST dated source — unless that source has been found
    wrong or outdated noticeably more often than another (reliability, conflicts/reliability.py),
    then the most reliable one. When the value it replaces was confirmed by a person, the reason
    says so (the engine never replaced it by itself: the recency rule holds it for a person).
"""
from __future__ import annotations

import hashlib
import os
from typing import Any, Dict, List, Optional

from ..contradictions import values_agree

_TRUST_RANK = {"confirmed": 4, "agent": 3, "auto": 2, "tentative": 1, "proposed": 0, None: 0}
_GAP = 0.25


def equivalent(a: Any, b: Any) -> bool:
    """Two stated values that are the same answer (case, numbers, an initialism, a fuller title)."""
    if values_agree(a, b):
        return True
    from .detect import _names_more_fully
    return _names_more_fully(str(a), str(b))


def _month(side: Dict) -> Optional[int]:
    from .normalize import parse_period
    lab = side.get("document_date")
    if not lab:
        return None
    p = parse_period(str(lab))
    return p["last"] if p and p.get("last") is not None else None


def _docname(side: Dict) -> str:
    name = os.path.basename(str(side.get("document") or side.get("doc_id") or "a document"))
    name = os.path.splitext(name)[0].replace("_", " ").strip()
    return name if len(name) <= 48 else name[:46].rstrip() + "…"


def build(conflicts: List[Dict], topo=None) -> List[Dict[str, Any]]:
    """The questions over `conflicts` (open findings of one verdict), most material first."""
    from ..docdates.recency import fixed_reason
    groups: Dict[tuple, List[Dict]] = {}
    for c in conflicts:
        # cg164b: a finding about no entity (Reading's: entity_id None, aspect "reading") is its
        # own question. Keyed on (None, "reading"), every read disagreement of the project became
        # ONE question with every value of every finding, so the Briefing saw one line.
        eid = c["entity_id"] if c.get("entity_id") is not None else c["id"]
        groups.setdefault((eid, c["aspect"]), []).append(c)
    out = []
    for (eid, aspect), cs in groups.items():
        values: List[Dict] = []
        for c in cs:
            for sd in c["sides"]:
                v = next((x for x in values if equivalent(x["value"], sd["value"])), None)
                if v is None:
                    v = {"value": sd["value"], "display": sd.get("display", sd["value"]),
                         "forms": [], "forms_display": [], "sources": []}
                    values.append(v)
                if sd["value"] not in v["forms"]:
                    v["forms"].append(sd["value"])
                    v["forms_display"].append(sd.get("display", sd["value"]))
                    if len(str(sd["value"])) > len(str(v["value"])):
                        v["value"] = sd["value"]          # the fullest wording names the value
                        v["display"] = sd.get("display", sd["value"])
                if not any(s.get("doc_id") == sd.get("doc_id") for s in v["sources"]):
                    v["sources"].append({k: sd.get(k) for k in (
                        "doc_id", "document", "document_date", "document_date_display", "quote",
                        "trust", "claim_id", "char_start", "char_end", "chunk_id")}
                        | {"reliability": (sd.get("reliability") or {}).get("weight", 1.0),
                           "name": _docname(sd)})
        for v in values:
            v["documents"] = len({s.get("doc_id") for s in v["sources"]})
            months = [m for m in (_month(s) for s in v["sources"]) if m is not None]
            v["newest"] = max(months) if months else None
            v["reliability"] = min((s["reliability"] for s in v["sources"]), default=1.0)
            v["trust"] = max((s.get("trust") for s in v["sources"]),
                             key=lambda t: _TRUST_RANK.get(t, 0), default=None)
        if len(values) < 2:
            continue                          # every pair underneath states one answer
        vtype = next((c.get("vtype") for c in cs if c.get("vtype")), None)
        prop = aspect.replace("prop:", "")
        rec, why = recommend(values, fixed_reason(prop, None, vtype))
        qid = "cq:" + hashlib.sha256(f"{eid}|{aspect}".encode()).hexdigest()[:16]
        out.append({
            "id": qid, "entity_id": eid, "entity": cs[0].get("entity"), "aspect": aspect,
            "verdict": cs[0]["verdict"], "values": values,
            "documents": len({s.get("doc_id") for v in values for s in v["sources"]}),
            "conflict_ids": [c["id"] for c in cs],
            "materiality": max(c["materiality"] for c in cs),
            "recommended": rec, "recommendation": why,
            "sentence": sentence(cs[0].get("entity") or eid, prop, values)})
    out.sort(key=lambda q: (-q["materiality"], q["id"]))
    return out


def recommend(values: List[Dict], fixed: Optional[str]):
    """(index of the recommended value, its reason in words)."""
    if fixed:
        order = sorted(range(len(values)), key=lambda i: (-values[i]["documents"],
                                                          -values[i]["reliability"], i))
        i = order[0]
        if values[i]["documents"] == values[order[1]]["documents"]:
            return None, f"{fixed} — the documents are evenly split, so a person decides"
        return i, (f"{values[i]['documents']} documents state it (more than any other value) — "
                   f"{fixed}")
    dated = [i for i, v in enumerate(values) if v["newest"] is not None]
    if not dated:
        return None, "no source is dated — a person decides"
    newest = max(dated, key=lambda i: (values[i]["newest"], values[i]["reliability"]))
    if any(values[newest]["newest"] == values[i]["newest"] for i in dated if i != newest):
        return None, "the sources are dated the same — a person decides"
    best_rel = max(range(len(values)), key=lambda i: values[i]["reliability"])
    if values[best_rel]["reliability"] - values[newest]["reliability"] >= _GAP:
        return best_rel, ("the newest source has been found wrong or outdated more often — keep "
                          "the more reliable source's value")
    others = [v for i, v in enumerate(values) if i != newest]
    held = any(v.get("trust") == "confirmed" for v in others)
    why = "the newest source — the value is one that changes over time"
    if held:
        why += "; the older value was confirmed by a person, so it was not replaced automatically"
    return newest, why


def sentence(entity: str, prop: str, values: List[Dict]) -> str:
    def one(v):
        s = max(v["sources"], key=lambda s: _month(s) or -1)
        when = s.get("document_date_display") or s.get("document_date")
        more = f" + {v['documents'] - 1} more" if v["documents"] > 1 else ""
        return f"{v.get('display') or v['value']} ({s['name']}{', ' + str(when) if when else ''}{more})"
    docs = len({s.get("doc_id") for v in values for s in v["sources"]})
    what = prop.replace("_", " ")
    lead = (f"Two documents give {entity}'s {what} differently" if docs == 2 and len(values) == 2
            else f"{docs} documents give {entity}'s {what} {len(values)} different ways")
    return f"{lead}: " + " vs ".join(one(v) for v in values) + "."
