"""The transcription queue: one recording at a time, in the background, with progress and cancel.

    submit(S, path)  -> copy the recording into the queue folder, add a job (queued)
    worker thread    -> waits for enough free memory, runs the pipeline at reduced priority, imports
                        the transcript as a call document, deletes the copy (unless the person keeps
                        audio), frees the models
    jobs() / cancel() / retry()    what the Calls tab shows

States: queued | waiting_memory | transcribing | saving | done | failed | cancelled | to_sort.
cg154: a job queued with no project (`unsorted`) is transcribed, then waits in `to_sort` with its
transcript kept in the Mac-wide calls area until a person files it (calls/sorting.py). Unsorted jobs
are never dropped by the finished-job cap or "clear"; only a discard removes them.
`progress` is 0..1 over the whole job; `stage` is the words the app shows next to it.

The queue is a small JSON file beside the staged copies, so a quit mid-job is picked up again
(`recover()`): a job that was running goes back to queued if its copy is still there. The ORIGINAL
file is only ever read (copied with APFS clone-on-write where the disk allows, so a 1 GB video
costs no space and no time).
"""
from __future__ import annotations

import json
import logging
import os
import re
import shutil
import subprocess
import threading
import time
import uuid
from pathlib import Path
from typing import Any, Dict, List, Optional

from . import audio, sttmodels as M, stt, transcribe
from ..private_fs import private_dir, private_file, write_private

_log = logging.getLogger("canongraph")
ACTIVE = ("queued", "waiting_memory", "transcribing", "saving")
RUNNING = ("waiting_memory", "transcribing", "saving")
FINISHED = ("done", "failed", "cancelled", "to_sort")
MAX_KEPT_FINISHED = 40

class _OwnedLock:
    """A re-entrant lock that can say whether THIS thread holds it (a thread-local count), so code that
    must not open a project store while the job lock is held can ask without a private method."""
    def __init__(self):
        self._lock = threading.RLock()
        self._mine = threading.local()

    def acquire(self, *args, **kw) -> bool:
        got = self._lock.acquire(*args, **kw)
        if got:
            self._mine.n = getattr(self._mine, "n", 0) + 1
        return got

    def release(self) -> None:
        self._mine.n = getattr(self._mine, "n", 1) - 1
        self._lock.release()

    def held(self) -> bool:
        return getattr(self._mine, "n", 0) > 0

    def __enter__(self):
        self.acquire()
        return self

    def __exit__(self, *exc):
        self.release()
        return False


_LOCK = _OwnedLock()
_JOBS: Dict[str, Dict[str, Any]] = {}
_CANCEL: Dict[str, threading.Event] = {}
_WORKER: Optional[threading.Thread] = None
_WAKE = threading.Event()
_LOADED_FROM: Optional[str] = None
_LAST_SAVE = 0.0


# ── where things live ───────────────────────────────────────────────────────────────────────

def queue_dir() -> Path:
    env = os.getenv("CG_CALL_QUEUE_DIR")
    if env and env.strip():
        return Path(os.path.expanduser(env.strip()))
    return M.support_dir() / "call-queue"


def audio_dir() -> Path:
    return M.support_dir() / "call-audio"


def is_audio_path(path: str) -> bool:
    return audio.is_audio_name(path)


def _state_file() -> Path:
    return queue_dir() / "jobs.json"


# ── one file, many writers: one merge rule ──────────────────────────────────────────────────
# Every row carries a revision number `rev` (missing = 0) that its writer raises on every change to
# that row. Every save, under the cross-process file lock, reads the file and keeps, row by row, the
# copy with the higher `rev` (a tie keeps the disk copy unless this process changed the row in this
# save). A row on disk this process does not hold is taken into memory, whatever its state. A row
# leaves the file only by a tombstone: a person's discard or remove, "clear", or the cap on finished
# rows record `{"removed": id, "at": time}` in the file itself (kept 30 days, at most 500), and every
# engine of this version honours it. Tombstone rows carry no `id`, so an older engine never runs one;
# it also DROPS them when it saves, so an old engine still running after an update can bring a removed
# row back until it quits.

TOMB_DAYS = 30
TOMB_MAX = 500
_NEW_TOMBS: Dict[str, float] = {}   # removed on purpose by this process, not in the file yet
_UNTOMB: set = set()                # put back on purpose (an undo): the tombstone is dropped
_BASE: Dict[str, str] = {}          # each held row as last read from or written to the file (no rev)
_FOREIGN: Dict[str, Dict[str, Any]] = {}   # other engines' live queued/running rows, left as written
_UNOWNED: Dict[str, tuple] = {}     # rows with no owner: (what the entry looked like, first seen at)
_DISK_STAMP: Optional[tuple] = None
UNOWNED_WAIT_S = 600.0


def _digest(r: Dict[str, Any]) -> str:
    return json.dumps({k: v for k, v in r.items() if k != "rev"}, sort_keys=True, default=str)


def _rev(r: Dict[str, Any]) -> int:
    v = r.get("rev")
    return v if isinstance(v, int) and not isinstance(v, bool) else 0


def _changed(j: Dict[str, Any]) -> bool:
    return _BASE.get(j["id"]) != _digest(j)


def _retryable_copy(j: Dict[str, Any]) -> bool:
    """A failed or cancelled row whose staged copy is still there can be retried: the cap never removes
    it (removing the row would let the sweep delete the copy a week later)."""
    staged = j.get("staged")
    return j.get("state") in ("failed", "cancelled") and bool(staged) and os.path.exists(str(staged))


def remove(job_id: str) -> None:
    """A removal on purpose (a person's discard or remove, `clear_finished`, a queuing that failed, the
    cap on finished rows): the row leaves memory and a tombstone goes into the file at the next save."""
    with _LOCK:
        _JOBS.pop(job_id, None)
        _CANCEL.pop(job_id, None)
        _BASE.pop(job_id, None)
        _UNTOMB.discard(job_id)
        _NEW_TOMBS[job_id] = time.time()


def restore(job: Dict[str, Any]) -> None:
    """Put a removed row back on purpose (Undo): its tombstone is dropped."""
    with _LOCK:
        _NEW_TOMBS.pop(job["id"], None)
        _UNTOMB.add(job["id"])
        _JOBS[job["id"]] = job
        _CANCEL.setdefault(job["id"], threading.Event())


def _save(force: bool = False) -> None:
    """Write the queue file (see the merge rule above)."""
    global _LAST_SAVE
    now = time.monotonic()
    if not force and now - _LAST_SAVE < 1.0:
        return
    _LAST_SAVE = now
    _warm_owners()                          # any `ps` call happens here, before the locks
    try:
        with _LOCK, _file_lock():
            _write_locked()
    except OSError:
        _log.debug("could not save the transcription queue", exc_info=True)
    if not _LOCK.held():
        _flush_rows()


def _parse(raw) -> tuple:
    """(rows with an id, rows with none that are not tombstones, tombstones {id: time}) of a file's list."""
    disk, loose, tombs = [], [], {}
    for r in raw or []:
        if not isinstance(r, dict):
            continue
        if isinstance(r.get("id"), str):
            disk.append(r)
        elif isinstance(r.get("removed"), str):
            at = r.get("at")
            tombs[r["removed"]] = float(at) if isinstance(at, (int, float)) and not isinstance(at, bool) else 0.0
        else:
            loose.append(r)
    return disk, loose, tombs


def _load_disk() -> tuple:
    """(kind, rows, loose rows, tombstones): `kind` as `_file_state` says."""
    kind, raw = _file_state()
    if kind != "ok":
        return kind, [], [], {}
    disk, loose, tombs = _parse(raw)
    return "ok", disk, loose, tombs


def _write_locked() -> None:
    """The write itself (the caller holds `_LOCK` and the file lock)."""
    global _BASE, _DISK_STAMP
    d = queue_dir()
    kind, disk, loose, dtombs = _load_disk()
    if kind == "error":
        _log.warning("the transcription queue file could not be read just now; this save was skipped")
        return                              # nothing is set aside, nothing is written
    if kind == "bad":
        if not _set_aside():
            return                          # never write over a file that cannot be read nor moved
        disk, loose, dtombs = [], [], {}
    bumped = set()
    for j in _JOBS.values():                # a row this process changed since it last read it: a new revision
        if _changed(j):
            j["rev"] = _rev(j) + 1
            bumped.add(j["id"])
    passthrough, tombs = _merge(disk, dtombs, bumped)
    now = time.time()
    fin = [j for j in sorted(_JOBS.values(), key=lambda j: j["created_at"])
           if j["state"] in FINISHED and not _sortable(j) and not _retryable_copy(j)]
    for j in fin[:-MAX_KEPT_FINISHED]:      # the cap on finished rows is a removal on purpose too
        remove(j["id"])
        tombs[j["id"]] = _NEW_TOMBS[j["id"]]
    tombs = {k: v for k, v in tombs.items() if now - v < TOMB_DAYS * 86400}
    if len(tombs) > TOMB_MAX:
        tombs = dict(sorted(tombs.items(), key=lambda kv: kv[1])[-TOMB_MAX:])
    held = sorted(_JOBS.values(), key=lambda j: j["created_at"])
    rows = held + passthrough + loose + [{"removed": k, "at": v} for k, v in tombs.items()]
    private_dir(d)
    write_private(d / "jobs.json", json.dumps(rows), durable=True)
    _BASE = {j["id"]: _digest(j) for j in held}
    _NEW_TOMBS.clear()
    _UNTOMB.clear()
    _DISK_STAMP = _stamp()


def _incoming(r: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    """A row from the file as this process takes it in: a queued or running row of another live engine
    is left to it (None); one whose owner is gone becomes this process's queued job."""
    if r.get("state") in ACTIVE:
        if _left_to_other(r):
            return None
        return _take_over(dict(r))
    return dict(r)


def _merge(disk: List[Dict[str, Any]], dtombs: Dict[str, float], bumped=frozenset()) -> tuple:
    """Merge the file's rows into memory by revision (the caller holds `_LOCK` and the file lock).
    Returns (the rows of other live engines, written back as they are, the tombstones in force)."""
    global _FOREIGN
    tombs = {**dtombs, **_NEW_TOMBS}
    for k in _UNTOMB:
        tombs.pop(k, None)
    for k in [k for k, j in _JOBS.items() if k in tombs and j.get("state") not in ACTIVE]:
        _JOBS.pop(k, None)                  # removed on purpose by a person in another engine
        _CANCEL.pop(k, None)
        _BASE.pop(k, None)
    passthrough: List[Dict[str, Any]] = []
    foreign: Dict[str, Dict[str, Any]] = {}
    woke = False
    for r in disk:
        jid = r["id"]
        if jid in tombs:
            continue
        mine = _JOBS.get(jid)
        if mine is not None:
            mrev, drev = _rev(mine), _rev(r)
            if _digest(mine) == _digest(r):
                mine["rev"] = max(mrev, drev)
                continue
            if mrev > drev or ((jid in bumped or _changed(mine)) and mrev >= drev):
                continue                    # ours is newer, or changed here and not saved yet (a Retry
                                            # whose save has not run must not be undone by a listing)
            if r.get("state") in ACTIVE and isinstance(r.get("owner"), dict) \
                    and r["owner"].get("pid") == os.getpid():
                continue                    # a stale copy of a row this process runs
            new = _incoming(r)
            if new is None:                 # another live engine runs it now
                _JOBS.pop(jid, None)
                _CANCEL.pop(jid, None)
                _BASE.pop(jid, None)
                foreign[jid] = r
                passthrough.append(r)
                continue
            _BASE[jid] = _digest(r)
            mine.clear()
            mine.update(new)
            woke = woke or mine.get("state") == "queued"
            continue
        _BASE[jid] = _digest(r)
        new = _incoming(r)
        if new is None:
            _BASE.pop(jid, None)
            foreign[jid] = r
            passthrough.append(r)
            continue
        _UNOWNED.pop(jid, None)
        _JOBS[jid] = new
        _CANCEL[jid] = threading.Event()
        woke = woke or new["state"] == "queued"
    for k in [k for k in _UNOWNED if k not in foreign]:
        _UNOWNED.pop(k, None)
    _FOREIGN = foreign
    if woke:
        _ensure_worker()
    return passthrough, tombs


# ── several processes, one file (cg210) ─────────────────────────────────────────────────────
# The desktop app's engine and each AI app's own engine (`cg-sidecar mcp`, `cli serve`) keep this
# list. Each process holds the jobs in memory; the file is the meeting point (merge rule above).

def _stamp() -> Optional[tuple]:
    try:
        st = _state_file().stat()
        return (st.st_mtime_ns, st.st_size, st.st_ino)
    except OSError:
        return None



class _file_lock:
    """An advisory lock on the queue folder shared by every process (flock; a no-op where there is
    none)."""
    def __enter__(self):
        self.fh = None
        try:
            import fcntl
            private_dir(queue_dir())
            self.fh = open(queue_dir() / "jobs.lock", "a+")
            fcntl.flock(self.fh.fileno(), fcntl.LOCK_EX)
        except (OSError, ImportError):
            if self.fh is not None:
                self.fh.close()
            self.fh = None
        return self

    def __exit__(self, *exc):
        if self.fh is not None:
            try:
                import fcntl
                fcntl.flock(self.fh.fileno(), fcntl.LOCK_UN)
            finally:
                self.fh.close()
        return False


def _file_state():
    """('missing', None) | ('bad', None) | ('error', None) | ('ok', rows): `bad` is a file that was
    read and is not a JSON list (cut short by a power loss, a full disk, a hand edit, not text);
    `error` is a file that could not be read at all (too many open files, an I/O error): retried,
    and never taken for a bad file."""
    text = None
    for attempt in range(3):
        try:
            text = _state_file().read_text(encoding="utf-8")
            break
        except FileNotFoundError:
            return "missing", None
        except ValueError:                  # not UTF-8
            return "bad", None
        except OSError:
            if attempt < 2:
                time.sleep(0.05)
    if text is None:
        return "error", None
    try:
        rows = json.loads(text)
    except ValueError:
        return "bad", None
    return ("ok", rows) if isinstance(rows, list) else ("bad", None)


def _set_aside() -> bool:
    """Move an unreadable queue file to `jobs.json.bad-<date>` so it is never written over (the
    caller holds the file lock). False when it could not be moved."""
    src = _state_file()
    stamp = time.strftime("%Y%m%d-%H%M%S")
    for n in range(50):
        dst = src.with_name(f"jobs.json.bad-{stamp}" + (f"-{n}" if n else ""))
        if dst.exists():
            continue
        try:
            os.replace(src, dst)
            private_file(dst)
        except FileNotFoundError:
            return True                     # another process moved it first
        except OSError:
            return False
        _log.warning("the transcription queue file could not be read; it was set aside and a new one started")
        return True
    return False


def _read_rows() -> Optional[List[Dict[str, Any]]]:
    """The rows on disk; None when the file cannot be read (it is then left as it is)."""
    kind, rows = _file_state()
    if kind in ("bad", "error"):
        return None
    return [j for j in rows or [] if isinstance(j, dict) and isinstance(j.get("id"), str)]


# ── who owns a job (pid plus start time, as seconds since 1970) ──────────────────────────────
# `ps -o lstart` prints local time of the asking process's own TZ, so it is asked with TZ=UTC and
# turned into an epoch: two engines launched under different time zones read one number. The
# process's own start is read once; another pid's is cached for a few seconds. `_save` reads the
# ones it will need BEFORE it takes any lock (`_warm_owners`), so no `ps` runs inside a lock.

OWNER_CACHE_S = 5.0
_START_CACHE: Dict[int, tuple] = {}         # pid -> (read at, epoch or None)
_SELF_START: list = []


def _read_start(pid: int) -> Optional[int]:
    try:
        out = subprocess.run(["ps", "-o", "lstart=", "-p", str(int(pid))], capture_output=True,
                             text=True, timeout=5, env={**os.environ, "LC_ALL": "C", "TZ": "UTC"})
        v = " ".join(out.stdout.split())
        if not v:
            return None
        import calendar
        return int(calendar.timegm(time.strptime(v, "%a %b %d %H:%M:%S %Y")))
    except Exception:  # noqa: BLE001
        return None


def _own_epoch() -> Optional[int]:
    if not _SELF_START:
        _SELF_START.append(_read_start(os.getpid()))      # read once; None when it cannot be read
    return _SELF_START[0]


def _start_of(pid: int, cached_only: bool = False) -> Optional[int]:
    if pid == os.getpid():
        return _own_epoch()
    hit = _START_CACHE.get(pid)
    if hit is not None and (cached_only or time.monotonic() - hit[0] < OWNER_CACHE_S):
        return hit[1]
    if cached_only:
        return None
    v = _read_start(pid)
    _START_CACHE[pid] = (time.monotonic(), v)
    return v


_COMM_CACHE: Dict[int, tuple] = {}          # pid -> (read at, command name or None)
_TOKEN = uuid.uuid4().hex                   # this process, when it cannot read its own start time


def _comm_of(pid: int, cached_only: bool = False) -> Optional[str]:
    """The command name of a pid (the engine's binary), cached like start times."""
    hit = _COMM_CACHE.get(pid)
    if hit is not None and (cached_only or time.monotonic() - hit[0] < OWNER_CACHE_S):
        return hit[1]
    if cached_only:
        return None
    v = None
    try:
        out = subprocess.run(["ps", "-o", "comm=", "-p", str(int(pid))], capture_output=True, text=True,
                             timeout=5, env={**os.environ, "LC_ALL": "C"})
        v = os.path.basename(out.stdout.strip()) or None
    except Exception:  # noqa: BLE001
        v = None
    _COMM_CACHE[pid] = (time.monotonic(), v)
    return v


def _owner_stamp() -> Dict[str, Any]:
    """Who runs a row: pid plus start time. A process that cannot read its own start time adds a random
    token instead (other engines then judge it by its pid and command)."""
    start = _own_epoch()
    if start is None:
        return {"pid": os.getpid(), "start": None, "token": _TOKEN}
    return {"pid": os.getpid(), "start": start}


def _owner_pid(r: Any) -> Optional[int]:
    o = r.get("owner") if isinstance(r, dict) else None
    pid = o.get("pid") if isinstance(o, dict) else None
    return pid if isinstance(pid, int) and not isinstance(pid, bool) and pid > 1 else None


def _warm_owners() -> None:
    """Read the start times (and commands) of the other owners named in the file. Never under the job
    lock: a `ps` call is slow, and the lookups made under a lock use what is cached."""
    if _LOCK.held():
        return
    _own_epoch()
    kind, rows = _file_state()
    if kind != "ok":
        return
    for r in rows:
        pid = _owner_pid(r)
        if pid is None or pid == os.getpid() or r.get("state") not in ACTIVE:
            continue
        try:
            os.kill(pid, 0)
        except ProcessLookupError:
            continue
        except OSError:
            pass
        if _start_of(pid) is None:
            _comm_of(pid)
            _comm_of(os.getpid())


NO_START_DEAD_S = 24 * 3600


def _owned_by_other_live(j: Dict[str, Any], cached: Optional[bool] = None) -> bool:
    """A queued or running job's recorded owner is another process that is still running (same pid
    AND the same start time, so a reused pid does not count). A row with no owner (an older version
    wrote it), or whose owner is this process or gone, is not. An owner stamped with a token (it could
    not read its own start time) is gone once the pid belongs to another command; one with neither
    start nor token is gone after 24 hours. Never runs `ps` under a lock."""
    pid = _owner_pid(j)
    if pid is None or pid == os.getpid():
        return False                        # this process: a row it left behind is its own to run
    o = j["owner"]
    want = o.get("start")
    cached = _LOCK.held() if cached is None else cached
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except OSError:
        pass                                # exists, not ours to signal
    if isinstance(want, (int, float)) and not isinstance(want, bool):
        have = _start_of(pid, cached_only=cached)
        if have is not None:
            return abs(want - have) <= 1
        return True                         # alive, start time unreadable: never take it over on a guess
    if isinstance(o.get("token"), str) and o["token"]:
        theirs, mine = _comm_of(pid, cached_only=cached), _comm_of(os.getpid(), cached_only=cached)
        return not (theirs and mine and theirs != mine)
    began = j.get("started_at") or j.get("created_at")
    if isinstance(began, (int, float)) and time.time() - began > NO_START_DEAD_S:
        return False
    return True


def _take_over(r: Dict[str, Any]) -> Dict[str, Any]:
    """A queued or running row whose owner is gone becomes this process's queued job."""
    r["state"], r["progress"], r["stage"] = "queued", 0.0, "Waiting its turn"
    r.pop("owner", None)
    if not _input_exists(r):
        r.update(state="failed", error="the copy of the recording was lost", code="lost")
        if r.get("origin") == "documents":     # its import row said done: it says failed now (after the lock is let go)
            _PENDING_ROWS.append(dict(r))
    return r


def _unowned_wait(r: Dict[str, Any]) -> bool:
    """A queued or running row with no owner (an older version's engine wrote it, and may still be
    running it) is taken over only when its entry has not changed for ten minutes. First seen: the file's
    own age says how long it has been so."""
    o = r.get("owner")
    if isinstance(o, dict) and o.get("pid"):
        return False
    dig, now = _digest(r), time.time()
    seen = _UNOWNED.get(r["id"])
    if seen is None or seen[0] != dig:
        since = now
        if seen is None:
            try:
                since = min(now, _state_file().stat().st_mtime)
            except OSError:
                pass
        seen = _UNOWNED[r["id"]] = (dig, since)
    return now - seen[1] < UNOWNED_WAIT_S


def _left_to_other(r: Dict[str, Any], cached: Optional[bool] = None) -> bool:
    """Another engine still has this queued or running row: it is left alone."""
    return _owned_by_other_live(r, cached) or _unowned_wait(r)


def _sync_from_disk() -> None:
    """Take in what other processes changed in the file (caller holds `_LOCK` and the file lock). A
    queued or running row whose owner is dead is taken over here (queued, owner cleared) and this
    engine's worker is woken for it."""
    global _DISK_STAMP
    kind, disk, _loose, dtombs = _load_disk()
    if kind not in ("ok", "missing"):
        return                              # unreadable: change nothing here, the file is set aside on the next save
    _merge(disk, dtombs)
    _DISK_STAMP = _stamp()


def refresh() -> None:
    """Take in another process's changes when the file changed since this process last read it, or when
    an engine whose row we left alone is no longer alive (no `ps`: cached lookups only)."""
    recover()
    if _stamp() == _DISK_STAMP and all(_left_to_other(r, True) for r in list(_FOREIGN.values())):
        return
    _warm_owners()
    with _LOCK, _file_lock():
        _sync_from_disk()
    if not _LOCK.held():
        _flush_rows()


def _sortable(j: Dict[str, Any]) -> bool:
    """An unsorted call that finished transcribing (to sort, or filed): its record is kept as long
    as its kept transcript is."""
    return bool(j.get("unsorted")) and j.get("state") in ("to_sort", "done")


def recover() -> None:
    """Load the queue file once per queue folder; a job that was mid-run starts again."""
    global _LOADED_FROM, _DISK_STAMP
    if _LOADED_FROM != str(queue_dir()):
        _warm_owners()                          # any `ps` call before the locks
    with _LOCK:
        key = str(queue_dir())
        if _LOADED_FROM == key:
            return
        _LOADED_FROM = key
        with _file_lock():
            kind, rows, _loose, dtombs = _load_disk()
            if kind == "bad":
                _set_aside()                    # kept under a dated name, never written over
            elif kind == "ok":
                _merge(rows, dtombs)            # another live engine's row is left to it (_save writes it back)
        if kind == "error":
            _LOADED_FROM = None                 # could not be read: tried again next time, nothing set aside
        if kind != "ok":
            return
        _DISK_STAMP = _stamp()
        if _SWEEP_ORPHANS:
            _sweep_orphans(rows)
        if any(j["state"] == "queued" for j in _JOBS.values()):
            _ensure_worker()
    if not _LOCK.held():
        _flush_rows()


ORPHAN_AGE_S = 7 * 86400
_JOB_FOLDER = re.compile(r"[0-9a-f]{12}")
_SWEEP_ORPHANS = False


def enable_orphan_sweep() -> None:
    """The desktop app's engine (the one that serves the page and starts the transcription worker)
    turns the folder sweep on; an AI app's engine never does."""
    global _SWEEP_ORPHANS
    _SWEEP_ORPHANS = True


def _sweep_orphans(rows) -> None:
    """Staged copies of recordings that belong to no job any more (a failed one trimmed off the list)
    are removed once a week old. A folder goes only when no row on disk or in memory names it (by its
    id or by where its copy is staged), it holds no kept transcript or to-sort record, it is
    job-id-named in THIS queue folder, and the file was read cleanly (the caller holds `_LOCK`)."""
    try:
        if any(queue_dir().glob("jobs.json.bad-*")):
            return                              # a set-aside file may still name copies a person could restore
    except OSError:
        return
    named = {str(j["id"]) for j in rows if isinstance(j, dict) and "id" in j} | set(_JOBS)
    for j in [*rows, *_JOBS.values()]:
        staged = j.get("staged") if isinstance(j, dict) else None
        if staged:
            named.add(os.path.basename(os.path.dirname(str(staged))))
    try:
        entries = list(queue_dir().iterdir())
        sorting_dir = queue_dir() / "to-sort"
        held = {p.name for p in sorting_dir.iterdir()} if sorting_dir.is_dir() else set()
    except OSError:
        return
    now = time.time()
    for d in entries:
        try:
            if (d.is_symlink() or not d.is_dir() or not _JOB_FOLDER.fullmatch(d.name) or d.name in named
                    or any(d.name in h for h in held)):
                continue
            if any(p.suffix in (".json", ".md", ".txt") for p in d.rglob("*") if p.is_file()):
                continue                        # a kept transcript or record: never a copy of a recording
            newest = max([d.stat().st_mtime] + [f.stat().st_mtime for f in d.rglob("*")])
            if now - newest >= ORPHAN_AGE_S:
                shutil.rmtree(d, ignore_errors=True)
        except OSError:
            continue


def _input_exists(j: Dict[str, Any]) -> bool:
    """A job's input is still there: the staged copy of a recording, or a live session's folder."""
    if j.get("session"):
        from . import recording
        return (recording.root() / j["session"] / "session.json").is_file()
    return os.path.isfile(j.get("staged") or "")


# ── the public face ─────────────────────────────────────────────────────────────────────────

def doc_id_of(job: Dict[str, Any]) -> str:
    """The document id a file job is saved under: its own (unique) one; a job from before has the file name."""
    return job.get("doc_name") or job["name"]


def _public(j: Dict[str, Any]) -> Dict[str, Any]:
    keys = ("id", "name", "state", "progress", "stage", "error", "code", "created_at", "started_at",
            "finished_at", "doc_id", "audio_s", "x_realtime", "wall_s", "asleep_s", "speakers", "profile", "kept_audio",
            "words", "session", "unsorted", "filed", "suggestions", "imported", "call_title",
            "call_date", "turns")
    out = {k: j.get(k) for k in keys}
    from . import origin
    out["origin"] = origin.job_origin(j)
    out["unsorted"] = bool(out["unsorted"])
    out["filed"] = list(out["filed"] or [])
    out["suggestions"] = list(out["suggestions"] or [])
    return out


def jobs() -> List[Dict[str, Any]]:
    refresh()
    with _LOCK:
        # rows another engine holds (or an older version left queued) are listed too, as written: a call
        # being transcribed elsewhere is on the Calls screen, though this engine does not run it
        rows = list(_JOBS.values()) + [r for k, r in _FOREIGN.items() if k not in _JOBS]
        return [_public(j) for j in sorted(rows, key=lambda j: j.get("created_at") or 0, reverse=True)]


def get(job_id: str) -> Optional[Dict[str, Any]]:
    with _LOCK:
        j = _JOBS.get(job_id)
        return _public(j) if j else None


def get_any(job_id: str) -> Optional[Dict[str, Any]]:
    """`get`, else the row another engine keeps in the shared file."""
    j = get(job_id)
    if j is not None:
        return j
    for r in _read_rows() or []:
        if r["id"] == job_id:
            return _public(r)
    return None


def _clone(src: str, dst: str) -> None:
    private_dir(Path(dst).parent)
    try:
        r = subprocess.run(["/bin/cp", "-c", src, dst], capture_output=True, timeout=600)
        if r.returncode == 0 and os.path.exists(dst):
            private_file(dst)
            return
    except (OSError, subprocess.SubprocessError):
        pass
    shutil.copyfile(src, dst)
    private_file(dst)


def submit(S, path: str, keep_audio: Optional[bool] = None, name: Optional[str] = None,
           unsorted: bool = False, origin: str = "calls", import_id: Optional[int] = None,
           src_path: Optional[str] = None, on_queued=None) -> Dict[str, Any]:
    """Queue one recording. Raises ValueError (with a plain-words reason) when it cannot be
    queued: transcription off, models missing, unsupported format. `unsorted` (cg154): no project;
    the call waits in `to_sort` after transcription until it is filed.
    `origin` (cg378): `calls` (added on the Calls screen: a call) or `documents` (arrived with
    documents: saved straight into the project as a document, never a call, never unsorted).
    `import_id`: the import row of a `documents` recording, told if the transcription fails."""
    recover()
    if origin == "documents":
        unsorted = False
    from .. import bgworker
    if bgworker.in_worker():
        raise ValueError("a recording is transcribed by the app itself, not by an import worker")
    ext = os.path.splitext(path)[1].lower()
    if ext in audio.UNSUPPORTED_EXTS:
        raise ValueError(audio.UNSUPPORTED_EXTS[ext])
    st = M.settings()
    if not st["enabled"] or not M.is_installed():
        raise ValueError("call transcription is off — turn it on in Settings to transcribe "
                         "recordings (it downloads about 530 MB once, then works offline)")
    if not os.path.isfile(path):
        raise ValueError("that recording is no longer there")
    resolved = S._resolved()
    jid = uuid.uuid4().hex[:12]
    base = name or os.path.basename(path)
    staged = str(queue_dir() / jid / base)
    _clone(path, staged)
    try:
        return _queue_job(S, jid, base, staged, resolved, st, keep_audio, unsorted, origin, import_id,
                          src_path, on_queued)
    except BaseException:
        with _LOCK:                                                    # never a queued job without its copy
            known = jid in _JOBS
            remove(jid)                                                # on purpose: never written back, by any engine
        if known:
            _save(True)
        shutil.rmtree(os.path.dirname(staged), ignore_errors=True)     # queuing failed after the copy: no copy left behind
        raise


def _content_tag(path: str) -> str:
    """A short tag of the recording's bytes (eight hex characters): the size plus the first and last
    4 MB (the add request has no worker step to hash a multi-GB file in, so the middle is not read)."""
    import hashlib
    edge = 4 << 20
    size = os.path.getsize(path)
    h = hashlib.sha256(str(size).encode())
    with open(path, "rb") as fh:
        h.update(fh.read(edge))
        if size > edge:
            fh.seek(max(edge, size - edge))
            h.update(fh.read(edge))
    return h.hexdigest()[:8]


def _queue_job(S, jid, base, staged, resolved, st, keep_audio, unsorted, origin, import_id, src_path,
               on_queued) -> Dict[str, Any]:
    job = {"id": jid, "name": base, "state": "queued", "progress": 0.0, "stage": "Waiting its turn",
           "created_at": time.time(), "started_at": None, "finished_at": None, "staged": staged,
           "profile": None if unsorted else getattr(resolved, "name", None),
           "data_dir": None if unsorted else getattr(resolved, "data_dir", None),
           "keep_audio": bool(st["keep_audio"] if keep_audio is None else keep_audio),
           "error": None, "code": None, "doc_id": None,
           "origin": "documents" if origin == "documents" else "calls"}
    if import_id is not None:
        job["import_id"] = int(import_id)
    if origin == "documents" and src_path:
        job["src_path"] = str(src_path)          # a failure whose import row is gone gets one again (see _fail_import_row)
    job["owner"] = _owner_stamp()    # queued by this process: another engine leaves it to us until we are gone
    if origin != "documents":
        # the document id is the file name plus a short hash of the audio: the same recording added
        # again is a new version of the same call, two different recordings of one name are two calls
        job["doc_name"] = f"{base} \u00b7 {_content_tag(staged)}"
    if unsorted:
        job.update(unsorted=True, filed=[], suggestions=[])
    if on_queued is not None:
        on_queued(job)             # before a warm worker can pick it up: its import row must not close after a quick failure
    with _LOCK:
        _JOBS[jid] = job
        _CANCEL[jid] = threading.Event()
    _save(True)
    _ensure_worker(S)
    return _public(job)


def submit_session(S, sid: str, m: Dict[str, Any], keep_audio: Optional[bool] = None,
                   unsorted: bool = False) -> Dict[str, Any]:
    """Queue a live recording (calls2b): both tracks of session `sid`, into the memory the person
    chose for it (`m["memory"]`, else the active one) — or, `unsorted` (cg154), into no project."""
    recover()
    from .. import bgworker
    from . import recording
    if bgworker.in_worker():
        raise ValueError("a recording is transcribed by the app itself, not by an import worker")
    with _LOCK:
        for j in _JOBS.values():
            if j.get("session") == sid and j["state"] in ACTIVE:
                return _public(j)
    st = M.settings()
    resolved = S._resolved()
    prof = None if unsorted else (m.get("memory") or getattr(resolved, "name", None))
    jid = uuid.uuid4().hex[:12]
    job = {"id": jid, "name": recording.doc_name(m), "state": "queued", "progress": 0.0,
           "stage": "Waiting its turn", "created_at": time.time(), "started_at": None,
           "finished_at": None, "staged": None, "session": sid, "profile": prof,
           "data_dir": None if (m.get("memory") or unsorted) else getattr(resolved, "data_dir", None),
           "keep_audio": bool(st["keep_audio"] if keep_audio is None else keep_audio),
           "error": None, "code": None, "doc_id": None, "origin": "recorded", "owner": _owner_stamp()}
    if unsorted:
        job.update(unsorted=True, filed=[], suggestions=[])
    with _LOCK:
        _JOBS[jid] = job
        _CANCEL[jid] = threading.Event()
    _save(True)
    _ensure_worker(S)
    return _public(job)


def cancel(job_id: str) -> bool:
    with _LOCK:
        j = _JOBS.get(job_id)
        if not j or j["state"] not in ACTIVE:
            return False
        _CANCEL[job_id].set()
        if j["state"] == "queued":
            _finish(j, "cancelled", stage="Cancelled")
        else:
            j["stage"] = "Cancelling"
    _flush_rows()
    _WAKE.set()
    return True


def retry(S, job_id: str) -> Optional[Dict[str, Any]]:
    from . import recording
    me = _owner_stamp()
    with recording._MLOCK:                # the session lock first, then the job lock (as `release_if_job_over` does)
        with _LOCK:
            j = _JOBS.get(job_id)
            if not j or j["state"] not in ("failed", "cancelled") or not _input_exists(j):
                return None
            j.update(state="queued", progress=0.0, stage="Waiting its turn", error=None, code=None,
                     finished_at=None, owner=me)
            _CANCEL[job_id] = threading.Event()
        if j.get("session"):              # it is being transcribed again: not in the finish-or-discard list
            try:
                recording.set_state(j["session"], "submitted", job_id=job_id)
            except Exception:  # noqa: BLE001
                pass
    _save(True)
    _ensure_worker(S)
    return _public(j)


def clear_finished() -> int:
    with _LOCK:
        gone = [k for k, j in _JOBS.items() if j["state"] in FINISHED and not _sortable(j)]
        for k in gone:
            _drop_staged(_JOBS[k])
            remove(k)
    _save(True)
    return len(gone)


def reset() -> None:
    """Tests: forget everything in memory (the worker finishes its current job first, and ends: one
    left waiting would take the next test's queued job, also where that test starts no worker)."""
    global _LOADED_FROM, _DISK_STAMP, _FOREIGN, _WORKER
    with _LOCK:
        for ev in _CANCEL.values():
            ev.set()
    old = _WORKER
    if old is not None and old is not threading.current_thread() and old.is_alive():
        wait_idle(30)                       # (with no worker, nothing would ever finish a queued job)
        with _LOCK:
            _WORKER = None
            old.retired = True
        _WAKE.set()
        old.join(5)
    with _LOCK:
        _JOBS.clear()
        _CANCEL.clear()
        _START_CACHE.clear()
        _COMM_CACHE.clear()
        _BASE.clear()
        _NEW_TOMBS.clear()
        _UNTOMB.clear()
        _UNOWNED.clear()
        _FOREIGN = {}
        _LOADED_FROM = None
        _DISK_STAMP = None


def wait_idle(timeout: float = 600.0) -> bool:
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        with _LOCK:
            if not any(j["state"] in ACTIVE for j in _JOBS.values()):
                return True
        time.sleep(0.1)
    return False


# ── the worker ──────────────────────────────────────────────────────────────────────────────

_S = None


def _ensure_worker(S=None) -> None:
    global _WORKER, _S
    if S is not None:
        _S = S
    with _LOCK:
        if _WORKER is not None and _WORKER.is_alive():
            _WAKE.set()
            return
        _WORKER = threading.Thread(target=_loop, name="cg-transcribe", daemon=True)
        _WORKER.start()


def _next() -> Optional[Dict[str, Any]]:
    with _LOCK:
        q = sorted((j for j in _JOBS.values() if j["state"] == "queued"), key=lambda j: j["created_at"])
        return q[0] if q else None


def _claim(job: Dict[str, Any]) -> bool:
    """A queued row is claimed before it is run: this process's stamp is written on the row under the
    cross-process file lock, the row is read back, and the job runs only if the stamp is ours. A row
    another live engine already holds (or finished, or removed) is let go here, never run twice."""
    _warm_owners()
    me = _owner_stamp()
    try:
        with _LOCK, _file_lock():
            if _JOBS.get(job["id"]) is not job or job["state"] != "queued":
                return False
            kind, rows, _loose, dtombs = _load_disk()
            if kind in ("ok", "missing"):
                row = next((r for r in rows if r["id"] == job["id"]), None)
                changed = _changed(job)
                mine = _rev(job) + (1 if changed else 0)      # the revision this copy would be written with
                lost = (job["id"] in dtombs and job["id"] not in _UNTOMB) or (row is not None and (
                    (row.get("state") in ACTIVE and _owned_by_other_live(row))
                    or _rev(row) > mine                       # someone changed the row after our copy
                    or (_rev(row) == mine and not changed and _digest(row) != _digest(job))))
                if lost:                                      # removed by a person, or newer elsewhere (taken in from the file)
                    _JOBS.pop(job["id"], None)
                    _CANCEL.pop(job["id"], None)
                    _BASE.pop(job["id"], None)
                    return False
            job["owner"] = me
            _write_locked()
            rows = _read_rows() or []
            row = next((r for r in rows if r["id"] == job["id"]), None)
            owner = row.get("owner") if row else None
            return bool(isinstance(owner, dict) and owner.get("pid") == os.getpid())
    except OSError:
        return False


def _loop() -> None:
    from .. import bgpriority
    bgpriority.mark()
    stt.set_qos(os.getenv("CG_STT_QOS", "utility"))
    idle_since = time.monotonic()
    while not getattr(threading.current_thread(), "retired", False):
        job = _next()
        if job is None:
            if time.monotonic() - idle_since > 60:
                return                                    # the thread ends; submit() starts another
            _WAKE.wait(1.0)
            _WAKE.clear()
            continue
        if not _claim(job):
            _WAKE.wait(1.0)                               # another engine has it, or the file cannot be written just now
            _WAKE.clear()
            continue
        idle_since = time.monotonic()
        try:
            from .. import awake
            with awake.hold():        # a sleeping Mac transcribes nothing (measured: 26 min of audio took 35 min of wall clock, 3 of them awake)
                _run(job)
        except Exception as e:  # noqa: BLE001 - one bad recording never stops the queue
            _log.warning("transcription job failed", exc_info=True)
            with _LOCK:
                _finish(job, "failed", error=f"{type(e).__name__}: {e}"[:300], code="engine_error")
            _flush_rows()


def _set(job: Dict[str, Any], **kw) -> None:
    with _LOCK:
        job.update(kw)
    _save(kw.get("state") not in (None, "transcribing"))


def _finish(job: Dict[str, Any], state: str, **kw) -> None:
    row = None
    if state in ("failed", "cancelled") and job.get("origin") == "documents":
        row = dict(job, state=state, **kw)          # what the import row says, closed BEFORE the job reads as failed
        if _LOCK.held():                            # never open a project store while holding the job lock
            _PENDING_ROWS.append(row)
            row = None
        else:
            _fail_import_row(row)
    job.update(state=state, finished_at=time.time(), **kw)
    if state == "done":
        job["progress"] = 1.0
    _save(True)
    if state in ("failed", "cancelled") and job.get("session"):
        if _LOCK.held():                            # the session file is written outside the job lock
            _PENDING_SESSIONS.append((job["session"], job["id"]))
        else:
            _release_session(job["session"], job["id"])


_PENDING_ROWS: list = []
_PENDING_SESSIONS: list = []


def _release_session(sid: str, jid: str) -> None:
    """A recorded call whose job ended without a saved call goes back to the finish-or-discard list,
    unless that job is active again by now (a Retry landed in between)."""
    from . import recording
    try:
        recording.release_if_job_over(sid, jid)
    except recording.RecordingError:
        pass


def job_is_active(job_id: Optional[str]) -> bool:
    """A job that is queued or running, here or in another engine (read from the shared file)."""
    if not job_id:
        return False
    with _LOCK:
        j = _JOBS.get(job_id)
        if j is not None:
            return j["state"] in ACTIVE
    return any(r["id"] == job_id and r.get("state") in ACTIVE for r in (_read_rows() or []))


def _flush_rows() -> None:
    """Close the import rows of documents jobs that failed while the job lock was held (called once it is let go)."""
    while _PENDING_SESSIONS:
        try:
            _release_session(*_PENDING_SESSIONS.pop(0))
        except IndexError:
            break
    while _PENDING_ROWS:
        try:
            _fail_import_row(_PENDING_ROWS.pop(0))
        except IndexError:
            return


def _fail_import_row(job: Dict[str, Any]) -> None:
    """cg378: a recording that came with documents is not in Calls, so its failure is shown where an
    import's failure is shown: its row in the import list (opened under the project it was queued in)."""
    try:
        S = _engine()
        with S._bind_profile(job.get("profile")):
            js = S._job_store()
            why = job.get("error") or ("The transcription was cancelled." if job.get("state") == "cancelled"
                                       else "The recording could not be transcribed.")
            iid = job.get("import_id")
            if iid is not None and js.get_import(int(iid)) is None:
                iid = None                           # the person cleared the row while the job waited
            if iid is None:                          # a watcher, an AI app's ingest_file or a cleared row: make one
                src = job.get("src_path")
                if not src:
                    return
                iid = js.add_imports([src])[0]["import_id"]
                with _LOCK:
                    live = _JOBS.get(job.get("id"))
                    if live is not None:
                        live["import_id"] = iid      # a later retry that succeeds closes THIS row
            js.finish_import(int(iid), "failed", reason=why,
                             result={"reason_code": job.get("code") or "transcription_failed",
                                     "job_id": job["id"]})
    except Exception:  # noqa: BLE001 - the row is a courtesy; the job's own state is kept
        _log.debug("could not mark an import row as failed", exc_info=True)


def _done_import_row(job: Dict[str, Any], doc_id: Optional[str]) -> None:
    """cg378: a documents job that succeeds on a retry puts its import row back to done, so "Retry failed"
    never transcribes a file whose job already succeeded. A row that is not failed is left as it is."""
    iid = job.get("import_id")
    if iid is None or job.get("origin") != "documents":
        return
    try:
        S = _engine()
        with S._bind_profile(job.get("profile")):
            js = S._job_store()
            row = js.get_import(int(iid))
            if row is not None and row.get("state") == "failed":
                js.finish_import(int(iid), "done", doc_id=doc_id,
                                 result={"extracted": True, "transcribing": True, "job_id": job["id"],
                                         "reason_code": "queued_transcription", "reason": DOCUMENT_ANSWER})
    except Exception:  # noqa: BLE001 - the row is a courtesy; the job's own state is kept
        _log.debug("could not mark an import row as done", exc_info=True)


def release_failed(job_id: Optional[str]) -> bool:
    """A failed or cancelled recording is about to be queued again as a NEW job (Retry failed): its old
    staged copy goes. False when that job is still active or already done (nothing to queue again)."""
    if not job_id:
        return True
    refresh()                        # a job retried before a restart, or running in another engine, is on disk
    with _LOCK:
        j = _JOBS.get(job_id)
        if j is None:
            return True
        if j.get("state") not in ("failed", "cancelled"):
            return False
        _drop_staged(j)
        j["staged"] = None
    _save(True)
    return True


def _drop_staged(job: Dict[str, Any]) -> None:
    staged = job.get("staged")
    if staged:
        shutil.rmtree(os.path.dirname(staged), ignore_errors=True)


def _wait_for_memory(job: Dict[str, Any], cancel_ev: threading.Event) -> Optional[str]:
    """None when there is room; else the reason the job gives up with."""
    limit = float(os.getenv("CG_STT_WAIT_MIN", "20")) * 60
    t0 = time.monotonic()
    while True:
        mem = M.memory_check()
        if mem["ok"]:
            return None
        if cancel_ev.is_set():
            return None
        if time.monotonic() - t0 > limit:
            return (f"not enough free memory to transcribe ({mem['available_gb']} GB free, "
                    f"{mem['needed_gb']} GB needed) — close some apps and retry")
        _set(job, state="waiting_memory",
             stage=f"Waiting for memory ({mem['available_gb']} GB free, {mem['needed_gb']} GB needed)")
        time.sleep(min(15.0, float(os.getenv("CG_STT_MEM_POLL", "15"))))


def _engine():
    """The engine the worker saves through. A job picked up again after a restart starts the worker with
    no handle (`load` has none to give), so it falls back to the engine module itself (cg377)."""
    if _S is not None:
        return _S
    from .. import server
    return server


def _run(job: Dict[str, Any]) -> None:
    S = _engine()
    cancel_ev = _CANCEL.setdefault(job["id"], threading.Event())
    if cancel_ev.is_set():
        _finish(job, "cancelled", stage="Cancelled")
        return
    _set(job, state="transcribing", started_at=time.time(), stage="Starting", progress=0.0,
         owner=_owner_stamp())
    if not M.is_installed():
        _finish(job, "failed", error="the call-transcription models are not installed — turn on "
                "call transcription in Settings", code="models_missing")
        return
    why = _wait_for_memory(job, cancel_ev)
    if why:
        _finish(job, "failed", error=why, code="low_memory")
        return
    if cancel_ev.is_set():
        _finish(job, "cancelled", stage="Cancelled")
        _drop_staged(job)
        return
    rec = stt.Recognizer()
    if job.get("session"):
        try:
            _run_session(S, job, cancel_ev, rec)
        finally:
            rec.close()
        return

    def progress(frac: float, stage: str) -> None:
        with _LOCK:
            job["progress"] = round(min(max(frac * 0.97, 0.0), 0.97), 3)
            job["stage"] = stage
            if job["state"] == "waiting_memory":
                job["state"] = "transcribing"
        _save()

    try:
        tr, stats = transcribe.transcribe_file(job["staged"], job["name"], progress, cancel_ev,
                                               qos=os.getenv("CG_STT_QOS", "utility"),
                                               recognizer=rec)
    except stt.Cancelled:
        _finish(job, "cancelled", stage="Cancelled")
        _drop_staged(job)
        return
    except audio.AudioError as e:
        _finish(job, "failed", error=str(e), code=e.code)
        return
    except stt.SttUnavailable as e:
        _finish(job, "failed", error=str(e), code=e.code)
        return
    finally:
        rec.close()                                       # an idle app holds none of the model's memory
    _set(job, state="saving", stage="Adding it to your project", progress=0.97,
         audio_s=stats["audio_s"], x_realtime=stats["x_realtime"], speakers=stats["speakers"],
         words=stats["words"], wall_s=stats.get("wall_s"), asleep_s=stats.get("asleep_s"))
    from . import origin as _origin
    kind = _origin.job_origin(job)
    record = transcribe.build_bytes(tr, stats, origin="documents" if kind == "documents" else "calls")
    if job.get("unsorted") and kind != "documents":
        _hold_file_job(job, record, tr)
        return
    try:
        doc = _import(S, job, record)
    except Exception as e:  # noqa: BLE001
        _log.warning("saving a transcript failed", exc_info=True)
        _finish(job, "failed", error=f"could not add the transcript: {e}"[:300], code="import_failed")
        return
    if not doc.get("extracted"):
        _finish(job, "failed", error=doc.get("reason") or "the transcript was not added",
                code=doc.get("reason_code") or "import_failed")
        return
    kept = _keep_file_audio(job)
    with _LOCK:
        _finish(job, "done", doc_id=doc.get("doc_id"), stage="Done", kept_audio=kept)
    _done_import_row(job, doc.get("doc_id"))


def _keep_file_audio(job: Dict[str, Any]) -> Optional[str]:
    """The person keeps audio: move the staged copy beside the other kept recordings; else drop it."""
    kept = None
    if job.get("keep_audio"):
        kept = str(audio_dir() / job["id"] / job["name"])
        try:
            private_dir(Path(kept).parent)
            shutil.move(job["staged"], kept)
            private_file(kept)
        except OSError:
            kept = None
    _drop_staged(job)
    return kept


def _hold_file_job(job: Dict[str, Any], data: bytes, tr) -> None:
    """cg154: an unsorted recording is transcribed and kept, not imported anywhere."""
    from . import sorting
    try:
        sorting.hold(job, data, tr, {"title": job.get("name")})
    except Exception as e:  # noqa: BLE001
        _log.warning("keeping an unsorted transcript failed", exc_info=True)
        _finish(job, "failed", error=f"could not keep the transcript: {e}"[:300], code="keep_failed")
        return
    kept = _keep_file_audio(job)
    with _LOCK:
        _finish(job, "to_sort", stage="To sort", kept_audio=kept, progress=1.0)


def meta_session(sid: str) -> dict:
    from . import recording
    try:
        return recording.manifest(sid)
    except recording.RecordingError:
        return {}


def _run_session(S, job: Dict[str, Any], cancel_ev: threading.Event, rec) -> None:
    """A live recording (calls2b): both tracks -> one call with notes, into the chosen memory."""
    from . import audio_transcript, recording, transcribe as T

    def progress(frac: float, stage: str) -> None:
        with _LOCK:
            job["progress"] = round(min(max(frac * 0.97, 0.0), 0.97), 3)
            job["stage"] = stage
            if job["state"] == "waiting_memory":
                job["state"] = "transcribing"
        _save()

    sid = job["session"]
    try:
        tr, stats, meta, names = recording.build_transcript(sid, progress, cancel_ev, rec)
    except stt.Cancelled:
        _finish(job, "cancelled", stage="Cancelled")
        _release_session(sid, job["id"])      # back in the list: it can be finished later
        return
    except (audio.AudioError, stt.SttUnavailable) as e:
        _finish(job, "failed", error=str(e), code=getattr(e, "code", "engine_error"))
        try:
            _release_session(sid, job["id"])
        except recording.RecordingError:
            pass
        return
    _set(job, state="saving", stage="Adding it to your project", progress=0.97,
         audio_s=stats["audio_s"], x_realtime=stats["x_realtime"], speakers=stats["speakers"],
         words=stats["words"])
    engine = dict(T.ENGINE, diarized=stats.get("diarized", True), audio_s=stats.get("audio_s"),
                  diarized_until_s=stats.get("diarized_until_s"),
                  source="live recording")
    prints = meta.pop("voices", None) or {}
    history: list = []
    suggestions: dict = {}
    try:
        from . import attendees
        names, suggestions, history = attendees.annotate(S, meta_session(sid), tr.segments, names, prints,
                                                         use_voices=not job.get("unsorted"),
                                                         skip_labels={stats["separation_tail_label"]} if stats.get("separation_tail_label") else None,
                                                         keep_in_memory=stats.get("diarized_until_s") is None)
    except Exception:  # noqa: BLE001 - names are a bonus; the call is saved as it is
        _log.warning("suggesting names for the voices failed", exc_info=True)
    data = audio_transcript.build(tr, engine, names=names, history=history, recording=meta,
                                  suggestions=suggestions, voices=prints)
    if job.get("unsorted"):
        _hold_session_job(S, job, sid, data, tr, names, prints, history, meta.get("layout"))
        return
    folder = queue_dir() / job["id"]
    private_dir(folder)
    job["staged"] = str(folder / job["name"])
    try:
        doc = _import(S, job, data)
    except Exception as e:  # noqa: BLE001
        _log.warning("saving a recorded call failed", exc_info=True)
        _finish(job, "failed", error=f"could not add the transcript: {e}"[:300], code="import_failed")
        _release_session(sid, job["id"])
        return
    finally:
        _drop_staged(job)
        job["staged"] = None
    if not doc.get("extracted"):
        _finish(job, "failed", error=doc.get("reason") or "the transcript was not added",
                code=doc.get("reason_code") or "import_failed")
        _release_session(sid, job["id"])
        return
    kept = None
    if job.get("keep_audio"):
        kept = str(recording.root() / sid)
    else:
        recording.remove_audio(sid)
    try:
        from . import attendees
        attendees.remember(S, doc.get("doc_id"), names, {}, prints, history)
    except Exception:  # noqa: BLE001
        _log.warning("remembering voices failed", exc_info=True)
    recording.set_state(sid, "done", doc_id=doc.get("doc_id"), audio_kept=bool(kept))
    with _LOCK:
        _finish(job, "done", doc_id=doc.get("doc_id"), stage="Done", kept_audio=kept)
    try:
        from . import summary
        summary.after_recording(S, doc.get("doc_id"), job.get("profile"), meta.get("layout"))
    except Exception:  # noqa: BLE001 - a summary is a bonus; the call is saved
        _log.warning("the call summary after a recording failed", exc_info=True)


def _hold_session_job(S, job, sid, data, tr, names, prints, history, layout) -> None:
    """cg154: a live recording with no project — kept, suggested, waiting to be filed. The voices it
    named and the layout are kept beside it so filing runs the same after-steps per project."""
    from . import recording, sorting
    after = {"names": names, "prints": prints, "history": history, "layout": layout}
    try:
        sorting.hold(job, data, tr, meta_session(sid), after)
    except Exception as e:  # noqa: BLE001
        _log.warning("keeping an unsorted recording failed", exc_info=True)
        _finish(job, "failed", error=f"could not keep the transcript: {e}"[:300], code="keep_failed")
        _release_session(sid, job["id"])
        return
    kept = None
    if job.get("keep_audio"):
        kept = str(recording.root() / sid)
    else:
        recording.remove_audio(sid)
    recording.set_state(sid, "to_sort", job_id=job["id"], audio_kept=bool(kept))
    with _LOCK:
        _finish(job, "to_sort", stage="To sort", kept_audio=kept, progress=1.0)
    try:
        from . import summary
        summary.after_unfiled_recording(S, job["id"])          # cg279: only when the one app-wide choice lets a model write it
    except Exception:  # noqa: BLE001
        _log.warning("the summary of an unfiled recording failed", exc_info=True)


def _import(S, job: Dict[str, Any], data: bytes) -> Dict[str, Any]:
    """The transcript, imported as the call it is. Goes through `ingest_file` so it is read by the
    same worker, confined by the same rules, deduplicated and versioned like every other file."""
    folder = os.path.dirname(job["staged"])
    path = os.path.join(folder, job["name"] + ".transcript.json")
    write_private(path, data)
    prof = job.get("profile")
    default = getattr(S._resolved(), "name", None)
    return S.ingest_own_file(path, doc_id_of(job), prof if prof and prof != default else None)


# ── an audio file arriving through the ordinary import queue ─────────────────────────────────

# cg378: a recording that arrives with documents is a document once transcribed, not a call
DOCUMENT_ANSWER = "queued for transcription; it appears in Documents when transcribed"

def enqueue_audio_import(S, js, path: str) -> Dict[str, Any]:
    """The import-queue row of a recording: queue it for transcription (in THIS process) and close
    the row with what happened. Returns the row. Never raises."""
    row = js.add_imports([path])[0]
    iid = row["import_id"]
    try:
        def _row_done(j):
            js.finish_import(iid, "done", result={"extracted": True, "transcribing": True, "job_id": j["id"],
                                                  "reason_code": "queued_transcription",
                                                  "reason": DOCUMENT_ANSWER})
        submit(S, path, origin="documents", import_id=iid, src_path=path, on_queued=_row_done)
    except ValueError as e:
        code = "transcription_off" if "is off" in str(e) else "unsupported_audio"
        # no fingerprint: the file is not remembered as "known to fail", so dropping it again after
        # turning transcription on queues it
        js.finish_import(iid, "failed", reason=str(e), result={"reason_code": code})
    except Exception as e:  # noqa: BLE001
        js.finish_import(iid, "failed", reason=f"could not queue the recording: {e}",
                         result={"reason_code": "engine_error"})
    return js.get_import(iid) or row


def ingest_audio(S, path: str, doc_id: Optional[str] = None) -> Dict[str, Any]:
    """`ingest_file` for a recording (an agent's tool call, a watched folder): queue the
    transcription and answer in `ingest_file`'s own terms."""
    name = doc_id or os.path.basename(path)
    try:
        job = submit(S, path, origin="documents", src_path=path)
    except ValueError as e:
        return {"doc_id": name, "stored": False, "extracted": False, "reason": str(e),
                "reason_code": "transcription_off" if "is off" in str(e) else "unsupported_audio"}
    return {"doc_id": name, "stored": False, "extracted": True, "transcribing": True,
            "job_id": job["id"], "reason_code": "queued_transcription",
            "reason": DOCUMENT_ANSWER}
