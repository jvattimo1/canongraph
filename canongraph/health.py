"""canongraph/health.py — ONE health module with two halves, behind ONE route (GET /api/v1/health).

PART 1 — graph health (cg34): is the graph connected, filled and trusted.
PART 2 — the engine monitor (cg35): anomaly signals computed on a timer.

GET /v1/health returns the monitor snapshot (status, checked_at, signals, problems) AND the graph
report (nodes, edges, queues, ...) side by side; `?graph=0` skips the graph half (the cheap poll).

=== PART 1 ===
Graph health (cg34): is the graph CONNECTED, FILLED and TRUSTED — as counts only.

One report, three readers: `scripts/eval/graph_quality.py` (the measurement script — it re-exports
`report_conn` / `shape` from here), the app (`GET /api/v1/health`, Home's trend and the curator's
before → after card) and the curator, which snapshots it at the start and end of every run.

    nodes / edges            live (non-demoted) entities and relationships
    isolated (lone nodes)    share of live nodes with no live edge — overall and per type
    edges_per_node           live edges / live nodes
    components               connected components among the connected nodes; the largest one's
                             share of ALL live nodes; the top hubs' degree and type
    property_fill            share of live nodes with ≥ 2 non-empty properties (name counts as one)
    pending                  undecided findings by kind, and — cg34 — by queue: what a PERSON is
                             asked (`person`) and what the curator still has to read (`doubts`)
    set_aside                findings the policy set aside (zero value, endpoint never filed)
    conflicts                open conflicts by verdict
    agent_accuracy           the reviewing agent's audited accuracy (a person's spot-checks)

Never a name, a value or a file name: a report about a private memory can be pasted anywhere.

=== PART 2 ===
5 — the engine's HEALTH MONITOR: cheap anomaly signals, computed off the request path.

WHY. Every failure the owner hit on his live memory was visible in the data long before it was
visible to him: a retry storm (32,000 failed import rows for a handful of files), a 3.9 GB database
for a few hundred MB of documents, an extraction worker that sat on one document for an hour, a
lane of heavy reads answering 503. None of it needed a model or a scan to see — a few counts from
the files beside the memory. This module computes those counts on a TIMER, keeps the last snapshot,
and `GET /v1/health` (a light-lane route) returns it — the request never computes anything.

THE SIGNALS (each `{key, level: ok|warn|alert, title, detail, value, fix?}`; plain language, no
file names in `detail` — the app shows it, a support bundle may carry it):

  database        log.sqlite + its WAL against the documents' own text: the size ratio, a WAL that
                  is not being checkpointed, and growth while the content stayed the same
  import_failures failed import rows by reason (a fix: retry the ones that can pass)
  retry_loop      the same file failing again and again — many rows or attempts for one path
  import_queue    files waiting to be read: how many, how old, and whether the queue only grows
  stalled         a document being extracted (or a file being read) for longer than
                  `CG_HEALTH_STALL_MIN` minutes while the log has not moved
  backlog         the oldest queued extraction job's age (paused extraction is said, not flagged)
  sources         watched folders whose root is no longer reachable (unmounted, renamed, offline)
  memory          resident memory of the engine and its worker processes over `CG_HEALTH_RSS_MB`
  saturation      heavy reads refused with 503 (`engine_busy`) or abandoned since the last tick
  models          the embedder (or its runtime) unavailable in this process, or imports failing
                  because of it

ONE-CLICK FIXES (`POST /v1/health/fix {action}`, a write — gated like every write):
  retry_failed      failed imports back to the queue (the ingest lane's own retry)
  restart_worker    stop this memory's worker processes; the supervisor starts fresh ones, which
                    recover every row the old ones held
  compact_database  a `vacuum` task for the extract worker (checkpoint, VACUUM, checkpoint) — never
                    on the request path; without worker processes, a background thread. cg157:
                    while an import runs, the journal is emptied at once (a bounded TRUNCATE
                    checkpoint) and the VACUUM waits for the import; the answer's `note` says so
  pause_extraction  pause background extraction (imports and search keep working)
"Reconnect source" is the app's (the Rust shell owns the folder watchers).

THRESHOLDS are env-tunable (`CG_HEALTH_*`, read on every tick) and deliberately generous: this
exists to catch the order-of-magnitude anomaly, not to nag.
"""
from __future__ import annotations

import collections
import json
import logging
import os
import sqlite3
import subprocess
import threading
import weakref
import time
from datetime import datetime, timezone
from typing import Any, Callable, Dict, List, Optional

# ═══ PART 1 — graph health (cg34) ═══


def _props(raw) -> Dict[str, Any]:
    try:
        p = json.loads(raw) if isinstance(raw, str) else (raw or {})
    except ValueError:
        return {}
    return p if isinstance(p, dict) else {}


def _filled(v) -> bool:
    return v not in (None, "", [], {})


def report_conn(conn, admitted=None, edge_ok=None) -> Dict[str, Any]:
    """The structural report over one memory's projection (a sqlite3 connection to log.sqlite).
    `admitted` (Graph 2.0 D2, canongraph/spine.py): the entity ids that are graph NODES — every
    count is then over the spine only and the rest is reported as `mentions_kept`; None: every
    live entity is a node (admission off, or a memory with no spine). `edge_ok(rel, a, b)`: which
    live relationships are graph EDGES (a weak, tentative prose edge is not)."""
    ents = conn.execute("SELECT entity_id, entity_type, properties, demoted FROM entity").fetchall()
    rels = conn.execute("SELECT rel_key, from_entity_id, to_entity_id, demoted "
                        "FROM relationship").fetchall()
    live = {eid: (t, _props(p)) for eid, t, p, d in ents if not d}
    kept = None
    if admitted is not None:
        kept = sum(1 for eid in live if eid not in admitted)
        live = {eid: v for eid, v in live.items() if eid in admitted}
    demoted_nodes = collections.Counter(t for _eid, t, _p, d in ents if d)
    live_edges = [(k, a, b) for k, a, b, d in rels if not d and a in live and b in live
                  and (edge_ok is None or edge_ok(k, a, b))]
    touched = set()
    for _k, a, b in live_edges:
        touched.add(a)
        touched.add(b)
    by_type: Dict[str, List[int]] = {}
    for eid, (t, _p) in live.items():
        row = by_type.setdefault(t, [0, 0])
        row[0] += 1
        row[1] += int(eid not in touched)
    n = len(live)
    iso = sum(r[1] for r in by_type.values())
    fill = sum(1 for _t, p in live.values() if sum(1 for v in p.values() if _filled(v)) >= 2)
    props_n = collections.Counter(min(sum(1 for v in p.values() if _filled(v)), 5)
                                  for _t, p in live.values())
    out: Dict[str, Any] = {
        "nodes": n, "edges": len(live_edges),
        "isolated": iso, "isolated_share": round(iso / n, 3) if n else None,
        "edges_per_node": round(len(live_edges) / n, 3) if n else None,
        "property_fill": round(fill / n, 3) if n else None,
        "nodes_by_property_count": {str(k) + ("+" if k == 5 else ""): v
                                    for k, v in sorted(props_n.items())},
        "demoted_nodes": sum(demoted_nodes.values()),
        "demoted_edges": sum(1 for r in rels if r[3]),
        "by_type": {t: {"nodes": r[0], "isolated": r[1],
                        "isolated_share": round(r[1] / r[0], 3) if r[0] else None}
                    for t, r in sorted(by_type.items(), key=lambda kv: -kv[1][0])},
        "edges_by_rel": dict(collections.Counter(k for k, _a, _b in live_edges).most_common()),
    }
    if kept is not None:
        out["mentions_kept"] = kept
    # W1: "connected" counts entity<->DOCUMENT links too. A node is lone only when it has no live
    # entity edge AND no document naming it (a mention row: accepted evidence, a linked name, a
    # caller's link). `isolated` / `isolated_share` above stay the old, entity-only number.
    try:
        named = {r[0] for r in conn.execute("SELECT DISTINCT entity_id FROM mention")}
        cited = {r[0] for r in conn.execute("SELECT DISTINCT entity_id FROM mention "
                                            "WHERE source IN ('evidence', 'link')")}
    except Exception:  # noqa: BLE001 - a store without the mention table
        named, cited = set(), set()
    lone = sum(1 for eid in live if eid not in touched and eid not in named)
    out["doc_linked"] = sum(1 for eid in live if eid not in touched and eid in named)
    # of those, the ones a document CITES (an accepted finding's span, a caller's link) — the rest
    # are only found by name in the text
    out["doc_linked_cited"] = sum(1 for eid in live if eid not in touched and eid in cited)
    out["lone"] = lone
    out["lone_share"] = round(lone / n, 3) if n else None
    out["connected_share"] = round(1 - lone / n, 3) if n else None
    out["connected_share_entity_only"] = round(1 - iso / n, 3) if n else None
    out.update(shape(live, live_edges))
    try:
        pend = collections.Counter()
        for (change,) in conn.execute("SELECT change FROM proposal WHERE status='pending'"):
            pend[(_props(change).get("kind") or "?")] += 1
        out["pending_proposals"] = dict(pend)
        out["set_aside"] = conn.execute(
            "SELECT count(*) FROM proposal WHERE status='set_aside'").fetchone()[0]
    except Exception:  # noqa: BLE001 - an older store without the column
        pass
    try:
        out["documents"] = conn.execute("SELECT count(*) FROM document").fetchone()[0]
    except Exception:  # noqa: BLE001
        pass
    return out


def shape(live: Dict[str, Any], live_edges: List[tuple]) -> Dict[str, Any]:
    """What a person sees on first open (CG 2.5), as counts: connected components among the
    connected nodes, the largest one's share of ALL live nodes, the degree of the top hubs and
    their types, and how many nodes hang by a single edge."""
    adj: Dict[str, set] = {}
    for _k, a, b in live_edges:
        adj.setdefault(a, set()).add(b)
        adj.setdefault(b, set()).add(a)
    seen, comps = set(), []
    for n in adj:
        if n in seen:
            continue
        stack, size = [n], 0
        seen.add(n)
        while stack:
            x = stack.pop()
            size += 1
            for y in adj[x]:
                if y not in seen:
                    seen.add(y)
                    stack.append(y)
        comps.append(size)
    comps.sort(reverse=True)
    deg = sorted(((len(v), k) for k, v in adj.items()), reverse=True)
    n = len(live) or 1
    return {"components": len(comps),
            "largest_component": comps[0] if comps else 0,
            "largest_component_share": round(comps[0] / n, 3) if comps else 0.0,
            "top_hubs": [{"degree": d, "type": live[k][0]} for d, k in deg[:5]],
            "leaf_nodes": sum(1 for v in adj.values() if len(v) == 1)}


def report(S, with_queues: bool = True) -> Dict[str, Any]:
    """The full health report of the active memory (the app's and the curator's)."""
    t0 = time.monotonic()
    s = S._store()
    adm = None
    try:
        from . import spine as _spine
        a = _spine.admission(s)
        adm = a.admitted if a.active else None
        eok = a.edge_ok if a.active else None
        spine_stats = a.stats
    except Exception:  # noqa: BLE001 - the report counts every node
        spine_stats, eok = None, None
    rep = None
    session = s.read_session() if hasattr(s, "read_session") else None
    if session is not None:
        try:
            with session as rc:
                if rc is not None:   # cg48: a connection of its own — the scans never hold the store's lock
                    rep = report_conn(rc, adm, eok)
        except sqlite3.ProgrammingError:
            rep = None               # the store's readers were closed (a memory switch): use the lock
    if rep is None:
        with s._lock:
            rep = report_conn(s._conn, adm, eok)
    rep["spine"] = spine_stats
    if adm is None and (spine_stats or {}).get("building"):
        # cg43: the spine's first build is still running, so nothing is admitted YET — counting
        # "every live entity" here showed 7,208 nodes / 7,978 edges on a memory whose graph is
        # ~800 / ~220 (the rest are mentions). Say it is being prepared instead of a wrong number;
        # documents are a plain count and stay.
        rep["spine_building"] = True
        for k in ("nodes", "edges", "isolated", "isolated_share", "edges_per_node", "lone",
                  "lone_share", "connected_share", "connected_share_entity_only", "doc_linked",
                  "doc_linked_cited", "mentions_kept"):
            if k in rep:
                rep[k] = None
    rep["by_type"] = dict(list(rep["by_type"].items())[:12])
    rep.pop("edges_by_rel", None)
    try:
        from .conflicts import service as _cs
        rep["conflicts"] = None
        if _cs.enabled():
            with _cs.any_stale():
                idx = _cs._read_index(S) or {}
            rep["conflicts"] = _cs.open_counts(idx, _cs.about_mention(S))   # cg168c: first file only
    except Exception:  # noqa: BLE001
        rep["conflicts"] = None
    try:
        from .autonomy.agent_review import accuracy_summary
        from .autonomy.logfold import cached
        acc = accuracy_summary(cached(s))
        rep["agent_accuracy"] = {k: acc.get(k) for k in ("audited", "right", "wrong", "accuracy",
                                                          "lower")}
    except Exception:  # noqa: BLE001
        rep["agent_accuracy"] = None
    if with_queues:
        try:
            from .curator import queues
            rep["queues"] = queues.counts(S)
        except Exception:  # noqa: BLE001
            rep["queues"] = None
    rep["seconds"] = round(time.monotonic() - t0, 2)
    return rep


# cg48 — the REST health report is served from a cache, refreshed in the background. Measured on a
# copy of a 3.7 GB memory: ~12 s on the request once the log had moved (the whole-log fold, the
# conflict index and the queue counts all recompute after any write — and the curator and the
# extract worker write constantly), 0.2 s when nothing had. A report that is a few seconds old is
# as true as one a person can act on; one that makes the Health panel hang is not.
_RCACHE: Dict[str, Dict[str, Any]] = {}
_RCACHE_LOCK = threading.Lock()
REPORT_FRESH_S = 20.0           # served without a thought below this age
REPORT_BUILDING_FRESH_S = 2.0   # a report taken while the spine was being built ages fast


def _report_key(S) -> str:
    try:
        return os.path.realpath(S._resolved().data_dir or "")
    except Exception:  # noqa: BLE001
        return ""


class _Pinned:
    """cg48 fix round (I1): the server surface with the memory PINNED - `_store()` and `_resolved()`
    answer the memory that was active when the report was asked for, however long the background
    refresh takes and whatever the person switches to meanwhile. Everything else is the server's."""

    def __init__(self, S, store, resolved):
        self._S, self._pinned_store, self._pinned_resolved = S, store, resolved

    def _store(self):
        return self._pinned_store if self._pinned_store is not None else self._S._store()

    def _resolved(self):
        return self._pinned_resolved

    def __getattr__(self, name):
        return getattr(self._S, name)


def _pin(S):
    """`S` with its CURRENT memory captured (S itself when it cannot say which)."""
    try:
        resolved = S._resolved()
        store = S._store() if hasattr(S, "_store") else None
    except Exception:  # noqa: BLE001 - the report itself will say what is wrong
        return S
    return _Pinned(S, store, resolved)


def _same_memory(S, key: str, pinned) -> bool:
    """Is the memory `pinned` captured (under `key`) still the active one?"""
    if _report_key(S) != key:
        return False
    st = getattr(pinned, "_pinned_store", None)
    if st is None:
        return True
    try:
        return S._store() is st
    except Exception:  # noqa: BLE001
        return False


def _first_wait() -> float:
    """How long the FIRST report is waited for. cg156: in the desktop engine a few seconds (the
    snapshot is answered at once and the report follows on the next poll - it took 73 s during an
    import); elsewhere as before. `CG_HEALTH_FIRST_WAIT_S` overrides."""
    v = os.getenv("CG_HEALTH_FIRST_WAIT_S")
    if v:
        try:
            return max(0.0, float(v))
        except ValueError:
            pass
    try:
        from . import derived
        if derived.stale_reads_ok():
            return 2.0
    except Exception:  # noqa: BLE001
        pass
    return 120.0


def report_cached(S, wait: bool = True) -> Dict[str, Any]:
    """`report(S)`, stale-while-revalidate. A first ask computes (and everyone asking meanwhile
    waits for that one computation); after that the last report is returned AT ONCE with
    `cached_seconds`, and one background refresh runs when it is older than REPORT_FRESH_S.
    A report taken while the spine was still building (`spine_building`) is only trusted briefly,
    so the real numbers replace it as soon as the build ends."""
    key = _report_key(S)
    now = time.monotonic()
    with _RCACHE_LOCK:
        ent = _RCACHE.setdefault(key, {"rep": None, "at": 0.0, "busy": None})
        rep, at, busy = ent["rep"], ent["at"], ent["busy"]
        if rep is not None:
            fresh = REPORT_BUILDING_FRESH_S if rep.get("spine_building") else REPORT_FRESH_S
            if now - at < fresh:
                return {**rep, "cached_seconds": round(now - at, 1)}
        if busy is None:
            busy = ent["busy"] = threading.Event()
            # I1: the memory is captured HERE, once, and the refresh computes for exactly it
            threading.Thread(target=_refresh_report, args=(_pin(S), key, busy, S), daemon=True,
                             name="cg-health-report").start()
    if rep is not None:
        return {**rep, "cached_seconds": round(now - at, 1), "refreshing": True}
    busy.wait(timeout=_first_wait() if wait else 0)
    with _RCACHE_LOCK:
        rep = _RCACHE[key]["rep"]
    if rep is None:
        return {"status": "starting", "detail": "The first health report is being computed."}
    return {**rep, "cached_seconds": 0.0}


def _refresh_report(pinned, key: str, busy, live=None) -> None:
    """Compute the report for the memory `pinned` captured and store it under `key` — unless the
    active memory (`live`) is no longer that one, before or after the computation: a report is
    never computed for, or stored under, another memory's key (I1)."""
    live = pinned if live is None else live
    try:
        from . import bgpriority
        bgpriority.mark()           # a request in flight goes first
        if not _same_memory(live, key, pinned):
            return
        rep = report(pinned)
        if not _same_memory(live, key, pinned):
            return
        with _RCACHE_LOCK:
            _RCACHE[key]["rep"], _RCACHE[key]["at"] = rep, time.monotonic()
    except Exception:  # noqa: BLE001 — the next ask retries; the last good report stays
        _log.debug("health report failed", exc_info=True)
    finally:
        with _RCACHE_LOCK:
            _RCACHE[key]["busy"] = None
        busy.set()


HEADLINE = ("nodes", "edges", "isolated_share", "lone_share", "edges_per_node", "components",
            "largest_component_share", "property_fill")


def headline(rep: Optional[Dict[str, Any]]) -> Dict[str, Any]:
    """The few numbers a before → after card shows."""
    rep = rep or {}
    out = {k: rep.get(k) for k in HEADLINE}
    q = rep.get("queues") or {}
    out["needs_you"] = q.get("person")
    out["doubts"] = q.get("doubts_total", q.get("doubts"))
    out["pending"] = sum((rep.get("pending_proposals") or {}).values()) if \
        rep.get("pending_proposals") is not None else None
    out["conflicts_open"] = (rep.get("conflicts") or {}).get("open")
    out["agent_accuracy"] = (rep.get("agent_accuracy") or {}).get("accuracy")
    return out


# ═══ PART 2 — the engine monitor (cg35) ═══

_log = logging.getLogger("canongraph")

OK, WARN, ALERT = "ok", "warn", "alert"
_RANK = {OK: 0, WARN: 1, ALERT: 2}
FIXES = ("retry_failed", "restart_worker", "compact_database", "pause_extraction")
MB = 1024 * 1024


def _env_f(name: str, default: float) -> float:
    try:
        return float(os.getenv(name) or default)
    except ValueError:
        return default


def thresholds() -> Dict[str, float]:
    """Every threshold, from the environment on each tick (a test or a person can tune one)."""
    return {
        # database: bytes of log.sqlite (+WAL) per byte of document text. The measured baseline is
        # ~10-40x (events, projections, FTS, provenance); the 3.9 GB bloat was > 1,000x.
        "db_ratio_warn": _env_f("CG_HEALTH_DB_RATIO", 150.0),
        "db_ratio_alert": _env_f("CG_HEALTH_DB_RATIO_ALERT", 600.0),
        "db_min_mb": _env_f("CG_HEALTH_DB_MIN_MB", 256.0),      # small memories are never flagged
        "wal_mb": _env_f("CG_HEALTH_WAL_MB", 512.0),
        "growth_mb_per_h": _env_f("CG_HEALTH_GROWTH_MB_H", 1024.0),
        "failures_warn": _env_f("CG_HEALTH_FAILURES", 25.0),
        "loop_rows": _env_f("CG_HEALTH_LOOP_ROWS", 5.0),          # rows for one path
        "loop_attempts": _env_f("CG_HEALTH_LOOP_ATTEMPTS", 10.0),  # attempts on one row
        "failed_rows_alert": _env_f("CG_HEALTH_FAILED_ROWS", 2000.0),
        "queue_age_min": _env_f("CG_HEALTH_QUEUE_AGE_MIN", 30.0),
        "stall_min": _env_f("CG_HEALTH_STALL_MIN", 20.0),
        "backlog_age_h": _env_f("CG_HEALTH_BACKLOG_H", 6.0),
        "rss_mb": _env_f("CG_HEALTH_RSS_MB", 4096.0),
        "interval_s": _env_f("CG_HEALTH_INTERVAL", 60.0),
    }


def _sig(key: str, level: str, title: str, detail: str, value: Any = None,
         fix: Optional[str] = None) -> Dict[str, Any]:
    out = {"key": key, "level": level, "title": title, "detail": detail, "value": value}
    if fix and level != OK:
        out["fix"] = fix
    return out


def _age_s(iso: Optional[str], now: float) -> Optional[float]:
    if not iso:
        return None
    try:
        t = datetime.fromisoformat(str(iso))
    except ValueError:
        return None
    if t.tzinfo is None:
        t = t.replace(tzinfo=timezone.utc)
    return max(0.0, now - t.timestamp())


def _ro(path: str) -> Optional[sqlite3.Connection]:
    """A read-only connection that never creates the file and never takes a write lock."""
    if not os.path.exists(path):
        return None
    try:
        c = sqlite3.connect(f"file:{path}?mode=ro", uri=True, timeout=2)
        c.row_factory = sqlite3.Row
        return c
    except sqlite3.Error:
        return None


def _size(path: str) -> int:
    try:
        return os.path.getsize(path)
    except OSError:
        return 0


def _fmt_mb(n: float) -> str:
    mb = n / MB
    return f"{mb / 1024:.1f} GB" if mb >= 1024 else f"{mb:.0f} MB"


def _minutes(s: float) -> str:
    if s >= 5400:
        return f"{s / 3600:.1f} h"
    return f"{max(1, round(s / 60))} min"


# ── the probes (each reads; none writes) ─────────────────────────────────────────────────────

class History:
    """What the monitor remembers between ticks (in this process only): sizes, the log's head,
    the queue's length — so growth and stalls are judged over time, not from one sample."""

    def __init__(self, keep: int = 240):
        self.keep = keep
        self.ticks: List[Dict[str, Any]] = []
        self.content: Optional[tuple] = None    # (doc signature, content bytes, computed at)
        self.lane_seen: Dict[str, int] = {}

    def add(self, row: Dict[str, Any]) -> None:
        self.ticks.append(row)
        del self.ticks[:-self.keep]

    def since(self, seconds: float, now: float) -> List[Dict[str, Any]]:
        return [t for t in self.ticks if now - t["t"] <= seconds]


def _doc_sig(conn: sqlite3.Connection) -> Optional[tuple]:
    try:
        return tuple(conn.execute("SELECT (SELECT count(*) FROM document), "
                                  "(SELECT count(*) FROM document_version)").fetchone())
    except sqlite3.Error:
        return None


CONTENT_REFRESH_S = 600.0


def _content_bytes(conn: sqlite3.Connection, hist: History, now: float) -> int:
    """Bytes of document text — the memory's CONTENT. Reading every document's text is the one
    costly read here, so it is redone only when the documents changed AND at most every
    `CONTENT_REFRESH_S` (an import changes them on every tick; the ratio is not urgent)."""
    sig = _doc_sig(conn)
    if sig is None:
        return 0
    if hist.content and (hist.content[0] == sig or now - hist.content[2] < CONTENT_REFRESH_S):
        return hist.content[1]
    try:
        n = conn.execute("SELECT COALESCE(SUM(LENGTH(CAST(text AS BLOB))), 0) "
                         "FROM document").fetchone()[0] or 0
    except sqlite3.Error:
        n = 0
    hist.content = (sig, int(n), now)
    return int(n)


def _head(conn: Optional[sqlite3.Connection]) -> Optional[int]:
    if conn is None:
        return None
    try:
        return int(conn.execute("SELECT COALESCE(MAX(event_id), 0) FROM event_log").fetchone()[0])
    except sqlite3.Error:
        return None


def probe_database(data_dir: str, log: Optional[sqlite3.Connection], hist: History, now: float,
                   th: Dict[str, float]) -> Dict[str, Any]:
    db = _size(os.path.join(data_dir, "log.sqlite"))
    wal = _size(os.path.join(data_dir, "log.sqlite-wal"))
    vec = _size(os.path.join(data_dir, "chunk_vec.sqlite")) + \
        _size(os.path.join(data_dir, "chunk_vec.sqlite-wal"))
    content = _content_bytes(log, hist, now) if log is not None else 0
    docsig = _doc_sig(log) if log is not None else None
    total = db + wal
    ratio = round(total / content, 1) if content else None
    value = {"log_bytes": db, "wal_bytes": wal, "vectors_bytes": vec, "content_bytes": content,
             "ratio": ratio, "docsig": docsig}
    # growth: compare with the oldest sample in the last hour (at least 10 minutes apart)
    past = [t for t in hist.since(3600, now) if t.get("db") is not None]
    growth = None
    if past and now - past[0]["t"] >= 600:
        dt_h = (now - past[0]["t"]) / 3600
        grew = (total - past[0]["db"]) / MB
        # "no document changed" by the documents' own signature (the content figure may lag)
        content_same = past[0].get("docsig") == docsig
        growth = round(grew / dt_h, 1)
        value["growth_mb_per_h"] = growth
        if content_same and growth > th["growth_mb_per_h"]:
            return _sig("database", ALERT, "The database is growing on its own",
                        f"It grew {_fmt_mb(grew * MB)} in {_minutes(now - past[0]['t'])} while no "
                        "document changed. Compacting it gives the space back; if it keeps "
                        "growing, restart the worker.", value, "compact_database")
    if wal >= th["wal_mb"] * MB and wal > db * 0.5:
        return _sig("database", WARN, "The database's journal is not being emptied",
                    f"Its write-ahead journal is {_fmt_mb(wal)}. Compacting checkpoints it.",
                    value, "compact_database")
    if ratio is not None and total >= th["db_min_mb"] * MB:
        if ratio >= th["db_ratio_alert"]:
            return _sig("database", ALERT, "The database is far larger than its documents",
                        f"{_fmt_mb(total)} for {_fmt_mb(content)} of text ({ratio:.0f}x). "
                        "Compacting it may give space back.", value, "compact_database")
        if ratio >= th["db_ratio_warn"]:
            return _sig("database", WARN, "The database is larger than expected",
                        f"{_fmt_mb(total)} for {_fmt_mb(content)} of text ({ratio:.0f}x).",
                        value, "compact_database")
    return _sig("database", OK, "Database size is normal",
                f"{_fmt_mb(total)}" + (f" for {_fmt_mb(content)} of text" if content else ""),
                value)


def probe_imports(js: Optional[sqlite3.Connection], now: float, hist: History,
                  th: Dict[str, float]) -> List[Dict[str, Any]]:
    """import_failures, retry_loop and import_queue — all from the import queue's rows."""
    out = []
    if js is None:
        return [_sig("import_failures", OK, "No import problems", "Nothing imported yet", {}),
                _sig("retry_loop", OK, "No file is failing repeatedly", "", {}),
                _sig("import_queue", OK, "The import queue is empty", "", {"queued": 0})]
    try:
        rows = js.execute("SELECT state, COUNT(*) AS n FROM import_item GROUP BY state").fetchall()
        counts = {r["state"]: r["n"] for r in rows}
        reasons: Dict[str, int] = {}
        for r in js.execute("SELECT result, failure, fail_count FROM import_item "
                            "WHERE state='failed'"):
            try:
                code = (json.loads(r["result"] or "{}") or {}).get("reason_code") or "unknown"
            except ValueError:
                code = "unknown"
            reasons[code] = reasons.get(code, 0) + 1
        retryable = js.execute(
            "SELECT COUNT(*) FROM import_item WHERE state='failed' AND "
            "COALESCE(failure,'transient')='transient'").fetchone()[0]
        # attempts count every read (a file edited and re-read ten times is healthy): only a
        # FAILED row's attempts, its consecutive failures, or many rows for one path are a loop
        failed_attempts = ("MAX(CASE WHEN state='failed' THEN attempts ELSE 0 END)")
        per_path = js.execute(
            f"SELECT COUNT(*) AS n, {failed_attempts} AS a, MAX(COALESCE(fail_count,0)) AS f "
            "FROM import_item GROUP BY path ORDER BY n DESC, a DESC LIMIT 1").fetchone()
        loops = js.execute(
            "SELECT COUNT(*) FROM (SELECT path FROM import_item GROUP BY path HAVING "
            f"COUNT(*) >= ? OR {failed_attempts} >= ? OR MAX(COALESCE(fail_count,0)) >= ?)",
            (int(th["loop_rows"]), int(th["loop_attempts"]), int(th["loop_attempts"]))
        ).fetchone()[0]
        oldest = js.execute("SELECT MIN(requested_at) FROM import_item WHERE state='queued'"
                            ).fetchone()[0]
        reading = js.execute("SELECT MIN(started_at) FROM import_item WHERE state='reading'"
                             ).fetchone()[0]
    except sqlite3.Error as exc:
        return [_sig("import_failures", WARN, "Could not read the import queue",
                     f"{type(exc).__name__}", {})]
    failed = counts.get("failed", 0)
    fv = {"failed": failed, "by_reason": reasons, "retryable": retryable}
    if failed >= th["failed_rows_alert"]:
        out.append(_sig("import_failures", ALERT, "Thousands of imports have failed",
                        f"{failed:,} failed import rows. Something is retrying a file that "
                        "cannot be read.", fv, "retry_failed" if retryable else None))
    elif failed >= th["failures_warn"]:
        out.append(_sig("import_failures", WARN, f"{failed:,} files could not be added",
                        "Reasons: " + ", ".join(f"{k} ({v})" for k, v in sorted(
                            reasons.items(), key=lambda kv: -kv[1])[:4]), fv,
                        "retry_failed" if retryable else None))
    elif failed:
        out.append(_sig("import_failures", OK, f"{failed} file(s) could not be added",
                        "Library shows each one with its reason.", fv))
    else:
        out.append(_sig("import_failures", OK, "No import problems", "", fv))
    lv = {"paths": loops, "max_rows_one_path": (per_path["n"] if per_path else 0),
          "max_attempts": max((per_path["a"] or 0) if per_path else 0,
                              (per_path["f"] or 0) if per_path else 0)}
    if loops:
        out.append(_sig("retry_loop", ALERT, "A file is failing over and over",
                        f"{loops} file(s) have been tried {lv['max_attempts'] or lv['max_rows_one_path']}"
                        " times or more. Restarting the worker clears a stuck reader; if a file "
                        "is damaged, remove it from the folder.", lv, "restart_worker"))
    else:
        out.append(_sig("retry_loop", OK, "No file is failing repeatedly", "", lv))
    queued = counts.get("queued", 0)
    qage = _age_s(oldest, now)
    rage = _age_s(reading, now)
    qv = {"queued": queued, "reading": counts.get("reading", 0),
          "oldest_queued_s": round(qage) if qage is not None else None}
    grows = False
    recent = [t for t in hist.since(1800, now) if t.get("queued") is not None]
    if len(recent) >= 4:
        seq = [t["queued"] for t in recent] + [queued]
        grows = all(b > a for a, b in zip(seq, seq[1:]))
    if rage is not None and rage > th["stall_min"] * 60:
        qv["reading_s"] = round(rage)
    if queued and qage is not None and qage > th["queue_age_min"] * 60:
        out.append(_sig("import_queue", WARN, "Files have been waiting a long time to be read",
                        f"{queued:,} file(s) waiting; the oldest for {_minutes(qage)}.", qv,
                        "restart_worker"))
    elif grows:
        out.append(_sig("import_queue", WARN, "The import queue keeps growing",
                        f"{queued:,} file(s) waiting and the queue grew on every check in the "
                        "last half hour.", qv))
    else:
        out.append(_sig("import_queue", OK, "Imports are keeping up",
                        f"{queued:,} waiting" if queued else "Nothing waiting", qv))
    return out


def probe_extraction(js: Optional[sqlite3.Connection], head: Optional[int], now: float,
                     hist: History, th: Dict[str, float]) -> List[Dict[str, Any]]:
    """stalled (a job or a read running long while the log stands still) and backlog."""
    if js is None:
        return [_sig("stalled", OK, "Workers are making progress", "", {}),
                _sig("backlog", OK, "Nothing waiting to be extracted", "", {"queued": 0})]
    try:
        running = js.execute("SELECT MIN(started_at) FROM extraction_job WHERE state='running'"
                             ).fetchone()[0]
        reading = js.execute("SELECT MIN(started_at) FROM import_item WHERE state='reading'"
                             ).fetchone()[0]
        q = js.execute("SELECT COUNT(*), MIN(requested_at) FROM extraction_job "
                       "WHERE state='queued'").fetchone()
        paused_row = js.execute("SELECT value FROM control WHERE key='extraction_paused'").fetchone()
    except sqlite3.Error:
        return [_sig("stalled", OK, "Workers are making progress", "", {})]
    paused = False
    if paused_row is not None:
        try:
            paused = bool(json.loads(paused_row[0]))
        except (TypeError, ValueError):
            paused = paused_row[0] in ("1", "true")
    stall_s = th["stall_min"] * 60
    longest = max((a for a in (_age_s(running, now), _age_s(reading, now)) if a is not None),
                  default=None)
    # "no progress": the log's head is where it was stall_min ago (or we have no older sample
    # and the job is already twice as old as the threshold)
    old = [t for t in hist.ticks if now - t["t"] >= stall_s and t.get("head") is not None]
    still = bool(old) and head is not None and old[-1]["head"] == head
    if not old and longest is not None and longest > 2 * stall_s:
        still = True
    sv = {"running_s": round(longest) if longest is not None else None, "log_moving": not still}
    out = []
    if longest is not None and longest > stall_s and still:
        out.append(_sig("stalled", ALERT, "A worker looks stuck",
                        f"One document has been in progress for {_minutes(longest)} and nothing "
                        "has been written since. Restarting the worker resumes from where it was.",
                        sv, "restart_worker"))
    else:
        out.append(_sig("stalled", OK, "Workers are making progress", "", sv))
    n, oldest = (q[0] or 0), q[1]
    age = _age_s(oldest, now)
    bv = {"queued": n, "oldest_s": round(age) if age is not None else None, "paused": paused}
    if n and paused:
        out.append(_sig("backlog", OK, "Extraction is paused",
                        f"{n:,} document(s) wait until you resume it.", bv))
    elif n and age is not None and age > th["backlog_age_h"] * 3600:
        out.append(_sig("backlog", WARN, "Extraction is far behind",
                        f"{n:,} document(s) waiting; the oldest for {_minutes(age)}.", bv))
    else:
        out.append(_sig("backlog", OK, "Extraction is keeping up",
                        f"{n:,} document(s) waiting" if n else "Nothing waiting", bv))
    return out


def probe_sources(data_dir: str) -> Dict[str, Any]:
    """Watched folders (rows the watcher recorded with a watch id) whose root is not reachable."""
    conn = _ro(os.path.join(data_dir, "document_sources.sqlite"))
    if conn is None:
        return _sig("sources", OK, "Watched folders are reachable", "No watched folders", {})
    try:
        roots = [r[0] for r in conn.execute(
            "SELECT DISTINCT root FROM document_source WHERE watch_id IS NOT NULL AND "
            "root IS NOT NULL AND state='present'")]
    except sqlite3.Error:
        roots = []
    finally:
        conn.close()
    gone = [r for r in roots if not os.path.isdir(r)]
    v = {"watched_roots": len(roots), "unreachable": len(gone)}
    if gone:
        return _sig("sources", WARN, "A watched folder is not reachable",
                    f"{len(gone)} of {len(roots)} watched folder(s) cannot be found — a drive or "
                    "cloud folder may be disconnected. Reconnect it in Library.", v,
                    "reconnect_source")
    return _sig("sources", OK, "Watched folders are reachable",
                f"{len(roots)} watched" if roots else "No watched folders", v)


def rss_of(pids: List[int]) -> Dict[int, float]:
    """Resident MB per pid (one `ps` call; empty when ps is unavailable)."""
    pids = [p for p in pids if p]
    if not pids:
        return {}
    try:
        out = subprocess.run(["ps", "-o", "pid=,rss=", "-p", ",".join(map(str, pids))],
                             capture_output=True, text=True, timeout=5).stdout
    except (OSError, subprocess.SubprocessError):
        return {}
    got = {}
    for line in out.splitlines():
        parts = line.split()
        if len(parts) == 2 and parts[0].isdigit() and parts[1].isdigit():
            got[int(parts[0])] = round(int(parts[1]) / 1024, 1)
    return got


def probe_memory(procs: Dict[str, int], th: Dict[str, float],
                 rss: Callable[[List[int]], Dict[int, float]] = rss_of) -> Dict[str, Any]:
    got = rss(list(procs.values()))
    by = {name: got.get(pid) for name, pid in procs.items()}
    over = {k: v for k, v in by.items() if v is not None and v > th["rss_mb"]}
    v = {"rss_mb": by, "threshold_mb": th["rss_mb"]}
    if over:
        name, mb = max(over.items(), key=lambda kv: kv[1])
        worker = name != "engine"
        return _sig("memory", WARN, "A CanonGraph process is using a lot of memory",
                    f"The {name} process holds {mb / 1024:.1f} GB."
                    + (" Restarting the worker frees it." if worker else
                       " Pausing extraction lowers the load."), v,
                    "restart_worker" if worker else "pause_extraction")
    total = sum(x for x in by.values() if x)
    return _sig("memory", OK, "Memory use is normal", f"{total / 1024:.1f} GB in total"
                if total else "", v)


def probe_saturation(stats: Dict[str, int], hist: History) -> Dict[str, Any]:
    """503s and abandoned heavy reads since the last tick (the lanes' own counters)."""
    delta = {k: max(0, int(stats.get(k, 0)) - int(hist.lane_seen.get(k, 0)))
             for k in ("busy", "abandoned", "heavy", "coalesced")}
    hist.lane_seen = {k: int(stats.get(k, 0)) for k in delta}
    v = {"since_last_check": delta, "total": dict(stats)}
    if delta["busy"] >= 3:
        return _sig("saturation", WARN, "The engine turned requests away",
                    f"{delta['busy']} screen request(s) were refused as busy since the last "
                    "check. Pausing extraction frees the engine.", v, "pause_extraction")
    return _sig("saturation", OK, "The engine is answering", "", v)


_MODEL_WORDS = ("onnx", "embedder", "tokenizers", "not installed", "model")


def probe_models(js: Optional[sqlite3.Connection], now: float,
                 reason: Optional[str]) -> Dict[str, Any]:
    recent = 0
    if js is not None:
        try:
            for r in js.execute("SELECT reason, finished_at FROM import_item WHERE "
                                "state='failed' ORDER BY import_id DESC LIMIT 200"):
                age = _age_s(r["finished_at"], now)
                low = (r["reason"] or "").lower()
                if age is not None and age < 3600 and any(w in low for w in _MODEL_WORDS):
                    recent += 1
        except sqlite3.Error:
            pass
    v = {"unavailable": bool(reason), "recent_model_failures": recent}
    if reason or recent >= 3:
        return _sig("models", ALERT, "The search model is not available",
                    "Documents cannot be made searchable until CanonGraph restarts"
                    + (f" ({reason.split(':')[0]})." if reason else "."), v, "restart_worker")
    return _sig("models", OK, "Models are available", "", v)


# ── one tick ─────────────────────────────────────────────────────────────────────────────────

def collect(data_dir: str, hist: History, *, now: Optional[float] = None,
            procs: Optional[Dict[str, int]] = None, lane_stats: Optional[Dict[str, int]] = None,
            model_reason: Optional[str] = None,
            rss: Callable[[List[int]], Dict[int, float]] = rss_of) -> Dict[str, Any]:
    """Every signal for the memory in `data_dir`. Reads only; records the tick in `hist`."""
    now = time.time() if now is None else now
    th = thresholds()
    t0 = time.monotonic()
    log = _ro(os.path.join(data_dir, "log.sqlite"))
    js = _ro(os.path.join(data_dir, "extraction_jobs.sqlite"))
    try:
        head = _head(log)
        signals = [probe_database(data_dir, log, hist, now, th)]
        signals += probe_imports(js, now, hist, th)
        signals += probe_extraction(js, head, now, hist, th)
        signals.append(probe_sources(data_dir))
        signals.append(probe_memory(procs or {}, th, rss))
        signals.append(probe_saturation(lane_stats or {}, hist))
        signals.append(probe_models(js, now, model_reason))
        queued = None
        for s in signals:
            if s["key"] == "import_queue":
                queued = (s.get("value") or {}).get("queued")
        db = next((s["value"] for s in signals if s["key"] == "database"), {})
        hist.add({"t": now, "head": head, "queued": queued,
                  "db": (db.get("log_bytes") or 0) + (db.get("wal_bytes") or 0),
                  "content": db.get("content_bytes"), "docsig": db.get("docsig")})
    finally:
        for c in (log, js):
            if c is not None:
                c.close()
    worst = max((s["level"] for s in signals), key=lambda lv: _RANK[lv])
    return {"status": worst, "checked_at": datetime.fromtimestamp(now, timezone.utc).isoformat(),
            "took_ms": round((time.monotonic() - t0) * 1000, 1),
            "signals": signals,
            "problems": [s for s in signals if s["level"] != OK]}


# ── the monitor (one per engine process; a timer thread) ─────────────────────────────────────

class Monitor:
    def __init__(self, S):
        self.S = S
        self.hist: Dict[str, History] = {}
        self.last: Dict[str, Dict[str, Any]] = {}
        self._wake = threading.Event()
        self._stop = threading.Event()
        self._lock = threading.Lock()
        self._thread: Optional[threading.Thread] = None

    def _context(self):
        S = self.S
        r = S._resolved()
        dd = getattr(r, "data_dir", None)
        procs = {"engine": os.getpid()}
        try:
            from . import bgworker
            for lane_name, info in bgworker.running(dd).items():
                procs[f"{lane_name} worker"] = info.get("pid")
        except Exception:  # noqa: BLE001
            pass
        stats: Dict[str, int] = {}
        try:
            from . import lanes
            stats = lanes.stats()
        except Exception:  # noqa: BLE001
            pass
        reason = None
        try:
            from . import onnx_embed
            reason = onnx_embed.unavailable_reason()
        except Exception:  # noqa: BLE001
            pass
        return dd, procs, stats, reason

    def tick(self) -> Optional[Dict[str, Any]]:
        try:
            dd, procs, stats, reason = self._context()
        except Exception:  # noqa: BLE001 — no memory resolved yet
            return None
        if not dd:
            return None
        try:                                  # cg169: journals of side databases / closed projects
            from . import journals
            from .profile import canongraph_home
            journals.housekeeping(canongraph_home(), dd)
        except Exception:  # noqa: BLE001
            _log.debug("journal housekeeping skipped", exc_info=True)
        key = os.path.realpath(dd)
        with self._lock:
            hist = self.hist.setdefault(key, History())
            snap = collect(dd, hist, procs=procs, lane_stats=stats, model_reason=reason)
            self.last[key] = snap
        if snap["problems"]:
            _log.info("health: %s", ", ".join(f"{p['key']}={p['level']}"
                                              for p in snap["problems"]))
        return snap

    def _loop(self, stop: threading.Event) -> None:
        from . import bgpriority
        bgpriority.never_create()       # cg277: a tick after the wait never creates a project
        while not stop.is_set():
            try:
                self.tick()
            except Exception:  # noqa: BLE001 — the monitor never takes the engine down
                _log.debug("health tick failed", exc_info=True)
            self._wake.wait(max(5.0, thresholds()["interval_s"]))
            self._wake.clear()

    def ensure(self) -> None:
        if self._thread is None or not self._thread.is_alive():
            _LIVE.add(self)
            self._stop = threading.Event()          # each thread has its own, so a stop is final
            self._thread = threading.Thread(target=self._loop, args=(self._stop,),
                                            name="cg-health", daemon=True)
            self._thread.start()

    def stop(self, wait: float = 2.0) -> None:
        """Stop the timer thread (the test suite: a tick must not run in the next test's home)."""
        t = self._thread
        self._stop.set()
        self._wake.set()
        if t is not None and t.is_alive() and t is not threading.current_thread():
            t.join(wait)
        self._thread = None

    def now(self) -> None:
        """Ask for a fresh tick soon (after a fix)."""
        self._wake.set()

    def snapshot(self) -> Dict[str, Any]:
        """The last computed snapshot for the active memory — never computed here."""
        self.ensure()
        try:
            dd = self.S._resolved().data_dir
        except Exception:  # noqa: BLE001
            dd = None
        snap = self.last.get(os.path.realpath(dd)) if dd else None
        if snap is None:
            return {"status": "starting", "signals": [], "problems": [],
                    "detail": "The first health check is running."}
        return snap


_MONITOR: Optional[Monitor] = None
_LIVE: "weakref.WeakSet[Monitor]" = weakref.WeakSet()      # every monitor whose thread was started


def monitor(S) -> Monitor:
    global _MONITOR
    if _MONITOR is None or _MONITOR.S is not S:
        if _MONITOR is not None:
            _MONITOR.stop(0)                         # never leave a second timer ticking
        _MONITOR = Monitor(S)
    return _MONITOR


def stop_monitor(wait: float = 2.0) -> None:
    """Stop every monitor thread in this process (the current one and any made before it)."""
    for m in list(_LIVE):
        m.stop(wait)
    if _MONITOR is not None:
        _MONITOR.stop(wait)


# ── fixes ────────────────────────────────────────────────────────────────────────────────────

def _vacuum(store) -> Dict[str, Any]:
    """Checkpoint, VACUUM, checkpoint — under the store's write lock (the worker's own store)."""
    path = getattr(store, "db_path", None)
    before = _size(path) + _size(f"{path}-wal") if path else None
    t0 = time.monotonic()
    with store._lock:
        conn = store._conn
        _truncate(store)
        conn.execute("VACUUM")
        _truncate(store)
    after = _size(path) + _size(f"{path}-wal") if path else None
    return {"bytes_before": before, "bytes_after": after,
            "seconds": round(time.monotonic() - t0, 1)}


# cg157: how long "Compact database" waits for the readers in the journal before saying it could
# not empty it this time (the worker's own timed checkpoint keeps trying).
CHECKPOINT_WAIT_MS = 5000


def _truncate(store) -> Optional[Dict[str, Any]]:
    """Empty the journal: `store.checkpoint("TRUNCATE")` with a bounded wait (a store without it:
    the plain pragma)."""
    if hasattr(store, "checkpoint"):
        return store.checkpoint("TRUNCATE", CHECKPOINT_WAIT_MS)
    store._conn.execute("PRAGMA wal_checkpoint(TRUNCATE)")
    return None


def _import_running(js) -> bool:
    """Files are being read or documents are waiting to be (or being) extracted."""
    try:
        c = js.counts()
        return bool(js.imports_pending() or c.get("queued") or c.get("running"))
    except Exception:  # noqa: BLE001
        return False


VACUUM_LATER = ("Giving free space back (VACUUM) rewrites the whole database and holds every "
                "write while it runs, so it waits until the import has finished.")
VACUUM_WAITS = "The journal was emptied now. " + VACUUM_LATER
JOURNAL_BUSY = ("The journal could not be emptied right now: searches and the import kept "
                "reading it. CanonGraph keeps trying between documents.")


def _compact_now(S, out: Dict[str, Any]) -> bool:
    """The part of "Compact database" that is safe while an import runs: a bounded TRUNCATE
    checkpoint from this process (any connection may checkpoint). True when the journal is empty."""
    try:
        got = _truncate(S._store())
    except Exception as exc:  # noqa: BLE001
        out["checkpoint"] = {"error": f"{type(exc).__name__}: {exc}"}
        return False
    if got is not None:
        out["checkpoint"] = got
        return not got.get("busy") and not got.get("skipped")
    return True


def fix(S, action: str) -> Dict[str, Any]:
    """Apply one safe fix. Callers gate it (a write)."""
    if action not in FIXES:
        raise ValueError(f"unknown fix {action!r}; expected one of {', '.join(FIXES)}")
    js = S._job_store()
    out: Dict[str, Any] = {"action": action}
    if action == "retry_failed":
        from . import import_queue
        n = import_queue.retry_failed(S)
        if n:
            import_queue._start_reader(S)
        out["retried"] = n
    elif action == "pause_extraction":
        js.set_paused(True)
        out["paused"] = True
    elif action == "restart_worker":
        if not S._process_mode():
            out["restarted"] = 0
            out["note"] = "this engine runs no worker processes"
        else:
            from . import bgworker
            r = S._resolved()
            out["restarted"] = bgworker.stop(r.data_dir)
            # stop() dropped the memory from supervision: watch it again, so whichever lane has
            # work comes back (recovering every row the old workers held)
            bgworker.watch(r)
            if js.imports_pending():
                bgworker.ensure(r, "ingest")
            if js.counts().get("queued") or js.tasks_pending():
                bgworker.ensure(r, "extract")
    elif action == "compact_database":
        # cg157: during an import the VACUUM would hold every write for minutes on a large
        # memory, so only the journal is emptied now (what the "journal is not being emptied"
        # item needs) and the VACUUM waits for the import to finish — the answer says so.
        busy = _import_running(js)
        if busy:
            emptied = _compact_now(S, out)
            out["journal_emptied"] = emptied
            out["vacuum"] = "after_import"
            out["note"] = VACUUM_WAITS if emptied else JOURNAL_BUSY + " " + VACUUM_LATER
        if S._process_mode():
            from . import bgworker
            tid = js.add_task("vacuum")       # the worker defers it while documents wait
            if not tid:                       # cg197: it hit the worker's memory ceiling
                out["queued"] = False
                out["note"] = ("Compacting needed more memory than a background job may use on "
                               "this Mac, and nothing has changed since. It will be tried again "
                               "after the memory changes or the app is updated.")
            else:
                bgworker.ensure(S._resolved(), "extract")
                out["task"] = tid
                out["queued"] = True
        elif busy:
            out["queued"] = False
            out["note"] = out["note"].replace("it waits until the import has finished",
                                              "run Compact again when the import has finished")
        else:
            store = S._store()
            threading.Thread(target=lambda: _log.info("health: vacuum %s", _vacuum(store)),
                             name="cg-vacuum", daemon=True).start()
            out["queued"] = True
    monitor(S).now()
    return out


# ── REST ─────────────────────────────────────────────────────────────────────────────────────

def routes():
    import asyncio
    from starlette.responses import JSONResponse
    from starlette.routing import Route

    async def rest_health(request):
        """GET /v1/health — the monitor's last snapshot (computed on its timer, never here) plus,
        unless `?graph=0`, the graph-health report (cg34; computed here, off the event loop)."""
        from . import server as S
        out = dict(monitor(S).snapshot())
        if request.query_params.get("graph", "1") not in ("0", "false"):
            from .lanes import light
            rep = await light(report_cached, S)    # cg156: never waits on a heavy route
            out = {**rep, **out}
        return JSONResponse(out)

    async def rest_fix(request):
        """POST /v1/health/fix {action} — one of the safe fixes (a write: gated)."""
        from . import server as S
        if S._read_only():
            raise S._RestError(403, "read-only mode (CG_READ_ONLY=1): writes are disabled")
        S._require_write_role()
        body = await S._rest_body(request)
        action = body.get("action")
        if action not in FIXES:
            raise S._RestError(400, f"'action' must be one of {', '.join(FIXES)}")
        return JSONResponse(await asyncio.to_thread(fix, S, action))

    return [Route("/v1/health", rest_health, methods=["GET"]),
            Route("/v1/health/fix", rest_fix, methods=["POST"])]
