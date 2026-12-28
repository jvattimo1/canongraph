"""One pacing rule for the app's own background passes (cg325).

The engine starts several passes by itself: the call-summary catch-up, Reading, the Overview build,
re-reading, the search self-check and the re-check of stored calls. Each has its own idea of "quiet" and
its own timers. This module is the one gate they share:

  * `turn(name, S)` -> a turn (use it in `with`) or None. At most ONE self-started pass holds a turn at a
    time in this process. A refused pass asks again at its next poll, so it WAITS; `refusal(name)` says why
    and who holds the turn. Passes that already keep a lock file across processes (re-reading's `run.lock`)
    keep it: this gate adds nothing across processes.
  * ORDER is the precedence when several are due: the call summaries, Reading, the Overview build,
    re-reading, the search check, the call re-check. A pass that is due and asked in the last WAIT_TTL_S
    holds back every pass after it, so the next free turn goes to the first of them.
  * The person's own click (`turn(name, click=True)`) is never refused. It does not wait for a turn, but
    while one runs nothing self-started begins.
  * `busy_reason(S)` is the one answer to "is the Mac busy with something the person is doing": a call
    being recorded or transcribed, an import running, memory pressure. A turn is refused with it, so every
    pass is held by the same rule; each pass keeps its own extra rules (daily limits, agreement, "something
    new").
  * A gap of CG_IDLE_GAP_S (60 s) after one pass ends before a DIFFERENT pass starts, so they do not run
    back to back the moment imports go quiet. The same pass going on (the catch-up writing the next call)
    is not held by it; it keeps its own pace.
  * A turn held longer than HOLD_MAX_S is reported (`overran`) and released for self-started passes.
  * `status(S)` is what the app shows: {running, since, waiting, held, line, ...}.
"""
from __future__ import annotations

import itertools
import logging
import os
import threading
import time
from typing import Any, Dict, List, Optional

_log = logging.getLogger("canongraph")

ORDER = ("summaries", "figures", "reading", "overview", "rereading", "recallcheck", "recheck")
LABELS = {
    "summaries": "Writing call summaries",
    "figures": "Correcting figures shown in thousands",
    "reading": "Reading your documents",
    "overview": "Updating the Overview",
    "rereading": "Re-reading with what is new",
    "recallcheck": "Checking that search finds your documents",
    "recheck": "Re-checking stored calls",
}
REASONS = {
    "recording": "A call is being recorded or transcribed.",
    "importing": "An import is running.",
    "memory": "The Mac is short of memory.",
    "unknown": "The Mac's state could not be read.",
}
DEFAULT_GAP_S = 60.0
HOLD_MAX_S = 1800.0          # a turn held longer than this is reported; released if its pass's thread is gone
HOLD_HARD_S = 4 * 3600.0     # cg330: ... and released even while it runs only past this (a hung pass)
WAIT_TTL_S = 180.0           # a pass that asked this recently is still "waiting" (the slowest poll is 60 s)
DEFAULT_STARVE_S = 600.0     # cg330: a pass refused by the gate this long goes before the order of precedence

_now = time.monotonic        # tests replace it
_L = threading.Lock()
_HOLD: Optional[Dict[str, Any]] = None             # {name, token, since (monotonic), at (wall)}
_CLICKS: Dict[int, Dict[str, Any]] = {}            # token -> {name, since, at}
_WAIT: Dict[str, float] = {}                       # name -> when it last asked and was refused
_REFUSED: Dict[str, Dict[str, Any]] = {}           # name -> {code, holder, note}
_FIRST: Dict[str, float] = {}                      # cg330: name -> when the gate first refused it (this wait)
_LAST: Dict[str, Any] = {"end": None, "name": None}
_OVERRAN: Dict[str, Any] = {"name": None}
_TOKENS = itertools.count(1)
_GEN = [0]                                         # cg330: bumped by _reset; a turn from before it clears nothing


def gap_s() -> float:
    try:
        return max(0.0, float(os.getenv("CG_IDLE_GAP_S") or DEFAULT_GAP_S))
    except ValueError:
        return DEFAULT_GAP_S


def starve_s() -> float:
    """cg330: how long the gate may refuse one pass before it goes first (the bound on every wait)."""
    try:
        return max(0.0, float(os.getenv("CG_IDLE_STARVE_S") or DEFAULT_STARVE_S))
    except ValueError:
        return DEFAULT_STARVE_S


def label(name: str) -> str:
    return LABELS.get(name, name)


def _rank(name: str) -> int:
    return ORDER.index(name) if name in ORDER else len(ORDER)


# -- what the Mac is busy with -----------------------------------------------------------------------

def busy_reason(S=None, heavy: bool = False) -> Optional[str]:
    """Why self-started work should hold off now: "recording" (a call being recorded or transcribed),
    "importing" (a call import, a file import, queued files in the open project), "memory" (kernel memory
    pressure, `sysmem.pressed_for_idle_work`; `heavy`, for a pass that may run a model ON THIS MAC, keeps the
    stricter check: any `sysmem.pressure()` other than "ok", swap included), or None."""
    try:
        from .calls import calllist, jobs, recording
        if recording.call_in_progress():
            return "recording"
        with jobs._LOCK:
            if any(j.get("state") in calllist._IN_FLIGHT for j in jobs._JOBS.values()):
                return "importing"
    except Exception:  # noqa: BLE001 - the calls feature absent or unreadable never holds work back
        pass
    try:
        from . import import_queue
        if import_queue.readers_alive():
            return "importing"
    except Exception:  # noqa: BLE001
        pass
    if S is not None:
        try:
            if S._job_store().pending_imports():
                return "importing"
        except Exception:  # noqa: BLE001
            pass
    try:
        from . import sysmem
        if (sysmem.pressure() != "ok") if heavy else sysmem.pressed_for_idle_work():
            return "memory"
    except Exception:  # noqa: BLE001
        pass
    return None


# -- turns --------------------------------------------------------------------------------------------

class Turn:
    """A granted turn. Use it in `with`; leaving it (an exception included) releases it. `release()` is safe
    to call twice."""

    def __init__(self, name: str, token: int, click: bool):
        self.name, self.token, self.click = name, token, click
        self._done = False
        self._worked = True
        self._gen = _GEN[0]

    def __enter__(self) -> "Turn":
        return self

    def __exit__(self, *exc) -> bool:
        self.release()
        return False

    def nothing(self) -> None:
        """cg330: the pass found nothing to do in its turn: its release leaves no gap behind it, so a pass
        that is due at every poll but refuses itself for its own reason never holds the others back."""
        self._worked = False

    def release(self) -> None:
        global _HOLD
        with _L:
            if self._done or self._gen != _GEN[0]:
                return
            self._done = True
            if self.click:
                _CLICKS.pop(self.token, None)
            elif _HOLD is not None and _HOLD["token"] == self.token:
                _HOLD = None
            else:
                return                      # it overran and was released already: nothing of its own to clear
            if self._worked:
                _LAST.update(end=_now(), name=self.name)


def _expire_locked(now: float) -> None:
    global _HOLD
    for k in [k for k, t in _WAIT.items() if now - t > WAIT_TTL_S]:
        del _WAIT[k]
        _FIRST.pop(k, None)
    if _HOLD is not None and now - _HOLD["since"] > HOLD_MAX_S:
        # cg330: reported at HOLD_MAX_S; released then only when the thread that took it is gone. A pass
        # still running (Reading a large project) keeps it, so no second pass starts beside it; a hung
        # one is released at HOLD_HARD_S so the others are not held for ever.
        th = _HOLD.get("thread")
        gone = th is None or not th.is_alive()
        if not _HOLD.get("reported"):
            _HOLD["reported"] = True
            _OVERRAN["name"] = _HOLD["name"]
            _log.warning("background pass %s held its turn for over %d s%s", _HOLD["name"], int(HOLD_MAX_S),
                         "; released it" if gone else "; it is still running")
        if gone or now - _HOLD["since"] > HOLD_HARD_S:
            _OVERRAN["name"] = _HOLD["name"]
            _LAST.update(end=now, name=_HOLD["name"])
            _HOLD = None


def _refuse(name: str, code: str, holder: Optional[str], note: str, now: Optional[float] = None) -> None:
    _REFUSED[name] = {"code": code, "holder": holder, "note": note}
    if now is not None:                     # refused by the gate itself: its wait counts
        _FIRST.setdefault(name, now)


def _blocking(now: float, name: str) -> List[str]:
    """The passes other than `name` that are due and could use a turn: asked in the last WAIT_TTL_S and
    not held by a reason of their own (cg330: a pass the Mac holds back, such as the catch-up under the
    stricter memory check, must not hold back the passes after it)."""
    return [n for n, t in _WAIT.items()
            if n != name and now - t <= WAIT_TTL_S and (_REFUSED.get(n) or {}).get("code") not in REASONS]


def turn(name: str, S=None, click: bool = False, heavy: bool = False) -> Optional[Turn]:
    """Ask for the turn to run pass `name`. Returns a Turn (hold it in `with`) or None, after which
    `refusal(name)` says why. A click is always granted."""
    global _HOLD
    why = None if click else busy_reason(S, heavy)
    with _L:
        now = _now()
        _expire_locked(now)
        token = next(_TOKENS)
        if click:
            _CLICKS[token] = {"name": name, "since": now, "at": time.time()}
            _REFUSED.pop(name, None)
            return Turn(name, token, True)
        _WAIT[name] = now
        if why:
            # held for its own reason (the Mac): it cannot use a turn, so it holds back nobody
            # (`_blocking`) and its wait does not count towards going first
            _refuse(name, why, None, REASONS.get(why, why))
            _FIRST.pop(name, None)
            return None
        if _HOLD is not None:
            _refuse(name, "held", _HOLD["name"], f"{label(_HOLD['name'])} has the turn.", now)
            return None
        if _CLICKS:
            who = next(iter(_CLICKS.values()))["name"]
            _refuse(name, "click", who, f"You started {label(who).lower()}; it goes first.", now)
            return None
        others = _blocking(now, name)
        # cg330: the bound on every wait. A pass the gate has refused for starve_s() goes first, the one
        # waiting longest first, before the order of precedence and before the same pass going on.
        limit = starve_s()
        starved = sorted((n for n in list(others) + [name] if n in _FIRST and now - _FIRST[n] >= limit),
                         key=lambda n: _FIRST[n])
        if starved and starved[0] != name:
            _refuse(name, "waiting", starved[0], f"{label(starved[0])} has waited longest.", now)
            return None
        ahead = [] if starved else [n for n in sorted(others, key=_rank) if _rank(n) < _rank(name)]
        if ahead:
            _refuse(name, "waiting", ahead[0], f"{label(ahead[0])} is due first.", now)
            return None
        end = _LAST["end"]
        if end is not None and _LAST["name"] != name and now - end < gap_s():
            _refuse(name, "gap", None, "Resting for a moment between background jobs.", now)
            return None
        _WAIT.pop(name, None)
        _REFUSED.pop(name, None)
        _FIRST.pop(name, None)
        _HOLD = {"name": name, "token": token, "since": now, "at": time.time(), "thread": threading.current_thread()}
        return Turn(name, token, False)


def refusal(name: str) -> Optional[Dict[str, Any]]:
    """Why `name` was last refused, {code, holder, note}; None if it was granted since."""
    with _L:
        r = _REFUSED.get(name)
        return dict(r) if r else None


def drop_waiting(name: str) -> None:
    """A pass that is no longer due (its work was done elsewhere) stops holding back the ones after it."""
    with _L:
        _WAIT.pop(name, None)
        _FIRST.pop(name, None)


# -- what the person sees -----------------------------------------------------------------------------

def status(S=None) -> Dict[str, Any]:
    """{running: name | None, since: epoch seconds | None, waiting: [names], held: sentence | None, line,
    overran}. `held` is why the waiting passes wait; with nothing waiting it is None."""
    global _HOLD
    why = None
    with _L:
        has_wait = bool(_WAIT)
    if has_wait:
        why = busy_reason(S)
    with _L:
        now = _now()
        _expire_locked(now)
        running, since = None, None
        if _HOLD is not None:
            running, since = _HOLD["name"], _HOLD["at"]
        elif _CLICKS:
            c = min(_CLICKS.values(), key=lambda v: v["since"])
            running, since = c["name"], c["at"]
        waiting: List[str] = sorted((n for n in _WAIT if n != running), key=_rank)
        held: Optional[str] = None
        if waiting:
            if why:
                held = REASONS.get(why, why)
            elif running:
                held = f"{label(running)} has the turn."
            elif _LAST["end"] is not None and now - _LAST["end"] < gap_s():
                held = "Resting for a moment between background jobs."
        if running:
            line = label(running) + "…"
        elif waiting:
            line = "Waiting: " + ", ".join(label(n).lower() for n in waiting) + ("." if not held else f". {held}")
        else:
            line = ""
        return {"running": running, "since": since, "waiting": waiting, "held": held, "line": line,
                "overran": _OVERRAN["name"], "labels": {n: label(n) for n in ([running] if running else []) + waiting}}


def _reset() -> None:
    """Forget everything (the test suite: one test's passes must not hold back the next's)."""
    global _HOLD
    with _L:
        _HOLD = None
        _GEN[0] += 1
        _CLICKS.clear()
        _WAIT.clear()
        _REFUSED.clear()
        _FIRST.clear()
        _LAST.update(end=None, name=None)
        _OVERRAN["name"] = None
