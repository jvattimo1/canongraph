"""W2 — the edge inspector: click any link in the graph, see exactly why it is there.

    GET /api/v1/graph/edge?kind=rel|mention|supersedes|weak&from=<id>&to=<id>&rel=<key>

`edge(s, ...)` answers, from provenance the memory already keeps (never a rebuild, never a model):

    sources[]   one per piece of support — the exact quote (or the table cell: sheet / row / column,
                the row's text), the document it is in, WHO added it (extraction · Claude · the
                curator · a person), WHEN, how it was accepted (trust) and the extractor's score
    trust       the best acceptance any source carries (confirmed > agent > auto > tentative)
    conflicts   open conflicts on either end (K1), by id and measure — "none" is said as 0
    supports    how many sources there are in all (`sources` is capped; `truncated` says so)

A document -> entity MENTION edge is supported by the `mention` table (accepted evidence spans, linked
names, a caller's links): the quote is the passage that names the entity. A `supersedes` edge says which
version replaces which. Reads use the trust index and log fold the dossier already uses — in the desktop
engine those are served stale and refreshed behind the request (the cg38 pattern), so this never waits.
"""
from __future__ import annotations

import os
from typing import Any, Dict, List, Optional

SOURCE_CAP = 8
QUOTE_CAP = 500

# who a mention row's `source` says wrote it
_MENTION_WHO = {
    "evidence": ("extraction", "Extraction", "an accepted finding cites this passage"),
    "linked": ("extraction", "Name match", "the passage's own words name it"),
    "link": ("claude", "Claude (document link)", "the document was filed with a link to it"),
    "coref": ("extraction", "Coreference", "a later mention of the same name"),
    "retyped": ("extraction", "Schema change", "carried over when its type changed"),
}


def who_added(origin: Optional[str], resolved_by: Optional[str], review: Optional[dict],
              trust: Optional[str], fact_actor: Optional[str], direct: bool,
              event_source: Optional[str] = None) -> Dict[str, str]:
    """PURE. {kind, label} for one source — kind is one of extraction | claude | curator | person."""
    by = (resolved_by or fact_actor or "").lower()
    rv = review or {}
    if by in ("user", "person") or by.startswith("user:") or (trust == "confirmed" and not by
                                                              and not direct):
        return {"kind": "person", "label": "You"}
    if by.startswith("agent-review:") or rv.get("by") == "agent":
        run = str(rv.get("run") or "")
        if "link" in run.lower():
            return {"kind": "claude", "label": "Claude (linking)"}
        return {"kind": "curator", "label": "Curator"}
    if by.startswith("policy:") or by in ("pattern", "table", "extractor", "engine", "resolver",
                                          "conductor", "auto-promote") or by.startswith("model"):
        return {"kind": "extraction", "label": "Extraction"}
    if direct:
        # an unpaired fact event: a tool call wrote it. With a source file it is the engine reading
        # a table / document through the ingest tool; without, it is the agent's own statement.
        if event_source:
            return {"kind": "extraction", "label": "Extraction"}
        return {"kind": "claude", "label": "Claude"}
    if by in ("assistant", "agent"):
        return {"kind": "claude", "label": "Claude"} if origin != "document_extraction" \
            else {"kind": "extraction", "label": "Extraction"}
    return {"kind": "extraction" if origin == "document_extraction" else "claude",
            "label": "Extraction" if origin == "document_extraction" else "Claude"}


def cell_of(s, doc_id: str, a: Any, b: Any) -> Optional[Dict[str, Any]]:
    """The table cell / row a document span sits in: {sheet, row, col, address}, or None when the
    span is not inside an extracted table row."""
    if not isinstance(a, int) or not isinstance(b, int):
        return None
    try:
        rows = s.query("SELECT sheet, src_row, cell, row_idx FROM table_record WHERE doc_id = ? "
                       "AND char_start <= ? AND char_end >= ? LIMIT 1", (doc_id, a, b))
    except Exception:  # noqa: BLE001 - a store without the record tables
        return None
    if not rows:
        return None
    r = rows[0]
    addr = r.get("cell")
    col = None
    if addr:
        tail = str(addr).split("!")[-1]
        col = "".join(ch for ch in tail if ch.isalpha()) or None
    if not r.get("sheet") and not col:
        return None            # a slide's / page's table row, not a spreadsheet cell
    row = r.get("src_row") if r.get("src_row") is not None else r.get("row_idx")
    return {"sheet": r.get("sheet"), "row": row, "col": col, "address": addr}


def _doc_name(s, doc_id: str, cache: Dict[str, str]) -> str:
    if doc_id not in cache:
        try:
            row = s.get_document(doc_id) or {}
        except Exception:  # noqa: BLE001
            row = {}
        cache[doc_id] = os.path.basename(row.get("source") or "") or str(doc_id)
    return cache[doc_id]


CTX = 160          # characters of the passage shown either side of a short quote


def _around(s, doc_id: str, a: Any, b: Any) -> Dict[str, str]:
    """The words either side of a short quote, so a bare name reads as the sentence it is in."""
    if not (isinstance(a, int) and isinstance(b, int) and 0 <= a <= b):
        return {}
    try:
        body = (s.get_document(doc_id) or {}).get("text") or ""
    except Exception:  # noqa: BLE001
        return {}
    if b > len(body):
        return {}
    return {"before": body[max(0, a - CTX):a], "after": body[b:b + CTX]}


def _ts(s, event_id: Optional[int], at: Optional[str] = None) -> Optional[str]:
    if at:
        return str(at)
    if not event_id:
        return None
    try:
        rows = s.query("SELECT ts FROM event_log WHERE event_id = ?", (event_id,))
        return str(rows[0]["ts"]) if rows else None
    except Exception:  # noqa: BLE001
        return None


def _span(s, sp: Dict[str, Any], names: Dict[str, str], quote_fn) -> Dict[str, Any]:
    q = (quote_fn(s, [sp], cap=QUOTE_CAP) or [dict(sp)])[0]
    did = sp.get("doc_id")
    out = {"doc_id": did, "document": _doc_name(s, did, names) if did else None,
           "quote": q.get("quote"), "quote_kind": q.get("quote_kind") or "text",
           "char_start": sp.get("char_start"), "char_end": sp.get("char_end"),
           "chunk_id": sp.get("chunk_id")}
    c = cell_of(s, did, sp.get("char_start"), sp.get("char_end")) if did else None
    if c:
        out["cell"] = c
    elif did and out["quote"] and len(out["quote"]) < 120 and out["quote_kind"] == "text":
        out.update(_around(s, did, sp.get("char_start"), sp.get("char_end")))
    return out


def _end(s, eid: str) -> Dict[str, Any]:
    if str(eid).startswith("doc::"):
        did = str(eid)[5:]
        return {"id": eid, "type": "document", "name": _doc_name(s, did, {}), "doc_id": did}
    from .doclayer.service import _names
    n = _names(s, [eid]).get(eid) or {}
    return {"id": eid, "type": n.get("type"), "name": n.get("name") or eid}


def _conflicts(s, ids: List[str]) -> Dict[str, Any]:
    """Open conflicts on either end — K1's verdict (genuine / superseded / ...) with its measure."""
    out: List[Dict[str, Any]] = []
    try:
        from .conflicts import service as CS
        idx = CS._read_index(s) if CS.enabled() else {}
        want = {i for i in ids if i and not str(i).startswith("doc::")}
        for c in idx.get("conflicts", []):
            if c.get("entity_id") in want and c.get("status") == "open":
                out.append({"id": c.get("id"), "entity": c.get("entity"),
                            "measure": c.get("aspect"), "verdict": c.get("verdict"),
                            "class": c.get("klass")})
    except Exception:  # noqa: BLE001 - conflicts are advice here; never fail the inspector
        pass
    return {"open": len(out), "items": out[:5]}


def _rel_sources(s, rel: str, frm: str, to: str, quote_fn) -> List[Dict[str, Any]]:
    from .autonomy import logfold
    from .autonomy import trust as T
    ti = T.index(s)
    fold = logfold.cached(s)
    names: Dict[str, str] = {}
    out: List[Dict[str, Any]] = []
    for src in ti.rels.get((rel, frm, to), []):
        pid = src.get("proposal_id")
        prop = fold.proposals.get(pid) or {}
        res = fold.resolutions.get(pid) or {}
        fact = fold.fact_for.get(pid) if pid else None
        ev_id = src.get("event_id")
        fact_event = None
        if pid is None and ev_id:
            try:
                rows = s.query("SELECT source, ts, payload FROM event_log WHERE event_id = ?",
                               (ev_id,))
                fact_event = rows[0] if rows else None
            except Exception:  # noqa: BLE001
                fact_event = None
        fact_actor = None
        event_source = None
        if fact_event:
            event_source = fact_event.get("source")
            pl = fact_event.get("payload")
            if isinstance(pl, str):
                import json as _j
                try:
                    pl = _j.loads(pl)
                except ValueError:
                    pl = {}
            fact_actor = ((pl or {}).get("_prov") or {}).get("actor")
        who = who_added(prop.get("origin"), res.get("resolved_by"), res.get("review"),
                        src.get("trust"), fact_actor, pid is None, event_source)
        spans = [sp for sp in (src.get("evidence") or []) if isinstance(sp, dict)]
        base = {"added_by": who, "trust": src.get("trust"), "proposal_id": pid,
                "origin": prop.get("origin"),
                "added_at": _ts(s, (fact or {}).get("event_id") or ev_id, res.get("resolved_at")),
                "reason": (res.get("review") or {}).get("reason") or res.get("reason"),
                "score": prop.get("score") if prop.get("score") is not None
                else (prop.get("signals") or {}).get("score")}
        if not spans:
            out.append({**base, "quote": None, "quote_kind": "none", "doc_id": None,
                        "document": event_source})
        for sp in spans[:3]:
            out.append({**base, **_span(s, sp, names, quote_fn)})
        if len(out) >= SOURCE_CAP * 2:
            break
    return out


def _mention_sources(s, doc_id: str, ent: str, quote_fn) -> List[Dict[str, Any]]:
    names: Dict[str, str] = {}
    try:
        rows = s.query("SELECT chunk_id, char_start, char_end, source FROM mention "
                       "WHERE doc_id = ? AND entity_id = ? ORDER BY "
                       "CASE source WHEN 'evidence' THEN 0 WHEN 'linked' THEN 1 ELSE 2 END, "
                       "char_start LIMIT 40", (doc_id, ent))
    except Exception:  # noqa: BLE001
        rows = []
    out = []
    for r in rows:
        kind, label, why = _MENTION_WHO.get(r["source"], ("extraction", "Extraction", ""))
        sp = {"doc_id": doc_id, "chunk_id": r.get("chunk_id"),
              "char_start": r.get("char_start"), "char_end": r.get("char_end")}
        item = {"added_by": {"kind": kind, "label": label}, "basis": r["source"], "reason": why,
                "trust": None, "added_at": None, **_span(s, sp, names, quote_fn)}
        if item["quote"] is None and r.get("chunk_id"):
            try:      # a document-level link has no span: show the passage's opening instead
                t = s.query("SELECT text FROM document_chunk WHERE chunk_id = ?", (r["chunk_id"],))
                if t:
                    item["quote"] = str(t[0]["text"])[:QUOTE_CAP]
                    item["quote_kind"] = "passage"
            except Exception:  # noqa: BLE001
                pass
        out.append(item)
    return out


def _read_sources(s, frm: str, to: str, rel: str, out: Dict[str, Any]) -> List[Dict[str, Any]]:
    """A `read` link: Claude's sentence for it (the note) and the exact quotes it read in each
    document (canongraph/reading.py)."""
    from . import reading as RD
    if str(frm).startswith("doc::") and str(to).startswith("doc::"):
        x = RD.graph_link(s, str(frm)[5:], str(to)[5:], rel)
    else:                          # a thing in the reading map (canongraph/readmap.py)
        from . import readmap as RM
        fa, fb = _end(s, frm), _end(s, to)
        if str(frm).startswith(RM.READ_PREFIX):
            fa["name"] = RM.dossier(RD._StoreOnly(s), frm).get("name") or fa["name"]
            out["from"] = fa
        if str(to).startswith(RM.READ_PREFIX):
            fb["name"] = RM.dossier(RD._StoreOnly(s), to).get("name") or fb["name"]
            out["to"] = fb
        got = RM.edge_sources(RD._StoreOnly(s), rel, fa["name"], fb["name"], fa.get("doc_id"), fb.get("doc_id"))
        x = None if got is None else {**got, "at": (RD.latest(RD._StoreOnly(s)) or {}).get("at")}
    if not x:
        return []
    out["note"] = x["statement"]
    names: Dict[str, str] = {}
    srcs = []
    for ev in x["evidence"]:
        did, a, b = ev.get("doc"), ev.get("start"), ev.get("end")
        src = {"doc_id": did, "document": _doc_name(s, did, names) if did else None,
               "quote": ev.get("quote"), "quote_kind": "text", "char_start": a, "char_end": b,
               "added_by": {"kind": "claude", "label": "Claude (reading)"}, "added_at": x.get("at")}
        if did and src["quote"] and len(src["quote"]) < 120:
            src.update(_around(s, did, a, b))
        srcs.append(src)
    return srcs


def edge(s, kind: str, frm: str, to: str, rel: Optional[str], quote_fn) -> Dict[str, Any]:
    """The inspector body for one edge. `quote_fn(s, spans, cap=)` is the server's `_quoted`."""
    out: Dict[str, Any] = {"kind": kind, "rel": rel, "from": _end(s, frm), "to": _end(s, to)}
    srcs: List[Dict[str, Any]] = []
    if kind == "rel" and rel:
        srcs = _rel_sources(s, rel, frm, to, quote_fn)
        from .autonomy import trust as T
        out["trust"] = T.best(x.get("trust") for x in srcs)
    elif kind == "mention":
        doc, ent = (frm, to) if str(frm).startswith("doc::") else (to, frm)
        srcs = _mention_sources(s, str(doc)[5:], ent, quote_fn)
        try:
            from .doclayer import service as DL
            n = DL.node(s, str(doc)[5:]) or {}
            out["document_layer"] = {k: n.get(k) for k in ("type", "latest", "version_rank",
                                                           "version_count") if k in n}
        except Exception:  # noqa: BLE001
            pass
    elif kind == "supersedes":
        out["note"] = "a newer version of the same document replaces the older one"
    elif kind == "weak":
        out["note"] = "not a fact — the name appears in the subject's documents; no relationship was found"
    elif kind == "read":
        srcs = _read_sources(s, frm, to, rel or "", out)
    out["supports"] = len(srcs)
    out["truncated"] = len(srcs) > SOURCE_CAP
    out["sources"] = srcs[:SOURCE_CAP]
    out["conflicts"] = _conflicts(s, [frm, to])
    out["found"] = bool(srcs) or kind in ("supersedes", "weak") or bool(out.get("note"))
    return out
