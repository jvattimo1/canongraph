"""cg174 — the Overview's SAVED VIEW, the background work that makes it, and the read that never
computes. The patterns are the Briefing's (`briefing/view.py`, whose six review defects are fixed
there): one worker thread per project, one thing at a time, the store it started with, an epoch a
redaction / restore / retired store bumps so nothing read before it is saved, and a read that only
lays the person's own events over what is saved.

  * SAVED: the BASE (`build.collect`: what the documents say, as JSON) in `<data_dir>/derived/
    overview.json` and on the store (`_overview_base`), plus the plain text an AI app gets at the
    start of a chat (`derived/overview_text.txt`, written with the base and rewritten when the
    person's corrections or pins change). `forgetting.forget_files` removes both with everything
    else derived; `forget(S)` removes them and bumps the epoch on a redaction or purge.
  * WHEN a build runs (always behind, never on a request, never inside opening a project): the
    first read with nothing saved; when the number of documents moved (at most every
    `CG_OVERVIEW_EVERY_S`, 120 s, while an import runs) or Reading was switched on; when a conflicts
    index was built (an import settled: `index_built`, throttled the same way); when a key document
    is pinned or unpinned. A rebuild asks Claude only for what changed: answers are stored per key
    document and its content (`factsheet.records`), so an unchanged project costs 0 calls.
  * JOBS (`ask`, the opportunities analysis) run on the same worker, after the build, never on the
    calling thread; the page sees `working` until the next GET shows the result.
  * COST of a build: at most `factsheet.BUILD_CALLS` (24) calls, and `CG_OVERVIEW_DAILY_CALLS` (60)
    per project per day, inside Reading's daily limit shared with Reading and the judge
    (`dailyspend`). With Reading off a build makes no call at all.
"""
from __future__ import annotations

import logging
import os
import threading
import time
from typing import Any, Callable, Dict, List, Optional

from . import build as B, factsheet as F

NAME = "overview"
TEXT_NAME = "overview_text"
TEXT_MARK = "#cg-base "      # first line of the saved text: the base version it was written from
_G = threading.Lock()
_log = logging.getLogger("canongraph")
ATTEMPTS = 3


def every() -> float:
    try:
        return max(1.0, float(os.getenv("CG_OVERVIEW_EVERY_S") or 120.0))
    except ValueError:
        return 120.0


class _Sched:
    __slots__ = ("lock", "thread", "last_start", "again", "builds", "save_lock", "epoch", "jobs",
                 "asking", "analysing", "last_error", "failed_at", "click")

    def __init__(self):
        self.lock = threading.Lock()          # the single flight: one build or job at a time
        self.thread: Optional[threading.Thread] = None
        self.last_start = -1e9
        self.again = False
        self.builds = 0
        self.save_lock = threading.Lock()     # what is saved is written under it, only at `epoch`
        self.epoch = 0
        self.jobs: List[tuple] = []           # (key, fn) waiting behind the build
        self.asking: set = set()              # question block ids with Claude (or waiting for it)
        self.analysing = False
        self.last_error: Optional[str] = None
        self.failed_at: Optional[float] = None    # cg175: a failed build waits `every()` to retry
        self.click = False                    # cg325: the build asked for is the person's (now=True): never held by the idle gate


def _sched(store) -> _Sched:
    with _G:
        st = store.__dict__.get("_overview_sched")
        if st is None:
            st = store.__dict__["_overview_sched"] = _Sched()
        return st


def gone(S, s) -> bool:
    from ..briefing import view as BV
    return BV.gone(S, s)


def bump(store) -> None:
    """The project says something changed underneath any build in flight (a redaction, a restore,
    the store retired): what was read before this is saved nowhere."""
    st = _sched(store)
    with st.save_lock:
        st.epoch += 1
        st.jobs.clear()


def working(S) -> Dict[str, Any]:
    st = _sched(S._store())
    return {"asking": sorted(st.asking), "analysing": st.analysing}


def building(S) -> bool:
    t = _sched(S._store()).thread
    return bool(t is not None and t.is_alive())


# ── the saved base ────────────────────────────────────────────────────────────────────────

def saved(S) -> Optional[Dict[str, Any]]:
    from .. import derived, forgetting
    s = F.store_of(S)
    forgetting.notice(S, s)                    # another process restored or forgot
    v = s.__dict__.get("_overview_base")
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
    if not isinstance(v, dict) or v.get("v") != B.BASE_VERSION:
        return None
    s.__dict__["_overview_base"] = v
    return v


def stale(S) -> bool:
    """cg286: a base is saved but of another version, so nothing serves it and a rebuild is due."""
    from .. import derived
    try:
        got = derived.load_any(F.store_of(S), NAME)
    except Exception:  # noqa: BLE001
        return False
    return bool(got is not None and isinstance(got[1], dict) and got[1].get("v") != B.BASE_VERSION)


def _text_path(s) -> Optional[str]:
    from .. import derived
    p = derived._path(s, TEXT_NAME)
    return p[:-5] + ".txt" if p else None


def write_text(S, s, text: str) -> None:
    """The plain-text overview an AI app gets at the start of a chat (`canongraph digest`)."""
    p = _text_path(s)
    if not p:
        return
    try:
        os.makedirs(os.path.dirname(p), mode=0o700, exist_ok=True)
        tmp = f"{p}.{os.getpid()}.{threading.get_ident()}.tmp"
        fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            fh.write(f"{TEXT_MARK}{B.BASE_VERSION}\n{text}")
        os.replace(tmp, p)
    except OSError:
        _log.debug("could not write the overview text", exc_info=True)


def read_text(data_dir: Optional[str]) -> str:
    """The saved text for a project folder; "" when there is none. No engine, no project open."""
    if not data_dir:
        return ""
    try:
        with open(os.path.join(data_dir, "derived", TEXT_NAME + ".txt"), encoding="utf-8") as fh:
            text = fh.read().strip()
    except OSError:
        return ""
    # cg286: a text written from a base of another version (or before the mark existed) is never served
    first, _nl, text = text.partition("\n")
    if first.strip() != f"{TEXT_MARK}{B.BASE_VERSION}":
        return ""
    text = text.strip()
    # cg195: a text saved before cg188 listed the documents' dates as "Key dates"; they are only
    # suggestions now, and the text is rewritten only by the next build or a change of the person's
    return "\n".join(ln for ln in text.split("\n") if not ln.startswith("Key dates: "))


def refresh_text(S) -> None:
    """Rewrite the saved text from the saved base and the person's events (after a correction or a
    pin). Cheap; never calls Claude. Written only if no redaction / purge / restore landed since
    the base was read (cg175: the text of a just-redacted document was written back)."""
    s = F.store_of(S)
    if F.gone(S, s):
        return                                 # cg180: a worker never opens a project to write text
    st = _sched(s)
    e0 = st.epoch
    base = saved(S)
    if base is None or base.get("state") == "empty":
        return
    from . import text as TX
    try:
        ov = B.present(S, base)
        body = TX.session_text(ov)
        from .. import rereading_trust as RT       # cg332: "template" / "draft" / "about <other company>", within the cap
        room = TX.CAP - len(body) - 1
        line = RT.notes_for_apps(S, cap=min(400, room)) if room >= 80 else ""
        if line:
            body = body + "\n" + line
    except Exception:  # noqa: BLE001
        _log.debug("overview text failed", exc_info=True)
        return
    with st.save_lock:
        if st.epoch == e0 and not gone(S, s):
            write_text(S, s, body)


def _save(S, s, base: Dict[str, Any], sig) -> None:
    from .. import derived
    s.__dict__["_overview_base"] = base
    derived.save(s, NAME, sig, base)


def forget(S, doc_ids=(), names=None) -> None:
    """A document was redacted or purged: the saved base and text may quote it. Drop both (memory
    and files); a build in flight saves nothing after this. cg335: first, an AI app's unedited direct save
    that cites it goes from the log (`direct.forget_docs`), so nothing saved afterwards can carry its words."""
    from .. import derived, forgetting
    s = S._store()
    if doc_ids:
        from . import direct as DR
        DR.forget_docs(s, doc_ids, names)
    st = _sched(s)
    with st.save_lock:
        st.epoch += 1
        st.jobs.clear()
        s.__dict__.pop("_overview_base", None)
        s.__dict__.pop("_overview_view", None)
        s.__dict__.pop("_findings_cache", None)
        s.__dict__.pop("_findings_quiet", None)       # cg326: the Findings list quotes call and document words
        for p in (derived._path(s, NAME), _text_path(s)):
            if p:
                try:
                    os.remove(p)
                except FileNotFoundError:
                    pass
    # cg180: an AI app's pending proposal may quote it. cg181: last, and a failure raises, so the
    # redaction lists "overview" under not_cleaned instead of reporting a clean forget
    forgetting.drop_pending_proposals(s, strict=True)


# ── building ──────────────────────────────────────────────────────────────────────────────

def build_now(S, caller: Optional[Callable] = None, *, max_calls: int = F.BUILD_CALLS) -> Optional[Dict[str, Any]]:
    """Collect and save the base in THIS thread (the worker's, or a test's). Holds the store it
    started with; saves only if the epoch has not moved since it began reading."""
    from .. import lastgood
    s = F.store_of(S)
    with F.job(s, lambda: gone(S, s), S):
        return _build_now(S, s, caller, max_calls, lastgood)


def _build_now(S, s, caller, max_calls, lastgood) -> Optional[Dict[str, Any]]:
    st = _sched(s)
    if lastgood.holds_store_lock(s):
        return None                            # a caller holding the store lock never waits (cg156b)
    t0 = time.monotonic()
    for _ in range(ATTEMPTS):
        e0 = st.epoch
        try:
            base = B.collect(S, caller, max_calls=max_calls)
        except F.Stop:
            return None                        # cg180: the project went away while building
        if gone(S, s):
            return None                        # the project switched while building
        try:
            base["n_docs"] = len(_live_docs(s))
        except Exception:  # noqa: BLE001
            base["n_docs"] = None
        sig = s.log_signature() if hasattr(s, "log_signature") else (0, 0)
        with st.save_lock:
            from .. import forgetting
            forgetting.notice(S, s)            # cg175: a CLI redaction / restore bumps the epoch here
            if st.epoch == e0 and not gone(S, s):
                _save(S, s, base, sig)
                break
        _log.debug("overview: redacted while building, again")
    else:
        return None
    st.builds += 1
    refresh_text(S)
    try:
        from .. import enginelog
        enginelog.event("overview_build", seconds=round(time.monotonic() - t0, 2), state=base.get("state"),
                        calls=(base.get("counts") or {}).get("calls"), documents=base.get("n_docs"),
                        mem_mb=enginelog.mem_mb())
    except Exception:  # noqa: BLE001
        pass
    return base


def _live_docs(s) -> Dict[str, str]:
    from ..briefing import view as BV
    return BV.live_now(s) if BV.known_live(s) is None else dict(BV.known_live(s)["docs"])


def schedule(S, now: bool = False, person: bool = False) -> bool:
    """Ask for a build behind the caller. Never blocks: starts the one worker (or asks the running
    one to go again). Without `now`, at most every `every()` seconds. `now` and `person` (cg330: the
    page read by a person, at its own pace) are the person's asks: the idle gate never refuses them."""
    try:
        s = S._store()
    except Exception:  # noqa: BLE001
        return False
    st = _sched(s)
    if now and st.failed_at is not None and time.monotonic() - st.failed_at < every():
        now = False             # cg175: a build that just failed is not retried on every read
    with _G:
        t = st.thread
        if t is not None and t.is_alive():
            if now or not st.jobs:
                st.again = True
                st.click = st.click or now or person
            return False
        from .. import sample
        gap = 1.0 if sample.is_sample(S) else every()     # cg249: the sample's build costs nothing: it follows its import
        if not now and time.monotonic() - st.last_start < gap:
            return False
        st.again = True
        st.click = st.click or now or person
        st.last_start = time.monotonic()
        t = threading.Thread(target=_loop, args=(S, s, st), name="cg-overview-build", daemon=True)
        st.thread = t
    t.start()
    return True


def submit(S, key: str, fn: Callable[[], Any]) -> bool:
    """Run `fn` behind the caller on the worker (after any build in flight). A job with the same
    key already waiting is not queued twice. Returns False when it was already queued."""
    s = S._store()
    st = _sched(s)
    with _G:
        if any(k == key for k, _f in st.jobs):
            return False
        st.jobs.append((key, fn))
        t = st.thread
        if t is not None and t.is_alive():
            return True
        st.last_start = time.monotonic()
        t = threading.Thread(target=_loop, args=(S, s, st), name="cg-overview-build", daemon=True)
        st.thread = t
    t.start()
    return True


def _loop(S, s, st: _Sched) -> None:
    from .. import bgpriority
    bgpriority.never_create()           # cg277
    try:
        while True:
            if gone(S, s):
                return
            with _G:
                job = st.jobs.pop(0) if st.jobs and not st.again else None
                build = st.again
                st.again = False
                click, st.click = st.click, False
                if not build and job is None:
                    return
            if build:
                from .. import idle                # cg325: a build nobody asked for takes its turn
                tk = idle.turn("overview", S, click=click)
                if tk is None:
                    st.last_start = 0.0            # cg330: a refused build was not one: the next ask is not throttled
                    continue                       # held: the next read (a person's: never refused) asks again
                try:
                    with tk, st.lock:
                        with F.job(s, lambda: gone(S, s), S):
                            build_now(S)
                    st.failed_at = None
                except Exception:  # noqa: BLE001 — a read asks again, after `every()`
                    st.last_error = "build failed"
                    st.failed_at = time.monotonic()
                    _log.warning("could not build the overview", exc_info=True)
                continue
            key, fn = job
            try:
                with st.lock:
                    if not gone(S, s):
                        with F.job(s, lambda: gone(S, s), S):
                            fn()
            except Exception:  # noqa: BLE001
                st.last_error = f"{key} failed"
                _log.warning("overview job %s failed", key, exc_info=True)
    finally:
        with _G:
            if st.thread is threading.current_thread():
                st.thread = None
            if (st.again or st.jobs) and not gone(S, s):
                # something was queued as the loop ended: start again
                t = threading.Thread(target=_loop, args=(S, s, st), name="cg-overview-build", daemon=True)
                st.thread = t
                t.start()


def join(S, timeout: float = 30.0) -> None:
    """Wait for this project's worker (tests, shutdown)."""
    t = _sched(S._store()).thread
    if t is not None:
        t.join(timeout)


def index_built(S) -> None:
    """A conflicts index was just built (an import settled): the Overview follows it, at most every
    `every()` seconds. Only in the desktop engine's API process."""
    from .. import derived
    if derived.stale_reads_ok():
        schedule(S)


# ── the read ──────────────────────────────────────────────────────────────────────────────

def read(S, build: bool = True, screen: bool = False, lists: str = "exact") -> Dict[str, Any]:
    """GET /v1/overview: the saved base with the person's own events laid over it. NEVER computes
    the base and never calls a model: with nothing saved it answers `building` (or `empty` for a
    project with no documents) and asks for a build behind. `build=False` (cg199: what an AI app
    reads) serves the same view but asks for nothing: no build is scheduled. `screen` (the app's own page): the
    findings and next steps are the last answer, `updating` when behind. `lists="none"`: the tabs only."""
    lists = "screen" if screen else lists
    from ..briefing import view as BV
    s = S._store()
    base = saved(S)
    docs = BV.last_live(s, BV.saved(S) if screen else None)     # cg166: no query for the list on a read; after a switch the saved Briefing carries one
    n = len(docs)
    proj = _project(S)
    wk = working(S)
    pending = _imports_pending(S)              # cg194: files waiting or being read, one indexed count
    if n == 0:
        # cg194: "no documents" is said only when the project holds none AND nothing is arriving.
        # The list can be stale or unread for a moment while an import writes (a failed read
        # answers {}), so a count is asked for (cached for a few seconds), never the list.
        arrived = _doc_count(s)
        if not arrived and not pending:
            out = B.present(S, B.pending_base(S, "empty"), live=docs, working=wk, project=proj, lists=lists)
            return out
        out = B.present(S, B.pending_base(S, "building"), live=docs, working=wk, project=proj, lists=lists)
        out["updating"] = True
        _arriving(out, arrived, pending)
        if arrived:
            schedule(S, person=build)
        return out
    if base is None:
        old = False
        if build:
            schedule(S, now=True)
        elif stale(S):
            old = True
            schedule(S, now=True)              # cg286: an AI app's read of an out-of-date base starts the one rebuild
        out = B.present(S, B.pending_base(S, "building"), live=docs, working=wk, project=proj, lists=lists)
        out["updating"] = True
        if old:
            out["rebuilding"] = True
        _arriving(out, n, pending)
        return out
    if base.get("state") == "empty":
        # cg175: documents but no key document among them (all short, or none read yet). A build
        # saved that; asking for another on every read rebuilt the project every 5 s (the page
        # polls while told `building`). Only a moved document count asks again, throttled.
        if build and base.get("n_docs") != n:
            schedule(S, person=True)
        elif build and B.account_moved(S, base) and not building(S):
            schedule(S, now=True)
        out = B.present(S, base, live=docs, working=wk, project=proj, lists=lists)
        if building(S):
            out["updating"] = True
        # cg194: documents exist, so the page must not say there are none. While an upload runs
        # (or the base is older than the count) it is building; idle, it says how many there are.
        if out["header"]["state"] == "empty":
            if pending or base.get("n_docs") != n:
                out["header"]["state"] = "building"
                out["updating"] = True
            _arriving(out, n, pending)
        return out
    on = F.enabled(S)
    if not build:
        pass
    elif bool(base.get("on")) != on and on:
        schedule(S, now=True)                  # Reading was switched on: the facts are due
    elif base.get("n_docs") is not None and base["n_docs"] != n:
        schedule(S, person=True)               # an import is moving: every few minutes
    elif B.account_moved(S, base):
        if not building(S):
            schedule(S, now=True)              # cg374: the project became (or stopped being) a client account: the person waits for it
    out = B.present(S, base, live=docs, working=wk, project=proj, lists=lists)
    if building(S):
        out["updating"] = True
    if base.get("state") == "building":
        out["header"]["state"] = "building"
    return out


DOC_COUNT_TTL_S = 3.0       # how long a count of the project's documents is reused by a read


def _doc_count(s) -> int:
    """How many documents the project holds: one `COUNT(*)`, reused for a few seconds, so a page
    polling a running import never asks the store for the list."""
    now = time.monotonic()
    hit = s.__dict__.get("_ov_doc_count")
    if hit is not None and now - hit[0] < DOC_COUNT_TTL_S:
        return hit[1]
    try:
        rows = s.query("SELECT COUNT(*) AS n FROM document")
        n = int(rows[0]["n"]) if rows else 0
    except Exception:  # noqa: BLE001 — a busy store: the last count, else none
        return hit[1] if hit is not None else 0
    s.__dict__["_ov_doc_count"] = (now, n)
    return n


def _imports_pending(S) -> int:
    """Files in this project's import queue that are waiting or being read."""
    try:
        return int(S._job_store().imports_pending())
    except Exception:  # noqa: BLE001
        return 0


def _arriving(out: Dict[str, Any], documents: int, pending: int) -> None:
    """Tell the page how many documents are in and whether more are on their way."""
    out["header"]["documents"] = int(documents)
    out["header"]["importing"] = bool(pending)


def _project(S) -> str:
    try:
        return S._resolved().name
    except Exception:  # noqa: BLE001
        return ""
