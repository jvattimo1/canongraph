"""REST routes for editing ONE fact from the app (CG 2.3) — the dossier's Retract / Merge / Alias /
Distrust / Confirm, which were disabled buttons until now.

    GET  /api/v1/facts/impact?entity_id=     what acting on this entity would touch            read
    POST /api/v1/facts/retract               {entity_id} | {rel_key, from_id, to_id}          writer
    POST /api/v1/facts/merge                 {winner_id, loser_id}                            writer
    POST /api/v1/facts/alias                 {entity_id, alias}                               writer
    POST /api/v1/facts/confirm               {entity_id, undo?}                               writer
    POST /api/v1/facts/distrust              {entity_id, undo?}                               writer
    POST /api/v1/proposals/duplicates        {entity_type?} -> merge proposals for review     writer

The app speaks ENTITY IDS (that is what the graph and the dossier hold); the MCP verbs speak natural
keys. Each route recovers the key the verb needs from the entity's CURRENT row
(`server._identity_key`: the identifying value, or a dict for a composite identity) and then calls
the SAME verb an agent calls — `retract`, `merge`, `alias`, `confirm` — so the gates, the refusals
(retracting a merge winner, aliasing a key that owns its own entity) and the log events are exactly
the agent's. Nothing here writes an event of its own except `distrust`, which appends the same
contentless `demotion` / `promotion` marker pruning uses, for ONE target (the MCP `distrust` acts on
a whole origin).

Every write is gated where it runs: `_write_guard()` here AND the verb's own `@_gate_data_write`.
"""
from __future__ import annotations

import asyncio
from datetime import datetime, timezone
from typing import Any, Dict


def _S():
    from . import server as S
    return S


def _write_guard():
    S = _S()
    if S._read_only():
        raise S._RestError(403, "read-only mode (CG_READ_ONLY=1): writes are disabled")
    S._require_write_role()


def _err(status: int, msg: str, **extra):
    return _S()._RestError(status, msg, **extra)


def entity_row(entity_id: str) -> Dict[str, Any]:
    """The CURRENT materialized row for `entity_id` — following a merge redirect, so an id the app
    still holds for a merged-away entity lands on its winner — or a 404."""
    S = _S()
    s = S._store()
    rows = s.entities_by_ids([entity_id])
    if not rows and ":" in entity_id:
        # a merged-away id: follow merged_into to the survivor
        etype = entity_id.split(":", 1)[0]
        try:
            follow = s._follow_merged(etype, entity_id)
        except Exception:
            follow = entity_id
        if follow != entity_id:
            rows = s.entities_by_ids([follow])
    if not rows:
        raise _err(404, f"no entity {entity_id!r} in this memory — it may have been merged or "
                        f"removed", reason="not_found")
    return rows[0]


def marker_target(row: Dict[str, Any]) -> Dict[str, Any]:
    """The contentless marker target for an entity — the SAME identity `confirm`/`prune` use."""
    return {"type": "entity", "entity_type": row["entity_type"], "natural_key": row["natural_key"]}


def _display(row: Dict[str, Any]) -> str:
    from .display import display_name
    try:
        return display_name(row)
    except Exception:
        return str((row.get("properties") or {}).get("name") or row.get("natural_key"))


def impact(entity_id: str) -> Dict[str, Any]:
    """What acting on this entity touches: its relationships (a retract cascades them), the
    documents that mention it (they survive, minus the mention), whether it is currently demoted or
    vouched for, and whether a retract would be REFUSED (a merge winner / alias target)."""
    from . import prune as _prune
    S = _S()
    s = S._store()
    row = entity_row(entity_id)
    eid = row["entity_id"]
    rels = [r for r in s.current_relationships()
            if r.get("from_entity_id") == eid or r.get("to_entity_id") == eid]
    try:
        docs = s.documents_referencing([eid])
    except Exception:
        docs = []
    target = marker_target(row)
    tk = _prune._target_key(target)
    demoted = tk in {_prune._target_key(p.get("target") or {}) for p in _prune.current_demotions(s)}
    verified = bool(_prune.current_verifications(s).get(tk))
    key = S._identity_key(row)
    refused = None
    try:
        if s._entity_has_folded_in_identities(row["entity_type"], key):
            refused = ("Other names were merged or aliased into this entity, so it cannot be "
                       "retracted in this version. Retract before merging, or keep it.")
    except Exception:
        pass
    return {
        "entity_id": eid, "entity_type": row["entity_type"], "name": _display(row),
        "key": key, "relationships": len(rels), "documents": len(docs),
        "demoted": demoted, "verified": verified, "retract_refused": refused,
    }


def retract_entity(entity_id: str) -> Dict[str, Any]:
    S = _S()
    row = entity_row(entity_id)
    before = impact(row["entity_id"])
    if before["retract_refused"]:
        raise _err(409, before["retract_refused"], reason="retract_refused")
    out = S.retract(target="entity", entity_type=row["entity_type"], key=S._identity_key(row))
    if isinstance(out, dict) and out.get("error"):
        raise _err(400, out["error"])
    return {"retracted": "entity", "entity_id": row["entity_id"], "name": before["name"],
            "removed_events": out.get("removed"), "relationships": before["relationships"]}


def retract_relationship(rel_key: str, from_id: str, to_id: str) -> Dict[str, Any]:
    S = _S()
    frm, to = entity_row(from_id), entity_row(to_id)
    out = S.retract(target="relationship", rel_key=rel_key, from_key=S._identity_key(frm),
                    to_key=S._identity_key(to))
    if isinstance(out, dict) and out.get("error"):
        raise _err(400, out["error"])
    if not out.get("removed"):
        raise _err(404, f"no {rel_key!r} relationship between those two entities",
                   reason="not_found")
    return {"retracted": "relationship", "rel_key": rel_key, "from_id": frm["entity_id"],
            "to_id": to["entity_id"], "removed_events": out.get("removed")}


def merge_entities(winner_id: str, loser_id: str) -> Dict[str, Any]:
    S = _S()
    w, l = entity_row(winner_id), entity_row(loser_id)
    if w["entity_id"] == l["entity_id"]:
        raise _err(400, "those are already the same entity")
    if w["entity_type"] != l["entity_type"]:
        raise _err(400, f"only two entities of the same type can be merged "
                        f"({w['entity_type']} vs {l['entity_type']})", reason="type_mismatch")
    names = (_display(w), _display(l))
    out = S.merge(w["entity_type"], S._identity_key(w), S._identity_key(l))
    if isinstance(out, dict) and out.get("error"):
        raise _err(400, out["error"])
    return {"merged": True, "entity_type": w["entity_type"], "winner_id": out.get("winner_id")
            or w["entity_id"], "winner": names[0], "loser": names[1]}


def alias_entity(entity_id: str, alias_key: str) -> Dict[str, Any]:
    S = _S()
    row = entity_row(entity_id)
    alias_key = alias_key.strip()
    if not alias_key:
        raise _err(400, "an alias needs some text")
    key = S._identity_key(row)
    if isinstance(key, dict):
        raise _err(400, f"a {row['entity_type']} is identified by several properties "
                        f"({', '.join(key)}), so a single alternate name cannot point at it",
                   reason="composite_identity")
    try:
        out = S.alias(row["entity_type"], key, alias_key)
    except ValueError as e:
        raise _err(400, str(e))
    if isinstance(out, dict) and out.get("error"):
        raise _err(409, out["error"], reason="alias_owns_entity")
    return {"aliased": True, "entity_id": out.get("canonical_id") or row["entity_id"],
            "alias": alias_key, "name": _display(row)}


def confirm_entity(entity_id: str, undo: bool = False) -> Dict[str, Any]:
    from . import prune as _prune
    S = _S()
    row = entity_row(entity_id)
    spec = _prune.target_spec(marker_target(row))
    out = S.confirm(spec, undo=bool(undo))
    if not (out.get("confirmed") or out.get("withdrawn")):
        raise _err(400, out.get("message") or "could not confirm that fact")
    return {"entity_id": row["entity_id"], "confirmed": not undo, "promoted": out.get("promoted", 0)}


def distrust_entity(entity_id: str, undo: bool = False) -> Dict[str, Any]:
    """Demote ONE entity out of trusted recall (reversible), or restore it. The marker is the same
    one pruning writes (tier soft, no deadline — so it never ages into a hard commit), so a fact
    pruning demoted is restored by the same `undo`."""
    from . import prune as _prune
    S = _S()
    s = S._store()
    row = entity_row(entity_id)
    target = marker_target(row)
    tk = _prune._target_key(target)
    demoted = tk in {_prune._target_key(p.get("target") or {}) for p in _prune.current_demotions(s)}
    actor = S._actor()
    changed = False
    from . import deferred as _deferred
    with _deferred.section(S, s):
        if undo and demoted:
            s.append_events([{"kind": "promotion", "payload": {"target": target, "actor": actor}}])
            changed = True
        elif not undo and not demoted:
            s.append_events([{"kind": "demotion", "payload": {
                "target": target, "actor": actor, "tier": "soft"}}])
            changed = True
        if changed:
            s.apply_incremental()
    return {"entity_id": row["entity_id"], "demoted": not undo, "changed": changed,
            "at": datetime.now(timezone.utc).isoformat()}


# ── handlers ───────────────────────────────────────────────────────────────────────────────────

def _json(obj, status: int = 200):
    from starlette.responses import JSONResponse
    return JSONResponse(obj, status_code=status)


def _str(body: Dict, key: str) -> str:
    return _S()._require_str(body, key)


async def rest_impact(request):
    eid = request.query_params.get("entity_id") or ""
    if not eid:
        raise _err(400, "'entity_id' is required")
    return _json(await asyncio.to_thread(impact, eid))


async def rest_retract(request):
    _write_guard()
    body = await _S()._rest_body(request)
    if body.get("rel_key"):
        rk, f, t = _str(body, "rel_key"), _str(body, "from_id"), _str(body, "to_id")
        return _json(await asyncio.to_thread(retract_relationship, rk, f, t))
    eid = _str(body, "entity_id")
    return _json(await asyncio.to_thread(retract_entity, eid))


async def rest_merge(request):
    _write_guard()
    body = await _S()._rest_body(request)
    w, l = _str(body, "winner_id"), _str(body, "loser_id")
    return _json(await asyncio.to_thread(merge_entities, w, l))


async def rest_alias(request):
    _write_guard()
    body = await _S()._rest_body(request)
    eid, alias = _str(body, "entity_id"), _str(body, "alias")
    return _json(await asyncio.to_thread(alias_entity, eid, alias))


async def rest_confirm(request):
    _write_guard()
    body = await _S()._rest_body(request)
    eid = _str(body, "entity_id")
    return _json(await asyncio.to_thread(confirm_entity, eid, body.get("undo") is True))


async def rest_distrust(request):
    _write_guard()
    body = await _S()._rest_body(request)
    eid = _str(body, "entity_id")
    return _json(await asyncio.to_thread(distrust_entity, eid, body.get("undo") is True))


async def rest_find_duplicates(request):
    """POST /v1/proposals/duplicates {entity_type?} — file MERGE PROPOSALS for the probable
    duplicates the scorer is confident about (MCP `propose(kind="duplicates")`). cg80: the
    self-resolve pass then answers, in the background, what the evidence settles (merged, or kept
    apart — canongraph/selfresolve.py); only the ambiguous pairs wait in Needs you."""
    _write_guard()
    S = _S()
    body = await S._rest_body(request) if await request.body() else {}
    etype = body.get("entity_type")
    if etype is not None and not isinstance(etype, str):
        raise _err(400, "'entity_type' must be a string")
    out = await asyncio.to_thread(lambda: S.propose_duplicates(entity_type=etype or None,
                                                               limit=50))
    if isinstance(out, dict) and out.get("error"):
        raise _err(400, out["error"])
    return _json(out)


# ── e2: the name book (canongraph/namebook.py) ──────────────────────────────────────────────────
#   GET  /api/v1/names?name=                  one name's group and candidates (cg.names)       read
#   GET  /api/v1/names/corrections            the person's corrections in force + AI proposals read
#   POST /api/v1/names/same        {a, b}     "these two written names are one thing"           writer
#   POST /api/v1/names/different   {a, b}     "these are different" (wins over every rule)      writer
#   POST /api/v1/names/undo        {id}       undo a correction                                 writer
#   POST /api/v1/names/proposals/answer {id, outcome: approved|declined}                        writer

def _names_call(fn, *a):
    from . import namebook as _nb
    try:
        return fn(*a)
    except _nb.NamesError as e:
        raise _err(404 if e.code == "not_found" else 400, str(e), reason=e.code)


async def rest_names(request):
    from . import namebook as _nb
    name = (request.query_params.get("name") or "").strip()
    if not name:
        raise _err(400, "'name' is required")
    return _json(await asyncio.to_thread(lambda: _nb.names(_S()._store(), name)))


async def rest_names_corrections(request):
    from . import namebook as _nb

    def _get():
        s = _S()._store()
        return {"corrections": _nb.corrections(s), "proposals": _nb.pending(s),
                "state": _nb.state(s)}          # e2 round 5: "updating" until a change lands
    return _json(await asyncio.to_thread(_get))


def _names_write(kind):
    async def handler(request):
        from . import namebook as _nb
        _write_guard()
        body = await _S()._rest_body(request)
        a, b = _str(body, "a"), _str(body, "b")
        actor = _S()._actor()
        return _json(await asyncio.to_thread(
            lambda: _names_call(_nb.record, _S()._store(), kind, a, b, actor)))
    return handler


async def rest_names_undo(request):
    from . import namebook as _nb
    _write_guard()
    body = await _S()._rest_body(request)
    eid = body.get("id")
    actor = _S()._actor()
    return _json(await asyncio.to_thread(lambda: _names_call(_nb.undo, _S()._store(), eid, actor)))


async def rest_names_answer(request):
    from . import namebook as _nb
    _write_guard()
    body = await _S()._rest_body(request)
    pid, outcome = body.get("id"), _str(body, "outcome")
    actor = _S()._actor()
    return _json(await asyncio.to_thread(
        lambda: _names_call(_nb.answer, _S()._store(), pid, outcome, actor)))


def routes():
    from starlette.routing import Route
    from . import namebook as _nb
    return [
        Route("/v1/names", rest_names, methods=["GET"]),
        Route("/v1/names/corrections", rest_names_corrections, methods=["GET"]),
        Route("/v1/names/same", _names_write(_nb.KIND_SAME), methods=["POST"]),
        Route("/v1/names/different", _names_write(_nb.KIND_DIFFERENT), methods=["POST"]),
        Route("/v1/names/undo", rest_names_undo, methods=["POST"]),
        Route("/v1/names/proposals/answer", rest_names_answer, methods=["POST"]),
        Route("/v1/proposals/duplicates", rest_find_duplicates, methods=["POST"]),
        Route("/v1/facts/impact", rest_impact, methods=["GET"]),
        Route("/v1/facts/retract", rest_retract, methods=["POST"]),
        Route("/v1/facts/merge", rest_merge, methods=["POST"]),
        Route("/v1/facts/alias", rest_alias, methods=["POST"]),
        Route("/v1/facts/confirm", rest_confirm, methods=["POST"]),
        Route("/v1/facts/distrust", rest_distrust, methods=["POST"]),
    ]


__all__ = ["routes", "impact", "entity_row", "marker_target"]
