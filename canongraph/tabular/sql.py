"""The SAFE read-only SQL path over extracted tables, with cell citations.

WHAT IS ALLOWED: one SELECT (or WITH … SELECT) statement that reads only `xt_*` tables, calls only
an allowlisted set of scalar/aggregate functions, and finishes within a bounded number of SQLite VM
steps and rows. Nothing else.

WHY THE AUTHORIZER, NOT A PARSER. A hand-written SQL validator is a list of the attacks its author
thought of. SQLite's authorizer (`Connection.set_authorizer`) is consulted by the SQLite COMPILER
for every table and column a statement reads, every function it calls and every action it takes —
after parsing, after view/CTE expansion — so "reads only xt_* tables" is enforced by the engine
that runs the query, not by a regex that approximates it. The textual checks below (single
statement, starts with SELECT/WITH, length) are a cheap first line and better error messages; the
authorizer is the boundary. The connection is additionally opened READ-ONLY (`mode=ro`) with
`PRAGMA query_only`, so even an authorizer bug could not write.

CITATIONS. Every result row comes back with the cells it was computed from. For the common shape —
one xt table, optional WHERE/GROUP BY/ORDER BY/LIMIT — lineage is EXACT: the statement is re-run
with one extra output column (`_row`, or `group_concat(_row)` for an aggregate) naming the source
rows behind each result row. Anything else (joins, CTEs, DISTINCT, compound selects) falls back to
matching result values against the cells of the columns the query read, and says so
(`lineage: "value_match"`).
"""
from __future__ import annotations

import os
import re
import sqlite3
from typing import Any, Dict, List, Optional, Sequence, Set, Tuple

MAX_SQL_CHARS = 4000
DEFAULT_ROWS = 200
HARD_MAX_ROWS = 1000
MAX_CITED_CELLS_PER_ROW = 60
MAX_VALUE_BYTES = 32 * 1024 * 1024        # the largest string / blob a query may build

ALLOWED_FUNCTIONS = frozenset("""
abs avg coalesce count date datetime group_concat ifnull iif instr julianday length like lower
ltrim max min nullif printf round rtrim strftime substr substring sum time total trim typeof
upper replace sign cast glob same_as
""".split())

_AGG_RE = re.compile(r"\b(sum|avg|count|min|max|total|group_concat)\s*\(", re.I)


class TableQueryError(ValueError):
    def __init__(self, message: str, code: str = "invalid_sql"):
        super().__init__(message)
        self.code = code


def _max_steps() -> int:
    # x1000 VM ops. CG 3.0 raised it from 5,000 (a GROUP BY over a 200k-row cube needs more); the
    # wall-clock limit below is the real bound on a query's cost.
    try:
        return max(10, int(os.getenv("CG_TABLE_QUERY_MAX_STEPS", "200000")))
    except ValueError:
        return 200000


def _max_seconds() -> float:
    """Wall-clock limit of one query (CG 3.0), checked every 1,000 VM steps."""
    try:
        return max(0.05, float(os.getenv("CG_TABLE_QUERY_TIMEOUT_S", "10")))
    except ValueError:
        return 10.0


# ── lexical helpers ─────────────────────────────────────────────────────────────────────────

def _strip_comments(sql: str) -> str:
    out, i, n = [], 0, len(sql)
    while i < n:
        c = sql[i]
        if c in ("'", '"', "`", "["):
            close = "]" if c == "[" else c
            j = i + 1
            while j < n:
                if sql[j] == close:
                    if close != "]" and j + 1 < n and sql[j + 1] == close:
                        j += 2
                        continue
                    break
                j += 1
            out.append(sql[i:j + 1])
            i = j + 1
            continue
        if sql.startswith("--", i):
            j = sql.find("\n", i)
            i = n if j == -1 else j
            out.append(" ")
            continue
        if sql.startswith("/*", i):
            j = sql.find("*/", i + 2)
            i = n if j == -1 else j + 2
            out.append(" ")
            continue
        out.append(c)
        i += 1
    return "".join(out)


def _top_level(sql: str) -> List[Tuple[int, str]]:
    """`[(offset, UPPER word)]` for every bare word at paren depth 0, outside quotes."""
    out, depth, i, n = [], 0, 0, len(sql)
    while i < n:
        c = sql[i]
        if c in ("'", '"', "`", "["):
            close = "]" if c == "[" else c
            j = i + 1
            while j < n and sql[j] != close:
                j += 1
            i = j + 1
            continue
        if c == "(":
            depth += 1
        elif c == ")":
            depth -= 1
        elif depth == 0 and (c.isalpha() or c == "_"):
            j = i
            while j < n and (sql[j].isalnum() or sql[j] == "_"):
                j += 1
            out.append((i, sql[i:j].upper()))
            i = j
            continue
        i += 1
    return out


def check_statement(sql: str) -> str:
    """Textual first line: returns the normalised single statement or raises TableQueryError."""
    if not isinstance(sql, str) or not sql.strip():
        raise TableQueryError("`sql` (a SELECT statement) is required")
    if len(sql) > MAX_SQL_CHARS:
        raise TableQueryError(f"SQL longer than {MAX_SQL_CHARS} characters")
    body = _strip_comments(sql).strip()
    while body.endswith(";"):
        body = body[:-1].rstrip()
    words = _top_level(body)
    if not words or words[0][1] not in ("SELECT", "WITH"):
        raise TableQueryError("only SELECT statements are allowed")
    # One statement only: a `;` outside quotes anywhere in the remainder is a second statement.
    probe = re.sub(r"'(?:[^']|'')*'|\"(?:[^\"]|\"\")*\"", "", body)
    if ";" in probe:
        raise TableQueryError("only one statement is allowed")
    return body


# ── the authorizer ──────────────────────────────────────────────────────────────────────────

class _Guard:
    def __init__(self):
        self.reads: Set[Tuple[str, str]] = set()
        self.denied: Optional[str] = None

    def __call__(self, action, arg1, arg2, dbname, source):
        if action == sqlite3.SQLITE_SELECT:
            return sqlite3.SQLITE_OK
        if action == sqlite3.SQLITE_READ:
            if arg1 and arg1.startswith("xt_") and (dbname in (None, "main")):
                self.reads.add((arg1, arg2 or ""))
                return sqlite3.SQLITE_OK
            self.denied = f"reading {arg1!r} is not allowed — only xt_* tables can be queried"
            return sqlite3.SQLITE_DENY
        if action == sqlite3.SQLITE_FUNCTION:
            if (arg2 or "").lower() in ALLOWED_FUNCTIONS:
                return sqlite3.SQLITE_OK
            self.denied = f"function {arg2!r} is not allowed"
            return sqlite3.SQLITE_DENY
        self.denied = "only plain SELECT over xt_* tables is allowed"
        return sqlite3.SQLITE_DENY


def _connect_ro(db_path: str) -> sqlite3.Connection:
    from urllib.parse import quote
    conn = sqlite3.connect(f"file:{quote(os.path.abspath(db_path))}?mode=ro", uri=True,
                           check_same_thread=False, timeout=5.0)
    try:    # cg74 M1: printf('%.*c', 900000000, 'x') would allocate ~900 MB in one call
        conn.setlimit(sqlite3.SQLITE_LIMIT_LENGTH, MAX_VALUE_BYTES)
    except (AttributeError, sqlite3.Error):
        pass
    conn.execute("PRAGMA query_only = 1")
    return conn


def _execute(conn: sqlite3.Connection, sql: str, limit: int, params: Any = ()
             ) -> Tuple[List[str], List[tuple], bool, _Guard]:
    import time as _time
    guard = _Guard()
    steps = [0]
    cap = _max_steps()
    deadline = _time.monotonic() + _max_seconds()
    timed_out = [False]

    def _progress():
        steps[0] += 1
        if steps[0] > cap:
            return 1
        if _time.monotonic() > deadline:
            timed_out[0] = True
            return 1
        return 0

    conn.set_authorizer(guard)
    conn.set_progress_handler(_progress, 1000)
    try:
        try:
            cur = conn.execute(sql, params)
            rows = cur.fetchmany(limit + 1)
        except sqlite3.DatabaseError as e:
            if guard.denied:
                raise TableQueryError(guard.denied, "not_allowed")
            if steps[0] > cap:
                raise TableQueryError("query exceeded its step budget", "too_expensive")
            if timed_out[0]:
                raise TableQueryError(f"query exceeded its time limit ({_max_seconds():g}s)",
                                      "too_expensive")
            raise TableQueryError(f"SQL error: {e}")
        except sqlite3.Warning as e:          # e.g. "You can only execute one statement at a time"
            raise TableQueryError(str(e))
        cols = [d[0] for d in (cur.description or [])]
    finally:
        conn.set_authorizer(None)
        conn.set_progress_handler(None, 0)
    return cols, rows[:limit], len(rows) > limit, guard


# ── lineage ─────────────────────────────────────────────────────────────────────────────────

_FROM_ONE = re.compile(r'^\s*"?(xt_[A-Za-z0-9_]+)"?(?:\s+(?:AS\s+)?("?[A-Za-z_][A-Za-z0-9_]*"?))?\s*$',
                       re.I)
_CLAUSE_END = ("WHERE", "GROUP", "HAVING", "ORDER", "LIMIT", "WINDOW")


def augment_for_lineage(sql: str) -> Optional[Tuple[str, str, bool]]:
    """`(augmented sql, table, aggregate?)` for the single-table shape, else None."""
    words = _top_level(sql)
    kws = [w for _o, w in words]
    if not kws or kws[0] != "SELECT" or any(w in ("UNION", "INTERSECT", "EXCEPT", "JOIN")
                                            for w in kws):
        return None
    if len(kws) > 1 and kws[1] == "DISTINCT":
        return None
    froms = [o for o, w in words if w == "FROM"]
    if len(froms) != 1:
        return None
    f = froms[0]
    end = next((o for o, w in words if o > f and w in _CLAUSE_END), len(sql))
    m = _FROM_ONE.match(sql[f + 4:end])
    if not m:
        return None
    table = m.group(1)
    alias = (m.group(2) or "").strip('"')
    if alias.upper() in _CLAUSE_END:
        alias = ""
    ref = f'"{alias}"' if alias else f'"{table}"'
    select_list = sql[len("SELECT"):f]
    aggregate = "GROUP" in kws or bool(_AGG_RE.search(select_list))
    extra = (f', group_concat({ref}."_row") AS "__cg_rows" ' if aggregate
             else f', {ref}."_row" AS "__cg_rows" ')
    return sql[:f].rstrip() + extra + sql[f:], table, aggregate


def _cell_label(p: Dict[str, Any]) -> str:
    """"Churn!B3" for a spreadsheet cell; "row 2, arr" for a CSV/PDF cell (no column letters)."""
    col, row = p.get("src_col"), p.get("src_row")
    if col and row and not str(col).isdigit():
        return f"{p['sheet']}!{col}{row}" if p.get("sheet") else f"{col}{row}"
    where = f"p.{p['page']} " if p.get("page") else ""
    return f"{where}row {row}, {p.get('column')}"


def _cite(conn, table: str, rows: Sequence[int], columns: Sequence[str]) -> List[Dict[str, Any]]:
    from .project import provenance
    out = provenance(conn, table, rows, columns, limit=MAX_CITED_CELLS_PER_ROW)
    for p in out:
        p["cell"] = _cell_label(p)
    return out


def _numeq(a: Any, b: Any) -> bool:
    if isinstance(a, (int, float)) and isinstance(b, (int, float)) and not isinstance(a, bool):
        return abs(float(a) - float(b)) <= 1e-9 * max(1.0, abs(float(a)))
    return a == b


def run(sql: str, *, db_path: Optional[str] = None, conn: Optional[sqlite3.Connection] = None,
        limit: Optional[int] = None, params: Any = (), cite: bool = True) -> Dict[str, Any]:
    """Validate and run `sql`; return `{columns, rows: [{values, citations, cited_cells}],
    row_count, truncated, tables, lineage, sql}`. Raises TableQueryError.

    `cite=False` returns the values alone (no citations, lineage "not_cited"): for a caller that
    only reads the numbers, finding each value's cells is most of the work."""
    body = check_statement(sql)
    lim = max(1, min(int(limit or DEFAULT_ROWS), HARD_MAX_ROWS))
    own = False
    if conn is None:
        if not db_path or not os.path.exists(db_path):
            raise TableQueryError("this memory has no tables yet", "no_tables")
        conn = _connect_ro(db_path)
        own = True
    try:
        cols, rows, truncated, guard = _execute(conn, body, lim, params)
        if not cite:
            return {"sql": body, "columns": cols,
                    "rows": [{"values": list(r), "citations": [], "cited_cells": 0} for r in rows],
                    "row_count": len(rows), "truncated": truncated,
                    "tables": sorted({t for t, _ in guard.reads}),
                    "lineage": "not_cited" if rows else "none"}
        lineage = "value_match"
        per_row_sources: List[Optional[List[int]]] = [None] * len(rows)
        aug = augment_for_lineage(body)
        table = None
        if aug is not None:
            try:
                acols, arows, _t, _g = _execute(conn, aug[0], lim, params)
                if acols[:-1] == cols and len(arows) == len(rows) and all(
                        tuple(a[:-1]) == tuple(r) for a, r in zip(arows, rows)):
                    table = aug[1]
                    for i, a in enumerate(arows):
                        src = a[-1]
                        per_row_sources[i] = sorted({int(x) for x in str(src).split(",") if x}) \
                            if src is not None else []
                    lineage = "exact"
            except TableQueryError:
                pass
        read_cols: Dict[str, List[str]] = {}
        for t, c in sorted(guard.reads):
            if c and c != "_row":
                read_cols.setdefault(t, []).append(c)
        out_rows = []
        for i, r in enumerate(rows):
            cites: List[Dict[str, Any]] = []
            n_cells = 0
            if lineage == "exact" and table is not None:
                src = per_row_sources[i] or []
                cc = read_cols.get(table, [])
                n_cells = len(src) * len(cc)
                # A value that IS one of the contributing cells (MAX, MIN, a lookup) is cited by
                # that cell first; the rest of the contributing cells follow.
                direct = []
                probe = src[:400]          # bounded: an IN list must stay under SQLite's limit
                for v in r if len(probe) > 1 else ():      # one row: whichever cell it is, that row is cited
                    if v is None:
                        continue
                    for c in cc:
                        q = f'SELECT "_row" FROM "{table}" WHERE "{c}" = ? AND "_row" IN ' \
                            f'({",".join("?" * len(probe))}) LIMIT 3' if probe else None
                        if q:
                            direct += [x[0] for x in conn.execute(q, (v, *probe)).fetchall()]
                ordered = list(dict.fromkeys(direct + src))
                cites = _cite(conn, table, ordered[:MAX_CITED_CELLS_PER_ROW], cc)
            else:
                for t, cc in read_cols.items():
                    for v in r:
                        if v is None:
                            continue
                        for c in cc:
                            hits = [x[0] for x in conn.execute(
                                f'SELECT "_row" FROM "{t}" WHERE "{c}" = ? LIMIT 3', (v,))]
                            if hits:
                                cites += _cite(conn, t, hits, [c])
                n_cells = len(cites)
            out_rows.append({"values": list(r), "citations": cites[:MAX_CITED_CELLS_PER_ROW],
                             "cited_cells": n_cells,
                             **({"source_rows": per_row_sources[i]}
                                if lineage == "exact" and per_row_sources[i] is not None else {})})
        return {"sql": body, "columns": cols, "rows": out_rows, "row_count": len(out_rows),
                "truncated": truncated, "tables": sorted(read_cols) or sorted({t for t, _ in guard.reads}),
                "lineage": lineage if rows else "none"}
    finally:
        if own:
            conn.close()
