"""cg29 — the engine-side IMPORT QUEUE: the app hands over file paths; the engine reads them.

Before: the app's importer POSTed `/v1/ingest_file` four at a time and waited on each. A 300-file
folder meant 300 blind requests against an engine that was also extracting — slow, and on a busy
engine many failed (and the tray could only say what one failed request said).

Now the app POSTs the paths once (`/v1/imports`) and polls `/v1/imports`. Each file is a row in
the memory's machine-local `extraction_jobs.sqlite` (canongraph/extraction_jobs.py) — durable, so
a quit or a crash mid-import resumes on the next start — and the ingest worker process
(canongraph/bgworker.py, lane `ingest`) reads them one at a time through the unchanged
`ingest_file`. Every file reports where it really is:

    queued      waiting to be read
    reading     being parsed, chunked and embedded
    searchable  in the memory and searchable; its extraction is queued
    extracting  the extractor is reading it for entities and facts
    done        extracted (or extraction is off / skipped — `extraction` says which)
    unchanged   already in this memory with the same content (skipped without re-reading)
    failed      not added — `reason` is the real reason, and it can be retried

The first two are the import row's own; the rest join the document's extraction job. Without a
worker process (`CG_EXTRACTION_MODE` other than `process`, i.e. tests and agents' MCP servers) the
queue is read by a thread in this process instead, through the very same code.
"""
from __future__ import annotations

import asyncio
import logging
import os
import threading
from typing import Any, Dict, List, Optional

_log = logging.getLogger("canongraph")

MAX_PATHS = 5000          # one request; the app's folder walk is bounded well below this


# ── reading one queued file (the ingest lane's body) ─────────────────────────────────────────

def run_item(S, js, item: Dict) -> Dict:
    """cg43: `_run_item` with the Mac held awake (canongraph/awake.py)."""
    from . import awake
    with awake.hold():
        return _run_item(S, js, item)


def _run_item(S, js, item: Dict) -> Dict:
    """Read one claimed import row through `ingest_file` and record its outcome. Never raises.

    cg33: every outcome is recorded against the file's fingerprint (taken BEFORE the read), and
    every failure carries a `reason_code` and a class — permanent (the same bytes fail the same
    way: never retried until the file changes or a person retries) or transient (retried by the
    ingest lane with back-off, bounded). See canongraph/import_failures.py."""
    from . import import_failures as F
    from .profile import ProfileError
    iid, path = item["import_id"], item["path"]
    fp = F.fingerprint(path)

    def failed(reason: str, code: str, result: Optional[Dict] = None, raised: bool = False,
               doc_id: Optional[str] = None) -> Dict:
        res = dict(result or {})
        res["reason_code"] = code
        cls = F.classify(code, raised=raised)
        full = None
        if fp is not None:
            full = (fp[0], fp[1], fp[2], F.sha256_if_cheap(path, fp))
        js.finish_import(iid, "failed", doc_id=doc_id, reason=reason, result=res,
                         fingerprint=full, failure=cls)
        return {"state": "failed", "failure": cls}

    sink = _progress_sink(js, iid)
    token = S._import_progress.set(sink)
    try:
        out = S.ingest_file(path, item.get("req_doc_id") or None)
    except S.IngestPathRefused as e:
        return failed(str(e), e.reason or "refused")
    except IsADirectoryError:
        return failed("a folder, not a file — drop the files inside it", "is_directory")
    except FileNotFoundError:
        return failed("the file is no longer there (moved or deleted?)", "not_found")
    except PermissionError:
        return failed("CanonGraph is not allowed to read this file", "unreadable", raised=True)
    except ProfileError as e:
        return failed(str(e), "unknown_memory")
    except Exception as e:  # noqa: BLE001 — the real reason, never "internal error"
        _log.warning("import of %s failed", item.get("name"), exc_info=True)
        return failed(f"{type(e).__name__}: {e}", F.code_for_exception(e), raised=True)
    finally:
        S._import_progress.reset(token)
    if not isinstance(out, dict):
        return failed("the engine returned nothing", "engine_error", raised=True)
    if out.get("error"):                         # a gate refusal (read-only, role)
        return failed(str(out["error"]), "refused", result=out)
    if not out.get("extracted"):
        code = out.get("reason_code") or ("extractor_missing" if out.get("install")
                                          else "not_added")
        return failed(out.get("reason") or "not added", code, result=out,
                      doc_id=out.get("doc_id"))
    state = "unchanged" if out.get("unchanged") else "searchable"
    js.finish_import(iid, state, doc_id=out.get("doc_id"), result=out,
                     fingerprint=(fp[0], fp[1], fp[2]) if fp is not None else None)
    return {"state": state}


PROGRESS_EVERY_S = 1.0     # a container row's "files inside" is written at most this often


def _progress_sink(js, import_id: int):
    """cg194: `sink(done, total, not_added, force)` for a container being read: writes the row's
    `inside_*` counts at most once a second (never per child), and always on `force` (the first
    and the last call)."""
    import time as _time
    last = [0.0]

    def sink(done: int, total: int, not_added: int, force: bool = False,
             added: Optional[int] = None, inner: Optional[Dict] = None) -> None:
        now = _time.monotonic()
        if not force and now - last[0] < PROGRESS_EVERY_S:
            return
        last[0] = now
        try:
            js.set_import_progress(import_id, done, total, not_added, added, inner)
        except Exception:  # noqa: BLE001 — a missed progress write never fails the import
            _log.debug("could not record import progress", exc_info=True)
    return sink


def _fingerprints(paths: List[str]) -> Dict[str, Optional[tuple]]:
    from . import import_failures as F
    out: Dict[str, Optional[tuple]] = {}
    for p in paths:
        fp = F.fingerprint(p)
        out[p] = fp
    return out


def _still_current(S):
    """`still_current(row)` for `add_imports`: does the memory still hold, as the CURRENT version
    of the row's document, the bytes the row read? (Then an unchanged file needs no re-read.)"""
    store = S._store()

    def check(row: Dict) -> bool:
        res = row.get("result") if isinstance(row.get("result"), dict) else {}
        doc_id, aid = row.get("doc_id"), res.get("asset_id")
        if not doc_id or not aid:
            return False
        try:
            vs = store.document_versions(doc_id)
        except Exception:  # noqa: BLE001
            return False
        return bool(vs) and vs[-1].get("asset_id") == aid
    return check


def ingest_via_worker(S, path: str, doc_id: Optional[str] = None,
                      profile: Optional[str] = None) -> Dict:
    """`ingest_file` in the desktop engine's API process (cg29): the file is READ by the ingest
    worker process, and this call waits for it (no CPU here) and returns the very result the
    worker's `ingest_file` produced — so a watched folder, an agent's `ingest_file` tool and the
    REST route keep their synchronous contract without parsing a PDF in the process that answers
    the app. Failures come back as the exceptions `ingest_file` itself would have raised."""
    import errno
    import time as _time
    from .profile import ProfileError
    with S._bind_profile(profile):
        S._confine_ingest_path(path)                  # refused here, before anything is queued
        js = S._job_store()
        # cg33: a known-failed, unchanged file answers at once with its recorded failure (no new
        # row, no re-read); an unchanged, already-read file answers "unchanged".
        row = js.add_imports([path], req_doc_id=doc_id, fingerprints=_fingerprints([path]),
                             still_current=_still_current(S))[0]
        from . import bgworker
        bgworker.ensure(S._resolved(), "ingest")
        deadline = _time.monotonic() + float(S._limit("CG_INGEST_WAIT_SECONDS", 1800))
        delay = 0.05
        while True:
            got = js.get_import(row["import_id"]) or {}
            if got.get("state") not in ("queued", "reading"):
                break
            if _time.monotonic() > deadline:
                return {"doc_id": doc_id or os.path.basename(path), "stored": False,
                        "extracted": False, "queued": True,
                        "reason": "still waiting to be read (the import queue is busy); it will "
                                  "be added when its turn comes"}
            _time.sleep(delay)
            delay = min(0.5, delay * 1.5)
    res = got.get("result") if isinstance(got.get("result"), dict) else {}
    code, why = res.get("reason_code"), got.get("reason") or ""
    if got.get("state") == "failed" and code and not res.get("extracted") is False:
        if code in ("outside_ingest_roots", "hidden_path"):
            raise S.IngestPathRefused(why, reason=code)
        if code == "is_directory":
            raise IsADirectoryError(errno.EISDIR, why, path)
        if code == "not_found":
            raise FileNotFoundError(errno.ENOENT, why, path)
        if code == "unreadable":
            raise PermissionError(errno.EACCES, why, path)
        if code == "unknown_memory":
            raise ProfileError(why)
    if not res:
        raise RuntimeError(why or "the import worker returned nothing")
    if got.get("state") == "failed":
        # cg33: a failure is an ANSWER about the file (`extracted: false` + why), never a 500 —
        # a 500 made the folder watcher retry the same corrupt file every few seconds, forever.
        res = dict(res)
        res.setdefault("doc_id", doc_id or os.path.basename(path))
        res.setdefault("stored", False)
        res["extracted"] = False
        res.setdefault("reason", why)
        if got.get("failure") == "transient" and got.get("next_attempt_at"):
            res["retry_after_s"] = max(0, int(float(got["next_attempt_at"]) - _time.time()))
    if row.get("skipped"):
        res = dict(res)
        res["skipped"] = row["skipped"]
    return res


# ── the queue's public view ──────────────────────────────────────────────────────────────────

FINISHED = ("done", "skipped", "failed")


MAX_NOT_OPENED = 200      # files not added that one container row lists (the rest are counted)


def _inner_name(child_id: Optional[str], row: Dict) -> str:
    """A child's path inside its container (its doc_id without the container's)."""
    cid, parent = child_id or "", row.get("doc_id") or ""
    return cid[len(parent) + 1:] if parent and cid.startswith(parent + "/") else cid


def F_MAX_TRANSIENT() -> int:
    from . import import_failures as F
    return F.MAX_TRANSIENT_ATTEMPTS


def item_view(row: Dict, jobs: Dict[str, Dict], extraction_on: bool) -> Dict:
    """One file's public status (see the module docstring for the states)."""
    state = row["state"]
    out = {"id": row["import_id"], "path": row["path"], "name": row.get("name"),
           "doc_id": row.get("doc_id"), "reason": row.get("reason"),
           "requested_at": row.get("requested_at"), "started_at": row.get("started_at"),
           "finished_at": row.get("finished_at"), "attempts": row.get("attempts")}
    res = row.get("result") if isinstance(row.get("result"), dict) else {}
    if res.get("chunks_indexed") is not None:
        out["chunks"] = res["chunks_indexed"]
    if res.get("reason_code"):
        out["reason_code"] = res["reason_code"]
    if res.get("install"):
        out["install"] = True
    if (state == "failed" and row.get("failure") == "transient"
            and row.get("next_attempt_at") is not None
            and int(row.get("fail_count") or 0) < F_MAX_TRANSIENT()):
        out["retrying"] = True            # the engine will read it again on its own (back-off)
    if res.get("same_content_as"):
        out["same_content_as"] = res["same_content_as"]   # the same bytes as that document
    if isinstance(res.get("warnings"), list) and res["warnings"]:
        out["warnings"] = [str(w) for w in res["warnings"]][:10]     # read, but not all of it
    if res.get("call_refused"):
        out["call_refused"] = True        # cg291: "It is a call: import it anyway" is offered
    if row.get("state") == "reading" and row.get("inside_total"):
        out["inside"] = {"done": row.get("inside_done") or 0, "total": row["inside_total"],
                         "not_added": row.get("inside_not_added") or 0}
        if row.get("inside_added") is not None:
            # cg200: documents NEW to the project so far ("done - not_added" also counted the
            # files that were already there)
            out["inside"]["added"] = row["inside_added"]
        inner = row.get("inside_inner")
        if inner:
            # cg259: the zip INSIDE this one that is being read now: its name and its own done of total
            try:
                import json as _json
                got = _json.loads(inner) if isinstance(inner, str) else inner
                if isinstance(got, dict) and got.get("total"):
                    out["inside"]["inner"] = {"name": str(got.get("name") or ""),
                                              "done": int(got.get("done") or 0),
                                              "total": int(got["total"])}
            except (ValueError, TypeError):
                pass
    cs = res.get("children_summary") if isinstance(res.get("children_summary"), dict) else None
    if cs and row.get("state") in ("searchable", "unchanged", "failed"):
        # a finished container: counts by outcome and reason, and the files not added (bounded)
        out["inside"] = {"done": cs.get("total", 0), "total": cs.get("total", 0),
                         "not_added": cs.get("not_added", 0), "imported": cs.get("imported", 0),
                         "unchanged": cs.get("unchanged", 0),
                         "by_reason": cs.get("by_reason") or {}, "finished": True,
                         "not_opened": [{"name": _inner_name(c.get("doc_id"), row),
                                         "reason": c.get("reason"),
                                         "reason_code": c.get("reason_code")}
                                        for c in (res.get("children") or [])
                                        if not c.get("extracted")][:MAX_NOT_OPENED]}
    extracted = False
    if state in ("searchable", "unchanged") and row.get("doc_id"):
        job = jobs.get(row["doc_id"])
        jstate = (job or {}).get("state") or ("none" if extraction_on else "off")
        rep = (job or {}).get("report") if isinstance((job or {}).get("report"), dict) else {}
        out["extraction"] = {"state": jstate, "reason": (job or {}).get("reason"),
                             "proposals": rep.get("proposals"),
                             "auto_accepted": rep.get("auto_accepted")}
        # "none": a document from before background extraction, never queued — nothing pending
        extracted = jstate in FINISHED or jstate in ("off", "none")
        if state == "searchable":
            state = "extracting" if jstate == "running" else ("done" if extracted
                                                              else "searchable")
    out["state"] = state
    out["extracted"] = extracted
    return out


def snapshot(S, since_id: int = 0, ids: Optional[List[int]] = None,
             memory: Optional[str] = None) -> Dict[str, Any]:
    """`GET /v1/imports`: every file's state, the two-stage counts and the pause flag.
    `ids` (cg33): exactly those rows — what the app is tracking — whatever their age.
    `memory` (cg189): answer for THAT project's queue, whatever project is active (`import_id`s
    are numbered per project, so the same number names other rows in another project)."""
    with S._bind_profile(memory):
        return _snapshot(S, since_id, ids)


def _snapshot(S, since_id: int, ids: Optional[List[int]]) -> Dict[str, Any]:
    js = S._job_store()
    rows = js.imports(since_id, ids=ids)
    extraction_on = S._spotter_enabled()
    jobs = {}
    wanted = {r["doc_id"] for r in rows if r.get("doc_id")}
    if wanted:
        jobs = {j["doc_id"]: j for j in js.jobs_view(wanted)}
    items = [item_view(r, jobs, extraction_on) for r in rows]
    counts: Dict[str, int] = {}
    for it in items:
        counts[it["state"]] = counts.get(it["state"], 0) + 1
    total = len(items)
    in_memory = sum(counts.get(k, 0) for k in ("searchable", "extracting", "done", "unchanged"))
    failed = counts.get("failed", 0)
    jc = js.counts()
    waiting = None
    try:
        from . import bgworker
        waiting = bgworker.waiting_note(S._resolved())
    except Exception:  # noqa: BLE001
        pass
    out = {
        "items": items, "counts": counts, "total": total,
        # the two stages the app shows: "searchable N/M" and "extracting N/M"
        "stages": {"searchable": {"done": in_memory, "total": total - failed, "failed": failed},
                   "extracted": {"done": sum(1 for it in items if it["extracted"]),
                                 "total": in_memory}},
        "extraction": {"enabled": extraction_on, "paused": js.paused(),
                       "queued": jc.get("queued", 0), "running": jc.get("running", 0),
                       "workers": _workers(S)},
    }
    if waiting:                  # cg223: only said when true; the shape is otherwise unchanged
        out["waiting_for"] = waiting
    return out


def _workers(S) -> Dict:
    try:
        from . import bgworker
        return bgworker.running(S._resolved().data_dir)
    except Exception:  # noqa: BLE001
        return {}


# ── enqueue (and, without worker processes, a reader thread) ─────────────────────────────────

_THREADS: Dict[str, threading.Thread] = {}      # cg189: one reader per project (data dir)
_TLOCK = threading.Lock()


def enqueue(S, paths: List[str], memory: Optional[str] = None) -> Dict[str, Any]:
    """Queue `paths` (confined exactly like `ingest_file`; a refused path is recorded as failed
    with its reason, never read) and make sure something is reading the queue.

    cg189: `memory` names the project the files belong to (the one the person dropped them into).
    They are queued in THAT project's job store and read by THAT project's ingest worker, whatever
    project is active now; an unknown name raises ProfileError before anything is queued."""
    with S._bind_profile(memory):
        return _enqueue(S, paths)


def _enqueue(S, paths: List[str]) -> Dict[str, Any]:
    js = S._job_store()
    ok, refused = [], []
    audio_rows: Dict[str, Dict] = {}
    for p in paths:
        try:
            S._confine_ingest_path(p)
            from .calls import jobs as _call_jobs
            if _call_jobs.is_audio_path(p):
                # cg52: a RECORDING is transcribed in THIS process (the API's) by the transcription
                # queue (canongraph/calls/jobs.py) — never by the ingest worker, which cannot share
                # the queue or its progress. The import row closes as soon as the job is queued.
                audio_rows[p] = _call_jobs.enqueue_audio_import(S, js, p)
                continue
            ok.append(p)
        except S.IngestPathRefused as e:
            refused.append((p, str(e), e.reason))
    # cg33: one stat per file (never a read — a cloud placeholder is not downloaded by it), so a
    # re-imported folder skips its known-failed and its unchanged files at once.
    rows = js.add_imports(ok, fingerprints=_fingerprints(ok), still_current=_still_current(S))
    by_path = {}
    for p, why, code in refused:
        r = js.add_imports([p])[0]
        if r["state"] in ("queued",):
            js.finish_import(r["import_id"], "failed", reason=why, result={"reason_code": code})
        by_path[p] = r
    rows_by_path = {r["path"]: r for r in rows}
    rows_by_path.update(audio_rows)
    ordered = [rows_by_path[p] if p in rows_by_path else by_path[p] for p in paths
               if p in rows_by_path or p in by_path]
    skipped_failed = sum(1 for r in rows if r.get("skipped") == "known_failed")
    skipped_unchanged = sum(1 for r in rows if r.get("skipped") == "unchanged")
    queued = sum(1 for r in rows if not r.get("skipped")) + len(audio_rows)
    if queued:
        _start_reader(S)
    return {"queued": queued, "refused": len(refused), "ids": [r["import_id"] for r in ordered],
            "skipped_failed": skipped_failed, "skipped_unchanged": skipped_unchanged}


def retry_failed(S, ids: Optional[List[int]] = None) -> int:
    """cg378: failed rows back to the queue. A failed RECORDING goes back to the transcription queue (this
    process, as when it was first dropped), never to the ingest worker, which cannot transcribe. Returns
    how many rows were put back."""
    from .calls import jobs as _call_jobs
    js = S._job_store()
    if ids is not None and not ids:
        return 0
    rows = [r for r in (js.imports(ids=ids) if ids else js.imports(limit=1_000_000)) if r.get("state") == "failed"]
    media = [r for r in rows if _call_jobs.is_audio_path(r.get("path") or "")]
    n = 0
    for r in media:
        if not _call_jobs.release_failed((r.get("result") or {}).get("job_id")):
            continue                  # its transcription is running or already done: never a second one
        got = _call_jobs.enqueue_audio_import(S, js, r["path"])
        n += 1 if got else 0
    rest = [r["import_id"] for r in rows if r not in media]
    return n + (js.retry_imports(rest) if rest else 0)


def _start_reader(S) -> None:
    if S._process_mode():
        from . import bgworker
        bgworker.ensure(S._resolved(), "ingest")
        return
    r = S._resolved()
    key = os.path.realpath(r.data_dir) if r.data_dir else f"mem:{r.name}"
    with _TLOCK:
        t = _THREADS.get(key)
        if t is not None and t.is_alive():
            return
        t = threading.Thread(target=_reader_loop, args=(S, r.name, r.data_dir),
                             name="cg-import", daemon=True)
        _THREADS[key] = t
        t.start()


def readers_alive() -> bool:
    """Is any in-process reader thread still draining a queue? (tests)"""
    with _TLOCK:
        return any(t.is_alive() for t in _THREADS.values())


def _reader_loop(S, profile: str, data_dir: Optional[str]) -> None:
    """In-process reader (no worker processes): drain the queue, then stop."""
    from . import extraction_jobs as X
    try:
        with S._bind_profile(profile):
            if (S._resolved().data_dir or None) != (data_dir or None):
                return
            js = S._job_store()
            js.recover_imports()
            while True:
                item = js.claim_import(X.owner_id())
                if item is None:
                    if js.requeue_due():
                        continue
                    return
                run_item(S, js, item)
    except Exception:  # noqa: BLE001
        _log.warning("the import reader stopped", exc_info=True)


# ── REST ─────────────────────────────────────────────────────────────────────────────────────

def routes():
    from starlette.responses import JSONResponse
    from starlette.routing import Route

    def _write_guard(S):
        if S._read_only():
            raise S._RestError(403, "read-only mode (CG_READ_ONLY=1): writes are disabled")
        S._require_write_role()

    def _memory(S, raw):
        """cg189: the optional project an import call is about (None = the active one)."""
        if raw is None or raw == "":
            return None
        if not isinstance(raw, str):
            raise S._RestError(400, "'memory' must be a project name")
        return raw

    def _unknown(S, e):
        return S._RestError(404, str(e), reason="unknown_memory")

    async def rest_imports(request):
        """GET: the queue's state. POST {paths: [...], memory?}: queue files to read."""
        from . import lanes
        from . import server as S
        from .profile import ProfileError
        if request.method == "GET":
            memory = _memory(S, request.query_params.get("memory"))
            try:
                since = int(request.query_params.get("since") or 0)
                raw_ids = request.query_params.get("ids") or ""
                ids = [int(x) for x in raw_ids.split(",") if x.strip()][:MAX_PATHS] or None
            except ValueError:
                raise S._RestError(400, "'since' and 'ids' must be integers")
            try:
                return JSONResponse(await lanes.light(snapshot, S, since, ids, memory))
            except ProfileError as e:
                raise _unknown(S, e)
        _write_guard(S)
        body = await S._rest_body(request)
        memory = _memory(S, body.get("memory"))
        paths = body.get("paths")
        if not isinstance(paths, list) or not paths or not all(
                isinstance(p, str) and p for p in paths):
            raise S._RestError(400, "'paths' must be a non-empty list of file paths")
        if len(paths) > MAX_PATHS:
            raise S._RestError(400, f"at most {MAX_PATHS} paths per request")
        try:
            return JSONResponse(await asyncio.to_thread(enqueue, S, paths, memory))
        except ProfileError as e:
            raise _unknown(S, e)

    async def rest_retry(request):
        """POST {ids?: [...], memory?}: failed files back to the queue (all failed ones without
        ids), in the named project (cg189) or the active one."""
        from . import server as S
        from .profile import ProfileError
        _write_guard(S)
        body = await S._rest_body(request)
        memory = _memory(S, body.get("memory"))
        ids = body.get("ids")
        if ids is not None and (not isinstance(ids, list) or not all(
                isinstance(i, int) and not isinstance(i, bool) for i in ids)):
            raise S._RestError(400, "'ids' must be a list of integers")

        def run():
            with S._bind_profile(memory):
                n = retry_failed(S, ids)
                if n:
                    _start_reader(S)
            return {"retried": n}
        try:
            return JSONResponse(await asyncio.to_thread(run))
        except ProfileError as e:
            raise _unknown(S, e)

    async def rest_clear(request):
        """POST {memory?}: forget the rows of settled files (never one still queued or being
        read), in the named project (cg189) or the active one."""
        from . import server as S
        from .profile import ProfileError
        _write_guard(S)
        raw = None
        try:
            raw = (await S._rest_body(request)).get("memory")
        except Exception:  # noqa: BLE001 — no body is the old call
            pass
        memory = _memory(S, raw)

        def run():
            with S._bind_profile(memory):
                return S._job_store().clear_imports()
        try:
            return JSONResponse({"cleared": await asyncio.to_thread(run)})
        except ProfileError as e:
            raise _unknown(S, e)

    async def rest_pause(request):
        """POST {paused: bool}: pause or resume BACKGROUND EXTRACTION for this memory (imports and
        search keep working). The document being extracted finishes first."""
        from . import server as S
        _write_guard(S)
        body = await S._rest_body(request)
        paused = body.get("paused")
        if not isinstance(paused, bool):
            raise S._RestError(400, "'paused' (true or false) is required")

        def run():
            js = S._job_store()
            js.set_paused(paused)
            if not paused and S._process_mode() and S._spotter_enabled():
                from . import bgworker
                bgworker.ensure(S._resolved(), "extract")
            return {"paused": js.paused()}
        return JSONResponse(await asyncio.to_thread(run))

    return [
        Route("/v1/imports", rest_imports, methods=["GET", "POST"]),
        Route("/v1/imports/retry", rest_retry, methods=["POST"]),
        Route("/v1/imports/clear", rest_clear, methods=["POST"]),
        Route("/v1/extraction/pause", rest_pause, methods=["POST"]),
    ]
