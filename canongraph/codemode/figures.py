"""Cited figures and tables for scripts (cg74 Code Mode 2): `cg.figures` and `cg.sql`.

* `figures(store, ...)` — the dated, sourced figures of the memory (the `observation` projection),
  filtered by measure / entity / period / scenario (basis) / source, each row WITH its citation
  (document, locator, document version) and its period and basis. `latest` keeps the newest
  period per entity, measure and basis; `conflict` marks a slot whose live sources disagree.
* `sql(store, query, ...)` — ONE read-only SELECT over SAFE VIEWS: `figures`, `figures_history`,
  `documents`, `entities`, `tables` and the `xt_*` table projections. Nothing else is reachable.

Why the views are the boundary. The views are TEMP views created on a READ-ONLY connection
(`mode=ro` + `PRAGMA query_only`). SQLite's authorizer is then asked about every table a statement
reads, after view expansion, and names the view responsible: a read of a base table is allowed
only when the reading view is one of ours (`source` in VIEWS), and a read of any base table from
the statement itself (`event_log`, `proposal`, `mention`, ...) is denied. A view chooses its
columns, so a base table's private columns (document text, entity properties, the raw log) are not
reachable even through the views that read the table. Functions are an allowlist (the tables
tool's), writes and PRAGMAs are refused by the authorizer, and rows, VM steps and wall-clock time
are capped, so a script cannot turn this binding into a slow or write path.

Deterministic: a query's rows are a function of the projections (SQLite orders only what ORDER BY
orders; `figures` itself is read in a fixed order). Parameterised: `params` bind to `?` / `:name`,
so a value never has to be spliced into the SQL.

Citations (cg74 fixes I1 / I2). A `figures` row carries `doc_id`, `locator`, `version_id`,
`period`, `basis`. A `sql` row carries `_cites` only when its LINEAGE IS PROVEN: the statement is
re-run with one extra column per source it reads in FROM (the view's id, an xt table's `_row`, or
`group_concat` of them for an aggregate) and is accepted only if every original column comes back
identical; the rows behind each result row are then its citations (an aggregate's `_inputs` says
how many rows it was computed from, `_cites` lists the first 25). Joins, GROUP BY, HAVING,
DISTINCT and subqueries that only FILTER (WHERE / HAVING) are traced. A shape that cannot be
traced (a CTE, a compound SELECT, a subquery that can put a value into a row) is `lineage:
"derived"`: every row has `_cites: []` and `_derived: true` and nothing is counted as cited.
There is no value matching: an equal number from another entity, measure or period is never a
citation.

Redaction needs nothing here: it deletes the observation / table events of a document and replays,
so the rows disappear from every view.
"""
from __future__ import annotations

import re
import sqlite3
import time
from typing import Any, Dict, List, Optional, Sequence, Set, Tuple

DEFAULT_ROWS = 200
FIGURE_ROWS = 500
SQL_ROWS = 1000
FETCH_CAP = 5000                     # `latest` filters in Python: how many rows it may inspect
QUOTE_CHARS = 200

VIEWS = ("figures", "figures_history", "documents", "entities", "tables", "names")

_VIEW_BODY = {
    "figures": (
        "SELECT o.obs_id AS obs_id,"
        " COALESCE(json_extract(e.properties, '$.name'), e.natural_key, o.subject_id) AS entity,"
        " o.subject_id AS entity_id, o.measure AS measure, o.period AS period, o.basis AS basis,"
        " o.value AS value, o.unit AS unit, o.scale AS scale, o.currency AS currency,"
        " o.doc_id AS doc_id, o.document_version_id AS version_id,"
        " COALESCE(o.cell, 'chars ' || o.char_start || '-' || o.char_end) AS locator,"
        " o.doc_as_of AS doc_as_of, o.extractor AS extractor, o.trust AS trust,"
        f" substr(o.quote, 1, {QUOTE_CHARS}) AS quote"
        " FROM observation o LEFT JOIN entity e ON e.entity_id = o.subject_id"
        " WHERE o.superseded_by IS NULL"),
    "figures_history": (
        "SELECT o.obs_id AS obs_id,"
        " COALESCE(json_extract(e.properties, '$.name'), e.natural_key, o.subject_id) AS entity,"
        " o.subject_id AS entity_id, o.measure AS measure, o.period AS period, o.basis AS basis,"
        " o.value AS value, o.unit AS unit, o.scale AS scale, o.currency AS currency,"
        " o.doc_id AS doc_id, o.document_version_id AS version_id,"
        " COALESCE(o.cell, 'chars ' || o.char_start || '-' || o.char_end) AS locator,"
        " o.doc_as_of AS doc_as_of, o.extractor AS extractor, o.trust AS trust,"
        f" substr(o.quote, 1, {QUOTE_CHARS}) AS quote, o.superseded_by AS superseded_by"
        " FROM observation o LEFT JOIN entity e ON e.entity_id = o.subject_id"),
    "documents": (
        "SELECT d.doc_id AS doc_id, d.source AS source,"
        " (SELECT v.document_version_id FROM document_version v WHERE v.doc_id = d.doc_id"
        "  ORDER BY v.ordinal DESC LIMIT 1) AS version_id,"
        " (SELECT COUNT(*) FROM document_version v WHERE v.doc_id = d.doc_id) AS versions,"
        " length(d.text) AS chars FROM document d"),
    "entities": (
        "SELECT e.entity_id AS entity_id, e.entity_type AS entity_type,"
        " COALESCE(json_extract(e.properties, '$.name'), e.natural_key) AS name,"
        " e.natural_key AS natural_key FROM entity e"),
    "tables": (
        "SELECT t.sql_name AS sql_name, t.doc_id AS doc_id,"
        " t.document_version_id AS version_id, t.sheet AS sheet, t.title AS title,"
        " t.row_count AS row_count FROM table_catalog t"),
    # e2: the name book (canongraph/namebook.py): every written name, its group, the rule that put
    # it there and whether it is `same` or only a `candidate`. A lookup, never a source of a citation.
    "names": (
        "SELECT DISTINCT n.surface AS surface, n.group_id AS group_id, n.rule AS rule,"
        " n.status AS status FROM name_book n"
        # round 4: a defined term counts only in its defining documents, which a join on this
        # view cannot see: its statement rows are left out
        " WHERE NOT (n.rule IN ('defined', 'legend', 'code', 'renamed')"
        " AND n.doc_id IS NOT NULL AND n.entity_id IS NULL)"),
}

# the base tables our views read (see _Guard: a column-less read of one is a row count)
_NAMES_EMPTY = ("SELECT NULL AS surface, NULL AS group_id, NULL AS rule, NULL AS status FROM document "
                "WHERE 0")
_VIEW_BASES = frozenset({"observation", "entity", "document", "document_version", "table_catalog",
                         "name_book"})

# what a SQL row is cited by, per view: (id column, how to turn an id into a citation)
_LINEAGE_ID = {"figures": "obs_id", "figures_history": "obs_id", "documents": "doc_id",
               "entities": "entity_id", "tables": "sql_name", "names": "surface"}


class FiguresError(ValueError):
    def __init__(self, message: str, code: str = "invalid_request"):
        super().__init__(message)
        self.code = code


# ── connections ─────────────────────────────────────────────────────────────────────────────

def _ensure(store) -> None:
    """The projections a read may find missing in a memory that has not used them yet."""
    from ..observations import store as OT
    from ..tabular import project
    from .. import namebook
    with store._lock:
        OT.ensure_schema(store._conn)
        project.ensure_schema(store._conn)
    # e2 round 2: the name book is only READ here (never created or built by a read); missing or
    # behind, it is empty and same_as / the names view answer as if it were off
    store.__dict__["_cg_sql_book"] = namebook.book(store) if namebook.enabled() else namebook.Book([])


def same_as_function(book):
    """`same_as(a, b)` for SQL: 1 when the two written names are in one `same` group of the name book
    (canongraph/namebook.py), or are one name once case and spacing are ignored; else 0. Candidates
    never count. With CG_NAME_BOOK=off only the case-and-spacing rule applies."""
    from .. import namebook

    def same_as(a, b):
        if not isinstance(a, str) or not isinstance(b, str):
            return 0
        if namebook.node(a) == namebook.node(b):
            return 1
        if book is not None and (namebook.node(a) in book.defined_in or
                                 namebook.node(b) in book.defined_in):
            # round 4 (review 3 LOW-2): a defined term counts only in its defining documents,
            # which a SQL cell does not say: here it matches its own name only
            return 1 if namebook.norm(a) == namebook.norm(b) else 0
        ga = book.group_of(a) if book is not None and namebook.enabled() else None
        gb = book.group_of(b) if ga is not None else None
        if ga is not None and gb is not None:
            return 1 if ga == gb else 0         # round 3: "Fern LED" / "Fern Led" are two groups
        return 1 if namebook.norm(a) == namebook.norm(b) else 0
    return same_as


def _open(store) -> Tuple[sqlite3.Connection, str]:
    """A private read-only connection with our TEMP views, and the secret prefix of their bodies.

    Each public view (`figures`) is a thin wrapper over an INTERNAL view whose name carries a
    per-connection random token. The authorizer permits a base-table read (or a function) only on
    behalf of an internal view, and SQLite reports a CTE as the "view responsible" for what it
    reads — so a statement that names a CTE `figures` would otherwise inherit our permissions.
    It cannot name one it has never seen: the token is not in any message (`scrub`)."""
    import os
    import secrets
    from urllib.parse import quote
    path = getattr(store, "db_path", None)
    if path and path != ":memory:" and not str(path).startswith("file:"):
        conn = sqlite3.connect(f"file:{quote(os.path.abspath(path))}?mode=ro", uri=True,
                               check_same_thread=False, timeout=5.0)
    else:                                      # an in-memory store: query a private copy
        conn = sqlite3.connect(":memory:", check_same_thread=False)
        with store._lock:
            store._conn.backup(conn)
    try:    # SQLite quirk: an unknown "name" silently becomes the string 'name' (Python >= 3.12)
        conn.setconfig(sqlite3.SQLITE_DBCONFIG_DQS_DML, False)
        conn.setconfig(sqlite3.SQLITE_DBCONFIG_DQS_DDL, False)
    except (AttributeError, sqlite3.Error):
        pass
    _cap_lengths(conn)
    conn.create_function("same_as", 2, same_as_function(store.__dict__.get("_cg_sql_book")),
                         deterministic=True)
    prefix = f"_cgv{secrets.token_hex(8)}_"
    has_book = conn.execute("SELECT 1 FROM sqlite_master WHERE type = 'table' AND "
                            "name = 'name_book'").fetchone() is not None
    book = store.__dict__.get("_cg_sql_book")
    for name in VIEWS:                         # before query_only: temp views are not memory data
        body = _VIEW_BODY[name]
        if name == "names" and (not has_book or book is None or not len(book)):
            body = _NAMES_EMPTY             # no book (or behind): the view is empty, as if off
        conn.execute(f"CREATE TEMP VIEW {prefix}{name} AS {body}")
        conn.execute(f"CREATE TEMP VIEW {name} AS SELECT * FROM {prefix}{name}")
    conn.execute("PRAGMA query_only = 1")
    return conn, prefix


MAX_VALUE_BYTES = 32 * 1024 * 1024


def _cap_lengths(conn: sqlite3.Connection) -> None:
    """cg74 fix M1: one function call (printf('%.*c', 900000000, 'x')) cannot be interrupted by the
    progress handler, so the size of any string or blob the query builds is capped instead."""
    try:
        conn.setlimit(sqlite3.SQLITE_LIMIT_LENGTH, MAX_VALUE_BYTES)
    except (AttributeError, sqlite3.Error):          # Python < 3.11: no setlimit
        pass


def scrub(message: str, prefix: str) -> str:
    return str(message).replace(prefix, "")


def _supported(store) -> bool:
    return isinstance(getattr(store, "_conn", None), sqlite3.Connection)


def _deadline_guard(conn: sqlite3.Connection, seconds: float) -> None:
    end = time.monotonic() + seconds
    conn.set_progress_handler(lambda: 1 if time.monotonic() > end else 0, 1000)


def _max_seconds() -> float:
    from ..tabular.sql import _max_seconds as m
    return m()


# ── figures ─────────────────────────────────────────────────────────────────────────────────

def _period_key(period: Optional[str]) -> Tuple[int, int]:
    """Sort key of a canonical period: (last month, first month) as ordinals; unresolved = -1."""
    from ..observations import periods as PD
    try:
        p = PD.normalise_period(period or "")
    except Exception:  # noqa: BLE001
        return (-1, -1)
    if p.end is None:
        return (-1, -1)
    return (int(p.end), int(p.start if p.start is not None else p.end))


def _clip_limit(limit: Any, default: int, hard: int) -> int:
    try:
        n = int(limit) if limit is not None else default
    except (TypeError, ValueError):
        raise FiguresError("limit must be a number")
    return max(1, min(n, hard))


def _entity_ids(conn, entity: str) -> Tuple[List[str], str]:
    """(ids, how matched): an id, an exact name / key (case-insensitive), else a substring."""
    from ..observations import store as T
    e = entity.strip()
    try:
        e = T.follow_merged(conn, e)
    except Exception:  # noqa: BLE001
        pass
    q = ("SELECT entity_id FROM entity WHERE entity_id = ? OR lower(natural_key) = lower(?) "
         "OR lower(json_extract(properties, '$.name')) = lower(?) ORDER BY entity_id LIMIT 50")
    ids = [r[0] for r in conn.execute(q, (e, e, e))]
    if ids:
        return ids, "exact"
    if conn.execute("SELECT 1 FROM observation WHERE subject_id = ? LIMIT 1", (e,)).fetchone():
        return [e], "exact"
    like = f"%{_like_escape(e.lower())}%"
    ids = [r[0] for r in conn.execute(
        "SELECT entity_id FROM entity WHERE lower(natural_key) LIKE ? ESCAPE '\\' "
        "OR lower(json_extract(properties, '$.name')) LIKE ? ESCAPE '\\' ORDER BY entity_id "
        "LIMIT 200", (like, like))]
    return ids, "contains" if ids else "none"


def _like_escape(text: str) -> str:
    """A user's text as a LIKE substring: `%` and `_` match themselves (cg74 fix M4)."""
    return text.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")


def _locators(conn, rows: List[Dict[str, Any]]) -> None:
    """Prose figures carry a char span in a chunk: give them the same locator `search` prints
    (page, heading path, line) instead of 'chars a-b'. Cells already are one."""
    from .. import locators
    need = [r for r in rows if r.get("chunk_id") and not r.get("cell")]
    if not need:
        return
    ids = sorted({r["chunk_id"] for r in need})
    chunks: Dict[str, sqlite3.Row] = {}
    for i in range(0, len(ids), 400):
        part = ids[i:i + 400]
        for c in conn.execute(
                f"SELECT chunk_id, page, heading_path, char_start FROM document_chunk "
                f"WHERE chunk_id IN ({','.join('?' * len(part))})", part):
            chunks[c[0]] = c
    texts: Dict[str, Tuple[Optional[str], str]] = {}
    for r in need:
        c = chunks.get(r["chunk_id"])
        if c is None:
            continue
        if r["doc_id"] not in texts:
            d = conn.execute("SELECT source, text FROM document WHERE doc_id = ?",
                             (r["doc_id"],)).fetchone()
            texts[r["doc_id"]] = (d[0], d[1] or "") if d else (None, "")
        src, text = texts[r["doc_id"]]
        loc = locators.locator(src, page=c[1], heading_path=c[2], text=text,
                               char_start=r.get("char_start") if r.get("char_start") is not None
                               else c[3])
        if loc:
            r["locator"] = loc


def figures(store, *, measure: Optional[str] = None, entity: Optional[str] = None,
            period: Optional[str] = None, scenario: Optional[str] = None,
            source: Optional[str] = None, latest: bool = False, history: bool = False,
            limit: Optional[int] = None) -> Dict[str, Any]:
    """Cited figures. Every row: entity, measure, period, basis, value (+ unit / scale /
    currency), and where it comes from: doc_id, locator, version_id (+ quote, doc_as_of)."""
    if not _supported(store):
        return {"error": "figures need the embedded (SQLite) backend", "code": "unsupported_backend"}
    from ..observations import service as OS
    lim = _clip_limit(limit, DEFAULT_ROWS, FIGURE_ROWS)
    try:
        _ensure(store)
        conn, _prefix = _open(store)
    except sqlite3.DatabaseError as exc:
        return {"error": f"figures unavailable: {type(exc).__name__}: {exc}", "code": "unavailable"}
    try:
        _deadline_guard(conn, _max_seconds())
        conds: Dict[str, Tuple[str, List[Any]]] = {}
        matched: Dict[str, Any] = {}
        ms = ps = bs = rel = None
        if (measure or "").strip() or (period or "").strip() or (scenario or "").strip():
            ms, ps, rel, bs, _cm, _cp = OS._norm_query(store, conn, measure, period, scenario)
        for col, forms in (("measure", ms), ("period", ps), ("basis", bs)):
            vs = sorted({x for x in forms if x}) if isinstance(forms, (list, tuple, set)) \
                else ([forms] if forms else [])
            if not vs:
                continue
            cond = f"o.{col} IN ({','.join('?' * len(vs))})"
            if col == "period" and rel:
                cond = f"({cond} OR o.period_rel = ?)"
                vs = vs + [rel]
            conds[col] = (cond, vs)
        if (entity or "").strip():
            ids, how = _entity_ids(conn, str(entity))
            if how != "exact":
                # e2: a name the name book joins to other written forms: those forms, exactly,
                # instead of a substring (which also catches a parent or a sibling)
                bk = store.__dict__.get("_cg_sql_book")
                from .. import namebook as _nb
                gid = bk.group_of(str(entity)) if bk is not None and _nb.enabled() else None
                if gid is not None:
                    got: List[str] = []
                    for f in bk.forms(gid):
                        if _nb.norm(f) == _nb.norm(str(entity)):
                            continue
                        more, h = _entity_ids(conn, f)
                        if h == "exact":
                            got += [i for i in more if i not in got]
                    if got:
                        ids, how = got, "same_as"
            matched["entity"] = how
            if not ids:
                return _empty(matched, f"no entity matches {entity!r}")
            conds["entity"] = (f"o.subject_id IN ({','.join('?' * len(ids))})", list(ids))
        if (source or "").strip():
            s = str(source).strip()
            sl = f"%{_like_escape(s.lower())}%"
            conds["source"] = ("(o.doc_id = ? OR lower(o.doc_id) LIKE ? ESCAPE '\\' OR o.doc_id IN "
                               "(SELECT doc_id FROM document WHERE lower(COALESCE(source, '')) "
                               "LIKE ? ESCAPE '\\'))", [s, sl, sl])
        if not history:
            conds["live"] = ("o.superseded_by IS NULL", [])
        fetch = FETCH_CAP if latest else lim

        def run(cs: Dict[str, Tuple[str, List[Any]]]):
            where = " WHERE " + " AND ".join(c for c, _a in cs.values()) if cs else ""
            args = [x for _c, a in cs.values() for x in a]
            base = "FROM observation o LEFT JOIN entity e ON e.entity_id = o.subject_id" + where
            tot = conn.execute("SELECT COUNT(*) " + base, args).fetchone()[0]
            cur = conn.execute(
                "SELECT o.*, COALESCE(json_extract(e.properties, '$.name'), e.natural_key, "
                "o.subject_id) AS entity_name " + base
                + " ORDER BY o.measure, o.period, o.basis, o.subject_id, o.seq, o.obs_id LIMIT ?",
                (*args, fetch))
            names = [c[0] for c in cur.description]
            return tot, [dict(zip(names, r)) for r in cur.fetchall()]

        try:
            total, rows = run(conds)
            # a measure phrase nothing is stored under: try a substring of the stored name
            if not rows and (measure or "").strip() and "measure" in conds:
                like = f"%{_like_escape(str(measure).strip().lower())}%"
                alt = dict(conds)
                alt["measure"] = ("(lower(o.measure) LIKE ? ESCAPE '\\' OR "
                                  "lower(COALESCE(o.measure_label, '')) LIKE ? ESCAPE '\\')",
                                  [like, like])
                total, rows = run(alt)
                if rows:
                    matched["measure"] = "contains"
        except sqlite3.OperationalError as exc:
            if "no such table" in str(exc):
                return _empty(matched, None)
            raise FiguresError(f"query stopped: {exc}", "too_expensive")
        conflict = _conflicts(conn, rows) if not history else set()
        scan_cut = latest and total > len(rows)          # `latest` saw only the first FETCH_CAP
        if latest:
            best: Dict[tuple, Tuple[int, int]] = {}
            for r in rows:
                k = (r["subject_id"], r["measure"], r["basis"])
                pk = _period_key(r["period"])
                if k not in best or pk > best[k]:
                    best[k] = pk
            rows = [r for r in rows if _period_key(r["period"]) == best[(r["subject_id"], r["measure"], r["basis"])]]
            total = len(rows)
        truncated = len(rows) > lim or (not latest and total > len(rows)) or scan_cut
        rows = rows[:lim]
        _locators(conn, rows)
        _kinds(conn, rows)
        out_rows = [_shape(r, (r["subject_id"], r["measure"], r["period"], r["basis"]) in conflict)
                    for r in rows]
        notes: Dict[tuple, str] = {}
        for r, o in zip(rows, out_rows):
            k = (r["subject_id"], r["measure"], r["period"], r["basis"])
            if o.get("conflict") and k in conflict:
                if k not in notes:
                    notes[k] = _disagree_note(conn, conflict[k])
                o["sources_disagree"] = notes[k]
        res: Dict[str, Any] = {"rows": out_rows, "row_count": len(out_rows),
                               "total": total, "truncated": bool(truncated)}
        if matched:
            res["matched_as"] = matched
        if scan_cut:
            res["note"] = (f"latest looked at only the first {FETCH_CAP} matching figures, so a "
                           "newer period may be missing: narrow it (measure, entity, period, "
                           "scenario or source)")
        return res
    finally:
        conn.close()


def _kinds(conn, rows: List[Dict[str, Any]]) -> None:
    """Source authority: what KIND of source each figure comes from (a record, a management
    document, or a call/note/email), so a figure said on a call is never mistaken for a document's."""
    from ..conflicts import authority as AU
    ids = sorted({r["doc_id"] for r in rows if r.get("doc_id")})
    types: Dict[str, Any] = {}
    for i in range(0, len(ids), 400):
        part = ids[i:i + 400]
        for d in conn.execute(
                f"SELECT doc_id, source, substr(text, 1, 300), extraction_meta FROM document "
                f"WHERE doc_id IN ({','.join('?' * len(part))})", part):
            em = d[3] or ""
            types[d[0]] = AU.source_kind(d[1] or d[0], d[2] or "", None,
                                         '"call": {' in em or '"call":{' in em)
    for r in rows:
        k = types.get(r.get("doc_id"))
        if k:
            r["source_kind"], r["source_tier"] = k["kind"], k["tier"]


def _conflicts(conn, rows: List[Dict[str, Any]]) -> Set[tuple]:
    """The slots (entity, measure, period, basis) of `rows` whose LIVE readings disagree, judged on
    every live row of the slot, not only the rows on this page (cg74 fix M4)."""
    from ..observations import store as T
    slots = sorted({(r["subject_id"], r["measure"], r["period"], r["basis"]) for r in rows},
                   key=lambda k: tuple(str(x) for x in k))
    out: Dict[tuple, List[Dict[str, Any]]] = {}
    for i in range(0, len(slots), 200):
        part = slots[i:i + 200]
        where = " OR ".join("(subject_id = ? AND measure = ? AND period IS ? AND basis IS ?)"
                            for _ in part)
        cur = conn.execute(f"SELECT * FROM observation WHERE superseded_by IS NULL AND ({where})",
                           [x for k in part for x in k])
        names = [c[0] for c in cur.description]
        by_slot: Dict[tuple, List[Dict[str, Any]]] = {}
        for r in cur.fetchall():
            d = dict(zip(names, r))
            by_slot.setdefault((d["subject_id"], d["measure"], d["period"], d["basis"]), []).append(d)
        for k, rs in by_slot.items():
            rd = [g for g in T.readings(rs) if g["value"] is not None]
            if len({g["value"] for g in rd}) > 1:
                out[k] = [{"value": g["value"], "doc_id": g["rows"][0].get("doc_id")} for g in rd]
    return out


def _disagree_note(conn, readings: List[Dict[str, Any]]) -> str:
    """cg83: "sources disagree: <doc> says A; <doc> says B" — a figure that has a rival says so in
    its own row, compact (three readings at most), so an answer that quotes it can too."""
    import os
    ids = sorted({r["doc_id"] for r in readings if r.get("doc_id")})
    names: Dict[str, str] = {}
    for i in range(0, len(ids), 400):
        part = ids[i:i + 400]
        for d in conn.execute(f"SELECT doc_id, source FROM document WHERE doc_id IN "
                              f"({','.join('?' * len(part))})", part):
            names[d[0]] = os.path.splitext(os.path.basename(d[1] or d[0]))[0][:40]
    seen, bits = set(), []
    for r in readings:
        key = (r["value"], r.get("doc_id"))
        if key in seen:
            continue
        seen.add(key)
        bits.append(f"{names.get(r.get('doc_id'), r.get('doc_id') or 'a document')} says "
                    f"{r['value']:g}")
    more = f"; +{len(bits) - 3} more" if len(bits) > 3 else ""
    return "sources disagree: " + "; ".join(bits[:3]) + more


def _empty(matched: Dict[str, Any], note: Optional[str]) -> Dict[str, Any]:
    out: Dict[str, Any] = {"rows": [], "row_count": 0, "total": 0, "truncated": False}
    if matched:
        out["matched_as"] = matched
    if note:
        out["note"] = note
    return out


def _shape(r: Dict[str, Any], conflict: bool) -> Dict[str, Any]:
    loc = r.get("locator") or r.get("cell")
    if not loc and r.get("char_start") is not None:
        loc = f"chars {r['char_start']}-{r.get('char_end')}"
    out: Dict[str, Any] = {
        "entity": r.get("entity_name"), "entity_id": r["subject_id"], "measure": r["measure"],
        "period": r["period"], "basis": r["basis"], "value": r["value"]}
    for k in ("unit", "scale", "currency"):
        if r.get(k) is not None:
            out[k] = r[k]
    out["doc_id"] = r["doc_id"]
    if r.get("source_kind"):
        out["source_kind"] = r["source_kind"]
        out["source_tier"] = r["source_tier"]
        if r["source_tier"] == 1:
            out["said"] = "said on a call, in a note or in an email, not stated in a document: check it"
    out["locator"] = loc
    if r.get("document_version_id"):
        out["version_id"] = r["document_version_id"]
    if r.get("doc_as_of"):
        out["doc_as_of"] = r["doc_as_of"]
    if r.get("quote"):
        out["quote"] = str(r["quote"])[:QUOTE_CHARS]
    out["obs_id"] = r["obs_id"]
    if r.get("superseded_by"):
        out["superseded_by"] = r["superseded_by"]
    if conflict:
        out["conflict"] = True
    return out


# ── sql ─────────────────────────────────────────────────────────────────────────────────────

class _Guard:
    """The authorizer: SELECT only; base tables and functions only on behalf of our internal views;
    xt_* tables; allowlisted functions. Records what was read."""

    def __init__(self, prefix: str):
        self.prefix = prefix
        self.denied: Optional[str] = None
        self.views: Set[str] = set()
        self.xt: Set[str] = set()
        self.xt_cols: Dict[str, Set[str]] = {}

    def __call__(self, action, arg1, arg2, dbname, source):
        from ..tabular.sql import ALLOWED_FUNCTIONS
        ours = bool(source) and source.startswith(self.prefix)
        if action == sqlite3.SQLITE_SELECT:
            if source in VIEWS:                   # a statement over our view (even column-less)
                self.views.add(source)
            return sqlite3.SQLITE_OK
        if action == sqlite3.SQLITE_READ:
            if dbname == "temp" and arg1 in VIEWS:
                self.views.add(arg1)
                return sqlite3.SQLITE_OK
            if dbname == "temp" and arg1 and arg1.startswith(self.prefix):
                return sqlite3.SQLITE_OK          # a public view reading its internal one
            if ours:                              # a base table read on behalf of our view
                return sqlite3.SQLITE_OK
            if arg2 == "" and not source and arg1 in _VIEW_BASES and self.views:
                # count(*) / SELECT 1 over a view reads NO column: SQLite then names the base
                # table with an empty column and no view. Only a row count, which the views
                # expose anyway, and only when the statement reads one of our views.
                return sqlite3.SQLITE_OK
            if arg1 and arg1.startswith("xt_") and dbname in (None, "main"):
                self.xt.add(arg1)
                if arg2 and arg2 != "_row":
                    self.xt_cols.setdefault(arg1, set()).add(arg2)
                return sqlite3.SQLITE_OK
            self.denied = (f"reading {arg1!r} is not allowed — query the views "
                           f"({', '.join(VIEWS)}) or xt_* tables")
            return sqlite3.SQLITE_DENY
        if action == sqlite3.SQLITE_FUNCTION:
            if ours or (arg2 or "").lower() in ALLOWED_FUNCTIONS:
                return sqlite3.SQLITE_OK
            self.denied = f"function {arg2!r} is not allowed"
            return sqlite3.SQLITE_DENY
        self.denied = "only a plain SELECT over the figures / documents / entities / tables views " \
                      "and xt_* tables is allowed"
        return sqlite3.SQLITE_DENY


def _execute(conn, sql: str, params, limit: int, prefix: str):
    from ..tabular.sql import TableQueryError, _max_steps
    guard = _Guard(prefix)
    steps, cap = [0], _max_steps()
    end = time.monotonic() + _max_seconds()
    timed_out = [False]

    def progress():
        steps[0] += 1
        if steps[0] > cap:
            return 1
        if time.monotonic() > end:
            timed_out[0] = True
            return 1
        return 0

    conn.set_authorizer(guard)
    conn.set_progress_handler(progress, 1000)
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
            if "no such table" in str(e):
                raise TableQueryError("this memory has no such data yet", "no_data")
            raise TableQueryError(f"SQL error: {scrub(e, prefix)}")
        except sqlite3.Warning as e:
            raise TableQueryError(str(e))
        except (sqlite3.ProgrammingError, ValueError, OverflowError) as e:
            raise TableQueryError(f"bad parameters: {e}")
        cols = [d[0] for d in (cur.description or [])]
    finally:
        conn.set_authorizer(None)
        conn.set_progress_handler(None, 0)
    return cols, rows[:limit], len(rows) > limit, guard


_CLAUSE_END = ("WHERE", "GROUP", "HAVING", "ORDER", "LIMIT", "WINDOW")
_AGG_RE = re.compile(r"\b(sum|avg|count|min|max|total|group_concat)\s*\(", re.I)
_SUBQ_RE = re.compile(r"\(\s*(SELECT|WITH|VALUES)\b", re.I)
_FROM_ITEM = re.compile(r'^\s*"?([A-Za-z_][A-Za-z0-9_]*)"?(?:\s+(?:AS\s+)?"?([A-Za-z_][A-Za-z0-9_]*)"?)?'
                        r'(?:\s+(?:ON|USING)\b.*)?\s*$', re.I | re.S)
_JOIN_WORDS = {"NATURAL", "LEFT", "RIGHT", "FULL", "OUTER", "INNER", "CROSS"}
_NOT_ALIAS = _JOIN_WORDS | set(_CLAUSE_END) | {"ON", "USING", "JOIN"}
_SEP = "\x1f"                       # group_concat separator: ids may hold commas
CITES_PER_ROW = 25
LINEAGE_CAP = 2000                  # input ids looked at per result row


def _split_from(text: str) -> Optional[List[str]]:
    """The FROM clause's items (`name [AS alias] [ON ... | USING (...)]`), split at top-level commas
    and JOINs; None for a shape we do not trace."""
    from ..tabular.sql import _top_level
    cuts: List[Tuple[int, int]] = []
    words = _top_level(text)
    for o, w in words:
        if w == "JOIN":
            cuts.append((o, o + 4))
    depth, i, n = 0, 0, len(text)
    while i < n:
        c = text[i]
        if c in ("'", '"', "`", "["):
            close = "]" if c == "[" else c
            j = i + 1
            while j < n and text[j] != close:
                j += 1
            i = j + 1
            continue
        if c == "(":
            depth += 1
        elif c == ")":
            depth -= 1
        elif c == "," and depth == 0:
            cuts.append((i, i + 1))
        i += 1
    items, start = [], 0
    for a, b in sorted(cuts):
        items.append(text[start:a])
        start = b
    items.append(text[start:])
    out = []
    for it in items:
        ws = it.split()
        while ws and ws[-1].upper() in _JOIN_WORDS:     # "figures f LEFT" -> "figures f"
            ws.pop()
        if not ws:
            return None
        out.append(" ".join(ws))
    return out


def _lineage_plan(sql: str, ncols: int) -> Optional[Dict[str, Any]]:
    """How to trace each result row back to the source rows behind it, or None when the statement's
    shape cannot be traced (it is then DERIVED: its cells are not cited).

    Traced shapes: one SELECT (no WITH, no compound) over views and xt_* tables, joined or not, with
    optional WHERE / GROUP BY / HAVING / ORDER BY / LIMIT, and DISTINCT without LIMIT. Subqueries
    may only filter (WHERE / HAVING): a subquery in the select list, FROM, GROUP BY or ORDER BY
    can put a value from elsewhere into a row, so it makes the statement derived. The plan re-runs
    the statement with one extra column per source (its id, or group_concat of ids for an
    aggregate), and the caller accepts it only if the original columns come back identical."""
    from ..tabular.sql import _top_level
    words = _top_level(sql)
    kws = [w for _o, w in words]
    if not kws or kws[0] != "SELECT" or any(w in ("UNION", "INTERSECT", "EXCEPT", "WITH", "VALUES")
                                            for w in kws):
        return None
    froms = [o for o, w in words if w == "FROM"]
    if len(froms) != 1:
        return None
    f = froms[0]
    distinct = len(kws) > 1 and kws[1] == "DISTINCT"
    if distinct and ("LIMIT" in kws or "GROUP" in kws):
        return None
    marks = [(o, w) for o, w in words if o > f and w in _CLAUSE_END]
    spans = [("SELECT", 0, f), ("FROM", f, marks[0][0] if marks else len(sql))]
    for k, (o, w) in enumerate(marks):
        spans.append((w, o, marks[k + 1][0] if k + 1 < len(marks) else len(sql)))
    for w, a, b in spans:
        if w not in ("WHERE", "HAVING") and _SUBQ_RE.search(sql[a:b] if w != "SELECT"
                                                            else sql[len("SELECT"):b]):
            return None
    items = _split_from(sql[f + 4:spans[1][2]])
    if not items:
        return None
    sources: List[Tuple[str, str, str]] = []        # (kind, name, column reference)
    for it in items:
        m = _FROM_ITEM.match(it)
        if not m:
            return None
        name = m.group(1)
        alias = m.group(2) or ""
        if alias.upper() in _NOT_ALIAS:
            alias = ""
        ref = f'"{alias or name}"'
        if name.lower() in _LINEAGE_ID:
            if name.lower() in ("entities", "names"):
                continue                              # a node or a name, not a source
            sources.append(("view", name.lower(), f'{ref}."{_LINEAGE_ID[name.lower()]}"'))
        elif name.lower().startswith("xt_"):
            sources.append(("xt", name, f'{ref}."_row"'))
        else:
            return None
    aggregate = "GROUP" in kws or "HAVING" in kws or bool(_AGG_RE.search(sql[len("SELECT"):f]))
    if distinct:
        aggregate = True
    extras = []
    for k, (_kind, _name, ref) in enumerate(sources):
        col = f'"__cg_l{k}"'
        extras.append(f"group_concat({ref}, '{_SEP}') AS {col}" if aggregate else f"{ref} AS {col}")
    if not extras:
        return {"sql": None, "sources": [], "aggregate": aggregate}
    head = sql[:f].rstrip()
    body = sql[f:]
    if distinct:                                       # DISTINCT a, b == GROUP BY a, b
        head = re.sub(r"^\s*SELECT\s+DISTINCT\b", "SELECT", head, count=1, flags=re.I)
        order = next((o for o, w in marks if w == "ORDER"), None)
        body_from, tail = (body, "") if order is None else (sql[f:order], sql[order:])
        groups = ", ".join(str(k + 1) for k in range(ncols))
        body = body_from.rstrip() + f" GROUP BY {groups} " + tail
    return {"sql": head + ", " + ", ".join(extras) + " " + body, "sources": sources,
            "distinct": distinct, "aggregate": aggregate}


def _cites_for(conn, view: str, ids: Sequence[str], cap: int) -> List[Dict[str, Any]]:
    ids = list(dict.fromkeys(i for i in ids if i))[:cap]
    if not ids:
        return []
    marks = ",".join("?" * len(ids))
    if view in ("figures", "figures_history"):
        q = (f"SELECT doc_id, locator, version_id, period, basis, measure, obs_id FROM {view} "
             f"WHERE obs_id IN ({marks}) ORDER BY obs_id")
        return [{"doc_id": r[0], "locator": r[1], "version_id": r[2], "period": r[3],
                 "basis": r[4], "measure": r[5], "obs_id": r[6]} for r in conn.execute(q, ids)]
    if view == "documents":
        return [{"doc_id": r[0]} for r in conn.execute(
            f"SELECT doc_id FROM documents WHERE doc_id IN ({marks}) ORDER BY doc_id", ids)]
    if view == "tables":
        return [{"doc_id": r[0], "locator": r[1], "version_id": r[2]} for r in conn.execute(
            f"SELECT doc_id, COALESCE(sheet, title), version_id FROM tables "
            f"WHERE sql_name IN ({marks}) ORDER BY sql_name", ids)]
    return []


def _xt_cites(conn, table: str, rows: Sequence[Any], cols: Sequence[str], cap: int
              ) -> List[Dict[str, Any]]:
    from ..tabular import sql as _ts
    idx = []
    for r in rows:
        try:
            idx.append(int(r))
        except (TypeError, ValueError):
            continue
    cells = _ts._cite(conn, table, sorted(set(idx))[:cap], list(cols)) if idx and cols else []
    out, seen = [], set()
    for c in cells:
        key = (c.get("doc_id"), c.get("cell"))
        if c.get("doc_id") and key not in seen:
            seen.add(key)
            out.append({"doc_id": c["doc_id"], "locator": c.get("cell"),
                        **({"version_id": c["document_version_id"]}
                           if c.get("document_version_id") else {})})
        if len(out) >= cap:
            break
    return out


def _trace(conn, body: str, bind: Any, lim: int, prefix: str, cols: List[str], rows: List[tuple],
           guard: "_Guard") -> Optional[Tuple[List[Tuple[List[Dict[str, Any]], int]], bool]]:
    """([(cites, number of input rows)] per result row, aggregate?), or None when the lineage is
    not proven (the rows are then derived)."""
    plan = _lineage_plan(body, len(cols))
    if plan is None:
        return None
    if plan["sql"] is None:                          # reads only entities: nothing to cite
        return [([], 0) for _ in rows], plan["aggregate"]
    q = plan["sql"]
    from ..tabular.sql import TableQueryError
    try:
        acols, arows, _t, _g = _execute(conn, q, bind, max(lim, len(rows)), prefix)
    except TableQueryError:
        return None
    k = len(plan["sources"])
    if acols[:-k] != cols or len(arows) != len(rows):
        return None
    if plan["distinct"]:
        by = {tuple(a[:-k]): a for a in arows}
        if len(by) != len(arows) or any(tuple(r) not in by for r in rows):
            return None
        arows = [by[tuple(r)] for r in rows]
    elif not all(tuple(a[:-k]) == tuple(r) for a, r in zip(arows, rows)):
        return None
    out = []
    for a in arows:
        cites: List[Dict[str, Any]] = []
        n_in = 0
        for j, (kind, name, _ref) in enumerate(plan["sources"]):
            v = a[len(cols) + j]
            ids = [] if v is None else list(dict.fromkeys(
                x for x in str(v).split(_SEP) if x)) if isinstance(v, str) else [v]
            n_in = max(n_in, len(ids))
            room = CITES_PER_ROW - len(cites)
            if room <= 0:
                continue
            if kind == "view":
                cites += _cites_for(conn, name, [str(x) for x in ids[:LINEAGE_CAP]], room)
            else:
                cites += _xt_cites(conn, name, ids[:LINEAGE_CAP], sorted(guard.xt_cols.get(name, ())),
                                   room)
        out.append((cites, n_in))
    return out, plan["aggregate"]


def sql(store, query: str, params: Any = None, limit: Optional[int] = None) -> Dict[str, Any]:
    from ..tabular.sql import TableQueryError, check_statement
    if not _supported(store):
        return {"error": "sql needs the embedded (SQLite) backend", "code": "unsupported_backend"}
    lim = _clip_limit(limit, DEFAULT_ROWS, SQL_ROWS)
    try:
        body = check_statement(query)
    except TableQueryError as exc:
        return {"error": str(exc), "code": exc.code}
    if params is None:
        bind: Any = ()
    elif isinstance(params, list):
        bind = tuple(params)
    elif isinstance(params, dict):
        bind = dict(params)
    else:
        return {"error": "params must be a list (for ?) or an object (for :name)",
                "code": "invalid_request"}
    for v in (bind.values() if isinstance(bind, dict) else bind):
        if not (v is None or isinstance(v, (str, int, float, bool))):
            return {"error": "params must be strings, numbers, booleans or null",
                    "code": "invalid_request"}
    try:
        _ensure(store)
        conn, prefix = _open(store)
    except sqlite3.DatabaseError as exc:
        return {"error": f"sql unavailable: {type(exc).__name__}", "code": "unavailable"}
    try:
        try:
            cols, rows, truncated, guard = _execute(conn, body, bind, lim, prefix)
        except TableQueryError as exc:
            return {"error": str(exc), "code": exc.code}
        if guard.xt and not guard.views:
            xt = _xt_result(conn, body, bind, lim, prefix)
            if "error" in xt or xt.get("lineage") in ("exact", "none"):
                return xt                    # the tables engine's exact cell lineage
        traced = _trace(conn, body, bind, lim, prefix, cols, rows, guard) if rows else None
        out_rows: List[Dict[str, Any]] = []
        uncited = 0
        for i, r in enumerate(rows):
            row = {c: r[j] for j, c in enumerate(cols)} if len(set(cols)) == len(cols) \
                else {f"{c}_{j}": r[j] for j, c in enumerate(cols)}
            if traced is not None:
                cites, n_in = traced[0][i]
                row["_cites"] = cites
                if traced[1]:
                    row["_inputs"] = n_in            # the rows an aggregate was computed from
                if not cites:
                    uncited += 1
            else:
                row["_cites"] = []
                row["_derived"] = True
                uncited += 1
            out_rows.append(row)
        lineage = "none" if not rows else ("exact" if traced is not None else "derived")
        res: Dict[str, Any] = {"columns": cols, "rows": out_rows, "row_count": len(out_rows),
                               "truncated": truncated,
                               "reads": sorted(guard.views) + sorted(guard.xt),
                               "lineage": lineage}
        if lineage == "derived":
            res["derived"] = len(out_rows)
            res["warning"] = ("derived: these values are computed by a statement shape whose "
                              "sources cannot be traced (a CTE, a compound SELECT, a subquery in "
                              "the select list / FROM / GROUP BY / ORDER BY, or DISTINCT with "
                              "LIMIT), so they are NOT cited. Rewrite it over the views with "
                              "joins, WHERE and GROUP BY to get citations.")
        elif uncited:
            res["uncited"] = uncited
            res["warning"] = "some rows have no source document (entities are nodes, not sources)"
        if any("_cites" in r and len(r["_cites"]) >= CITES_PER_ROW for r in out_rows):
            res["cites_note"] = (f"_cites is capped at {CITES_PER_ROW} per row; _inputs is the "
                                 "number of source rows behind an aggregate")
        return res
    finally:
        conn.close()


def _xt_result(conn, body: str, bind: Any, lim: int, prefix: str) -> Dict[str, Any]:
    """A query over xt_* tables only: the tables tool's engine (exact cell lineage for the one-table
    shape), its rows reshaped to objects with `_cites` [{doc_id, locator}]."""
    from ..tabular import service as _tsv
    from ..tabular import sql as _ts
    try:
        res = _ts.run(body, conn=conn, limit=lim, params=bind)
        _tsv._add_ranges(conn, res)
    except _ts.TableQueryError as exc:
        return {"error": scrub(str(exc), prefix), "code": exc.code}
    cols = res["columns"]
    unique = len(set(cols)) == len(cols)
    sources = res.get("sources") or []
    out_rows: List[Dict[str, Any]] = []
    uncited = 0
    for r in res["rows"]:
        vals = r["values"]
        row = {c: vals[j] for j, c in enumerate(cols)} if unique \
            else {f"{c}_{j}": vals[j] for j, c in enumerate(cols)}
        cites: List[Dict[str, Any]] = []
        seen: Set[Tuple[Any, Any]] = set()
        for c in r.get("citations") or []:
            key = (c.get("doc_id"), c.get("cell"))
            if c.get("doc_id") and key not in seen:
                seen.add(key)
                cites.append({"doc_id": c["doc_id"], "locator": c.get("cell"),
                              **({"version_id": c["document_version_id"]}
                                 if c.get("document_version_id") else {})})
            if len(cites) >= 8:
                break
        if not cites:
            cites = [{"doc_id": s["doc_id"], "locator": s.get("sheet") or s.get("range")}
                     for s in sources[:3]]
        if r.get("cells"):
            row["_ranges"] = r["cells"][:6]
        if not cites:
            uncited += 1
        row["_cites"] = cites
        out_rows.append(row)
    out: Dict[str, Any] = {"columns": cols, "rows": out_rows, "row_count": len(out_rows),
                           "truncated": res.get("truncated", False),
                           "reads": sorted(res.get("tables") or []),
                           "lineage": res.get("lineage", "none"),
                           "sources": [{k: s.get(k) for k in ("table", "doc_id", "sheet", "range")}
                                       for s in sources]}
    if res.get("warning"):
        out["warning"] = res["warning"]
    if uncited:
        out["uncited"] = uncited
    return out
