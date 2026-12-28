"""cg83 — information in context, not chores in a queue.

Two kinds of note ride on the places an entity is used, so an agent (or a person on the entity's
panel) sees them without anyone working through a list:

  possibly the same   two entities the evidence could not settle (autonomy/quiet.py kept them apart).
                      `possible_same(S)` -> {entity_id: [{proposal_id, entity_id, other_id, other,
                      quote, document, doc_id}]}, both directions. Accepting the proposal merges
                      them; rejecting it keeps them apart for good.
  sources disagree    a GENUINE open disagreement (same entity + measure + period + basis; the
                      classifier already set aside period / basis / rounding / version /
                      call-vs-document differences). `disputes(S, entity_ids)` -> {entity_id:
                      [{id, entity, measure, a, b, higher, line}]}, most material first.

Every renderer here is compact on purpose: the agent surfaces (search / map / read / describe_entity)
have payload caps, so a note is one short line and a surface shows at most a handful.
"""
from __future__ import annotations

import os
import threading
from typing import Any, Dict, Iterable, List, Optional

_LOCK = threading.Lock()
_CACHE: Dict[int, Any] = {}


def _doc(name: Optional[str]) -> str:
    n = os.path.basename(str(name or "a document"))
    n = os.path.splitext(n)[0].replace("_", " ").strip() or "a document"
    return n if len(n) <= 40 else n[:38].rstrip() + "…"


def _clip(text: Any, n: int) -> str:
    t = " ".join(str(text or "").split())
    return t if len(t) <= n else t[:n - 1].rstrip() + "…"


# ── possibly the same ────────────────────────────────────────────────────────────────────────

def possible_same(S) -> Dict[str, List[Dict[str, Any]]]:
    """Every pair kept apart as "possibly the same", keyed by BOTH entity ids. Cached per log head."""
    from .autonomy.logfold import cached
    from .autonomy.quiet import R_POSSIBLE_SAME
    try:
        s = S._store()
        head = int(s.head_event_id())
    except Exception:  # noqa: BLE001
        return {}
    with _LOCK:
        hit = _CACHE.get(id(s))
        if hit and hit[0] == head:
            return hit[1]
    out: Dict[str, List[Dict[str, Any]]] = {}
    try:
        fold = cached(s)
        pids = [pid for pid, m in fold.set_aside.items() if m.get("reason") == R_POSSIBLE_SAME]
        rows = {r["proposal_id"]: r for r in s.proposals(status="set_aside", limit=10 ** 7)
                if r.get("proposal_id") in set(pids)} if pids else {}
        ctx = None
        for pid, r in rows.items():
            ch = r.get("change") or {}
            if ch.get("kind") != "merge":
                continue
            et, wk, lk = ch.get("entity_type"), ch.get("winner_key"), ch.get("loser_key")
            wid, lid = s.find_endpoint_id(et, wk), s.find_endpoint_id(et, lk)
            if not wid or not lid or wid == lid:
                continue
            names = {e["entity_id"]: e for e in s.entities_by_ids([wid, lid])}
            quote, doc, doc_id = "", None, None
            for span in r.get("evidence") or []:
                if not isinstance(span, dict) or not span.get("doc_id"):
                    continue
                try:
                    if ctx is None:
                        from .autonomy.features import Context
                        ctx = Context.shared(S, allow_own_stale=True)
                    b = ctx.sentence_bounds(span)
                    text = (ctx.sources.docs.get(span["doc_id"]) or {}).get("text") or ""
                    quote = text[b[0]:b[1]] if b else ctx.quote(span)
                    doc = (ctx.sources.docs.get(span["doc_id"]) or {}).get("source")
                    doc_id = span["doc_id"]
                except Exception:  # noqa: BLE001 - the pair still shows, without its quote
                    pass
                break

            nw, nl = _ename(names.get(wid), wk), _ename(names.get(lid), lk)
            base = {"proposal_id": pid, "quote": _clip(quote, 240), "document": _doc(doc) if doc
                    else None, "doc_id": doc_id, "entity_type": et,
                    "why": r.get("rationale")}
            out.setdefault(wid, []).append({**base, "entity_id": wid, "other_id": lid,
                                            "other": nl})
            out.setdefault(lid, []).append({**base, "entity_id": lid, "other_id": wid,
                                            "other": nw})
    except Exception:  # noqa: BLE001 - a note never blocks a read
        return {}
    with _LOCK:
        _CACHE.clear()
        _CACHE[id(s)] = (head, out)
    return out


def possible_same_line(n: Dict[str, Any]) -> str:
    q = f' ("{_clip(n.get("quote"), 110)}"{", " + n["document"] if n.get("document") else ""})' \
        if n.get("quote") else ""
    return f"possibly the same as {n['other']}{q} — not merged; ask the user if it matters"


# ── sources disagree ─────────────────────────────────────────────────────────────────────────

def _open_genuine(S) -> List[Dict[str, Any]]:
    from .conflicts import service as CS
    try:
        idx = CS.decoration(S)
    except Exception:  # noqa: BLE001
        return []
    if not idx:
        return []
    # cg168c: the findings a person may have to look at are the first file's; no second file
    return [c for c in CS.conflict_view(idx)[0] if c.get("status") == "open" and
            (c.get("klass") in (None, "genuine"))]


def _higher(S, c: Dict[str, Any]) -> Optional[int]:
    """The side the memory's source authority ranks higher (0 / 1), or None when tied/unranked."""
    try:
        from .conflicts import authority as AU
        st = AU.setting(S._store())
        a, b = (AU.rank(st, sd.get("authority")) for sd in c["sides"])
        if a is None or b is None or a == b:
            return None
        return 0 if a < b else 1
    except Exception:  # noqa: BLE001
        return None


def dispute(S, c: Dict[str, Any]) -> Dict[str, Any]:
    sides = []
    for sd in c["sides"]:
        sides.append({"value": sd.get("display") or sd.get("value"), "document": _doc(
            sd.get("document") or sd.get("doc_id")), "doc_id": sd.get("doc_id"),
            "authority": sd.get("authority_label")})
    hi = _higher(S, c)
    a, b = sides
    measure = str(c.get("aspect") or "").replace("rel:", "").replace("_", " ")
    line = (f"sources disagree on {c.get('entity') or 'this'} {measure}: {a['document']} says "
            f"{a['value']}, {b['document']} says {b['value']}")
    if hi is not None:
        line += f"; the {(sides[hi]['authority'] or 'higher-ranked source').lower()} ranks higher"
    return {"id": c["id"], "entity_id": c["entity_id"], "entity": c.get("entity"),
            "measure": measure, "a": a, "b": b, "higher": hi, "line": line,
            "materiality": c.get("materiality") or 0}


def disputes(S, entity_ids: Optional[Iterable[str]] = None, limit: int = 3
             ) -> Dict[str, List[Dict[str, Any]]]:
    """{entity_id: [dispute]} for genuine open disagreements, most material first, `limit` each."""
    want = set(entity_ids) if entity_ids is not None else None
    out: Dict[str, List[Dict[str, Any]]] = {}
    rows = sorted((c for c in _open_genuine(S) if want is None or c["entity_id"] in want),
                  key=lambda c: -(c.get("materiality") or 0))
    seen = set()
    for c in rows:
        k = (c["entity_id"], c["aspect"])
        if k in seen:
            continue                      # one line per entity and measure, however many pairs
        seen.add(k)
        lst = out.setdefault(c["entity_id"], [])
        if len(lst) < limit:
            lst.append(dispute(S, c))
    return out


def for_document(S, doc_id: str, limit: int = 3) -> List[str]:
    """Lines for the genuine open disagreements this document is one side of."""
    rows = sorted((c for c in _open_genuine(S)
                   if any(sd.get("doc_id") == doc_id for sd in c["sides"])),
                  key=lambda c: -(c.get("materiality") or 0))
    out, seen = [], set()
    for c in rows:
        k = (c["entity_id"], c["aspect"])
        if k in seen:
            continue
        seen.add(k)
        out.append(dispute(S, c)["line"])
        if len(out) >= limit:
            break
    return out


def for_entities(S, entity_ids: Iterable[str], max_lines: int = 4,
                 with_disputes: bool = True) -> List[str]:
    """Compact note lines (at most `max_lines`) for the entities an answer is using, disagreements
    first — what an agent surface appends under its result."""
    ids = [i for i in dict.fromkeys(entity_ids) if i]
    if not ids:
        return []
    lines: List[str] = []
    try:
        if with_disputes:
            got = disputes(S, ids, limit=2)
            for eid in ids:
                for d in got.get(eid, []):
                    if d["line"] not in lines:
                        lines.append(d["line"])
        ps = possible_same(S)
        seen = set()
        for eid in ids:
            for n in ps.get(eid, [])[:1]:
                k = frozenset((n["entity_id"], n["other_id"]))
                if k in seen:
                    continue
                seen.add(k)
                lines.append(f"{_name_of(S, eid)} is " + possible_same_line(n))
    except Exception:  # noqa: BLE001
        return lines[:max_lines]
    return lines[:max_lines]


def _ename(row: Optional[Dict[str, Any]], fallback: Any = "") -> str:
    import json
    if not row:
        return str(fallback)
    p = row.get("properties")
    if isinstance(p, str):
        try:
            p = json.loads(p)
        except ValueError:
            p = None
    if isinstance(p, dict) and p.get("name"):
        return str(p["name"])
    return str(row.get("name") or row.get("natural_key") or fallback)


def _name_of(S, eid: str) -> str:
    try:
        r = S._store().entities_by_ids([eid])
        return _ename(r[0] if r else None, eid)
    except Exception:  # noqa: BLE001
        return eid
