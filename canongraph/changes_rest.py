"""REST for what changed (cg49, canongraph/changes.py) — reads.

    GET /api/v1/what-changed?since=<event id | ISO date>&import=<id>&limit=
        one digest: of an import, of everything after `since`, or of the latest import
    GET /api/v1/what-changed/imports?limit=
        the newest imports with their change sets (the Activity cards, Home)

Both read the conflicts index as it stands (never built on the request in the desktop engine —
the worker builds it after a batch); `conflicts_checked: false` says it is not ready yet.
"""
from __future__ import annotations

import asyncio


async def rest_what_changed(request):
    from starlette.responses import JSONResponse
    from . import changes, server as S
    q = request.query_params
    limit = max(1, min(S._qp_int(request, "limit", changes.MAX_LINES), 200))
    since, imp = q.get("since") or None, q.get("import") or None
    try:
        if since is not None and since.isdigit() and imp is None:
            # cg166: the page's "since you were last here" digest (an event id): last-good, saved
            # for the next launch, its first compute on the start-up queue
            from . import lastgood
            out = await asyncio.to_thread(
                lastgood.route, S, "what-changed", (since, limit),
                lambda: changes.what_changed(S, since, None, limit, False), persist=True,
                building={"head_event_id": 0, "since_event_id": None, "lines": [],
                          "documents": [], "counts": {}})
            out = dict(out)
        else:
            out = await asyncio.to_thread(changes.what_changed, S, since, imp, limit, False)
    except ValueError as e:
        raise S._RestError(400, str(e))
    if out.get("code") == "not_found":
        raise S._RestError(404, out["error"])
    # cg70: outputs built from templates whose sources moved — the "Since you were last here" card
    try:
        from .templates import rest as _tpl
        out["stale_outputs"] = await asyncio.to_thread(_tpl.stale_outputs)
    except Exception:  # noqa: BLE001 - an older store or no outputs folder: the digest stands alone
        out["stale_outputs"] = []
    return JSONResponse(out)


async def rest_imports(request):
    from starlette.responses import JSONResponse
    from . import changes, server as S
    limit = max(1, min(S._qp_int(request, "limit", 10), 50))
    from . import lastgood
    return JSONResponse(await asyncio.to_thread(
        lastgood.route, S, "what-changed-imports", limit,
        lambda: changes.list_imports(S, limit, False), persist=True,
        building={"imports": [], "head_event_id": 0, "conflicts_checked": False}))


def routes():
    from starlette.routing import Route
    return [Route("/v1/what-changed", rest_what_changed, methods=["GET"]),
            Route("/v1/what-changed/imports", rest_imports, methods=["GET"])]
