"""Extraction off the request path: a durable per-memory job table and one background worker.

WHY. The bundled model ran INSIDE the ingest request (audit finding #9): a document returned only
after every chunk had been through GLiNER2 — 35 s just to load the model, minutes for a data room —
and each finding took the write lock and a full projection (220 findings = 220 projections). The
fast path (parse → chunk → index → cite) needs no model and finishes in seconds; the handoff's rule
is that it must never wait on one, because a hung model would then be a dead app.

So ingest now RECORDS a job and returns `extraction: {status: "queued"}`; a single daemon worker per
engine process runs the spotter and appends its proposals in batches (server._spotter_pass →
_propose_batch: one projection per batch, not per finding).

═══ WHERE THE JOB STATE LIVES, AND WHY NOT IN THE EVENT LOG ═══

`extraction_jobs.sqlite`, beside `embed_cache.sqlite` in the memory's data directory. Considered
and rejected: `extraction_requested`/`extraction_completed` events in the log.

  * The log records facts about the WORLD and decisions about them; "this machine's worker picked
    up doc X at 10:02" is neither. The model's DECISIONS already reach the log as proposals — which
    is the invariant that matters ("the model decides → the decision becomes an event → replay
    never re-runs a model"). Queue bookkeeping in the log would be replayed and synced forever.
  * Team sync replicates log segments: a peer importing "requested" would wait on an extraction
    that only the other machine can perform; importing "completed" would claim work it never did.
  * A rebuild re-derives every projection from the log; a queue must NOT be re-derived — a rebuild
    that requeued every document ever ingested would re-run the model over the whole memory.

It is machine-local operational state, exactly like the embed cache, and a lost file costs only
this: documents whose extraction was in flight are not re-queued (they stay searchable; extraction
can be requested again). Nothing in the graph depends on it.

═══ SURVIVING A RESTART, AND TWO PROCESSES ON ONE MEMORY ═══

Rows are `queued → running → done | failed | skipped`, keyed by doc_id and the document VERSION they
were requested for (a re-ingest of changed text supersedes an in-flight job instead of racing it).
A worker CLAIMS a row with one conditional UPDATE (`… WHERE state='queued'`), so two engine
processes on one memory (the app's sidecar and an agent's stdio server) cannot both run a document.
On open, `recover()` re-queues `running` rows whose owning process is gone and hands back every
queued row for this process to run — so a crash or a quit mid-extraction resumes on next start.
"""
from __future__ import annotations

import json
import logging
import os
import queue
import socket
import sqlite3
import threading
import time
from . import writegate as _writegate
from datetime import datetime, timezone
from typing import Any, Callable, Dict, List, Optional

_log = logging.getLogger("canongraph")

QUEUED, RUNNING, DONE, FAILED, SKIPPED = "queued", "running", "done", "failed", "skipped"
STATES = (QUEUED, RUNNING, DONE, FAILED, SKIPPED)


CEILING_MAX_TRIES = 3


def build_id(kind: Optional[str] = None, payload: Optional[Dict] = None) -> str:
    """cg197: the marker a ceiling record is compared with, so that an UPDATED app tries again.
    The package version, plus the conflicts index's `INDEX_VERSION` for that derived view (the
    version the pair miner changes with)."""
    try:
        from importlib.metadata import version
        out = version("canongraph")
    except Exception:  # noqa: BLE001
        out = "0"
    if kind == "derive" and (payload or {}).get("name") == "conflicts_index":
        try:
            from .conflicts import service
            out += "/" + str(service.INDEX_VERSION)
        except Exception:  # noqa: BLE001
            pass
    return out


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def log_id(doc_id: Optional[str]) -> str:
    """cg165: a job's id as the engine log may show it. A doc id is often the file's name, which
    the log never carries, so it is shown as `j` + the first 12 hex of its sha256 (match it with
    `log_id(doc_id)`)."""
    import hashlib
    return "j" + hashlib.sha256((doc_id or "").encode("utf-8")).hexdigest()[:12]


def owner_id() -> str:
    return f"{socket.gethostname()}:{os.getpid()}"


def _owner_alive(owner: Optional[str]) -> bool:
    """Is the process that claimed a row still running? Only answerable for THIS host; a row
    claimed on another host (a shared data dir) is left alone — never stolen on a guess."""
    if not owner or ":" not in owner:
        return False
    host, _, pid = owner.rpartition(":")
    if host != socket.gethostname():
        return True
    try:
        from canongraph import osport
        osport.probe(int(pid))
    except (ValueError, ProcessLookupError):
        return False
    except PermissionError:
        return True
    return True


# cg148 — ORDER OF THE QUEUE. MEASURED on a real 503-file import: two documents (1,313 chunks; 118
# chunks) held up ~360 small ones for hours, because the queue ran oldest request first and a
# batch is requested in folder order. Rule: smaller estimated work first (`work_est`, chunks; an
# unknown size counts as `_UNKNOWN_CHUNKS`), minus an age credit of `_AGE_CHUNKS_PER_MIN` chunks
# per minute waited — so a giant job overtakes newcomers after waiting (1,313 chunks ~ 7 h) — and
# jobs of one batch, which wait the same time, still run smallest first. Priority classes
# (extract_priority.py) keep their meaning: the class band decides first when the switch is on,
# and a priority at or above `ASKED_BAND` (a document somebody asked for) beats every class,
# switch or not. All deterministic; ties fall to recency (cg31), request time, doc id.
_UNKNOWN_CHUNKS = 40


def _age_rate() -> float:
    try:
        return max(0.0, float(os.getenv("CG_EXTRACT_AGE_CHUNKS_PER_MIN", "3")))
    except ValueError:
        return 3.0


def _ts(value) -> float:
    try:
        return datetime.fromisoformat(str(value)).timestamp()
    except (TypeError, ValueError):
        return 0.0


def queue_key_fn(now: float) -> Callable[[Dict], tuple]:
    from . import extract_priority as _xp
    on, rate = _xp.enabled(), _age_rate()

    def key(r: Dict) -> tuple:
        prio = int(r.get("priority") or 0)
        band = prio // _xp.CLASS_STEP
        if band < _xp.ASKED_BAND and not on:
            band = 0
        work = int(r.get("work_est") or 0) or _UNKNOWN_CHUNKS
        req = _ts(r.get("requested_at"))
        score = work - rate * max(0.0, now - req) / 60.0
        return (-band, score, -prio, req, r.get("doc_id") or "")
    return key


class JobStore:
    """The per-memory job table. Thread-safe; every write is one short transaction."""

    def __init__(self, path: Optional[str]):
        self.path = path
        self.sig_provider: Optional[Callable[[], object]] = None   # cg197: the project's log signature
        self._lock = threading.RLock()
        # cg166: read-only methods use a per-thread READ connection (WAL), never the writer's
        # connection under `_lock`, so a light read (a task check, the counts) never queues behind
        # a long one or behind a write waiting on another process. Off for an in-memory table.
        self._readers = threading.local()
        self._read_conns: List[sqlite3.Connection] = []
        self._read_locks: Dict[int, threading.Lock] = {}     # id(connection) -> its own lock
        self._read_threads: List[threading.Thread] = []   # the thread each one belongs to
        self._readers_lock = threading.Lock()
        self._closed = False
        self._conn = sqlite3.connect(path or ":memory:", check_same_thread=False, timeout=30,
                                     isolation_level=None)
        self._conn.row_factory = sqlite3.Row
        if path:
            self._conn.execute("PRAGMA journal_mode=WAL")
        from .backends.sqlite_log_store import busy_timeout_ms
        self._conn.execute(f"PRAGMA busy_timeout={max(30000, busy_timeout_ms())}")
        self._conn.execute(
            "CREATE TABLE IF NOT EXISTS extraction_job ("
            " doc_id TEXT PRIMARY KEY, version_id TEXT, state TEXT NOT NULL,"
            " requested_at TEXT, started_at TEXT, finished_at TEXT, owner TEXT,"
            " attempts INTEGER NOT NULL DEFAULT 0, reason TEXT, report TEXT)")
        # Phase 5b: the local model's per-document pass (relation + property filling, advisory
        # adjudication) runs AFTER the spotter inside the same job, and reports here. Separate
        # columns, not folded into `report`/`state`: a document whose spotter pass succeeded and
        # whose model pass failed (llama-server died) is `done` for extraction — its proposals are
        # filed — and `failed` for the conductor, and the two must not overwrite each other.
        # CG 2.4: a "Rebuild graph" run (canongraph/regraph.py) — which documents it re-queued and
        # from which log position, so its reconcile step can run once they are all read.
        self._conn.execute(
            "CREATE TABLE IF NOT EXISTS graph_rebuild (rebuild_id INTEGER PRIMARY KEY "
            "AUTOINCREMENT, started_event_id INTEGER NOT NULL, started_at TEXT, doc_ids TEXT, "
            "state TEXT NOT NULL, finished_at TEXT, report TEXT)")
        cols = {r[1] for r in self._conn.execute("PRAGMA table_info(extraction_job)")}
        for col in ("conductor_state", "conductor_reason", "conductor_report"):
            if col not in cols:
                self._conn.execute(f"ALTER TABLE extraction_job ADD COLUMN {col} TEXT")
        # cg31: which queued document runs next (canongraph/extract_priority.py) and why. Additive
        # columns: an older engine ignores them and keeps its oldest-first order.
        if "priority" not in cols:
            self._conn.execute("ALTER TABLE extraction_job ADD COLUMN priority INTEGER "
                               "NOT NULL DEFAULT 0")
        if "priority_meta" not in cols:
            self._conn.execute("ALTER TABLE extraction_job ADD COLUMN priority_meta TEXT")
        # cg148: how much work the document is (chunks; 0 = unknown) — small documents run first
        if "work_est" not in cols:
            self._conn.execute("ALTER TABLE extraction_job ADD COLUMN work_est INTEGER "
                               "NOT NULL DEFAULT 0")
        # cg165: how often this version's job was STARTED (claimed). Unlike `attempts`, it survives
        # a re-queue of the same unfinished version (1 Dec: a job started twice read `attempts` 1),
        # so a document that keeps taking the worker down is read more carefully each time and
        # finally closed instead of looping (server._read_plan).
        if "starts" not in cols:
            try:
                self._conn.execute("ALTER TABLE extraction_job ADD COLUMN starts INTEGER "
                                   "NOT NULL DEFAULT 0")
            except sqlite3.OperationalError as e:       # another process added it first
                if "duplicate column" not in str(e).lower():
                    raise
        # cg29: owner-facing controls (pause/resume background extraction), work the API process
        # hands the background worker process (a subject refresh after a confirmation), and the
        # durable IMPORT QUEUE — every file the app drops, with its own state and real reason.
        # Machine-local operational state, like the job rows above (see the module docstring).
        self._conn.execute("CREATE TABLE IF NOT EXISTS control (key TEXT PRIMARY KEY, "
                           "value TEXT, updated_at TEXT)")
        self._conn.execute(
            "CREATE TABLE IF NOT EXISTS task (task_id INTEGER PRIMARY KEY AUTOINCREMENT, "
            "kind TEXT NOT NULL, payload TEXT, state TEXT NOT NULL, created_at TEXT, "
            "started_at TEXT, finished_at TEXT, owner TEXT, reason TEXT)")
        self._conn.execute(
            "CREATE TABLE IF NOT EXISTS import_item (import_id INTEGER PRIMARY KEY AUTOINCREMENT,"
            " path TEXT NOT NULL, name TEXT, state TEXT NOT NULL, doc_id TEXT, reason TEXT,"
            " requested_at TEXT, started_at TEXT, finished_at TEXT, owner TEXT,"
            " attempts INTEGER NOT NULL DEFAULT 0, result TEXT)")
        self._conn.execute("CREATE INDEX IF NOT EXISTS import_item_state ON import_item(state)")
        icols = {r[1] for r in self._conn.execute("PRAGMA table_info(import_item)")}
        if "req_doc_id" not in icols:
            # the doc_id a caller asked for (`ingest_file(path, doc_id=…)`), when it named one
            self._conn.execute("ALTER TABLE import_item ADD COLUMN req_doc_id TEXT")
        # cg33: the file's fingerprint when it was last read (size, mtime_ns, sha256 when cheap),
        # and, for a failure, whether trying again can help (canongraph/import_failures.py).
        for col, decl in (("size", "INTEGER"), ("mtime_ns", "INTEGER"), ("sha256", "TEXT"),
                          ("failure", "TEXT"), ("fail_count", "INTEGER NOT NULL DEFAULT 0"),
                          ("next_attempt_at", "REAL"),
                          # cg194: how far a container (a zip) has got while it is being read
                          ("inside_done", "INTEGER"), ("inside_total", "INTEGER"),
                          ("inside_not_added", "INTEGER"),
                          # cg200: of those done, how many were ADDED (not already there)
                          ("inside_added", "INTEGER"),
                          # cg259: the zip inside the zip being read now, as JSON {name, done, total}
                          ("inside_inner", "TEXT")):
            if col not in icols:
                try:
                    self._conn.execute(f"ALTER TABLE import_item ADD COLUMN {col} {decl}")
                except sqlite3.OperationalError as e:       # another process added it first
                    if "duplicate column" not in str(e).lower():
                        raise
        self._conn.execute("CREATE INDEX IF NOT EXISTS import_item_path ON import_item(path)")
        self.collapsed = self._collapse_duplicate_imports()

    def close(self) -> None:
        with self._lock:
            self._closed = True
            try:
                self._conn.close()
            except Exception:
                pass
        with self._readers_lock:
            conns, self._read_conns, self._read_threads = self._read_conns, [], []
        for c in conns:
            # A read connection is closed ONLY while no thread is inside it: closing a sqlite
            # connection that another thread is executing on crashes the process (a segfault in
            # the full suite, 1 Dec 2026). Its user holds the connection's own lock for the fetch.
            lk = self._read_locks.pop(id(c), None)
            try:
                if lk is not None:
                    with lk:
                        c.close()
                else:
                    c.close()
            except Exception:
                pass

    def reads_off_lock(self) -> bool:
        """cg166: True when a read from this thread does not take `_lock` (a file-backed table,
        and the thread is not inside a write of its own)."""
        return bool(self.path) and not self._closed and not self._lock._is_owned()

    def _read_conn(self) -> Optional[sqlite3.Connection]:
        if not self.reads_off_lock():
            return None
        c = getattr(self._readers, "c", None)
        if c is None:
            try:
                c = sqlite3.connect(self.path, check_same_thread=False, timeout=30,
                                    isolation_level=None)
                c.row_factory = sqlite3.Row
                from .backends.sqlite_log_store import busy_timeout_ms
                c.execute(f"PRAGMA busy_timeout={max(30000, busy_timeout_ms())}")
                c.execute("PRAGMA query_only=ON")
            except sqlite3.Error:
                return None
            dead: List[sqlite3.Connection] = []
            with self._readers_lock:
                if self._closed:
                    c.close()
                    return None
                # cg166b: a finished thread's connection is closed here (threads come and go: the
                # start-up queue, last-good refreshers, the briefing's list re-read), never kept
                # for the life of the project
                keep = []
                for th, rc in zip(self._read_threads, self._read_conns):
                    (keep if th.is_alive() else dead).append((th, rc) if th.is_alive() else rc)
                self._read_threads = [th for th, _rc in keep] + [threading.current_thread()]
                self._read_conns = [rc for _th, rc in keep] + [c]
                self._read_locks[id(c)] = lk = threading.Lock()
                for rc in dead:
                    self._read_locks.pop(id(rc), None)
            for rc in dead:                  # its thread has ended: nobody is inside it
                try:
                    rc.close()
                except Exception:  # noqa: BLE001
                    pass
            self._readers.c = c
            self._readers.lk = lk
        return c

    def _rows(self, sql: str, args=()) -> List[sqlite3.Row]:
        """cg166: a read. On this thread's read connection when there is one (no `_lock`: rows
        are fetched, then the caller decodes them with no lock held), else on the shared
        connection under `_lock` for the fetch only. Writes committed by any connection are
        visible (autocommit), so a writer reads its own write."""
        c = self._read_conn()
        if c is not None:
            lk = getattr(self._readers, "lk", None)
            try:
                if lk is None:
                    return c.execute(sql, args).fetchall()
                with lk:                          # `close` waits for this fetch (see `close`)
                    return c.execute(sql, args).fetchall()
            except sqlite3.ProgrammingError:      # closed before us: fall back to the shared one
                if self._closed:
                    raise
                self._readers.c = None
                self._readers.lk = None
        with self._lock:
            return self._conn.execute(sql, args).fetchall()

    def _row(self, sql: str, args=()) -> Optional[sqlite3.Row]:
        rows = self._rows(sql, args)
        return rows[0] if rows else None

    def _exec(self, sql: str, args=()) -> int:
        _writegate.check()               # cg290
        with self._lock:
            cur = self._conn.execute(sql, args)
            return cur.rowcount

    def enqueue(self, doc_id: str, version_id: Optional[str], priority: int = 0,
                priority_meta: Optional[Dict] = None, work_est: int = 0) -> None:
        """(Re)queue `doc_id` at `version_id`. A row for an older version — even one running — is
        superseded: the running worker's `finish` will no longer match and is discarded.
        `priority` (cg31, canongraph/extract_priority.py): higher runs first."""
        self._exec(
            "INSERT INTO extraction_job (doc_id, version_id, state, requested_at, attempts, "
            "priority, priority_meta, work_est) "
            "VALUES (?,?,?,?,0,?,?,?) ON CONFLICT(doc_id) DO UPDATE SET version_id=excluded.version_id, "
            "state=excluded.state, requested_at=excluded.requested_at, started_at=NULL, "
            "finished_at=NULL, owner=NULL, attempts=0, reason=NULL, report=NULL, "
            "conductor_state=NULL, conductor_reason=NULL, conductor_report=NULL, "
            "priority=excluded.priority, priority_meta=excluded.priority_meta, "
            "work_est=excluded.work_est, "
            "starts=CASE WHEN extraction_job.state IN ('queued','running') AND "
            "extraction_job.version_id IS excluded.version_id THEN extraction_job.starts ELSE 0 END",
            (doc_id, version_id, QUEUED, _now(), int(priority or 0),
             json.dumps(priority_meta) if priority_meta else None, max(0, int(work_est or 0))))

    def mark(self, doc_id: str, version_id: Optional[str], state: str,
             reason: Optional[str] = None, report: Optional[Dict] = None) -> None:
        """Record a terminal state for a job that never went through the worker (skipped)."""
        self._exec(
            "INSERT INTO extraction_job (doc_id, version_id, state, requested_at, finished_at, "
            "reason, report) VALUES (?,?,?,?,?,?,?) ON CONFLICT(doc_id) DO UPDATE SET "
            "version_id=excluded.version_id, state=excluded.state, requested_at=excluded."
            "requested_at, started_at=NULL, finished_at=excluded.finished_at, owner=NULL, "
            "reason=excluded.reason, report=excluded.report",
            (doc_id, version_id, state, _now(), _now(), reason,
             json.dumps(report, default=str) if report is not None else None))

    def claim(self, doc_id: str, version_id: Optional[str], owner: str) -> bool:
        return self._exec(
            "UPDATE extraction_job SET state=?, owner=?, started_at=?, attempts=attempts+1, "
            "starts=starts+1 WHERE doc_id=? AND version_id IS ? AND state=?",
            (RUNNING, owner, _now(), doc_id, version_id, QUEUED)) == 1

    def finish(self, doc_id: str, version_id: Optional[str], state: str,
               report: Optional[Dict] = None, reason: Optional[str] = None) -> bool:
        return self._exec(
            "UPDATE extraction_job SET state=?, finished_at=?, report=?, reason=? "
            "WHERE doc_id=? AND version_id IS ? AND state=?",
            (state, _now(), json.dumps(report, default=str) if report is not None else None,
             reason, doc_id, version_id, RUNNING)) == 1

    def set_conductor(self, doc_id: str, version_id: Optional[str], state: str,
                      report: Optional[Dict] = None, reason: Optional[str] = None) -> bool:
        """Record the conductor pass's state for this document VERSION (Phase 5b). A superseded
        version's write is discarded, exactly like `finish`."""
        return self._exec(
            "UPDATE extraction_job SET conductor_state=?, conductor_reason=?, conductor_report=? "
            "WHERE doc_id=? AND version_id IS ?",
            (state, reason, json.dumps(report, default=str) if report is not None else None,
             doc_id, version_id)) == 1

    def start_rebuild(self, started_event_id: int, doc_ids: List[str]) -> int:
        """Record a rebuild; an earlier one still running is superseded (its reconcile would
        judge against a log position the new one has moved past)."""
        _writegate.check()               # cg296
        with self._lock:
            self._conn.execute("UPDATE graph_rebuild SET state='superseded', finished_at=? "
                               "WHERE state='running'", (_now(),))
            cur = self._conn.execute(
                "INSERT INTO graph_rebuild (started_event_id, started_at, doc_ids, state) "
                "VALUES (?,?,?,'running')", (int(started_event_id), _now(), json.dumps(doc_ids)))
            return int(cur.lastrowid)

    def running_rebuild(self) -> Optional[Dict]:
        r = self._row("SELECT * FROM graph_rebuild WHERE state='running' "
                      "ORDER BY rebuild_id DESC LIMIT 1")
        if r is None:
            return None
        d = dict(r)
        d["doc_ids"] = json.loads(d["doc_ids"] or "[]")
        return d

    def last_rebuild(self) -> Optional[Dict]:
        r = self._row("SELECT * FROM graph_rebuild ORDER BY rebuild_id DESC LIMIT 1")
        if r is None:
            return None
        d = _decode(r)
        d["doc_ids"] = json.loads(d["doc_ids"] or "[]")
        return d

    def finish_rebuild(self, rebuild_id: int, report: Dict) -> bool:
        return self._exec("UPDATE graph_rebuild SET state='done', finished_at=?, report=? "
                          "WHERE rebuild_id=? AND state='running'",
                          (_now(), json.dumps(report, default=str), int(rebuild_id))) == 1

    def forget(self, doc_id: str) -> None:
        self._exec("DELETE FROM extraction_job WHERE doc_id=?", (doc_id,))

    def recover(self) -> List[Dict]:
        """Re-queue rows orphaned by a dead process; return every queued row (oldest first).
        cg166: the rows are read first, then each dead owner's row is re-queued by one conditional
        UPDATE (same owner, still running), so no lock is held across the loop."""
        for r in self._rows("SELECT doc_id, owner FROM extraction_job WHERE state=?", (RUNNING,)):
            if not _owner_alive(r["owner"]):
                self._exec("UPDATE extraction_job SET state=?, owner=NULL WHERE doc_id=? AND "
                           "state=? AND owner IS ?", (QUEUED, r["doc_id"], RUNNING, r["owner"]))
        return [dict(r) for r in self._rows(
            "SELECT * FROM extraction_job WHERE state=? ORDER BY requested_at, doc_id", (QUEUED,))]

    # ── cg29: the worker process's view ──────────────────────────────────────────────────────

    def next_queued(self) -> Optional[Dict]:
        """The queued job to run next (cg148 — see `queue_order`): an explicitly asked-for
        document, then (with `CG_EXTRACT_PRIORITY=on`) the higher cg31 class, then the SMALLER
        estimated work — discounted by how long the request has waited, so a giant document is
        late but never starved — then the oldest request."""
        rows = [dict(r) for r in self._rows("SELECT * FROM extraction_job WHERE state=?",
                                             (QUEUED,))]
        return min(rows, key=queue_key_fn(time.time())) if rows else None

    def counts(self) -> Dict[str, int]:
        rows = self._rows("SELECT state, COUNT(*) AS n FROM extraction_job GROUP BY state")
        out = {st: 0 for st in STATES}
        out.update({r["state"]: int(r["n"]) for r in rows})
        return out

    def set_control(self, key: str, value) -> None:
        self._exec("INSERT INTO control (key, value, updated_at) VALUES (?,?,?) "
                   "ON CONFLICT(key) DO UPDATE SET value=excluded.value, "
                   "updated_at=excluded.updated_at", (key, json.dumps(value), _now()))

    def get_control(self, key: str, default=None):
        r = self._row("SELECT value FROM control WHERE key=?", (key,))
        if r is None:
            return default
        try:
            return json.loads(r["value"])
        except (TypeError, ValueError):
            return default

    def paused(self) -> bool:
        """Background extraction paused by the owner (search and imports keep working)."""
        return bool(self.get_control("extraction_paused", False))

    def set_paused(self, paused: bool) -> None:
        self.set_control("extraction_paused", bool(paused))

    # ── cg197: a task that hit the worker's memory ceiling is not simply run again ────────────

    @staticmethod
    def _ceiling_key(kind: str, payload: Optional[Dict]) -> str:
        import hashlib
        body = json.dumps(payload or {}, sort_keys=True)
        return f"ceiling:{kind}:{hashlib.sha1(body.encode('utf-8')).hexdigest()[:16]}"

    def ceiling_note(self, kind: str, payload: Optional[Dict], sig, build: str) -> int:
        """Remember that (kind, payload) hit the memory ceiling with the project at log signature
        `sig` and the app at `build`. Returns how many times in a row at this build."""
        key = self._ceiling_key(kind, payload)
        prev = self.get_control(key) or {}
        n = int(prev.get("n", 0)) + 1 if prev.get("build") == build else 1
        self.set_control(key, {"sig": list(sig) if sig is not None else None, "n": n,
                               "build": build, "at": time.time()})
        return n

    def ceiling_clear(self, kind: str, payload: Optional[Dict]) -> None:
        key = self._ceiling_key(kind, payload)
        if self.get_control(key) is not None:
            self._exec("DELETE FROM control WHERE key=?", (key,))

    def ceiling_blocked(self, kind: str, payload: Optional[Dict], sig,
                        build: Optional[str] = None) -> Optional[str]:
        """Why (kind, payload) must not be queued now: "same_project" (it hit the ceiling and the
        project's log has not changed since: the same work would hit it again), "needs_update"
        (it hit it CEILING_MAX_TRIES times at this build: not again until the app is updated), or
        None. A different build forgets the record; a changed project allows one more try."""
        rec = self.get_control(self._ceiling_key(kind, payload))
        if not isinstance(rec, dict):
            return None
        if rec.get("build") != (build or build_id(kind, payload)):
            return None
        if int(rec.get("n", 0)) >= CEILING_MAX_TRIES:
            return "needs_update"
        if rec.get("sig") == (list(sig) if sig is not None else None):
            return "same_project"
        return None

    def add_task(self, kind: str, payload: Optional[Dict] = None) -> int:
        """Hand the worker process one piece of whole-memory work. A task of the same kind still
        queued absorbs this one (a refresh asked twice runs once). cg197: 0 (nothing queued) when
        this kind and payload hit the worker's memory ceiling and nothing has changed (see
        `ceiling_blocked`)."""
        body = json.dumps(payload or {}, sort_keys=True)
        sig = None
        if self.sig_provider is not None:
            try:
                sig = self.sig_provider()
            except Exception:  # noqa: BLE001
                sig = None
        if self.ceiling_blocked(kind, payload, sig) is not None:
            return 0
        _writegate.check()               # cg296: every write this store makes, not only `_exec`
        with self._lock:
            r = self._conn.execute("SELECT task_id FROM task WHERE kind=? AND payload=? AND "
                                   "state='queued' ORDER BY task_id LIMIT 1",
                                   (kind, body)).fetchone()
            if r is not None:
                return int(r["task_id"])
            cur = self._conn.execute(
                "INSERT INTO task (kind, payload, state, created_at) VALUES (?,?,'queued',?)",
                (kind, body, _now()))
            return int(cur.lastrowid)

    def claim_task(self, owner: str, defer_kinds: tuple = (),
                   max_wait_s: Optional[float] = None) -> Optional[Dict]:
        """The oldest queued task. cg152: a task whose kind is in `defer_kinds` (the long
        whole-project passes) is passed over while documents are waiting to be extracted, unless
        it has itself waited `max_wait_s` — so it is late, never starved."""
        r = None
        # cg166: the queued rows are read, then the chosen one is claimed by one conditional
        # UPDATE; no lock is held across the loop (another claimer gets n != 1 and None)
        for row in self._rows("SELECT * FROM task WHERE state='queued' ORDER BY task_id"):
            if row["kind"] in defer_kinds and not (
                    max_wait_s is not None
                    and time.time() - _ts(row["created_at"]) >= max_wait_s):
                continue
            r = row
            break
        if r is None:
            return None
        n = self._exec("UPDATE task SET state='running', owner=?, started_at=? "
                       "WHERE task_id=? AND state='queued'", (owner, _now(), r["task_id"]))
        if n != 1:
            return None
        d = dict(r)
        d["payload"] = json.loads(d.get("payload") or "{}")
        return d

    def pending_doc_ids(self) -> set:
        """Documents whose extraction is waiting or under way (cg152)."""
        return {r[0] for r in self._rows(
            "SELECT doc_id FROM extraction_job WHERE state IN (?, ?)", (QUEUED, RUNNING))}

    def finish_task(self, task_id: int, state: str = "done", reason: Optional[str] = None) -> None:
        self._exec("UPDATE task SET state=?, finished_at=?, reason=? WHERE task_id=?",
                   (state, _now(), reason, int(task_id)))

    def task_pending(self, kind: str, payload: Optional[Dict] = None,
                     queued_only: bool = False) -> bool:
        """A task of this kind (and, when given, this payload) is queued or running (or, with
        `queued_only`, queued and not yet started)."""
        states = "('queued')" if queued_only else "('queued', 'running')"
        sql, args = f"SELECT 1 FROM task WHERE kind=? AND state IN {states}", [kind]
        if payload is not None:
            sql += " AND payload=?"
            args.append(json.dumps(payload, sort_keys=True))
        return self._row(sql + " LIMIT 1", tuple(args)) is not None

    def tasks_pending(self) -> int:
        return int(self._row("SELECT COUNT(*) FROM task WHERE state IN "
                             "('queued', 'running')")[0])

    # ── cg29: the import queue ───────────────────────────────────────────────────────────────

    def add_imports(self, paths: List[str], req_doc_id: Optional[str] = None,
                    fingerprints: Optional[Dict[str, Optional[tuple]]] = None,
                    still_current: Optional[Callable[[Dict], bool]] = None) -> List[Dict]:
        """Queue files to read; return one row per given path (new or existing).

        cg33 — ONE row per (path, requested doc_id), never a new row per attempt:
          * already queued or being read -> that row;
          * it FAILED before and the file is unchanged (`fingerprints[path]` — `(size, mtime_ns,
            dataless[, sha256])` — matches) and the failure blocks a retry (permanent, attempts
            used up, or backing off) -> that failed row, untouched (`skipped: "known_failed"`);
          * it was READ before, the file is unchanged and `still_current(row)` says the memory
            still has that version -> the row, now `unchanged` (`skipped: "unchanged"`), without
            a re-read;
          * otherwise the existing row goes back to `queued` (or a new row is made).
        Without `fingerprints` (tests, older callers) nothing is skipped."""
        from . import import_failures as F
        out = []
        now = time.time()
        # cg147: the job store's one lock is held PER PATH, not for the whole batch. A drop of
        # thousands of files used to hold it for minutes (two queries and a document-version check
        # per path), and the import poll, the status, pause and the reader's claim all wait on it.
        for path in paths:
            time.sleep(0.0005)       # a plain Lock is not fair: leave a gap for a waiting poll
            _writegate.check()       # cg296
            with self._lock:
                r = self._conn.execute(
                    "SELECT * FROM import_item WHERE path=? AND req_doc_id IS ? "
                    "ORDER BY import_id DESC LIMIT 1", (path, req_doc_id)).fetchone()
                if r is not None and r["state"] in ("queued", "reading"):
                    out.append(_decode_import(r))
                    continue
                fp = (fingerprints or {}).get(path, ...) if fingerprints is not None else ...
                skip = None
                if fp is not ...:
                    failed = self._conn.execute(
                        "SELECT * FROM import_item WHERE path=? AND state='failed' "
                        "ORDER BY import_id DESC LIMIT 1", (path,)).fetchone()
                    if failed is not None and (r is None or failed["import_id"] >= r["import_id"]) \
                            and _same_file(failed, fp) and F.blocks_requeue(dict(failed), now):
                        d = _decode_import(failed)
                        d["skipped"] = "known_failed"
                        out.append(d)
                        continue
                    if r is not None and r["state"] in ("searchable", "unchanged") \
                            and _same_file(r, fp) and still_current is not None \
                            and still_current(_decode_import(r)):
                        res = _decode_import(r).get("result")
                        res = dict(res) if isinstance(res, dict) else {}
                        res["unchanged"] = True
                        for k in ("chunks_indexed", "tables", "spotted", "extraction",
                                  "extraction_warnings", "deduped", "text_clipped"):
                            res.pop(k, None)          # what an unchanged re-read reports
                        self._conn.execute(
                            "UPDATE import_item SET state='unchanged', requested_at=?, "
                            "started_at=?, finished_at=?, reason=NULL, result=? "
                            "WHERE import_id=?",
                            (_now(), _now(), _now(), json.dumps(res, default=str),
                             r["import_id"]))
                        skip = "unchanged"
                if r is not None:
                    iid = r["import_id"]
                if r is not None and skip is None:
                    self._conn.execute(
                        "UPDATE import_item SET state='queued', reason=NULL, owner=NULL, "
                        "result=NULL, started_at=NULL, finished_at=NULL, requested_at=?, "
                        "failure=NULL, next_attempt_at=NULL, fail_count=CASE WHEN ? THEN "
                        "fail_count ELSE 0 END WHERE import_id=?",
                        (_now(), 1 if (fp is not ... and _same_file(r, fp)) else 0,
                         r["import_id"]))
                elif r is None:
                    iid = self._conn.execute(
                        "INSERT INTO import_item (path, name, state, requested_at, req_doc_id) "
                        "VALUES (?,?,'queued',?,?)",
                        (path, os.path.basename(path), _now(), req_doc_id)).lastrowid
                row = self._conn.execute("SELECT * FROM import_item WHERE import_id=?",
                                         (iid,)).fetchone()
                d = _decode_import(row)
                if skip:
                    d["skipped"] = skip
                out.append(d)
        return out

    def claim_import(self, owner: str) -> Optional[Dict]:
        _writegate.check()               # cg296: a worker never claims a file inside the delete window
        with self._lock:
            r = self._conn.execute("SELECT * FROM import_item WHERE state='queued' "
                                   "ORDER BY import_id LIMIT 1").fetchone()
            if r is None:
                return None
            n = self._conn.execute(
                "UPDATE import_item SET state='reading', owner=?, started_at=?, "
                "attempts=attempts+1, inside_done=NULL, inside_total=NULL, "
                "inside_not_added=NULL, inside_added=NULL, inside_inner=NULL WHERE import_id=? AND state='queued'",
                (owner, _now(), r["import_id"])).rowcount
            if n != 1:
                return None
            r = self._conn.execute("SELECT * FROM import_item WHERE import_id=?",
                                   (r["import_id"],)).fetchone()
        return _decode_import(r)

    def set_import_progress(self, import_id: int, done: int, total: int,
                            not_added: int, added: Optional[int] = None,
                            inner: Optional[Dict] = None) -> None:
        """cg194: how many of the `total` files inside a container being read are done (and how
        many of those were not added). Only a row still being read takes it."""
        self._exec("UPDATE import_item SET inside_done=?, inside_total=?, inside_not_added=?, "
                   "inside_added=?, inside_inner=? WHERE import_id=? AND state='reading'",
                   (int(done), int(total), int(not_added),
                    None if added is None else int(added),
                    json.dumps(inner) if inner else None, int(import_id)))

    def finish_import(self, import_id: int, state: str, doc_id: Optional[str] = None,
                      reason: Optional[str] = None, result: Optional[Dict] = None,
                      fingerprint: Optional[tuple] = None, failure: Optional[str] = None) -> None:
        """Record a file's outcome. `fingerprint` = `(size, mtime_ns, dataless[, sha256])` as it
        was before the read (cg33); `failure` = permanent | transient for a failed read — a
        transient one is scheduled for a retry with back-off, at most MAX_TRANSIENT_ATTEMPTS."""
        from . import import_failures as F
        size = mtime = sha = None
        if fingerprint is not None:
            size, mtime = fingerprint[0], fingerprint[1]
            sha = fingerprint[3] if len(fingerprint) > 3 else None
        elif state == "failed" and (result or {}).get("reason_code") == "not_found":
            size, mtime = -1, -1                  # "no file": a file that reappears is new
        _writegate.check()                        # cg296
        with self._lock:
            if state != "failed":
                self._conn.execute(
                    "UPDATE import_item SET state=?, doc_id=?, reason=?, result=?, finished_at=?, "
                    "size=COALESCE(?, size), mtime_ns=COALESCE(?, mtime_ns), "
                    "sha256=COALESCE(?, sha256), failure=NULL, fail_count=0, "
                    "next_attempt_at=NULL WHERE import_id=?",
                    (state, doc_id, reason,
                     json.dumps(result, default=str) if result is not None else None, _now(),
                     size, mtime, sha, int(import_id)))
                # the file was READ: an older failure of the same path (another caller's row —
                # the watcher's, the app's) is stale and must not keep saying "failed"
                self._conn.execute("DELETE FROM import_item WHERE path = (SELECT path FROM "
                                   "import_item WHERE import_id=?) AND state='failed' AND "
                                   "import_id != ?", (int(import_id), int(import_id)))
                return
            cls = failure or F.PERMANENT
            r = self._conn.execute("SELECT fail_count FROM import_item WHERE import_id=?",
                                   (int(import_id),)).fetchone()
            n = int((r["fail_count"] if r else 0) or 0) + 1
            nxt = time.time() + F.backoff_seconds(n) if cls == F.TRANSIENT else None
            res = dict(result or {})
            res.setdefault("failure", cls)
            if cls == F.TRANSIENT:
                res["attempts_left"] = max(0, F.MAX_TRANSIENT_ATTEMPTS - n)
            self._conn.execute(
                "UPDATE import_item SET state='failed', doc_id=?, reason=?, result=?, "
                "finished_at=?, size=?, mtime_ns=?, sha256=?, failure=?, fail_count=?, "
                "next_attempt_at=? WHERE import_id=?",
                (doc_id, reason, json.dumps(res, default=str), _now(), size, mtime, sha, cls, n,
                 nxt, int(import_id)))

    def requeue_due(self) -> int:
        """cg33: transient failures whose back-off has passed go back to the queue (bounded)."""
        from . import import_failures as F
        return self._exec(
            "UPDATE import_item SET state='queued', owner=NULL, finished_at=NULL "
            "WHERE state='failed' AND failure=? AND fail_count < ? AND next_attempt_at IS NOT "
            "NULL AND next_attempt_at <= ?", (F.TRANSIENT, F.MAX_TRANSIENT_ATTEMPTS, time.time()))

    def _collapse_duplicate_imports(self) -> int:
        """cg33 migration (idempotent, runs on open): ONE row per (path, requested doc_id).

        The retry storm left 32,282 failed rows for one file; re-imports left a row per drop. The
        newest row of each file is kept, its `fail_count` is the number of failed rows it stands
        for, and a pre-cg33 failure is classified from its reason (an exception from the reader
        is permanent; a busy/locked/OS condition is transient). Settled rows only — a row that is
        queued or being read is never touched."""
        from . import import_failures as F
        with self._lock:
            dup = self._conn.execute(
                "SELECT 1 FROM import_item GROUP BY path, IFNULL(req_doc_id, '') "
                "HAVING COUNT(*) > 1 LIMIT 1").fetchone()
            legacy = self._conn.execute(
                "SELECT 1 FROM import_item WHERE state='failed' AND failure IS NULL LIMIT 1"
            ).fetchone()
            if dup is None and legacy is None:
                return 0
            _writegate.check()
            self._conn.execute("BEGIN IMMEDIATE")
            try:
                counts = {(p, q or ""): int(n) for p, q, n in self._conn.execute(
                    "SELECT path, req_doc_id, COUNT(*) FROM import_item WHERE state='failed' "
                    "GROUP BY path, IFNULL(req_doc_id, '')")}
                # keep: any unsettled row, else the newest row of the (path, doc) pair
                n = self._conn.execute(
                    "DELETE FROM import_item WHERE state NOT IN ('queued', 'reading') AND "
                    "import_id NOT IN (SELECT MAX(import_id) FROM import_item "
                    "GROUP BY path, IFNULL(req_doc_id, '')) AND EXISTS (SELECT 1 FROM "
                    "import_item b WHERE b.path = import_item.path AND IFNULL(b.req_doc_id, '') "
                    "= IFNULL(import_item.req_doc_id, '') AND b.import_id > import_item.import_id)"
                ).rowcount
                for r in self._conn.execute(
                        "SELECT import_id, path, req_doc_id, reason, result FROM import_item "
                        "WHERE state='failed' AND failure IS NULL").fetchall():
                    res = {}
                    try:
                        res = json.loads(r["result"]) if r["result"] else {}
                    except ValueError:
                        pass
                    code = (res or {}).get("reason_code") if isinstance(res, dict) else None
                    cls = F.classify(code) if code else _legacy_class(r["reason"] or "")
                    self._conn.execute(
                        "UPDATE import_item SET failure=?, fail_count=? WHERE import_id=?",
                        (cls, max(1, counts.get((r["path"], r["req_doc_id"] or ""), 1)),
                         r["import_id"]))
                self._conn.execute("COMMIT")
            except Exception:
                self._conn.execute("ROLLBACK")
                raise
        if n:
            _log.info("import queue: collapsed %d duplicate rows", n)
        return n

    def get_import(self, import_id: int) -> Optional[Dict]:
        r = self._row("SELECT * FROM import_item WHERE import_id=?", (int(import_id),))
        return _decode_import(r) if r else None

    def imports(self, since_id: int = 0, limit: int = 2000,
                ids: Optional[List[int]] = None) -> List[Dict]:
        """Rows after `since_id`, oldest first — the NEWEST `limit` of them (cg33: it was the
        oldest, so with 2,000 old rows a fresh import's rows were never in the snapshot and the
        app showed them as waiting forever). `ids`: exactly those rows (any age)."""
        if ids:
            rows = []
            want = sorted({int(i) for i in ids})
            for k in range(0, len(want), 500):
                part = want[k:k + 500]
                rows += self._rows(
                    f"SELECT * FROM import_item WHERE import_id IN "
                    f"({','.join('?' * len(part))}) ORDER BY import_id", tuple(part))
        else:
            rows = self._rows(
                "SELECT * FROM (SELECT * FROM import_item WHERE import_id > ? "
                "ORDER BY import_id DESC LIMIT ?) ORDER BY import_id",
                (int(since_id), int(limit)))
        return [_decode_import(r) for r in rows]

    def import_counts(self) -> Dict[str, int]:
        rows = self._rows("SELECT state, COUNT(*) AS n FROM import_item GROUP BY state")
        return {r["state"]: int(r["n"]) for r in rows}

    def active_doc_ids(self) -> List[str]:
        """cg164: documents whose extraction job is queued or running (document jobs only; the
        worker's other tasks — `derive`, `vacuum`, ... — live in `task` and are never counted)."""
        return [r[0] for r in self._rows(
            "SELECT doc_id FROM extraction_job WHERE state IN (?, ?)", (QUEUED, RUNNING))]

    def partial_doc_ids(self) -> List[str]:
        """Documents whose job is done but which the model read only in part (cg165: a file that
        kept stopping the reader is closed with a `read_in_part` report)."""
        return [r[0] for r in self._rows(
            "SELECT doc_id FROM extraction_job WHERE state=? AND report LIKE ?",
            (DONE, '%"read_in_part"%'))]

    def unread_doc_ids(self) -> List[str]:
        """cg169: documents whose job ended without the whole file being read: closed as read in
        part (cg165), failed, or skipped. A "Rebuild graph" never sets aside the facts that came
        from these (it could not re-find what it did not re-read)."""
        out = set(self.partial_doc_ids())
        out.update(r[0] for r in self._rows(
            "SELECT doc_id FROM extraction_job WHERE state IN (?, ?)", (FAILED, SKIPPED)))
        return sorted(out)

    def pending_imports(self) -> List[Dict[str, Any]]:
        """cg164: the items `imports_pending` counts, as {path, doc_id, req_doc_id}."""
        from . import import_failures as F
        rows = self._rows(
            "SELECT path, doc_id, req_doc_id FROM import_item WHERE state IN ('queued', "
            "'reading') OR (state='failed' AND failure=? AND fail_count < ? AND "
            "next_attempt_at IS NOT NULL AND next_attempt_at <= ?)",
            (F.TRANSIENT, F.MAX_TRANSIENT_ATTEMPTS, time.time()))
        return [{"path": r[0], "doc_id": r[1], "req_doc_id": r[2]} for r in rows]

    def imports_pending(self) -> int:
        """Files waiting or being read — plus transient failures whose back-off has passed
        (the ingest lane re-queues those, bounded)."""
        from . import import_failures as F
        return int(self._row(
            "SELECT COUNT(*) FROM import_item WHERE state IN ('queued', 'reading') OR "
            "(state='failed' AND failure=? AND fail_count < ? AND next_attempt_at IS NOT NULL "
            "AND next_attempt_at <= ?)",
            (F.TRANSIENT, F.MAX_TRANSIENT_ATTEMPTS, time.time()))[0])

    def retry_imports(self, ids: Optional[List[int]] = None) -> int:
        """Failed files back to `queued` (all failed ones when `ids` is None)."""
        if ids is None:
            return self._exec("UPDATE import_item SET state='queued', reason=NULL, owner=NULL, "
                              "finished_at=NULL, failure=NULL, fail_count=0, "
                              "next_attempt_at=NULL WHERE state='failed'")
        n = 0
        for i in ids:
            n += self._exec("UPDATE import_item SET state='queued', reason=NULL, owner=NULL, "
                            "finished_at=NULL, failure=NULL, fail_count=0, next_attempt_at=NULL "
                            "WHERE import_id=? AND state='failed'", (int(i),))
        return n

    def clear_imports(self) -> int:
        """Forget the rows of files that are settled (read, unchanged, failed) — never one that
        is still queued or being read."""
        return self._exec("DELETE FROM import_item WHERE state NOT IN ('queued', 'reading')")

    def recover_imports(self) -> int:
        """A file a dead process was reading goes back to the queue."""
        n = 0
        # cg166: read, then one conditional UPDATE per dead owner (no lock across the loop)
        for r in self._rows("SELECT import_id, owner FROM import_item WHERE state='reading'"):
            if not _owner_alive(r["owner"]):
                n += self._exec("UPDATE import_item SET state='queued', owner=NULL WHERE "
                                "import_id=? AND state='reading' AND owner IS ?",
                                (r["import_id"], r["owner"]))
        for r in self._rows("SELECT task_id, owner FROM task WHERE state='running'"):
            if not _owner_alive(r["owner"]):
                self._exec("UPDATE task SET state='queued', owner=NULL WHERE task_id=? AND "
                           "state='running' AND owner IS ?", (r["task_id"], r["owner"]))
        return n

    def hand_back(self, owner: str) -> int:
        """cg165b: a worker told to stop (the app quitting, a restart from the health panel, its
        parent gone) gives its running job back: re-queued, and this start NOT counted in `starts`
        (the give-up ladder is for starts that ended without the job finishing AND without a clean
        hand-back; an ordinary quit must never push a healthy large document towards "read in
        part"). Returns the rows handed back."""
        return self._exec(
            "UPDATE extraction_job SET state=?, owner=NULL, "
            "starts=CASE WHEN starts > 0 THEN starts - 1 ELSE 0 END "
            "WHERE state=? AND owner=?", (QUEUED, RUNNING, owner))

    def held_by(self, pid: int) -> Optional[str]:
        """cg165: what process `pid` (this host) holds: a running job's `log_id`, else a running
        task's `task:<id>`; None. For the supervisor's `worker_exit` line."""
        owner = f"{socket.gethostname()}:{int(pid)}"
        r = self._row("SELECT doc_id FROM extraction_job WHERE state=? AND owner=? LIMIT 1",
                      (RUNNING, owner))
        if r is not None:
            return log_id(r["doc_id"])
        t = self._row("SELECT task_id FROM task WHERE state='running' AND owner=? LIMIT 1",
                      (owner,))
        return f"task:{t['task_id']}" if t is not None else None

    def get(self, doc_id: str) -> Optional[Dict]:
        r = self._row("SELECT * FROM extraction_job WHERE doc_id=?", (doc_id,))
        return _decode(r) if r else None

    def jobs_for(self, doc_ids) -> List[Dict]:
        """The jobs of just these documents (cg147). The import poll asks once a second which of
        its rows are extracted; reading every job of the memory (a report each) to answer for a
        few hundred grew with the memory, not with the question."""
        want = sorted({d for d in doc_ids if d})
        out: List[Dict] = []
        for k in range(0, len(want), 500):
            part = want[k:k + 500]
            rows = self._rows(
                f"SELECT * FROM extraction_job WHERE doc_id IN ({','.join('?' * len(part))})",
                tuple(part))
            out += [_decode(r) for r in rows]
        return out

    def jobs_view(self, doc_ids) -> List[Dict]:
        """s3b: `jobs_for` for the import poll, which reads only `state`, `reason` and the report's
        `proposals` and `auto_accepted`. SQLite takes those two out of the report; no report is
        decoded here unless it holds a value SQLite would hand back differently from `json.loads`
        (an object, an array, a real number, a number past 64 bits) or is not a JSON object: that
        row is read whole, exactly as `jobs_for` does. Each result is `{doc_id, state, reason,
        report}` with a `report` holding just those two keys."""
        want = sorted({d for d in doc_ids if d})
        out: List[Dict] = []
        plain = ("integer", "true", "false", "null")   # a text value is read whole, as before
        for k in range(0, len(want), 500):
            part = want[k:k + 500]
            marks = ",".join("?" * len(part))
            try:
              rows = self._rows(
                "SELECT doc_id, state, reason, report, CASE WHEN json_valid(report) THEN "
                "json_type(report) END AS rt, CASE WHEN json_valid(report) THEN "
                "json_type(report, '$.proposals') END AS pt, CASE WHEN json_valid(report) THEN "
                "json_type(report, '$.auto_accepted') END AS at, CASE WHEN json_valid(report) THEN "
                "json_extract(report, '$.proposals') END AS pv, CASE WHEN json_valid(report) THEN "
                "json_extract(report, '$.auto_accepted') END AS av FROM extraction_job "
                f"WHERE doc_id IN ({marks})", tuple(part))
            except Exception:  # noqa: BLE001 - a value SQLite cannot hand back (a lone surrogate): the old path
                out += self.jobs_for(part)
                continue
            slow = []
            for r in rows:
                if r["report"] is None or r["report"] == "":
                    out.append({"doc_id": r["doc_id"], "state": r["state"], "reason": r["reason"],
                                "report": r["report"]})
                    continue
                if r["rt"] != "object" or (r["pt"] is not None and r["pt"] not in plain) or \
                        (r["at"] is not None and r["at"] not in plain) or \
                        (r["pt"] == "integer" and not isinstance(r["pv"], int)) or \
                        (r["at"] == "integer" and not isinstance(r["av"], int)):
                    slow.append(r["doc_id"])
                    continue
                rep = {}
                for key, t, v in (("proposals", r["pt"], r["pv"]), ("auto_accepted", r["at"], r["av"])):
                    if t is None:
                        continue
                    rep[key] = {"true": True, "false": False, "null": None}.get(t, v)
                out.append({"doc_id": r["doc_id"], "state": r["state"], "reason": r["reason"],
                            "report": rep})
            if slow:
                out += self.jobs_for(slow)
        return out

    def all(self) -> List[Dict]:
        rows = self._rows("SELECT * FROM extraction_job ORDER BY requested_at, doc_id")
        return [_decode(r) for r in rows]

    def doc_states(self, doc_ids) -> Dict[str, Dict[str, Any]]:
        """cg166: what the documents list shows for just these documents, `{doc_id: {state,
        reason, read_in_part}}`: no report is decoded in Python; only a job closed as read in part
        has its `read_in_part` taken out of its report, by SQLite."""
        want = sorted({d for d in doc_ids if d})
        out: Dict[str, Dict[str, Any]] = {}
        for k in range(0, len(want), 500):
            part = want[k:k + 500]
            rows = self._rows(
                "SELECT doc_id, state, reason, CASE WHEN state='done' AND (reason LIKE "
                "'Read in part%' OR reason LIKE 'Not read:%') AND json_valid(report) THEN "
                "json_extract(report, '$.read_in_part') END AS part FROM extraction_job "
                f"WHERE doc_id IN ({','.join('?' * len(part))})", tuple(part))
            for r in rows:
                out[r["doc_id"]] = {"state": r["state"], "reason": r["reason"],
                                    "read_in_part": r["part"]}
        return out


def _same_file(row, fp) -> bool:
    """Is the file at the row's path still the one the row last read? `fp` = `(size, mtime_ns,
    dataless[, sha256])` or None (cannot be stat'ed: matches a row recorded as "no file")."""
    if fp is None:
        return row["size"] == -1 and row["mtime_ns"] == -1
    if row["size"] is None or row["size"] != fp[0]:
        return False
    if row["mtime_ns"] == fp[1]:
        return True
    # touched, maybe not changed: equal bytes are the same file (only when hashed cheaply)
    sha = fp[3] if len(fp) > 3 else None
    return bool(sha) and row["sha256"] == sha


_TRANSIENT_HINTS = ("OSError", "PermissionError", "TimeoutError", "WriteLockTimeout",
                    "MemoryInUse", "OperationalError", "BlockingIOError", "InterruptedError",
                    "MemoryError", "database is locked", "Resource deadlock", "busy")


def _legacy_class(reason: str) -> str:
    """A pre-cg33 failure's class, from its recorded reason ("Type: message")."""
    from . import import_failures as F
    return F.TRANSIENT if any(h in reason for h in _TRANSIENT_HINTS) else F.PERMANENT


def _decode_import(r) -> Dict:
    d = dict(r)
    if d.get("result"):
        try:
            d["result"] = json.loads(d["result"])
        except ValueError:
            pass
    return d


def _decode(r) -> Dict:
    d = dict(r)
    for k in ("report", "conductor_report"):
        if d.get(k):
            try:
                d[k] = json.loads(d[k])
            except ValueError:
                pass
    return d


# ── the worker ────────────────────────────────────────────────────────────────────────────────
# ONE thread per process, serial: the model is one ~800 MB object and running two documents through
# it concurrently would only contend for the same cores. Jobs carry a GENERATION so a reset
# (profile switch, test teardown) drops work queued against the memory that was just closed.

_Q: "queue.Queue[Dict]" = queue.Queue()
_THREAD: Optional[threading.Thread] = None
_THREAD_LOCK = threading.Lock()
_GEN = 0
_BUSY = threading.Event()
_RUNNER: Optional[Callable[[Dict], None]] = None


def set_runner(fn: Callable[[Dict], None]) -> None:
    global _RUNNER
    _RUNNER = fn


def generation() -> int:
    return _GEN


def _home() -> str:
    """The memory home the job was queued in (see server._job_home_ok)."""
    from .profile import canongraph_home
    return canongraph_home()


def submit(job: Dict) -> None:
    """Hand a job to the worker (starting it on first use)."""
    global _THREAD
    job = {**job, "gen": _GEN, "home": _home()}
    with _THREAD_LOCK:
        if _THREAD is None or not _THREAD.is_alive():
            _THREAD = threading.Thread(target=_loop, name="cg-extraction", daemon=True)
            _THREAD.start()
    _Q.put(job)


def _loop() -> None:
    while True:
        job = _Q.get()
        try:
            if job.get("gen") != _GEN or _RUNNER is None:
                continue
            _BUSY.set()
            _RUNNER(job)
        except Exception:        # the worker must survive any one job
            _log.warning("extraction job failed unexpectedly", exc_info=True)
        finally:
            _BUSY.clear()
            _Q.task_done()


def idle() -> bool:
    """Both lanes drained: the fast extraction lane AND the local model's lane."""
    return (_Q.unfinished_tasks == 0 and not _BUSY.is_set()
            and _CQ.unfinished_tasks == 0 and not _CBUSY.is_set())


def extraction_idle() -> bool:
    """Only the fast lane (GLiNER2) — what 'a dropped document has its graph' waits on."""
    return _Q.unfinished_tasks == 0 and not _BUSY.is_set()


def wait_idle(timeout: float = 60.0) -> bool:
    """Block until every submitted job has finished (tests, one-shot CLIs). True when idle."""
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if idle():
            return True
        time.sleep(0.02)
    return idle()


def reset() -> None:
    """Drop queued work (the rows stay `queued` in their memory's table and are recovered the
    next time that memory is opened)."""
    global _GEN
    _GEN += 1
    for q in (_Q, _CQ):
        try:
            while True:
                q.get_nowait()
                q.task_done()
        except queue.Empty:
            pass


# ── the local model's lane ────────────────────────────────────────────────────────────────────
#
# ⚠️ THE FAST PATH MUST NEVER WAIT ON THE MODEL. It did: one worker ran each document's GLiNER2
# pass AND its local-model pass (up to 300 s) before starting the next document, so with the model
# on, the fifth dropped document's graph waited behind four model passes — measured 428 s to 15+
# minutes to get five documents in, against 4 s with the model off. Now the extraction lane only
# hands the model's work to THIS lane (its own queue and thread; llama-server serves one request
# at a time anyway), and moves straight on to the next document. The graph appears in seconds;
# the model's refinements trickle in behind it.
_CQ: "queue.Queue[Dict]" = queue.Queue()
_CTHREAD: Optional[threading.Thread] = None
_CBUSY = threading.Event()


def submit_model_pass(job: Dict, fn: Callable[[Dict], None]) -> None:
    """Queue a local-model pass (`fn(job)`) behind the extraction lane, never in front of it."""
    global _CTHREAD
    job = {**job, "gen": _GEN, "_fn": fn, "home": _home()}
    with _THREAD_LOCK:
        if _CTHREAD is None or not _CTHREAD.is_alive():
            _CTHREAD = threading.Thread(target=_cloop, name="cg-conductor", daemon=True)
            _CTHREAD.start()
    _CQ.put(job)


def _cloop() -> None:
    while True:
        job = _CQ.get()
        try:
            if job.get("gen") != _GEN:
                continue
            _CBUSY.set()
            job["_fn"](job)
        except Exception:
            _log.warning("local-model pass failed unexpectedly", exc_info=True)
        finally:
            _CBUSY.clear()
            _CQ.task_done()
