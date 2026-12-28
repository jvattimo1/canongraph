"""cg33 — is the compact cell provenance EXACTLY the per-cell table it replaced?

Used by tests/test_cg33_compact_provenance.py (the fictional data room and generated workbooks) and
run by hand on a COPY of a real memory:

    python -m tests.eval.provenance_equiv --db /path/to/copy/log.sqlite [--json out.json]

Three independent checks:
  1. `reference_rows(conn)` re-derives the per-cell rows from the log's `table_extracted` events
     with the PRE-cg33 algorithm (copied verbatim from tabular/project.apply at d9d4aae) — the
     ground truth, independent of how either form is stored;
  2. `dump_cells(conn)` reads every cell back from whatever form each table is stored in;
  3. `answers(...)` collects what users and agents see — the `tables` tool's read / aggregate / sql
     citations and ranges, the mapper's cell spans, source rows/columns — to compare across forms.
"""
from __future__ import annotations

import argparse
import json
import os
import sqlite3
import sys
import time
from typing import Any, Dict, List, Optional, Tuple

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
if REPO not in sys.path:
    sys.path.insert(0, REPO)


def _old_cells(payload: Dict[str, Any]):
    """The pre-cg33 `apply`'s per-cell rows for one event, verbatim in substance."""
    doc_id = payload["doc_id"]
    dvid = payload.get("document_version_id")
    for t in payload.get("tables") or []:
        name = t["sql_name"]
        cols = t["columns"]
        src_rows = t.get("src_rows") or []
        src_cols = t.get("src_cols") or []
        spans = t.get("spans") or []
        raws = t.get("raw") or []
        derived = set(t.get("derived") or [])
        prov = []
        for i, row in enumerate(t["rows"]):
            sp = (spans[i] if i < len(spans) else None) or []
            rw = raws[i] if i < len(raws) else None
            if rw is None:
                rw = row
            for j, c in enumerate(cols):
                if j in derived:
                    continue
                raw = rw[j] if j < len(rw) else row[j]
                if raw is None and row[j] is None:
                    continue
                s = sp[j] if j < len(sp) and sp[j] else None
                prov.append((name, i + 1, c["name"], doc_id, dvid, t.get("sheet"), t.get("page"),
                             src_rows[i] if i < len(src_rows) else None,
                             src_cols[j] if j < len(src_cols) else None,
                             s[0] if s else None, s[1] if s else None,
                             None if raw is None else str(raw)))
        yield name, prov


def reference_rows(conn, only: Optional[set] = None) -> List[tuple]:
    """The per-cell rows the pre-cg33 projection would hold after replaying the log's table events
    (the event of a later version replaces a document's tables; a same-named table is replaced)."""
    by_name: Dict[str, Dict[Tuple[int, str], tuple]] = {}
    owner: Dict[str, str] = {}
    redacted = _redacted_docs(conn)
    for (payload,) in conn.execute("SELECT payload FROM event_log WHERE kind='table_extracted' "
                                   "ORDER BY event_id"):
        p = json.loads(payload)
        if p["doc_id"] in redacted:
            continue
        for name in [n for n, d in owner.items() if d == p["doc_id"]]:
            by_name.pop(name, None)
            owner.pop(name, None)
        for name, prov in _old_cells(p):
            cells: Dict[Tuple[int, str], tuple] = {}
            for r in prov:
                cells[(r[1], r[2])] = r            # INSERT OR REPLACE on (sql_name, row, col)
            by_name[name] = cells
            owner[name] = p["doc_id"]
    out: List[tuple] = []
    for name in sorted(by_name):
        if only is not None and name not in only:
            continue
        out += [by_name[name][k] for k in sorted(by_name[name])]
    return out


def _redacted_docs(conn) -> set:
    # redaction deletes a document's table events from the log (sqlite_log_store.redact_document),
    # so nothing to skip; kept as a seam for a log that still lists them
    return set()


def answers(S, conn, tables: Optional[List[Dict]] = None, max_tables: int = 400,
            read_limit: int = 60, queries: Optional[List[str]] = None,
            all_cells: bool = True) -> Dict[str, Any]:
    """What a user or an agent sees, per table, through the public verbs (and, for `queries`,
    search's table hits and its deterministic table answer)."""
    from canongraph.tabular import mapper as M
    from canongraph.tabular import project as P
    from canongraph.tabular import service as SV
    store = S._store()
    cat = tables if tables is not None else P.catalog(conn)
    out: Dict[str, Any] = {}
    for t in cat[:max_tables]:
        name = t["sql_name"]
        cols = t["columns"]
        nums = [c["label"] for c in cols if c["type"] in ("INTEGER", "REAL")][:3]
        text = next((c["label"] for c in cols if c["type"] == "TEXT"), None)
        rec: Dict[str, Any] = {}
        rec["read"] = S.tables(op="read", table=name, limit=read_limit)
        if nums:
            rec["agg"] = S.tables(op="aggregate", table=name,
                                  metrics=[f"sum:{n}" for n in nums],
                                  **({"group_by": text} if text else {}))
        rec["sql"] = S.tables(op="sql", sql=f'SELECT * FROM "{name}" LIMIT 25')
        with store._lock:
            rec["src_rows"] = sorted(P.source_rows(conn, name).items())
            rec["src_cols"] = sorted(P.source_cols(conn, name).items(),
                                     key=lambda kv: (kv[0], str(kv[1])))
            rec["spans"] = sorted(P.text_spans(conn, name).items())
            n = conn.execute(f'SELECT COUNT(*) FROM "{name}"').fetchone()[0]
            if all_cells:
                rec["prov_all"] = P.provenance(conn, name, range(1, n + 1), limit=10 ** 9)
            rec["prov_col"] = P.provenance(conn, name, range(1, min(n, 40) + 1),
                                           [c["name"] for c in cols[:2]], limit=17)
        out[name] = rec
    docs = sorted({t["doc_id"] for t in cat[:max_tables]})
    mapped = {}
    for d in docs:
        ts = M.load_tables(store, d)
        for t in ts:
            t["cells"] = sorted([list(k), list(v)] for k, v in (t.get("cells") or {}).items())
        mapped[d] = ts
    out["_mapper"] = mapped
    for q in queries or []:
        r = S.search(q, 5)
        out[f"_search:{q}"] = {k: r.get(k) for k in ("table_hits", "table_result")}
    return _plain(out)


def _plain(x):
    return json.loads(json.dumps(x, default=str, sort_keys=True))


def to_legacy(conn) -> int:
    """Rewrite a compact memory into the PRE-cg33 per-cell form (tests only): the per-cell table
    from `dump_cells`, the compact tables emptied. Exactly what an old memory looks like."""
    from canongraph.tabular import project as P
    rows = P.dump_cells(conn)
    conn.execute(P.PROVENANCE_DDL)
    conn.execute(P.PROVENANCE_IDX)
    conn.executemany("INSERT INTO cell_provenance VALUES (?,?,?,?,?,?,?,?,?,?,?,?)", rows)
    conn.execute("DELETE FROM table_prov")
    conn.execute("DELETE FROM table_cellx")
    P._META_CACHE.clear()
    return len(rows)


def final_events(conn) -> Dict[str, int]:
    """`{sql_name: event_id}` — which `table_extracted` event each live table comes from (the
    same replacement rules as `reference_rows`), streaming the log one event at a time."""
    owner: Dict[str, str] = {}
    src: Dict[str, int] = {}
    for eid, payload in conn.execute("SELECT event_id, payload FROM event_log WHERE "
                                     "kind='table_extracted' ORDER BY event_id"):
        p = json.loads(payload)
        for name in [n for n, d in owner.items() if d == p["doc_id"]]:
            owner.pop(name, None)
            src.pop(name, None)
        for t in p.get("tables") or []:
            owner[t["sql_name"]] = p["doc_id"]
            src[t["sql_name"]] = eid
    return src


def compare_stored(conn) -> Dict[str, Any]:
    """Table by table (bounded memory): the stored cells (either form) vs the pre-cg33 rows."""
    from canongraph.tabular import project as P
    src = final_events(conn)
    cache: Dict[int, Dict] = {}
    rep = {"tables": 0, "cells": 0, "identical_tables": 0, "different": []}
    for name in sorted(src):
        eid = src[name]
        if eid not in cache:
            cache.clear()
            (payload,) = conn.execute("SELECT payload FROM event_log WHERE event_id=?",
                                      (eid,)).fetchone()
            cache[eid] = json.loads(payload)
        p = cache[eid]
        one = {**p, "tables": [t for t in p["tables"] if t["sql_name"] == name]}
        want = [r for _n, rows in _old_cells(one)
                for r in sorted({(r[1], r[2]): r for r in rows}.values(),
                                key=lambda r: (r[1], r[2]))]
        got = P.dump_cells(conn, name)
        rep["tables"] += 1
        rep["cells"] += len(want)
        if got == want:
            rep["identical_tables"] += 1
        else:
            rep["different"].append(name)
    rep["identical"] = not rep["different"]
    return rep


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--db", required=True, help="a COPY of a memory's log.sqlite")
    ap.add_argument("--json")
    a = ap.parse_args(argv)
    from canongraph.tabular import project as P
    conn = sqlite3.connect(a.db)
    t0 = time.time()
    rep = compare_stored(conn)
    rep.update({"legacy_table": P._legacy(conn),
                "compact_tables": conn.execute("SELECT COUNT(*) FROM table_prov").fetchone()[0]
                if conn.execute("SELECT 1 FROM sqlite_master WHERE name='table_prov'").fetchone()
                else 0, "seconds": round(time.time() - t0, 1)})
    print(json.dumps({k: v for k, v in rep.items() if k != "different"} |
                     {"different": len(rep["different"])}, indent=2))
    if a.json:
        with open(a.json, "w") as fh:
            json.dump(rep, fh, indent=2)
    return 0 if rep["identical"] else 1


if __name__ == "__main__":
    sys.exit(main())
