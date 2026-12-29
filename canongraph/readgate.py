"""cg165 - ONE gate for model reads in a process.

`spotter.parallel_width()` is the number of GLiNER2 encoder reads this process may run at once.
Before cg165 that width sized each thread POOL (`server._spotter_pass`'s `cg-spot` pool,
`spotter.read_many`'s `cg-read` pool), not the process: two pools alive at once (a document's pass
and a whole-memory probe, or any nesting) each took the full width, and a worker stack dump on
1 Dec showed at least 10 threads inside `gliner_onnx.run_encoder` at width 3. Every read holds its
onnxruntime arena at the peak of what runs concurrently, so the width is only a memory bound if it
bounds the whole process.

Here it does: every encoder call (`gliner_onnx.GLiNER2Onnx._encoder`, whoever calls it) passes
through `slot()`, a counting gate whose capacity is the current width. `resize(n)` follows each
`parallel_width()` decision; a narrower width lets the reads already running finish and admits a
new one only once fewer than `n` are in flight. The gate never changes WHAT is read, only when, so
output is unchanged. It is not re-entrant, and nothing nests inside an encoder call.
"""
from __future__ import annotations

import contextlib
import json
import os
import threading
import time
from typing import Dict, List, Optional

try:
    from canongraph import osport as fcntl
except ImportError:  # pragma: no cover - Windows
    fcntl = None

_COND = threading.Condition()
_CAP: Optional[int] = None          # None = not decided yet: decided on first use
_ACTIVE = 0
_PEAK = 0
_WAITS = 0
_NARROW: list = []                  # active `narrow(n)` limits (the smallest applies)
_GACTIVE = 0                        # cg169: reads admitted by the MACHINE-wide gate (this process)
_GWAITING = 0                       # cg169: threads of this process waiting for the machine gate

# cg169 - ONE READ LIMIT FOR THE MACHINE. The API process and the extract worker are separate
# processes, each with its own gate above, so together they could run more reads than the width
# (the 1 Dec over-subscription). Every process that reads registers `<home>/readgate/<pid>.json`
# {cap, active, waiting}; under an flock on `<home>/readgate/lock` a read is admitted only when
# (reads running in the OTHER live processes) + (this process's) < the largest cap any live
# process declared (the worker's width; a lone API process declares 1). A process with a thread
# waiting is served first (the others admit nothing new until it is in), so a busy worker cannot
# starve the API's reads. Dead pids are pruned. It only ever narrows: a process never runs more
# than its own cap. `CG_READGATE_SHARED=off` turns it off; a home that cannot hold the files
# leaves the per-process gate alone.


def _shared_on() -> bool:
    return fcntl is not None and (os.getenv("CG_READGATE_SHARED") or "on").strip().lower() \
        not in ("0", "off", "false", "no")


def _shared_dir() -> Optional[str]:
    try:
        from .profile import canongraph_home
        d = os.path.join(canongraph_home(), "readgate")
        os.makedirs(d, exist_ok=True)
        return d
    except Exception:  # noqa: BLE001
        return None


def _pid_alive(pid: int) -> bool:
    try:
        from canongraph import osport
        osport.probe(pid)
    except ProcessLookupError:
        return False
    except OSError:
        return True
    return True


_ALIVE: Dict[str, object] = {"pid": None, "dir": None, "fd": None}


def _hold_alive(d: str) -> None:
    """cg169b: hold `<pid>.alive` under an exclusive `flock` for this process's whole life. The
    kernel drops it when the process dies, however it dies (`os._exit`, SIGKILL), so a peer can
    tell a dead entry from a live one even after the pid has been given to another program (a
    worker that left with reads in flight must never keep the limit taken). Caller holds the
    directory lock."""
    pid = os.getpid()
    if _ALIVE["pid"] == pid and _ALIVE["dir"] == d:
        return
    try:
        fd = os.open(os.path.join(d, f"{pid}.alive"), os.O_RDWR | os.O_CREAT, 0o600)
    except OSError:
        return
    try:
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError:
        os.close(fd)
        return
    old = _ALIVE["fd"] if _ALIVE["pid"] == pid else None
    _ALIVE.update(pid=pid, dir=d, fd=fd)
    if isinstance(old, int):            # another home (tests): the earlier lock is not needed
        try:
            os.close(old)
        except OSError:
            pass


def _peer_alive(d: str, pid: int) -> bool:
    """Is the process that wrote `<pid>.json` still running? Only if it still holds its
    `<pid>.alive` lock: a pid that is merely in use (reused by another program) is not enough."""
    if not _pid_alive(pid):
        return False
    try:
        fd = os.open(os.path.join(d, f"{pid}.alive"), os.O_RDONLY)
    except OSError:
        return False                    # no lifetime lock: the writer is gone
    try:
        try:
            fcntl.flock(fd, fcntl.LOCK_SH | fcntl.LOCK_NB)
        except OSError:
            return True                 # held: its owner lives
        return False
    finally:
        os.close(fd)


def _peers(d: str) -> List[Dict[str, int]]:
    """The other live processes' entries (stale ones are deleted)."""
    out = []
    me = os.getpid()
    for name in os.listdir(d):
        if not name.endswith(".json"):
            continue
        try:
            pid = int(name[:-5])
        except ValueError:
            continue
        if pid == me:
            continue
        path = os.path.join(d, name)
        if not _peer_alive(d, pid):
            for p in (path, os.path.join(d, f"{pid}.alive")):
                try:
                    os.remove(p)
                except OSError:
                    pass
            continue
        try:
            with open(path, encoding="utf-8") as fh:
                e = json.load(fh)
            out.append({"cap": int(e.get("cap") or 1), "active": int(e.get("active") or 0),
                        "waiting": int(e.get("waiting") or 0)})
        except (OSError, ValueError, TypeError):
            continue
    return out


def _write_self(d: str, cap: int) -> None:
    _hold_alive(d)
    path = os.path.join(d, f"{os.getpid()}.json")
    from .private_fs import unique_tmp as _utmp
    tmp = _utmp(path)
    try:
        with open(tmp, "w", encoding="utf-8") as fh:
            json.dump({"cap": cap, "active": _GACTIVE, "waiting": _GWAITING}, fh)
        os.replace(tmp, path)
    except OSError:
        pass


@contextlib.contextmanager
def _flocked(d: str):
    fd = os.open(os.path.join(d, "lock"), os.O_RDWR | os.O_CREAT, 0o600)
    try:
        fcntl.flock(fd, fcntl.LOCK_EX)
        yield
    finally:
        os.close(fd)


def _enter_machine(cap: int) -> Optional[str]:
    """Wait for room in the machine-wide gate; returns the registry dir (None: not shared)."""
    global _GACTIVE, _GWAITING
    if not _shared_on():
        return None
    d = _shared_dir()
    if d is None:
        return None
    waiting = False
    try:
        while True:
            with _flocked(d):
                peers = _peers(d)
                limit = max([cap] + [p["cap"] for p in peers])
                others = sum(p["active"] for p in peers)
                peer_waits = any(p["waiting"] for p in peers)
                with _COND:
                    if others + _GACTIVE < limit and (waiting or not peer_waits):
                        _GACTIVE += 1
                        if waiting:
                            _GWAITING -= 1
                        _write_self(d, cap)
                        return d
                    if not waiting:
                        waiting = True
                        _GWAITING += 1
                    _write_self(d, cap)
            time.sleep(0.02)
    except BaseException:
        if waiting:
            with _COND:
                _GWAITING -= 1
        raise


def _leave_machine(d: Optional[str], cap: int) -> None:
    global _GACTIVE
    if d is None:
        return
    try:
        with _flocked(d):
            with _COND:
                _GACTIVE -= 1
            _write_self(d, cap)
    except OSError:
        with _COND:
            _GACTIVE = max(0, _GACTIVE - 1)


def _limit_locked(cap: int) -> int:
    return min([cap] + _NARROW) if _NARROW else cap


def _initial() -> int:
    try:
        from . import spotter
        return max(1, int(spotter.parallel_width()))
    except Exception:  # noqa: BLE001 - a reading that fails leaves one read at a time
        return 1


def capacity() -> int:
    with _COND:
        cap = _CAP
    if cap is None:
        resize(_initial(), only_if_unset=True)
        with _COND:
            cap = _CAP
    return int(cap or 1)


def resize(n: int, only_if_unset: bool = False) -> None:
    """Set the number of reads that may run at once (at least 1)."""
    global _CAP
    n = max(1, int(n))
    with _COND:
        if only_if_unset and _CAP is not None:
            return
        _CAP = n
        _COND.notify_all()
    if _shared_on():                  # cg169: the machine gate learns this process's width now
        d = _shared_dir()
        if d is not None:
            try:
                with _flocked(d):
                    _write_self(d, n)
            except OSError:
                pass


@contextlib.contextmanager
def slot():
    """Hold one read slot for the duration of the block."""
    global _ACTIVE, _PEAK, _WAITS
    cap = capacity()
    with _COND:
        waited = False
        while _ACTIVE >= _limit_locked(_CAP or cap):
            waited = True
            _COND.wait()
        if waited:
            _WAITS += 1
        _ACTIVE += 1
        if _ACTIVE > _PEAK:
            _PEAK = _ACTIVE
    mdir = None
    try:
        mdir = _enter_machine(cap)
    except BaseException:
        with _COND:
            _ACTIVE -= 1
            _COND.notify_all()
        raise
    try:
        yield
    finally:
        _leave_machine(mdir, cap)
        with _COND:
            _ACTIVE -= 1
            _COND.notify_all()


@contextlib.contextmanager
def narrow(n: int):
    """While the block runs, at most `n` reads run in this process (a document that took the
    worker down before is read one at a time, cg165)."""
    n = max(1, int(n))
    with _COND:
        _NARROW.append(n)
    try:
        yield
    finally:
        with _COND:
            _NARROW.remove(n)
            _COND.notify_all()


def gated(fn):
    """`fn` with every call inside `slot()` (the encoder callables)."""
    if getattr(fn, "_cg_gated", False):
        return fn

    def call(*a, **k):
        with slot():
            return fn(*a, **k)
    call._cg_gated = True          # type: ignore[attr-defined]
    call.__wrapped__ = fn          # type: ignore[attr-defined]
    return call


def stats() -> Dict[str, int]:
    with _COND:
        return {"capacity": int(_CAP or 0), "active": _ACTIVE, "peak": _PEAK, "waits": _WAITS}


def _reset_for_tests() -> None:
    global _CAP, _ACTIVE, _PEAK, _WAITS, _GACTIVE, _GWAITING
    with _COND:
        _CAP = None
        _ACTIVE = _PEAK = _WAITS = 0
        _GACTIVE = _GWAITING = 0
        _NARROW.clear()
        _COND.notify_all()
