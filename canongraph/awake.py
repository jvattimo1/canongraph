"""cg43 — keep the Mac awake while the engine is working through documents.

A 300-document data room is hours of background work; the owner closes the lid or walks away, the
Mac sleeps, and the wall clock keeps running while the work does not. MEASURED (cg43,
.superpowers/sdd/extract-slow-report.md): the two documents reported as 3.5 h and 10 h took 6 and
24 minutes of AWAKE time — the Mac was asleep for the rest (`pmset -g log`: lid closed on battery,
one dark-wake of about a minute every quarter hour). Nothing in the engine held a power assertion.

`hold()` is a context manager that runs `caffeinate -i -s -w <our pid>` for as long as any
`hold()` is open (re-entrant, thread-safe, one child process at a time):

  * `-i`  no IDLE sleep — a Mac left alone keeps working (battery or AC);
  * `-s`  no system sleep while on AC power (macOS ignores it on battery);
  * `-w`  macOS ends the assertion when this process exits, however it exits.

It cannot override a CLOSED LID on battery: macOS sleeps then whatever is asserted. It is a no-op
off macOS, when `caffeinate` is missing, or with `CG_KEEP_AWAKE=0`; a failure to start it is
swallowed — never a reason for a document not to be read.
"""
from __future__ import annotations

import contextlib
import os
import shutil
import subprocess
import sys
import threading
import time
from typing import Optional

_LOCK = threading.Lock()
_HELD = 0
_PROC: Optional[subprocess.Popen] = None


def enabled() -> bool:
    if (os.getenv("CG_KEEP_AWAKE") or "").strip().lower() in ("0", "off", "false", "no"):
        return False
    return sys.platform == "darwin"


def active() -> bool:
    """A caffeinate child is currently holding the assertion (tests, status)."""
    with _LOCK:
        return _PROC is not None and _PROC.poll() is None


def _start() -> Optional[subprocess.Popen]:
    exe = shutil.which("caffeinate") or ("/usr/bin/caffeinate"
                                         if os.path.exists("/usr/bin/caffeinate") else None)
    if not exe:
        return None
    try:
        return subprocess.Popen([exe, "-i", "-s", "-w", str(os.getpid())],
                                stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                                stderr=subprocess.DEVNULL)
    except Exception:  # noqa: BLE001 — never the reason work does not run
        return None


def _stop(proc: Optional[subprocess.Popen]) -> None:
    if proc is None:
        return
    try:
        proc.terminate()
        proc.wait(timeout=2)
    except Exception:  # noqa: BLE001
        pass


@contextlib.contextmanager
def hold():
    """Keep the Mac awake for the length of the `with` block (nests; shared across threads)."""
    global _HELD, _PROC
    if not enabled():
        yield
        return
    with _LOCK:
        _HELD += 1
        if _HELD == 1 and (_PROC is None or _PROC.poll() is not None):
            _PROC = _start()
    try:
        yield
    finally:
        stop = None
        with _LOCK:
            _HELD -= 1
            if _HELD <= 0:
                _HELD = 0
                stop, _PROC = _PROC, None
        _stop(stop)


class Stopwatch:
    """Wall time vs AWAKE time for one piece of work (shared by transcription and extraction).

    macOS's monotonic clock stops while the Mac sleeps and the wall clock does not, so the gap is
    the time asleep: "4.9 h" reads as "24 min of work, 4.5 h asleep". Elsewhere the two agree.
    """

    def __init__(self) -> None:
        self._m0 = time.monotonic()
        self._w0 = time.time()

    def stats(self) -> dict:
        awake_s = max(time.monotonic() - self._m0, 1e-6)
        wall_s = max(time.time() - self._w0, awake_s)
        return {"wall_s": round(wall_s, 1), "awake_s": round(awake_s, 1),
                "asleep_s": round(max(0.0, wall_s - awake_s), 1)}
