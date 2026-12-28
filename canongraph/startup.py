"""cg166 — the START-UP QUEUE: whole-project work wanted right after launch runs ONE at a time, in
a fixed order, behind the requests.

On 1 Dec (1,493 documents, first 3 minutes after launch) every screen's first answer was computed
on its request, all at once: the documents list, gaps, what changed, its imports, activity, the
schema, the subject, contradictions, families, plus the maintenance checks inside opening the
project. Several routes answered in exactly 45 s: they waited on one holder.

Now, in the desktop engine:
  * opening a project only opens it; its checks (`server._open_checks`: table compaction, the
    table backfill, starting the worker for them) are queued here;
  * a route with nothing to serve yet answers from the value its last run saved (when the rewrite
    rule accepts it; `lastgood.route(..., persist=True)`) or "building", and queues its first
    compute here.

`enqueue(name, fn)` never blocks. One daemon thread per process (`cg-startup`) runs the queued
steps in `ORDER` (unknown names after, first come first served); a name already queued or running
is not queued twice. Each step writes one `startup_step name= seconds= waited_s=` engine line.
A step that raises is logged and dropped (the next request asks again).
"""
from __future__ import annotations

import logging
import threading
import time
from typing import Callable, Dict, List, Optional, Tuple

_log = logging.getLogger("canongraph")

# The fixed order: what opening a project needs, then what the first screens show (the Library's
# documents, Home's what changed), then the rest of the whole-project reads.
ORDER: Tuple[str, ...] = (
    "open_checks", "findings-screen", "documents", "what-changed", "what-changed-imports", "activity", "gaps",
    "contradictions", "schema", "subject", "readiness", "families", "calls",
    "conflicts-list", "conflicts-issues",
)

_CV = threading.Condition()
_QUEUE: Dict[str, Tuple[int, int, float, Callable[[], object]]] = {}  # name -> (rank, seq, t, fn)
_RUNNING: List[Optional[str]] = [None]
_THREAD: List[Optional[threading.Thread]] = [None]
_SEQ = [0]
_DONE: List[str] = []          # names run so far in this process (tests, diagnostics)


def _rank(name: str) -> int:
    base = name.split(":", 1)[0]
    try:
        return ORDER.index(base)
    except ValueError:
        return len(ORDER)


def enqueue(name: str, fn: Callable[[], object]) -> bool:
    """Queue `fn` under `name`; False when that name is already queued or running."""
    with _CV:
        if name in _QUEUE or _RUNNING[0] == name:
            return False
        _SEQ[0] += 1
        _QUEUE[name] = (_rank(name), _SEQ[0], time.monotonic(), fn)
        t = _THREAD[0]
        if t is None or not t.is_alive():
            t = threading.Thread(target=_loop, name="cg-startup", daemon=True)
            _THREAD[0] = t
            t.start()
        _CV.notify_all()
    return True


def pending(name: str) -> bool:
    with _CV:
        return name in _QUEUE or _RUNNING[0] == name


def _loop() -> None:
    try:
        from . import bgpriority
        bgpriority.mark()
    except Exception:  # noqa: BLE001
        pass
    while True:
        with _CV:
            if not _QUEUE:
                if not _CV.wait(30.0) and not _QUEUE:
                    if _THREAD[0] is threading.current_thread():
                        _THREAD[0] = None
                    return
                continue
            name = min(_QUEUE, key=lambda k: _QUEUE[k][:2])
            _rank_, _seq, t_in, fn = _QUEUE.pop(name)
            _RUNNING[0] = name
        t0 = time.monotonic()
        try:
            fn()
        except Exception:  # noqa: BLE001 - the next request asks again
            _log.warning("start-up step %s failed", name, exc_info=True)
        finally:
            dt = time.monotonic() - t0
            with _CV:
                _RUNNING[0] = None
                _DONE.append(name)
                _CV.notify_all()
            try:
                from . import enginelog
                enginelog.event("startup_step", name=name, seconds=round(dt, 2),
                                waited_s=round(t0 - t_in, 2), mem_mb=enginelog.mem_mb())
            except Exception:  # noqa: BLE001
                pass


def join(timeout: float = 30.0) -> bool:
    """Wait until nothing is queued or running (tests, shutdown). True when idle."""
    end = time.monotonic() + timeout
    with _CV:
        while _QUEUE or _RUNNING[0] is not None:
            left = end - time.monotonic()
            if left <= 0:
                return False
            _CV.wait(min(left, 0.5))
    return True


def done() -> List[str]:
    with _CV:
        return list(_DONE)


def reset() -> None:
    """Forget what is queued (tests; a project switch keeps its own guards)."""
    with _CV:
        _QUEUE.clear()
        _DONE.clear()
        _CV.notify_all()
