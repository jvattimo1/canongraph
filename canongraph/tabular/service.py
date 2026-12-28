"""Store-level table operations — what server.py's thin hooks call.

Kept out of server.py on purpose (it is 11k lines, and other tracks edit it in parallel): the
server only decides WHEN (ingest, a REST route, a search) and hands over its store.
"""
from __future__ import annotations

import logging
import os
import sqlite3
import threading
from collections import OrderedDict
from contextlib import contextmanager
from typing import Any, Dict, Iterator, List, Optional, Sequence, Tuple

from . import model, project

_log = logging.getLogger("canongraph.tabular")


def supports_tables(store) -> bool:
    """Only the embedded SQLite log store projects tables."""
    return isinstance(getattr(store, "_conn", None), sqlite3.Connection)


def has_tables(store, doc_id: str) -> bool:
    if not supports_tables(store):
        return False
    with store._lock:
        project.ensure_schema(store._conn)
        return bool(store._conn.execute(
            "SELECT 1 FROM table_catalog WHERE doc_id = ? LIMIT 1", (doc_id,)).fetchone())


def table_event(store, doc_id: str, document_version_id: Optional[str], source: Optional[str],
                raw_tables: Optional[Sequence[Dict[str, Any]]]) -> Optional[Dict[str, Any]]:
    """The `table_extracted` event to append WITH this document version, or None.

    Appended when the new version HAS tables, and also — with an empty list — when it has none but
    an earlier version did, so a re-ingest that dropped a sheet also drops its SQL table."""
    if raw_tables is None or not supports_tables(store):
        return None
    payload = model.build_payload(doc_id, document_version_id, source, raw_tables)
    if not payload["tables"] and not payload.get("sheets") and not has_tables(store, doc_id):
        return None
    return {"kind": model.EVENT_KIND, "payload": payload}


# A connection learns the layout of every table in the file at its first statement: in a project with
# 8,000 tables that is most of the cost of reading one of them. So a few are kept for the next read.
# SQLite sees by itself when the layout moved. One that ended in an error is closed, never kept.
MAX_IDLE_CONNS = 4


def _borrow(store, path) -> Tuple[sqlite3.Connection, Any]:
    from .sql import _connect_ro
    try:
        ino = os.stat(path).st_ino
    except OSError:
        ino = None
    while True:
        try:
            conn, was = store.__dict__.setdefault("_tab_idle", []).pop()
        except IndexError:
            return _connect_ro(path), ino
        if was == ino:
            return conn, ino
        conn.close()                       # the file was replaced under this store


def _give_back(store, conn, ino, ok: bool) -> None:
    idle = store.__dict__.setdefault("_tab_idle", [])
    if ok and not store.__dict__.get("_tab_closed") and len(idle) < MAX_IDLE_CONNS:
        idle.append((conn, ino))
        if not store.__dict__.get("_tab_closed"):
            return
        close_idle(store)                  # the store was closed in between
        return
    conn.close()


def close_idle(store, for_good: bool = False) -> None:
    """Close the kept connections (`for_good`: the store is closing, none is kept from here on)."""
    if for_good:
        store.__dict__["_tab_closed"] = True
    idle = store.__dict__.get("_tab_idle") or []
    while True:
        try:
            idle.pop()[0].close()
        except IndexError:
            return


@contextmanager
def read_conn(store) -> Iterator[sqlite3.Connection]:
    """A read-only connection to the store's database (a separate `mode=ro` handle when the store
    lives in a file; the shared connection, under its lock, for an in-memory store)."""
    path = getattr(store, "db_path", None)
    if path and path != ":memory:" and not str(path).startswith("file:"):
        _schema_once(store)
    else:
        with store._lock:
            project.ensure_schema(store._conn)
    with plain_conn(store) as conn:
        yield conn


@contextmanager
def plain_conn(store) -> Iterator[sqlite3.Connection]:
    """The same kept connection without making the catalog tables: for a reader that writes nothing at all. A
    project with 8,000 tables costs each NEW connection the reading of all their definitions."""
    path = getattr(store, "db_path", None)
    if path and path != ":memory:" and not str(path).startswith("file:"):
        conn, ino = _borrow(store, path)
        ok = False
        try:
            yield conn
            ok = True
        finally:
            _give_back(store, conn, ino, ok)
    else:
        with store._lock:
            yield store._conn


def _schema_once(store) -> None:
    """The catalog tables exist (created once per store object, under the store lock)."""
    if store.__dict__.get("_tab_schema_ok"):
        return
    with store._lock:
        project.ensure_schema(store._conn)
    store.__dict__["_tab_schema_ok"] = True


@contextmanager
def _reader(store) -> Iterator[Optional[sqlite3.Connection]]:
    """cg156: this thread's READ connection when the store has them (the desktop engine), else
    None. The catalog used to be read on the shared connection under the store lock: a dozen
    request threads listing tables at once queued on that one lock behind each other and the
    writer, and every light route that needed the lock queued behind them."""
    sess = getattr(store, "read_session", None)
    if sess is None:
        yield None
        return
    try:
        cm = sess()
        conn = cm.__enter__()
    except Exception:  # noqa: BLE001 - no reader: the shared connection below
        yield None
        return
    try:
        yield conn
    finally:
        cm.__exit__(None, None, None)


def list_tables(store, doc_id: Optional[str] = None) -> List[Dict[str, Any]]:
    if not supports_tables(store):
        return []
    _schema_once(store)
    with _reader(store) as conn:
        if conn is not None:
            return project.catalog_rows(conn, doc_id)
    with store._lock:
        return project.catalog(store._conn, doc_id)


def preview_rows(store, sql_name: str, limit: int = 5, names=None) -> List[List[Any]]:
    """The first rows of one table (for listing / for the question mapper's value index).
    `names`: the catalog's sql names when the caller already listed them (cg156: the tables route
    re-listed the whole catalog once per table)."""
    if not supports_tables(store):
        return []
    if names is None:
        names = {t["sql_name"] for t in list_tables(store)}
    if sql_name not in names:
        return []
    sql = f'SELECT * FROM "{sql_name}" ORDER BY "_row" LIMIT ?'
    with _reader(store) as conn:
        if conn is not None:
            return [list(r) for r in conn.execute(sql, (int(limit),)).fetchall()]
    with store._lock:
        return [list(r) for r in store._conn.execute(sql, (int(limit),)).fetchall()]


def query(store, sql: str, limit: Optional[int] = None) -> Dict[str, Any]:
    """Run one SAFE read-only SELECT (tabular/sql.py). Every result row also carries `cells` — the
    sheet cell RANGES it was computed from ("COST SAVINGS!J6:J11") — and the result names the
    tables it read with their document, sheet and range (`sources`)."""
    from .sql import TableQueryError, run
    if not supports_tables(store):
        raise TableQueryError("tables need the embedded (SQLite) backend", "unsupported_backend")
    book = None
    if "same_as" in str(sql or "").lower():
        from .. import namebook
        book = namebook.book(store)
    with read_conn(store) as conn:
        from ..codemode.figures import same_as_function
        conn.create_function("same_as", 2, same_as_function(book), deterministic=True)
        res = run(sql, conn=conn, limit=limit)
        _add_ranges(conn, res)
    return res


def _values_fn(store):
    cache: Dict[tuple, List[Any]] = {}

    def values_of(sql_name: str, column: str, full: bool = False) -> List[Any]:
        key = (sql_name, column, full)
        if key not in cache:
            with store._lock:
                if full:
                    rows = store._conn.execute(
                        f'SELECT "{column}" FROM "{sql_name}" WHERE "{column}" IS NOT NULL '
                        f'LIMIT 5000').fetchall()
                else:
                    rows = store._conn.execute(
                        f'SELECT DISTINCT "{column}" FROM "{sql_name}" WHERE "{column}" IS NOT NULL '
                        f'LIMIT 500').fetchall()
            cache[key] = [r[0] for r in rows]
        return cache[key]
    return values_of


def answer_question(store, question: str, *, allow_model: bool = True) -> Optional[Dict[str, Any]]:
    """A TABLE RESULT for a numeric/aggregate question, or None.

    `{question, answer, sql, table, title, columns, rows: [{values, citations}], lineage, basis}`
    — `answer` is a deterministic sentence built from the SQLite result; `basis` says whether the
    deterministic mapper or the local model wrote the SQL (SQLite computed the numbers either way).
    Never raises: a question this cannot answer returns None."""
    from . import nlq
    from .sql import TableQueryError
    if not supports_tables(store) or not nlq.is_numeric_question(question):
        return None
    tables = list_tables(store)
    if not tables:
        return None
    with store._lock:
        for t in tables:
            t["has_kind"] = _has_kind(store._conn, t["sql_name"])
    try:
        p = nlq.plan(question, tables, _values_fn(store))
    except Exception:
        p = None
    basis = "deterministic"
    if p is None and allow_model:
        sql = nlq.model_sql(question, tables)
        if sql:
            try:
                res = query(store, sql, limit=25)
            except TableQueryError:
                return None
            return {"question": question, "answer": None, "sql": res["sql"],
                    "table": (res.get("tables") or [None])[0], "title": None,
                    "columns": res["columns"], "rows": res["rows"], "lineage": res["lineage"],
                    "basis": "model_sql"}
        return None
    if p is None:
        return None
    try:
        res = query(store, p["sql"], limit=25)
    except TableQueryError:
        return None
    return {"question": question, "answer": nlq.render(p, res), "sql": res["sql"],
            "table": p["table"], "title": p.get("title"), "columns": res["columns"],
            "rows": res["rows"], "lineage": res["lineage"], "basis": basis,
            "sources": res.get("sources") or [],
            **({"warning": res["warning"]} if res.get("warning") else {})}



# ── compact citations (agent-facing output) ──────────────────────────────────────────────────────
#
# A full citation repeats the table's SQL name, document id, version id, sheet and source
# coordinates on EVERY cell — up to 60 cells per row. For an agent reading the result that is the
# same four strings dozens of times (measured: a quarter of a search response was this). The compact
# form keeps what locates and verifies a value — the cell label, the column and the raw text (and
# the character span for a PDF cell) — states table/document ONCE in `sources`, caps the per-row
# list (the row's `cells` ranges and `cited_cells` still say what the whole row came from), and
# lists one cell per column before a second cell of any column.

COMPACT_CITATIONS_PER_ROW = 8
_COMPACT_RAW_CHARS = 60


def note_total_rows(res: Dict[str, Any]) -> Dict[str, Any]:
    """A read that returned the sheet's own total or section rows says so: summing the rows as
    they are would count those twice. (`aggregate` leaves them out.)"""
    cols = res.get("columns") or []
    if "_kind" not in cols:
        return res
    k = cols.index("_kind")
    n = sum(1 for r in res.get("rows") or []
            if isinstance(r.get("values"), list) and len(r["values"]) > k and r["values"][k])
    if n:
        res["note"] = (f"{n} total or section row(s) of the sheet are included (their \"_kind\" is "
                       f"set). To add up a column use op=\"aggregate\", which leaves them out, or "
                       f"pass include_totals=false.")
    return res


def compact_citations(res: Dict[str, Any], per_row: int = COMPACT_CITATIONS_PER_ROW
                      ) -> Dict[str, Any]:
    """A copy of a table result with its per-cell citations in the compact form (see above). The
    desktop and REST routes keep the full form; this is for tool/search output."""
    out = dict(res)
    sources = out.get("sources") or []
    index = {s.get("table"): i for i, s in enumerate(sources)}
    many = len(sources) > 1
    rows = []
    for row in out.get("rows") or []:
        cites = row.get("citations") or []
        order, seen = [], set()
        for c in cites:                      # one per column first
            if c.get("column") not in seen:
                seen.add(c.get("column"))
                order.append(c)
        order += [c for c in cites if not any(c is o for o in order)]
        slim = []
        for c in order[:max(1, int(per_row))]:
            e: Dict[str, Any] = {"cell": c.get("cell"), "column": c.get("column")}
            if c.get("src_col"):             # the sheet's own column letter, 1-3 chars
                e["src_col"] = c["src_col"]
            raw = c.get("raw")
            if raw not in (None, ""):
                raw = str(raw)
                e["raw"] = raw if len(raw) <= _COMPACT_RAW_CHARS else raw[:_COMPACT_RAW_CHARS - 1] + "…"
            if c.get("char_start") is not None:
                e["span"] = [c.get("char_start"), c.get("char_end")]
            if many and c.get("table") in index:
                e["src"] = index[c["table"]]
            elif not sources:
                e["doc_id"] = c.get("doc_id")
            slim.append(e)
        r = dict(row)
        r["citations"] = slim
        if len(cites) > len(slim):
            r["citations_more"] = len(cites) - len(slim)
        rows.append(r)
    out["rows"] = rows
    return out


# ── CG 3.0 (cg30/sheets): finding, reading and aggregating tables, for agents and the app ────
#
# The MCP `tables` tool and the REST routes are thin over these. Every result names its document,
# sheet and cell ranges; a sum never counts the sheet's own total rows unless asked to; a TRUNCATED
# table (over the cell budget) says so on every result computed from it.

import re as _re

from .project import KIND_COLUMN

_WORD = _re.compile(r"[A-Za-z0-9]+")
_STOP = frozenset("""a an and are as at be by for from how in is it of on or per the to was were
what which with show me list give tell all each every total sum our their its this that there do
does did have has many much""".split())


class TableToolError(ValueError):
    def __init__(self, message: str, code: str = "invalid_request"):
        super().__init__(message)
        self.code = code


def _stem(w: str) -> str:
    w = w.casefold()
    for suf in ("ies", "es", "s"):
        if len(w) > len(suf) + 2 and w.endswith(suf):
            return w[: -len(suf)] + ("y" if suf == "ies" else "")
    return w


def _terms(text: Any) -> List[str]:
    return [_stem(m.group(0)) for m in _WORD.finditer(str(text or ""))
            if m.group(0).casefold() not in _STOP]


def describe(t: Dict[str, Any], max_cols: int = 40) -> Dict[str, Any]:
    """A catalog row as an agent reads it: where the table is, its columns (name, label, type,
    unit), how many rows, which are totals. Very wide tables list their first and last columns."""
    cols = [{"name": c["name"], "label": c.get("label"), "type": c["type"],
             **({"unit": c["unit"]} if c.get("unit") else {})} for c in t["columns"]]
    shown = cols if len(cols) <= max_cols else cols[: max_cols - 8] + cols[-8:]
    out = {"table": t["sql_name"], "title": t.get("title"), "doc_id": t["doc_id"],
           "source": t.get("source"), "sheet": t.get("sheet"), "page": t.get("page"),
           "range": t.get("range"), "caption": t.get("caption"),
           "columns": shown, "column_count": len(cols), "row_count": t.get("row_count"),
           "total_rows": t.get("totals", 0), "section_rows": t.get("sections", 0),
           "truncated": bool(t.get("truncated")), "hidden_sheet": bool(t.get("hidden"))}
    if len(cols) > max_cols:
        out["columns_omitted"] = len(cols) - len(shown)
    return out


_TERMS_CACHE: Dict[tuple, Dict[str, float]] = {}
_TERMS_CACHE_MAX = 20000


def _table_terms(t: Dict[str, Any]) -> Dict[str, float]:
    """`_table_terms_fresh(t)`, kept. Every search asks which tables the question names, and that
    stemmed every label of every table each time: on a project with 7,400 tables it was most of
    the search. The key is everything the terms are made of (so a re-read table whose labels
    changed is seen), and the result is shared: callers only read it."""
    key = (t.get("sql_name"), t.get("document_version_id"), t.get("source"), t.get("title"),
           t.get("sheet"), t.get("caption"),
           tuple((c.get("label"), c.get("name")) for c in t["columns"][:200]))
    try:
        hit = _TERMS_CACHE.get(key)
    except TypeError:                      # a catalog value that cannot be a key: no cache for it
        return _table_terms_fresh(t)
    if hit is None:
        if len(_TERMS_CACHE) >= _TERMS_CACHE_MAX:
            _TERMS_CACHE.clear()
        hit = _TERMS_CACHE[key] = _table_terms_fresh(t)
    return hit


def _table_terms_fresh(t: Dict[str, Any]) -> Dict[str, float]:
    """Weighted terms that describe a table. A COLUMN LABEL weighs as much as the sheet name or
    caption: a column literally labelled "FY26" or "ARR" is the strongest sign a table holds the
    measure asked for; the document title weighs less (it names every table of the file)."""
    w: Dict[str, float] = {}

    def add(text, weight):
        for x in _terms(text):
            w[x] = max(w.get(x, 0.0), weight)
    add(t.get("source"), 0.5)
    add(t.get("title"), 1.0)
    add(t.get("sheet"), 2.0)
    add(t.get("caption"), 2.0)
    for c in t["columns"][:200]:
        add(c.get("label") or c["name"], 2.0)
        # a whole label that is one query word ("FY26", "Status") is an exact column hit
        lab = _terms(c.get("label") or "")
        if len(lab) == 1:
            w[lab[0]] = max(w.get(lab[0], 0.0), 3.0)
    return w


# Words a finance workbook uses for what a diligence question asks (stemmed). A table that has the
# related word but not the asked one still matches, at a discount: "headcount" finds the salaries
# tab and the employee census; "opex" finds the overheads tab.
_RELATED = {
    "headcount": ("employee", "staff", "salary", "fte", "census", "people", "payroll", "name"),
    "employee": ("staff", "salary", "census", "headcount", "people"),
    "payroll": ("salary", "employee", "census"),
    "opex": ("overhead", "expense", "cost", "operating"),
    "overhead": ("opex", "expense"),
    "arr": ("recurring", "mrr", "subscription"),
    "revenue": ("sale", "turnover", "income"),
    "saving": ("reduction", "efficiency"),
    "bu": ("business", "unit", "division", "segment", "entity"),
    "division": ("segment", "business", "unit", "entity"),
    "supplier": ("vendor", "provider"),
    "vendor": ("supplier", "provider"),
    "contractor": ("consultant", "interim", "agency", "freelancer"),
}


_CATALOG_SIG = ("SELECT COUNT(*) AS n, COALESCE(MAX(rowid), 0) AS top, COALESCE(SUM(row_count), 0) AS r, "
                "COALESCE(SUM(LENGTH(columns)), 0) AS c, "
                "COALESCE(SUM(LENGTH(COALESCE(title, '')) + LENGTH(COALESCE(sheet, '')) + "
                "LENGTH(COALESCE(source, '')) + LENGTH(COALESCE(extra, '')) + "
                "LENGTH(COALESCE(document_version_id, ''))), 0) AS t FROM table_catalog")


def _whole_catalog(store) -> List[Dict[str, Any]]:
    """`list_tables(store)` for the table finder, kept on the store while the catalog's signature
    (row count, newest row, and the summed sizes of what a row holds) is unchanged. Every search
    read and decoded the whole catalog, 7,400 rows on a large project, to rank it. The rows are
    shared: the finder only reads them (`describe` builds its own dict). Any failure reads afresh."""
    try:
        sig = tuple(store.query(_CATALOG_SIG)[0].values())
    except Exception:  # noqa: BLE001 - no catalog yet, or a store without the SQL surface
        return list_tables(store)
    kept = store.__dict__.get("_tab_whole_catalog")
    if kept is not None and kept[0] == sig:
        return kept[1]
    tabs = list_tables(store)
    store.__dict__["_tab_whole_catalog"] = (sig, tabs)
    return tabs


def find_tables(store, query: Optional[str] = None, doc_id: Optional[str] = None,
                limit: int = 20) -> List[Dict[str, Any]]:
    """The catalog (optionally one document's), ranked by how well each table's sheet, caption,
    title and column labels — and, lightly, its text values — match `query`. Without a query, in
    catalog order. Each item is `describe(t)` plus `score` and `matched`."""
    tabs = list_tables(store, doc_id) if (doc_id is not None or not query) else _whole_catalog(store)
    if not query:
        return [describe(t) for t in tabs[: max(1, limit)]]
    q = list(dict.fromkeys(_terms(query)))
    if not q:
        return [describe(t) for t in tabs[: max(1, limit)]]
    scored = []
    for t in tabs:
        tw = _table_terms(t)
        matched = [x for x in q if x in tw]
        score = sum(tw[x] for x in matched)
        # related words count once per asked term, at a discount
        for x in q:
            if x in tw:
                continue
            rel = [y for y in (_stem(z) for z in _RELATED.get(x, ())) if y in tw]
            if rel:
                score += 0.6 * max(tw[y] for y in rel)
                matched.append(f"{x}~{rel[0]}")
        # a text VALUE the question names ("Analytics" in a Product column) is weak evidence
        if len(matched) < len(q) and t.get("row_count", 0) and score > 0:
            vals = _value_terms(store, t)
            extra = [x for x in q if x not in tw and x in vals]
            matched += extra
            score += 0.5 * len(extra)
        if score <= 0:
            continue
        # prefer tables that cover more of the query, then real (visible, non-trivial) tables
        cover = len(matched) / len(q)
        score = score * (0.5 + cover) + min(1.0, (t.get("row_count") or 0) / 50.0) * 0.3
        if t.get("hidden"):
            score *= 0.9
        scored.append((score, t, matched))
    _vt_save(store)
    scored.sort(key=lambda x: (-x[0], x[1]["sql_name"]))
    out = []
    for score, t, matched in scored[: max(1, limit)]:
        d = describe(t)
        d["score"] = round(score, 3)
        d["matched"] = matched
        out.append(d)
    return out


_VALUE_CACHE: "OrderedDict[tuple, frozenset]" = OrderedDict()
_VALUE_CACHE_MAX = 8000           # tables; the oldest goes first (it used to empty itself at 2,000)
_VALUE_CACHE_LOCK = threading.Lock()


def _value_cache_get(key: tuple) -> Optional[frozenset]:
    with _VALUE_CACHE_LOCK:
        hit = _VALUE_CACHE.get(key)
        if hit is not None:
            _VALUE_CACHE.move_to_end(key)
        return hit


def _value_cache_put(key: tuple, terms: frozenset) -> None:
    with _VALUE_CACHE_LOCK:
        _VALUE_CACHE[key] = terms
        _VALUE_CACHE.move_to_end(key)
        while len(_VALUE_CACHE) > _VALUE_CACHE_MAX:
            _VALUE_CACHE.popitem(last=False)


_VT_TABLE = project.VALUE_TERMS
_VT_LOADED: set = set()                       # id(store): the saved terms were read once
_VT_PENDING: Dict[int, List[tuple]] = {}      # id(store) -> [(sql_name, version, terms)] to save


def _vt_load(store) -> None:
    """Read the saved value terms once per open project. They used to live only in this process:
    every new AI-app session read 200 values of every text column of every table again on its
    first question that matched a table (44 s on a project of 7,400 tables)."""
    sid = id(store)
    with _VALUE_CACHE_LOCK:
        if sid in _VT_LOADED:
            return
        _VT_LOADED.add(sid)
    try:
        with store._lock:
            rows = store._conn.execute(f"SELECT sql_name, version, terms FROM {_VT_TABLE}").fetchall()
            if rows and os.getenv("CG_READ_ONLY") != "1" and not store._conn.in_transaction:
                try:                  # words of tables removed before removal took them along
                    # (looked for first: a write waits for a running import, a read does not)
                    if store._conn.execute(f"SELECT 1 FROM {_VT_TABLE} WHERE sql_name NOT IN "
                                           f"(SELECT sql_name FROM table_catalog) LIMIT 1").fetchone():
                        store._conn.execute(f"DELETE FROM {_VT_TABLE} WHERE sql_name NOT IN "
                                            f"(SELECT sql_name FROM table_catalog)")
                except sqlite3.Error:
                    pass              # cannot be written now: the words are read all the same
    except sqlite3.Error:
        return
    for name, version, terms in rows:
        _value_cache_put((sid, name, version or None), frozenset(str(terms).split()) if terms else frozenset())


def _vt_save(store) -> None:
    """Save what this process worked out, in one step. Never raises: a project that cannot be
    written right now keeps the terms in memory as before. Read-only mode (CG_READ_ONLY=1) saves
    nothing: a search there leaves the project's files as they were."""
    if os.getenv("CG_READ_ONLY") == "1":
        return
    with _VALUE_CACHE_LOCK:
        todo = _VT_PENDING.pop(id(store), None)
    if not todo:
        return
    try:
        with store._lock:
            conn = store._conn
            conn.execute(f"CREATE TABLE IF NOT EXISTS {_VT_TABLE} "
                         f"(sql_name TEXT PRIMARY KEY, version TEXT, terms TEXT)")
            # only for tables still there: one removed since its words were read stays removed
            conn.executemany(f"INSERT OR REPLACE INTO {_VT_TABLE} SELECT ?,?,? WHERE EXISTS "
                             f"(SELECT 1 FROM table_catalog WHERE sql_name = ?)",
                             [(*r, r[0]) for r in todo])
            conn.commit()
    except sqlite3.Error:
        _log.debug("the tables' value terms could not be saved", exc_info=True)


def _value_terms(store, t: Dict[str, Any]) -> frozenset:
    key = (id(store), t["sql_name"], t.get("document_version_id") or None)
    _vt_load(store)
    hit = _value_cache_get(key)
    if hit is not None:
        return hit
    terms: set = set()
    texts = [c["name"] for c in t["columns"] if c["type"] == "TEXT"][:8]
    with store._lock:
        for c in texts:
            for (v,) in store._conn.execute(
                    f'SELECT DISTINCT "{c}" FROM "{t["sql_name"]}" WHERE "{c}" IS NOT NULL '
                    f'LIMIT 200').fetchall():
                terms.update(_terms(v))
    out = frozenset(terms)
    _value_cache_put(key, out)
    with _VALUE_CACHE_LOCK:
        _VT_PENDING.setdefault(id(store), []).append(
            (t["sql_name"], str(t.get("document_version_id") or ""), " ".join(sorted(out))))
    return out


def _table_by_name(store, sql_name: str) -> Optional[Dict[str, Any]]:
    """One catalog row by its sql name (the primary key), or None. cg184: `get_table` used to read
    and decode the WHOLE catalog for every lookup; on a project with 2,680 tables that is 30 ms
    a time, and a caller that totals each number column of each table (35,000 of them) spent
    twenty minutes on nothing else."""
    if not supports_tables(store):
        return None
    _schema_once(store)
    with _reader(store) as conn:
        if conn is not None:
            rows = project.catalog_rows(conn, sql_name=sql_name)
            return rows[0] if rows else None
    with store._lock:
        rows = project.catalog(store._conn, sql_name=sql_name)
    return rows[0] if rows else None


def get_table(store, table: str) -> Dict[str, Any]:
    """One catalog row by sql name (or exact title)."""
    if not isinstance(table, str) or not table.strip():
        raise TableToolError("`table` (a table name from tables(op='list')) is required")
    name = table.strip()
    t = _table_by_name(store, name)          # the usual case: one row, not the whole catalog
    if t is None:                            # a title: only then is the whole catalog read
        tabs = list_tables(store)
        t = next((x for x in tabs if x["sql_name"] == name), None) or \
            next((x for x in tabs if (x.get("title") or "").casefold() == name.casefold()), None)
    if t is None:
        raise TableToolError(f"no table named {table!r} — list them with tables(op='list')",
                             "unknown_table")
    return t


def resolve_column(t: Dict[str, Any], ref: Any) -> Dict[str, Any]:
    """A column of `t` by its SQL name or its label (case-insensitive; a unique partial label match
    is accepted). Raises TableToolError naming the columns when it cannot tell."""
    if not isinstance(ref, str) or not ref.strip():
        raise TableToolError(f"column reference must be a name or label, got {ref!r}")
    r = ref.strip()
    cols = t["columns"]
    for c in cols:
        if c["name"] == r:
            return c
    rl = " ".join(r.casefold().split())
    exact = [c for c in cols if " ".join(str(c.get("label") or "").casefold().split()) == rl]
    if len(exact) == 1:
        return exact[0]
    from .model import slug
    sl = slug(r)
    by_slug = [c for c in cols if c["name"] == sl or c["name"] == f"{sl}_"]
    if len(by_slug) == 1:
        return by_slug[0]
    part = [c for c in cols if rl in str(c.get("label") or "").casefold()]
    if len(part) == 1:
        return part[0]
    names = ", ".join(f'{c["name"]} ({c.get("label")})' for c in cols[:30])
    if len(part) > 1:
        raise TableToolError(f"column {ref!r} is ambiguous in {t['sql_name']}: "
                             f"{', '.join(c['name'] for c in part[:10])}", "ambiguous_column")
    raise TableToolError(f"no column {ref!r} in {t['sql_name']}; columns: {names}",
                         "unknown_column")


def _lit(v: Any) -> str:
    if v is None:
        return "NULL"
    if isinstance(v, bool):
        return "'TRUE'" if v else "'FALSE'"
    if isinstance(v, int):
        return str(v)
    if isinstance(v, float):
        if v != v or v in (float("inf"), float("-inf")):
            raise TableToolError("filter values must be finite numbers or text")
        return repr(v)
    return "'" + str(v).replace("'", "''") + "'"


_OPS = {"=": "=", "==": "=", "eq": "=", "!=": "!=", "<>": "!=", "ne": "!=", ">": ">", "gt": ">",
        ">=": ">=", "gte": ">=", "<": "<", "lt": "<", "<=": "<=", "lte": "<=",
        "contains": "contains", "in": "in", "starts_with": "starts_with", "is_null": "is_null",
        "not_null": "not_null", "not_in": "not_in", "same_as": "same_as"}


def _filter_items(where: Any) -> List[Tuple[Any, str, Any]]:
    items: List[Tuple[Any, str, Any]] = []
    if isinstance(where, dict):
        for k, v in where.items():
            if isinstance(v, dict) and set(v) == {"same_as"}:
                items.append((k, "same_as", v["same_as"]))
            else:
                items.append((k, "in" if isinstance(v, list) else "=", v))
    elif isinstance(where, list):
        for w in where:
            if isinstance(w, dict):
                items.append((w.get("column"), str(w.get("op") or "="), w.get("value")))
            elif isinstance(w, (list, tuple)) and len(w) in (2, 3):
                items.append((w[0], "=" if len(w) == 2 else str(w[1]), w[-1]))
            else:
                raise TableToolError(f"bad filter {w!r}")
    else:
        raise TableToolError("`where` must be an object or a list of [column, op, value]")
    return items


def same_as_forms(store, where: Any, doc_id: Optional[str] = None) -> Dict[str, List[str]]:
    """{name: every `same` form of its group in the name book} for the `same_as` filters of
    `where` (canongraph/namebook.py). A name not in the book matches only itself. `doc_id`: the
    table's document (a defined term counts only in its defining documents)."""
    out: Dict[str, List[str]] = {}
    try:
        items = _filter_items(where) if where else []
    except TableToolError:
        return out
    for _c, op, val in items:
        if str(op).strip().lower() == "same_as" and isinstance(val, str) and val not in out:
            from .. import namebook
            out[val] = namebook.same_forms(store, val, doc_id) or [val]
    return out


def _names_book(store, where: Any, group_by: Any = None):
    """The name book, when this call could undercount silently: a plain text equality filter or a
    group-by. None otherwise (and when CG_NAME_BOOK=off)."""
    from .. import namebook
    if not namebook.enabled():
        return None
    try:
        plain = [x for x in (_filter_items(where) if where else [])
                 if str(x[1]).strip().lower() in ("=", "==", "eq", "in")]
    except TableToolError:
        plain = []
    if not plain and not group_by:
        return None
    try:
        return namebook.book(store)
    except Exception:  # noqa: BLE001 - a note is an enhancement
        return None


def _q(s: str, n: int = 40) -> str:
    s = str(s)
    return '"' + (s if len(s) <= n else s[:n - 1] + "…") + '"'


def names_note(conn, t: Dict[str, Any], book, where: Any, gcols: Sequence[Dict[str, Any]] = (),
               keys: Sequence[Any] = ()) -> Optional[str]:
    """e2: ONE short line when a plain equality filter or a group-by over a name-like column would
    leave out other written forms of the same name (or candidates) present in that column. The rows
    are never changed; the line says how many and how to include them."""
    if book is None or not len(book):
        return None
    from .. import namebook as NB
    parts: List[str] = []
    try:
        items = _filter_items(where) if where else []
    except TableToolError:
        items = []
    for col_ref, op, val in items:
        if str(op).strip().lower() not in ("=", "==", "eq", "in"):
            continue
        try:
            c = resolve_column(t, col_ref)
        except TableToolError:
            continue
        if c["type"] != "TEXT":
            continue
        vals = [v for v in (val if isinstance(val, list) else [val]) if isinstance(v, str)]
        for v in vals[:3]:
            gid = book.group_of(v)
            if gid is None:
                continue
            asked = {NB.norm(x) for x in vals}
            forms = {NB.norm(f) for f in book.forms(gid) if NB.node(f) not in book.defined_in
                     or t.get("doc_id") in book.defined_in[NB.node(f)]} - asked
            cands = {NB.norm(r[2]) for r in book.candidates(gid)
                     if r[3] in NB.NOTE_CANDIDATES} - asked - forms
            if not forms and not cands:
                continue
            present: Dict[str, int] = {}
            maybe: Dict[str, int] = {}
            for cell, n in conn.execute(
                    f'SELECT "{c["name"]}", COUNT(*) FROM "{t["sql_name"]}" WHERE "{c["name"]}" '
                    f'IS NOT NULL GROUP BY "{c["name"]}" LIMIT 5000').fetchall():
                k = NB.norm(cell) if isinstance(cell, str) else None
                if k in forms:
                    present[str(cell)] = present.get(str(cell), 0) + int(n)
                elif k in cands:
                    maybe[str(cell)] = maybe.get(str(cell), 0) + int(n)
            if not present and not maybe:
                continue
            line = f"{_q(v)}"
            if present:
                rows = sum(present.values())
                shown = ", ".join(_q(x) for x in sorted(present)[:3])
                line += (f" is also written {len(present)} other way{'s' if len(present) > 1 else ''}"
                         f" in {c['name']} ({shown}; {rows} row{'s' if rows > 1 else ''}) not "
                         f"matched here; where={{{c['name']}: {{same_as: {_q(v)}}}}} includes them")
            if maybe:
                m = sum(maybe.values())
                line += ("; " if present else ": ") + \
                    f"{', '.join(_q(x) for x in sorted(maybe)[:3])} ({m} row{'s' if m > 1 else ''}) " \
                    f"MAY be the same with a legal form added or dropped; check with " \
                    f"cg.names({_q(v)})"
            parts.append(line)
    for c in gcols:
        if c["type"] != "TEXT":
            continue
        by: Dict[str, List[str]] = {}
        cand_pairs = 0
        ks = [k for k in keys if isinstance(k, str)]
        for k in ks:
            if NB.node(k) in book.defined_in and t.get("doc_id") not in book.defined_in[NB.node(k)]:
                continue                    # round 4: a defined term counts only where defined
            g = book.group_of(k)
            if g is not None:
                by.setdefault(g, []).append(k)
        dup = {g: v for g, v in by.items() if len(v) > 1}
        norms = {NB.norm(k) for k in ks}
        for g in by:
            if any(NB.norm(r[2]) in norms for r in book.candidates(g)
                   if r[3] in NB.NOTE_CANDIDATES):
                cand_pairs += 1
        if not dup and not cand_pairs:
            continue
        line = f"grouped by {c['name']}:"
        if dup:
            ex = next(iter(sorted(dup.values())))
            line += (f" {sum(len(v) for v in dup.values())} groups are {len(dup)} name"
                     f"{'s' if len(dup) > 1 else ''} written differently (e.g. "
                     f"{' = '.join(_q(x, 30) for x in ex[:3])}); filter each with same_as or join "
                     f"the names view in cg.sql")
        if cand_pairs:
            line += ("; " if dup else " ") + f"{cand_pairs} group{'s' if cand_pairs > 1 else ''} " \
                f"MAY be the same as another here with a legal form added or dropped (check with cg.names)"
        parts.append(line)
    if not parts:
        return None
    return ("names: " + " | ".join(parts))[:400]


def _where_sql(t: Dict[str, Any], where: Any, forms: Optional[Dict[str, List[str]]] = None) -> str:
    """Structured filters -> a SQL condition over validated column names and quoted literals.

    `where` is `{column: value}` (equality; a list value means IN; `{"same_as": "X"}` means every
    form of X in the name book) or `[[column, op, value], …]` / `[{column, op, value}, …]` with op
    in = != > >= < <= contains starts_with in not_in is_null not_null same_as. Text comparisons
    ignore case and surrounding spaces."""
    if not where:
        return ""
    items = _filter_items(where)
    conds = []
    for col_ref, op, val in items[:20]:
        c = resolve_column(t, col_ref)
        o = _OPS.get(op.strip().lower())
        if o is None:
            raise TableToolError(f"unknown filter op {op!r}")
        col = f'"{c["name"]}"'
        text = c["type"] in ("TEXT", "DATE")
        if o == "is_null":
            conds.append(f"{col} IS NULL")
        elif o == "not_null":
            conds.append(f"{col} IS NOT NULL")
        elif o == "same_as":
            if not isinstance(val, str) or not val.strip():
                raise TableToolError("a `same_as` filter needs a name")
            vals = (forms or {}).get(val) or [val]
            if text:
                inner = ", ".join(f"lower(trim({_lit(str(v))}))" for v in vals[:200])
                raw = ", ".join(_lit(str(v)) for v in vals[:200])
                conds.append(f"(lower(trim({col})) IN ({inner}) OR trim({col}) IN ({raw}))")
            else:
                conds.append(f"{col} IN ({', '.join(_lit(v) for v in vals[:200])})")
        elif o in ("in", "not_in"):
            vals = val if isinstance(val, list) else [val]
            if not vals:
                raise TableToolError("an `in` filter needs at least one value")
            if text:
                inner = ", ".join(f"lower(trim({_lit(str(v))}))" for v in vals[:200])
                expr = f"lower(trim({col})) IN ({inner})"
            else:
                expr = f"{col} IN ({', '.join(_lit(v) for v in vals[:200])})"
            conds.append(expr if o == "in" else f"NOT ({expr})")
        elif o == "contains":
            conds.append(f"instr(lower({col}), lower({_lit(str(val))})) > 0")
        elif o == "starts_with":
            conds.append(f"substr(lower(trim({col})), 1, {len(str(val).strip())}) = "
                         f"lower({_lit(str(val).strip())})")
        elif text and o in ("=", "!="):
            conds.append(f"lower(trim({col})) {o} lower(trim({_lit(str(val))}))")
        else:
            if not text and isinstance(val, str):
                from .model import parse_cell
                pv, kind, _u = parse_cell(val)
                if kind in ("int", "real"):
                    val = pv
            conds.append(f"{col} {o} {_lit(val)}")
    return " AND ".join(conds)


def _has_kind(conn, sql_name: str) -> bool:
    return any(r[1] == KIND_COLUMN for r in conn.execute(f'PRAGMA table_info("{sql_name}")'))


def _src_rows(conn, sql_name: str) -> Dict[int, int]:
    from .project import source_rows
    return source_rows(conn, sql_name)


MAX_RANGES = 100


def _ranges_for(sheet: Optional[str], src_by_row: Dict[int, int], rows: Sequence[int],
                letters: Sequence[str]) -> Tuple[List[str], int]:
    """Compressed cell ranges ("Sheet!J6:J11") for the given table rows x source columns."""
    srcs = sorted({src_by_row[r] for r in rows if r in src_by_row})
    runs: List[Tuple[int, int]] = []
    for x in srcs:
        if runs and x == runs[-1][1] + 1:
            runs[-1] = (runs[-1][0], x)
        else:
            runs.append((x, x))
    pre = f"{sheet}!" if sheet else ""
    out: List[str] = []
    for L in letters:
        if not L or L.isdigit():
            continue
        for a, b in runs:
            out.append(f"{pre}{L}{a}" if a == b else f"{pre}{L}{a}:{L}{b}")
    return out[:MAX_RANGES], max(0, len(out) - MAX_RANGES)


def _add_ranges(conn, res: Dict[str, Any], tables_by_name: Optional[Dict[str, Dict]] = None) -> None:
    """Give every result row `cells` (compressed sheet ranges) and the result `sources`; drop the
    bulky per-row source-row lists."""
    from .project import catalog
    cat = tables_by_name or {t["sql_name"]: t for t in catalog(conn)}
    srcs = []
    for name in res.get("tables") or []:
        t = cat.get(name)
        if t is None:
            continue
        srcs.append({"table": name, "title": t.get("title"), "doc_id": t["doc_id"],
                     "source": t.get("source"), "sheet": t.get("sheet"), "page": t.get("page"),
                     "range": t.get("range"), "truncated": bool(t.get("truncated"))})
    res["sources"] = srcs
    if any(s["truncated"] for s in srcs):
        res["warning"] = ("a table this result read was TRUNCATED at extraction (over the cell "
                          "budget, CG_TABLE_MAX_CELLS) — totals over it are incomplete")
    one = srcs[0] if len(srcs) == 1 else None
    src_map: Optional[Dict[int, int]] = None
    letters: List[str] = []
    if one is not None:
        t = cat[one["table"]]
        read = set()
        for row in res.get("rows") or []:
            for c in row.get("citations") or []:
                read.add(c.get("column"))
        from .project import source_cols
        letters_by_col = source_cols(conn, one["table"])
        letters = [letters_by_col[c] for c in sorted(read) if letters_by_col.get(c)]
    for row in res.get("rows") or []:
        rows_ = row.pop("source_rows", None)
        if one is None:
            cells = sorted({c["cell"] for c in row.get("citations") or [] if c.get("cell")})
            row["cells"] = cells[:MAX_RANGES]
            continue
        if rows_ is None:
            rows_ = sorted({int(c["row"]) for c in row.get("citations") or []})
        if src_map is None:
            src_map = _src_rows(conn, one["table"])
        cells, more = _ranges_for(one.get("sheet"), src_map, rows_, letters)
        row["cells"] = cells
        if more:
            row["cells_more"] = more
        row["source_row_count"] = len(rows_)


_AGG = {"sum": "SUM", "avg": "AVG", "average": "AVG", "mean": "AVG", "count": "COUNT",
        "min": "MIN", "max": "MAX"}


def read_rows(store, table: str, columns: Optional[Sequence[str]] = None, where: Any = None,
              order_by: Any = None, limit: Optional[int] = None, offset: int = 0,
              include_totals: bool = True, cite: bool = True) -> Dict[str, Any]:
    """Rows of one table, optionally filtered — each with its cell citations and ranges
    (`cite=False`: the values alone, much faster)."""
    from .. import bgpriority as _bgp
    _bgp.stand_aside_for_tool()          # an AI app's tool call in flight comes first
    t = get_table(store, table)
    cols = [resolve_column(t, c) for c in columns] if columns else list(t["columns"])
    lim = max(1, min(int(limit or 50), 500))
    forms = same_as_forms(store, where, t.get("doc_id"))
    book = _names_book(store, where)
    note = None
    with read_conn(store) as conn:
        conds = [x for x in [_where_sql(t, where, forms)] if x]
        note = names_note(conn, t, book, where) if book is not None else None
        if not include_totals and _has_kind(conn, t["sql_name"]):
            conds.append(f'"{KIND_COLUMN}" IS NULL')
        sel = ", ".join(['"_row"'] + [f'"{c["name"]}"' for c in cols])
        if _has_kind(conn, t["sql_name"]):
            sel += f', "{KIND_COLUMN}"'
        sql = f'SELECT {sel} FROM "{t["sql_name"]}"'
        if conds:
            sql += " WHERE " + " AND ".join(conds)
        sql += _order_sql(t, order_by, default='"_row"')
        sql += f" LIMIT {lim} OFFSET {max(0, int(offset or 0))}"
        from .sql import run
        res = run(sql, conn=conn, limit=lim, cite=cite)
        n = conn.execute(f'SELECT COUNT(*) FROM "{t["sql_name"]}"'
                         + (" WHERE " + " AND ".join(conds) if conds else "")).fetchone()[0]
        _add_ranges(conn, res, {t["sql_name"]: t})
    res["table"] = describe(t)
    res["matched_rows"] = int(n)
    res["offset"] = max(0, int(offset or 0))
    res["has_more"] = res["offset"] + len(res["rows"]) < n
    if note:
        res["names_note"] = note
    return res


def _order_sql(t, order_by, default: str = "", aliases: Any = ()) -> str:
    """`aliases`: the result-column names this query generated itself. A `__metric…` name is
    accepted only if it is one of them; anything else is looked up as a column of the table."""
    if not order_by:
        return f" ORDER BY {default}" if default else ""
    items = order_by if isinstance(order_by, list) else [order_by]
    parts = []
    for it in items[:4]:
        desc = False
        ref = it
        if isinstance(it, str) and it.startswith("-"):
            desc, ref = True, it[1:]
        elif isinstance(it, str) and it.lower().endswith(" desc"):
            desc, ref = True, it[:-5]
        elif isinstance(it, str) and it.lower().endswith(" asc"):
            ref = it[:-4]
        name = ref.strip()
        parts.append(f'"{name}"' if name == "_row" or (name.startswith("__metric")
                                                       and name in aliases)
                     else f'"{resolve_column(t, ref)["name"]}"')
        if desc:
            parts[-1] += " DESC"
    return " ORDER BY " + ", ".join(parts)


def aggregate(store, table: str, metrics: Any = None, group_by: Any = None, where: Any = None,
              include_totals: bool = False, order_by: Any = None,
              limit: Optional[int] = None, cite: bool = True) -> Dict[str, Any]:
    """filter / group-by / sum / avg / count / min / max over ONE table, computed by SQLite.

    `metrics`: `[{"fn": "sum", "column": "Annual saving"}, …]` or `["sum:Annual saving", …]`
    (default: a row count). `group_by`: a column or a list of them. The sheet's own TOTAL and
    SECTION rows are excluded unless `include_totals` — and the result reports what those rows
    say (`sheet_totals`), so a sum can be checked against the workbook's own total."""
    t = get_table(store, table)
    ms = metrics if isinstance(metrics, list) else ([metrics] if metrics else [])
    mlist: List[Tuple[str, Optional[Dict[str, Any]]]] = []
    for m in ms[:12]:
        if isinstance(m, str):
            fn, _, col = m.partition(":")
            m = {"fn": fn, "column": col or None}
        if not isinstance(m, dict):
            raise TableToolError(f"bad metric {m!r}")
        fn = _AGG.get(str(m.get("fn") or "").strip().lower())
        if fn is None:
            raise TableToolError(f"metric fn must be one of {sorted(set(_AGG))}")
        col = m.get("column")
        c = resolve_column(t, col) if col and str(col) != "*" else None
        if c is None and fn != "COUNT":
            raise TableToolError(f"{fn.lower()} needs a column")
        mlist.append((fn, c))
    if not mlist:
        mlist = [("COUNT", None)]
    gb = group_by if isinstance(group_by, list) else ([group_by] if group_by else [])
    gcols = [resolve_column(t, g) for g in gb[:4]]
    lim = max(1, min(int(limit or 200), 1000))
    forms = same_as_forms(store, where, t.get("doc_id"))
    book = _names_book(store, where, gcols)
    with read_conn(store) as conn:
        has_kind = _has_kind(conn, t["sql_name"])
        conds = [x for x in [_where_sql(t, where, forms)] if x]
        if has_kind and not include_totals:
            conds.append(f'"{KIND_COLUMN}" IS NULL')
        sel = [f'"{g["name"]}"' for g in gcols]
        aliases = []
        # A column of numbers with a few "TBD" cells is stored as TEXT. Its number cells are
        # still added up, and the cells left out are counted and named in `not_numbers`.
        mixed: Dict[str, Dict[str, Any]] = {}
        cond_sql = (" WHERE " + " AND ".join(conds)) if conds else ""
        for fn, c in mlist:
            if c is None or fn not in ("SUM", "AVG") or c["type"] in ("INTEGER", "REAL") \
                    or c["name"] in mixed:
                continue
            left = _not_numbers(conn, t["sql_name"], c, cond_sql)
            if not left["numbers"]:
                raise TableToolError(f"column {c['name']} ({c.get('label')}) is {c['type']}, not a "
                                     f"number — {fn.lower()} needs a numeric column", "not_numeric")
            mixed[c["name"]] = left
        for k, (fn, c) in enumerate(mlist):
            alias = f"{fn.lower()}_{c['name'] if c else 'rows'}"
            if alias in aliases:
                alias = f"{alias}_{k}"
            aliases.append(alias)
            arg = "*" if c is None else (_num_expr(c["name"]) if c["name"] in mixed and
                                         fn in ("SUM", "AVG") else f'"{c["name"]}"')
            sel.append(f'{fn}({arg}) AS "{alias}"')
        sql = f'SELECT {", ".join(sel)} FROM "{t["sql_name"]}"'
        if conds:
            sql += " WHERE " + " AND ".join(conds)
        if gcols:
            sql += " GROUP BY " + ", ".join(f'"{g["name"]}"' for g in gcols)
            if order_by:
                ob = order_by if isinstance(order_by, list) else [order_by]
                parts = []
                for it in ob[:3]:
                    desc = isinstance(it, str) and it.startswith("-")
                    ref = it[1:] if desc else it
                    if ref in aliases:
                        parts.append(f'"{ref}"' + (" DESC" if desc else ""))
                    else:
                        parts.append(f'"{resolve_column(t, ref)["name"]}"' + (" DESC" if desc
                                                                            else ""))
                sql += " ORDER BY " + ", ".join(parts)
            else:
                sql += f' ORDER BY "{aliases[0]}" DESC'
        from .sql import run
        res = run(sql, conn=conn, limit=lim, cite=cite)
        _add_ranges(conn, res, {t["sql_name"]: t})
        sheet_totals = []
        if has_kind and not include_totals:
            mcols = [c for _fn, c in mlist if c is not None]
            label = next((c for c in t["columns"] if c["type"] == "TEXT"), None)
            src_map = None
            for row in conn.execute(
                    f'SELECT "_row"{", " + chr(34) + label["name"] + chr(34) if label else ""}'
                    f'{"".join(", " + chr(34) + c["name"] + chr(34) for c in mcols)} '
                    f'FROM "{t["sql_name"]}" WHERE "{KIND_COLUMN}" = \'total\' ORDER BY "_row" '
                    f'LIMIT 20').fetchall():
                if src_map is None:
                    src_map = _src_rows(conn, t["sql_name"])
                vals = list(row[2:] if label else row[1:])
                sheet_totals.append({
                    "row": row[0], "label": row[1] if label else None,
                    "values": {c["name"]: v for c, v in zip(mcols, vals)},
                    "source_row": src_map.get(int(row[0]))})
            excluded = conn.execute(
                f'SELECT COUNT(*) FROM "{t["sql_name"]}" WHERE "{KIND_COLUMN}" IS NOT NULL'
            ).fetchone()[0]
            res["excluded_rows"] = {"total_and_section_rows": int(excluded),
                                    "why": "the sheet's own total/subtotal and section-label rows "
                                           "are not data; pass include_totals=true to count them"}
        if sheet_totals:
            res["sheet_totals"] = sheet_totals
        left_out = [{"column": name, "cells": m["cells"], "blank": m["blank"],
                     "examples": m["examples"],
                     "why": "these cells are not numbers and are not in the sum or average"}
                    for name, m in mixed.items() if m["cells"]]
        if left_out:
            res["not_numbers"] = left_out
        if book is not None:
            keys = [r.get("values", [None])[0] for r in res.get("rows") or []] if gcols else []
            note = names_note(conn, t, book, where, gcols[:1], keys)
            if note:
                res["names_note"] = note
    res["table"] = describe(t)
    return res


def _num_expr(col: str) -> str:
    """SQL: a cell read as a number — a stored number, or text like "$4.50", "1,200.25", "(3.75)"
    — else NULL. Anything else ("TBD", "12%", "n/a") is not a number."""
    q = f'"{col}"'
    clean = (f"REPLACE(REPLACE(REPLACE(REPLACE(REPLACE(TRIM({q}),',',''),'$',''),'€',''),"
             f"'£',''),' ','')")
    signed = (f"(CASE WHEN {clean} GLOB '(*)' THEN '-' || SUBSTR({clean},2,LENGTH({clean})-2) "
              f"ELSE {clean} END)")
    digits = f"LTRIM({signed},'-')"
    return (f"(CASE WHEN typeof({q}) IN ('integer','real') THEN {q} "
            f"WHEN {digits} GLOB '*[0-9]*' AND {digits} NOT GLOB '*[^0-9.]*' "
            f"AND {digits} NOT GLOB '*.*.*' AND {signed} NOT GLOB '--*' "
            f"THEN CAST({signed} AS REAL) END)")


def _not_numbers(conn, sql_name: str, c: Dict[str, Any], cond_sql: str) -> Dict[str, Any]:
    """For one text column under the query's filter: how many cells read as numbers, how many do
    not (with the commonest of them), how many are blank."""
    q, num = f'"{c["name"]}"', _num_expr(c["name"])
    more = (cond_sql + " AND ") if cond_sql else " WHERE "
    filled = f"{q} IS NOT NULL AND TRIM({q}) != ''"
    numbers = conn.execute(f'SELECT COUNT(*) FROM "{sql_name}"{more}{num} IS NOT NULL').fetchone()[0]
    blank = conn.execute(f'SELECT COUNT(*) FROM "{sql_name}"{more}NOT ({filled})').fetchone()[0]
    rows = conn.execute(f'SELECT TRIM({q}), COUNT(*) FROM "{sql_name}"{more}{filled} AND {num} IS NULL '
                        f'GROUP BY 1 ORDER BY 2 DESC, 1 LIMIT 5').fetchall()
    cells = conn.execute(f'SELECT COUNT(*) FROM "{sql_name}"{more}{filled} AND {num} IS NULL'
                         ).fetchone()[0]
    return {"numbers": int(numbers), "cells": int(cells), "blank": int(blank),
            "examples": [{"text": str(r[0])[:60], "cells": int(r[1])} for r in rows]}


def sheets_of(store, doc_id: str) -> List[Dict[str, Any]]:
    if not supports_tables(store):
        return []
    with store._lock:
        return project.sheets(store._conn, doc_id)


def table_hits(store, query: str, k: int = 3) -> List[Dict[str, Any]]:
    """Tables a search query names ("ARR by product" -> the ARR cube) — for `search` to surface a
    table as a TABLE result, not only as text. At least two query terms (or one, when the query is
    a single term) must match the table's sheet, caption, title or column labels."""
    if not supports_tables(store) or not query:
        return []
    q = list(dict.fromkeys(_terms(query)))
    if not q:
        return []
    need = 1 if len(q) == 1 else 2
    out = []
    for d in find_tables(store, query, limit=max(k * 3, 10)):
        meta_hits = [m for m in d.get("matched", [])]
        if len(meta_hits) >= need:
            d = {key: d[key] for key in ("table", "title", "doc_id", "source", "sheet", "range",
                                         "caption", "row_count", "column_count", "total_rows",
                                         "truncated", "score", "matched")}
            out.append(d)
        if len(out) >= k:
            break
    return out


def table_for_span(tables: Sequence[Dict[str, Any]], doc_id: str, a: Optional[int],
                   b: Optional[int]) -> Optional[Dict[str, Any]]:
    """The table whose text region holds characters a..b of `doc_id` (a passage of a workbook)."""
    if a is None:
        return None
    for t in tables:
        sp = t.get("text_span")
        if t["doc_id"] == doc_id and sp and sp[0] <= int(a) < sp[1]:
            return t
    return None
