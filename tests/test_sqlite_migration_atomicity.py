"""Guards for the three SqliteLogStore defects fixed in this pass.

- G3-I4 / DECISION D2: a crash between a migration's DDL and its version stamp used to leave the
  columns on disk with the version unrecorded, and the next open re-ran the ALTER (with the
  `IF NOT EXISTS` clause stripped) and raised `duplicate column name` on EVERY startup, forever.
- G3-I4, second half: `migrate()` gated on MAX(version), so a GAP in the ladder read as current.
- G2-F8: `index_chunks` rebuilt the keyword index with DELETE + reinsert, and a contentful FTS5
  table keeps the deleted row's term strings in `chunk_fts_data` until some later merge.
- DECISION D4, first half: SQLite's `database is locked` escaped as a raw
  `sqlite3.OperationalError`, bypassing the busy -> 429/503 mapping `WriteLockTimeout` reaches.

Every test below records, in its own docstring, the mutation that was applied to CONFIRM it fails
without the fix (STANDING RULE 2).
"""
import sqlite3

import pytest

import canongraph.backends.sqlite_log_store as mod
from canongraph.backends.sqlite_log_store import SqliteLogStore
from canongraph.backends.log_base import _MIGRATIONS, SCHEMA_VERSION, WriteLockTimeout


# ── helpers ───────────────────────────────────────────────────────────────────────────

def _columns(conn_or_store, table):
    conn = getattr(conn_or_store, "_conn", conn_or_store)
    return [r[1] for r in conn.execute(f"PRAGMA table_info({table})").fetchall()]


def _applied(path):
    conn = sqlite3.connect(path)
    try:
        return sorted(r[0] for r in conn.execute("SELECT version FROM schema_version"))
    finally:
        conn.close()


def _build_half_migrated_db(path, skip_stamp_for):
    """Reproduce EXACTLY the on-disk state the pre-fix code left behind when the process died
    between a migration's DDL and its version stamp: every migration's DDL applied (with
    `IF NOT EXISTS` stripped, as the old `_sqlite_ddl` did), but `skip_stamp_for`'s version row
    never written. This is the old algorithm verbatim, with the crash inserted."""
    conn = sqlite3.connect(path, isolation_level=None)
    try:
        conn.execute("CREATE TABLE IF NOT EXISTS schema_version ("
                     "version INTEGER PRIMARY KEY, applied_at TEXT NOT NULL "
                     "DEFAULT (datetime('now')))")
        for version, ddl in _MIGRATIONS:
            ddl = SqliteLogStore._sqlite_ddl(ddl).replace(
                "ADD COLUMN IF NOT EXISTS", "ADD COLUMN")   # the old, lossy translation
            conn.executescript(ddl)                          # ... which AUTOCOMMITS here
            if version == skip_stamp_for:
                continue                                     # <- process dies right here
            conn.execute("INSERT OR IGNORE INTO schema_version (version) VALUES (?)", (version,))
    finally:
        conn.close()


class _PoisonedConn:
    """Thin proxy over the store's sqlite3 connection that raises on one specific statement.
    sqlite3.Connection is a C type with no __dict__, so its `execute` cannot be monkeypatched
    directly — the store's `_conn` attribute is swapped for this instead."""

    def __init__(self, conn, poison_substring, exc):
        self._conn, self._poison, self._exc = conn, poison_substring, exc
        self.fired = 0

    def execute(self, sql, *args):
        if self._poison in sql:
            self.fired += 1
            raise self._exc
        return self._conn.execute(sql, *args)

    def __getattr__(self, name):
        return getattr(self._conn, name)


# ── D2: recovery from the half-migrated state ─────────────────────────────────────────

def test_half_migrated_store_opens_and_repairs_instead_of_duplicate_column(tmp_path):
    """A store crashed between v13's DDL and v13's version stamp must OPEN and REPAIR.

    Pre-fix this raised `sqlite3.OperationalError: duplicate column name: page` on every single
    startup, permanently — the store was unopenable and no recovery path existed.

    DELIBERATE BREAK (confirmed FAILING, then restored):
        in `_sqlite_ddl`, re-add the stripping replacement
            ("ADD COLUMN IF NOT EXISTS", "ADD COLUMN"),
        as the first entry of `replacements`.
        -> FAILED with `sqlite3.OperationalError: duplicate column name: page`.
    """
    path = str(tmp_path / "log.sqlite")
    _build_half_migrated_db(path, skip_stamp_for=13)

    # Precondition: this really is the bricked state — v13's columns exist, v13's row does not.
    assert 13 not in _applied(path)
    probe = sqlite3.connect(path)
    assert "page" in _columns(probe, "document_chunk")
    assert "heading_path" in _columns(probe, "document_chunk")
    probe.close()

    store = SqliteLogStore(path)
    try:
        store.init_schema()          # pre-fix: OperationalError: duplicate column name: page

        assert _applied(path) == [v for v, _ in _MIGRATIONS]
        assert store.schema_version() == SCHEMA_VERSION
        assert store.schema_is_current() is True
        # The recovering re-run must not have duplicated the columns it skipped.
        cols = _columns(store, "document_chunk")
        assert cols.count("page") == 1
        assert cols.count("heading_path") == 1
        # And the repaired store is usable, not merely open.
        store.append_events([{"kind": "document", "source": "memo",
                              "payload": {"doc_id": "d1", "text": "hello",
                                          "source": "memo", "links": []}}])
        assert [e["payload"]["doc_id"] for e in store.read_events()] == ["d1"]
    finally:
        store.close()


def test_migration_ddl_and_version_stamp_commit_or_roll_back_together(tmp_path, monkeypatch):
    """DDL + version stamp are ONE transaction: kill the stamp and the columns must not land.

    This is the defect at its source. The pre-fix code ran the DDL through `executescript`, which
    COMMITs, and stamped the version in a separate statement, so the two could not fail together.

    DELIBERATE BREAK (confirmed FAILING, then restored): in `migrate()`, replace the
        `with self._transaction():` block body with the old two-transaction form
            self._conn.executescript(self._sqlite_ddl(ddl))
            self._conn.execute("INSERT OR IGNORE INTO schema_version (version) VALUES (?)", ...)
        (no enclosing transaction).
        -> FAILED: `assert 'page' not in [...]` — the v13 columns were committed by executescript
           and survived the crash, i.e. the store was left in the bricked state.
    """
    path = str(tmp_path / "log.sqlite")
    short_ladder = [(v, d) for v, d in _MIGRATIONS if v <= 12]

    store = SqliteLogStore(path)
    try:
        # 1. Migrate a store up to v12 only, so v13 is the next pending migration. Rebind the
        #    module-global name rather than mutating the list — it is shared with log_base.
        monkeypatch.setattr(mod, "_MIGRATIONS", short_ladder)
        store.init_schema()
        monkeypatch.undo()
        assert "page" not in _columns(store, "document_chunk")

        # 2. Now make v13's VERSION STAMP fail — i.e. the process dies after the DDL ran.
        real = store._conn
        boom = RuntimeError("crash between DDL and version stamp")
        store._conn = _PoisonedConn(real, "INSERT OR IGNORE INTO schema_version", boom)
        with pytest.raises(RuntimeError, match="crash between DDL"):
            store.migrate()
        assert store._conn.fired == 1
        store._conn = real

        # 3. The DDL must have rolled back WITH the stamp: no half-applied v13.
        assert "page" not in _columns(store, "document_chunk")
        assert "heading_path" not in _columns(store, "document_chunk")
        assert 13 not in _applied(path)
        assert store.schema_version() == 12

        # 4. And the next open simply completes the ladder.
        store.migrate()
        assert store.schema_version() == SCHEMA_VERSION
        assert _applied(path) == [v for v, _ in _MIGRATIONS]
    finally:
        store.close()


def test_gap_in_the_version_ladder_is_reported_as_drift_not_as_current(tmp_path):
    """v14's row present, v13's absent => NOT current, and the gap gets re-applied.

    `MAX(version)` reported this database as 14/current while `document_chunk.page` was missing,
    so the ladder skipped v13 forever and `_REQUIRED_TABLES` (tables only) could not catch it.

    DELIBERATE BREAK (confirmed FAILING, then restored): in `schema_version()`, replace the
        contiguous-prefix computation with the old
            `return max(applied) if applied else 0`.
        -> FAILED: `assert 14 == 12` — the gapped database reported itself current.
    """
    path = str(tmp_path / "log.sqlite")
    store = SqliteLogStore(path)
    try:
        store.init_schema()
        assert store.schema_version() == SCHEMA_VERSION

        # Punch a hole in the middle of the ladder, leaving v14's row in place.
        store._conn.execute("DELETE FROM schema_version WHERE version = 13")
        assert 14 in _applied(path) and 13 not in _applied(path)

        assert store.schema_version() == 12          # not 14
        assert store.schema_is_current() is False

        store.init_schema()                          # re-applies exactly the missing rung
        assert _applied(path) == [v for v, _ in _MIGRATIONS]
        assert store.schema_version() == SCHEMA_VERSION
        assert store.schema_is_current() is True
    finally:
        store.close()


def test_database_written_by_a_newer_build_is_still_detected_as_drift(tmp_path):
    """Do not widen the fix: a version ABOVE the ladder must still fail the schema check.

    The contiguous-prefix rule would otherwise report SCHEMA_VERSION for a database a newer build
    has already migrated past, turning "code is behind the database" into "everything is fine".

    DELIBERATE BREAK (confirmed FAILING, then restored): in `schema_version()`, delete the
        `ahead = [v for v in applied if v > SCHEMA_VERSION]` / `if ahead: return max(ahead)` pair.
        -> FAILED: `assert 14 == 15` — the newer database reported itself as merely current.
    """
    path = str(tmp_path / "log.sqlite")
    store = SqliteLogStore(path)
    try:
        store.init_schema()
        store._conn.execute("INSERT INTO schema_version (version) VALUES (?)",
                            (SCHEMA_VERSION + 1,))
        assert store.schema_version() == SCHEMA_VERSION + 1
        assert store.schema_is_current() is False
    finally:
        store.close()


def test_migration_statements_are_split_without_breaking_on_literals_or_comments():
    """The statement splitter that replaced executescript must not mangle SQL.

    Two claims. First, the REAL ladder splits into exactly its real statements today. Second — and
    this is the part a future migration depends on — a ';' inside a string literal or a '--'
    comment must NOT split a statement, and a comment-only tail must not be handed to execute()
    as if it were SQL.

    HONEST LIMIT: the ladder as it stands contains no ';' inside a literal or a comment, so the
    per-migration counts alone would pass with a naive `script.split(";")` (verified). The
    synthetic script below is what actually pins the behavior.

    DELIBERATE BREAK (confirmed FAILING, then restored): in `_split_sql_statements`, replace the
        `sqlite3.complete_statement(buf)` accumulation with
            `statements = [s.strip() for s in script.split(";") if s.strip()]`.
        -> FAILED: the literal's ';' split the INSERT in half —
           `At index 0 diff: "INSERT INTO t (a) VALUES ('semi" != "INSERT INTO t (a) VALUES
           ('semi;colon');"` — yielding 3 fragments instead of 2, none of the first two
           executable SQL.
    """
    counts = {}
    for version, ddl in _MIGRATIONS:
        stmts = mod._split_sql_statements(SqliteLogStore._sqlite_ddl(ddl))
        assert stmts, f"migration v{version} produced no statements"
        counts[version] = len(stmts)
    assert counts[1] == 5          # the five base tables
    assert counts[13] == 2         # the two ALTERs the recovery test depends on
    assert counts[14] == 5         # 2 CREATE TABLE + 3 CREATE INDEX, comment and apostrophe intact

    tricky = ("INSERT INTO t (a) VALUES ('semi;colon');\n"
              "-- a trailing; comment\n"
              "CREATE INDEX IF NOT EXISTS i ON t (a);\n"
              "-- dangling comment;\n")
    assert mod._split_sql_statements(tricky) == [
        "INSERT INTO t (a) VALUES ('semi;colon');",
        "-- a trailing; comment\nCREATE INDEX IF NOT EXISTS i ON t (a);",
    ]


# ── D4 (first half): `database is locked` reaches callers as WriteLockTimeout ──────────

def _hold_write_lock(path):
    """A SEPARATE connection (stand-in for a second process) sitting inside BEGIN IMMEDIATE."""
    other = sqlite3.connect(path, isolation_level=None)
    other.execute("PRAGMA journal_mode=WAL")
    other.execute("BEGIN IMMEDIATE")
    other.execute("CREATE TABLE IF NOT EXISTS _hold (x INT)")
    return other


def test_locked_database_raises_write_lock_timeout_not_operational_error(tmp_path):
    """Another writer holding the database must surface as WriteLockTimeout, not OperationalError.

    WriteLockTimeout is the only exception the server maps to busy -> 429/503; the raw
    `sqlite3.OperationalError: database is locked` reached the caller as a hard tool error.

    DELIBERATE BREAK (confirmed FAILING, then restored): in `_transaction()`, change
        `with self._lock, self._busy_as_timeout():` back to `with self._lock:`.
        -> FAILED at `self._conn.execute("BEGIN IMMEDIATE")` with
           `E sqlite3.OperationalError: database is locked` — i.e. the raw error escaped to the
           caller instead of the WriteLockTimeout the busy -> 429/503 mapping keys on.
    """
    path = str(tmp_path / "log.sqlite")
    store = SqliteLogStore(path)
    other = None
    try:
        store.init_schema()
        store._conn.execute("PRAGMA busy_timeout=50")   # keep the test fast; 5000ms in production
        other = _hold_write_lock(path)

        with pytest.raises(WriteLockTimeout) as exc:
            with store._transaction():
                pass
        assert "engine busy" in str(exc.value)
        # The original SQLite error is preserved as the cause, not swallowed.
        assert isinstance(exc.value.__cause__, sqlite3.OperationalError)
        assert "database is locked" in str(exc.value.__cause__)

        # A real public write path maps the same way.
        with pytest.raises(WriteLockTimeout):
            store.index_chunks([{"doc_id": "d1", "source": "s", "chunks": ["hello world"]}])
    finally:
        if other is not None:
            other.execute("ROLLBACK")
            other.close()
        store.close()


def test_non_lock_operational_errors_are_not_remapped(tmp_path):
    """Do not widen the fix: only SQLITE_BUSY/SQLITE_LOCKED become WriteLockTimeout.

    DELIBERATE BREAK (confirmed FAILING, then restored): in `_busy_as_timeout`, drop the
        `if _is_lock_error(exc):` guard and remap every `sqlite3.OperationalError`.
        -> FAILED with `E canongraph.backends.log_base.WriteLockTimeout: engine busy: no such
           table: no_such_table` — a schema error reported to the caller as transient busyness,
           which the server would then retry-and-503 instead of surfacing.
    """
    path = str(tmp_path / "log.sqlite")
    store = SqliteLogStore(path)
    try:
        store.init_schema()
        with pytest.raises(sqlite3.OperationalError) as exc:
            store.query("SELECT * FROM no_such_table")
        assert "no such table" in str(exc.value)
        assert not isinstance(exc.value, WriteLockTimeout)

        with pytest.raises(sqlite3.OperationalError):
            with store._transaction():
                store._conn.execute("SELECT * FROM no_such_table_either")
    finally:
        store.close()


# ── G2-F8: FTS5 term residue ──────────────────────────────────────────────────────────

def _fts_index_bytes(store):
    """The raw FTS5 index segments — where the TERM strings live. `chunk_fts2_content` holds the
    row text and is emptied by DELETE; `chunk_fts2_data` is the index (the cg71 index; a pre-cg71 memory's
    chunk_fts retires with the flip, and its table is DROPPED, not emptied), and is what F-8 is about."""
    blob = b""
    for (block,) in store._conn.execute("SELECT block FROM chunk_fts2_data"):
        blob += bytes(block or b"")
    return blob


def test_reindexing_purges_deleted_terms_from_the_fts_index_blobs(tmp_path):
    """A rare TOKEN from a removed chunk must be gone from `chunk_fts_data` after reindexing.

    Scanning for a multi-word PHRASE (what tests/test_redaction.py does) cannot detect this by
    construction: FTS5 stores individual, stemmed, prefix-compressed TERMS, so the phrase is never
    present as contiguous bytes whether the fix is there or not. This scans for ONE rare token.

    DELIBERATE BREAK (confirmed FAILING, then restored): in `index_chunks`, delete the line
        self._conn.execute("INSERT INTO chunk_fts2(chunk_fts2) VALUES('rebuild')")
        -> FAILED: `E AssertionError: deleted term still readable in the FTS5 index segments` /
           `assert b'zqxwvutsrq' not in b'\\x01\\x00...'` — the removed document's token was
           still sitting in `chunk_fts_data` after the DELETE + reinsert, which is the residue
           F-8 describes and which a phrase scan cannot see.
    """
    path = str(tmp_path / "log.sqlite")
    store = SqliteLogStore(path)
    try:
        store.init_schema()
        secret_token = b"zqxwvutsrq"          # single token: what FTS5 actually stores
        keeper_token = b"antidisestablish"    # a control token that must SURVIVE

        store.index_chunks([
            {"doc_id": "d_secret", "source": "s",
             "chunks": [f"confidential {secret_token.decode()} material"]},
            {"doc_id": "d_public", "source": "s",
             "chunks": [f"ordinary {keeper_token.decode()} notes"]},
        ])
        # Sanity: the scan looks at real index data and can see both tokens while both are indexed.
        indexed = _fts_index_bytes(store)
        assert secret_token in indexed
        assert keeper_token in indexed

        # Redaction path: reindex with the secret document's chunks removed.
        store.index_chunks([
            {"doc_id": "d_public", "source": "s",
             "chunks": [f"ordinary {keeper_token.decode()} notes"]},
        ])

        after = _fts_index_bytes(store)
        assert secret_token not in after, "deleted term still readable in the FTS5 index segments"
        assert keeper_token in after, "the surviving document's term was destroyed by the rebuild"

        # The index is still a working index after the rebuild, not just an empty one.
        hits = store.keyword_search(keeper_token.decode(), 5)
        from canongraph.vault.ids import fallback_chunk_id
        assert [h["chunk_id"] for h in hits] == [
            fallback_chunk_id("d_public", 0, f"ordinary {keeper_token.decode()} notes")]
        assert store.keyword_search(secret_token.decode(), 5) == []
    finally:
        store.close()
