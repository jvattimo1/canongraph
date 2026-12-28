"""REST for observations — a read.

    GET /api/v1/observations?subject=&measure=&period=&basis=&history=1&limit=
        with measure AND period: the one slot (`observation_at`); otherwise the list.
"""
from __future__ import annotations

import asyncio


async def rest_observations(request):
    from starlette.responses import JSONResponse
    from .. import server as S
    from . import service
    q = request.query_params
    subject = q.get("subject") or ""
    if not subject.strip():
        raise S._RestError(400, "'subject' (an entity id or name) is required")
    s = S._store()
    if q.get("measure") and q.get("period") and not q.get("history"):
        out = await asyncio.to_thread(service.observation_at, s, subject, q["measure"],
                                      q["period"], q.get("basis") or None)
    else:
        out = await asyncio.to_thread(
            service.observations, s, subject, q.get("measure") or None, q.get("period") or None,
            q.get("basis") or None, q.get("history") in ("1", "true"),
            S._qp_int(request, "limit", 200))
    if "error" in out:
        raise S._RestError(404 if out.get("code") == "not_found" else 400, out["error"])
    return JSONResponse(out)


def routes():
    from starlette.routing import Route
    return [Route("/v1/observations", rest_observations, methods=["GET"])]
