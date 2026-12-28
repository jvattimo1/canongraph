"""The document layer on the engine's surfaces: a document's dossier block, the register's
columns and filters, and the graph view's overlay. Small hooks — server.py and viewer.py call in.

READS
  node(store, doc_id)            the layer node, or None
  dossier(store, doc_id)         the node + its family's newer / older versions, what it covers
                                 (named), and what it cites (the subjects it carries figures for)
  annotate_documents(store, rows) / annotate_document(store, doc)   `layer` on register rows / a document
  select(store, latest_only, covering, period)   the doc_ids a register filter keeps (None: no filter)
  overlay(store)                 {doc_id: node-props}, [edges] the graph view merges into its
                                 document nodes (supersedes and covers; cites stay counts)
  summary(store)                 the layer's counts (health / reports)
"""
from __future__ import annotations

import json
from typing import Any, Dict, Iterable, List, Optional, Set, Tuple

from . import fold as F
from . import period as PER


def node(store, doc_id: Optional[str]) -> Optional[Dict[str, Any]]:
    return F.layer(store)["nodes"].get(doc_id) if doc_id else None


def summary(store) -> Dict[str, Any]:
    return dict(F.layer(store)["stats"])


def _names(store, entity_ids: Iterable[str]) -> Dict[str, Dict[str, Any]]:
    ids = list(dict.fromkeys(entity_ids))
    out: Dict[str, Dict[str, Any]] = {}
    if not ids:
        return out
    from ..display import display_name
    for i in range(0, len(ids), 200):
        part = ids[i:i + 200]
        marks = ",".join("%s" for _ in part)
        try:
            rows = store.query("SELECT entity_id, entity_type, natural_key, properties FROM "
                               f"entity WHERE entity_id IN ({marks})", tuple(part))
        except Exception:  # noqa: BLE001
            rows = []
        for r in rows:
            p = r.get("properties")
            if isinstance(p, str):
                try:
                    p = json.loads(p)
                except ValueError:
                    p = {}
            out[r["entity_id"]] = {"name": display_name({**r, "properties": p or {}}),
                                   "type": r["entity_type"]}
    return out


def _period_out(p: Optional[Dict[str, Any]]) -> Optional[Dict[str, Any]]:
    if not p:
        return None
    return {k: p[k] for k in ("label", "from", "to", "kind", "basis") if p.get(k) is not None}


def compact(n: Dict[str, Any]) -> Dict[str, Any]:
    """A node as a register row carries it."""
    out: Dict[str, Any] = {"period": _period_out(n.get("period")), "latest": n["latest"],
                           "version_rank": n["version_rank"], "version_count": n["version_count"]}
    if n.get("supersedes"):
        out["supersedes"] = list(n["supersedes"])
    if n.get("superseded_by"):
        out["superseded_by"] = n["superseded_by"]
    if n.get("series_id"):
        out["series"] = {"series_id": n["series_id"], "position": n["series_rank"] + 1,
                         "size": n["series_count"], "latest": bool(n["series_latest"])}
    out["covers"] = n.get("covers", 0)
    c = n.get("cites") or {}
    if c.get("observations") or c.get("records"):
        out["cites"] = dict(c)
    if n.get("pages") is not None:
        out["pages"] = n["pages"]
    if n.get("sheets"):
        out["sheets"] = n["sheets"]
    return out


def annotate_documents(store, rows: List[Dict[str, Any]]) -> Dict[str, int]:
    lay = F.layer(store)
    for r in rows:
        n = lay["nodes"].get(r.get("doc_id"))
        r["layer"] = compact(n) if n else None
    return dict(lay["stats"])


def _covers_of(store, lay, doc_id: str) -> List[Dict[str, Any]]:
    es = [e for e in lay["edges"] if e["kind"] == "covers" and e["from"] == doc_id]
    names = _names(store, [e["to"] for e in es])
    return [{"entity_id": e["to"], "name": (names.get(e["to"]) or {}).get("name"),
             "type": (names.get(e["to"]) or {}).get("type"), "basis": e["basis"],
             "passages": e["passages"]} for e in es]


def cited_subjects(store, doc_id: str, limit: int = 10) -> List[Dict[str, Any]]:
    """The subjects the document carries (live) figures for: observations already name their
    document, so this reads them — it stores nothing."""
    try:
        rows = store.query("SELECT subject_id, COUNT(*) AS n FROM observation WHERE doc_id = %s "
                           "AND superseded_by IS NULL GROUP BY subject_id ORDER BY n DESC, "
                           "subject_id LIMIT %s", (doc_id, int(limit)))
    except Exception:  # noqa: BLE001
        return []
    names = _names(store, [r["subject_id"] for r in rows])
    return [{"entity_id": r["subject_id"], "name": (names.get(r["subject_id"]) or {}).get("name"),
             "figures": int(r["n"])} for r in rows]


def _member(lay, d: str) -> Dict[str, Any]:
    n = lay["nodes"].get(d) or {}
    return {"doc_id": d, "source": n.get("source"), "as_of": (n.get("as_of") or {}).get("display"),
            "version": n.get("version_rank", 0) + 1}


def dossier(store, doc_id: str) -> Optional[Dict[str, Any]]:
    lay = F.layer(store)
    n = lay["nodes"].get(doc_id)
    if n is None:
        return None
    out = compact(n)
    out["type"] = n.get("type")
    out["as_of"] = (n.get("as_of") or {}).get("display")
    if n.get("family_id"):
        fam = [m for m in lay["nodes"].values() if m["family_id"] == n["family_id"]]
        fam.sort(key=lambda m: m["version_rank"])
        out["family"] = {
            "family_id": n["family_id"], "kind": n["family_kind"],
            "latest": next((m["doc_id"] for m in fam if m["latest"]), None),
            "newer": [_member(lay, m["doc_id"]) for m in fam
                      if m["version_rank"] > n["version_rank"]],
            "older": [_member(lay, m["doc_id"]) for m in fam
                      if m["version_rank"] < n["version_rank"]]}
    if n.get("series_id"):
        ser = next((x for x in lay["series"] if x["series_id"] == n["series_id"]), None)
        if ser:
            out["series"]["members"] = [_member(lay, d) for d in ser["members"]]
    out["covers"] = _covers_of(store, lay, doc_id)
    out["cites"] = {**(n.get("cites") or {}), "top_subjects": cited_subjects(store, doc_id)}
    return out


def annotate_document(store, doc: Dict[str, Any]) -> None:
    if doc.get("doc_id"):
        doc["layer"] = dossier(store, doc["doc_id"])


# ── register filters ────────────────────────────────────────────────────────────────────────

def resolve_entities(store, text: str, limit: int = 20) -> Set[str]:
    """Entity ids a person's words name: an exact id, else an exact name / key (case-folded),
    else a name containing the words. Only entities some document COVERS can match (a covering
    filter has nothing to keep for any other), so the candidates are the layer's covered ids, read
    by primary key — never a scan of the entity table."""
    t = (text or "").strip()
    if not t:
        return set()
    low = t.casefold()
    covered = list(dict.fromkeys(e["to"] for e in F.layer(store)["edges"] if e["kind"] == "covers"))
    if t in covered:
        return {t}
    names = _names(store, covered)
    keys = _keys(store, covered)
    exact: Set[str] = set()
    part: Set[str] = set()
    for eid in covered:
        name = str((names.get(eid) or {}).get("name") or "").casefold()
        if low in (name, keys.get(eid, "").casefold()):
            exact.add(eid)
        elif len(low) >= 3 and low in name:
            part.add(eid)
    return exact or set(sorted(part)[:limit])


def _keys(store, entity_ids: Iterable[str]) -> Dict[str, str]:
    ids = list(dict.fromkeys(entity_ids))
    out: Dict[str, str] = {}
    for i in range(0, len(ids), 200):
        part = ids[i:i + 200]
        marks = ",".join("%s" for _ in part)
        try:
            for r in store.query(f"SELECT entity_id, natural_key FROM entity WHERE entity_id IN "
                                 f"({marks})", tuple(part)):
                out[r["entity_id"]] = str(r.get("natural_key") or "")
        except Exception:  # noqa: BLE001
            pass
    return out


def parse_period(store, text: str) -> Optional[Tuple[int, int]]:
    from ..docdates import fold as DF
    from ..observations import periods as PD
    try:
        fy = int(DF.fiscal_setting(store).get("start_month") or 1)
    except Exception:  # noqa: BLE001
        fy = 1
    p = PD.normalise_period(text or "", fy, None)
    if p.resolved and p.start is not None:
        return int(p.start), int(p.end)
    return None


def select(store, latest_only: bool = False, covering: Optional[str] = None,
           period: Optional[str] = None) -> Optional[Set[str]]:
    """The doc_ids a register filter keeps, or None when no filter was asked. `latest_only`: drop
    every document a newer family member replaces. `covering`: documents the layer says are about
    that entity (id or name). `period`: documents whose period covered overlaps it ("FY26",
    "Q3 2025", "March 2026"). A filter that cannot be read (an unknown entity, an unreadable
    period) keeps nothing — it never silently widens."""
    if not (latest_only or covering or period):
        return None
    lay = F.layer(store)
    keep = set(lay["nodes"])
    if latest_only:
        keep = {d for d in keep if lay["nodes"][d]["latest"]}
    if covering:
        ents = resolve_entities(store, covering)
        cov = {e["from"] for e in lay["edges"] if e["kind"] == "covers" and e["to"] in ents}
        keep &= cov
    if period:
        iv = parse_period(store, period)
        keep = {d for d in keep if iv and PER.overlap(lay["nodes"][d].get("period"), *iv)}
    return keep


# ── the graph view ──────────────────────────────────────────────────────────────────────────

def overlay(store) -> Tuple[Dict[str, Dict[str, Any]], List[Dict[str, Any]]]:
    lay = F.layer(store)
    props: Dict[str, Dict[str, Any]] = {}
    for d, n in lay["nodes"].items():
        p: Dict[str, Any] = {}
        if n.get("type"):
            p["doc_type"] = n["type"]
        if n.get("as_of"):
            p["as_of"] = n["as_of"]["display"]
        if n.get("period"):
            p["period"] = n["period"]["label"]
        if n.get("family_id"):
            p["version"] = f"{n['version_rank'] + 1} of {n['version_count']}"
            p["latest"] = n["latest"]
        if n.get("series_id"):
            p["series"] = f"{n['series_rank'] + 1} of {n['series_count']}"
        props[d] = p
    return props, [e for e in lay["edges"] if e["kind"] in ("supersedes", "covers")]
