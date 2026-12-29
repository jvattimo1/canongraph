"""Zero-dependency embedded LogStore on stdlib sqlite3.

The LogStore implementation. The migration list in log_base is authored in Postgres dialect
and translated to SQLite at runtime (see _sqlite_ddl) rather than forked, so a schema change
lands in one place.

Concurrency: one shared connection (check_same_thread=False) in autocommit mode
(isolation_level=None). Intra-process writers serialize on self._lock (via
write_lock()); cross-process serialization is provided by explicit BEGIN IMMEDIATE
plus a busy_timeout in each write method (proven in spikes/sqlite_lock_spike.py).
JSONB columns (payload/properties/links) are stored as TEXT JSON and round-tripped
with json.dumps(sort_keys=True)/json.loads so callers see Python dict/list, matching
Postgres' jsonb decoding.
"""
import hashlib
import json
import logging
import os
import re
import sqlite3
import threading
import weakref
from contextlib import contextmanager
from typing import List, Dict, Any, Optional, Set

from .. import bgpriority as bgp
from .kinds import dispatch, forces_full_replay
from .log_base import (
    LogStoreBase, WriteLockTimeout, _MIGRATIONS, _DATA_MIGRATIONS, SCHEMA_VERSION, _REQUIRED_TABLES,
    _chunk_offsets, _chunk_site, fold_entity_properties, default_confidence_floor,
    evidence_doc_like_patterns)

_log = logging.getLogger("canongraph")


def _monotonic() -> float:
    import time
    return time.monotonic()

# SQLite reports lock contention as OperationalError with SQLITE_BUSY / SQLITE_LOCKED. Both mean
# "another writer holds the database", which is the same condition WriteLockTimeout already names
# for the intra-process lock — and the only condition the server's busy -> 429/503 mapping handles.
_LOCK_ERRNOS = frozenset({5, 6})            # SQLITE_BUSY, SQLITE_LOCKED
# Python <3.11 has no sqlite_errorcode; SQLite's wording for these two codes is stable.
_LOCK_MESSAGES = ("database is locked", "database table is locked", "database schema is locked")

# `ALTER TABLE t ADD COLUMN IF NOT EXISTS c ...` — valid Postgres, a SYNTAX ERROR in SQLite (there
# is no IF NOT EXISTS clause on ADD COLUMN in any SQLite release; verified on 3.50.4). The old
# translation stripped the clause and leaned on the version gate for re-runnability, which is
# exactly what broke when the gate and the DDL landed in two different transactions (G3-I4). We
# now honor the clause's SEMANTICS instead of deleting it: check the column, then skip or add.
_ADD_COLUMN_IF_NOT_EXISTS = re.compile(
    r"^ALTER\s+TABLE\s+(?P<table>[A-Za-z_]\w*)\s+ADD\s+(?:COLUMN\s+)?IF\s+NOT\s+EXISTS\s+"
    r"(?P<column>[A-Za-z_]\w*)\s+(?P<rest>.+)$",
    re.IGNORECASE | re.DOTALL)

# A line comment is not a statement; executing one raises. Used only to drop comment-only tails.
_SQL_LINE_COMMENT = re.compile(r"--[^\n]*")


def busy_timeout_ms() -> int:
    """How long a write waits for another connection's write to finish (`CG_SQLITE_BUSY_MS`,
    default 5000). cg29: the desktop engine raises it (desktop/sidecar.py) because its worker
    processes write the same memory — a person's accept must wait for a worker's projection, not
    fail; the workers raise it further (bgworker.main)."""
    try:
        return max(100, int(os.getenv("CG_SQLITE_BUSY_MS", "5000")))
    except ValueError:
        return 5000


def _env_num(name: str, default: float) -> float:
    try:
        v = float(os.getenv(name, "") or default)
        return v if v >= 0 else default
    except ValueError:
        return default


# cg157 — THE JOURNAL. In WAL mode the -wal file is only rewound from its start when a checkpoint
# has copied every frame back AND no reader is still on a snapshot that uses it. Each read here
# ends (autocommit, fetchall), but during a long import the engine's per-thread readers, the two
# lane workers and the health monitor read so often that their read transactions OVERLAP: there
# is never a moment with no reader in the journal, so SQLite's own PASSIVE checkpoints copy
# frames but never rewind, and the file grows for as long as the import runs (4.7 GB seen).
# Measured on an invented store (docs/cg2/EXTRACT_PERF.md, section 9): one writer alone keeps the
# journal at 4 MB; with three overlapping slow readers it passed 890 MB in 11 s.
#
# So the writer, at safe points (after a commit, and at each document boundary in the lane
# workers): a PASSIVE checkpoint at most every `CG_WAL_CHECKPOINT_S` (30 s), and a TRUNCATE when
# the journal passes `CG_WAL_TRUNCATE_MB` (256 MB). TRUNCATE takes the write lock and waits for
# the readers already in the journal to finish (new readers then read the database file only, so
# they do not hold it up), at most `CG_WAL_TRUNCATE_WAIT_MS` (3 s) — a busy result is simply tried
# again at the next safe point. `journal_size_limit` (`CG_WAL_SIZE_LIMIT_MB`, 64 MB) trims the file
# whenever SQLite rewinds it on its own.
def journal_size_limit_bytes() -> int:
    return int(_env_num("CG_WAL_SIZE_LIMIT_MB", 64) * 1024 * 1024)


def _is_lock_error(exc: sqlite3.OperationalError) -> bool:
    """True when this OperationalError is lock contention (SQLITE_BUSY/SQLITE_LOCKED) rather than
    a real error. Prefers the numeric error code (exact, Python 3.11+) and only falls back to the
    message text when the attribute is absent, so an unrelated OperationalError is never remapped."""
    code = getattr(exc, "sqlite_errorcode", None)
    if code is not None:
        return code in _LOCK_ERRNOS
    text = str(exc).lower()
    return any(m in text for m in _LOCK_MESSAGES)


def _split_sql_statements(script: str) -> List[str]:
    """Split a multi-statement DDL script into individual statements.

    We cannot use sqlite3.Connection.executescript for migrations: it COMMITs any open transaction
    before running the script, so the DDL and the version stamp could not share one transaction —
    the two-transaction split that G3-I4 is about. sqlite3.complete_statement does the tokenizing,
    so a ';' inside a string literal or a '--' comment does not split a statement."""
    statements: List[str] = []
    buf = ""
    for line in script.splitlines(keepends=True):
        buf += line
        if sqlite3.complete_statement(buf):
            statements.append(buf.strip())
            buf = ""
    if buf.strip():
        statements.append(buf.strip())
    # Drop fragments that are only comments/whitespace (a trailing comment line in a future
    # migration would otherwise be handed to execute() as if it were SQL).
    return [s for s in statements if _SQL_LINE_COMMENT.sub("", s).strip(" \t\r\n;")]


# Interrogatives and auxiliaries a question carries that the linker's name-stopword list does not.
_FTS_STOP = frozenset("""is are was were be been being do does did has have had how what which who
whom whose why when where can could should would will shall may might must about into from over
there their this that these those it its of in on at to for with by an a the and or""".split())


def _decode_extraction_meta(raw) -> Dict[str, Any]:
    """Decode the document row's TEXT-JSON `extraction_meta` to a dict, matching the shape
    Postgres' JSONB column already returns (Task 7). Tolerant on purpose: a row written before the
    v9 migration reads back as NULL, and a hand-edited/corrupt value must degrade to "nothing was
    reported" rather than break every document read — the column is advisory metadata, never the
    document's content."""
    if isinstance(raw, dict):
        return raw
    if not raw:
        return {}
    try:
        val = json.loads(raw)
    except (TypeError, ValueError):
        return {}
    return val if isinstance(val, dict) else {}


def _decode_event_payload(ev: dict) -> dict:
    """Adapt an event row for kinds.dispatch(): SQLite stores `payload` as TEXT JSON (Postgres'
    jsonb decodes automatically, so only this backend needs this). Returns a copy — `ev` itself
    (already a plain dict via `dict(row)`) is left untouched."""
    dec_ev = dict(ev)
    dec_ev["payload"] = json.loads(ev["payload"])
    return dec_ev


def _end_read(conn) -> None:
    """cg157: a read connection leaves its block with no read transaction: an explicit BEGIN a
    caller left open is rolled back (a read connection never writes). A reader left in the
    journal keeps SQLite from rewinding it — see `journal_size_limit_bytes`."""
    try:
        if conn.in_transaction:
            conn.execute("ROLLBACK")
    except sqlite3.Error:
        pass


class _ReadHandle:
    """A read-only connection owned by one thread (cg48). A plain sqlite3.Connection cannot be
    weakly referenced, so the store tracks these: the connection closes with its thread (the
    thread-local drops the handle) or with the store, whichever is first - a test suite that
    opens hundreds of stores must not run out of file descriptors."""
    __slots__ = ("conn", "lock", "retired", "__weakref__")

    def __init__(self, conn):
        self.conn = conn
        # held for every use of `conn` (cg48 fix round): closing a sqlite3 connection while another
        # thread is executing on it crashes the interpreter, so `retire` closes it only when idle
        self.lock = threading.RLock()
        self.retired = False

    def retire(self):
        """Close now if idle; else the thread using it closes it when its read ends."""
        self.retired = True
        if self.lock._is_owned():
            return                       # this very thread is reading on it: it closes at the end
        if self.lock.acquire(blocking=False):
            try:
                self.close()
            finally:
                self.lock.release()

    def close(self):
        try:
            self.conn.close()
        except (sqlite3.Error, RuntimeError):
            pass

    def __del__(self):
        self.close()


READERS_BY_DEFAULT = [False]     # see `_readers_on`


class _SnapBox:
    """cg276: `snapshot()`'s connection, shared by the thread that opened the block and whichever
    thread ends it (see `snapshot`)."""
    __slots__ = ("conn", "lock")

    def __init__(self):
        self.conn = None
        self.lock = threading.RLock()


def _read_only(*a, **k):
    raise TypeError("a shared lean row is read-only, payload included: copy what you change "
                    "(dict(row), dict(payload), list(...)) before changing it")


class _FrozenDict(dict):
    """cg267 (test hook): a dict of a shared lean row's payload, at any depth, that refuses to
    change. A copy (`dict(x)`, `copy.copy`, `copy.deepcopy`, pickle) is a plain, changeable dict."""
    __slots__ = ()
    __setitem__ = __delitem__ = update = pop = popitem = clear = setdefault = __ior__ = _read_only

    def __copy__(self):
        return dict(self)

    def __deepcopy__(self, memo):
        import copy
        return {copy.deepcopy(k, memo): copy.deepcopy(v, memo) for k, v in self.items()}

    def __reduce_ex__(self, proto):
        return (dict, (dict(self),))


class _FrozenList(list):
    """cg267 (test hook): a list inside a shared lean row's payload that refuses to change."""
    __slots__ = ()
    __setitem__ = __delitem__ = append = extend = insert = remove = pop = clear = sort = \
        reverse = __iadd__ = __imul__ = _read_only

    def __copy__(self):
        return list(self)

    def __deepcopy__(self, memo):
        import copy
        return [copy.deepcopy(v, memo) for v in self]

    def __reduce_ex__(self, proto):
        return (list, (list(self),))


def _deep_frozen(v):
    if isinstance(v, (_FrozenDict, _FrozenList)):
        return v
    if isinstance(v, dict):
        return _FrozenDict({k: _deep_frozen(x) for k, x in v.items()})
    if isinstance(v, list):
        return _FrozenList([_deep_frozen(x) for x in v])
    return v


class _FrozenRow(_FrozenDict):
    """cg263 (test hook, see `SqliteLogStore._freeze_lean_rows`): a row that refuses to change.
    cg267: and so does everything inside it (the payload and every dict and list nested in it):
    the payloads are shared as much as the rows are."""
    __slots__ = ()

    @classmethod
    def of(cls, r):
        return r if isinstance(r, cls) else cls({k: _deep_frozen(v) for k, v in r.items()})


class SqliteLogStore(LogStoreBase):
    """SQLite-backed event log + materialized state (embedded, zero dependencies)."""

    def __init__(self, path, resolution=None, *, entity_types=None, relationships=None,
                 personal_names=None, property_synonyms=None, rel_synonyms=None,
                 entity_properties=None, rel_properties=None,
                 entity_enums=None, rel_enums=None,
                 type_ids=None, retired_types=None, coercions=None):
        # Shared identity/topology state lives on LogStoreBase so every backend derives
        # keys, canonicalizes vocabulary, and validates events identically.
        self._init_identity(resolution, entity_types, relationships,
                            personal_names=personal_names,
                            property_synonyms=property_synonyms, rel_synonyms=rel_synonyms,
                            entity_properties=entity_properties, rel_properties=rel_properties,
                            entity_enums=entity_enums, rel_enums=rel_enums,
                            type_ids=type_ids, retired_types=retired_types, coercions=coercions)
        self.db_path = path
        self._conn = sqlite3.connect(path, isolation_level=None, check_same_thread=False)
        self._conn.row_factory = sqlite3.Row
        self._conn.execute("PRAGMA journal_mode=WAL")
        self._conn.execute(f"PRAGMA busy_timeout={busy_timeout_ms()}")
        self._conn.execute(f"PRAGMA journal_size_limit={journal_size_limit_bytes()}")
        self._conn.execute("PRAGMA foreign_keys=ON")
        self._ckpt_at = _monotonic()     # cg157: the last timed checkpoint (first one a period in)
        self._ckpt_last: Optional[Dict[str, Any]] = None
        # Data-at-rest hardening: zero the content of freed pages on delete so a redacted
        # document's plaintext isn't left readable in slack space. This is hardening, NOT proof
        # of unrecoverability (WAL, SSD wear-leveling, backups, OS caches remain) — see SECURITY.md.
        self._conn.execute("PRAGMA secure_delete=ON")
        # RLock (not Lock): write paths call read helpers internally on the same thread
        # (e.g. current_entities()/query() from within a write's own logic), so the guard must be
        # reentrant or a writer would deadlock acquiring a lock it already holds. Serializes the
        # ONE shared connection against real concurrent reader threads (see query()/_transaction()).
        self._lock = threading.RLock()
        # cg48 - READ CONNECTIONS. The one shared connection above is serialised by `_lock`, so every
        # read in the process queued behind any other read or write: measured on a copy of a real
        # memory during an 8-document import, a trivial document-list read waited 11-20 s behind the
        # background threads that decode the whole log / read every relationship (each holding the
        # lock for seconds), and the Graph tab and search stalled the same way. SQLite in WAL mode
        # lets any number of readers run beside the one writer, so a SELECT that is not part of this
        # thread's own write transaction runs on a read-only connection of its own (one per thread),
        # never touching `_lock`. Reads made while this thread holds the lock (inside a write, or
        # `read_events`' memo) still use the shared connection and see the write's own changes.
        self._readers = threading.local()
        self._snap = threading.local()   # cg273: `snapshot()`'s connection, per thread
        self._all_read_conns = weakref.WeakSet()
        self._sig_lock = threading.Lock()
        self._sig_conn = None
        self._rsig_memo = None
        self._readers_closed = False     # close_readers(): this store opens no more of them

    # ---- schema / migrations -------------------------------------------------

    @staticmethod
    def _sqlite_ddl(pg_ddl: str) -> str:
        """Translate a Postgres migration's DDL to the SQLite dialect. Case-sensitive,
        ordered replacements: the more specific patterns run before the generic ones."""
        replacements = [
            # NOTE: `ADD COLUMN IF NOT EXISTS` is deliberately NOT stripped here (G3-I4/D2). It is
            # the clause that makes a migration re-runnable, and dropping it is what turned an
            # interrupted migration into a permanently unopenable store. SQLite has no such
            # syntax, so _exec_ddl_statement honors it by checking the column instead.
            ("BIGSERIAL PRIMARY KEY", "INTEGER PRIMARY KEY AUTOINCREMENT"),
            ("TIMESTAMPTZ NOT NULL DEFAULT now()", "TEXT NOT NULL DEFAULT (datetime('now'))"),
            ("TIMESTAMPTZ", "TEXT"),
            ("BOOLEAN NOT NULL DEFAULT false", "INTEGER NOT NULL DEFAULT 0"),
            ("'{}'::jsonb", "'{}'"),
            ("'[]'::jsonb", "'[]'"),
            ("JSONB", "TEXT"),
            ("BIGINT", "INTEGER"),
        ]
        out = pg_ddl
        for old, new in replacements:
            out = out.replace(old, new)
        return out

    def init_schema(self):
        """Bring the database schema up to SCHEMA_VERSION (idempotent), then bring the keyword
        projection to its current row shape — at OPEN, so an upgraded memory's stale index is
        detected (and the projection watermark reset for a rebuild) before anything reads it."""
        self.migrate()
        self._ensure_kw_table()
        self._ensure_rewrite_counter()
        self._ensure_read_indexes()
        self._ensure_record_tables()

    def _ensure_record_tables(self) -> None:
        """Graph 2.0 B3: the table-record projection exists from open, so an in-place merge and a
        full rebuild leave the same set of tables. A database we may not alter goes without."""
        try:
            from ..tabular.records import ensure_schema
            with self._lock:
                ensure_schema(self._conn)
        except sqlite3.Error:
            pass

    # name -> DDL. Every one is additive (an older app ignores it) and built once, at open.
    _READ_INDEXES = (
        # cg31: the review queue reads each row's creation scores and the model's advice straight
        # off the log by proposal id (`proposal_scores`, `proposal_advice`), and the conflicts view
        # its resolutions by kind — each a FULL scan of the log without it (0.45 s per 400 ids on a
        # 50,000-event memory, several per page; 0.004 s with it).
        ("event_log_kind_pid_idx",
         "CREATE INDEX IF NOT EXISTS event_log_kind_pid_idx ON event_log "
         "(kind, json_extract(payload, '$.proposal_id'))"),
        # cg38: the dossier finds an entity by (type, natural key) — its property confidence, its
        # provenance, the graph's trust lookups — and `entity` is keyed only by entity_id, so each
        # was a scan of every entity row.
        # cg290: a document's events (its text, versions, chunks, tables, dates) are found by
        # `kind` and `$.doc_id` in redaction, the table reads, the document dates and the change
        # digest; with only the proposal index each such lookup read every payload of its kind
        # (measured on an invented 1,500-document, 880 MB memory: 40-90 ms each, and a whole-store
        # scan for the digest). One expression index, built once at open for stores that lack it
        # (about 1.5 s there, no rewrite of the log), kept by SQLite inside every append's own
        # transaction. `CREATE INDEX IF NOT EXISTS` is atomic under the write lock, so two engines
        # opening one memory at once build it once.
        ("event_log_kind_doc_idx",
         "CREATE INDEX IF NOT EXISTS event_log_kind_doc_idx ON event_log "
         "(kind, json_extract(payload, '$.doc_id'))"),
        ("entity_type_key_idx",
         "CREATE INDEX IF NOT EXISTS entity_type_key_idx ON entity (entity_type, natural_key)"),
        # the same-content lookup at import ("the same bytes as <document>") asks which documents
        # hold a stored file by its content address; `asset_id` had no index (a scan per lookup).
        ("document_version_asset_idx",
         "CREATE INDEX IF NOT EXISTS document_version_asset_idx ON document_version (asset_id)"),
    )

    def _ensure_read_indexes(self) -> None:
        """Create the read indexes above that are missing. A database we may not alter goes
        without."""
        try:
            with self._lock:
                have = {r[0] for r in self._conn.execute(
                    "SELECT name FROM sqlite_master WHERE type='index'").fetchall()}
                for name, ddl in self._READ_INDEXES:
                    if name not in have:
                        self._conn.execute(ddl)
        except sqlite3.Error:
            pass

    def _ensure_rewrite_counter(self) -> None:
        """cg29: a counter every in-place UPDATE or DELETE of `event_log` bumps (two triggers), in
        whichever process makes it. The log signature carries it, so a derived cache keyed on the
        signature — the decoded `read_events`, the autonomy fold, the conflicts index — sees a
        redaction's evidence edit or a purge even when head and count happen to match. Appends
        do not fire it. A database we may not alter simply goes without (signature count 0)."""
        try:
            with self._lock:
                have = {r[0] for r in self._conn.execute(
                    "SELECT name FROM sqlite_master WHERE name IN ('log_rewrites', "
                    "'event_log_rewritten', 'event_log_removed')").fetchall()}
                if len(have) == 3:
                    return          # already there: open without taking the write lock
                self._conn.execute("CREATE TABLE IF NOT EXISTS log_rewrites (id INTEGER PRIMARY "
                                   "KEY CHECK (id = 1), n INTEGER NOT NULL)")
                self._conn.execute("INSERT OR IGNORE INTO log_rewrites (id, n) VALUES (1, 0)")
                for name, op in (("event_log_rewritten", "UPDATE"),
                                 ("event_log_removed", "DELETE")):
                    self._conn.execute(
                        f"CREATE TRIGGER IF NOT EXISTS {name} AFTER {op} ON event_log BEGIN "
                        "UPDATE log_rewrites SET n = n + 1 WHERE id = 1; END")
        except sqlite3.Error:
            pass

    def _column_exists(self, table: str, column: str) -> bool:
        """Whether `table` already has `column`. Both identifiers come from our own migration DDL
        and are matched by an [A-Za-z_]\\w* regex before reaching here, so the f-string is safe
        (PRAGMA table_info takes no bound parameters)."""
        rows = self._conn.execute(f"PRAGMA table_info({table})").fetchall()
        return any(r["name"] == column for r in rows)

    def _exec_ddl_statement(self, stmt: str) -> None:
        """Execute ONE translated migration statement, implementing Postgres' `ADD COLUMN IF NOT
        EXISTS` semantics that SQLite has no syntax for: if the column is already there, this is a
        no-op instead of `duplicate column name`. That is what makes an interrupted migration
        recoverable — the DDL half may already be on disk when the version stamp is not."""
        m = _ADD_COLUMN_IF_NOT_EXISTS.match(stmt.strip())
        if m is None:
            self._conn.execute(stmt)
            return
        if self._column_exists(m.group("table"), m.group("column")):
            return
        self._conn.execute(
            f"ALTER TABLE {m.group('table')} ADD COLUMN {m.group('column')} {m.group('rest')}")

    def _applied_versions(self) -> set:
        """The SET of migration versions recorded as applied — not MAX(). A gap in the ladder is a
        real state (v14's row present, v13's absent => v13's columns missing) and MAX() reported it
        as current, so the ladder skipped the missing migration forever (G3-I4)."""
        rows = self._conn.execute("SELECT version FROM schema_version").fetchall()
        return {r["version"] for r in rows}

    def migrate(self):
        """Apply pending migrations in order, recording each in schema_version.

        Each migration's DDL **and** its version stamp run inside ONE BEGIN IMMEDIATE/COMMIT
        (SQLite has transactional DDL; verified: an ALTER rolled back leaves the column absent), so
        a crash can no longer leave the columns present with the version unrecorded — the state
        that used to brick the store permanently (G3-I4/D2). This is why executescript is not used:
        it COMMITs any open transaction before running, which is precisely that split.

        Recovery is belt-and-suspenders on top: a store ALREADY in the half-migrated state (written
        by an older build) re-runs the migration, and `ADD COLUMN IF NOT EXISTS` is honored rather
        than stripped, so the existing columns are skipped instead of raising `duplicate column
        name`. Serialized intra-process by write_lock()."""
        with self.write_lock(), self._busy_as_timeout():
            self._conn.execute(
                "CREATE TABLE IF NOT EXISTS schema_version ("
                "version INTEGER PRIMARY KEY, applied_at TEXT NOT NULL DEFAULT (datetime('now')))")
            applied = self._applied_versions()
            for version, ddl in _MIGRATIONS:
                if version in applied:
                    continue
                with self._transaction():
                    for stmt in _split_sql_statements(self._sqlite_ddl(ddl)):
                        self._exec_ddl_statement(stmt)
                    if version in _DATA_MIGRATIONS:
                        self._run_data_migration(version)
                    self._conn.execute(
                        "INSERT OR IGNORE INTO schema_version (version) VALUES (?)", (version,))

    def _run_data_migration(self, version: int) -> None:
        """The data half of a migration, on the migration's own open transaction (caller holds
        it). See `_DATA_MIGRATIONS`."""
        if version == 15:
            self._rekey_legacy_entity_ids(
                lambda sql: [dict(r) for r in self._conn.execute(sql).fetchall()],
                lambda sql, params: self._conn.execute(sql.replace("%s", "?"), params))
        elif version == 18:
            # Existing citations predate the entity-id columns: force the rebuild-on-open that
            # re-derives them (server._catch_up_projection). Only when there is something to fill.
            if self._conn.execute("SELECT 1 FROM assertion_evidence LIMIT 1").fetchone():
                self._conn.execute(
                    "UPDATE projection_state SET last_projected_event_id = 0 WHERE id = 1")

    def schema_version(self) -> int:
        """Highest CONTIGUOUSLY applied migration version (0 if the DB has never been migrated).

        Contiguous, not MAX(version): a database holding v14's row but not v13's is missing v13's
        columns, and MAX() called that "14 — current", so the drift was invisible and the ladder
        never went back for 13 (G3-I4). Reporting the highest UNBROKEN prefix makes the gap show up
        as a lower version, which schema_is_current() then fails and migrate() then repairs.

        A version ABOVE the known ladder (a database written by a NEWER build) is still reported
        as-is, so "database ahead of code" stays detectable exactly as before."""
        try:
            with self._lock, self._busy_as_timeout():
                applied = self._applied_versions()
        except Exception:
            return 0
        ahead = [v for v in applied if v > SCHEMA_VERSION]
        if ahead:
            return max(ahead)
        current = 0
        for version, _ddl in _MIGRATIONS:
            if version not in applied:
                break
            current = version
        return current

    def schema_is_current(self) -> bool:
        """True only if the recorded version matches AND every required table exists."""
        return self.schema_version() == SCHEMA_VERSION and self._required_tables_present()

    def _required_tables_present(self) -> bool:
        try:
            placeholders = ",".join("?" for _ in _REQUIRED_TABLES)
            rows = self.query(
                f"SELECT name FROM sqlite_master WHERE type='table' AND name IN ({placeholders})",
                tuple(_REQUIRED_TABLES))
        except Exception:
            return False
        return _REQUIRED_TABLES.issubset({r["name"] for r in rows})

    # ---- query helper --------------------------------------------------------

    def query(self, sql: str, params: tuple = ()) -> List[Dict[str, Any]]:
        """Internal helper: accept Postgres-style %s placeholders (translated to ?),
        execute, and return a list of plain dicts so callers see the same row shape as
        Postgres' dict_row. JSON columns are still raw TEXT here — the typed read methods
        (read_events / current_*) decode them.

        This is the read choke point for the store, so it's guarded by the same RLock the write
        path (_transaction()) uses — the fix for the SQLite half of the embedded concurrency race
        (a concurrent reader could otherwise observe the shared connection mid BEGIN IMMEDIATE/
        COMMIT). RLock reentry: a write path that calls query() internally (e.g. current_entities())
        while already holding the lock via _transaction()/write_lock() just re-acquires, no deadlock."""
        bgp.yield_to_foreground()
        bgp.stand_aside_for_tool(self._lock._is_owned())
        box = getattr(getattr(self, "_snap", None), "box", None)
        if box is not None and box.conn is not None and not self._lock._is_owned():
            head = sql.lstrip()[:7].lower()
            if head.startswith("select") or head.startswith("with"):
                with box.lock:
                    if box.conn is not None:     # cg276: ended (on another thread) meanwhile
                        cur = box.conn.execute(sql.replace("%s", "?"), params)
                        return [dict(r) for r in cur.fetchall()]
        if self._reads_off_lock(sql):
            # a foreground read is "waiting" for the interpreter the way it used to wait for the
            # lock: marked background threads step aside while one runs (bgpriority.py)
            fg_read = not bgp.is_background()
            if fg_read:
                bgp.entering()
            try:
                with self._read_session() as conn, self._busy_as_timeout():
                    cur = conn.execute(sql.replace("%s", "?"), params)
                    return [dict(r) for r in cur.fetchall()]
            except sqlite3.ProgrammingError:
                if not self._readers_closed:
                    raise
                # close_readers() ran under this read (the store was dropped by a memory switch):
                # answer it on the shared connection below, as a store without readers does
            finally:
                if fg_read:
                    bgp.leaving()
        fg = not bgp.is_background()
        if fg:
            bgp.entering()
        try:
            self._lock.acquire()
        finally:
            if fg:
                bgp.leaving()
        try:
            with self._busy_as_timeout():
                cur = self._conn.execute(sql.replace("%s", "?"), params)
                if cur.description is None:
                    return []
                return [dict(r) for r in cur.fetchall()]
        finally:
            self._lock.release()

    # ---- read connections (cg48) ---------------------------------------------

    def _readers_on(self) -> bool:
        """On in the desktop engine (CG_EXTRACTION_MODE=process: an API process serving the app
        beside worker processes - where reads queued behind each other) and in an AI app's connector
        (`READERS_BY_DEFAULT`, set by `serve`: its parallel calls and its background jobs queued the
        same way), off elsewhere (the CLI, tests: one connection per store). CG_STORE_READERS=1/0 forces."""
        if self._readers_closed:
            return False
        v = os.environ.get("CG_STORE_READERS", "").strip().lower()
        if v in ("0", "off", "false", "no"):
            return False
        if v not in ("1", "on", "true", "yes") and not READERS_BY_DEFAULT[0] and \
                (os.environ.get("CG_EXTRACTION_MODE") or "").strip().lower() != "process":
            return False
        return bool(self.db_path) and self.db_path != ":memory:" and not str(self.db_path).startswith("file::memory")

    def _reads_off_lock(self, sql: str) -> bool:
        """A plain SELECT, from a thread that is not inside this store's write lock, on a file."""
        if not self._readers_on():
            return False
        head = sql.lstrip()[:7].lower()
        if not (head.startswith("select") or head.startswith("with")):
            return False
        return not self._lock._is_owned()

    def _new_read_connection(self):
        c = sqlite3.connect(self.db_path, isolation_level=None, check_same_thread=False)
        c.row_factory = sqlite3.Row
        c.execute(f"PRAGMA busy_timeout={busy_timeout_ms()}")
        c.execute("PRAGMA query_only=ON")
        return c

    def _read_handle(self):
        h = getattr(self._readers, "h", None)
        if h is None or h.retired:
            if self._readers_closed:     # closed under this call: never open a connection to leak
                raise sqlite3.ProgrammingError("this store's read connections are closed")
            h = self._readers.h = _ReadHandle(self._new_read_connection())
            self._all_read_conns.add(h)      # weak: a finished thread's connection goes with it
        return h

    @contextmanager
    def _read_session(self):
        """This thread's read connection, held (not closable by `close_readers`) for the block."""
        h = self._read_handle()
        with h.lock:
            if h.retired:
                h.close()
                raise sqlite3.ProgrammingError("this store's read connections are closed")
            try:
                yield h.conn
            finally:
                if h.retired:            # retired while we read: we are the last user
                    h.close()
                else:
                    _end_read(h.conn)

    def read_connection(self):
        """This thread's read connection, or None (see `read_session`, which callers should use: a
        connection taken here is not held against `close_readers`)."""
        if not self._readers_on() or self._lock._is_owned():
            return None
        return self._read_handle().conn

    @contextmanager
    def snapshot(self):
        """cg273: every plain SELECT this thread sends through `query` inside the block reads ONE
        moment of the database: a read-only connection of its own, in one read transaction that
        starts at the first SELECT and ends with the block. For a computation that reads a table a
        page at a time and must not see a commit of another connection between two pages (a
        replay renumbers rowids). WAL: writers commit beside it; a checkpoint cannot pass it until
        the block ends, so keep blocks short. Nested blocks share the outer one; a read made while
        this thread holds the write lock still sees its own write (the shared connection). A store
        with no file (in memory) has one connection and nothing to snapshot.

        cg276: the block's end may run on ANOTHER thread (a generator holding it closed or
        collected there), so the connection sits in a box shared by both: the end empties the box
        for the thread that opened it, and its lock keeps the connection from being closed under a
        statement still running on it. Do not yield to unrelated code inside the block: until it
        ends, every SELECT of this thread reads the snapshot."""
        snap = getattr(self, "_snap", None)
        path = str(self.db_path or "")
        cur_box = getattr(snap, "box", None) if snap is not None else None
        if snap is None or (cur_box is not None and cur_box.conn is not None) or not path or \
                path == ":memory:" or path.startswith("file::memory"):
            yield
            return
        conn = sqlite3.connect(self.db_path, isolation_level=None, check_same_thread=False)
        box = _SnapBox()
        try:
            conn.row_factory = sqlite3.Row
            conn.execute(f"PRAGMA busy_timeout={busy_timeout_ms()}")
            conn.execute("PRAGMA query_only=ON")
            conn.execute("BEGIN")
            box.conn = conn
            snap.box = box
            yield
        finally:
            with box.lock:
                box.conn = None
                if getattr(snap, "box", None) is box:
                    snap.box = None
                try:
                    conn.execute("ROLLBACK")
                except sqlite3.Error:
                    pass
                conn.close()

    @contextmanager
    def read_session(self):
        """A read-only connection for the calling thread (never the shared one) for the block, or
        None when this store has none (in-memory, or CG_STORE_READERS=0, or the caller is inside
        the write lock). For callers that run several SELECTs of their own (the health report)."""
        if not self._readers_on() or self._lock._is_owned():
            yield None
            return
        with self._read_session() as conn:
            yield conn

    def data_version(self) -> Optional[int]:
        """`PRAGMA data_version` of a connection of its own: moves whenever ANY other connection
        (this process's writer, or another process) commits. No store lock."""
        if not self._readers_on():
            return None
        with self._sig_lock:
            if self._sig_conn is None:
                self._sig_conn = self._new_read_connection()
            return int(self._sig_conn.execute("PRAGMA data_version").fetchone()[0])

    # cg48 fix round (C1/M2): the signature is ONE statement (one WAL snapshot), and it carries the
    # two projection watermarks. An in-process write is two commits - the log append, then the
    # materialization/projection - and an off-lock reader can land between them: the log already
    # says "head N" while the projection tables still lack event N. Keyed on the log alone, a cache
    # built in that gap was stored under the FINAL signature and served until the log moved again
    # (an accepted finding stayed in Needs you). With the watermarks in it, the gap has a signature
    # of its own that the finished write never repeats. Read in one statement so a rewrite or a
    # materialization between two reads can never yield a hybrid that no state ever had.
    _SIG_SQL = ("SELECT COALESCE(MAX(event_id), 0), COUNT(*), "
                "COALESCE((SELECT n FROM log_rewrites WHERE id = 1), 0), "
                "COALESCE((SELECT last_materialized_event_id FROM projection_state WHERE id = 1), 0), "
                "COALESCE((SELECT last_projected_event_id FROM projection_state WHERE id = 1), 0) "
                "FROM event_log")
    _SIG_SQL_NO_REWRITES = (
        "SELECT COALESCE(MAX(event_id), 0), COUNT(*), 0, "
        "COALESCE((SELECT last_materialized_event_id FROM projection_state WHERE id = 1), 0), "
        "COALESCE((SELECT last_projected_event_id FROM projection_state WHERE id = 1), 0) "
        "FROM event_log")

    @classmethod
    def _sig_row(cls, conn):
        """`(head, count, rewrites, materialized watermark, projected watermark)` in ONE statement."""
        try:
            row = conn.execute(cls._SIG_SQL).fetchone()
        except sqlite3.OperationalError as exc:
            if "no such table" not in str(exc) or "log_rewrites" not in str(exc):
                raise
            row = conn.execute(cls._SIG_SQL_NO_REWRITES).fetchone()
        return tuple(int(v or 0) for v in row)

    def _log_signature_unlocked(self):
        """`log_signature` on the signature connection: the same tuple, no store lock."""
        with self._sig_lock:
            if self._sig_conn is None:
                self._sig_conn = self._new_read_connection()
            c = self._sig_conn
            dv = int(c.execute("PRAGMA data_version").fetchone()[0])
            hit = self._rsig_memo
            if hit is not None and hit[0] == dv:
                return hit[1]
            sig = self._sig_row(c)
            self._rsig_memo = (dv, sig)
            return sig

    # ---- transaction helper --------------------------------------------------

    @contextmanager
    def _busy_as_timeout(self):
        """Re-raise SQLite lock contention as WriteLockTimeout (D4, first half).

        Another PROCESS holding the database is the same condition as another THREAD holding
        self._lock: the engine is busy and the caller should retry. Only the intra-process case
        raised WriteLockTimeout, so the cross-process case escaped as a raw
        `sqlite3.OperationalError: database is locked` and bypassed the server's busy -> 429/503
        mapping, surfacing as a hard tool error instead. `busy_timeout=5000` already means this
        only fires after 5s of waiting, so it is a genuine timeout, not a first-try collision.

        Deliberately NARROW: only SQLITE_BUSY/SQLITE_LOCKED are remapped (see _is_lock_error).
        Every other OperationalError — a syntax error, a missing table, a readonly database —
        propagates unchanged. D4 also rules OUT adding a second (flock) lock; this maps the error
        that already happens, it does not change who can write."""
        try:
            yield
        except sqlite3.OperationalError as exc:
            if _is_lock_error(exc):
                raise WriteLockTimeout(f"engine busy: {exc}") from exc
            raise

    @contextmanager
    def _transaction(self):
        """Wrap a write in an explicit BEGIN IMMEDIATE / COMMIT (autocommit mode). On any
        exception the rollback is GUARDED so a rollback failure can't mask the primary error;
        the original exception always propagates. BEGIN IMMEDIATE + busy_timeout is what
        serializes writers across processes.

        Also holds the intra-process RLock for the whole BEGIN/yield/COMMIT-or-ROLLBACK span
        (not just write_lock()'s outer acquire) so a concurrent reader thread can never observe
        the shared connection mid-transaction — belt-and-suspenders with write_lock(); reentrant
        so nesting under an outer write_lock() (the normal case) just re-acquires.

        Wrapped in _busy_as_timeout(): BEGIN IMMEDIATE is where a cross-process writer collision
        surfaces, and it must reach callers as WriteLockTimeout (D4). The mapping sits OUTSIDE the
        rollback guard so the rollback still runs first and the original error is still the cause."""
        with self._lock, self._busy_as_timeout():
            if self._conn.in_transaction:
                # Nested inside `exclusive()`: the outer BEGIN IMMEDIATE already holds SQLite's
                # write lock, so this write joins it as a SAVEPOINT (all-or-nothing on its own,
                # committed with the outer transaction).
                self._conn.execute("SAVEPOINT cg_nested")
                try:
                    yield
                    self._conn.execute("RELEASE SAVEPOINT cg_nested")
                except Exception:
                    try:
                        self._conn.execute("ROLLBACK TO SAVEPOINT cg_nested")
                        self._conn.execute("RELEASE SAVEPOINT cg_nested")
                    except Exception:
                        pass
                    self._memos_after_rollback()
                    raise
                return
            from .. import writegate
            writegate.check()                # cg290: a worker never begins a write in the delete window
            self._conn.execute("BEGIN IMMEDIATE")
            try:
                yield
                self._conn.execute("COMMIT")
            except Exception:
                try:
                    self._conn.execute("ROLLBACK")
                except Exception:
                    pass
                self._memos_after_rollback()
                raise
            self.maybe_checkpoint()          # cg157: a commit is a safe point (no transaction)

    def _memos_after_rollback(self) -> None:
        """s6d review F3: a rollback gives its event ids back, so nothing a per-document memo
        learned under them may be served again. Never raises (the original error propagates)."""
        try:
            from ..docdates import fold as _dfold
            _dfold.forget_all(self)
        except Exception:  # noqa: BLE001
            pass

    @contextmanager
    def exclusive(self):
        """Hold SQLite's WRITE lock (BEGIN IMMEDIATE) for the whole block, so a read-check-append
        sequence is atomic against every other writer — other handles in this process and other
        processes alike (the intra-process RLock only excludes users of THIS handle). Writes made
        inside join the transaction (see `_transaction`); readers are unaffected (WAL). Keep the
        block short: other writers wait on busy_timeout while it is held."""
        with self._transaction():
            yield

    # ---- append / read -------------------------------------------------------

    def append_event(self, kind: str, payload: dict, entity_type: Optional[str] = None,
                     entity_key: Optional[str] = None, source: Optional[str] = None,
                     confidence: Optional[float] = None, verified: bool = False) -> int:
        """Singular convenience wrapper over append_events (matches Store.append_event), so
        callers like server.ingest_document work against the embedded backend unchanged."""
        return self.append_events([{
            "kind": kind, "payload": payload, "entity_type": entity_type,
            "entity_key": entity_key, "source": source, "confidence": confidence,
            "verified": verified}])[0]

    def append_events(self, events: List[Dict[str, Any]], *,
                      canonicalize: bool = True) -> List[int]:
        """Append a batch to the event log atomically (all-or-nothing).

        The whole batch is CANONICALIZED (topology synonym folding + reversed-edge flip,
        Task 3a — so the source-of-truth log stores the canonical vocabulary and replay is a
        pure fold) then validated FIRST (a malformed event raises before any write), then
        every row is inserted inside one BEGIN IMMEDIATE transaction — a failure anywhere
        rolls back so the source-of-truth log is never partially committed.

        `canonicalize=False` stores payloads byte-verbatim — reserved for team-sync import
        (sync.import_segment), whose content-address idem-key dedup requires the stored bytes
        to match the wire bytes exactly; every normal write path keeps the default."""
        rows = []
        for ev in events:
            kind, payload = ev["kind"], ev["payload"]
            et, ek = ev.get("entity_type"), ev.get("entity_key")
            if canonicalize:
                payload = self.canonicalize_payload(kind, et, payload)  # BEFORE validate + idem
            self._validate_event(kind, et, ek, payload)   # raises before any insert
            payload = self._apply_prov(payload, ev)        # fold provenance into payload._prov
            src, conf = ev.get("source"), ev.get("confidence")
            # Idempotency key (Fable #17): a content hash over the payload AS STORED, so a re-append
            # of the same fact (locally or imported from a teammate) hashes identically and
            # dedup-on-import recognizes it. Hashed from the Python payload (not the serialized
            # form) so it matches the Postgres backend byte-for-byte.
            idem = self.event_idem_key(kind, et, ek, payload, src, conf)
            rows.append((kind, et, ek, json.dumps(payload, sort_keys=True), src, conf,
                         1 if ev.get("verified", False) else 0, idem))
        ids: List[int] = []
        with self._transaction():
            for row in rows:
                cur = self._conn.execute(
                    "INSERT INTO event_log (kind, entity_type, entity_key, payload, "
                    "source, confidence, verified, idem_key) VALUES (?,?,?,?,?,?,?,?)", row)
                ids.append(cur.lastrowid)
        return ids

    def redact_document(self, doc_id: str, actor: str = "user") -> int:
        """Physically remove a document from the source-of-truth log (privacy compaction —
        the one deliberate exception to the append-only rule). In ONE transaction: DELETE the
        matching kind='document' events, then append a CONTENTLESS kind='redaction' marker so
        the removal stays auditable WITHOUT retaining any document text. Returns the number of
        document events removed (0 if none matched). Caller holds write_lock()."""
        if not doc_id:
            raise ValueError("redact requires a non-empty doc_id")
        # Graph 2.0 B3: an in-process table plan holds the document's cell values
        (getattr(self, "_cg_table_plans", None) or {}).pop(doc_id, None)
        marker = {"target": doc_id, "actor": actor, "kind": "document"}
        with self._transaction():
            # s6d: the hashes of the document's versions' texts (the keys of the MinHash memo and
            # of `derived/minhash.json`), read BEFORE the version rows go
            try:
                vshas = [r[0] for r in self._conn.execute(
                    "SELECT content_sha256 FROM document_version WHERE doc_id = ?",
                    (doc_id,)).fetchall() if r[0]]
            except Exception:  # noqa: BLE001
                vshas = []
            # cg74 fix I4: what a saved recipe could have copied from the document, read BEFORE
            # the events that hold it go
            rtexts, rnames = [], [doc_id]
            for (pl,) in self._conn.execute(
                    "SELECT payload FROM event_log WHERE kind='document' "
                    "AND json_extract(payload, '$.doc_id') = ?", (doc_id,)).fetchall():
                try:
                    pj = json.loads(pl)
                except ValueError:
                    continue
                rtexts.append(str(pj.get("text") or ""))
                # s6d review F1: a text that never got a version row has a signature too
                if rtexts[-1]:
                    vshas.append(hashlib.sha256(rtexts[-1].encode("utf-8")).hexdigest())
                if pj.get("source"):
                    rnames.append(str(pj["source"]))
            rquotes = [q for (q,) in self._conn.execute(
                "SELECT json_extract(payload, '$.source.quote') FROM event_log WHERE "
                "kind='observation' AND json_extract(payload, '$.source.doc_id') = ?",
                (doc_id,)).fetchall() if isinstance(q, str)]
            cur = self._conn.execute(
                "DELETE FROM event_log WHERE kind='document' "
                "AND json_extract(payload, '$.doc_id') = ?", (doc_id,))
            removed = cur.rowcount
            # Task 4: the chunk events carry the document's TEXT (chunk_text is not a substring
            # slicer, so boundaries cannot be stored as offsets). Purging the `document` events
            # alone would therefore leave the body readable in the log — re-opening the exact leak
            # this method exists to close. Deleted in the SAME transaction, and deliberately NOT
            # counted in `removed`, which stays "document events removed" for every caller.
            self._conn.execute(
                "DELETE FROM event_log WHERE kind IN "
                "('document_version_created', 'chunk_set_created', 'table_extracted', "
                "'document_dated', 'document_typed') "
                "AND json_extract(payload, '$.doc_id') = ?", (doc_id,))
            # Graph 2.0 A4: an observation names its document in source.doc_id, and carries the
            # quoted passage — purged with the document; the full replay it forces drops the row
            # (and un-retires any row of an older source that this one had superseded).
            self._conn.execute(
                "DELETE FROM event_log WHERE kind='observation' "
                "AND json_extract(payload, '$.source.doc_id') = ?", (doc_id,))
            # Graph 2.0 B3: table records carry cell values of the document
            self._conn.execute("DELETE FROM event_log WHERE kind IN ('table_records', 'table_figures') "
                               "AND json_extract(payload, '$.doc_id') = ?", (doc_id,))
            # cg36: a person's family override names the document too
            self._conn.execute(
                "DELETE FROM event_log WHERE kind='family_override' AND EXISTS (SELECT 1 FROM "
                "json_each(payload, '$.doc_ids') WHERE value = ?)", (doc_id,))
            self._purge_evidence_for_document(self._conn, doc_id)
            unmerged = self._purge_merge_evidence(self._conn, doc_id)
            if unmerged:
                marker["unmerged"] = unmerged       # a count only: the record stays contentless
            # Graph 2.0 B2 fix round 1: a table mapping's spec holds header labels (which can be
            # names); it goes with the last document that produced or used it
            from ..tabular.mapping_events import plan_redaction
            mrows = [(r[0], r[1], json.loads(r[2])) for r in self._conn.execute(
                "SELECT event_id, kind, payload FROM event_log WHERE kind IN "
                "('table_mapping', 'table_mapping_used', 'table_mapping_failed')").fetchall()]
            mdel, mupd = plan_redaction(doc_id, mrows)
            for eid in mdel:
                self._conn.execute("DELETE FROM event_log WHERE event_id = ?", (eid,))
            for eid, payload in mupd.items():
                self._conn.execute("UPDATE event_log SET payload = ? WHERE event_id = ?",
                                   (json.dumps(payload, sort_keys=True), eid))
            # Graph 2.0 P1 fix round 1 (C1): the prose-event pass files rows on OTHER documents that
            # quote this one (a deal view's reasons, a CRM-vs-email conflict's cells, a name resolved
            # from this export). Each such record lists its source documents; every version of
            # every such payload in the log is edited here, so no rebuild can bring them back.
            from ..prose_events import redaction_plan
            erows = [(r[0], json.loads(r[1])) for r in self._conn.execute(
                "SELECT event_id, payload FROM event_log WHERE kind = 'table_records' "
                "AND payload LIKE '%ev\\_%' ESCAPE '\\' AND EXISTS (SELECT 1 FROM "
                "json_each(payload, '$.tables') WHERE json_extract(value, '$.sql_name') "
                "LIKE 'ev\\_%' ESCAPE '\\')").fetchall()]
            for eid, payload in redaction_plan(doc_id, erows).items():
                self._conn.execute("UPDATE event_log SET payload = ? WHERE event_id = ?",
                                   (json.dumps(payload, sort_keys=True), eid))
            # cg68: a built output records which document versions it came from; forgetting the
            # document forgets that it was ever a source (the output FILE is the person's to delete)
            self._conn.execute(
                "DELETE FROM event_log WHERE kind='output_built' AND EXISTS (SELECT 1 FROM "
                "json_each(payload, '$.sources') WHERE json_extract(value, '$.doc_id') = ?)", (doc_id,))
            # cg74 (+ fix I4): a recipe run records which document versions it read; forgetting the
            # document forgets that it was ever read, and a saved version whose code, description
            # or parameters name or quote the document is quarantined (codemode/recipes.py)
            from ..codemode import recipes as _recipes
            rrows = []
            for eid, kind, pl in self._conn.execute(
                    "SELECT event_id, kind, payload FROM event_log WHERE kind IN "
                    "('recipe_saved', 'recipe_run', 'recipe_removed') ORDER BY event_id").fetchall():
                try:
                    rrows.append((eid, kind, json.loads(pl)))
                except ValueError:
                    continue

            def _elsewhere(term: str) -> bool:
                return self._conn.execute(
                    "SELECT 1 FROM document WHERE doc_id != ? AND instr(lower(text), ?) > 0 "
                    "LIMIT 1", (doc_id, term.lower())).fetchone() is not None

            try:
                self._conn.execute("SELECT 1 FROM document LIMIT 0")
            except sqlite3.OperationalError:
                _elsewhere = lambda term: False  # noqa: E731 - no projection: withhold more
            # the run CACHE (not events) joins the plan under negative ids
            cached = [(-int(r["event_id"]), _recipes.RUN, r) for r in _recipes.cache_runs(self)]
            rdel, rupd = _recipes.redaction_plan(doc_id, rnames, rtexts, rquotes, _elsewhere,
                                                 rrows + cached)
            cache_del = [-i for i in rdel if i < 0]
            rdel = [i for i in rdel if i > 0]
            rupd = {k: v for k, v in rupd.items() if k > 0}
            for i in range(0, len(rdel), 400):
                part = rdel[i:i + 400]
                self._conn.execute(f"DELETE FROM event_log WHERE event_id IN "
                                   f"({','.join('?' * len(part))})", part)
            for eid, payload in rupd.items():
                self._conn.execute("UPDATE event_log SET payload = ? WHERE event_id = ?",
                                   (json.dumps(payload, sort_keys=True), eid))
            # cg135: a panel version whose title, description, parameters or labels name the document
            # (or hold text found only in it) is quarantined, like a recipe's (panels.py)
            from .. import panels as _panels
            prows = []
            for eid, kind, pl in self._conn.execute(
                    "SELECT event_id, kind, payload FROM event_log WHERE kind IN "
                    "('panel_saved', 'panel_removed', 'panel_proposed', 'panel_proposal_closed') "
                    "ORDER BY event_id").fetchall():
                try:
                    prows.append((eid, kind, json.loads(pl)))
                except ValueError:
                    continue
            for eid, payload in _panels.redaction_plan(doc_id, rnames, rtexts, rquotes,
                                                       _elsewhere, prows).items():
                self._conn.execute("UPDATE event_log SET payload = ? WHERE event_id = ?",
                                   (json.dumps(payload, sort_keys=True), eid))
            # cg92: what a model READ and quoted from the document (reading.py) goes with it:
            # its own card, and every link, disagreement and thing a run recorded with its words
            from .. import reading as _reading
            rd_rows = []
            for eid, kind, pl in self._conn.execute(
                    "SELECT event_id, kind, payload FROM event_log WHERE kind IN (?, ?)",
                    (_reading.RECORDED, _reading.CARD)).fetchall():
                try:
                    rd_rows.append((eid, kind, json.loads(pl)))
                except ValueError:
                    continue
            rd_del, rd_upd = _reading.redaction_plan(doc_id, rd_rows)
            for eid in rd_del:
                self._conn.execute("DELETE FROM event_log WHERE event_id = ?", (eid,))
            for eid, payload in rd_upd.items():
                self._conn.execute("UPDATE event_log SET payload = ? WHERE event_id = ?",
                                   (json.dumps(payload, sort_keys=True), eid))
            # cg162: a briefing judge verdict quotes the cited passages: it goes with the document
            from ..briefing.events import VERDICT as _BV
            for eid, pl in self._conn.execute(
                    "SELECT event_id, payload FROM event_log WHERE kind = ?", (_BV,)).fetchall():
                try:
                    if doc_id in (json.loads(pl).get("doc_ids") or []):
                        self._conn.execute("DELETE FROM event_log WHERE event_id = ?", (eid,))
                except (ValueError, AttributeError):
                    continue
            # cg167: an Overview answer or summary quotes the document: it goes with it
            from ..overview.events import KIND as _OV
            for eid, pl in self._conn.execute(
                    "SELECT event_id, payload FROM event_log WHERE kind = ?", (_OV,)).fetchall():
                try:
                    if doc_id in (json.loads(pl).get("doc_ids") or []):
                        self._conn.execute("DELETE FROM event_log WHERE event_id = ?", (eid,))
                except (ValueError, AttributeError):
                    continue
            # cg64: a ledger line, evidence, verdict or outcome that cites (or names) the document
            # loses its text and that citation; its id and links stay (ledger/events.py)
            from ..ledger import events as _ledger_ev
            lrows = [(r[0], r[1], json.loads(r[2])) for r in self._conn.execute(
                f"SELECT event_id, kind, payload FROM event_log WHERE kind IN "
                f"({_ledger_ev.kinds_sql_list()})").fetchall()]
            for eid, payload in _ledger_ev.redaction_plan(doc_id, lrows).items():
                self._conn.execute("UPDATE event_log SET payload = ? WHERE event_id = ?",
                                   (json.dumps(payload, sort_keys=True), eid))
            self._conn.execute(
                "INSERT INTO event_log (kind, entity_type, entity_key, payload) "
                "VALUES ('redaction', NULL, NULL, ?)",
                (json.dumps(marker, sort_keys=True),))
            # cg77: the rows this document owns leave every read surface NOW, in the same
            # transaction as the log purge -- the full rebuild that follows (inline, or deferred to
            # the background) then only reconciles; no read path can return the text meanwhile.
            self.scrub_documents([doc_id], _in_tx=True)
        # cg74: the recipe run cache's rows that read (or belong to a recipe affected by) the
        # document; a cache, so after the log transaction - a failure here leaves only bookkeeping
        try:
            _recipes.cache_delete(self, cache_del)
        except Exception as exc:  # noqa: BLE001
            logging.getLogger("canongraph").warning(
                "redact: could not purge the recipe run cache (%s)", type(exc).__name__)
        # cg233: and the quote check's kept text of it (autonomy/independence.py), after the
        # transaction, so a read between the two cannot keep it again
        try:
            from ..autonomy.independence import forget_text
            forget_text(self, doc_id, vshas)
        except Exception:  # noqa: BLE001 - the cache is rebuilt without it on the next read
            self.__dict__.pop("_autonomy_sources", None)
        # s6c: and what the families and dates computes remember of it (dates with their evidence,
        # its names and numbers)
        try:
            from ..families.fold import forget_doc as _forget_memo
            _forget_memo(self, doc_id)
        except Exception:  # noqa: BLE001
            self.__dict__.pop("_families_doc_memo", None)
            self.__dict__.pop("_docdates_doc_memo", None)
        # cg65 (C2): the ledger payloads were rewritten in place; this process's folded copy goes
        from ..ledger.fold import invalidate as _ledger_invalidate
        _ledger_invalidate(self)
        # ... and the curator cache's copy of its verbatim quotes (curator.sqlite beside the log)
        try:
            from ..prose_events import purge_cache
            purge_cache(os.path.dirname(os.path.abspath(self.db_path)), doc_id)
        except Exception as exc:  # noqa: BLE001 -- the log is already clean; say so, don't undo it
            logging.getLogger("canongraph").warning(
                "redact: could not purge the event cache (%s)", type(exc).__name__)
        return removed

    def rewrite_payloads(self, updates: Dict[int, Dict[str, Any]]) -> int:
        """cg64: replace the payloads of specific events in ONE transaction — the ledger's scrub
        on an origin purge (ledger/events.purge_plan), the same sanctioned in-place edit redaction
        makes. The rewrite counter's trigger moves, so every cache keyed on the log signature sees
        it. Caller holds write_lock()."""
        if not updates:
            return 0
        with self._transaction():
            for eid, payload in updates.items():
                self._conn.execute("UPDATE event_log SET payload = ? WHERE event_id = ?",
                                   (json.dumps(payload, sort_keys=True), int(eid)))
        from ..ledger.fold import invalidate as _ledger_invalidate
        _ledger_invalidate(self)                      # cg65 (C2)
        return len(updates)

    def _purge_merge_evidence(self, conn, doc_id: str) -> int:
        """cg80 review I9: an AUTOMATIC merge (self-resolve, `via: names_folded`) cites the
        document that justified it. On redaction its spans in that document go; a merge left with
        no evidence is UNMERGED (its event removed — the full rebuild after a redaction brings the
        two records back), and the next self-resolve pass re-judges the pair on the documents
        that remain (a legal form merges again, a statement only that document made does not).
        Its `names_folded` record drops the pair and the spans. Returns how many were unmerged."""
        pats = evidence_doc_like_patterns(doc_id)
        ors = " OR ".join(["payload LIKE ?"] * len(pats))
        gone: Set[int] = set()
        for r in conn.execute("SELECT event_id, payload FROM event_log WHERE kind = 'merge' "
                              f"AND ({ors})", tuple(pats)).fetchall():
            payload = json.loads(r["payload"])
            if payload.get("via") != "names_folded":
                continue
            spans = payload.get("evidence") or []
            kept = [x for x in spans if not isinstance(x, dict) or x.get("doc_id") != doc_id]
            if len(kept) == len(spans):
                continue
            if not kept:
                conn.execute("DELETE FROM event_log WHERE event_id = ?", (r["event_id"],))
                gone.add(int(r["event_id"]))
            else:
                payload["evidence"] = kept
                conn.execute("UPDATE event_log SET payload = ? WHERE event_id = ?",
                             (json.dumps(payload, sort_keys=True), r["event_id"]))
        for r in conn.execute("SELECT event_id, payload FROM event_log WHERE kind = "
                              f"'names_folded' AND ({ors})", tuple(pats)).fetchall():
            payload = json.loads(r["payload"])
            ids = list(payload.get("fold_event_ids") or [])
            pairs = list(payload.get("pairs") or [])
            new_ids, new_pairs, changed = [], [], False
            for i, pr in enumerate(pairs):
                eid = ids[i] if i < len(ids) else None
                ev = [x for x in (pr.get("evidence") or [])
                      if not isinstance(x, dict) or x.get("doc_id") != doc_id]
                if eid is not None and int(eid) in gone or (pr.get("evidence") and not ev):
                    changed = True
                    continue
                if len(ev) != len(pr.get("evidence") or []):
                    pr = {**pr, "evidence": ev}
                    changed = True
                new_pairs.append(pr)
                if eid is not None:
                    new_ids.append(eid)
            if changed:
                payload["pairs"], payload["fold_event_ids"] = new_pairs, new_ids
                conn.execute("UPDATE event_log SET payload = ? WHERE event_id = ?",
                             (json.dumps(payload, sort_keys=True), r["event_id"]))
        # an undo marker of ONE merge carries the pair's spans too
        for r in conn.execute("SELECT event_id, payload FROM event_log WHERE kind = "
                              f"'activity_undone' AND ({ors})", tuple(pats)).fetchall():
            payload = json.loads(r["payload"])
            prs = payload.get("pairs")
            if not prs:
                continue
            payload["pairs"] = [{**pr, "evidence": [x for x in (pr.get("evidence") or [])
                                                    if not isinstance(x, dict)
                                                    or x.get("doc_id") != doc_id]}
                                for pr in prs]
            conn.execute("UPDATE event_log SET payload = ? WHERE event_id = ?",
                         (json.dumps(payload, sort_keys=True), r["event_id"]))
        return len(gone)

    def _purge_evidence_for_document(self, conn, doc_id: str) -> None:
        """Plan 4: remove every pointer INTO a document being redacted — from the materialized
        table AND from the log that would re-derive it.

        Deleting only the rows would be a purge that undoes itself. `assertion_evidence` is
        DERIVED, like every other materialized table here, so the next `rebuild_from_log()` would
        faithfully reconstruct each citation from the surviving `proposal_created` /
        `proposal_resolved` payloads — and the redacted document's spans would quietly come back.
        A privacy guarantee that survives only until the next rebuild is not one.

        The payloads are EDITED rather than their events deleted: a proposal is also the record
        that a human reviewed something, and destroying that would overshoot what the user asked
        for. Redaction is already this codebase's one sanctioned exception to append-only, so a
        surgical payload edit is in keeping — the span pointers go, the review history stays."""
        conn.execute("DELETE FROM assertion_evidence WHERE doc_id = ?", (doc_id,))
        # The prefilter tries EVERY serialization the doc_id could be sitting under — this backend
        # writes payloads with `json.dumps(...)`, which escapes non-ASCII to \\uXXXX, so a raw-only
        # LIKE silently skipped every `contrat-café.pdf`-shaped document and a rebuild put its
        # spans straight back. See `evidence_doc_like_patterns`; the precise check below is what
        # actually decides, so a loose prefilter costs a row read and nothing else.
        pats = evidence_doc_like_patterns(doc_id)
        ors = " OR ".join(["payload LIKE ?"] * len(pats))
        rows = conn.execute(
            "SELECT event_id, payload FROM event_log "
            "WHERE kind IN ('proposal_created', 'proposal_resolved') "
            f"AND ({ors})", tuple(pats)).fetchall()
        for r in rows:
            payload = json.loads(r["payload"])
            spans = payload.get("evidence") or []
            # `isinstance` first: a legacy log may hold a bare-string span (the write path now
            # refuses one), and redaction crashing on it would leave the user unable to forget a
            # document at all — the same "one bad span disables the tooling" failure as replay.
            kept = [s for s in spans if not isinstance(s, dict) or s.get("doc_id") != doc_id]
            if len(kept) == len(spans):
                continue          # the LIKE prefilter is deliberately loose; this one is a miss
            payload["evidence"] = kept
            conn.execute("UPDATE event_log SET payload = ? WHERE event_id = ?",
                         (json.dumps(payload, sort_keys=True), r["event_id"]))
        # Phase 5b: the local model's ADVICE on a proposal cites both sides, and its note may
        # paraphrase them — so advice built on a forgotten document is deleted, not edited. It is
        # advisory and re-derivable by asking again; a paraphrase of redacted text is not.
        # cg32: an AGENT's review reason may paraphrase the passages it read — deleted with the
        # document like the model's advice (the decision record itself stays). Its payload names
        # the documents in `doc_ids`, which the span prefilter does not match: both are tried.
        apats = [p.replace('"doc_id"', '"doc_ids"', 1) for p in pats]
        aors = " OR ".join(["payload LIKE ?"] * len(apats))
        for r in conn.execute(
                "SELECT event_id, payload FROM event_log WHERE (kind='proposal_advice' "
                f"AND ({ors})) OR (kind='agent_reviewed' AND ({aors}))",
                tuple(pats) + tuple(apats)).fetchall():
            payload = json.loads(r["payload"])
            if doc_id in (payload.get("doc_ids") or []) or any(
                    isinstance(sp, dict) and sp.get("doc_id") == doc_id
                    for sp in payload.get("evidence") or []):
                conn.execute("DELETE FROM event_log WHERE event_id = ?", (r["event_id"],))

    def retract_entity(self, entity_type: str, key, actor: str = "user") -> int:
        """Physically remove an ENTITY fact from the source-of-truth log (fact-level retraction —
        the same deliberate exception to append-only as redact). In ONE transaction: DELETE every
        `kind='entity'` event that resolves to (entity_type, key) AND — cascade — every
        `kind='relationship'` event with that entity as an endpoint, then append a CONTENTLESS
        `kind='retraction'` marker recording WHAT was retracted and BY WHOM (no non-identity
        property values). Returns the number of events removed (0 if none matched). Caller holds
        write_lock() then full-rebuilds.

        REFUSES (raises ValueError, deleting nothing) when the target is a merge WINNER or an alias
        TARGET: a surviving alias/merge marker still names its key, so retracting it would mint a
        phantom identity on rebuild. Known v1 boundary — retract before merging/aliasing."""
        victims = self._entity_retraction_targets(entity_type, key)   # raises on a bad key
        self._guard_retractable_entity(entity_type, key)   # raises (no writes) for winner/alias-target
        # Purge the persisted identity slot(s). Replay re-derives entity_identifier from the log
        # now (deterministic ids), so the caller's full rebuild would drop it anyway; purging here
        # keeps resolve/find_endpoint_id from returning the vanished entity before that rebuild. Resolve the entity's OWN
        # natural-key slot (SF-6) — NOT find_endpoint_id, which would follow a merge chain to the
        # WINNER and delete the winner's slot, re-minting the winner with a new id on rebuild.
        eid = self._entity_own_slot_id(entity_type, key)
        # Tombstone the idem_keys we are about to purge (Fable #17). These are sha256 content-address
        # hashes (NOT plaintext), so recording them does not weaken the physical-purge privacy story;
        # import dedup consults them so a re-imported segment cannot resurrect this retracted fact.
        retracted = self.idem_keys_for_events(victims)
        marker = {"target": "entity", "entity_type": entity_type,
                  "key": self._natural_key(entity_type, key), "actor": actor}
        if retracted:
            marker["retracted_idem_keys"] = retracted
        with self._transaction():
            if victims:
                ph = ",".join("?" for _ in victims)
                self._conn.execute(f"DELETE FROM event_log WHERE event_id IN ({ph})", victims)
            if eid:
                self._conn.execute(
                    "DELETE FROM entity_identifier WHERE entity_type=? AND entity_id=?",
                    (entity_type, eid))
                self._scrub_entity_rows(eid)             # cg77: gone from every read NOW
            self._conn.execute(
                "INSERT INTO event_log (kind, entity_type, entity_key, payload) "
                "VALUES ('retraction', NULL, NULL, ?)", (json.dumps(marker, sort_keys=True),))
        return len(victims)

    def retract_relationship(self, rel_key: str, from_key, to_key, actor: str = "user") -> int:
        """Physically remove a specific RELATIONSHIP fact (the edge rel_key: from_key -> to_key)
        from the log. In ONE transaction: DELETE the matching `kind='relationship'` events, then
        append a CONTENTLESS `kind='retraction'` marker. Only that edge is removed — both endpoint
        entities survive. Returns the number of events removed (0 if none matched). Caller holds
        write_lock() then full-rebuilds."""
        victims = self._relationship_retraction_targets(rel_key, from_key, to_key)
        # cg77: the edge's endpoint ids, resolved BEFORE the events go, to take its row out of the
        # projection at once
        ends = []
        try:
            vset = set(victims)
            for ev in (self._translated_events() if vset else []):
                if ev["event_id"] in vset:
                    p = ev["payload"] or {}
                    f = self.find_endpoint_id(p.get("from_type"), p["from_key"])
                    t2 = self.find_endpoint_id(p.get("to_type"), p["to_key"])
                    if f and t2:
                        ends.append((f, t2))
        except Exception:  # noqa: BLE001 - the deferred rebuild still removes it
            ends = []
        # Tombstone the purged edge's idem_keys (hashes only — privacy-safe) so a re-import cannot
        # resurrect this retracted relationship (Fable #17).
        retracted = self.idem_keys_for_events(victims)
        marker = {"target": "relationship", "rel_key": rel_key, "from_key": from_key,
                  "to_key": to_key, "actor": actor}
        if retracted:
            marker["retracted_idem_keys"] = retracted
        with self._transaction():
            if victims:
                ph = ",".join("?" for _ in victims)
                self._conn.execute(f"DELETE FROM event_log WHERE event_id IN ({ph})", victims)
            for f, t2 in dict.fromkeys(ends):
                self._conn.execute(
                    "DELETE FROM relationship WHERE rel_key=? AND from_entity_id=? "
                    "AND to_entity_id=?", (rel_key, f, t2))
            self._conn.execute(
                "INSERT INTO event_log (kind, entity_type, entity_key, payload) "
                "VALUES ('retraction', NULL, NULL, ?)", (json.dumps(marker, sort_keys=True),))
        return len(victims)

    # ---- cg77: take removed things out of every read surface NOW ---------------------------
    # A person's "forget this" must not wait for a rebuild (which runs in the background, behind
    # an import): the rows the removed thing owns are DELETED here, in one short transaction,
    # right after the log purge. The projection's full re-derivation (inline, or deferred) then
    # only reconciles what these deletes cannot know (a property folded from the removed fact...).

    _SCRUB_SKIP = frozenset({"event_log", "log_rewrites", "projection_state", "schema_version",
                             "sqlite_sequence", "entity_identifier", "index_meta",
                             "chunk_fts_config", "chunk_fts_content", "chunk_fts_data",
                             "chunk_fts_docsize", "chunk_fts_idx", "chunk_fts2_config",
                             "chunk_fts2_content", "chunk_fts2_data", "chunk_fts2_docsize",
                             "chunk_fts2_idx"})

    def scrub_documents(self, doc_ids, _in_tx: bool = False) -> int:
        """Delete every projected row that belongs to `doc_ids`: the document, its versions and
        chunks, the keyword index, mentions, evidence, table projections, observations -- found by
        schema introspection (any table with a `doc_id` column, or a `chunk_id` column keyed to
        this document's chunks), so a table added later is covered without a new line here. The
        chunk VECTORS live in the graph store's own file: `SqliteGraphStore.scrub_documents`.
        Caller holds write_lock(). Returns the number of rows deleted."""
        ids = sorted({d for d in (doc_ids or []) if d})
        if not ids:
            return 0
        marks = ",".join("?" for _ in ids)
        gone = 0

        def body():
            nonlocal gone
            conn = self._conn
            chunk_ids = [r[0] for r in conn.execute(
                f"SELECT chunk_id FROM document_chunk WHERE doc_id IN ({marks})", ids).fetchall()]
            try:   # the table-record projection keys its value / link rows by record id
                recs = [r[0] for r in conn.execute(
                    f"SELECT record_id FROM table_record WHERE doc_id IN ({marks})", ids).fetchall()]
            except sqlite3.Error:
                recs = []
            for i in range(0, len(recs), 400):
                part = recs[i:i + 400]
                rm = ",".join("?" for _ in part)
                for tbl in ("table_record_value", "table_record_link"):
                    try:
                        gone += conn.execute(f"DELETE FROM {tbl} WHERE record_id IN ({rm})",
                                             part).rowcount
                    except sqlite3.Error:
                        pass
            try:   # the xt_* projections (one table per extracted table)
                from ..tabular import project as _tp
                for d in ids:
                    _tp._drop_doc(conn, d)
            except Exception:  # noqa: BLE001 - no tables projected
                pass
            # e2: the name book's sources of these documents and EVERY derived row (a join whose
            # only support was one of them must not survive to the next read)
            from .. import namebook as _nb
            _nb.forget_docs(conn, ids)
            names = [r[0] for r in conn.execute(
                "SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%' "
                "AND name NOT LIKE 'xt\\_%' ESCAPE '\\'").fetchall()]
            for name in names:
                if name in self._SCRUB_SKIP:
                    continue
                try:
                    cols = {r[1] for r in conn.execute(f'PRAGMA table_info("{name}")').fetchall()}
                except sqlite3.Error:
                    continue
                if "doc_id" in cols:
                    gone += conn.execute(f'DELETE FROM "{name}" WHERE doc_id IN ({marks})',
                                         ids).rowcount
                elif "chunk_id" in cols and chunk_ids:
                    for i in range(0, len(chunk_ids), 400):
                        part = chunk_ids[i:i + 400]
                        gone += conn.execute(
                            f'DELETE FROM "{name}" WHERE chunk_id IN '
                            f"({','.join('?' for _ in part)})", part).rowcount
        if _in_tx:
            body()
        else:
            with self._transaction():
                body()
        return gone

    def _scrub_entity_rows(self, entity_id: str) -> None:
        """Inside a transaction: the entity's row, its edges, its mentions and its evidence."""
        c = self._conn
        c.execute("DELETE FROM relationship WHERE from_entity_id=? OR to_entity_id=?",
                  (entity_id, entity_id))
        c.execute("DELETE FROM entity WHERE entity_id=?", (entity_id,))
        c.execute("DELETE FROM mention WHERE entity_id=?", (entity_id,))
        for sql in ("DELETE FROM assertion_evidence WHERE entity_id=? OR from_entity_id=? "
                    "OR to_entity_id=?",):
            try:
                c.execute(sql, (entity_id, entity_id, entity_id))
            except sqlite3.Error:
                pass
        try:
            c.execute("DELETE FROM property_quarantine WHERE entity_id=?", (entity_id,))
        except sqlite3.Error:
            pass

    _PROPOSAL_KINDS = ("proposal_created", "proposal_resolved", "proposal_retired",
                       "proposal_set_aside", "proposal_restored")

    def refold_proposals(self, proposal_ids) -> int:
        """cg77: re-derive the `proposal` rows (and the citations an acceptance wrote) of
        `proposal_ids` from the log, in log order, WITHOUT a full replay -- the rows an undo that
        purged their decision must show NOW (pending again), not after the background rebuild,
        because the same click often decides them again ("the agent was wrong": reopen, then
        accept). Every proposal kind is mode-independent and touches only the rows its payload
        names (kinds.py), so replaying just these proposals' own events leaves exactly the rows a
        full replay leaves. A list event (set aside / restored) is applied for the requested ids
        only. Caller holds write_lock(). Returns the number of events applied."""
        want = {p for p in (proposal_ids or []) if p}
        if not want:
            return 0
        marks = ",".join("?" for _ in self._PROPOSAL_KINDS)
        rows = [dict(r) for r in self._conn.execute(
            f"SELECT * FROM event_log WHERE kind IN ({marks}) ORDER BY event_id",
            self._PROPOSAL_KINDS).fetchall()]
        mine = []
        for ev in rows:
            p = json.loads(ev["payload"])
            ids = p.get("proposal_ids")
            if ids is not None:
                keep = [i for i in ids if i in want]
                if keep:
                    p["proposal_ids"] = keep
                    mine.append({**ev, "payload": p})
            elif p.get("proposal_id") in want:
                mine.append({**ev, "payload": p})
        ctx = {"mode": "incremental", "winner_key": {}, "floor": default_confidence_floor(),
               "obs_dirty": set(), "obs_new": set()}
        ids = sorted(want)
        with self._transaction():
            for i in range(0, len(ids), 400):
                part = ids[i:i + 400]
                ph = ",".join("?" for _ in part)
                self._conn.execute(f"DELETE FROM assertion_evidence WHERE proposal_id IN ({ph})",
                                   part)
                self._conn.execute(f"DELETE FROM proposal WHERE proposal_id IN ({ph})", part)
            for ev in mine:
                dispatch(self, self._conn, ev, ctx)
        return len(mine)

    def drop_orphan_linked_mentions(self) -> int:
        """cg77: mention rows whose document no longer exists (a batched re-link replaces only the
        documents it names, so these must go up front)."""
        with self._transaction():
            return self._conn.execute(
                "DELETE FROM mention WHERE doc_id NOT IN (SELECT doc_id FROM document)").rowcount

    def purge_events(self, event_ids, marker_kind: str, marker: dict) -> int:
        """Physically remove specific events and append ONE contentless marker, atomically — the
        primitive behind activity undo (canongraph/autonomy/activity.py), the same sanctioned
        exception to append-only as `retract_*`. The marker is validated like any event and
        carries the purged events' idem keys (`retracted_idem_keys`, hashes only) so a team-sync
        re-import cannot resurrect them. Caller holds write_lock() then full-rebuilds."""
        victims = sorted({int(e) for e in event_ids})
        payload = dict(marker)
        tomb = self.idem_keys_for_events(victims)
        if tomb:
            payload["retracted_idem_keys"] = tomb
        self._validate_event(marker_kind, None, None, payload)
        with self._lock:
            pre = self.log_signature()[:3]      # the decoded-rows memos key on the LOG only
            memo = getattr(self, "_events_light_memo", None)
            with self._transaction():
                removed = 0
                for i in range(0, len(victims), 400):
                    part = victims[i:i + 400]
                    ph = ",".join("?" for _ in part)
                    removed += self._conn.execute(
                        f"DELETE FROM event_log WHERE event_id IN ({ph})", part).rowcount
                self._conn.execute(
                    "INSERT INTO event_log (kind, entity_type, entity_key, payload) VALUES (?, "
                    "NULL, NULL, ?)", (marker_kind, json.dumps(payload, sort_keys=True)))
            self._keep_decoded_after_purge(memo, pre, set(victims), removed)
        return removed

    def _keep_decoded_after_purge(self, memo, pre, victims, removed) -> None:
        """cg31: a purge of a few events (an undo) need not re-decode the whole log (seconds on a
        50,000-event memory, on the next read of any whole-log view). When the decoded rows were
        current just before it and the log afterwards is exactly them minus the victims plus the
        marker (nothing else moved — checked on the signature), the memo is kept that way; else it
        is dropped, as before. The rewrite generation still moves, so nothing keyed on it sees the
        old rows."""
        gen = getattr(self, "_rewrite_gen", 0) + 1
        try:
            if memo is None or memo[0] != pre or memo[1] != getattr(self, "_rewrite_gen", 0):
                return
            post = self.log_signature()[:3]
            if post[1] != pre[1] - removed + 1 or post[2] != pre[2] + removed:
                return
            fresh = self._decode_events(self.query(
                "SELECT * FROM event_log WHERE event_id > ? ORDER BY event_id", (pre[0],)))
            if len(fresh) != 1 or fresh[0]["event_id"] != post[0]:
                return
            rows = [r for r in memo[2] if r["event_id"] not in victims]
            if len(rows) != len(memo[2]) - removed:
                return
            # cg230: what is kept is the LEAN decode (no document text, chunk text or table)
            self._keep_after_purge = (post, gen, rows + [self._light_row(r) for r in fresh])
        except Exception:  # noqa: BLE001 — the memo is only a cache
            self._keep_after_purge = None

    def forget_overview_docs(self, doc_ids) -> int:
        """cg170: delete every Overview event (answer, summary, correction, analysis) whose doc_ids
        name one of `doc_ids`. A purge's counterpart of what `redact_document` does inline."""
        from ..overview.events import KIND as _OV
        ids = set(doc_ids)
        gone = []
        with self._lock:
            for eid, pl in self._conn.execute(
                    "SELECT event_id, payload FROM event_log WHERE kind = ?", (_OV,)).fetchall():
                try:
                    if ids & set(json.loads(pl).get("doc_ids") or []):
                        gone.append(eid)
                except (ValueError, AttributeError, TypeError):
                    continue
            if gone:
                with self._transaction():
                    for i in range(0, len(gone), 400):
                        part = gone[i:i + 400]
                        self._conn.execute(f"DELETE FROM event_log WHERE event_id IN "
                                           f"({','.join('?' * len(part))})", part)
                self._bump_rewrite()
        return len(gone)

    def rewrite_overview_events(self, plan) -> int:
        """cg335: rewrite or delete Overview events in place. `plan(rows)` gets [(event_id, payload dict)]
        oldest first and returns {event_id: new payload dict, or None to delete it}. A forgotten document's
        words that an AI app's direct save left in the layout and in its own record go this way."""
        from ..overview.events import KIND as _OV
        with self._lock:
            rows = []
            for eid, pl in self._conn.execute(
                    "SELECT event_id, payload FROM event_log WHERE kind = ? ORDER BY event_id", (_OV,)).fetchall():
                try:
                    p = json.loads(pl)
                except (ValueError, TypeError):
                    continue
                if isinstance(p, dict):
                    rows.append((eid, p))
            changes = plan(rows) or {}
            if changes:
                with self._transaction():
                    for eid, p in changes.items():
                        if p is None:
                            self._conn.execute("DELETE FROM event_log WHERE event_id = ?", (eid,))
                        else:
                            self._conn.execute("UPDATE event_log SET payload = ? WHERE event_id = ?",
                                               (json.dumps(p, sort_keys=True), eid))
                self._bump_rewrite()
        return len(changes)

    def forget_pending_proposals(self) -> int:
        """cg180: delete every Overview proposal (an AI app's suggested change to the page) the person
        has not answered. Its words may quote a document and it names none (`doc_ids` is empty), so
        a redaction, purge or restore cannot find it by document. An approved one became a layout
        event and follows the layout's rules; an answered one is gone from the pending list already."""
        from ..overview.events import KIND as _OV
        answered, proposals = set(), []
        with self._lock:
            for eid, pl in self._conn.execute(
                    "SELECT event_id, payload FROM event_log WHERE kind = ?", (_OV,)).fetchall():
                try:
                    p = json.loads(pl)
                    act = p.get("action")
                except (ValueError, AttributeError, TypeError):
                    continue
                if act == "proposal_answer":
                    answered.add(p.get("pid"))
                elif act == "proposal":
                    proposals.append((eid, p.get("pid")))
            gone = [eid for eid, pid in proposals if pid not in answered]
            if gone:
                with self._transaction():
                    for i in range(0, len(gone), 400):
                        part = gone[i:i + 400]
                        self._conn.execute(f"DELETE FROM event_log WHERE event_id IN "
                                           f"({','.join('?' * len(part))})", part)
                self._bump_rewrite()
        return len(gone)

    def bump_rewrites(self) -> None:
        """cg169: count a change made outside the log's rows (a restore) as a rewrite, so every
        cache keyed on the log signature refuses to serve across it, in any process."""
        try:
            with self._lock:
                self._conn.execute("UPDATE log_rewrites SET n = n + 1 WHERE id = 1")
                self._conn.commit()
        except sqlite3.Error:
            _log.debug("could not bump the rewrite counter", exc_info=True)

    def secure_scrub(self) -> bool:
        """Best-effort scrub of freed pages/WAL after a privacy compaction (redact); True when the
        journal was emptied, False when a reader or an error was in the way. With
        secure_delete=ON the deleted rows are already zeroed in the main DB; this truncates the
        WAL (so redacted plaintext doesn't linger there) and VACUUMs to release freed pages —
        cheap at embedded scale. HARDENING, not a guarantee of unrecoverability. Must run
        OUTSIDE any open transaction (VACUUM refuses inside one); caller holds write_lock().

        The keyword index of the table rows goes whole: deleted rows leave their words in an FTS
        index's own pages. The next searches make it again."""
        try:
            from ..tabular import rowindex
            with self._lock:
                rowindex.drop_all(self._conn)
        except Exception:
            _log.warning("the table row index could not be dropped after a removal", exc_info=True)
        try:
            with self._lock:
                self._conn.execute("PRAGMA wal_checkpoint(TRUNCATE)")
                self._conn.execute("VACUUM")
                return self._conn.execute("PRAGMA wal_checkpoint(TRUNCATE)").fetchone()[0] == 0
        except Exception:
            return False

    # cg43: kinds whose payloads are whole tables (hundreds of MB on a spreadsheet-heavy memory:
    # two events were 640 of 770 MB on a large upgraded memory). The fold of the log that decides
    # trust (autonomy/logfold.py) never reads them; `read_events(light=True)` leaves them out so
    # the graph's first build does not spend four seconds decoding what it ignores.
    HEAVY_KINDS = ("table_records", "table_extracted")
    # cg218: kinds whose payload is mostly TEXT, and the key that holds it: a light read keeps the
    # rest of the payload (doc_id, source, links, offsets) and leaves that key out
    LIGHT_STRIP = {"document": "text", "chunk_set_created": "chunks"}
    # cg241: kinds the lean copy does NOT keep. A real project's log is mostly `observation`
    # events (635,000 of 760,000 rows, 314 MB of JSON, 1.6 GB decoded): they materialize into the
    # `observation` table and are read from SQL there; no whole-log fold reads their payloads
    # (they are neither facts, proposals, markers nor documents). The lean read leaves them out,
    # and a FULL read adds them back from SQL for its caller alone (`read_events`).
    LIGHT_OMIT = ("observation",)

    @classmethod
    def _light_row(cls, r: Dict[str, Any]) -> Dict[str, Any]:
        """`r` as a light read gives it (a view of a fully decoded row: shared where unchanged)."""
        k = r["kind"]
        if k in cls.HEAVY_KINDS:
            return {**r, "payload": {}}
        key = cls.LIGHT_STRIP.get(k)
        if key is not None and isinstance(r.get("payload"), dict) and key in r["payload"]:
            return {**r, "payload": {a: b for a, b in r["payload"].items() if a != key}}
        return r

    # cg263: a test hook. With CG_TEST_FREEZE_LEAN_ROWS=1 the rows the lean memo hands out
    # SHARED (`events_light_shared`) are `_FrozenRow`s: a caller that sets a key on one fails there
    # instead of changing every other caller's view. Off in the app (no wrapper, no cost).
    @staticmethod
    def _freeze_lean_rows() -> bool:
        return os.environ.get("CG_TEST_FREEZE_LEAN_ROWS", "").strip().lower() in ("1", "on", "true")

    def events_light_shared(self) -> List[Dict[str, Any]]:
        """cg263: the lean rows of `read_events(light=True)` WITHOUT the private copy of every
        row (`[dict(r) for r in rows]`: about 125,000 fresh dicts on a large project, per call).
        The list and its rows are the store's own memo: a caller must READ them only (never set a
        key, never sort or extend the list). Rows and payloads are exactly those of the copying
        read. Use `read_events(light=True)` when the caller needs rows it may change."""
        return self._read_events_light_memo()

    def _read_events_light(self) -> List[Dict[str, Any]]:
        """`read_events(light=True)`: the lean rows, each a fresh dict (a caller may set keys)."""
        return [dict(r) for r in self._read_events_light_memo()]

    def _read_events_light_memo(self) -> List[Dict[str, Any]]:
        """`read_events` with the HEAVY_KINDS payloads replaced by `{}` — elided in SQL, so the
        bytes are never even read into Python. Same incremental memo rules as the full read; when
        the full decode is already current it is reused. Returns the memo's own list."""
        with self._lock:
            sig = self.log_signature()[:3]       # decoded rows depend on the log alone
            gen = getattr(self, "_rewrite_gen", 0)
            ph = ",".join("?" for _ in self.HEAVY_KINDS)
            cols = ("event_id, ts, kind, entity_type, entity_key, source, confidence, verified, "
                    "idem_key")
            # cg218: a document event carries the document's whole TEXT and a chunk set the text
            # of every chunk again: on a 1,500-document project the two were most of what the
            # decoded log held (the fold of the log reads neither). The light read keeps the rest
            # of those payloads (doc_id, source, links, offsets) and leaves the text out in SQL.
            om = ",".join("?" for _ in self.LIGHT_OMIT)
            sql = (f"SELECT {cols}, CASE WHEN kind IN ({ph}) THEN '{{}}' "
                   "WHEN kind = 'document' THEN json_remove(payload, '$.text') "
                   "WHEN kind = 'chunk_set_created' THEN json_remove(payload, '$.chunks') "
                   "ELSE payload END AS payload "
                   f"FROM event_log WHERE event_id > ? AND event_id <= ? AND kind NOT IN ({om}) "
                   "ORDER BY event_id")
            # cg262: every read is bounded by the head of the signature the rows are kept under.
            # Another process's append landing between the signature and the query went into the
            # rows unbounded, under a signature without it, and the next extension added it again.
            hit = getattr(self, "_events_light_memo", None)
            rows = None
            if hit is not None and hit[1] == gen:
                (h0, n0, r0), _g, cached = hit
                if (h0, n0, r0) == sig:
                    rows = cached
                elif sig[0] >= h0 and sig[2] == r0:
                    fresh = self._decode_events(self.query(
                        sql, (*self.HEAVY_KINDS, h0, sig[0], *self.LIGHT_OMIT)))
                    left_out = self.query(
                        "SELECT COUNT(*) AS n FROM event_log WHERE event_id > ? AND event_id <= ? "
                        f"AND kind IN ({om})", (h0, sig[0], *self.LIGHT_OMIT))[0]["n"]
                    # the signature counts every row of the log, the kept rows only those it keeps
                    if n0 + len(fresh) + left_out == sig[1]:
                        rows = cached + fresh
            if rows is None:
                rows = self._decode_events(self.query(
                    sql, (*self.HEAVY_KINDS, 0, sig[0], *self.LIGHT_OMIT)))
            # cg267: EVERY row (an extension's fresh rows and a purge's marker too, not only a
            # list whose first row is not yet frozen), at every depth
            if self._freeze_lean_rows() and not all(isinstance(r, _FrozenRow) for r in rows):
                rows = [_FrozenRow.of(r) for r in rows]
            self._events_light_memo = (sig, gen, rows)
            return rows

    def read_events(self, light: bool = False) -> List[Dict[str, Any]]:
        """Every event, in event_id order, payloads decoded.

        `light=True` (cg43): the same rows with the HEAVY_KINDS payloads left as `{}`.

        cg29: decoded INCREMENTALLY. A dozen derived views (the autonomy fold, the conflicts
        index, activity, provenance, …) read the whole log, and on a 40k-event memory each read
        decoded ~60 MB of JSON — several times per extracted document. The decoded rows are kept
        with the log signature they were read at; when only APPENDS happened since (the count
        grew by exactly the rows past the cached head), just those rows are read and decoded.
        Anything else — any in-place UPDATE or DELETE of the log, in any process (the
        `log_rewrites` counter its triggers bump is part of the signature), or a count that does
        not add up — reloads in full.
        Each call returns fresh row dicts (callers may set keys); payloads are shared and
        treated as read-only, as every caller already does."""
        if light:
            return self._read_events_light()
        # cg230: the store keeps ONE decoded copy of the log, the lean one (`_events_light_memo`:
        # no document text, chunk text or table). A full read takes the lean rows and fills the
        # four heavy kinds in from SQL for this caller alone; nothing heavy is kept, so no
        # caller (an undo, a review list, a footprint) can bring the whole text of a project
        # back into the process for good. Rows and payloads are exactly those of the old full read.
        kinds = list(self.HEAVY_KINDS) + list(self.LIGHT_STRIP)
        with self._lock:
            # cg233: the lean rows and the heavy rows are two statements, so another process's
            # DELETE / UPDATE of the log (its forget, undo, purge) landing between them gave a
            # mix: the lean rows of events it had just removed beside the heavy rows without
            # them. The rewrite counter (signature index 2) is read before and after; if it moved,
            # read again; after three tries, one statement (the old full read, not kept).
            for _try in range(3):
                pre = self.log_signature()[:3]
                lean = self._read_events_light_memo()    # shared: copied below where kept
                # cg262: the head the lean rows were read to (the signature they are kept under),
                # not one read after them: a finding and a figure another process appended in
                # between gave the figure (read here) without the finding (not in the lean rows)
                memo = getattr(self, "_events_light_memo", None)
                head = memo[0][0] if memo is not None else self.log_signature()[0]
                heavy = {r["event_id"]: r for r in self._decode_events(self.query(
                    "SELECT * FROM event_log WHERE kind IN (%s) AND event_id <= ? "
                    "ORDER BY event_id" % ",".join("?" for _ in kinds), (*kinds, head)))}
                # cg241: the kinds the lean copy leaves out, read for this caller alone
                left_out = self._decode_events(self.query(
                    "SELECT * FROM event_log WHERE kind IN (%s) AND event_id <= ? ORDER BY event_id"
                    % ",".join("?" for _ in self.LIGHT_OMIT), (*self.LIGHT_OMIT, head)))
                if self.log_signature()[2] != pre[2]:
                    continue
                out = []
                if left_out:
                    lean = sorted(lean + left_out, key=lambda r: r["event_id"])
                for r in lean:
                    if r["kind"] in kinds:
                        full = heavy.get(r["event_id"])
                        if full is None:     # cannot happen without a rewrite; never a lean row
                            continue
                        r = full
                    else:
                        r = dict(r)          # the caller's own row (the memo's is shared)
                    out.append(r)
                return out
            return self._decode_events(self.query("SELECT * FROM event_log ORDER BY event_id"))

    def events_by_ids(self, ids) -> Dict[int, Dict[str, Any]]:
        """cg230: the FULL decoded rows of these event ids (payload whole, text included), read
        from SQL for the caller alone and not kept. {event_id: row}; an id that is gone is absent."""
        want = sorted({int(i) for i in ids})
        out: Dict[int, Dict[str, Any]] = {}
        for k in range(0, len(want), 400):
            part = want[k:k + 400]
            for r in self._decode_events(self.query(
                    "SELECT * FROM event_log WHERE event_id IN (%s) ORDER BY event_id"
                    % ",".join("?" for _ in part), tuple(part))):
                out[r["event_id"]] = r
        return out

    def read_events_of(self, kinds) -> List[Dict[str, Any]]:
        """cg218: the events of `kinds` only, in event_id order, rows and payloads exactly as
        `read_events` returns them for those kinds - read by kind in SQL (indexed), decoded for
        the caller alone and NOT kept by the store. `[e for e in read_events() if e["kind"] in
        kinds]` decoded and kept the whole log (every document's text, every table) to find a few
        rows; that decode was the largest thing the engine held on a 1,500-document project."""
        ks = [k for k in dict.fromkeys(kinds)]
        if not ks:
            return []
        rows: List[Dict[str, Any]] = []
        for i in range(0, len(ks), 400):
            part = ks[i:i + 400]
            rows += self.query("SELECT * FROM event_log WHERE kind IN "
                               f"({','.join('?' for _ in part)}) ORDER BY event_id", tuple(part))
        if len(ks) > 400:
            rows.sort(key=lambda r: r["event_id"])
        return self._decode_events(rows)

    def _events_after(self, event_id: int) -> List[Dict[str, Any]]:
        return self._decode_events(self.query(
            "SELECT * FROM event_log WHERE event_id > ? ORDER BY event_id", (int(event_id),)))

    def entity_row(self, entity_type: str, natural_key: str):
        rows = self.query("SELECT * FROM entity WHERE entity_type=? AND natural_key=? LIMIT 1",
                          (entity_type, natural_key))
        if not rows:
            return None
        r = rows[0]
        r["properties"] = json.loads(r["properties"])
        r["property_confidence"] = json.loads(r["property_confidence"])
        return r

    def entity_by_id(self, entity_id: str):
        rows = self.entities_by_ids([entity_id])
        return rows[0] if rows else None

    @staticmethod
    def _decode_events(rows: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
        for r in rows:
            r["payload"] = json.loads(r["payload"])
            r["verified"] = bool(r["verified"])   # INTEGER 0/1 -> bool, matching Postgres
            # ts stays a str: SQLite has no native timestamp type (intentionally not parsed).
        return rows

    def _bump_rewrite(self) -> None:
        """An in-place rewrite of the log (redaction, retraction, purge): drop decoded caches —
        unless the purge itself left the exact post-purge rows (`_keep_decoded_after_purge`)."""
        self._rewrite_gen = getattr(self, "_rewrite_gen", 0) + 1
        keep = getattr(self, "_keep_after_purge", None)
        self._keep_after_purge = None
        self._events_light_memo = keep if keep is not None and keep[1] == self._rewrite_gen \
            else None

    def skip_inert_marker(self, pre_head: int) -> bool:
        """cg31: step both projection watermarks over a `conflict_resolution_undone` marker whose
        purge removed only an event that projected nothing — exactly where a full rebuild would
        leave them. Only when the marker is the single event past `pre_head` and both watermarks
        were at `pre_head` (nothing else waiting); returns whether it stepped."""
        with self._lock:
            rows = self._conn.execute(
                "SELECT event_id, kind FROM event_log WHERE event_id > ? ORDER BY event_id",
                (int(pre_head),)).fetchall()
            if len(rows) != 1 or rows[0]["kind"] != "conflict_resolution_undone":
                return False
            with self._transaction():
                cur = self._conn.execute(
                    "UPDATE projection_state SET last_materialized_event_id = ?, "
                    "last_projected_event_id = ? WHERE id = 1 AND "
                    "COALESCE(last_materialized_event_id, 0) = ? AND "
                    "COALESCE(last_projected_event_id, 0) = ?",
                    (rows[0]["event_id"], rows[0]["event_id"], int(pre_head), int(pre_head)))
            return cur.rowcount == 1

    def _inject_raw_event(self, event_id, kind, entity_type, entity_key, payload):
        """Raw INSERT bypassing validation (for the shared conformance test)."""
        self.query("INSERT INTO event_log (event_id, kind, entity_type, entity_key, payload) "
                   "VALUES (?,?,?,?,?)",
                   (event_id, kind, entity_type, entity_key, json.dumps(payload, sort_keys=True)))

    # ---- materialized state --------------------------------------------------

    def current_entities(self) -> List[Dict[str, Any]]:
        rows = self.query("SELECT * FROM entity ORDER BY entity_id")
        for r in rows:
            r["properties"] = json.loads(r["properties"])
            r["property_confidence"] = json.loads(r["property_confidence"])
        return rows

    def current_relationships(self) -> List[Dict[str, Any]]:
        rows = self.query("SELECT * FROM relationship ORDER BY rel_key, from_entity_id")
        for r in rows:
            r["properties"] = json.loads(r["properties"])
        return rows

    def candidates_for_type(self, entity_type: str, limit: int) -> List[Dict[str, Any]]:
        """The first `limit` materialized entities OF `entity_type` (entity_id order), decoded like
        current_entities(). Filters by type and applies the LIMIT in SQL so resolution's near-match
        scan (SF-8) touches only that type's rows up to the cap, never the whole entity table.
        entity_id order matches current_entities() so the near-match ranking is byte-identical."""
        rows = self.query(
            "SELECT * FROM entity WHERE entity_type=? ORDER BY entity_id LIMIT ?",
            (entity_type, int(limit)))
        for r in rows:
            r["properties"] = json.loads(r["properties"])
            r["property_confidence"] = json.loads(r["property_confidence"])
        return rows

    def current_documents(self) -> List[Dict[str, Any]]:
        rows = self.query("SELECT * FROM document ORDER BY doc_id")
        for r in rows:
            r["links"] = json.loads(r["links"])
            r["extraction_meta"] = _decode_extraction_meta(r.get("extraction_meta"))
        return rows

    def iter_document_texts(self, batch: int = 20):
        """cg263: `(doc_id, text)` of every current document, in doc_id order - the pairs
        `current_documents()` gives - read `batch` documents at a time and handed on one by one, so
        a caller that folds each text into something small never holds every body at once (the
        whole set is 45 MB to 600 MB on a large project, and several of the open's background
        reads each held it at the same moment). Keyed by doc_id (the primary key), so each page is
        an index range, not a rescan."""
        last = None
        n = max(1, int(batch))
        while True:
            if last is None:
                rows = self.query("SELECT doc_id, text FROM document ORDER BY doc_id LIMIT ?", (n,))
            else:
                rows = self.query("SELECT doc_id, text FROM document WHERE doc_id > ? "
                                  "ORDER BY doc_id LIMIT ?", (last, n))
            if not rows:
                return
            last, short = rows[-1]["doc_id"], len(rows) < n
            for i in range(len(rows)):
                r, rows[i] = rows[i], None        # a text is freed once its caller is done with it
                yield r["doc_id"], r["text"]
                del r
            rows = None                           # ...and the batch is gone before the next read
            if short:
                return

    def document_register(self) -> List[Dict[str, Any]]:
        """cg147: what the Library list needs of every current document - id, source, demoted flag
        and the byte size of its text - WITHOUT loading the text (`current_documents` reads the whole
        body of every document: 300 MB for a data room, on every uncached Library refresh)."""
        return self.query(
            "SELECT doc_id, source, demoted, LENGTH(CAST(text AS BLOB)) AS text_bytes "
            "FROM document ORDER BY doc_id")

    def document_versions(self, doc_id: str) -> List[Dict[str, Any]]:
        """Every persisted version of `doc_id`, OLDEST FIRST (so `[-1]` is current). One row per
        ingest; a superseded version is kept so a citation made against it still resolves. No JSON
        columns here, so the rows need no decoding — the shape matches Store's exactly."""
        return self.query(
            "SELECT * FROM document_version WHERE doc_id=? ORDER BY ordinal", (doc_id,))

    def documents_with_content(self, asset_id: str, except_doc_id: str = "") -> List[str]:
        """Other documents whose CURRENT version is exactly these stored bytes (`asset_id` is the
        content address), by doc_id, the one imported FIRST first. Used once per import of a file
        whose bytes the project already holds, to say "the same content as ..."; it never changes
        anything. Uses `document_version_asset_idx`; reads no document text."""
        if not asset_id:
            return []
        out: List[str] = []
        for r in self.query("SELECT doc_id, MIN(rowid) AS first FROM document_version "
                            "WHERE asset_id=? AND doc_id<>? GROUP BY doc_id ORDER BY first",
                            (asset_id, except_doc_id or "")):
            vs = self.document_versions(r["doc_id"])
            if vs and vs[-1].get("asset_id") == asset_id and self.query(
                    "SELECT 1 AS x FROM document WHERE doc_id=?", (r["doc_id"],)):
                out.append(r["doc_id"])
        return out

    def document_versions_all(self) -> List[Dict[str, Any]]:
        """Every persisted version in the store, in a TOTAL, deterministic order.

        The whole-store view asset GC needs: `delete_if_unreferenced` takes its refcount from the
        CALLER, and the only truthful source for "how many documents still reference these bytes"
        is every surviving version row, not just one document's. Ordered by (doc_id, ordinal) so
        the list is identical after a rebuild, exactly like document_chunks_all()."""
        return self.query("SELECT * FROM document_version ORDER BY doc_id, ordinal")

    def document_chunks(self, document_version_id: str) -> List[Dict[str, Any]]:
        """The persisted chunks of ONE document version, in reading order."""
        return self.query(
            "SELECT * FROM document_chunk WHERE document_version_id=? ORDER BY chunk_index",
            (document_version_id,))

    # ---- s3b: the Documents page asks for a whole page at once ------------------------------

    def latest_document_versions(self, doc_ids) -> Dict[str, Dict[str, Any]]:
        """`document_versions(d)[-1]` for each of `doc_ids` in one read per 500 (a document with no
        persisted version is absent from the result)."""
        want = sorted({d for d in doc_ids if d})
        out: Dict[str, Dict[str, Any]] = {}
        for k in range(0, len(want), 500):
            part = want[k:k + 500]
            for r in self.query(
                    f"SELECT * FROM document_version WHERE doc_id IN ({','.join('?' * len(part))}) "
                    "ORDER BY doc_id, ordinal", tuple(part)):
                out[r["doc_id"]] = r          # ordinal ascending: the last one seen is the newest
        return out

    def document_chunk_counts(self, version_ids) -> Dict[str, int]:
        """`len(document_chunks(v))` for each of `version_ids`, counted by SQLite (no chunk text is
        read); a version with no chunks is 0."""
        want = sorted({v for v in version_ids if v})
        out = {v: 0 for v in want}
        for k in range(0, len(want), 500):
            part = want[k:k + 500]
            for r in self.query(
                    "SELECT document_version_id AS v, COUNT(*) AS n FROM document_chunk WHERE "
                    f"document_version_id IN ({','.join('?' * len(part))}) "
                    "GROUP BY document_version_id", tuple(part)):
                out[r["v"]] = int(r["n"])
        return out

    def document_version_facts(self, version_ids) -> Dict[str, Dict[str, Any]]:
        """`{version_id: {parser, page_count}}` for each of `version_ids`, one read per 500."""
        want = sorted({v for v in version_ids if v})
        out: Dict[str, Dict[str, Any]] = {}
        for k in range(0, len(want), 500):
            part = want[k:k + 500]
            for r in self.query(
                    "SELECT document_version_id AS v, parser, page_count FROM document_version "
                    f"WHERE document_version_id IN ({','.join('?' * len(part))})", tuple(part)):
                out[r["v"]] = {"parser": r.get("parser"), "page_count": r.get("page_count")}
        return out

    _FINDINGS_SQL = (
        "SELECT d AS doc_id, status, COUNT(*) AS n FROM (SELECT DISTINCT p.proposal_id AS pid, "
        "p.status AS status, json_extract(j.value, '$.doc_id') AS d FROM proposal p, json_each("
        "CASE WHEN json_valid(p.evidence) THEN (CASE WHEN json_type(p.evidence) = 'array' "
        "THEN p.evidence ELSE '[]' END) ELSE '[]' END) j WHERE j.type = 'object' "
        "AND CASE WHEN j.type = 'object' THEN json_type(j.value, '$.doc_id') END = 'text') GROUP BY d, status")

    def proposal_findings(self) -> Dict[str, Dict[str, int]]:
        """`{doc_id: {pending, accepted, rejected}}` over every proposal that cites the document in
        its evidence (a proposal counts once per document; a status outside the three counts as
        pending). Read by SQLite in one pass and kept under the exact log signature it was read at:
        a different signature reads again (no clock). The returned dict is shared: do not change it."""
        try:
            sig = tuple(self.log_signature())
        except Exception:  # noqa: BLE001
            sig = None
        hit = self.__dict__.get("_s3b_findings")
        if sig is not None and hit is not None and hit[0] == sig:
            return hit[1]
        out: Dict[str, Dict[str, int]] = {}
        for r in self.query(self._FINDINGS_SQL):
            st = r["status"] if r["status"] in ("pending", "accepted", "rejected") else "pending"
            f = out.setdefault(r["doc_id"], {"pending": 0, "accepted": 0, "rejected": 0})
            f[st] += int(r["n"])
        # evidence Python reads but SQLite rejects (NaN, Infinity, repeated keys): counted as before
        import json as _json
        for r in self.query("SELECT status, evidence FROM proposal WHERE evidence IS NOT NULL "
                            "AND evidence != '' AND NOT json_valid(evidence)"):
            try:
                ev = _json.loads(r["evidence"])
            except (TypeError, ValueError):
                continue
            if not isinstance(ev, list):
                continue
            st = r["status"] if r["status"] in ("pending", "accepted", "rejected") else "pending"
            for d in {e["doc_id"] for e in ev if isinstance(e, dict) and isinstance(e.get("doc_id"), str)}:
                out.setdefault(d, {"pending": 0, "accepted": 0, "rejected": 0})[st] += 1
        if sig is not None:
            self.__dict__["_s3b_findings"] = (sig, out)
        return out

    def document_chunks_all(self) -> List[Dict[str, Any]]:
        """Every persisted chunk, in a TOTAL, deterministic order — the whole-store view a rebuild
        equivalence check compares. Ordered by (version, index) rather than insertion so the list
        is identical after a rebuild, which is the property the authority contract turns on."""
        return self.query(
            "SELECT * FROM document_chunk ORDER BY document_version_id, chunk_index")

    def proposals(self, status: Optional[str] = None, origin: Optional[str] = None,
                  limit: int = 50, offset: int = 0) -> List[Dict[str, Any]]:
        """The review queue: suggested changes NOBODY has asserted yet (Plan 4).

        Filterable by `status` ('pending' is what a review surface asks for) and by `origin`
        (document_extraction | duplicate | drift) — the pair the v14 `proposal_status_idx` covers,
        in that column order.

        Ordered by `proposal_id`, which is a TOTAL order (it is the primary key) and — crucially —
        one that survives a rebuild: the ids are content-addressed, not sequence-assigned, so this
        list is identical before and after `rebuild_from_log()`. That equality is the authority
        contract, so the ordering has to be derived from the row, never from insertion.
        `change`/`evidence` are TEXT JSON here, so decode them (matching Store's shape)."""
        where, params = [], []
        if status:
            where.append("status=?")
            params.append(status)
        if origin:
            where.append("origin=?")
            params.append(origin)
        clause = (" WHERE " + " AND ".join(where)) if where else ""
        params.append(int(limit))
        params.append(max(0, int(offset or 0)))
        rows = self.query(
            f"SELECT * FROM proposal{clause} ORDER BY proposal_id LIMIT ? OFFSET ?",
            tuple(params))
        return [self._decode_proposal(r) for r in rows]

    def proposal_scores(self, proposal_ids) -> Dict[str, Dict[str, Any]]:
        """`{proposal_id: {"confidence", "score"}}` read from each proposal's CREATION payload —
        the proposer's structured confidence (what D9's gate read) and an extractor's raw score.
        The `proposal` row does not carry them; the log does, and this reads only the named ids."""
        ids = [p for p in dict.fromkeys(proposal_ids or []) if p]
        out: Dict[str, Dict[str, Any]] = {}
        for i in range(0, len(ids), 400):
            batch = ids[i:i + 400]
            marks = ",".join("?" for _ in batch)
            for r in self.query(
                    "SELECT json_extract(payload, '$.proposal_id') AS pid, "
                    "json_extract(payload, '$.confidence') AS confidence, "
                    "json_extract(payload, '$.score') AS score, "
                    "json_extract(payload, '$.basis') AS basis, "
                    "json_extract(payload, '$.model.model_id') AS model_id FROM event_log "
                    "WHERE kind='proposal_created' AND json_extract(payload, '$.proposal_id') "
                    f"IN ({marks}) ORDER BY event_id", tuple(batch)):
                out.setdefault(r["pid"], {"confidence": r["confidence"], "score": r["score"],
                                          "basis": r["basis"], "model_id": r["model_id"]})
        return out

    def proposal_advice(self, proposal_ids) -> Dict[str, List[Dict[str, Any]]]:
        """`{proposal_id: [advice payload, ...]}` (Phase 5b), oldest first, read straight off the
        log — `proposal_advice` materializes no row. Advice recorded BEFORE the proposal's latest
        `proposal_retired` is dropped: it was about a proposal that no longer exists."""
        ids = [p for p in dict.fromkeys(proposal_ids or []) if p]
        out: Dict[str, List[Dict[str, Any]]] = {}
        for i in range(0, len(ids), 400):
            batch = ids[i:i + 400]
            marks = ",".join("?" for _ in batch)
            retired = {r["pid"]: r["eid"] for r in self.query(
                "SELECT json_extract(payload, '$.proposal_id') AS pid, MAX(event_id) AS eid "
                "FROM event_log WHERE kind='proposal_retired' AND "
                f"json_extract(payload, '$.proposal_id') IN ({marks}) GROUP BY pid",
                tuple(batch))}
            for r in self.query(
                    "SELECT event_id, json_extract(payload, '$.proposal_id') AS pid, payload "
                    "FROM event_log WHERE kind='proposal_advice' AND "
                    f"json_extract(payload, '$.proposal_id') IN ({marks}) ORDER BY event_id",
                    tuple(batch)):
                if r["event_id"] <= (retired.get(r["pid"]) or 0):
                    continue
                p = r["payload"]
                out.setdefault(r["pid"], []).append(json.loads(p) if isinstance(p, str) else p)
        return out

    def proposal_status_counts(self, origin: Optional[str] = None) -> Dict[str, int]:
        """`{status: how many}` over every proposal (of `origin`) — the review filter bar's
        status facet, counted by the database (cg31) instead of off a scanned page."""
        where, params = "", ()
        if origin:
            where, params = " WHERE origin=?", (origin,)
        return {(r["status"] or "pending"): int(r["n"]) for r in self.query(
            f"SELECT status, COUNT(*) AS n FROM proposal{where} GROUP BY status", params)}

    def proposal_count(self, status: Optional[str] = None,
                       origin: Optional[str] = None) -> int:
        """HOW MANY match, independent of any page limit.

        ⚠️ EXISTS BECAUSE A COUNT WAS BEING READ OFF A PAGE. The Review tab badge showed `50` while
        the queue itself said `171` — it read `count` from `list_proposals`, which is `len(rows)`
        after `LIMIT 50`. Any memory with 50+ pending therefore displayed exactly 50, which looked
        like a frozen badge rather than a wrong number, and survived a memory switch looking equally
        plausible.

        A page length cannot answer "how many are waiting for me", so this asks the database instead
        of counting what was already fetched. Same filters and same index (`proposal_status_idx`) as
        `proposals`, so the number and the list can never describe different sets."""
        where, params = [], []
        if status:
            where.append("status=?")
            params.append(status)
        if origin:
            where.append("origin=?")
            params.append(origin)
        clause = (" WHERE " + " AND ".join(where)) if where else ""
        rows = self.query(f"SELECT COUNT(*) AS n FROM proposal{clause}", tuple(params))
        return int(rows[0]["n"]) if rows else 0

    def proposal(self, proposal_id: str) -> Optional[Dict[str, Any]]:
        """ONE proposal by its exact content-addressed id, or None. A keyed lookup, so acting on a
        single proposal never pages the whole queue."""
        rows = self.query("SELECT * FROM proposal WHERE proposal_id=?", (proposal_id,))
        return self._decode_proposal(rows[0]) if rows else None

    @staticmethod
    def _decode_proposal(row: Dict[str, Any]) -> Dict[str, Any]:
        """Decode the proposal row's TEXT-JSON columns to the shape Postgres' JSONB already
        returns, so both backends hand callers identical dicts."""
        row["change"] = json.loads(row["change"]) if isinstance(row["change"], str) \
            else row["change"]
        ev = row.get("evidence")
        row["evidence"] = json.loads(ev) if isinstance(ev, str) else (ev or [])
        return row

    def get_document(self, doc_id: str) -> Optional[Dict[str, Any]]:
        """ONE materialized document by its exact doc_id — full text + decoded links, or None if
        the id doesn't exist (or was redacted). A keyed lookup, so reading one document never
        loads every body the way current_documents() does. links and extraction_meta are TEXT JSON
        here, so decode them (matching Store's shape)."""
        rows = self.query("SELECT * FROM document WHERE doc_id=?", (doc_id,))
        if not rows:
            return None
        d = rows[0]
        d["links"] = json.loads(d["links"])
        d["extraction_meta"] = _decode_extraction_meta(d.get("extraction_meta"))
        return d

    def document_recency(self, doc_ids) -> Dict[str, Any]:
        """{doc_id: recency datetime} for the given doc_ids ONLY — the observed_at (from _prov) of
        the LATEST document event per doc_id, else its append ts, parsed to an aware datetime.
        Bounded to the requested docs (search passes only the fusion-pool candidates), so it reads
        only the matching document events, never the whole log."""
        ids = [d for d in dict.fromkeys(doc_ids) if d]
        if not ids:
            return {}
        ph = ",".join("?" for _ in ids)
        rows = self.query(
            f"SELECT payload, ts FROM event_log WHERE kind='document' "
            f"AND json_extract(payload, '$.doc_id') IN ({ph}) ORDER BY event_id", tuple(ids))
        out: Dict[str, Any] = {}
        for r in rows:
            payload = json.loads(r["payload"])
            did = payload.get("doc_id")
            if not did:
                continue
            stamp = (payload.get("_prov", {}) or {}).get("observed_at") or r["ts"]
            out[did] = self._parse_ts(stamp)                 # latest event per doc wins (event_id order)
        return out

    def entity_properties(self, entity_id: str) -> Optional[Dict[str, Any]]:
        """Decoded properties dict for one entity (or None if it doesn't exist). The column
        is stored as TEXT JSON here, so json.loads it — matching Store's dict return so
        resolve() (and any caller) sees an identical shape on both backends."""
        rows = self.query("SELECT properties FROM entity WHERE entity_id=?", (entity_id,))
        if not rows:
            return None
        props = rows[0]["properties"]
        return json.loads(props) if isinstance(props, str) else props

    # A replay holds at most this much of the log at once. Read whole, a project with 4 GB of table
    # events took 10 GB of memory for every full rebuild.
    REPLAY_PAGE_BYTES = 32 * 1024 * 1024
    REPLAY_PAGE_ROWS = 2000

    def _log_in_pages(self):
        """Every logged event in event_id order, on the write connection (so a caller's open
        transaction sees its own appends), a bounded page in memory at a time. The page's cursor is
        closed before its events are handed out: SQLite refuses the DROP TABLE a table event makes
        while a SELECT is open on the same connection."""
        after = -1
        while True:
            page: List[Dict[str, Any]] = []
            size = 0
            cur = self._conn.execute(
                "SELECT * FROM event_log WHERE event_id > ? ORDER BY event_id LIMIT ?",
                (after, self.REPLAY_PAGE_ROWS))
            try:
                for r in cur:
                    page.append(dict(r))
                    size += len(page[-1].get("payload") or "")
                    if size >= self.REPLAY_PAGE_BYTES:
                        break
            finally:
                cur.close()
            if not page:
                return
            after = page[-1]["event_id"]
            page.reverse()
            while page:                       # let each event go once it has been applied
                yield page.pop()

    def replay(self, floor: Optional[float] = None):
        """Rebuild materialized entity/relationship/document state from the event log.

        Idempotent + atomic: clears the materialized tables (NOT the log) and re-applies
        events in event_id order inside one BEGIN IMMEDIATE transaction on the shared
        connection, so a mid-rebuild failure rolls back and leaves the prior materialized
        state intact. SQLite has no jsonb `||`, so the property merges are read-modify-write
        ({**existing, **new}) with the merged value written back via ON CONFLICT DO UPDATE.

        `floor` (Tier 1 #5 confidence-floor guard, optional): the confidence floor
        fold_entity_properties() uses to decide whether a below-floor entity-property update may
        overwrite a trusted current value. Defaults (when omitted) to `default_confidence_floor()`
        (env-only). Callers that know the active profile's fully-resolved floor (server.py's
        `_demote_floor()`) MUST pass it explicitly so a full replay reproduces exactly what an
        incremental apply_incremental() with the SAME floor already decided (the equivalence
        invariant)."""
        if floor is None:
            floor = default_confidence_floor()
        with self._transaction():
            self._conn.execute("DELETE FROM entity")
            self._conn.execute("DELETE FROM relationship")
            self._conn.execute("DELETE FROM document")
            # Derived exactly like the three above (Task 4): cleared here so a replay after a
            # REDACTION drops the purged document's version + chunk rows instead of leaving its
            # text readable in document_chunk.
            self._conn.execute("DELETE FROM document_version")
            self._conn.execute("DELETE FROM document_chunk")
            # v14 proposal-queue tables, derived for the same reason and cleared for it: a proposal
            # row is written ONLY by the `proposal_created` / `proposal_resolved` kinds, so a row
            # that survived a rebuild without being re-derived would be one the log cannot account
            # for. Clearing them here is what forces every future writer to go through an event.
            self._conn.execute("DELETE FROM proposal")
            self._conn.execute("DELETE FROM assertion_evidence")
            self._conn.execute("DELETE FROM property_quarantine")
            # The identity registry is derived too, now that ids are (Phase 1): every slot is
            # re-minted from the log by the loop below — natural keys by `_resolve_entity_id`,
            # aliases and merge redirects by their markers — to the SAME deterministic id. Keeping
            # it (as the uuid era had to) is what made a replay depend on the database it ran in:
            # a slot whose only event was later retracted, or one minted by a path the log does
            # not record, survived here and nowhere else.
            self._conn.execute("DELETE FROM entity_identifier")
            # CG 2.1 B1: the `xt_*` table projections + their provenance/catalog are derived from
            # `table_extracted` events exactly like the rows above — dropped here, re-created by
            # the loop below, so a redacted document's tables do not survive the rebuild.
            from ..observations.store import reset as _reset_obs
            _reset_obs(self._conn)
            from ..tabular.project import reset as _reset_tables
            _reset_tables(self._conn)
            from ..tabular.records import reset as _reset_records
            _reset_records(self._conn)
            # e2: the name book is re-derived after a full replay (built again at its end)
            from ..namebook import reset as _reset_names
            _reset_names(self._conn)
            # Alias/merge resolution state, rebuilt fresh from the log every replay (so a full
            # rebuild is deterministic): `redirect` maps a merged loser id -> its winner id;
            # `alias` maps (type, normalized alias key) -> the canonical id; `winner_key` maps
            # (type, normalized old key) -> the surviving display key, used to repoint document
            # links. All three are INCREMENTAL — an alias/merge only takes effect for references
            # AT OR AFTER its position in the log (a reference before it keeps its own identity).
            redirect: dict = {}
            alias: dict = {}
            winner_key: dict = {}
            ctx = {"mode": "replay", "alias": alias, "redirect": redirect,
                   "winner_key": winner_key, "floor": floor}
            # Phase 4 — the living schema. Each event is projected under the schema at the END of
            # the log: its historical type / relationship / property names are translated through
            # every later rename (schema_log.ReplayPlan). A log that never renamed anything takes
            # the `trivial` branch, which is exactly the pre-Phase-4 loop.
            from ..schema_log import ReplayPlan, SCHEMA_KINDS
            marks = ",".join("?" for _ in SCHEMA_KINDS)
            plan = ReplayPlan([_decode_event_payload(dict(r)) for r in self._conn.execute(
                f"SELECT * FROM event_log WHERE kind IN ({marks}) ORDER BY event_id",
                tuple(SCHEMA_KINDS)).fetchall()])
            last_id = 0
            for ev in self._log_in_pages():
                last_id = ev["event_id"]
                if plan.trivial:
                    dispatch(self, self._conn, ev, ctx, decode=_decode_event_payload)
                else:
                    dispatch(self, self._conn, plan.translate(_decode_event_payload(ev)), ctx)
            # Document links carry natural KEYS (resolved to ids only at projection time), and a
            # link's repoint to a merge winner is position-independent, so rewrite every doc's
            # links against the FINAL winner_key map in one pass after materialization.
            self._rewrite_document_links(self._conn, winner_key)
            # Citations and quarantined values are keyed by entity id, resolved at their own log
            # position — re-point the ones a LATER merge or alias folded away.
            self._rewrite_evidence_ids(self._conn, alias, redirect)
            # Observations: supersession is resolved once the subjects and the documents (hence
            # the family order) are final.
            from ..observations.store import finish_batch as _finish_obs
            from ..docdates.fold import trusted_projection as _trusted
            with _trusted(last_id, self):               # read in this transaction
                _finish_obs(self._conn, self, full=True)
            # A full replay re-materializes ALL events, so RESET the materialization watermark to
            # head (advancing past any incremental progress). Later plain ingests resume
            # incrementally from here. In the same transaction so a rolled-back replay can't leave
            # the watermark ahead of materialized state.
            self._conn.execute(
                "UPDATE projection_state SET last_materialized_event_id = "
                "(SELECT COALESCE(MAX(event_id), 0) FROM event_log) WHERE id = 1")
            # s7/H1: the head this replay folded, read in the SAME transaction. A caller that
            # goes on to rebuild the projections from this state marks them projected up to HERE,
            # not up to whatever another process has appended since.
            head = self._conn.execute(
                "SELECT COALESCE(MAX(event_id), 0) FROM event_log").fetchone()[0]
        # e2 round 4: a replay never builds the name book itself. `reset` above cleared its rows and
        # its stamp in the replay's own transaction (so it reads as behind, as if off); the build is
        # ASKED for and runs in a thread once the caller lets go of the write lock (every caller of
        # replay holds it: a redaction, a forget, the open-time catch-up, the rebuild waiter)
        try:
            from ..namebook import request as _nb_request
            _nb_request(self)
        except Exception:  # noqa: BLE001 - the book stays behind; reads answer as if it were off
            pass
        return int(head)

    # ---- incremental materialization -----------------------------------------

    def _materialized_watermark(self) -> int:
        """Highest event_id already applied to the materialized tables (0 if never)."""
        rows = self.query(
            "SELECT COALESCE(last_materialized_event_id, 0) AS m FROM projection_state WHERE id=1")
        return rows[0]["m"] if rows else 0

    def apply_incremental(self, floor: Optional[float] = None) -> int:
        """Materialize ONLY the events appended since the materialization watermark, applying
        the SAME idempotent per-event upserts replay() uses but WITHOUT clearing the tables — so
        the common ingest path is O(batch), not O(history), yet produces state byte-identical to
        a full replay (the per-event ON CONFLICT upserts are idempotent, and both paths mint the
        same deterministic id for a slot — see log_base.deterministic_entity_id). Returns the
        number of events applied.

        `floor` (Tier 1 #5 confidence-floor guard, optional): see replay()'s docstring -- the SAME
        floor MUST be used here and by any subsequent replay()/rebuild_from_log() of this store for
        the two materialization paths to agree; defaults to `default_confidence_floor()` when the
        caller doesn't pass one.

        DEFENSIVE FALLBACK: alias/merge/redaction/retraction events fold/remove/rewire PRIOR state
        and can't be applied incrementally. They only ever arrive via commands that full-rebuild,
        so an incremental batch should never contain one — but if it does, fall back to a full
        replay() (which resets the watermark to head) for safety.

        CONCURRENCY INVARIANT: callers MUST hold write_lock() (server.ingest / ingest_document do).
        Do not call this from an unlocked path."""
        if floor is None:
            floor = default_confidence_floor()
        # A cheap look first: nothing past the watermark, nothing to do, and no transaction taken.
        if not self.query("SELECT 1 AS x FROM event_log WHERE event_id > ? LIMIT 1",
                          (self._materialized_watermark(),)):
            return 0
        try:
            return self._apply_incremental_in_txn(floor)
        except self._NeedsReplay as need:
            self.replay(floor=floor)
            return need.n

    class _NeedsReplay(Exception):
        """The window holds an event that cannot be applied incrementally: leave the transaction
        (nothing written) and do the full replay, which reads inside its own."""

        def __init__(self, n: int):
            super().__init__(n)
            self.n = n

    def _read_window(self) -> tuple:
        """s6c review 3: the watermark and the events past it, read INSIDE the write transaction
        (BEGIN IMMEDIATE: no other engine can materialize or append now). Read before it, another
        engine could materialize, redact or retract in between, and this batch then wrote older
        rows over newer ones - or a redacted text back."""
        row = self._conn.execute(
            "SELECT COALESCE(last_materialized_event_id, 0) FROM projection_state WHERE id = 1").fetchone()
        wm = row[0] if row else 0
        events = [dict(r) for r in self._conn.execute(
            "SELECT * FROM event_log WHERE event_id > ? ORDER BY event_id", (wm,)).fetchall()]
        return wm, events

    def _apply_incremental_in_txn(self, floor: float) -> int:
        with self._transaction():
            _wm, events = self._read_window()
            if not events:
                return 0
            if any(forces_full_replay(ev["kind"]) for ev in events):
                raise self._NeedsReplay(len(events))
            # Rebuild the document-link winner map from the log's alias/merge markers ONLY when a
            # new document actually carries links, so the common ingest stays O(batch) (no history
            # scan when there are no links to rewrite).
            has_doc_links = any(
                ev["kind"] == "document" and (json.loads(ev["payload"]).get("links")) for ev in events)
            winner_key = self._winner_key_map() if has_doc_links else {}
            head = events[-1]["event_id"]
            obs_dirty: set = set()
            obs_new: set = set()
            ctx = {"mode": "incremental", "winner_key": winner_key, "floor": floor,
                   "obs_dirty": obs_dirty, "obs_new": obs_new}
            for ev in events:
                dispatch(self, self._conn, ev, ctx, decode=_decode_event_payload)
            # Observations: the slots this batch touched are resolved ONCE, from a fresh families
            # snapshot of the finished batch (not per event, and not mid-batch).
            from ..observations.store import finish_batch as _finish_obs, moves_documents
            from ..observations.store import touched as _obs_touched
            from ..docdates.fold import trusted_projection as _trusted
            # s6c: the rows hold the events up to the highest one THIS batch applied, and the
            # events were read in this transaction
            with _trusted(head, self):
                _finish_obs(self._conn, self, obs_dirty,
                            check_order=moves_documents(ev["kind"] for ev in events), new=obs_new,
                            touched=_obs_touched(events))
            self._conn.execute(
                "UPDATE projection_state SET last_materialized_event_id = ? WHERE id = 1", (head,))
        return len(events)

    class _NotIncremental(Exception):
        """A merge this store will not fold in place — the caller does the full rebuild."""

    def merge_incremental(self, floor: Optional[float] = None) -> Optional[Dict[str, Any]]:
        """cg38 — materialize the MERGE events past the watermark IN PLACE instead of by a full
        replay, and say what changed (`{"link_docs", "mention_docs", "winners", "losers"}`), or None when it must not
        (nothing was changed then; the caller rebuilds, as it always did).

        WHY. A merge is a marker, and a marker forces `replay()` — every derived table wiped and
        re-derived from 77,000 events (24-60 s on an 8,800-entity memory; the table projections and the entity
        linker dominate) — inside the one lock every read of the engine also takes. Accepting a merge
        in Needs you therefore froze the engine for a minute and timed the request out.

        WHAT A MERGE REALLY CHANGES (measured: rebuild a copy of an 8,800-entity memory after a merge and diff every
        derived table): the loser's `entity` row goes; its `relationship` rows are rewired to the
        winner (a self-loop dropped, a duplicate folded); one `merged_into` identifier is written;
        `assertion_evidence` / `property_quarantine` ids follow it; document links to the loser's
        key repoint to the winner's; `mention` rows follow (the caller refreshes them for the
        documents returned here). Nothing else. This applies exactly `_replay_merge`'s statements, in
        log order, against the persisted identity registry — the state replay would hold at that
        point of the log, because a merge is the LAST event of the batch it was appended in.

        REFUSES (returns None) rather than approximating: a marker other than `merge` in the window;
        a `document` event carrying links (needs the winner map); a renamed schema; a projection
        that was already behind; a loser or winner key the registry does not know (replay would mint
        it); any error. tests/test_cg38_merge_incremental.py holds it equal to `replay()`."""
        if floor is None:
            floor = default_confidence_floor()
        try:
            wm = self._materialized_watermark()
            if self.projected_watermark() != wm:
                return None
            with self._lock:
                events = [dict(r) for r in self._conn.execute(
                    "SELECT * FROM event_log WHERE event_id > ? ORDER BY event_id", (wm,)).fetchall()]
            if not events or not any(ev["kind"] in ("merge", "alias") for ev in events):
                return None
            seen = (wm, [ev["event_id"] for ev in events])
            for ev in events:
                if forces_full_replay(ev["kind"]) and ev["kind"] not in ("merge", "alias"):
                    return None
                if ev["kind"] == "document" and json.loads(ev["payload"]).get("links"):
                    return None
            from ..schema_log import plan_for
            if not plan_for(self).trivial:
                return None
            info: Dict[str, Any] = {"link_docs": [], "mention_docs": [], "winners": [], "losers": []}
            obs_dirty: set = set()
            info["obs_dirty"] = obs_dirty
            obs_new: set = set()
            ctx = {"mode": "incremental", "winner_key": {}, "floor": floor, "obs_dirty": obs_dirty,
                   "obs_new": obs_new}
            with self._transaction():
                # s6c review 3: the window as it is NOW, inside the transaction. Anything another
                # engine did since the read above (materialized, appended, redacted): refuse, and
                # the caller does the full rebuild.
                wm_now, events_now = self._read_window()
                if (wm_now, [ev["event_id"] for ev in events_now]) != seen:
                    raise self._NotIncremental()
                for ev in events:
                    if ev["kind"] == "merge":
                        self._merge_in_place(self._conn, _decode_event_payload(ev)["payload"], info)
                    elif ev["kind"] == "alias":
                        self._alias_in_place(self._conn, _decode_event_payload(ev)["payload"], info)
                    else:
                        dispatch(self, self._conn, ev, ctx, decode=_decode_event_payload)
                from ..observations.store import finish_batch as _finish_obs, moves_documents
                from ..observations.store import touched as _obs_touched
                from ..docdates.fold import trusted_projection as _trusted
                with _trusted(events[-1]["event_id"], self):      # the highest event this batch applied
                    _finish_obs(self._conn, self, obs_dirty,
                                check_order=moves_documents(ev["kind"] for ev in events),
                                new=obs_new, touched=_obs_touched(events))
                self._conn.execute(
                    "UPDATE projection_state SET last_materialized_event_id = ? WHERE id = 1",
                    (events[-1]["event_id"],))
            info.pop("obs_dirty", None)
            info["link_docs"] = sorted(set(info["link_docs"]))
            info["mention_docs"] = sorted(set(info["mention_docs"]))
            return info
        except self._NotIncremental:
            return None
        except Exception:  # noqa: BLE001 - the transaction rolled back; the full rebuild decides
            return None

    def _alias_in_place(self, cursor, payload: Dict, info: Dict) -> None:
        """cg77: `_replay_alias` for one alias event, as SQL against the persisted registry: one
        `alias` identifier row, and the document links that name the alias key repointed to the
        canonical key. Nothing else moves for an alias whose key owns no slot. REFUSES (the caller
        defers / rebuilds) when the canonical key is unknown to the registry (replay would mint
        it) or the alias key already holds a natural-key slot (replay would also re-point the
        evidence and quarantine rows keyed by that slot's id)."""
        et = payload["entity_type"]
        cnorm = self._natural_key(et, payload["canonical_key"])
        row = cursor.execute(
            "SELECT entity_id FROM entity_identifier WHERE entity_type=? AND source='alias' "
            "AND source_id=?", (et, cnorm)).fetchone()          # replay: the alias map, first
        if row is None:
            row = cursor.execute(
                "SELECT entity_id FROM entity_identifier WHERE entity_type=? AND "
                "source='natural_key' AND source_id=?", (et, cnorm)).fetchone()
        if row is None:
            raise self._NotIncremental()                        # replay would MINT this one
        canon = row[0]
        anorm = self._natural_key(et, payload["alias_key"])
        if cursor.execute(
                "SELECT 1 FROM entity_identifier WHERE entity_type=? AND source='natural_key' "
                "AND source_id=?", (et, anorm)).fetchone():
            raise self._NotIncremental()
        cursor.execute(
            "INSERT INTO entity_identifier (entity_type, source, source_id, entity_id) "
            "VALUES (?,?,?,?) ON CONFLICT(entity_type, source, source_id) DO UPDATE "
            "SET entity_id=excluded.entity_id", (et, "alias", anorm, canon))
        wk = {(et, anorm): payload["canonical_key"]}
        for r in [dict(x) for x in cursor.execute(
                "SELECT doc_id, links FROM document WHERE json_array_length(links) > 0").fetchall()]:
            links = json.loads(r["links"])
            new = [self._repoint_link(link, wk) for link in links]
            if new != links:
                cursor.execute("UPDATE document SET links=? WHERE doc_id=?",
                               (json.dumps(new, sort_keys=True), r["doc_id"]))
                info["link_docs"].append(r["doc_id"])
        info["winners"].append(canon)

    def _merge_in_place(self, cursor, payload: Dict, info: Dict) -> None:
        et = payload["entity_type"]

        def canonical(key):
            eid = self.find_endpoint_id(et, key)       # natural-key slot, else alias, then merges
            if eid is None:
                raise self._NotIncremental()           # replay would MINT this one
            return eid
        loser, winner = canonical(payload["loser_key"]), canonical(payload["winner_key"])
        if loser == winner:
            return                                     # replay: `if loser == winner: return`
        if cursor.execute(
                "SELECT 1 FROM entity_identifier a JOIN entity_identifier m ON m.source='merged_into' "
                "AND m.source_id=a.entity_id WHERE a.entity_type=? AND a.source='natural_key' "
                "AND a.source_id=?", (et, self._natural_key(et, payload["winner_key"]))).fetchone():
            raise self._NotIncremental()               # a winner merged away before: links follow the chain
        cursor.execute(
            "INSERT INTO entity_identifier (entity_type, source, source_id, entity_id) "
            "VALUES (?,?,?,?) ON CONFLICT(entity_type, source, source_id) DO UPDATE "
            "SET entity_id=excluded.entity_id", (et, "merged_into", loser, winner))
        cursor.execute("DELETE FROM entity WHERE entity_id=?", (loser,))
        touching = [dict(r) for r in cursor.execute(
            "SELECT rel_key, from_entity_id, to_entity_id, properties FROM relationship "
            "WHERE from_entity_id=? OR to_entity_id=?", (loser, loser)).fetchall()]
        cursor.execute(
            "DELETE FROM relationship WHERE from_entity_id=? OR to_entity_id=?", (loser, loser))
        for r in touching:
            frm = winner if r["from_entity_id"] == loser else r["from_entity_id"]
            to = winner if r["to_entity_id"] == loser else r["to_entity_id"]
            if frm == to:
                continue
            self._upsert_relationship(cursor, r["rel_key"], frm, to, json.loads(r["properties"]))
        # `_rewrite_evidence_ids` for this one redirect (and no alias), as SQL on the loser's rows
        for col in ("entity_id", "from_entity_id", "to_entity_id"):
            cursor.execute(f"UPDATE assertion_evidence SET {col}=? WHERE {col}=?", (winner, loser))
        cursor.execute("UPDATE OR REPLACE property_quarantine SET entity_id=? WHERE entity_id=?",
                       (winner, loser))
        from ..observations.store import rewire_subject as _rewire_obs
        _rewire_obs(cursor, loser, winner, self, info.get("obs_dirty"))
        # `_rewrite_document_links` for this one winner_key entry, on the documents that have links
        wk = {(et, self._natural_key(et, payload["loser_key"])): payload["winner_key"]}
        for row in [dict(r) for r in cursor.execute(
                "SELECT doc_id, links FROM document WHERE json_array_length(links) > 0").fetchall()]:
            links = json.loads(row["links"])
            new = [self._repoint_link(link, wk) for link in links]
            if new != links:
                cursor.execute("UPDATE document SET links=? WHERE doc_id=?",
                               (json.dumps(new, sort_keys=True), row["doc_id"]))
                info["link_docs"].append(row["doc_id"])
        info["mention_docs"].extend(r["doc_id"] for r in cursor.execute(
            "SELECT DISTINCT doc_id FROM mention WHERE entity_id=?", (loser,)))
        info["winners"].append(winner)
        info["losers"].append(loser)

    def _materialize_entity_row(self, cursor, eid, entity_type, natural_key, props,
                                confidence, floor: float):
        """Dialect-specific execution for the `entity` kind's `apply` (kinds.py): fold the new
        properties over whatever is already materialized for `eid` (Tier 1 #5 confidence-floor
        guard applies inside fold_entity_properties) and upsert the row. Shared verbatim by
        replay() and apply_incremental() — only WHICH `eid` was resolved differs between them,
        decided by kinds._apply_entity before this is called."""
        existing = cursor.execute(
            "SELECT properties, property_confidence FROM entity WHERE entity_id=?",
            (eid,)).fetchone()
        existing_props = json.loads(existing["properties"]) if existing else {}
        existing_conf = json.loads(existing["property_confidence"]) if existing else {}
        merged, merged_conf = fold_entity_properties(
            existing_props, existing_conf, props, confidence, floor)
        cursor.execute(
            "INSERT INTO entity (entity_id, entity_type, natural_key, properties, "
            "property_confidence) VALUES (?,?,?,?,?) "
            "ON CONFLICT(entity_id) DO UPDATE SET properties=excluded.properties, "
            "property_confidence=excluded.property_confidence",
            (eid, entity_type, natural_key, json.dumps(merged, sort_keys=True),
             json.dumps(merged_conf, sort_keys=True)))

    def _materialize_document_row(self, cursor, doc_id, source, text, links, extraction_meta):
        """Dialect-specific execution for the `document` kind's `apply` (kinds.py): upsert the
        document row. `links` arrives ALREADY repointed to any merge/alias winner when needed —
        see kinds._apply_document."""
        cursor.execute(
            "INSERT INTO document (doc_id, source, text, links, extraction_meta) "
            "VALUES (?,?,?,?,?) "
            "ON CONFLICT(doc_id) DO UPDATE SET source=excluded.source, "
            "text=excluded.text, links=excluded.links, "
            "extraction_meta=excluded.extraction_meta",
            (doc_id, source, text, json.dumps(links, sort_keys=True),
             json.dumps(extraction_meta or {}, sort_keys=True)))

    def _materialize_document_version_row(self, cursor, document_version_id, doc_id, ordinal,
                                          asset_id, content_sha256, source,
                                          parser=None, parser_version=None, page_count=None):
        """Dialect-specific execution for the `document_version_created` kind's `apply`
        (kinds.py). Idempotent upsert keyed on the version id, so replaying the same event twice
        (a full rebuild after an incremental apply) converges instead of colliding.

        `parser`/`parser_version`/`page_count` (v12) default to None so a caller that predates
        them writes exactly the row it wrote before — NULL, which is what a version whose text
        did not come from a parser honestly is."""
        cursor.execute(
            "INSERT INTO document_version (document_version_id, doc_id, ordinal, asset_id, "
            "content_sha256, source, parser, parser_version, page_count) "
            "VALUES (?,?,?,?,?,?,?,?,?) "
            "ON CONFLICT(document_version_id) DO UPDATE SET doc_id=excluded.doc_id, "
            "ordinal=excluded.ordinal, asset_id=excluded.asset_id, "
            "content_sha256=excluded.content_sha256, source=excluded.source, "
            "parser=excluded.parser, parser_version=excluded.parser_version, "
            "page_count=excluded.page_count",
            (document_version_id, doc_id, ordinal, asset_id, content_sha256, source,
             parser, parser_version, page_count))

    def _materialize_chunk_rows(self, cursor, document_version_id, doc_id, chunks):
        """Dialect-specific execution for the `chunk_set_created` kind's `apply` (kinds.py).
        REPLACES the version's entire chunk set: the delete comes first so re-applying a set that
        shrank cannot leave stale trailing rows that later citations would still resolve.

        `char_start`/`char_end` (v11) are the citation offsets and are written as NULL when the
        payload omits them — a chunk event predating the span-selecting chunker has no offset pair
        that would be true of it, and inventing one would aim a citation at the wrong text.

        `page`/`heading_path` (v13) are WHERE IN THE SOURCE the chunk came from, and are NULL for
        the same kind of reason: a plain-text document has neither, and a placeholder would make a
        citation assert structure its source never had."""
        cursor.execute("DELETE FROM document_chunk WHERE document_version_id=?",
                       (document_version_id,))
        for c in chunks:
            start, end = _chunk_offsets(c)
            page, heading_path = _chunk_site(c)
            cursor.execute(
                "INSERT INTO document_chunk (chunk_id, document_version_id, doc_id, "
                "chunk_index, text, char_start, char_end, page, heading_path) "
                "VALUES (?,?,?,?,?,?,?,?,?) "
                "ON CONFLICT(chunk_id) DO UPDATE SET "
                "document_version_id=excluded.document_version_id, doc_id=excluded.doc_id, "
                "chunk_index=excluded.chunk_index, text=excluded.text, "
                "char_start=excluded.char_start, char_end=excluded.char_end, "
                "page=excluded.page, heading_path=excluded.heading_path",
                (c["chunk_id"], document_version_id, doc_id, int(c["index"]), c["text"],
                 start, end, page, heading_path))

    def _materialize_proposal_row(self, cursor, proposal_id, origin, status, change,
                                  evidence, rationale, actor):
        """Dialect-specific execution for the `proposal_created` kind's `apply` (kinds.py).

        DO NOTHING on conflict, not DO UPDATE — the deliberate difference from every other
        materializer here. The id is content-addressed over (origin, change), so a re-run of an
        extraction pass over an unchanged document re-appends the SAME proposal_id; an upsert would
        reset its `status` to 'pending' and silently resurrect a proposal a human had already
        rejected. First creation wins, and the review decision (written by `proposal_resolved`,
        which arrives LATER in the log) survives every subsequent re-proposal and every rebuild."""
        cursor.execute(
            "INSERT INTO proposal (proposal_id, origin, status, change, evidence, rationale, "
            "actor) VALUES (?,?,?,?,?,?,?) ON CONFLICT(proposal_id) DO NOTHING",
            (proposal_id, origin, status, json.dumps(change, sort_keys=True),
             json.dumps(evidence or [], sort_keys=True), rationale, actor))

    def _materialize_assertion_evidence(self, cursor, evidence_id, subject, chunk_id, doc_id,
                                        char_start, char_end, proposal_id, entity_id=None,
                                        rel_key=None, from_entity_id=None, to_entity_id=None):
        """Dialect-specific execution for the accepted half of `proposal_resolved` (kinds.py).
        DO NOTHING on conflict: the id is content-addressed over the span, so re-applying the
        event cites the sentence once rather than twice. The id columns (v17) key the citation
        by entity rather than by display string."""
        cursor.execute(
            "INSERT INTO assertion_evidence (evidence_id, subject, chunk_id, doc_id, char_start, "
            "char_end, proposal_id, entity_id, rel_key, from_entity_id, to_entity_id) "
            "VALUES (?,?,?,?,?,?,?,?,?,?,?) ON CONFLICT(evidence_id) DO NOTHING",
            (evidence_id, subject, chunk_id, doc_id, char_start, char_end, proposal_id,
             entity_id, rel_key, from_entity_id, to_entity_id))

    def _proposal_change_for(self, cursor, proposal_id):
        """The materialized proposal row's `change` (decoded), or None."""
        if not proposal_id:
            return None
        row = cursor.execute("SELECT change FROM proposal WHERE proposal_id=?",
                             (proposal_id,)).fetchone()
        if not row:
            return None
        try:
            return json.loads(row["change"]) if isinstance(row["change"], str) else row["change"]
        except ValueError:
            return None

    def _quarantine_values(self, cursor, entity_id, event_id, refused):
        """Record values a `property_retyped` coercion refused (Phase 4) — raw, flagged."""
        for prop, raw, to_type, rule in refused:
            cursor.execute(
                "INSERT INTO property_quarantine (entity_id, property, event_id, raw_value, "
                "to_type, rule) VALUES (?,?,?,?,?,?) ON CONFLICT(entity_id, property, event_id) "
                "DO UPDATE SET raw_value=excluded.raw_value, to_type=excluded.to_type, "
                "rule=excluded.rule",
                (entity_id, prop, int(event_id or 0), json.dumps(raw, sort_keys=True),
                 to_type, rule))

    def _rewrite_evidence_ids(self, cursor, alias, redirect):
        """End-of-replay pass: follow every alias/merge (in force at the END of the log) for the
        ids a citation or a quarantined value was keyed by at its own position."""
        if not alias and not redirect:
            return
        by_alias = self._alias_ids(alias)

        def fix(x):
            return self._follow(by_alias.get(x, x), redirect) if x else x
        from ..observations.store import rewire_all as _rewire_obs
        _rewire_obs(cursor, fix)
        for r in [dict(r) for r in cursor.execute(
                "SELECT evidence_id, entity_id, from_entity_id, to_entity_id "
                "FROM assertion_evidence").fetchall()]:
            new = (fix(r["entity_id"]), fix(r["from_entity_id"]), fix(r["to_entity_id"]))
            if new != (r["entity_id"], r["from_entity_id"], r["to_entity_id"]):
                cursor.execute(
                    "UPDATE assertion_evidence SET entity_id=?, from_entity_id=?, to_entity_id=? "
                    "WHERE evidence_id=?", (*new, r["evidence_id"]))
        for r in [dict(r) for r in cursor.execute(
                "SELECT DISTINCT entity_id FROM property_quarantine").fetchall()]:
            new = fix(r["entity_id"])
            if new != r["entity_id"]:
                cursor.execute("UPDATE OR REPLACE property_quarantine SET entity_id=? "
                               "WHERE entity_id=?", (new, r["entity_id"]))

    def assertion_evidence_for(self, subject: str) -> List[Dict[str, Any]]:
        """The spans that justify one asserted fact — the answer to "why do you believe this?".
        Ordered by id so the citation list is rebuild-stable."""
        return self.query(
            "SELECT * FROM assertion_evidence WHERE subject=? ORDER BY evidence_id", (subject,))

    def assertion_evidence_for_subjects(self, subjects) -> Dict[str, List[Dict[str, Any]]]:
        """`assertion_evidence_for` over MANY subjects in one query, grouped by subject.

        Exists because grounding a traversal means asking "why do you believe this edge?" once per
        returned edge, and a 50-node result would otherwise be 50 round trips. Same ordering
        guarantee as the single-subject form, so a citation list is rebuild-stable either way.

        Returns an entry for EVERY requested subject, `[]` where there is none — a caller
        distinguishing "no citations" from "not asked about" should not have to know which
        subjects happened to have rows."""
        out: Dict[str, List[Dict[str, Any]]] = {s: [] for s in subjects}
        if not out:
            return out
        keys = list(out)
        # Chunked: SQLite's default SQLITE_MAX_VARIABLE_NUMBER is 999 on older builds, and a
        # traversal cap of 200 is well under it — but the cap is configurable, and silently
        # exceeding the limit raises rather than degrading.
        for i in range(0, len(keys), 500):
            batch = keys[i:i + 500]
            rows = self.query(
                f"SELECT * FROM assertion_evidence WHERE subject IN "
                f"({','.join('?' * len(batch))}) ORDER BY evidence_id", tuple(batch))
            for r in rows:
                out.setdefault(r.get("subject"), []).append(r)
        return out

    def _resolve_proposal_row(self, cursor, proposal_id, status, resolved_by, resolved_at,
                              reason=None):
        """Dialect-specific execution for the `proposal_resolved` kind's `apply` (kinds.py): stamp
        the review decision onto the one row it names. A resolution whose proposal row is missing
        (redacted, or a segment imported ahead of its creation) is a harmless no-op, exactly like a
        pruning marker whose target is gone."""
        cursor.execute(
            "UPDATE proposal SET status=?, resolved_by=?, resolved_at=?, resolution_reason=? "
            "WHERE proposal_id=?",
            (status, resolved_by, resolved_at, reason, proposal_id))

    def _set_proposal_status_rows(self, cursor, proposal_ids, from_status, to_status):
        """cg32: the `proposal_set_aside` / `proposal_restored` kinds' apply (autonomy/events.py):
        move the named rows from `from_status` to `to_status` — only rows still in `from_status`,
        so a decision made in between (accepted / rejected) is never overwritten, and a row that is
        gone is a harmless no-op."""
        for pid in proposal_ids or []:
            cursor.execute("UPDATE proposal SET status=? WHERE proposal_id=? AND status=?",
                           (to_status, pid, from_status))

    def _retire_proposal_row(self, cursor, proposal_id):
        """Dialect-specific execution for the `proposal_retired` kind's `apply` (kinds.py): remove
        the row so its content-addressed id is free for a future proposal of the same finding.

        A retirement whose row is already gone is a harmless no-op, matching `_resolve_proposal_row`
        — a segment imported out of order, or a document redacted first, must not raise."""
        cursor.execute("DELETE FROM proposal WHERE proposal_id=?", (proposal_id,))

    def _apply_demotion(self, cursor, payload, demoted: bool):
        """Set (`demotion`) or clear (`promotion`) the `demoted` flag on the fact a pruning marker
        targets. The target row is matched by natural key against the ALREADY-materialized tables on
        the shared connection (transaction-visible, and — unlike find_endpoint_id's separate pooled
        connection — safe to call mid-replay). A target that matches nothing (already gone, or bad
        key) is a harmless no-op. Merge/alias redirect-following is a deliberate P1 non-goal: a
        merged-away entity's row no longer exists, so its marker no-ops."""
        target = (payload or {}).get("target") or {}
        tt = target.get("type")
        val = 1 if demoted else 0
        try:
            if tt == "entity":
                nk = target.get("natural_key") or self._natural_key(
                    target["entity_type"], target["key"])
                cursor.execute(
                    "UPDATE entity SET demoted=? WHERE entity_type=? AND natural_key=?",
                    (val, target["entity_type"], nk))
            elif tt == "relationship":
                fnk = target.get("from_natural_key") or self._natural_key(
                    target["from_type"], target["from_key"])
                tnk = target.get("to_natural_key") or self._natural_key(
                    target["to_type"], target["to_key"])
                cursor.execute(
                    "UPDATE relationship SET demoted=? WHERE rel_key=? "
                    "AND from_entity_id=(SELECT entity_id FROM entity WHERE entity_type=? AND natural_key=?) "
                    "AND to_entity_id=(SELECT entity_id FROM entity WHERE entity_type=? AND natural_key=?)",
                    (val, target["rel_key"], target["from_type"], fnk, target["to_type"], tnk))
            elif tt == "document":
                cursor.execute(
                    "UPDATE document SET demoted=? WHERE doc_id=?", (val, target["doc_id"]))
        except (KeyError, ValueError):
            return   # malformed target -> no-op (the marker is retained for audit regardless)

    def _resolve_or_mint_entity(self, cursor, entity_type, natural_key):
        """Incremental identity resolution mirroring full replay's _replay_resolve, but against
        the PERSISTED registry (no in-memory alias/redirect maps — an incremental batch contains
        no marker events, so those maps are static and equal their persisted form): natural-key
        slot, else alias slot, following any merge chain; mint a fresh natural-key slot only when
        neither exists. Runs on the shared connection so ids minted earlier in the batch are
        visible to later events in the same transaction."""
        norm = self._normalize(natural_key)
        for source in ("natural_key", "alias"):
            row = cursor.execute(
                "SELECT entity_id FROM entity_identifier WHERE entity_type=? AND source=? "
                "AND source_id=?", (entity_type, source, norm)).fetchone()
            if row:
                return self._follow_merged(entity_type, row["entity_id"])
        return self._resolve_entity_id(cursor, entity_type, natural_key)

    def _resolve_or_mint_endpoint(self, cursor, entity_type, key):
        """Endpoint/link variant of _resolve_or_mint_entity: derive the natural key from the
        type's resolution policy (dict / bare-value shorthand / legacy raw key), then resolve."""
        keys = self.resolution.get(entity_type)
        if not keys:
            return self._resolve_or_mint_entity(cursor, entity_type, key)
        if isinstance(key, dict):
            props = key
        elif len(keys) == 1:
            props = {keys[0]: key}
        else:
            raise ValueError(
                f"{entity_type} endpoint needs identifying properties {keys}; got a bare value")
        return self._resolve_or_mint_entity(cursor, entity_type, self.derive_key(entity_type, props))

    def _winner_key_map(self) -> dict:
        """Rebuild the (type, normalized old key) -> surviving display key map from the log's
        alias/merge markers ONLY — enough for _repoint_link to rewrite a new document's links to
        the merge/alias winner exactly as full replay's final rewrite pass would. Reads only
        marker events (rare operator actions), so it doesn't reintroduce an O(history) scan.

        The fold (_fold_winner_key_map) MIRRORS full replay's _replay_alias/_replay_merge — it
        resolves loser/winner ids through the accumulated redirect/alias maps and skips a merge
        whose resolved loser == resolved winner — so the incremental document-link repoint is
        byte-identical to a full replay even for a merge CYCLE (A->B then B->A), the case that
        previously diverged (SF-5)."""
        with self._lock:
            rows = self._conn.execute(
                "SELECT event_id, kind, payload FROM event_log WHERE kind IN ('alias','merge') "
                "ORDER BY event_id").fetchall()
        markers = [_decode_event_payload(dict(r)) for r in rows]
        if markers:
            # Phase 4: a marker written before a type rename names the OLD type; fold it under
            # the current schema exactly as full replay does.
            from ..schema_log import plan_for
            plan = plan_for(self)
            if not plan.trivial:
                markers = [plan.translate(m) for m in markers]
        return self._fold_winner_key_map([(m["kind"], m["payload"]) for m in markers])

    # ---- alias / merge replay helpers ----------------------------------------

    def _replay_resolve(self, cursor, entity_type, natural_key, alias, redirect):
        """Resolve an entity's derived natural key to its surviving canonical id during replay:
        honor an alias in effect (short-circuit to the canonical id WITHOUT minting a phantom),
        else resolve/mint via the natural-key slot, then follow any merge redirect to the winner."""
        akey = (entity_type, self._normalize(natural_key))
        base = (alias[akey] if akey in alias
                else self._resolve_entity_id(cursor, entity_type, natural_key))
        return self._follow(base, redirect)

    def _replay_endpoint(self, cursor, entity_type, key, alias, redirect):
        """Resolve a relationship endpoint key (dict or bare) to its surviving canonical id."""
        akey = (entity_type, self._natural_key(entity_type, key))
        base = alias[akey] if akey in alias else self._resolve_endpoint(cursor, entity_type, key)
        return self._follow(base, redirect)

    def _upsert_relationship(self, cursor, rel_key, frm, to, new_props):
        existing = cursor.execute(
            "SELECT properties FROM relationship WHERE rel_key=? AND from_entity_id=? "
            "AND to_entity_id=?", (rel_key, frm, to)).fetchone()
        merged = {**(json.loads(existing["properties"]) if existing else {}), **new_props}
        cursor.execute(
            "INSERT INTO relationship (rel_key, from_entity_id, to_entity_id, properties) "
            "VALUES (?,?,?,?) "
            "ON CONFLICT(rel_key, from_entity_id, to_entity_id) DO UPDATE "
            "SET properties=excluded.properties", (rel_key, frm, to, json.dumps(merged, sort_keys=True)))

    def _replay_alias(self, cursor, payload, alias, winner_key):
        et = payload["entity_type"]
        canon = self._replay_resolve_key(cursor, et, payload["canonical_key"], alias, {})
        akey = (et, self._natural_key(et, payload["alias_key"]))
        alias[akey] = canon
        # Feed the document-link final pass (_rewrite_document_links): a prior document link to the
        # alias key repoints to the canonical key after aliasing. Benign/desirable — the alias tool
        # refuses aliasing a key that already owns its own entity, so this never orphans a link.
        winner_key[akey] = payload["canonical_key"]
        # Persist so the read path (find_endpoint_id/resolve) follows the alias after replay.
        cursor.execute(
            "INSERT INTO entity_identifier (entity_type, source, source_id, entity_id) "
            "VALUES (?,?,?,?) ON CONFLICT(entity_type, source, source_id) DO UPDATE "
            "SET entity_id=excluded.entity_id",
            (et, "alias", self._natural_key(et, payload["alias_key"]), canon))

    def _replay_merge(self, cursor, payload, redirect, alias, winner_key):
        et = payload["entity_type"]
        loser = self._replay_resolve_key(cursor, et, payload["loser_key"], alias, redirect)
        winner = self._replay_resolve_key(cursor, et, payload["winner_key"], alias, redirect)
        if loser == winner:
            return
        redirect[loser] = winner
        winner_key[(et, self._natural_key(et, payload["loser_key"]))] = payload["winner_key"]
        # Persist the id->id redirect so the read path resolves the loser key to the winner.
        cursor.execute(
            "INSERT INTO entity_identifier (entity_type, source, source_id, entity_id) "
            "VALUES (?,?,?,?) ON CONFLICT(entity_type, source, source_id) DO UPDATE "
            "SET entity_id=excluded.entity_id", (et, "merged_into", loser, winner))
        # Remove the loser entity and rewire its relationships to the winner (dedup + drop the
        # self-loops a merge of two connected entities would create).
        cursor.execute("DELETE FROM entity WHERE entity_id=?", (loser,))
        touching = [dict(r) for r in cursor.execute(
            "SELECT rel_key, from_entity_id, to_entity_id, properties FROM relationship "
            "WHERE from_entity_id=? OR to_entity_id=?", (loser, loser)).fetchall()]
        cursor.execute(
            "DELETE FROM relationship WHERE from_entity_id=? OR to_entity_id=?", (loser, loser))
        for r in touching:
            frm = winner if r["from_entity_id"] == loser else r["from_entity_id"]
            to = winner if r["to_entity_id"] == loser else r["to_entity_id"]
            if frm == to:
                continue
            self._upsert_relationship(cursor, r["rel_key"], frm, to, json.loads(r["properties"]))

    def _replay_resolve_key(self, cursor, entity_type, key, alias, redirect):
        """Resolve an alias/merge payload key (dict or bare) to its surviving canonical id."""
        akey = (entity_type, self._natural_key(entity_type, key))
        base = alias[akey] if akey in alias else self._resolve_endpoint(cursor, entity_type, key)
        return self._follow(base, redirect)

    def _rewrite_document_links(self, cursor, winner_key):
        if not winner_key:
            return
        for row in [dict(r) for r in
                    cursor.execute("SELECT doc_id, links FROM document").fetchall()]:
            links = json.loads(row["links"])
            new = [self._repoint_link(link, winner_key) for link in links]
            if new != links:
                cursor.execute("UPDATE document SET links=? WHERE doc_id=?",
                               (json.dumps(new, sort_keys=True), row["doc_id"]))

    def _repoint_link(self, link, winner_key):
        """Follow the winner_key chain so a document link to a merged/aliased key points at the
        surviving winner's key (chained merges: B->A->C repoints B's links straight to C)."""
        et, ek = link.get("entity_type"), link.get("entity_key")
        if et is None or ek is None:
            return link
        new_key, seen = ek, set()
        cur = (et, self._natural_key(et, ek))
        while cur in winner_key and cur[1] not in seen:
            seen.add(cur[1])
            new_key = winner_key[cur]
            cur = (et, self._natural_key(et, new_key))
        return link if new_key == ek else {**link, "entity_key": new_key}

    # ---- identity resolution -------------------------------------------------

    def find_entity_id(self, entity_type: str, natural_key: str):
        """Read-only resolution: returns the canonical id if it exists, else None. Follows
        alias/merge redirects (Item 10) so an aliased or merged-away key resolves to the
        SURVIVING canonical entity — the natural-key slot, else an alias, then any merge chain."""
        norm = self._normalize(natural_key)
        rows = self.query(
            "SELECT entity_id FROM entity_identifier WHERE entity_type=? AND source='natural_key' "
            "AND source_id=?", (entity_type, norm))
        if not rows:
            rows = self.query(
                "SELECT entity_id FROM entity_identifier WHERE entity_type=? AND source='alias' "
                "AND source_id=?", (entity_type, norm))
        if not rows:
            return None
        return self._follow_merged(entity_type, rows[0]["entity_id"])

    def _follow_merged(self, entity_type: str, entity_id: str) -> str:
        """Follow the persisted merged_into (loser id -> winner id) chain to the surviving id."""
        seen = set()
        while entity_id not in seen:
            seen.add(entity_id)
            rows = self.query(
                "SELECT entity_id FROM entity_identifier WHERE entity_type=? "
                "AND source='merged_into' AND source_id=?", (entity_type, entity_id))
            if not rows:
                return entity_id
            entity_id = rows[0]["entity_id"]
        return entity_id

    def find_endpoint_id(self, entity_type: str, key):
        """Read-only identity lookup mirroring _resolve_endpoint (no minting)."""
        keys = self.resolution.get(entity_type)
        if not keys:
            return self.find_entity_id(entity_type, key)
        if isinstance(key, dict):
            props = key
        elif len(keys) == 1:
            props = {keys[0]: key}
        else:
            raise ValueError(
                f"{entity_type} lookup needs identifying properties {keys}; got a bare value")
        return self.find_entity_id(entity_type, self.derive_key(entity_type, props))

    def endpoint_resolver(self):
        """cg43: `find_endpoint_id` for MANY lookups at once. One read of the identifier table
        (natural keys, aliases, merge redirects) answers every lookup in memory, identically —
        the spine's first admission resolved ~20,000 accepted findings one at a time, 3-4 SQL
        statements each (5.5 s of 7). A snapshot: valid for the pass that asked for it, not kept."""
        snap: Dict[Any, str] = {}
        for r in self.query("SELECT entity_type, source, source_id, entity_id FROM "
                            "entity_identifier WHERE source IN ('natural_key','alias','merged_into')"):
            snap[(r["entity_type"], r["source"], r["source_id"])] = r["entity_id"]

        def find_entity(entity_type, natural_key):
            norm = self._normalize(natural_key)
            eid = snap.get((entity_type, "natural_key", norm)) or snap.get((entity_type, "alias", norm))
            if not eid:
                return None
            seen = set()
            while eid not in seen:
                seen.add(eid)
                nxt = snap.get((entity_type, "merged_into", eid))
                if not nxt:
                    return eid
                eid = nxt
            return eid

        def find_endpoint(entity_type, key):
            keys = self.resolution.get(entity_type)
            if not keys:
                return find_entity(entity_type, key)
            if isinstance(key, dict):
                props = key
            elif len(keys) == 1:
                props = {keys[0]: key}
            else:
                raise ValueError(
                    f"{entity_type} lookup needs identifying properties {keys}; got a bare value")
            return find_entity(entity_type, self.derive_key(entity_type, props))
        return find_endpoint

    def resolve_entity_id(self, entity_type: str, natural_key: str) -> str:
        """label_match dedup: same (type, normalized key) -> same canonical id."""
        return self._resolve_entity_id(self._conn, entity_type, natural_key)

    def _resolve_entity_id(self, cursor, entity_type: str, natural_key: str) -> str:
        """Resolve/mint on the shared connection. During replay this runs inside the open
        BEGIN IMMEDIATE transaction, so newly minted ids are visible to later events."""
        norm = self._normalize(natural_key)
        with self._lock:
            row = cursor.execute(
                "SELECT entity_id FROM entity_identifier WHERE entity_type=? AND source=? "
                "AND source_id=?", (entity_type, "natural_key", norm)).fetchone()
            if row:
                return row["entity_id"]
            entity_id = self._mint_entity_id(entity_type, norm)
            cursor.execute(
                "INSERT INTO entity_identifier (entity_type, source, source_id, entity_id) "
                "VALUES (?,?,?,?) ON CONFLICT DO NOTHING",
                (entity_type, "natural_key", norm, entity_id))
            return cursor.execute(
                "SELECT entity_id FROM entity_identifier WHERE entity_type=? AND source=? "
                "AND source_id=?", (entity_type, "natural_key", norm)).fetchone()["entity_id"]

    def _resolve_endpoint(self, cursor, entity_type: str, key):
        """Resolve a relationship endpoint to a canonical id using the SAME identity
        derivation as entities. `key` is a dict of resolution-key properties, or a bare
        string (single-resolution-key shorthand); falls back to raw-key when no policy."""
        keys = self.resolution.get(entity_type)
        if not keys:
            return self._resolve_entity_id(cursor, entity_type, key)   # legacy: raw key
        if isinstance(key, dict):
            props = key
        elif len(keys) == 1:
            props = {keys[0]: key}
        else:
            raise ValueError(
                f"{entity_type} endpoint needs identifying properties {keys}; got a bare value")
        return self._resolve_entity_id(cursor, entity_type, self.derive_key(entity_type, props))

    # ---- projection watermark ------------------------------------------------

    def head_event_id(self) -> int:
        rows = self.query("SELECT COALESCE(MAX(event_id), 0) AS h FROM event_log")
        return rows[0]["h"]

    def log_signature(self):
        """`(head event_id, event count, in-place rewrites, materialized watermark, projected
        watermark)` — what every derived cache (the autonomy fold, the conflicts index, document
        dates, the read cache, the graph snapshot) keys on — recomputed only when the database
        changed. Indexes 0..2 keep their meaning (incremental folds use them); 3..4 make the gap
        between a log append and its materialization a signature of its own (cg48 fix round, C1).

        cg29: `COUNT(*)` over the whole log costs milliseconds, and the graph snapshot asked for
        it once per EDGE (3,500 edges: 10 s). SQLite says cheaply whether anything changed:
        `PRAGMA data_version` moves when another connection (another process) commits, and the
        connection's `total_changes` moves with every row this connection writes. Neither moving
        means the log is byte-identical, so the memoized signature is exact."""
        if self._readers_on() and not self._lock._is_owned():
            try:
                return self._log_signature_unlocked()
            except sqlite3.Error:
                pass
        with self._lock:
            try:
                dv = self._conn.execute("PRAGMA data_version").fetchone()[0]
                stamp = (dv, self._conn.total_changes)
            except sqlite3.Error:
                stamp = None
            hit = getattr(self, "_sig_memo", None)
            if stamp is not None and hit is not None and hit[0] == stamp:
                return hit[1]
            sig = self._sig_row(self._conn)
            self._sig_memo = (stamp, sig) if stamp is not None else None
            return sig

    def projected_watermark(self) -> int:
        """Highest event_id the GRAPH projection has caught up to (0 if never). The changed set
        for an incremental projection is exactly the events appended past this."""
        rows = self.query(
            "SELECT COALESCE(last_projected_event_id, 0) AS p FROM projection_state WHERE id=1")
        return rows[0]["p"] if rows else 0

    def changed_since(self, since_event_id: int) -> Dict[str, Any]:
        """Which entities/relationships/documents changed since the graph watermark — resolved to
        current ids — plus a has_marker flag (see LogStoreBase._compute_changed). Reads ONLY the
        events past the watermark (O(batch)); JSON payload is TEXT here, so decode it to a dict."""
        rows = self.query(
            "SELECT event_id, kind, entity_type, entity_key, payload FROM event_log "
            "WHERE event_id > %s ORDER BY event_id", (since_event_id,))
        for r in rows:
            r["payload"] = json.loads(r["payload"])
        return self._compute_changed(rows)

    def entities_by_ids(self, entity_ids) -> List[Dict[str, Any]]:
        """Current materialized rows for the given entity ids (empty in -> empty out), decoded to
        the same dict shape as current_entities(). Selected by id so an incremental projection stays
        O(changed), never scanning the whole entity table."""
        ids = list(entity_ids)
        if not ids:
            return []
        placeholders = ",".join("?" for _ in ids)
        rows = self.query(
            f"SELECT * FROM entity WHERE entity_id IN ({placeholders}) ORDER BY entity_id",
            tuple(ids))
        for r in rows:
            r["properties"] = json.loads(r["properties"])
            # Tier 1 #5 consistency fix: decode property_confidence like current_entities()/
            # candidates_for_type() already do -- this row previously left it as a raw TEXT JSON
            # string here (latent trap: any future caller reading this field would get a string,
            # not a dict).
            r["property_confidence"] = json.loads(r["property_confidence"])
        return rows

    def relationships_by_triples(self, triples) -> List[Dict[str, Any]]:
        """Current materialized relationship rows for the given (rel_key, from_id, to_id) triples,
        decoded like current_relationships(). Fetches rows touching the changed endpoints, then
        filters to the exact triples — bounded by the changed set, never O(history)."""
        triples = list(triples)
        if not triples:
            return []
        want = {(t[0], t[1], t[2]) for t in triples}
        endpoints = list({t[1] for t in triples} | {t[2] for t in triples})
        placeholders = ",".join("?" for _ in endpoints)
        rows = self.query(
            f"SELECT * FROM relationship WHERE from_entity_id IN ({placeholders}) "
            f"OR to_entity_id IN ({placeholders})", tuple(endpoints) + tuple(endpoints))
        out = []
        for r in rows:
            if (r["rel_key"], r["from_entity_id"], r["to_entity_id"]) in want:
                r["properties"] = json.loads(r["properties"])
                out.append(r)
        return out

    def relationships_with_endpoints(self, entity_ids) -> List[Dict[str, Any]]:
        """Materialized relationship rows with ANY of `entity_ids` as an endpoint (from OR to),
        decoded like current_relationships(). Keyed by the indexed endpoint columns so this pulls
        only relationships referencing the batch's entities, never a history scan (see the Store
        counterpart for the deferred-endpoint rationale)."""
        ids = list(entity_ids)
        if not ids:
            return []
        placeholders = ",".join("?" for _ in ids)
        rows = self.query(
            f"SELECT * FROM relationship WHERE from_entity_id IN ({placeholders}) "
            f"OR to_entity_id IN ({placeholders})", tuple(ids) + tuple(ids))
        for r in rows:
            r["properties"] = json.loads(r["properties"])
        return rows

    def documents_with_links(self) -> List[Dict[str, Any]]:
        """(doc_id, source, decoded links) for every document carrying at least one link — narrowed
        so the caller resolves only those candidates' links. Selects doc_id + source + links but NOT
        the (potentially large) `text` column — describe_entity (SF-3) needs only id/source for its
        doc listing, documents_referencing needs only the links. links is TEXT JSON here, so decode
        it to a list (matching Store's shape)."""
        rows = self.query(
            "SELECT doc_id, source, links FROM document WHERE json_array_length(links) > 0 "
            "ORDER BY doc_id")
        for r in rows:
            r["links"] = json.loads(r["links"])
        return rows

    def mark_projected(self, upto: Optional[int] = None):
        """Record that the projection is current as of the latest appended event, or (s7/H1) as of
        `upto` when a rebuild worked from state it read earlier: an event another process appended
        after that read is then still past the watermark and the next incremental pass applies it."""
        with self._lock, self._busy_as_timeout():
            if upto is None:
                self._conn.execute(
                    "UPDATE projection_state SET "
                    "last_projected_event_id = (SELECT COALESCE(MAX(event_id), 0) FROM event_log), "
                    "updated_at = datetime('now') WHERE id = 1")
            else:
                self._conn.execute(
                    "UPDATE projection_state SET "
                    "last_projected_event_id = MIN(?, (SELECT COALESCE(MAX(event_id), 0) "
                    "FROM event_log)), updated_at = datetime('now') WHERE id = 1", (int(upto),))

    def projection_lag(self) -> Dict[str, Any]:
        """How far the projection trails the event log."""
        rows = self.query(
            "SELECT (SELECT COALESCE(MAX(event_id), 0) FROM event_log) AS head, "
            "COALESCE((SELECT last_projected_event_id FROM projection_state WHERE id=1), 0) "
            "AS projected")
        head, projected = rows[0]["head"], rows[0]["projected"]
        return {"head": head, "projected": projected, "lag": max(0, head - projected),
                "up_to_date": head <= projected}

    # ---- lexical keyword index (#12 hybrid retrieval) ------------------------
    # An FTS5 virtual table over chunk text, living in the log-store DB but a REBUILDABLE
    # projection (not source of truth), so it is created lazily/idempotently OUTSIDE the shared
    # migration ladder (FTS5 is SQLite-only; Postgres uses tsvector) and kept out of the schema
    # contract (_REQUIRED_TABLES). The `porter` tokenizer adds stemming so a query token matches
    # inflected forms ("melting" ~ "melt"), matching Postgres' english-config stemming.

    # The FTS row shape. `page`/`heading_path` ride along UNINDEXED (Phase 1: "carry page/heading
    # metadata into the index rows") so a keyword hit can say WHERE it is without a second lookup;
    # they are not tokenized, so BM25 ranking is exactly what it was.
    _FTS_COLUMNS = ("chunk_id", "doc_id", "source", "page", "heading_path", "text")

    def _ensure_kw_table(self):
        """Create the FTS projection, or RE-create it when it has an older row shape.

        A pre-Phase-1 table is keyed by the retired positional ids and lacks the metadata columns;
        FTS5 cannot ALTER, and the table is a disposable projection, so it is dropped and the
        projection watermark reset to 0 — the next `Projector.project()` then rebuilds every
        projection from the log (see its zero-watermark branch), which is the upgrade path."""
        with self._lock, self._busy_as_timeout():
            cols = [r["name"] for r in self._conn.execute(
                "PRAGMA table_info(chunk_fts)").fetchall()]
            if self._meta_get("fts_gen") == "2":
                self._ensure_v1_retired(cols)
                return
            if cols and tuple(cols) != self._FTS_COLUMNS:
                self._conn.execute("DROP TABLE chunk_fts")
                self._conn.execute(
                    "UPDATE projection_state SET last_projected_event_id = 0 WHERE id = 1")
                cols = []
            if not cols:
                self._conn.execute(
                    "CREATE VIRTUAL TABLE IF NOT EXISTS chunk_fts USING fts5("
                    "chunk_id UNINDEXED, doc_id UNINDEXED, source UNINDEXED, page UNINDEXED, "
                    "heading_path UNINDEXED, text, tokenize='porter unicode61')")

    # ---- cg71: the contextual keyword index (chunk_fts2) ---------------------------------------
    # A second FTS5 table whose rows also carry the chunk's deterministic header (canongraph/
    # chunkctx.py) as a separately weighted column, plus `chunk_ctx` (chunk_id -> header) for the
    # cross-encoder. `index_meta.fts_gen` says which table serves reads: '1' = chunk_fts (a memory
    # built before cg71), '2' = chunk_fts2. A v1 memory keeps serving from chunk_fts WHILE the
    # background re-index (canongraph/reindex.py) fills chunk_fts2 document by document, writing
    # both on every ingest in the meantime; the flip to '2' is one transaction, so a read never sees
    # a half-built index. A brand-new memory starts at '2'.
    _FTS2_COLUMNS = ("chunk_id", "doc_id", "source", "page", "heading_path", "text", "ctx")

    def _meta_get(self, key: str) -> Optional[str]:
        with self._lock, self._busy_as_timeout():
            try:
                r = self._conn.execute("SELECT value FROM index_meta WHERE key=?", (key,)).fetchone()
            except Exception:  # noqa: BLE001  (table absent: a read-only open of an older file)
                return None
        return r[0] if r else None

    def _meta_set(self, key: str, value: str) -> None:
        with self._lock, self._busy_as_timeout():
            self._conn.execute("CREATE TABLE IF NOT EXISTS index_meta(key TEXT PRIMARY KEY, value TEXT)")
            self._conn.execute("INSERT OR REPLACE INTO index_meta(key, value) VALUES (?, ?)", (key, value))

    def _meta_read(self, key: str) -> Optional[str]:
        """`index_meta[key]` for the READ path: through `query`, i.e. on this thread's read
        connection, never queued behind the store-wide write lock (review I3)."""
        try:
            r = self.query("SELECT value FROM index_meta WHERE key=?", (key,))
        except Exception:  # noqa: BLE001  (table absent: an older file)
            return None
        return r[0]["value"] if r else None

    def fts_gen(self) -> int:
        """2 when reads are served by `chunk_fts2`, else 1 (the pre-cg71 shape).

        Read-path cheap (review I3): the generation only ever moves 1 -> 2 while a memory is open,
        so once a COMMITTED 2 is seen it is remembered on the store and never read again; until
        then it is read off-lock on the per-thread read connection (another process may flip it)."""
        if getattr(self, "_fts_gen_known", None) == 2:
            return 2
        v = self._meta_read("fts_gen")
        if v is not None:
            g = int(v)
            if g == 2:
                self._fts_gen_known = 2
            return g
        try:
            filled = bool(self.query("SELECT 1 AS x FROM chunk_fts LIMIT 1"))
        except Exception:  # noqa: BLE001  (no chunk_fts at all)
            filled = False
        # PURE READ (cross-profile search opens other memories' logs): an empty or absent v1 table is
        # a new memory - born at 2; the write paths record it (_ensure_kw2_table / index_chunks).
        return 1 if filled else 2

    def _note_gen2(self) -> None:
        """Remember gen 2 after a flip COMMITTED (not inside an outer transaction that may roll back)."""
        if not self._conn.in_transaction:
            self._fts_gen_known = 2

    # cg71 fix round (M8): after the flip `chunk_fts` is not dropped for good but replaced by an
    # EMPTY marker table of a different row shape. An OLDER app that opens the memory then sees an
    # unknown `chunk_fts` shape at open (its _ensure_kw_table), drops it and resets the projection
    # watermark, and its open rebuilds every projection from the log - its keyword search is whole,
    # never silently empty. Its read-only cross-profile reads see an empty table (no error).
    # When this app reopens a memory recorded at gen 2 whose `chunk_fts` holds rows again, an older
    # app has written it: the v2 tables (which that app never maintained - it may have ingested or
    # REDACTED documents) are dropped and the memory goes back to v1 and re-migrates.
    _V1_RETIRED_MARK = "cg_index_v2"

    def _create_v1_marker(self) -> None:
        """Caller holds the lock (inside a transaction when the flip needs to be atomic)."""
        self._conn.execute("DROP TABLE IF EXISTS chunk_fts")
        self._conn.execute(
            "CREATE VIRTUAL TABLE chunk_fts USING fts5(chunk_id UNINDEXED, doc_id UNINDEXED, "
            f"source UNINDEXED, text, {self._V1_RETIRED_MARK} UNINDEXED, tokenize='porter unicode61')")

    def _ensure_v1_retired(self, cols) -> None:
        """At open, for a memory recorded at gen 2 (caller holds the lock)."""
        if self._V1_RETIRED_MARK in cols:
            return
        filled = bool(cols) and self._conn.execute(
            "SELECT 1 FROM chunk_fts LIMIT 1").fetchone() is not None
        with self._transaction():
            if filled and tuple(cols) == self._FTS_COLUMNS:
                logging.getLogger("canongraph").info("an older CanonGraph wrote this memory's keyword index; re-indexing it")
                self._conn.execute("DROP TABLE IF EXISTS chunk_fts2")
                self._conn.execute("DROP TABLE IF EXISTS chunk_ctx")
                self._conn.execute(
                    "INSERT OR REPLACE INTO index_meta(key, value) VALUES ('fts_gen', '1')")
                self._conn.execute("DELETE FROM index_meta WHERE key='fts_migrating'")
                self._fts_gen_known = None
                dropped = True
            else:
                self._create_v1_marker()
                dropped = False
        if dropped:
            self._checkpoint_dropped_index()

    def _checkpoint_dropped_index(self) -> None:
        """The dropped v2 rows may describe documents an older app REDACTED. secure_delete zeroes
        their pages, but the zeroed copies sit in the WAL until a checkpoint, so the plaintext stays
        readable in log.sqlite until then: checkpoint now (best effort, outside any transaction)."""
        try:
            with self._lock:
                if not self._conn.in_transaction:
                    self._conn.execute("PRAGMA wal_checkpoint(TRUNCATE)")
        except Exception:  # noqa: BLE001
            pass

    def _ensure_kw2_table(self) -> None:
        with self._lock, self._busy_as_timeout():
            self._conn.execute("CREATE TABLE IF NOT EXISTS index_meta(key TEXT PRIMARY KEY, value TEXT)")
            self._conn.execute(
                "CREATE VIRTUAL TABLE IF NOT EXISTS chunk_fts2 USING fts5("
                "chunk_id UNINDEXED, doc_id UNINDEXED, source UNINDEXED, page UNINDEXED, "
                "heading_path UNINDEXED, text, ctx, tokenize='porter unicode61')")
            self._conn.execute(
                "CREATE TABLE IF NOT EXISTS chunk_ctx(chunk_id TEXT PRIMARY KEY, doc_id TEXT, ctx TEXT)")
            self._conn.execute("CREATE INDEX IF NOT EXISTS chunk_ctx_doc ON chunk_ctx(doc_id)")

    def fts_match(self, phrase: str):
        """(table, MATCH string) for a BODY-ONLY phrase query against whichever keyword table serves
        reads - the header column is excluded so a title cannot count as an occurrence."""
        if self.fts_gen() == 2:
            return "chunk_fts2", "text : " + phrase
        return "chunk_fts", phrase

    def fts_migration_pending(self) -> bool:
        """True when a v1 memory has indexed chunks but has not yet been flipped to the v2 index."""
        return self.fts_gen() == 1

    def begin_fts_migration(self) -> None:
        """Start a migration run: the v2 tables are (re)created EMPTY and dual-writing starts.

        Every run re-does every document, so rows a previous interrupted run left - or rows that
        went stale while an older app had the memory, possibly for documents it since REDACTED - are
        never carried into the flip. A no-op once the memory is at gen 2."""
        with self._lock, self._busy_as_timeout():
            if self._meta_get("fts_gen") == "2":
                return
            self._ensure_kw2_table()
            with self._transaction():
                self._conn.execute("DROP TABLE IF EXISTS chunk_fts2")
                self._conn.execute("DROP TABLE IF EXISTS chunk_ctx")
            self._checkpoint_dropped_index()
            self._ensure_kw2_table()
            self._meta_set("fts_migrating", "1")

    def finish_fts_migration(self) -> None:
        """Flip reads to chunk_fts2 and retire chunk_fts, in ONE transaction."""
        with self._transaction():
            self._conn.execute(
                "INSERT OR REPLACE INTO index_meta(key, value) VALUES ('fts_gen', '2')")
            self._conn.execute("DELETE FROM index_meta WHERE key='fts_migrating'")
            self._create_v1_marker()     # DROP (erases the v1 segments) + the empty marker (M8)
        self._note_gen2()

    def chunk_ctx_map(self, chunk_ids) -> Dict[str, str]:
        """{chunk_id: header} for the ids that have one (the cross-encoder's framing)."""
        ids = [i for i in dict.fromkeys(chunk_ids) if i]
        out: Dict[str, str] = {}
        if not ids or self.fts_gen() != 2 and self._meta_read("fts_migrating") is None:
            return out
        try:
            for i in range(0, len(ids), 500):
                b = ids[i:i + 500]
                for r in self.query(
                        f"SELECT chunk_id, ctx FROM chunk_ctx WHERE chunk_id IN ({','.join('?' for _ in b)})", b):
                    out[r["chunk_id"]] = r["ctx"]
        except Exception:  # noqa: BLE001
            return {}
        return out

    def _insert_fts2_rows(self, documents) -> None:
        from ..vault.documents import prepared_chunk_entries
        for d in documents:
            for c in prepared_chunk_entries(d):
                self._conn.execute(
                    "INSERT INTO chunk_fts2 (chunk_id, doc_id, source, page, heading_path, text, ctx) "
                    "VALUES (?,?,?,?,?,?,?)",
                    (c["chunk_id"], d["doc_id"], d.get("source"), c.get("page"),
                     c.get("heading_path"), c["text"], c.get("ctx") or ""))
                self._conn.execute("INSERT OR REPLACE INTO chunk_ctx(chunk_id, doc_id, ctx) VALUES (?,?,?)",
                                   (c["chunk_id"], d["doc_id"], c.get("ctx") or ""))

    def _replace_fts2_docs(self, documents) -> None:
        doc_ids = [d["doc_id"] for d in documents]
        for i in range(0, len(doc_ids), 500):
            b = doc_ids[i:i + 500]
            marks = ",".join("?" for _ in b)
            self._conn.execute(f"DELETE FROM chunk_fts2 WHERE doc_id IN ({marks})", b)
            self._conn.execute(f"DELETE FROM chunk_ctx WHERE doc_id IN ({marks})", b)
        self._insert_fts2_rows(documents)

    def index_chunks(self, documents: List[Dict[str, Any]]) -> None:
        """Fully REPLACE the keyword index with the chunks of `documents` (each {doc_id, source,
        chunks:[...]}). Called by the Projector whenever it (re)writes the chunk set — so the
        lexical index stays byte-for-byte consistent with the graph's chunk set, all-or-nothing.
        Caller holds write_lock() (server ingest/redact do).

        Ends with an FTS5 `rebuild` because DELETE is not erasure here (G2-F8). `chunk_fts` is a
        CONTENTFUL fts5 table, so DELETE writes tombstones into the index and the deleted row's
        TERM STRINGS stay readable in the existing `chunk_fts_data` segments until some later
        merge happens to rewrite them. Those are live rows, so redact's VACUUM does not reclaim
        them either — a redacted document's rare terms survived in the keyword index. `rebuild`
        discards the index and regenerates it from the (now correct) content rows, inside the same
        transaction, so the index that lands is all-or-nothing with the chunk set it describes."""
        # cg71: a full replace carries EVERY current document with its header, so it is a complete v2
        # index by construction - it also finishes (or skips) a pending migration, and v1 retires.
        self._ensure_kw2_table()
        with self._transaction():
            self._conn.execute("DELETE FROM chunk_fts2")
            self._conn.execute("DELETE FROM chunk_ctx")
            self._insert_fts2_rows(documents)
            self._conn.execute("INSERT INTO chunk_fts2(chunk_fts2) VALUES('rebuild')")
            self._conn.execute("INSERT OR REPLACE INTO index_meta(key, value) VALUES ('fts_gen', '2')")
            self._conn.execute("DELETE FROM index_meta WHERE key='fts_migrating'")
            # DROP, not DELETE: a redacted document's terms must leave the old segments too (G2-F8)
            self._create_v1_marker()
        self._note_gen2()

    def reindex_documents(self, documents: List[Dict[str, Any]]) -> None:
        """Replace ONLY these documents' rows in the keyword index (incremental ingest, Phase 1).

        No FTS5 `rebuild` here, unlike `index_chunks`: that command exists so a REDACTED
        document's terms leave the index segments (G2-F8), and redaction always goes through a
        full rebuild (`index_chunks`). A re-ingested document's superseded version is not a
        deletion — its text stays in the log and its version rows — so tombstoning its old rows is
        enough, and it keeps an ingest O(document) instead of O(corpus)."""
        if not documents:
            return
        if self.fts_gen() == 2:
            self._ensure_kw2_table()
            with self._transaction():
                self._replace_fts2_docs(documents)
                self._conn.execute("INSERT OR IGNORE INTO index_meta(key, value) VALUES ('fts_gen','2')")
                cols = {r[1] for r in self._conn.execute("PRAGMA table_info(chunk_fts)").fetchall()}
                if self._V1_RETIRED_MARK not in cols:
                    self._create_v1_marker()
            self._note_gen2()
            return
        self._ensure_kw_table()
        migrating = self._meta_get("fts_migrating") is not None
        if migrating:
            self._ensure_kw2_table()
        doc_ids = [d["doc_id"] for d in documents]
        with self._transaction():
            if migrating:
                self._replace_fts2_docs(documents)
            for i in range(0, len(doc_ids), 500):
                batch = doc_ids[i:i + 500]
                self._conn.execute(
                    f"DELETE FROM chunk_fts WHERE doc_id IN ({','.join('?' for _ in batch)})",
                    batch)
            self._insert_fts_rows(documents)

    def _insert_fts_rows(self, documents) -> None:
        """INSERT each prepared document's chunks, keyed by the vault chunk id (one namespace with
        vectors, mentions and citations). Caller holds the lock and an open transaction."""
        from ..vault.documents import prepared_chunk_entries
        for d in documents:
            for c in prepared_chunk_entries(d):
                self._conn.execute(
                    "INSERT INTO chunk_fts (chunk_id, doc_id, source, page, heading_path, text) "
                    "VALUES (?,?,?,?,?,?)",
                    (c["chunk_id"], d["doc_id"], d.get("source"), c.get("page"),
                     c.get("heading_path"), c["text"]))

    def keyword_search(self, query: str, k: int, extra_terms=None) -> List[Dict[str, Any]]:
        """Rank chunks by BM25 lexical relevance to `query`. Tokens are OR-ed (each wrapped as an
        FTS5 phrase so punctuation can't leak into MATCH syntax) so a doc matches on ANY rare
        token — the recall lever for exact-term queries. Returns [] when nothing matches or the
        index is empty. `rank` (BM25) ascending = best first."""
        tokens = re.findall(r"\w+", query.lower())
        if not tokens:
            return []
        # Stopwords carry no evidence of relevance, but in an OR query every chunk containing
        # "the" or "what" is a match, and BM25 still ranks them (audit: "keyword (FTS5,
        # stopword-filtered)"). Dropped unless the query is NOTHING but stopwords — then the
        # original tokens stand, so a search never silently becomes empty.
        #
        # ⚠️ OPT-IN (CG_FTS_STOPWORDS=on), MEASURED: with this branch's model2vec embedder it made
        # things WORSE — paraphrase hybrid@1 0.607 -> 0.571 and the tokens-to-answer median 134 ->
        # 151 (past its ceiling). With a weak dense arm, the stopword hits were doing useful work.
        # Re-measure with the ONNX embedders (cg2/embed-parse) before turning it on by default.
        if (os.getenv("CG_FTS_STOPWORDS") or "off").strip().lower() in ("on", "1", "true"):
            content = [t for t in tokens if t not in _FTS_STOP]
            if content:
                tokens = content
        match = " OR ".join(f'"{t}"' for t in tokens)
        for term in extra_terms or ():        # cg71 query handling: sibling spellings / aliases
            toks = re.findall(r"\w+", str(term).lower())
            if toks:
                match += ' OR "' + " ".join(toks) + '"'
        if self.fts_gen() == 2:
            return self._keyword_search2(match, k)
        try:
            rows = self._keyword_search1(match, k)
        except sqlite3.OperationalError:
            if self.fts_gen() != 2:
                raise
            rows = None
        # The flip (one transaction) can commit between reading gen 1 and the MATCH: chunk_fts is
        # then gone or the empty marker. Re-check AFTER the read and answer from v2 (review M2) -
        # one off-lock meta read, and only while a memory is still on v1.
        if rows is None or self.fts_gen() == 2:
            return self._keyword_search2(match, k)
        return rows

    def _keyword_search1(self, match: str, k: int) -> List[Dict[str, Any]]:
        # READ-ONLY on purpose: this also serves cross-profile search over OTHER memories' logs,
        # which must never be written. So an absent table is an empty result and an older row
        # shape is read as it is (metadata NULL) — reshaping happens only on the write path.
        # The shape is read through `query` (the per-thread read connection), not under the lock.
        cols = {r["name"] for r in self.query("SELECT name FROM pragma_table_info('chunk_fts')")}
        if not cols or self._V1_RETIRED_MARK in cols:
            return []
        meta = "page, heading_path" if "heading_path" in cols else \
            "NULL AS page, NULL AS heading_path"
        return self.query(
            f"SELECT chunk_id, doc_id, source, {meta}, text FROM chunk_fts "
            "WHERE chunk_fts MATCH ? ORDER BY rank LIMIT ?", (match, k))

    def fts_phrase_rows(self, phrase: str, limit: int) -> List[Dict[str, Any]]:
        """{doc_id, text} rows whose BODY matches the FTS phrase - flip-safe (see keyword_search):
        a read that raced the v1 -> v2 flip is answered again from v2, never as zero rows."""
        tbl, mq = self.fts_match(phrase)
        sql = "SELECT doc_id, text FROM {t} WHERE {t} MATCH ? LIMIT ?"
        try:
            rows = self.query(sql.format(t=tbl), (mq, limit))
        except sqlite3.OperationalError:
            if tbl == "chunk_fts2" or self.fts_gen() != 2:
                raise
            rows = None
        if tbl == "chunk_fts" and (rows is None or self.fts_gen() == 2):
            tbl, mq = self.fts_match(phrase)
            rows = self.query(sql.format(t=tbl), (mq, limit))
        return rows

    def _keyword_search2(self, match: str, k: int) -> List[Dict[str, Any]]:
        """BM25 over the body AND the header: bm25(chunk_fts2, ..., text_weight, ctx_weight). The
        header column is weighted below the body (CG_CTX_FTS_W, default 0.5; 0 = body only, so the
        header cannot out-rank the words the chunk actually says)."""
        try:
            w = float(os.getenv("CG_CTX_FTS_W", "0.5"))
        except ValueError:
            w = 0.5
        if not (os.getenv("CG_CTX_FTS", "on").strip().lower() not in ("0", "off", "false", "no")):
            w = 0.0
        try:
            return self.query(
                "SELECT chunk_id, doc_id, source, page, heading_path, text, ctx FROM chunk_fts2 "
                "WHERE chunk_fts2 MATCH ? ORDER BY bm25(chunk_fts2, 0, 0, 0, 0, 0, 1.0, ?) LIMIT ?",
                (match, w, k))
        except sqlite3.OperationalError as e:
            if "no such table" in str(e):     # a v2 memory with no keyword rows written yet
                return []
            raise

    # ---- the mention projection (v16) -----------------------------------------

    def _applied_changes(self, proposal_ids) -> Dict[str, Any]:
        """`{proposal_id: the change that actually LANDED}` for accepted proposals — the
        resolution's `applied_change` (post-edit, G5-F6), else the proposal row's own change for
        a log written before that field existed. Read from the log, because what a reviewer
        approved is recorded nowhere else."""
        ids = [p for p in proposal_ids if p]
        out: Dict[str, Any] = {}
        for i in range(0, len(ids), 500):
            batch = ids[i:i + 500]
            marks = ",".join("?" for _ in batch)
            for r in self.query(
                    "SELECT payload FROM event_log WHERE kind='proposal_resolved' "
                    f"AND json_extract(payload, '$.proposal_id') IN ({marks}) ORDER BY event_id",
                    tuple(batch)):
                p = json.loads(r["payload"])
                if p.get("status") == "accepted" and p.get("applied_change"):
                    out[p["proposal_id"]] = p["applied_change"]
        for pid in ids:
            if pid not in out:
                row = self.proposal(pid)
                if row is not None:
                    out[pid] = row.get("change")
        return out

    def _replace_mentions(self, doc_ids, rows, source: str = "evidence") -> None:
        """Swap in `rows` for `doc_ids` (None = every document) in ONE transaction, touching only
        rows of `source` — 'evidence' rows belong to this store, 'link' rows to the graph store
        that projects documents, and neither may clobber the other's."""
        with self._transaction():
            if doc_ids is None:
                self._conn.execute("DELETE FROM mention WHERE source=?", (source,))
            else:
                for i in range(0, len(doc_ids), 500):
                    batch = list(doc_ids[i:i + 500])
                    self._conn.execute(
                        f"DELETE FROM mention WHERE source=? AND doc_id IN "
                        f"({','.join('?' for _ in batch)})", [source] + batch)
            self._conn.executemany(
                "INSERT OR IGNORE INTO mention (chunk_id, entity_id, doc_id, char_start, char_end, "
                "source) VALUES (?,?,?,?,?,?)", rows)

    # ---- lifecycle -----------------------------------------------------------

    def reset(self, *, destroy_log: bool = False):
        """Wipe ALL tables INCLUDING the event log (the source of truth). TEST USE ONLY.
        Requires destroy_log=True to prevent accidental destruction of the source of truth."""
        if not destroy_log:
            raise RuntimeError(
                "reset() destroys the event log (source of truth). "
                "Pass destroy_log=True to confirm, or use rebuild_from_log() instead.")
        with self._transaction():
            for table in ("event_log", "entity", "entity_identifier", "relationship", "document",
                          "document_version", "document_chunk", "proposal", "assertion_evidence",
                          "mention", "property_quarantine"):
                self._conn.execute(f"DELETE FROM {table}")
            # Reset AUTOINCREMENT counters so event_id restarts at 1 (RESTART IDENTITY parity).
            self._conn.execute(
                "DELETE FROM sqlite_sequence WHERE name IN "
                "('event_log', 'entity', 'entity_identifier', 'relationship', 'document')")
            self._conn.execute("UPDATE projection_state SET last_projected_event_id = 0, "
                               "last_materialized_event_id = 0 WHERE id = 1")
        # Drop the rebuildable keyword-index projection too, so a reset store starts lexically
        # empty (the next projection recreates it). Outside the tx — DROP is its own statement.
        with self._lock:
            self._conn.execute("DROP TABLE IF EXISTS chunk_fts")
            self._conn.execute("DROP TABLE IF EXISTS chunk_fts2")
            self._conn.execute("DROP TABLE IF EXISTS chunk_ctx")
            self._conn.execute("DROP TABLE IF EXISTS index_meta")
            self._fts_gen_known = None
            from ..tabular.project import reset as _reset_tables
            _reset_tables(self._conn)
            from ..tabular.records import reset as _reset_records
            _reset_records(self._conn)
            from ..observations.store import reset as _reset_obs
            _reset_obs(self._conn)

    @contextmanager
    def write_lock(self, timeout: Optional[float] = None):
        """Serialize the write path intra-process. Cross-process serialization is handled by
        BEGIN IMMEDIATE + busy_timeout inside the write methods, so there is no advisory lock."""
        bgp.yield_to_foreground()
        bgp.stand_aside_for_tool(self._lock._is_owned())
        fg = not bgp.is_background()
        if fg:
            bgp.entering()
        try:
            acquired = self._lock.acquire(timeout=timeout if timeout is not None else -1)
        finally:
            if fg:
                bgp.leaving()
        if not acquired:
            raise WriteLockTimeout("engine busy: could not acquire write lock in time")
        try:
            yield
        finally:
            self._lock.release()

    @contextmanager
    def busy_limit(self, ms: int):
        """cg76: for the block, this store's write connection waits at most `ms` for ANOTHER
        PROCESS's write transaction (the desktop engine sets the default to 60 s so a person's
        accept outlasts a worker's projection — right for a click that cannot be retried, wrong for
        one the app retries calmly, which should answer "busy" in seconds). The caller holds
        `write_lock()`, so no other thread uses the connection meanwhile."""
        old = None
        try:
            old = self._conn.execute("PRAGMA busy_timeout").fetchone()[0]
            self._conn.execute(f"PRAGMA busy_timeout={max(100, int(ms))}")
        except sqlite3.Error:  # pragma: no cover
            old = None
        try:
            yield
        finally:
            if old is not None:
                try:
                    self._conn.execute(f"PRAGMA busy_timeout={int(old)}")
                except sqlite3.Error:  # pragma: no cover
                    pass

    # ---- the journal (cg157) ------------------------------------------------------------------

    def wal_bytes(self) -> int:
        try:
            return os.path.getsize(f"{self.db_path}-wal")
        except (OSError, TypeError):
            return 0

    def _on_file(self) -> bool:
        p = str(self.db_path or "")
        return bool(p) and p != ":memory:" and not p.startswith("file::memory")

    def checkpoint(self, mode: str = "PASSIVE", wait_ms: Optional[int] = None,
                   blocking: bool = True) -> Dict[str, Any]:
        """Run `PRAGMA wal_checkpoint(mode)` on the write connection, outside any transaction.
        `wait_ms` bounds how long it waits for other connections (a RESTART/TRUNCATE waits for the
        readers in the journal). `blocking=False` gives up at once if another thread of this
        process holds the store. Returns {mode, busy, log_frames, checkpointed, wal_bytes_before,
        wal_bytes_after, seconds} or {mode, skipped: reason}. Never raises on contention."""
        import time as _time
        mode = mode.upper()
        if mode not in ("PASSIVE", "FULL", "RESTART", "TRUNCATE"):
            raise ValueError(f"unknown checkpoint mode {mode!r}")
        if not self._on_file():
            return {"mode": mode, "skipped": "not a file"}
        if not self._lock.acquire(blocking=blocking):
            return {"mode": mode, "skipped": "store busy"}
        try:
            if self._conn.in_transaction:
                return {"mode": mode, "skipped": "inside a transaction"}
            before = self.wal_bytes()
            t0 = _time.monotonic()
            old = None
            try:
                if wait_ms is not None:
                    old = self._conn.execute("PRAGMA busy_timeout").fetchone()[0]
                    self._conn.execute(f"PRAGMA busy_timeout={max(0, int(wait_ms))}")
                row = self._conn.execute(f"PRAGMA wal_checkpoint({mode})").fetchone()
            except sqlite3.OperationalError as exc:
                if not _is_lock_error(exc):
                    raise
                row = (1, -1, -1)
            finally:
                if old is not None:
                    try:
                        self._conn.execute(f"PRAGMA busy_timeout={int(old)}")
                    except sqlite3.Error:  # pragma: no cover
                        pass
            out = {"mode": mode, "busy": bool(row[0]), "log_frames": int(row[1]),
                   "checkpointed": int(row[2]), "wal_bytes_before": before,
                   "wal_bytes_after": self.wal_bytes(),
                   "seconds": round(_time.monotonic() - t0, 3)}
            self._ckpt_last = out
            return out
        finally:
            self._lock.release()

    def maybe_checkpoint(self, now: Optional[float] = None) -> Optional[Dict[str, Any]]:
        """The timed checkpoint (see `journal_size_limit_bytes`' comment): a TRUNCATE once the
        journal is past `CG_WAL_TRUNCATE_MB`, else a PASSIVE one at most every
        `CG_WAL_CHECKPOINT_S`; None when it is not time yet. Cheap to call after every commit."""
        import time as _time
        if not self._on_file():
            return None
        now = _time.monotonic() if now is None else now
        every = _env_num("CG_WAL_CHECKPOINT_S", 30.0)
        if now - self._ckpt_at < every:
            return None
        if self._conn.in_transaction:
            return None
        self._ckpt_at = now
        try:
            if self.wal_bytes() > _env_num("CG_WAL_TRUNCATE_MB", 256) * 1024 * 1024:
                out = self.checkpoint("TRUNCATE", int(_env_num("CG_WAL_TRUNCATE_WAIT_MS", 3000)),
                                      blocking=False)
                if out.get("busy"):
                    _log.info("journal %.0f MB: readers kept it busy, trying again later",
                              out.get("wal_bytes_before", 0) / 1048576)
                return out
            return self.checkpoint("PASSIVE", 0, blocking=False)
        except Exception:  # noqa: BLE001 — housekeeping never fails a write
            _log.debug("timed checkpoint failed", exc_info=True)
            return None

    def close_readers(self):
        """cg48 fix round (M4): close this store's read connections and its signature connection
        NOW, and open no more (reads go back to the shared connection, which stays open for the
        callers still holding it). For a store being dropped while in-flight calls may still use
        it (`server._reset_backend`): left to the garbage collector, each orphan kept one
        connection per thread that had read until a cyclic collection ran."""
        try:                         # e2 round 5: the name book's builder stops with the store
            from ..namebook import stop as _nb_stop
            _nb_stop(self, join=False)
        except Exception:  # noqa: BLE001
            pass
        self._readers_closed = True
        from ..tabular.service import close_idle
        close_idle(self, for_good=True)
        with self._sig_lock:
            for h in list(self._all_read_conns):
                h.retire()           # one in use closes when its read ends (never under it)
            try:
                if self._sig_conn is not None:
                    self._sig_conn.close()
            except sqlite3.Error:
                pass
            self._readers = threading.local()
            self._sig_conn = None
            self._rsig_memo = None

    def close(self):
        with self._lock:
            self._conn.close()
        self.close_readers()


def _drops_decoded_events(fn):
    """cg29: a method that rewrites or removes logged events in place invalidates the decoded
    `read_events` cache (an append-only change is picked up incrementally on its own)."""
    import functools

    @functools.wraps(fn)
    def wrapper(self, *args, **kwargs):
        try:
            return fn(self, *args, **kwargs)
        finally:
            self._bump_rewrite()
    return wrapper


for _name in ("redact_document", "retract_entity", "retract_relationship", "purge_events",
              "_inject_raw_event", "reset", "init_schema"):
    setattr(SqliteLogStore, _name, _drops_decoded_events(getattr(SqliteLogStore, _name)))
del _name
