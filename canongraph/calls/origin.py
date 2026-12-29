"""cg378 - a call is only what was recorded in the app or deliberately brought in as a call.

A recording that merely arrived with documents (a folder import, a watched folder, a drop on
Documents, an AI app's `ingest_file`) is transcribed and kept like every transcribed recording, with its
call record, but it is not listed as a call. Every transcription job carries an `origin`:

    recorded    a live recording made in the app (a session job)
    calls       a file added on the Calls screen (or filed from its not-filed list), or `call_import`
    documents   everything else

The origin is written into the stored transcript record when it is made, and `render.meta_of` copies it
(and the recorded-here marker) to the TOP of the call record, where nothing can drop it.

ONE PREDICATE decides "is this a call for the person": the call record is present AND the effective
origin is not `documents` (`is_person_call`). The effective origin is, in this order:

  1. the person's own switch: `call-origin.json` in the project's data folder, `{doc_id: "calls" |
     "documents"}`, like `call-titles.json` (an atomic write under a lock);
  2. the origin stored in the record;
  3. for older data with no origin: an older recording FILE the person never acted on (format `audio`,
     no recording, no import, source `<name>.transcript.json`, and no title typed, action item ticked or
     speaker named, and not filed by hand from the not-filed list) is `documents`; all else is `calls`.
     Decided at read time; nothing is rewritten.

Switching either way writes ONLY the side file. Nothing is forgotten, re-read or deleted: notes, pins,
corrections, the summary, ticks, voice prints, proposals and graph facts all stay. The summary of a
transcript that is a document at the moment is simply not shown or refreshed.

PRIVACY: `service.call_documents` still covers EVERY document with a call record, whatever its origin
or switch, so call text stays away from a model in a "no model" project. Only what a person sees as
calls (the lists, follow-ups, week, summaries) uses `service.person_call_documents`.
"""
from __future__ import annotations

import json
import os
import threading
from pathlib import Path
from typing import Any, Dict, Optional, Set, Tuple

from ..private_fs import write_private

RECORDED, CALLS, DOCUMENTS = "recorded", "calls", "documents"
_FILE_SUFFIX = ".transcript.json"
_RECORDED_PLATFORM = "Recorded on this Mac"
FILE_NAME = "call-origin.json"
_LOCK = threading.Lock()              # one writer of the side file at a time (this process)


def job_origin(j: Dict[str, Any]) -> str:
    """The origin of a transcription job. A job made before cg378 has none: a live-recording session
    is `recorded`, everything else is `calls` (it was a call before this change). Only jobs made by the
    new code say `documents`."""
    o = j.get("origin")
    if o in (RECORDED, CALLS, DOCUMENTS):
        return o
    return RECORDED if j.get("session") else CALLS


def is_documents_job(j: Dict[str, Any]) -> bool:
    return job_origin(j) == DOCUMENTS


# ── the person's switch: a side file ────────────────────────────────────────────────────────

def path_of(data_dir: str) -> Path:
    return Path(data_dir) / FILE_NAME


def overrides_of(data_dir: Optional[str]) -> Dict[str, str]:
    if not data_dir:
        return {}
    try:
        obj = json.loads(path_of(data_dir).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    if not isinstance(obj, dict):
        return {}
    return {k: v for k, v in obj.items() if isinstance(k, str) and v in (CALLS, DOCUMENTS)}


LOCK_NAME = "call-origin.lock"


class SideFileUnreadable(OSError):
    """The side file exists but cannot be read as a table of switches: it is left exactly as it is."""


class _side_lock:
    """One writer of the side file at a time: a thread lock for this process and an flock on a file
    beside it for every other process (the same pattern as the claims file and the transcription queue;
    where there is no flock the thread lock still holds)."""
    def __init__(self, data_dir: str):
        self.dir, self.fh = data_dir, None

    def __enter__(self):
        _LOCK.acquire()
        try:
            from canongraph import osport as fcntl
            self.fh = open(Path(self.dir) / LOCK_NAME, "a+")
            fcntl.flock(self.fh.fileno(), fcntl.LOCK_EX)
        except (OSError, ImportError, AttributeError):
            if self.fh is not None:
                self.fh.close()
            self.fh = None
        return self

    def __exit__(self, *exc):
        try:
            if self.fh is not None:
                try:
                    from canongraph import osport as fcntl
                    fcntl.flock(self.fh.fileno(), fcntl.LOCK_UN)
                finally:
                    self.fh.close()
        finally:
            _LOCK.release()
        return False


def _read_strict(data_dir: str) -> Dict[str, Any]:
    """The side file as it is, for a read-change-write. A missing file is empty; one that does not
    parse as a table is an error (it is never written over with fewer entries)."""
    try:
        raw = path_of(data_dir).read_text(encoding="utf-8")
    except FileNotFoundError:
        return {}
    except OSError as e:
        raise SideFileUnreadable("unreadable") from e
    try:
        obj = json.loads(raw)
    except ValueError as e:
        raise SideFileUnreadable("corrupt") from e
    if not isinstance(obj, dict):
        raise SideFileUnreadable("corrupt")
    return obj


def _put(data_dir: str, doc_id: str, want: str) -> None:
    with _side_lock(data_dir):
        cur = _read_strict(data_dir)
        cur[doc_id] = want
        write_private(path_of(data_dir), json.dumps(cur, ensure_ascii=False))


def drop(data_dir: Optional[str], doc_id: str, failed: Optional[list] = None) -> bool:
    """A removed document's switch leaves the side file (the next file of that name starts clean). A
    missing file is left alone. Never raises. s4: `failed`, when given, gets "failed" appended when the
    file is there but could not be read or rewritten (not the same as nothing to drop)."""
    if not data_dir or not doc_id or not path_of(data_dir).exists():
        return False
    try:
        with _side_lock(data_dir):
            cur = _read_strict(data_dir)
            if doc_id not in cur:
                return False
            del cur[doc_id]
            write_private(path_of(data_dir), json.dumps(cur, ensure_ascii=False))
            return True
    except Exception:  # noqa: BLE001 - the forget goes on
        if failed is not None:
            failed.append("failed")
        return False


class Side:
    """What the predicate needs from one project's side files, read ONCE per project per list build
    (not once per row): the switches, the typed titles, the ticks that exist, the calls filed by hand."""

    def __init__(self, data_dir: Optional[str], project: Optional[str] = None):
        self.dir = data_dir
        self.project = project
        self.over = overrides_of(data_dir)
        self._titles: Optional[Dict[str, str]] = None
        self._ticks: Optional[Set[str]] = None
        self._marks: Optional[Set[str]] = None
        self._filed: Optional[Set[Tuple[str, str]]] = None

    def titles(self) -> Dict[str, str]:
        if self._titles is None:
            from . import calllist
            self._titles = calllist.titles_of(self.dir) if self.dir else {}
        return self._titles

    def has_ticks(self, doc_id: str) -> bool:
        if not self.dir:
            return False
        from . import summary
        return summary._ticks_path(Path(self.dir) / "call-summaries", doc_id).name in self._summary_files()

    def has_summary(self, doc_id: str) -> bool:
        """A summary file exists for the call (made on request or by the catch-up; not a sign the person acted)."""
        if not self.dir:
            return False
        from . import summary
        return f"{summary._key(doc_id)}.json" in self._summary_files()

    def _summary_files(self) -> Set[str]:
        if self._ticks is None:
            try:
                self._ticks = set(os.listdir(Path(self.dir) / "call-summaries"))
            except OSError:
                self._ticks = set()
        return self._ticks

    def has_marks(self, doc_id: str) -> bool:
        """The person set or dropped an action item of this call in the follow-ups (the marks file is
        read once)."""
        if not self.dir:
            return False
        if self._marks is None:
            self._marks = set()
            try:
                obj = json.loads((Path(self.dir) / "call-summaries" / "_since_marks.json").read_text(encoding="utf-8"))
                if isinstance(obj, dict):
                    self._marks = {k for k, v in obj.items() if v}
            except (OSError, ValueError):
                pass
        return doc_id in self._marks

    def filed_by_hand(self, doc_id: str) -> bool:
        if self._filed is None:
            from . import jobs
            jobs.refresh()                  # an engine that has not listed the jobs yet loads them first
            seen: Set[Tuple[str, str]] = set()
            with jobs._LOCK:
                for j in jobs._JOBS.values():
                    for f in j.get("filed") or []:
                        seen.add((f.get("project"), f.get("doc_id")))
            self._filed = seen
        if self.project is None:
            return any(d == doc_id for _, d in self._filed)
        return (self.project, doc_id) in self._filed


def _file_candidate(call: Dict[str, Any], source: Any) -> bool:
    """A call made before cg378 from a recording file, never said to be a call. A live recording is
    recognised by the marker, by the platform, or by the origin (a large record used to lose the marker)."""
    if not isinstance(call, dict) or call.get("format") != "audio" or call.get("origin"):
        return False
    if any(call.get(k) for k in ("recording", "imported_from", "at_your_word")):
        return False
    if call.get("platform") == _RECORDED_PLATFORM:
        return False
    return str(source or "").endswith(_FILE_SUFFIX)


def _acted_on(side: Side, doc_id: str, call: Dict[str, Any]) -> bool:
    audio = call.get("audio") if isinstance(call.get("audio"), dict) else None
    if audio is not None and int(audio.get("renames") or 0) > 0:
        return True
    if audio is None and any(isinstance(p, dict) and p.get("name") for p in call.get("participants") or []):
        return True          # the record lost its `audio` part: a named person is a named speaker
    # a stored summary does not count: the catch-up writes one for every listed call without a click
    return (doc_id in side.titles() or side.has_ticks(doc_id) or side.has_marks(doc_id)
            or side.filed_by_hand(doc_id))


def effective_origin(call: Dict[str, Any], doc_id: str, source: Any, side: Side) -> str:
    o = side.over.get(doc_id)
    if o in (CALLS, DOCUMENTS) and switchable(call):      # a switch binds only a call that can be switched
        return o
    stored = call.get("origin")
    if stored in (CALLS, DOCUMENTS, RECORDED):
        return stored
    if _file_candidate(call, source) and not _acted_on(side, doc_id, call):
        return DOCUMENTS
    return CALLS


def is_person_call(call: Any, doc_id: str, source: Any, side: Side) -> bool:
    """THE predicate: a call record is present and its effective origin is not `documents`."""
    return isinstance(call, dict) and effective_origin(call, doc_id, source, side) != DOCUMENTS


def switchable(call: Dict[str, Any]) -> bool:
    """Only a recording made from a file can be switched: not one made in the app, not a call brought
    in from another platform, not a file the person said is a call."""
    if not isinstance(call, dict) or call.get("format") != "audio":
        return False
    if call.get("origin") == RECORDED or call.get("platform") == _RECORDED_PLATFORM:
        return False
    return not any(call.get(k) for k in ("recording", "imported_from", "at_your_word"))


def flags_of(call: Any, doc_id: str, source: Any, side: Side) -> Dict[str, bool]:
    """The plain booleans the pages show: a document the person may treat as a call, a call the person
    may treat as a document."""
    if not isinstance(call, dict):
        return {"can_treat_as_call": False, "can_treat_as_document": False}
    eff = effective_origin(call, doc_id, source, side)
    return {"can_treat_as_call": eff == DOCUMENTS,
            "can_treat_as_document": eff != DOCUMENTS and switchable(call)}


# ── treat as a call / as a document: one small file, nothing else ───────────────────────────

def _err(msg: str, code: str) -> Dict[str, Any]:
    return {"error": msg, "code": code}


def _change(S, doc_id: str, want: str) -> Dict[str, Any]:
    store = S._store()
    rows = store.query("SELECT doc_id, source, extraction_meta FROM document WHERE doc_id=%s", (doc_id,))
    if not rows:
        return _err("This document is not in this project any more. Reload and open it again.", "not_found")
    from ..backends.sqlite_log_store import _decode_extraction_meta
    em = _decode_extraction_meta(rows[0].get("extraction_meta"))
    call = em.get("call") if isinstance(em, dict) else None
    if not isinstance(call, dict):
        return _err("Only a transcribed recording can be switched between a document and a call.",
                    "not_a_recording")
    if not switchable(call):
        return _err("A call recorded in the app, or brought in from another platform, stays a call.",
                    "not_switchable")
    resolved = S._resolved()
    dd = getattr(resolved, "data_dir", None)
    if not dd:
        return _err("This project has no folder to keep the switch in.", "no_folder")
    side = Side(dd, getattr(resolved, "name", None))
    now = effective_origin(call, doc_id, rows[0].get("source"), side)
    if (now == DOCUMENTS) == (want == DOCUMENTS):
        return {"doc_id": doc_id, "is_call": want == CALLS, "unchanged": True}
    try:
        _put(dd, doc_id, want)
    except SideFileUnreadable:
        return _err("The file that keeps these choices could not be read, so nothing was changed. "
                    "Close and reopen the app, or ask for help if this stays.", "side_file_unreadable")
    except OSError:
        return _err("The choice could not be saved, so nothing was changed.", "write_failed")
    from . import calllist
    with calllist._LOCK:
        calllist._PROJECTS.pop(getattr(resolved, "name", ""), None)
    return {"doc_id": doc_id, "is_call": want == CALLS}


def treat_as_call(S, doc_id: str, project: Optional[str] = None) -> Dict[str, Any]:
    with S._bind_profile(project):
        return _change(S, doc_id, CALLS)


def treat_as_document(S, doc_id: str, project: Optional[str] = None) -> Dict[str, Any]:
    with S._bind_profile(project):
        return _change(S, doc_id, DOCUMENTS)
