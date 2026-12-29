"""An advisory lock on a file, shared by every process on the Mac (flock): the pattern the call queue
(`calls/jobs.py` `_file_lock`) and the findings claims (`findings._claims_lock`) already use, in one place.

The kernel drops a flock when its process ends, however it ends, so a crashed owner never leaves a
claim that blocks the others: a lock FILE left behind with nobody holding it blocks nothing.
Where there is no flock (or the folder cannot be written) the block runs unlocked, as those two do:
the lock only keeps processes from overwriting each other's work, it is never what makes a call work.

    with file_lock(path) as lk:                  # waits its turn (use for short changes)
        ...
    with file_lock(path, blocking=False) as lk:  # never waits
        if lk.held: ...                          # False: another process holds it right now
"""
from __future__ import annotations

import threading
from pathlib import Path
from typing import Dict, Union

_HELD_LOCK = threading.Lock()
_HELD: Dict[str, int] = {}          # path -> how many holders in THIS process (s7: "ours or another's?")


def held_here(path: Union[str, Path]) -> bool:
    """True while a `file_lock` on `path` is held by this process."""
    with _HELD_LOCK:
        return _HELD.get(str(path), 0) > 0


def held_elsewhere(path: Union[str, Path]) -> bool:
    """True when ANOTHER process holds the flock on `path` right now (a non-blocking probe that
    takes and drops the lock at once). False when this process holds it, when nobody does, and where
    there is no flock."""
    if held_here(path):
        return False
    with file_lock(path, blocking=False, track=False) as lk:
        return not lk.held


def rebuild_claim_path(log):
    """The file whose flock says "a process is rebuilding this project's projections" (s7/H2); None
    for a store that is not on disk. It sits beside the store; a flock is dropped by the kernel when
    its process ends, so a crashed engine's claim never outlives it (the file left behind is inert)."""
    try:
        if not log._on_file():
            return None
        return str(log.db_path) + ".rebuild.lock"
    except Exception:  # noqa: BLE001
        return None


class file_lock:
    def __init__(self, path: Union[str, Path], blocking: bool = True, track: bool = True):
        self.path, self.blocking, self.fh, self.held = Path(path), blocking, None, False
        self.track, self._counted = track, False

    def __enter__(self):
        try:
            from canongraph import osport as fcntl
            from .private_fs import private_dir
            private_dir(self.path.parent)
            self.fh = open(self.path, "a+")
            try:
                fcntl.flock(self.fh.fileno(),
                            fcntl.LOCK_EX if self.blocking else fcntl.LOCK_EX | fcntl.LOCK_NB)
                self.held = True
                if self.track:
                    self._counted = True
                    with _HELD_LOCK:
                        _HELD[str(self.path)] = _HELD.get(str(self.path), 0) + 1
            except BlockingIOError:
                self.fh.close()
                self.fh, self.held = None, False
        except (OSError, ImportError, AttributeError):
            if self.fh is not None:
                self.fh.close()
            self.fh = None
            self.held = True                    # no flock here: go ahead unlocked
        return self

    def __exit__(self, *exc):
        if self._counted:
            self._counted = False
            with _HELD_LOCK:
                _HELD[str(self.path)] = max(0, _HELD.get(str(self.path), 1) - 1)
        if self.fh is not None:
            try:
                from canongraph import osport as fcntl
                fcntl.flock(self.fh.fileno(), fcntl.LOCK_UN)
            finally:
                self.fh.close()
                self.fh = None
        return False
