"""The REST tail of the engine, moved out of `server.py` (cg117) with its behaviour unchanged.

The `_rest_*` handlers, the schema / local-model / profile / proposal / graph-view handlers behind
`/api/v1/*`, their helpers, the route-group helpers and `build_rest_app`.

Nothing here captures a core global at import time. Every core name (`_store`, `_resolved`,
`logger`, the view-cache state, the verbs ...) is reached THROUGH the `server` module at call time
(`from . import server as S`, the convention of `canongraph/calls/rest.py` and the other route
modules), so a test or caller that rebinds or monkeypatches an attribute on `canongraph.server`
is seen here exactly as it was when this code lived in that file. `server.py` re-exports every
name defined here, so `server.build_rest_app`, `server._faceted_proposals`, ... still resolve.
"""
import asyncio
import json
import os
import threading
import time
from typing import Dict, List, Optional


async def _rest_topology(request):
    from . import server as S
    from starlette.responses import JSONResponse
    from . import readcache
    return JSONResponse(await asyncio.to_thread(
        readcache.cached, S, "topology", "", S.topology_with_counts))


async def _rest_search(request):
    from . import server as S
    from starlette.responses import JSONResponse
    body = await S._rest_body(request)
    q = S._require_str(body, "query")
    top_k = S._opt_int(body, "top_k")
    include_cold = bool(body.get("include_cold", False))
    minc = _opt_float(body, "min_confidence")
    decay = _opt_float(body, "decay_halflife_days")   # recency is OFF by default; pass days to opt in
    # THE APP COULD NOT ASK FOR RERANKING AT ALL until this line existed. `search` has taken a
    # `rerank` argument since D8, and the MCP tool exposes it, but this route silently dropped it —
    # so the desktop was structurally incapable of the retrieval quality the engine already had
    # (measured: answer-bearing recall 0.857 -> 1.000). A textbook instance of the parity gap: a
    # capability that reached agents and not the app, invisible because nothing errored.
    rerank = body.get("rerank")
    rerank = None if rerank is None else bool(rerank)
    kw = dict(include_cold=include_cold, min_confidence=minc, decay_halflife_days=decay,
              rerank=rerank, detail=True)       # the app highlights mentions: it keeps their spans
    if top_k is not None:
        fn = (lambda: S.search(q, top_k, **kw))
    else:
        fn = (lambda: S.search(q, **kw))
    return JSONResponse(await asyncio.to_thread(fn))


async def _rest_query(request):
    from . import server as S
    from starlette.responses import JSONResponse
    body = await S._rest_body(request)
    if body.get("spec") is not None or not body.get("query_id"):
        spec = body.get("spec")
        if spec is not None and not isinstance(spec, dict):
            raise S._RestError(400, "'spec' must be an object")
        return JSONResponse(await asyncio.to_thread(lambda: S.query(spec=spec)))
    query_id = S._require_str(body, "query_id")
    params = body.get("params")
    if params is not None and not isinstance(params, dict):
        raise S._RestError(400, "'params' must be an object")
    kwargs = {}
    limit = S._opt_int(body, "limit")
    offset = S._opt_int(body, "offset")
    if limit is not None:
        kwargs["limit"] = limit
    if offset is not None:
        kwargs["offset"] = offset
    return JSONResponse(await asyncio.to_thread(lambda: S.query(query_id=query_id, params=params, **kwargs)))


async def _rest_resolve(request):
    from . import server as S
    from starlette.responses import JSONResponse
    body = await S._rest_body(request)
    entity_type = S._require_str(body, "entity_type")
    key = body.get("key")
    rkeys = body.get("resolution_keys")
    if rkeys is not None and not isinstance(rkeys, dict):
        raise S._RestError(400, "'resolution_keys' must be an object")
    if key is None and rkeys is None:
        raise S._RestError(400, "provide 'key' (string) or 'resolution_keys' (object)")
    name = key if isinstance(key, str) else ""
    return JSONResponse(await asyncio.to_thread(lambda: S.resolve(name, entity_type, rkeys)))


async def _rest_benchmark(request):
    from . import server as S
    from starlette.responses import JSONResponse
    body = await S._rest_body(request)
    metric = S._require_str(body, "metric")
    limit = S._opt_int(body, "limit")
    fn = (lambda: S.benchmark(metric, limit)) if limit is not None else (lambda: S.benchmark(metric))
    return JSONResponse(await asyncio.to_thread(fn))


def _entity_section(s, id_or_name: str, section: str, offset: int, limit: int) -> Dict:
    """One page of one dossier list (cg38) — `{found, section, items, total, offset, next_offset}`.
    `next_offset` is None on the last page. `history` and `provenance` are NEWEST-first here
    (offset 0 is the latest entry); the dossier's first response carries the same entries as it
    always did."""
    from . import server as S
    match = S._resolve_entity(s, id_or_name)
    if match is None:
        return {"id_or_name": id_or_name, "found": False,
                "error": f"no entity matching {id_or_name!r} (by name, natural key, or id)"}
    eid, etype, nkey = match.get("entity_id"), match.get("entity_type"), match.get("natural_key")
    if section == "evidence":
        rows = S._entity_evidence(s, match)
        items = _quoted(s, rows[offset:offset + limit])
        try:
            from .docdates import service as _dd
            probe = {"found": True, "evidence": items}
            _dd.annotate_entity(s, probe)
        except Exception:  # noqa: BLE001
            S.logger.debug("evidence dates failed", exc_info=True)
        total = len(rows)
    elif section == "neighbors":
        rels = S._sorted_rels(s, eid)
        items = S._neighbors_of(s, eid, rels[offset:offset + limit])
        try:
            from .docdates import relations as _rel_dates
            _rel_dates.annotate_neighbors(s, {"found": True, "entity_id": eid,
                                              "name": S._entity_display_name(match),
                                              "neighbors": items})
        except Exception:  # noqa: BLE001
            S.logger.debug("neighbor dates failed", exc_info=True)
        total = len(rels)
    elif section == "history":
        hist = s.entity_history(etype, nkey)[::-1]
        items, total = hist[offset:offset + limit], len(hist)
    elif section == "provenance":
        prov = s.entity_provenance(etype, nkey)
        items, total = prov[offset:offset + limit], len(prov)
    else:
        docs = S._entity_documents(s, match)
        items, total = docs[offset:offset + limit], len(docs)
        try:
            from .docdates import service as _dd
            _dd.annotate_entity(s, {"found": True, "documents": items})
        except Exception:  # noqa: BLE001
            S.logger.debug("document dates failed", exc_info=True)
    more = offset + len(items) < total
    return {"id_or_name": id_or_name, "found": True, "entity_id": eid, "section": section,
            "items": items, "total": total, "offset": offset,
            "next_offset": offset + len(items) if more else None}


async def _rest_entity(request):
    """GET /v1/entity/{id_or_name} — the dossier. The FIRST page of every list (cg38): evidence is
    capped at `evidence_limit` (default 30; its `evidence_total` / `evidence_truncated` say what is
    left), neighbors / documents / provenance / history at CG_DESCRIBE_CAP (50) as before.

    `?section=evidence|neighbors|history|provenance|documents&offset=N&limit=M` returns just that
    list's next page (see `_entity_section`)."""
    from . import server as S
    from starlette.responses import JSONResponse
    S._warm_read_caches()
    id_or_name = request.path_params["id_or_name"]
    section = request.query_params.get("section")
    if section:
        if section not in S._ENTITY_SECTIONS:
            raise S._RestError(400, f"'section' must be one of {', '.join(S._ENTITY_SECTIONS)}")
        offset = max(0, S._qp_int(request, "offset", 0) or 0)
        limit = max(1, min(S._qp_int(request, "limit", S._ENTITY_SECTION_PAGE) or 1, 200))
        result = await asyncio.to_thread(
            lambda: _entity_section(S._store(), id_or_name, section, offset, limit))
        return JSONResponse(result, status_code=200 if result.get("found") else 404)
    ev_limit = max(1, min(S._qp_int(request, "evidence_limit", S._ENTITY_EVIDENCE_PAGE) or 1, 500))

    def _run():
        s = S._store()
        from . import readmap as _readmap
        if str(id_or_name).startswith(_readmap.READ_PREFIX):
            # a thing only reading knows (canongraph/readmap.py) — its own panel
            return S._with_dates(s, _readmap.dossier(S, id_or_name))
        r = S._with_dates(s, S._describe_entity_impl(s, id_or_name, None, evidence_limit=ev_limit))
        if r.get("found"):
            try:                         # what reading says this thing is, beside its properties
                t = _readmap.find(S, r.get("name") or "")
                if t:
                    extra = {"about (reading)": t.get("about") or ""}
                    if t["aliases"]:
                        extra["also called (reading)"] = ", ".join(t["aliases"])
                    r["properties"] = {**(r.get("properties") or {}), **extra}
            except Exception:  # noqa: BLE001
                pass
        # REST gap 7: citations carry their quote, so the dossier needs no per-span round-trip.
        if r.get("found") and r.get("evidence"):
            r["evidence"] = _quoted(s, r["evidence"])
        return r
    result = await asyncio.to_thread(_run)
    return JSONResponse(result, status_code=200 if result.get("found") else 404)


async def _rest_neighbors(request):
    """Generic multi-hop traversal for the app.

    `types` and `rel_keys` are repeatable query params (`?types=person&types=organization`) rather
    than a comma-joined string, because entity type keys and relationship keys are author-supplied
    and nothing forbids a comma in one — splitting on a delimiter the data may contain is how a
    filter silently starts matching nothing."""
    from . import server as S
    from starlette.responses import JSONResponse
    id_or_name = request.path_params["id_or_name"]
    # _qp_int RAISES _RestError(400) on unparseable input — the shared handler turns that into a
    # structured 400. Nothing to branch on here.
    hops = S._qp_int(request, "hops", 1)
    limit = S._qp_int(request, "limit", 50)
    types = request.query_params.getlist("types") or None
    rel_keys = request.query_params.getlist("rel_keys") or None
    result = await asyncio.to_thread(S.neighbors, id_or_name, hops, types, rel_keys, limit)
    return JSONResponse(result, status_code=200 if result.get("found") else 404)


async def _rest_document(request):
    """GET /v1/document/{doc_id} — the get_document tool for REST callers. Optional query params
    offset / max_chars page the text by characters (mirrors the tool's paging contract)."""
    from . import server as S
    from starlette.responses import JSONResponse
    doc_id = request.path_params["doc_id"]

    offset = S._qp_int(request, "offset", 0)
    max_chars = S._qp_int(request, "max_chars", None)
    result = await asyncio.to_thread(lambda: S.get_document(doc_id, offset, max_chars))
    return JSONResponse(result, status_code=200 if result.get("found") else 404)


def _opt_float(body, key):
    from . import server as S
    v = body.get(key)
    if v is None:
        return None
    if isinstance(v, bool) or not isinstance(v, (int, float)):
        raise S._RestError(400, f"'{key}' must be a number")
    return float(v)


async def _rest_prune_preview(request):
    from . import server as S
    from starlette.responses import JSONResponse
    body = await S._rest_body(request)
    older = _opt_float(body, "older_than_days")
    minc = _opt_float(body, "min_confidence")
    limit = S._opt_int(body, "limit")
    etype = body.get("entity_type")
    if etype is not None and not isinstance(etype, str):
        raise S._RestError(400, "'entity_type' must be a string")
    return JSONResponse(await asyncio.to_thread(
        lambda: S.prune_preview(older, minc, etype, limit)))


async def _rest_prune_status(request):
    from . import server as S
    from starlette.responses import JSONResponse
    return JSONResponse(await asyncio.to_thread(S.prune_status))


async def _rest_prune(request):
    from . import server as S
    from starlette.responses import JSONResponse
    if S._read_only():
        raise S._RestError(403, "read-only mode (CG_READ_ONLY=1): writes are disabled")
    S._require_write_role()
    body = await S._rest_body(request)
    older = _opt_float(body, "older_than_days")
    minc = _opt_float(body, "min_confidence")
    limit = S._opt_int(body, "limit")
    etype = body.get("entity_type")
    if etype is not None and not isinstance(etype, str):
        raise S._RestError(400, "'entity_type' must be a string")
    return JSONResponse(await asyncio.to_thread(
        lambda: S.prune(older, minc, etype, limit)))


async def _rest_prune_undo(request):
    from . import server as S
    from starlette.responses import JSONResponse
    if S._read_only():
        raise S._RestError(403, "read-only mode (CG_READ_ONLY=1): writes are disabled")
    S._require_write_role()
    # Optional per-target undo (Fable F6): a body is not required (undo-everything, unchanged), so
    # only parse JSON when the request actually sent one — an empty body must stay a no-body call,
    # not a 400 "malformed JSON body".
    target = None
    raw = await request.body()
    if raw:
        body = await S._rest_body(request)
        target = body.get("target")
        if target is not None and not isinstance(target, str):
            raise S._RestError(400, "'target' must be a string")
    return JSONResponse(await asyncio.to_thread(lambda: S.prune_undo(target=target)))


async def _rest_prune_commit(request):
    from . import server as S
    from starlette.responses import JSONResponse
    if S._read_only():
        raise S._RestError(403, "read-only mode (CG_READ_ONLY=1): writes are disabled")
    S._require_write_role()
    body = await S._rest_body(request) if await request.body() else {}
    dry_run = bool(body.get("dry_run", False))
    return JSONResponse(await asyncio.to_thread(lambda: S.prune_commit(dry_run)))


async def _rest_ingest(request):
    from . import server as S
    from starlette.responses import JSONResponse
    if S._read_only():
        raise S._RestError(403, "read-only mode (CG_READ_ONLY=1): writes are disabled")
    S._require_write_role()
    body = await S._rest_body(request)
    events = body.get("events")
    if not isinstance(events, list):
        raise S._RestError(400, "'events' (list) is required")
    try:
        # on_conflict="force_new" EXPLICITLY (Task 1): REST calls the same function the MCP tool
        # registers, so the signature default "auto" would silently flip resolution semantics
        # under every existing REST caller. Auto-resolve is scoped to the MCP capture path;
        # REST keeps today's byte-identical behavior.
        #
        # The call-level value is NOT sufficient on its own: a PER-EVENT `on_conflict` overrides
        # it, so a REST caller could still fold — including `merge:<key>` with the gate off —
        # which contradicts the scoping above. Strip it per event so the call-level value is
        # authoritative here. (Not a privilege escalation: a REST writer could always have
        # written the canonical spelling directly. It is a scope claim that has to be TRUE.)
        for _ev in events:
            if isinstance(_ev, dict):
                _ev.pop("on_conflict", None)
        result = await asyncio.to_thread(lambda: S.ingest(events, on_conflict="force_new"))
    except ValueError as e:
        raise S._RestError(400, str(e))
    return JSONResponse(result)


async def _rest_ingest_document(request):
    from . import server as S
    from starlette.responses import JSONResponse
    if S._read_only():
        raise S._RestError(403, "read-only mode (CG_READ_ONLY=1): writes are disabled")
    S._require_write_role()
    body = await S._rest_body(request)
    doc_id = S._require_str(body, "doc_id")
    text = body.get("text")
    if not isinstance(text, str):
        raise S._RestError(400, "'text' (string) is required")
    source = body.get("source")
    links = body.get("links")
    if links is not None and not isinstance(links, list):
        raise S._RestError(400, "'links' must be a list")
    try:
        result = await asyncio.to_thread(S.ingest_document, doc_id, text, source, links)
    except ValueError as e:
        raise S._RestError(400, str(e))
    return JSONResponse(result)


async def _rest_clear_queue(request):
    """Reject every pending proposal — the queue's reset."""
    from . import server as S
    from starlette.responses import JSONResponse
    if S._read_only():
        raise S._RestError(403, "read-only mode (CG_READ_ONLY=1): writes are disabled")
    S._require_write_role()
    body = await S._rest_body(request)
    return JSONResponse(await asyncio.to_thread(S.clear_review_queue, body.get("reason")))


async def _rest_removal_preview(request):
    """What removing this document would take with it. Read-only, so the app can show the
    consequence BEFORE the click rather than after."""
    from . import server as S
    from starlette.responses import JSONResponse
    return JSONResponse(await asyncio.to_thread(
        S.document_removal_preview, request.path_params["doc_id"]))


async def _rest_panels(request):
    """GET /v1/panels: every saved panel with its state (the Panels area's list)."""
    from . import server as S
    from starlette.responses import JSONResponse
    return JSONResponse(await asyncio.to_thread(S.panels))


async def _rest_panel_proposals(request):
    """GET /v1/panels/proposals: the panels an AI app proposed that wait for the person's answer."""
    from . import server as S, panels as _pn
    from starlette.responses import JSONResponse
    props = await asyncio.to_thread(lambda: _pn.pending(S._store()))
    return JSONResponse({"count": len(props), "proposals": props})


def _proposal_error(exc):
    from . import server as S
    code = getattr(exc, "code", "")
    return S._RestError(404 if code == "not_found" else 400, str(exc))


async def _rest_panel_proposal_act(request, act: str):
    """The person's answer to a proposal (approve | decline | preview). Only these app routes can
    approve: no MCP tool, script or `manage` action exists for it (tests/test_panel_proposals.py)."""
    from . import server as S, panels as _pn
    from starlette.responses import JSONResponse
    pid = request.path_params["id"]
    # preview saves nothing, but it runs a script an AI wrote: it is the person's action in the
    # app like approve and decline, so it has the same gate
    if S._read_only():
        raise S._RestError(403, "read-only mode (CG_READ_ONLY=1): writes are disabled")
    S._require_write_role()

    def work():
        if act == "preview":
            return _pn.preview(S, pid)
        if act == "approve":
            p = _pn.approve(S._store(), S._actor(), pid)
            return {"approved": p["name"], "version": p["version"]}
        return _pn.decline(S._store(), S._actor(), pid)
    try:
        return JSONResponse(await asyncio.to_thread(work))
    except _pn.PanelError as exc:
        raise _proposal_error(exc)


async def _rest_panel_proposal_approve(request):
    return await _rest_panel_proposal_act(request, "approve")


async def _rest_panel_proposal_decline(request):
    return await _rest_panel_proposal_act(request, "decline")


async def _rest_panel_proposal_preview(request):
    return await _rest_panel_proposal_act(request, "preview")


async def _rest_panel(request):
    """GET /v1/panels/{name}: one panel's definition, versions and last known state (no run)."""
    from . import server as S
    from starlette.responses import JSONResponse
    out = await asyncio.to_thread(S.panels, request.path_params["name"])
    if out.get("error"):
        raise S._RestError(404 if out.get("code") == "not_found" else 400, out["error"])
    return JSONResponse(out["panel"])


async def _rest_panel_run(request):
    """POST /v1/panels/{name}/run: run the panel's recipe (read-only sandbox) and return the rows
    shaped for its display. A recipe failure or a shape mismatch is `problems` in a 200, never a 500."""
    from . import server as S
    from starlette.responses import JSONResponse
    out = await asyncio.to_thread(S.panel, request.path_params["name"])
    if out.get("error"):
        raise S._RestError(404 if out.get("code") == "not_found" else 400, out["error"])
    return JSONResponse(out)


async def _rest_panel_export(request):
    """POST /v1/panels/{name}/export {format: xlsx|csv}: run the panel and write it as a file in the
    project's outputs folder (the app then opens it or shows it in Finder through /v1/outputs/open).
    A panel with problems, or a withheld one, is a 400 with the reason, never a half-written file."""
    from . import server as S, panel_export as _pe
    from starlette.responses import JSONResponse
    if S._read_only():
        raise S._RestError(403, "read-only mode (CG_READ_ONLY=1): writes are disabled")
    S._require_write_role()
    body = await S._rest_body(request)
    fmt = body.get("format", "xlsx")
    if not isinstance(fmt, str):
        raise S._RestError(400, "'format' must be a string")
    try:
        out = await asyncio.to_thread(_pe.export, S, request.path_params["name"], fmt)
    except _pe.ExportError as exc:
        raise S._RestError(404 if exc.code == "not_found" else 400, str(exc), reason=exc.code)
    return JSONResponse(out)


async def _rest_panel_remove(request):
    """DELETE /v1/panels/{name} (and POST /v1/panels/{name}/remove, the one the app's proxy can
    send): retire a panel. The recipe it ran stays; the log keeps the history."""
    from . import server as S
    from starlette.responses import JSONResponse
    if S._read_only():
        raise S._RestError(403, "read-only mode (CG_READ_ONLY=1): writes are disabled")
    S._require_write_role()
    out = await asyncio.to_thread(S.panel_remove, request.path_params["name"])
    if out.get("error"):
        raise S._RestError(404 if out.get("code") == "not_found" else 400, out["error"])
    return JSONResponse(out)


async def _rest_forget_document(request):
    """Remove a document and, unless asked otherwise, the facts only it supported."""
    from . import server as S
    from starlette.responses import JSONResponse
    if S._read_only():
        raise S._RestError(403, "read-only mode (CG_READ_ONLY=1): writes are disabled")
    S._require_write_role()
    body = await S._rest_body(request)
    cascade = bool(body.get("cascade", True))
    return JSONResponse(await asyncio.to_thread(
        S.forget_document, request.path_params["doc_id"], cascade))


async def _rest_redact(request):
    from . import server as S
    from starlette.responses import JSONResponse
    if S._read_only():
        raise S._RestError(403, "read-only mode (CG_READ_ONLY=1): writes are disabled")
    S._require_write_role()
    body = await S._rest_body(request)
    doc_id = S._require_str(body, "doc_id")
    return JSONResponse(await asyncio.to_thread(lambda: S.redact(doc_id)))


async def _rest_document_type(request):
    """POST /v1/documents/{doc_id}/type {type: "policy"} | {revert: true}."""
    from . import server as S
    from starlette.responses import JSONResponse
    if S._read_only():
        raise S._RestError(403, "read-only mode (CG_READ_ONLY=1): writes are disabled")
    S._require_write_role()
    body = await S._rest_body(request)
    typ = body.get("type")
    revert = bool(body.get("revert"))
    if not revert and (not isinstance(typ, str) or not typ.strip()):
        raise S._RestError(400, "'type' (a document type) or 'revert: true' is required")
    try:
        out = await asyncio.to_thread(S.set_document_type, request.path_params["doc_id"], typ,
                                      revert, body.get("note"))
    except ValueError as e:
        raise S._RestError(400, str(e))
    return JSONResponse(out)


async def _rest_document_types(request):
    """GET /v1/document_types — the distribution and the types a person may pick."""
    from . import server as S
    from starlette.responses import JSONResponse
    return JSONResponse(await asyncio.to_thread(S.document_types))


async def _rest_document_families(request):
    """GET /v1/families — every family; POST /v1/families {op, doc_ids?, undo_of?, note?}."""
    from . import server as S
    from starlette.responses import JSONResponse
    if request.method == "GET":
        return JSONResponse(await asyncio.to_thread(S.document_families))
    if S._read_only():
        raise S._RestError(403, "read-only mode (CG_READ_ONLY=1): writes are disabled")
    S._require_write_role()
    body = await S._rest_body(request)
    ids = body.get("doc_ids")
    if ids is not None and (not isinstance(ids, list) or not all(isinstance(x, str) for x in ids)):
        raise S._RestError(400, "'doc_ids' must be a list of document ids")
    try:
        out = await asyncio.to_thread(S.set_document_family, str(body.get("op") or ""), ids,
                                      body.get("undo_of"), body.get("note"))
    except ValueError as e:
        raise S._RestError(400, str(e))
    return JSONResponse(out)


async def _rest_document_date(request):
    """POST /v1/documents/{doc_id}/date {date: "Feb 2021"} | {revert: true}."""
    from . import server as S
    from starlette.responses import JSONResponse
    if S._read_only():
        raise S._RestError(403, "read-only mode (CG_READ_ONLY=1): writes are disabled")
    S._require_write_role()
    body = await S._rest_body(request)
    date = body.get("date")
    revert = bool(body.get("revert"))
    if not revert and (not isinstance(date, str) or not date.strip()):
        raise S._RestError(400, "'date' (text such as 'Feb 2021') or 'revert: true' is required")
    try:
        out = await asyncio.to_thread(S.set_document_date, request.path_params["doc_id"],
                                      date, revert)
    except ValueError as e:
        raise S._RestError(400, str(e))
    return JSONResponse(out)


async def _rest_redate(request):
    """POST /v1/documents/redate {dry_run?: bool} — the Library's "Fix dates"."""
    from . import server as S
    from starlette.responses import JSONResponse
    if S._read_only():
        raise S._RestError(403, "read-only mode (CG_READ_ONLY=1): writes are disabled")
    S._require_write_role()
    body = await S._rest_body(request)
    return JSONResponse(await asyncio.to_thread(S.redate_documents, bool(body.get("dry_run"))))


async def _rest_documents(request):
    """GET /v1/documents?query=&status=&limit=&cursor= — the Library register (see
    `documents_page`). It used to ignore every parameter and return the first page only."""
    from . import server as S
    from starlette.responses import JSONResponse
    q = request.query_params
    status = q.get("status") or None
    if status not in (None, "active", "demoted"):
        raise S._RestError(400, "status must be 'active' or 'demoted'")
    args = (q.get("query") or None, status, S._qp_int(request, "limit", 50), q.get("cursor") or None)
    from . import lastgood
    # cg150: the last computed page is served at once while an import moves the log (flagged
    # `updating`); one refresh runs behind it. Outside the desktop engine it is computed exactly.
    return JSONResponse(await asyncio.to_thread(
        lastgood.route, S, "documents", str(args), lambda: S.documents_page(*args),
        persist=True, building={"documents": [], "total": 0, "truncated": False}))


async def _rest_profiles(request):
    from . import server as S
    from starlette.responses import JSONResponse
    from .lanes import light
    return JSONResponse(await light(S.list_profiles))     # cg156: never waits on a heavy route


async def _rest_clients(request):
    """The desktop rail's "Connected" section (Task 10): which MCP clients actually have a
    canongraph entry wired into their own config. Read-only, filesystem-only — no profile/
    backend involved, so this stays reachable even against a memory the backend can't open."""
    from starlette.responses import JSONResponse
    from .desktop_clients import detect_clients
    return JSONResponse({"clients": await asyncio.to_thread(detect_clients)})


async def _rest_extraction_prompt(request):
    """The instruction the app hands to Claude Code or Codex for one document.

    Built HERE rather than in the webview because it is derived from the memory's own topology —
    the entity types, their properties, and their resolution keys. A prompt that named types the
    memory cannot store would make the agent either invent them or silently drop what it found,
    and the UI has no business knowing the schema well enough to get that right.

    Two modes, and they are genuinely different jobs:
      `extract` — propose facts into the shape that already exists.
      `design`  — read the material and propose what the shape should BE. This is the answer when
                  a memory is empty or was created from a template that does not fit, which is how
                  a logistics diligence memory ended up carrying `implementation.
                  repo_path`. `purpose` (the user's own sentence about the work) is weighted above
                  the document, because one document under-represents what the memory is for.

    Read-only: it composes a string and appends nothing. Requesting extraction is the separate
    POST that records intent."""
    from . import server as S
    from starlette.responses import JSONResponse
    from .handoff import (build_corpus_topology_prompt, build_extraction_prompt,
                          build_topology_prompt)

    mode = (request.query_params.get("mode") or "extract").lower()
    if mode not in ("extract", "design", "design_corpus"):
        raise S._RestError(
            400, f"unknown prompt mode {mode!r} — expected 'extract', 'design' or 'design_corpus'",
            reason="unknown_mode")

    doc_id = request.query_params.get("doc_id")
    # `design_corpus` is the ONLY mode with no doc_id: its whole point is that the shape comes from
    # every document at once. Requiring one here would reintroduce exactly the single-document blind
    # spot it exists to remove — the type one document never mentions is the type the vocabulary
    # ends up missing permanently, since schema changes are additive-only.
    if not doc_id and mode != "design_corpus":
        raise S._RestError(400, "extraction_prompt requires a doc_id", reason="missing_doc_id")

    def _build():
        from . import topology_induction as _ti
        s = S._store()
        topo = S._topo()
        profile = S._resolved().name
        from .profile import read_about
        about = read_about(profile)      # the person's one line about the project (may be '')

        if mode == "design_corpus":
            chunks = s.document_chunks_all()
            samples = _ti.sample_corpus(chunks, k=S._qp_int(request, "sample", _ti.DEFAULT_SAMPLE))
            cov = _ti.coverage(samples, chunks)
            prompt = build_corpus_topology_prompt(
                profile, topo, samples, cov,
                purpose=request.query_params.get("purpose") or about or None)
            # Coverage is returned ALONGSIDE the prompt, not only inside it. The surface that offers
            # "build a shape from my documents" has to be able to say "from 15 passages across 4 of
            # your 4 documents" BEFORE the button is pressed — a topology is additive-only, so this
            # is the least reversible decision in the product and the one that most needs its scope
            # visible up front.
            return prompt, cov

        doc = next((d for d in s.current_documents() if d.get("doc_id") == doc_id), None)
        if doc is None:
            # Structural, and does NOT echo the caller's doc_id back — same contract the ingest
            # refusals use, so a probe cannot use this to test what exists.
            raise S._RestError(404, "no such document in this memory", reason="unknown_document")
        source = doc.get("source")
        if mode == "design":
            return build_topology_prompt(profile, doc_id, topo,
                                         purpose=request.query_params.get("purpose") or about or None,
                                         source=source), None
        return build_extraction_prompt(profile, doc_id, topo, source=source, about=about), None

    prompt, cov = await asyncio.to_thread(_build)
    body = {"doc_id": doc_id, "mode": mode, "prompt": prompt}
    if cov is not None:
        body["coverage"] = cov
    return JSONResponse(body)


async def _rest_agents(request):
    """The agent roster behind "build the graph from this document": per agent, whether it is
    WIRED (canongraph is in its MCP config, so an agent it starts can see this memory) and
    whether it is LAUNCHABLE (a prompt-taking CLI exists on this machine), plus the resolved
    absolute `cli_path` when launchable.

    Two independent facts, deliberately not collapsed into one "available" boolean — the UI has
    to be able to say "Claude Code is installed but canongraph isn't registered with it" and
    "Claude Desktop is wired but cannot be handed a prompt", and those are different fixes.
    Only agents whose CLI genuinely accepts a prompt can ever report launchable=true (see
    desktop_clients._AGENT_CLI); Claude Desktop and Cursor always report false.

    Read-only, filesystem-only — no profile/backend involved, like /v1/clients, so it stays
    reachable against a memory the backend cannot open."""
    from starlette.responses import JSONResponse
    from .desktop_clients import detect_agents
    return JSONResponse({"agents": await asyncio.to_thread(detect_agents)})


async def _rest_extraction_status(request):
    """GET /v1/extraction/status[?doc_id=] — background extraction progress (Phase 3a): per
    document `{doc_id, state: queued|running|done|failed|skipped|none, requested_at, started_at,
    finished_at, reason, proposals, auto_accepted, failed}` plus `counts`, `pending`, `idle`."""
    from . import server as S
    from starlette.responses import JSONResponse
    doc_id = request.query_params.get("doc_id") or None
    return JSONResponse(await asyncio.to_thread(S.extraction_status, doc_id))


async def _rest_memory_status(request):
    from . import server as S
    from starlette.responses import JSONResponse
    S._warm_read_caches()

    def status():
        out = S.memory_status()
        if isinstance(out, dict):
            # cg77: a person's action recorded its events and the projection is still catching up
            try:
                S._deferred.kick(S)      # a restart can leave one pending
                out["applying"] = S._deferred.applying(S)
            except Exception:  # noqa: BLE001
                S.logger.debug("applying probe failed", exc_info=True)
        return out
    from .lanes import light
    return JSONResponse(await light(status))               # cg156: never waits on a heavy route


async def _reindex_rest_status(request):
    from .reindex import rest_status
    return await rest_status(request)


async def _rest_viewdata(request):
    """The graph snapshot, served by THIS server. The viewer's own stdlib server stays as it is;
    the desktop app must not run two servers to draw one graph.

    REST gap 1: the viewer's 300-node cap no longer applies here. Server-side filtering instead —
    `types` (comma-separated), `min_degree`, `limit` (default 5000, max 50000), `offset` — over a
    degree-ordered, deterministic node list, and the response ALWAYS carries whole-memory `counts`
    (per type, totals) whatever the filter kept. Document→entity `mention` edges now include the
    chunk-level mention table (`evidence`/`linked`), not only a document's caller-supplied links."""
    from . import server as S
    from starlette.responses import JSONResponse
    q = request.query_params
    types = [t for t in (q.get("types") or "").split(",") if t.strip()] or None
    min_degree = max(0, S._qp_int(request, "min_degree", 0) or 0)
    limit = S._qp_int(request, "limit", S._VIEWDATA_DEFAULT_LIMIT)
    limit = max(1, min(int(limit), S._VIEWDATA_MAX_LIMIT))
    offset = max(0, S._qp_int(request, "offset", 0) or 0)

    from .viewer import view_page, DOCS_PER_ENTITY
    # W1: the density cap — each entity keeps its N strongest document links, the rest are
    # clustered (`docs_per_entity=0`: every link)
    per_ent = max(0, min(S._qp_int(request, "docs_per_entity", DOCS_PER_ENTITY) or 0, 1000))
    S._warm_read_caches()
    data_dir = S._resolved().data_dir

    def _page():
        try:
            vb = _view_base_cached(data_dir, wait=False)
        except _ViewBuildFailed as e:
            return {"status": "failed", "error": str(e), "graph": _EMPTY_GRAPH()}
        if vb is None:                      # cg43: the first build is running — say so, at once
            return {"status": "building", "building": _view_building_info(data_dir),
                    "graph": _EMPTY_GRAPH()}
        body = view_page(vb, types=types, min_degree=min_degree, limit=limit, offset=offset,
                         docs_per_entity=per_ent or None)
        if "stale_seconds" in vb:
            body["stale_seconds"] = vb["stale_seconds"]
            body["refreshing"] = bool(vb.get("refreshing"))
        return body
    from .lanes import light
    if _derived_stale_ok():
        # cg159: on the desktop a request never builds or patches a snapshot of another process's
        # writes (it serves the last one, or "building"): the light pool, so a full default pool
        # does not hold the Graph tab
        return JSONResponse(await light(_page))
    return JSONResponse(await asyncio.to_thread(_page))


def _derived_stale_ok() -> bool:
    try:
        from .derived import stale_reads_ok
        return stale_reads_ok()
    except Exception:  # noqa: BLE001
        return False


async def _rest_graph_edge(request):
    """GET /v1/graph/edge?kind=rel|mention|supersedes|weak|read&from=&to=&rel= — W2, the edge inspector:
    the exact quote or table cell behind one link, who added it and when, its trust and any open
    conflict (canongraph/edge_inspect.py). Read-only; uses the stale-tolerant trust index."""
    from . import server as S
    from starlette.responses import JSONResponse
    q = request.query_params
    kind, frm, to = q.get("kind") or "rel", q.get("from") or "", q.get("to") or ""
    if kind not in ("rel", "mention", "supersedes", "weak", "read"):
        raise S._RestError(400, "'kind' must be rel, mention, supersedes, weak or read")
    if not frm or not to:
        raise S._RestError(400, "'from' and 'to' (node ids) are required")
    from . import edge_inspect
    S._warm_read_caches()
    body = await asyncio.to_thread(
        lambda: edge_inspect.edge(S._store(), kind, frm, to, q.get("rel") or None, _quoted))
    return JSONResponse(body, status_code=200 if body.get("found") else 404)


class _ViewBuildFailed(Exception):
    """The background build of the graph snapshot raised (reported once; the next ask retries)."""


def _EMPTY_GRAPH() -> dict:
    return {"nodes": [], "edges": [], "total_nodes": 0, "shown_nodes": 0, "truncated": False}


def _view_building_info(data_dir) -> dict:
    """What the app shows while the first snapshot builds: the phase and the seconds so far."""
    from . import server as S
    with S._VIEW_LOCK:
        st = dict(S._VIEW_STATE.get(data_dir) or {})
    started = st.get("started")
    return {"phase": st.get("phase") or "starting",
            "elapsed": round(time.monotonic() - started, 1) if started else 0.0,
            "retry_after": 1.5}


def _view_phase(data_dir, phase: str) -> None:
    from . import server as S
    with S._VIEW_LOCK:
        S._VIEW_STATE.setdefault(data_dir, {"building": False, "queued": False,
                                          "next_ok": 0.0})["phase"] = phase


def _view_prewarm(data_dir, wait: bool = False) -> None:
    """cg43: build the graph snapshot in the BACKGROUND as soon as the memory is open — one flight
    shared with every /viewdata request (`_view_request_refresh`), low priority (bgpriority).
    Nothing to do when a snapshot exists. `wait`: block (a background caller only) until it ends."""
    from . import server as S
    from . import derived as _derived
    if not _derived.stale_reads_ok():
        return
    with S._VIEW_LOCK:
        have = data_dir in S._VIEW_CACHE
    if not have:
        _view_request_refresh(data_dir, queue=False)
    if wait:
        deadline = time.monotonic() + 300
        while time.monotonic() < deadline:
            with S._VIEW_LOCK:
                busy = bool((S._VIEW_STATE.get(data_dir) or {}).get("building"))
            if not busy:
                return
            time.sleep(0.1)


def _view_base_cached(data_dir, wait: bool = True):
    """cg29/cg31/cg38 — the graph snapshot BASE (the whole graph, before any filter or page; see
    viewer.view_base), built ONCE for every filter and page.

    The base reads the whole graph and its trust (10-30 s on 8,800 entities under
    load), and every write moves the log. In the desktop engine (`derived.stale_reads_ok`)
    a request therefore NEVER waits for a rebuild while any earlier snapshot exists — whoever
    wrote since, the extract worker, the curator's MCP decisions or a person's own accept:

      * the last snapshot is served at once, with `stale_seconds` and `refreshing`;
      * what changed since it was taken is PATCHED into a copy first (`_view_patch`): a person's
        accept or a curator decision shows up in the entity / edge it touched without a rebuild;
      * one rebuild runs in the background (single flight), at most one more is queued behind it,
        and they are spaced by a multiple of their own duration so a writer that never stops
        cannot keep the engine rebuilding.

    Before this, only the extract worker's writes (another process) took that path. A write by THIS
    process rebuilt on the request under one lock — with the curator deciding every few seconds
    the requests queued behind back-to-back rebuilds and the Graph tab timed out at 60 s. Only a
    request with NO snapshot at all (the first after start-up) builds on the spot, one build for
    every waiting request. Elsewhere (tests, the CLI): built whenever the log moved, as before."""
    from . import server as S
    from . import derived as _derived
    s = S._store()
    sig = s.log_signature() if hasattr(s, "log_signature") else None
    with S._VIEW_LOCK:
        hit = S._VIEW_CACHE.get(data_dir)
    if hit is not None and sig is not None and hit[0] == sig:
        return hit[2]
    if hit is not None and sig is not None and _derived.stale_reads_ok():
        _view_request_refresh(data_dir)
        age = time.monotonic() - hit[1]
        return {**_view_patch(data_dir, hit, s, sig), "stale_seconds": round(age, 1),
                "refreshing": True}
    if not wait and hit is None and _derived.stale_reads_ok():
        # cg43: nothing to serve yet. Never build on the request: start (or join) the one
        # background build and answer "building"; a build that FAILED is said once, then retried.
        with S._VIEW_LOCK:
            err = (S._VIEW_STATE.get(data_dir) or {}).get("error")
            if err and not (S._VIEW_STATE.get(data_dir) or {}).get("building"):
                S._VIEW_STATE[data_dir].pop("error", None)
                raise _ViewBuildFailed(err)
            st = S._VIEW_STATE.get(data_dir)
            if st is not None and st.get("building"):
                return None                  # running: joining it must not queue ANOTHER build
            if st is not None:
                st["next_ok"] = 0.0          # nothing is being served: no pacing, build now
        _view_request_refresh(data_dir, queue=False)
        return None
    with S._VIEW_BUILD_LOCK:
        with S._VIEW_LOCK:
            hit = S._VIEW_CACHE.get(data_dir)
        sig = s.log_signature() if hasattr(s, "log_signature") else None
        if hit is not None and sig is not None and hit[0] == sig:
            return hit[2]
        return _view_base_build(data_dir)


def _store_is_of(store, data_dir) -> bool:
    """Is `store` the project in `data_dir`? True when it cannot be told (a store with no file)."""
    p = getattr(store, "db_path", None)
    if not p or p == ":memory:" or not data_dir:
        return True
    try:
        return os.path.realpath(os.path.dirname(p)) == os.path.realpath(data_dir)
    except OSError:
        return True


def _view_base_build(data_dir, resolved=None):
    from . import server as S
    from . import derived as _derived
    from .viewer import view_base
    s = S._store()
    sig = s.log_signature() if hasattr(s, "log_signature") else None
    _derived.mark(s, "viewdata")
    if _derived.stale_reads_ok():
        # the spine decides which entities are graph nodes. Drawn from a spine still being built
        # the snapshot would carry EVERY entity — and built beside it, both run ~4x slower on the
        # one store lock. This is a background build: waiting for the spine here is free.
        _view_phase(data_dir, "deciding which entities belong in the graph")
        from . import spine as _spine
        _spine.warm(s, throttle=True)
    _view_phase(data_dir, "reading your documents and entities")
    vb = view_base(resolved or S._resolved(), chunk_mentions=True, annotate_store=s)
    _view_phase(data_dir, "checking trust")
    _annotate_view_trust({"graph": {"nodes": list(vb["graph_base"]["nodes"].values()),
                                    "edges": vb["graph_base"]["edges"]}})
    if sig is not None:
        with S._VIEW_LOCK:
            S._VIEW_CACHE[data_dir] = (sig, time.monotonic(), vb)
            S._VIEW_PATCHED.pop(data_dir, None)
            while len(S._VIEW_CACHE) > 4:
                S._VIEW_CACHE.pop(next(iter(S._VIEW_CACHE)))
    return vb


def _view_request_refresh(data_dir, queue: bool = True) -> None:
    """Ask for a background rebuild: start one unless one is running (then queue exactly one more —
    unless `queue=False`: a caller that only needs A build to exist, with no snapshot yet, joins the
    one running instead of asking for another)."""
    from . import server as S
    with S._VIEW_LOCK:
        st = S._VIEW_STATE.setdefault(data_dir, {"building": False, "queued": False, "next_ok": 0.0})
        if st["building"]:
            st["queued"] = st["queued"] or queue
            return
        st["building"] = True
        st["queued"] = False
        S._VIEW_REFRESHING.add(data_dir)
    threading.Thread(target=_view_base_refresh, args=(data_dir,), daemon=True,
                     name="cg-viewdata-refresh").start()


def _view_base_refresh(data_dir) -> None:
    """The background rebuild loop: build, then (if a request asked meanwhile) build once more
    after a pause of `max(VIEW_REFRESH_AFTER, 2 x the last build's duration)`."""
    from . import server as S
    from . import bgpriority
    bgpriority.mark()
    bgpriority.never_create()           # cg277: after its sleep it never creates "default"
    try:
        while True:
            with S._VIEW_LOCK:
                wait = S._VIEW_STATE.setdefault(
                    data_dir, {"building": True, "queued": False, "next_ok": 0.0})["next_ok"] \
                    - time.monotonic()
            if wait > 0:
                time.sleep(wait)
            started = time.monotonic()
            with S._VIEW_LOCK:
                S._VIEW_STATE.setdefault(data_dir, {})["started"] = started
                S._VIEW_STATE[data_dir]["phase"] = "starting"
            try:
                r = S._resolved()
                if r.data_dir == data_dir:      # the memory may have been switched meanwhile
                    # cg206: the build reads the store many times. Checked once and then left to
                    # `S._store()`, a project switch in the middle made it read ANOTHER project
                    # and cache that project's graph under this one's key. The thread is pinned
                    # to the store it started with: after a switch it stops (ProjectGone).
                    s = S._store()
                    if _store_is_of(s, data_dir):
                        with S._VIEW_BUILD_LOCK, S._pin_thread(s):
                            _view_base_build(data_dir, resolved=r)
                with S._VIEW_LOCK:
                    S._VIEW_STATE[data_dir].pop("error", None)
            except S.ProjectGone:
                # cg236: switched away mid-build: abandoned, not failed. Recorded as an error it
                # was told to the person on their first Graph-tab visit back to this project.
                S.logger.debug("graph snapshot build stopped: the project was switched")
                with S._VIEW_LOCK:
                    S._VIEW_STATE[data_dir].pop("error", None)
                    S._VIEW_STATE[data_dir]["queued"] = False   # cg277: gone: no further round
                    S._VIEW_STATE[data_dir]["building"] = False
                return
            except Exception as e:  # noqa: BLE001
                S.logger.debug("background graph snapshot failed", exc_info=True)
                with S._VIEW_LOCK:        # cg43: a request with no snapshot to serve says so
                    S._VIEW_STATE[data_dir]["error"] = (str(e) or e.__class__.__name__)[:300]
            took = time.monotonic() - started
            with S._VIEW_LOCK:
                st = S._VIEW_STATE.setdefault(
                    data_dir, {"building": True, "queued": False, "next_ok": 0.0})
                st["next_ok"] = time.monotonic() + max(S.VIEW_REFRESH_AFTER, 2.0 * took)
                if not st["queued"]:
                    st["building"] = False
                    return
                st["queued"] = False
    finally:
        with S._VIEW_LOCK:
            st = S._VIEW_STATE.get(data_dir)
            if st is not None:
                st["building"] = False
            S._VIEW_REFRESHING.discard(data_dir)


def _view_patch(data_dir, hit, s, sig) -> Dict:
    """`hit`'s base with what the log changed since it was taken written into a COPY: entities
    (label / type / properties; new ones appear), new relationships, and — for a MERGE — the loser's
    node and edges gone and its relationships on the winner. Degrees and counts follow. Cheap (it
    reads only the events since) and cached per signature.

    NOT patched, left to the rebuild: a retraction, redaction or alias (nothing in the delta says
    what to drop), documents and their mention edges, and the `recent` feed. A new edge carries the
    trust the (stale-allowed) trust index has for it.

    cg48: once a snapshot has been patched, the NEXT patch (the log moved again - during an import
    it moves with every document) is computed in the background and the request is answered with
    the previous patch at once; the first patch of a fresh base is computed on the request (it is
    small: the events since the base was taken)."""
    from . import server as S
    vb = hit[2]
    with S._VIEW_LOCK:
        cached = S._VIEW_PATCHED.get(data_dir)
    if cached is not None and cached[0] is vb and cached[1] == sig:
        return cached[2]
    if cached is not None and cached[0] is vb:
        _view_patch_behind(data_dir, hit, s, sig, cached)
        return cached[2]
    try:
        from . import derived as _derived
        external = _derived.stale_reads_ok() and _derived.external_only(s, "viewdata")
    except Exception:  # noqa: BLE001
        external = False
    if external:
        # cg159: during an import every fresh base is followed by its first patch, and the patch
        # (with the spine filter) ran ON the request: 163 s on 30 Nov. When only another process
        # wrote since the base (the import workers), the base is served as it stands and the
        # patch is computed behind it; a write by THIS process (a person's accept) still patches
        # here, so the person sees their own change.
        _view_patch_behind(data_dir, hit, s, sig, (vb, None, vb, 0.0))
        return vb
    return _view_patch_compute(data_dir, hit, s, sig)


def _view_patch_behind(data_dir, hit, s, sig, cached) -> None:
    """Start the next patch in the background (one at a time, at most one per VIEW_PATCH_EVERY)."""
    from . import server as S
    with S._VIEW_LOCK:
        if data_dir in S._VIEW_PATCHING or time.monotonic() - cached[3] < S.VIEW_PATCH_EVERY:
            return
        S._VIEW_PATCHING.add(data_dir)

    def run():
        try:
            from . import bgpriority
            bgpriority.mark()
            _view_patch_compute(data_dir, hit, s, s.log_signature())
        except Exception:  # noqa: BLE001 - the previous patch keeps being served
            S.logger.debug("background snapshot patch failed", exc_info=True)
        finally:
            with S._VIEW_LOCK:
                S._VIEW_PATCHING.discard(data_dir)
    threading.Thread(target=run, name="cg-view-patch", daemon=True).start()


def _view_patch_compute(data_dir, hit, s, sig) -> Dict:
    from . import server as S
    vb = hit[2]
    out = vb
    try:
        since = hit[0][0]
        rows = s.query("SELECT event_id, kind, entity_type, entity_key, payload FROM event_log "
                       "WHERE event_id > %s ORDER BY event_id", (since,))
        kinds = {r["kind"] for r in rows}
        if rows and len(rows) <= S._VIEW_PATCH_MAX_EVENTS and not (kinds & set(S._PATCH_HARD_MARKERS)):
            for r in rows:
                if isinstance(r["payload"], (str, bytes, bytearray)):
                    r["payload"] = json.loads(r["payload"])
            out = _view_apply_changes(
                vb, s, s._compute_changed([r for r in rows if r["kind"] != "merge"]),
                merged="merge" in kinds, head=rows[-1]["event_id"])
    except Exception:  # noqa: BLE001 - an unpatched stale snapshot is still a snapshot
        S.logger.debug("graph snapshot patch failed", exc_info=True)
    with S._VIEW_LOCK:
        # cg159b: a patch started behind the request (before this process's own write) can finish
        # AFTER the patch computed on the request for that write; it must not replace the newer
        # one, or the person's accept shows once and then disappears from the Graph tab.
        prev = S._VIEW_PATCHED.get(data_dir)
        if not (prev is not None and prev[0] is vb and _sig_newer(prev[1], sig)):
            S._VIEW_PATCHED[data_dir] = (vb, sig, out, time.monotonic())
    return out


def _sig_newer(a, b) -> bool:
    """Log signature `a` is past `b` with no log rewrite between them (head, then count)."""
    try:
        return a[2] == b[2] and (a[0], a[1]) > (b[0], b[1])
    except Exception:  # noqa: BLE001 - an unknown signature: the newest compute wins, as before
        return False


def _layer_sig(nodes: Dict, edges: list):
    """What the document layer shows in a snapshot (to tell whether a refresh changed it)."""
    from .readmap import READ_PREFIX, READ_PROPS
    return (sorted((i, json.dumps(n.get("props"), sort_keys=True, default=str))
                   for i, n in nodes.items() if n.get("type") == "document"
                   or str(i).startswith(READ_PREFIX)
                   or any(k in (n.get("props") or {}) for k in READ_PROPS)),
            sorted((e["from"], e["to"], e.get("kind"), str(e.get("rel")), str(e.get("covers")))
                   for e in edges if e.get("kind") in ("supersedes", "read") or "covers" in e))


def _view_apply_changes(vb: Dict, s, ch: Dict, merged: bool = False, head=None) -> Dict:
    from . import server as S
    from .viewer import graph_counts, _entity_name
    base = vb["graph_base"]
    nodes = dict(base["nodes"])
    edges = list(base["edges"])
    touched = 0
    removed: set = set()
    if merged:
        live = {r["entity_id"] for r in s.query("SELECT entity_id FROM entity")}
        removed = {i for i, n in nodes.items() if n["type"] != "document" and i not in live}
        if removed:
            for i in removed:
                del nodes[i]
            edges = [e for e in edges if e["from"] not in removed and e["to"] not in removed]
            touched += len(removed)
    ids = list(ch.get("entity_ids") or [])
    if ids:
        for e in s.entities_by_ids(ids):
            eid = e.get("entity_id")
            old = nodes.get(eid)
            nodes[eid] = {**(old or {"degree": 0}), "id": eid,
                          "type": e.get("entity_type") or "entity", "key": e.get("natural_key"),
                          "label": _entity_name(e), "props": e.get("properties") or {}}
            touched += 1
    # Graph 2.0 D2: the patch keeps to the spine — a patched entity no door admits (and a node
    # whose door closed) leaves; a node a neighbour's change admitted arrives with the next build
    try:
        from . import spine as _spine
        adm = _spine.admission(s)
        if adm.active:
            out_ = {i for i, n in nodes.items() if n.get("type") != "document"
                    and i not in adm.admitted}
            if out_:
                for i in out_:
                    del nodes[i]
                edges = [e for e in edges if e["from"] not in out_ and e["to"] not in out_]
                removed = set(removed) | out_
                touched += len(out_)
    except Exception:  # noqa: BLE001 - the snapshot is patched without it
        S.logger.debug("graph snapshot spine filter failed", exc_info=True)
    triples = [tuple(t) for t in (ch.get("rel_ids") or ch.get("relationships") or [])]
    if removed:
        # the relationships the merge moved onto the winner(s): read the winner's edges
        into = {r["source_id"]: r["entity_id"] for r in s.query(
            "SELECT source_id, entity_id FROM entity_identifier WHERE source = 'merged_into'")}
        winners = set()
        for i in removed:
            w, seen = into.get(i), set()
            while w in into and w not in seen:          # a chain of merges: B -> A -> C
                seen.add(w)
                w = into[w]
            if w in nodes:
                winners.add(w)
        if winners:
            triples += [(r["rel_key"], r["from_entity_id"], r["to_entity_id"])
                        for r in s.relationships_with_endpoints(winners)]
    # the document layer (version edges, covers, document props) is refreshed from the store's
    # cached layer: its inputs are documents, which the entity patch above does not carry
    layer_changed = False
    try:
        from .viewer import apply_doc_layer, strip_doc_layer
        before = _layer_sig(nodes, edges)
        nodes = dict(nodes)
        edges = strip_doc_layer(nodes, list(edges))
        apply_doc_layer(s, nodes, edges)
        layer_changed = _layer_sig(nodes, edges) != before
    except Exception:  # noqa: BLE001 - a snapshot without the refresh is still a snapshot
        S.logger.debug("graph snapshot document layer refresh failed", exc_info=True)
    have = {(x["from"], x["to"], x["rel"]) for x in edges if x["kind"] == "rel"}
    fresh_edges = []
    if triples and hasattr(s, "relationships_by_triples"):
        for r in s.relationships_by_triples(list(dict.fromkeys(triples))):
            a, b = r.get("from_entity_id"), r.get("to_entity_id")
            key = (a, b, r.get("rel_key"))
            if a in nodes and b in nodes and key not in have:
                if not S._edge_on_spine(s, r.get("rel_key"), a, b):
                    continue
                have.add(key)
                fresh_edges.append({"from": a, "to": b, "rel": r.get("rel_key"), "kind": "rel"})
    if not touched and not fresh_edges and not layer_changed:
        return vb
    edges.extend(fresh_edges)
    if removed or fresh_edges or layer_changed:
        deg: Dict[str, int] = {}
        for e in edges:
            deg[e["from"]] = deg.get(e["from"], 0) + 1
            deg[e["to"]] = deg.get(e["to"], 0) + 1
        for i, n in list(nodes.items()):
            d = deg.get(i, 0)
            if n["degree"] != d:
                nodes[i] = {**n, "degree": d}
    _annotate_view_trust({"graph": {"nodes": [nodes[i] for i in ids if i in nodes],
                                    "edges": fresh_edges}})
    counts = graph_counts(nodes, edges, base["counts"].get("hidden_mentions", 0))
    return {**vb, "graph_base": {**base, "nodes": nodes, "edges": edges, "counts": counts},
            "head": head if head is not None else vb.get("head"),
            "patched": touched + len(fresh_edges) + (1 if layer_changed else 0)}


def _annotate_view_trust(body: Dict) -> None:
    """2.1: every entity node and relationship edge says how it was accepted — `confirmed`,
    `agent` or `auto` (canongraph/autonomy/trust.py) — so the graph can draw an unreviewed fact
    differently from a confirmed one. Best-effort: a failure leaves the snapshot as it was."""
    from . import server as S
    try:
        from .autonomy import trust as _t
        ti = _t.index(S._store())
        g = (body or {}).get("graph") or {}
        for n in g.get("nodes") or []:
            t = ti.entity(n.get("id"))
            if t:
                n["trust"] = t
        for e in g.get("edges") or []:
            if e.get("kind") == "rel":
                t = ti.relationship(e.get("rel"), e.get("from"), e.get("to"))
                if t:
                    e["trust"] = t
    except Exception:
        S.logger.debug("viewdata trust annotation failed", exc_info=True)


def _proposal_doc_ids(row) -> set:
    """The documents one proposal cites, read off its evidence spans.

    A `duplicate`/`drift` proposal is COMPUTED rather than quoted and cites nothing — it belongs to
    no document, so it matches no document filter. That is the truthful answer, not a bug: there is
    no document to attribute it to."""
    out = set()
    for ev in (row.get("evidence") or []):
        if isinstance(ev, dict) and isinstance(ev.get("doc_id"), str) and ev["doc_id"]:
            out.add(ev["doc_id"])
    return out


def _proposal_kind(row):
    change = row.get("change")
    if isinstance(change, dict) and isinstance(change.get("kind"), str):
        return change["kind"]
    return None


def _annotate_reconcile(rows: List[Dict]) -> List[Dict]:
    """Say what each PENDING row means relative to what the memory already holds.

    A user: *"upload a call transcript and it raises conflicting information in a previously uploaded
    doc."* The pipeline could not do that, because it only ever knew one verb — ADD. A document
    restating a known fact produced a proposal anyway; one refining a fact produced a competitor; one
    contradicting a fact produced a duplicate rather than a correction.

    ⚠️ CONTENT-ADDRESSING ALREADY COVERS PART OF THIS, AND THE PART IT COVERS IS NOT THE INTERESTING
    ONE. MEASURED: re-proposing an IDENTICAL (origin, change) dedupes to the same row and the queue
    does not grow. But the same fact arriving from a DIFFERENT document or pass hashes differently,
    so it becomes a fresh row asking a human to decide something the graph already asserts. That is
    the multi-document case — one company named in both the SOW and the Overview — and it is exactly
    where a data room lands.

    ⚠️ ANNOTATES, NEVER SUPPRESSES, AND THAT IS A CORRECTNESS REQUIREMENT RATHER THAN CAUTION.
    Dropping a NOOP would discard the second document's citation, and `_facts_from_document` depends
    on exactly those citations to decide whether removing a document should retract a fact or merely
    remove one of its sources. Suppressing here would make `forget_document` retract facts a second,
    still-present document supports. Reporting instead loses nothing and makes the queue readable.

    ⚠️ COMPUTED AT READ TIME, NOT STAMPED AT PROPOSE TIME. A verb is a statement about the CURRENT
    graph, and the graph changes as the reviewer works: accept `VELCO` and every other pending row
    about VELCO stops being new. A verb stamped when the proposal was created would be stale by the
    second row and would confidently mislabel the rest of the queue."""
    from . import server as S
    from . import reconcile as _rec

    s = S._store()
    topo = S._topo()
    # {entity_type: {single-valued property keys}} — the topology's opt-in annotation, and the ONLY
    # thing that can turn a differing value into a CONFLICT rather than a second legitimate value.
    sv_by_type = {}
    for e in getattr(topo, "entities", []) or []:
        keys = set(getattr(e, "single_valued", []) or [])
        if keys:
            sv_by_type[e.key] = keys

    known = {}
    try:
        for row in s.query("SELECT entity_type, natural_key, properties FROM entity"):
            props = row.get("properties")
            if isinstance(props, str):
                try:
                    props = json.loads(props)
                except (TypeError, ValueError):
                    props = {}
            known[(row.get("entity_type"),
                   str(row.get("natural_key") or "").casefold())] = props or {}
    except Exception:
        # A backend without a materialized `entity` table can still serve the queue — the rows are
        # simply un-annotated. A review surface that 500s because an ADVISORY annotation failed
        # would be a worse outcome than one that shows the queue without it.
        return rows

    # 2.1 (canongraph/autonomy/review.py): an `auto` fact may never make a finding read as "known"
    # on its own word, a disputed `auto` value is RE-OPENED, and dated values are a history.
    try:
        from .autonomy import features as _af, review as _ar
        _actx = _af.Context.shared(S, s, allow_own_stale=True)
    except Exception:
        _actx = None
    out = []
    for r in rows:
        # Resolved rows describe a decision already made; the verb would be about a graph state that
        # no longer applies to them.
        if (r.get("status") or "pending") != "pending":
            out.append(r)
            continue
        change = r.get("change") or {}
        if isinstance(change, str):
            try:
                change = json.loads(change)
            except (TypeError, ValueError):
                out.append(r)
                continue
        if change.get("kind") == "entity":
            # ⚠️ `derive_key`, NOT the raw name. The `entity` table stores a DERIVED natural key
            # ("name=velco"), and an earlier version of this compared it against the bare surface
            # ("VELCO"). Nothing ever matched, so every row reported ADD and reconcile silently did
            # nothing at all — the most useless possible failure, because the annotation was present
            # and confidently wrong rather than missing. Found by running it, not by reading it.
            verdict = _rec.decide(change, known.get(S._known_key(s, change)),
                                  single_valued=sv_by_type.get(change.get("entity_type")))
            if verdict.get("verb") == _rec.CONFLICT:
                _conflict_evidence(s, change, verdict, r)
            if _actx is not None:
                try:
                    verdict = _ar.adjust(_actx, r, change, verdict)
                except Exception:
                    pass
        else:
            verdict = _rec.decide(change, None)
        out.append({**r, "reconcile": verdict})
    return out


def _quoted(s, spans, cap: int = 600) -> List[Dict]:
    """Evidence spans with the text they cite: `quote` is `document[char_start:char_end]` (capped
    at `cap` characters, `quote_truncated` set when cut). One document read per distinct doc_id.
    A span whose offsets are missing or fall outside the current body gets `quote: null` — never a
    guessed substitute (the citation rule)."""
    cache: Dict[str, Optional[str]] = {}
    names: Dict[str, Optional[str]] = {}
    out = []
    for sp in spans or []:
        if not isinstance(sp, dict):
            continue
        q = dict(sp)
        did, a, b = sp.get("doc_id"), sp.get("char_start"), sp.get("char_end")
        if did not in cache:
            try:
                row = s.get_document(did) or {}
            except Exception:
                row = {}
            cache[did] = row.get("text")
            names[did] = os.path.basename(row.get("source") or "") or None
        body = cache.get(did)
        if sp.get("cites") == "file_name":
            # CG 2.6: a citation of the document's FILE NAME (canongraph/subject_links.py) — the
            # quote is the file name itself, marked so no reader shows it as the document's text
            q["quote"] = names.get(did)
            q["quote_kind"] = "file_name"
        elif body is not None and isinstance(a, int) and isinstance(b, int) and 0 <= a <= b <= len(body):
            text = body[a:b]
            q["quote"] = text[:cap]
            if len(text) > cap:
                q["quote_truncated"] = True
        else:
            q["quote"] = None
        out.append(q)
    return out


def _conflict_evidence(s, change: Dict, verdict: Dict, row: Dict) -> None:
    """Give each side of a CONFLICT its evidence (Phase 3a, REST gap 6): `incoming_evidence` is
    this proposal's own spans; `known_evidence` is the evidence of the ACCEPTED proposals that
    asserted the value the graph holds now — found through the entity's citations and the change
    each one actually applied. Both quoted. A known value that arrived without evidence (an agent's
    direct `ingest`) says so with `known_evidence: []` rather than borrowing someone else's quote."""
    from .contradictions import _normalize_value
    from . import proposals as _proposals
    try:
        subject = _proposals.subject_of({**change, "kind": "entity"})
    except Exception:
        subject = None
    rows = []
    if subject:
        try:
            rows = s.assertion_evidence_for(subject)
        except Exception:
            rows = []
    pids = [x.get("proposal_id") for x in rows if x.get("proposal_id")]
    applied = s._applied_changes(set(pids)) if pids and hasattr(s, "_applied_changes") else {}
    incoming = _quoted(s, row.get("evidence") or [])
    for prop, sides in (verdict.get("conflicts") or {}).items():
        want = _normalize_value(sides.get("known"))
        spans = []
        for x in rows:
            ch = applied.get(x.get("proposal_id")) or {}
            val = (ch.get("properties") or {}).get(prop) if isinstance(ch, dict) else None
            if val is not None and _normalize_value(val) == want:
                spans.append({k: x.get(k) for k in ("doc_id", "chunk_id", "char_start",
                                                    "char_end", "proposal_id")})
        sides["known_evidence"] = _quoted(s, spans)
        sides["incoming_evidence"] = incoming


def _annotate_salience(rows: List[Dict]) -> List[Dict]:
    """Attach salience evidence to proposal rows and put the best-evidenced first.

    WHY THE QUEUE NEEDS THIS. One SOW produced 171 pending rows, and on measurement 52% of them were
    a single lowercase mention attached to nothing and carrying no value — `templates`, `training`,
    `staffing`, `point of sale`. They are indistinguishable from real findings at the row level,
    because the model was RIGHT about each one's type; what they lack is a reason to be a node. A
    queue that presents those interleaved with `East Harlow` and `EU Commission` is one nobody can
    work through, which is exactly what happened.

    ⚠️ ORDERING ONLY. Nothing is filtered, hidden or auto-rejected here. Re-ordering is reversible
    and loses nothing — being wrong costs a reader some scrolling. Dropping on the same uncalibrated
    evidence would be irreversible and invisible, and there is still no labelled set with which to
    defend a threshold. See canongraph/salience.py.

    THE ORDER IS: schema decisions · relationships · entities by evidence.

    ⚠️ AN EARLIER VERSION PUT EVERY NON-ENTITY FIRST AND MADE THE QUEUE WORSE — measured on a real
    diligence queue, the entire first page became relationships and not one entity appeared. That
    conflated two different things: a schema DECISION (merge/alias/extend/drift) and a relationship
    FINDING. Only the first belongs at the top.

    Schema decisions lead because they are a different kind of object: they can never auto-accept at
    any confidence, they change what the memory can hold rather than what it holds, and burying the
    one item that genuinely requires a person under a hundred entity rows is how it gets missed.

    Relationships come next because they are the scarce, high-value thing — 40 against 130 entities
    on the real queue — and because "the graph doesn't really connect anything" is the complaint that
    started this work. Ranking WITHIN relationships is not attempted: salience is entity-centric, and
    inventing an edge score here would be exactly the unmeasured coefficient the salience module
    refuses to introduce."""
    from . import salience as _sal

    ents, rel_rows, decisions = [], [], []
    for r in rows:
        change = r.get("change") or {}
        if isinstance(change, str):
            try:
                change = json.loads(change)
            except (TypeError, ValueError):
                change = {}
        kind = change.get("kind")
        if kind == "relationship":
            rel_rows.append((r, change))
        elif kind != "entity":
            decisions.append((r, change))
        if kind == "entity":
            props = change.get("properties") or {}
            ents.append((r, {
                # The display name the proposal is ABOUT — the same surface the reviewer reads.
                "text": change.get("entity_key") or props.get("name") or "",
                "properties": props,
                "confidence": r.get("confidence"),
            }))

    rel_view = [{"from": c.get("from_key"), "to": c.get("to_key")} for _, c in rel_rows]
    annotated = _sal.annotate([v for _, v in ents], rel_view)

    # Sort the ANNOTATED views (which carry `text`/`confidence` in the shape rank_key expects), then
    # carry the original rows along. Ranking the raw proposal rows directly would need rank_key to
    # know the proposal schema, and the two would drift.
    order = sorted(range(len(ents)), key=lambda i: _sal.rank_key(annotated[i]))
    scored = [{**ents[i][0], "salience": annotated[i]["salience"]} for i in order]

    # Every group keeps its incoming (content-addressed, rebuild-stable) order internally, so the
    # queue does not reshuffle between two loads of the same data.
    return ([dict(r) for r, _ in decisions]
            + [dict(r) for r, _ in rel_rows]
            + scored)


def _faceted_proposals(status, origin, limit, doc_id, kind, offset: int = 0,
                       queue: Optional[str] = None):
    """`list_proposals` plus the two filters and the counts the review surface needs (D13).

    ORDER MATTERS, and it is the whole reason this cannot be done in the client. The filters are
    applied BEFORE `limit`, so "the first 50 proposals citing SOW.pdf" really is that, rather than
    "whichever of the first 50 proposals happen to cite SOW.pdf" — the second is what a client-side
    filter over an already-truncated page produces, and it looks identical on screen while hiding
    an arbitrary amount of the queue.

    The `status` facet is counted BEFORE the status filter (it is the whole picture: what is
    waiting, what was accepted, what was rejected — the audit surface D9 owes the user), while the
    `documents`/`kinds` facets are counted AFTER it, because those two dropdowns describe the set
    currently being looked at."""
    from . import server as S
    scan = max(int(limit) + int(offset or 0), S._PROPOSAL_FILTER_SCAN)
    # cg34: a queue (person / doubts) is a filter over the WHOLE pending set — the person's
    # handful must not hide behind the scan bound
    if queue in ("person", "doubts"):
        scan = 10 ** 6
    # Through `list_proposals`, never `_store().proposals()` directly: the decoration that says
    # which acceptances nobody looked at — `auto_accepted`, and the `confidence` /
    # `auto_accept_threshold` that were in force — is applied there, and it is the whole audit
    # surface the Accepted view exists to show (D9 constraint 3).
    #
    # cg31: with a STATUS asked for, only that status is scanned, and the status facet is COUNTED
    # by the database over the whole memory. Scanning the first `scan` rows of every status and
    # filtering afterwards read (and decorated) thousands of decided rows on a large memory —
    # 13 s for "Needs you" — and, once the memory held more than `scan` proposals, both the
    # counts and the pending rows covered only whichever came first by id. On a memory under the
    # scan bound the two are the same rows in the same order (pinned by tests/test_cg31_*).
    s = S._store()
    counter = getattr(s, "proposal_status_counts", None)
    if status and counter is not None:
        rows = S.list_proposals(status, origin, scan)["proposals"]
        scanned = len(rows)
        truncated = scanned >= scan
        status_counts = dict(counter(origin=origin))
    else:
        rows = S.list_proposals(None, origin, scan)["proposals"]
        scanned = len(rows)
        truncated = scanned >= scan
        status_counts = {}
        for r in rows:
            key = r.get("status") or "pending"
            status_counts[key] = status_counts.get(key, 0) + 1
        if status:
            rows = [r for r in rows if (r.get("status") or "pending") == status]
    for key in ("pending", "accepted", "rejected"):
        status_counts.setdefault(key, 0)
    queue_counts = None
    if queue in ("person", "doubts"):
        from .curator import queues as _queues
        from .autonomy.logfold import cached as _cached
        on = _queues.enabled(S)
        fold = _cached(s)
        both = _queues.split_rows(rows, fold, on, None, S_store=s)
        queue_counts = {"enabled": on,
                        "person": sum(1 for r in both if r.get("queue") == "person"),
                        "doubts": sum(1 for r in both if r.get("queue") == "doubts")}
        rows = [r for r in both if r.get("queue", queue) == queue]
        # cg39 — with the queues split, the "pending" tab count is THIS queue's size, not the whole
        # memory's (the tab read 1,175 while the person's queue held 12 — the other 1,163 are the
        # curator's, counted only in the banner)
        if status in (None, "pending"):
            status_counts["pending"] = queue_counts[queue]

    doc_counts, kind_counts = {}, {}
    for r in rows:
        for d in _proposal_doc_ids(r):
            doc_counts[d] = doc_counts.get(d, 0) + 1
        k = _proposal_kind(r)
        if k:
            kind_counts[k] = kind_counts.get(k, 0) + 1

    if doc_id:
        rows = [r for r in rows if doc_id in _proposal_doc_ids(r)]
    if kind:
        rows = [r for r in rows if _proposal_kind(r) == kind]

    matched = len(rows)
    # ⚠️ SALIENCE IS COMPUTED BEFORE `limit`, AND THAT ORDERING IS LOAD-BEARING. Repetition is a
    # property of the whole set, so annotating a truncated page would count each surface only within
    # the first 50 rows — the same chunk-scoped mistake the spotter made, one level up. Every row
    # that survived the filters is scored, THEN the best-evidenced are the ones that fit on the page.
    rows = _annotate_reconcile(_annotate_salience(rows))
    from . import salience as _sal
    from . import reconcile as _rec
    salience_summary = _sal.summarize(r for r in rows if r.get("salience"))
    reconcile_summary = _rec.summarize(r.get("reconcile") for r in rows if r.get("reconcile"))
    off = max(0, int(offset or 0))
    rows = rows[off:off + int(limit)]
    return {
        **({"queues": queue_counts, "queue": queue} if queue_counts is not None else {}),
        "proposals": rows, "count": len(rows), "status": status, "origin": origin,
        "doc_id": doc_id, "kind": kind, "offset": off,
        **({"next_offset": off + len(rows)} if off + len(rows) < matched else {}),
        # `matched` is the size of the filtered set BEFORE `limit` cut it — the number the client
        # pages against. `count` stays what it has always been: how many rows came back.
        "matched": matched, "scanned": scanned, "scan_truncated": truncated,
        # The sentence a 171-row queue has to lead with. D13's rule is that a set being decided is
        # visible and COUNTED before it is pressed — and "68 of these were mentioned once, connect to
        # nothing and carry no value" is what turns an unreadable list into a decision. Counted over
        # the FILTERED set (what the user is looking at), not the page.
        "salience": salience_summary,
        # What each pending row MEANS relative to what the memory already holds: new, an enrichment,
        # a disagreement, or a restatement of something already known. See `_annotate_reconcile`.
        "reconcile": reconcile_summary,
        "facets": {
            "status": status_counts,
            "documents": sorted(({"doc_id": d, "count": n} for d, n in doc_counts.items()),
                                key=lambda e: (-e["count"], e["doc_id"])),
            "kinds": sorted(({"kind": k, "count": n} for k, n in kind_counts.items()),
                            key=lambda e: (-e["count"], e["kind"])),
        },
    }


async def _rest_proposals(request):
    """GET /v1/proposals — the review queue.

    The bare call is UNCHANGED and deliberately so: `?status=pending&limit=50` is what the tab
    badge asks for on every invalidation, and it must keep costing exactly one indexed store query.
    The faceted path below is opt-in (`facets=1`, `doc_id=`, `kind=`) and is what the Review tab's
    filter bar asks for."""
    from . import server as S
    from starlette.responses import JSONResponse
    q = request.query_params
    status = q.get("status", "pending")
    limit = S._qp_int(request, "limit", 50)
    resolved_status = None if status == "all" else status
    doc_id = q.get("doc_id") or None
    kind = q.get("kind") or None
    offset = max(0, S._qp_int(request, "offset", 0) or 0)
    # cg34: `queue=person|doubts` — the two queues (canongraph/curator/queues.py)
    queue = q.get("queue") or None
    if queue not in (None, "person", "doubts"):
        raise S._RestError(400, "queue must be person or doubts")

    def _run():
        if q.get("facets") != "1" and doc_id is None and kind is None and queue is None:
            body = S.list_proposals(resolved_status, q.get("origin"), limit, offset=offset)
        else:
            body = _faceted_proposals(resolved_status, q.get("origin"), limit, doc_id, kind,
                                      offset=offset, queue=queue)
        # REST gap 7: every evidence span carries the text it cites, so the queue can render a
        # quote without one document round-trip per row. REST-only: the MCP tool's rows stay as
        # they were (an agent that wants the text has `get_document`).
        st = S._store()
        rows = body.get("proposals") or []
        if rows and "advice" not in rows[0]:
            from .conductor import adjudicate as _adj
            _adj.attach(S, st, rows)
        for r in rows:
            r["evidence"] = _quoted(st, r.get("evidence") or [])
        # 2.1: the policy's own reason each pending row is in front of a person.
        from .autonomy import needs as _needs
        _needs.annotate(S, rows)
        return body
    from . import readcache
    key = str(sorted(q.multi_items()))
    return JSONResponse(await asyncio.to_thread(
        readcache.cached, S, "proposals", key, _run))


async def _rest_ingest_file(request):
    from . import server as S
    from starlette.responses import JSONResponse
    from .profile import ProfileError
    if S._read_only():
        raise S._RestError(403, "read-only mode (CG_READ_ONLY=1): writes are disabled")
    S._require_write_role()
    body = await S._rest_body(request)
    path = S._require_str(body, "path")
    # `profile` (2.1): a WATCHED folder feeds its own memory, which need not be the active one.
    # The verb already takes it (the MCP tool exposes it); the route just passes it through.
    profile = body.get("profile")
    if profile is not None and not isinstance(profile, str):
        raise S._RestError(400, "'profile' must be a string")
    try:
        result = await asyncio.to_thread(S.ingest_file, path, body.get("doc_id"), profile or None)
    except S.IngestPathRefused as e:
        # BEFORE the bare ValueError arm — IngestPathRefused subclasses it, so ordering is what
        # decides whether the UI gets a structural `reason` or has to read prose (gate 2 F-7).
        raise S._RestError(400, str(e), reason=e.reason)
    except ValueError as e:
        raise S._RestError(400, str(e))
    except ProfileError as e:
        raise S._RestError(404, str(e), reason="unknown_memory")
    except IsADirectoryError:
        # The drag-and-drop path: a dropped FOLDER lands here every time, because recursive
        # folder expansion needs a filesystem plugin the desktop shell does not have (out of
        # scope for the walking skeleton). `reason="is_directory"` lets the UI recognize this
        # case from the response body structurally and say something a human can act on,
        # instead of surfacing the bare `IsADirectoryError` errno text.
        raise S._RestError(400, f"{path!r} is a folder, not a file — drop the files inside it",
                          reason="is_directory")
    except OSError as e:
        # ingest_file opens `path` directly, so a missing file or a permissions problem raises
        # FileNotFoundError/PermissionError (all OSError) rather than ValueError. This is the
        # drag-and-drop path — a moved/renamed file is ordinary user input, not an internal
        # error, so it must be a 400, not a 500.
        import errno as _errno
        if _is_disk_full(e):
            raise   # → 507 disk_full (the unhandled handler names it)
        reason = ("unreadable" if e.errno in (_errno.EACCES, _errno.EPERM)
                  else "not_found" if e.errno == _errno.ENOENT else "io_error")
        raise S._RestError(400, f"cannot read path {path!r}: {e.strerror or e}", reason=reason)
    return JSONResponse(result)


async def _rest_request_extraction(request):
    """Record that a human asked an agent to build the graph from a document.

    A WRITE (it appends to the source-of-truth log), so it carries the same CG_READ_ONLY and
    writer-role guards every other write route does. An unknown doc_id is a 404 with a structural
    `reason` the UI can branch on rather than parsing prose — the same contract
    /v1/ingest_file's refusals use."""
    from . import server as S
    from starlette.responses import JSONResponse
    if S._read_only():
        raise S._RestError(403, "read-only mode (CG_READ_ONLY=1): writes are disabled")
    S._require_write_role()
    body = await S._rest_body(request)
    doc_id = S._require_str(body, "doc_id")
    agent = body.get("agent")
    if agent is not None and not isinstance(agent, str):
        raise S._RestError(400, "'agent' must be a string")
    try:
        result = await asyncio.to_thread(S.record_extraction_request, doc_id, agent)
    except KeyError:
        # Deliberately does NOT echo the doc_id back into the message: the caller supplied it and
        # already knows it. `reason` is what the UI branches on.
        raise S._RestError(404, "no such document in this memory", reason="unknown_document")
    except ValueError as e:
        raise S._RestError(400, str(e))
    return JSONResponse(result)


async def _rest_read_again(request):
    """cg165b: POST {doc_id} - read one document again with the bundled reader ("Read it again"
    on a file read in part). A write: same guards as the other write routes."""
    from . import server as S
    from starlette.responses import JSONResponse
    if S._read_only():
        raise S._RestError(403, "read-only mode (CG_READ_ONLY=1): writes are disabled")
    S._require_write_role()
    body = await S._rest_body(request)
    doc_id = S._require_str(body, "doc_id")
    try:
        result = await asyncio.to_thread(S.read_document_again, doc_id)
    except KeyError:
        raise S._RestError(404, "no such document in this memory", reason="unknown_document")
    return JSONResponse(result)


def _bulk_ids(body: Dict) -> Optional[List[str]]:
    from . import server as S
    ids = body.get("ids")
    if ids is None:
        return None
    if not isinstance(ids, list) or not ids or not all(isinstance(i, str) and i for i in ids):
        raise S._RestError(400, "'ids' must be a non-empty list of proposal ids", reason="bad_ids")
    ids = list(dict.fromkeys(ids))
    if len(ids) > S._BULK_DECISION_MAX:
        raise S._RestError(400, f"at most {S._BULK_DECISION_MAX} proposals per bulk decision",
                         reason="too_many_ids")
    return ids


def _decide_many(ids: List[str], decision: str, reason: Optional[str]) -> Dict:
    from . import server as S
    s = S._store()
    results = []
    counts = {"accepted": 0, "rejected": 0, "already_resolved": 0, "skipped": 0, "failed": 0}
    for pid in ids:
        row = s.proposal(pid)
        if row is None:
            results.append({"proposal_id": pid, "status": "failed", "error": "no such proposal"})
            counts["failed"] += 1
            continue
        kind = (row.get("change") or {}).get("kind")
        if decision == "accepted" and kind in S._NEVER_BULK_KINDS:
            results.append({"proposal_id": pid, "status": "skipped",
                            "error": f"a {kind} proposal must be accepted on its own"})
            counts["skipped"] += 1
            continue
        try:
            r = (S.accept_proposal(pid) if decision == "accepted"
                 else S.reject_proposal(pid, reason))
        except Exception as exc:
            results.append({"proposal_id": pid, "status": "failed", "error": str(exc)})
            counts["failed"] += 1
            continue
        if r.get("already_resolved"):
            counts["already_resolved"] += 1
        elif r.get("status") in counts:
            counts[r["status"]] += 1
        results.append({"proposal_id": pid, "status": r.get("status"),
                        "already_resolved": bool(r.get("already_resolved"))})
    return {"decision": decision, "requested": len(ids), "counts": counts, "results": results}


async def _rest_proposal_accept(request):
    """POST /v1/proposals/accept — `{proposal_id, edit?}` for one row, or `{ids: [...]}` for an
    explicit, visible set (D13; see `_BULK_DECISION_MAX`)."""
    from . import server as S
    from starlette.responses import JSONResponse
    if S._read_only():
        raise S._RestError(403, "read-only mode (CG_READ_ONLY=1): writes are disabled")
    S._require_write_role()
    body = await S._rest_body(request)
    ids = _bulk_ids(body)
    if ids is not None:
        if body.get("edit") is not None:
            raise S._RestError(400, "'edit' applies to one proposal, not a bulk decision")
        return JSONResponse(await asyncio.to_thread(_decide_many, ids, "accepted", None))
    proposal_id = S._require_str(body, "proposal_id")
    edit = body.get("edit")
    if edit is not None and not isinstance(edit, dict):
        raise S._RestError(400, "'edit' must be an object")
    mode = body.get("mode") or "apply"
    if mode not in ("apply", "record_history"):
        raise S._RestError(400, "'mode' must be 'apply' or 'record_history'")
    if mode == "record_history":
        try:
            result = await asyncio.to_thread(S.accept_as_history, proposal_id, edit)
        except ValueError as e:
            raise S._RestError(400, str(e))
        return JSONResponse(result)
    try:
        # accept_proposal re-asserts the admin role itself when the change is a schema
        # extension (_grow_schema_for) — surfaced here as a 403 rather than a 500.
        result = await asyncio.to_thread(S.accept_proposal, proposal_id, edit)
    except ValueError as e:
        raise S._RestError(403 if "admin" in str(e) or "LOCK_MEMORIES" in str(e) else 400, str(e))
    return JSONResponse(result)


async def _rest_proposal_reject(request):
    """POST /v1/proposals/reject — `{proposal_id, reason?}` or `{ids: [...], reason?}` (D13)."""
    from . import server as S
    from starlette.responses import JSONResponse
    if S._read_only():
        raise S._RestError(403, "read-only mode (CG_READ_ONLY=1): writes are disabled")
    S._require_write_role()
    body = await S._rest_body(request)
    ids = _bulk_ids(body)
    if ids is not None:
        reason = body.get("reason")
        if reason is not None and not isinstance(reason, str):
            raise S._RestError(400, "'reason' must be a string")
        return JSONResponse(await asyncio.to_thread(_decide_many, ids, "rejected", reason))
    try:
        result = await asyncio.to_thread(
            S.reject_proposal, S._require_str(body, "proposal_id"), body.get("reason"))
    except ValueError as e:
        raise S._RestError(400, str(e))
    return JSONResponse(result)


# ── The living schema over REST (Phase 4) ─────────────────────────────────────────────────────
# GET /v1/schema and /v1/schema/history are reads (any authenticated role). The three POSTs change
# (or preview a change to) the schema and are WRITE routes: 403 under CG_READ_ONLY and for a
# reader token here, AND the admin gate is asserted again inside schema_ops (the verb), so a route
# that forgot a check could still not reach a schema change (tests/test_rest_write_gates.py).

def _schema_params(body: Dict) -> Dict:
    if isinstance(body.get("params"), dict):
        return dict(body["params"])
    return {k: v for k, v in body.items() if k not in ("op", "preview_fingerprint", "params")}


def _schema_write_guard():
    from . import server as S
    if S._read_only():
        raise S._RestError(403, "read-only mode (CG_READ_ONLY=1): writes are disabled")
    S._require_write_role()


def _schema_result(out: Dict) -> Dict:
    from . import server as S
    code = out.get("code")
    if code in ("stale_preview", "graph_in_use", "migration_in_progress"):
        raise S._RestError(409, out["error"], code=code)
    if code:
        raise S._RestError(400, out["error"], code=code)
    return out


async def _rest_schema(request):
    from . import server as S
    from starlette.responses import JSONResponse
    from . import schema_ops

    def _view():
        return schema_ops.view(S._store(), S._topo())
    from . import readcache
    return JSONResponse(await asyncio.to_thread(
        readcache.cached, S, "schema", "", _view))


async def _rest_schema_history(request):
    from . import server as S
    from starlette.responses import JSONResponse
    from . import schema_ops
    limit = request.query_params.get("limit")
    try:
        n = int(limit) if limit else 200
    except ValueError:
        raise S._RestError(400, "'limit' must be an integer")
    return JSONResponse({"history": await asyncio.to_thread(
        lambda: schema_ops.history(S._store(), n))})


async def _rest_schema_auto(request):
    """GET /v1/schema/auto — the READ-ONLY plan: which packs and types the evidence would add and
    why (grounded spans, counts, documents); any reader may ask (2.1 gap 6).
    POST /v1/schema/auto `{dry_run?}` — run the additive auto-specialization pass now (CG 2.1
    B1). Adds at most two grounded types (actor `system:auto-schema`, undoable); `dry_run` plans
    only. A write: read-only / reader refused here, admin required inside schema_ops."""
    from . import server as S
    from starlette.responses import JSONResponse
    from .authz import MemoryAdminDenied
    if request.method == "GET":
        return JSONResponse(await asyncio.to_thread(S.auto_schema_plan_view))

    _schema_write_guard()
    body = await S._rest_body(request)
    try:
        out = await asyncio.to_thread(S._auto_schema_pass, True, bool(body.get("dry_run", False)))
    except MemoryAdminDenied as e:
        raise S._RestError(403, str(e))
    return JSONResponse(out or {})


def _auto_schema_explained(rep: Dict) -> Dict:
    """The dry-run report, plus `why`: per suggested pack/type, the grounding a person reads
    ("12 spans across 3 documents: …")."""
    out = dict(rep)
    why = []
    plan = (rep.get("packs") or {}).get("plan") or {}
    for name in plan.get("activate") or []:
        g = ((plan.get("packs") or {}).get(name) or {}).get("grounding") or {}
        why.append({"kind": "pack", "name": name, "grounding": g})
    for c in rep.get("apply") or []:
        why.append({"kind": "type", "name": c.get("type"), "reason": c.get("reason"),
                    "mined_spans": c.get("mined_spans"),
                    "mined_documents": c.get("mined_documents"),
                    "examples": c.get("examples"), "grounding": c.get("grounding")})
    out["why"] = why
    out["dry_run"] = True
    return out


async def _rest_schema_packs(request):
    """GET /v1/schema/packs — every domain pack with its status in this memory (active / disabled
    / partial / inactive), summary and types. POST `{pack, enabled}` — turn one on or off
    explicitly (ONE schema event either way; off RETIRES its types, data kept). A write: read-only
    / reader refused here, admin required inside schema_ops."""
    from . import server as S
    from starlette.responses import JSONResponse
    from . import packs as _packs
    from . import schema_ops
    from .authz import MemoryAdminDenied
    if request.method == "GET":
        def _list():
            st = _packs.status(S._topo())
            return {"packs": [{"pack": n, "label": _packs.load(n).get("label"),
                               "summary": _packs.load(n).get("summary"), "status": st.get(n),
                               "types": [e["key"] for e in _packs.load(n).get("entities") or []]}
                              for n in _packs.available()],
                    "auto_activated": _packs.auto_packs(S._store()),
                    "budget": _packs.pack_budget()}
        return JSONResponse(await asyncio.to_thread(_list))
    _schema_write_guard()
    body = await S._rest_body(request)
    name = S._require_str(body, "pack")
    if not isinstance(body.get("enabled"), bool):
        raise S._RestError(400, "'enabled' (true or false) is required")
    if name not in _packs.available():
        raise S._RestError(400, f"unknown pack {name!r}", reason="unknown_pack")
    try:
        out = await asyncio.to_thread(
            _schema_apply_sync, _packs.set_pack, S._resolved(), name, body["enabled"],
            embedder=S._embedder(), actor=S._actor())
    except MemoryAdminDenied as e:
        raise S._RestError(403, str(e))
    return JSONResponse(_schema_result(out))


async def _rest_schema_auto_undo(request):
    """POST /v1/schema/auto/undo `{change_id, property?}` — undo ONE auto-schema change precisely
    (a long-tail type -> retired; a pack -> turned back off / on; a promoted property -> no longer
    declared, values kept). The activity feed's Undo button."""
    from . import server as S
    from starlette.responses import JSONResponse
    from . import auto_schema as _as
    from .authz import MemoryAdminDenied
    _schema_write_guard()
    body = await S._rest_body(request)
    cid = body.get("change_id")
    if isinstance(cid, bool) or not isinstance(cid, int):
        raise S._RestError(400, "'change_id' (an integer from /v1/schema/auto/activity) is required")
    try:
        out = await asyncio.to_thread(_schema_apply_sync, _as.undo, S._resolved(), cid,
                                      embedder=S._embedder(), property=body.get("property"))
    except MemoryAdminDenied as e:
        raise S._RestError(403, str(e))
    return JSONResponse(_schema_result(out))


async def _rest_schema_auto_activity(request):
    """GET /v1/schema/auto — what auto-schema did to this memory (durable: read from the schema
    history), newest first, each with the change id `schema/undo` takes."""
    from . import server as S
    from starlette.responses import JSONResponse
    from . import auto_schema as _as
    return JSONResponse({"activity": await asyncio.to_thread(lambda: _as.activity(S._store())),
                         "auto_types": await asyncio.to_thread(lambda: _as.auto_types(S._store())),
                         "budget": _as.budget()})


async def _rest_schema_preview(request):
    from . import server as S
    from starlette.responses import JSONResponse
    from . import schema_ops
    from .authz import MemoryAdminDenied
    _schema_write_guard()
    body = await S._rest_body(request)
    op = S._require_str(body, "op")
    try:
        out = await asyncio.to_thread(schema_ops.preview, S._store(), op, _schema_params(body))
    except MemoryAdminDenied as e:
        raise S._RestError(403, str(e))
    return JSONResponse(_schema_result(out))


def _schema_apply_sync(fn, *a, **kw):
    from . import server as S
    S._reset_backend()
    try:
        return fn(*a, **kw)
    finally:
        S._reset_backend()
        S._schema_catch_up()


async def _rest_schema_apply(request):
    from . import server as S
    from starlette.responses import JSONResponse
    from . import schema_ops
    from .authz import MemoryAdminDenied
    _schema_write_guard()
    body = await S._rest_body(request)
    op = S._require_str(body, "op")
    # REQUIRED here: the REST surface is what the app's Schema screen drives, and the rule is
    # that the counts a person confirmed are the counts that land.
    fp = S._require_str(body, "preview_fingerprint")
    try:
        out = await asyncio.to_thread(
            _schema_apply_sync, schema_ops.apply, S._resolved(), op, _schema_params(body),
            preview_fingerprint=fp, actor=S._actor(), embedder=S._embedder())
    except MemoryAdminDenied as e:
        raise S._RestError(403, str(e))
    return JSONResponse(_schema_result(out))


async def _rest_schema_undo(request):
    from . import server as S
    from starlette.responses import JSONResponse
    from . import schema_ops
    from .authz import MemoryAdminDenied
    _schema_write_guard()
    body = await S._rest_body(request)
    change_id = body.get("change_id")
    if isinstance(change_id, bool) or not isinstance(change_id, int):
        raise S._RestError(400, "'change_id' (an integer event id from /v1/schema/history) is "
                              "required")
    try:
        if body.get("preview_fingerprint") is None and body.get("dry_run", False):
            out = await asyncio.to_thread(schema_ops.preview_undo, S._store(), change_id)
        else:
            out = await asyncio.to_thread(
                _schema_apply_sync, schema_ops.undo, S._resolved(), change_id,
                preview_fingerprint=body.get("preview_fingerprint"), actor=S._actor(),
                embedder=S._embedder())
    except MemoryAdminDenied as e:
        raise S._RestError(403, str(e))
    return JSONResponse(_schema_result(out))


async def _rest_templates(request):
    """The bundled topologies a new memory can be created from, each with the ONE-LINE SUMMARY a
    person needs to choose between them.

    The summary is derived from the topology's own entity descriptions rather than written twice:
    a template that describes its types already says what it is for, and a second hand-maintained
    blurb would drift from the schema it claims to describe."""
    from starlette.responses import JSONResponse

    def _describe(name):
        # ⚠️ `_resolve_template`, NOT `_template_path`. FOUND IN THE SHIPPED APP: every template came
        # back `types=[] described=False`, including tech-diligence, whose every type IS described.
        #
        # `_template_path` is DEV-CHECKOUT ONLY — it searches `_template_dirs()`, which derives
        # `<parent of canongraph/>/topologies` from `__file__`. Frozen by PyInstaller, `canongraph/`
        # sits inside `_internal/`, so that resolves to `_internal/topologies`, which does not exist;
        # the templates ship as PACKAGE DATA at `_internal/canongraph/topologies/`. So the lookup
        # returned None, `topo` stayed None, and the picker silently showed no types and no summary.
        #
        # `_resolve_template` is the resolver that handles both: dev checkout first, then package
        # data materialized through importlib.resources. Its `as_file` handle is valid only inside
        # the ExitStack, so the topology MUST be loaded before the stack unwinds.
        #
        # (The old `load_topology_by_template` probe is gone: no such function exists on
        # `canongraph.topology`, so the hasattr was always False and every call fell through to the
        # dev-only path below. A fallback that never fires just hides which path really runs.)
        import contextlib
        try:
            from canongraph import cli as _cli, topology as _T
            with contextlib.ExitStack() as stack:
                path = _cli._resolve_template(name, stack)
                topo = _T.load_topology(path) if path else None
        except Exception:
            topo = None
        if topo is None:
            return {"name": name, "types": [], "described": False}
        types = [e.key for e in getattr(topo, "entities", [])]
        described = [e.key for e in getattr(topo, "entities", [])
                     if (getattr(e, "description", "") or "").strip()]
        return {"name": name, "types": types,
                # A template whose types are DESCRIBED extracts measurably better (0.0026 vs 0.011
                # context variance), so the app should be able to say which ones are.
                "described": len(described) == len(types) and bool(types),
                "summary": next((getattr(e, "description", "") for e in getattr(topo, "entities", [])
                                 if (getattr(e, "description", "") or "").strip()), "")}

    def _load():
        from canongraph import cli as _cli
        return [_describe(n) for n in _cli._available_templates()]

    return JSONResponse({"templates": await asyncio.to_thread(_load)})


async def _rest_create_profile(request):
    from . import server as S
    from starlette.responses import JSONResponse
    if S._read_only():
        raise S._RestError(403, "read-only mode (CG_READ_ONLY=1): writes are disabled")
    S._require_write_role()
    # create_profile is a memory-ADMIN verb (_MEMORY_ADMIN_TOOLS): at the MCP layer its gate is
    # BOTH tool unregistration under CANONGRAPH_LOCK_MEMORIES AND registration-time role wrapping
    # that requires `admin`, not merely `writer` (_register_write_tools). The bare `create_profile`
    # function does neither check itself — it relies entirely on that registration-time wrapping,
    # same as every other memory-admin verb except accept_proposal's `_grow_schema_for` (which has
    # to self-check for exactly this reason: propose()+accept() reaches a schema migration through
    # an ordinary writer-gated tool). This REST route bypasses the MCP registration layer entirely,
    # so both checks are re-asserted here rather than assumed.
    if os.getenv("CANONGRAPH_LOCK_MEMORIES") == "1":
        raise S._RestError(403, "CANONGRAPH_LOCK_MEMORIES=1: refusing to create a memory")
    if not S._role_allows("admin"):
        raise S._RestError(403, "forbidden: creating a memory requires the 'admin' role")
    body = await S._rest_body(request)
    name = S._require_str(body, "name")
    result = await asyncio.to_thread(S.create_profile, name, body.get("template"))
    if "error" in result:
        raise S._RestError(400, result["error"])
    # The New project form's optional details (about, companies, links, fiscal year). Each lands or
    # becomes a named warning; the project exists either way. Bounded: the form never waits long on
    # them, and what is slow is reported rather than blocking the create.
    fy = body.get("fiscal_year_start")
    if isinstance(fy, bool) or not (fy is None or isinstance(fy, int)):
        fy = None
        result["warnings"] = [{"field": "fiscal_year", "message": "The fiscal-year start was not understood."}]
    details = {k: body.get(k) for k in ("about", "companies", "links") if body.get(k)}
    if details or fy is not None:
        warnings = list(result.pop("warnings", []))
        try:
            got = await asyncio.wait_for(asyncio.to_thread(
                S.apply_project_details, name, details.get("about"), details.get("companies"),
                details.get("links"), fy), timeout=DETAILS_WAIT_S)
            result["applied"] = got["applied"]
            warnings += got["warnings"]
        except asyncio.TimeoutError:
            warnings.append({"field": "details", "message":
                             "The project was created, but its details are still being saved. "
                             "Check them in Settings, Projects."})
        except Exception as e:  # noqa: BLE001 - the project is created; say what did not land
            warnings.append({"field": "details", "message": f"Could not save the details: {e}"})
        result["warnings"] = warnings
    return JSONResponse(result)


async def _rest_sample(request):
    """cg249: `GET` says whether this build has a sample project and whether this Mac already has one;
    `POST` makes it (a project of invented data, its files queued through the ordinary import, its facts
    read from the bundle: no model call, no Reading switch, no consent). Same gates as creating a project."""
    from . import server as S
    from starlette.responses import JSONResponse
    from . import sample
    if request.method == "GET":
        return JSONResponse({"available": sample.available(), "name": sample.existing_name(),
                             "display": sample.DISPLAY})
    if S._read_only():
        raise S._RestError(403, "read-only mode (CG_READ_ONLY=1): writes are disabled")
    S._require_write_role()
    if os.getenv("CANONGRAPH_LOCK_MEMORIES") == "1":
        raise S._RestError(403, "CANONGRAPH_LOCK_MEMORIES=1: refusing to create a memory")
    if not S._role_allows("admin"):
        raise S._RestError(403, "forbidden: creating a memory requires the 'admin' role")
    try:
        return JSONResponse(await asyncio.to_thread(sample.create, S))
    except sample.SampleError as e:
        raise S._RestError(404 if not sample.available() else 400, str(e))


DETAILS_WAIT_S = 20.0


def _profile_admin_result(result: Dict) -> Dict:
    from . import server as S
    if "error" in result:
        msg = result["error"]
        if "in use" in msg:
            raise S._RestError(409, msg, reason="memory_in_use")
        raise S._RestError(400, msg)
    return result


async def _rest_rename_profile(request):
    """POST /v1/profiles/rename `{old, new}` — rename a memory. Same gates as create/switch
    (read-only, writer, CANONGRAPH_LOCK_MEMORIES, admin); a memory another process is serving is a
    409 `memory_in_use` (the existing in-use probe in `rename_profile`)."""
    from . import server as S
    from starlette.responses import JSONResponse
    S._memory_admin_gate("rename a memory")
    body = await S._rest_body(request)
    old, new = S._require_str(body, "old"), S._require_str(body, "new")
    try:
        result = await asyncio.to_thread(S.rename_profile, old, new)
    except S.MemoryAdminDenied as e:
        raise S._RestError(403, str(e))
    return JSONResponse(_profile_admin_result(result))


async def _rest_delete_profile(request):
    """POST /v1/profiles/delete `{name, confirm}` — permanently delete a memory. Without
    `confirm: true` it deletes nothing and reports what WOULD go (the same two-step contract the
    MCP tool has). Same gates as rename; `default` is refused; in-use is a 409."""
    from . import server as S
    from starlette.responses import JSONResponse
    S._memory_admin_gate("delete a memory")
    body = await S._rest_body(request)
    name = S._require_str(body, "name")
    confirm = body.get("confirm") is True
    try:
        result = await asyncio.to_thread(S.delete_profile, name, confirm)
    except S.MemoryAdminDenied as e:
        raise S._RestError(403, str(e))
    return JSONResponse(_profile_admin_result(result))


async def _rest_changes(request):
    """GET /v1/changes?since=<event_id> — see `changes_since`."""
    from . import server as S
    from starlette.responses import JSONResponse
    since = S._qp_int(request, "since", 0)
    return JSONResponse(await asyncio.to_thread(S.changes_since, since))


async def _rest_usage(request):
    from . import usage as _usage
    return await _usage.rest_usage(request)


async def _rest_usage_event(request):
    from . import usage_log as _ul
    return await _ul.rest_event(request)


async def _rest_usage_summary(request):
    from . import usage_log as _ul
    return await _ul.rest_summary(request)


async def _rest_usage_switch(request):
    from . import usage_log as _ul
    return await _ul.rest_switch(request)


async def _rest_sessions(request):
    """GET /v1/sessions?limit=&q= - what AI apps did in this project, newest session first (the
    person's own page; the AI app's read is manage(action="sessions"))."""
    from . import server as S, session_log as SL
    from starlette.responses import JSONResponse
    root = S._resolved().root
    limit = max(1, min(S._qp_int(request, "limit", 50), 200))
    q = (request.query_params.get("q") or "").strip()

    def work():
        return {"sessions": SL.list_sessions(root, limit, q or None),
                "matches": SL.search_entries(root, q, 30) if q else [], "log": SL.status(root)}
    return JSONResponse(await asyncio.to_thread(work))


async def _rest_session(request):
    """GET /v1/sessions/{id} - one session's entries in order, with the documents' names."""
    from . import server as S, session_log as SL
    from starlette.responses import JSONResponse
    root = S._resolved().root
    sid = request.path_params["id"]

    def work():
        one = SL.entries(root, sid)
        if one is None:
            raise S._RestError(404, "no such session in this project")
        names = S._document_names()
        one["names"] = {d: names[d] for e in one["entries"] for d, _l in e["returned"] if d in names}
        return one
    return JSONResponse(await asyncio.to_thread(work))


async def _rest_pages(request):
    """GET /v1/pages - the subject pages (vendors and contracts) of this project: kind, title, number of facts,
    documents and questions (every app's: this is the person's page)."""
    from . import server as S
    from .pages import serve as PS
    from starlette.responses import JSONResponse
    return JSONResponse(await asyncio.to_thread(PS.listing, S, None, None, True, 5000, request.query_params.get("kind") or None))


async def _rest_page(request):
    """GET /v1/pages/{id} - one subject page with every question asked about it."""
    from . import server as S
    from .pages import serve as PS
    from starlette.responses import JSONResponse
    pid = request.path_params["id"]
    got = await asyncio.to_thread(PS.one, S, pid, None, None, True)
    if got is None:
        raise S._RestError(404, "no such page in this project")
    return JSONResponse(got)


async def _rest_session_answer(request):
    """GET /v1/session-log/answer/{id} - a saved answer a session linked to, if it still stands."""
    from . import answer_cache as AC
    from starlette.responses import JSONResponse
    from . import server as S
    try:
        n = int(request.path_params["id"])
    except ValueError:
        raise S._RestError(400, "an answer id is a number")
    hit = await asyncio.to_thread(AC.peek, n)
    if hit is None:
        raise S._RestError(404, "that answer no longer stands")
    return JSONResponse(hit)


async def _rest_session_log(request):
    """GET /v1/session-log - is it on, how big is it."""
    from . import server as S, session_log as SL
    from starlette.responses import JSONResponse
    return JSONResponse(await asyncio.to_thread(SL.status, S._resolved().root))


async def _rest_session_log_switch(request):
    """POST /v1/session-log/switch {on: bool} - keep a record of what AI apps do in this project."""
    from . import server as S, session_log as SL
    from starlette.responses import JSONResponse
    if S._read_only():
        raise S._RestError(403, "read-only mode (CG_READ_ONLY=1): writes are disabled")
    S._require_write_role()
    body = await S._rest_body(request)
    if not isinstance(body.get("on"), bool):
        raise S._RestError(400, "'on' (true or false) is required")
    root = S._resolved().root
    if not root:
        raise S._RestError(409, "this project has no folder to keep a record in")
    SL.set_enabled(root, body["on"])
    return JSONResponse(await asyncio.to_thread(SL.status, root))


async def _rest_session_log_clear(request):
    """POST /v1/session-log/clear - empty this project's session log (saved answers and notes stay)."""
    from . import server as S, session_log as SL
    from starlette.responses import JSONResponse
    if S._read_only():
        raise S._RestError(403, "read-only mode (CG_READ_ONLY=1): writes are disabled")
    S._require_write_role()
    root = S._resolved().root
    out = await asyncio.to_thread(SL.clear, root)
    return JSONResponse({**out, **SL.status(root)})


async def _rest_use_profile(request):
    """Switch the ACTIVE memory (gate 4 I4). The desktop rail listed the user's memories, marked
    one active, and had no way to open any of the others: `use_profile` existed only as an MCP
    tool, so the app was permanently bound to whatever memory the sidecar started on.

    GATING. `use_profile` moves a PERSISTENT on-disk pointer that decides where every later
    unqualified write lands — for this process, the CLI, the viewer, and automatic capture. It is
    the most consequential verb on this surface, so it carries the SAME gate as its MCP twin, and
    that gate is asserted HERE rather than assumed:

      * CG_READ_ONLY=1                → 403 (the universal write control; the MCP layer expresses
                                        it by declining to REGISTER the tool at all)
      * role < writer                 → 403 (a reader token has no business here)
      * CANONGRAPH_LOCK_MEMORIES=1    → 403 (the memory-admin lock: capture may run, restructuring
                                        may not — same as create/delete/rename/extend)
      * role < admin                  → 403 (memory-admin verbs need `admin`, not merely `writer`;
                                        the MCP layer gets this from registration-time wrapping,
                                        which a REST request never passes through)

    `use_profile` ALSO self-asserts the identical conditions via `_require_memory_admin` (see
    canongraph/authz.py — a gate that exists at registration is not a gate at the call, which this
    repo has now been bitten by seven times). That is defence in depth, not redundancy: the checks
    above give a typed `_RestError` with a REST-shaped message, and the callee's `MemoryAdminDenied`
    is caught below so that if the two ever disagree the callee still wins and the answer is a 403
    rather than a scrubbed 500. `asyncio.to_thread` copies the current context, so the role
    ContextVar BearerAuthMiddleware bound for this request is what the callee reads.

    HELD TARGET. The memory being switched INTO can be held by another CanonGraph process (Kùzu is
    single-writer). `use_profile` itself never opens the graph — it resolves the profile and moves
    the pointer — so without the probe below a switch into a locked memory would "succeed", leave
    the persistent pointer on a memory this process cannot read, and hand the app a rail claiming
    memory B is active while every tab 409s. So: open the backend, and if it is held, put the
    pointer BACK and answer 409 `reason="memory_in_use"`. The switch is all-or-nothing.
    """
    from . import server as S
    from starlette.responses import JSONResponse
    if S._read_only():
        raise S._RestError(403, "read-only mode (CG_READ_ONLY=1): writes are disabled")
    S._require_write_role()
    if os.getenv("CANONGRAPH_LOCK_MEMORIES") == "1":
        raise S._RestError(403, "CANONGRAPH_LOCK_MEMORIES=1: refusing to switch the active memory")
    if not S._role_allows("admin"):
        raise S._RestError(403, "forbidden: switching the active memory requires the 'admin' role")
    body = await S._rest_body(request)
    name = S._require_str(body, "name")
    try:
        result = await asyncio.to_thread(S.use_profile, name)
    except S.MemoryAdminDenied as e:
        # The callee's own gate refused. It subclasses ValueError, so without this it would land in
        # the catch-all and the caller would be told "internal error" about a deliberate refusal.
        raise S._RestError(403, str(e))
    if "error" in result:
        # Unknown name: `use_profile` fails closed and nothing was switched (it validates the
        # target with resolve_profile BEFORE moving the pointer).
        raise S._RestError(400, result["error"])
    previous = result.get("previous")
    try:
        # The switch is not real until the memory can actually be opened. This also warms the
        # backend the app is about to hit anyway, so it costs a round trip, not a round trip extra.
        await asyncio.to_thread(S._backend)
    except S.MemoryInUse:
        # Roll the pointer back through the SAME verb, so the restore is subject to the same
        # bookkeeping the switch was (process target, cached backend, on-disk pointer) rather than
        # a hand-rolled second path that could drift from it. Then re-raise: the registered handler
        # renders 409 with `reason="memory_in_use"` and the TARGET's name, which is what the app
        # needs to say "that one is open elsewhere — you are still on the memory you were on".
        if previous and previous != name:
            try:
                await asyncio.to_thread(S.use_profile, previous)
            except Exception:                                            # pragma: no cover
                # Rolling back failed too. Logged, never swallowed into the 409: the pointer is now
                # somewhere the operator has to be able to find out about from the server log.
                S.logger.exception("use_profile: could not roll back to %r after a held target", previous)
        raise
    S.start_quiet_migration(name, delay_s=5.0)   # a memory opened for the first time since the update
    return JSONResponse(result)


async def _rest_memory_in_use_handler(request, exc: "MemoryInUse"):
    """409, not 500: the engine is fine and the memory is fine — another process simply has it
    open. The app renders this as its own pane (Retry / Read-only / Switch memory), so the body
    carries a STRUCTURAL `reason` rather than a human string the UI would have to pattern-match.

    Unlike the generic handler this deliberately does NOT scrub: there is nothing sensitive here
    beyond the profile name the caller already chose, and the whole defect was that the one message
    the user could have acted on was the one being thrown away."""
    from starlette.responses import JSONResponse
    return JSONResponse({"error": str(exc), "reason": "memory_in_use",
                         "profile": exc.profile}, status_code=409)


async def _rest_memory_busy_handler(request, exc: Exception):
    """cg29 — 409 `memory_in_use`, not a generic 500, when the memory stayed write-locked by
    another process past the busy timeout (an import or a projection in another CanonGraph
    process). The same structural reason the app already renders; `busy: true` says it passes."""
    from . import server as S
    from starlette.responses import JSONResponse
    try:
        prof = S._resolved().name
    except Exception:  # noqa: BLE001
        prof = None
    return JSONResponse({"error": "project in use by another CanonGraph process (it is writing "
                                  "to this project) — try again in a moment",
                         "reason": "memory_in_use", "busy": True, "profile": prof},
                        status_code=409)


def _is_sqlite_busy(exc: BaseException) -> bool:
    from . import server as S
    import sqlite3
    seen = 0
    while exc is not None and seen < 8:
        if isinstance(exc, S.WriteLockTimeout):
            return True
        if isinstance(exc, sqlite3.OperationalError) and (
                "database is locked" in str(exc).lower() or "database is busy" in str(exc).lower()):
            return True
        exc = exc.__cause__ or exc.__context__
        seen += 1
    return False


async def _rest_unhandled_handler(request, exc: Exception):
    # Never leak a stack trace to the caller; log it server-side and return a generic 500.
    from . import server as S
    from starlette.responses import JSONResponse
    if _is_sqlite_busy(exc):
        return await _rest_memory_busy_handler(request, exc)
    S.logger.exception("REST handler error")
    try:  # cg361: the app discards the engine's stderr, so say where it failed in engine.log
        from . import enginelog
        tmpl = getattr(request.scope.get("route"), "path", None)
        root = request.scope.get("root_path") or ""
        if tmpl and root and not tmpl.startswith(root):     # newer Starlette: relative to its mount
            tmpl = root + tmpl
        enginelog.error(tmpl or enginelog.template(request.url.path), exc)
    except Exception:  # noqa: BLE001
        pass
    if _is_disk_full(exc):
        # 2.3 error-path sweep: a full disk used to read as "internal error" — the one failure a
        # person can fix themselves, described as one they cannot.
        return JSONResponse({"error": "The disk is full, so CanonGraph could not save that. Free "
                                      "some space, then try again.", "reason": "disk_full"},
                            status_code=507)
    return JSONResponse({"error": "internal error"}, status_code=500)


def _is_disk_full(exc: BaseException) -> bool:
    import errno
    import sqlite3
    seen = 0
    while exc is not None and seen < 8:
        if isinstance(exc, OSError) and exc.errno in (errno.ENOSPC, errno.EDQUOT):
            return True
        if isinstance(exc, sqlite3.OperationalError) and "disk is full" in str(exc).lower():
            return True
        exc = exc.__cause__ or exc.__context__
        seen += 1
    return False


# ── Local-model runtime (Phase 5, part A) ─────────────────────────────────────────────────────
# Two routes, kept together and apart from everything above so the engine work landing in this
# file next does not have to read around them. The logic lives in `canongraph/llm.py` and
# `canongraph/model_status.py`; these are only the HTTP doors.

async def _rest_llm_endpoint(request):
    """`POST {url, key, model_id, model_sha256}` — the desktop shell announcing a READY llama-server;
    `DELETE` — withdrawing it. Instance-wide configuration, not a data write, so it is gated like the
    memory-admin verbs: 403 under CG_READ_ONLY, 403 below `writer`, and 403 below `admin`. The URL is
    re-validated as loopback-only inside `llm.set_endpoint` (the second lock — see that module)."""
    from . import server as S
    from starlette.responses import JSONResponse
    from . import llm
    if S._read_only():
        raise S._RestError(403, "read-only mode (CG_READ_ONLY=1): writes are disabled")
    S._require_write_role()
    if not S._role_allows("admin"):
        raise S._RestError(403, "forbidden: configuring the local model requires the 'admin' role")
    from .conductor import schedule as _schedule
    if request.method == "DELETE":
        _schedule.clear()
        out = llm.clear_endpoint()
        _broadcast_model_state()
        return JSONResponse(out)
    body = await S._rest_body(request)
    sha = body.get("model_sha256")
    if sha is not None and not isinstance(sha, str):
        raise S._RestError(400, "'model_sha256' must be a string")
    # Track C: the shell's scheduling verdict rides on the same announcement (conductor/schedule).
    role, defer = body.get("role"), body.get("defer")
    try:
        _schedule.validate(role, defer)
        state = llm.set_endpoint(S._require_str(body, "url"), S._require_str(body, "key"),
                                 S._require_str(body, "model_id"), sha)
    except ValueError as exc:
        raise S._RestError(400, str(exc))
    state = {**state, **_schedule.set_state(role, defer)}
    _broadcast_model_state()
    return JSONResponse(state)


async def _rest_models_status(request):
    """Embedder / reranker / extractor / local-LLM status for Settings → AI. Read-only, and
    loads nothing (see model_status.py)."""
    from starlette.responses import JSONResponse
    from .model_status import models_status
    return JSONResponse(await asyncio.to_thread(models_status))


def _broadcast_model_state() -> None:
    """cg29: the local model's endpoint and schedule live in this process's memory; the extract
    worker process runs the per-document model pass and must see the same (bgworker.py)."""
    from . import server as S
    if not S._process_mode():
        return
    try:
        from . import bgworker as _bgw
        for m in _bgw._state_messages():
            _bgw.broadcast(m)
    except Exception:  # noqa: BLE001
        S.logger.warning("could not forward the model state to the worker", exc_info=True)


def _gap_routes():
    from . import rest_reads as _reads
    from .conflicts import rest as _conflicts_rest
    from . import changes_rest as _changes_rest
    from .calls import rest as _calls_rest
    # 2.3: conflicts across data points (canongraph/conflicts/rest.py); cg49: what changed;
    # cg50: calls
    from . import reading as _reading
    from .briefing import rest as _briefing_rest     # cg161: the Briefing
    from .overview import rest as _overview_rest     # cg174: the Overview
    from . import rereading as _rereading                # cg297: re-reading
    from . import recallcheck as _recallcheck            # cg316: the search check
    from .calls import recheck as _call_recheck          # cg323: a document once taken for a call is checked again
    from . import projectmap as _projectmap              # cg344: the project map
    return (_reads.routes() + _conflicts_rest.routes() + _changes_rest.routes()
            + _calls_rest.routes() + _reading.routes() + _briefing_rest.routes()
            + _overview_rest.routes() + _rereading.routes() + _recallcheck.routes()
            + _call_recheck.routes()
            + _projectmap.routes())


def _subject_routes():
    from . import subject_rest
    from .observations import rest as _observations_rest
    # Graph 2.0 A4: GET /v1/observations rides with the subject routes
    return subject_rest.routes() + _observations_rest.routes()


def _import_routes():
    from . import import_queue
    return import_queue.routes()


def _run_import_item(js, item: Dict) -> Dict:
    """cg29: the ingest lane's body (canongraph/bgworker.py) — one queued file."""
    from . import server as S
    from . import import_queue
    return import_queue.run_item(S, js, item)


def _source_authority_routes():
    from .conflicts import authority as _authority
    return _authority.routes()


def _fiscal_routes():
    from .docdates import fiscal as _fiscal
    return _fiscal.routes()


def _diagnostics_routes():
    from . import diagnostics as _diag
    return _diag.routes()


def _archive_routes():
    from . import project_archive
    return project_archive.routes()


def _portable_routes():
    from . import portable as _portable
    return _portable.routes()


def _facts_routes():
    from . import facts_rest as _facts
    return _facts.routes()


def _autonomy_routes():
    from .autonomy import rest as _autonomy_rest
    return _autonomy_rest.routes()


def _graph2_routes():
    from . import graph2 as _graph2
    return _graph2.routes()


def _doc_template_routes():
    from .templates import rest as _tpl_rest
    return _tpl_rest.routes()


def build_rest_app():
    """Standalone Starlette app exposing the tool functions as JSON routes under /v1 (mounted at
    /api by build_http_app). Kept separate so it can be built and unit-tested without MCP."""
    from . import server as S
    from starlette.applications import Starlette
    from starlette.routing import Route
    from . import embed_migrate as _embed_migrate
    from .conductor import rest as _conductor_rest
    from .tabular import rest as _tables_rest
    from . import sources as _sources
    routes = [
        Route("/v1/topology", _rest_topology, methods=["GET"]),
        # Phase 4 — the living schema (see `_rest_schema*`).
        Route("/v1/schema", _rest_schema, methods=["GET"]),
        Route("/v1/schema/history", _rest_schema_history, methods=["GET"]),
        Route("/v1/schema/preview", _rest_schema_preview, methods=["POST"]),
        Route("/v1/schema/apply", _rest_schema_apply, methods=["POST"]),
        Route("/v1/schema/undo", _rest_schema_undo, methods=["POST"]),
        # CG 2.1 B1 — additive auto-specialization (canongraph/auto_schema.py).
        Route("/v1/schema/auto", _rest_schema_auto, methods=["GET", "POST"]),
        Route("/v1/schema/auto/activity", _rest_schema_auto_activity, methods=["GET"]),
        Route("/v1/schema/auto/undo", _rest_schema_auto_undo, methods=["POST"]),
        Route("/v1/schema/packs", _rest_schema_packs, methods=["GET", "POST"]),
        Route("/v1/search", _rest_search, methods=["POST"]),
        Route("/v1/query", _rest_query, methods=["POST"]),
        Route("/v1/resolve", _rest_resolve, methods=["POST"]),
        Route("/v1/benchmark", _rest_benchmark, methods=["POST"]),
        Route("/v1/entity/{id_or_name}", _rest_entity, methods=["GET"]),
        # Shipped in the SAME change as the MCP tool, per the parity rule Phase 0.5 introduced:
        # 20 MCP tools have no REST route precisely because that rule did not exist. The app
        # cannot traverse today; this is the route it will traverse through.
        Route("/v1/neighbors/{id_or_name}", _rest_neighbors, methods=["GET"]),
        Route("/v1/document/{doc_id}", _rest_document, methods=["GET"]),
        Route("/v1/prune/preview", _rest_prune_preview, methods=["POST"]),
        Route("/v1/prune/status", _rest_prune_status, methods=["GET"]),
        Route("/v1/prune", _rest_prune, methods=["POST"]),
        Route("/v1/prune/undo", _rest_prune_undo, methods=["POST"]),
        Route("/v1/prune/commit", _rest_prune_commit, methods=["POST"]),
        Route("/v1/ingest", _rest_ingest, methods=["POST"]),
        Route("/v1/ingest_document", _rest_ingest_document, methods=["POST"]),
        Route("/v1/redact", _rest_redact, methods=["POST"]),
        # Removal, on BOTH surfaces from day one (the parity rule). The app could not remove
        # anything at all before this: `redact` had a route the UI never called, and nothing
        # cascaded to the facts a document produced.
        Route("/v1/documents/{doc_id}/removal_preview", _rest_removal_preview, methods=["GET"]),
        Route("/v1/documents/{doc_id}/forget", _rest_forget_document, methods=["POST"]),
        # cg135 custom panels: read, run, remove. NO route creates one: a panel is saved by the
        # person's AI, with the person's approval, through the agent tools (panels.py).
        Route("/v1/panels", _rest_panels, methods=["GET"]),
        Route("/v1/panels/proposals", _rest_panel_proposals, methods=["GET"]),
        Route("/v1/panels/proposals/{id}/approve", _rest_panel_proposal_approve, methods=["POST"]),
        Route("/v1/panels/proposals/{id}/decline", _rest_panel_proposal_decline, methods=["POST"]),
        Route("/v1/panels/proposals/{id}/preview", _rest_panel_proposal_preview, methods=["POST"]),
        Route("/v1/panels/{name}", _rest_panel, methods=["GET"]),
        Route("/v1/panels/{name}", _rest_panel_remove, methods=["DELETE"]),
        Route("/v1/panels/{name}/run", _rest_panel_run, methods=["POST"]),
        Route("/v1/panels/{name}/remove", _rest_panel_remove, methods=["POST"]),
        Route("/v1/panels/{name}/export", _rest_panel_export, methods=["POST"]),
        Route("/v1/documents/redate", _rest_redate, methods=["POST"]),
        Route("/v1/documents/{doc_id}/date", _rest_document_date, methods=["POST"]),
        Route("/v1/documents/{doc_id}/type", _rest_document_type, methods=["POST"]),
        Route("/v1/document_types", _rest_document_types, methods=["GET"]),
        Route("/v1/families", _rest_document_families, methods=["GET", "POST"]),
        Route("/v1/proposals/clear", _rest_clear_queue, methods=["POST"]),
        Route("/v1/documents", _rest_documents, methods=["GET"]),
        Route("/v1/profiles", _rest_profiles, methods=["GET"]),
        Route("/v1/clients", _rest_clients, methods=["GET"]),
        Route("/v1/agents", _rest_agents, methods=["GET"]),
        Route("/v1/extraction_prompt", _rest_extraction_prompt, methods=["GET"]),
        Route("/v1/documents/request_extraction", _rest_request_extraction, methods=["POST"]),
        Route("/v1/documents/read_again", _rest_read_again, methods=["POST"]),
        Route("/v1/memory_status", _rest_memory_status, methods=["GET"]),
        Route("/v1/usage", _rest_usage, methods=["GET"]),
        Route("/v1/usage_event", _rest_usage_event, methods=["POST"]),
        Route("/v1/usage_summary", _rest_usage_summary, methods=["GET"]),
        Route("/v1/usage_log", _rest_usage_switch, methods=["GET", "POST"]),
        Route("/v1/sessions", _rest_sessions, methods=["GET"]),
        Route("/v1/sessions/{id}", _rest_session, methods=["GET"]),
        Route("/v1/pages", _rest_pages, methods=["GET"]),
        Route("/v1/pages/{id}", _rest_page, methods=["GET"]),
        Route("/v1/session-log", _rest_session_log, methods=["GET"]),
        Route("/v1/session-log/answer/{id}", _rest_session_answer, methods=["GET"]),
        Route("/v1/session-log/switch", _rest_session_log_switch, methods=["POST"]),
        Route("/v1/session-log/clear", _rest_session_log_clear, methods=["POST"]),
        Route("/v1/extraction/status", _rest_extraction_status, methods=["GET"]),
        # CG 2.4 — re-read every document with the current engine (canongraph/regraph.py).
        Route("/v1/graph/rebuild", S._rest_graph_rebuild, methods=["GET", "POST"]),
        Route("/v1/changes", _rest_changes, methods=["GET"]),
        Route("/v1/profiles/rename", _rest_rename_profile, methods=["POST"]),
        Route("/v1/profiles/delete", _rest_delete_profile, methods=["POST"]),
        Route("/v1/viewdata", _rest_viewdata, methods=["GET"]),
        Route("/v1/graph/edge", _rest_graph_edge, methods=["GET"]),
        Route("/v1/proposals", _rest_proposals, methods=["GET"]),
        Route("/v1/ingest_file", _rest_ingest_file, methods=["POST"]),
        Route("/v1/proposals/accept", _rest_proposal_accept, methods=["POST"]),
        Route("/v1/proposals/reject", _rest_proposal_reject, methods=["POST"]),
        Route("/v1/profiles", _rest_create_profile, methods=["POST"]),
        Route("/v1/sample", _rest_sample, methods=["GET", "POST"]),
        # The templates a new memory can be shaped from. The app offered a NAME FIELD and silently
        # handed you `personal` — which is how a logistics-diligence memory ended up carrying
        # `implementation.repo_path` and typing "Deliverables" as an implementation (D19).
        Route("/v1/templates", _rest_templates, methods=["GET"]),
        Route("/v1/use_profile", _rest_use_profile, methods=["POST"]),
        # Phase 5 (local model): see `_rest_llm_endpoint` / `_rest_models_status` above.
        Route("/v1/llm/endpoint", _rest_llm_endpoint, methods=["POST", "DELETE"]),
        Route("/v1/models/status", _rest_models_status, methods=["GET"]),
        # Re-embed the active memory with another embedder, with progress (canongraph/embed_migrate).
        Route("/v1/embeddings/migrate", _embed_migrate.rest_start, methods=["POST"]),
        Route("/v1/embeddings/migrate/status", _embed_migrate.rest_status, methods=["GET"]),
        Route("/v1/reindex/status", _reindex_rest_status, methods=["GET"]),
        # Phase 5b — the model in the box (canongraph/conductor/rest.py).
        Route("/v1/conductor/schema", _conductor_rest.rest_schema, methods=["POST"]),
        Route("/v1/conductor/adjudicate", _conductor_rest.rest_adjudicate, methods=["POST"]),
        Route("/v1/conductor/jobs", _conductor_rest.rest_jobs, methods=["GET"]),
        Route("/v1/answer", _conductor_rest.rest_answer, methods=["POST"]),
        # CG 2.1 B1 — tables that stay tables (canongraph/tabular/rest.py). All three READ.
        Route("/v1/tables", _tables_rest.rest_list, methods=["GET"]),
        Route("/v1/tables/query", _tables_rest.rest_query, methods=["POST"]),
        Route("/v1/tables/ask", _tables_rest.rest_ask, methods=["POST"]),
        # CG 3.0 (cg30/sheets): read rows / aggregate one table; a workbook's sheets. All READ.
        Route("/v1/tables/read", _tables_rest.rest_read, methods=["POST"]),
        Route("/v1/tables/aggregate", _tables_rest.rest_aggregate, methods=["POST"]),
        Route("/v1/tables/sheets", _tables_rest.rest_sheets, methods=["GET"]),
        # 2.1 — watched folders: where a document lives on this machine (canongraph/sources.py).
        *_sources.routes(),
        # CanonGraph 2.1 Track A — earned autonomy (canongraph/autonomy/rest.py): the policy
        # state, spot-check cards + answers, the activity feed and group undo.
        *_autonomy_routes(),
        # cg34 — the background curator and the graph-health report (canongraph/curator/).
        # 2.1 gaps: read routes for MCP-only verbs, the context pack, client wiring.
        *_gap_routes(),
        # 2.3 — edit one fact from the app (the dossier's Retract / Merge / Alias / Distrust /
        # Confirm), by entity id, through the same verbs the agents call (canongraph/facts_rest.py).
        *_facts_routes(),
        # 2.3 — take a memory with you: a portable .canongraph archive (export / inspect / import)
        # and a plain JSON / Markdown export of the graph (canongraph/portable.py).
        *_portable_routes(),
        *_archive_routes(),
        # 2.3 — Copy diagnostics: a redacted support bundle, built here and shown to the person
        # before anything is copied; nothing is sent anywhere (canongraph/diagnostics.py). A READ.
        *_diagnostics_routes(),
        # 2.6 — the memory's subject: confirm it once, its other names, weak links
        # (canongraph/subject_rest.py).
        *_subject_routes(),
        # cg27 — the memory's fiscal-year start (canongraph/docdates/fiscal.py). ADMIN POST.
        *_fiscal_routes(),
        *_source_authority_routes(),
        # cg29 — the engine-side import queue and pause/resume of background extraction
        # (canongraph/import_queue.py).
        *_import_routes(),
        # cg35 — the health monitor's last snapshot (light lane) and its safe fixes
        # (canongraph/health.py).
        *_health_routes(),
        # Graph 2.0 E2 — move an existing data room onto the diligence topology, reversibly
        # (canongraph/graph2.py). GET the offer / preview; POST {op: migrate|undo} (ADMIN).
        *_graph2_routes(),
        # cg70 — the templates library and the outputs built from it (canongraph/templates/rest.py).
        *_doc_template_routes(),
    ]
    # cg31: heavy reads in their own bounded lane, duplicates coalesced (canongraph/lanes.py)
    from starlette.middleware import Middleware
    from .lanes import LanesMiddleware
    # cg77: marks a write request (its actions may defer their projection) and tells the answer
    # `applying: true` when one did
    from .rereading import ActivityMiddleware
    return Starlette(routes=routes, middleware=[Middleware(S._deferred.DeferMiddleware),
                                                Middleware(LanesMiddleware), Middleware(ActivityMiddleware)],
                     exception_handlers={
        S._RestError: S._rest_error_handler,
        # Registered BEFORE the Exception catch-all matters not at all to Starlette (it walks the
        # exception's MRO and prefers the most specific handler), but MemoryInUse subclasses
        # RuntimeError, so without this entry it lands in the scrubber. That was the whole bug.
        S.MemoryInUse: _rest_memory_in_use_handler,
        # cg29: SQLite's "database is locked" past the busy timeout (another process mid-write)
        S.WriteLockTimeout: _rest_memory_busy_handler,
        Exception: _rest_unhandled_handler,
    })


def _health_routes():
    from .health import routes
    return routes()
