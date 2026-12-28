"""cg211 — one running list of every call on this Mac, filing several at once, and a call read from
wherever it is.

    list_all(...)            every call the person may see, newest first, paged, filtered; CHEAP
    file_many(S, ids, project)   file chosen unfiled calls into a project, a result per id
    unfile(S, id, project)   take a call out of a project and put it back on the person's own list
    get_unfiled(S, key)      one call that is in no project yet (its kept transcript), in `get_call`'s shape

COST. The list reads no transcript, builds no summary and opens no project store per call. Three
sources, all small:
  * the transcription queue (`jobs.jobs.json`, through `jobs.refresh()` - the locked, merged reader
    of cg210): calls waiting to be filed, recordings in progress, failures;
  * for each project, the rows of its call documents, read ONCE on a read-only connection with a keyed
    query and then kept in `_PROJECTS` until the project's `log.sqlite` (or its -wal) changes;
  * for each project, `call-summaries/_counts.json` (has a summary / open action items), kept the
    same way by its modification time.
A project the person may not see (a curation run is pinned to one memory) is never opened.
"""
from __future__ import annotations

import json
import logging
import os
import re
import shutil
import sqlite3
import threading
import time
import uuid
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from . import jobs, sorting

_log = logging.getLogger("canongraph")
PAGE = 50
MAX_PEOPLE = 6
MAX_FILE_IDS = 200
_IN_FLIGHT = ("queued", "waiting_memory", "transcribing", "saving")
_ID = re.compile(r"[0-9a-f]{12}")

_LOCK = threading.Lock()
_PROJECTS: Dict[str, Tuple[tuple, List[Dict[str, Any]]]] = {}     # project -> (signature, call rows)
_COUNTS: Dict[str, Tuple[tuple, Dict[str, Any]]] = {}             # project -> (signature, counts)
STATS = {"project_reads": 0, "list_calls": 0, "foreign_reads": 0}                      # what a test (and the report) counts


def reset() -> None:
    with _LOCK:
        _PROJECTS.clear()
        _COUNTS.clear()
    STATS.update(project_reads=0, list_calls=0, foreign_reads=0)


# ── a title the person typed over the call's own (cg211) ────────────────────────────────────
# Kept beside the project's data (`call-titles.json`, {doc id: title}); the call's stored record and its
# transcript are never rewritten. A call in no project keeps it on its job (`title_edit`).

MAX_TITLE = 140


def _titles_path(data_dir: str) -> Path:
    return Path(data_dir) / "call-titles.json"


def titles_of(data_dir: str) -> Dict[str, str]:
    try:
        obj = json.loads(_titles_path(data_dir).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return {k: v for k, v in obj.items() if isinstance(k, str) and isinstance(v, str)} if isinstance(obj, dict) else {}


def title_override(S, doc_id: str) -> Optional[str]:
    try:
        return titles_of(S._resolved().data_dir).get(doc_id)
    except Exception:  # noqa: BLE001
        return None


def set_title(S, cid: str, project: Optional[str], title: str) -> Dict[str, Any]:
    """The person's own title for a call (empty = back to the call's own). One line, at most 140
    characters."""
    from ..private_fs import write_private
    from ..profile import resolve_read_profile
    from ..profile import clean_about
    # cg216: one line with no control, zero-width or bidi characters (the person's own words are
    # shown to AI apps as data), as the project's about line is cleaned
    t = clean_about(str(title or ""))          # capped at 200, so a longer title is still refused below
    if len(t) > MAX_TITLE:
        raise sorting.SortError(f"a title is one line of at most {MAX_TITLE} characters", "bad_title")
    if cid.startswith("@"):
        jobs.refresh()
        with jobs._LOCK:
            j = jobs._JOBS.get(cid[1:])
            if not j or not j.get("unsorted"):
                raise sorting.SortError("no such call", "not_found")
            if t:
                j["title_edit"] = t
            else:
                j.pop("title_edit", None)
        jobs._save(True)
        return {"id": cid, "title": t or None}
    dd = resolve_read_profile(project).data_dir if project else S._resolved().data_dir
    titles = titles_of(dd)
    if t:
        titles[cid] = t
    else:
        titles.pop(cid, None)
    write_private(_titles_path(dd), json.dumps(titles, ensure_ascii=False))
    with _LOCK:
        _PROJECTS.pop(project or getattr(S._resolved(), "name", ""), None)
    return {"id": cid, "title": t or None}


# ── who may be read ─────────────────────────────────────────────────────────────────────────

def visible_projects() -> Tuple[List[str], bool]:
    """(the projects this caller may read, whether calls on the person's own list - in no project -
    may be shown). A curation run's credential is pinned to one memory: that memory only, and no
    unfiled call."""
    names = sorting._project_names()
    try:
        from ..curator import tokens as _ct
        grant = _ct.CURRENT.get()
    except Exception:  # noqa: BLE001
        grant = None
    if grant is not None:
        mine = getattr(grant, "profile", None)
        return ([n for n in names if n == mine], False)
    return names, True


def projects_for_ai(S) -> List[str]:
    """cg216: the projects whose calls an AI app opened on the active project may be shown: that
    project, and another only where the owner's cross-project rule lets a question look
    (`cards.may_open`: linked, or both open; never across a wall). The person's own Calls screen
    lists every project; an AI app's list must not carry another client's call titles and people."""
    names, _ = visible_projects()
    try:
        active = S._active_name()
    except Exception:  # noqa: BLE001
        active = None
    out = [n for n in names if n == active]
    if active is None:
        return out
    try:
        # cg356: the ONE rule the gate uses (`server._may_read_from_ai_app` -> `cards.may_read`): linked both
        # ways, one-way in the open project's favour, or both open; never across a wall, never the sample,
        # and a damaged card counts as walled (this list used to read a damaged card as an empty one)
        for n in names:
            if n != active and S._may_read_from_ai_app(n):
                out.append(n)
    except Exception:  # noqa: BLE001 - when the rule cannot be read, the open project only
        _log.debug("could not read the cross-project rules", exc_info=True)
    return out


# ── a project's calls, read once and kept by modification time ──────────────────────────────

def _sig(*paths: Path) -> tuple:
    out = []
    for p in paths:
        try:
            st = p.stat()
            out.append((st.st_mtime_ns, st.st_size))
        except OSError:
            out.append(None)
    return tuple(out)


def _source_of(call: Dict[str, Any]) -> str:
    imp = call.get("imported_from")
    if isinstance(imp, dict) and imp.get("platform"):
        return str(imp["platform"])
    if call.get("at_your_word"):                     # cg291: a file the person said is a call
        return "word"
    return "recorded" if isinstance(call.get("recording"), dict) else "file"


def _people(call: Dict[str, Any]) -> List[str]:
    out = []
    for p in call.get("participants") or []:
        n = p.get("name") if isinstance(p, dict) else p
        if isinstance(n, str) and n.strip():
            out.append(" ".join(n.split()))
    return out


def _read_project(name: str, data_dir: str) -> List[Dict[str, Any]]:
    """The call documents of one project (a keyed read on a read-only connection)."""
    STATS["project_reads"] += 1
    path = os.path.join(data_dir, "log.sqlite")
    if not os.path.exists(path):
        return []
    from ..backends.sqlite_log_store import _decode_extraction_meta
    from ..conflicts.authority import _CALL_SQL
    try:
        con = sqlite3.connect(f"file:{path}?mode=ro", uri=True, timeout=2.0)
    except sqlite3.Error:
        return []
    rows: List[Dict[str, Any]] = []
    from . import origin
    side = origin.Side(data_dir, name)               # cg378: the side files, read once for the project
    try:
        con.execute("PRAGMA busy_timeout=2000")
        for doc_id, source, raw in con.execute(
                f"SELECT doc_id, source, extraction_meta FROM document WHERE {_CALL_SQL} ORDER BY doc_id"):
            em = _decode_extraction_meta(raw)
            call = em.get("call") if isinstance(em, dict) else None
            if not isinstance(call, dict):
                continue
            if not origin.is_person_call(call, doc_id, source, side):    # cg378: the one predicate
                continue
            people = _people(call)
            imp = call.get("imported_from") if isinstance(call.get("imported_from"), dict) else {}
            rows.append({"doc_id": doc_id, "title": call.get("title") or "", "started": call.get("started_at"),
                         "duration_s": call.get("duration_s"), "source": _source_of(call),
                         "people": people, "url": imp.get("url"),
                         "can_treat_as_document": origin.switchable(call)})
    except sqlite3.Error:
        return []
    finally:
        con.close()
    return rows


def _project_rows(name: str) -> Tuple[List[Dict[str, Any]], Dict[str, Any]]:
    from ..profile import resolve_read_profile
    try:
        dd = Path(resolve_read_profile(name).data_dir)
    except Exception:  # noqa: BLE001
        return [], {}
    def _signature() -> tuple:
        # cg378: the rows depend on the person's switch, typed titles and ticks as well as the log
        return _sig(dd / "log.sqlite", dd / "log.sqlite-wal", dd / "call-origin.json",
                    _titles_path(str(dd)), dd / "call-summaries")

    sig = _signature()
    with _LOCK:
        hit = _PROJECTS.get(name)
    if hit is None or hit[0] != sig:
        # a read-only open can itself create the -wal / -shm files, so the signature kept is the one
        # seen after the read (else the next list would read again)
        rows = _read_project(name, str(dd))
        sig = _signature()
        with _LOCK:
            _PROJECTS[name] = (sig, rows)
    else:
        rows = hit[1]
    tsig = _sig(_titles_path(str(dd)))
    ttl = titles_of(str(dd)) if tsig != (None,) else {}
    if ttl:
        rows = [dict(r, title=ttl[r["doc_id"]]) if r["doc_id"] in ttl else r for r in rows]
    csig = _sig(dd / "call-summaries" / "_counts.json")
    with _LOCK:
        chit = _COUNTS.get(name)
    if chit is None or chit[0] != csig:
        from . import summary
        counts = summary.counts_of(str(dd))
        with _LOCK:
            _COUNTS[name] = (csig, counts)
    else:
        counts = chit[1]
    return rows, counts


# ── the list ────────────────────────────────────────────────────────────────────────────────

def _sortkey(started: Optional[str], fallback: float = 0.0) -> str:
    s = str(started or "")
    if not s:
        return time.strftime("%Y-%m-%dT%H:%M:%S", time.gmtime(fallback)) if fallback else ""
    return (s + "T00:00:00")[:19] if len(s) <= 10 else s[:19]


def _job_state(j: Dict[str, Any]) -> str:
    st = j.get("state")
    if st in _IN_FLIGHT:
        return "transcribing"
    if st in ("failed", "cancelled"):
        return "failed"
    return "ready"


def _people_cut(names: List[str]) -> Dict[str, Any]:
    return {"participants": names[:MAX_PEOPLE], "participants_total": len(names)}


def _job_row(j: Dict[str, Any], project: Optional[str], doc_id: Optional[str], counts: Dict[str, Any]) -> Dict[str, Any]:
    imp = j.get("imported") if isinstance(j.get("imported"), dict) else {}
    people = [n for n in (j.get("call_people") or (j.get("call_names") or {}).get("people") or []) if isinstance(n, str)]
    src = imp.get("platform") or "recorded"
    if j.get("state") == "to_sort" and not j.get("session") and not imp and not j.get("audio_s"):
        src = "file"
    c = counts.get(doc_id) if doc_id else None
    started = j.get("call_date")
    # cg365: a call with no document yet (failed or still in flight, in a project) is named by its job
    # too: "<project>/None" was the key of every such call of one project, and two rows under one key
    # stop the whole Calls screen from drawing.
    row = {"id": j["id"], "key": f"@{j['id']}" if project is None or not doc_id else f"{project}/{doc_id}",
           "doc_id": doc_id, "job_id": j["id"], "title": j.get("title_edit") or j.get("call_title") or j.get("name") or "Call",
           "started": started, "date": started,
           "duration_s": j.get("call_duration_s") or (int(j["audio_s"]) if j.get("audio_s") else None),
           "source": src, "project": project, "filed": project is not None, "state": _job_state(j),
           "has_summary": bool(c), "action_items_open": c.get("open") if c else None,
           "url": imp.get("url"), "_sort": _sortkey(started, j.get("created_at") or 0.0)}
    row.update(_people_cut(people))
    if j.get("state") in ("failed", "cancelled"):
        row["error"] = j.get("error") or "It did not finish."
    if row["state"] == "transcribing":
        row["progress"] = j.get("progress")
    return row


def _collect(visible: List[str], show_unfiled: bool) -> List[Dict[str, Any]]:
    jobs.refresh()
    with jobs._LOCK:
        jrows = [dict(j) for j in jobs._JOBS.values()]
    by_doc: Dict[Tuple[str, str], str] = {}                        # (project, doc id) -> job id
    for j in jrows:
        for f in j.get("filed") or []:
            by_doc[(f["project"], f["doc_id"])] = j["id"]
        if j.get("profile") and j.get("doc_id") and not j.get("unsorted"):
            by_doc[(j["profile"], j["doc_id"])] = j["id"]
    out: List[Dict[str, Any]] = []
    have: set = set()
    for name in visible:
        rows, counts = _project_rows(name)
        for r in rows:
            c = counts.get(r["doc_id"])
            row = {"id": by_doc.get((name, r["doc_id"])) or r["doc_id"], "key": f"{name}/{r['doc_id']}",
                   "doc_id": r["doc_id"], "job_id": by_doc.get((name, r["doc_id"])),
                   "title": r["title"] or r["doc_id"], "started": r["started"], "date": r["started"],
                   "duration_s": r["duration_s"], "source": r["source"], "project": name, "filed": True,
                   "state": "ready", "has_summary": bool(c),
                   "action_items_open": c.get("open") if c else None, "url": r["url"],
                   "can_treat_as_document": bool(r.get("can_treat_as_document")),
                   "_sort": _sortkey(r["started"])}
            row.update(_people_cut(r["people"]))
            out.append(row)
            have.add((name, r["doc_id"]))
    vis = set(visible)
    from . import origin
    for j in jrows:
        st = j.get("state")
        if origin.is_documents_job(j):          # cg378: a recording that came with documents is no call; its progress and failure live on the import row
            continue
        if j.get("unsorted"):
            filed = j.get("filed") or []
            if st == "to_sort" and not filed:
                if show_unfiled:
                    out.append(_job_row(j, None, None, {}))
            elif st in _IN_FLIGHT or st in ("failed", "cancelled"):
                if show_unfiled:
                    out.append(_job_row(j, None, None, {}))
            for f in filed:                                          # filed, but its project row is missing
                if f["project"] in vis and (f["project"], f["doc_id"]) not in have:
                    out.append(_job_row(j, f["project"], f["doc_id"], {}))
        elif st in _IN_FLIGHT or st in ("failed", "cancelled"):
            prof = j.get("profile")
            if prof is None or prof in vis:
                out.append(_job_row(j, prof, None, {}))
    return out


def _in_range(row: Dict[str, Any], since: Optional[str], until: Optional[str]) -> bool:
    if not since and not until:
        return True
    day = str(row.get("started") or "")[:10]
    if not day:
        return False
    return (not since or day >= since) and (not until or day <= until)


def list_all(S=None, *, project: Optional[str] = None, filed: Optional[str] = None,
             query: Optional[str] = None, since: Optional[str] = None, until: Optional[str] = None,
             limit: int = PAGE, offset: int = 0, scope: Optional[List[str]] = None) -> Dict[str, Any]:
    """Every call the person may see, newest first. `filed`: None/"all", "not" (in no project) or
    "yes". `project` limits to one project. `scope` (cg216) narrows the projects read further (an
    AI app's list: `projects_for_ai`). Returns {calls, total, not_filed, offset, limit}."""
    STATS["list_calls"] += 1
    t0 = time.perf_counter()
    visible, show_unfiled = visible_projects()
    if scope is not None:
        visible = [n for n in visible if n in set(scope)]
    rows = _collect(visible, show_unfiled)
    not_filed = sum(1 for r in rows if r["project"] is None and r["state"] == "ready")
    if project:
        rows = [r for r in rows if r["project"] == project]
    if filed == "not":
        rows = [r for r in rows if r["project"] is None]
    elif filed == "yes":
        rows = [r for r in rows if r["project"] is not None]
    if query and query.strip():
        q = query.strip().casefold()
        rows = [r for r in rows if q in (r["title"] or "").casefold()
                or any(q in n.casefold() for n in r["participants"])]
    rows = [r for r in rows if _in_range(r, since, until)]
    rows.sort(key=lambda r: (r["_sort"], r["key"]), reverse=True)
    rows.sort(key=lambda r: 0 if r["_sort"] else 1)               # undated last
    total = len(rows)
    n = max(1, min(int(limit or PAGE), 200))
    off = max(0, int(offset or 0))
    page = rows[off:off + n]
    for r in page:
        r.pop("_sort", None)
    out = {"calls": page, "total": total, "not_filed": not_filed, "offset": off, "limit": n,
           "took_ms": round((time.perf_counter() - t0) * 1000, 1)}
    if scope is None and show_unfiled:
        # cg259: calls in archived projects are not listed; they are counted (from the small index
        # written at archive time: no archive is opened)
        try:
            from .. import project_archive
            n_arch = project_archive.archived_call_count()
        except Exception:  # noqa: BLE001
            n_arch = 0
        if n_arch:
            out["archived_calls"] = n_arch
    return out


def not_filed_count() -> int:
    visible, show_unfiled = visible_projects()
    if not show_unfiled:
        return 0
    jobs.refresh()
    with jobs._LOCK:
        return sum(1 for j in jobs._JOBS.values()
                   if j.get("unsorted") and j.get("state") == "to_sort" and not j.get("filed"))


# ── filing several at once ──────────────────────────────────────────────────────────────────

def file_many(S, ids: List[str], project: str) -> Dict[str, Any]:
    """File each unfiled call (by its id from the list) into `project`: the existing filing path,
    once per call. A call that fails is reported for that id and undoes nothing else."""
    results = []
    for cid in dict.fromkeys(ids):
        if not isinstance(cid, str) or not _ID.fullmatch(cid):
            results.append({"id": cid, "ok": False, "code": "bad_id", "error": "that is not a call id"})
            continue
        try:
            res = sorting.file(S, cid, [project])
        except sorting.SortError as e:
            results.append({"id": cid, "ok": False, "code": e.code, "error": str(e)})
            continue
        except Exception as e:  # noqa: BLE001
            _log.warning("filing a call failed", exc_info=True)
            results.append({"id": cid, "ok": False, "code": "import_failed", "error": str(e)[:300]})
            continue
        r0 = (res.get("results") or [{}])[0]
        row = {"id": cid, "ok": bool(r0.get("ok"))}
        for k in ("doc_id", "code", "error", "already"):
            if r0.get(k) is not None:
                row[k] = r0[k]
        results.append(row)
    return {"project": project, "results": results,
            "filed": sum(1 for r in results if r["ok"]), "failed": sum(1 for r in results if not r["ok"])}


# ── taking a call out of a project ──────────────────────────────────────────────────────────

def _asset_bytes(S, doc_id: str) -> Optional[bytes]:
    try:
        store = S._store()
        vs = store.document_versions(doc_id)
        aid = vs[-1].get("asset_id") if vs else None
        assets = S._asset_store()
        if not aid or assets is None or not assets.exists(aid):
            return None
        with open(assets.path_for(aid), "rb") as fh:
            return fh.read()
    except Exception:  # noqa: BLE001
        return None


def unfile(S, cid: str, project: str) -> Dict[str, Any]:
    """Put a call back on the person's own list, out of `project`. A call that was filed from the
    list goes through `sorting.unfile` (its kept transcript is still there). Any other call - one
    recorded straight into the project, or read from a file - has its stored transcript kept on the
    list first, then is removed from the project with the engine's own forgetting (its facts only it
    supported, its text, its voices, its summary and the person's ticks), so nothing of it remains
    in the project."""
    with sorting.FILING_LOCK:
        return _unfile(S, cid, project)


def _unfile(S, cid: str, project: str) -> Dict[str, Any]:
    if project not in sorting._project_names():
        raise sorting.SortError("there is no project with that name", "not_filed")
    jobs.refresh()
    with jobs._LOCK:
        snapshot = [dict(j) for j in jobs._JOBS.values()]
    j = next((x for x in snapshot if x.get("id") == cid), None) if _ID.fullmatch(cid or "") else None
    doc_id = cid
    if j is not None and not j.get("unsorted") and j.get("profile") == project and j.get("doc_id"):
        doc_id = j["doc_id"]          # cg216: the list names a call recorded into a project by its job
        j = None
    recorded = next((x["id"] for x in snapshot if not x.get("unsorted") and x.get("profile") == project
                     and x.get("doc_id") == doc_id), None)
    if j is None or not j.get("unsorted"):
        # cg216: a document id of a call filed from the list is taken out through its own job, so
        # the job does not keep pointing at a document that is gone (a ghost row, "already filed")
        j = next((x for x in snapshot if x.get("unsorted") and any(
            f.get("project") == project and f.get("doc_id") == doc_id for f in x.get("filed") or [])), None)
    if j is not None and any(f["project"] == project for f in j.get("filed") or []):
        jid = j["id"]
        doc_id = next(f["doc_id"] for f in j["filed"] if f["project"] == project)
        own = _own_of(project, doc_id)
        out = sorting.unfile(S, jid, project)
        _drop_derived(project, doc_id)
        with jobs._LOCK:
            back = jobs._JOBS.get(jid)
        if back is not None:
            _bring_back(back, own)
        return {"ok": True, "job_id": jid, "project": project, "doc_id": doc_id, "job": out.get("job")}
    return _unfile_document(S, project, doc_id, recorded)


def _drop_derived(project: str, doc_id: str) -> None:
    from ..profile import resolve_read_profile
    from . import summary
    try:
        dd = resolve_read_profile(project).data_dir
        summary.drop_counts(dd, doc_id)
        ttl = titles_of(dd)
        if ttl.pop(doc_id, None) is not None:
            from ..private_fs import write_private
            write_private(_titles_path(dd), json.dumps(ttl, ensure_ascii=False))
    except Exception:  # noqa: BLE001
        _log.debug("could not drop a call's summary files", exc_info=True)
    with _LOCK:
        _PROJECTS.pop(project, None)


def _unfile_document(S, project: str, doc_id: str, recorded_job: Optional[str] = None) -> Dict[str, Any]:
    from . import service
    default = getattr(S._resolved(), "name", None)
    prof = project if project != default else None
    with S._bind_profile(prof):
        store = S._store()
        # a call the person filed by hand can be unfiled even after it was switched to a document (L7);
        # a transcript that merely arrived with documents has no place on the unfiled list
        from . import origin as _o
        res = S._resolved()
        side = _o.Side(getattr(res, "data_dir", None), getattr(res, "name", None))
        doc = next((d for d in service.call_documents(store)
                    if d["doc_id"] == doc_id
                    and (_o.is_person_call(d["extraction_meta"]["call"], doc_id, d.get("source"), side)
                         or side.filed_by_hand(doc_id))), None)
        if doc is None:
            raise sorting.SortError("that call is not in this project", "not_filed")
        data = _asset_bytes(S, doc_id)
    if data is None:
        raise sorting.SortError("the stored file of this call is missing, so it cannot be kept and "
                                "taken out", "transcript_lost")
    call = (doc["extraction_meta"] or {}).get("call") or {}
    jobs.refresh()
    jid = uuid.uuid4().hex[:12]
    name = os.path.basename(doc_id) or jid
    imp = call.get("imported_from") if isinstance(call.get("imported_from"), dict) else {}
    now = time.time()
    job = {"id": jid, "name": name, "state": "saving", "progress": 1.0, "stage": "Taking it out",
           "created_at": now, "started_at": now, "finished_at": None, "staged": None, "profile": None,
           "data_dir": None, "keep_audio": False, "error": None, "code": None, "doc_id": None,
           "unsorted": True, "filed": [], "suggestions": [],
           "call_title": (call.get("title") or name)[:140], "call_date": call.get("started_at"),
           "turns": call.get("turns"), "speakers": call.get("speakers"), "call_people": _people(call),
           "call_duration_s": call.get("duration_s")}
    own = _own_of(project, doc_id)
    ov = own[1]
    if ov:
        job["title_edit"] = ov
    if imp:
        job["imported"] = {k: imp[k] for k in ("platform", "url", "id", "content") if imp.get(k)}
    try:
        sorting.hold(job, data, None, {"title": job["call_title"]})
    except Exception as e:  # noqa: BLE001
        raise sorting.SortError(f"the call could not be kept: {str(e)[:200]}", "keep_failed")
    out = S.forget_document(doc_id, cascade=True, profile=prof)
    if isinstance(out, dict) and out.get("error") and "not found" not in str(out["error"]).lower():
        shutil.rmtree(sorting.kept_folder(jid), ignore_errors=True)       # nothing was taken out: undo the keep
        raise sorting.SortError(str(out["error"]), "remove_failed")
    _drop_derived(project, doc_id)
    with jobs._LOCK:
        # cg216: the audio kept of a call recorded into the project goes with the call onto the list
        # (it lives in the Mac-wide call-audio folder, not the project), so discarding the call later
        # removes it; left on the old job it was owned by nothing on the list
        old = jobs._JOBS.get(recorded_job) if recorded_job else None
        if old is not None and old.get("kept_audio") and not old.get("session"):
            job["kept_audio"] = old.pop("kept_audio")
        elif old is not None and old.get("session"):
            # cg221: a live recording's session folder (its audio) goes with the call too: the new job
            # owns it, so discarding the call removes the audio, and the old job no longer points at it
            job["session"] = old.pop("session")
            if old.get("kept_audio"):
                job["kept_audio"] = old.pop("kept_audio")
        jobs._JOBS[jid] = job
        jobs._CANCEL[jid] = threading.Event()
        jobs._finish(job, "to_sort", stage="To sort")
    if own[0]:
        _bring_back(job, own)
    if job.get("session"):
        sorting._session_state(job)
    return {"ok": True, "job_id": jid, "project": project, "doc_id": doc_id, "job": jobs.get(jid)}


# ── a call that is in no project yet ────────────────────────────────────────────────────────

def parse_key(key: str) -> Tuple[Optional[str], str]:
    """"@<job id>" -> (None, job id); "<project>/<doc id>" -> (project, doc id); a bare id -> (None, id)
    (read in the open project)."""
    if key.startswith("@"):
        return None, key[1:]
    head, sep, rest = key.partition("/")
    if sep and head in sorting._project_names():
        return head, rest
    return None, key


def job_visible(j: Dict[str, Any], projects: List[str], show_unfiled: bool) -> bool:
    """cg221: may a reader who sees `projects` (and the calls in no project, when `show_unfiled`) read
    this queue job's call? The list's own rule: a call filed somewhere is the row of the projects it is
    filed in; one filed only where the reader may not look is not theirs to read; a call recorded into a
    project follows that project; one in no project follows `show_unfiled`."""
    if j.get("unsorted"):
        filed = j.get("filed") or []
        if filed:
            return any(f.get("project") in projects for f in filed)
        return bool(show_unfiled)
    return j.get("profile") in projects


def hidden_from_ai(S, cid: str) -> bool:
    """cg222: is "@<job>" a call an AI app may not read? The same rule as `projects_for_ai` and
    `importer.one`'s job id: a call filed only into projects the open one may not look into is not
    theirs to read under its "@" form either (the person's own Calls screen reads every call)."""
    if not isinstance(cid, str) or not cid.startswith("@"):
        return False
    jobs.refresh()
    j = jobs._JOBS.get(cid[1:])
    if not j:
        return False                      # a missing call answers as missing on its own
    _all, show_unfiled = visible_projects()
    return not job_visible(j, projects_for_ai(S), show_unfiled)


def _kept(job_id: str) -> Tuple[Dict[str, Any], bytes]:
    jobs.refresh()
    j = jobs._JOBS.get(job_id)
    if not j or not j.get("unsorted"):
        raise sorting.SortError("no such call", "not_found")
    names, show_unfiled = visible_projects()          # cg221: a curation run's credential reads none of these
    if not job_visible(j, names, show_unfiled):
        raise sorting.SortError("no such call", "not_found")
    try:
        return j, sorting.kept_path(j).read_bytes()
    except (OSError, sorting.SortError):
        raise sorting.SortError("the kept transcript of this call is gone", "transcript_lost")


def _unfiled_doc(job_id: str):
    from ..extract import from_bytes
    j, data = _kept(job_id)
    return j, data, from_bytes(data, j["name"] + ".transcript.json")


def get_unfiled(S, job_id: str, max_turns: int = 200) -> Dict[str, Any]:
    """`service.get_call`'s answer for a call that is in no project: read from its kept transcript
    (a pure read; nothing is stored or indexed)."""
    from . import audio_transcript as AT, people as PE, render as R
    j, data, doc = _unfiled_doc(job_id)
    call = dict((doc.meta or {}).get("call") or {})
    lines = R.parse_rendered(doc.text or "")
    cap = max(1, min(int(max_turns or 200), 2000))
    picked = lines[:cap]
    for t in picked:
        t["locator"] = f"{t['ts']} · {t['speaker']}"
    parts = []
    for p in call.get("participants") or []:
        if isinstance(p, dict) and p.get("name"):
            parts.append({"name": p["name"], "org": p.get("org"), "entity_id": None, "match": None})
    imp = call.get("imported_from") if isinstance(call.get("imported_from"), dict) else None
    out = {"doc_id": "@" + job_id, "source": j.get("name"), "title": j.get("title_edit") or call.get("title") or j.get("call_title") or "",
           "format": call.get("format"), "started_at": call.get("started_at"), "date": call.get("started_at"),
           "date_day": (call.get("started_at") or "")[:10] or None, "duration_s": call.get("duration_s"),
           "platform": call.get("platform"), "turns": call.get("turns"), "speakers": call.get("speakers"),
           "timed": call.get("timed", True), "participants": parts, "audio": None,
           "partial": call.get("partial"), "imported_from": imp, "turns_total": len(lines),
           "range": None, "lines": picked, "more": max(0, len(lines) - cap),
           "text_header": R.header_of(doc.text or ""), "project": None, "job_id": job_id,
           "suggestions": j.get("suggestions") or [], "call_state": j.get("state")}
    info = AT.imported_info(data)
    if imp and info and (info.get("summary") or info.get("action_items")):
        out["imported_summary"] = {"platform": info.get("platform"), "text": info.get("summary"),
                                   "action_items": info.get("action_items") or []}
    return out


# ── a call of a project that is not the open one, read without opening it (cg221) ───────────

def _ro(dd: str):
    path = os.path.join(dd, "log.sqlite")
    if not os.path.exists(path):
        return None
    try:
        con = sqlite3.connect(f"file:{path}?mode=ro", uri=True, timeout=2.0)
        con.execute("PRAGMA busy_timeout=2000")
        return con
    except sqlite3.Error:
        return None


def _foreign(project: str) -> str:
    from ..profile import resolve_read_profile
    try:
        return str(resolve_read_profile(project).data_dir)
    except Exception:  # noqa: BLE001
        raise sorting.SortError("there is no project with that name", "not_found")


def _foreign_doc(dd: str, doc_id: str) -> Tuple[Dict[str, Any], str, Optional[str]]:
    """(the call record, the stored text, the asset id of the transcript file) of one call document of
    the project whose folder is `dd`, on a read-only connection. Nothing of the project is opened: no
    bundle, no projection catch-up, no worker."""
    from ..backends.sqlite_log_store import _decode_extraction_meta
    con = _ro(dd)
    if con is None:
        raise sorting.SortError("no such call", "not_found")
    try:
        row = con.execute("SELECT text, extraction_meta FROM document WHERE doc_id=?", (doc_id,)).fetchone()
        if row is None:
            raise sorting.SortError("no such call", "not_found")
        em = _decode_extraction_meta(row[1])
        call = em.get("call") if isinstance(em, dict) else None
        if not isinstance(call, dict):
            raise sorting.SortError("that is a document, not a call", "not_found")
        v = con.execute("SELECT asset_id FROM document_version WHERE doc_id=? ORDER BY ordinal DESC LIMIT 1",
                        (doc_id,)).fetchone()
        return call, row[0] or "", (v[0] if v else None)
    except sqlite3.Error:
        raise sorting.SortError("no such call", "not_found")
    finally:
        con.close()


def _foreign_source(dd: str, doc_id: str) -> Optional[str]:
    con = _ro(dd)
    if con is None:
        return None
    try:
        row = con.execute("SELECT source FROM document WHERE doc_id=?", (doc_id,)).fetchone()
        return row[0] if row else None
    except sqlite3.Error:
        return None
    finally:
        con.close()


def _foreign_person_check(dd: str, project: str, doc_id: str, call: Dict[str, Any]) -> None:
    """A transcript that is a document at the moment is not a call for a person: the call routes answer
    as for a call that is not one (the same words `_foreign_doc` uses for a document)."""
    from . import origin
    side = origin.Side(dd, project)
    if not origin.is_person_call(call, doc_id, _foreign_source(dd, doc_id), side):
        raise sorting.SortError("that is a document, not a call", "not_found")


def _foreign_flags(dd: str, project: str, doc_id: str, call: Dict[str, Any]) -> Dict[str, bool]:
    from . import origin
    return origin.flags_of(call, doc_id, _foreign_source(dd, doc_id), origin.Side(dd, project))


def _foreign_asset(dd: str, asset_id: Optional[str]) -> Optional[bytes]:
    if not asset_id:
        return None
    try:
        from ..vault.assets import AssetStore
        assets = AssetStore(dd)
        if not assets.exists(asset_id):
            return None
        with open(assets.path_for(asset_id), "rb") as fh:
            return fh.read()
    except Exception:  # noqa: BLE001
        return None


def read_project_call(S, project: str, doc_id: str, rng: Optional[str] = None,
                      max_turns: int = 200) -> Dict[str, Any]:
    """`service.get_call`'s answer for a call of a project that is NOT the open one, read from that
    project's log on a read-only connection (cg221): its stored summary, the person's ticks and title
    come from its own files. Opens no project bundle and starts nothing. The people are the names the
    call carries (the project's own people index is not consulted, as for a call in no project)."""
    from . import audio_transcript as AT, render as R, service, summary
    STATS["foreign_reads"] += 1
    dd = _foreign(project)
    call, text, aid = _foreign_doc(dd, doc_id)
    lines = R.parse_rendered(text)
    picked, more = service.pick_turns(lines, rng, max_turns)
    parts = []
    for p in call.get("participants") or []:
        if isinstance(p, dict) and p.get("name"):
            parts.append({"name": p["name"], "org": p.get("org"), "entity_id": None, "match": None})
    imp = call.get("imported_from") if isinstance(call.get("imported_from"), dict) else None
    started = call.get("started_at")
    title = titles_of(dd).get(doc_id) or call.get("title") or ""
    out: Dict[str, Any] = {
        "doc_id": doc_id, "source": None, "title": title, "format": call.get("format"),
        "started_at": started, "date": started, "date_day": (started or "")[:10] or None,
        "date_basis": None, "duration_s": call.get("duration_s"), "platform": call.get("platform"),
        "turns": call.get("turns"), "speakers": call.get("speakers"), "timed": call.get("timed", True),
        "participants": parts, "audio": call.get("audio") if isinstance(call.get("audio"), dict) else None,
        "partial": call.get("partial"), "imported_from": imp, "turns_total": len(lines), "range": rng or None,
        "can_treat_as_document": _foreign_flags(dd, project, doc_id, call)["can_treat_as_document"],
        "lines": picked, "more": more, "text_header": R.header_of(text), "project": project}
    if isinstance(call.get("recording"), dict):
        out["recording"] = call["recording"]
    if imp:
        info = AT.imported_info(_foreign_asset(dd, aid) or b"")
        if info and (info.get("summary") or info.get("action_items")):
            out["imported_summary"] = {"platform": info.get("platform"), "text": info.get("summary"),
                                       "action_items": info.get("action_items") or []}
    notes = R.parse_notes(text)
    if notes:
        out["notes"] = notes
    sm = summary.stored_in(Path(dd) / "call-summaries", doc_id)
    if sm:
        out["summary"] = {k: sm.get(k) for k in ("engine", "model", "created_at", "summary")}
        out["summary"]["notes"] = summary.render_notes(sm.get("summary") or {})
    return out


NOT_COMPARED_NOTE = ("Written on this Mac from the transcript alone: this project's documents were not compared, "
                     "because the project is not open. Open the project to compare them.")


def view_project_call(S, project: str, doc_id: str) -> Dict[str, Any]:
    """The summary route's answer (`summary.get` + `summary.view`) for a call of a project that is not
    the open one, without opening it: the stored summary, else the rules' own written from the
    transcript alone (no comparison with that project's documents, which would need it open), not
    stored; the person's ticks from that project's own files."""
    from . import summary
    dd = _foreign(project)
    _foreign_person_check(dd, project, doc_id, _foreign_doc(dd, doc_id)[0])
    got = read_project_call(S, project, doc_id, None, 2000)
    d = Path(dd) / "call-summaries"
    rec = summary.stored_in(d, doc_id)
    if rec is None:
        _call, text, _aid = _foreign_doc(dd, doc_id)
        ms = summary.memory_settings_at(Path(dd))
        rec = {"doc_id": doc_id, "engine": "rules", "model": None, "created_at": None, "stored": False,
               "summary": summary.rules_summary(S, doc_id, text, got["title"], ms["layout"],
                                                with_documents=False, call_date=got.get("date_day") or got.get("started_at"),
                                                partial=got.get("partial")),
               # cg222: say what was not done, so no difference shown is not read as "none found"
               "note": NOT_COMPARED_NOTE}
    out = dict(rec)
    theirs = got.get("imported_summary")
    th = {"platform": theirs.get("platform"), "summary": theirs.get("text"),
          "action_items": theirs.get("action_items")} if theirs else None
    out["view"] = summary.view_of(doc_id, got["title"], rec, rec.get("engine"), summary._read_ticks(d, doc_id),
                                  got.get("participants") or [], got.get("lines") or [], th, rec.get("note"))
    return out


def digest_project_call(S, project: str, doc_id: str) -> Dict[str, Any]:
    """The call's figures, decisions and action items for a call of a project that is not the open
    one. The comparison with THAT project's documents needs the project open, so it is left out and
    the answer says so (`documents_compared: false`) instead of reporting "no differences"."""
    from . import digest as D
    dd = _foreign(project)
    _call, text, _aid = _foreign_doc(dd, doc_id)
    _foreign_person_check(dd, project, doc_id, _call)
    out = D.call_digest(S, doc_id, text, None, with_documents=False)
    out["documents_compared"] = False
    return out


def view_unfiled(S, job_id: str) -> Dict[str, Any]:
    """The served summary of a call in no project: the rules' own, written from its kept transcript
    with nothing of any project read (no document comparison), or the other platform's."""
    from . import audio_transcript as AT, render as R, summary
    j, data, doc = _unfiled_doc(job_id)
    call = (doc.meta or {}).get("call") or {}
    lines = R.parse_rendered(doc.text or "")
    title = call.get("title") or j.get("call_title") or ""
    rec = summary.stored_unfiled(job_id)                     # cg279: written under the one app-wide choice
    if rec is None:
        rec = {"engine": "rules", "summary": summary.rules_summary(
            S, "@" + job_id, doc.text or "", title, "auto", with_documents=False,
            call_date=(call.get("started_at") or "")[:10] or None, partial=call.get("partial"))}
    parts = [p for p in call.get("participants") or [] if isinstance(p, dict)]
    theirs = AT.imported_info(data) if call.get("imported_from") else None
    done = _read_unfiled_ticks(j)
    pl = summary.plan(S, unfiled=True)
    note = None if pl["will_send"] or pl["code"] == "built-in" else pl["note"]
    out = summary.view_of("@" + job_id, title, rec, rec.get("engine"), done, parts, lines, theirs,
                          rec.get("note") or note)
    out["unfiled"] = True
    return out


def _ticks_file(j: Dict[str, Any]) -> Path:
    return sorting.kept_folder(j["id"]) / "ticks.json"


def _read_unfiled_ticks(j: Dict[str, Any]) -> Dict[str, bool]:
    try:
        obj = json.loads(_ticks_file(j).read_text(encoding="utf-8"))
    except (OSError, ValueError, sorting.SortError):
        return {}
    return {k: bool(v) for k, v in obj.items()} if isinstance(obj, dict) else {}


def tick_unfiled(S, job_id: str, item: str, done: bool) -> Dict[str, Any]:
    """Tick an action item of a call in no project: kept beside its kept transcript, and carried into
    the project when the call is filed (`carry_ticks`)."""
    from ..private_fs import write_private
    j, _data, _doc = _unfiled_doc(job_id)
    v = view_unfiled(S, job_id)
    if item not in {a["id"] for a in v.get("action_items") or []}:
        raise ValueError("this call has no such action item")
    t = _read_unfiled_ticks(j)
    t[item] = bool(done)
    write_private(_ticks_file(j), json.dumps(t))
    return {"doc_id": "@" + job_id, "item": item, "done": bool(done)}


def carry_ticks(S, job: Dict[str, Any], project: str, doc_id: str) -> None:
    """On filing: the person's ticks and title made while the call was unfiled follow it into the
    project. cg221: they MOVE - the kept copies are removed, so the call has one record of each (in
    the project), and a call taken out later brings back what it has then, not what it had before it
    was filed."""
    from ..private_fs import write_private
    from ..profile import resolve_read_profile
    from . import summary
    if job.get("title_edit"):
        dd = resolve_read_profile(project).data_dir
        ttl = titles_of(dd)
        ttl[doc_id] = job["title_edit"]
        write_private(_titles_path(dd), json.dumps(ttl, ensure_ascii=False))
        with jobs._LOCK:
            job.pop("title_edit", None)
        jobs._save(True)
    t = _read_unfiled_ticks(job)
    if not t:
        return
    d = Path(resolve_read_profile(project).data_dir) / "call-summaries"
    events = [{"item": k, "done": v, "at": int(time.time())} for k, v in t.items()]
    write_private(summary._ticks_path(d, doc_id), json.dumps({"doc_id": doc_id, "events": events}))
    try:
        _ticks_file(job).unlink()
    except (OSError, sorting.SortError):
        pass


def _own_of(project: str, doc_id: str) -> Tuple[Dict[str, bool], Optional[str]]:
    """What the person has put on a call of `project` (their ticks, their title), read BEFORE the call is
    forgotten, so that a call taken out brings it back with it."""
    from ..profile import resolve_read_profile
    from . import summary
    try:
        dd = resolve_read_profile(project).data_dir
        return summary._read_ticks(Path(dd) / "call-summaries", doc_id), titles_of(dd).get(doc_id)
    except Exception:  # noqa: BLE001
        return {}, None


def _bring_back(job: Dict[str, Any], own: Tuple[Dict[str, bool], Optional[str]]) -> None:
    """Put the ticks and title a call had in its project on the call's own record on the list - the
    only record it has now (replacing any older one)."""
    from ..private_fs import write_private
    ticks, title = own
    try:
        if ticks:
            write_private(_ticks_file(job), json.dumps(ticks))
        else:
            _ticks_file(job).unlink(missing_ok=True)
    except (OSError, sorting.SortError):
        _log.debug("could not keep the ticks of a call taken out", exc_info=True)
    with jobs._LOCK:
        if title:
            job["title_edit"] = title
        else:
            job.pop("title_edit", None)
    jobs._save(True)
