"""A local, content-free usage log: which screens and tools are used, how fast, how often they fail.

Why: so the person can see, from counts alone, what earns its keep and where a search probably missed.
It is NOT the question log (`question_log.py` holds question text; this never does, and the two share
no code or file). Nothing here leaves the Mac and there is no network code.

The one hard rule is enforced in ONE place, `record()`: a row holds only a time, a surface (`app` or
`ai_app`), a kind from the FIXED allowlist below (anything else is stored as `other`), a duration in
ms, an outcome code, a size bucket of the reply and a small integer project slot. Every field is
coerced to that type, the kind stored is the allowlist's own literal (never the caller's object), and
a string is never stored except the two surfaces and the allowlisted kinds, so no question, query,
title, file or folder name, path, project name, entity, speaker, error text, argument value or hash of
any of those can reach the file, whichever parameter it is passed in.

Outcome code (`ok` column): 1 = the tool answered; 0 = it raised; 2 = it returned a refusal or an
error as text. Code 2 is a prefix heuristic over the slim surface's own error forms (see
`refused_or_error`), so it is reported as `refused_or_error`, never as a failure rate.

Reply size (`reply_chars` column): the smallest power of two at or above the reply's length in
characters (0 stays 0); for a reply that is not text, the item count of a list or dict, bucketed the
same way. Never the exact length.

Project slot: 1, 2, 3 ... in order of first use; 0 = no project known. The table that maps a slot to a
random token (made here with `secrets`, never derived from a name or path) is in the usage log; the
mapping from a real project to its token is one small file (`usage_slot.json`) in that project's own
folder. The project has no stable random identifier of its own, so this file is the one thing the log
ever writes outside the support folder; it is written only when a project is already open in this
process and is writable (never under CG_READ_ONLY, never while the project is going away, never from
a background or pinned worker, never without the writer role); otherwise the row gets slot 0.

`record()` never resolves, opens or creates a project and takes no project lock: it only reads which
project is ALREADY bound in this process.

Writes go through one small background thread with a bounded queue (a full queue drops the row), so a
caller pays an enqueue. A failure to log (off switch, full disk, locked or damaged file) never reaches
the caller and does no fsync.
"""
from __future__ import annotations

import atexit
import functools
import inspect
import json
import logging
import math
import os
import queue
import re
import secrets
import sqlite3
import tempfile
import threading
import time
from typing import Any, Callable, Dict, List, Optional, Tuple

logger = logging.getLogger(__name__)

FILENAME = "usage_log.sqlite"
SUMMARY_FILENAME = "usage_summary.json"
SLOT_FILENAME = "usage_slot.json"
OFF_MARKER = "usage_log.off"
MAX_ROWS = 200_000
MAX_DAYS = 180
_AGE_EVERY = 100                  # an insert whose id is a multiple of this also drops rows older than MAX_DAYS
_MAX_MS = 24 * 3600 * 1000.0
_MAX_CHARS = 2 ** 30
_MAX_SLOT = 10_000
_BUSY_WAIT = 0.05                 # seconds: a busy file makes the writer drop the row
_QUEUE_MAX = 2000

SURFACES = ("app", "ai_app")

# What only the page knows: one per real screen (ui.svelte.ts SCREENS), and a short list of actions.
SCREEN_KINDS = tuple("screen_" + s for s in (
    "overview", "findings", "briefing", "ask", "activity", "library", "calls", "templates", "panels",
    "projects", "graph", "conflicts", "schema", "settings"))
ACTION_KINDS = ("recording_started", "recording_finished", "import_started", "output_built",
                "panel_opened", "conflict_opened", "source_opened", "mark_useful", "mark_wrong")
APP_KINDS = SCREEN_KINDS + ACTION_KINDS

# What an AI app calls: the slim tools, and `manage` with its action name when it is on this list.
TOOL_KINDS = ("search", "read", "map", "run_script", "remember", "answer", "what_changed")
MANAGE_ACTIONS = (
    # reads
    "resolve", "describe_entity", "get_document", "get_topology", "memory_status", "list_profiles",
    "review_batch", "recipes", "recipe", "panels", "panel", "overview", "save_answer", "saved_answer",
    "calls", "call_brief", "sessions", "pages", "page", "requests", "findings", "week", "recall_check",
    # writes and admin
    "ingest", "ingest_document", "ingest_file", "redact", "retract", "merge", "alias", "propose",
    "review_decide", "prune", "prune_undo", "distrust", "purge", "use_profile", "create_profile",
    "delete_profile", "schema", "extend", "promote_property", "unify_property", "setup_apply",
    "recipe_save", "recipe_remove", "panel_save", "panel_remove", "overview_propose", "names_propose", "call_import",
    "finding_claim",
    # templates and panels
    "template_add", "template_list", "template_show", "template_remove", "template_fill",
    "template_outputs", "template_samples", "panel_export",
    # help
    "help",
)
MANAGE_KINDS = tuple("manage_" + a for a in MANAGE_ACTIONS) + ("manage_other",)
AI_KINDS = TOOL_KINDS + MANAGE_KINDS + ("mark_useful", "mark_wrong")
# the allowlist's own literals: what is stored is the value found here, never the caller's object
_KIND_LITERALS: Dict[str, str] = {k: k for k in (*APP_KINDS, *AI_KINDS, "other")}
ALLOWED_KINDS = frozenset(_KIND_LITERALS)

OK, RAISED, REFUSED = 1, 0, 2

_SCHEMA = (
    "CREATE TABLE IF NOT EXISTS event (id INTEGER PRIMARY KEY AUTOINCREMENT, at REAL NOT NULL, "
    "surface TEXT NOT NULL, kind TEXT NOT NULL, ms INTEGER NOT NULL, ok INTEGER NOT NULL, "
    "reply_chars INTEGER NOT NULL, slot INTEGER)",
    "CREATE INDEX IF NOT EXISTS event_at ON event (at)",
    "CREATE TABLE IF NOT EXISTS slot (slot INTEGER PRIMARY KEY AUTOINCREMENT, token TEXT NOT NULL UNIQUE)",
)

_LOCK = threading.Lock()                     # the one connection
_STATE: Dict[str, Any] = {"path": None, "conn": None, "pruned": False, "dead": False}
_SLOT_CACHE: Dict[Tuple[str, str], int] = {}
_Q: "queue.Queue[Tuple[Any, ...]]" = queue.Queue(maxsize=_QUEUE_MAX)
_THREAD: Dict[str, Any] = {"t": None}
_THREAD_LOCK = threading.Lock()


# ── where it lives, and the switch ─────────────────────────────────────────────────────────────

def support_dir() -> str:
    env = os.getenv("CG_SUPPORT_DIR")
    if env and env.strip():
        return os.path.expanduser(env.strip())
    return os.path.join(os.path.expanduser("~"), "Library", "Application Support", "CanonGraph")


def _env_off() -> bool:
    return (os.getenv("CG_USAGE_LOG") or "on").strip().lower() in ("0", "off", "false", "no")


def _marker() -> str:
    return os.path.join(support_dir(), OFF_MARKER)


def enabled() -> bool:
    if _env_off():
        return False
    try:
        return not os.path.exists(_marker())
    except Exception:  # noqa: BLE001
        return False


def switch_state() -> Dict[str, Any]:
    """What the About switch shows: on or off, and whether the environment (not the switch) turned it off."""
    return {"enabled": enabled(), "environment_off": _env_off()}


def set_enabled(on: bool) -> Dict[str, Any]:
    """The About switch: off creates the marker file, on removes it. Changes no project."""
    p = _marker()
    try:
        if on:
            try:
                os.unlink(p)
            except FileNotFoundError:
                pass
        else:
            os.makedirs(os.path.dirname(p), mode=0o700, exist_ok=True)
            fd = os.open(p, os.O_CREAT | os.O_WRONLY, 0o600)
            os.close(fd)
    except OSError as exc:
        logger.debug("usage switch: %s", type(exc).__name__)
    return switch_state()


def _path() -> str:
    return os.path.join(support_dir(), FILENAME)


def _private_file(path: str) -> None:
    """Create the file owner-only before SQLite opens it (the -wal / -shm files follow its mode)."""
    if not os.path.exists(path):
        fd = os.open(path, os.O_CREAT | os.O_RDWR, 0o600)
        os.close(fd)
    try:
        os.chmod(path, 0o600)
    except OSError:
        pass


def _move_aside(path: str) -> None:
    """A damaged file leaves with its -wal and -shm, so the fresh file never replays a stale one."""
    os.replace(path, path + ".damaged")
    for suffix in ("-wal", "-shm"):
        try:
            os.replace(path + suffix, path + ".damaged" + suffix)
        except FileNotFoundError:
            pass
        except OSError:
            try:
                os.unlink(path + suffix)
            except OSError:
                pass


def _open(path: str) -> sqlite3.Connection:
    os.makedirs(os.path.dirname(path), mode=0o700, exist_ok=True)
    _private_file(path)
    conn = sqlite3.connect(path, timeout=_BUSY_WAIT, check_same_thread=False)
    try:
        conn.execute("PRAGMA synchronous=OFF")
        try:
            conn.execute("PRAGMA journal_mode=WAL")
        except sqlite3.OperationalError:
            pass                                    # busy right now: the default journal still works
        for stmt in _SCHEMA:
            conn.execute(stmt)
        conn.commit()
    except Exception:
        conn.close()
        raise
    return conn


def _connect(path: str) -> sqlite3.Connection:
    """The one connection for this path (called with _LOCK held). A damaged file is moved aside once
    and started afresh; a busy one raises and the row is dropped."""
    if _STATE["conn"] is not None and _STATE["path"] == path:
        return _STATE["conn"]
    _close()
    try:
        conn = _open(path)
    except sqlite3.DatabaseError as exc:
        if isinstance(exc, sqlite3.OperationalError):
            raise                                   # locked / disk full: not damage
        try:
            _move_aside(path)
        except OSError:
            raise exc
        conn = _open(path)
    _STATE.update(path=path, conn=conn, pruned=False)
    return conn


def _close() -> None:
    conn = _STATE.get("conn")
    _STATE.update(path=None, conn=None, pruned=False)
    if conn is not None:
        try:
            conn.close()
        except Exception:  # noqa: BLE001
            pass


def flush(timeout: float = 3.0) -> None:
    """Wait (at most `timeout`) until every queued row is written. Tests, the rollup and shutdown."""
    end = time.monotonic() + timeout
    while _Q.unfinished_tasks and time.monotonic() < end:
        time.sleep(0.002)


def close() -> None:
    """Write what is queued, release the open file and forget what this process learned (tests; shutdown)."""
    flush()
    with _LOCK:
        _close()
        _STATE["dead"] = False
    _SLOT_CACHE.clear()


atexit.register(flush)


# ── the one write function ─────────────────────────────────────────────────────────────────────

def _num(v: Any, hi: float) -> float:
    if isinstance(v, bool) or not isinstance(v, (int, float)):
        return 0.0
    f = float(v)
    if not math.isfinite(f) or f < 0:
        return 0.0
    return min(f, hi)


def clean_kind(kind: Any) -> str:
    """The allowlist's own literal for `kind`, else `other`. Only an exact built-in `str` counts."""
    if type(kind) is str:
        return _KIND_LITERALS.get(kind, "other")
    return "other"


def bucket(n: Any) -> int:
    """The smallest power of two at or above `n`; 0 stays 0."""
    v = int(_num(n, _MAX_CHARS))
    return 0 if v <= 0 else 1 << (v - 1).bit_length()


def _slot_value(v: Any) -> int:
    if isinstance(v, bool) or not isinstance(v, int) or v < 0 or v > _MAX_SLOT:
        return 0
    return v


def _project_ctx() -> Optional[Tuple[str, str, bool]]:
    """(project folder, data folder, may-write-the-token-file) of the project ALREADY bound in this
    process; None when there is none. Reads only: never resolves, opens or creates a project."""
    try:
        from . import server as S
        b = S._CG_TARGET.get()
        r = b.resolved if b is not None else S._RESOLVED
        if r is None or not getattr(r, "root", ""):
            return None
        may = os.getenv("CG_READ_ONLY") != "1"
        if may:
            from . import bgpriority as _bgp
            may = (S._role_allows("writer") and not _bgp.is_background() and not _bgp.creation_forbidden()
                   and getattr(S._PINNED, "store", None) is None)
        return str(r.root), str(getattr(r, "data_dir", "") or r.root), bool(may)
    except Exception:  # noqa: BLE001
        return None


def record(surface: Any, kind: Any, ms: Any = 0, ok: Any = OK, reply_chars: Any = 0,
           slot: Any = "auto") -> None:
    """One row, queued for the writer thread. Never raises, never blocks. A surface outside the two is
    not recorded; a kind outside the allowlist is recorded as `other`; every number is coerced (a
    non-number becomes 0). `ok`: 1 answered, 0 raised, 2 refused or error text. `slot` "auto" (the
    default) is the project already open in this process (0 if none); an int is taken as given."""
    try:
        if type(surface) is not str or surface not in SURFACES or not enabled():
            return
        row = (_path(), time.time(), surface, clean_kind(kind), int(round(_num(ms, _MAX_MS))),
               2 if (type(ok) is int and ok == 2) else (1 if (ok is True or (type(ok) is int and ok == 1)) else 0),
               bucket(reply_chars),
               ("auto", _project_ctx()) if slot == "auto" else ("fixed", _slot_value(slot)))
        _ensure_thread()
        _Q.put_nowait(row)
    except Exception as exc:  # noqa: BLE001 (a full queue drops the row)
        logger.debug("usage log: %s", type(exc).__name__)


def _ensure_thread() -> None:
    t = _THREAD["t"]
    if t is not None and t.is_alive():
        return
    with _THREAD_LOCK:
        t = _THREAD["t"]
        if t is None or not t.is_alive():
            t = threading.Thread(target=_writer, name="usage-log-writer", daemon=True)
            _THREAD["t"] = t
            t.start()


def _writer() -> None:
    while True:
        row = _Q.get()
        try:
            _write(row)
        except Exception as exc:  # noqa: BLE001
            logger.debug("usage log write: %s", type(exc).__name__)
        finally:
            _Q.task_done()


def _write(row: Tuple[Any, ...]) -> None:
    path, at, surface, kind, ms, ok, chars, slot_arg = row
    with _LOCK:
        if _STATE["dead"]:
            return
        for attempt in (0, 1):
            try:
                conn = _connect(path)
                sl = _slot_for(conn, path, slot_arg[1]) if slot_arg[0] == "auto" else slot_arg[1]
                cur = conn.execute(
                    "INSERT INTO event (at, surface, kind, ms, ok, reply_chars, slot) VALUES (?,?,?,?,?,?,?)",
                    (at, surface, kind, ms, ok, chars, sl))
                n = int(cur.lastrowid or 0)
                if n > MAX_ROWS:
                    conn.execute("DELETE FROM event WHERE id <= ?", (n - MAX_ROWS,))
                if not _STATE["pruned"] or n % _AGE_EVERY == 0:
                    _STATE["pruned"] = True
                    conn.execute("DELETE FROM event WHERE at < ?", (time.time() - MAX_DAYS * 86400,))
                conn.commit()
                return
            except sqlite3.DatabaseError as exc:
                try:
                    if _STATE["conn"] is not None:
                        _STATE["conn"].rollback()
                except Exception:  # noqa: BLE001
                    pass
                if isinstance(exc, sqlite3.OperationalError) and "malformed" not in str(exc):
                    return                          # busy, full disk: this row is dropped, nothing else changes
                _close()                            # damage found while open: reopen once (which moves it aside)
                if attempt == 1:
                    _STATE["dead"] = True
                    logger.warning("usage log: the file is damaged; logging stopped for this process")
                    return


# ── project slots ──────────────────────────────────────────────────────────────────────────────

def _token_of(root: str, data_dir: str, may_write: bool) -> Optional[str]:
    """The random token kept in the project's own folder. Made only when the project may be written
    to right now; never derived from a name."""
    p = os.path.join(root, SLOT_FILENAME)
    try:
        with open(p, "r", encoding="utf-8") as fh:
            tok = json.load(fh).get("token")
        if isinstance(tok, str) and 16 <= len(tok) <= 64 and all(c in "0123456789abcdef" for c in tok):
            return tok
    except (OSError, ValueError, AttributeError):
        pass
    if not may_write:
        return None
    try:
        from . import bgworker
        if bgworker.is_going_away(data_dir):
            return None
    except Exception:  # noqa: BLE001
        return None
    tok = secrets.token_hex(12)
    fd, tmp = tempfile.mkstemp(prefix=SLOT_FILENAME + ".", suffix=".tmp", dir=root)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            json.dump({"token": tok}, fh)
        os.replace(tmp, p)
    except OSError:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        return None
    return tok


def _slot_for(conn: sqlite3.Connection, path: str, ctx: Optional[Tuple[str, str, bool]]) -> int:
    """The bound project's slot (assigned on first use); 0 when there is none or it may not be written to."""
    try:
        if not ctx:
            return 0
        root, data_dir, may = ctx
        key = (path, root)
        if key in _SLOT_CACHE:
            return _SLOT_CACHE[key]
        tok = _token_of(root, data_dir, may)
        if tok is None:
            return 0
        row = conn.execute("SELECT slot FROM slot WHERE token=?", (tok,)).fetchone()
        if row is None:
            cur = conn.execute("INSERT INTO slot (token) VALUES (?)", (tok,))
            sl = int(cur.lastrowid)
        else:
            sl = int(row[0])
        _SLOT_CACHE[key] = sl
        return sl
    except Exception as exc:  # noqa: BLE001
        logger.debug("usage log slot: %s", type(exc).__name__)
        return 0


# ── the AI-app hook ────────────────────────────────────────────────────────────────────────────

_REFUSAL_PREFIXES = (
    "search failed:", "what_changed:", "not saved:", "script error [", "remember needs", "no entity \"",
    "no document \"", "no action \"", "bad arguments for", "CG_READ_ONLY=1:", "CANONGRAPH_LOCK_MEMORIES=1:",
    "The user said no", "mark: verdict", "args must be",
)
_REFUSAL_FORMS = re.compile(r"^[A-Za-z_]+(?::| ) ?(?:error:|failed:)")


def refused_or_error(result: Any) -> bool:
    """True when a reply is, by the slim surface's own forms, a refusal or an error returned as text
    (or a dict carrying `error`). A prefix heuristic: a reply in a form not listed counts as answered."""
    try:
        if isinstance(result, dict):
            return bool(result.get("error"))
        if isinstance(result, str):
            head = result.lstrip()[:120]
            return head.startswith(_REFUSAL_PREFIXES) or bool(_REFUSAL_FORMS.match(head))
    except Exception:  # noqa: BLE001
        pass
    return False


def _size(result: Any) -> int:
    """Length for text; for a list or dict its item count (no serialising of a large reply)."""
    if isinstance(result, str):
        return len(result)
    if isinstance(result, (dict, list, tuple)):
        return len(result)
    return 0


def manage_kind(bound: Dict[str, Any]) -> str:
    """The kind of one `manage` call: its action when allowlisted, `mark_useful` / `mark_wrong` for a
    mark with a valid verdict, else `manage_other`. Reads the action and the verdict only."""
    try:
        act = str(bound.get("action") or "").strip()
        if act == "mark":
            raw = bound.get("args")
            if isinstance(raw, str):
                raw = json.loads(raw)
            verdict = raw.get("verdict") if isinstance(raw, dict) else None
            v = verdict.strip().lower() if isinstance(verdict, str) else ""
            return {"useful": "mark_useful", "wrong": "mark_wrong"}.get(v, "manage_other")
        return "manage_" + act if act in MANAGE_ACTIONS else "manage_other"
    except Exception:  # noqa: BLE001
        return "manage_other"


def tracked(kind: Any) -> Callable:
    """Wrap an AI-app tool: one row per call (surface `ai_app`), the reply and any error passed
    through exactly as before. `kind` is a string or a function of the bound arguments that returns
    one. Independent of `question_log.logged`: wrap either way round."""
    def wrap(fn: Callable) -> Callable:
        sig = inspect.signature(fn)

        def kind_of(args, kwargs) -> str:
            if not callable(kind):
                return clean_kind(kind)
            try:
                return clean_kind(kind(sig.bind_partial(*args, **kwargs).arguments))
            except Exception:  # noqa: BLE001
                return "other"

        def done(args, kwargs, t0, result, err) -> None:
            try:
                k = kind_of(args, kwargs)
                outcome = RAISED if err is not None else (REFUSED if refused_or_error(result) else OK)
                record("ai_app", k, (time.perf_counter() - t0) * 1000, outcome, _size(result))
            except Exception:  # noqa: BLE001
                pass

        if inspect.iscoroutinefunction(fn):
            @functools.wraps(fn)
            async def run_async(*args, **kwargs):
                from . import bgpriority as _bgp
                t0 = time.perf_counter()
                result, err = None, None
                _bgp.tool_enter()
                try:
                    result = await fn(*args, **kwargs)
                    return result
                except BaseException as e:
                    err = e
                    raise
                finally:
                    _bgp.tool_leave()
                    done(args, kwargs, t0, result, err)
            return run_async

        @functools.wraps(fn)
        def run(*args, **kwargs):
            from . import bgpriority as _bgp
            t0 = time.perf_counter()
            result, err = None, None
            _bgp.tool_enter()                # the project's background work waits for this call
            try:
                result = fn(*args, **kwargs)
                return result
            except BaseException as e:
                err = e
                raise
            finally:
                _bgp.tool_leave()
                done(args, kwargs, t0, result, err)
        return run
    return wrap



# ── the rollup ─────────────────────────────────────────────────────────────────────────────────

SEARCH_THEN_READ_S = 120.0
SEARCH_THEN_SEARCH_S = 90.0

NOTES = [
    "failures are split in two: `raised` = the tool raised an exception; `refused_or_error` = it "
    "returned a refusal or an error as text in one of the slim surface's known forms (a prefix "
    "heuristic: an error in a form not listed counts as answered).",
    "ai_app signals are an upper bound on follow-through, not proof a search found its answer: every "
    "AI app on the project is counted together, only the slim `read` tool counts as a read, a read "
    "that failed still counts, and rows are ordered by when each call finished.",
    "reply size is a power-of-two bucket of the reply's length in characters (item count for a reply "
    "that is not text); days are this Mac's local days; slot 0 means no project was known.",
]


def _pct(sorted_vals: List[int], q: float) -> int:
    if not sorted_vals:
        return 0
    i = max(0, min(len(sorted_vals) - 1, int(math.ceil(q * len(sorted_vals))) - 1))
    return int(sorted_vals[i])


def _median(sorted_vals: List[int]) -> int:
    n = len(sorted_vals)
    if not n:
        return 0
    mid = n // 2
    return int(sorted_vals[mid]) if n % 2 else int(round((sorted_vals[mid - 1] + sorted_vals[mid]) / 2))


def derived_signals(rows: List[Tuple[float, str, Optional[int]]]) -> Dict[str, Any]:
    """From (time, kind, slot) of AI-app rows in row order: searches followed by a read within 2
    minutes, and by another search within 90 seconds with no read between. Order and times only;
    each project slot is read on its own."""
    by_slot: Dict[Any, List[Tuple[float, str]]] = {}
    for at, kind, slot in rows:
        by_slot.setdefault(slot, []).append((at, kind))
    searches = then_read = then_search = 0
    for seq in by_slot.values():
        for i, (at, kind) in enumerate(seq):
            if kind != "search":
                continue
            searches += 1
            for at2, k2 in seq[i + 1:]:
                if at2 - at > SEARCH_THEN_READ_S:
                    break
                if k2 == "read":
                    then_read += 1
                    break
            for at2, k2 in seq[i + 1:]:
                if at2 - at > SEARCH_THEN_SEARCH_S or k2 == "read":
                    break
                if k2 == "search":
                    then_search += 1
                    break

    def share(n: int) -> Optional[float]:
        return round(n / searches, 4) if searches else None
    return {"searches": searches,
            "search_then_read_within_2min_upper_bound": {"count": then_read, "share": share(then_read)},
            "search_then_search_within_90s_no_read": {"count": then_search, "share": share(then_search)}}


def summary(days: Any = 7, write_file: bool = True, now: Optional[float] = None) -> Dict[str, Any]:
    """Counts only. `days` is clamped to 1..180. The file is written only while the log is on."""
    try:
        d = int(days)
    except (TypeError, ValueError):
        d = 7
    d = max(1, min(MAX_DAYS, d))
    now = time.time() if now is None else now
    flush()
    out: Dict[str, Any] = {"days": d, "total": 0, "surfaces": {}, "kinds": {}, "per_day": {},
                           "per_project_slot": {}, "ai_app_signals": derived_signals([]), "notes": list(NOTES)}
    path = _path()
    rows: List[Tuple[Any, ...]] = []
    if os.path.exists(path):
        try:
            conn = sqlite3.connect("file:" + path + "?mode=ro", uri=True, timeout=1.0)
            try:
                rows = conn.execute(
                    "SELECT at, surface, kind, ms, ok, slot FROM event WHERE at >= ? ORDER BY id",
                    (now - d * 86400,)).fetchall()
            finally:
                conn.close()
        except sqlite3.Error:
            rows = []
    per_kind: Dict[str, Dict[str, Any]] = {}
    ai_rows: List[Tuple[float, str, Optional[int]]] = []
    for at, surface, kind, ms, ok, slot in rows:
        kind = clean_kind(kind)
        surface = surface if surface in SURFACES else "app"
        out["total"] += 1
        out["surfaces"][surface] = out["surfaces"].get(surface, 0) + 1
        k = per_kind.setdefault(kind, {"calls": 0, "raised": 0, "refused_or_error": 0, "ms": []})
        k["calls"] += 1
        if ok == RAISED:
            k["raised"] += 1
        elif ok == REFUSED:
            k["refused_or_error"] += 1
        k["ms"].append(int(ms))
        day = time.strftime("%Y-%m-%d", time.localtime(at))
        out["per_day"][day] = out["per_day"].get(day, 0) + 1
        sk = str(slot) if isinstance(slot, int) and slot > 0 else "0"
        out["per_project_slot"][sk] = out["per_project_slot"].get(sk, 0) + 1
        if surface == "ai_app":
            ai_rows.append((float(at), kind, sk))
    for kind in sorted(per_kind):
        v = sorted(per_kind[kind]["ms"])
        out["kinds"][kind] = {"calls": per_kind[kind]["calls"], "raised": per_kind[kind]["raised"],
                              "refused_or_error": per_kind[kind]["refused_or_error"],
                              "median_ms": _median(v), "p90_ms": _pct(v, 0.9)}
    out["per_day"] = dict(sorted(out["per_day"].items()))
    out["ai_app_signals"] = derived_signals(ai_rows)
    if write_file and enabled():
        _write_summary(out)
    return out


def _write_summary(data: Dict[str, Any]) -> None:
    """A unique private temp file in the same folder, then an atomic rename."""
    tmp = None
    try:
        folder = support_dir()
        os.makedirs(folder, mode=0o700, exist_ok=True)
        fd, tmp = tempfile.mkstemp(prefix=SUMMARY_FILENAME + ".", suffix=".tmp", dir=folder)
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            json.dump(data, fh, indent=1, sort_keys=True)
        os.chmod(tmp, 0o600)
        os.replace(tmp, os.path.join(folder, SUMMARY_FILENAME))
        tmp = None
    except Exception as exc:  # noqa: BLE001
        logger.debug("usage summary: %s", type(exc).__name__)
    finally:
        if tmp:
            try:
                os.unlink(tmp)
            except OSError:
                pass


# ── REST ───────────────────────────────────────────────────────────────────────────────────────

async def rest_event(request):
    """POST /v1/usage_event {kind}: a screen opened or a person action, from the page. Only `kind` is
    read, and only an app kind is kept (anything else is `other`). Always answers ok."""
    from starlette.responses import JSONResponse
    kind = None
    try:
        body = await request.json()
        if isinstance(body, dict):
            kind = body.get("kind")
    except Exception:  # noqa: BLE001
        kind = None
    record("app", kind if type(kind) is str and kind in APP_KINDS else "other")
    return JSONResponse({"ok": True})


async def rest_summary(request):
    """GET /v1/usage_summary?days=N (default 7, at most 180): counts only; also written to
    usage_summary.json beside the log (only while the log is on)."""
    import asyncio
    from starlette.responses import JSONResponse
    raw = request.query_params.get("days")
    return JSONResponse(await asyncio.to_thread(summary, raw if raw is not None else 7))


async def rest_switch(request):
    """GET /v1/usage_log -> {enabled, environment_off}; POST {enabled: bool} turns the log on or off
    (creates or removes usage_log.off in the support folder). Changes no project."""
    import asyncio
    from starlette.responses import JSONResponse
    if request.method == "POST":
        try:
            body = await request.json()
        except Exception:  # noqa: BLE001
            body = None
        want = body.get("enabled") if isinstance(body, dict) else None
        if isinstance(want, bool):
            return JSONResponse(await asyncio.to_thread(set_enabled, want))
    return JSONResponse(switch_state())
