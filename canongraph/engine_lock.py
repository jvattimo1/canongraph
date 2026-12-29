"""Is another process serving this memory? — an advisory lock file, now that no graph engine
holds one.

Kùzu's single-writer FILE lock did two jobs. It stopped two engines writing one graph (which is
what produced the "memory in use" 409 whenever an agent's `canongraph serve` raced the app's
sidecar), and — as a side effect — it let `profile rename`/`delete` see that a live server had the
memory open and refuse to move the directory out from under it.

SQLite needs no single writer: two engines on one `log.sqlite` serialize their writes with
BEGIN IMMEDIATE + busy_timeout and read concurrently under WAL, so the first job is simply gone —
two processes may now serve the same memory. The second job still matters, so it is kept
explicitly: every open embedded graph store holds a SHARED `flock` on `<data_dir>/engine.lock` for
its lifetime, and `in_use()` asks for an EXCLUSIVE one without blocking. Any live holder in another
process makes that fail, which is exactly "someone is serving this memory".

Same-process semantics match Kùzu's: a probe never reports THIS process as the holder (the caller
is expected to drop its own cached handles first, as delete/rename already do). POSIX only — on a
platform without `fcntl` there is no lock and `in_use()` reports False (the pre-existing
TOCTOU-tolerant stance of the probe; see profile.graph_in_use).
"""
import os
import threading
from typing import Dict, Optional

try:
    from canongraph import osport as fcntl
except ImportError:  # pragma: no cover - Windows
    fcntl = None

LOCK_NAME = "engine.lock"

_MUTEX = threading.Lock()
_HELD: Dict[str, int] = {}      # realpath(data_dir) -> number of live handles in THIS process


def _key(data_dir: str) -> str:
    return os.path.realpath(data_dir)


class Handle:
    __slots__ = ("fd", "key")

    def __init__(self, fd: int, key: str):
        self.fd, self.key = fd, key


def hold(data_dir: str) -> Optional[Handle]:
    """Take a SHARED lock on the memory for as long as the returned handle lives. Never raises:
    a memory that cannot carry a lock file (read-only media, no fcntl) opens without one."""
    if fcntl is None or not data_dir:
        return None
    try:
        fd = os.open(os.path.join(data_dir, LOCK_NAME), os.O_RDWR | os.O_CREAT, 0o600)
    except OSError:
        return None
    try:
        # Blocking on purpose: the only EXCLUSIVE holder is an `in_use()` probe, which releases
        # within microseconds.
        fcntl.flock(fd, fcntl.LOCK_SH)
    except OSError:
        os.close(fd)
        return None
    key = _key(data_dir)
    with _MUTEX:
        _HELD[key] = _HELD.get(key, 0) + 1
    return Handle(fd, key)


def release(handle: Optional[Handle]) -> None:
    if handle is None or handle.fd < 0:
        return
    with _MUTEX:
        n = _HELD.get(handle.key, 0) - 1
        if n > 0:
            _HELD[handle.key] = n
        else:
            _HELD.pop(handle.key, None)
    try:
        os.close(handle.fd)          # closing the descriptor drops its flock
    except OSError:
        pass
    handle.fd = -1


def in_use(data_dir: str) -> bool:
    """True iff ANOTHER process currently holds this memory open. See the module docstring for
    the same-process rule."""
    if fcntl is None or not data_dir:
        return False
    path = os.path.join(data_dir, LOCK_NAME)
    if not os.path.exists(path):
        return False
    try:
        fd = os.open(path, os.O_RDWR)
    except OSError:
        return False
    try:
        with _MUTEX:
            mine = _HELD.get(_key(data_dir), 0) > 0
        if mine:
            # This process's own shared lock would make an exclusive probe fail whether or not
            # anyone ELSE holds one, so the probe cannot answer here. Report "not in use by
            # another", exactly as Kùzu's per-process lock did; callers drop their own handles first.
            return False
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except (BlockingIOError, PermissionError):
            return True
        except OSError:
            return False
        fcntl.flock(fd, fcntl.LOCK_UN)
        return False
    finally:
        os.close(fd)
