"""cg290: a background worker never starts a write inside the delete window.

A worker checked the going-away mark (bgworker.py) before it opened the store and once after. A
delete, rename or archive that started between that check and a LATER write was missed. Now every
write transaction a worker starts (and every reopen of the store) first asks `check()`, which does
nothing in an ordinary engine and, in a worker, asks "is my project being changed?":

  * this process's own in-memory mark (a dict lookup), and
  * ONE `os.listdir` of the on-disk `.going-away` folder, cached for `CACHE_SECONDS` (1 s), so a
    burst of writes costs one file-system call per second, not one per write. Only a name that
    carries this project's digest makes it read the marks (and so run the liveness checks).

When the mark is set the worker leaves quietly and with exit code 0 (nothing failed), BEFORE the
`BEGIN`, so no transaction is cut. No lock is added: the mark is the lock that already exists.
"""
import threading
import time
from typing import Callable, Optional

CACHE_SECONDS = 1.0

_MEM: Optional[Callable[[], bool]] = None       # () -> this process's own mark (a dict lookup, never cached)
_ARMED: Optional[Callable[[], bool]] = None     # () -> True when the on-disk mark is set (cached)
_ON_GOING: Optional[Callable[[], None]] = None  # leaves the process (never returns in production)
_AT = 0.0                                       # when the answer below was taken (monotonic)
_SET = False
_LEAVING = False
_LEAVER: Optional[int] = None                   # the thread that is leaving (cg296)
_LOCK = threading.Lock()


class ProjectGoingAway(RuntimeError):
    """cg296: raised in a worker thread that asks to write while another thread is leaving."""


def arm(on_disk: Callable[[], bool], leave: Callable[[], None],
        in_memory: Optional[Callable[[], bool]] = None) -> None:
    """Called by the worker's entry point; an ordinary engine never arms it."""
    global _ARMED, _ON_GOING, _AT, _SET, _LEAVING, _MEM, _LEAVER
    with _LOCK:
        _ARMED, _ON_GOING, _AT, _SET, _LEAVING, _MEM = on_disk, leave, 0.0, False, False, in_memory
        _LEAVER = None


def disarm() -> None:
    global _ARMED, _ON_GOING, _AT, _SET, _LEAVING, _MEM, _LEAVER
    with _LOCK:
        _ARMED, _ON_GOING, _AT, _SET, _LEAVING, _MEM = None, None, 0.0, False, False, None
        _LEAVER = None


def check() -> None:
    """Call before a write transaction begins and before a store opens. A no-op unless armed.

    The look at the mark folder runs OUTSIDE `_LOCK`: it can take the worker module's `_PLOCK`
    (for this process's own marks), and a thread that holds `_PLOCK` may be about to write."""
    global _AT, _SET, _LEAVING
    fn = _ARMED
    if fn is None:
        return
    mem = _MEM
    if mem is not None and mem():
        _SET = True                              # this process's own mark is never read from a cache
    now = time.monotonic()
    if not _SET and (not _AT or now - _AT >= CACHE_SECONDS):
        try:
            seen = bool(fn())
        except Exception:  # noqa: BLE001 - a failed look is "not going": never stops a write
            seen = False
        _AT = time.monotonic()
        if seen:
            _SET = True
    if not _SET:
        return
    global _LEAVER
    me = threading.get_ident()
    with _LOCK:
        if _LEAVING:
            if _LEAVER == me:
                return                           # the leaving thread's own last words (its log line)
            # cg296: ANOTHER thread of this worker, while the first one is on its way out: it used to
            # return here and go on to BEGIN its write, inside the window, until `os._exit` came
            raise ProjectGoingAway("this worker's project is being deleted, renamed or archived")
        _LEAVING = True
        _LEAVER = me
        leave = _ON_GOING
    if leave is not None:
        leave()
