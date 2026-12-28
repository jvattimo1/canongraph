"""When heavy background model work may run (CanonGraph 2.1, Track C — the scheduling policy).

THE POLICY. Interactive work (Ask's answers) uses whatever model is loaded, whenever the user asks.
HEAVY BACKGROUND passes — relation/property filling, schema design/refine, adjudication,
re-extraction, spot-check scoring, overnight batch — run only on AC power and when the machine is
not under memory pressure or throttling. The desktop shell decides (it can read pmset/sysctl; the
engine cannot, and a headless engine has no battery to protect) and tells the engine with the same
call that announces the model: `POST /api/v1/llm/endpoint {..., defer: "on battery" | null,
role: "interactive" | "batch"}`.

WHAT "DEFER" MEANS HERE. A background job that finds `defer` set WAITS on its own lane — it does
not fail, does not drop its document, and does not run. Ingest never waits on it: the spotter's
proposals are filed before the model lane is even queued (server._run_spotter_for_job), and the
model lane is its own thread. When the reason clears (plugged in) the job continues; when the model
goes away while waiting, the job ends exactly as a model-off job does.

WHAT "BATCH" MEANS. An overnight (Colibri) model streams experts from disk at ~1 tok/s. It is
announced with `role: "batch"`, and `answer` then declines to route a question to it — Ask shows
the passages and says why, instead of looking broken for a minute.

Deliberately NOT in llm.py (which other tracks edit): this is conductor policy, not transport.
"""
from __future__ import annotations

import threading
import time
from typing import Callable, Dict, Optional

ROLES = ("interactive", "batch")

_LOCK = threading.Lock()
_CHANGED = threading.Condition(_LOCK)
_STATE: Dict[str, Optional[str]] = {"defer": None, "role": "interactive"}


def validate(role, defer) -> None:
    """ValueError unless `role` ∈ ROLES (or None) and `defer` is a short string (or None)."""
    if role is not None and role not in ROLES:
        raise ValueError(f"'role' must be one of {ROLES}")
    if defer is not None and (not isinstance(defer, str) or not defer.strip() or len(defer) > 200):
        raise ValueError("'defer' must be a short reason string or null")


def set_state(role: Optional[str] = None, defer: Optional[str] = None) -> Dict:
    validate(role, defer)
    with _CHANGED:
        _STATE["role"] = role or "interactive"
        _STATE["defer"] = defer.strip() if defer else None
        _CHANGED.notify_all()
    return snapshot()


def clear() -> Dict:
    """The model went away: nothing to defer FOR, and no batch endpoint any more."""
    return set_state(None, None)


def snapshot() -> Dict:
    with _LOCK:
        return {"paused": _STATE["defer"], "role": _STATE["role"]}


def deferred() -> Optional[str]:
    """The reason heavy background work is waiting ("on battery"), or None when it may run."""
    with _LOCK:
        return _STATE["defer"]


def background_allowed() -> bool:
    return deferred() is None


def interactive_ok() -> bool:
    """May an interactive answer be routed to the loaded model? Not when it is a batch model."""
    with _LOCK:
        return _STATE["role"] != "batch"


def wait_until_allowed(*, still_wanted: Callable[[], bool] = lambda: True,
                       on_wait: Optional[Callable[[str], None]] = None,
                       timeout: Optional[float] = None, poll: float = 5.0) -> bool:
    """Block the CALLING (background) thread while work is deferred.

    Returns True when work may run, False when `still_wanted()` turned false (the model went
    away) or `timeout` passed. `on_wait(reason)` is called once, when the wait begins, so the job
    can record "deferred: on battery" where the user will see it."""
    deadline = None if timeout is None else time.monotonic() + timeout
    told = False
    with _CHANGED:
        while _STATE["defer"] is not None:
            if not still_wanted():
                return False
            if not told and on_wait is not None:
                reason = _STATE["defer"]
                _CHANGED.release()
                try:
                    on_wait(reason)
                finally:
                    _CHANGED.acquire()
                told = True
                continue
            left = None if deadline is None else deadline - time.monotonic()
            if left is not None and left <= 0:
                return False
            _CHANGED.wait(poll if left is None else min(poll, left))
    return still_wanted()


def _reset_for_tests() -> None:
    clear()
