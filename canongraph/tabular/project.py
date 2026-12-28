"""`table_extracted` -> SQLite, in the memory's log DB. A pure fold of the event.

Three things per document version:
  * one `xt_<name>` table per extracted table — a `_row` column (the 1-based body row) plus one
    column per source column, declared with the inferred type;
  * CELL PROVENANCE — for every non-empty cell: which document/version, sheet or page, source row
    + column, the value as written (`raw`) and the character span of the cell in the document
    text. Since cg33 it is stored COMPACTLY (see below);
  * `table_catalog` rows — what exists, for listing, for the question mapper, and for the graph.

COMPACT PROVENANCE (cg33). It used to be one `cell_provenance` row per cell, repeating the table
name, column name, document id, version id and sheet in every row, twice indexed: 8.7 million rows
and 3.2 GB in one real memory (19 large workbooks), against a 250 MB event log — every write, WAL
checkpoint and backup paid for it. A cell's citation is almost entirely a function of its TABLE:
  * `table_prov`  (one row per table) — document, version, sheet, page; the source row of every
    body row (`src_rows`) and the source column of every column (`src_cols`), so a cell's address
    (Sheet!C17) is `src_cols[j]` + `src_rows[i]`; and the rows / columns that hold no cell at all;
  * `table_cellx` (one row per body row that NEEDS one) — the cells whose value as written differs
    from the stored typed value read back as text (`raw`, e.g. "$1,200" for 1200 or "3500" for a
    REAL 3500.0), and the cells that appear in the document text (`spans`). Everything else is
    derived: a cell exists iff its row and column hold cells and it has a value or a raw text, and
    its raw text is `str(typed value)`.
The answers are IDENTICAL (`provenance`, `source_rows`, `source_cols`, `text_spans` —
tests/test_cg33_compact_provenance.py compares them against the per-cell table on real and
fictional workbooks). A memory still holding the old `cell_provenance` table is read through it
table by table until `compact()` (run once by the worker, then VACUUM) converts it.

REPLAY-DETERMINISTIC. A full replay drops every `xt_*` table and clears the two bookkeeping tables
(`reset`), then re-applies each `table_extracted` event in log order. An event replaces EVERYTHING
its document had before (`_drop_doc`) — so the state after replay is a function of the log alone,
and a later version that no longer has a table removes it.

PURGED WITH THE DOCUMENT. Redaction deletes the `table_extracted` events of the document from the
log (`sqlite_log_store.redact_document`) and forces a full replay, which is what drops the tables.

Created lazily (CREATE TABLE IF NOT EXISTS) rather than by a numbered log migration: the two
bookkeeping tables are projections like any other, and a lazy create means no migration number for
parallel branches to collide on.
"""
from __future__ import annotations

import json
import sqlite3
from typing import Any, Dict, Iterable, List, Optional

CATALOG_DDL = (
    "CREATE TABLE IF NOT EXISTS table_catalog ("
    " sql_name TEXT PRIMARY KEY, table_id TEXT NOT NULL, doc_id TEXT NOT NULL,"
    " document_version_id TEXT, source TEXT, title TEXT, sheet TEXT, page INTEGER,"
    " header_row INTEGER, columns TEXT NOT NULL, row_count INTEGER NOT NULL,"
    " truncated INTEGER NOT NULL DEFAULT 0)")
PROVENANCE_DDL = (
    "CREATE TABLE IF NOT EXISTS cell_provenance ("
    " sql_name TEXT NOT NULL, row_idx INTEGER NOT NULL, col_name TEXT NOT NULL,"
    " doc_id TEXT NOT NULL, document_version_id TEXT, sheet TEXT, page INTEGER,"
    " src_row INTEGER, src_col TEXT, char_start INTEGER, char_end INTEGER, raw TEXT,"
    " PRIMARY KEY (sql_name, row_idx, col_name))")
PROVENANCE_IDX = "CREATE INDEX IF NOT EXISTS cell_provenance_doc ON cell_provenance (doc_id)"
# cg33: the compact form (module docstring). Lists are JSON; `table_cellx` keys are column INDEXES.
TABLE_PROV_DDL = (
    "CREATE TABLE IF NOT EXISTS table_prov ("
    " sql_name TEXT PRIMARY KEY, doc_id TEXT NOT NULL, document_version_id TEXT, sheet TEXT,"
    " page INTEGER, src_rows TEXT, src_cols TEXT, nocell_rows TEXT, nocell_cols TEXT)")
TABLE_CELLX_DDL = (
    "CREATE TABLE IF NOT EXISTS table_cellx ("
    " sql_name TEXT NOT NULL, row_idx INTEGER NOT NULL, raw TEXT, spans TEXT,"
    " PRIMARY KEY (sql_name, row_idx)) WITHOUT ROWID")
# CG 3.0: a workbook's sheets (name, hidden or not, what was read, what failed) — the inventory the
# workbook reader rides on the same event, so "this file has 60 tabs, 2 hidden, 1 unreadable" is
# answerable without the file.
SHEETS_DDL = (
    "CREATE TABLE IF NOT EXISTS table_sheets ("
    " doc_id TEXT NOT NULL, idx INTEGER NOT NULL, name TEXT, info TEXT NOT NULL,"
    " PRIMARY KEY (doc_id, idx))")
# The row-kind column every xt_* table carries (CG 3.0): NULL for a data row, 'total' for a totals
# or subtotal row, 'section' for a section label. Last, so `SELECT *` readers that slice the leading
# columns (tabular/mapper.py) are unaffected; a sum over a table should filter `"_kind" IS NULL`.
KIND_COLUMN = "_kind"

_SQL_TYPE = {"INTEGER": "INTEGER", "REAL": "REAL", "DATE": "TEXT", "TEXT": "TEXT"}


def ensure_schema(conn) -> None:
    conn.execute(CATALOG_DDL)
    conn.execute(TABLE_PROV_DDL)
    conn.execute(TABLE_CELLX_DDL)
    conn.execute(SHEETS_DDL)
    cols = {r[1] for r in conn.execute("PRAGMA table_info(table_catalog)")}
    if "extra" not in cols:
        # a projection column added in place (the catalog is rebuilt from the log on replay; an
        # older memory's rows simply have no extras until then)
        conn.execute("ALTER TABLE table_catalog ADD COLUMN extra TEXT")


def _xt_tables(conn) -> List[str]:
    return [r[0] for r in conn.execute(
        "SELECT name FROM sqlite_master WHERE type='table' AND name LIKE 'xt\\_%' ESCAPE '\\'")]


def reset(conn) -> None:
    """Drop every projected table. Called at the start of a full replay (and by a test reset)."""
    ensure_schema(conn)
    for name in _xt_tables(conn):
        conn.execute(f'DROP TABLE IF EXISTS "{name}"')
    # a full replay re-derives every table in the compact form: the per-cell table is obsolete
    conn.execute("DROP TABLE IF EXISTS cell_provenance")
    conn.execute("DELETE FROM table_prov")
    conn.execute("DELETE FROM table_cellx")
    conn.execute("DELETE FROM table_catalog")
    conn.execute("DELETE FROM table_sheets")


VALUE_TERMS = "table_value_terms"     # the words of each table's text columns (service._vt_save)


def _drop_words(conn, names) -> None:
    """The copies of a dropped table's text kept for finding it: its rows in the search index and
    the words of its columns. A permanently removed spreadsheet used to leave both behind."""
    if not names:
        return
    from . import rowindex
    rowindex.forget_tables(conn, names)
    if conn.execute("SELECT 1 FROM sqlite_master WHERE name = ?", (VALUE_TERMS,)).fetchone():
        conn.executemany(f"DELETE FROM {VALUE_TERMS} WHERE sql_name = ?", [(n,) for n in names])


def _drop_doc(conn, doc_id: str) -> None:
    names = [r[0] for r in conn.execute("SELECT sql_name FROM table_catalog WHERE doc_id = ?",
                                        (doc_id,)).fetchall()]
    names += [r[0] for r in conn.execute("SELECT sql_name FROM table_prov WHERE doc_id = ?",
                                         (doc_id,)).fetchall() if r[0] not in names]
    for name in names:
        conn.execute(f'DROP TABLE IF EXISTS "{name}"')
        conn.execute("DELETE FROM table_cellx WHERE sql_name = ?", (name,))
    _drop_words(conn, names)
    conn.execute("DELETE FROM table_prov WHERE doc_id = ?", (doc_id,))
    if _legacy(conn):
        conn.execute("DELETE FROM cell_provenance WHERE doc_id = ?", (doc_id,))
    conn.execute("DELETE FROM table_catalog WHERE doc_id = ?", (doc_id,))
    conn.execute("DELETE FROM table_sheets WHERE doc_id = ?", (doc_id,))


_EXTRA_KEYS = ("range", "caption", "header_rows", "text_span", "hidden", "derived")


def apply(conn, payload: Dict[str, Any]) -> None:
    """Materialize one `table_extracted` event (names were validated at append)."""
    from .model import validate_payload
    validate_payload(payload)
    ensure_schema(conn)
    doc_id = payload["doc_id"]
    dvid = payload.get("document_version_id")
    _drop_doc(conn, doc_id)
    for t in payload.get("tables") or []:
        name = t["sql_name"]
        # A same-named table from ANOTHER document (a hash collision on the 6-hex suffix, or a
        # hand-crafted log) is replaced too — last write wins, exactly like every other projection.
        if _legacy(conn):
            conn.execute("DELETE FROM cell_provenance WHERE sql_name = ?", (name,))
        conn.execute("DELETE FROM table_prov WHERE sql_name = ?", (name,))
        conn.execute("DELETE FROM table_cellx WHERE sql_name = ?", (name,))
        conn.execute("DELETE FROM table_catalog WHERE sql_name = ?", (name,))
        conn.execute(f'DROP TABLE IF EXISTS "{name}"')
        cols = t["columns"]
        ddl = ", ".join(f'"{c["name"]}" {_SQL_TYPE[c["type"]]}' for c in cols)
        conn.execute(f'CREATE TABLE "{name}" ("_row" INTEGER PRIMARY KEY, {ddl}, '
                     f'"{KIND_COLUMN}" TEXT)')
        ph = ", ".join("?" for _ in range(len(cols) + 2))
        kinds = t.get("row_kinds") or []
        conn.executemany(f'INSERT INTO "{name}" VALUES ({ph})',
                         [[i + 1, *row, kinds[i] if i < len(kinds) else None]
                          for i, row in enumerate(t["rows"])])
        _write_prov(conn, name, doc_id, dvid, t)
        extra = {k: t[k] for k in _EXTRA_KEYS if t.get(k) is not None}
        if kinds:
            extra["totals"] = sum(1 for k in kinds if k == "total")
            extra["sections"] = sum(1 for k in kinds if k == "section")
        conn.execute("INSERT OR REPLACE INTO table_catalog (sql_name, table_id, doc_id, "
                     "document_version_id, source, title, sheet, page, header_row, columns, "
                     "row_count, truncated, extra) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)",
                     (name, t["table_id"], doc_id, dvid, payload.get("source"), t.get("title"),
                      t.get("sheet"), t.get("page"), t.get("header_row"),
                      json.dumps(cols, sort_keys=True), len(t["rows"]),
                      1 if t.get("truncated") else 0,
                      json.dumps(extra, sort_keys=True) if extra else None))
    for k, sh in enumerate(payload.get("sheets") or []):
        if isinstance(sh, dict):
            conn.execute("INSERT OR REPLACE INTO table_sheets VALUES (?,?,?,?)",
                         (doc_id, k, str(sh.get("name") or ""), json.dumps(sh, sort_keys=True)))


# ── reads ───────────────────────────────────────────────────────────────────────────────────

def catalog(conn, doc_id: Optional[str] = None, sql_name: Optional[str] = None) -> List[Dict[str, Any]]:
    ensure_schema(conn)
    return catalog_rows(conn, doc_id, sql_name)


def catalog_rows(conn, doc_id: Optional[str] = None, sql_name: Optional[str] = None) -> List[Dict[str, Any]]:
    """`catalog` on a connection whose schema is known to exist (a read-only one). `sql_name`:
    only that table's row (its primary key), without reading and decoding the rest."""
    q = ("SELECT sql_name, table_id, doc_id, document_version_id, source, title, sheet, page, "
         "header_row, columns, row_count, truncated, extra FROM table_catalog")
    args: tuple = ()
    if sql_name is not None:
        q += " WHERE sql_name = ?"
        args = (sql_name,)
    elif doc_id is not None:
        q += " WHERE doc_id = ?"
        args = (doc_id,)
    out = []
    for r in conn.execute(q + " ORDER BY doc_id, sql_name", args).fetchall():
        d = dict(zip(("sql_name", "table_id", "doc_id", "document_version_id", "source", "title",
                      "sheet", "page", "header_row", "columns", "row_count", "truncated", "extra"),
                     r))
        d["columns"] = json.loads(d["columns"])
        d["truncated"] = bool(d["truncated"])
        extra = json.loads(d.pop("extra") or "{}")
        for k in ("range", "caption", "header_rows", "text_span", "derived"):
            if k in extra:
                d[k] = extra[k]
        d["hidden"] = bool(extra.get("hidden"))
        d["totals"] = int(extra.get("totals") or 0)
        d["sections"] = int(extra.get("sections") or 0)
        out.append(d)
    return out


def sheets(conn, doc_id: str) -> List[Dict[str, Any]]:
    """A workbook's sheet inventory (CG 3.0), in workbook order; [] for other documents."""
    ensure_schema(conn)
    return [json.loads(r[0]) for r in conn.execute(
        "SELECT info FROM table_sheets WHERE doc_id = ? ORDER BY idx", (doc_id,)).fetchall()]


# ── cg33: compact cell provenance ────────────────────────────────────────────────────────────

def _legacy(conn) -> bool:
    """Does this memory still hold the per-cell `cell_provenance` table (pre-cg33)?"""
    return conn.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND "
                        "name='cell_provenance'").fetchone() is not None


def _as_text(v: Any) -> Optional[str]:
    return None if v is None else str(v)


def _dumps(x: Any) -> str:
    return json.dumps(x, separators=(",", ":"), ensure_ascii=False)


def _write_prov(conn, name: str, doc_id: str, dvid: Optional[str], t: Dict[str, Any]) -> None:
    """The compact provenance of one just-materialized table — exactly the cells, raws and spans
    the per-cell table held (see the module docstring)."""
    cols = t["columns"]
    width = len(cols)
    src_rows = list(t.get("src_rows") or [])
    src_cols = list(t.get("src_cols") or [])
    spans = t.get("spans") or []
    raws = t.get("raw") or []
    derived = set(t.get("derived") or [])
    # the typed values AS STORED (column affinity applied): raw text is derived from these
    back = {r[0]: r[1:1 + width] for r in conn.execute(f'SELECT * FROM "{name}"')}
    row_has: List[bool] = []
    col_has = [False] * width
    cellx = []
    for i, row in enumerate(t["rows"]):
        sp = (spans[i] if i < len(spans) else None) or []
        rw = raws[i] if i < len(raws) else None
        if rw is None:                      # sparse: raw == typed (CG 3.0)
            rw = row
        stored = back.get(i + 1) or (None,) * width
        has = False
        rx: Dict[str, Any] = {}
        sx: Dict[str, Any] = {}
        for j in range(width):
            if j in derived:                # computed by the reader: no source cell
                continue
            raw = rw[j] if j < len(rw) else row[j]
            if raw is None and row[j] is None:
                continue
            has = True
            col_has[j] = True
            raw_s = _as_text(raw)
            if raw_s != _as_text(stored[j]):
                rx[str(j)] = raw_s
            s_ = sp[j] if j < len(sp) and sp[j] else None
            if s_:
                sx[str(j)] = [s_[0], s_[1]]
        row_has.append(has)
        if rx or sx:
            cellx.append((name, i + 1, _dumps(rx) if rx else None, _dumps(sx) if sx else None))
    nocell_rows = [i + 1 for i, h in enumerate(row_has) if not h]
    nocell_cols = [j for j in range(width) if not col_has[j]]
    conn.execute("INSERT OR REPLACE INTO table_prov VALUES (?,?,?,?,?,?,?,?,?)",
                 (name, doc_id, dvid, t.get("sheet"), t.get("page"), _dumps(src_rows),
                  _dumps(src_cols), _dumps(nocell_rows), _dumps(nocell_cols)))
    if cellx:
        conn.executemany("INSERT OR REPLACE INTO table_cellx VALUES (?,?,?,?)", cellx)


class _Meta:
    __slots__ = ("doc_id", "dvid", "sheet", "page", "src_rows", "src_cols", "nocell_rows",
                 "nocell_cols", "names")

    def __init__(self, r, names: List[str]):
        self.doc_id, self.dvid, self.sheet, self.page = r[0], r[1], r[2], r[3]
        self.src_rows = json.loads(r[4] or "[]")
        self.src_cols = json.loads(r[5] or "[]")
        self.nocell_rows = set(json.loads(r[6] or "[]"))
        self.nocell_cols = set(json.loads(r[7] or "[]"))
        self.names = names

    def src_row(self, row_idx: int):
        i = row_idx - 1
        return self.src_rows[i] if 0 <= i < len(self.src_rows) else None

    def src_col(self, j: int):
        return self.src_cols[j] if j < len(self.src_cols) else None


_META_CACHE: Dict[Any, Any] = {}


def _sig(conn):
    c = getattr(conn, "connection", conn)        # a cursor's connection
    return (conn.execute("PRAGMA data_version").fetchone()[0], c.total_changes)


def _meta(conn, sql_name: str) -> Optional[_Meta]:
    """The table's compact provenance header, or None (not compacted / no such table). Cached per
    connection until this or another connection writes the database."""
    owner = getattr(conn, "connection", conn)
    key = (id(owner), sql_name)
    sig = _sig(conn)
    hit = _META_CACHE.get(key)
    # the entry holds its connection: an id reused by a NEWER connection is never a hit
    if hit is not None and hit[0] is owner and hit[1] == sig:
        return hit[2]
    try:
        r = conn.execute("SELECT doc_id, document_version_id, sheet, page, src_rows, src_cols, "
                         "nocell_rows, nocell_cols FROM table_prov WHERE sql_name = ?",
                         (sql_name,)).fetchone()
    except sqlite3.OperationalError as e:      # a pre-cg33 memory not yet written to
        if "no such table" not in str(e):
            raise
        r = None
    m = None
    if r is not None:
        c = conn.execute("SELECT columns FROM table_catalog WHERE sql_name = ?",
                         (sql_name,)).fetchone()
        names = [x["name"] for x in json.loads(c[0])] if c else \
            [x[1] for x in conn.execute(f'PRAGMA table_info("{sql_name}")')][1:-1]
        m = _Meta(r, names)
    if len(_META_CACHE) > 512:
        _META_CACHE.clear()
    _META_CACHE[key] = (owner, sig, m)
    return m


def _cellx(conn, sql_name: str, rows: Optional[List[int]] = None) -> Dict[int, tuple]:
    if rows is None:
        it = conn.execute("SELECT row_idx, raw, spans FROM table_cellx WHERE sql_name = ?",
                          (sql_name,))
    else:
        it = conn.execute(f"SELECT row_idx, raw, spans FROM table_cellx WHERE sql_name = ? AND "
                          f"row_idx IN ({','.join('?' * len(rows))})", (sql_name, *rows))
    return {int(ri): (json.loads(r) if r else {}, json.loads(sp) if sp else {})
            for ri, r, sp in it.fetchall()}


def _cells(conn, sql_name: str, m: _Meta, rows: Optional[List[int]] = None,
           col_idx: Optional[List[int]] = None):
    """Yield `(row_idx, j, raw, span)` for every cell (in row order, then column NAME order —
    the per-cell table's ORDER BY row_idx, col_name), optionally limited to rows / columns."""
    width = len(m.names)
    js = [j for j in (range(width) if col_idx is None else col_idx) if j not in m.nocell_cols]
    js.sort(key=lambda j: m.names[j])
    if not js:
        return
    if rows is None:
        q = conn.execute(f'SELECT * FROM "{sql_name}" ORDER BY "_row"')
    else:
        rows = [r for r in rows if r not in m.nocell_rows]
        if not rows:
            return
        q = conn.execute(f'SELECT * FROM "{sql_name}" WHERE "_row" IN '
                         f'({",".join("?" * len(rows))}) ORDER BY "_row"', rows)
    data = q.fetchall()
    xs = _cellx(conn, sql_name, None if rows is None else [int(r[0]) for r in data])
    for rec in data:
        ri = int(rec[0])
        if ri in m.nocell_rows:
            continue
        rx, sx = xs.get(ri, ({}, {}))
        for j in js:
            v = rec[1 + j]
            k = str(j)
            raw = rx[k] if k in rx else _as_text(v)
            if raw is None and v is None:
                continue
            sp = sx.get(k)
            yield ri, j, raw, sp


def provenance(conn, sql_name: str, row_idxs: Iterable[int],
               col_names: Optional[Iterable[str]] = None, limit: int = 200) -> List[Dict[str, Any]]:
    """Cell citations for the given rows (and columns) of one table."""
    rows = sorted({int(r) for r in row_idxs})
    if not rows:
        return []
    cols = list(dict.fromkeys(col_names)) if col_names else None
    m = _meta(conn, sql_name)
    if m is None:
        return _legacy_provenance(conn, sql_name, rows, cols, limit) if _legacy(conn) else []
    col_idx = None
    if cols:
        pos = {n: j for j, n in enumerate(m.names)}
        col_idx = [pos[c] for c in cols if c in pos]
        if not col_idx:
            return []
    out: List[Dict[str, Any]] = []
    for k in range(0, len(rows), 500):
        for ri, j, raw, sp in _cells(conn, sql_name, m, rows[k:k + 500], col_idx):
            out.append({"table": sql_name, "row": ri, "column": m.names[j], "doc_id": m.doc_id,
                        "document_version_id": m.dvid, "sheet": m.sheet, "page": m.page,
                        "src_row": m.src_row(ri), "src_col": m.src_col(j),
                        "char_start": sp[0] if sp else None, "char_end": sp[1] if sp else None,
                        "raw": raw})
            if len(out) >= limit:
                return out
    return out


def source_rows(conn, sql_name: str) -> Dict[int, int]:
    """`{row_idx: source row}` for every body row that holds a cell (and has a source row)."""
    m = _meta(conn, sql_name)
    if m is None:
        if not _legacy(conn):
            return {}
        return {int(a): int(b) for a, b in conn.execute(
            "SELECT row_idx, MIN(src_row) FROM cell_provenance WHERE sql_name = ? AND src_row IS "
            "NOT NULL GROUP BY row_idx", (sql_name,)).fetchall()}
    width = len(m.names)
    if len(m.nocell_cols) >= width:
        return {}
    n = conn.execute(f'SELECT MAX("_row") FROM "{sql_name}"').fetchone()[0] or 0
    out = {}
    for ri in range(1, int(n) + 1):
        if ri in m.nocell_rows:
            continue
        sr = m.src_row(ri)
        if sr is not None:
            out[ri] = int(sr)
    return out


def source_cols(conn, sql_name: str) -> Dict[str, Any]:
    """`{column name: source column}` for every column that holds a cell."""
    m = _meta(conn, sql_name)
    if m is None:
        if not _legacy(conn):
            return {}
        return {a: b for a, b in conn.execute(
            "SELECT col_name, MIN(src_col) FROM cell_provenance WHERE sql_name = ? "
            "GROUP BY col_name", (sql_name,)).fetchall()}
    return {m.names[j]: m.src_col(j) for j in range(len(m.names)) if j not in m.nocell_cols}


def text_spans(conn, sql_name: str) -> Dict[tuple, tuple]:
    """`{(row_idx, column name): (char_start, char_end)}` for every cell in the document text."""
    m = _meta(conn, sql_name)
    if m is None:
        if not _legacy(conn):
            return {}
        out = {}
        for ri, cn, a, b in conn.execute(
                "SELECT row_idx, col_name, char_start, char_end FROM cell_provenance "
                "WHERE sql_name = ?", (sql_name,)):
            if a is not None and b is not None:
                out[(int(ri), cn)] = (int(a), int(b))
        return out
    out = {}
    for ri, (_rx, sx) in _cellx(conn, sql_name).items():
        if ri in m.nocell_rows:
            continue
        for k, sp in sx.items():
            j = int(k)
            if j in m.nocell_cols or not sp or sp[0] is None or sp[1] is None:
                continue
            out[(ri, m.names[j])] = (int(sp[0]), int(sp[1]))
    return out


def _legacy_provenance(conn, sql_name, rows, cols, limit) -> List[Dict[str, Any]]:
    out: List[Dict[str, Any]] = []
    for k in range(0, len(rows), 500):
        chunk = rows[k:k + 500]
        q = (f"SELECT sql_name, row_idx, col_name, doc_id, document_version_id, sheet, page, "
             f"src_row, src_col, char_start, char_end, raw FROM cell_provenance "
             f"WHERE sql_name = ? AND row_idx IN ({','.join('?' * len(chunk))})")
        args: list = [sql_name, *chunk]
        if cols:
            q += f" AND col_name IN ({','.join('?' * len(cols))})"
            args += cols
        for r in conn.execute(q + " ORDER BY row_idx, col_name", args).fetchall():
            out.append(dict(zip(("table", "row", "column", "doc_id", "document_version_id",
                                 "sheet", "page", "src_row", "src_col", "char_start",
                                 "char_end", "raw"), r)))
            if len(out) >= limit:
                return out
    return out


# ── cg33: converting a memory's per-cell table to the compact form ──────────────────────────

def legacy_tables(conn) -> List[str]:
    """The tables whose provenance is still only in the per-cell table."""
    if not _legacy(conn):
        return []
    done = {r[0] for r in conn.execute("SELECT sql_name FROM table_prov")}
    return [r[0] for r in conn.execute("SELECT sql_name FROM table_catalog ORDER BY sql_name")
            if r[0] not in done]


def convert_legacy_table(conn, sql_name: str) -> bool:
    """Write `sql_name`'s compact provenance from its per-cell rows (in the caller's
    transaction). Exact by construction and CHECKED: if the compact form would not reproduce the
    per-cell rows (cell set, raw text, spans, source row/column), nothing is written and False is
    returned — the table keeps being read through the per-cell rows."""
    ensure_schema(conn)
    c = conn.execute("SELECT columns, doc_id, document_version_id, sheet, page FROM "
                     "table_catalog WHERE sql_name = ?", (sql_name,)).fetchone()
    if c is None:
        return False
    names = [x["name"] for x in json.loads(c[0])]
    pos = {n: j for j, n in enumerate(names)}
    width = len(names)
    back = {r[0]: r[1:1 + width] for r in conn.execute(f'SELECT * FROM "{sql_name}"')}
    cells = conn.execute(
        "SELECT row_idx, col_name, doc_id, document_version_id, sheet, page, src_row, src_col, "
        "char_start, char_end, raw FROM cell_provenance WHERE sql_name = ?",
        (sql_name,)).fetchall()
    head = None
    src_row: Dict[int, Any] = {}
    src_col: Dict[int, Any] = {}
    have = set()
    rx: Dict[int, Dict[str, Any]] = {}
    sx: Dict[int, Dict[str, Any]] = {}
    for ri, cn, d, dv, sh, pg, sr, sc, a, b, raw in cells:
        j = pos.get(cn)
        ri = int(ri)
        if j is None or ri not in back:
            return False
        h = (d, dv, sh, pg)
        if head is None:
            head = h
        elif h != head:
            return False
        if src_row.setdefault(ri, sr) != sr or src_col.setdefault(j, sc) != sc:
            return False
        have.add((ri, j))
        if raw != _as_text(back[ri][j]):
            rx.setdefault(ri, {})[str(j)] = raw
        if a is not None or b is not None:
            sx.setdefault(ri, {})[str(j)] = [a, b]
    if head is None:
        head = (c[1], c[2], c[3], c[4])
    n_rows = max(back) if back else 0
    rows_with = {ri for ri, _ in have}
    cols_with = {j for _, j in have}
    nocell_rows = [ri for ri in range(1, n_rows + 1) if ri not in rows_with]
    nocell_cols = [j for j in range(width) if j not in cols_with]
    # the derivation rule must name exactly the cells that exist
    for ri, vals in back.items():
        if ri not in rows_with:
            continue
        for j in cols_with:
            raw = (rx.get(ri) or {}).get(str(j), _as_text(vals[j]))
            exists = not (raw is None and vals[j] is None)
            if exists != ((ri, j) in have):
                return False
    src_rows = [src_row.get(ri) for ri in range(1, n_rows + 1)]
    src_cols = [src_col.get(j) for j in range(width)]
    conn.execute("INSERT OR REPLACE INTO table_prov VALUES (?,?,?,?,?,?,?,?,?)",
                 (sql_name, head[0], head[1], head[2], head[3], _dumps(src_rows),
                  _dumps(src_cols), _dumps(nocell_rows), _dumps(nocell_cols)))
    conn.execute("DELETE FROM table_cellx WHERE sql_name = ?", (sql_name,))
    rows = sorted(set(rx) | set(sx))
    if rows:
        conn.executemany("INSERT INTO table_cellx VALUES (?,?,?,?)",
                         [(sql_name, ri, _dumps(rx[ri]) if ri in rx else None,
                           _dumps(sx[ri]) if ri in sx else None) for ri in rows])
    return True


def drop_legacy(conn) -> bool:
    """Drop the per-cell table once every table reads from the compact form."""
    if not _legacy(conn) or legacy_tables(conn):
        return False
    conn.execute("DROP TABLE IF EXISTS cell_provenance")
    return True


def dump_cells(conn, sql_name: Optional[str] = None) -> List[tuple]:
    """Every cell's provenance as the per-cell table's rows `(sql_name, row_idx, col_name, doc_id,
    document_version_id, sheet, page, src_row, src_col, char_start, char_end, raw)`, ordered by
    `(sql_name, row_idx, col_name)` — whichever form each table is stored in. For tests, audits
    and the equivalence check of the compaction."""
    has_prov = conn.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND "
                            "name='table_prov'").fetchone() is not None
    names = [sql_name] if sql_name else sorted(
        ({r[0] for r in conn.execute("SELECT sql_name FROM table_prov")} if has_prov else set())
        | ({r[0] for r in conn.execute("SELECT DISTINCT sql_name FROM cell_provenance")}
           if _legacy(conn) else set()))
    out: List[tuple] = []
    for name in names:
        m = _meta(conn, name)
        if m is None:
            if _legacy(conn):
                out += [tuple(r) for r in conn.execute(
                    "SELECT sql_name, row_idx, col_name, doc_id, document_version_id, sheet, page,"
                    " src_row, src_col, char_start, char_end, raw FROM cell_provenance WHERE "
                    "sql_name = ? ORDER BY row_idx, col_name", (name,))]
            continue
        for ri, j, raw, sp in _cells(conn, name, m):
            out.append((name, ri, m.names[j], m.doc_id, m.dvid, m.sheet, m.page, m.src_row(ri),
                        m.src_col(j), sp[0] if sp else None, sp[1] if sp else None, raw))
    return out
