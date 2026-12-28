"""cg33 — convert a memory's per-cell `cell_provenance` table to the compact form, then reclaim
the space. (The form itself, and why: canongraph/tabular/project.py.)

Provenance is a PROJECTION of the log's `table_extracted` events (replay re-derives it, and since
cg33 a replay writes the compact form directly), so this changes no event and needs no log
migration. It is a one-time maintenance step for a memory created before cg33:

  1. each table is converted in its own short write transaction (other processes keep writing
     between two tables; readers use whichever form a table is in, so it is safe to stop at any
     point and resume later) — and a table whose compact form would not reproduce its per-cell
     rows exactly is left as it is;
  2. once every table is converted the per-cell table is dropped;
  3. `VACUUM` gives the freed pages back to the disk (WAL mode: readers keep reading while it
     runs; writers wait for it), then the WAL is truncated.

The desktop engine queues it as a worker task (`compact_provenance`) when it opens such a memory,
so it runs in the extract worker process, never in the process that answers the app. Progress and
the result are written to the job store's control table (`compact_provenance`).
`canongraph compact-tables` runs it by hand.
"""
from __future__ import annotations

import logging
import os
import time
from typing import Callable, Dict, Optional

from . import project as P

_log = logging.getLogger("canongraph")
TASK = "compact_provenance"


def _bytes(path: Optional[str]) -> int:
    if not path:
        return 0
    return sum(os.path.getsize(p) for p in (path, path + "-wal") if os.path.exists(p))


def needed(store) -> bool:
    conn = getattr(store, "_conn", None)
    if conn is None:
        return False
    with store._lock:
        return P._legacy(conn)


def run(store, progress: Optional[Callable[[Dict], None]] = None,
        vacuum: bool = True) -> Dict:
    """Convert, drop, VACUUM. Returns a report (also passed to `progress` as it goes)."""
    conn = store._conn
    t0 = time.monotonic()
    before = _bytes(getattr(store, "db_path", None))
    with store._lock:
        if not P._legacy(conn):
            return {"state": "not_needed"}
        P.ensure_schema(conn)
        names = P.legacy_tables(conn)
    rep = {"state": "converting", "tables": len(names), "converted": 0, "kept_per_cell": [],
           "bytes_before": before}
    if progress:
        progress(dict(rep))
    last = time.monotonic()
    for i, name in enumerate(names):
        with store._transaction():
            ok = P.convert_legacy_table(conn, name)
        if ok:
            rep["converted"] += 1
        else:
            rep["kept_per_cell"].append(name)
            _log.warning("compact provenance: %s kept per cell (no exact compact form)", name)
        if progress and time.monotonic() - last > 2.0:
            last = time.monotonic()
            progress({**rep, "done": i + 1})
    dropped = False
    if not rep["kept_per_cell"]:
        with store._lock:
            # The rows are copied, not destroyed: zeroing 3 GB of freed pages (secure_delete,
            # meant for redaction) would only double the write. VACUUM rewrites the file next.
            conn.execute("PRAGMA secure_delete=OFF")
            try:
                with store._transaction():
                    dropped = P.drop_legacy(conn)
            finally:
                conn.execute("PRAGMA secure_delete=ON")
    rep["dropped_per_cell_table"] = dropped
    if vacuum and dropped:
        rep["state"] = "vacuuming"
        if progress:
            progress(dict(rep))
        tv = time.monotonic()
        with store._lock:
            conn.execute("PRAGMA wal_checkpoint(TRUNCATE)")
            conn.execute("VACUUM")
            conn.execute("PRAGMA wal_checkpoint(TRUNCATE)")
        rep["vacuum_s"] = round(time.monotonic() - tv, 1)
    rep["bytes_after"] = _bytes(getattr(store, "db_path", None))
    rep["seconds"] = round(time.monotonic() - t0, 1)
    rep["state"] = "done" if dropped else "partial"
    if progress:
        progress(dict(rep))
    _log.info("compact provenance: %s", {k: v for k, v in rep.items() if k != "kept_per_cell"})
    return rep
