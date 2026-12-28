"""cg150 - last-good answers with a background refresh, for the whole-project computations.

Families, document dates, what-changed, the documents list and the activity feed each read the whole
project. They were cached on the log signature, which moves with every event of an import, so every
request recomputed from scratch, several at once, in the process that answers the screens.

`serve(store, name, key, compute)` returns `(value, stale)`:

  * a value exists (even for an older log) and nothing forbids it -> returned at once, `stale` says
    whether the log has moved since it was computed;
  * at most ONE recompute per (store, name, key) runs at a time; other callers never start one;
  * while the log moves a recompute starts at most every `CG_LASTGOOD_MIN_INTERVAL_S` (default 30 s);
    the refresh thread keeps going until a compute finishes with the log unmoved - so when a write
    burst ends the value converges on its own, with no request needed;
  * with no value at all a caller waits, and every waiter shares the ONE computation;
  * `fresh=True` (anything feeding an agent answer, redaction, export, tests) always returns an
    exact value, computed on the call if need be (single file per key, never a background wait);
  * when stale is not allowed (`stale_ok` False: everything but the desktop engine) it is `fresh`.

Never serve stale across a rewrite: the log signature's third item counts in-place rewrites
(redaction, purge). A value computed before a different count is NOT served, and `drop(store)` (called
by redaction) removes every value outright. A person's own write in this process (`derived.external_only`)
also ends staleness after a short grace (CG_LASTGOOD_OWN_WAIT_S, default 2 s) so accept/undo show up.

Values live on the store object, so a project switch or delete (a new store) starts empty.
"""
from __future__ import annotations

import os
import threading
import time
from contextlib import contextmanager
from typing import Any, Callable, Dict, List, Optional, Tuple

from . import bgpriority as _bgp

_G = threading.Lock()


def _f(name: str, default: float) -> float:
    try:
        return float(os.getenv(name) or default)
    except ValueError:
        return default


def min_interval() -> float:
    return _f("CG_LASTGOOD_MIN_INTERVAL_S", 30.0)


def own_floor() -> float:
    return _f("CG_LASTGOOD_OWN_FLOOR_S", 3.0)


def own_wait() -> float:
    return _f("CG_LASTGOOD_OWN_WAIT_S", 2.0)


class _Entry:
    __slots__ = ("has", "value", "sig", "t_start", "running", "flight", "refresher", "dead",
                 "wake", "lock", "error", "own", "started", "vseq", "persist", "from_saved", "save_ok",
                 "fails", "retry_at", "fail_sig", "shared", "t_end", "idle", "asked", "load_ok")

    def __init__(self):
        self.has = False
        self.value: Any = None
        self.sig: Any = None
        self.t_start = 0.0            # monotonic start of the latest compute
        self.t_end = 0.0              # ... and its end
        self.idle: Optional[float] = None    # a value too slow to make for nobody (`only_while_asked`):
        self.asked = 0.0              # its refresher stops this long after `asked`, the last request
        self.load_ok = None           # load_ok(value) false: a saved value is not used
        self.running = False
        self.flight: Optional[threading.Event] = None    # set when the running compute ends
        self.refresher: Optional[threading.Thread] = None
        self.dead = False
        self.wake = threading.Event()
        self.lock = threading.Lock()  # one compute at a time
        self.error: Optional[BaseException] = None
        self.own = False              # asked for by a write of this process: shorter floor
        self.started = 0              # cg156: computes started so far (arrival sharing)
        self.vseq = 0                 # the `started` number of the compute that gave `value`
        self.persist = None           # cg166: (name, key) when every compute is saved to disk
        self.from_saved = False       # cg166: `value` came from the last run's saved file
        self.save_ok = None           # cg342: a value for which save_ok(value) is false is never saved
        self.fails = 0                # cg343: computes that raised in a row (in memory only)
        self.retry_at = 0.0           # cg343: monotonic time before which a queued retry is not made
        self.fail_sig: Any = None     # cg343: the log signature the last failure was made at
        self.shared = _bgp.Shared()   # who waits for the running compute (bgpriority)


def _reg(store) -> Dict:
    with _G:
        r = store.__dict__.get("_lastgood")
        if r is None:
            r = store.__dict__["_lastgood"] = {}
        return r


def _sig(store):
    try:
        return store.log_signature()
    except Exception:  # noqa: BLE001
        return None


def _rewrites(sig) -> Any:
    try:
        return sig[2]
    except Exception:  # noqa: BLE001
        return None


def stale_allowed() -> bool:
    try:
        from . import derived
        return derived.stale_reads_ok()
    except Exception:  # noqa: BLE001
        return False


def _entry(store, k) -> _Entry:
    r = _reg(store)
    with _G:
        e = r.get(k)
        if e is None or e.dead:
            e = r[k] = _Entry()
        return e


def outdate(e: _Entry) -> None:
    """The value was made from something besides the log (a file beside the project) that has moved since: it is
    older than the log from here on, so it is served as such and made again. Its rewrite count is kept."""
    with _G:
        if e.has and e.sig is not None and len(e.sig) > 2:
            e.sig = (e.sig[0], -1, *e.sig[2:])


def note_open(store) -> None:
    """This process's write count as the project was opened: a later write is newer than any value saved before."""
    try:
        from . import derived
        store.__dict__["_own_at_open"] = derived._own_changes(store)
    except Exception:  # noqa: BLE001
        pass


def idle_limit() -> float:
    return _f("CG_LASTGOOD_IDLE_S", 60.0)


def only_while_asked(e: _Entry) -> None:
    """A request for a value that takes long to make: its refresher rests for the interval AFTER each compute and
    stops when nobody has asked for `idle_limit()`. The value is then behind, and the next request starts it again."""
    with _G:
        e.idle, e.asked = idle_limit(), time.monotonic()


def _wrote_since_open(store) -> bool:
    at = store.__dict__.get("_own_at_open")
    if at is None:
        return False
    from . import derived
    return derived._own_changes(store) != at


def drop(store, left: bool = False) -> None:
    """Forget every value for this store (redaction, a purge, a project delete or switch). `left`: only switched
    away from, so what a request is still making is late but holds nothing that was removed."""
    try:
        r = store.__dict__.get("_lastgood")
    except Exception:  # noqa: BLE001
        return
    if not r:
        return
    with _G:
        entries = list(r.values())
        r.clear()
    for e in entries:
        e.dead = "left" if left else True
        if isinstance(e, _Entry):
            e.wake.set()


BACKOFF_S = (5.0, 15.0, 60.0, 300.0)      # cg343: waits after the 1st, 2nd, 3rd, 4th and later failure


def _now() -> float:
    return time.monotonic()


def backing_off(store, e: _Entry) -> bool:
    """cg343: True while a compute that keeps raising is not to be tried again yet. In memory only. A change
    of the log signature ends it: the failure may have been about the data that has since moved."""
    if not e.fails:
        return False
    cur = _sig(store)
    with _G:
        if not e.fails:
            return False
        if cur != e.fail_sig:
            e.fails, e.retry_at = 0, 0.0
            return False
        return _now() < e.retry_at


def _transient(exc: Optional[BaseException]) -> bool:
    """cg345: a store held busy or locked (an import's tail, another process writing) is not about the data: the
    cause goes away without the log moving, so it is retried on the first step and never escalated to minutes."""
    if isinstance(exc, TimeoutError):
        return True
    try:
        import sqlite3
        if isinstance(exc, sqlite3.OperationalError):
            m = str(exc).lower()
            return "locked" in m or "busy" in m
    except Exception:  # noqa: BLE001
        pass
    return False


def _failed(store, e: _Entry, exc: Optional[BaseException] = None) -> None:
    sig = _sig(store)
    with _G:
        e.fails += 1
        e.fail_sig = sig
        step = 1 if _transient(exc) else min(e.fails, len(BACKOFF_S))
        e.retry_at = _now() + BACKOFF_S[step - 1]


@contextmanager
def _locked(x):
    """`x.lock` (an entry's or a flight's), with the wait for it counted: a background job that
    holds it while a tool call waits here goes on instead of making way for that same call."""
    with _bgp.waiting_on(x.shared):
        x.lock.acquire()
    try:
        yield
    finally:
        x.lock.release()


def _run(store, e: _Entry, name: str, compute: Callable[[], Any], reason: str) -> None:
    """One compute under e.lock; stores the result against the signature taken BEFORE it."""
    with _G:
        e.started += 1
        seq = e.started
    sig0 = _sig(store)
    t0 = time.monotonic()
    e.t_start = t0
    # cg226: this process's write count as the compute starts, recorded as "taken at" only when
    # its value is the one served. Marked at the START, a request arriving during a compute that
    # began after the person's own write read "nothing written since" and was served the value
    # from BEFORE the write (the Undo warning's 7, not 8).
    try:
        from . import derived
        own0 = derived._own_changes(store)
    except Exception:  # noqa: BLE001
        own0 = None
    try:
        with _bgp.working_on(e.shared):
            val = compute()
    finally:
        e.t_end = time.monotonic()
    dt = time.monotonic() - t0
    if not e.dead:
        e.value, e.sig, e.has, e.vseq = val, sig0, True, seq
        e.from_saved = False
        e.fails, e.retry_at = 0, 0.0                 # cg343: a success ends the back-off
        if own0 is not None:
            try:
                derived.mark(store, f"lastgood:{name}", at=own0)
            except Exception:  # noqa: BLE001
                pass
        if e.persist is not None and sig0 is not None:
            _save_checked(store, e, sig0, val)
    try:
        from . import enginelog
        enginelog.recompute(name, dt, reason)
    except Exception:  # noqa: BLE001
        pass


def _compute_shared(store, e: _Entry, name, compute, reason):
    """Run a compute as THE flight: other callers wait on e.flight rather than start their own."""
    with e.lock:
        ev = threading.Event()
        e.flight = ev
        e.running = True
        e.error = None
        try:
            _run(store, e, name, compute, reason)
        except BaseException as exc:  # noqa: BLE001
            e.error = exc
            raise
        finally:
            e.running = False
            ev.set()


def _refresh_loop(store, e: _Entry, name, compute):
    from . import bgpriority
    bgpriority.never_create()           # cg277: a refresher that waited never creates a project
    try:
        while not e.dead:
            since = e.t_start if e.own or e.idle is None else e.t_end
            wait = since + (own_floor() if e.own else min_interval()) - time.monotonic()
            if wait > 0:
                e.wake.wait(wait)        # a write of ours may shorten the wait: look again
                e.wake.clear()
                continue
            with _G:                         # with the lock: a request now either is seen here or starts another
                if e.idle is not None and not e.own and time.monotonic() - e.asked > e.idle:
                    e.refresher = None
                    return
            e.own = False
            cur = _sig(store)
            if e.has and e.sig == cur and cur is not None:
                return                                   # converged: nothing moved since
            try:
                _compute_shared(store, e, name, compute, "refresh")
            except Exception as exc:  # noqa: BLE001 - a new refresher is started after the back-off
                _failed(store, e, exc)
                return
    finally:
        with _G:
            if e.refresher is threading.current_thread():
                e.refresher = None


def _ensure_refresher(store, e: _Entry, name, compute, immediate: bool = False) -> None:
    if backing_off(store, e):
        return                          # cg343: the value is served as it is meanwhile
    with _G:
        if e.refresher is not None and e.refresher.is_alive():
            if immediate:
                e.own = True
                e.wake.set()
            return
        if immediate:
            e.own = True
        t = threading.Thread(target=_refresh_loop, args=(store, e, name, compute),
                             name=f"cg-lastgood-{name}", daemon=True)
        e.refresher = t
    t.start()


def serve(store, name: str, key: Any, compute: Callable[[], Any], *, fresh: bool = False,
          stale_ok: Optional[bool] = None, own_exact: bool = False,
          keep: Optional[Callable[[Any], bool]] = None) -> Tuple[Any, bool]:
    """(value, stale): see `_serve`. A redaction or a purge that lands while the value is being made drops its
    entry: what was in hand may hold the removed words, so it is never returned, and the value is made again."""
    for _ in range(3):
        used: List[_Entry] = []
        got = _serve(store, name, key, compute, used, fresh=fresh, stale_ok=stale_ok, own_exact=own_exact, keep=keep)
        if not used or used[0].dead is not True:
            return got
    raise RuntimeError("the project is being changed; ask again")


def _serve(store, name: str, key: Any, compute: Callable[[], Any], used: List[_Entry], *, fresh: bool,
           stale_ok: Optional[bool], own_exact: bool, keep: Optional[Callable[[Any], bool]]) -> Tuple[Any, bool]:
    """`keep` (cg163): a value for which `keep(value)` is false is never served again - it is
    computed anew on the next call (a provisional answer: "building", or one made from an older
    base that a background build is replacing)."""
    k = (name, key)
    if stale_ok is None:
        stale_ok = stale_allowed()
    try:                                   # cg169: another process restored or forgot
        from . import forgetting
        forgetting.notice(None, store)
    except Exception:  # noqa: BLE001
        pass
    e = _entry(store, k)
    used.append(e)
    if keep is not None:
        with _G:
            if e.has and not e.running:
                try:
                    ok = bool(keep(e.value))
                except Exception:  # noqa: BLE001
                    ok = False
                if not ok:
                    e.has = False
    cur = _sig(store)
    if cur is None:                                       # a store with no signature never caches
        return compute(), False
    if e.has and e.sig == cur:
        return e.value, False
    if holds_store_lock(store):
        # cg156b: a writer inside the store lock never waits on e.lock - the thread holding it may
        # be computing and need the store lock (see `flight`). Computed here, exactly; not stored.
        return compute(), False
    can_stale = (not fresh) and stale_ok and e.has and _rewrites(e.sig) == _rewrites(cur)
    if can_stale:
        own = False
        try:
            from . import derived
            own = not derived.external_only(store, f"lastgood:{name}")
        except Exception:  # noqa: BLE001
            pass
        if not own:
            _ensure_refresher(store, e, name, compute)
            return e.value, True
        if own_exact:
            # cg156: a screen that must show the person's own write (a conflict checked, a call
            # filed): computed now, shared with whoever else is computing it
            return serve(store, name, key, compute, fresh=True, stale_ok=stale_ok,
                         keep=keep)
        # a write by this process since the value: recompute now, wait a short grace for it
        _ensure_refresher(store, e, name, compute, immediate=True)
        fl = e.flight
        if fl is not None:
            with _bgp.waiting_on(e.shared):
                fl.wait(own_wait())
        cur = _sig(store)
        if e.has and e.sig == cur:
            return e.value, False
        return e.value, True
    # no usable value (none, or fresh wanted, or a rewrite since): exactness
    if fresh or not stale_ok:
        with _G:
            arrived = e.started
        with _locked(e):
            cur = _sig(store)
            if e.has and e.sig == cur and not e.dead:
                return e.value, False
            # cg156: a compute that STARTED after this call arrived read a log at least as new as
            # the one this call saw - its value is as exact for us as our own would be
            if e.has and not e.dead and e.vseq > arrived and _rewrites(e.sig) == _rewrites(cur):
                return e.value, False
            _run_locked(store, e, name, compute, "fresh" if fresh else "inline")
            return e.value, False
    # stale allowed, nothing to serve: share one computation among all waiters
    if e.lock.acquire(blocking=False):
        try:
            if e.has and e.sig == _sig(store) and _rewrites(e.sig) == _rewrites(cur):
                return e.value, False
            ev = threading.Event()
            e.flight, e.running = ev, True
            try:
                _run(store, e, name, compute, "first")
            finally:
                e.running = False
                ev.set()
        finally:
            e.lock.release()
        return e.value, False
    fl = e.flight
    if fl is not None:
        with _bgp.waiting_on(e.shared):
            fl.wait()
    with _locked(e):                                         # a compute that failed: try ourselves
        if not e.has:
            _run_locked(store, e, name, compute, "first")
    return e.value, False


def _run_locked(store, e, name, compute, reason):
    ev = threading.Event()
    e.flight, e.running = ev, True
    try:
        _run(store, e, name, compute, reason)
    finally:
        e.running = False
        ev.set()


def mark_updating(body: Any, stale: bool) -> Any:
    """`body` with `"updating": true` when it was served stale (a copy; the cached value is
    shared and never mutated). Anything that is not a dict is returned as is."""
    if stale and isinstance(body, dict):
        out = dict(body)
        out["updating"] = True
        return out
    return body


def route(S, name: str, key: Any, build: Callable[[], Any], *, fresh: bool = False,
          own_exact: bool = False, keep: Optional[Callable[[Any], bool]] = None,
          persist: bool = False, building: Optional[Dict[str, Any]] = None) -> Any:
    """What a desktop REST route returns: the last-good body (with `updating: true` when stale).

    cg166, on the desktop only (`stale_allowed`), for a route that opts in:
      * `persist`: every compute is saved beside the project (`derived/lastgood/`), and a process
        that has no value yet (the first request after a launch) serves the SAVED one, marked
        `updating`, when `conflicts.service._rewrites_ok` accepts its signature (never across a
        rewrite or redaction; a redaction also deletes the files: `forget_saved`);
      * `building` (a body of the route's shape): with nothing to serve, that body comes back at
        once with `startup: "building"` and `retry_after` (the page asks again), instead of the
        request computing;
      * either way the first compute is queued on the start-up queue (`canongraph/startup.py`):
        one at a time, in a fixed order, never on the request."""
    store = S._store()
    if own_exact and persist and not fresh and stale_allowed() and _wrote_since_open(store):
        # the person changed something since the project was opened and this process has no value of its own yet:
        # the one the last run saved is from before that change
        e = _entry(store, (name, key))
        if not e.has or e.from_saved:
            if e.persist is None:
                e.persist = (name, key)
            fresh = True
    if (persist or building is not None) and not fresh and stale_allowed() \
            and not holds_store_lock(store):
        got = _first(store, name, key, build, persist, building,
                     current=lambda: S._store() is store)
        if got is not None:
            return got
    body, stale = serve(store, name, key, build, fresh=fresh, own_exact=own_exact, keep=keep)
    return mark_updating(body, stale)


# ── cg166: saved across restarts, first computes behind ──────────────────────────────────────

PERSIST_FORMAT = 1          # bump when a persisted route body changes shape
RETRY_AFTER_S = 3


def _saved_dir(store) -> Optional[str]:
    p = getattr(store, "db_path", None)
    if not p or p == ":memory:" or str(p).startswith("file::memory"):
        return None
    return os.path.join(os.path.dirname(os.path.abspath(p)), "derived", "lastgood")


def _saved_path(store, name: str, key: Any) -> Optional[str]:
    d = _saved_dir(store)
    if d is None:
        return None
    import hashlib
    h = hashlib.sha256(f"{name}\x00{key!r}".encode("utf-8")).hexdigest()[:20]
    safe = "".join(c if c.isalnum() or c in "-_" else "_" for c in name)[:40]
    return os.path.join(d, f"{safe}-{h}.json")


def _save(store, name: str, key: Any, sig, value) -> None:
    """Write `value` with the signature it was computed at. Never raises; a value that does not
    survive JSON unchanged is not saved."""
    path = _saved_path(store, name, key)
    if path is None:
        return
    import json
    try:
        text = json.dumps({"format": PERSIST_FORMAT, "sig": list(sig), "key": repr(key),
                           "at": time.time(), "value": value}, separators=(",", ":"))
        if json.loads(text)["value"] != value:
            return
        os.makedirs(os.path.dirname(path), mode=0o700, exist_ok=True)
        tmp = f"{path}.{os.getpid()}.{threading.get_ident()}.tmp"
        fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            fh.write(text)
        os.replace(tmp, path)
        _prune_saved(os.path.dirname(path), name, keep=path)
    except Exception:  # noqa: BLE001 - a saved value is a convenience, never a failure
        return


# A route whose key changes with every visit ("what changed since <time>") would otherwise add one
# file per visit for ever, each naming documents. Only the newest few of a route are worth keeping:
# the next launch asks with a new key anyway.
SAVED_PER_NAME = 4


def _prune_saved(d: str, name: str, keep: Optional[str] = None) -> None:
    import re
    safe = "".join(c if c.isalnum() or c in "-_" else "_" for c in name)[:40]
    pat = re.compile(rf"^{re.escape(safe)}-[0-9a-f]{{20}}\.json$")
    try:
        mine = [os.path.join(d, f) for f in os.listdir(d) if pat.match(f)]
        if len(mine) <= SAVED_PER_NAME:
            return
        mine.sort(key=lambda q: (q == keep, os.stat(q).st_mtime_ns), reverse=True)
        for q in mine[SAVED_PER_NAME:]:
            try:
                os.remove(q)
            except OSError:
                pass
    except OSError:
        return


def _save_checked(store, e: _Entry, sig0, val) -> None:
    """cg166b: save a compute only when no rewrite (a redaction or purge, by this process or
    another) happened since it started reading; checked again after the write, so a sweep
    (`drop` then `forget_saved`) that ran while the file was written never leaves it behind."""
    name, key = e.persist
    try:
        if e.save_ok is not None and not e.save_ok(val):
            return                    # cg342: provisional: never loaded as the answer by a later launch
    except Exception:  # noqa: BLE001
        return

    def moved() -> bool:
        return e.dead or _rewrites(_sig(store)) != _rewrites(sig0)
    if moved():
        return
    _save(store, name, key, sig0, val)
    if moved():
        path = _saved_path(store, name, key)
        try:
            if path:
                os.remove(path)
        except OSError:
            pass


def _load(store, name: str, key: Any) -> Optional[Tuple[tuple, Any]]:
    path = _saved_path(store, name, key)
    if path is None:
        return None
    import json
    try:
        with open(path, encoding="utf-8") as fh:
            data = json.load(fh)
        if data.get("format") != PERSIST_FORMAT or data.get("key") != repr(key):
            return None
        return tuple(data["sig"]), data["value"]
    except Exception:  # noqa: BLE001
        return None


def forget_saved(store) -> None:
    """Delete every saved value of this project (a redaction: a saved body may quote the
    document). The in-memory values go with `drop`."""
    d = _saved_dir(store)
    if not d or not os.path.isdir(d):
        return
    for f in os.listdir(d):
        try:
            os.remove(os.path.join(d, f))
        except OSError:
            pass


def _rewrites_ok(store, old, cur) -> bool:
    try:
        from .conflicts import service as CS
        return bool(CS._rewrites_ok(store, tuple(old), tuple(cur)))
    except Exception:  # noqa: BLE001
        return False


def _queue_first(store, e: _Entry, name: str, key: Any, compute: Callable[[], Any],
                 current: Optional[Callable[[], bool]] = None) -> None:
    """The first compute of (name, key) in this process, on the start-up queue. `current`: is
    `store` still the project the route reads (a step queued before a switch computes nothing:
    its compute reads whichever project is open now)."""
    from . import startup

    def step():
        if e.dead or (e.has and not e.from_saved):
            return
        if backing_off(store, e):
            return
        try:
            if current is not None and not current():
                return
        except Exception:  # noqa: BLE001
            return
        cur = _sig(store)
        if e.has and e.sig == cur:
            return
        try:
            _compute_shared(store, e, name, compute, "startup")
        except Exception as exc:  # noqa: BLE001 - asked again after the back-off
            _failed(store, e, exc)
            return
    if backing_off(store, e):
        return                          # cg343: nothing queued while it is backing off
    startup.enqueue(f"{name}:{key!r}"[:200], step)


def _first(store, name: str, key: Any, compute, persist: bool,
           building: Optional[Dict[str, Any]], current: Optional[Callable[[], bool]] = None) -> Any:
    """None: `serve` answers (this process has a value, or a compute of its own is running).
    Else the saved value (marked updating) or the building body; the compute is queued."""
    e = _entry(store, (name, key))
    if persist and e.persist is None:
        e.persist = (name, key)
    with _G:
        has, running, from_saved = e.has, e.running, e.from_saved
    cur = _sig(store)
    if has and not from_saved:
        if building is None or cur is None or _rewrites(e.sig) == _rewrites(cur):
            return None
        # cg345: a value from before a rewrite (another process's redaction or purge) is never served, and
        # `serve` would compute on the request: a route that has a building body queues it instead
        with _G:
            if e.has and not e.from_saved and not e.running:
                e.has = False
            has = e.has
        if has:
            return None
    if cur is None:
        return None
    if has and from_saved:
        if _rewrites_ok(store, e.sig, cur):
            _queue_first(store, e, name, key, compute, current)
            return mark_updating(e.value, e.sig != cur)
        with _G:
            e.has, e.from_saved = False, False
    if running and building is None:
        return None
    if persist and not running:
        got = _load(store, name, key)
        if got is not None and e.load_ok is not None and not e.load_ok(got[1]):
            got = None
        if got is not None and _rewrites_ok(store, got[0], cur):
            with _G:
                if not e.has:
                    e.value, e.sig, e.has, e.from_saved = got[1], got[0], True, True
            _queue_first(store, e, name, key, compute, current)
            return mark_updating(got[1], got[0] != cur)
        if got is not None:
            # refused: the log was rewritten since it was saved (a redaction, a purge, a restore).
            # It can never be served again, and it may quote what was removed: delete it now
            # rather than leave it until the same answer happens to be computed again.
            try:
                os.remove(_saved_path(store, name, key))
            except (OSError, TypeError):
                pass
    if building is None:
        return None
    if not running:
        _queue_first(store, e, name, key, compute, current)
    body = dict(building)
    body.update(startup="building", retry_after=RETRY_AFTER_S)
    return body


# ── cg156: single flight for the exact caches ────────────────────────────────────────────────

class _Flight:
    __slots__ = ("lock", "started", "done", "value", "dead", "shared")

    def __init__(self):
        self.lock = threading.RLock()     # a compute that re-enters its own cache recomputes
        self.started = 0
        self.done = 0                     # the `started` number of the compute behind `value`
        self.value: Any = None
        self.dead = False
        self.shared = _bgp.Shared()


def holds_store_lock(store) -> bool:
    """True when the calling thread is inside `store`'s write lock (an RLock)."""
    lk = getattr(store, "_lock", None)
    try:
        return bool(lk is not None and lk._is_owned())
    except Exception:  # noqa: BLE001 - a lock without ownership tracking
        return False


def _flight_entry(store, name: str) -> Optional[_Flight]:
    try:
        r = _reg(store)
    except Exception:  # noqa: BLE001 - a store that cannot carry attributes
        return None
    with _G:
        f = r.get(("flight", name))
        if f is None or getattr(f, "dead", False) or not isinstance(f, _Flight):
            f = r[("flight", name)] = _Flight()
        return f


def flight(store, name: str, compute: Callable[[], Any]) -> Any:
    """Exactly one `compute()` of `name` at a time for this store, and a caller that waited while
    another compute ran takes that one's result when it STARTED after the caller arrived (it read a
    log at least as new as the caller's). Never serves anything older than the caller's arrival:
    the cache in front of it (keyed on the log) decides what is current; this only stops N callers
    that missed it together from computing N times. A compute that raises shares nothing."""
    if holds_store_lock(store):
        # cg156b: lock order. Every compute behind a flight reads the store (read_events takes the
        # store lock even with read connections on), so the order is flight lock -> store lock. A
        # writer already inside the store lock (propose / _propose_batch -> autonomy sightings ->
        # logfold.cached) waiting here for the flight lock would wait for a thread that waits for
        # it: a deadlock. It computes on its own instead (exact; the store lock it holds already
        # keeps every other writer out).
        return compute()
    f = _flight_entry(store, name)
    if f is None:
        return compute()
    with _G:
        arrived = f.started
    with _locked(f):
        if f.done > arrived and not f.dead:
            return f.value
        with _G:
            f.started += 1
            seq = f.started
        with _bgp.working_on(f.shared):
            val = compute()
        if not f.dead:
            f.value, f.done = val, seq
        return val


def computes(store, name: str) -> int:
    """How many computes of `name` started for this store (`flight` and `serve`): for tests."""
    try:
        r = store.__dict__.get("_lastgood") or {}
    except Exception:  # noqa: BLE001
        return 0
    n = 0
    with _G:
        for k, e in r.items():
            if (isinstance(k, tuple) and len(k) == 2 and
                    (k == ("flight", name) or (k[0] == name and isinstance(e, _Entry)))):
                n += e.started
    return n


class _Behind:
    __slots__ = ("thread", "t_start", "dead")

    def __init__(self):
        self.thread: Optional[threading.Thread] = None
        self.t_start = 0.0
        self.dead = False


def refresh_behind(store, name: str, refresh: Callable[[], Any],
                   still_stale: Callable[[], bool]) -> None:
    """cg156: for a cache that keeps its own value (a module attribute on the store) and serves it
    stale on the desktop: at most ONE background thread per (store, name) runs `refresh()`, no
    more often than every `min_interval()`, and keeps going while `still_stale()` - so a finished
    import converges with no further request. Never raises."""
    try:
        r = _reg(store)
    except Exception:  # noqa: BLE001
        return
    with _G:
        b = r.get(("behind", name))
        if b is None or not isinstance(b, _Behind) or b.dead:
            b = r[("behind", name)] = _Behind()
        if b.thread is not None and b.thread.is_alive():
            return

        def loop():
            from . import bgpriority
            bgpriority.never_create()   # cg277
            try:
                while not b.dead:
                    wait = b.t_start + min_interval() - time.monotonic()
                    if wait > 0:
                        time.sleep(min(wait, 1.0))
                        continue
                    b.t_start = time.monotonic()
                    try:
                        refresh()
                    except Exception:  # noqa: BLE001 - the next request starts a new one
                        return
                    try:
                        if not still_stale():
                            return
                    except Exception:  # noqa: BLE001
                        return
            finally:
                b.thread = None

        t = threading.Thread(target=loop, name=f"cg-behind-{name}", daemon=True)
        b.thread = t
    t.start()
