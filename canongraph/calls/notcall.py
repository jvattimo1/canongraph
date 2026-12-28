"""cg208 — "This is not a call": a document the reader took for a call (an agenda, a plan, a note
laid out like one) goes back to being an ordinary document of the project.

    not_a_call(S, doc_id)   the call record goes (the engine's own forgetting: its text, its facts only
                            it supported, its summary, voice prints and attendee links, search
                            entries); the same file is read again as an ordinary document under the
                            same id. The file's hash is remembered in that project's folder, so
                            reading it again there (the same file dropped again, the other import
                            path) does not make a call of it again; another project is unaffected.
    undo(S, doc_id)         within this session: the call comes back as it was.

A call made from a recording or imported from another platform has no file of its own to re-read
(its stored file is a transcript record): it becomes an ordinary text document made from the call's
text (`<name>.txt`). A call's waiting record (imported, or a recording filed from To sort) goes too
when no other project holds it, so it is not listed in To sort again (cg210).
"""
from __future__ import annotations

import copy
import hashlib
import json
import os
import shutil
import threading
from pathlib import Path
from typing import Any, Dict, List, Optional

from ..private_fs import private_dir, write_private
from . import audio_transcript as AT, jobs, service, sorting

MAX_UNDO_BYTES = 20_000_000
_UNDO: Dict[str, Dict[str, Any]] = {}
_LOCK = threading.Lock()


def _list_path() -> Path:
    """cg210: the list lives in the OPEN project's own folder (the one being read into), so "not a
    call" in one project never stops the same bytes being a call in another, and the list goes with
    the project when it is deleted. Mac-wide only when the engine has no project folder."""
    import sys
    S = sys.modules.get("canongraph.server")
    try:
        dd = getattr(S._resolved(), "data_dir", None) if S is not None else None
    except Exception:  # noqa: BLE001 - an unresolvable profile reads as "no project folder"
        dd = None
    return Path(dd) / "not-calls.json" if dd else jobs.queue_dir() / "not-calls.json"


def _hashes() -> List[str]:
    try:
        v = json.loads(_list_path().read_text(encoding="utf-8"))
        return [h for h in v if isinstance(h, str)] if isinstance(v, list) else []
    except (OSError, ValueError):
        return []


def is_marked(data: bytes) -> bool:
    """Was this exact file said not to be a call? (Read by the extractor, in any process.)"""
    hs = _hashes()
    return bool(hs) and hashlib.sha256(data).hexdigest() in hs


def _mark(h: str, on: bool) -> None:
    with _LOCK:
        hs = [x for x in _hashes() if x != h]
        if on:
            hs.append(h)
        private_dir(_list_path().parent)
        write_private(_list_path(), json.dumps(hs[-2000:]))


def _original(S, doc_id: str, call: Dict[str, Any], text: str):
    """(bytes, file name to read them under, was_record) of the call's source."""
    fmt = call.get("format")
    record = fmt in ("audio", "imported")
    store = S._store()
    vs = store.document_versions(doc_id)
    aid = vs[-1].get("asset_id") if vs else None
    assets = S._asset_store()
    data = None
    if aid and assets is not None and assets.exists(aid):
        with open(assets.path_for(aid), "rb") as fh:
            data = fh.read()
    base = os.path.basename(doc_id) or "document"
    if record or data is None:
        return text.encode("utf-8"), (base + ".txt"), True, (data, base + ".transcript.json" if record else base)
    return data, base, False, (data, base)


def _project_job(S, doc_id: str):
    default = getattr(S._resolved(), "name", None)
    jobs.refresh()
    for j in list(jobs._JOBS.values()):
        for f in j.get("filed") or []:
            if f.get("doc_id") == doc_id and f.get("project") == default:
                return j
    return None


def _ingest(S, name: str, doc_id: str, data: bytes) -> Dict[str, Any]:
    import uuid
    from . import jobs as J
    folder = J.queue_dir() / f"notcall-{uuid.uuid4().hex[:10]}"
    private_dir(folder)
    path = str(folder / name)
    try:
        write_private(path, data)
        return S.ingest_own_file(path, doc_id)
    finally:
        shutil.rmtree(folder, ignore_errors=True)


MISSING = ("This call is not in {where} any more. It may have been moved or taken out. "
           "Reload the Calls list and open it again.")


def _where(S, project: Optional[str]) -> str:
    return f"the project “{project}”" if project else "this project"


def _key(S, doc_id: str) -> str:
    """cg281: the undo of a call is kept per project (the same id can be a call in two)."""
    return f"{getattr(S._resolved(), 'name', '')}\x00{doc_id}"


def forget_undo(data_dir: str, doc_id: str) -> None:
    """The person's own forgetting of a document takes the undo of its move too: nothing brings it back."""
    for k in [k for k, rec in list(_UNDO.items()) if k.endswith("\x00" + doc_id) and rec.get("dir") == str(data_dir)]:
        _UNDO.pop(k, None)


def not_a_call(S, doc_id: str, project: Optional[str] = None) -> Dict[str, Any]:
    """cg281: `project` names the call's own project when it is not the open one: the work is done
    in THAT project (its store, its not-a-call list, its undo), the open project is not switched."""
    with S._bind_profile(project):
        return _not_a_call(S, doc_id, project)


def undo(S, doc_id: str, project: Optional[str] = None) -> Dict[str, Any]:
    with S._bind_profile(project):
        return _undo(S, doc_id)


def _kept_beside(S, doc_id: str) -> Dict[str, Any]:
    """cg285: what the person made of the call beside the store (its summary, their ticks, their title):
    the engine's forgetting removes them, so the undo has to put them back as they were."""
    dd = getattr(S._resolved(), "data_dir", None)
    if not dd:
        return {}
    from . import calllist, summary
    d = Path(dd) / "call-summaries"
    files = {}
    for p in (d / f"{summary._key(doc_id)}.json", summary._ticks_path(d, doc_id)):
        try:
            files[p.name] = p.read_bytes()
        except OSError:
            pass
    from . import origin                         # cg378: the person's call/document switch goes with the forget too
    return {"dir": dd, "files": files, "title": calllist.titles_of(dd).get(doc_id),
            "switch": origin.overrides_of(dd).get(doc_id)}


def _put_back_beside(S, doc_id: str, kept: Optional[Dict[str, Any]]) -> None:
    if not kept or not kept.get("dir"):
        return
    from . import calllist, summary
    try:
        d = Path(kept["dir"]) / "call-summaries"
        if kept.get("files"):
            private_dir(d)
        for name, data in (kept.get("files") or {}).items():
            write_private(str(d / name), data)
        if kept.get("title"):
            titles = calllist.titles_of(kept["dir"])
            titles[doc_id] = kept["title"]
            write_private(calllist._titles_path(kept["dir"]), json.dumps(titles, ensure_ascii=False))
        if kept.get("switch") in ("calls", "documents"):
            from . import origin
            origin._put(kept["dir"], doc_id, kept["switch"])
        summary.note_counts(S, doc_id)
    except OSError:
        pass


def _not_a_call(S, doc_id: str, project: Optional[str] = None) -> Dict[str, Any]:
    doc = S._store().get_document(doc_id)
    ems = next((d for d in S._store().current_documents() if d["doc_id"] == doc_id), None) if doc else None
    if ems is None:
        return {"error": MISSING.format(where=_where(S, project)), "code": "not_found"}
    if not service.is_call(ems):
        return {"error": "This is already an ordinary document, not a call. Reload the Calls list.", "code": "not_a_call"}
    call = ems["extraction_meta"]["call"]
    data, name, was_record, original = _original(S, doc_id, call, doc.get("text") or "")
    if not was_record:            # looked at before anything is forgotten: a file over the limits can be
        try:                      # read neither as a document nor, afterwards, as the call it was
            from ..extract.archive import check_zip_limits
            check_zip_limits(data, "file")
        except ValueError as e:
            return {"error": str(e), "code": "not_readable"}
    h = hashlib.sha256(data).hexdigest()
    beside = _kept_beside(S, doc_id)
    # forgetting the call removes its stored file: until the document is there again this is the only copy
    try:
        only_copy = _hold(S, doc_id, original[0] or data)
    except OSError:
        return {"error": NOT_HELD, "code": "not_kept"}
    _mark(h, True)
    out = _forget_held(S, doc_id)
    if isinstance(out, dict) and out.get("error"):
        _mark(h, False)
        _let_go(S, doc_id, only_copy)
        return {"error": str(out["error"]), "code": "remove_failed"}
    job = _project_job(S, doc_id)
    saved = None
    if job is not None:
        # cg210: the call's waiting record goes with it (an imported call, and a recording filed
        # from To sort alike): with no other project left it is not put back in To sort as a call.
        # Undo puts the record and its kept transcript back as they were.
        default = getattr(S._resolved(), "name", None)
        try:
            kept = sorting.kept_path(job).read_bytes()
        except (OSError, sorting.SortError):
            kept = None
        saved = {"job": copy.deepcopy(job), "kept": kept}
        with jobs._LOCK:
            rest = [f for f in job.get("filed") or []
                    if not (f.get("doc_id") == doc_id and f.get("project") == default)]
            if rest:                                   # still a call in another project
                job["filed"] = rest
                job.update(doc_id=rest[0]["doc_id"], profile=rest[0]["project"])
            else:
                jobs.remove(job["id"])
        if not rest:
            shutil.rmtree(sorting.kept_folder(job["id"]), ignore_errors=True)
        jobs._save(True)
    res = _read_again(S, name, doc_id, data)
    if not res.get("extracted"):
        # the document could not be read as one either: put the call back rather than lose the file
        _mark(h, False)
        _read_again(S, original[1], doc_id, original[0] or data)
        _restore_job(saved)
        _put_back_beside(S, doc_id, beside)
        if not _let_go(S, doc_id, only_copy):
            _UNDO[_key(S, doc_id)] = {"dir": str(getattr(S._resolved(), "data_dir", "") or ""), "data": original[0], "name": original[1], "hash": h, "job": saved,
                                      "beside": beside, "held": only_copy}
            return {"error": NOT_BACK.format(path=only_copy),
                    "code": "not_restored", "undo": True}
        return {"error": res.get("reason") or "the file could not be read as a document",
                "code": "not_readable"}
    _let_go(S, doc_id, only_copy)
    undo = len(original[0]) <= MAX_UNDO_BYTES
    if undo:
        _UNDO[_key(S, doc_id)] = {"dir": str(getattr(S._resolved(), "data_dir", "") or ""), "data": original[0], "name": original[1], "hash": h, "job": saved,
                                "beside": beside}
    return {"doc_id": doc_id, "title": call.get("title"), "is_call": False, "undo": undo,
            "message": ("It is now an ordinary document of this project; the call, its summary, "
                        "speakers and attendee links made from it are gone.")}


NOT_BACK = ("The file could not be read again just now, as a document or as the call it was (is the disk "
            "full?). Nothing is lost: choose Undo to try again. A copy of the file is in {path}.")


NOT_HELD = ("Nothing was changed: a copy of the file could not be kept while it is read again (is the disk full?). "
            "Free some space and try again.")
_HOLDING: set = set()            # (data_dir, doc_id) being taken out right now: its held copy stays


def _hold(S, doc_id: str, data: bytes) -> str:
    """A copy of the call's file beside the project while it is taken out and read again. Raises
    OSError when it cannot be written: nothing may be forgotten then."""
    from . import recheck
    root = getattr(S._resolved(), "data_dir", None)
    if not root:
        raise OSError("no project folder")
    d = Path(root) / "call-recheck"
    p = d / f"{recheck._key(doc_id)}.held"
    private_dir(d)
    write_private(str(p), data)
    return str(p)


def _forget_held(S, doc_id: str) -> Any:
    """The forgetting inside this move: the held copy stays (a person's own forgetting takes it too)."""
    g = (str(getattr(S._resolved(), "data_dir", "") or ""), doc_id)
    _HOLDING.add(g)
    try:
        return S.forget_document(doc_id, cascade=True)
    finally:
        _HOLDING.discard(g)


def _read_again(S, name: str, doc_id: str, data: bytes) -> Dict[str, Any]:
    """`_ingest`, with an error it raises told like one it returns: what follows puts things back."""
    try:
        return _ingest(S, name, doc_id, data)
    except Exception as e:  # noqa: BLE001
        return {"extracted": False, "reason": f"the file could not be read again ({type(e).__name__})"}


def _let_go(S, doc_id: str, held: Optional[str]) -> bool:
    """Is the document there? Only then does the held copy go."""
    from . import recheck
    if not recheck._there(S, doc_id):
        return False
    if held:
        try:
            os.unlink(held)
        except OSError:
            pass
    return True


def _restore_job(saved: Optional[Dict[str, Any]]) -> None:
    """The call's waiting record and its kept transcript back as they were."""
    if saved is None:
        return
    j = saved["job"]
    try:
        if saved.get("kept") is not None:
            private_dir(sorting.kept_folder(j["id"]))
            write_private(sorting.kept_path(j), saved["kept"])
        jobs.restore(j)
        jobs._save(True)
    except (OSError, sorting.SortError):
        pass


def _undo(S, doc_id: str) -> Dict[str, Any]:
    rec = _UNDO.get(_key(S, doc_id))        # it goes only once the call is back: a second try must work
    if rec is None:
        return {"error": "nothing to undo for this document in this session", "code": "no_undo"}
    _mark(rec["hash"], False)
    try:
        rec["held"] = _hold(S, doc_id, rec["data"])
    except OSError:
        return {"error": NOT_HELD, "code": "not_kept"}
    _forget_held(S, doc_id)
    res = _read_again(S, rec["name"], doc_id, rec["data"])
    if not res.get("extracted"):
        return {"error": res.get("reason") or "the call could not be restored", "code": "restore_failed"}
    _UNDO.pop(_key(S, doc_id), None)
    _let_go(S, doc_id, rec.get("held"))
    _restore_job(rec.get("job"))
    _put_back_beside(S, doc_id, rec.get("beside"))
    return {"doc_id": doc_id, "is_call": True, "restored": True}
