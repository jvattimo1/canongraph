"""Thin REST read routes over verbs that were MCP-only (2.1 gaps).

    GET /api/v1/gaps?entity_type=&threshold=&min_peers=&limit=
    GET /api/v1/contradictions?entity_type=&property=&min_confidence=&max_gap_days=&limit=

Both call the SAME functions the MCP tools do (server.gaps / server.contradictions), read-only,
for the active memory; bad numbers are a 400, not a 500.
"""
from __future__ import annotations

import asyncio


def _qp_float(request, name):
    from .server import _RestError
    v = request.query_params.get(name)
    if v in (None, ""):
        return None
    try:
        return float(v)
    except ValueError:
        raise _RestError(400, f"'{name}' must be a number")


async def rest_gaps(request):
    from starlette.responses import JSONResponse
    from . import server as S
    q = request.query_params
    kw = {"entity_type": q.get("entity_type") or None, "threshold": _qp_float(request, "threshold"),
          "min_peers": S._qp_int(request, "min_peers", None),
          "limit": S._qp_int(request, "limit", None)}
    from . import lastgood
    return JSONResponse(await asyncio.to_thread(
        lastgood.route, S, "gaps", tuple(sorted(kw.items())), lambda: S.gaps(**kw),
        persist=True, building={"gaps": [], "gaps_total": 0, "gaps_returned": 0,
                                "capped": False}))


async def rest_contradictions(request):
    from starlette.responses import JSONResponse
    from . import server as S
    q = request.query_params
    kw = {"entity_type": q.get("entity_type") or None, "property": q.get("property") or None,
          "min_confidence": _qp_float(request, "min_confidence"),
          "max_gap_days": _qp_float(request, "max_gap_days"),
          "limit": S._qp_int(request, "limit", None)}
    from . import lastgood
    return JSONResponse(await asyncio.to_thread(
        lastgood.route, S, "contradictions", tuple(sorted(kw.items())),
        lambda: S.contradictions(**kw), persist=True,
        building={"contradictions": [], "contradiction_count": 0, "total": 0,
                  "truncated": False}))


async def rest_requests(request):
    """GET /v1/requests?status=&category=&limit= (cg320) - the project's request list(s): rows with status,
    linked documents and changes. A read of what is stored (no model); saved beside the project like the
    other derived views."""
    from starlette.responses import JSONResponse
    from . import lanes, requestlist as _rl, server as S
    q = request.query_params
    limit = S._qp_int(request, "limit", None)
    body = await lanes.light(_rl.read_for_ai, S, q.get("status") or None, q.get("category") or None, limit or 200)
    if isinstance(body, dict) and body.get("code") == "bad_args":
        raise S._RestError(400, body["error"])
    return JSONResponse(body)


async def rest_findings(request):
    """GET /v1/findings?kind=&person=&state= (cg321) - the one list of things worth a look. Read only, no model."""
    from starlette.responses import JSONResponse
    from . import findings as _fd, lanes, server as S
    q = request.query_params
    body = await lanes.light(_fd.read_for_screen, S, q.get("kind") or None, q.get("person") or None, q.get("state") or "open")
    if isinstance(body, dict) and body.get("code") == "bad_args":
        raise S._RestError(400, body["error"])
    return JSONResponse(body)


async def rest_week(request):
    """GET /v1/week?days=7 (cg338) - what happened on the project in the last days, in plain words. Read only, no model,
    nothing built: a part whose saved result is not there yet is left out and named in `skipped`."""
    from starlette.responses import JSONResponse
    from . import lanes, server as S, week as _wk
    days = S._qp_int(request, "days", None)
    return JSONResponse(await lanes.light(_wk.read_for_app, S, 7 if days is None else days))


async def rest_findings_mark(request):
    """POST /v1/findings/mark {id, state: done | dismissed | open} (cg321) - the person's word on one finding
    (open = undo). An action item's word is the follow-through mark itself."""
    import asyncio
    from starlette.responses import JSONResponse
    from . import findings as _fd, server as S
    if S._read_only():
        raise S._RestError(403, "read-only mode (CG_READ_ONLY=1): writes are disabled")
    S._require_write_role()
    body = await S._rest_body(request)
    fid, state = body.get("id"), body.get("state")
    if not isinstance(fid, str) or not fid or state not in _fd.STATES:
        raise S._RestError(400, "'id' and 'state' (done, dismissed or open) are required")

    def run():
        try:
            return _fd.mark(S, fid, state)
        except ValueError as e:
            raise S._RestError(400, str(e))
        except LookupError as e:
            raise S._RestError(404, str(e))
    return JSONResponse(await asyncio.to_thread(run))


async def rest_context_pack(request):
    """POST /v1/context_pack {question|topic, max_tokens?, format: markdown|json} — a READ (it
    persists nothing); the same brief the MCP `context_pack` tool returns."""
    from starlette.responses import JSONResponse
    from . import context_pack as _cp, server as S
    body = await S._rest_body(request)
    topic = body.get("question") or body.get("topic")
    if not isinstance(topic, str) or not topic.strip():
        raise S._RestError(400, "'question' or 'topic' is required")
    mt = body.get("max_tokens")
    if mt is not None and (isinstance(mt, bool) or not isinstance(mt, int) or mt < 1):
        raise S._RestError(400, "'max_tokens' must be a positive integer")
    fmt = body.get("format") or "markdown"
    if fmt not in ("markdown", "json"):
        raise S._RestError(400, "'format' must be 'markdown' or 'json'")
    return JSONResponse(await asyncio.to_thread(_cp.pack, S, topic, mt, fmt))


def routes():
    from starlette.routing import Route
    from . import clients_rest as _clients
    from . import claude_code_integration as _cci
    return [*_cci.routes(), Route("/v1/gaps", rest_gaps, methods=["GET"]),
            Route("/v1/contradictions", rest_contradictions, methods=["GET"]),
            Route("/v1/requests", rest_requests, methods=["GET"]),
            Route("/v1/findings", rest_findings, methods=["GET"]),
            Route("/v1/findings/mark", rest_findings_mark, methods=["POST"]),
            Route("/v1/week", rest_week, methods=["GET"]),
            Route("/v1/context_pack", rest_context_pack, methods=["POST"]),
            *_clients.routes()]
