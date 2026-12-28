"""cg150 - the engine's own small diagnostic log, and a stack dump for when it stalls.

What it writes (a rotating file, `engine.log` - `engine-worker-<lane>.log` for a lane worker, in the user's log folder):
  * `start`      the engine, or a lane worker, came up;
  * `slow`       a request slower than CG_SLOW_REQUEST_S (default 2 s): route TEMPLATE, status, seconds;
  * `recompute`  a whole-project computation ran: its name, seconds and why.
  * `error`      a request ended in an unhandled error: route TEMPLATE, the exception's class name
                 and the innermost frames of this package (file:line:function). Never its message.

What it never writes: document text, file names, entity names, query strings, request or response
bodies. Route paths are reduced to their template (a segment that is not a literal of some route
becomes `{}`), and every field value is checked by `_clean` - a number, or a short token made of
letters, digits and `_ - . : / { }` - so nothing free-form can reach the file even by mistake.

Stack dumps: `kill -USR1 <pid>` appends every Python thread's stack to `stacks.log` beside it; the
request watchdog does the same once a request has been running 30 s (at most once a minute).
`faulthandler` walks frames from the interpreter's own data, so it needs no source files and works
in the frozen (PyInstaller) build.

Folder: CG_LOG_DIR if set, else ~/Library/Logs/CanonGraph on macOS (else
~/.local/state/canongraph/logs) for the FROZEN app; a run from source without CG_LOG_DIR writes
under the temp folder (`canongraph-dev-logs`) unless CG_ENGINE_LOG=app asks for the app's folder.
"""
from __future__ import annotations

import faulthandler
import logging
import logging.handlers
import os
import re
import signal
import sys
import threading
import time
from typing import Any, Dict, Optional

_LOCK = threading.Lock()
_LOGGER: Optional[logging.Logger] = None
_STACK_FILE = None
_ROLE = "engine"
_INFLIGHT: Dict[int, tuple] = {}
_NEXT = [0]
_LAST_DUMP = [0.0]
_WATCHDOG: Optional[threading.Thread] = None
_TOKEN = re.compile(r"^[A-Za-z0-9_\-.:/{}]{1,80}$")

DUMP_AFTER_S = 30.0
DUMP_EVERY_S = 60.0


def log_dir() -> str:
    """CG_LOG_DIR when set. Otherwise the app's folder ONLY for the frozen app (or when asked with
    `CG_ENGINE_LOG=app`): cg165 — on 30 Nov a worker started from the repo (an agent's script, not
    the app) wrote `worker-extract start ... frozen=false` into the app's log folder, which the fix
    ledger's live checks read. A run from source without CG_LOG_DIR logs under the temp folder."""
    d = (os.getenv("CG_LOG_DIR") or "").strip()
    if d:
        return d
    if not getattr(sys, "frozen", False) and \
            (os.getenv("CG_ENGINE_LOG") or "").strip().lower() != "app":
        import tempfile
        return os.path.join(tempfile.gettempdir(), "canongraph-dev-logs")
    return app_log_dir()


def app_log_dir() -> str:
    """The app's own log folder."""
    home = os.path.expanduser("~")
    if sys.platform == "darwin":
        return os.path.join(home, "Library", "Logs", "CanonGraph")
    return os.path.join(home, ".local", "state", "canongraph", "logs")


def slow_threshold() -> float:
    try:
        return float(os.getenv("CG_SLOW_REQUEST_S") or 2.0)
    except ValueError:
        return 2.0


def _clean(v: Any) -> str:
    if isinstance(v, bool):
        return "true" if v else "false"
    if isinstance(v, int):
        return str(v)
    if isinstance(v, float):
        return f"{v:.2f}"
    s = str(v)
    return s if _TOKEN.match(s) else "?"


def event(_event: str, **fields: Any) -> None:
    """One line: `<iso time> <role> <name> k=v ...`. Silent when logging is not initialised."""
    lg = _LOGGER
    if lg is None:
        return
    try:
        parts = " ".join(f"{k}={_clean(v)}" for k, v in fields.items())
        lg.info("%s %s %s %s", time.strftime("%Y-%m-%dT%H:%M:%S%z"), _ROLE, _clean(_event), parts)
    except Exception:  # noqa: BLE001 - a diagnostic must never break a request
        pass


def error(route: str, exc: BaseException) -> None:
    """A request ended in an unhandled error: say WHERE, never what. The route template, the
    exception's class name, and the innermost frames inside this package as `file.py:line:function`
    (cg361: on 15 Dec the app showed "internal error" and the log held nothing to find it by). The
    exception's message is never written: it can carry a path, a name or document text."""
    try:
        import traceback
        frames = []
        seen = 0
        e: Optional[BaseException] = exc
        while e is not None and seen < 4:
            for f in traceback.extract_tb(e.__traceback__):
                fn = (f.filename or "").replace("\\", "/")
                if "canongraph" not in fn:
                    continue
                name = re.sub(r"[^A-Za-z0-9_]", "", f.name or "") or "x"     # <lambda>, <listcomp>
                frames.append(f"{os.path.basename(fn)}:{f.lineno}:{name}")
            e = e.__cause__ or e.__context__
            seen += 1
        fields: Dict[str, Any] = {"route": route, "kind": type(exc).__name__}
        en = getattr(exc, "errno", None)
        if isinstance(en, int):
            fields["errno"] = en
        low = str(exc).lower()
        for word, tag in (("unable to open database", "cannot_open"), ("too many open files", "too_many_files"),
                          ("disk i/o", "disk_io"), ("malformed", "malformed"), ("locked", "locked"),
                          ("readonly", "readonly")):
            if word in low:
                fields["sign"] = tag                 # a fixed word of ours, never the message
                break
        fields["fds"] = open_files()
        for i, fr in enumerate(frames[-6:]):
            fields[f"at{i}"] = fr
        event("error", **fields)
    except Exception:  # noqa: BLE001 - a diagnostic must never break a request
        pass


def mem_mb() -> int:
    """This process's memory after a step, for the log (cg184): the footprint, which counts what
    the system compressed or swapped out. -1 when it cannot be read. Never raises."""
    try:
        from . import sysmem
        got = sysmem.footprint_mb()
        return -1 if got is None else int(round(got))
    except Exception:  # noqa: BLE001 - a diagnostic must never break the step it describes
        return -1


def recompute(name: str, seconds: float, reason: str) -> None:
    event("recompute", name=name, seconds=round(seconds, 2), reason=reason, mem_mb=mem_mb())


def init(role: str = "engine") -> bool:
    """Open the log, register the USR1 dump, log `start`. Idempotent. False when the folder
    cannot be written (the engine then runs without a log)."""
    global _LOGGER, _STACK_FILE, _ROLE
    with _LOCK:
        if _LOGGER is not None:
            return True
        _ROLE = role if _TOKEN.match(role or "") else "engine"
        try:
            d = log_dir()
            os.makedirs(d, exist_ok=True)
            sfx = "" if _ROLE == "engine" else "-" + _ROLE      # one file per process: no shared rotation
            h = logging.handlers.RotatingFileHandler(
                os.path.join(d, f"engine{sfx}.log"), maxBytes=1_000_000, backupCount=3, encoding="utf-8")
            h.setFormatter(logging.Formatter("%(message)s"))
            lg = logging.Logger(f"canongraph.enginelog.{id(h)}")
            lg.propagate = False
            lg.addHandler(h)
            lg.setLevel(logging.INFO)
            _STACK_FILE = open(os.path.join(d, f"stacks{sfx}.log"), "a", buffering=1, encoding="utf-8")
            _LOGGER = lg
        except Exception:  # noqa: BLE001
            _LOGGER = None
            return False
        try:
            if hasattr(signal, "SIGUSR1") and threading.current_thread() is threading.main_thread():
                faulthandler.register(signal.SIGUSR1, file=_STACK_FILE, all_threads=True, chain=False)
        except Exception:  # noqa: BLE001
            pass
    event("start", pid=os.getpid(), frozen=bool(getattr(sys, "frozen", False)))
    if _fd_limit_on():
        was, now = raise_fd_limit()
        event("fdlimit", was=was, now=now, fds=open_files())
    _mem_watch_start()
    return True


# cg184 - one `mem` line every few minutes: `mem_mb` (the footprint) and `rss_mb`. With the
# `mem_mb` on each recompute and startup step this says WHEN the process grew and what ran then.
# Only in the frozen engine by default (CG_MEM_LOG=on elsewhere, =off to silence it).
MEM_EVERY_S = 300.0
_MEM_STOP: Optional[threading.Event] = None


def _mem_watch_on() -> bool:
    v = (os.getenv("CG_MEM_LOG") or "").strip().lower()
    if v in ("0", "off", "false", "no"):
        return False
    return v in ("1", "on", "true", "yes") or bool(getattr(sys, "frozen", False))


def open_files() -> int:
    """How many files, sockets and pipes this process holds open. -1 when it cannot be counted."""
    for d in ("/dev/fd", "/proc/self/fd"):
        try:
            return max(0, len(os.listdir(d)) - 1)      # minus the handle the listing itself uses
        except OSError:
            continue
    return -1


FD_LIMIT_WANTED = 8192


def raise_fd_limit(wanted: int = FD_LIMIT_WANTED) -> tuple:
    """cg361: a Mac app starts with room for 256 open files. Each project's stores are several
    files per connection, so an engine that has been up a day with several projects visited can
    reach that, and then EVERY request that opens a store fails until the app is restarted. Ask
    for more (never above the hard limit, never lowering). Returns (before, after); (-1, -1) where
    the platform has no such limit. Never raises."""
    try:
        import resource
        soft, hard = resource.getrlimit(resource.RLIMIT_NOFILE)
        target = wanted if hard == resource.RLIM_INFINITY else min(wanted, hard)
        if soft != resource.RLIM_INFINITY and soft < target:
            try:
                resource.setrlimit(resource.RLIMIT_NOFILE, (target, hard))
            except (ValueError, OSError):
                # macOS refuses a soft limit above its per-process ceiling: take what it allows
                resource.setrlimit(resource.RLIMIT_NOFILE, (min(target, 4096), hard))
        return soft, resource.getrlimit(resource.RLIMIT_NOFILE)[0]
    except Exception:  # noqa: BLE001 - no such limit here (Windows), or it may not be changed
        return -1, -1


def _fd_limit_on() -> bool:
    v = (os.getenv("CG_FD_LIMIT") or "").strip().lower()
    if v in ("0", "off", "false", "no"):
        return False
    return v in ("1", "on", "true", "yes") or bool(getattr(sys, "frozen", False))


def mem_line() -> None:
    """Write the `mem` line now."""
    try:
        from . import sysmem
        rss = sysmem.rss_mb()
    except Exception:  # noqa: BLE001
        rss = None
    event("mem", mem_mb=mem_mb(), rss_mb=-1 if rss is None else int(round(rss)),
          threads=threading.active_count(), fds=open_files())


def _mem_watch_start() -> None:
    global _MEM_STOP
    if _MEM_STOP is not None or not _mem_watch_on():
        return
    stop = _MEM_STOP = threading.Event()
    try:
        every = max(5.0, float(os.getenv("CG_MEM_LOG_S") or MEM_EVERY_S))
    except ValueError:
        every = MEM_EVERY_S

    def loop():
        while not stop.wait(every):
            mem_line()
    threading.Thread(target=loop, name="cg-mem-log", daemon=True).start()


def shutdown() -> None:
    """Close the files (tests)."""
    global _LOGGER, _STACK_FILE, _MEM_STOP
    if _MEM_STOP is not None:
        _MEM_STOP.set()
        _MEM_STOP = None
    with _LOCK:
        lg, sf = _LOGGER, _STACK_FILE
        _LOGGER = _STACK_FILE = None
    try:
        if hasattr(signal, "SIGUSR1"):
            faulthandler.unregister(signal.SIGUSR1)
    except Exception:  # noqa: BLE001
        pass
    if lg is not None:
        for h in list(lg.handlers):
            try:
                h.close()
            except Exception:  # noqa: BLE001
                pass
            lg.removeHandler(h)
    if sf is not None:
        try:
            sf.close()
        except Exception:  # noqa: BLE001
            pass


def dump_stacks(why: str = "manual") -> bool:
    """Append every thread's stack to stacks.log. Rate-limited to once a minute for the automatic
    caller (`why != "manual"`)."""
    sf = _STACK_FILE
    if sf is None:
        return False
    now = time.monotonic()
    if why != "manual":
        if now - _LAST_DUMP[0] < DUMP_EVERY_S:
            return False
        _LAST_DUMP[0] = now
    try:
        sf.write(f"\n==== {time.strftime('%Y-%m-%dT%H:%M:%S%z')} {_clean(_ROLE)} {_clean(why)} ====\n")
        sf.flush()
        faulthandler.dump_traceback(file=sf, all_threads=True)
        event("stack_dump", why=why)
        return True
    except Exception:  # noqa: BLE001
        return False


def _watch() -> None:
    while _LOGGER is not None:
        time.sleep(min(5.0, max(0.05, DUMP_AFTER_S / 6)))
        now = time.monotonic()
        with _LOCK:
            oldest = max((now - t for t, _r in _INFLIGHT.values()), default=0.0)
        if oldest >= DUMP_AFTER_S:
            dump_stacks("request_over_30s")


def _start_watchdog() -> None:
    global _WATCHDOG
    if _WATCHDOG is None or not _WATCHDOG.is_alive():
        _WATCHDOG = threading.Thread(target=_watch, name="cg-enginelog-watch", daemon=True)
        _WATCHDOG.start()


# ── request template ───────────────────────────────────────────────────────────────────────────

_LITERALS: Optional[set] = None


def _literals(app) -> set:
    """Every literal path segment of the app's routes (`/v1/entity/{name}` -> v1, entity)."""
    out: set = set()

    def walk(routes):
        for r in routes or []:
            p = getattr(r, "path", "") or ""
            for seg in p.split("/"):
                if seg and "{" not in seg:
                    out.add(seg)
            sub = getattr(r, "routes", None) or getattr(getattr(r, "app", None), "routes", None)
            if sub:
                walk(sub)
    try:
        walk(getattr(getattr(app, "router", None), "routes", None))
    except Exception:  # noqa: BLE001
        pass
    return out


def template(path: str, literals: Optional[set] = None) -> str:
    lit = literals if literals is not None else (_LITERALS or set())
    segs = [s if s in lit else "{}" for s in (path or "").split("/") if s]
    return "/" + "/".join(segs[:6])


class RequestLog:
    """Pure ASGI middleware: times each HTTP request; logs the slow ones; feeds the watchdog."""

    def __init__(self, app, literals_from=None):
        self.app = app
        self._src = literals_from if literals_from is not None else app
        self._lit: Optional[set] = None

    async def __call__(self, scope, receive, send):
        if scope.get("type") != "http" or _LOGGER is None:
            return await self.app(scope, receive, send)
        if self._lit is None:
            self._lit = _literals(self._src)
            global _LITERALS
            if _LITERALS is None:
                _LITERALS = self._lit        # cg361: the error line templates its route with these
        t0 = time.monotonic()
        with _LOCK:
            _NEXT[0] += 1
            rid = _NEXT[0]
            _INFLIGHT[rid] = (t0, scope.get("path", ""))
        status = [0]

        async def _send(msg):
            if msg.get("type") == "http.response.start":
                status[0] = int(msg.get("status") or 0)
            await send(msg)
        try:
            return await self.app(scope, receive, _send)
        finally:
            dt = time.monotonic() - t0
            with _LOCK:
                _INFLIGHT.pop(rid, None)
            if dt >= slow_threshold():
                event("slow", route=template(scope.get("path", ""), self._lit),
                      method=scope.get("method", "?"), status=status[0], seconds=round(dt, 2))


def wrap(app, literals_from=None):
    """Init the engine log and return `app` wrapped. A log that cannot open leaves `app` as is."""
    if not init("engine"):
        return app
    _start_watchdog()
    return RequestLog(app, literals_from)
