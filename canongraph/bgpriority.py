"""cg38 — who waits for the store's one lock first.

The embedded log store has ONE connection and one lock; every read and every write of the engine
takes it for the length of a single statement. A background rebuild (the graph snapshot, the trust
index, the autonomy Context, the warm-up) is tens of thousands of such statements in a tight loop,
and a thread that releases the lock and takes it again at once usually wins it back before a
waiting request wakes — so an accept or a dossier read queued behind a rebuild measured 0.5-1.5 s
for a few milliseconds of its own work.

Background threads mark themselves (`mark()`); the store counts requests waiting for its lock
(`waiting()` / `entering()` / `leaving()`), and a marked thread steps aside (`yield_to_foreground()`)
while any are. Nothing else changes: the same statements run, in the same lock.
"""
import threading
import time
from contextlib import contextmanager

_LOCAL = threading.local()
_COUNT_LOCK = threading.Lock()
_WAITING = 0
_MAX_STEP_ASIDE = 0.05          # a background thread never gives way for longer than this at once


def mark() -> None:
    """Call first thing in a background thread."""
    _LOCAL.background = True


def never_create() -> None:
    """cg277: call first thing in a background thread that sleeps or waits and then asks "which
    project is open". From here on this thread's `server._resolved()` never creates the project
    "default" (nor any other) and `server._backend()` never opens one: with nothing open, or no
    active project left, both raise `ProjectGone`, which every such thread ends on quietly."""
    _LOCAL.never_create = True


def creation_forbidden() -> bool:
    return bool(getattr(_LOCAL, "never_create", False))


def is_background() -> bool:
    return bool(getattr(_LOCAL, "background", False))


def entering() -> None:
    global _WAITING
    with _COUNT_LOCK:
        _WAITING += 1


def leaving() -> None:
    global _WAITING
    with _COUNT_LOCK:
        _WAITING -= 1


def waiting() -> int:
    return _WAITING


def yield_to_foreground() -> None:
    """For a marked thread, before it asks for the lock: wait (briefly) while a request is waiting."""
    if not getattr(_LOCAL, "background", False) or not _WAITING:
        return
    end = time.monotonic() + _MAX_STEP_ASIDE
    while _WAITING and time.monotonic() < end:
        time.sleep(0.001)


# ── an AI app's tool call comes first ────────────────────────────────────────────────────────────
# One Python process runs one thread at a time. An AI app's connector starts several whole-project
# jobs when it opens (the pages, the conflicts index, the quiet passes); on a 1,500-document
# project they ran for minutes beside the first questions, and each question got a fifth of the
# process: a search that takes 2 s alone took 4 minutes. While a tool call is in flight, every
# whole-project job that comes to the store waits: only the named jobs below, which no reply waits
# for (never the caller's own helpers, never a thread that holds the store's lock). After
# `_MAX_TOOL_ASIDE` seconds of one call a job goes on, so nothing waits for ever, but at a tenth of
# its pace (`_TOOL_REST`) while the call lasts: at full pace again, four such jobs made a first
# search of 10 s take 33-90 s on a 1,500-document project.
_WHOLE_PROJECT_JOBS = ("canongraph-quiet", "cg-derived-build", "cg-subject-pages",
                       "canongraph-model-warmup", "table-row-index")
_TOOL_LOCK = threading.Lock()
_TOOLS_IN_FLIGHT = 0
_TOOL_EPOCH = 0
_MAX_TOOL_ASIDE = 8.0
_TOOL_REST = 9.0                # after that: seconds of rest for each second of work ...
_MAX_TOOL_REST = 2.0            # ... and at most this long at once
_LAST_TOOL = [time.monotonic()] # when a tool call last began or ended (or this process began)


def tool_enter() -> None:
    global _TOOLS_IN_FLIGHT, _TOOL_EPOCH
    with _TOOL_LOCK:
        _TOOLS_IN_FLIGHT += 1
        _TOOL_EPOCH += 1
        _LAST_TOOL[0] = time.monotonic()
    _LOCAL.tool = getattr(_LOCAL, "tool", 0) + 1


def tool_leave() -> None:
    global _TOOLS_IN_FLIGHT
    with _TOOL_LOCK:
        _TOOLS_IN_FLIGHT = max(0, _TOOLS_IN_FLIGHT - 1)
        _LAST_TOOL[0] = time.monotonic()
    _LOCAL.tool = max(0, getattr(_LOCAL, "tool", 0) - 1)


def tools_in_flight() -> int:
    return _TOOLS_IN_FLIGHT


def wait_for_quiet(spell_s: float, limit_s: float = 900.0) -> None:
    """For a whole-project job nobody waits for, before it starts: return once no tool call has run
    for `spell_s` seconds, or after `limit_s` whatever happens (it then makes way as every job does)."""
    end = time.monotonic() + limit_s
    while time.monotonic() < end:
        left = 1.0 if _TOOLS_IN_FLIGHT else spell_s - (time.monotonic() - _LAST_TOOL[0])
        if left <= 0:
            return
        time.sleep(min(left, 1.0))


class Shared:
    """Something one thread works out and others may wait for (a `lastgood` entry, a page build).
    The job standing aside for a tool call must not do so while that very call waits for it."""
    __slots__ = ("waiting",)

    def __init__(self) -> None:
        self.waiting = 0


@contextmanager
def waiting_on(shared: Shared):
    """Around a wait for `shared` to be worked out by another thread."""
    with _TOOL_LOCK:
        shared.waiting += 1
    try:
        yield
    finally:
        with _TOOL_LOCK:
            shared.waiting -= 1


@contextmanager
def working_on(shared: Shared):
    """Around the work itself, on the thread that does it."""
    held = _LOCAL.__dict__.setdefault("working", [])
    held.append(shared)
    try:
        yield
    finally:
        held.pop()


class Turn:
    """A lock around work that one thread does and others wait for, as a `with` block: the wait and
    the work are both counted, so a background job inside it never makes way for the very call that
    waits for it (each search of a new chat waited 2 s that way)."""
    __slots__ = ("lock", "shared")

    def __init__(self, lock=None) -> None:
        self.lock = lock or threading.Lock()
        self.shared = Shared()

    def locked(self) -> bool:
        return self.lock.locked()

    def __enter__(self) -> "Turn":
        with waiting_on(self.shared):
            self.lock.acquire()
        _LOCAL.__dict__.setdefault("working", []).append(self.shared)
        return self

    def __exit__(self, *exc) -> None:
        _LOCAL.working.remove(self.shared)
        self.lock.release()


def _awaited() -> bool:
    return any(s.waiting for s in _LOCAL.__dict__.get("working", ()))


def stand_aside_for_tool(holds_lock: bool = False) -> None:
    """Called where a thread comes to the store. Returns at once unless a tool call is in flight
    on another thread."""
    if not _TOOLS_IN_FLIGHT or holds_lock or getattr(_LOCAL, "tool", 0):
        return
    if not threading.current_thread().name.startswith(_WHOLE_PROJECT_JOBS):
        return
    epoch = _TOOL_EPOCH
    if getattr(_LOCAL, "aside_epoch", None) != epoch:
        _LOCAL.aside_epoch, _LOCAL.aside_left = epoch, _MAX_TOOL_ASIDE
        _LOCAL.worked_from = None
    since = getattr(_LOCAL, "worked_from", None)
    if _LOCAL.aside_left <= 0 and since is not None:          # the long wait is used up: work and rest
        end = time.monotonic() + min(_MAX_TOOL_REST, _TOOL_REST * (time.monotonic() - since))
        while _TOOLS_IN_FLIGHT and time.monotonic() < end and not _awaited():
            time.sleep(0.01)
    while _TOOLS_IN_FLIGHT and _LOCAL.aside_left > 0 and not _awaited():
        t0 = time.monotonic()                     # the time that passed, not the time asked for: a
        time.sleep(0.01)                          # background thread's sleep can last many times longer
        _LOCAL.aside_left -= max(0.01, time.monotonic() - t0)
    _LOCAL.worked_from = time.monotonic()
