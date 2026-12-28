"""cg323 - a document once taken for a call is checked again.

The reader (`parsers.detect_ex`) learns to refuse schedules (cg210, cg281, cg285, cg291, cg292); a file
imported before that stays listed as a call for ever, because the mark of the old import
(`extraction_meta.call`) was never looked at again. This is the re-check: once per `parsers.READER_VERSION`
(kept per project in `derived/call_recheck.json`, with the other derived state), every stored call that
CAME FROM A FILE and whose original file is still stored is read again by today's reader; one that is no
longer a transcript is moved exactly as the person's "Not a call" moves it (`notcall.not_a_call`: the same
store writes and events, the same effect on summaries, the Calls list, the Overview and search), recorded
as done by the app (actor `canongraph-app`, reason `REASON`) and undoable ("It is a call").

ELIGIBLE: a call whose record has no `recording` / `audio` / `imported_from` / `at_your_word`, whose format
is not `audio` (recorded or transcribed here) or `imported` (an AI app's `call_import`), whose original
bytes are not marked "it is a call" (cg291 `inword`, by hash) and are still in the asset store.
NEVER TOUCHED: a recorded call, a confirmed call, an imported call, a call whose original is gone.

WHEN. One thread (`watch`), a look every `POLL_S` like the other background passes; never while a recording
or an import is running (`summary._busy_reason`, the import queue, the project's own import jobs) or under
memory pressure; one project at a time, the open one first (the others in name order); at most
`PASS_LIMIT` calls a pass (the rest at the next look, a cursor is kept); a file that cannot be read is
skipped and retried at the next version only. The sample project and a project that is not in the list of
projects (an archived one) are not looked at. A walled project is its own scope: the re-check never reads
across projects, so a wall changes nothing.

THE SUMMARY. "Not a call" removes a call's written summary, ticks and title (`forgetting.forget_document_files`)
and keeps them only in memory for this session's undo. The app moved this call unasked, so the re-check
keeps them in the project's folder (`call-recheck/<key>.json`) until the person undoes the move or the
document is forgotten, and the undo puts them back.
"""
from __future__ import annotations

import base64
import hashlib
import json
import logging
import os
import threading
import time
from pathlib import Path
from typing import Any, Dict, List, Optional

_log = logging.getLogger("canongraph")

NAME = "call_recheck"
PASS_LIMIT = 200
POLL_S = 60.0
QUIET_S = 60.0
ACTOR = "canongraph-app"
REASON = "the reader no longer takes this file for a call"
MAX_BYTES = 40_000_000
_RECORD_FORMATS = ("audio", "imported")

_LOCK = threading.RLock()
_WATCH: Dict[str, Any] = {}
_SEEN: Dict[str, Any] = {}
_MOVING: set = set()          # (data_dir, doc_id) being moved or undone: its kept file stays (cg327)


def _version() -> int:
    from . import parsers
    return int(parsers.READER_VERSION)


# -- the stored state ------------------------------------------------------------------------------

def _empty() -> Dict[str, Any]:
    return {"version": None, "cursor": None, "cursor_version": None, "moved": []}


def _read_state(store) -> Dict[str, Any]:
    from .. import derived
    got = derived.load_any(store, NAME)
    st = _empty()
    if got and isinstance(got[1], dict):
        st.update({k: got[1][k] for k in st if k in got[1]})
    if not isinstance(st["moved"], list):
        st["moved"] = []
    return st


def _write_state(store, st: Dict[str, Any]) -> bool:
    from .. import derived
    return derived.save(store, NAME, (0,), st)


def _state_file(name: str) -> Optional[Path]:
    try:
        from ..profile import resolve_read_profile
        return Path(resolve_read_profile(name).data_dir) / "derived" / f"{NAME}.json"
    except Exception:  # noqa: BLE001
        return None


def project_due(name: str) -> bool:
    """Is this project's re-check due, read from its state file without opening the project?"""
    p = _state_file(name)
    if p is None:
        return False
    try:
        view = json.loads(p.read_text(encoding="utf-8")).get("view") or {}
    except (OSError, ValueError, AttributeError):
        return True
    return view.get("version") != _version()


# -- what is eligible --------------------------------------------------------------------------------

def _original(S, doc_id: str, max_bytes: int = MAX_BYTES) -> Optional[bytes]:
    store = S._store()
    vs = store.document_versions(doc_id)
    aid = vs[-1].get("asset_id") if vs else None
    assets = S._asset_store()
    if not aid or assets is None or not assets.exists(aid):
        return None
    p = assets.path_for(aid)
    if os.path.getsize(p) > max_bytes:
        return None
    with open(p, "rb") as fh:
        data = fh.read()
    # cg327: the store is content-addressed; bytes that no longer match their hash (cut off, damaged,
    # half restored) are not the original, and a verdict on them would replace the call with a fragment
    if hashlib.sha256(data).hexdigest() != str(aid).rpartition(":")[2]:
        _log.warning("a call's stored original does not match its hash; the re-check leaves it alone")
        return None
    return data


def from_a_file(call: Dict[str, Any]) -> bool:
    """Does this call's record say it was read from a file (not recorded, imported or confirmed)?"""
    if call.get("format") in _RECORD_FORMATS:
        return False
    return not any(call.get(k) for k in ("recording", "audio", "imported_from", "at_your_word"))


def _file_name(doc: Dict[str, Any], doc_id: str) -> str:
    return os.path.basename(doc_id) or os.path.basename(str(doc.get("source") or "")) or "document"


def _key(doc_id: str) -> str:
    return hashlib.sha1(doc_id.encode("utf-8")).hexdigest()


def judge(S, doc: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    """None when this call is left alone (not eligible, original gone or unreadable, still a transcript),
    else {data, name, hash}: the file today's reader no longer takes for a call."""
    from . import inword, notcall, parsers, service
    from ..extract.registry import _effective_ext
    if not service.is_call(doc) or not from_a_file(doc["extraction_meta"]["call"]):
        return None
    doc_id = doc["doc_id"]
    try:
        data = _original(S, doc_id)
    except Exception:  # noqa: BLE001 - an unreadable original is skipped until the next version
        return None
    if not data:
        return None
    if inword.is_marked(data) or notcall.is_marked(data):
        return None                                   # the person has already said which it is
    try:                                              # a file over the limits is not opened, so nothing is known
        from ..extract.archive import check_zip_limits    # about it: the reader's "no transcript" is no verdict
        check_zip_limits(data, "file")
    except ValueError:
        return None
    name = _file_name(doc, doc_id)
    try:
        ext = _effective_ext(os.path.splitext(name)[1].lower(), data)
        tr, _refused = parsers.detect_ex(data, name, ext)
    except Exception:  # noqa: BLE001 - a file the reader cannot even open is not a verdict
        return None
    if tr is not None:
        return None
    try:                                              # can "It is a call" still read it? (a schedule's times of
        can = parsers.detect_ex(data, name, ext, force=True)[0] is not None   # day: yes; no turns at all: no)
    except Exception:  # noqa: BLE001
        can = False
    return {"data": data, "name": name, "hash": hashlib.sha256(data).hexdigest(), "can_undo": can}


# -- keeping the summary beside the project ------------------------------------------------------------

def _kept_path(S, doc_id: str) -> Optional[Path]:
    dd = getattr(S._resolved(), "data_dir", None)
    return Path(dd) / "call-recheck" / f"{_key(doc_id)}.json" if dd else None


def _keep(S, doc_id: str, beside: Dict[str, Any]) -> None:
    from ..private_fs import private_dir, write_private
    p = _kept_path(S, doc_id)
    if p is None or not beside:
        return
    rec = {"files": {k: base64.b64encode(v).decode("ascii") for k, v in (beside.get("files") or {}).items()},
           "title": beside.get("title")}
    if not rec["files"] and not rec["title"]:
        return
    try:
        private_dir(p.parent)
        write_private(str(p), json.dumps(rec))
    except OSError:
        _log.debug("could not keep a call's summary", exc_info=True)


def _kept(S, doc_id: str) -> Optional[Dict[str, Any]]:
    p = _kept_path(S, doc_id)
    try:
        rec = json.loads(p.read_text(encoding="utf-8")) if p else None
    except (OSError, ValueError):
        return None
    if not isinstance(rec, dict):
        return None
    dd = getattr(S._resolved(), "data_dir", None)
    return {"dir": dd, "title": rec.get("title"),
            "files": {k: base64.b64decode(v) for k, v in (rec.get("files") or {}).items()}}


def drop_kept(data_dir: Optional[str], doc_id: str, failed: Optional[list] = None) -> None:
    """The kept summary goes when the document is forgotten (forgetting.forget_document_files), but not
    by the forgetting inside the re-check's own move or undo (cg327: it is written BEFORE, so a crash
    in between loses nothing; the move or undo drops it itself once it is done).
    s4: `failed`, when given, gets "failed" appended for a step that could not finish (a file that would not
    go, a record that could not be read or rewritten), which is not the same as nothing being there."""
    if not data_dir:
        return
    from . import notcall
    if (str(data_dir), doc_id) not in notcall._HOLDING:      # the copy "Not a call" keeps while it works
        notcall.forget_undo(data_dir, doc_id)
        try:
            (Path(data_dir) / "call-recheck" / f"{_key(doc_id)}.held").unlink()
        except FileNotFoundError:
            pass
        except OSError:
            if failed is not None:
                failed.append("failed")
    if (str(data_dir), doc_id) in _MOVING:
        return
    for suffix in (".json", ".orig"):
        try:
            (Path(data_dir) / "call-recheck" / f"{_key(doc_id)}{suffix}").unlink()
        except FileNotFoundError:
            pass
        except OSError:
            if failed is not None:
                failed.append("failed")
    # cg327: its record goes too (a redacted document is not named again, nor offered an Undo)
    p = Path(data_dir) / "derived" / f"{NAME}.json"
    try:
        raw = json.loads(p.read_text(encoding="utf-8"))
        moved = raw["view"]["moved"]
        left = [m for m in moved if not (isinstance(m, dict) and m.get("doc_id") == doc_id)]
        if len(left) != len(moved):
            from ..private_fs import write_private
            raw["view"]["moved"] = left
            write_private(str(p), json.dumps(raw, separators=(",", ":")))
    except (FileNotFoundError, KeyError, TypeError):
        pass                                   # no record, or none of the shape that names a call
    except (OSError, ValueError):
        if failed is not None:
            failed.append("failed")


def _orig_path(data_dir: Optional[str], doc_id: str) -> Optional[Path]:
    """cg327: the original's bytes during a move only: the forgetting removes the stored file before the
    document is read again, so a crash in between would otherwise leave nothing to read it from."""
    return Path(data_dir) / "call-recheck" / f"{_key(doc_id)}.orig" if data_dir else None


# -- the move ----------------------------------------------------------------------------------------

def _as_app():
    from .. import server as S
    return S._REQUEST_ACTOR.set(ACTOR)


def _guard(S, doc_id: str):
    return (str(getattr(S._resolved(), "data_dir", "") or ""), doc_id)


def _there(S, doc_id: str) -> bool:
    try:
        return any(d["doc_id"] == doc_id for d in S._store().current_documents())
    except Exception:  # noqa: BLE001 - not known: keep the copy
        return False


def move(S, doc: Dict[str, Any], verdict: Dict[str, Any], now: Optional[float] = None,
         st: Optional[Dict[str, Any]] = None) -> Optional[Dict[str, Any]]:
    """Do what the person's "Not a call" does, as the app. The moved record, or None when it failed.
    cg327: with `st`, the record is written (`pending`) and the summary kept BEFORE the move, so a crash
    or a quit in the middle is finished at the next pass (`_reconcile`) and nothing is lost."""
    from . import notcall
    doc_id = doc["doc_id"]
    try:                                  # cg327: a new version imported since the verdict was not judged
        now_bytes = _original(S, doc_id)
    except Exception:  # noqa: BLE001
        now_bytes = None
    if not now_bytes or hashlib.sha256(now_bytes).hexdigest() != verdict["hash"]:
        return None
    beside = notcall._kept_beside(S, doc_id)
    rec = {"doc_id": doc_id, "name": verdict["name"], "hash": verdict["hash"], "by": "app",
           "reason": REASON, "at": time.time() if now is None else now, "seen": False, "undone": False,
           "can_undo": bool(verdict.get("can_undo"))}   # seen on a real file: Undo was offered and could not work
    if st is not None:
        st["moved"].append({**rec, "pending": True})
        _write_state(S._store(), st)
    _keep(S, doc_id, beside)
    g = _guard(S, doc_id)
    op = _orig_path(g[0] or None, doc_id)
    if st is not None and op is not None and verdict.get("data"):
        from ..private_fs import private_dir, write_private
        private_dir(op.parent)
        write_private(str(op), verdict["data"])
    _MOVING.add(g)
    tok = _as_app()
    try:
        out = notcall._not_a_call(S, doc_id)
    finally:
        S._REQUEST_ACTOR.reset(tok)
        _MOVING.discard(g)
    if op is not None and _there(S, doc_id):      # neither read again nor put back: these bytes are the only copy
        try:
            op.unlink()
        except OSError:
            pass
    notcall._UNDO.pop(notcall._key(S, doc_id), None)  # its in-session undo would restore a refused file as plain text
    ok = not out.get("error") and out.get("is_call") is False
    there = ok or _there(S, doc_id)
    if not ok and there:
        drop_kept(g[0] or None, doc_id)
    if st is not None:
        if there:                                 # else it stays pending: the next pass reads it again (`_reconcile`)
            st["moved"] = [m for m in st["moved"] if not (m.get("pending") and m["doc_id"] == doc_id)]
        if ok:
            st["moved"].append(rec)
        st["moved"] = st["moved"][-200:]
        _write_state(S._store(), st)
    return rec if ok else None


def _reconcile(S, st: Dict[str, Any]) -> bool:
    """cg327: finish a move a crash or a quit interrupted. The document is a document: the move was done
    (said, undoable). Still a call: it was not (the kept copy goes). Gone (forgotten, not yet read again):
    it is read again from its stored original, as the move would have. True when `st` changed."""
    from . import notcall, service
    pend = [m for m in st["moved"] if m.get("pending")]
    if not pend:
        return False
    store = S._store()
    for m in pend:
        doc_id = m["doc_id"]
        ems = next((d for d in store.current_documents() if d["doc_id"] == doc_id), None)
        op = _orig_path(getattr(S._resolved(), "data_dir", None), doc_id)
        if ems is None:
            data = None
            try:
                assets = S._asset_store()
                p = assets.path_for("asset:sha256:" + m["hash"]) if assets is not None else None
                for q in (p, op):
                    if q and os.path.isfile(q):
                        data = Path(q).read_bytes()
                        if hashlib.sha256(data).hexdigest() == m["hash"]:
                            break
                        data = None
            except Exception:  # noqa: BLE001
                data = None
            if data:
                notcall._mark(m["hash"], True)
                tok = _as_app()
                try:
                    notcall._ingest(S, m["name"], doc_id, data)
                finally:
                    S._REQUEST_ACTOR.reset(tok)
                ems = next((d for d in store.current_documents() if d["doc_id"] == doc_id), None)
        if ems is not None and not service.is_call(ems):
            m.pop("pending", None)
        elif ems is not None:
            st["moved"].remove(m)
            drop_kept(getattr(S._resolved(), "data_dir", None), doc_id)
        else:                               # still pending, its original bytes beside the project: a later
            _log.warning("a call the re-check was moving could not be read again from its original")
            continue                        # version that can read the file brings it back
        if op is not None:
            try:
                op.unlink()
            except OSError:
                pass
    return True


def busy(S=None) -> Optional[str]:
    """Why nothing runs now: a recording, an import (calls, files), memory pressure."""
    from .. import idle                      # cg325: the one rule, with the import queue and the project's jobs
    return idle.busy_reason(S)


def check_project(S, limit: int = PASS_LIMIT, now: Optional[float] = None, stop=None) -> Dict[str, Any]:
    """One pass over the open (bound) project: at most `limit` calls, resumed from a cursor. Stamps the
    version when the whole list has been looked at."""
    from . import service
    ver = _version()
    with _LOCK:
        st = _read_state(S._store())
        if _reconcile(S, st):
            _write_state(S._store(), st)
        if st["version"] == ver:
            return {"checked": 0, "moved": 0, "done": True, "ran": False}
        cursor = st["cursor"] if st["cursor_version"] == ver else None
        docs = [d for d in service.person_call_documents(S._store(), getattr(S._resolved(), "name", None)) if cursor is None or d["doc_id"] > cursor]
        checked = moved = 0
        stopped = None
        last = cursor
        finished = True
        for d in docs:
            if checked >= limit:
                finished, stopped = False, "limit"
                break
            if stop is not None and stop():
                finished, stopped = False, "stopped"
                break
            why = busy(S)
            if why:
                finished, stopped = False, why
                break
            checked += 1
            prev, last = last, d["doc_id"]
            verdict = judge(S, d)
            if verdict is None:
                continue
            st.update(cursor=prev, cursor_version=ver)     # a crash during the move looks at this one again
            try:
                rec = move(S, d, verdict, now, st)
            except Exception:  # noqa: BLE001 - cg327: one document's failure is skipped until the next version
                _log.warning("the call re-check could not move one document", exc_info=True)
                _reconcile(S, st)            # its pending record: finished or dropped as it now stands
                rec = None
            if rec is not None:
                moved += 1
                st.update(cursor=last, cursor_version=ver)
                _write_state(S._store(), st)
        if finished:
            st.update(version=ver, cursor=None, cursor_version=None)
        else:
            st.update(cursor=last, cursor_version=ver)
        _write_state(S._store(), st)
        return {"checked": checked, "moved": moved, "done": finished, "ran": True, "stopped": stopped}


def project_order(S) -> List[str]:
    from .. import profile as P, sample
    try:
        names = [n for n in P.list_profiles() if not sample.is_sample_name(n)]
    except Exception:  # noqa: BLE001
        return []
    try:
        active = S._active_name()
    except Exception:  # noqa: BLE001
        active = None
    return ([active] if active in names else []) + [n for n in names if n != active]


def run_once(S, stop=None, gate: bool = False) -> Dict[str, Any]:
    """One look: the first project (the open one first) whose re-check is due gets one bounded pass.
    `gate` (the scheduler's own looks): the pass takes the shared turn (`idle.turn`)."""
    if busy() is not None:
        return {"did": None, "reason": "busy"}
    for name in project_order(S):
        if not project_due(name):
            continue
        tk = None
        if gate:
            from .. import idle
            tk = idle.turn("recheck", S)
            if tk is None:
                return {"did": None, "reason": "waiting"}
        try:
            with S._bind_profile(name):
                out = check_project(S, stop=stop)
        finally:
            if tk is not None:
                tk.release()
        return {"did": name, **out}
    return {"did": None, "reason": "idle"}


def _quiet(S) -> bool:
    """The open project's log has not moved for QUIET_S (the pass starts after an import settles)."""
    try:
        from ..glossary import _sig
        store = S._store()
        sig = (id(store), _sig(store))
    except Exception:  # noqa: BLE001
        return False
    now = time.time()
    if _SEEN.get("sig") != sig:
        _SEEN.update(sig=sig, since=now)
        return False
    return now - _SEEN.get("since", now) >= QUIET_S


def watch(S) -> None:
    """The desktop engine's scheduler: one thread, a look every POLL_S, after the log has gone quiet."""
    if _WATCH.get("thread"):
        return
    stop = threading.Event()

    def loop():
        from .. import bgpriority
        bgpriority.mark()
        bgpriority.never_create()
        while not stop.wait(POLL_S):
            try:
                if _quiet(S):
                    run_once(S, stop=stop.is_set, gate=True)
            except Exception:  # noqa: BLE001 - try again next time
                _log.debug("call re-check", exc_info=True)
    _WATCH["stop"] = stop
    _WATCH["thread"] = threading.Thread(target=loop, name="cg-call-recheck", daemon=True)
    _WATCH["thread"].start()


def stop_watch(wait: float = 5.0) -> None:
    t, ev = _WATCH.pop("thread", None), _WATCH.pop("stop", None)
    if ev is not None:
        ev.set()
    if t is not None and t.is_alive() and t is not threading.current_thread():
        t.join(wait)


# -- what the Calls screen says, and the undo -----------------------------------------------------------

def notice(S, project: Optional[str] = None) -> Dict[str, Any]:
    """{moved: [{doc_id, name}], line}: what the re-check moved that the person has not yet seen."""
    with S._bind_profile(project):
        st = _read_state(S._store())
        rows = [{"doc_id": m["doc_id"], "name": m["name"], "can_undo": bool(m.get("can_undo"))} for m in st["moved"]
                if not m.get("seen") and not m.get("undone") and not m.get("pending")]
    return {"moved": rows, "line": line([r["name"] for r in rows])}


def _unseen_in_file(name: str, include_seen: bool = False) -> List[Dict[str, Any]]:
    p = _state_file(name)
    try:
        view = json.loads(p.read_text(encoding="utf-8")).get("view") or {}
    except (OSError, ValueError, AttributeError):
        return []
    return [m for m in view.get("moved") or [] if isinstance(m, dict) and (include_seen or not m.get("seen")) and not m.get("undone")
            and not m.get("pending")]


def _visible_order(S) -> List[str]:
    """cg327: the projects of `project_order` this caller may read (a credential pinned to one project
    sees and dismisses that project's line only, as the Calls list does)."""
    from . import calllist
    try:
        vis = set(calllist.visible_projects()[0])
    except Exception:  # noqa: BLE001
        return []
    return [n for n in project_order(S) if n in vis]


def notice_all(S, include_seen: bool = False) -> Dict[str, Any]:
    """The same for every project of the Calls screen (read from each project's state file, none opened).

    cg331: with `include_seen` the rows also list what the person already dismissed (each says `seen`), so the
    Documents screen can still offer "This is a call"; the one line is said only for what is not yet seen."""
    rows = []
    for n in _visible_order(S):
        for m in _unseen_in_file(n, include_seen):
            r = {"doc_id": m["doc_id"], "name": m["name"], "project": n, "can_undo": bool(m.get("can_undo"))}
            if include_seen:
                r["seen"] = bool(m.get("seen"))
            rows.append(r)
    fresh = [r["name"] for r in rows if not r.get("seen")]
    return {"moved": rows, "line": line(fresh)}


def dismiss_all(S) -> Dict[str, Any]:
    for n in _visible_order(S):
        if _unseen_in_file(n):
            dismiss(S, n)
    return {"moved": []}


def line(names: List[str]) -> Optional[str]:
    if not names:
        return None
    if len(names) == 1:
        return f"1 document was listed as a call by mistake and is now a document again: {names[0]}."
    shown = ", ".join(names[:3]) + (f" and {len(names) - 3} more" if len(names) > 3 else "")
    return f"{len(names)} documents were listed as calls by mistake and are now documents again: {shown}."


def dismiss(S, project: Optional[str] = None) -> Dict[str, Any]:
    """The person has seen the line: it is not said again."""
    with S._bind_profile(project), _LOCK:
        st = _read_state(S._store())
        for m in st["moved"]:
            if not m.get("pending"):        # cg327: a move still being finished is said when it is done
                m["seen"] = True
        _write_state(S._store(), st)
    return {"moved": []}


def undo(S, doc_id: str, project: Optional[str] = None) -> Dict[str, Any]:
    """"It is a call": the moved document is read as a call again, at the person's word (so no later
    pass moves it again), with its summary, ticks and title as they were."""
    from . import inword, notcall, service
    with S._bind_profile(project), _LOCK:
        store = S._store()
        st = _read_state(store)
        rec = next((m for m in reversed(st["moved"]) if m["doc_id"] == doc_id and not m.get("undone")
                    and not m.get("pending")), None)
        if rec is None:
            return {"error": "nothing to undo for this document", "code": "no_undo"}
        data = _original(S, doc_id)
        if not data or hashlib.sha256(data).hexdigest() != rec["hash"]:
            return {"error": "The file is not stored any more, so it cannot be read as a call again.",
                    "code": "restore_failed"}
        kept = _kept(S, doc_id)
        g = _guard(S, doc_id)
        _MOVING.add(g)                      # cg327: the forgetting below leaves the kept copy until this is done
        try:
            notcall._mark(rec["hash"], False)
            inword.mark(data)
            S.forget_document(doc_id, cascade=True)
            res = notcall._ingest(S, rec["name"], doc_id, data)
            ems = next((d for d in store.current_documents() if d["doc_id"] == doc_id), None)
            if not res.get("extracted") or ems is None or not service.is_call(ems):
                inword.unmark(data)
                notcall._mark(rec["hash"], True)
                S.forget_document(doc_id, cascade=True)
                notcall._ingest(S, rec["name"], doc_id, data)
                return {"error": res.get("reason") or "The file could not be read as a call.",
                        "code": "restore_failed"}
            if kept:
                notcall._put_back_beside(S, doc_id, kept)
        finally:
            _MOVING.discard(g)
        drop_kept(g[0] or None, doc_id)
        rec["undone"] = True
        _write_state(store, st)
    return {"doc_id": doc_id, "is_call": True, "restored": True}


# -- REST ----------------------------------------------------------------------------------------------

def routes():
    import asyncio
    from starlette.requests import Request
    from starlette.responses import JSONResponse
    from starlette.routing import Route
    from . import rest as R

    async def rest_get(request: Request):
        from .. import server as S
        return JSONResponse(await asyncio.to_thread(notice_all, S, request.query_params.get("all") in ("1", "true")))

    async def rest_dismiss(request: Request):
        from .. import server as S
        R._write_guard(S)
        await S._rest_body(request)
        return JSONResponse(await asyncio.to_thread(dismiss_all, S))

    async def rest_undo(request: Request):
        from .. import server as S
        R._write_guard(S)
        body = await S._rest_body(request)
        cid = body.get("id")
        if not isinstance(cid, str) or not cid.strip():
            raise S._RestError(400, "'id' is required")
        proj = R._acting_project(S, body.get("project") if isinstance(body.get("project"), str) else None)
        out = await asyncio.to_thread(undo, S, cid.strip(), proj)
        if out.get("error"):
            raise S._RestError(404 if out.get("code") == "no_undo" else 422, out["error"])
        return JSONResponse(out)

    return [Route("/v1/calls/recheck", rest_get, methods=["GET"]),
            Route("/v1/calls/recheck/dismiss", rest_dismiss, methods=["POST"]),
            Route("/v1/calls/recheck/undo", rest_undo, methods=["POST"])]
