"""Graph 2.0 E2 — move an EXISTING memory onto the Graph 2.0 diligence topology, reversibly.

WHY. Graph 2.0's table records, cell-cited figures and typed table links (tabular/expand.py,
tabular/backfill.py) only switch on for a memory whose schema can hold them: one with a
`business_unit` type and no active `opportunity` row type. A data room imported
before 4.0 still carries the old universal topology, so installing the new version changed nothing
on it. This moves such a memory onto the diligence vocabulary; everything else then takes effect
through its ordinary trigger (the table-links backfill the desktop engine queues on open, spine
admission and the document layer as derived views, linking in the curator's runs).

WHAT THE SWITCH IS. ONE `topology_set` schema event (actor `policy:graph2-migration`), built by
`target_spec` from the diligence topology and the memory's current schema:

  * a type both have (organization, person, product, place, deal, fund, dataset) takes the
    diligence description, but KEEPS its identity (resolution keys — no entity id moves) and every
    property it already had (no value is dropped);
  * a type only the diligence topology has (business_unit, contract) is added;
  * `project` stays active (a spine type of the diligence spine with no diligence definition);
    every other old type (metric, topic, event, task, decision, opportunity, technology, ...) is
    RETIRED: its rows, mentions, evidence and history are kept and a `type_restored` brings them
    back, but it leaves the extraction schema — its names stay searchable text, not nodes.
    Opportunity rows are the table's records after the backfill, not nodes;
  * relationships: the diligence vocabulary, plus every old relationship the diligence topology
    does not define (so no existing edge loses its declaration). A relationship key both define
    takes the diligence definition (its existing edges are kept as they were written).

A person's decisions (accepts, rejections, merges, aliases, edits, confirmations) are events the
switch does not touch; a merge or an alias holds across it because no entity id changes.

REVERSIBLE. `undo` takes back, newest first, every table-links backfill run that started after the
switch (tabular/backfill.undo purges exactly its events), then appends the INVERSE schema change
(schema_ops.inverse: a `set_topology` back to the previous spec). The projection is then the one the
memory had before (tests compare a digest of it). The switch and its undo are both in the log.

ZERO-FRICTION. The app offers it on open for a data-room memory (`assess`); pressing Upgrade queues
a worker task (`run_task`) that first BACKS UP the memory directory (`backup` — SQLite's online
backup API for the databases, so a memory in use copies consistently), then switches, then queues
the table-links backfill — all in the worker process, never in the process that answers the app.
`canongraph graph2` runs / previews / undoes it by hand.

Machine-local bookkeeping (progress, the backup's path) lives in `graph2_migration.json` beside the
memory; whether a memory IS migrated is read from the log.
"""
from __future__ import annotations

import copy
import hashlib
import json
import logging
import os
import shutil
import sqlite3
import threading
import time
from datetime import datetime, timezone
from typing import Any, Callable, Dict, List, Optional

_log = logging.getLogger("canongraph")

ACTOR = "policy:graph2-migration"
REASON = "Graph 2.0: move this memory onto the diligence topology"
TASK = "graph2_migration"
STATE_FILE = "graph2_migration.json"
BACKUP_DIR = ".backup"
KEEP_BACKUPS = 2
# A spine type of the diligence spine that the diligence topology does not define: kept active.
KEEP_ACTIVE = frozenset({"project"})
# Document types (doctypes/classify.py) that mark a data room.
DATA_ROOM_TYPES = frozenset({
    "expert_call", "ip_schedule", "cap_table", "contract", "fdd", "cdd", "legal_dd", "dd_report",
    "deal_note", "board_pack", "pipeline_export", "census", "org_chart", "financial_model",
    "investor_deck"})
DATA_ROOM_MIN_DOCS = 3
DATA_ROOM_MIN_SHARE = 0.25
NOT_OFFERED_VERTICALS = frozenset({"personal", "demo"})
# Caches that are rebuilt on demand and are not worth a copy in the backup.
_SKIP_BACKUP = frozenset({"embed_cache.sqlite", "extract_cache.sqlite", "engine.lock"})


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


# ── the target schema ───────────────────────────────────────────────────────────────────────────

def diligence_topology():
    from .topology import load_topology
    return load_topology(os.path.join(os.path.dirname(__file__), "topologies", "diligence.yaml"))


def graph2_ready(topo) -> bool:
    """Can this schema take the Graph 2.0 UPGRADE (spine, segments, the topology switch)? A
    `business_unit` type and no active `opportunity` row type. (The table expansion itself - rows
    as records - is `expand.enabled`, which a deal-flow schema with `opportunity` now gets too.)"""
    keys = {e.key for e in getattr(topo, "entities", []) or [] if not getattr(e, "retired", False)}
    return "business_unit" in keys and "opportunity" not in keys


def _strip_lineage(spec: Dict[str, Any]) -> Dict[str, Any]:
    spec = copy.deepcopy(spec)
    for e in spec.get("entities") or []:
        e.pop("type_id", None)
        e.pop("property_ids", None)
    for r in spec.get("relationships") or []:
        r.pop("rel_id", None)
        r.pop("property_ids", None)
    return spec


def _union(a: List[Any], b: List[Any]) -> List[Any]:
    out = list(a or [])
    for x in b or []:
        if x not in out:
            out.append(x)
    return out


def _merge_type(new: Dict[str, Any], old: Dict[str, Any]) -> Dict[str, Any]:
    """A type both topologies define: the diligence wording, the memory's identity and data."""
    out = copy.deepcopy(new)
    old_rk = old.get("resolution_keys") or ["name"]
    if (out.get("resolution_keys") or ["name"]) != old_rk:
        out["resolution_keys"] = list(old_rk)          # never move an entity id
    out["properties"] = _union(out.get("properties"), old.get("properties"))
    for f in ("property_descriptions", "property_types", "coercions", "value_types", "enums",
              "synonyms"):
        if old.get(f):
            merged = dict(old[f])
            merged.update(out.get(f) or {})
            out[f] = merged
    for f in ("single_valued", "personal_name_keys"):
        if old.get(f) or out.get(f):
            out[f] = _union(out.get(f), old.get(f))
    if old.get("retired"):
        out["retired"] = True
    for f in ("references",):
        if old.get(f) and not out.get(f):
            out[f] = copy.deepcopy(old[f])
    return out


def target_spec(current) -> Dict[str, Any]:
    """The spec `current` (a Topology) becomes. Pure; see the module docstring for the rules."""
    from .schema_log import spec_of
    cur = _strip_lineage(spec_of(current))
    out = _strip_lineage(spec_of(diligence_topology()))
    ents = {e["key"]: e for e in out.get("entities") or []}
    for e in cur.get("entities") or []:
        k = e["key"]
        if k in ents:
            ents[k].update(_merge_type(ents[k], e))
        else:
            ne = copy.deepcopy(e)
            if k not in KEEP_ACTIVE:
                ne["retired"] = True
            out.setdefault("entities", []).append(ne)
    rels = {r["key"]: r for r in out.get("relationships") or []}
    for r in cur.get("relationships") or []:
        if r["key"] in rels:
            nr = rels[r["key"]]
            if r.get("properties"):
                nr["properties"] = _union(nr.get("properties"), r.get("properties"))
        else:
            out.setdefault("relationships", []).append(copy.deepcopy(r))
    ids = {q.get("id") for q in out.get("queries") or []}
    for q in cur.get("queries") or []:
        if q.get("id") not in ids:
            out.setdefault("queries", []).append(copy.deepcopy(q))
    for f in ("metrics", "pruning"):
        if cur.get(f) and not out.get(f):
            out[f] = copy.deepcopy(cur[f])
    return _valid_spec(out, cur)


def _valid_spec(out: Dict[str, Any], cur: Dict[str, Any]) -> Dict[str, Any]:
    """Validate; an old named query the merged schema cannot run is dropped (queries are
    conveniences, not data), anything else is a bug and raises."""
    from .topology import Topology, validate_topology
    old_q = {q.get("id") for q in cur.get("queries") or []}
    for _ in range(len(out.get("queries") or []) + 1):
        issues = validate_topology(Topology.model_validate(out))
        if not issues:
            return out
        bad = {q.get("id") for q in out.get("queries") or []
               if q.get("id") in old_q and any(str(q.get("id")) in str(i) for i in issues)}
        if not bad:
            raise ValueError(f"the Graph 2.0 schema does not validate: {issues}")
        out["queries"] = [q for q in out["queries"] if q.get("id") not in bad]
    raise ValueError("the Graph 2.0 schema does not validate")


# ── is this a data room, and where does it stand ─────────────────────────────────────────────────

def _migrations(store) -> List[Dict[str, Any]]:
    """Every Graph 2.0 switch in the log, oldest first: {change_id, at, undone_by}."""
    from .schema_log import read_schema_events
    evs = read_schema_events(store)
    out, undone = [], {}
    for e in evs:
        p = e.get("payload") or {}
        if isinstance(p, str):
            p = json.loads(p)
        if p.get("undoes") is not None:
            undone[int(p["undoes"])] = int(e["event_id"])
        if e.get("kind") == "topology_set" and p.get("actor") == ACTOR and p.get("undoes") is None:
            out.append({"change_id": int(e["event_id"]), "at": p.get("at")})
    for m in out:
        m["undone_by"] = undone.get(m["change_id"])
    return out


def live_migration(store) -> Optional[Dict[str, Any]]:
    """The switch in force (not undone), or None."""
    live = [m for m in _migrations(store) if not m.get("undone_by")]
    return live[-1] if live else None


def _documents(store, stale_ok: bool = False) -> Dict[str, Any]:
    by: Dict[str, int] = {}
    n = 0
    try:
        from .doctypes import fold
        got = fold.types(store, stale_ok=True) if stale_ok else fold.types(store)
        for t in got.values():
            n += 1
            k = (t or {}).get("type") or "other"
            by[k] = by.get(k, 0) + 1
    except Exception:  # noqa: BLE001 - typing is a hint; no types reads as "not a data room"
        _log.debug("graph2: document typing failed", exc_info=True)
    dr = sum(v for k, v in by.items() if k in DATA_ROOM_TYPES)
    return {"documents": n, "data_room_documents": dr, "by_type": by}


def assess(S, stale_ok: bool = False) -> Dict[str, Any]:
    """Should the app offer the upgrade? `{offer, state, reason, documents, data_room_documents,
    by_type, vertical, migrated}`. Read-only and cheap (the document types are a cached fold)."""
    s = S._store()
    topo = S._topo()
    docs = _documents(s, stale_ok=stale_ok)        # cg159: the status poll may take the last types
    live = live_migration(s)
    out: Dict[str, Any] = {"vertical": getattr(topo, "vertical", None), **docs,
                           "migrated": live is not None, "change_id": (live or {}).get("change_id")}
    if live is not None:
        return {**out, "offer": False, "state": "migrated", "reason": "already on Graph 2.0"}
    if graph2_ready(topo):
        return {**out, "offer": False, "state": "ready",
                "reason": "this memory's schema already takes Graph 2.0"}
    if out["vertical"] in NOT_OFFERED_VERTICALS:
        return {**out, "offer": False, "state": "not_data_room",
                "reason": f"a {out['vertical']} memory is not a data room"}
    dr, n = docs["data_room_documents"], docs["documents"]
    if dr < DATA_ROOM_MIN_DOCS or dr < DATA_ROOM_MIN_SHARE * n:
        return {**out, "offer": False, "state": "not_data_room",
                "reason": f"{dr} of {n} documents look like a data room's"}
    return {**out, "offer": True, "state": "offered",
            "reason": f"{dr} of {n} documents look like a data room's (financials, contracts, "
                      f"pipeline exports, decks)"}


def preview(S) -> Dict[str, Any]:
    """What the switch would change, before it runs. Mutates nothing."""
    s = S._store()
    cur = S._topo()
    spec = target_spec(cur)
    cur_keys = {e.key: e for e in cur.entities}
    counts = {r["t"]: r["n"] for r in s.query(
        "SELECT entity_type AS t, COUNT(*) AS n FROM entity WHERE demoted = 0 GROUP BY 1")}
    retire = sorted(e["key"] for e in spec["entities"]
                    if e.get("retired") and not getattr(cur_keys.get(e["key"]), "retired", False))
    added = sorted(e["key"] for e in spec["entities"] if e["key"] not in cur_keys)
    rel_keys = {r.key for r in cur.relationships}
    tables = 0
    try:
        from .tabular import backfill
        tables = len(backfill.candidates(S))
    except Exception:  # noqa: BLE001
        pass
    return {**assess(S), "retire": [{"type": t, "entities": int(counts.get(t, 0))} for t in retire],
            "kept_as_mentions": sum(int(counts.get(t, 0)) for t in retire),
            "add_types": added,
            "add_relationships": sorted(r["key"] for r in spec["relationships"]
                                        if r["key"] not in rel_keys),
            "documents_with_tables": tables}


# ── machine-local bookkeeping ───────────────────────────────────────────────────────────────────

def _state_path(S) -> Optional[str]:
    d = getattr(S._resolved(), "data_dir", None)
    return os.path.join(d, STATE_FILE) if d else None


def load_state(S) -> Dict[str, Any]:
    try:
        with open(_state_path(S)) as f:
            st = json.load(f)
        if isinstance(st, dict):
            st.setdefault("runs", [])
            return st
    except Exception:  # noqa: BLE001
        pass
    return {"runs": []}


def _save_state(S, st: Dict[str, Any]) -> None:
    p = _state_path(S)
    if not p:
        return
    from .private_fs import write_private        # a temp name of its own per writer (s7/M1)
    write_private(p, json.dumps(st, sort_keys=True, default=str))


def _locked_update(S, change: Callable[[Dict[str, Any]], None]) -> None:
    """s7/M1: load the state, change that fresh copy and save it under a lock shared by every
    process on this project, so two engines never overwrite each other's runs."""
    from .xlock import file_lock
    p = _state_path(S)
    if not p:
        return
    with file_lock(p + ".lock"):
        st = load_state(S)
        change(st)
        _save_state(S, st)


def _update(S, run: Dict[str, Any], progress: Optional[Callable] = None, **kw) -> None:
    run.update(kw)

    def put(st):
        st["runs"] = [r for r in st["runs"] if r.get("run_id") != run["run_id"]] + [run]
    _locked_update(S, put)
    if progress:
        try:
            progress(dict(run))
        except Exception:  # noqa: BLE001
            pass


# ── backup ──────────────────────────────────────────────────────────────────────────────────────

def backup(S) -> str:
    """Copy the memory directory to `<home>/.backup/<memory>/graph2-<time>/` and return the path.
    Databases go through SQLite's online backup API (a consistent snapshot of a memory in use);
    WAL/SHM side files, the engine lock and the two pure caches are not copied. The newest
    `KEEP_BACKUPS` Graph 2.0 copies of a memory are kept."""
    from .profile import canongraph_home
    r = S._resolved()
    src = r.data_dir
    if not src or not os.path.isdir(src):
        raise ValueError("this memory has no directory to back up")
    root = os.path.join(canongraph_home(), BACKUP_DIR, r.name)
    dest = os.path.join(root, "graph2-" + datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S%fZ"))
    os.makedirs(dest)
    for base, dirs, files in os.walk(src):
        rel = os.path.relpath(base, src)
        os.makedirs(os.path.join(dest, rel), exist_ok=True)
        for f in files:
            if f in _SKIP_BACKUP or f.endswith(("-wal", "-shm", ".tmp")):
                continue
            sp, dp = os.path.join(base, f), os.path.join(dest, rel, f)
            if f.endswith(".sqlite"):
                a = sqlite3.connect(f"file:{sp}?mode=ro", uri=True, timeout=60)
                b = sqlite3.connect(dp)
                try:
                    a.backup(b)
                finally:
                    b.close()
                    a.close()
            else:
                shutil.copy2(sp, dp)
    old = sorted(d for d in os.listdir(root) if d.startswith("graph2-"))
    for d in old[:-KEEP_BACKUPS]:
        shutil.rmtree(os.path.join(root, d), ignore_errors=True)
    return dest


# ── the switch ──────────────────────────────────────────────────────────────────────────────────

def _queue_backfill(S) -> str:
    """The ordinary trigger: hand the table-links backfill to the worker (desktop engine), or say
    it is the caller's to run (an inline engine / the CLI)."""
    if not S._process_mode():
        return "inline"
    from . import bgworker
    js = S._job_store()
    S._queue_table_backfill(js)
    bgworker.ensure(S._resolved(), "extract")
    return "queued"


def run(S, progress: Optional[Callable[[Dict], None]] = None, *, do_backup: bool = True,
        backfill: str = "auto", use_model: bool = True, force: bool = False) -> Dict[str, Any]:
    """Back up, switch, then let the table-links backfill run. `backfill`: "auto" (queue it to the
    worker in the desktop engine, run it here otherwise), "inline", "none"."""
    t0 = time.monotonic()
    a = assess(S)
    if a["state"] in ("migrated", "ready"):
        return {"state": "nothing_to_do", "reason": a["reason"]}
    if not a["offer"] and not force:
        return {"state": "refused", "reason": a["reason"], "assessment": a}
    s = S._store()
    run_ = {"run_id": f"g2-{s.head_event_id()}-{int(time.time())}", "state": "starting",
            "started_at": _now(), "head_before": s.head_event_id(), "pid": os.getpid()}
    _update(S, run_, progress)
    try:
        if do_backup:
            _update(S, run_, progress, state="backing_up")
            _update(S, run_, progress, backup=backup(S))
        _update(S, run_, progress, state="switching")
        spec = target_spec(S._topo())
        out = S._apply_schema_job_safe(S._resolved(), "set_topology", {"spec": spec},
                                       actor=ACTOR, reason=REASON)
        if out.get("error"):
            # the switch event is appended BEFORE the rebuild: a failed rebuild leaves the memory
            # on Graph 2.0, so keep the change id (the app's Undo needs it)
            ids = out.get("change_ids") or []
            extra = {"change_id": ids[-1]} if ids else {}
            _update(S, run_, progress, state="failed", error=out["error"], pid=None,
                    finished_at=_now(), **extra)
            return {**run_, "code": out.get("code")}
        _update(S, run_, progress, change_id=out["change_ids"][-1],
                switch_seconds=round(time.monotonic() - t0, 1))
        mode = backfill
        if mode == "auto":
            mode = "queued" if _queue_backfill(S) == "queued" else "inline"
        if mode == "inline":
            from .tabular import backfill as _bf
            _update(S, run_, progress, state="backfilling")
            rep = _bf.run(S, use_model=use_model,
                          progress=lambda r: _update(S, run_, progress, backfill=r))
            _update(S, run_, progress, backfill=rep)
        _update(S, run_, progress, state="done", backfill_mode=mode, pid=None,
                finished_at=_now(), seconds=round(time.monotonic() - t0, 1))
        return run_
    except Exception as exc:  # noqa: BLE001 - recorded; a half-done switch is undoable
        _log.warning("graph2 migration failed", exc_info=True)
        _update(S, run_, progress, state="failed", error=f"{type(exc).__name__}: {exc}",
                pid=None, finished_at=_now())
        return run_


def undo(S, progress: Optional[Callable[[Dict], None]] = None) -> Dict[str, Any]:
    """Take the switch back: every table-links backfill run since it (newest first), then the
    inverse schema change. Refused while a backfill since the switch is still running."""
    from . import schema_ops
    from .tabular import backfill as _bf
    s = S._store()
    live = live_migration(s)
    if live is None:
        return {"state": "nothing_to_undo"}
    cid = live["change_id"]
    t0 = time.monotonic()
    runs = [r for r in _bf.load_state(S)["runs"]
            if int(r.get("head_before") or 0) >= cid and not r.get("undone")]
    for r in runs:
        if r.get("status") == "running" and _bf._alive(r.get("pid")):
            return {"state": "busy", "reason": "the table-links backfill is still running — "
                                               "undo once it finishes or stops"}
    undone = []
    for r in reversed(runs):
        res = _bf.undo(S, r["run_id"], actor=ACTOR)
        undone.append({"run_id": r["run_id"], "state": res.get("state"),
                       "removed": res.get("removed")})
        if progress:
            progress({"state": "undoing_backfill", "runs": undone})
    op, params = schema_ops.inverse(S._store(), cid)
    out = S._apply_schema_job_safe(S._resolved(), op, params, actor=ACTOR,
                                   reason=f"undo of change {cid} (Graph 2.0)", undoes=cid)
    if out.get("error"):
        return {"state": "failed", "error": out["error"], "code": out.get("code"),
                "backfill_undone": undone}
    def mark_undone(st):
        for r in st["runs"]:
            if r.get("change_id") == cid:
                r["undone"] = True
                r["undone_at"] = _now()
    _locked_update(S, mark_undone)
    return {"state": "undone", "change_id": cid, "undo_change_id": out["change_ids"][-1],
            "backfill_undone": undone, "seconds": round(time.monotonic() - t0, 1)}


# ── the app's view and the worker task ──────────────────────────────────────────────────────────

def status(S) -> Dict[str, Any]:
    """What the app shows: the assessment, the last run's progress, the backfill's progress (the
    worker's control row) and whether Undo is available."""
    out = assess(S, stale_ok=True)
    st = load_state(S)
    last = st["runs"][-1] if st["runs"] else None
    if last is not None:
        if last.get("state") not in ("done", "failed") and last.get("pid") and \
                not _alive(last.get("pid")):
            last = {**last, "state": "interrupted"}
        out["run"] = last
    try:
        if S._process_mode():
            js = S._job_store()
            out["task_pending"] = js.task_pending(TASK)
            from .tabular import backfill as _bf
            out["backfill"] = js.get_control(_bf.TASK)
            out["backfill_pending"] = js.task_pending(_bf.TASK)
    except Exception:  # noqa: BLE001
        pass
    out["can_undo"] = out.get("migrated", False)
    dar = decisions_at_risk(S, allow_building=True) if out["can_undo"] else 0
    if dar is None:
        # cg165: the first count after a start is being made behind this answer (it took 303 s
        # on 1 Dec, on the request); the page should treat the count as unknown and poll again
        out["decisions_at_risk"] = None
        out["decisions_at_risk_state"] = "building"
        out["retry_after"] = 5
    else:
        out["decisions_at_risk"] = dar
    return out


def _run_decisions(s, run_id: str, ids) -> int:
    """How many findings of this backfill run the person decided since (accept / reject / resolve):
    the distinct proposals of the run's *untagged* events (the later decisions its undo purges)."""
    ids = list(ids)
    if not ids:
        return 0
    with s._lock:
        rows = s._conn.execute(
            "SELECT json_extract(payload, '$._prov.run'), json_extract(payload, '$.proposal_id'), kind "
            f"FROM event_log WHERE event_id IN ({','.join('?' * len(ids))})", ids).fetchall()
    return len({r[1] for r in rows if r[0] != run_id and r[1] and r[2] != "proposal_created"})


DAR_NAME = "graph2_decisions_at_risk"


def _dar_saved(S, s, key) -> Optional[int]:
    """cg165: the last SAVED count (`derived/graph2_decisions_at_risk.json`, beside the project, so
    it survives a restart) when it may serve now: same backfill-runs key and no rewrite of the log
    since it was counted other than this process's recorded undo steps — the conflicts base's rule
    (`conflicts.service._rewrites_ok`). Never across a redaction or any other rewrite."""
    from . import derived
    from .conflicts import service as _cs
    got = derived.load_any(s, DAR_NAME)
    if not got:
        return None
    sig, view = got
    try:
        if view.get("key") != json.loads(json.dumps(key)):
            return None
        cur = s.log_signature()
        if not _cs._rewrites_ok(s, sig, cur):
            return None
        return int(view["n"])
    except Exception:  # noqa: BLE001
        return None


def _dar_save(s, sig, key, n) -> None:
    try:
        from . import derived
        if sig is not None:
            derived.save(s, DAR_NAME, sig, {"key": json.loads(json.dumps(key)), "n": int(n)})
    except Exception:  # noqa: BLE001
        _log.debug("graph2: saving the decisions-at-risk count failed", exc_info=True)


def _dar_compute_and_save(S, key) -> int:
    s = S._store()
    sig = s.log_signature()
    n = _decisions_at_risk(S)
    # saved under the signature read BEFORE counting: a later write makes it older, never newer
    _dar_save(s, sig, key, n)
    return n


def decisions_at_risk(S, allow_building: bool = False) -> Optional[int]:
    """Decisions the person made since the upgrade that Undo would also remove (a decision about a
    finding the backfill filed goes with the finding). 0 when there are none or it can't be told.

    cg159: one count per log signature, single flight (`lastgood.serve`); on the desktop the
    Graph 2.0 status poll takes the last count while the log moves (refreshed behind, never across
    a rewrite). It scanned and refolded the whole log on every poll (371 s during an import)."""
    try:
        from . import lastgood
        from .tabular import backfill as _bf
        # the backfill runs are a file beside the log, not events: they are part of the key
        key = tuple((r.get("run_id"), r.get("head_before"), bool(r.get("undone")))
                    for r in _bf.load_state(S)["runs"])
        s = S._store()
        if allow_building and lastgood.stale_allowed() and not lastgood.holds_store_lock(s):
            # cg165: THE FIRST COUNT NEVER HOLDS A REQUEST. With nothing counted in this process
            # yet, answer the last saved count (or "building", None) and count behind.
            e = lastgood._entry(s, (DAR_NAME, key))
            with lastgood._G:
                has = e.has
            if not has:
                # cg165b: a write of THIS process since the count was taken (the person's own
                # decision): the saved count and "building" are both inexact, and the Undo warning
                # must be exact right after the person's own action (cg159 `own_exact`) - counted
                # now, fresh, so a compute that started before the write is not reused
                try:
                    from . import derived
                    # cg223: its OWN mark, taken the first time this process asks. Not the
                    # `lastgood:` mark: a background count re-marks that one when it STARTS, so
                    # a write that fell between the request and that start was read as "nothing
                    # written since" and the saved count from before it was served (7, not 8).
                    own = not derived.external_only(s, f"dar-first:{DAR_NAME}")
                except Exception:  # noqa: BLE001
                    own = False
                if own:
                    got, _stale = lastgood.serve(s, DAR_NAME, key,
                                                 lambda: _dar_compute_and_save(S, key),
                                                 fresh=True)
                    return int(got)

                def refresh():
                    lastgood.serve(s, DAR_NAME, key, lambda: _dar_compute_and_save(S, key),
                                   fresh=True)

                def still_stale():
                    with lastgood._G:
                        return not e.has
                lastgood.refresh_behind(s, DAR_NAME + ":first", refresh, still_stale)
                return _dar_saved(S, s, key)
        got, stale = lastgood.serve(s, DAR_NAME, key,
                                    lambda: _dar_compute_and_save(S, key),
                                    own_exact=True)  # a decision made here is counted at once
        return int(got)
    except Exception:  # noqa: BLE001
        _log.debug("graph2: counting decisions at risk failed", exc_info=True)
        return 0


def _decisions_at_risk(S) -> int:
    """The exact count (uncached)."""
    try:
        from .tabular import backfill as _bf
        s = S._store()
        live = live_migration(s)
        if live is None:
            return 0
        n = 0
        for r in _bf.load_state(S)["runs"]:
            if int(r.get("head_before") or 0) >= live["change_id"] and not r.get("undone"):
                n += _run_decisions(s, r["run_id"], _bf._events_of_run(
                    s, r["run_id"], after=int(r.get("head_before") or 0), only_proposals=True))
        return n
    except Exception:  # noqa: BLE001 - a hint for the confirmation, never a reason to fail status
        _log.debug("graph2: counting decisions at risk failed", exc_info=True)
        return 0


def _alive(pid) -> bool:
    from .tabular.backfill import _alive as alive
    return alive(pid)


def run_task(S, js, task: Dict[str, Any]) -> None:
    """The worker's body for a `graph2_migration` task: payload {op: "migrate" | "undo"}."""
    op = (task.get("payload") or {}).get("op") or "migrate"
    js.set_control(TASK, {"state": "running", "op": op})
    if op == "undo":
        res = undo(S, progress=lambda r: js.set_control(TASK, {"op": op, **r}))
    else:
        res = run(S, progress=lambda r: js.set_control(TASK, {"op": op, **r}), backfill="none")
        if res.get("state") == "done":
            S._queue_table_backfill(js)          # the worker's own loop claims it next
    js.set_control(TASK, {"op": op, **res})


def start(S, op: str) -> Dict[str, Any]:
    """Begin `op` in the background: a worker task in the desktop engine, a thread otherwise."""
    if op not in ("migrate", "undo"):
        raise ValueError("op must be 'migrate' or 'undo'")
    if op == "migrate":
        a = assess(S)
        if not a["offer"]:
            return {"started": False, "reason": a["reason"], "state": a["state"]}
    elif live_migration(S._store()) is None:
        return {"started": False, "reason": "this memory is not on Graph 2.0", "state": "none"}
    if S._process_mode():
        from . import bgworker
        js = S._job_store()
        if js.task_pending(TASK):
            return {"started": False, "reason": "already running", "state": "running"}
        tid = js.add_task(TASK, {"op": op})
        if not tid:                 # cg198: it hit the worker's memory ceiling; refused, not queued
            from . import derived as _derived
            return {"started": False, "reason": _derived.TOO_LARGE, "state": "too_large"}
        bgworker.ensure(S._resolved(), "extract")
        return {"started": True, "task": tid, "op": op}
    with _THREAD_LOCK:
        t = _THREADS.get(op)
        if t is not None and t.is_alive():
            return {"started": False, "reason": "already running", "state": "running"}
        fn = (lambda: run(S)) if op == "migrate" else (lambda: undo(S))
        t = threading.Thread(target=fn, name=f"cg-graph2-{op}", daemon=True)
        _THREADS[op] = t
        t.start()
    return {"started": True, "op": op}


_THREADS: Dict[str, threading.Thread] = {}
_THREAD_LOCK = threading.Lock()


# ── measuring: a digest of the projection (tests and the E2 measurement) ──────────────────────

_DIGEST_SQL = (
    ("entity", "SELECT entity_id, entity_type, natural_key, properties, demoted FROM entity "
               "ORDER BY entity_id"),
    ("relationship", "SELECT rel_key, from_entity_id, to_entity_id, properties, demoted "
                     "FROM relationship ORDER BY rel_key, from_entity_id, to_entity_id"),
    ("mention", "SELECT chunk_id, entity_id, source FROM mention ORDER BY chunk_id, entity_id, "
                "source"),
    ("table_record", "SELECT COUNT(*) FROM table_record"),
    ("observation", "SELECT COUNT(*) FROM observation"),
)


def projection_digest(store) -> Dict[str, str]:
    """{table: sha256[:16]} over the projected rows that make the graph a person sees."""
    out = {}
    for name, sql in _DIGEST_SQL:
        try:
            rows = store.query(sql)
        except Exception:  # noqa: BLE001 - a table this memory never created
            rows = []
        if "COUNT(*)" in sql:
            out[name] = str(next(iter(rows[0].values())) if rows else 0)
            continue
        h = hashlib.sha256()
        for r in rows:
            h.update(json.dumps([r[k] for k in sorted(r)], sort_keys=True, default=str).encode())
            h.update(b"\n")
        out[name] = f"{len(rows)}:{h.hexdigest()[:16]}"
    return out


# ── REST ────────────────────────────────────────────────────────────────────────────────────────

def routes():
    import asyncio
    from starlette.responses import JSONResponse
    from starlette.routing import Route

    async def rest_graph2(request):
        """GET /v1/graph2 — the offer and progress (`?preview=1`: what the switch would change).
        POST /v1/graph2 {op: "migrate" | "undo"} — start it in the background (a memory-admin
        write: read-only / reader refused here, admin asserted before anything is queued)."""
        from . import server as S
        from .authz import MemoryAdminDenied
        if request.method == "GET":
            fn = preview if request.query_params.get("preview") in ("1", "true") else status
            if fn is status:
                # cg159: the status poll is served from caches (last types, last count): the
                # light pool, so a full default pool does not hold it
                from .lanes import light
                got = await light(fn, S)
            else:
                got = await asyncio.to_thread(fn, S)
            return JSONResponse(json.loads(json.dumps(got, default=str)))
        S._schema_write_guard()
        body = await S._rest_body(request)
        op = body.get("op")
        if op not in ("migrate", "undo"):
            raise S._RestError(400, "'op' must be 'migrate' or 'undo'")
        try:
            from . import schema_ops
            schema_ops._gate()
        except MemoryAdminDenied as e:
            raise S._RestError(403, str(e))
        return JSONResponse(await asyncio.to_thread(start, S, op))

    return [Route("/v1/graph2", rest_graph2, methods=["GET", "POST"])]
