"""Families on the engine's surfaces, and the hooks the rest of the engine calls.

HOOKS (each a no-op when families are off or the documents are not one family):
  pair(store, a, b)            the two documents' family relation: which is NEWER (conflicts
                               engine `detect.newer_wins`, the autonomy review `features._recency`)
  same_source(store, a, b)     one SOURCE for corroboration (autonomy/independence)
  older_only(store, doc_ids)   are these all OLDER members whose family's latest member does not
                               restate the fact? (ended relationships: "as of" the older member)
READS: annotate_documents (the Library's stack), summary, family_of.
VERBS: override_event (split / join / undo) — server.py appends it.
"""
from __future__ import annotations

import collections
from datetime import datetime, timezone
from typing import Any, Dict, Iterable, List, Optional

from . import fold as F
from .events import KIND

# the latest member is a full restatement of an older one when it is at least this long
RESTATES = 0.6


def families(store) -> Dict[str, Any]:
    return F.families(store)


def _by_id(fam: Dict[str, Any]) -> Dict[str, Dict[str, Any]]:
    idx = fam.get("_by_id")
    if idx is None:
        idx = {f["family_id"]: f for f in fam.get("families") or []}
        fam["_by_id"] = idx
    return idx


def family_of(store, doc_id: Optional[str]) -> Optional[Dict[str, Any]]:
    if not doc_id:
        return None
    fam = families(store)
    fid = (fam.get("of") or {}).get(doc_id)
    return _by_id(fam).get(fid) if fid else None


def pair(store, a: Optional[str], b: Optional[str]) -> Optional[Dict[str, Any]]:
    """{family_id, newer, older, kind} when `a` and `b` are two members of one family."""
    if not a or not b or a == b:
        return None
    fam = families(store)
    of = fam.get("of") or {}
    fa, fb = of.get(a), of.get(b)
    if not fa or fa != fb:
        return None
    rank = fam.get("rank") or {}
    newer, older = (a, b) if rank.get(a, 0) > rank.get(b, 0) else (b, a)
    f = _by_id(fam).get(fa) or {}
    return {"family_id": fa, "newer": newer, "older": older, "kind": f.get("kind"),
            "latest": f.get("latest")}


def same_source(store, a: Optional[str], b: Optional[str]) -> bool:
    return pair(store, a, b) is not None


def older_only(store, doc_ids: Iterable[str], names: Iterable[str] = (),
               texts: Optional[Dict[str, str]] = None) -> Optional[Dict[str, Any]]:
    """When EVERY document in `doc_ids` is an older member of a family whose latest member is NOT
    among them — and the latest member's text does not name all of `names` (an extractor that
    missed it there is not evidence it is gone) — return {latest, older, family_id}: the fact is
    history as of the older member. Else None."""
    ids = [d for d in dict.fromkeys(doc_ids) if d]
    if not ids:
        return None
    fam = families(store)
    of, by = fam.get("of") or {}, _by_id(fam)
    latest_of = {}
    for d in ids:
        fid = of.get(d)
        f = by.get(fid) if fid else None
        if not f or f.get("latest") == d or f.get("latest") in ids:
            return None
        latest_of[d] = f
    lat = {f["latest"] for f in latest_of.values()}
    want = [str(n).casefold() for n in names if n]
    if texts is None:
        try:
            want_ids = sorted(set(lat) | set(ids))     # cg163: only these documents' text
            texts = {}
            for i in range(0, len(want_ids), 500):
                part = want_ids[i:i + 500]
                for d in store.query("SELECT doc_id, text FROM document WHERE doc_id IN (%s)"
                                     % ",".join("?" for _ in part), tuple(part)):
                    texts[d["doc_id"]] = d.get("text") or ""
        except Exception:  # noqa: BLE001
            texts = {}
    texts = {k: (texts.get(k) or "").casefold() for k in set(lat) | set(ids)}
    for d in ids:
        # the latest member must RESTATE the older one (a full re-export, not an extract): a
        # latest under RESTATES of the older member's length says nothing about what it dropped
        l = latest_of[d]["latest"]
        if len(texts.get(l, "")) < RESTATES * len(texts.get(d, "")):
            return None
    if want:
        for l in lat:
            if all(n in texts.get(l, "") for n in want):
                return None                  # the latest still names them: not evidence of gone
    rank = fam.get("rank") or {}
    newest_older = max(ids, key=lambda d: rank.get(d, 0))
    f = latest_of[newest_older]
    return {"family_id": f["family_id"], "latest": f["latest"], "older": newest_older}


def annotate_documents(store, rows: List[Dict[str, Any]]) -> None:
    """Each Library row gets `family`: {family_id, kind, size, position (1 = oldest), latest
    (bool), latest_doc_id, members: [doc_id, …] oldest → newest}."""
    fam = families(store)
    of, by, rank = fam.get("of") or {}, _by_id(fam), fam.get("rank") or {}
    for r in rows:
        fid = of.get(r.get("doc_id"))
        f = by.get(fid) if fid else None
        if not f:
            r["family"] = None
            continue
        r["family"] = {"family_id": fid, "kind": f["kind"], "size": len(f["members"]),
                       "position": rank.get(r["doc_id"], 0) + 1,
                       "latest": f["latest"] == r["doc_id"], "latest_doc_id": f["latest"],
                       "members": list(f["members"])}


def summary(S) -> Dict[str, Any]:
    fam = families(S._store())
    fs = fam.get("families") or []
    rules = collections.Counter(x[2] for f in fs for x in f.get("links") or [])
    return {"families": len(fs), "documents_in_families": sum(len(f["members"]) for f in fs),
            "by_kind": dict(collections.Counter(f["kind"] for f in fs)),
            "older_members": sum(len(f["members"]) - 1 for f in fs),
            "links_by_rule": dict(rules), "overrides": len(fam.get("overrides") or [])}


def listing(S) -> Dict[str, Any]:
    """Every family with its members' names and dates (the Library / an agent)."""
    s = S._store()
    fam = families(s)
    try:
        from ..docdates import fold as DF
        dates = DF.dates(s)
    except Exception:  # noqa: BLE001
        dates = {}
    names = {d["doc_id"]: d.get("source")                # cg163: names, not every text
             for d in s.query("SELECT doc_id, source FROM document")}
    out = []
    for f in fam.get("families") or []:
        out.append({"family_id": f["family_id"], "kind": f["kind"], "latest": f["latest"],
                    "members": [{"doc_id": d, "source": names.get(d),
                                 "as_of": (dates.get(d) or {}).get("display")}
                                for d in f["members"]],
                    "links": f.get("links")})
    return {"families": out, "overrides": fam.get("overrides") or []}


def override_event(actor: str, op: str, doc_ids: Optional[List[str]] = None,
                   undo_of: Optional[int] = None, note: Optional[str] = None) -> Dict[str, Any]:
    payload: Dict[str, Any] = {"actor": actor, "op": op,
                               "at": datetime.now(timezone.utc).isoformat()}
    if op == "undo":
        payload["undo_of"] = undo_of
    else:
        payload["doc_ids"] = list(dict.fromkeys(doc_ids or []))
    if note:
        payload["note"] = str(note)[:200]
    return {"kind": KIND, "actor": actor, "payload": payload}
