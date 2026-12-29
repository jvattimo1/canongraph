"""Graph 2.0 L1 — table links for memories built before B3.

A memory imported before the table expansion (tabular/expand.py) stores its tables (the
`table_extracted` events) but has no `table_records`, typed links, cell-cited figures or spine
admission from them. This backfill runs the expansion over the tables ALREADY stored — no original
file, no text extraction — in three passes:

  1. RECORDS of every document first (so "another document's tables name X" is answered for all);
  2. per document: the mapping in force (the deterministic spec, a cached model / person mapping
     that verifies; a model mapping is asked for only when the curator is on — the consent — and
     within B2's own budgets), the spine-admitted entities as findings, the cell-cited figures;
  3. ONE subject pass + admission for the whole memory (relations to the subject, the subject's
     own figures, segments).

IDEMPOTENT: records are content-digested (a repeat appends nothing), findings are content-addressed,
figures are keyed on their cell. A document it finishes is remembered in `table_backfill.json`
(machine-local, next to the memory) at its version, so a document that expands to nothing is not
re-read on every open.

REVERSIBLE: every run is recorded with the events it appended (records, figure sets and figures,
findings and their decisions); `undo()` purges exactly those events (the sanctioned exception
`activity` undo uses), appends one contentless `activity_undone` marker and rebuilds — the log is
then what it was without the run. Cached model mappings are kept (a mapping is a reusable answer,
not a fact); a person's later decisions about backfilled findings are purged with them.

Automatic on open: the desktop engine queues a `table_backfill` worker task when the memory has
tables and no B3 records at all (`needed`). `canongraph table-links` runs / previews / undoes it.
`CG_TABLE_BACKFILL=off` disables the automatic one.
"""
from __future__ import annotations

import json
import logging
import os
import time
import uuid
from datetime import datetime, timezone
from typing import Any, Callable, Dict, List, Optional, Tuple

_log = logging.getLogger("canongraph")

TASK = "table_backfill"
STATE_FILE = "table_backfill.json"
ADMISSION_BATCH = 20


def auto_enabled() -> bool:
    return (os.getenv("CG_TABLE_BACKFILL") or "on").strip().lower() not in ("off", "0", "false", "no")


# ── state (machine-local, beside the memory) ─────────────────────────────────────────────────

def _state_path(S) -> Optional[str]:
    d = getattr(S._resolved(), "data_dir", None)
    return os.path.join(d, STATE_FILE) if d else None


def load_state(S) -> Dict[str, Any]:
    p = _state_path(S)
    try:
        with open(p) as f:
            st = json.load(f)
        if isinstance(st, dict):
            st.setdefault("done", {})
            st.setdefault("runs", [])
            return st
    except Exception:  # noqa: BLE001
        pass
    return {"done": {}, "runs": []}


def save_state(S, st: Dict[str, Any]) -> None:
    p = _state_path(S)
    if not p:
        return
    from ..private_fs import write_private       # a temp name of its own per writer (s7/M1)
    write_private(p, json.dumps(st, sort_keys=True))


def update_state(S, change: Callable[[Dict[str, Any]], None]) -> Dict[str, Any]:
    """s7/M1: load the state, apply `change` to that fresh copy and save it, all under a lock shared
    by every process on this project, so two writers (a backfill run, an extraction, an undo, in this
    engine or another) never overwrite each other's change. Hold it only for the change itself."""
    from ..xlock import file_lock
    p = _state_path(S)
    with file_lock(p + ".lock") if p else _unlocked():
        st = load_state(S)
        change(st)
        save_state(S, st)
    return st


def checkpoint(S, run: Dict[str, Any], done: Dict[str, Any]) -> None:
    """Save THIS run's record and the documents it finished, onto whatever the file holds now. The
    run holds its own copy of the state for hours; writing that copy back would drop a document
    another writer marked meanwhile and the other runs' records."""
    def put(st):
        for i, r in enumerate(st["runs"]):
            if r.get("run_id") == run["run_id"]:
                st["runs"][i] = run
                break
        else:
            st["runs"].append(run)
        st["done"].update(done)
    update_state(S, put)


class _unlocked:
    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False


# ── what there is to do ──────────────────────────────────────────────────────────────────────

def _table_docs(s) -> List[str]:
    with s._lock:
        rows = s._conn.execute("SELECT DISTINCT json_extract(payload, '$.doc_id') FROM event_log "
                               "WHERE kind='table_extracted'").fetchall()
    return sorted(r[0] for r in rows if r[0])


def _expanded_docs(s) -> set:
    """Documents that already have B3 output: records, or cell-cited table figures."""
    from . import figures as F, records as R
    out: set = set()
    with s._lock:
        try:
            R.ensure_schema(s._conn)
            out.update(r[0] for r in s._conn.execute("SELECT doc_id FROM table_record_doc"))
        except Exception:  # noqa: BLE001
            pass
        try:
            out.update(r[0] for r in s._conn.execute(
                "SELECT DISTINCT doc_id FROM observation WHERE extractor LIKE ?",
                (F.EXTRACTOR_PREFIX + "%",)))
        except Exception:  # noqa: BLE001 - no observation table yet
            pass
    return out


def _version_of(s, doc_id: str) -> Optional[str]:
    try:
        v = s.document_versions(doc_id)
        return v[-1]["document_version_id"] if v else None
    except Exception:  # noqa: BLE001
        return None


def _pending_extraction(S) -> set:
    """cg152: documents whose normal extraction is queued or running. Their stored tables are
    expanded BY that extraction (records, findings, figures); a backfill that took them would do
    the same work twice, and during an import that is every new document."""
    try:
        return set(S._job_store().pending_doc_ids())
    except Exception:  # noqa: BLE001 - no job table: nothing is waiting
        return set()


def note_expanded(S, doc_id: str, version_id: Optional[str]) -> None:
    """cg152: normal extraction expanded this document's tables (even to nothing), so it does not
    predate the expansion: remember it, so a document that expands to no records is not taken for
    an old one on every open. Never raises."""
    try:
        if not doc_id or not version_id:
            return
        def mark(st):
            st["done"][doc_id] = version_id
        if load_state(S)["done"].get(doc_id) != version_id:    # the common case writes nothing
            update_state(S, mark)
    except Exception:  # noqa: BLE001
        _log.debug("could not note %s as expanded", doc_id, exc_info=True)


_SETTLED = ("done", "failed", "superseded")


def _owed(st: Dict[str, Any]) -> set:
    """Documents an unfinished or partly failed run still owes (planned, records written, but
    their findings / figures not filed): their records exist, so "has B3 output" must not hide
    them (C1)."""
    out: set = set()
    for r in st.get("runs") or []:
        if r.get("status") == "undone":
            continue
        for d, ph in (r.get("progress") or {}).items():
            if ph not in _SETTLED:
                out.add(d)
    return out


def candidates(S, force: bool = False) -> List[Tuple[str, Optional[str]]]:
    """[(doc_id, version_id)] of current documents with stored tables that the backfill has not
    finished at this version: not marked done, and either without B3 output (records / cell-cited
    figures — the import expanded it) or still owed by an interrupted run. `force` takes every
    document with stored tables (the expansion is idempotent, so a repeat appends nothing).
    cg152: never a document whose normal extraction is queued or running — that does the work."""
    s = S._store()
    from . import service
    if not service.supports_tables(s):
        return []
    st = load_state(S)
    have = set() if force else _expanded_docs(s)
    owed = _owed(st)
    done = {} if force else st["done"]
    cur = {d["doc_id"] for d in s.current_documents()}
    waiting = _pending_extraction(S)
    out = []
    for d in _table_docs(s):
        if d not in cur or d in waiting or (d in have and d not in owed):
            continue
        v = _version_of(s, d)
        if not force and done.get(d) == v and v is not None:
            continue
        out.append((d, v))
    return out


def _unfinished(st: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    for r in reversed(st.get("runs") or []):
        if r.get("status") == "running":
            return r
    return None


def needed(S) -> bool:
    """The automatic trigger: the memory has stored tables the backfill has not finished — an
    interrupted run to resume, or documents with tables and no B3 output (M4: a memory with some
    post-B3 imports still backfills its older tables)."""
    try:
        if not S._table_expansion_on():
            return False
        s = S._store()
        from . import service
        if not service.supports_tables(s):
            return False
        if _unfinished(load_state(S)) is not None:
            return True
        return bool(candidates(S))
    except Exception:  # noqa: BLE001
        return False


# ── the run ──────────────────────────────────────────────────────────────────────────────────

def _payload_of(s, doc_id: str) -> Dict[str, Any]:
    from . import expand as X
    return {"doc_id": doc_id, "tables": X.load_payload_tables(s, doc_id)}


def _model_mappings(S, s, docs, use_model: bool, report: Dict[str, Any],
                    progress: Optional[Callable]) -> None:
    """B2 for the layouts no mapping covers yet — only when the curator is on (its setting is the
    consent to send passages to the person's agent), and inside B2's own per-document and
    per-memory budgets. Never raises."""
    settings = S._table_map_settings() if use_model else None
    report["model_mapping"] = "on" if settings else "off"
    if not settings:
        return
    from . import model_map as MM
    try:
        from .. import subject_links as SL
        subj = (SL.confirmation(s) or {}).get("subject")
    except Exception:  # noqa: BLE001
        subj = None
    topo = S._topo()
    r = S._resolved()
    calls = 0
    for doc_id, _v in docs:
        try:
            rep = MM.ensure_payload_mappings(
                s, _payload_of(s, doc_id), topo, subj, settings,
                memory_key=r.data_dir or r.name,
                alive=lambda d=doc_id: s.get_document(d) is not None)
            calls += int(rep.get("calls") or 0)
            if rep.get("aborted"):
                break
        except Exception:  # noqa: BLE001
            _log.warning("table backfill: mapping for %s failed", doc_id, exc_info=True)
    report["model_calls"] = calls


def _records_pass(S, s, docs, report: Dict[str, Any], run: Dict[str, Any], st) -> None:
    from . import records as R
    n = 0
    prog = run["progress"]
    for i, (doc_id, vid) in enumerate(docs):
        if prog.get(doc_id) == "records":
            continue                     # cg152: an interrupted run already filed this one
        try:
            chunks = s.document_chunks(vid) if vid else []
            text = (s.get_document(doc_id) or {}).get("text") or ""
            plan = S._expanded_table_plan(doc_id, s, chunks, text)
            rec = plan.get("records")
            if rec:
                src = (s.get_document(doc_id) or {}).get("source")
                with s.write_lock():
                    if R.write_records(s, {**rec, "document_version_id": vid, "source": src},
                                       materialize=False):
                        n += 1
            if prog.get(doc_id) == "planned":
                prog[doc_id] = "records"
        except Exception:  # noqa: BLE001
            report["errors"] = report.get("errors", 0) + 1
            _log.warning("table backfill: records of %s failed", doc_id, exc_info=True)
        if (i + 1) % ADMISSION_BATCH == 0:
            s.apply_incremental()
            checkpoint(S, run, {})
    s.apply_incremental()
    checkpoint(S, run, {})
    report["record_documents"] = n


def preview(S, force: bool = False, detail: bool = False) -> Dict[str, Any]:
    """What a run would read, without writing: the documents and their table counts. `detail`:
    also plan every document (no model, no write) and say what the run would ADD — figures per
    measure (`observations`: new / already present / subject not a node yet — `after_findings`: of
    those, the ones whose subject this run files / earlier figures the new set retires) and findings (`findings`: new entities per type, row links per relation, those
    already in the graph)."""
    s = S._store()
    docs = candidates(S, force=force)
    out: Dict[str, Any] = {"documents": len(docs),
                           "tables": sum(len(_payload_of(s, d).get("tables") or []) for d, _ in docs),
                           "expansion_enabled": bool(S._table_expansion_on())}
    if detail and out["expansion_enabled"]:
        out.update(_detail(S, s, docs))
    return out


def _detail(S, s, docs) -> Dict[str, Any]:
    from . import figures as F
    obs: Dict[str, Any] = {"new": 0, "present": 0, "unresolved": 0, "refused": 0,
                           "would_retire": 0, "parts": 0, "by_measure": {},
                           "after_findings": {}}
    fnd: Dict[str, Any] = {"entities_new": {}, "relations_new": {}, "relations_present": 0}
    for doc_id, vid in docs:
        chunks = s.document_chunks(vid) if vid else []
        text = (s.get_document(doc_id) or {}).get("text") or ""
        plan = S._expanded_table_plan(doc_id, s, chunks, text)
        rep = F.write_observations(s, doc_id, vid, plan.get("observations") or [], dry_run=True)
        obs["new"] += rep.get("written", 0)
        for k in ("present", "unresolved", "refused", "would_retire", "parts"):
            obs[k] += rep.get(k, 0)
        for m, n in (rep.get("by_measure") or {}).items():
            obs["by_measure"][m] = obs["by_measure"].get(m, 0) + n
        idx = F.name_index(s)
        filing = set()
        for e in plan.get("entities") or []:
            ch = e["change"]
            if F.find_entity_id(s, ch["entity_type"], ch["entity_key"], idx) is None:
                fnd["entities_new"][ch["entity_type"]] = fnd["entities_new"].get(ch["entity_type"], 0) + 1
                filing.add((ch["entity_type"], ch["entity_key"].casefold()))
        # figures whose subject is not a node yet but is filed by this run (once accepted)
        for ob in plan.get("observations") or []:
            sub = ob.get("subject")
            if isinstance(sub, (list, tuple)) and (sub[0], str(sub[1]).casefold()) in filing:
                m = ob["measure"]
                obs["after_findings"][m] = obs["after_findings"].get(m, 0) + 1
        for r in plan.get("relations") or []:
            ch = r["change"]
            a = F.find_entity_id(s, ch["from_type"], ch["from_key"], idx)
            b = F.find_entity_id(s, ch["to_type"], ch["to_key"], idx)
            have = bool(a and b and s.query(
                "SELECT 1 FROM relationship WHERE rel_key=%s AND from_entity_id=%s AND "
                "to_entity_id=%s AND demoted=0", (ch["rel_key"], a, b)))
            if have:
                fnd["relations_present"] += 1
            else:
                fnd["relations_new"][ch["rel_key"]] = fnd["relations_new"].get(ch["rel_key"], 0) + 1
    obs["by_measure"] = dict(sorted(obs["by_measure"].items()))
    obs["after_findings"] = dict(sorted(obs["after_findings"].items()))
    return {"observations": obs, "findings": fnd}


def run(S, progress: Optional[Callable[[Dict], None]] = None, use_model: bool = True,
        limit: Optional[int] = None, force: bool = False) -> Dict[str, Any]:
    """Backfill the memory `S` is bound to. Returns the report (also the run's record)."""
    return _run(S, progress, use_model, limit, force)


MAX_ATTEMPTS = 3          # a document whose findings step keeps raising stops being owed


def _alive(pid) -> bool:
    try:
        pid = int(pid)
    except (TypeError, ValueError):
        return False
    if pid == os.getpid():
        return False              # this process: whatever ran it here is not running any more
    try:
        from canongraph import osport
        osport.probe(pid)
        return True
    except ProcessLookupError:
        return False
    except Exception:  # noqa: BLE001 - permission error: it exists
        return True


def _run(S, progress, use_model, limit, force) -> Dict[str, Any]:
    """C1: the run is RECORDED (id, plan, per-document progress) before its first write, every event
    it appends carries its id (`_prov.run`, log_base.run_tag), and its progress is saved at
    checkpoints — so a run killed anywhere is RESUMED by the next one (same id: one undo takes it
    all back) and can be undone while unfinished."""
    from ..backends.log_base import run_tag
    t0 = time.monotonic()
    if not S._table_expansion_on():
        return {"state": "skipped", "reason": "this memory's schema does not take the table "
                                              "expansion (CG_TABLE_EXPAND / topology)"}
    s = S._store()
    # s7/F4: look for an unfinished run, judge its owner and CLAIM it (or interrupt it, when forced)
    # as one step under the state lock, so two engines never both resume the same run.
    took: Dict[str, Any] = {}

    def take(state):
        r = _unfinished(state)
        if r is not None and _alive(r.get("pid")):
            took["busy"] = r["run_id"]
            return
        if r is not None and force:
            r["status"] = "interrupted"       # still undoable; a forced run starts afresh
        elif r is not None:
            r["pid"] = os.getpid()
        took["run"] = r

    st = update_state(S, take)
    run, forced, mine = took.get("run"), None, {}      # `mine`: documents THIS run finished (s7/M1)
    if "busy" in took:
        return {"state": "busy", "run_id": took["busy"],
                "reason": "another process is running this backfill"}
    if run is not None and force:
        forced = run
        run = None
    resumed = run is not None
    if resumed:
        cur = {d["doc_id"] for d in s.current_documents()}
        waiting = _pending_extraction(S)
        for d in run["docs"]:
            if d in waiting and run["progress"].get(d) not in _SETTLED:
                run["progress"][d] = "superseded"      # normal extraction expands it now
        docs = [(d, _version_of(s, d)) for d in run["docs"]
                if run["progress"].get(d) not in _SETTLED and d in cur]
    else:
        docs = candidates(S, force=force)
        if limit:
            docs = docs[:int(limit)]
    rep: Dict[str, Any] = {"state": "running", "documents": len(docs), "done": 0, "errors": 0,
                           "resumed": resumed}
    if not docs and not resumed:
        rep["state"] = "nothing_to_do"
        return rep
    if not resumed:
        head0 = s.head_event_id()
        run = {"run_id": f"tl{head0}-{uuid.uuid4().hex[:8]}",
               "at": datetime.now(timezone.utc).isoformat(), "status": "running",
               "pid": os.getpid(), "head_before": head0, "docs": [d for d, _ in docs],
               "progress": {d: "planned" for d, _ in docs}, "attempts": {}}
    if forced is not None:
        checkpoint(S, forced, {})
    checkpoint(S, run, {})                     # recorded BEFORE the first write
    rep["run_id"] = run["run_id"]

    def tick(**kw):
        rep.update(kw)
        if progress:
            try:
                progress(dict(rep))
            except Exception:  # noqa: BLE001
                pass
    with run_tag(run["run_id"]):
        tick(state="mapping")
        _model_mappings(S, s, [d for d in docs if run["progress"].get(d[0]) == "planned"],
                        use_model, rep, progress)
        tick(state="records")
        _records_pass(S, s, docs, rep, run, st)
        tick(state="findings")
        prog, att = run["progress"], run.setdefault("attempts", {})
        for i, (doc_id, vid) in enumerate(docs):
            try:
                S._refresh_table_figures(doc_id, subject_pass=False, strict=True,
                                         sweep_only=True)
                prog[doc_id] = "done"
                mine[doc_id] = vid
            except Exception:  # noqa: BLE001
                rep["errors"] += 1
                att[doc_id] = int(att.get(doc_id) or 0) + 1
                if att[doc_id] >= MAX_ATTEMPTS:
                    prog[doc_id] = "failed"
                _log.warning("table backfill: %s failed", doc_id, exc_info=True)
            rep["done"] = i + 1
            checkpoint(S, run, mine)            # cg152: every document, so a restart repeats none
            if (i + 1) % ADMISSION_BATCH == 0:
                tick()
        checkpoint(S, run, mine)
        tick(state="subject")
        try:
            rep["subject"] = {k: v for k, v in (S._subject_refresh() or {}).items()
                              if k == "admission" or k == "links"}
        except Exception as exc:  # noqa: BLE001
            rep["subject_error"] = f"{type(exc).__name__}: {exc}"
    head1 = s.head_event_id()
    run.update(status="done", head_after=head1, pid=None,
               finished_at=datetime.now(timezone.utc).isoformat())
    rep.update(state="done", head_before=run["head_before"], head_after=head1,
               events=len(_events_of_run(s, run["run_id"])),
               seconds=round(time.monotonic() - t0, 1))
    checkpoint(S, run, mine)
    tick()
    return rep


# cg241: kinds whose payloads are figures, documents or whole tables: none carries a proposal id,
# and the biggest are hundreds of MB each. A caller that only COUNTS the run's decisions (graph2's
# "decisions at risk") needs the events that name a proposal; asking SQLite for `json_extract` over
# every row made it parse every table payload of the project (one is 129 MB) and keep the pages.
NO_PROPOSAL_KINDS = ("observation", "table_records", "table_extracted", "document",
                     "chunk_set_created")


def _events_of_run(s, run_id: str, after: int = 0, only_proposals: bool = False) -> List[int]:
    """The event ids this run appended — every event tagged with its id (records, figure sets,
    cell-cited figures, findings, their decisions and facts, the subject pass, admission) — plus a
    person's LATER decisions about the findings the run itself filed (and the facts those appended):
    a decision about a finding the undo removes cannot stay. Never an event another lane (a
    concurrent import) wrote, whatever activity group it used (I4).

    `only_proposals` (cg241): leave out the kinds that never name a proposal (`NO_PROPOSAL_KINDS`),
    for a caller that only counts the run's decisions; the ids it returns are the same ones minus
    those, and `_run_decisions` counts only events that name a proposal.

    `after` (cg159): the log head before the run began - its events all come later, so the scan
    starts there instead of at the first event. The fold is the shared, single-flight
    `logfold.cached` (light payloads; the fact a proposal produced is never a table payload), not a
    fresh decode and fold of the whole log per call."""
    from ..autonomy import logfold
    skip = NO_PROPOSAL_KINDS if only_proposals else ()
    skip_sql = (" AND kind NOT IN (%s)" % ",".join("?" for _ in skip)) if skip else ""
    with s._lock:
        rows = s._conn.execute(
            "SELECT event_id, kind, json_extract(payload, '$.proposal_id') FROM event_log "
            f"WHERE event_id > ?{skip_sql} AND json_extract(payload, '$._prov.run') = ? "
            "ORDER BY event_id",
            (int(after or 0), *skip, run_id)).fetchall()
    ids = {r[0] for r in rows}
    pids = {r[2] for r in rows if r[1] == "proposal_created" and r[2]}
    if pids:
        first = min(ids)
        with s._lock:
            later = s._conn.execute(
                "SELECT event_id, json_extract(payload, '$.proposal_id') FROM event_log "
                f"WHERE event_id > ? AND kind != 'proposal_created'{skip_sql} AND "
                "json_extract(payload, '$.proposal_id') IS NOT NULL", (first, *skip)).fetchall()
        ids.update(e for e, pid in later if pid in pids)
        fold = logfold.cached(s)
        for pid in pids:
            fe = fold.fact_for.get(pid)
            if fe is not None and (fe.get("event_id") or 0) >= first:
                ids.add(fe["event_id"])
    return sorted(ids)


# ── undo ─────────────────────────────────────────────────────────────────────────────────────

def runs(S) -> List[Dict[str, Any]]:
    out = []
    for r in load_state(S)["runs"]:
        row = {k: v for k, v in r.items() if k not in ("event_ids", "progress", "attempts")}
        prog = r.get("progress") or {}
        row["documents_done"] = sum(1 for v in prog.values() if v == "done")
        out.append(row)
    return out


def undo(S, run_id: Optional[str] = None, actor: str = "cli") -> Dict[str, Any]:
    """Take a run back — finished or interrupted: purge the events it appended (tagged with its
    id), one marker, rebuild."""
    st = load_state(S)
    live = [r for r in st["runs"] if r.get("status") != "undone" and not r.get("undone")]
    if run_id:
        live = [r for r in live if r["run_id"] == run_id]
    if not live:
        return {"state": "nothing_to_undo"}
    r = live[-1]
    if r.get("status") == "running" and _alive(r.get("pid")):
        return {"state": "busy", "run_id": r["run_id"],
                "reason": "the run is still going in another process"}
    s = S._store()
    with s.write_lock():
        # a run recorded before the run tag listed its event ids instead
        victims = _events_of_run(s, r["run_id"]) or sorted(r.get("event_ids") or [])
        removed = s.purge_events(victims, "activity_undone", {
            "group_id": f"tablelinks:{r['run_id']}", "proposal_ids": [], "actor": actor,
            "at": datetime.now(timezone.utc).isoformat(), "event_count": len(victims),
            "title": "Undid the table-links backfill"}) if victims else 0
    if victims:
        S._projector().rebuild_from_log(floor=S._demote_floor())
    def took_back(cur):                 # on the file as it is NOW, not as it was read before the rebuild
        for x in cur["runs"]:
            if x.get("run_id") == r["run_id"]:
                x["status"] = "undone"
                x["undone"] = True
        for d in r["docs"]:
            cur["done"].pop(d, None)
    update_state(S, took_back)
    return {"state": "undone", "run_id": r["run_id"], "removed": removed}
