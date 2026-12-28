"""cg174 — REST for the Overview (the contract in desktop/app/src/lib/overview.ts).

    GET  /api/v1/overview                         -> Overview   (the saved base with the person's own
                                                     events laid over it; light pool; NEVER computes
                                                     and never calls a model)
    POST /api/v1/overview/pin           {doc_id, pinned}                    -> {doc_id, pinned}
    POST /api/v1/overview/pnl-source    {doc_id, sheet} | {doc_id: null}    -> {doc_id, sheet}
    POST /api/v1/overview/about         {doc_id, about: subject|other|null, company?}
                                        | {subject: {name, aliases?} | null}   -> {doc_id, about, company}
                                                                               | {subject}   (cg201)
    POST /api/v1/overview/dates         {action: add|edit|remove|accept|dismiss, ...}
                                                                            -> {id, key_dates, date_suggestions}
    POST /api/v1/overview/correct       {fact_id, value, note?}             -> {fact}
    POST /api/v1/overview/correct/undo  {fact_id}                           -> {fact}
    POST /api/v1/overview/wrong        {table, row_id, reason, note?, preview?}  -> {preview} | {rid, preview}  (cg318: "Wrong" on a row)
    POST /api/v1/overview/wrong/undo   {rid}                           -> {rid}
    POST /api/v1/overview/carried/undo  {}                                  -> {undone}  (cg373: take back "Set up like <project>")
    POST /api/v1/overview/layout        {ops: [...]} | {restore: true}      -> {layout}
    POST /api/v1/overview/questions     {block_id, question, shape, tab?}   -> {answer}  (state asked;
                                                     answered behind, the next GET shows it)
    POST /api/v1/overview/analyses      {kind: "ai-opportunities"}          -> {analysis} (working)
    POST /api/v1/overview/analyses/{id}/keep | /edit {points} | /drop       -> {analysis}
    POST /api/v1/overview/proposals/{id}/approve | /decline                 -> {applied}
    POST /api/v1/overview/change        {request, token}                    -> {token, state: "waiting"} at once
    GET  /api/v1/overview/change?token=                                     -> {state: waiting | done + proposal |
                                                     refused + error | cancelled}   (cg309/cg313 "Change this page":
                                                     ONE call to the project's Reading provider when every gate holds,
                                                     worked on in the background; the answer is a waiting proposal,
                                                     nothing is changed; 400 with one sentence when a gate refuses)
    POST /api/v1/overview/change/cancel {token}                             -> {cancelled}
    POST /api/v1/overview/change/agree  {version}                           -> {agreed}  (the box's own disclosure)

Notes, panels (added or re-pointed) and every tab / block change are layout ops. "I'm caught up" and
the new-since lines are the Briefing's (POST /api/v1/briefing/caught-up). Nothing here calls Claude on
the request: a question and the analysis are handed to the project's worker (`view.submit`).
"""
from __future__ import annotations

import asyncio
import re
from typing import Any, Dict, Optional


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
    return JSONResponse(await lanes.light(_read, S))


def _read(S):
    """cg373: a project whose kind became known while it was not open is handed to the carry worker here (one
    card read; `carry.apply_if_new` returns at once, never raises, and the read never waits for it)."""
    from . import carry, view
    carry.apply_if_new(S)
    for last in (False, True):
        try:
            with S._pin_thread(S._store()):       # one project from the first line to the last
                return view.read(S, screen=True)
        except S.ProjectGone:                     # switched meanwhile: read the project that is open now
            if last:
                raise


BODY_MAX = 256 * 1024          # cg180: a request body over this is refused with 413


async def _body(request, S) -> Dict[str, Any]:
    """The JSON body, refused with 413 over BODY_MAX (the declared length first, then the bytes)."""
    import json
    msg = f"The request is too large (more than {BODY_MAX // 1024} KB). Shorten the text and try again."
    try:
        declared = int(request.headers.get("content-length") or 0)
    except ValueError:
        declared = 0
    if declared > BODY_MAX:
        raise S._RestError(413, msg)
    raw = b""
    async for chunk in request.stream():
        raw += chunk
        if len(raw) > BODY_MAX:
            raise S._RestError(413, msg)
    try:
        data = json.loads(raw.decode("utf-8") or "null")
    except ValueError:
        raise S._RestError(400, "malformed JSON body")
    if not isinstance(data, dict):
        raise S._RestError(400, "request body must be a JSON object")
    return data


async def _write(request, fn):
    from starlette.responses import JSONResponse
    from .. import server as S
    _guard()
    body = await _body(request, S)
    try:
        out = await asyncio.to_thread(fn, S, body)
    except ValueError as e:
        raise S._RestError(400, str(e))
    except LookupError as e:
        raise S._RestError(404, str(e.args[0] if e.args else e))
    return JSONResponse(out)


def _find_fact(o: Any, fid: str) -> Optional[Dict[str, Any]]:
    if isinstance(o, dict):
        if o.get("id") == fid and "source" in o and "value" in o:
            return o
        for v in o.values():
            r = _find_fact(v, fid)
            if r:
                return r
    elif isinstance(o, list):
        for v in o:
            r = _find_fact(v, fid)
            if r:
                return r
    return None


def _cells(S) -> Dict[str, Dict[str, Any]]:
    from . import view
    base = view.saved(S)
    if base is None:
        raise ValueError("the overview is not built yet")
    from . import account as _AC
    return _AC.cells_with_filed(S, base)        # cg374: a correction whose row key moved is found where it is filed


def _fact_now(S, fid: str) -> Optional[Dict[str, Any]]:
    from . import build as B, view
    base = view.saved(S)
    if base is None:
        return None
    ov = B.present(S, base)
    return _find_fact({k: ov.get(k) for k in ("tiles", "financials", "locations", "customers", "headcount",
                                              "vendors", "technology", "products", "key_measures")}, fid) \
        or _find_fact((ov.get("page") or {}).get("tabs"), fid)      # cg374: a cell of a client account's page


def _pin(S, body):
    from . import personal, view
    doc_id, pinned = str(body.get("doc_id") or ""), bool(body.get("pinned"))
    personal.pin(S, doc_id, pinned)
    view.schedule(S, now=True)                  # the key documents are chosen again, behind
    view.refresh_text(S)
    return {"doc_id": doc_id, "pinned": pinned}


def _sites_exclude(S, body):
    from . import personal, sites, view
    from . import factsheet as F
    doc_id, sheet, column = body.get("doc_id"), body.get("sheet"), body.get("column")
    if not isinstance(body.get("excluded", True), bool):
        raise ValueError("excluded must be true or false")
    store = F.store_of(S)
    stored = (str(doc_id), str(sheet or ""), str(column)) in set(personal.sites_excluded(store))
    if not (stored and body.get("excluded") is False) and not sites.is_location_column(store, doc_id, sheet, column):
        raise ValueError("that is not a location column of one of the project's current tables")
    personal.sites_exclude(S, body.get("doc_id"), body.get("sheet"), body.get("column"),
                           bool(body.get("excluded", True)))
    view.schedule(S, now=True)                  # the locations are read again, behind
    return {"doc_id": str(body.get("doc_id")), "column": str(body.get("column")),
            "excluded": bool(body.get("excluded", True))}


def _measure_hide(S, body):
    """cg227: "not a key measure": leave a row of the key measures out (or bring it back). The row must be
    one of the saved page's; a row already left out may be brought back."""
    from . import personal, view
    from . import factsheet as F
    from .. import server as SRV
    rid, hidden = body.get("id"), body.get("hidden", True)
    if not isinstance(rid, str) or not rid.startswith("km:") or not isinstance(hidden, bool):
        raise ValueError("id (a key measure's id) and hidden (true or false) are needed")
    store = F.store_of(S)
    stored = personal.measures_hidden(store)
    base = view.saved(S)
    km = ((base or {}).get("sec") or {}).get("key_measures") or {}
    row = next((r for r in km.get("rows") or [] if r["id"] == rid), None)
    if row is None and not (rid in stored and hidden is False):
        if base is None:
            raise SRV._RestError(409, "The Overview is not built yet. Reload it in a moment.")
        raise ValueError("That is not one of this project's key measures.")
    docs = sorted({(f.get("source") or {}).get("doc_id") for f in (row or {}).get("cells", {}).values() if f}
                  - {None, ""}) if row else []
    personal.measure_hide(S, rid, (row or {}).get("label") or stored.get(rid, ""), docs, hidden)
    view.refresh_text(S)
    return {"id": rid, "hidden": hidden}


def _wrong(S, body):
    """cg318: "Wrong" on a row. `preview` true answers what the reason would also do and writes nothing."""
    import copy
    from . import view, wrong as WR
    from .. import server as SRV
    table, rid, reason = body.get("table"), body.get("row_id"), body.get("reason")
    note, prev = body.get("note"), body.get("preview", False)
    if not isinstance(prev, bool) or not all(isinstance(x, str) for x in (table, rid, reason)):
        raise ValueError("table, row_id and reason (text) are needed")
    if table not in WR.TABLES or reason not in WR.REASONS:
        raise ValueError("table or reason is not one of the fixed choices")
    base = view.saved(S)
    if base is None:
        raise SRV._RestError(409, "The Overview is not built yet. Reload it in a moment.")
    expect = body.get("expect")
    if expect is not None and not isinstance(expect, dict):
        raise ValueError("expect is the preview the person was shown")
    try:
        # cg319: a preview of "Something else" before its note is typed shows the same effects as with one
        new, out = WR.resolve(S, base, table, rid, reason, note if (note or not prev) else "-")
    except WR.NotOnPage:
        raise SRV._RestError(409, "That row is not on the page any more. Reload the Overview.")
    if prev:
        return {"preview": out}
    if expect is not None and WR.preview_key(expect) != WR.preview_key(out):
        # cg319: the effects are re-checked here, on the page as it is now; if they are not what the person was
        # shown, nothing is written and they look again
        raise SRV._RestError(409, "What this would remove has changed since you looked. Look at the list again, then confirm.")
    if not WR.write(S, new):
        raise SRV._RestError(409, "The project changed while this was saved. Open it again and retry.")
    if reason == "other_company":
        view.schedule(S, now=True)              # documents about that company are set aside, behind
    view.refresh_text(S)
    return {"rid": new["rid"], "preview": out}


def _wrong_undo(S, body):
    from . import view, wrong as WR
    rid = body.get("rid")
    if not isinstance(rid, str) or not rid:
        raise ValueError("rid is needed")
    was = next((r for r in WR.rules(S._store()) if r["rid"] == rid), None)
    if not WR.undo(S, rid):
        raise LookupError("no such removed row")
    if was and was["reason"] == "other_company":
        view.schedule(S, now=True)
    view.refresh_text(S)
    return {"rid": rid}


def _pnl_source(S, body):
    """The person's choice of the statement the P&L is read from (`doc_id` null: automatic)."""
    from . import personal, view
    from .. import server as SRV
    doc_id, sheet = body.get("doc_id"), body.get("sheet")
    if not isinstance(doc_id, (str, type(None))) or not isinstance(sheet, (str, type(None))):
        raise ValueError("doc_id and sheet must be text or null")
    if doc_id:                                  # cg187: only one of the project's own statements is stored
        base = view.saved(S)
        if not base or not base.get("pnl"):
            raise SRV._RestError(409, "The Overview has no P&L to choose from yet. Reload it in a moment.")
        if not any(x.get("doc_id") == doc_id and (not sheet or x.get("sheet") == sheet)
                   for x in base["pnl"].get("statements") or []):
            raise ValueError("That is not one of this project's statements.")
    personal.set_pnl_source(S, doc_id, sheet)
    view.schedule(S, now=True)                  # the P&L is read again, behind
    view.refresh_text(S)
    return {"doc_id": doc_id or None, "sheet": (sheet or None) if doc_id else None}


_BAD_NAME_CHARS = re.compile(
    "[\x00-\x1f\x7f-\x9f\u061c\u200b-\u200f\u202a-\u202e\u2060-\u2069\ufeff]")


def _plain_name(v: Any) -> None:
    """cg203: a company name holds no control or bidi characters (400 with a sentence)."""
    if isinstance(v, str) and _BAD_NAME_CHARS.search(v):
        raise ValueError("A company name cannot hold control or direction characters.")


def _about(S, body):
    """cg201: the person's word on which company the project (`subject`) or one document (`doc_id`)
    is about. A rebuild follows behind; the page says "Updating"."""
    from . import factsheet as F, personal, subject as SJ, view
    from .. import server as SRV
    if "subject" in body:
        sv = body["subject"]
        if sv is None:
            personal.set_subject(S, None)
            view.schedule(S, now=True)
            view.refresh_text(S)
            return {"subject": None}
        if not isinstance(sv, dict):
            raise ValueError("subject must be an object with a name, or null")
        _plain_name(sv.get("name"))
        for a in sv.get("aliases") or [] if isinstance(sv.get("aliases"), list) else []:
            _plain_name(a)
        name = SJ.clean_name(sv.get("name")) if isinstance(sv.get("name"), str) else ""
        if not name:
            raise ValueError("Type the company's name.")
        if len(str(sv.get("name")).strip()) > SJ.NAME_MAX:
            raise ValueError(f"A company name can be at most {SJ.NAME_MAX} characters.")
        al = sv.get("aliases") or []
        if not isinstance(al, list) or not all(isinstance(a, str) for a in al):
            raise ValueError("The other names must be a list of text.")
        if len(al) > SJ.ALIASES_MAX or any(len(a.strip()) > SJ.NAME_MAX for a in al):
            raise ValueError(f"At most {SJ.ALIASES_MAX} other names of {SJ.NAME_MAX} characters each.")
        al = [SJ.clean_name(a) for a in al if SJ.clean_name(a)]
        personal.set_subject(S, name, al)
        view.schedule(S, now=True)
        view.refresh_text(S)
        return {"subject": {"name": name, "aliases": al, "by": "you"}}
    doc_id, about, company = body.get("doc_id"), body.get("about"), body.get("company")
    if not isinstance(doc_id, str) or not doc_id:
        raise ValueError("Say which document.")
    if about not in (None, "subject", "other"):
        raise ValueError("about must be subject, other or null.")
    if company is not None and not isinstance(company, str):
        raise ValueError("company must be text.")
    _plain_name(company)
    if company and len(company.strip()) > SJ.NAME_MAX:
        raise ValueError(f"A company name can be at most {SJ.NAME_MAX} characters.")
    store = F.store_of(S)
    try:
        live = {r["doc_id"] for r in store.query("SELECT doc_id FROM document")}
    except Exception:  # noqa: BLE001
        live = set()
    if doc_id not in live:
        raise SRV._RestError(409, "That document is not in this project any more. Reload the Overview.")
    personal.set_doc_about(S, doc_id, about, company)
    view.schedule(S, now=True)                  # the key documents are chosen again, behind
    view.refresh_text(S)
    return {"doc_id": doc_id, "about": about,
            "company": (" ".join(company.split()) or None) if about == "other" and company else None}


def _dates(S, body):
    """The person's timeline: add / edit / remove a date, accept / dismiss one the documents state."""
    from . import build as B, dates as DT, view
    from .. import server as SRV
    act = body.get("action")
    act = act[5:] if isinstance(act, str) and act.startswith("date_") else act
    base = view.saved(S)
    try:
        if act == "add":
            did = DT.add(S, body.get("date"), body.get("label"), body.get("note"), body.get("source"))
        elif act == "edit":
            did = DT.edit(S, body.get("id"), {k: body[k] for k in ("date", "label", "note", "source") if k in body})
        elif act == "remove":
            did = DT.remove(S, body.get("id"))
        elif act == "accept":
            did = DT.accept(S, base, body.get("sid"), body.get("date"), body.get("label"))
        elif act == "dismiss":
            did = DT.dismiss(S, base, body.get("sid"))
        else:
            raise ValueError("action must be add, edit, remove, accept or dismiss")
    except DT.UnknownId as e:
        raise SRV._RestError(409, str(e))
    view.refresh_text(S)
    store = S._store()
    return {"id": did, "key_dates": DT.serve(store), "date_suggestions": DT.suggestions(base, store)
            if B.F.enabled(S) else []}


def _correct(S, body):
    from . import personal, view
    fid = str(body.get("fact_id") or "")
    try:
        personal.correct(S, fid, body.get("value"), body.get("note"), index=_cells(S))
    except KeyError:
        raise LookupError("no such fact on the page")
    view.refresh_text(S)
    return {"fact": _fact_now(S, fid)}


def _undo(S, body):
    from . import personal, view
    fid = str(body.get("fact_id") or "")
    try:
        personal.undo_correction(S, fid, index=_cells(S))
    except KeyError:
        raise LookupError("no such fact on the page")
    view.refresh_text(S)
    return {"fact": _fact_now(S, fid)}


def _layout(S, body):
    from . import build as B, layout as L, personal, view
    if body.get("restore") or ("layout" in body and body["layout"] is None and "ops" not in body):
        personal.restore_default(S)
    else:
        ops = body.get("ops")
        if not isinstance(ops, list) or not all(isinstance(o, dict) for o in ops):
            raise ValueError("ops must be a list of objects")
        L.check_caps(ops[:L.OPS_MAX])
        if ops:
            from . import workspace as W
            # cg324: a written section's or a diagram's citations are documents of this project and each quote is in
            # its document (checked here, with the project); the stored form keeps the place, never the words
            def mine(o):                  # the person's own route: whatever `by` a client sends, the author is the person
                if o.get("op") not in ("block_add", "block_edit"):
                    return o
                o = {**o, "by": "you"}
                return {**o, "block": {**o["block"], "by": "you"}} if isinstance(o.get("block"), dict) else o
            personal.add_op(S, *[W.seal_op(S, mine(o)) for o in ops[:L.OPS_MAX]])
    ov = view.read(S)
    return {"layout": ov.get("layout")}


def _question(S, body):
    from . import ask as AK, build as B, factsheet as F, layout as L, personal, view
    if isinstance(body.get("question"), str) and len(body["question"]) > AK.QUESTION_MAX:
        raise ValueError(f"A question can be at most {AK.QUESTION_MAX} characters; this one has "
                         f"{len(body['question']):,}. Shorten it.")
    q = AK.clean_question(body.get("question"))
    shape = body.get("shape") or "value"
    if shape not in AK.SHAPES:
        raise ValueError(f"shape must be one of {AK.SHAPES}")
    bid = str(body.get("block_id") or "")[:80]
    if not bid or bid.startswith(L.APP_BLOCK_PREFIX):
        raise ValueError("a question needs its own block id")
    have = {b["id"]: b for b in B._question_blocks(personal.layout_events(S._store()))}
    if bid not in have:
        personal.add_op(S, {"op": "block_add", "tab": str(body.get("tab") or "glance"),
                            "block": {"id": bid, "kind": "question", "question": q, "shape": shape}})
    elif have[bid].get("question") != q or have[bid].get("shape") != shape:
        personal.add_op(S, {"op": "block_edit", "block": bid, "question": q, "shape": shape})
    st = view._sched(S._store())
    st.asking.add(bid)

    def job():
        try:
            AK.ask(S, q, shape, block_id=bid)
        finally:
            st.asking.discard(bid)
            view.refresh_text(S)

    if not F.enabled(S):
        st.asking.discard(bid)
        return {"answer": {"block_id": bid, "question": q, "shape": shape, "state": "needs_reading"}}
    if not view.submit(S, "ask:" + bid, job):
        pass                                    # the same block is already waiting: one run answers it
    return {"answer": {"block_id": bid, "question": q, "shape": shape, "state": "asked"}}


def _analyse(S, body):
    from . import factsheet as F, opportunities as OP, view
    if (body.get("kind") or "ai-opportunities") != "ai-opportunities":
        raise ValueError("kind must be ai-opportunities")
    if not F.enabled(S):
        raise ValueError("AI opportunities and risks need Reading switched on for this project")
    st = view._sched(S._store())
    if st.analysing:
        return {"analysis": {"id": "ai-opportunities", "state": "working"}}
    st.analysing = True

    def job():
        try:
            OP.opportunities(S)
        finally:
            st.analysing = False

    if not view.submit(S, "analyse", job):
        st.analysing = False
    return {"analysis": {"id": "ai-opportunities", "kind": "ai-opportunities", "state": "working",
                         "points": []}}


def _analysis_now(S):
    from . import view
    ov = view.read(S)
    return next(iter(ov.get("analyses") or []), None)


def _analysis_act(act):
    def fn(S, body):
        from . import opportunities as OP
        from .. import server as SRV
        now = _analysis_now(S)
        if now is None or str(body.get("_id") or "") != now["id"]:
            # cg180: a page holding an older draft acts on nothing newer than the one it names
            raise SRV._RestError(409, "That analysis is no longer the current one. Reload the "
                                      "Overview to see the one that is.")
        if act == "keep":
            OP.keep(S)
        elif act == "drop":
            OP.discard(S)
        elif act == "edit":
            pts = body.get("points")
            if not isinstance(pts, list):
                raise ValueError("points must be a list")
            OP.edit(S, [{"id": p.get("id"), "kind": p.get("kind"), "title": p.get("title"),
                         "why": p.get("text"), "fact_ids": p.get("rests_on") or []}
                        for p in pts if isinstance(p, dict)], lines=_fact_docs(S))
        return {"analysis": _analysis_now(S)}
    return fn


def _fact_docs(S) -> Dict[str, Dict[str, Any]]:
    from . import view
    base = view.saved(S) or {}
    return {i: {"doc_id": d} for i, d in (base.get("fact_docs") or {}).items()}


def _proposal(approve: bool):
    def fn(S, body):
        from . import agent, personal, view
        from .. import server as SRV
        try:
            if not personal.answer_proposal(S, str(body.get("_id") or ""), approve):
                raise LookupError("no such proposal waiting")
        except agent.Gone as e:          # cg199: its target has gone; it can only be dismissed
            raise SRV._RestError(409, str(e))
        view.refresh_text(S)
        return {"applied": approve}
    return fn


async def rest_change(request):
    """cg309/cg313: "Change this page", step one. The request is the one place on the Overview that sends text
    to a model (`request.py` says exactly what). It answers AT ONCE: a refusal in one sentence (400), or a token
    (`{token, state: "waiting"}`) while the engine works in the background; `GET .../change?token=` reports the
    answer. The app's request layer gives up at 60 seconds and the model may take longer, so no request waits."""
    from starlette.responses import JSONResponse
    from .. import server as S
    from . import request as RQ
    _guard()
    body = await _body(request, S)
    try:
        out = RQ.start(S, body.get("request"), body.get("token"))
    except RQ.Refused as e:
        raise S._RestError(400, str(e))
    return JSONResponse(out)


async def rest_change_poll(request):
    """cg313: step two. {token, state: waiting | done (+ proposal) | refused (+ error) | cancelled}; 404 for a token
    this project does not know."""
    from starlette.responses import JSONResponse
    from .. import server as S
    from . import request as RQ
    try:
        out = RQ.poll(S, request.query_params.get("token"))
    except LookupError as e:
        raise S._RestError(404, str(e.args[0] if e.args else e))
    return JSONResponse(out)


async def rest_change_agree(request):
    """cg313: the person chose Continue under the box's own disclosure (the version they were shown)."""
    from starlette.responses import JSONResponse
    from .. import server as S
    from . import request as RQ
    _guard()
    body = await _body(request, S)
    try:
        out = RQ.agree(S, body.get("version") if isinstance(body, dict) else None)
    except RQ.Refused as e:
        raise S._RestError(400, str(e))
    from . import view
    view.refresh_text(S)
    return JSONResponse({"agreed": True, "agreement": {"version": out.get("version"),
                                                       "needs_agreement": bool(out.get("needs_agreement"))}})


async def rest_change_cancel(request):
    """cg309: Cancel on the "Change this page" box: the waiting request will change nothing."""
    from starlette.responses import JSONResponse
    from .. import server as S
    from . import request as RQ
    _guard()
    body = await _body(request, S)
    return JSONResponse({"cancelled": RQ.cancel(S, body.get("token") if isinstance(body, dict) else None)})


def _path_id(request) -> str:
    return str(request.path_params.get("id") or "")


async def _write_id(request, fn):
    from starlette.responses import JSONResponse
    from .. import server as S
    _guard()
    body = await _body(request, S)
    body = dict(body or {})
    body["_id"] = _path_id(request)
    try:
        out = await asyncio.to_thread(fn, S, body)
    except ValueError as e:
        raise S._RestError(400, str(e))
    except LookupError as e:
        raise S._RestError(404, str(e.args[0] if e.args else e))
    return JSONResponse(out)


async def rest_pnl_source(request):
    return await _write(request, _pnl_source)


async def rest_about(request):
    return await _write(request, _about)


async def rest_pin(request):
    return await _write(request, _pin)


async def rest_measure_hide(request):
    return await _write(request, _measure_hide)


def _carried_undo(S, body):
    """cg373: take back "Set up like your last project of this kind": exactly what it carried; what the person set since stays."""
    from . import carry
    return carry.undo(S)


async def rest_carried_undo(request):
    return await _write(request, _carried_undo)


async def rest_wrong(request):
    return await _write(request, _wrong)


async def rest_wrong_undo(request):
    return await _write(request, _wrong_undo)


async def rest_sites_exclude(request):
    return await _write(request, _sites_exclude)


async def rest_dates(request):
    return await _write(request, _dates)


async def rest_correct(request):
    return await _write(request, _correct)


async def rest_correct_undo(request):
    return await _write(request, _undo)


async def rest_layout(request):
    return await _write(request, _layout)


async def rest_questions(request):
    return await _write(request, _question)


async def rest_analyses(request):
    return await _write(request, _analyse)


async def rest_analysis_keep(request):
    return await _write_id(request, _analysis_act("keep"))


async def rest_analysis_edit(request):
    return await _write_id(request, _analysis_act("edit"))


async def rest_analysis_drop(request):
    return await _write_id(request, _analysis_act("drop"))


async def rest_proposal_approve(request):
    return await _write_id(request, _proposal(True))


async def rest_proposal_decline(request):
    return await _write_id(request, _proposal(False))


def _direct_undo(S, body):
    """cg328: take back what an AI app added without asking (what the person has not edited since)."""
    from . import direct, view
    out = direct.undo(S, str(body.get("_id") or ""))
    view.refresh_text(S)
    return {"undone": True, **out}


def _direct_set(S, body):
    """cg328: the person's switch: {all?: ask|checked, project?: ask|checked|null, daily?: n, switch?: session|always|never}."""
    from . import direct
    kw: Dict[str, Any] = {}
    if "all" in body:
        kw["all"] = body["all"]
    if "project" in body:
        kw["project"] = body["project"]
    if "daily" in body:
        kw["daily"] = body["daily"]
    if "switch" in body:
        kw["switch"] = body["switch"]
    return direct.save_settings(S, **kw)


async def rest_direct_get(request):
    from starlette.responses import JSONResponse
    from .. import server as S
    from . import direct
    return JSONResponse(await asyncio.to_thread(direct.settings, S))


async def rest_direct_set(request):
    return await _write(request, _direct_set)


async def rest_direct_undo(request):
    return await _write_id(request, _direct_undo)


def routes():
    from starlette.routing import Route
    return [Route("/v1/overview", rest_get, methods=["GET"]),
            Route("/v1/overview/pin", rest_pin, methods=["POST"]),
            Route("/v1/overview/sites/exclude", rest_sites_exclude, methods=["POST"]),
            Route("/v1/overview/measures/hide", rest_measure_hide, methods=["POST"]),
            Route("/v1/overview/carried/undo", rest_carried_undo, methods=["POST"]),
            Route("/v1/overview/wrong", rest_wrong, methods=["POST"]),
            Route("/v1/overview/wrong/undo", rest_wrong_undo, methods=["POST"]),
            Route("/v1/overview/pnl-source", rest_pnl_source, methods=["POST"]),
            Route("/v1/overview/about", rest_about, methods=["POST"]),
            Route("/v1/overview/dates", rest_dates, methods=["POST"]),
            Route("/v1/overview/correct", rest_correct, methods=["POST"]),
            Route("/v1/overview/correct/undo", rest_correct_undo, methods=["POST"]),
            Route("/v1/overview/layout", rest_layout, methods=["POST"]),
            Route("/v1/overview/questions", rest_questions, methods=["POST"]),
            Route("/v1/overview/analyses", rest_analyses, methods=["POST"]),
            Route("/v1/overview/analyses/{id}/keep", rest_analysis_keep, methods=["POST"]),
            Route("/v1/overview/analyses/{id}/edit", rest_analysis_edit, methods=["POST"]),
            Route("/v1/overview/analyses/{id}/drop", rest_analysis_drop, methods=["POST"]),
            Route("/v1/overview/change", rest_change, methods=["POST"]),
            Route("/v1/overview/change", rest_change_poll, methods=["GET"]),
            Route("/v1/overview/change/cancel", rest_change_cancel, methods=["POST"]),
            Route("/v1/overview/change/agree", rest_change_agree, methods=["POST"]),
            Route("/v1/overview/proposals/{id}/approve", rest_proposal_approve, methods=["POST"]),
            Route("/v1/overview/proposals/{id}/decline", rest_proposal_decline, methods=["POST"]),
            Route("/v1/overview/direct", rest_direct_get, methods=["GET"]),
            Route("/v1/overview/direct", rest_direct_set, methods=["POST"]),
            Route("/v1/overview/direct/{id}/undo", rest_direct_undo, methods=["POST"])]
