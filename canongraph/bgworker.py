"""cg29 — background work in its own PROCESS, so the engine that answers the app never waits on it.

THE PROBLEM, MEASURED (a 281-document memory with 230 queued extraction jobs): while the
extraction thread ran, `GET /memory_status` took 39 s, `GET /viewdata` 30 s, `POST /search` timed
out at 180 s. One Python process served the app AND ran extraction: the store's single shared
connection is guarded by one lock that every extraction write held across its projection, the
whole-memory passes held the GIL for minutes, and one core did all of it.

THE SHAPE NOW. In the desktop engine (`CG_EXTRACTION_MODE=process`, set by desktop/sidecar.py)
the API process only RECORDS work — an extraction job row, an import row, a task row — in the
memory's machine-local `extraction_jobs.sqlite`, and makes sure a worker process is running:

  * lane `extract`: claims queued extraction jobs one at a time (the same conditional claim two
    engine processes already shared), runs the unchanged per-document pass, and runs the
    whole-memory passes (names, subject, admission, subject links, auto-schema, a finished
    rebuild's reconcile) and the per-document consistency reports ONCE when the queue drains —
    the same point the in-process worker ran them, now debounced so a drop of 300 files landing
    over a few minutes is one batch, not one per gap;
  * lane `ingest`: reads queued files (`ingest_file`, the unchanged fast path), so a dropped
    folder is parsed, chunked, embedded and searchable without the API process doing any of it.

Each worker opens the same memory with its own SQLite connections. SQLite serializes the writers
(BEGIN IMMEDIATE + busy_timeout, the arrangement two engines on one memory already relied on);
WAL readers in the API process never wait on them. Results are events in the log as before, so
nothing about WHAT is written changes — only which process writes it.

HOW A WORKER IS STARTED. Not `multiprocessing`: an explicit argv, so it is the same in a source
checkout, a pip install, and the frozen app — `cg-sidecar worker --lane L --profile P` when
frozen (desktop/sidecar.py dispatches it), `python -m canongraph.bgworker …` otherwise. Static
imports only, so PyInstaller/Nuitka see every module.

ITS LIFETIME. The worker reads JSON lines on stdin from the API process — the local model's
endpoint and schedule (they live in the API process's memory, and the per-document model pass
needs them), "wake", "stop" — and exits when stdin closes (the API process went away, however it
died), when told to stop, or after `CG_WORKER_IDLE_EXIT` seconds with nothing to do. Every row a
dead worker held is recovered by the next one (`JobStore.recover`, `recover_imports`).

PAUSE. `POST /v1/extraction/pause` sets a control row; the extract lane finishes the document it
is on and waits. Imports keep running (a paused memory still gets searchable documents).
"""
from __future__ import annotations

import argparse
import contextlib
import json
import logging
import os
import subprocess
import sys
import threading
import time
from typing import Dict, Optional, Tuple

_log = logging.getLogger("canongraph")

LANES = ("extract", "ingest")

# ── which mode is this process in ─────────────────────────────────────────────────────────────


def lane() -> Optional[str]:
    """The lane this process runs, or None in the API (or any other) process."""
    v = (os.getenv("CG_WORKER_LANE") or "").strip()
    return v if v in LANES else None


def in_worker() -> bool:
    return lane() is not None


# ── API side: start, feed and stop worker processes ──────────────────────────────────────────

_PROCS: Dict[Tuple[str, str], subprocess.Popen] = {}
_PLOCK = threading.RLock()
_ATEXIT = False


def argv(lane_name: str, profile: str) -> list:
    if getattr(sys, "frozen", False):
        return [sys.executable, "worker", "--lane", lane_name, "--profile", profile]
    return [sys.executable, "-m", "canongraph.bgworker", "--lane", lane_name, "--profile", profile]


def _state_messages() -> list:
    """What a fresh worker must know from this process: the local model endpoint + schedule."""
    msgs = []
    try:
        from . import llm
        msgs.append({"type": "llm", "endpoint": llm._snapshot()})
    except Exception:  # noqa: BLE001
        pass
    try:
        from .conductor import schedule
        snap = schedule.snapshot()
        msgs.append({"type": "schedule", "role": snap.get("role"), "defer": snap.get("paused")})
    except Exception:  # noqa: BLE001
        pass
    return msgs


def _send(proc: subprocess.Popen, msg: Dict) -> bool:
    try:
        proc.stdin.write((json.dumps(msg) + "\n").encode("utf-8"))
        proc.stdin.flush()
        return True
    except Exception:  # noqa: BLE001 — a worker that went away is restarted on the next ensure
        return False


# ── cg223: at most CG_IMPORT_PROJECTS_AT_ONCE projects import at a time ──────────────────────
# Each ingest worker holds 1 to 3.6 GB and each extract worker 5 to 7 GB, so two projects
# importing together can take 20 GB. The project on screen always runs. A SECOND project's lane
# is not STARTED while enough other projects are busy (a live worker and rows still waiting); its
# rows stay queued, durable, and it starts as soon as the others drain or the person opens it.
# A running worker is never stopped to enforce this.
IMPORT_AT_ONCE_MAX = 4
_GATE_STORES: Dict[str, object] = {}


def import_limit() -> int:
    try:
        v = int((os.getenv("CG_IMPORT_PROJECTS_AT_ONCE") or "").strip() or 1)
    except ValueError:
        v = 1
    return max(1, min(IMPORT_AT_ONCE_MAX, v))


def _queue_files(dd: str) -> int:
    """Files and tasks still waiting or running in the project at `dd` (0 when it cannot be told)."""
    from . import extraction_jobs as X
    path = os.path.join(dd, "extraction_jobs.sqlite")
    if not os.path.exists(path):
        return 0
    try:
        js = _GATE_STORES.get(dd)
        if js is None:
            js = _GATE_STORES[dd] = X.JobStore(path)
        c = js.counts()
        # cg226: documents queued behind a paused Reading cannot run, and a paused extract worker
        # holding a batch never leaves (`_run_extract`): counted, they held every other project
        # back for as long as the pause lasted. The document being read still counts.
        queued = 0 if js.paused() else int(c.get(X.QUEUED, 0))
        n = int(js.imports_pending()) + queued + int(c.get(X.RUNNING, 0))
        return n + int(js.tasks_pending())
    except Exception:  # noqa: BLE001 - unknown is "not busy": the gate never wedges a project
        return 0


def _has_worker(dd: str) -> bool:
    with _PLOCK:
        if any(d == dd and p.poll() is None for (d, _ln), p in _PROCS.items()):
            return True
    return any(not _lock_free(lock_path(dd, ln)) for ln in LANES)


def _busy_others(dd: str) -> list:
    """Other projects with a live worker and work left: [(name, data_dir)]."""
    with _PLOCK:
        known = dict(_WATCH)
        for (d, _ln) in _PROCS:
            known.setdefault(d, None)
    out = []
    for d, r in known.items():
        if d == dd or not _has_worker(d) or not _queue_files(d):
            continue
        out.append((getattr(r, "name", None) or os.path.basename(d), d))
    return out


def _on_screen(resolved) -> bool:
    try:
        from .profile import read_active_profile
        a = read_active_profile()
    except Exception:  # noqa: BLE001
        return True
    return a is None or a == getattr(resolved, "name", None)


def waiting_for(resolved) -> Optional[str]:
    """The name of the project this one is waiting behind, or None (it may start). No side effects."""
    dd = os.path.realpath(resolved.data_dir)
    others = _busy_others(dd)
    if len(others) < import_limit() or _on_screen(resolved):
        return None
    return others[0][0]


def waiting_note(resolved) -> Optional[Dict]:
    """For the import status: who this project waits for and how many files, or None."""
    try:
        if not getattr(resolved, "data_dir", None):
            return None
        dd = os.path.realpath(resolved.data_dir)
        with _PLOCK:
            alive = any(d == dd and p.poll() is None for (d, _ln), p in _PROCS.items())
        n = _queue_files(dd)
        if alive or not n:
            return None
        who = waiting_for(resolved)
        return {"project": who, "files": n} if who else None
    except Exception:  # noqa: BLE001
        return None


# cg259/cg265: a project that is going away (archived, deleted, renamed) takes no worker. ONE mark per
# project, guarded by `_PLOCK` (the lock `ensure` already takes: no lock is added) and checked by every
# start path: `ensure` (request threads, the supervisor, the start-up resume, the import limit) and
# `watch`. The action sets it BEFORE it stops the project's workers and clears it when the folder
# change is done or the action was refused or failed (`going_away`). Counted, so two overlapping
# actions on one project do not clear each other's mark.
_GOING: Dict[str, int] = {}
# cg266: what was supervised (or asked to be) when the mark was set. The action's `stop()` drops the
# project from `_WATCH`, and every `watch`/`ensure` during the mark is refused; when the action is then
# refused or fails and the folder is still there, nobody would supervise the project again until some
# request happened to call `ensure` (an import into it stalled with its rows queued). The last mark's
# release puts it back under the supervisor, which starts a worker only when its queue has work.
_GOING_WATCHED: Dict[str, object] = {}


def hold_project(data_dir: str) -> None:
    with _PLOCK:
        k = os.path.realpath(data_dir)
        first = k not in _GOING
        if first and k in _WATCH:
            _GOING_WATCHED[k] = _WATCH[k]
        _GOING[k] = _GOING.get(k, 0) + 1
        if first:
            try:
                _write_mark(k)   # cg277: ON DISK too, before the caller's stop: other engines see it
            except OSError:
                # cg278: unmarked, another engine could start a worker in the folder being changed:
                # the action is refused (nothing is stopped or changed), never done unmarked
                _GOING.pop(k, None)
                _GOING_WATCHED.pop(k, None)
                raise


def release_project(data_dir: str) -> None:
    with _PLOCK:
        k = os.path.realpath(data_dir)
        n = _GOING.get(k, 0) - 1
        if n > 0:
            _GOING[k] = n
        else:
            _GOING.pop(k, None)
            _clear_mark(k)       # cg277: after the change on disk, or on a refusal or a failure
            r = _GOING_WATCHED.pop(k, None)
            # the folder is still a project (the action was refused or failed before the change on
            # disk): supervised again. A folder that went (deleted, renamed, archived) is not.
            if r is not None and os.path.exists(os.path.join(k, "extraction_jobs.sqlite")):
                watch(r)


# ── cg277: the going-away mark on disk ────────────────────────────────────────────────────────
# The in-memory mark above lives in ONE engine process. The desktop app's engine and an AI app's
# engine serve the same project at once; the other engine's supervisor could start a worker in
# the seconds between our stop() and the in-use probe (a starting worker takes `engine.lock` only
# after its start-up), and the delete or rename ended half-done. So the same mark is a small file
# beside the projects, `<home>/.going-away/<digest of the project folder>.<writer pid>.json`:
# written atomically by the first hold BEFORE the stop, removed by the last release (after the
# folder change, or on a refusal or failure). It carries its writer's pid and the writer's process
# start time, so a mark left by a crashed process is recognised (no such process, or another one
# under a reused pid) and removed, never trusted for ever.
# No lock is added. Ordering is what makes it safe, with the locks that exist: the action writes
# the mark and THEN probes `engine.lock`; a worker takes `engine.lock` (opening its store) and
# THEN reads the mark. Whichever comes second sees the other: the probe sees the worker's lock
# (and refuses), or the worker sees the mark (and leaves). Engines read it under `_PLOCK`, in
# `ensure`, the only place a worker is started.
MARK_DIR = ".going-away"
_MARK_MAX_AGE = 3600.0         # a mark whose writer's start time cannot be read: trusted this long
_OWN_START: list = []


def _proc_start(pid: int) -> Optional[str]:
    """The start time of process `pid` as `ps` prints it (None when it cannot be read)."""
    try:
        out = subprocess.run(["ps", "-o", "lstart=", "-p", str(int(pid))], capture_output=True,
                             text=True, timeout=5, env={**os.environ, "LC_ALL": "C"})
        v = out.stdout.strip()
        return v or None
    except Exception:  # noqa: BLE001
        return None


def _own_start() -> Optional[str]:
    # cg296: only a start time that was READ is kept. A failed `ps` (a 5 s timeout under swap, or a
    # test that stubs `subprocess.Popen`) was cached as None for the life of the process: every
    # later mark carried no start time, so a mark left by a crash under a reused pid was trusted
    # for an hour instead of recognised (and the cg277 mark test failed after cg254 in one run).
    if not _OWN_START:
        v = _proc_start(os.getpid())
        if v is None:
            return None
        _OWN_START.append(v)
    return _OWN_START[0]


def _mark_dir() -> str:
    from .profile import canongraph_home
    return os.path.join(canongraph_home(), MARK_DIR)


def _mark_prefix(k: str) -> str:
    import hashlib
    # cg278: case-folded. On the Mac's default (case-insensitive) disk "Larch" and "larch" are one folder,
    # and `realpath` keeps whichever spelling it was given: an AI app's engine started for "larch" did not
    # see the app's mark on "Larch". On a case-sensitive disk two such projects share a mark (one waits
    # while the other is changed), which is safe.
    import unicodedata
    p = unicodedata.normalize("NFC", os.path.realpath(k)).casefold()
    return hashlib.sha1(p.encode("utf-8", "replace")).hexdigest()[:24] + "."


class MarkUnwritable(OSError):
    """cg278: the going-away mark could not be written; the action that wanted it is refused."""

    def __str__(self) -> str:              # plain words, no errno and no path
        return MARK_REFUSED


MARK_REFUSED = ("the project could not be marked as being changed (the disk would not take a small "
                "file), so nothing was changed; free some disk space and try again")


def _write_mark(k: str) -> None:
    """Atomically (temp file, fsync, rename): a reader sees the whole mark or none. Raises
    `MarkUnwritable` when it cannot be written (cg278: the caller refuses its action)."""
    d = _mark_dir()
    body = json.dumps({"pid": os.getpid(), "start": _own_start(), "at": time.time(),
                       "folder": os.path.basename(k)})
    final = os.path.join(d, f"{_mark_prefix(k)}{os.getpid()}.json")
    for _ in range(3):
        try:
            os.makedirs(d, exist_ok=True)
            tmp = os.path.join(d, f".tmp-{os.getpid()}-{threading.get_ident()}")
            fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
            try:
                os.write(fd, body.encode())
                os.fsync(fd)
            finally:
                os.close(fd)
            os.replace(tmp, final)
            return
        except FileNotFoundError:          # the folder was removed under us (a last clear): again
            continue
        except OSError as e:
            _log.warning("could not write the going-away mark", exc_info=True)
            raise MarkUnwritable(getattr(e, "errno", None), MARK_REFUSED) from e
    raise MarkUnwritable(None, MARK_REFUSED)


def _clear_mark(k: str) -> None:
    d = _mark_dir()
    try:
        os.unlink(os.path.join(d, f"{_mark_prefix(k)}{os.getpid()}.json"))
    except OSError:
        pass
    try:
        os.rmdir(d)                         # only when empty
    except OSError:
        pass


def _mark_live(path: str, k: Optional[str] = None) -> bool:
    """Is the process that wrote this mark still the one that wrote it? (`k`: the folder it marks.)"""
    try:
        with open(path) as fh:
            m = json.load(fh)
        pid = int(m["pid"])
    except FileNotFoundError:
        return False
    except (OSError, ValueError, KeyError, TypeError):
        return False                        # unreadable: not a mark anyone can stand behind
    if pid == os.getpid():
        # cg278: this process's own marks are exactly its in-memory ones (both change under
        # `_PLOCK`). A file with our pid that is not one of them was left by a crashed process
        # whose pid we were given: trusted, it kept this engine from starting a worker for that
        # project for as long as it ran.
        with _PLOCK:
            return _mark_prefix(k) in {_mark_prefix(g) for g in _GOING} if k else True
    try:
        from canongraph import osport
        osport.probe(pid)
    except ProcessLookupError:
        return False
    except OSError:
        pass                                # exists, not ours to signal
    want, have = m.get("start"), _proc_start(pid)
    if want and have:
        return want == have                 # another start time: the pid was reused
    try:
        return time.time() - float(m.get("at") or 0) < _MARK_MAX_AGE
    except (TypeError, ValueError):
        return False


def going_on_disk(data_dir: str) -> bool:
    """True while ANY live process (this one included) holds a going-away mark on `data_dir`.
    A mark whose writer is gone is removed here."""
    try:
        d = _mark_dir()
        names = os.listdir(d)
    except OSError:
        return False
    pre = _mark_prefix(data_dir)
    live = False
    for n in names:
        if not (n.startswith(pre) and n.endswith(".json")):
            continue
        path = os.path.join(d, n)
        if _mark_live(path, data_dir):
            live = True
        else:
            try:
                os.unlink(path)
            except OSError:
                pass
    return live


def is_going_away(data_dir: str) -> bool:
    """This process's mark, or another process's on disk (cg277)."""
    with _PLOCK:
        if os.path.realpath(data_dir) in _GOING:
            return True
    return going_on_disk(data_dir)


@contextlib.contextmanager
def going_away(data_dir: Optional[str]):
    """Mark `data_dir` as going away for the whole `with` block (a None folder marks nothing)."""
    if not data_dir:
        yield
        return
    hold_project(data_dir)
    try:
        yield
    finally:
        release_project(data_dir)


def ensure(resolved, lane_name: str) -> Optional[int]:
    """Make sure a `lane_name` worker is running for `resolved`'s memory; wake it. Returns its
    pid, or None when no worker can serve this memory (no data dir: an ad-hoc env profile)."""
    if not getattr(resolved, "data_dir", None) or not getattr(resolved, "name", None):
        return None
    key = (os.path.realpath(resolved.data_dir), lane_name)
    with _PLOCK:
        if key[0] in _GOING:               # cg259/cg265: being archived, deleted or renamed
            _GOING_WATCHED[key[0]] = resolved      # cg266: supervised again if the action does not happen
            return None
        proc = _PROCS.get(key)
        if proc is not None and proc.poll() is None:
            _send(proc, {"type": "wake"})
            return proc.pid
        if going_on_disk(key[0]):          # cg277: ANOTHER engine is deleting, renaming or archiving
            _log.debug("the %s worker of %s is not started: another process is changing it",
                       lane_name, resolved.name)
            return None                    # stays supervised: the supervisor asks again
        if proc is not None:
            _log_exit(key, proc)           # cg165: never replaced without its exit line
            _log_restart(key, proc)        # cg197: and never without its reason
        if proc is not None and proc.poll() == RECYCLE_EXIT:
            _drop_start(key[0], proc)      # cg198: a ceiling exit stays counted (`_forget_recycled`)
        # cg197: never two workers for one lane of one project. A worker the supervisor killed
        # that has not died yet (a swapped-out process takes minutes), or one that belongs to
        # another engine process, is stopped and waited for before a new one starts.
        if not _clear_earlier(key):
            _log.debug("an earlier %s worker still holds the lane; not starting another",
                       lane_name)
            return None
        who = waiting_for(resolved)
        if who:                       # cg223: not started; its rows stay queued
            _log.debug("the %s worker of %s waits for %s to finish", lane_name, resolved.name, who)
            # cg226: and supervised from now on, so it starts when the other project drains. A
            # project not opened in this engine (an import or retry into a named project after a
            # restart, `ingest_file(profile=…)`) was otherwise never asked again. (`_PLOCK` is
            # re-entrant: `watch` takes it too.)
            watch(resolved)
            return None
        from .profile import canongraph_home
        env = dict(os.environ)
        env.update({"CG_WORKER_LANE": lane_name, "CANONGRAPH_HOME": canongraph_home(),
                    "CG_PARENT_PID": str(os.getpid()), "CG_EXTRACTION_MODE": "worker"})
        try:
            proc = subprocess.Popen(argv(lane_name, resolved.name), env=env,
                                    stdin=subprocess.PIPE, stdout=subprocess.DEVNULL,
                                    stderr=None, close_fds=True)
        except Exception:  # noqa: BLE001 — reported; the API process keeps serving
            _log.warning("could not start the %s worker", lane_name, exc_info=True)
            return None
        _PROCS[key] = proc
        started = time.monotonic()
        proc._cg_started = started          # forgotten by the back-off if it exits to recycle
        proc._cg_t0 = started               # cg165: the worker's age in its exit line
        _STARTS.setdefault(key[0], []).append(started)
        global _ATEXIT
        if not _ATEXIT:
            import atexit
            atexit.register(stop, None, 5.0)
            _ATEXIT = True
        for m in _state_messages():
            _send(proc, m)
        _log.info("started the %s worker (pid %s) for %s", lane_name, proc.pid, resolved.name)
        # cg254: re-watched INSIDE `_PLOCK` (re-entrant; `watch` only records and starts the
        # supervisor thread). Outside it, a `stop()` (delete, rename, "restart worker") that came
        # between the start and this line was undone: the memory went back into `_WATCH` and the
        # supervisor started it again, after the stop.
        watch(resolved)
    return proc.pid


_WATCH: Dict[str, object] = {}        # realpath(data_dir) -> resolved profile
_SUPERVISOR: Optional[threading.Thread] = None


def watch(resolved) -> None:
    """Supervise `resolved`'s memory from now on: a worker is (re)started whenever its queue has
    work and none is running — work recorded by ANOTHER process (the ingest lane queueing
    extraction, an agent's server) included, and a worker that crashed is replaced."""
    global _SUPERVISOR
    if not getattr(resolved, "data_dir", None):
        return
    with _PLOCK:
        if os.path.realpath(resolved.data_dir) in _GOING:     # cg265: going away: never supervised
            _GOING_WATCHED[os.path.realpath(resolved.data_dir)] = resolved   # cg266: unless it stays
            return
        _WATCH[os.path.realpath(resolved.data_dir)] = resolved
        if _SUPERVISOR is None or not _SUPERVISOR.is_alive():
            _SUPERVISOR = threading.Thread(target=_supervise, name="cg-worker-supervisor",
                                           daemon=True)
            _SUPERVISOR.start()


# ── cg197: never two workers for one lane of one project ────────────────────────────────────
# 3 Dec: three `worker-extract start` lines (10:02, 11:36, 13:01) while the first was alive and
# busy. Two ways a second one could be started, both closed here:
#   1. `stop()` killed a worker that did not die (swapped out) and dropped it from the books;
#      the next `ensure` then started a second one beside the dying first. Now `_DYING` keeps it
#      and `ensure` waits for it.
#   2. another engine process (the app restarted around the old one, an overlapping launch) has
#      its own `_PROCS`, so it never saw the first process's worker. Now every lane worker holds
#      an exclusive flock on `<data_dir>/worker-<lane>.lock` for its whole life (the kernel drops
#      it at death, so it is never stale) and writes its pid there; `ensure` finds a holder that
#      is not its own child and starts nothing while it holds the lane (cg198: never signals it;
#      the holder serves the same queue, and an orphan leaves by itself).
_DYING: Dict[Tuple[str, str], list] = {}
_LANE_LOCK_FDS: list = []


def lock_path(data_dir: str, lane_name: str) -> str:
    return os.path.join(data_dir, f"worker-{lane_name}.lock")


def _lock_free(path: str) -> bool:
    """True when no process holds the lane lock at `path` (or it cannot be told)."""
    try:
        from canongraph import osport as fcntl
        fd = os.open(path, os.O_RDWR | os.O_CREAT, 0o600)
    except (ImportError, OSError):
        return True
    try:
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            return False
        fcntl.flock(fd, fcntl.LOCK_UN)
        return True
    finally:
        os.close(fd)


def _holder_pid(path: str) -> Optional[int]:
    try:
        with open(path) as fh:
            v = int(fh.read().strip() or 0)
        return v if v > 1 else None
    except (OSError, ValueError):
        return None


def _wait_gone(pid: int, seconds: float) -> bool:
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        try:
            from canongraph import osport
            osport.probe(pid)
        except ProcessLookupError:
            return True
        except OSError:
            return True
        time.sleep(0.05)
    return False


def _clear_earlier(key, term_wait: float = 10.0, kill_wait: float = 30.0) -> bool:
    """cg197: True when no earlier worker of `key` (data dir, lane) is alive any more: the ones
    this process killed are waited for. cg198: a lane-lock holder that is not this process's
    child is never signalled; False (start nothing) while it holds the lane."""
    dd, lane_name = key
    with _PLOCK:
        dying = [p for p in _DYING.get(key, []) if p.poll() is None]
        _DYING[key] = dying
    for p in dying:
        try:
            p.kill()
            p.wait(kill_wait)
        except Exception:  # noqa: BLE001
            pass
    if any(p.poll() is None for p in dying):
        return False
    with _PLOCK:
        _DYING[key] = []
        own = {p.pid for (d, ln), p in _PROCS.items() if p.poll() is None}
    path = lock_path(dd, lane_name)
    if not os.path.isdir(dd) or _lock_free(path):
        return True
    pid = _holder_pid(path)
    if pid is not None and (pid == os.getpid() or pid in own):
        return True
    # cg198: the lane is held by a worker this process did not start: another engine's (the
    # desktop app's and an AI app's MCP engine serve the same project at once), or the worker of
    # an engine that is gone (it leaves by itself: `_watch_parent`). It is NEVER signalled: two
    # engines would kill each other's worker in a loop, mid-document, and the pid in the file is
    # only what the last holder wrote (stale for a moment after a new holder took the lock; a
    # reused pid after that). That worker serves this project's queue anyway; start nothing.
    if _LANE_HELD_SEEN.get(key) != pid:
        _LANE_HELD_SEEN[key] = pid
        try:
            from . import enginelog
            enginelog.event("worker_lane_held", lane=lane_name, pid=pid if pid else -1)
        except Exception:  # noqa: BLE001
            pass
        _log.info("another process's %s worker (pid %s) holds this memory's lane; it serves "
                  "the queue, so no second one is started", lane_name, pid)
    return False


_LANE_HELD_SEEN: Dict[Tuple[str, str], Optional[int]] = {}   # cg198: one log line per holder


def take_lane_lock(data_dir: str, lane_name: str, wait: float = 15.0) -> bool:
    """Worker side: hold the lane lock for this process's life and write the pid into it. Waits
    up to `wait` seconds for an earlier holder to leave; False = another worker keeps the lane."""
    try:
        from canongraph import osport as fcntl
        fd = os.open(lock_path(data_dir, lane_name), os.O_RDWR | os.O_CREAT, 0o600)
    except (ImportError, OSError):
        return True                     # cannot lock here: never a reason to refuse work
    end = time.monotonic() + wait
    while True:
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
            break
        except OSError:
            if time.monotonic() >= end:
                os.close(fd)
                return False
            time.sleep(0.1)
    try:
        os.ftruncate(fd, 0)
        os.write(fd, str(os.getpid()).encode())
    except OSError:
        pass
    _LANE_LOCK_FDS.append(fd)
    return True


# ── cg165: why a worker was replaced ─────────────────────────────────────────────────────────
# 1 Dec: an extract worker was replaced with no `recycle` line and no reason anywhere. Now the
# supervisor writes ONE `worker_exit` line per worker that ends: exit code or signal (SIGKILL is
# named: the OS's memory killer or another process; a worker never sends it to itself), age,
# resident memory at the last sample (taken every RSS_SAMPLE_S while it runs) and the id of the
# job it held. Ids and numbers only.
RSS_SAMPLE_S = 10.0


def _sample_rss() -> None:
    from . import sysmem
    now = time.monotonic()
    with _PLOCK:
        live = [p for p in _PROCS.values() if p.poll() is None]
    for p in live:
        if now - getattr(p, "_cg_rss_at", 0.0) < RSS_SAMPLE_S:
            continue
        p._cg_rss_at = now
        try:
            mb = sysmem.rss_mb(p.pid)
        except Exception:  # noqa: BLE001
            mb = None
        if mb is not None:
            p._cg_rss_mb = mb


def _restart_why(code: Optional[int]) -> str:
    """cg197: why a lane worker that ended is being replaced: recycle | memory_ceiling | idle |
    error (a crash, a signal)."""
    if code == 0:
        return "idle"
    if code in LANE_EXITS:
        return LANE_EXITS[code]
    return "error"


def _log_restart(key, proc) -> None:
    """cg197: the supervisor's restart line says why the last worker left (idempotent)."""
    if getattr(proc, "_cg_restart_logged", False) or proc.poll() is None:
        return
    proc._cg_restart_logged = True
    try:
        from . import enginelog
        enginelog.event("worker_restart", lane=key[1], pid=proc.pid, why=_restart_why(proc.poll()))
    except Exception:  # noqa: BLE001
        pass


def _exit_words(code: Optional[int]) -> Dict[str, object]:
    import signal as _signal
    if code is None:
        return {"code": -1, "signal": "none", "why": "running"}
    if code < 0:
        try:
            name = _signal.Signals(-code).name
        except ValueError:
            name = f"SIG{-code}"
        why = "killed_by_os_or_other_process" if name == "SIGKILL" else "signal"
        return {"code": code, "signal": name, "why": why}
    why = {0: "stopped_or_idle", RECYCLE_EXIT: "recycle",
           CEILING_EXIT: "memory_ceiling"}.get(code, "error")
    return {"code": code, "signal": "none", "why": why}


def _job_in_hand(dd: str, pid: int) -> str:
    """The extraction job (doc id) or task id a worker held when it ended; "none"."""
    try:
        from . import extraction_jobs as X
        path = os.path.join(dd, "extraction_jobs.sqlite")
        if not os.path.exists(path):
            return "none"
        js = X.JobStore(path)
        try:
            got = js.held_by(pid)
        finally:
            js.close()
        return got or "none"
    except Exception:  # noqa: BLE001
        return "unknown"


def _log_exit(key, proc, why: Optional[str] = None) -> None:
    """One `worker_exit` line for `proc` (idempotent). Caller may hold `_PLOCK`."""
    if getattr(proc, "_cg_exit_logged", False):
        return
    code = proc.poll()
    if code is None:
        return
    proc._cg_exit_logged = True
    t0 = getattr(proc, "_cg_t0", None)
    words = _exit_words(code)
    if why:
        words["why"] = why
    rss = getattr(proc, "_cg_rss_mb", None)
    fields = {"lane": key[1], "pid": proc.pid, **words,
              "age_s": -1 if t0 is None else round(time.monotonic() - t0),
              "rss_mb": -1 if rss is None else round(rss),
              "job": _job_in_hand(key[0], proc.pid)}
    _log.info("the %s worker (pid %s) ended: %s", key[1], proc.pid, words)
    try:
        from . import enginelog
        enginelog.event("worker_exit", **fields)
    except Exception:  # noqa: BLE001
        pass


def _report_exits() -> None:
    with _PLOCK:
        for key, proc in list(_PROCS.items()):
            if proc.poll() is not None:
                _log_exit(key, proc)


def _supervise(poll: float = 2.0) -> None:
    stores: Dict[str, object] = {}
    while True:
        time.sleep(poll)
        with _PLOCK:
            watched = list(_WATCH.items())
        try:
            _report_exits()
            _sample_rss()
        except Exception:  # noqa: BLE001 — diagnostics never stop supervision
            _log.debug("worker exit report failed", exc_info=True)
        _forget_recycled()
        _supervise_pass(stores, watched)


def _ensure_if_watched(dd: str, resolved, lane_name: str) -> None:
    """cg250: `ensure` for a memory the supervisor took from `_WATCH` a moment ago, only if it is
    STILL watched. `stop(data_dir)` (a delete, a rename, "restart worker") drops a memory from
    `_WATCH` under `_PLOCK`; a supervisor holding its earlier list then started a worker for it
    again, which holds the memory open (the delete is refused "in use") and re-adds it to
    `_WATCH`. The check and `ensure` run under the same (re-entrant) `_PLOCK`, so `stop()` cannot
    come between them. No lock is added; `ensure` already holds `_PLOCK` for its whole start."""
    with _PLOCK:
        if dd in _WATCH:
            ensure(resolved, lane_name)


def _supervise_pass(stores: Dict[str, object], watched: list) -> None:
    """One look at each memory in `watched` (a list the supervisor took earlier: it may be stale
    by the time a memory is reached, hence `_ensure_if_watched` for every `ensure`)."""
    from . import extraction_jobs as X
    for dd, resolved in watched:
        path = os.path.join(dd, "extraction_jobs.sqlite")
        if not os.path.isdir(dd) or not os.path.exists(path):
            continue
        try:
            js = stores.get(dd)
            if js is None:
                js = stores[dd] = X.JobStore(path)
            if not _restart_allowed(dd):
                continue
            spotter = (os.getenv("CG_SPOTTER") or "").strip().lower() in (
                "1", "on", "true", "yes")
            with _PLOCK:
                alive = {ln for (d, ln), p in _PROCS.items() if d == dd and p.poll() is None}
            if js.imports_pending() and "ingest" not in alive:
                _ensure_if_watched(dd, resolved, "ingest")
            if "extract" not in alive and js.tasks_pending():
                _ensure_if_watched(dd, resolved, "extract")
            elif "extract" not in alive and spotter and not js.paused():
                c = js.counts()
                if (c.get(X.QUEUED, 0) or js.get_control("batch_pending")
                        or js.running_rebuild() is not None
                        or (c.get(X.RUNNING, 0) and _orphaned(js))):
                    _ensure_if_watched(dd, resolved, "extract")
        except Exception:  # noqa: BLE001 — supervision never takes the engine down
            _log.debug("worker supervision of %s failed", dd, exc_info=True)


_STARTS: Dict[str, list] = {}         # data dir -> recent spawn times (monotonic)


def _drop_start(dd: str, proc) -> None:
    """Forget `proc`'s start in the back-off (caller holds `_PLOCK`)."""
    t = getattr(proc, "_cg_started", None)
    starts = _STARTS.get(dd) or []
    if t in starts:
        starts.remove(t)
    proc._cg_started = None


def _forget_recycled() -> None:
    """cg157: a worker that exited to give its memory back (`RECYCLE_EXIT`) did not die young —
    drop it, and its start from the back-off, so the supervisor replaces it at once.
    cg198: a worker that left at the memory ceiling (`CEILING_EXIT`) is replaced at once too, but
    its start STAYS in the back-off: the ceiling can be hit by work that is not marked (the model
    load, the batch's whole-memory passes, which `batch_pending` hands to the next worker) or on
    every document when the lane's ordinary footprint is near the ceiling (an 8 GB Mac), and each
    restart reloads the models. Three in five minutes and the crash back-off spaces them out."""
    with _PLOCK:
        for key, proc in list(_PROCS.items()):
            if proc.poll() not in LANE_EXITS:
                continue
            _PROCS.pop(key, None)
            if proc.poll() == RECYCLE_EXIT:
                _drop_start(key[0], proc)
            why = LANE_EXITS[proc.poll()]
            _log.info("the %s worker (pid %s) left (%s); restarting it", key[1], proc.pid, why)
            proc._cg_restart_logged = True
            try:              # cg159: the main engine.log says so too
                from . import enginelog
                if why == "recycle":
                    enginelog.event("worker_recycled", lane=key[1], pid=proc.pid)
                enginelog.event("worker_restart", lane=key[1], pid=proc.pid, why=why)
            except Exception:  # noqa: BLE001
                pass


def _restart_allowed(dd: str) -> bool:
    """Back off when workers keep dying young (a persistent error must not become a respawn loop
    every two seconds): after the 3rd start within 5 minutes, wait 10 s, then 20 s … up to 5 min."""
    now = time.monotonic()
    starts = [t for t in _STARTS.get(dd, []) if now - t < 300]
    _STARTS[dd] = starts
    if len(starts) < 3:
        return True
    delay = min(300.0, 10.0 * 2 ** (len(starts) - 3))
    return now - starts[-1] >= delay


def _orphaned(js) -> bool:
    from . import extraction_jobs as X
    return any(r["state"] == X.RUNNING and not X._owner_alive(r.get("owner"))
               for r in js.all())


def broadcast(msg: Dict) -> None:
    """Forward a state change (the model endpoint, the schedule) to every live worker."""
    with _PLOCK:
        for proc in list(_PROCS.values()):
            if proc.poll() is None:
                _send(proc, msg)


def running(data_dir: Optional[str] = None) -> Dict[str, Dict]:
    out = {}
    with _PLOCK:
        for (dd, ln), proc in _PROCS.items():
            if data_dir and dd != os.path.realpath(data_dir):
                continue
            if proc.poll() is None:
                out[ln] = {"pid": proc.pid}
    return out


def stop(data_dir: Optional[str] = None, timeout: float = 15.0) -> int:
    """Stop the workers serving `data_dir` (every worker when None). A worker finishes the
    statement it is in and exits; one that does not within `timeout` is killed — its claimed
    rows are recovered by the next worker."""
    with _PLOCK:
        victims = [(k, p) for k, p in _PROCS.items()
                   if data_dir is None or k[0] == os.path.realpath(data_dir)]
        for k, _p in victims:
            _PROCS.pop(k, None)
        if data_dir is None:
            _WATCH.clear()
        else:
            _WATCH.pop(os.path.realpath(data_dir), None)
    for _k, p in victims:
        if p.poll() is None:
            _send(p, {"type": "stop"})
            try:
                p.stdin.close()
            except Exception:  # noqa: BLE001
                pass
    deadline = time.monotonic() + timeout
    for _k, p in victims:
        why = "stopped"
        try:
            p.wait(max(0.1, deadline - time.monotonic()))
        except subprocess.TimeoutExpired:
            why = "stopped_killed_after_timeout"
            p.kill()
            try:
                p.wait(5)
            except Exception:  # noqa: BLE001
                pass
        if p.poll() is None:
            # cg197: SIGKILL is sent but the process is not gone (a worker holding tens of GB
            # swapped out takes minutes to die). It stays on the books: no new worker for this
            # lane starts until it is (`_clear_earlier`).
            with _PLOCK:
                _DYING.setdefault(_k, []).append(p)
        _log_exit(_k, p, why=why)
    return len(victims)


# ── worker side ───────────────────────────────────────────────────────────────────────────────

_WAKE = threading.Event()
_PROFILE: Optional[str] = None      # the memory this worker serves (set in main)
_STOP = threading.Event()


def _read_stdin() -> None:
    """Messages from the API process. EOF = the API process is gone: stop."""
    why = ["api_process_gone"]
    try:
        for raw in sys.stdin.buffer:
            try:
                msg = json.loads(raw.decode("utf-8"))
            except ValueError:
                continue
            t = msg.get("type")
            if t == "stop":
                why[0] = "stop_message"
                break
            if t == "llm":
                from . import llm
                ep = msg.get("endpoint")
                try:
                    if ep:
                        llm.set_endpoint(ep["url"], ep["key"], ep["model_id"],
                                         ep.get("model_sha256"))
                    else:
                        llm.clear_endpoint()
                except Exception:  # noqa: BLE001
                    _log.warning("worker: bad model endpoint message", exc_info=True)
            elif t == "schedule":
                from .conductor import schedule
                try:
                    schedule.set_state(msg.get("role"), msg.get("defer"))
                except Exception:  # noqa: BLE001
                    pass
            _WAKE.set()
    finally:
        _exit_now(why[0])


def _bye(why: str, footprint: Optional[float] = None) -> None:
    """cg165: the worker's own last line (engine-worker-<lane>.log) on every way out."""
    try:
        from . import enginelog, sysmem
        rss = sysmem.rss_mb()
        fp = footprint if footprint is not None else sysmem.footprint_mb()
        enginelog.event("worker_stop", lane=lane() or "?", why=why,
                        rss_mb=-1 if rss is None else round(rss),
                        footprint_mb=-1 if fp is None else round(fp))
    except Exception:  # noqa: BLE001
        pass


# cg165b: the ways out that are a clean hand-back, not a document taking the worker down
CLEAN_STOPS = ("stop_message", "api_process_gone", "parent_gone")
_HAND_BACK: list = []          # [job store, owner] of the extract lane, set by _run_extract


def _hand_back() -> None:
    """Give the job in hand back to the queue without counting this start (see
    `extraction_jobs.JobStore.hand_back`). Best effort: a failure leaves the row `running` under
    this dead pid, which the next worker recovers as before (counted)."""
    try:
        if _HAND_BACK:
            js, owner = _HAND_BACK
            js.hand_back(owner)
    except Exception:  # noqa: BLE001
        pass


def _exit_now(why: str = "parent_gone") -> None:
    """Leave at once. Safe at any point: every write is one SQLite transaction (a cut one rolls
    back), the job being run stays `running` under this dead pid and the next worker re-queues it,
    and the batch's pending passes are recorded after every document (`batch_pending`)."""
    _bye(why)
    _STOP.set()
    _WAKE.set()
    if why in CLEAN_STOPS:
        _hand_back()
    try:
        sys.stderr.flush()
    except Exception:  # noqa: BLE001
        pass
    os._exit(0)


def _watch_parent(poll: Optional[float] = None) -> None:
    if poll is None:
        try:
            poll = max(0.05, float(os.getenv("CG_PARENT_POLL_S") or 2.0))
        except ValueError:
            poll = 2.0
    raw = os.getenv("CG_PARENT_PID")
    try:
        parent = int(raw) if raw else 0
    except ValueError:
        parent = 0
    if parent <= 1:
        return

    def alive():
        # cg197: a parent that died is replaced by launchd (ppid 1) at once; `kill(pid, 0)` alone
        # says "alive" for a zombie or a reused pid, and the stdin pipe stays open when a forked
        # child inherited its write end.
        # cg198: "reparented to launchd" (ppid 1), not "ppid differs from CG_PARENT_PID": under
        # PyInstaller --onefile (CG_SIDECAR_ONEFILE=1) this interpreter is the child of its own
        # bootloader, so its ppid is NEVER the engine's pid (desktop/sidecar.py,
        # `_exit_when_orphaned`) and every healthy worker would leave within one poll.
        if os.getppid() == 1:
            return False
        try:
            from canongraph import osport
            osport.probe(parent)
        except ProcessLookupError:
            return False
        except OSError:
            return True
        return True

    def loop():
        while not _STOP.is_set():
            time.sleep(poll)
            if not alive():
                _exit_now()
    threading.Thread(target=loop, name="cg-worker-parent", daemon=True).start()


def _wait(seconds: float) -> None:
    _WAKE.wait(seconds)
    _WAKE.clear()


def _idle_exit() -> float:
    try:
        return max(5.0, float(os.getenv("CG_WORKER_IDLE_EXIT", "600")))
    except ValueError:
        return 600.0


def _inactive_exit() -> float:
    """cg125: how long a worker whose memory is NOT the active one lingers with nothing to do
    (`CG_WORKER_INACTIVE_EXIT`, default 30 s). The extract worker holds the ~3 GB extraction
    model; after the person switches to another memory it only ever waits for work that a switch
    away from this memory makes unlikely, and it is restarted (model load ~1-2 s, supervisor
    poll 2 s) the moment this memory queues work again."""
    try:
        return max(5.0, float(os.getenv("CG_WORKER_INACTIVE_EXIT", "30")))
    except ValueError:
        return 30.0


def _memory_is_active() -> bool:
    """Is this worker's memory the one the person is working in (the on-disk active pointer)?
    Unknown (no pointer, unreadable, no profile name) counts as active: never shorten on a guess."""
    if not _PROFILE:
        return True
    try:
        from .profile import read_active_profile
        active = read_active_profile()
    except Exception:  # noqa: BLE001
        return True
    return not active or active == _PROFILE


def _idle_limit() -> float:
    """Seconds of nothing-to-do before the lane exits: `_idle_exit()`, or the shorter
    `_inactive_exit()` once the person has switched to another memory."""
    limit = _idle_exit()
    if limit > _inactive_exit() and not _memory_is_active():
        return _inactive_exit()
    return limit


def _settle() -> float:
    """How long the extract lane waits, once its queue is empty and no file is still being read,
    before running the whole-memory passes (more documents arriving within it join the batch)."""
    try:
        return max(0.0, float(os.getenv("CG_BATCH_SETTLE", "3")))
    except ValueError:
        return 3.0


def _flush_every() -> int:
    """Documents between two re-links of the deferred mention refresh (search's graph arm and the
    graph view's mention edges lag by at most this many documents during a long backlog)."""
    try:
        return max(1, int(os.getenv("CG_LINKED_FLUSH_EVERY", "10")))
    except ValueError:
        return 10


class _StayAwake:
    """cg148: keep the Mac awake for as long as this worker has work, and not a second longer.

    `awake.hold()` runs `caffeinate -w <this process's pid>`, so it is released if the worker
    exits or is killed, however. Held across the whole busy stretch — documents, the passes
    between them, the model lane — not once per document, so a document boundary is not a gap an
    idle-sleep can fall into; released as soon as the queue is empty so an idle app lets the Mac
    sleep. It cannot override a closed lid on battery (macOS sleeps then regardless)."""

    def __init__(self) -> None:
        self._cm = None

    def set(self, busy: bool) -> None:
        from . import awake as _awake
        if busy and self._cm is None:
            cm = _awake.hold()
            cm.__enter__()
            self._cm = cm
        elif not busy and self._cm is not None:
            cm, self._cm = self._cm, None
            cm.__exit__(None, None, None)


# ── recycling (cg157) ─────────────────────────────────────────────────────────────────────────
#
# onnxruntime's arena keeps what the widest read ever took, and Python's heap rarely shrinks, so a
# lane worker that once held a lot keeps holding it (9.4 GB extract / 4.8 GB ingest seen on a
# 36 GB Mac mid-import, swap nearly full). Exiting is the one way to give it back. After a
# document, a worker above its limit that has done at least `CG_WORKER_RECYCLE_EVERY` documents
# exits with RECYCLE_EXIT; the supervisor restarts it at once (outside the crash back-off) and the
# new one resumes from the queue (claimed rows are recovered, `batch_pending` carries the batch).

RECYCLE_EXIT = 75                      # EX_TEMPFAIL: "come back", not a crash
CEILING_EXIT = 76                      # cg197: left at the memory ceiling; not a crash either
LANE_EXITS = {RECYCLE_EXIT: "recycle", CEILING_EXIT: "memory_ceiling"}


def _recycle_every() -> int:
    try:
        return max(1, int(os.getenv("CG_WORKER_RECYCLE_EVERY", "10")))
    except ValueError:
        return 10


def recycle_limit_mb(lane_name: str) -> Optional[float]:
    """Resident MB above which a lane worker recycles: `CG_WORKER_RECYCLE_MB` (0 = never), else
    the extract worker's memory budget (`spotter.memory_budget_mb`, 25% of physical memory) for
    `extract` and half of it (at least 2 GB) for `ingest`; None = unknown, never recycle."""
    raw = (os.getenv("CG_WORKER_RECYCLE_MB") or "").strip()
    if raw:
        try:
            v = float(raw)
            return v if v > 0 else None
        except ValueError:
            pass
    from . import spotter
    budget = spotter.memory_budget_mb()
    if budget is None:
        return None
    return budget if lane_name == "extract" else max(2048.0, budget / 2)


def _should_recycle(lane_name: str, done: int, rss=None) -> bool:
    """After a document: enough documents since this worker started, and above its limit."""
    if done < _recycle_every():
        return False
    limit = recycle_limit_mb(lane_name)
    if limit is None:
        return False
    if rss is None:
        # cg196: the footprint, which counts what macOS compressed or swapped out. On 3 Dec a
        # worker holding 56 GB read as 1.2 GB resident (the Mac was short of memory, so most of it
        # was swapped): by its resident size it never reached the limit and was never recycled.
        from . import sysmem
        rss = sysmem.footprint_mb()
    if rss is None or rss <= limit:
        return False
    _log.info("%s worker holds %.0f MB (limit %.0f) after %d documents: recycling",
              lane_name, rss, limit, done)
    try:                      # cg159: the worker's engine log (engine-worker-<lane>.log)
        from . import enginelog
        enginelog.event("recycle", lane=lane_name, rss_mb=round(rss), limit_mb=round(limit),
                        documents=done)
    except Exception:  # noqa: BLE001
        pass
    return True


# ── cg197: a hard ceiling, watched all the time ───────────────────────────────────────────────
#
# The recycle rule looks only BETWEEN documents. On 3 Dec one `derive` task grew to 56 GB inside a
# single call and nothing looked until it ended. Every lane worker therefore runs a small thread
# that reads the footprint every CEILING_EVERY_S seconds and, above the ceiling, leaves at once
# with CEILING_EXIT after marking what it was doing so that the next worker does not simply run
# it again (a task: failed + remembered per kind/payload; a document: its job failed; a file: its
# import row failed). The supervisor restarts the lane outside the crash back-off.

CEILING_FLOOR_MB = 12 * 1024.0         # never lower than this when derived from the recycle limit
CEILING_SHARE_MAX = 0.60               # of physical memory
MEMORY_CEILING = "memory_ceiling"
DOC_REASON = ("memory_ceiling: reading this file needed more memory than a background reader may "
              "use on this Mac, so CanonGraph stopped. The whole file is still searchable.")
FILE_REASON = ("This file needed more memory than the importer may use on this Mac, so it was "
               "not read. Try it on its own, or split it.")

_DOING: Dict[str, object] = {}         # what the main thread is doing now (set around each unit)
_DOING_LOCK = threading.Lock()
_CEILING_HIT = threading.Event()


def _doing_set(**kw) -> None:
    with _DOING_LOCK:
        _DOING.clear()
        _DOING.update(kw)


def _doing_clear() -> None:
    with _DOING_LOCK:
        _DOING.clear()


def ceiling_limit_mb(lane_name: str) -> Optional[float]:
    """The footprint (MB) above which a lane worker leaves at once, or None (off).
    `CG_WORKER_CEILING_MB` when set (0 = off); else twice the lane's recycle limit, at least
    12 GB, at most 60% of physical memory (so 18 GB / 12 GB for extract / ingest on a 36 GB Mac,
    9.6 GB for both on a 16 GB one)."""
    raw = (os.getenv("CG_WORKER_CEILING_MB") or "").strip()
    if raw:
        try:
            v = float(raw)
            return v if v > 0 else None
        except ValueError:
            pass
    try:
        rl = recycle_limit_mb(lane_name)
    except Exception:  # noqa: BLE001
        rl = None
    limit = max(CEILING_FLOOR_MB, 2 * rl if rl else 0.0)
    try:
        from . import sysmem
        phys = sysmem.system().get("physical")
        if phys:
            limit = min(limit, CEILING_SHARE_MAX * phys / sysmem.MB)
    except Exception:  # noqa: BLE001
        pass
    return limit


def _mark_what_hit_the_ceiling(snap: Dict) -> None:
    """Fail the row the worker was on (see the section comment). Runs in a helper thread with a
    deadline: the worker leaves whether or not this finishes."""
    from . import extraction_jobs as X
    what = snap.get("what")
    if not what:
        return
    own = snap.get("js")
    js = own
    path = getattr(own, "path", None)
    if path:                              # a connection of its own: the main thread may hold the lock
        js = X.JobStore(path)
    try:
        if what == "task":
            js.finish_task(snap["task_id"], "failed", MEMORY_CEILING)
            js.ceiling_note(snap["kind"], snap.get("payload"), snap.get("sig"), X.build_id(snap["kind"], snap.get("payload")))
        elif what == "document":
            js.finish(snap["doc_id"], snap.get("version"), X.FAILED, reason=DOC_REASON)
        elif what == "import":
            from . import import_failures as F
            js.finish_import(snap["import_id"], "failed", reason=FILE_REASON,
                             result={"reason_code": MEMORY_CEILING}, failure=F.PERMANENT)
    finally:
        if js is not own:
            try:
                js.close()
            except Exception:  # noqa: BLE001
                pass


def _ceiling_exit(lane_name: str, footprint: float, limit: float, mark_wait: float = 4.0) -> None:
    """Log, mark, leave. Never returns."""
    if _CEILING_HIT.is_set():
        return
    _CEILING_HIT.set()
    with _DOING_LOCK:
        snap = dict(_DOING)
    kind = snap.get("kind") if snap.get("what") == "task" else "none"
    payload = snap.get("payload") if isinstance(snap.get("payload"), dict) else {}
    try:
        from . import enginelog
        enginelog.event("memory_ceiling", lane=lane_name, footprint_mb=round(footprint),
                        limit_mb=round(limit), task=kind or "none",
                        name=payload.get("name") or "none")
    except Exception:  # noqa: BLE001
        pass
    _log.error("%s worker holds %.0f MB, above its ceiling of %.0f MB: leaving", lane_name,
               footprint, limit)
    t = threading.Thread(target=lambda: _mark_what_hit_the_ceiling(snap), daemon=True,
                         name="cg-worker-ceiling-mark")
    t.start()
    t.join(mark_wait)
    _bye(MEMORY_CEILING, footprint=footprint)
    _STOP.set()
    _WAKE.set()
    try:
        sys.stderr.flush()
    except Exception:  # noqa: BLE001
        pass
    os._exit(CEILING_EXIT)


def _watch_ceiling(lane_name: str, every: Optional[float] = None) -> Optional[threading.Thread]:
    """Start the ceiling thread for this lane (None when the ceiling is off)."""
    limit = ceiling_limit_mb(lane_name)
    if limit is None:
        return None
    if every is None:
        try:
            every = max(0.05, float(os.getenv("CG_WORKER_CEILING_EVERY_S") or 5.0))
        except ValueError:
            every = 5.0

    def loop():
        from . import sysmem
        while not _STOP.wait(every):
            try:
                fp = sysmem.footprint_mb()
            except Exception:  # noqa: BLE001 — a reading that fails is not a reason to stop
                fp = None
            if fp is not None and fp > limit:
                _ceiling_exit(lane_name, fp, limit)
    t = threading.Thread(target=loop, name="cg-worker-ceiling", daemon=True)
    t.start()
    return t


# cg157: "vacuum" (the health panel's Compact) too — a VACUUM holds every write while it rewrites
# the database; the journal itself is emptied at once by the fix and by the timed checkpoint
HEAVY_TASKS = ("table_backfill", "derive", "vacuum")


def _heavy_deferral():
    """cg152: (kinds, longest wait). The whole-project passes wait for the extraction queue to
    drain, but never longer than CG_HEAVY_TASK_MAX_WAIT seconds (30 min)."""
    try:
        wait = max(0.0, float(os.getenv("CG_HEAVY_TASK_MAX_WAIT", "1800")))
    except ValueError:
        wait = 1800.0
    return HEAVY_TASKS, wait


def _defer_heavy(js, batch) -> bool:
    """Documents are waiting (queued, being read) or a batch's own passes are still to run: the
    long whole-project tasks yield to them. Paused: nothing is extracting, so they may run."""
    try:
        if js.paused():
            return False
        return bool(batch) or js.next_queued() is not None or js.imports_pending() > 0
    except Exception:  # noqa: BLE001
        return False


def run_extract(S) -> Optional[str]:
    """The extract lane: documents one at a time; the whole-memory passes when the batch drains.
    Returns "recycle" when it stopped to give its memory back (cg157)."""
    stay = _StayAwake()
    try:
        return _run_extract(S, stay)
    finally:
        stay.set(False)


def _run_extract(S, stay: "_StayAwake") -> Optional[str]:
    from . import extraction_jobs as X
    js = S._job_store()
    js.recover()
    js.recover_imports()
    owner = X.owner_id()
    _HAND_BACK[:] = [js, owner]
    # documents extracted since the last whole-memory pass — including those of a worker that
    # stopped before its batch drained
    batch: list = list(js.get_control("batch_pending", []) or [])
    # the deferred linked-mention refresh (canongraph/project.py) survives this process too
    from . import project as _project
    _project.PENDING_SINK = lambda p: js.set_control("linked_pending", p)
    held = js.get_control("linked_pending", None) or {}
    if held.get("docs") or held.get("entities"):
        _project.add_pending_linked(S._store(), held.get("docs"), held.get("entities"))
    since_flush = 0
    done = 0
    idle_since = time.monotonic()
    drained_at: Optional[float] = None
    while not _STOP.is_set():
        task = js.claim_task(owner, *(_heavy_deferral() if _defer_heavy(js, batch) else ((), None)))
        if task is not None:
            stay.set(True)
            _run_task(S, js, task)
            idle_since = time.monotonic()
            continue
        if not batch and _project.pending_linked(S._store())["entities"] + \
                _project.pending_linked(S._store())["docs"]:
            # the whole-memory passes and tasks project too: nothing is left deferred once the
            # lane has nothing else to do
            S._flush_linked()
            since_flush = 0
            continue
        row = None if js.paused() else js.next_queued()
        # awake while there is work: a document, a batch awaiting its passes, files still being
        # read, or the model lane still draining; not while paused or idle
        stay.set(row is not None or (bool(batch) and not js.paused()) or
                 (not js.paused() and js.imports_pending() > 0) or X._CQ.unfinished_tasks > 0)
        if row is not None:
            drained_at = None
            if js.claim(row["doc_id"], row.get("version_id"), owner):
                _doing_set(what="document", js=js, doc_id=row["doc_id"],
                           version=row.get("version_id"))
                try:
                    S._run_spotter_for_job(js, row["doc_id"], row.get("version_id"),
                                           conductor=True, batched=True)
                finally:
                    _doing_clear()
                batch.append(row["doc_id"])
                js.set_control("batch_pending", sorted(set(batch)))
                since_flush += 1
                if since_flush >= _flush_every():
                    S._flush_linked()
                    since_flush = 0
                done += 1
                _checkpoint(S)
                # the local model's lane holds queued passes in this process only: never recycle
                # with any waiting
                if X._CQ.unfinished_tasks == 0 and _should_recycle("extract", done):
                    S._flush_linked()
                    return "recycle"
            idle_since = time.monotonic()
            continue
        # Nothing to extract right now (drained, or paused).
        if batch or js.running_rebuild() is not None:
            if js.imports_pending() or js.paused():
                drained_at = None           # more documents are on their way: same batch
            elif drained_at is None:
                drained_at = time.monotonic()
            elif time.monotonic() - drained_at >= _settle():
                S._flush_linked()
                since_flush = 0
                S._after_extraction_batch(batch)
                batch = []
                js.set_control("batch_pending", [])
                drained_at = None
                idle_since = time.monotonic()
                continue
            _wait(0.5)
            continue
        if time.monotonic() - idle_since > _idle_limit() and X._CQ.unfinished_tasks == 0:
            return                      # idle, and the local model's lane has drained too
        _wait(1.0)
    # Stopping with a batch whose passes never ran: `batch_pending` (written after every
    # document) hands it to the next worker, which runs them when its queue drains.
    return None


def _checkpoint(S) -> None:
    """cg157: a document boundary is a safe point to keep the database's journal short."""
    try:
        st = S._store()
        if hasattr(st, "maybe_checkpoint"):
            st.maybe_checkpoint()
    except Exception:  # noqa: BLE001 — housekeeping never stops the lane
        _log.debug("checkpoint at a document boundary failed", exc_info=True)


def _task_signature(S):
    try:
        st = S._store()
        return list(st.log_signature()) if hasattr(st, "log_signature") else None
    except Exception:  # noqa: BLE001
        return None


def _run_task(S, js, task: Dict) -> None:
    _doing_set(what="task", js=js, task_id=task["task_id"], kind=task["kind"],
               payload=task.get("payload") or {}, sig=_task_signature(S))
    try:
        _run_task_body(S, js, task)
    finally:
        _doing_clear()


def _run_task_body(S, js, task: Dict) -> None:
    try:
        if task["kind"] == "subject_refresh":
            S._subject_refresh((task.get("payload") or {}).get("pending"))
        elif task["kind"] == "names_pass":
            # cg80: "Find duplicates" filed questions; the self-resolve pass answers what the
            # evidence settles (canongraph/selfresolve.py)
            S._names_pass_safe()
        elif task["kind"] == "projection_apply":
            # cg77: the projection's catch-up after a person's action (alias, undo, redact...)
            # recorded its events and answered; the rebuild runs here, never on a request
            from . import deferred as _deferred
            _deferred.apply(S)
        elif task["kind"] == "relink":
            # cg31: the API process's deferred linked re-linking (project.HANDOFF)
            from . import project as _project
            pl = task.get("payload") or {}
            _project.add_pending_linked(S._store(), pl.get("docs"), pl.get("entities"))
            S._flush_linked()
        elif task["kind"] == "compact_provenance":
            # cg33: a pre-cg33 memory's per-cell table provenance -> the compact form, then VACUUM
            from .tabular import compact
            compact.run(S._store(), progress=lambda r: js.set_control(compact.TASK, r))
        elif task["kind"] == "table_backfill":
            # Graph 2.0 L1: records / typed links / cell-cited figures for tables stored before B3
            from .tabular import backfill
            js.set_control(backfill.TASK, {"state": "running"})
            js.set_control(backfill.TASK, backfill.run(
                S, progress=lambda r: js.set_control(backfill.TASK, r)))
        elif task["kind"] == "graph2_migration":
            # Graph 2.0 E2: back up, switch to the diligence topology, queue the table backfill
            # (or take all of that back) — here in the worker, never on a request
            from . import graph2
            graph2.run_task(S, js, task)
        elif task["kind"] == "vacuum":
            # cg35: the health panel's "Compact database" — checkpoint, VACUUM, checkpoint, here
            # in the worker, never on a request
            from . import health
            js.set_control("vacuum", {"state": "running"})
            js.set_control("vacuum", {"state": "done", **health._vacuum(S._store())})
        elif task["kind"] == "derive":
            from . import derived
            derived.build(S, (task.get("payload") or {}).get("name"))
        else:
            raise ValueError(f"unknown task {task['kind']!r}")
        js.finish_task(task["task_id"], "done")
        js.ceiling_clear(task["kind"], task.get("payload"))
    except Exception as exc:  # noqa: BLE001 — a task never takes the worker down
        _log.warning("worker task %s failed", task.get("kind"), exc_info=True)
        js.finish_task(task["task_id"], "failed", f"{type(exc).__name__}: {exc}")


def run_ingest(S) -> Optional[str]:
    """The ingest lane: queued files, oldest first, through the unchanged `ingest_file`.
    Returns "recycle" when it stopped to give its memory back (cg157)."""
    from . import extraction_jobs as X
    js = S._job_store()
    js.recover_imports()
    owner = X.owner_id()
    done = 0
    idle_since = time.monotonic()
    while not _STOP.is_set():
        item = js.claim_import(owner)
        if item is None:
            if js.requeue_due():          # cg33: transient failures past their back-off
                continue
            if time.monotonic() - idle_since > _idle_limit():
                return
            _wait(1.0)
            continue
        _doing_set(what="import", js=js, import_id=item.get("import_id"))
        try:
            S._run_import_item(js, item)
        finally:
            _doing_clear()
        done += 1
        _checkpoint(S)
        if _should_recycle("ingest", done):
            return "recycle"
        idle_since = time.monotonic()
    return None


def going_cheap(data_dir: str, prefix: Optional[str] = None, memory: bool = True) -> bool:
    """cg290: the going-away question as a write asks it. This process's in-memory mark, then ONE
    `listdir` of the mark folder; only a name that carries this project's digest makes it read the
    marks (and run the liveness checks of `going_on_disk`). `prefix` is the project's digest, taken
    once by the caller."""
    k = os.path.realpath(data_dir)
    if memory and k in _GOING:
        return True
    try:
        names = os.listdir(_mark_dir())
    except OSError:
        return False
    pre = prefix or _mark_prefix(k)
    if not any(n.startswith(pre) and n.endswith(".json") for n in names):
        return False
    return going_on_disk(k)


def _leave_now(lane_name: str) -> None:
    _log.warning("the %s worker leaves: its project is being deleted, renamed or archived",
                 lane_name)
    _bye("going_away")
    # cg296: a clean hand-back, like a stop message. Without it the job being run stayed `running`
    # under this pid and the next worker re-queued it COUNTED (`starts`): every delete, rename or
    # archive that came while a document was read pushed it one step towards "read in part" (a
    # refused one too). This one UPDATE runs while this process still holds `engine.lock`, so the
    # action has not changed the folder yet (its in-use probe sees the lock).
    _hand_back()
    try:
        sys.stderr.flush()
    except Exception:  # noqa: BLE001
        pass
    os._exit(0)


def arm_write_gate(S, lane_name: str) -> None:
    """cg290: from here on every write transaction this worker starts, and every reopen of the
    store, checks the going-away mark first (`canongraph/writegate.py`)."""
    from . import writegate
    try:
        dd = getattr(S._resolved(), "data_dir", None)
    except Exception:  # noqa: BLE001
        dd = None
    if not dd:
        return
    k = os.path.realpath(dd)
    pre = _mark_prefix(k)
    writegate.arm(lambda: going_cheap(k, pre, memory=False), lambda: _leave_now(lane_name),
                  in_memory=lambda: k in _GOING)


def _leave_if_going(S, lane_name: str) -> None:
    """cg277: a worker whose project is being deleted, renamed or archived by another process
    leaves at once and quietly (exit 0: nothing failed). Called before the store opens and again
    after it: the open takes the shared `engine.lock`, and the action writes its mark BEFORE it
    probes that lock, so a worker that got the lock after the probe sees the mark here."""
    try:
        dd = getattr(S._resolved(), "data_dir", None)
    except Exception:  # noqa: BLE001
        return
    if dd and going_on_disk(dd):
        _log.warning("the %s worker leaves: its project is being deleted, renamed or archived",
                     lane_name)
        _bye("going_away")
        try:
            sys.stderr.flush()
        except Exception:  # noqa: BLE001
            pass
        os._exit(0)


def main(args=None) -> int:
    try:
        return _main(args)
    finally:
        # cg290: a process leaves through `os._exit`; a test that runs this entry point inside its own
        # process gets here by an exception, and must not be left with the write gate armed
        from . import writegate
        writegate.disarm()


def _main(args=None) -> int:
    ap = argparse.ArgumentParser(prog="canongraph-worker")
    ap.add_argument("--lane", choices=LANES, required=True)
    ap.add_argument("--profile", required=True)
    ns = ap.parse_args(args)
    global _PROFILE
    _PROFILE = ns.profile
    os.environ["CG_WORKER_LANE"] = ns.lane
    os.environ["CG_EXTRACTION_MODE"] = "worker"
    # cg147: the workers do the heavy reading and extracting; the process that answers the app
    # must win the CPU when both want it, or a create / switch / setting waits behind an import.
    try:
        os.nice(max(0, int(os.getenv("CG_WORKER_NICE", "8"))))
    except (OSError, ValueError, AttributeError):
        pass
    # a worker never gives up on a write because the engine or the other lane is mid-write
    try:
        busy = int(os.getenv("CG_SQLITE_BUSY_MS") or 0)
    except ValueError:
        busy = 0
    os.environ["CG_SQLITE_BUSY_MS"] = str(max(busy, 120000))
    logging.basicConfig(level=logging.INFO, stream=sys.stderr,
                        format=f"[worker:{ns.lane}] %(levelname)s %(message)s")
    try:
        from . import enginelog
        enginelog.init(f"worker-{ns.lane}")
    except Exception:  # noqa: BLE001
        pass
    threading.Thread(target=_read_stdin, name="cg-worker-stdin", daemon=True).start()
    _watch_parent()
    _watch_ceiling(ns.lane)
    from . import server as S
    try:
        S._seed_process_target(ns.profile)
        _leave_if_going(S, ns.lane)           # cg277: before opening anything
        arm_write_gate(S, ns.lane)            # cg290: and before every write and every reopen after it
        S._store()                  # open the memory (projection catch-up, job recovery)
        _leave_if_going(S, ns.lane)           # cg277: and again with `engine.lock` held (see above)
    except Exception as e:  # noqa: BLE001 - the project is gone (removed, or a throwaway one):
        # leave quietly and without interpreter finalization, like the normal exit below
        _log.warning("the %s worker cannot open project %r: %s", ns.lane, ns.profile, e)
        try:
            sys.stderr.flush()
        except Exception:  # noqa: BLE001
            pass
        os._exit(1)
    try:                                 # cg197: one worker per lane per project
        dd = getattr(S._resolved(), "data_dir", None)
    except Exception:  # noqa: BLE001
        dd = None
    if dd and not take_lane_lock(dd, ns.lane):
        _log.warning("another %s worker holds this memory's lane; leaving", ns.lane)
        _bye("duplicate_worker")
        try:
            sys.stderr.flush()
        except Exception:  # noqa: BLE001
            pass
        os._exit(0)
    code = 0
    try:
        if ns.lane == "extract":
            got = run_extract(S)
        else:
            got = run_ingest(S)
        if got == "recycle":
            code = RECYCLE_EXIT
        _bye("recycle" if code == RECYCLE_EXIT else "idle")
    except Exception as e:  # noqa: BLE001
        _log.exception("the %s worker stopped on an error", ns.lane)
        _bye("error_" + type(e).__name__)
        code = 1
    # Leave without interpreter finalization: the daemon thread reading stdin holds its buffer
    # lock, and a normal exit aborted with "Fatal Python error: _enter_buffered_busy" (seen after
    # an idle exit). Nothing is buffered here that needs it — every write is already committed.
    try:
        sys.stderr.flush()
    except Exception:  # noqa: BLE001
        pass
    os._exit(code)


if __name__ == "__main__":
    import multiprocessing
    multiprocessing.freeze_support()
    sys.exit(main())
