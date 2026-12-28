"""Schema review by an agent (cg32): the topology plus the memory's own statistics, read through
MCP, and the agent's suggestions filed as `schema_change` PROPOSALS for the person.

THE CONTEXT (`context`) — counts only, so an agent can reason about the shape without reading a
document: every declared type and relationship with its description and properties; per type the
live / demoted nodes, the isolated share, pending findings and the undeclared property keys its
nodes carry; per relationship key the edges and pending findings; declared types and relationships
nobody uses; the spans the extractor read as two competing types (type confusion), the
product-filed-as-organization signal (`products.name_signal`), the column headings that recur
across extracted tables and are no declared property; what the engine's own auto-schema pass would
do next (a dry run: packs, long-tail types, property promotions and proposals); the schema
proposals already waiting; and the recent schema history.

THE SUGGESTIONS (`propose`) — each an op of the evented schema (`schema_ops`: add_type,
add_property, add_relationship, retire_type, restore_type, retype_property, retarget_relationship,
describe, rename_type, rename_property, rename_relationship) with params, a reason and the evidence
counts it rests on. It is PREVIEWED by `schema_ops.preview` (an op the log would refuse is
refused here, with the reason, so the agent can fix it) and filed as a `schema_change` proposal
(origin `agent_review`, the rationale and the counts on it) — a PERSON accepts it in Needs you
(the existing accept path runs the evented apply; undo is the schema history's). Two suggestion
kinds have no single op and are recorded as recommendations only: `merge_types` and
`retype_entities`. Nothing here applies a schema change: renames, merges and retirements never
happen automatically, and an additive suggestion the engine's own auto-schema rules already plan
(`auto_schema_would_apply`) is applied by the engine itself at the end of the next batch, under
its own budget — not by the agent.
"""
from __future__ import annotations

import json
import re
from typing import Any, Dict, List, Optional

PROPOSABLE_OPS = ("add_type", "add_property", "add_relationship", "retire_type", "restore_type",
                  "retype_property", "retarget_relationship", "describe", "rename_type",
                  "rename_property", "rename_relationship")
RECOMMEND_ONLY = ("merge_types", "retype_entities", "promote_property")
_STRUCTURAL_COLS = {"rowid", "_row", "_kind", "_section", "section", "_doc", "_src"}


def _q(s, sql, params=()):
    try:
        return s.query(sql, params)
    except Exception:  # noqa: BLE001 - a backend without the SQL surface gives no statistics
        return []


def _props(v):
    if isinstance(v, str):
        try:
            return json.loads(v)
        except ValueError:
            return {}
    return v or {}


def context(S, max_list: int = 40, examples: int = 12,
            full_auto_plan: bool = False) -> Dict[str, Any]:
    from ..products import name_signal
    from .logfold import cached
    s = S._store()
    topo = S._topo()
    fold = cached(s)
    ents = [e for e in getattr(topo, "entities", []) or []]
    rels = [r for r in getattr(topo, "relationships", []) or []]
    declared_props = {e.key: set(getattr(e, "properties", []) or []) for e in ents}
    types: Dict[str, Dict[str, Any]] = {}
    for e in ents:
        types[e.key] = {"key": e.key, "label": getattr(e, "label", None),
                        "description": " ".join(str(getattr(e, "description", "") or "").split()),
                        "properties": sorted(declared_props[e.key]),
                        "retired": bool(getattr(e, "retired", False)),
                        "nodes": 0, "demoted": 0, "isolated": 0, "pending": 0,
                        "undeclared_properties": {}, "product_like_names": 0}
    for r in _q(s, "SELECT entity_type, COUNT(*) AS n, SUM(demoted) AS d FROM entity "
                   "GROUP BY entity_type"):
        t = types.setdefault(r["entity_type"], {"key": r["entity_type"], "undeclared": True,
                                                 "nodes": 0, "demoted": 0, "isolated": 0,
                                                 "pending": 0, "undeclared_properties": {},
                                                 "product_like_names": 0, "properties": []})
        t["nodes"] = int(r["n"] or 0) - int(r["d"] or 0)
        t["demoted"] = int(r["d"] or 0)
    linked = set()
    for r in _q(s, "SELECT from_entity_id AS a, to_entity_id AS b FROM relationship "
                   "WHERE demoted = 0"):
        linked.update((r["a"], r["b"]))
    for r in _q(s, "SELECT entity_id, entity_type FROM entity WHERE demoted = 0"):
        if r["entity_id"] not in linked and r["entity_type"] in types:
            types[r["entity_type"]]["isolated"] += 1
    has_tech = "technology" in types
    for r in _q(s, "SELECT entity_type, properties FROM entity WHERE demoted = 0 "
                   "ORDER BY entity_id"):
        t = types.get(r["entity_type"])
        if t is None:
            continue
        p = _props(r["properties"])
        # a few names per type, so the reviewer can tell WHAT a type holds (a product filed as
        # an organization reads at once); this goes to the user's own agent, like describe_entity
        ex = t.setdefault("examples", [])
        if len(ex) < examples and p.get("name"):
            ex.append(str(p["name"])[:80])
        for k, v in p.items():
            if k in ("name",) or v in (None, "", [], {}) or k in declared_props.get(
                    r["entity_type"], set()):
                continue
            t["undeclared_properties"][k] = t["undeclared_properties"].get(k, 0) + 1
        if r["entity_type"] in ("organization", "project") and name_signal(
                p.get("name") or "", has_tech):
            t["product_like_names"] += 1
    rel_rows = {r.key: {"key": r.key, "from": getattr(r, "from_", None),
                        "to": getattr(r, "to", None),
                        "description": " ".join(str(getattr(r, "description", "") or "").split()),
                        "edges": 0, "pending": 0} for r in rels}
    for r in _q(s, "SELECT rel_key, COUNT(*) AS n FROM relationship WHERE demoted = 0 "
                   "GROUP BY rel_key"):
        rel_rows.setdefault(r["rel_key"], {"key": r["rel_key"], "undeclared": True, "edges": 0,
                                           "pending": 0})["edges"] = int(r["n"] or 0)
    # pending findings per type / relationship, and the spans read as two competing types
    confusion: Dict[str, int] = {}
    confusion_ex: Dict[str, List[str]] = {}
    seen_span: Dict[tuple, Dict[str, Any]] = {}
    schema_pending = []
    for pid, p in fold.proposals.items():
        if (fold.resolutions.get(pid) or {}).get("status") in ("accepted", "rejected"):
            continue
        ch = p.get("change") or {}
        k = ch.get("kind")
        if k == "entity" and ch.get("entity_type") in types:
            types[ch["entity_type"]]["pending"] += 1
            for e in p.get("evidence") or []:
                if isinstance(e, dict) and e.get("chunk_id"):
                    key = (e.get("chunk_id"), e.get("char_start"), e.get("char_end"))
                    row = seen_span.setdefault(key, {"types": set(), "name": ch.get(
                        "entity_key")})
                    row["types"].add(ch["entity_type"])
        elif k == "relationship" and ch.get("rel_key") in rel_rows:
            rel_rows[ch["rel_key"]]["pending"] += 1
        elif k == "schema_change":
            schema_pending.append({"proposal_id": pid, "op": ch.get("op"),
                                   "params": ch.get("params"), "origin": p.get("origin")})
    for row in seen_span.values():
        if len(row["types"]) > 1:
            pair = " / ".join(sorted(row["types"]))
            confusion[pair] = confusion.get(pair, 0) + 1
            if len(confusion_ex.setdefault(pair, [])) < 3 and row.get("name"):
                confusion_ex[pair].append(str(row["name"])[:80])
    # column headings recurring across extracted tables that no type declares as a property
    cols: Dict[str, int] = {}
    all_props = set().union(*declared_props.values()) if declared_props else set()
    for t in _q(s, "SELECT name FROM sqlite_master WHERE type = 'table' AND name LIKE 'xt\\_%' "
                   "ESCAPE '\\'"):
        name = t["name"]
        if not re.fullmatch(r"xt_[a-z0-9_]{1,80}", str(name or "")):
            continue
        for c in _q(s, f'PRAGMA table_info("{name}")'):
            cn = str(c.get("name") or "")
            if cn.startswith("_") or cn in _STRUCTURAL_COLS or cn in all_props:
                continue
            cols[cn] = cols.get(cn, 0) + 1
    frequent_cols = sorted(((k, v) for k, v in cols.items() if v >= 3),
                           key=lambda kv: (-kv[1], kv[0]))[:max_list]
    auto = {}
    try:
        if not full_auto_plan:
            # The full dry run mines hundreds of chunks with the extractor (measured 13 min on a
            # 7,000-entity memory): the cheap, deterministic parts only — the property promotions
            # and the product-type signal. `full_auto_plan` asks for everything.
            from .. import auto_schema as _as, products as _products
            topo_ = S._topo()
            auto = {"property_promotions": _as.plan_property_promotions(s, topo_)[:max_list],
                    "product_type": {k: v for k, v in _products.plan(s, topo_).items()
                                     if k not in ("examples", "doc_ids")},
                    "partial": "packs and long-tail types not planned here (slow); "
                               "GET /v1/schema/auto has the full plan"}
            raise StopIteration
        rep = S._auto_schema_pass(True, True, False) or {}
        auto = {"packs_to_activate": ((rep.get("packs") or {}).get("plan") or {}).get(
                    "activate") or [],
                "types_to_add": [{k: c.get(k) for k in ("type", "reason", "mined_spans",
                                                         "mined_documents")}
                                 for c in rep.get("apply") or []],
                "product_type": ((rep.get("product_type") or {}).get("plan") or {}),
                "property_promotions": rep.get("property_promotions") or [],
                "property_proposals": [{k: p.get(k) for k in ("type", "property", "support",
                                                               "documents")}
                                       for p in rep.get("property_proposals") or []]}
    except StopIteration:
        pass
    except Exception as exc:  # noqa: BLE001 - the plan is context, never required
        auto = {"error": f"{type(exc).__name__}: {exc}"}
    history = []
    try:
        from .. import schema_ops
        history = [{k: h.get(k) for k in ("change_id", "kind", "summary", "actor", "at")}
                   for h in (schema_ops.history(s, 15) or [])]
    except Exception:  # noqa: BLE001
        history = []
    tlist = []
    for t in types.values():
        live = t.get("nodes", 0)
        t["isolated_share"] = round(t["isolated"] / live, 3) if live else None
        t["undeclared_properties"] = dict(sorted(t["undeclared_properties"].items(),
                                                 key=lambda kv: -kv[1])[:8])
        tlist.append(t)
    tlist.sort(key=lambda t: (-(t.get("nodes") or 0), t["key"]))
    unused_types = [t["key"] for t in tlist if not t.get("retired") and not t.get("nodes")
                    and not t.get("pending") and not t.get("demoted")]
    unused_rels = sorted(k for k, r in rel_rows.items() if not r.get("edges")
                         and not r.get("pending"))
    return {"types": tlist, "relationships": sorted(rel_rows.values(),
                                                     key=lambda r: (-(r.get("edges") or 0),
                                                                    r["key"])),
            "unused_types": unused_types, "unused_relationships": unused_rels,
            "type_confusion": {k: {"spans": v, "examples": confusion_ex.get(k, [])}
                               for k, v in sorted(confusion.items(),
                                                  key=lambda kv: -kv[1])[:max_list]},
            "frequent_table_columns": dict(frequent_cols),
            "auto_schema_plan": auto, "schema_proposals_pending": schema_pending[:max_list],
            "recent_schema_changes": history,
            "ops": {"proposable": list(PROPOSABLE_OPS), "recommend_only": list(RECOMMEND_ONLY)},
            "how": ("Suggest changes that stay in line with this schema: extend it where the "
                    "memory's own counts show a gap (a type or relationship many findings need, a "
                    "property many nodes carry, a column many tables share), tighten a "
                    "description where findings are confused, retire what nothing uses. Every "
                    "suggestion is a PROPOSAL for the person with your reason and the counts; "
                    "nothing is applied. Renames, merges and retirements are never automatic.")}


def _auto_would_apply(ctx_auto: Dict[str, Any], op: str, params: Dict[str, Any]) -> bool:
    if op == "add_type":
        return any(t.get("type") == params.get("type") for t in ctx_auto.get("types_to_add") or [])
    if op == "add_property":
        return any(p.get("type") == params.get("type") and p.get("property") ==
                   params.get("property") for p in (ctx_auto.get("property_promotions") or []))
    return False


def propose(S, d: Dict[str, Any], run: str, who: str, model: Optional[str],
            reason: str, auto_plan: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    """File one schema suggestion as a `schema_change` proposal (or record a recommendation-only
    suggestion). Returns the per-item result; the caller records the `agent_reviewed` event."""
    from .. import schema_ops
    op = d.get("op")
    params = d.get("params") if isinstance(d.get("params"), dict) else {}
    evidence = d.get("evidence") if isinstance(d.get("evidence"), dict) else {}
    if op in RECOMMEND_ONLY:
        return {"status": "held", "op": op, "recommendation": True,
                "held": ("no single schema op does this — recorded as a recommendation for the "
                         "person" if op != "promote_property" else
                         "promotion rewrites existing values — recorded as a recommendation; "
                         "the engine's own auto-schema promotes only what it measured")}
    if op not in PROPOSABLE_OPS:
        raise ValueError(f"op must be one of {PROPOSABLE_OPS + RECOMMEND_ONLY}")
    s = S._store()
    # gate=False: the proposal path's preview (a preview attached to a proposal applies nothing)
    pv = schema_ops.preview(s, op, params, actor=who, gate=False)
    if pv.get("error"):
        raise ValueError(f"the schema would refuse this: {pv.get('error')}")
    grounding = {"basis": "agent_review", "evidence": evidence, "run": run,
                 **({"model": str(model)[:80]} if model else {})}
    change = schema_ops.proposal_change(op, params, preview_result=pv, grounding=grounding)
    counts = ", ".join(f"{k}: {v}" for k, v in list(evidence.items())[:6])
    item = {"change": change, "evidence": None, "confidence": None,
            "rationale": f"agent review: {reason}" + (f" ({counts})" if counts else "")}
    from . import activity as _activity
    with _activity.scope(run):
        r = S._propose_batch("agent_review", [item])
    if r.get("first_error"):
        raise ValueError(r["first_error"])
    res = (r.get("results") or [{}])[0]
    pid = res.get("proposal_id")
    out = {"status": "proposed", "op": op, "proposal_id": pid, "deduped": bool(res.get("deduped"))}
    if auto_plan is not None and _auto_would_apply(auto_plan, op, params):
        out["auto_schema_would_apply"] = True
    return out
