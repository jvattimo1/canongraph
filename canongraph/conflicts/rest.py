"""REST for conflicts — thin: parse, gate, hand to service.

    GET  /api/v1/conflicts?entity=&type=&verdict=&min_materiality=&limit=&status=   read
         (status=updates: the newer-source changes the recency rule applied by itself;
          status=auto (K1): the disagreements the classification resolved by itself)
    POST /api/v1/conflicts/resolve {id, resolution, pick?, outdated?, scopes?, note?} writer
    POST /api/v1/conflicts/undo    {id}                                               writer
    POST /api/v1/conflicts/resolve_batch {ids | filter, resolution, keep_value?, note?}  writer
    POST /api/v1/conflicts/undo_batch    {batch_id}                                   writer
    POST /api/v1/conflicts/resolve_question {entity_id, aspect, resolution, keep_value?} writer
    GET  /api/v1/conflicts/issues?status=open|checked&limit=&entity=            read  (cg83: the
         Conflicts page — genuine disagreements as a ranked, grouped call-out list)
    POST /api/v1/conflicts/check {entity_id, aspect, answer: a|b|both|neither, keep_value?, note?}
         writer — an OPTIONAL answer; undo with /conflicts/undo_batch
    GET  /api/v1/possible_same?entity_id=                                             read  (cg83)
    GET  /api/v1/documents/{doc_id}/consistency                                       read
    GET  /api/v1/reliability                                                          read
"""
from __future__ import annotations

import asyncio


def _guard():
    from ..server import _RestError, _read_only, _require_write_role
    if _read_only():
        raise _RestError(403, "read-only mode (CG_READ_ONLY=1): writes are disabled")
    _require_write_role()


async def rest_settings(request):
    from . import tables_setting
    return await tables_setting.rest_settings(request)


async def rest_list(request):
    from starlette.responses import JSONResponse
    from .. import server as S
    from . import service
    q = request.query_params
    try:
        mm = float(q.get("min_materiality") or 0)
    except ValueError:
        raise S._RestError(400, "'min_materiality' must be a number")
    status = q.get("status") or "open"
    if status not in ("open", "resolved", "all", "updates", "auto"):
        raise S._RestError(400, "'status' must be open, resolved, auto, all or updates")
    verdict = q.get("verdict") or None
    from .detect import VERDICTS
    if verdict and verdict not in VERDICTS:
        raise S._RestError(400, f"'verdict' must be one of {VERDICTS}")
    limit = max(1, min(S._qp_int(request, "limit", 50), 500))
    args = (q.get("entity") or None, q.get("type") or None, verdict, mm, limit,
            status, q.get("aspect") or None, q.get("collapse") in ("1", "true"),
            q.get("questions") in ("1", "true"),
            q.get("queue") if q.get("queue") in ("person", "doubts") else None,
            q.get("mentions") in ("1", "true"))
    from .. import lastgood
    # cg156: the last answer while one refresh runs (desktop); this process's own resolution is
    # always shown at once (own_exact). cg163: the compute never builds the base (`_screen`).
    return JSONResponse(await asyncio.to_thread(
        lastgood.route, S, "conflicts-list", args,
        lambda: _screen(lambda: service.listing(S, *args), _listing_building),
        own_exact=True, keep=_settled))


async def rest_resolve(request):
    from starlette.responses import JSONResponse
    from .. import server as S
    from . import service
    _guard()
    body = await S._rest_body(request)
    cid = body.get("id")
    if not isinstance(cid, str) or not cid:
        raise S._RestError(400, "'id' (a conflict id) is required")
    try:
        out = await asyncio.to_thread(
            service.resolve, S, cid, body.get("resolution"), S._actor(), body.get("pick"),
            body.get("outdated"), body.get("scopes"), body.get("note"))
    except ValueError as e:
        raise S._RestError(400, str(e))
    return JSONResponse(out)


async def rest_undo(request):
    from starlette.responses import JSONResponse
    from .. import server as S
    from . import service
    _guard()
    body = await S._rest_body(request)
    cid = body.get("id")
    if not isinstance(cid, str) or not cid:
        raise S._RestError(400, "'id' (a conflict id) is required")
    try:
        out = await asyncio.to_thread(service.undo, S, cid, S._actor())
    except ValueError as e:
        raise S._RestError(400, str(e))
    return JSONResponse(out)


async def rest_resolve_batch(request):
    """cg31: one decision for many — a near-duplicate cluster's `ids`, or `filter` {verdict,
    aspect, entity} (every open conflict of one kind). Undo with /v1/conflicts/undo_batch."""
    from starlette.responses import JSONResponse
    from .. import server as S
    from . import service
    _guard()
    body = await S._rest_body(request)
    try:
        out = await asyncio.to_thread(
            service.resolve_many, S, body.get("ids"), body.get("resolution"), S._actor(),
            body.get("keep_value"), body.get("note"), body.get("filter"))
    except ValueError as e:
        raise S._RestError(400, str(e))
    return JSONResponse(out)


async def rest_resolve_question(request):
    """cg31: answer one question — `{entity_id, aspect, resolution, keep_value?, verdict?}`."""
    from starlette.responses import JSONResponse
    from .. import server as S
    from . import service
    _guard()
    body = await S._rest_body(request)
    for f in ("entity_id", "aspect", "resolution"):
        if not isinstance(body.get(f), str) or not body.get(f):
            raise S._RestError(400, f"'{f}' is required")
    try:
        out = await asyncio.to_thread(
            service.resolve_question, S, body["entity_id"], body["aspect"], body["resolution"],
            S._actor(), body.get("keep_value"), body.get("note"), body.get("verdict") or "conflict")
    except ValueError as e:
        raise S._RestError(400, str(e))
    return JSONResponse(out)


async def rest_undo_batch(request):
    from starlette.responses import JSONResponse
    from .. import server as S
    from . import service
    _guard()
    body = await S._rest_body(request)
    try:
        out = await asyncio.to_thread(service.undo_batch, S, body.get("batch_id"), S._actor())
    except ValueError as e:
        raise S._RestError(400, str(e))
    return JSONResponse(out)


async def rest_issues(request):
    from starlette.responses import JSONResponse
    from .. import server as S
    from . import issues
    q = request.query_params
    status = q.get("status") or "open"
    if status not in ("open", "checked"):
        raise S._RestError(400, "'status' must be open or checked")
    limit = max(1, min(S._qp_int(request, "limit", 60), 300))
    ent = q.get("entity") or None
    from .. import lastgood
    # cg156: 15 of these computed side by side during an import; now one compute at a time, the
    # last answer while it runs (desktop), a person's own check shown at once (own_exact)
    return JSONResponse(await asyncio.to_thread(
        lastgood.route, S, "conflicts-issues", (status, limit, ent),
        lambda: _screen(lambda: issues.issues(S, status, limit, ent),
                        lambda: _issues_building(status)),
        own_exact=True, keep=_settled))


async def rest_check(request):
    from starlette.responses import JSONResponse
    from .. import server as S
    from . import issues
    _guard()
    body = await S._rest_body(request)
    for f in ("entity_id", "aspect", "answer"):
        if not isinstance(body.get(f), str) or not body.get(f):
            raise S._RestError(400, f"'{f}' is required")
    try:
        out = await asyncio.to_thread(issues.check, S, body["entity_id"], body["aspect"],
                                      body["answer"], S._actor(), body.get("keep_value"),
                                      body.get("note"))
    except ValueError as e:
        raise S._RestError(400, str(e))
    return JSONResponse(out)


async def rest_possible_same(request):
    from starlette.responses import JSONResponse
    from .. import server as S
    from .. import context_notes as CN
    eid = request.query_params.get("entity_id") or None

    def _run():
        got = CN.possible_same(S)
        if eid:
            return {"entity_id": eid, "notes": got.get(eid, [])}
        seen, pairs = set(), []
        for v in got.values():
            for n in v:
                if n["proposal_id"] not in seen:
                    seen.add(n["proposal_id"])
                    pairs.append(n)
        return {"count": len(pairs), "pairs": pairs}
    return JSONResponse(await asyncio.to_thread(_run))


async def rest_consistency(request):
    from starlette.responses import JSONResponse
    from .. import server as S
    from . import service
    doc_id = request.path_params["doc_id"]
    return JSONResponse(await asyncio.to_thread(service.consistency, S, doc_id))


async def rest_reliability(request):
    from starlette.responses import JSONResponse
    from .. import server as S
    from . import reliability as R

    def _run():
        s = S._store()
        rel = R.from_store(s)
        docs = sorted(set(rel.good) | set(rel.bad))
        return {"documents": [{"doc_id": d, **rel.of(d)} for d in docs],
                "model": "(1 + confirmed) / (2 + confirmed + contradicted); weight = "
                         "min(1, reliability / 0.5) — only people's resolutions count"}
    return JSONResponse(await asyncio.to_thread(_run))


# ── cg163: the Conflicts screens on the desktop engine ─────────────────────────────────────────

BUILDING_RETRY_S = 5


def _screen(compute, building):
    """A Conflicts screen's body. On the desktop engine the conflicts base is never built on the
    request (`service.display`): the newest base there is serves, people's decisions laid over it
    exactly, and a base older than the log marks the body `updating` (with `as_of_event`, the log
    head it was built at) while one bounded background rebuild runs. With no base at all the body
    is `building` (empty, `retry_after` seconds). Elsewhere (MCP, CLI, tests): exact, as before."""
    from .. import derived
    from . import service
    if not derived.stale_reads_ok():
        return compute()
    with service.display():
        try:
            body = compute()
        except service.TooLarge:
            body = building()
            from .. import derived as _derived
            body.update({"building": False, "unavailable": True, "too_large": True,
                         "message": _derived.TOO_LARGE})
            body.pop("retry_after", None)
            return body
        except service.Building:
            return building()
        as_of = service.display_as_of()
    if as_of is not None and isinstance(body, dict):
        body = dict(body)
        body["updating"] = True
        try:
            body["as_of_event"] = int(as_of[0])
        except Exception:  # noqa: BLE001
            pass
    return body


def _settled(body) -> bool:
    """A body worth serving again: neither `building` nor made from an older base (cg163)."""
    return not (isinstance(body, dict) and (body.get("building") or body.get("as_of_event")
                                            is not None))


def _issues_building(status: str):
    return {"status": status, "count": 0, "shown": 0, "open": 0, "checked": 0, "explained": 0,
            "headline": "Looking for disagreements",
            "companies": [], "issues": [], "building": True, "retry_after": BUILDING_RETRY_S}


def _listing_building():
    return {"groups": [], "count": 0, "total": 0, "by_verdict": {}, "by_aspect": {},
            "updates": 0, "about_mentions": 0, "mentions_shown": False, "auto": 0,
            "by_class": {}, "building": True, "retry_after": BUILDING_RETRY_S}


def routes():
    from starlette.routing import Route
    return [Route("/v1/conflicts", rest_list, methods=["GET"]),
            Route("/v1/conflicts/issues", rest_issues, methods=["GET"]),
            Route("/v1/conflicts/check", rest_check, methods=["POST"]),
            Route("/v1/possible_same", rest_possible_same, methods=["GET"]),
            Route("/v1/conflicts/settings", rest_settings, methods=["GET", "POST"]),
            Route("/v1/conflicts/resolve", rest_resolve, methods=["POST"]),
            Route("/v1/conflicts/undo", rest_undo, methods=["POST"]),
            Route("/v1/conflicts/resolve_batch", rest_resolve_batch, methods=["POST"]),
            Route("/v1/conflicts/undo_batch", rest_undo_batch, methods=["POST"]),
            Route("/v1/conflicts/resolve_question", rest_resolve_question, methods=["POST"]),
            Route("/v1/documents/{doc_id}/consistency", rest_consistency, methods=["GET"]),
            Route("/v1/reliability", rest_reliability, methods=["GET"])]
