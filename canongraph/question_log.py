"""A local log of what was asked and what it cost: one row per question to the memory.

The user's own analytics (tokens, response time, use, trend) and the answer cache are built on this.
It sits in its own file beside the memory, not in the event log, because asking a question changes
nothing about the memory and must not move the log signature that keys the derived indexes.

Nothing here leaves the machine, and a failure to log never reaches the caller. It holds the
question's text, so it goes with the memory when the memory is deleted. CG_QUESTION_LOG=off stops it.
"""
from __future__ import annotations

import functools
import inspect
import json
import logging
import os
import sqlite3
import threading
import time
from typing import Any, Callable, Dict, List, Optional

logger = logging.getLogger(__name__)

FILENAME = "question_log.sqlite"
MAX_ROWS = 50_000
MAX_QUESTION_CHARS = 500
_LOCK = threading.Lock()
_SCHEMA = """CREATE TABLE IF NOT EXISTS question (
    id INTEGER PRIMARY KEY, at REAL NOT NULL, tool TEXT NOT NULL, question TEXT,
    reply_chars INTEGER NOT NULL, ms REAL NOT NULL, ok INTEGER NOT NULL)"""


def enabled() -> bool:
    return (os.getenv("CG_QUESTION_LOG") or "on").strip().lower() not in ("0", "off", "false", "no")


def _path() -> Optional[str]:
    from . import server as S
    root = S._resolved().root
    return os.path.join(root, FILENAME) if root else None


def _connect(path: str) -> sqlite3.Connection:
    conn = sqlite3.connect(path, timeout=1.0)
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("PRAGMA synchronous=NORMAL")
    conn.execute(_SCHEMA)
    return conn


def record(tool: str, question: Any, reply_chars: int, ms: float, ok: bool = True) -> None:
    """One row. Never raises: the answer matters more than the log of it."""
    if not enabled():
        return
    try:
        path = _path()
        if not path:
            return
        text = None if question is None else str(question)[:MAX_QUESTION_CHARS]
        with _LOCK:
            conn = _connect(path)
            try:
                cur = conn.execute("INSERT INTO question (at, tool, question, reply_chars, ms, ok) "
                                   "VALUES (?,?,?,?,?,?)",
                                   (time.time(), tool, text, int(reply_chars), float(ms), int(ok)))
                if cur.lastrowid % 1000 == 0:
                    conn.execute("DELETE FROM question WHERE id <= ?", (cur.lastrowid - MAX_ROWS,))
                conn.commit()
            finally:
                conn.close()
    except Exception as exc:  # noqa: BLE001
        logger.debug("question log: %s", exc)


def rows(limit: int = 1000) -> List[Dict[str, Any]]:
    path = _path()
    if not path or not os.path.exists(path):
        return []
    conn = _connect(path)
    try:
        conn.row_factory = sqlite3.Row
        return [dict(r) for r in conn.execute("SELECT * FROM question ORDER BY id DESC LIMIT ?",
                                              (int(limit),))]
    finally:
        conn.close()


def _size(result: Any) -> int:
    if isinstance(result, str):
        return len(result)
    try:
        return len(json.dumps(result, default=str))
    except Exception:  # noqa: BLE001
        return 0


def _tick() -> None:
    try:
        from . import seenalready
        seenalready.tick()
    except Exception:                                                   # noqa: BLE001
        pass


def _text_of(arg: Any, args, kwargs, sig) -> Any:
    if arg is None:
        return None
    try:
        bound = sig.bind_partial(*args, **kwargs).arguments
    except TypeError:
        return None
    if callable(arg):
        try:
            return arg(bound)
        except Exception:  # noqa: BLE001
            return None
    v = bound.get(arg)
    if isinstance(v, (dict, list)):
        try:
            return json.dumps(v, default=str)
        except Exception:  # noqa: BLE001
            return None
    return v


def _names_other_project(args, kwargs, sig) -> bool:
    """True when the call names a project other than the one this process is bound to (a `profile`
    argument, or one inside a manage call's `args`). Unsure counts as yes."""
    try:
        bound = sig.bind_partial(*args, **kwargs).arguments
    except TypeError:
        return False
    prof = bound.get("profile")
    if not prof:
        inner = bound.get("args")
        if isinstance(inner, str):
            try:
                inner = json.loads(inner)
            except ValueError:
                inner = None
        if isinstance(inner, dict):
            prof = inner.get("profile")
    if not prof:
        return False
    try:
        from . import server as S
        return bool(S._is_cross_profile(str(prof)))
    except Exception:  # noqa: BLE001
        return True


def logged(tool: str, arg: Optional[Any] = None, usage: bool = True,
           action: Optional[str] = None) -> Callable:
    """Wrap a tool. `arg` names the parameter holding the question (or is a function of the bound
    arguments); None logs use only. `usage=False` keeps the call out of the usage numbers (the
    question table) and writes only the session log; `action` names the parameter that says which
    action a `manage` call runs."""
    from . import session_log as _sl

    def wrap(fn: Callable) -> Callable:
        sig = inspect.signature(fn)

        def finish(args, kwargs, tok, result, err, t0):
            ms = (time.perf_counter() - t0) * 1000
            got = _sl.end(tok)
            other = _names_other_project(args, kwargs, sig)
            if other:
                # cg248: a call that read ANOTHER project keeps nothing of it in this project's log
                # (forgetting a document there could never reach a copy of its id here)
                got = {"returned": [], "written": got.get("written") or []}
            if usage:
                record(tool, _text_of(arg if isinstance(arg, str) else None, args, kwargs, sig),
                       _size(result), ms, err is None)
            act = None
            if action:
                act = _text_of(action, args, kwargs, sig)
                act = str(act).strip()[:60] if act else None
            _sl.record_call(tool, act, None if other else _text_of(arg, args, kwargs, sig), got, _size(result), ms,
                            None if err is None else type(err).__name__)

        if inspect.iscoroutinefunction(fn):
            @functools.wraps(fn)
            async def run_async(*args, **kwargs):
                _tick()
                t0 = time.perf_counter()
                _sl.mark_session()
                tok = _sl.begin()
                result, err = None, None
                try:
                    result = await fn(*args, **kwargs)
                    return result
                except BaseException as e:
                    err = e
                    raise
                finally:
                    finish(args, kwargs, tok, result, err, t0)
            return run_async

        @functools.wraps(fn)
        def run(*args, **kwargs):
            _tick()
            t0 = time.perf_counter()
            _sl.mark_session()
            tok = _sl.begin()
            result, err = None, None
            try:
                result = fn(*args, **kwargs)
                return result
            except BaseException as e:
                err = e
                raise
            finally:
                finish(args, kwargs, tok, result, err, t0)
        return run
    return wrap
