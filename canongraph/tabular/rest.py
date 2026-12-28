"""REST routes for extracted tables — thin: parse, hand to `service`.

    GET  /api/v1/tables                    ?doc_id=          the catalog (+ a few preview rows)
    POST /api/v1/tables/query              {sql, limit?}     SAFE read-only SQL -> rows + cell
                                                             citations (tabular/sql.py)
    POST /api/v1/tables/ask                {question}        question -> SQL -> rows + citations
    POST /api/v1/tables/read               {table, columns?, where?, order_by?, limit?, offset?}
    POST /api/v1/tables/aggregate          {table, metrics?, group_by?, where?, include_totals?}
    GET  /api/v1/tables/sheets             ?doc_id=          a workbook's sheets + its tables

All of them READ. The query route is a POST only because SQL does not belong in a URL; it writes
nothing and cannot (read-only connection + SQLite authorizer), so it is listed with the read POSTs
in tests/test_rest_write_gates.py.
"""
from __future__ import annotations

import asyncio
import threading


def list_catalogue_uncached(st, doc_id=None):
    """The catalogue listing as it was before s3b (kept so a test can compare the two)."""
    from . import service
    out = []
    tabs = service.list_tables(st, doc_id)
    names = {t["sql_name"] for t in service.list_tables(st)} if doc_id else \
        {t["sql_name"] for t in tabs}
    for t in tabs:
        t["preview"] = service.preview_rows(st, t["sql_name"], 5, names=names)
        out.append(t)
    return {"tables": out}


_CAT_LOCK = threading.Lock()


def list_catalogue(st, doc_id=None):
    """Same answer as `list_catalogue_uncached`, for less work.

    One document: its tables are already a subset of the catalogue, so the names that gate a
    preview are its own (no second listing of every table in the project).
    Whole catalogue: kept on the store object under the log signature it was read at, and served
    only while the signature is exactly that one (tables are a fold of the log, so any change to
    them moves it, as does a rewrite or a replay). No clock, no staleness: a different signature,
    a new store object or a store with no signature reads again."""
    from . import service
    if doc_id:
        tabs = service.list_tables(st, doc_id)
        names = {t["sql_name"] for t in tabs}
        for t in tabs:
            t["preview"] = service.preview_rows(st, t["sql_name"], 5, names=names)
        return {"tables": tabs}
    try:
        sig = tuple(st.log_signature())
    except Exception:  # noqa: BLE001 - no signature: no cache
        return list_catalogue_uncached(st, None)
    hit = st.__dict__.get("_s3b_catalogue")
    if hit is not None and hit[0] == sig:
        return hit[1]
    with _CAT_LOCK:
        hit = st.__dict__.get("_s3b_catalogue")
        if hit is not None and hit[0] == sig:
            return hit[1]
        out = list_catalogue_uncached(st, None)
        st.__dict__["_s3b_catalogue"] = (sig, out)
        return out


async def rest_list(request):
    from starlette.responses import JSONResponse
    from .. import server as S
    from . import service

    doc_id = request.query_params.get("doc_id") or None

    # the store is opened INSIDE the worker thread: opening a project (after a switch, at launch) takes a
    # lock and catches the projection up, and that must never run on the event loop
    return JSONResponse(await asyncio.to_thread(lambda: list_catalogue(S._store(), doc_id)))


async def rest_query(request):
    from starlette.responses import JSONResponse
    from .. import server as S
    from . import service
    from .sql import TableQueryError
    body = await S._rest_body(request)
    sql = S._require_str(body, "sql")
    limit = S._opt_int(body, "limit")
    try:
        out = await asyncio.to_thread(service.query, S._store(), sql, limit)
    except TableQueryError as e:
        raise S._RestError(400, str(e), reason=e.code)
    return JSONResponse(out)


async def rest_ask(request):
    from starlette.responses import JSONResponse
    from .. import server as S
    from . import service
    body = await S._rest_body(request)
    q = S._require_str(body, "question")
    out = await asyncio.to_thread(service.answer_question, S._store(), q)
    return JSONResponse({"question": q, "result": out})


def _tool_error(S, e):
    return S._RestError(400, str(e), reason=getattr(e, "code", "invalid_request"))


async def rest_read(request):
    from starlette.responses import JSONResponse
    from .. import server as S
    from . import service
    from .sql import TableQueryError
    body = await S._rest_body(request)
    table = S._require_str(body, "table")

    def _run():
        return service.read_rows(S._store(), table, body.get("columns"), body.get("where"),
                                 body.get("order_by"), S._opt_int(body, "limit"),
                                 S._opt_int(body, "offset") or 0,
                                 include_totals=body.get("include_totals") is not False)
    try:
        return JSONResponse(await asyncio.to_thread(_run))
    except (TableQueryError, service.TableToolError) as e:
        raise _tool_error(S, e)


async def rest_aggregate(request):
    from starlette.responses import JSONResponse
    from .. import server as S
    from . import service
    from .sql import TableQueryError
    body = await S._rest_body(request)
    table = S._require_str(body, "table")

    def _run():
        return service.aggregate(S._store(), table, body.get("metrics"), body.get("group_by"),
                                 body.get("where"), include_totals=bool(body.get("include_totals")),
                                 order_by=body.get("order_by"), limit=S._opt_int(body, "limit"))
    try:
        return JSONResponse(await asyncio.to_thread(_run))
    except (TableQueryError, service.TableToolError) as e:
        raise _tool_error(S, e)


async def rest_sheets(request):
    from starlette.responses import JSONResponse
    from .. import server as S
    from . import service
    doc_id = request.query_params.get("doc_id") or ""
    if not doc_id:
        raise S._RestError(400, "doc_id is required", reason="invalid_request")

    def _load():
        st = S._store()
        return {"doc_id": doc_id, "sheets": service.sheets_of(st, doc_id),
                "tables": [service.describe(t, max_cols=60)
                           for t in service.list_tables(st, doc_id)]}
    return JSONResponse(await asyncio.to_thread(_load))
