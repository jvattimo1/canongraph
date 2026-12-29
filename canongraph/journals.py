"""cg169 - journal housekeeping for projects that are not open, and for side databases.

cg157 keeps the OPEN project's `log.sqlite-wal` short (the writer checkpoints after commits). Two
places were left: a project nobody has open keeps whatever journal it was closed with (one
`log.sqlite-wal` stood at 1.0 GB for ten days), and the open project's side databases
(`chunk_vec.sqlite`, `extraction_jobs.sqlite`, `extract_cache.sqlite`, ...) had no timed
checkpoint at all (`chunk_vec.sqlite-wal` 207 MB).

* `sweep_idle_projects(home)`: for every project folder under `home`, take an EXCLUSIVE `flock` on
  its `engine.lock` without waiting. A project any process holds open (this one included: every
  open store holds a shared lock) refuses it and is skipped untouched. Otherwise each `*.sqlite`
  beside it whose `-wal` is over `CG_JOURNAL_SWEEP_MB` (64) gets a TRUNCATE checkpoint while the
  lock is held, so nobody opens it in the middle.
* `checkpoint_side_databases(data_dir)`: the open project's side databases (every `*.sqlite`
  except `log.sqlite`, which the log store checkpoints itself): a PASSIVE checkpoint when the
  journal is over the threshold, then a TRUNCATE that waits at most 3 s for readers; a busy
  database is tried again at the next call.
* `housekeeping(home, open_dir)`: both; the health monitor calls it at launch and every
  `CG_JOURNAL_SWEEP_EVERY_S` (300 s).
Never raises; a database that will not open is skipped.
"""
from __future__ import annotations

import logging
import os
import sqlite3
import time
from typing import Dict, List, Optional
from urllib.parse import quote

try:
    from canongraph import osport as fcntl
except ImportError:  # pragma: no cover
    fcntl = None

_log = logging.getLogger(__name__)
_LAST = [0.0]


def threshold_bytes() -> int:
    try:
        return int(float(os.getenv("CG_JOURNAL_SWEEP_MB") or 64) * 1024 * 1024)
    except ValueError:
        return 64 * 1024 * 1024


def _wal(path: str) -> int:
    try:
        return os.path.getsize(path + "-wal")
    except OSError:
        return 0


def _truncate(path: str, wait_ms: int = 3000) -> Dict[str, int]:
    before = _wal(path)
    try:
        # cg169b: read-write but never create: a file deleted since it was listed (a project
        # being deleted) must not come back as an empty database
        conn = sqlite3.connect(f"file:{quote(path)}?mode=rw", uri=True, timeout=wait_ms / 1000.0)
    except sqlite3.Error:
        return {"before": before, "after": before, "busy": 1}
    try:
        conn.execute(f"PRAGMA busy_timeout={int(wait_ms)}")
        row = conn.execute("PRAGMA wal_checkpoint(TRUNCATE)").fetchone()
        busy = int(row[0]) if row else 1
    except sqlite3.Error:
        busy = 1
    finally:
        conn.close()
    return {"before": before, "after": _wal(path), "busy": busy}


def _dbs(data_dir: str, skip_log: bool = False) -> List[str]:
    out = []
    try:
        names = sorted(os.listdir(data_dir))
    except OSError:
        return out
    for n in names:
        if n.endswith(".sqlite") and not (skip_log and n == "log.sqlite"):
            out.append(os.path.join(data_dir, n))
    return out


def sweep_idle_projects(home: str, min_bytes: Optional[int] = None) -> Dict[str, object]:
    """Truncate the journals of project folders no process holds. `{swept: [...], skipped: n}`."""
    min_bytes = threshold_bytes() if min_bytes is None else min_bytes
    swept, skipped = [], 0
    if fcntl is None or not home or not os.path.isdir(home):
        return {"swept": swept, "skipped": skipped}
    for name in sorted(os.listdir(home)):
        dd = os.path.join(home, name)
        if not os.path.isdir(dd):
            continue
        big = [p for p in _dbs(dd) if _wal(p) > min_bytes]
        if not big:
            continue
        lock = os.path.join(dd, "engine.lock")
        try:
            fd = os.open(lock, os.O_RDWR | os.O_CREAT, 0o600)
        except OSError:
            skipped += 1
            continue
        try:
            try:
                fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except OSError:               # held open by a process: never touched
                skipped += 1
                continue
            for p in big:
                r = _truncate(p)
                swept.append({"project": name, "file": os.path.basename(p), **r})
                _log.info("journal %s/%s %d -> %d bytes", name, os.path.basename(p),
                          r["before"], r["after"])
        finally:
            os.close(fd)                  # drops the lock
    return {"swept": swept, "skipped": skipped}


def checkpoint_side_databases(data_dir: str, min_bytes: Optional[int] = None) -> List[dict]:
    """The open project's side databases: truncate those whose journal is over the threshold."""
    min_bytes = threshold_bytes() if min_bytes is None else min_bytes
    out = []
    for p in _dbs(data_dir, skip_log=True):
        if _wal(p) > min_bytes:
            r = _truncate(p)
            out.append({"file": os.path.basename(p), **r})
    return out


def housekeeping(home: Optional[str], open_dir: Optional[str], force: bool = False) -> None:
    try:
        every = float(os.getenv("CG_JOURNAL_SWEEP_EVERY_S") or 300)
    except ValueError:
        every = 300.0
    now = time.monotonic()
    if not force and _LAST[0] and now - _LAST[0] < every:
        return
    _LAST[0] = now
    try:
        if open_dir:
            checkpoint_side_databases(open_dir)
        if home:
            sweep_idle_projects(home)
    except Exception:  # noqa: BLE001
        _log.debug("journal housekeeping failed", exc_info=True)
