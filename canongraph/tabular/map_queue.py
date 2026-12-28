"""The model table mapper's coordinator (Graph Build 2.0, B2 fix round 1): ONE queue and ONE
worker per memory.

An import used to start its own thread. A folder drop of N workbooks then started N threads, each
with its own snapshot of the cache, so two documents with the same layout both asked the model, and
the per-import budget multiplied by N. Now every import ENQUEUES a job here, keyed by its memory
(the data directory), and one worker per memory drains the queue in order:

  * a job still waiting for the same document is REPLACED by the newer one (a folder watch saving a
    workbook three times maps it once, from its latest version);
  * the worker runs one job at a time, so a layout answered for one document is a cache hit for
    the next (`model_map` re-reads the log before every call and also de-duplicates calls in flight,
    for callers outside this queue);
  * the number of model processes at once is bounded process-wide in `model_map`
    (`MAX_CONCURRENT_CALLS`), and so is the per-memory call budget per time window.

The worker is a daemon thread that exits when its queue is empty; it binds the job's memory
itself (the runner does: `server._run_table_mapping_job`), never the caller's context.
"""
from __future__ import annotations

import logging
import threading
import time
from collections import OrderedDict
from typing import Any, Callable, Dict, Optional

log = logging.getLogger(__name__)

_COND = threading.Condition()
# memory key -> OrderedDict(doc_id -> (job, runner)); a worker per key while it has work
_QUEUES: Dict[str, "OrderedDict[str, Any]"] = {}
_WORKERS: Dict[str, threading.Thread] = {}
_RUNNING: Dict[str, int] = {}
_SEQ = [0]


def submit(key: str, job: Dict[str, Any], runner: Callable[[Dict[str, Any]], None]) -> None:
    """Queue `job` for the memory `key`; start that memory's worker when none is running. A job
    already waiting for the same `job["doc_id"]` is replaced (the newer one is the truth)."""
    key = str(key)
    with _COND:
        q = _QUEUES.setdefault(key, OrderedDict())
        doc = job.get("doc_id")
        if doc is None:
            _SEQ[0] += 1
            doc = f"\0anon{_SEQ[0]}"
        q.pop(doc, None)
        q[doc] = (job, runner)
        w = _WORKERS.get(key)
        if w is None or not w.is_alive():
            w = threading.Thread(target=_work, args=(key,), name=f"cg-table-map-{len(_WORKERS)}",
                                 daemon=True)
            _WORKERS[key] = w
            w.start()
        _COND.notify_all()


def _work(key: str) -> None:
    while True:
        with _COND:
            q = _QUEUES.get(key)
            if not q:
                _QUEUES.pop(key, None)
                if _WORKERS.get(key) is threading.current_thread():
                    _WORKERS.pop(key, None)
                _COND.notify_all()
                return
            _doc, (job, runner) = q.popitem(last=False)
            _RUNNING[key] = _RUNNING.get(key, 0) + 1
        try:
            runner(job)
        except Exception:  # noqa: BLE001 — one job never takes the memory's worker down
            log.warning("table mapping job failed", exc_info=True)
        finally:
            with _COND:
                _RUNNING[key] -= 1
                if not _RUNNING[key]:
                    _RUNNING.pop(key, None)
                _COND.notify_all()


def pending(key: Optional[str] = None) -> int:
    """Jobs waiting or running (for one memory, or all)."""
    with _COND:
        if key is not None:
            return len(_QUEUES.get(str(key)) or ()) + _RUNNING.get(str(key), 0)
        return sum(len(q) for q in _QUEUES.values()) + sum(_RUNNING.values())


def wait_idle(timeout: float = 30.0) -> bool:
    """Block until every queue is drained and no job runs (tests, the eval harness)."""
    end = time.monotonic() + timeout
    with _COND:
        while any(_QUEUES.values()) or _RUNNING:
            left = end - time.monotonic()
            if left <= 0:
                return False
            _COND.wait(min(left, 0.2))
    return True


def _reset_for_tests() -> None:
    with _COND:
        for q in _QUEUES.values():
            q.clear()
        _COND.notify_all()
