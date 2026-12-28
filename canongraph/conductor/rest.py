"""REST routes for the conductor — thin: parse, gate, hand to `jobs` / `answer`.

    POST /api/v1/conductor/schema      {mode: design|refine, max_types?, sample?}   write-gated
    POST /api/v1/conductor/adjudicate  {limit?, doc_id?, include_advised?}          write-gated
    GET  /api/v1/conductor/jobs        ?job_id=                                     read
    POST /api/v1/answer                {query, top_k?}                              read (nothing
                                                                                    persisted)
The write routes FILE PROPOSALS / ADVICE (a writer act), so they 403 under CG_READ_ONLY and for a
reader token, before the body is even read (tests/test_rest_write_gates.py enumerates them).
Applying a proposed schema change stays an ADMIN act at accept time, gated inside schema_ops.
"""
from __future__ import annotations

import asyncio


def _guard():
    from ..server import _RestError, _read_only, _require_write_role
    if _read_only():
        raise _RestError(403, "read-only mode (CG_READ_ONLY=1): writes are disabled")
    _require_write_role()


def _submitted(out):
    from starlette.responses import JSONResponse
    from ..server import _RestError
    if out.get("state") == "skipped":
        raise _RestError(409, "the local model is off — start it in Settings → AI",
                         reason="local_model_off")
    return JSONResponse(out, status_code=202)


def _opt_pos_int(body, key, hi):
    from ..server import _RestError
    v = body.get(key)
    if v is None:
        return None
    if isinstance(v, bool) or not isinstance(v, int) or not 1 <= v <= hi:
        raise _RestError(400, f"'{key}' must be an integer between 1 and {hi}")
    return v


async def rest_schema(request):
    from .. import server as S
    from . import jobs
    _guard()
    body = await S._rest_body(request)
    mode = body.get("mode") or "design"
    if mode not in ("design", "refine"):
        raise S._RestError(400, "'mode' must be 'design' or 'refine'", reason="unknown_mode")
    params = {"max_types": _opt_pos_int(body, "max_types", 20),
              "sample": _opt_pos_int(body, "sample", 60)}
    kind = "schema_refine" if mode == "refine" else "schema_design"
    return _submitted(await asyncio.to_thread(jobs.submit, S, kind, params))


async def rest_adjudicate(request):
    from .. import server as S
    from . import jobs
    _guard()
    body = await S._rest_body(request)
    doc_id = body.get("doc_id")
    if doc_id is not None and not isinstance(doc_id, str):
        raise S._RestError(400, "'doc_id' must be a string")
    params = {"limit": _opt_pos_int(body, "limit", 100) or 10, "doc_id": doc_id,
              "include_advised": bool(body.get("include_advised", False))}
    return _submitted(await asyncio.to_thread(jobs.submit, S, "adjudicate", params))


async def rest_jobs(request):
    from starlette.responses import JSONResponse
    from .. import server as S
    from . import jobs
    jid = request.query_params.get("job_id")
    out = await asyncio.to_thread(jobs.status, S, jid)
    if jid and out.get("job") is None:
        raise S._RestError(404, "no such conductor job", reason="unknown_job")
    return JSONResponse(out)


async def rest_answer(request):
    from starlette.responses import JSONResponse
    from .. import server as S
    from .answer import answer
    body = await S._rest_body(request)
    q = S._require_str(body, "query")
    top_k = _opt_pos_int(body, "top_k", 20)
    return JSONResponse(await asyncio.to_thread(
        lambda: answer(q, top_k, search_fn=lambda qq, k: S.search(qq, k))))
