"""One run at a time across engines: the claim file of the re-reading pass and of a call summary (s7/L1).

A claim is a file made with O_CREAT|O_EXCL that holds its owner's stamp: process id, that process's start
time (the stamp the call queue uses, `calls/jobs.py`, so a reused pid is not taken for the owner) and a
token of its own. The rules:

  * the owner is gone (its pid is not running, or the pid now belongs to another process): the claim is
    taken over at once;
  * the owner is running: the claim holds while the file's mtime is younger than `stale_s` (the owner
    touches it as it works), as it always did; a run wedged for longer lapses;
  * a file with no stamp (an older engine wrote it): the mtime rule alone, as before.

Two engines that both see the same stale claim must not both take it over, and a release must never
remove a claim another engine now holds. So every take-over, and every release, runs under a short
flock on a guard file beside the claim (the findings claims and the call queue use the same kind of
lock), re-reads the claim once the guard is held, and removes it only if it is still the one that was
judged (take-over) or still carries the releaser's own token (release). The guard is held for a few
file operations, never across a run; it is taken after any in-process lock of the callers.
"""
from __future__ import annotations

import json
import os
import time
import uuid
from pathlib import Path
from typing import Any, Dict, Optional


def _guard(p: Path):
    from .xlock import file_lock
    return file_lock(str(p) + ".guard")


def _stamp() -> Dict[str, Any]:
    from .calls.jobs import _owner_stamp
    return {**_owner_stamp(), "token": uuid.uuid4().hex}


def _read(p: Path) -> Optional[Dict[str, Any]]:
    try:
        got = json.loads(p.read_text(encoding="utf-8"))
        return got if isinstance(got, dict) else None
    except (OSError, ValueError):
        return None


def _owner_gone(st: Optional[Dict[str, Any]]) -> bool:
    """True only when the stamp names a process that is provably not running."""
    if not st:
        return False
    pid = st.get("pid")
    if not isinstance(pid, int) or isinstance(pid, bool) or pid <= 1:
        return False
    if pid == os.getpid():
        return False                   # this process: the callers' own in-process set speaks for it
    try:
        from canongraph import osport
        osport.probe(pid)
    except ProcessLookupError:
        return True
    except OSError:
        return False
    start = st.get("start")
    if isinstance(start, int):
        from .calls.jobs import _start_of
        now = _start_of(pid)
        return now is not None and now != start
    return False


def _create(p: Path, stamp: Dict[str, Any]) -> bool:
    try:
        fd = os.open(str(p), os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
    except FileExistsError:
        return False
    try:
        os.write(fd, json.dumps(stamp).encode("utf-8"))
    finally:
        os.close(fd)
    return True


def warm(p: Path) -> None:
    """s7/F5: read what `claim` would otherwise read under a caller's lock (this process's start
    time, the claim owner's) so the `ps` calls happen before the caller takes its in-process lock."""
    try:
        from .calls.jobs import _own_epoch
        _own_epoch()
        _owner_gone(_read(p))
    except Exception:  # noqa: BLE001
        pass


def claim(p: Path, stale_s: float) -> Optional[str]:
    """The claimant's token when the claim is now this process's; None when another engine's holds."""
    stamp = _stamp()                               # `ps` for this process's start: once, no lock held
    try:
        if _create(p, stamp):
            return stamp["token"]
        # s7/F5: whether the owner is running is judged HERE, holding nothing (it may run `ps`);
        # under the guard the stamp is read again and the verdict is used only if it is unchanged.
        seen = _read(p)
        gone = _owner_gone(seen)
        with _guard(p):
            if _create(p, stamp):                  # it was released while this waited
                return stamp["token"]
            try:
                age = time.time() - p.stat().st_mtime
            except OSError:
                return stamp["token"] if _create(p, stamp) else None
            if _read(p) != seen:
                return None                        # another engine took it meanwhile: not judged
            if age < stale_s and not gone:
                return None
            try:
                p.unlink()                         # the owner died or wedged: its claim lapses
            except OSError:
                return None
            return stamp["token"] if _create(p, stamp) else None
    except OSError:
        return None


def release(p: Path, token: Optional[str]) -> None:
    """Remove the claim only if it still carries `token`: a claim another engine took over stays.
    With no token (s7/F6), only a claim stamped with THIS process (pid and start time) is removed."""
    try:
        from .calls.jobs import _own_epoch
        own = _own_epoch() if token is None else None      # outside the guard: may run `ps` once
        with _guard(p):
            held = _read(p)
            if token is None:
                if not held or held.get("pid") != os.getpid() or held.get("start") != own:
                    return
            elif held is None and p.exists():
                return                             # not stamped by this process: not its claim
            elif held is not None and held.get("token") != token:
                return
            try:
                p.unlink()
            except OSError:
                pass
    except OSError:
        pass


def fresh(p: Path, stale_s: float) -> bool:
    """Is a run going: the claim exists, is young, and its owner is not provably gone."""
    try:
        if time.time() - p.stat().st_mtime >= stale_s:
            return False
    except OSError:
        return False
    return not _owner_gone(_read(p))
