"""cg161 — REST for the Briefing (the contract in desktop/app/src/lib/briefing.ts).

    GET  /api/v1/briefing                              -> Briefing (the saved view; light pool;
                                                          never computed on the request)
    POST /api/v1/briefing/caught-up        {as_of}       -> {marker, undo_token}         writer
    POST /api/v1/briefing/caught-up/undo   {undo_token}  -> {marker}                     writer
    POST /api/v1/briefing/later            {line_id}     -> {line_id, back_at}           writer
    POST /api/v1/briefing/client-questions {line_id}     -> {line_id, count}             writer

Settle reuses POST /api/v1/conflicts/check and its undo, /api/v1/conflicts/undo_batch.
"""
from __future__ import annotations

import asyncio


def _guard():
    from ..server import _RestError, _read_only, _require_write_role
    if _read_only():
        raise _RestError(403, "read-only mode (CG_READ_ONLY=1): writes are disabled")
    _require_write_role()


async def rest_get(request):
    from starlette.responses import JSONResponse
    from .. import lanes
    from .. import server as S
    from . import view
    return JSONResponse(await lanes.light(view.read, S))


async def _write(request, fn):
    from starlette.responses import JSONResponse
    from .. import server as S
    _guard()
    body = await S._rest_body(request)
    try:
        out = await asyncio.to_thread(fn, S, body)
    except ValueError as e:
        raise S._RestError(400, str(e))
    except LookupError as e:                 # cg161c: not a line of the current briefing
        raise S._RestError(404, str(e.args[0] if e.args else e))
    return JSONResponse(out)


def _caught_up(S, body):
    from . import build as B, marker as M, view
    # what the page showed as new: folded into Earlier until something new arrives
    shown = view.read(S)
    return M.caught_up(S, body.get("as_of"), B.batch_of(shown))


def _undo(S, body):
    from . import marker as M
    return M.undo(S, body.get("undo_token"))


def _later(S, body):
    from . import marker as M
    return M.later(S, body.get("line_id"))


def _client_question(S, body):
    from . import marker as M
    return M.client_question(S, body.get("line_id"))


async def rest_caught_up(request):
    return await _write(request, _caught_up)


async def rest_caught_up_undo(request):
    return await _write(request, _undo)


async def rest_later(request):
    return await _write(request, _later)


async def rest_client_questions(request):
    return await _write(request, _client_question)


def routes():
    from starlette.routing import Route
    return [Route("/v1/briefing", rest_get, methods=["GET"]),
            Route("/v1/briefing/caught-up", rest_caught_up, methods=["POST"]),
            Route("/v1/briefing/caught-up/undo", rest_caught_up_undo, methods=["POST"]),
            Route("/v1/briefing/later", rest_later, methods=["POST"]),
            Route("/v1/briefing/client-questions", rest_client_questions, methods=["POST"])]
