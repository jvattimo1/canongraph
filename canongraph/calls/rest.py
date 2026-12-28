"""REST for calls (cg50) — reads.

    GET /api/v1/calls?query=&limit=            the calls of the memory, newest first
    GET /api/v1/calls/get?id=&range=&max_turns=   one call: its row and turns (a stretch with `range`)
    GET /api/v1/calls/digest?id=               the call's figures, decisions, action items and
                                               where it differs from documents (heavy lane)

`id` is the call's document id (it may contain slashes, hence a query parameter).

calls2b — live recording and summaries:
    GET|POST /api/v1/calls/recording/settings   recording on/off, consent, name, live transcript, calendar,
                                                Claude summaries (opt-in), per-memory instructions
    POST /api/v1/calls/recording/live      {session}            the near-live transcript
    POST /api/v1/calls/recording/finish    {session, ...}       transcribe a stopped recording
    GET  /api/v1/calls/recording/pending                        stopped, never transcribed
    POST /api/v1/calls/recording/discard   {session}
    GET|POST /api/v1/calls/summary         ?id= / {id, layout, engine}

cg154 — calls recorded into no project, sorted afterwards (calls/sorting.py):
    GET  /api/v1/calls/jobs                                    every transcription job, with
                                                               unsorted / filed / suggestions
    POST /api/v1/calls/jobs/{id}/file      {projects: [...]}   import into each named project
    POST /api/v1/calls/jobs/{id}/unfile    {project}           remove it from one project
    POST /api/v1/calls/jobs/{id}/suggest                       work the suggestion out again
    POST /api/v1/calls/jobs/{id}/discard                       delete a call waiting to be sorted
cg208 — a document that is not a call:
    POST /api/v1/calls/not-a-call        {id}   remove the call record, keep the file as a document
    POST /api/v1/calls/not-a-call/undo   {id}   put the call back (this session)
cg378 - a recording that came with documents is a document; the person may switch it:
    POST /api/v1/calls/treat-as-call      {id, project?}   read it as a call (appears in Calls)
    POST /api/v1/calls/treat-as-document  {id, project?}   and back
cg291 - a file refused as an agenda that the person says is a call:
    POST /api/v1/calls/import-anyway     {path, id?, project?}   read it as a call, "imported at your word"
cg211 - one running list:
    GET  /api/v1/calls/all?project=&filed=&query=&since=&until=&limit=&offset=   every call, 50 a page
    POST /api/v1/calls/file     {ids, project}      file unfiled calls, a result per id
    POST /api/v1/calls/unfile   {id, project}       take a call out of a project
    POST /api/v1/calls/title    {id, title, project?}   the person's own title for a call
    POST /api/v1/calls/summary/tick  {id, item, done, project?}   the person's tick on an action item
    `project=` on get / digest / summary reads a call of another project; an id "@<job>" is a call in no project.
    `unsorted: true` on /calls/transcribe and /calls/recording/finish queues a call with no project.
"""
from __future__ import annotations

import asyncio
import re


def _project_arg(S, name):
    """cg211: the project a call is read from when it is not the open one (None = the open one)."""
    if not name:
        return None
    from . import sorting
    from . import calllist
    visible, _ = calllist.visible_projects()
    if name not in sorting._project_names() or name not in visible:
        raise S._RestError(404, f"The project this call is filed in (\u201c{name}\u201d) is not available any more: "
                                "it may have been renamed, archived or deleted. Reload the Calls list.")
    return name


def _acting_project(S, name):
    """cg281: the project a WRITE on a call acts in (None = the open one). Checked as the reads are
    (it exists, this caller may see it), and a project that is being deleted, renamed or archived
    takes no change: one plain sentence, nothing is started."""
    proj = _project_arg(S, name)
    _not_going_away(S, proj)
    return proj


def _not_going_away(S, proj):
    if _is_other(S, proj):
        try:
            from .. import bgworker
            from ..profile import resolve_read_profile
            dd = resolve_read_profile(proj).data_dir
            going = bool(dd) and bgworker.is_going_away(dd)
        except Exception:  # noqa: BLE001 - not answerable: the action's own error says so
            going = False
        if going:
            raise S._RestError(409, f"The project \u201c{proj}\u201d is being deleted, renamed or archived, so this call "
                                    "cannot be changed now. Try again when that has finished.")


def _no_call(S, out, proj):
    """cg281: a call that is not there reads as one sentence, never the engine's raw "no call '<name>'"."""
    if out.get("code") == "not_found":
        from . import notcall
        out = dict(out, error=notcall.MISSING.format(where=notcall._where(S, proj)))
    return out


def _is_other(S, proj):
    """cg221: is `proj` a project other than the open one (its calls are read without opening it)?"""
    return bool(proj) and proj != S._active_name()


async def rest_calls(request):
    from starlette.responses import JSONResponse
    from .. import server as S
    from . import service
    q = request.query_params
    limit = max(1, min(S._qp_int(request, "limit", 100), 500))
    query = q.get("query") or None
    from .. import lanes, lastgood
    # cg156: a light route - its own threads, a keyed read of the call documents only, and the last
    # answer while a refresh runs (desktop); a call this process filed shows at once (own_exact)
    return JSONResponse(await lanes.light(
        lastgood.route, S, "calls", (query, limit), lambda: service.list_calls(S, query, limit),
        own_exact=True))


async def rest_call(request):
    from starlette.responses import JSONResponse
    from .. import server as S
    from . import service
    q = request.query_params
    cid = q.get("id") or ""
    if not cid:
        raise S._RestError(400, "id is required")
    proj = _project_arg(S, q.get("project"))
    mt = max(1, min(S._qp_int(request, "max_turns", 200), 2000))

    def run():
        if _is_other(S, proj):                    # cg221: read the other project's files, open nothing
            from . import calllist, sorting
            if cid.startswith("@"):
                raise S._RestError(404, "no such call")
            try:
                return calllist.read_project_call(S, proj, cid, q.get("range") or None, mt)
            except sorting.SortError as e:
                return {"error": str(e), "code": "not_found"}
        out = service.get_call(S, cid, q.get("range") or None, mt, False)
        if isinstance(out.get("audio"), dict):   # the voices, with the names suggested for them
            info = service.list_speakers(S, cid)
            if not info.get("error"):
                out["voices"] = info.get("speakers") or []
        out["project"] = proj or out.get("project")
        return out
    try:
        out = await asyncio.to_thread(run)
    except ValueError as e:
        raise S._RestError(400, str(e))
    if out.get("code") in ("not_found", "not_a_call"):
        raise S._RestError(404, _no_call(S, out, proj)["error"])
    return JSONResponse(out)


async def rest_digest(request):
    from starlette.responses import JSONResponse
    from .. import server as S
    from . import digest as D, service
    cid = request.query_params.get("id") or ""
    if not cid:
        raise S._RestError(400, "id is required")

    proj = _project_arg(S, request.query_params.get("project"))
    if cid.startswith("@"):
        raise S._RestError(404, "a call in no project has no digest against documents")

    def run():
        if _is_other(S, proj):                       # cg221: read it, open nothing
            from . import calllist, sorting
            try:
                return calllist.digest_project_call(S, proj, cid)
            except sorting.SortError as e:
                return {"error": str(e), "code": "not_found"}
        out = service.get_call(S, cid, None, 1, False, person=True)
        if out.get("error"):
            return out
        doc = S._store().get_document(cid)
        return D.call_digest(S, cid, doc.get("text") or "", out)
    out = await asyncio.to_thread(run)
    if out.get("code") in ("not_found", "not_a_call"):
        raise S._RestError(404, _no_call(S, out, proj)["error"])
    return JSONResponse(out)


# ── transcription of recordings (cg52) ──────────────────────────────────────────────────────

_DL = {"state": "idle", "progress": 0.0, "stage": "", "error": None, "code": None}
_DL_THREAD = None
_DL_CANCEL = None


def _write_guard(S):
    if S._read_only():
        raise S._RestError(403, "read-only mode (CG_READ_ONLY=1): writes are disabled")
    S._require_write_role()


def _status():
    from . import jobs, sttmodels as M
    out = M.status()
    out["download"] = dict(_DL)
    out["jobs"] = jobs.jobs()
    out["audio_formats"] = sorted(__import__("canongraph.calls.audio", fromlist=["x"]).AUDIO_EXTS)
    return out


def _start_download():
    """Fetch the models on a background thread; progress is read back through the status route."""
    import threading
    from . import sttmodels as M
    global _DL_THREAD, _DL_CANCEL
    if _DL_THREAD is not None and _DL_THREAD.is_alive():
        return
    _DL_CANCEL = threading.Event()
    _DL.update(state="downloading", progress=0.0, stage="Starting", error=None, code=None)

    def prog(f, s):
        _DL.update(progress=round(f, 3), stage=s)

    def run():
        try:
            M.download(prog, _DL_CANCEL)
            _DL.update(state="idle", progress=1.0, stage="Ready")
        except M.Cancelled:
            _DL.update(state="idle", progress=0.0, stage="Cancelled")
        except M.ModelError as e:
            _DL.update(state="failed", error=str(e), code=e.code)
        except Exception as e:  # noqa: BLE001
            _DL.update(state="failed", error=f"{type(e).__name__}: {e}"[:300], code="download_failed")

    _DL_THREAD = threading.Thread(target=run, name="cg-stt-download", daemon=True)
    _DL_THREAD.start()


async def rest_transcription(request):
    """GET: models, settings, the download and the queue. POST {enabled?, keep_audio?, cancel_download?}."""
    from starlette.responses import JSONResponse
    from .. import server as S
    from . import sttmodels as M
    if request.method == "GET":
        from .. import lanes
        return JSONResponse(await lanes.light(_status))
    _write_guard(S)
    body = await S._rest_body(request)

    def run():
        changes = {k: body[k] for k in ("enabled", "keep_audio") if isinstance(body.get(k), bool)}
        if changes:
            M.save_settings(**changes)
        if body.get("cancel_download") and _DL_CANCEL is not None:
            _DL_CANCEL.set()
        if changes.get("enabled") and not M.is_installed():
            _start_download()
        return _status()
    return JSONResponse(await asyncio.to_thread(run))


async def rest_transcription_remove(request):
    """POST: delete the downloaded models and turn transcription off."""
    from starlette.responses import JSONResponse
    from .. import server as S
    from . import sttmodels as M
    _write_guard(S)

    def run():
        M.save_settings(enabled=False)
        M.remove()
        return _status()
    return JSONResponse(await asyncio.to_thread(run))


async def rest_transcribe(request):
    """POST {paths: [...], keep_audio?, unsorted?}: queue recordings for transcription (`unsorted`:
    into no project, to be filed afterwards)."""
    from starlette.responses import JSONResponse
    from .. import server as S
    from . import jobs
    _write_guard(S)
    body = await S._rest_body(request)
    paths = body.get("paths")
    if not isinstance(paths, list) or not paths or not all(isinstance(p, str) and p for p in paths):
        raise S._RestError(400, "'paths' must be a non-empty list of file paths")
    if len(paths) > 200:
        raise S._RestError(400, "at most 200 recordings per request")
    keep = body.get("keep_audio") if isinstance(body.get("keep_audio"), bool) else None
    unsorted = body.get("unsorted") is True

    def run():
        queued, refused = [], []
        for p in paths:
            try:
                S._confine_ingest_path(p)
                queued.append(jobs.submit(S, p, keep, unsorted=unsorted))
            except (S.IngestPathRefused, ValueError) as e:
                refused.append({"path": p, "reason": str(e)})
        return {"queued": queued, "refused": refused}
    return JSONResponse(await asyncio.to_thread(run))


async def rest_transcribe_job(request):
    """POST {id, action: cancel|retry}  or  {action: clear}."""
    from starlette.responses import JSONResponse
    from .. import server as S
    from . import jobs
    _write_guard(S)
    body = await S._rest_body(request)
    action = body.get("action")

    def run():
        if action == "clear":
            return {"cleared": jobs.clear_finished()}
        jid = body.get("id")
        if not isinstance(jid, str) or not jid:
            raise S._RestError(400, "'id' is required")
        if action == "cancel":
            return {"cancelled": jobs.cancel(jid), "job": jobs.get(jid)}
        if action == "retry":
            j = jobs.retry(S, jid)
            if j is None:
                raise S._RestError(409, "only a failed or cancelled recording with its copy still "
                                        "in the queue can be retried")
            return {"job": j}
        raise S._RestError(400, "'action' must be cancel, retry or clear")
    return JSONResponse(await asyncio.to_thread(run))


async def rest_speakers(request):
    """GET ?id=: the speakers of a call made from a recording. POST {id, label, name}: name one."""
    from starlette.responses import JSONResponse
    from .. import server as S
    from . import service
    if request.method == "GET":
        cid = request.query_params.get("id") or ""
        if not cid:
            raise S._RestError(400, "id is required")
        proj = _acting_project(S, request.query_params.get("project"))     # cg281: the call's own project

        def read():
            with S._bind_profile(proj):
                return service.list_speakers(S, cid)
        out = await asyncio.to_thread(read)
    else:
        _write_guard(S)
        body = await S._rest_body(request)
        if not isinstance(body.get("id"), str) or not isinstance(body.get("label"), str):
            raise S._RestError(400, "'id' and 'label' are required")
        nm = body.get("name")
        if nm is not None and not isinstance(nm, str):
            raise S._RestError(400, "'name' must be text (empty to undo)")
        proj = _acting_project(S, body.get("project") if isinstance(body.get("project"), str) else None)

        def write():
            with S._bind_profile(proj):
                return service.rename_speaker(S, body["id"], body["label"], nm)
        out = await asyncio.to_thread(write)
    code = out.get("code")
    if code in ("not_found", "not_a_call"):
        raise S._RestError(404, _no_call(S, out, proj)["error"])
    if code in ("not_audio", "no_such_speaker", "bad_name"):
        raise S._RestError(400, out["error"])
    if code:
        raise S._RestError(500, out["error"])
    return JSONResponse(out)


async def rest_voices(request):
    """GET: the people whose voices are remembered (names and counts, never the fingerprints).
    POST {forget: "<name>"} or {forget_all: true}: forget them."""
    from starlette.responses import JSONResponse
    from .. import server as S
    from . import voices
    if request.method == "GET":
        return JSONResponse({"people": await asyncio.to_thread(voices.people, S)})
    _write_guard(S)
    body = await S._rest_body(request)
    if body.get("forget_all"):
        n = await asyncio.to_thread(voices.forget_all, S)
    elif isinstance(body.get("forget"), str) and body["forget"].strip():
        n = await asyncio.to_thread(voices.forget_person, S, body["forget"])
    else:
        raise S._RestError(400, "'forget' (a name) or 'forget_all' is required")
    return JSONResponse({"forgotten": n, "people": await asyncio.to_thread(voices.people, S)})


# ── live recording (calls2b) ────────────────────────────────────────────────────────────────

def _rec_error(S, e):
    status = {"bad_session": 400, "no_session": 404, "still_recording": 409, "transcription_off": 409,
              "bad_setting": 400}.get(getattr(e, "code", ""), 400)
    raise S._RestError(status, str(e))


def _rec_settings_view(S):
    from . import recording, summary, sttmodels as M
    out = recording.settings()
    for legacy in ("summary_engine", "unfiled_summaries"):      # cg279: before the one choice; read only by the migration
        out.pop(legacy, None)
    out["transcription"] = {"enabled": M.settings()["enabled"], "installed": M.is_installed()}
    out["claude"] = summary.claude_available(display=True)   # cg159: never a child per poll
    try:
        out["memory"] = summary.memory_settings(S)
    except Exception:  # noqa: BLE001
        out["memory"] = {"instructions": "", "layout": "auto", "no_model": False}
    from .. import consent
    from .. import providers
    out["memory_no_model"] = summary.no_model_by_memory()
    out["providers"] = providers.roster()
    out["command_set"] = bool(providers.command_argv())
    # cg279: the ONE choice of who writes summaries, the providers' disclosures and which are agreed to
    w = summary.writer_state(S)
    agreed = summary.agreed_providers()
    out["writer"] = dict(w, agreed=sorted(agreed), builtin_label=summary.BUILTIN_LABEL)
    out["disclosures"] = {p: {"text": consent.disclosure_text_for("call_summary_app", p),
                              "version": consent.disclosure_version("call_summary_app", p),
                              "receiver": providers.get(p).receiver,
                              "needs_agreement": providers.get(p).off_mac and p not in agreed,
                              # cg312: agreed to an older wording: the new one is shown once (Continue)
                              "needs_new_version": bool(providers.get(p).off_mac and p in agreed
                                                        and consent.agreed_version_mac("call_summary_app", p)
                                                        != consent.disclosure_version("call_summary_app", p))}
                          for p in providers.IDS}
    last = consent.last_sent(S, "call_summary")
    out["sent"] = last
    out["sent_line"] = consent.summary_line("call_summary", last)
    out["unfiled"] = {"no_model": summary.unfiled_no_model(), "daily_limit": summary.DAILY_LIMIT,
                      "sent_line": consent.summary_line("call_summary_unfiled", consent.last_sent_mac("call_summary_unfiled")).replace(
                          "from this project", "for calls you have not filed")}
    out["layouts"] = [{"key": k, "label": v["label"]} for k, v in summary.LAYOUTS.items()]
    return out


async def rest_recording_settings(request):
    """GET: recording settings (+ the memory's summary settings, who writes summaries and what each
    provider's disclosure says). POST: change them ({enabled, consent_ack, user_name, live_transcript,
    shortcut, calendar, keep_audio, summary_model, summary_budget_usd, instructions, layout,
    summary_writer, memory_no_model, unfiled_no_model, agreed}). `summary_writer` ("rules" or a
    provider id) is the ONE choice of who writes summaries for the whole app, and `agreed` the version
    of the provider's disclosure the person was shown; `memory_no_model` is this project's "no model
    for this project"."""
    from starlette.responses import JSONResponse
    from .. import server as S
    from . import recording, summary
    if request.method == "GET":
        from .. import lanes
        return JSONResponse(await lanes.light(_rec_settings_view, S))
    _write_guard(S)
    body = await S._rest_body(request)

    def run():
        mem = {k: body.pop(k) for k in ("instructions", "layout") if k in body}
        if "memory_no_model" in body:            # this project's own "no model for this project"
            mem["no_model"] = body.pop("memory_no_model")
            if not isinstance(mem["no_model"], bool):
                raise S._RestError(400, "memory_no_model must be true or false")
        agreed = body.pop("agreed", None)
        agreed = agreed if isinstance(agreed, str) else None
        writer = body.pop("summary_writer", "unset")
        unf = body.pop("unfiled_no_model", None)
        if unf is not None and not isinstance(unf, bool):
            raise S._RestError(400, "unfiled_no_model must be true or false")
        for old in ("summary_engine", "unfiled_summaries", "memory_summary_engine"):
            if old in body:
                raise S._RestError(400, f"{old} is replaced by summary_writer (one choice of who writes summaries)")
        if body.pop("consent_ack", None) is True:
            body["consent_ack_at"] = int(__import__("time").time())
        try:
            if body:
                recording.save_settings(**body)
            if writer != "unset":
                summary.set_writer(writer, via="app", agreed=agreed)
            if unf is not None:
                summary.set_unfiled_no_model(unf)
            if mem:
                summary.save_memory_settings(S, mem.get("instructions"), mem.get("layout"),
                                             no_model=mem.get("no_model"), via="app")
        except recording.RecordingError as e:
            _rec_error(S, e)
        except ValueError as e:
            raise S._RestError(400, str(e))
        return _rec_settings_view(S)
    return JSONResponse(await asyncio.to_thread(run))


def _sid(S, body):
    sid = body.get("session")
    if not isinstance(sid, str) or not sid:
        raise S._RestError(400, "'session' is required")
    return sid


async def rest_recording_live(request):
    """POST {session}: the near-live transcript of a call being recorded (starts the worker)."""
    from starlette.responses import JSONResponse
    from .. import server as S
    from . import recording
    _write_guard(S)                    # it starts a worker that writes the live transcript
    body = await S._rest_body(request)
    sid = _sid(S, body)

    def run():
        try:
            return recording.live_sync(sid)
        except recording.RecordingError as e:
            _rec_error(S, e)
    return JSONResponse(await asyncio.to_thread(run))


async def rest_recording_finish(request):
    """POST {session, title?, memory?, layout?, keep_audio?, unsorted?}: transcribe a stopped
    recording into its memory (a job in the transcription queue); `unsorted: true` = into no project."""
    from starlette.responses import JSONResponse
    from .. import server as S
    from . import recording
    _write_guard(S)
    body = await S._rest_body(request)
    sid = _sid(S, body)
    keep = body.get("keep_audio") if isinstance(body.get("keep_audio"), bool) else None

    def run():
        try:
            return recording.finish(S, sid, body.get("title"), body.get("memory"),
                                    body.get("layout"), keep,
                                    True if body.get("unsorted") is True else None)
        except recording.RecordingError as e:
            _rec_error(S, e)
        except ValueError as e:
            raise S._RestError(409, str(e))
    return JSONResponse(await asyncio.to_thread(run))


async def rest_recording_pending(request):
    from starlette.responses import JSONResponse
    from . import recording
    return JSONResponse({"sessions": await asyncio.to_thread(recording.pending_sessions)})


async def rest_recording_discard(request):
    """POST {session}: delete a stopped recording that was never transcribed (audio and notes)."""
    from starlette.responses import JSONResponse
    from .. import server as S
    from . import recording
    _write_guard(S)
    body = await S._rest_body(request)
    sid = _sid(S, body)

    def run():
        try:
            return {"discarded": recording.discard(sid)}
        except recording.RecordingError as e:
            _rec_error(S, e)
    return JSONResponse(await asyncio.to_thread(run))


_SUMMARIZING: dict = {}
_LAST_NOTE: dict = {}      # cg279: why the last try for a call not yet filed fell back (kept only in memory)
_SUMMARY_LAST: dict = {}          # cg281: how the last "write it again" of a call ended, by (project, id)


ALREADY_WRITING = "A summary of this call is already being written; it will show here when it is done."
NOT_WRITTEN = "The summary was not written again."


def _call_key(S, proj, cid):
    """cg285: a filed call's key by its project's NAME (never "" for "the open one"): the same id can be a
    call in two projects, and the open project can change between the write and the read."""
    return (proj or S._active_name() or "", cid)


def _lookup_plain(S, e, proj):
    """cg281: a LookupError of the summary code ("no call '<name>'") as one plain sentence."""
    from . import notcall
    t = str(e)
    return notcall.MISSING.format(where=notcall._where(S, proj)) if t.startswith(("no call", "no such call", "no memory")) else t


def _ended(rec=None, error=None):
    """How a write-again ended, for the page: written (by whom, and why the rules stand when a model could not),
    or one plain sentence on why nothing was written."""
    import time as _t
    if error:
        return {"ok": False, "error": error, "at": int(_t.time())}
    rec = rec or {}
    # merged with cg279: its generate() answers {running: True} when another writer holds this transcript, and
    # {stored: False, note} when nothing was written (no choice made yet, not agreed, no provider): never "written"
    if rec.get("running"):
        return {"ok": False, "error": ALREADY_WRITING, "at": int(_t.time())}
    if rec.get("stored") is False:
        return {"ok": False, "error": rec.get("note") or NOT_WRITTEN, "at": int(_t.time())}
    return {"ok": True, "engine": rec.get("engine"), "note": rec.get("note"), "at": int(_t.time())}


async def rest_summary(request):
    """GET ?id=: the call's summary (stored, else rule-based) and whether one is being made.
    POST {id, layout?, engine?}: make one in the background (a Claude summary can take a minute)."""
    import threading
    from starlette.responses import JSONResponse
    from .. import server as S
    from . import service, summary
    if request.method == "GET":
        cid = request.query_params.get("id") or ""
        if not cid:
            raise S._RestError(400, "id is required")

        proj = _project_arg(S, request.query_params.get("project"))

        def run():
            from . import calllist, sorting
            try:
                if cid.startswith("@"):
                    return {"doc_id": cid, "view": calllist.view_unfiled(S, cid[1:]), "summary": None,
                            "running": cid in _SUMMARIZING or summary.is_writing(cid), "last_error": _LAST_NOTE.get(cid), "unfiled": True,
                            "writer": summary.writer_view(S, None, True)}
                if _is_other(S, proj):             # cg221: read it, open nothing
                    out = calllist.view_project_call(S, proj, cid)
                else:
                    bad = service.get_call(S, cid, None, 1, False, person=True)
                    if bad.get("error"):
                        raise LookupError(bad["error"])
                    out = summary.get(S, cid)
                    out["view"] = summary.view(S, cid)
            except (LookupError, sorting.SortError) as e:
                raise S._RestError(404, _lookup_plain(S, e, proj))
            try:                                                 # cg337: the summary as a plain email, built here so the page and AI apps agree
                sm_ = out.get("summary") if isinstance(out.get("summary"), dict) else {}
                out["email_text"] = summary.render_email(sm_, sm_.get("title") or (out.get("view") or {}).get("title") or "Call",
                                                         sm_.get("call_date"))
            except Exception:  # noqa: BLE001 - a bonus; the summary stands
                out["email_text"] = ""
            key = _call_key(S, proj, cid)
            out["running"] = key in _SUMMARIZING or summary.is_writing(cid)
            last = _SUMMARY_LAST.get(key)
            out["last"] = last                                   # cg281: how the last write-again ended
            out["last_error"] = last.get("error") if last and not last.get("ok") else None
            out["writer"] = summary.writer_view(S, proj, False)     # cg279: who writes THIS call's summary, or why not
            return out
        return JSONResponse(await asyncio.to_thread(run))
    _write_guard(S)
    body = await S._rest_body(request)
    cid = body.get("id")
    if not isinstance(cid, str) or not cid:
        raise S._RestError(400, "'id' is required")
    if cid.startswith("@"):
        layout = body.get("layout") if body.get("layout") in summary.LAYOUTS else None
        if body.get("engine") == "rules":                 # the rules' own summary is written on every read
            return JSONResponse({"doc_id": cid, "running": False})
        if cid not in _SUMMARIZING:
            _SUMMARIZING[cid] = True

            def bg_unfiled():
                try:
                    got = summary.generate_unfiled(S, cid[1:], layout)
                    if got.get("stored"):
                        _LAST_NOTE.pop(cid, None)
                    else:
                        _LAST_NOTE[cid] = got.get("note")
                except Exception:  # noqa: BLE001
                    pass
                finally:
                    _SUMMARIZING.pop(cid, None)
            threading.Thread(target=bg_unfiled, name="cg-call-summary", daemon=True).start()
        return JSONResponse({"doc_id": cid, "running": True})
    proj = _acting_project(S, body.get("project") if isinstance(body.get("project"), str) else None)   # cg281: the call's own project
    def _is_a_call():
        with S._bind_profile(proj):
            return service.get_call(S, cid, None, 1, False, person=True)
    bad = await asyncio.to_thread(_is_a_call)           # cg378: no summary is written for a document
    if bad.get("code") == "not_a_call":
        raise S._RestError(404, _no_call(S, bad, proj)["error"])
    lkey = _call_key(S, proj, cid)
    layout = body.get("layout") if body.get("layout") in summary.LAYOUTS else None
    engine = body.get("engine") if body.get("engine") in ("rules", "claude") else None   # "claude": the wire word for "a model" (the default)
    if engine == "rules":
        def run_now():
            try:
                with S._bind_profile(proj):
                    return summary.generate(S, cid, layout, "rules")
            except LookupError as e:
                raise S._RestError(404, _lookup_plain(S, e, proj))
        out = await asyncio.to_thread(run_now)
        out["running"] = False
        _SUMMARY_LAST[lkey] = out["last"] = _ended(out)
        return JSONResponse(out)
    if lkey not in _SUMMARIZING:
        _SUMMARIZING[lkey] = True
        _SUMMARY_LAST.pop(lkey, None)

        def bg():
            try:
                with S._bind_profile(proj):
                    _SUMMARY_LAST[lkey] = _ended(summary.generate(S, cid, layout, engine))
            except LookupError as e:
                _SUMMARY_LAST[lkey] = _ended(error=_lookup_plain(S, e, proj))
            except Exception:  # noqa: BLE001
                _SUMMARY_LAST[lkey] = _ended(error="The summary could not be written this time. Try again; if it keeps failing, "
                                                   "the plain-rules summary still works.")
            finally:
                _SUMMARIZING.pop(lkey, None)
        threading.Thread(target=bg, name="cg-call-summary", daemon=True).start()
    return JSONResponse({"doc_id": cid, "running": True})


# ── sorting calls into projects (cg154) ─────────────────────────────────────────────────────

_SORT_STATUS = {"bad_id": 400, "bad_title": 400, "not_found": 404, "not_filed": 404, "not_unsorted": 409,
                "not_ready": 409, "not_to_sort": 409, "transcript_lost": 410}


def _sort_call(S, fn):
    from . import sorting
    try:
        return fn()
    except sorting.SortError as e:
        raise S._RestError(_SORT_STATUS.get(e.code, 500), str(e))


async def rest_jobs(request):
    """GET: every job of the transcription queue, newest first, with `unsorted`, `filed`
    ([{project, doc_id, at}]) and `suggestions` ([{project, score, reasons}])."""
    from starlette.responses import JSONResponse
    from . import jobs

    def run():
        rows = jobs.jobs()
        return {"jobs": rows, "to_sort": sum(1 for j in rows if j["state"] == "to_sort")}
    return JSONResponse(await asyncio.to_thread(run))


async def rest_job_file(request):
    """POST {projects: [name, ...]} (or {project}): file the call in each project."""
    from starlette.responses import JSONResponse
    from .. import server as S
    from . import sorting
    _write_guard(S)
    body = await S._rest_body(request)
    projects = body.get("projects")
    if projects is None and isinstance(body.get("project"), str):
        projects = [body["project"]]
    if (not isinstance(projects, list) or not projects or len(projects) > 20
            or not all(isinstance(p, str) and p.strip() for p in projects)):
        raise S._RestError(400, "'projects' must be a non-empty list of project names")
    jid = request.path_params["id"]
    names = list(dict.fromkeys(p.strip() for p in projects))
    return JSONResponse(await asyncio.to_thread(_sort_call, S, lambda: sorting.file(S, jid, names)))


async def rest_job_unfile(request):
    """POST {project}: remove the call from that project (the kept transcript stays)."""
    from starlette.responses import JSONResponse
    from .. import server as S
    from . import sorting
    _write_guard(S)
    body = await S._rest_body(request)
    proj = body.get("project")
    if not isinstance(proj, str) or not proj.strip():
        raise S._RestError(400, "'project' is required")
    jid = request.path_params["id"]
    return JSONResponse(await asyncio.to_thread(_sort_call, S,
                                                lambda: sorting.unfile(S, jid, proj.strip())))


async def rest_job_suggest(request):
    """POST: work out the suggested projects again (after projects changed) and store them."""
    from starlette.responses import JSONResponse
    from .. import server as S
    from . import jobs, sorting
    _write_guard(S)
    jid = request.path_params["id"]

    def run():
        j = sorting._job(jid)
        sugg = sorting.suggest(j)
        with jobs._LOCK:
            j["suggestions"] = sugg
        jobs._save(True)
        return {"job": jobs.get(jid)}
    return JSONResponse(await asyncio.to_thread(_sort_call, S, run))


async def rest_job_discard(request):
    """POST: delete a call waiting to be sorted — its kept transcript and its audio."""
    from starlette.responses import JSONResponse
    from .. import server as S
    from . import sorting
    _write_guard(S)
    jid = request.path_params["id"]
    return JSONResponse({"discarded": await asyncio.to_thread(_sort_call, S,
                                                              lambda: sorting.discard(jid))})


async def rest_not_a_call(request):
    """POST {id}: this is not a call. The call record, its summary, speakers and attendee links are
    removed and the file stays (or becomes) an ordinary document of the project. Answers `undo`."""
    from starlette.responses import JSONResponse
    from .. import server as S
    from . import notcall
    _write_guard(S)
    body = await S._rest_body(request)
    cid = body.get("id")
    if not isinstance(cid, str) or not cid.strip():
        raise S._RestError(400, "'id' is required")
    proj = _acting_project(S, body.get("project") if isinstance(body.get("project"), str) else None)
    out = await asyncio.to_thread(notcall.not_a_call, S, cid.strip(), proj)       # cg281: in the call's own project
    if out.get("code") in ("not_found", "not_a_call"):
        raise S._RestError(404 if out["code"] == "not_found" else 409, out["error"])
    if out.get("error"):
        raise S._RestError(422, out["error"])
    return JSONResponse(out)


async def rest_not_a_call_undo(request):
    """POST {id}: put the call back as it was (this session only)."""
    from starlette.responses import JSONResponse
    from .. import server as S
    from . import notcall
    _write_guard(S)
    body = await S._rest_body(request)
    cid = body.get("id")
    if not isinstance(cid, str) or not cid.strip():
        raise S._RestError(400, "'id' is required")
    proj = _acting_project(S, body.get("project") if isinstance(body.get("project"), str) else None)
    out = await asyncio.to_thread(notcall.undo, S, cid.strip(), proj)
    if out.get("error"):
        raise S._RestError(404 if out.get("code") == "no_undo" else 422, out["error"])
    return JSONResponse(out)


async def _rest_origin(request, treat):
    from starlette.responses import JSONResponse
    from .. import server as S
    _write_guard(S)
    body = await S._rest_body(request)
    cid = body.get("id")
    if not isinstance(cid, str) or not cid.strip():
        raise S._RestError(400, "'id' is required")
    proj = _acting_project(S, body.get("project") if isinstance(body.get("project"), str) else None)
    out = await asyncio.to_thread(treat, S, cid.strip(), proj)
    if out.get("error"):
        code = out.get("code")
        raise S._RestError(404 if code == "not_found" else 409 if code in ("not_a_recording", "not_switchable") else 422,
                           out["error"])
    return JSONResponse(out)


async def rest_treat_as_call(request):
    """cg378: POST {id, project?}: a transcribed recording that came with documents is read as a call
    (it appears in Calls). Only a recording made from a file can be switched; one recorded in the
    app, or imported from another platform, is always a call."""
    from . import origin
    return await _rest_origin(request, origin.treat_as_call)


async def rest_treat_as_document(request):
    """cg378: POST {id, project?}: the other way (a plain switch: nothing is deleted, the summary and notes stay)."""
    from . import origin
    return await _rest_origin(request, origin.treat_as_document)


async def rest_import_anyway(request):
    """cg291: POST {path, id?, project?}: the person says this file IS a call, though it read like an
    agenda (speakers that are times of day). It is read again as a call; the call is marked so the
    list can say "imported at your word". Only this click does it: `call_import` has no such switch."""
    from starlette.responses import JSONResponse
    from .. import server as S
    from . import inword
    _write_guard(S)
    body = await S._rest_body(request)
    path = body.get("path")
    if not isinstance(path, str) or not path.strip():
        raise S._RestError(400, "'path' is required")
    did = body.get("id") if isinstance(body.get("id"), str) and body.get("id").strip() else None
    proj = _acting_project(S, body.get("project") if isinstance(body.get("project"), str) else None)
    out = await asyncio.to_thread(inword.import_anyway, S, path.strip(), did, proj)
    if out.get("error"):
        raise S._RestError(404 if out.get("code") == "not_found" else 422, out["error"])
    return JSONResponse(out)


# ── cg211: one running list of every call, filing several at once ────────────────────────────

async def rest_calls_all(request):
    """GET ?project=&filed=all|not|yes&query=&since=&until=&limit=&offset= : every call the person may
    see (recorded here, from a file, from another platform), newest first, 50 a page."""
    from starlette.responses import JSONResponse
    from .. import server as S
    from . import calllist
    q = request.query_params
    filed = q.get("filed") or None
    if filed not in (None, "all", "not", "yes"):
        raise S._RestError(400, "filed must be all, not or yes")
    for k in ("since", "until"):
        if q.get(k) and not re.fullmatch(r"\d{4}-\d{2}-\d{2}", q[k]):
            raise S._RestError(400, f"{k} must be a day like 2026-12-03")
    def run():
        from . import summary
        out = calllist.list_all(
            S, project=q.get("project") or None, filed=filed, query=q.get("query") or None,
            since=q.get("since") or None, until=q.get("until") or None,
            limit=S._qp_int(request, "limit", calllist.PAGE), offset=S._qp_int(request, "offset", 0))
        for r in out["calls"]:             # cg279: "Writing the summary…" on a row, until it is there
            r["writing"] = summary.is_writing(r.get("doc_id") or "@" + str(r.get("job_id")))
        out["summary_queue"] = summary.queue_state(S)      # how many wait for a written summary, and the Pause
        from .. import idle
        out["idle"] = idle.status(S)       # cg325: which background job runs, which wait, and why
        return out
    return JSONResponse(await asyncio.to_thread(run))


async def rest_calls_file(request):
    """POST {ids: [call id, ...], project}: file the chosen unfiled calls into a project. One result
    per id; a failure of one undoes none of the others."""
    from starlette.responses import JSONResponse
    from .. import server as S
    from . import calllist
    _write_guard(S)
    body = await S._rest_body(request)
    ids, proj = body.get("ids"), body.get("project")
    if (not isinstance(ids, list) or not ids or len(ids) > calllist.MAX_FILE_IDS
            or not all(isinstance(i, str) for i in ids)):
        raise S._RestError(400, f"'ids' must be a list of 1 to {calllist.MAX_FILE_IDS} call ids")
    if not isinstance(proj, str) or not proj.strip():
        raise S._RestError(400, "'project' is required")
    _not_going_away(S, proj.strip())
    return JSONResponse(await asyncio.to_thread(_sort_call, S, lambda: calllist.file_many(S, ids, proj.strip())))


async def rest_calls_unfile(request):
    """POST {id, project}: take the call out of that project; it stays on the person's own list."""
    from starlette.responses import JSONResponse
    from .. import server as S
    from . import calllist
    _write_guard(S)
    body = await S._rest_body(request)
    cid, proj = body.get("id"), body.get("project")
    if not isinstance(cid, str) or not cid.strip() or not isinstance(proj, str) or not proj.strip():
        raise S._RestError(400, "'id' and 'project' are required")
    _not_going_away(S, proj.strip())                       # cg281: one plain sentence, nothing started
    return JSONResponse(await asyncio.to_thread(_sort_call, S, lambda: calllist.unfile(S, cid.strip(), proj.strip())))


async def rest_calls_title(request):
    """POST {id, title, project?}: the person's own title for a call (empty = the call's own)."""
    from starlette.responses import JSONResponse
    from .. import server as S
    from . import calllist
    _write_guard(S)
    body = await S._rest_body(request)
    cid, title = body.get("id"), body.get("title")
    if not isinstance(cid, str) or not cid or not isinstance(title, str):
        raise S._RestError(400, "'id' and 'title' are required")
    proj = _acting_project(S, body.get("project") if isinstance(body.get("project"), str) else None)

    def run():
        return calllist.set_title(S, cid, proj, title)       # cg221: writes the project's own file, opens nothing
    return JSONResponse(await asyncio.to_thread(_sort_call, S, run))


async def rest_summary_tick(request):
    """POST {id, item, done, project?}: the person's own tick on an action item (kept when the
    summary is rebuilt)."""
    from starlette.responses import JSONResponse
    from .. import server as S
    from . import calllist, sorting, summary
    _write_guard(S)
    body = await S._rest_body(request)
    cid, item, done = body.get("id"), body.get("item"), body.get("done")
    if not isinstance(cid, str) or not cid or not isinstance(item, str) or not item or not isinstance(done, bool):
        raise S._RestError(400, "'id', 'item' and 'done' (true or false) are required")
    proj = _acting_project(S, body.get("project") if isinstance(body.get("project"), str) else None)

    def run():
        try:
            if cid.startswith("@"):
                return calllist.tick_unfiled(S, cid[1:], item, done)
            with S._bind_profile(proj):
                return summary.tick(S, cid, item, done)
        except ValueError as e:
            raise S._RestError(400, str(e))
        except (LookupError, sorting.SortError) as e:
            raise S._RestError(404, _lookup_plain(S, e, proj))
    return JSONResponse(await asyncio.to_thread(run))


async def rest_since_mark(request):
    """POST {id, item, status, project?}: the person's own status (done / open / dropped, or null to clear)
    of one action item of the call `id` (an EARLIER call). Wins over the code's and survives a rewritten
    summary (cg317)."""
    from starlette.responses import JSONResponse
    from .. import server as S
    from . import followup, sorting
    _write_guard(S)
    body = await S._rest_body(request)
    cid, item, status = body.get("id"), body.get("item"), body.get("status")
    if (not isinstance(cid, str) or not cid or cid.startswith("@") or not isinstance(item, str) or not item
            or not (status is None or status in followup.MARKS)):
        raise S._RestError(400, "'id', 'item' and 'status' (done, open, dropped or null) are required")
    proj = _acting_project(S, body.get("project") if isinstance(body.get("project"), str) else None)

    def run():
        try:
            with S._bind_profile(proj):
                return followup.mark(S, cid, item, status)
        except ValueError as e:
            raise S._RestError(400, str(e))
        except (LookupError, sorting.SortError) as e:
            raise S._RestError(404, _lookup_plain(S, e, proj))
    return JSONResponse(await asyncio.to_thread(run))


async def rest_call_brief(request):
    """GET ?with=<names, comma separated>&project=: the page to read before a call with those people, from
    stored material only (cg317). `project` is one the person may see; default the open one."""
    from starlette.responses import JSONResponse
    from .. import server as S
    from . import callbrief
    q = request.query_params
    names = callbrief.split_names(q.get("with") or "")
    if not names:
        raise S._RestError(400, "'with' is required: one or more names, separated by commas")
    proj = _project_arg(S, q.get("project") or None)

    def run():
        try:
            with S._bind_profile(proj):
                return callbrief.brief(S, names)
        except LookupError as e:
            raise S._RestError(404, _lookup_plain(S, e, proj))
    return JSONResponse(await asyncio.to_thread(run))


async def rest_brief_people(request):
    """GET ?project=: the people the project's calls name, most calls first (to pick from before a call)."""
    from starlette.responses import JSONResponse
    from .. import server as S
    from . import callbrief
    proj = _project_arg(S, request.query_params.get("project") or None)

    def run():
        with S._bind_profile(proj):
            return {"people": callbrief.known_people(S)}
    return JSONResponse(await asyncio.to_thread(run))


def routes():
    from starlette.routing import Route
    return [Route("/v1/calls", rest_calls, methods=["GET"]),
            Route("/v1/calls/brief", rest_call_brief, methods=["GET"]),
            Route("/v1/calls/brief/people", rest_brief_people, methods=["GET"]),
            Route("/v1/calls/summary/since", rest_since_mark, methods=["POST"]),
            Route("/v1/calls/all", rest_calls_all, methods=["GET"]),
            Route("/v1/calls/file", rest_calls_file, methods=["POST"]),
            Route("/v1/calls/unfile", rest_calls_unfile, methods=["POST"]),
            Route("/v1/calls/summary/tick", rest_summary_tick, methods=["POST"]),
            Route("/v1/calls/title", rest_calls_title, methods=["POST"]),
            Route("/v1/calls/get", rest_call, methods=["GET"]),
            Route("/v1/calls/digest", rest_digest, methods=["GET"]),
            Route("/v1/calls/transcription", rest_transcription, methods=["GET", "POST"]),
            Route("/v1/calls/transcription/remove", rest_transcription_remove, methods=["POST"]),
            Route("/v1/calls/transcribe", rest_transcribe, methods=["POST"]),
            Route("/v1/calls/transcribe/job", rest_transcribe_job, methods=["POST"]),
            Route("/v1/calls/speakers", rest_speakers, methods=["GET", "POST"]),
            Route("/v1/calls/voices", rest_voices, methods=["GET", "POST"]),
            Route("/v1/calls/recording/settings", rest_recording_settings, methods=["GET", "POST"]),
            Route("/v1/calls/recording/live", rest_recording_live, methods=["POST"]),
            Route("/v1/calls/recording/finish", rest_recording_finish, methods=["POST"]),
            Route("/v1/calls/recording/pending", rest_recording_pending, methods=["GET"]),
            Route("/v1/calls/recording/discard", rest_recording_discard, methods=["POST"]),
            Route("/v1/calls/summary", rest_summary, methods=["GET", "POST"]),
            Route("/v1/calls/not-a-call", rest_not_a_call, methods=["POST"]),
            Route("/v1/calls/not-a-call/undo", rest_not_a_call_undo, methods=["POST"]),
            Route("/v1/calls/import-anyway", rest_import_anyway, methods=["POST"]),
            Route("/v1/calls/treat-as-call", rest_treat_as_call, methods=["POST"]),
            Route("/v1/calls/treat-as-document", rest_treat_as_document, methods=["POST"]),
            Route("/v1/calls/jobs", rest_jobs, methods=["GET"]),
            Route("/v1/calls/jobs/{id}/file", rest_job_file, methods=["POST"]),
            Route("/v1/calls/jobs/{id}/unfile", rest_job_unfile, methods=["POST"]),
            Route("/v1/calls/jobs/{id}/suggest", rest_job_suggest, methods=["POST"]),
            Route("/v1/calls/jobs/{id}/discard", rest_job_discard, methods=["POST"])]
