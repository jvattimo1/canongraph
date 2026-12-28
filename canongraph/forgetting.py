"""cg169 - ONE place that says what a project's derived state is and drops it.

A redaction (cg161c/cg163c/cg165c), a purge and a restore each change what the log says in a way
no older saved view, conflicts base, extraction-cache answer or kept answer may outlive. Before
cg169 only the redaction did all of it, and only in the engine process that ran it. Here:

* `forget_files(data_dir)` - process-independent, files only: the saved last-good values, the
  saved Briefing view and its first-seen sidecar, the saved conflicts base, every other saved
  derived value, and the extraction cache's answers (wiped and scrubbed). A CLI restore calls it.
* `bump(data_dir)` - a marker file `derived/forget_epoch` (new content each time). A RUNNING engine
  notices it (`notice(S, store)`, called where it reads a saved view) and drops its in-memory
  copies, so a restore made by another process is not served from memory.
* `forget_for_removal(S, store, doc_ids)` - the engine's call after a purge: the in-memory and
  saved values, each removed document's kept answers / card / reading brief, and the marker.
* A restore also moves the log's rewrite counter (`SqliteLogStore.bump_rewrites`), which every
  signature-keyed cache already refuses to serve across.
"""
from __future__ import annotations

import json
import logging
import os
import shutil
import uuid
from typing import Iterable, Optional

_log = logging.getLogger(__name__)
MARKER = "forget_epoch"
KEEP = ("briefing_seen",                 # first-seen times: not content of a document
         # e2: "glossary" was kept here as "a person's terms", but derived/glossary.json is built from
         # the documents alone (glossary._inputs), so it went with the rest
        "call_recheck")                    # cg327: the re-check's undo records (a forgotten document's own go with it)


def _derived_dir(data_dir: str) -> str:
    return os.path.join(data_dir, "derived")


def _token(data_dir: str):
    try:
        st = os.stat(os.path.join(_derived_dir(data_dir), MARKER))
        return (st.st_mtime_ns, st.st_size)
    except OSError:
        return None


def forget_files(data_dir: Optional[str]) -> int:
    """Delete every saved derived value of the project at `data_dir` and wipe its extraction
    cache. Never raises. Returns how many files went."""
    if not data_dir:
        return 0
    n = 0
    d = _derived_dir(data_dir)
    if os.path.isdir(d):
        for name in os.listdir(d):
            p = os.path.join(d, name)
            if name == MARKER or name.endswith(".lock") or name.startswith(KEEP):
                continue
            try:
                if os.path.isdir(p):
                    n += sum(len(f) for _r, _d, f in os.walk(p))
                    shutil.rmtree(p, ignore_errors=True)
                else:
                    os.remove(p)
                    n += 1
            except OSError:
                _log.debug("could not remove %s", name, exc_info=True)
    try:
        from . import extract_cache
        extract_cache.wipe(data_dir)
    except Exception:  # noqa: BLE001
        _log.warning("could not wipe the extraction cache", exc_info=True)
    return n


def bump(data_dir: Optional[str], store=None) -> None:
    """Write a new marker; a running engine drops its in-memory copies when it sees it."""
    if not data_dir:
        return
    d = _derived_dir(data_dir)
    try:
        os.makedirs(d, exist_ok=True)
        p = os.path.join(d, MARKER)
        from .private_fs import unique_tmp as _utmp
        tmp = _utmp(p)
        with open(tmp, "w", encoding="utf-8") as fh:
            fh.write(uuid.uuid4().hex)
        os.replace(tmp, p)
    except OSError:
        _log.debug("could not write the forget marker", exc_info=True)
        return
    if store is not None:               # this process made it: not news to itself
        try:
            store.__dict__["_forget_seen"] = _token(data_dir)
        except Exception:  # noqa: BLE001
            pass


def _data_dir_of(store) -> Optional[str]:
    p = getattr(store, "db_path", None)
    if not p or str(p) == ":memory:" or str(p).startswith("file::memory"):
        return None
    return os.path.dirname(os.path.abspath(p))


def seen_at_open(store) -> None:
    """cg169b: an engine records the marker as it stands when it OPENS the project, so a marker
    written later is news even if this engine built a view in memory before its first `notice`
    (a launch builds the Briefing view in the background before anything reads it)."""
    try:
        dd = _data_dir_of(store)
        if dd is not None:
            store.__dict__["_forget_seen"] = _token(dd)
    except Exception:  # noqa: BLE001
        pass


def notice(S, store=None) -> bool:
    """Did another process forget this project's state since this engine last looked? If so, drop
    the in-memory copies (saved-value registry, conflicts base, Briefing view). The first look
    only records. Cheap: one `stat`."""
    try:
        s = store if store is not None else S._store()
        dd = _data_dir_of(s)
        if dd is None:
            return False
        tok = _token(dd)
        if "_forget_seen" not in s.__dict__:
            s.__dict__["_forget_seen"] = tok
            return False
        if s.__dict__["_forget_seen"] == tok:
            return False
        s.__dict__["_forget_seen"] = tok
        _drop_memory(S, s)
        return True
    except Exception:  # noqa: BLE001 - a check never fails a read
        return False


def _drop_memory(S, s) -> None:
    from . import lastgood
    lastgood.drop(s)
    s.__dict__.pop("_conflicts_index", None)     # with it the lazily read second file of the base
    try:                                         # cg168: claims remembered per document
        from .conflicts import claims as _claims
        _claims.forget_claims_cache(s)
    except Exception:  # noqa: BLE001
        s.__dict__.pop("_claims_cache", None)
    s.__dict__.pop("_overview_view", None)         # cg170: the Overview's saved view, in memory
    s.__dict__.pop("_overview_base", None)         # cg174
    s.__dict__.pop("_findings_cache", None)
    s.__dict__.pop("_findings_quiet", None)        # cg326: the Findings list, with its titles
    s.__dict__.pop("_glossary", None)              # e2: the glossary, built from documents
    try:
        from .overview import view as _ovv
        _ovv._sched(s).epoch += 1                  # a build / question in flight saves nothing
    except Exception:  # noqa: BLE001
        pass
    try:
        from .briefing import view
        st = view._sched(s)
        with st.save_lock:
            st.epoch += 1
            s.__dict__.pop("_briefing_view", None)
            s.__dict__.pop("_briefing_live", None)
    except Exception:  # noqa: BLE001
        pass


class CleanupFailed(Exception):
    """s4: a cleanup step of a redaction did not finish. `kinds` names the KINDS of step that failed
    (never a path, a file name or document text), for the reply to the person."""

    def __init__(self, kinds):
        super().__init__(", ".join(kinds))
        self.kinds = list(kinds)


def forget_document_files(data_dir: Optional[str], doc_id: str, failed: Optional[list] = None) -> int:
    """cg169b: the per-document files beside the project that hold the document's own words and
    that no rebuild touches: its text-mirror file (`mirror/<id>.txt`, otherwise removed only at
    the next mirror sync - the next agent search or launch) and its call summary
    (`call-summaries/<sha1>.json`, never removed before). Never raises. Returns how many went."""
    if not data_dir or not doc_id:
        return 0
    paths = []
    try:
        from . import mirror
        root = mirror.mirror_dir(data_dir) or os.path.join(data_dir, "mirror")
        paths.append(os.path.join(root, mirror.file_name(doc_id)))
    except Exception:  # noqa: BLE001
        _log.debug("mirror file name", exc_info=True)
    try:
        from .calls import summary
        paths.append(os.path.join(data_dir, "call-summaries", f"{summary._key(doc_id)}.json"))
        # cg327: the follow-through's stored result (calls/followup.py) quotes the call too; it is rebuilt
        paths.append(os.path.join(data_dir, "call-summaries", f"{summary._key(doc_id)}.since.json"))
    except Exception:  # noqa: BLE001
        _log.debug("call summary name", exc_info=True)
    n = 0

    def _bad(kind: str) -> None:               # s4: the reply names the KIND of step, nothing else
        if failed is not None and kind not in failed:
            failed.append(kind)

    for p in paths:
        try:
            os.remove(p)
            n += 1
        except FileNotFoundError:
            pass
        except OSError:
            _bad("mirror file or call summary")
            _log.warning("could not remove a file of a removed document", exc_info=True)
    # cg216: the person's ticks on the call's action items, the list's count of them and the title
    # they typed for the call (cg211) are kept beside the project too
    try:
        from .calls import calllist, summary
        summary.drop_counts(data_dir, doc_id)
        titles = calllist.titles_of(data_dir)
        if titles.pop(doc_id, None) is not None:
            from .private_fs import write_private
            write_private(calllist._titles_path(data_dir), json.dumps(titles, ensure_ascii=False))
            n += 1
    except Exception:  # noqa: BLE001
        _bad("call title or ticks")
        _log.warning("could not remove a removed call's title or ticks", exc_info=True)
    _f: list = []
    try:                                           # cg378: the person's switch between a call and a document
        from .calls import origin as _origin
        if _origin.drop(data_dir, doc_id, failed=_f):
            n += 1
        if _f:
            _bad("call switch")
    except Exception:  # noqa: BLE001
        _bad("call switch")
        _log.warning("could not remove a removed call's switch", exc_info=True)
    try:                                           # cg340: the person's follow-up marks on the call (_since_marks.json)
        from .calls import followup
        _f = []
        if followup.drop_marks(data_dir, doc_id, failed=_f):
            n += 1
        if _f:
            _bad("call follow-up marks")
    except Exception:  # noqa: BLE001
        _bad("call follow-up marks")
        _log.warning("could not remove a removed call's follow-up marks", exc_info=True)
    try:                                           # cg323: the summary the call re-check kept when it moved the call
        from .calls import recheck
        _f = []
        recheck.drop_kept(data_dir, doc_id, failed=_f)
        if _f:
            _bad("kept call summary")
    except Exception:  # noqa: BLE001
        _bad("kept call summary")
        _log.debug("kept call summary", exc_info=True)
    try:                                           # cg297: its quotes leave re-reading's understanding and notes
        from . import rereading
        rr_failed: list = []
        n += rereading.forget_document(data_dir, doc_id, failed=rr_failed)
        if rr_failed:
            _bad("re-reading notes")
    except Exception:  # noqa: BLE001
        _bad("re-reading notes")
        _log.warning("re-reading's notes may still hold a removed document", exc_info=True)
    return n


def drop_pending_proposals(store, strict: bool = False) -> int:
    """cg180: the Overview's pending AI-app proposals may quote a document and name none, so a
    redaction, purge or restore drops every one the person has not answered (the ONE place; the
    engine's redaction and purge reach it through `overview.view.forget`, the CLI's through
    `forget_from_another_process(..., store=log)` and the restore)."""
    try:
        fn = getattr(store, "forget_pending_proposals", None)
        n = int(fn()) if fn is not None else 0
        if n and hasattr(store, "secure_scrub"):
            store.secure_scrub()                   # the deleted rows' words leave the WAL too
        return n
    except Exception:  # noqa: BLE001
        _log.warning("pending overview proposals not removed", exc_info=True)
        if strict:                                 # cg181: the engine's redaction reports it
            raise
        return 0


def forget_from_another_process(data_dir: Optional[str], doc_ids: Iterable[str] = (), store=None) -> None:
    """cg169b: a CLI redaction or prune commit (a process that is not the engine): drop every
    saved derived value and the extraction cache, each removed document's mirror file and call
    summary, and leave the marker so a running engine drops its in-memory copies."""
    doc_ids = list(doc_ids)
    forget_files(data_dir)
    for doc_id in doc_ids:
        forget_document_files(data_dir, doc_id)
    if store is not None:
        try:                                       # cg335: as a purge
            from .overview import direct as _ov_direct
            _ov_direct.forget_docs(store, list(doc_ids))
        except Exception:  # noqa: BLE001
            _log.warning("overview direct saves not removed", exc_info=True)
        drop_pending_proposals(store)
    bump(data_dir)


def forget_for_removal(S, store, doc_ids: Iterable[str] = (), names=None) -> None:
    """The engine's whole forget after documents were removed for good (a purge)."""
    doc_ids = list(doc_ids)
    try:                                           # cg335: an AI app's unedited direct save that cites them goes, words and all
        from .overview import direct as _ov_direct
        _ov_direct.forget_docs(store, doc_ids, names)
    except Exception:  # noqa: BLE001
        _log.warning("overview direct saves not removed", exc_info=True)
    from . import lastgood
    try:                                           # e2: the glossary, memory and saved view
        from . import glossary as _gl
        _gl.forget(store)
    except Exception:  # noqa: BLE001
        _log.warning("glossary not removed", exc_info=True)
    lastgood.drop(store)
    lastgood.forget_saved(store)
    for fn_name in ("_conflicts_forget", "_briefing_forget", "_overview_forget", "_pages_forget"):
        try:
            getattr(S, fn_name)("")
        except Exception:  # noqa: BLE001
            _log.warning("%s failed", fn_name, exc_info=True)
    dd = _data_dir_of(store)
    store.__dict__.pop("_overview_view", None)     # cg170: the Overview's saved view (the file is
    #                                                derived/overview.json: `forget_files` removes it)
    try:                                           # cg170: its answers, corrections and analyses
        from .overview import events as _ov_events
        _ov_events.forget_docs(store, list(doc_ids))
    except Exception:  # noqa: BLE001
        _log.warning("overview events not removed", exc_info=True)
    for doc_id in doc_ids:
        for fn_name in ("_answer_cache_forget", "_cards_forget", "_reading_forget"):
            try:
                getattr(S, fn_name)(doc_id)
            except Exception:  # noqa: BLE001
                _log.warning("%s failed", fn_name, exc_info=True)
        forget_document_files(dd, doc_id)          # cg169b: mirror file, call summary
        try:                                       # cg169b: a call's voice prints (as a redaction)
            from .calls import voices
            voices.forget_doc(S, doc_id)
        except Exception:  # noqa: BLE001
            _log.warning("voice prints not removed", exc_info=True)
    try:
        from . import extract_cache
        extract_cache.wipe(dd)
    except Exception:  # noqa: BLE001
        pass
    bump(dd, store)
