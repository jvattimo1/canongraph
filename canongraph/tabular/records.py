"""Table RECORDS (Graph Build 2.0, B3): the rows of a business export, queryable and exact, that are
NOT graph nodes.

A pipeline export, an invoice list, a contract schedule or a census is made of rows. Each row is a
RECORD: it has a key (an opportunity name, an invoice number), typed LINKS to the things it
references (account, owner, partner, product, stage, loss reason, region ...), a PERIOD and numeric
VALUES (ARR, amount, weighted amount). Nothing about a record needs a graph node: "opportunities by
partner in sector X, with their loss reasons" is a filter and a sum over records, answered exactly
(a later query tool reads `find_records` / `aggregate_records`), while the graph keeps only the
entities that matter (customers, suppliers, resellers, people with roles — tabular/expand.py).

The `table_records` event carries every record of ONE document version's tables, as the expansion
(tabular/expand.py) produced them under the mapping in force:

    {"doc_id", "document_version_id", "source", "extractor",
     "tables": [{"sql_name", "sheet", "title", "signature", "spec_source", "record_column",
                 "records": [{"row": int, "src_row": int, "cell": "Sheet!A12", "key": str|null,
                              "identity": str, "period": str|null,
                              "span": [char_start, char_end] | null,
                              "fields": {"<column label>": value},
                              "links": [{"role", "rel", "type", "name", "column"}],
                              "values": [{"column", "measure", "value", "unit", "scale"}]}]}]}

It is materialized into `table_record` (one row per record), `table_record_link` and
`table_record_value`, created lazily (no numbered migration) as a PURE FOLD of the event: an event
replaces everything its document had before, so a full replay and an incremental apply agree, and a
redacted document's records go with its events.

Identity across sheets and files: two records with the same `identity` (the record column's value,
else the entity tuple + period) are one thing. Rows of a newer member of the same document family
supersede the older one (A2 families, the same order observations use); the read drops superseded
records by default and collapses the rest to the latest reading.
"""
from __future__ import annotations

import hashlib
import json
import sqlite3
from typing import Any, Dict, Iterable, List, Optional, Sequence, Tuple

KIND = "table_records"

RECORD_DDL = (
    "CREATE TABLE IF NOT EXISTS table_record ("
    " record_id TEXT PRIMARY KEY, doc_id TEXT NOT NULL, document_version_id TEXT,"
    " sql_name TEXT NOT NULL, sheet TEXT, row_idx INTEGER NOT NULL, src_row INTEGER, cell TEXT,"
    " identity TEXT NOT NULL, rkey TEXT, period TEXT, fields TEXT NOT NULL,"
    " char_start INTEGER, char_end INTEGER, extractor TEXT, signature TEXT, seq INTEGER NOT NULL)")
LINK_DDL = (
    "CREATE TABLE IF NOT EXISTS table_record_link ("
    " record_id TEXT NOT NULL, ord INTEGER NOT NULL, role TEXT NOT NULL, rel TEXT,"
    " target_type TEXT, target_name TEXT NOT NULL, target_key TEXT NOT NULL, column_label TEXT,"
    " PRIMARY KEY (record_id, ord))")
VALUE_DDL = (
    "CREATE TABLE IF NOT EXISTS table_record_value ("
    " record_id TEXT NOT NULL, ord INTEGER NOT NULL, column_label TEXT, measure TEXT,"
    " value REAL NOT NULL, unit TEXT, scale TEXT, PRIMARY KEY (record_id, ord))")
INDEXES = (
    "CREATE INDEX IF NOT EXISTS table_record_by_doc ON table_record (doc_id)",
    "CREATE INDEX IF NOT EXISTS table_record_identity ON table_record (identity)",
    "CREATE INDEX IF NOT EXISTS table_record_link_target ON table_record_link "
    "(target_type, target_key, role)",
    "CREATE INDEX IF NOT EXISTS table_record_link_role ON table_record_link (role, target_key)",
    "CREATE INDEX IF NOT EXISTS table_record_value_m ON table_record_value (measure)",
    "CREATE INDEX IF NOT EXISTS table_record_by_table ON table_record (sql_name)")
STATE_DDL = ("CREATE TABLE IF NOT EXISTS table_record_doc ("
             " doc_id TEXT PRIMARY KEY, digest TEXT NOT NULL, n INTEGER NOT NULL)")

MAX_FIELDS = 80
MAX_FIELD_CHARS = 400


def ensure_schema(conn) -> None:
    for ddl in (RECORD_DDL, LINK_DDL, VALUE_DDL, STATE_DDL, *INDEXES):
        conn.execute(ddl)


def reset(conn) -> None:
    ensure_schema(conn)
    for t in ("table_record", "table_record_link", "table_record_value", "table_record_doc"):
        conn.execute(f"DELETE FROM {t}")


def _drop_doc(conn, doc_id: str) -> None:
    ids = [r[0] for r in conn.execute("SELECT record_id FROM table_record WHERE doc_id=?",
                                      (doc_id,)).fetchall()]
    for i in range(0, len(ids), 500):
        part = ids[i:i + 500]
        q = ",".join("?" for _ in part)
        conn.execute(f"DELETE FROM table_record_link WHERE record_id IN ({q})", part)
        conn.execute(f"DELETE FROM table_record_value WHERE record_id IN ({q})", part)
    conn.execute("DELETE FROM table_record WHERE doc_id=?", (doc_id,))
    conn.execute("DELETE FROM table_record_doc WHERE doc_id=?", (doc_id,))


def digest_of(payload: Dict[str, Any]) -> str:
    """A content digest of what the records say (not of ids or versions): equal digests mean a
    re-run changed nothing, so the writer appends no new event."""
    body = [[t.get("sql_name"), t.get("signature"), t.get("records")]
            for t in payload.get("tables") or []]
    return hashlib.sha256(json.dumps(body, sort_keys=True, default=str).encode()).hexdigest()[:24]


# ── the event ───────────────────────────────────────────────────────────────────────────────

def _s(x: Any, what: str, required: bool = True) -> None:
    if x is None and not required:
        return
    if not isinstance(x, str) or (required and not x.strip()):
        raise ValueError(f"table_records: {what} must be a non-empty string")


def validate_payload(payload: Any) -> None:
    if not isinstance(payload, dict):
        raise ValueError("table_records payload must be an object")
    _s(payload.get("doc_id"), "doc_id")
    tabs = payload.get("tables")
    if not isinstance(tabs, list):
        raise ValueError("table_records requires payload.tables (a list)")
    for t in tabs:
        if not isinstance(t, dict):
            raise ValueError("table_records: each table must be an object")
        _s(t.get("sql_name"), "sql_name")
        recs = t.get("records")
        if not isinstance(recs, list):
            raise ValueError("table_records: a table needs records (a list)")
        for r in recs:
            if not isinstance(r, dict) or not isinstance(r.get("row"), int) or r["row"] < 1:
                raise ValueError("table_records: a record needs its 1-based row")
            _s(r.get("identity"), "identity")
            if not isinstance(r.get("fields", {}), dict):
                raise ValueError("table_records: fields must be an object")
            for ln in r.get("links") or []:
                if not isinstance(ln, dict) or not ln.get("role") or not str(ln.get("name") or "").strip():
                    raise ValueError("table_records: a link needs a role and a name")
            for v in r.get("values") or []:
                x = v.get("value") if isinstance(v, dict) else None
                if isinstance(x, bool) or not isinstance(x, (int, float)) or x != x \
                        or x in (float("inf"), float("-inf")):
                    raise ValueError("table_records: a value must be a finite number")
            sp = r.get("span")
            if sp is not None and not (isinstance(sp, list) and len(sp) == 2
                                       and all(isinstance(i, int) and i >= 0 for i in sp)):
                raise ValueError("table_records: span must be [char_start, char_end]")


def record_id(doc_id: str, sql_name: str, row: int) -> str:
    return hashlib.sha256(f"{doc_id}\x1f{sql_name}\x1f{row}".encode()).hexdigest()[:20]


def key_of(name: Any) -> str:
    return " ".join(str(name or "").split()).casefold()


def apply(conn, payload: Dict[str, Any], seq: int = 0) -> None:
    """Materialize one `table_records` event: replaces everything its document had."""
    ensure_schema(conn)
    doc_id = payload["doc_id"]
    _drop_doc(conn, doc_id)
    dvid = payload.get("document_version_id")
    n = 0
    for t in payload.get("tables") or []:
        for r in t.get("records") or []:
            rid = record_id(doc_id, t["sql_name"], r["row"])
            sp = r.get("span") or [None, None]
            fields = {str(k)[:80]: (v if not isinstance(v, str) else v[:MAX_FIELD_CHARS])
                      for k, v in list((r.get("fields") or {}).items())[:MAX_FIELDS]}
            conn.execute(
                "INSERT OR REPLACE INTO table_record (record_id, doc_id, document_version_id,"
                " sql_name, sheet, row_idx, src_row, cell, identity, rkey, period, fields,"
                " char_start, char_end, extractor, signature, seq) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                (rid, doc_id, dvid, t["sql_name"], t.get("sheet"), r["row"], r.get("src_row"),
                 r.get("cell"), r["identity"], r.get("key"), r.get("period"),
                 json.dumps(fields, sort_keys=True, default=str), sp[0], sp[1],
                 payload.get("extractor"), t.get("signature"), seq))
            for i, ln in enumerate(r.get("links") or []):
                conn.execute("INSERT OR REPLACE INTO table_record_link VALUES (?,?,?,?,?,?,?,?)",
                             (rid, i, ln["role"], ln.get("rel"), ln.get("type"),
                              str(ln["name"]), key_of(ln["name"]), ln.get("column")))
            for i, v in enumerate(r.get("values") or []):
                conn.execute("INSERT OR REPLACE INTO table_record_value VALUES (?,?,?,?,?,?,?)",
                             (rid, i, v.get("column"), v.get("measure"), float(v["value"]),
                              v.get("unit"), None if v.get("scale") is None else str(v["scale"])))
            n += 1
    conn.execute("INSERT OR REPLACE INTO table_record_doc VALUES (?,?,?)",
                 (doc_id, digest_of(payload), n))


def _validate(store, entity_type, entity_key, payload) -> None:
    validate_payload(payload)


def _apply(store, cursor, ev, ctx) -> None:
    if not isinstance(cursor, sqlite3.Connection):
        return                      # the frozen server backend has no table projection
    apply(cursor, ev["payload"], int(ev.get("event_id") or 0))


def register_kind() -> None:
    from ..backends.kinds import KindHandler, register
    register(KindHandler(KIND, _validate, is_marker=False, forces_full_replay=False,
                         materializes=True, apply=_apply))


# ── the writer ──────────────────────────────────────────────────────────────────────────────

def supported(store) -> bool:
    return isinstance(getattr(store, "_conn", None), sqlite3.Connection)


def current_digest(store, doc_id: str) -> Optional[str]:
    if not supported(store):
        return None
    with store._lock:
        ensure_schema(store._conn)
        r = store._conn.execute("SELECT digest FROM table_record_doc WHERE doc_id=?",
                                (doc_id,)).fetchone()
    return r[0] if r else None


def write_records(store, payload: Dict[str, Any], materialize: bool = True) -> Optional[int]:
    """Append the `table_records` event of one document (the caller holds the write lock). Returns
    the event id, or None when the document's records already say exactly this (a re-run) or when
    there is nothing to say and nothing to clear."""
    if not supported(store):
        return None
    have = current_digest(store, payload["doc_id"])
    if have == digest_of(payload):
        return None                             # a re-run that says exactly what is there
    if have is None and not any((t.get("records") for t in payload.get("tables") or [])):
        return None                             # nothing before, nothing now
    ev = {"kind": KIND, "payload": payload}
    eid = store.append_events([ev])[0]
    if materialize:
        store.apply_incremental()
    return eid


# ── reads ───────────────────────────────────────────────────────────────────────────────────

# A column that names more than this many distinct things (an analytics dump's customer column,
# a whitespace grid, a customer master of thousands) is a DATASET column: its links stay queryable
# records, but it admits nothing to the spine and is no evidence of recurrence. The same bound as
# the expansion's "a short list admits all of it" (mapspec.ADMISSION_ALL_MAX): a column short enough
# to be read as a list of things that matter. (L1 fix: on a real room the backfill admitted ~3,700
# organizations because a 222k-row workbook names nearly every customer twice.)
LINK_COLUMN_MAX = 60


def linked_names(store, caps: Optional[Dict[str, int]] = None) -> Dict[Tuple[str, str], set]:
    """{(type, case-folded name): {doc_id, ...}} — which documents' records link to each thing
    through a column that is not a dataset column (`LINK_COLUMN_MAX`), read in one scan and cached
    on the store until a document's records change. `caps` (G1): {type: cap} where a topology raises
    the dataset-column bound for that type (spine.admit_cap); the others keep `LINK_COLUMN_MAX`. It answers both the expansion's "named by
    another document's tables" filing and the spine's table door (spine.py)."""
    if not supported(store):
        return {}
    with store._lock:
        ensure_schema(store._conn)
        sig = tuple(store._conn.execute(
            "SELECT COUNT(*), COALESCE(MAX(rowid), 0), COALESCE(SUM(n), 0) FROM table_record_doc").fetchone())
        caps = {k: int(v) for k, v in (caps or {}).items() if int(v) > LINK_COLUMN_MAX}
        sig = (sig, tuple(sorted(caps.items())))
        hit = getattr(store, "_cg_linked_names", None)
        if hit is not None and hit[0] == sig:
            return hit[1]
        out: Dict[Tuple[str, str], set] = {}
        top = max([LINK_COLUMN_MAX, *caps.values()])
        for t, k, d, n in store._conn.execute(
                "WITH col AS (SELECT r.doc_id AS d, r.sql_name AS s, COALESCE(l.column_label, l.role) AS c, "
                "COUNT(DISTINCT l.target_key) AS n "
                "FROM table_record_link l JOIN table_record r ON r.record_id = l.record_id "
                "GROUP BY 1, 2, 3 HAVING COUNT(DISTINCT l.target_key) <= ?) "
                "SELECT DISTINCT l.target_type, l.target_key, r.doc_id, col.n FROM table_record_link l "
                "JOIN table_record r ON r.record_id = l.record_id JOIN col ON col.d = r.doc_id "
                "AND col.s = r.sql_name AND col.c = COALESCE(l.column_label, l.role)",
                (top,)):
            if n <= caps.get(t, LINK_COLUMN_MAX):
                out.setdefault((t, k), set()).add(d)
    try:
        store._cg_linked_names = (sig, out)
    except Exception:  # noqa: BLE001
        pass
    return out


def _live_ids(conn, rows: List[Dict[str, Any]], store=None, resolver=None) -> set:
    """Record ids that stand: for each identity, a record of a strictly newer family member
    retires those of older members of that family. Records of unrelated documents with the same
    identity all stand (`collapse` decides what to show). Linear: one family lookup per document,
    one pass per identity group."""
    if resolver is None and store is not None:
        from ..observations import store as OT
        resolver = OT.resolver_for(store, conn)
    if resolver is None:
        return {r["record_id"] for r in rows}
    fam_cache: Dict[str, Any] = {}

    def fam(d):
        if d not in fam_cache:
            fam_cache[d] = resolver.family(d)
        return fam_cache[d]
    by_ident: Dict[str, List[Dict[str, Any]]] = {}
    for r in rows:
        by_ident.setdefault(r["identity"], []).append(r)
    dead = set()
    # rows with no record key ("rec:|...", "row:...") cannot be matched one by one across exports:
    # a strictly newer family member holding records of the same table layout (signature)
    # replaces ALL of an older member's keyless records of that layout
    newest: Dict[Tuple[Any, Any], Any] = {}
    keyless = [r for r in rows if _keyless(r["identity"]) and r.get("signature") is not None]
    for r in keyless:
        f = fam(r["doc_id"])
        if f:
            k = (f[0], r["signature"])
            if k not in newest or f[1] > newest[k]:
                newest[k] = f[1]
    for r in keyless:
        f = fam(r["doc_id"])
        if f and f[1] < newest[(f[0], r["signature"])]:
            dead.add(r["record_id"])
    for grp in by_ident.values():
        if len(grp) < 2 or len({r["doc_id"] for r in grp}) < 2:
            continue
        top: Dict[Any, Any] = {}                     # family -> its newest rank in this group
        for r in grp:
            f = fam(r["doc_id"])
            if f and (f[0] not in top or f[1] > top[f[0]]):
                top[f[0]] = f[1]
        for r in grp:
            f = fam(r["doc_id"])
            if f and f[1] < top[f[0]]:
                dead.add(r["record_id"])
    return {r["record_id"] for r in rows} - dead


def _keyless(identity: str) -> bool:
    return identity.startswith(("rec:|", "row:"))


def _standing(rows: List[Dict[str, Any]], live: set, collapse: bool) -> List[Dict[str, Any]]:
    """The live rows, in order; with `collapse`, one identity is read from ONE document only (the
    first in `rows`' order: the latest filed). Records of one document are never folded together:
    two rows of one export that share an identity are two records."""
    out: List[Dict[str, Any]] = []
    owner: Dict[str, str] = {}
    for r in rows:
        if r["record_id"] not in live:
            continue
        if collapse:
            d = owner.setdefault(r["identity"], r["doc_id"])
            if d != r["doc_id"]:
                continue
        out.append(r)
    return out


def _in_chunks(conn, sql: str, ids: Sequence[str], extra: Sequence[Any] = (), size: int = 900):
    """`sql` has one `{q}` placeholder for an IN list (its other parameters, `extra`, come after
    it); run it over `ids` in chunks."""
    for i in range(0, len(ids), size):
        part = list(ids[i:i + size])
        yield from conn.execute(sql.format(q=",".join("?" for _ in part)), part + list(extra))


def _where_filters(filters: Sequence[Dict[str, Any]]):
    """SQL for the filters of `find_records`. A filter is one of:
        {"role": "partner", "name": "Acme"}            a link of that role to that name (exact,
                                                       case-folded); "name" may be a list; "contains"
                                                       does a substring match instead
        {"type": "organization", "name": ...}          a link to a thing of that type
        {"field": "Sector", "equals": "Energy"}        a column's value (case-insensitive);
                                                       "equals" may be a list; "contains" for substring
        {"measure": "arr", "min": 1000, "max": ...}    a value range
        {"period": "2026-03"}                          the record's period (prefix match)"""
    sql, args = [], []
    for f in filters or []:
        if f.get("sql_names"):          # the query tool: only these tables' records
            names = [str(n) for n in f["sql_names"]]
            sql.append("r.sql_name IN (" + ",".join("?" for _ in names) + ")")
            args += names
        elif f.get("field_any_token"):  # the query tool: a SUPERSET prefilter, the exact test runs later
            # `field_any_token` is every SPELLING of the field in the tables read (a label may be
            # "Source Banker" in one export and "Source_Banker" in the next); a cell that holds a
            # non-ASCII character always passes (SQLite folds case for ASCII only)
            toks = [str(t).lower() for t in f["tokens"]]
            keys = f["field_any_token"]
            keys = [keys] if isinstance(keys, str) else list(keys)
            sql.append("EXISTS (SELECT 1 FROM json_each(r.fields) j WHERE j.key IN ("
                       + ",".join("?" for _ in keys) + ") AND ("
                       + " OR ".join("instr(lower(CAST(j.value AS TEXT)), ?) > 0" for _ in toks)
                       + " OR CAST(j.value AS TEXT) GLOB '*[^ -~]*'))")
            args += [str(k) for k in keys] + toks
        elif f.get("role") or f.get("type") or (f.get("name") is not None and not f.get("field")):
            cond, a = [], []
            if f.get("role"):
                cond.append("l.role = ?")
                a.append(str(f["role"]))
            if f.get("type"):
                cond.append("l.target_type = ?")
                a.append(str(f["type"]))
            if f.get("name") is not None:
                names = f["name"] if isinstance(f["name"], list) else [f["name"]]
                cond.append("(" + " OR ".join("l.target_key = ?" for _ in names) + ")")
                a += [key_of(n) for n in names]
            if f.get("contains") is not None:
                cond.append("l.target_key LIKE ?")
                a.append("%" + key_of(f["contains"]) + "%")
            sql.append("EXISTS (SELECT 1 FROM table_record_link l WHERE l.record_id = r.record_id"
                       " AND " + " AND ".join(cond) + ")")
            args += a
        elif f.get("field"):
            fld = str(f["field"])
            if f.get("equals") is not None:
                vals = f["equals"] if isinstance(f["equals"], list) else [f["equals"]]
                sql.append("EXISTS (SELECT 1 FROM json_each(r.fields) j WHERE lower(j.key) = ? AND ("
                           + " OR ".join("lower(CAST(j.value AS TEXT)) = ?" for _ in vals) + "))")
                args += [fld.casefold()] + [str(v).casefold() for v in vals]
            elif f.get("contains") is not None:
                sql.append("EXISTS (SELECT 1 FROM json_each(r.fields) j WHERE lower(j.key) = ? AND"
                           " lower(CAST(j.value AS TEXT)) LIKE ?)")
                args += [fld.casefold(), "%" + str(f["contains"]).casefold() + "%"]
        elif f.get("measure"):
            cond = ["v.measure = ?"]
            a = [str(f["measure"])]
            if f.get("min") is not None:
                cond.append("v.value >= ?")
                a.append(float(f["min"]))
            if f.get("max") is not None:
                cond.append("v.value <= ?")
                a.append(float(f["max"]))
            sql.append("EXISTS (SELECT 1 FROM table_record_value v WHERE v.record_id = r.record_id"
                       " AND " + " AND ".join(cond) + ")")
            args += a
        elif f.get("period"):
            sql.append("r.period LIKE ?")
            args.append(str(f["period"]) + "%")
    return sql, args


class TooManyRows(Exception):
    """More rows match than the caller may read at once (`cap`)."""

    def __init__(self, cap: int):
        super().__init__(f"more than {cap} rows")
        self.cap = cap


def _select(store, conn, filters, include_superseded: bool, collapse: bool,
            cols: str = "r.*", resolver=None, cap: Optional[int] = None,
            contested: Optional[Tuple[set, set]] = None) -> List[Dict[str, Any]]:
    """The standing records that match `filters`. Supersession and collapse are decided among ALL
    the records that compete with a match — every row of its identity, and for a keyless row every
    keyless row of its layout — never among the matches alone: a deal Won in an older export and
    Lost in the newer one is not "Won" because the filter hid the newer reading.

    `cap`: raise `TooManyRows` when more than that many rows match (the query tool's scan limit).
    `contested`: (identities held by two or more documents, keyless layouts held by two or more) -
    a match outside both is the only reading of its identity and stands without a lookup."""
    sql, args = _where_filters(filters)
    need = "r.record_id, r.identity, r.doc_id, r.signature, r.seq"
    q = f"SELECT {cols}, {need} FROM table_record r"
    if sql:
        q += " WHERE " + " AND ".join(sql)
    if cap:
        q += f" LIMIT {int(cap) + 1}"
    rows = [dict(r) for r in conn.execute(q, args).fetchall()]
    if cap and len(rows) > cap:
        raise TooManyRows(cap)
    # newest first. Sorted here, not by SQLite: a sorter over rows that carry whole JSON payloads
    # spills to disk (10x slower on a 50k-row table)
    rows.sort(key=lambda r: (-int(r["seq"] or 0), r["record_id"]))
    if include_superseded or not rows:
        return rows
    if not sql:
        ctx = rows
    else:
        if contested is not None:
            c_idents, c_sigs = contested
            idents = sorted({r["identity"] for r in rows if r["identity"] in c_idents})
            sigs = sorted({r["signature"] for r in rows if _keyless(r["identity"])
                           and r["signature"] is not None and r["signature"] in c_sigs})
            if not idents and not sigs:
                return rows
        else:
            idents = sorted({r["identity"] for r in rows})
            sigs = sorted({r["signature"] for r in rows if _keyless(r["identity"]) and r["signature"] is not None})
        by_id: Dict[str, Dict[str, Any]] = {}
        for x in _in_chunks(conn, f"SELECT {need} FROM table_record r WHERE r.identity IN ({{q}})", idents):
            by_id[x[0]] = dict(x)
        for x in _in_chunks(conn, f"SELECT {need} FROM table_record r WHERE r.signature IN ({{q}})"
                                  " AND (r.identity LIKE 'rec:|%' OR r.identity LIKE 'row:%')", sigs):
            by_id[x[0]] = dict(x)
        ctx = sorted(by_id.values(), key=lambda r: (-int(r["seq"] or 0), r["record_id"]))
    keep = {r["record_id"] for r in _standing(ctx, _live_ids(conn, ctx, store, resolver), collapse)}
    in_ctx = {r["record_id"] for r in ctx}
    return [r for r in rows if r["record_id"] not in in_ctx or r["record_id"] in keep]


def contested(conn) -> Tuple[set, set]:
    """(identities filed by two or more documents, keyless table layouts filed by two or more) -
    the only records whose standing needs a look at other documents."""
    idents = {r[0] for r in conn.execute(
        "SELECT identity FROM table_record GROUP BY identity HAVING MIN(doc_id) <> MAX(doc_id)")}
    sigs = {r[0] for r in conn.execute(
        "SELECT signature FROM table_record WHERE signature IS NOT NULL AND "
        "(identity LIKE 'rec:|%' OR identity LIKE 'row:%') GROUP BY signature "
        "HAVING MIN(doc_id) <> MAX(doc_id)")}
    return idents, sigs


class _Conn:
    """The caller's connection, or a read connection of the store for the duration."""

    def __init__(self, store, conn):
        self.store, self.conn, self.cm = store, conn, None

    def __enter__(self):
        if self.conn is None:
            from .service import read_conn
            self.cm = read_conn(self.store)
            self.conn = self.cm.__enter__()
        self.prev = self.conn.row_factory
        self.conn.row_factory = sqlite3.Row
        return self.conn

    def __exit__(self, *exc):
        self.conn.row_factory = self.prev
        if self.cm is not None:
            self.cm.__exit__(*exc)


def _has_table(conn) -> bool:
    return bool(conn.execute("SELECT 1 FROM sqlite_master WHERE name='table_record'").fetchone())


def find_records(store, filters: Sequence[Dict[str, Any]] = (), *, limit: int = 200,
                 include_superseded: bool = False, collapse: bool = True,
                 conn=None) -> Dict[str, Any]:
    """The records matching ALL `filters` (see `_where_filters`), with their links, fields and
    values and the citation of each (document, sheet, cell). Superseded records (an older member
    of a document family) are dropped unless `include_superseded`; with `collapse` an identity
    filed by several unrelated documents is read from the latest one (rows of one document are
    never folded). `{"records": [...], "count": n}`."""
    with _Conn(store, conn) as c:
        if not _has_table(c):
            return {"records": [], "count": 0}
        rows = _select(store, c, filters, include_superseded, collapse and not include_superseded)
        total = len(rows)
        out = rows[:max(1, int(limit))]
        ids = [r["record_id"] for r in out]
        links: Dict[str, List[Dict[str, Any]]] = {}
        for x in _in_chunks(c, "SELECT record_id, role, rel, target_type AS type, target_name AS name,"
                               " column_label AS column FROM table_record_link WHERE record_id IN ({q})"
                               " ORDER BY record_id, ord", ids):
            d = dict(x)
            links.setdefault(d.pop("record_id"), []).append(d)
        vals: Dict[str, List[Dict[str, Any]]] = {}
        for x in _in_chunks(c, "SELECT record_id, column_label AS column, measure, value, unit, scale"
                               " FROM table_record_value WHERE record_id IN ({q})"
                               " ORDER BY record_id, ord", ids):
            d = dict(x)
            vals.setdefault(d.pop("record_id"), []).append(d)
        res = []
        for r in out:
            res.append({"record_id": r["record_id"], "key": r["rkey"], "period": r["period"],
                        "fields": json.loads(r["fields"]), "links": links.get(r["record_id"], []),
                        "values": vals.get(r["record_id"], []),
                        "source": {"doc_id": r["doc_id"], "sheet": r["sheet"], "cell": r["cell"],
                                   "row": r["src_row"], "char_start": r["char_start"],
                                   "char_end": r["char_end"]}})
        return {"records": res, "count": total}


def aggregate_records(store, filters: Sequence[Dict[str, Any]] = (), *, measure: str,
                      group_by: Optional[str] = None, conn=None) -> Dict[str, Any]:
    """Sum / count / average of `measure` over the records matching `filters`, optionally grouped by
    a link role (`group_by="partner"`) or a field (`group_by="field:Sector"`). Exact: a sum over
    EVERY standing record's stored value (each × its scale when the scale is numeric), never read
    from prose. Reads in batches (a handful of queries whatever the number of records)."""
    with _Conn(store, conn) as c:
        if not _has_table(c):
            return {"measure": measure, "groups": [], "records": 0}
        cols = "r.record_id" + (", r.fields" if group_by and
                                                       group_by.startswith("field:") else "")
        rows = _select(store, c, filters, False, True, cols=cols)
        ids = [r["record_id"] for r in rows]
        vals: Dict[str, List[Tuple[float, Any]]] = {}
        for x in _in_chunks(c, "SELECT record_id, value, scale FROM table_record_value"
                               " WHERE record_id IN ({q}) AND measure = ?", ids, [measure]):
            vals.setdefault(x[0], []).append((float(x[1]), x[2]))
        keys_of: Dict[str, List[str]] = {}
        if group_by and not group_by.startswith("field:"):
            for x in _in_chunks(c, "SELECT record_id, target_name FROM table_record_link"
                                   " WHERE record_id IN ({q}) AND role = ? ORDER BY record_id, ord",
                                [i for i in ids if i in vals], [group_by]):
                keys_of.setdefault(x[0], []).append(x[1])
        groups: Dict[str, Dict[str, Any]] = {}
        for r in rows:
            vs = vals.get(r["record_id"])
            if not vs:
                continue
            if group_by is None:
                keys = ["*"]
            elif group_by.startswith("field:"):
                f = json.loads(r["fields"]).get(group_by[6:])
                keys = [str(f)] if f not in (None, "") else ["(none)"]
            else:
                keys = keys_of.get(r["record_id"]) or ["(none)"]
            for k in keys:
                g = groups.setdefault(k, {"group": k, "count": 0, "sum": 0.0})
                g["count"] += 1
                for v, sc in vs:
                    g["sum"] += v * _mult(sc)
        for g in groups.values():
            g["average"] = g["sum"] / g["count"] if g["count"] else None
        return {"measure": measure, "groups": sorted(groups.values(), key=lambda g: -g["sum"]),
                "records": len(rows)}


def _mult(scale: Any) -> float:
    try:
        return float(scale)
    except (TypeError, ValueError):
        return {"thousand": 1e3, "million": 1e6, "billion": 1e9}.get(str(scale).casefold(), 1.0)
