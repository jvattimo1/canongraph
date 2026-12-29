"""cg161 — the Briefing's SAVED VIEW and when it is rebuilt.

  * Saved beside the project like the other derived views (`<data_dir>/derived/briefing.json`,
    machine-local, atomic) and kept on the store object, so a restart serves the last one at once.
  * Built ONLY in a background thread of the engine that answers the page (`cg-briefing-build`),
    one at a time per store (single flight), never on a request, never by a caller that holds the
    store lock (cg156b: such a caller never waits on the build's flight; the build waits on nothing
    the caller holds, because the caller never waits on it).
  * When: the first read with no saved view; when the conflicts index the briefing reads has been
    rebuilt (the index build calls `index_built` on the desktop engine, and a read notices a newer
    saved index file — so a briefing follows each conflicts recompute instead of starting its
    own); and while an import runs, at most every CG_BRIEFING_EVERY_S (120 s) when only the
    import counts moved.
  * `read(S)` (GET /v1/briefing) applies the marker, Later and settled state at read time over the
    saved lines (`build.present`), so a person's action shows on the next read in this process
    without waiting for a rebuild.
"""
from __future__ import annotations

import logging
import os
import threading
import time
from typing import Any, Dict, Optional

from . import build as B
from . import marker as M

NAME = "briefing"
_G = threading.Lock()
_log = logging.getLogger("canongraph")


def every() -> float:
    try:
        return max(1.0, float(os.getenv("CG_BRIEFING_EVERY_S") or 120.0))
    except ValueError:
        return 120.0


class _Sched:
    __slots__ = ("lock", "thread", "last_start", "again", "builds", "save_lock", "epoch")

    def __init__(self):
        self.lock = threading.Lock()      # the build's single flight
        self.thread: Optional[threading.Thread] = None
        self.last_start = -1e9
        self.again = False
        self.builds = 0
        # cg161c: what a build saves (the view, the first-seen sidecar) is written under
        # `save_lock` and only when `epoch` has not moved since the build began reading. A
        # redaction, a restore or a retired store bumps it (`bump`) under the same lock, so a build
        # that read before the bump saves nothing and is rebuilt. Never held while waiting on the
        # store lock (cg156b): a redaction takes it inside the store lock.
        self.save_lock = threading.Lock()
        self.epoch = 0


def _sched(store) -> _Sched:
    with _G:
        st = store.__dict__.get("_briefing_sched")
        if st is None:
            st = store.__dict__["_briefing_sched"] = _Sched()
        return st


def saved(S) -> Optional[Dict[str, Any]]:
    """The newest saved view (any log position), or None. Reads a file at most once per change."""
    from .. import derived
    s = S._store()
    from .. import forgetting
    forgetting.notice(S, s)               # cg169: another process restored or forgot
    v = getattr(s, "_briefing_view", None)
    if v is not None:
        return v
    marks = s.__dict__.setdefault("_derived_marks", {})
    had, prev = NAME in marks, marks.get(NAME)
    try:
        v = derived.load(s, NAME, None)
    finally:
        if had:
            marks[NAME] = prev
        else:
            marks.pop(NAME, None)
    if not isinstance(v, dict) or v.get("version") != B.VERSION:
        return None
    s._briefing_view = v
    return v


def _save(s, view: Dict[str, Any], sig) -> None:
    from .. import derived
    s._briefing_view = view
    derived.save(s, NAME, sig, view)


def gone(S, s) -> bool:
    """cg166: the project this build read is no longer the open one. Asked WITHOUT opening a
    project: after a switch or a close (`_reset_backend`) `S._store()` would resolve and open the
    default one from a background thread."""
    b = getattr(S, "_BACKEND", None)
    if isinstance(b, tuple) and b and b[0] is not s:
        return True
    if b is None and hasattr(S, "_BACKEND"):
        return True
    pin = getattr(S, "_pin_thread", None)
    if pin is None:
        return S._store() is not s
    try:                                 # cg181: pinned, a close in between raises, never opens
        with pin(s):
            return S._store() is not s
    except Exception:  # noqa: BLE001
        return True


def building(S) -> bool:
    st = _sched(S._store())
    t = st.thread
    return bool(t is not None and t.is_alive())


def bump(store) -> None:
    """cg161c: what the project says changed underneath any build in flight (a redaction, a
    restore, the store retired): a build that started before this saves nothing."""
    st = _sched(store)
    with st.save_lock:
        st.epoch += 1


def epoch(store) -> int:
    return _sched(store).epoch


ATTEMPTS = 3


def build_now(S, wait: bool = True) -> Optional[Dict[str, Any]]:
    """Build and save the view in THIS thread under the single flight. A caller holding the store
    lock never waits for the flight (cg156b lock order): it gets None. `wait=False`: None when a
    build is already running."""
    from .. import lastgood
    s = S._store()
    st = _sched(s)
    if lastgood.holds_store_lock(s):
        return None
    if not st.lock.acquire(blocking=wait):
        return None
    try:
        t0 = time.monotonic()
        for _ in range(ATTEMPTS):
            view = B.collect(S)
            if gone(S, s):
                return None                 # the project switched while building
            view = _keep_while_no_index(S, s, view)
            sig = s.log_signature() if hasattr(s, "log_signature") else (0, 0)
            with st.save_lock:              # cg161c: nothing read before a redaction is saved
                if st.epoch == view.get("epoch"):
                    _save(s, view, sig)
                    break
        else:
            return None                     # redacted under every attempt: the next read asks
        st.builds += 1
        try:
            from .. import enginelog
            enginelog.event("briefing_build", seconds=round(time.monotonic() - t0, 2),
                            state=view.get("state"), lines=len(view.get("lines") or []),
                            documents=view.get("documents"), mem_mb=enginelog.mem_mb())
        except Exception:  # noqa: BLE001
            pass
        return view
    finally:
        st.lock.release()


def schedule(S, now: bool = False) -> bool:
    """Ask for a rebuild behind the caller. Never blocks: starts the one build thread (or asks the
    running one to go again). Without `now`, at most every `every()` seconds."""
    try:
        s = S._store()
    except Exception:  # noqa: BLE001
        return False
    st = _sched(s)
    with _G:
        t = st.thread
        if t is not None and t.is_alive():
            if now:
                st.again = True
            return False
        if not now and time.monotonic() - st.last_start < every():
            return False
        st.last_start = time.monotonic()
        t = threading.Thread(target=_loop, args=(S, s, st), name="cg-briefing-build",
                             daemon=True)
        st.thread = t
    t.start()
    return True


def judge_after(S, view: Optional[Dict[str, Any]]) -> Optional[Dict[str, Any]]:
    """cg162: the judge, after the rules step, in the build thread but OUTSIDE the build's flight
    (it waits on Claude). New verdicts are applied to the saved view without a recollect; the
    verdict write does not count as a newer conflicts index (it changes no finding).
    cg164: re-applied after EVERY written batch (judge.BATCH calls), with `judge.running` and the
    run's progress, so lines appear while the judge works; once more when it ends."""
    from . import judge as J
    if not view or view.get("state") != "ready" or not J.enabled(S):
        return None
    s = S._store()
    pre = [B.index_stamp(S)]

    def refresh(running: bool, run: Optional[Dict[str, int]] = None) -> None:
        st = _sched(s)
        if lastgood_holds(s) or not st.lock.acquire(timeout=60):
            return
        try:
            cur = saved(S)
            if cur is None or S._store() is not s:
                return
            cur = B.reapply(S, dict(cur), running=running, run=run)
            if cur.get("inputs") == pre[0]:
                cur["inputs"] = pre[0] = B.index_stamp(S)
            sig = s.log_signature() if hasattr(s, "log_signature") else (0, 0)
            with st.save_lock:              # cg161c: nothing read before a redaction is saved
                if st.epoch == cur.get("epoch"):
                    _save(s, cur, sig)
        finally:
            st.lock.release()

    def on_batch(done: int, of: int) -> None:
        refresh(True, {"done": done, "of": of})

    rep = J.run(S, view, on_batch=on_batch)
    if rep.get("calls"):
        refresh(False)
    return rep


def _keep_while_no_index(S, s, view: Dict[str, Any]) -> Dict[str, Any]:
    """cg166: no usable conflicts index (an index version change made the saved one unusable; a
    full rebuild takes 4-14 minutes on a large project) is not a reason to blank the page. The last
    saved READY view stays, marked `index_pending` (the read says `updating`), until a new index
    exists, when it was built at a signature the rewrite rule still accepts: never across a
    redaction (which drops the saved view outright) or any other rewrite. Its `inputs` become the
    current stamp, so the next build is the one a new index triggers, not one per read."""
    if view.get("state") != "preparing" or not view.get("no_index"):
        return view
    old = saved(S)
    if not isinstance(old, dict) or old.get("state") != "ready":
        return view
    known = old.get("live") if isinstance(old.get("live"), dict) else None
    try:
        from ..conflicts import service as CS
        cur = tuple(s.log_signature())
        ok = known is not None and CS._rewrites_ok(s, tuple(known["sig"]), cur)
    except Exception:  # noqa: BLE001
        ok = False
    if not ok:
        return view
    kept = dict(old)
    kept.update(index_pending=True, epoch=view.get("epoch"), inputs=view.get("inputs"),
                coverage=view.get("coverage"), working=view.get("working"),
                documents=view.get("documents"), settled=view.get("settled"))
    if view.get("live") is not None:
        kept["live"] = view["live"]
    return kept


def lastgood_holds(s) -> bool:
    from .. import lastgood
    return lastgood.holds_store_lock(s)


def _loop(S, s, st: _Sched) -> None:
    from .. import bgpriority
    bgpriority.never_create()           # cg277
    try:
        while True:
            st.again = False
            if gone(S, s):
                return
            v = build_now(S)
            try:
                judge_after(S, v)
            except Exception:  # noqa: BLE001 — rules-only lines stay; the next build tries again
                _log.warning("briefing judge step failed", exc_info=True)
            if not st.again:
                return
            st.last_start = time.monotonic()
    except Exception:  # noqa: BLE001 — the next read asks again
        _log.warning("could not build the briefing", exc_info=True)
    finally:
        with _G:
            if st.thread is threading.current_thread():
                st.thread = None


def join(S, timeout: float = 30.0) -> None:
    """Wait for this store's build thread (tests, shutdown)."""
    t = _sched(S._store()).thread
    if t is not None:
        t.join(timeout)


def index_built(S) -> None:
    """Called when a conflicts index was just built: the briefing follows it. Only in the desktop
    engine's API process (the one that answers the page); the worker's index is noticed by the
    next read (its saved file is newer)."""
    from .. import derived
    if derived.stale_reads_ok():
        schedule(S, now=True)
        try:                                # cg174: the Overview follows an import that settled
            from ..overview import view as _ov
            _ov.index_built(S)
        except Exception:  # noqa: BLE001
            pass


# ── cg166: the live document list without a query on the read ─────────────────────────────
# GET /v1/briefing ran `SELECT doc_id FROM document` (and coverage a second one) on every read; in
# the first minutes after launch on a 1,493-document project it queued behind the start-up
# computations (8 slow reads, max 20 s). The list is now taken by the build (and refreshed behind
# a read when the log has grown), kept on the store and in the saved view with the log signature
# taken BEFORE it was read, and the read uses it only while `conflicts.service._rewrites_ok`
# accepts that signature: nothing was deleted or rewritten since (a redaction, a purge, another
# process's anything), except this process's recorded conflict undo steps, which remove no
# document. Appends only ADD documents, so a list from before an append still holds every document
# that is gone: none. The removed-document filter (`only_live`) stays exact. A redaction here also
# drops the list with the view (`forget`), and with no usable list the read queries once.

def _sig_now(s):
    try:
        return tuple(s.log_signature())
    except Exception:  # noqa: BLE001
        return None


def live_now(s) -> Dict[str, str]:
    """{doc_id: source} read now (the build thread, or a read with nothing usable), kept on the
    store with the signature taken before the query."""
    sig0 = _sig_now(s)
    try:
        docs = {r["doc_id"]: str(r["source"] or "")
                for r in s.query("SELECT doc_id, source FROM document")}
    except Exception:  # noqa: BLE001
        return {}
    if sig0 is not None:
        s.__dict__["_briefing_live"] = {"sig": list(sig0), "docs": docs}
    return docs


def known_live(s) -> Optional[Dict[str, Any]]:
    return s.__dict__.get("_briefing_live")


def _usable(s, cand, cur) -> bool:
    if not isinstance(cand, dict) or cur is None or not isinstance(cand.get("docs"), dict):
        return False
    try:
        from ..conflicts import service as CS
        return bool(CS._rewrites_ok(s, tuple(cand["sig"]), cur))
    except Exception:  # noqa: BLE001
        return False


_LIVE_G = threading.Lock()


def _refresh_live_behind(s) -> None:
    """One thread per store re-reads the list when the log has moved (never on the request)."""
    with _LIVE_G:
        t = s.__dict__.get("_briefing_live_thread")
        if t is not None and t.is_alive():
            return
        t = threading.Thread(target=lambda: live_now(s), name="cg-briefing-live", daemon=True)
        s.__dict__["_briefing_live_thread"] = t
    t.start()


def last_live(s, v: Optional[Dict[str, Any]]) -> Dict[str, str]:
    """The live documents for a read: the newest known list the rewrite rule accepts (this
    process's, else the saved view's), with a re-read behind when the log has moved since; a query
    now only when neither is usable (first read ever, after a redaction or another rewrite)."""
    cur = _sig_now(s)
    cands = [known_live(s)]
    if isinstance(v, dict):
        cands.append(v.get("live"))
    for cand in cands:
        if _usable(s, cand, cur):
            if s.__dict__.get("_briefing_live") is not cand:
                s.__dict__["_briefing_live"] = cand
            if tuple(cand["sig"])[:2] != tuple(cur)[:2]:
                if not cand["docs"]:
                    return live_now(s)      # "no documents" is never said from an older list
                _refresh_live_behind(s)
            return cand["docs"]
    return live_now(s)


def _live_ids(s) -> set:
    try:
        return {r["doc_id"] for r in s.query("SELECT doc_id FROM document")}
    except Exception:  # noqa: BLE001
        return set()


def forget(S) -> None:
    """cg161b: a document was redacted. The saved view (in memory and beside the project) may
    quote it: drop both, so the next read rebuilds without it."""
    from .. import derived
    s = S._store()
    st = _sched(s)
    with st.save_lock:                  # cg161c: a build in flight saves nothing after this
        st.epoch += 1
        s.__dict__.pop("_briefing_view", None)
        s.__dict__.pop("_briefing_live", None)      # cg166: the next read lists anew
        p = derived._path(s, NAME)
        if p:
            try:
                os.remove(p)
            except FileNotFoundError:
                pass


def read(S) -> Dict[str, Any]:
    """GET /v1/briefing: the saved view with the person's state applied. Never builds."""
    s = S._store()
    v = saved(S)
    docs = last_live(s, v)                  # cg166: no query for the list on a read
    live = set(docs)
    n = len(live)
    if n == 0:
        cov, working = B.coverage(S, 0, wait=False, live=docs)
        body = B.present({"state": "empty", "coverage": cov, "working": working,
                          "as_of": M.iso(M.now_utc()), "project": _project(S)}, {}, set())
        return body
    if v is None or v.get("state") == "empty":
        schedule(S, now=True)
        cov, working = B.coverage(S, n, wait=False, live=docs)
        return B.present({"state": "preparing", "coverage": cov, "working": working,
                          "as_of": M.iso(M.now_utc()), "project": _project(S)},
                         M.fold(s), set())
    settled = B.settled_ids(s)
    undone = bool(set(v.get("settled") or ()) - settled)
    if undone or v.get("inputs") != B.index_stamp(S):
        schedule(S, now=True)               # an undo since the build, or a newer conflicts index
    else:
        cov, _w = B.coverage(S, n, wait=False, live=docs)
        if cov != v.get("coverage") or v.get("documents") != n:
            schedule(S)                     # an import is moving: every few minutes
    v = B.only_live(v, live)                # a document went: nothing it said is shown again
    body = B.present(v, M.fold(s), settled)
    if undone or building(S):
        body["updating"] = True
    if v.get("index_pending"):              # cg166: the last view, until a new index exists
        body["updating"] = body["index_pending"] = True
    return body


def _project(S) -> str:
    try:
        return S._resolved().name
    except Exception:  # noqa: BLE001
        return ""
