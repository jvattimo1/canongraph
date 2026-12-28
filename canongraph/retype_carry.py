"""Provenance follows a retype demotion (Graph 2.0 A3b).

WHY. When the admission pass sets an organization/project node aside because the same name is now a
live PRODUCT (`admission.WHY_RETYPED`), the node is the wrong reading of a thing the memory still
holds. Everything the documents said about that name — the chunks that mention it, its document
links, its cited spans — is evidence for the SURVIVING product, but the mention rows are filed
under the demoted twin's id, so the product's sources panel lost the document and a per-document
read of the graph stopped crediting it (A3: 29 of the 38 lost entity-recall items).

WHAT. A derived projection, not a copy in the log: the `demotion` marker records `carry_to` (the
survivor's type + natural key); wherever the mention projection is refreshed, this module re-points
the twin's mention rows to the survivor as `mention` rows of source `retyped`. Reversible because
nothing is stored beyond the marker: undoing the demotion appends a `promotion` marker, the twin is
live again, and the next refresh drops the `retyped` rows. The twin's own rows are never touched,
so the log stays the truth and a rebuild reproduces the same rows. A marker written before
`carry_to` existed is read the same way (reason `WHY_RETYPED` + the live product of the same name).
Aliases need no carry: the survivor already carries the name.
"""
from __future__ import annotations

import json
import logging
from typing import Any, Dict, List, Optional, Sequence, Tuple

SOURCE = "retyped"
log = logging.getLogger(__name__)


def _norm(name: Any) -> str:
    return " ".join(str(name or "").split()).casefold()


def _props(raw: Any) -> Dict[str, Any]:
    if isinstance(raw, dict):
        return raw
    try:
        return json.loads(raw) if raw else {}
    except (TypeError, ValueError):
        return {}


def _entities_by_key(store, keys: Sequence[Tuple[str, str]]) -> Dict[Tuple[str, str], Dict[str, Any]]:
    """`{(type, natural_key): entity row}` for exactly the keys asked for — an indexed lookup per
    type, never a scan of every entity."""
    by_type: Dict[str, List[str]] = {}
    for et, nk in dict.fromkeys(keys):
        by_type.setdefault(et, []).append(str(nk))
    out: Dict[Tuple[str, str], Dict[str, Any]] = {}
    for et, nks in by_type.items():
        for i in range(0, len(nks), 400):
            batch = nks[i:i + 400]
            marks = ",".join("%s" for _ in batch)
            for e in store.query(
                    "SELECT entity_id, entity_type, natural_key, properties, demoted FROM entity "
                    f"WHERE entity_type = %s AND natural_key IN ({marks})", (et,) + tuple(batch)):
                out[(e["entity_type"], str(e["natural_key"]))] = e
    return out


def carry_map(store) -> Dict[str, str]:
    """`{demoted twin entity_id: surviving entity_id}` for every twin currently set aside by a
    retype demotion whose survivor is live. Empty when there is none (the common case).

    Built from the demotion markers alone: the twins and the survivors a marker names are looked up
    by key, so the cost follows the number of retype demotions, not the number of entities. A twin
    whose marker names no survivor (written before `carry_to`, or because the name is ambiguous) is
    carried to the live product of that name only when there is exactly ONE."""
    from . import admission as adm
    last: Dict[Tuple, Dict[str, Any]] = {}
    carry_to: Dict[Tuple, Tuple[str, str]] = {}
    for ev in adm._marker_events(store):          # one read of the markers (kind-indexed)
        p = ev.get("payload") or {}
        key = adm.marker_key(p.get("target") or {})
        if key is None:
            continue
        last[key] = {"kind": ev["kind"], "reason": p.get("reason")}
        c = p.get("carry_to") if ev["kind"] == "demotion" else None
        if c and c.get("entity_type"):
            carry_to[key] = (c["entity_type"], str(c.get("natural_key")))
        else:
            carry_to.pop(key, None)
    wanted = [k for k, v in last.items()
              if k[0] != "rel" and v["kind"] == "demotion" and v.get("reason") == adm.WHY_RETYPED]
    if not wanted:
        return {}
    ents = _entities_by_key(store, wanted + [carry_to[k] for k in wanted if k in carry_to])
    live_products: Optional[Dict[str, List[str]]] = None
    out: Dict[str, str] = {}
    for key in wanted:
        twin = ents.get(key)
        if twin is None or not twin["demoted"]:
            continue
        dest = carry_to.get(key)
        sid = None
        if dest:
            survivor = ents.get(dest)
            if survivor is not None and not survivor["demoted"]:
                sid = survivor["entity_id"]
        else:
            if live_products is None:             # products only, and only when a marker needs it
                live_products = {}
                for e in store.query("SELECT entity_id, natural_key, properties, demoted FROM entity "
                                     "WHERE entity_type = %s", ("product",)):
                    if not e["demoted"]:
                        live_products.setdefault(
                            _norm(_props(e["properties"]).get("name") or e["natural_key"]),
                            []).append(e["entity_id"])
            nm = _norm(_props(twin["properties"]).get("name") or twin["natural_key"])
            cands = live_products.get(nm, [])
            if len(cands) == 1:
                sid = cands[0]
            elif len(cands) > 1:
                log.info("retype carry skipped for %r: %d live products share that name",
                         nm, len(cands))
        if sid and sid != twin["entity_id"]:
            out[twin["entity_id"]] = sid
    return out


def mention_rows(store, doc_ids: Optional[Sequence[str]] = None) -> List[tuple]:
    """`(chunk_id, survivor_id, doc_id, char_start, char_end, 'retyped')` for every mention row of a
    carried twin in `doc_ids` (None = all), once per chunk, skipping a chunk the survivor already
    mentions by any source. With `doc_ids` the SQL reads only those documents' rows."""
    cm = carry_map(store)
    if not cm:
        return []
    ids = None if doc_ids is None else list(dict.fromkeys(d for d in doc_ids if d))
    if ids is not None and not ids:
        return []
    doc_batches = [None] if ids is None else [ids[j:j + 400] for j in range(0, len(ids), 400)]

    def _doc_clause(db):
        if db is None:
            return "", ()
        return f" AND doc_id IN ({','.join('%s' for _ in db)})", tuple(db)

    rows: List[tuple] = []
    seen = set()
    twins = list(cm)
    for i in range(0, len(twins), 400):
        batch = twins[i:i + 400]
        marks = ",".join("%s" for _ in batch)
        for db in doc_batches:
            dq, dargs = _doc_clause(db)
            for r in store.query(
                    "SELECT chunk_id, entity_id, doc_id, char_start, char_end FROM mention "
                    f"WHERE entity_id IN ({marks}) AND source <> %s{dq} "
                    "ORDER BY chunk_id, entity_id", tuple(batch) + (SOURCE,) + dargs):
                sid = cm[r["entity_id"]]
                if (r["chunk_id"], sid) in seen:
                    continue
                seen.add((r["chunk_id"], sid))
                rows.append((r["chunk_id"], sid, r["doc_id"], r["char_start"], r["char_end"],
                             SOURCE))
    if rows:
        have = set()
        survivors = list({r[1] for r in rows})
        for i in range(0, len(survivors), 400):
            batch = survivors[i:i + 400]
            marks = ",".join("%s" for _ in batch)
            for db in doc_batches:
                dq, dargs = _doc_clause(db)
                for r in store.query(
                        f"SELECT DISTINCT chunk_id, entity_id FROM mention "
                        f"WHERE entity_id IN ({marks}) AND source <> %s{dq}",
                        tuple(batch) + (SOURCE,) + dargs):
                    have.add((r["chunk_id"], r["entity_id"]))
        rows = [r for r in rows if (r[0], r[1]) not in have]
    return rows


def twins_of(store, entity_id: str) -> List[str]:
    """The demoted twins whose provenance this (surviving) entity carries."""
    return [t for t, s in carry_map(store).items() if s == entity_id]


def affected_docs(store, events: Sequence[Dict[str, Any]]) -> List[str]:
    """The documents whose carried mention rows a window of events may change: those a retype
    demotion (or the promotion that undoes one) names. A demotion/promotion flips a flag and
    touches no document, so the projector needs this to refresh the `retyped` rows."""
    from . import admission as adm
    targets, promoted = [], []
    for ev in events:
        p = ev.get("payload") or {}
        t = p.get("target") or {}
        if ev.get("kind") not in ("demotion", "promotion") or t.get("type") != "entity":
            continue
        key = adm.marker_key(t)
        if ev["kind"] == "promotion":
            promoted.append(key)
        elif p.get("carry_to") or p.get("reason") == adm.WHY_RETYPED:
            targets.append(key)
    if promoted:
        # a promotion matters only for a twin that was carried: an earlier retype demotion says so
        carried = {adm.marker_key((e.get("payload") or {}).get("target") or {})
                   for e in adm._marker_events(store)
                   if e["kind"] == "demotion"
                   and (e.get("payload") or {}).get("reason") == adm.WHY_RETYPED}
        targets += [k for k in promoted if k in carried]
    docs: List[str] = []
    for et, nk in dict.fromkeys(targets):
        eid = store.find_entity_id(et, nk)
        if not eid:
            continue
        docs += [r["doc_id"] for r in store.query(
            "SELECT DISTINCT doc_id FROM mention WHERE entity_id = %s AND source <> %s",
            (eid, SOURCE))]
    return list(dict.fromkeys(docs))
