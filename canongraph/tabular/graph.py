"""Each extracted table as a `dataset` node, linked to the entities its cells name.

DETERMINISTIC, NO MODEL. The node's properties are read off the table itself (title, source file,
sheet, column headings, row count, SQL name). The links come from the engine's own linker
(canongraph/linker.py): the table's TEXT cells and headings are scanned against the dictionary of
entities the memory already holds, and each UNAMBIGUOUS match becomes an edge along whichever
declared relationship runs from `dataset` to that entity's type (universal.yaml: `mentions`,
`mentions_person`, `mentions_product`). A memory whose topology has no `dataset` type gets the SQL
tables and no node — the reason is reported, nothing is invented.
"""
from __future__ import annotations

from typing import Any, Dict, List, Optional, Tuple

DATASET_TYPE = "dataset"
MAX_EDGES_PER_TABLE = 40


def _text_of(table: Dict[str, Any]) -> str:
    cols = table.get("columns") or []
    parts = [c.get("label") or c["name"] for c in cols]
    seen = set()
    for row in table.get("rows") or []:
        for c, v in zip(cols, row):
            if c.get("type") == "TEXT" and isinstance(v, str) and v not in seen:
                seen.add(v)
                parts.append(v)
    # One value per line, so a match can never span two cells.
    return "\n".join(parts)


def dataset_events(topo, store, payload: Dict[str, Any], dictionary=None,
                   used: Optional[List[str]] = None
                   ) -> Tuple[List[Dict[str, Any]], Optional[str]]:
    """`(events, reason)` — the entity/relationship events for the tables in `payload`, or `([],
    reason)` when this memory cannot hold them. `used`, when given, receives the signature of every
    table that took a cached mapping (the caller records the use: `model_map.record_uses`)."""
    edef = topo.entity(DATASET_TYPE) if topo is not None else None
    if edef is None or getattr(edef, "retired", False):
        return [], "this memory's schema has no `dataset` type (tables are queryable; no graph node)"
    allowed = set(edef.properties) | set(edef.resolution_keys)
    rels = {r.to: r.key for r in topo.relationships if r.from_ == DATASET_TYPE}
    src = payload.get("source") or payload.get("doc_id")
    events: List[Dict[str, Any]] = []
    # B2: a mapping the log already holds for a table's layout (a model's, or a person's edit) is
    # used as it stands; nothing here asks a model (the node must not wait on one).
    from . import model_map
    try:
        cached = model_map.mappings(store)
    except Exception:  # noqa: BLE001
        cached = {}
    for t in payload.get("tables") or []:
        name = t.get("title") or t["sql_name"]
        # The mapped header only (B1): labels the profile accepts as headings — never a period
        # label, a placeholder, a derived column, or (for a headerless table) anything at all.
        from .mapspec import mapped_columns, spec_for_table
        try:
            det = spec_for_table(t, topo)["spec"]
            spec = model_map.apply_cached(cached, det)
            if used is not None and det.get("signature") in cached \
                    and det["signature"] not in used:
                used.append(det["signature"])
        except Exception:  # noqa: BLE001 — a profile bug must not cost the node; no `columns` then
            spec = {}
        props = {"name": name, "source_document": payload.get("doc_id"),
                 "sheet": t.get("sheet"), "row_count": str(t.get("row_count")),
                 "columns": ", ".join(mapped_columns(spec)),
                 "sql_table": t["sql_name"]}
        props = {k: v for k, v in props.items() if k in allowed and v not in (None, "")}
        events.append({"kind": "entity", "entity_type": DATASET_TYPE, "entity_key": name,
                       "payload": {"properties": props}, "source": src, "confidence": 1.0})
        if not rels or dictionary is None:
            continue
        from ..linker import link_chunk
        seen = set()
        for m in link_chunk(_text_of(t), dictionary):
            eid = m.entity_ids[0]
            etype = dictionary.types.get(eid)
            rel = rels.get(etype)
            if rel is None or eid in seen:
                continue
            seen.add(eid)
            rows = store.entities_by_ids([eid]) if hasattr(store, "entities_by_ids") else []
            if not rows:
                continue
            key = (rows[0].get("properties") or {}).get("name") or m.surface
            events.append({"kind": "relationship", "source": src, "confidence": 0.9,
                           "payload": {"rel_key": rel, "from_type": DATASET_TYPE, "from_key": name,
                                       "to_type": etype, "to_key": key, "properties": {}}})
            if len(seen) >= MAX_EDGES_PER_TABLE:
                break
    return events, None
