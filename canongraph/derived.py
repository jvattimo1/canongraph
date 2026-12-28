"""cg29 — whole-memory DERIVED views that are expensive to build, shared between the engine's
processes, and readable slightly stale while another process is writing.

A derived view (the conflicts index is the one that needs this: it reads every document) is keyed
by the log signature `(head event id, event count)`. Building it in the app's engine on a search
request meant a 35-second search whenever the extract worker had appended anything since. So:

  * `save` / `load`: whoever builds it writes it beside the memory (`<data_dir>/derived/<name>.json`,
    machine-local, atomic replace) with the signature it was built at; a process whose signature
    matches loads it instead of rebuilding.
  * `stale_reads_ok`: only in the desktop engine's API process (`CG_EXTRACTION_MODE=process`), a
    read that merely DECORATES a response may use the newest view there is when the only writes
    since it was taken came from OTHER processes (`external_only`: this connection's own
    `total_changes` has not moved) — and `request` asks the extract worker for a fresh one,
    throttled. A person's own write in this process always forces a rebuild before the next read.
  * Tests, the CLI and agents' MCP servers never take a stale view (they are not in process mode).

JSON, not pickle: the file sits in the memory's directory and is read back by the engine; data,
never code. A view that does not survive a JSON round trip unchanged is simply not saved.
"""
from __future__ import annotations

import json
import logging
import os
import threading
import time
from typing import Any, Dict, Optional, Tuple

_log = logging.getLogger("canongraph")
_LOCK = threading.Lock()
_MEMO: Dict[str, Tuple[float, Any]] = {}          # path -> (mtime, (sig, obj))
_REQUESTED: Dict[Tuple[str, str], float] = {}     # (data_dir, name) -> monotonic time asked
# Seconds between refresh requests per view, and the age a saved view may reach before one is
# asked for. The extract worker rebuilds the conflicts index at the end of every batch anyway; a
# mid-batch rebuild (~35 s on a 280-document memory) only freshens search decorations, so it is
# asked for rarely and never while a recent one exists.
REQUEST_EVERY = 900.0


def stale_reads_ok() -> bool:
    return (os.getenv("CG_EXTRACTION_MODE") or "").strip().lower() == "process"


def background_ok() -> bool:
    """cg92: an agent's own MCP server (`cg-sidecar mcp`). It is not the desktop engine, so it has
    no worker to ask; before this it rebuilt a whole-memory view on the search request whenever
    the log had moved (25-110 s on a 500-document memory). In this mode a read that only
    decorates a reply takes the newest saved view and the rebuild runs in a thread behind it."""
    return (os.getenv("CG_DERIVED_BACKGROUND") or "").strip() == "1"


_BUILDING: Dict[Tuple[str, str], threading.Thread] = {}
_LAST_USE = [0.0]                                 # monotonic time of the newest tool call


def used() -> None:
    """A tool call is being served now (slim.py calls this). A background rebuild waits for a
    quiet spell: it reads every document, and run beside a search it made that search slow."""
    _LAST_USE[0] = time.monotonic()


def _idle_s() -> float:
    try:
        return max(0.0, float(os.getenv("CG_DERIVED_IDLE_S") or 30.0))
    except ValueError:
        return 30.0


def building() -> bool:
    with _LOCK:
        return any(t.is_alive() for t in _BUILDING.values())


def build_in_background(S, name: str, fn=None, idle: Optional[float] = None,
                        store=None) -> bool:
    """Rebuild `name` in a thread of this process, one at a time per memory and view, once no
    tool call has been served for CG_DERIVED_IDLE_S seconds (30). `fn` (optional) does the build;
    else `build(S, name)`. e2 round 4: `idle` overrides the quiet spell (0: at once, for a view a
    person's own correction moved); `store` names the memory without asking `S` (a caller inside
    the engine's open). True when a thread was started; False when one is already running."""
    try:
        key = (_dir(store if store is not None else S._store()) or "", name)
    except Exception:  # noqa: BLE001 - a decoration never fails the request
        return False
    with _LOCK:
        t = _BUILDING.get(key)
        if t is not None and t.is_alive():
            return False

        def work():
            from . import bgpriority
            bgpriority.never_create()   # cg277: the sleep below never ends in a created project
            try:
                quiet = _idle_s() if idle is None else idle
                while True:
                    wait = quiet - (time.monotonic() - _LAST_USE[0])
                    if wait <= 0:
                        break
                    time.sleep(min(wait, 1.0))
                (fn or (lambda: build(S, name)))()
            except Exception:  # noqa: BLE001
                _log.warning("could not rebuild %s in the background", name, exc_info=True)

        t = threading.Thread(target=work, daemon=True, name=f"cg-derived-build-{name}")
        _BUILDING[key] = t
        t.start()
        return True


def _dir(store) -> Optional[str]:
    p = getattr(store, "db_path", None)
    if not p or p == ":memory:":
        return None
    return os.path.join(os.path.dirname(os.path.abspath(p)), "derived")


def _path(store, name: str) -> Optional[str]:
    d = _dir(store)
    return os.path.join(d, f"{name}.json") if d else None


def _own_changes(store) -> Optional[int]:
    conn = getattr(store, "_conn", None)
    try:
        return int(conn.total_changes) if conn is not None else None
    except Exception:  # noqa: BLE001
        return None


def mark(store, name: str, at: Optional[int] = None) -> None:
    """Record that `name` was taken now (this connection's write count at the time), or `at` that
    write count (cg226: read when a compute started, recorded when its value is installed)."""
    try:
        marks = store.__dict__.setdefault("_derived_marks", {})
        marks[name] = _own_changes(store) if at is None else at
    except Exception:  # noqa: BLE001
        pass


def external_only(store, name: str) -> bool:
    """True when this process has written nothing to the memory since `name` was taken — or,
    when it never took it, since it first asked (so a view another process saved is usable until
    this process writes something itself)."""
    now = _own_changes(store)
    if now is None:
        return False
    try:
        marks = store.__dict__.setdefault("_derived_marks", {})
    except Exception:  # noqa: BLE001
        return False
    if name not in marks:
        marks[name] = now
    return marks[name] == now


def externals(store, names) -> Dict[str, bool]:
    """`{name: external_only(store, name)}` — taken just BEFORE a write of this process that
    cannot change those views (a conflict resolution), so `keep_external` can restore them."""
    return {n: external_only(store, n) for n in names}


def keep_external(store, before: Dict[str, bool]) -> None:
    """cg31: after a write of THIS process that changes none of `before`'s views, keep each one
    that was readable-as-of-another-process's-writes readable so: re-mark it at this connection's
    new write count. (A view this process had already invalidated stays invalidated.)"""
    for n, ok in (before or {}).items():
        if ok:
            mark(store, n)


def save_async(store, name: str, sig, obj) -> None:
    """`save` off the request thread (a 5,000-finding index is tens of MB of JSON)."""
    if _path(store, name) is None:
        return
    threading.Thread(target=save, args=(store, name, sig, obj), daemon=True,
                     name=f"cg-derived-save-{name}").start()


def save(store, name: str, sig, obj) -> bool:
    path = _path(store, name)
    if path is None:
        return False
    try:
        text = json.dumps({"sig": list(sig), "at": time.time(), "view": obj},
                          separators=(",", ":"), default=_no_default)
    except (TypeError, ValueError):
        return False
    try:
        if json.loads(text)["view"] != obj:     # a tuple, a non-string key …: not saved
            return False
    except ValueError:
        return False
    try:
        os.makedirs(os.path.dirname(path), mode=0o700, exist_ok=True)
        tmp = f"{path}.{os.getpid()}.{threading.get_ident()}.tmp"   # cg161c: per thread too
        fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            fh.write(text)
        os.replace(tmp, path)
    except OSError:
        _log.debug("could not save derived view %s", name, exc_info=True)
        return False
    mark(store, name)
    with _LOCK:
        _MEMO.pop(path, None)
    return True


def _no_default(o):
    raise TypeError(f"not JSON: {type(o).__name__}")


def load_any(store, name: str) -> Optional[Tuple[tuple, Any]]:
    """cg163: `(saved signature, view)` of the newest saved `name`, whatever its signature, or
    None. Unlike `load` it does NOT mark `name` taken: a caller reading an older view must not make
    this process's own later writes look like another process's."""
    path = _path(store, name)
    if path is None:
        return None
    try:
        mtime = os.stat(path).st_mtime_ns
    except OSError:
        return None
    with _LOCK:
        hit = _MEMO.get(path)
    if hit is not None and hit[0] == mtime:
        return hit[1]
    try:
        with open(path, encoding="utf-8") as fh:
            data = json.load(fh)
        got = (tuple(data["sig"]), data["view"])
    except (OSError, ValueError, KeyError, TypeError):
        return None
    with _LOCK:
        _MEMO[path] = (mtime, got)
    return got


def load(store, name: str, sig, fresh: bool = False) -> Optional[Any]:
    """The saved view at signature `sig` (any signature when `sig` is None), or None. `fresh`
    (cg161c): read the file, never the memo (a read-modify-write under a file lock)."""
    path = _path(store, name)
    if path is None:
        return None
    try:
        mtime = os.stat(path).st_mtime_ns
    except OSError:
        return None
    with _LOCK:
        hit = _MEMO.get(path)
    if hit is not None and hit[0] == mtime and not fresh:
        saved_sig, obj = hit[1]
    else:
        try:
            with open(path, encoding="utf-8") as fh:
                data = json.load(fh)
            saved_sig, obj = tuple(data["sig"]), data["view"]
        except (OSError, ValueError, KeyError, TypeError):
            return None
        with _LOCK:
            _MEMO[path] = (mtime, (saved_sig, obj))
    if sig is not None and tuple(sig) != saved_sig:
        return None
    mark(store, name)
    return obj


def request(S, name: str, force: bool = False, again: bool = False) -> None:
    """Ask the extract worker to rebuild `name` (at most every REQUEST_EVERY seconds). `again`
    (e2 round 6: an import changed what the name book is built from): ask unless one is already
    queued or being built, whenever the last ask was. `force`
    (cg31: a person's decision moved what the view is computed from — a source's reliability):
    ask now, whatever was asked or saved recently. Only in process mode; elsewhere the next read
    rebuilds anyway."""
    # ONLY the desktop engine has a worker to ask. Anywhere else (an AI app's own MCP server, the
    # CLI, a test) this used to add a task and START an extract worker process for whatever
    # profile was in hand, forced or not: a redaction or a first Briefing read in such a process
    # left a stray worker behind (and for an ad-hoc profile, one that could not even open it).
    if not stale_reads_ok():
        return
    try:
        r = S._resolved()
        key = (r.data_dir or "", name)
        now = time.monotonic()
        with _LOCK:
            if not force and now - _REQUESTED.get(key, -1e9) < REQUEST_EVERY:
                return
            _REQUESTED[key] = now
        path = _path(S._store(), name)
        try:
            if not force and path and time.time() - os.stat(path).st_mtime < REQUEST_EVERY:
                return                  # a recent one exists; the batch end refreshes it
        except OSError:
            pass
        js = S._job_store()
        if again:                       # one waiting is enough; a running one may be past it
            if js.task_pending("derive", {"name": name}, queued_only=True):
                return
        elif not force:
            # cg152: asked once is asked once — across worker and engine restarts, and while the
            # same view is already queued or being built
            if js.task_pending("derive", {"name": name}):
                return
            last = js.get_control(f"derive_asked:{name}")
            if isinstance(last, (int, float)) and 0 <= time.time() - last < REQUEST_EVERY:
                return
        js.set_control(f"derive_asked:{name}", time.time())
        if not js.add_task("derive", {"name": name}):
            return                      # cg197: it hit the worker's memory ceiling; not again yet
        from . import bgworker
        bgworker.ensure(r, "extract")
    except Exception:  # noqa: BLE001 — a decoration never fails the request
        _log.debug("could not request derived view %s", name, exc_info=True)


TOO_LARGE = "Not available: too large to compute on this Mac."


def too_large(S, name: str) -> bool:
    """cg197: has building `name` hit the extract worker's memory ceiling, with nothing changed
    since (or three times at this build)? Then no worker will be asked to build it again and
    readers say so in plain words (`TOO_LARGE`) instead of "building" for ever. After the project
    changed it is tried once more; after an app update, again."""
    try:
        from . import extraction_jobs as X
        js = S._job_store()
        st = S._store()
        sig = list(st.log_signature()) if hasattr(st, "log_signature") else None
        return js.ceiling_blocked("derive", {"name": name}, sig, X.build_id("derive", {"name": name})) is not None
    except Exception:  # noqa: BLE001 — a decoration never fails the request
        return False


def build(S, name: str) -> None:
    """The worker's side of `request`."""
    if name == "conflicts_index":
        from .conflicts import service
        service.index(S)
    elif name == "schema_auto_plan":
        s = S._store()
        sig = s.log_signature() if hasattr(s, "log_signature") else None
        if sig is not None and load(s, name, sig) is not None:
            return                      # cg152: already built at this log position
        S.auto_schema_plan(save=True)
    elif name == "name_book":         # e2 round 2: a read found the book behind; the worker builds it
        from . import namebook
        namebook.build_here(S._store())   # round 6: in this task's thread, to its end
    else:
        raise ValueError(f"unknown derived view {name!r}")
