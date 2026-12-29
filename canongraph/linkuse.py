"""cg355 - how often a question in one project was answered with something from another.

One small app-wide file, `<support dir>/link-use.json`, holds counts per day for a pair
(reader, source): `{"v": 1, "days": {"2026-12-01": {"Larch\\u0000Alder": 3}}}`. Nothing else is kept:
no question text, no document name, no passage. Days older than 90 (and days more than a day ahead of
the clock) are dropped whenever the file is written, and a day keeps at most MAX_PAIRS_PER_DAY pairs
(the busiest). The file is written whole to a temp file and replaced, owner-only (0600).

Counting is in memory (`record`). cg358: a due flush runs on a background thread, never on the
question's own thread, so a question never waits on the disk; an explicit `flush()` (and the one at
exit) waits for one in flight. Writers in different processes take a short non-blocking file lock
(`link-use.json.lock`) around read-merge-replace; a lock held too long means the counts stay in memory
for the next try. A failure here is swallowed: counting must never change an answer.

cg358: a project that is deleted, archived or restored leaves the file (`forget`), and a renamed one
keeps its counts under the new name (`rename`); both are called from the cards module where a
project leaves or is renamed (the same place its links are cleaned). A process that still holds unwritten counts for the old name may add them back
at its next flush (at most FLUSH_S seconds of counts); the map read shows only links in force, so they
are never shown, and a new project given that name is cleaned again when it is created.
"""
from __future__ import annotations

import atexit
import json
import os
import threading
import time
import uuid
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Any, Callable, Dict, Optional, Tuple

FILE_NAME = "link-use.json"
KEEP_DAYS = 90
FLUSH_S = 30.0
SEP = "\u0000"
MAX_PAIRS_PER_DAY = 1000
MAX_BYTES = 32 * 1024 * 1024            # a file bigger than this is damaged: read as no counts, replaced
LOCK_WAIT_S = 2.0

_LOCK = threading.Lock()                # guards _PENDING
_WRITE = threading.Lock()               # one writer at a time in this process
_PENDING: Dict[str, Dict[str, int]] = {}          # day -> "reader\0source" -> count not yet on disk
_LAST_FLUSH = [0.0]
_REGISTERED = [False]
_BG: list = [None]                      # the background flush thread in flight, if any


def path() -> Path:
    from .calls.sttmodels import support_dir
    return support_dir() / FILE_NAME


def lock_path() -> Path:
    return path().with_name(FILE_NAME + ".lock")


def _today(now: Optional[float] = None) -> date:
    return datetime.fromtimestamp(now if now is not None else time.time()).date()


def _clean(raw: Any) -> Dict[str, Dict[str, int]]:
    out: Dict[str, Dict[str, int]] = {}
    days = raw.get("days") if isinstance(raw, dict) else None
    if not isinstance(days, dict):
        return out
    for d, pairs in days.items():
        try:
            date.fromisoformat(d)
        except (TypeError, ValueError):
            continue
        if not isinstance(pairs, dict):
            continue
        good = {k: int(v) for k, v in pairs.items()
                if isinstance(k, str) and k.count(SEP) == 1 and isinstance(v, int) and not isinstance(v, bool) and v > 0}
        if good:
            out[d] = good
    return out


def _load() -> Dict[str, Dict[str, int]]:
    try:
        p = path()
        if p.stat().st_size > MAX_BYTES:
            return {}
        return _clean(json.loads(p.read_text(encoding="utf-8")))
    except Exception:  # noqa: BLE001 - a missing or damaged file is no counts
        return {}


def _write(days: Dict[str, Dict[str, int]]) -> None:
    p = path()
    p.parent.mkdir(parents=True, exist_ok=True)
    tmp = p.with_name(f"{FILE_NAME}.{os.getpid()}.{uuid.uuid4().hex[:8]}.tmp")
    try:
        fd = os.open(str(tmp), os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            f.write(json.dumps({"v": 1, "days": days}, separators=(",", ":"), ensure_ascii=False))
            f.flush()
            os.fsync(f.fileno())
        if os.name == "posix":
            os.chmod(tmp, 0o600)
        os.replace(tmp, p)
    finally:
        try:
            tmp.unlink()
        except OSError:
            pass


def _merge(base: Dict[str, Dict[str, int]], extra: Dict[str, Dict[str, int]], now: Optional[float] = None) -> Dict[str, Dict[str, int]]:
    today = _today(now)
    cut = (today - timedelta(days=KEEP_DAYS - 1)).isoformat()
    ahead = (today + timedelta(days=1)).isoformat()      # cg358: a day from a clock that was wrong is dropped
    out: Dict[str, Dict[str, int]] = {}
    for src in (base, extra):
        for d, pairs in src.items():
            if d < cut or d > ahead:
                continue
            tgt = out.setdefault(d, {})
            for k, v in pairs.items():
                tgt[k] = tgt.get(k, 0) + v
    for d, pairs in out.items():                         # cg358: bounded however many pairs there are
        if len(pairs) > MAX_PAIRS_PER_DAY:
            keep = sorted(pairs.items(), key=lambda kv: (-kv[1], kv[0]))[:MAX_PAIRS_PER_DAY]
            out[d] = dict(keep)
    return out


def _locked(fn: Callable[[], None]) -> None:
    """Run `fn` holding this process's writer lock and the file lock other processes take. Raises
    TimeoutError when another process holds the file lock longer than LOCK_WAIT_S."""
    from canongraph import osport as fcntl
    with _WRITE:
        lp = lock_path()
        lp.parent.mkdir(parents=True, exist_ok=True)
        fd = os.open(str(lp), os.O_RDWR | os.O_CREAT, 0o600)
        try:
            end = time.monotonic() + LOCK_WAIT_S
            while True:
                try:
                    fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
                    break
                except BlockingIOError:
                    if time.monotonic() >= end:
                        raise TimeoutError("link-use file is locked")
                    time.sleep(0.05)
            try:
                fn()
            finally:
                fcntl.flock(fd, fcntl.LOCK_UN)
        finally:
            os.close(fd)


def _put_back(take: Dict[str, Dict[str, int]]) -> None:
    with _LOCK:
        for d, pairs in take.items():
            tgt = _PENDING.setdefault(d, {})
            for k, v in pairs.items():
                tgt[k] = tgt.get(k, 0) + v


def _flush_now(now: Optional[float]) -> None:
    with _LOCK:
        if not _PENDING:
            return

    def go() -> None:                      # under both locks: `counts` sees a count in memory or on disk
        with _LOCK:
            take = {d: dict(p) for d, p in _PENDING.items()}
            _PENDING.clear()
            _LAST_FLUSH[0] = time.time()
        if not take:
            return
        try:
            _write(_merge(_load(), take, now))
        except BaseException:
            _put_back(take)                # keep them for the next try
            raise

    try:
        _locked(go)
    except Exception:  # noqa: BLE001
        pass


def flush(now: Optional[float] = None) -> None:
    """Put the counts held in memory on disk, after any background flush in flight. Never raises."""
    try:
        bg = _BG[0]
        if bg is not None and bg is not threading.current_thread():
            bg.join()
        _flush_now(now)
    except Exception:  # noqa: BLE001
        pass


def _flush_soon(now: Optional[float]) -> None:
    """Start a background flush unless one is already running. Off the caller's thread."""
    with _LOCK:
        bg = _BG[0]
        if bg is not None and bg.is_alive():
            return
        _LAST_FLUSH[0] = time.time()          # not due again until this one has had its turn
        t = threading.Thread(target=lambda: _quiet(_flush_now, now), name="cg-linkuse-flush", daemon=True)
        _BG[0] = t
    t.start()


def _quiet(fn: Callable[..., None], *a: Any) -> None:
    try:
        fn(*a)
    except Exception:  # noqa: BLE001
        pass


def record(reader: str, source: str, now: Optional[float] = None) -> None:
    """A question in `reader` was answered using something from `source`. Never raises, never writes
    on the caller's thread."""
    try:
        if not isinstance(reader, str) or not isinstance(source, str) or not reader or not source or reader == source:
            return
        if SEP in reader or SEP in source:
            return
        t = now if now is not None else time.time()
        day = _today(t).isoformat()
        with _LOCK:
            pairs = _PENDING.setdefault(day, {})
            k = reader + SEP + source
            pairs[k] = pairs.get(k, 0) + 1
            due = time.time() - _LAST_FLUSH[0] >= FLUSH_S
            if not _REGISTERED[0]:
                _REGISTERED[0] = True
                atexit.register(flush)
        if due:
            _flush_soon(None)                # the real clock decides what is kept, not a stamp
    except Exception:  # noqa: BLE001
        pass


def _rekey(fn: Callable[[str, str], Optional[Tuple[str, str]]]) -> None:
    """Apply `fn(reader, source) -> (reader, source) | None (drop)` to every count, in memory and on
    disk. For delete and rename only (never on a question's path). Never raises."""
    def apply(days: Dict[str, Dict[str, int]]) -> Dict[str, Dict[str, int]]:
        out: Dict[str, Dict[str, int]] = {}
        for d, pairs in days.items():
            for k, v in pairs.items():
                a, b = k.split(SEP)
                got = fn(a, b)
                if got is None or got[0] == got[1]:
                    continue
                nk = got[0] + SEP + got[1]
                tgt = out.setdefault(d, {})
                tgt[nk] = tgt.get(nk, 0) + v
        return out

    try:
        with _LOCK:
            mine = apply(_PENDING)
            _PENDING.clear()
            _PENDING.update(mine)

        def disk() -> None:
            if not path().exists():
                return
            before = _load()
            after = apply(before)
            if after != before:
                _write(after)

        if path().exists():                  # nothing on disk: create nothing (not even the lock file)
            _locked(disk)
    except Exception:  # noqa: BLE001
        pass


def forget(name: str) -> None:
    """cg358: a deleted, archived or restored project leaves the counter, both sides."""
    if isinstance(name, str) and name:
        _rekey(lambda a, b: None if name in (a, b) else (a, b))


def rename(old: str, new: str) -> None:
    """cg358: a renamed project keeps its counts under `new`; a stale `new` from an earlier project is dropped."""
    if not (isinstance(old, str) and isinstance(new, str) and old and new) or old == new or SEP in new:
        return

    def fn(a: str, b: str) -> Optional[Tuple[str, str]]:
        if new in (a, b):
            return None
        return (new if a == old else a, new if b == old else b)

    _rekey(fn)


def counts(days: int = 30, now: Optional[float] = None) -> Tuple[Dict[Tuple[str, str], int], Optional[str]]:
    """({(reader, source): questions in the last `days` days}, the first day anything was counted or None).
    Reads the one small file and what is still in memory. Opens no project. cg358: waits for a write in
    flight in this process, so a count being written is seen once, neither lost nor doubled."""
    with _WRITE:
        with _LOCK:
            mem = {d: dict(p) for d, p in _PENDING.items()}
        base = _load()
    merged = _merge(base, mem, now)
    if not merged:
        return {}, None
    cut = (_today(now) - timedelta(days=days - 1)).isoformat()
    out: Dict[Tuple[str, str], int] = {}
    for d, pairs in merged.items():
        if d < cut:
            continue
        for k, v in pairs.items():
            a, b = k.split(SEP)
            out[(a, b)] = out.get((a, b), 0) + v
    return out, min(merged)


def reset_for_tests() -> None:
    bg = _BG[0]
    if bg is not None:
        bg.join()
    with _LOCK:
        _PENDING.clear()
        _LAST_FLUSH[0] = 0.0
        _BG[0] = None
