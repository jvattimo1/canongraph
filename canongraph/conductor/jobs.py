"""Conductor jobs: memory-level model work (schema design / refine, adjudication) off the request
path, plus the per-document pass the extraction worker runs after the spotter.

WHERE THE STATE LIVES. `conductor_jobs.sqlite` beside `extraction_jobs.sqlite` — machine-local
operational state for the same reasons that file gives (extraction_jobs.py): "this machine asked its
model at 10:02" is not a fact about the world, must not replicate over team sync, and must not be
re-derived by a rebuild. What the model DECIDED reaches the log as proposals / advice events; the
job row only says whether the asking finished.

MODEL-DOWN SAFETY (the Phase 5 gate). Every model call goes through `common.ask`
(`llm.decide(strict=True)`), which raises `llm.ModelUnavailable` when the model cannot be reached.
A schema job plans EVERYTHING before filing anything, so a model that dies mid-job leaves the job
`failed` with the reason and the log untouched. The per-document pass likewise files its whole
document in one batch after planning, and it runs after the spotter's proposals are already filed —
so ingest and extraction are never affected by it.
"""
from __future__ import annotations

import json
import logging
import os
import queue
import sqlite3
import threading
import time
import uuid
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional

from .. import llm
from . import schedule
from .common import ask as _ask, env_int

_log = logging.getLogger("canongraph")

QUEUED, RUNNING, DONE, FAILED, SKIPPED = "queued", "running", "done", "failed", "skipped"
# Track C: waiting for the scheduling policy (on battery, memory pressure, heat) — see schedule.py.
DEFERRED = "deferred"
KINDS = ("schema_design", "schema_refine", "adjudicate")
MODEL_OFF = "local model off"


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


class ConductorJobStore:
    def __init__(self, path: Optional[str]):
        self.path = path
        self._lock = threading.RLock()
        self._conn = sqlite3.connect(path or ":memory:", check_same_thread=False, timeout=30,
                                     isolation_level=None)
        self._conn.row_factory = sqlite3.Row
        if path:
            self._conn.execute("PRAGMA journal_mode=WAL")
        self._conn.execute(
            "CREATE TABLE IF NOT EXISTS conductor_job (job_id TEXT PRIMARY KEY, kind TEXT NOT NULL,"
            " state TEXT NOT NULL, params TEXT, requested_at TEXT, started_at TEXT,"
            " finished_at TEXT, reason TEXT, report TEXT)")

    def _exec(self, sql, args=()):
        from .. import writegate
        writegate.check()                # cg296: a worker never writes here inside the delete window
        with self._lock:
            return self._conn.execute(sql, args).rowcount

    def create(self, kind: str, params: Dict) -> str:
        jid = f"cj-{uuid.uuid4().hex[:12]}"
        self._exec("INSERT INTO conductor_job (job_id, kind, state, params, requested_at) "
                   "VALUES (?,?,?,?,?)", (jid, kind, QUEUED, json.dumps(params), _now()))
        return jid

    def start(self, jid: str) -> bool:
        return self._exec("UPDATE conductor_job SET state=?, started_at=? WHERE job_id=? AND "
                          "state=?", (RUNNING, _now(), jid, QUEUED)) == 1

    def finish(self, jid: str, state: str, report: Optional[Dict] = None,
               reason: Optional[str] = None) -> None:
        self._exec("UPDATE conductor_job SET state=?, finished_at=?, report=?, reason=? "
                   "WHERE job_id=?", (state, _now(),
                                      json.dumps(report, default=str) if report else None,
                                      reason, jid))

    def get(self, jid: str) -> Optional[Dict]:
        with self._lock:
            r = self._conn.execute("SELECT * FROM conductor_job WHERE job_id=?",
                                   (jid,)).fetchone()
        return _decode(r) if r else None

    def all(self, limit: int = 50) -> List[Dict]:
        with self._lock:
            rows = self._conn.execute("SELECT * FROM conductor_job ORDER BY requested_at DESC, "
                                      "job_id LIMIT ?", (int(limit),)).fetchall()
        return [_decode(r) for r in rows]

    def abandon_running(self) -> None:
        """A job left `running` by a process that died cannot be resumed (the model's half-answer
        is gone), and was designed to have filed nothing — so it is `failed`, honestly."""
        self._exec("UPDATE conductor_job SET state=?, reason=?, finished_at=? WHERE state IN "
                   "(?, ?)", (FAILED, "the engine stopped while this job was running",
                              _now(), RUNNING, QUEUED))


def _decode(r) -> Dict:
    d = dict(r)
    for k in ("params", "report"):
        if d.get(k):
            try:
                d[k] = json.loads(d[k])
            except ValueError:
                pass
    return d


_STORES: Dict[str, ConductorJobStore] = {}
_STORES_LOCK = threading.Lock()


def store_for(S) -> ConductorJobStore:
    r = S._resolved()
    key = r.data_dir or f"mem:{r.name}"
    with _STORES_LOCK:
        js = _STORES.get(key)
        if js is None:
            path = os.path.join(r.data_dir, "conductor_jobs.sqlite") if r.data_dir else None
            js = ConductorJobStore(path)
            js.abandon_running()
            _STORES[key] = js
        return js


# ── the worker (one thread, serial: the model has one slot) ─────────────────────────────────

_Q: "queue.Queue[Dict]" = queue.Queue()
_THREAD: Optional[threading.Thread] = None
_THREAD_LOCK = threading.Lock()
_BUSY = threading.Event()


def _loop():
    while True:
        job = _Q.get()
        try:
            _BUSY.set()
            _run(job)
        except Exception:
            _log.warning("conductor job failed unexpectedly", exc_info=True)
        finally:
            _BUSY.clear()
            _Q.task_done()


def submit(S, kind: str, params: Dict) -> Dict:
    """Queue a memory-level job. Refuses immediately (no row) when no model is configured."""
    if kind not in KINDS:
        raise ValueError(f"unknown conductor job {kind!r}; expected one of {KINDS}")
    if not llm.configured():
        return {"state": SKIPPED, "reason": MODEL_OFF}
    global _THREAD
    js = store_for(S)
    jid = js.create(kind, params)
    r = S._resolved()
    with _THREAD_LOCK:
        if _THREAD is None or not _THREAD.is_alive():
            _THREAD = threading.Thread(target=_loop, name="cg-conductor", daemon=True)
            _THREAD.start()
    _Q.put({"job_id": jid, "kind": kind, "params": params, "profile": r.name,
            "data_dir": r.data_dir, "S": S})
    return {"job_id": jid, "kind": kind, "state": QUEUED}


def wait_idle(timeout: float = 120.0) -> bool:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if _Q.unfinished_tasks == 0 and not _BUSY.is_set():
            return True
        time.sleep(0.02)
    return _Q.unfinished_tasks == 0 and not _BUSY.is_set()


def _run(job: Dict) -> None:
    S = job["S"]
    ctx = S._bind_profile(job.get("profile"))
    ctx.__enter__()
    try:
        if (S._resolved().data_dir or None) != (job.get("data_dir") or None):
            return
        js = store_for(S)
        # Heavy background work waits for AC power / no pressure; the job stays `queued` and the
        # status says why (`paused`). A model that goes away meanwhile fails the job as model-off.
        if not schedule.wait_until_allowed(still_wanted=_still_wanted()):
            js.finish(job["job_id"], FAILED, reason=MODEL_OFF)
            return
        if not js.start(job["job_id"]):
            return
        try:
            report = execute(S, job["kind"], job.get("params") or {})
        except llm.ModelUnavailable as exc:
            js.finish(job["job_id"], FAILED, reason=f"{MODEL_OFF}: {exc}")
            return
        except Exception as exc:
            _log.warning("conductor job %s failed", job["job_id"], exc_info=True)
            js.finish(job["job_id"], FAILED, reason=f"{type(exc).__name__}: {exc}")
            return
        js.finish(job["job_id"], DONE, report=report)
    finally:
        ctx.__exit__(None, None, None)


def execute(S, kind: str, params: Dict) -> Dict:
    """Run one memory-level job synchronously (the worker's body; also the inline path)."""
    if not llm.configured():
        raise llm.ModelUnavailable(MODEL_OFF)
    if kind in ("schema_design", "schema_refine"):
        from .schema_design import run_design
        out = run_design(S, _ask, mode="refine" if kind == "schema_refine" else "design",
                         max_types=params.get("max_types"), sample=params.get("sample"))
        report = out["report"]
        if out["items"]:
            filed = S._propose_batch("model", out["items"])
            report["filed"] = {k: filed[k] for k in ("proposed", "deduped", "failed",
                                                      "first_error")}
            report["proposal_ids"] = [r["proposal_id"] for r in filed["results"]]
        return report
    if kind == "adjudicate":
        from .adjudicate import run
        return run(S, _ask, doc_id=params.get("doc_id"),
                   limit=int(params.get("limit") or 10),
                   include_advised=bool(params.get("include_advised")))
    raise ValueError(f"unknown conductor job {kind!r}")


def status(S, job_id: Optional[str] = None, limit: int = 50) -> Dict:
    js = store_for(S)
    if job_id:
        j = js.get(job_id)
        return {"job": j, "model": llm.status(), "schedule": schedule.snapshot()}
    # `idle` means the MODEL is done — its job queue AND its per-document lane (filling, the
    # veto, adjudication, the end-of-batch sweep; extraction_jobs' model lane). It used to cover
    # only this job queue, so a client waiting for "the conductor settled" (the app e2e) read the
    # Review queue while documents were still being filled and adjudicated.
    from .. import extraction_jobs as _xj
    lane_idle = _xj._CQ.unfinished_tasks == 0 and not _xj._CBUSY.is_set()
    jobs_idle = _Q.unfinished_tasks == 0 and not _BUSY.is_set()
    return {"jobs": js.all(limit), "model": llm.status(), "schedule": schedule.snapshot(),
            "idle": jobs_idle and lane_idle, "jobs_idle": jobs_idle, "model_lane_idle": lane_idle}


# ── the per-document pass (inside the extraction worker, after the spotter) ─────────────────

def _still_wanted():
    """What a paused pass (waiting for AC power / no memory pressure) re-checks before it runs:
    the model is still configured AND the process is still in the memory home the work was queued
    in. A pass that woke after its home went away (a reset; a test's isolated home torn down)
    resolved its memory under the NEW home and created a `default` there — found by the test
    suite's sentinel home (tests/conftest.py) after a schedule test left a pass paused."""
    from ..profile import canongraph_home
    home0 = canongraph_home()
    return lambda: llm.configured() and canongraph_home() == home0


def enabled_for_documents() -> bool:
    """The per-document pass runs whenever a model is configured, unless CG_CONDUCTOR=off."""
    return llm.configured() and (os.getenv("CG_CONDUCTOR") or "on").strip().lower() not in (
        "0", "off", "false", "no")


def _score_and_veto(S, doc_id: str, rep: Dict, key: str) -> None:
    """The model's one-pass check of this document's findings (canongraph/autonomy/scoring.py),
    recorded as events; then TENTATIVE facts it doubts are demoted (engine.apply_vetoes, one
    undoable activity entry) and the policy decides what was waiting for the check."""
    try:
        from ..autonomy import engine as _auto, scoring as _scoring
        rep[key] = _scoring.score_pending(S, doc_id=doc_id)
        if rep[key].get("scored"):
            rep.setdefault("vetoes", _auto.apply_vetoes(S, doc_id=doc_id))
            swept = _auto.sweep(S)
            rep["autonomy"] = {k: swept[k] for k in ("evaluated", "auto_accepted", "tentative",
                                                     "upgraded", "by_rule")}
    except Exception as exc:
        _log.warning("scoring %s failed", doc_id, exc_info=True)
        rep[key] = {"ran": False, "reason": f"{type(exc).__name__}: {exc}"}


def _adjudicate_safe(S, rep: Dict, doc_id: Optional[str], limit: int):
    """Advisory adjudication into `rep["adjudication"]`; returns the (state, reason) it implies."""
    from .adjudicate import run as _adjudicate
    try:
        rep["adjudication"] = _adjudicate(S, _ask, doc_id=doc_id, limit=limit)
    except llm.ModelUnavailable as exc:
        # The document's proposals are already filed (complete, one batch); only the advice is
        # missing, and the row says so rather than claiming the pass finished.
        reason = f"{MODEL_OFF} during adjudication: {exc}"
        rep["adjudication"] = {"ran": False, "reason": reason}
        return FAILED, reason
    except Exception as exc:
        _log.warning("adjudication (%s) failed", doc_id or "batch", exc_info=True)
        rep["adjudication"] = {"ran": False, "reason": f"{type(exc).__name__}: {exc}"}
    return DONE, None


def batch_adjudication(S) -> Dict:
    """Once a batch of documents has been read: characterise EVERY pending contest not yet advised.

    The per-document pass only asks about contests one of whose proposals cites THAT document. A
    contest formed later — a later document writes the value an earlier pending finding disagrees
    with, or a veto re-opens a value — cites neither the document that formed it nor any document
    still to come, so it was never asked about (measured: the e2e corpus's CFO → COO conflict had
    no advice in 4 of 4 runs). Runs in the model's lane after the batch's last document."""
    rep: Dict = {}
    if not enabled_for_documents():
        return {"ran": False, "reason": MODEL_OFF}
    _adjudicate_safe(S, rep, doc_id=None, limit=env_int("CG_CONDUCTOR_ADVICE_PER_BATCH", 25))
    return rep["adjudication"]


def _known_props(S):
    """(type, name) -> how many non-empty properties besides `name` the graph holds for it — so
    the fill pass asks first about the entities the graph knows least (CG 2.4)."""
    import json as _json
    cache: Dict[tuple, int] = {}

    def count(etype: str, name: str) -> int:
        k = (etype, (name or "").casefold())
        if k not in cache:
            n = 0
            try:
                s = S._store()
                eid = s.find_endpoint_id(etype, name)
                rows = s.entities_by_ids([eid]) if eid else []
                if rows:
                    p = rows[0].get("properties") or {}
                    p = _json.loads(p) if isinstance(p, str) else p
                    n = sum(1 for kk, v in p.items() if kk != "name" and v not in (None, ""))
            except Exception:  # noqa: BLE001 - unknown is "knows nothing": ask about it
                n = 0
            cache[k] = n
        return cache[k]
    return count


def document_pass(S, doc_id: str, per_chunk, js=None, version: Optional[str] = None) -> Dict:
    """Relation/property filling for one document, then advisory adjudication of the contests it
    touches. Records its state on the extraction job row. Never raises."""
    from .fill import plan_document
    t0 = time.monotonic()
    if not enabled_for_documents():
        rep = {"ran": False, "reason": MODEL_OFF if not llm.configured() else "CG_CONDUCTOR=off"}
        if js is not None:
            js.set_conductor(doc_id, version, SKIPPED, rep, rep["reason"])
        return rep
    # Track C: heavy background work waits for AC power / no memory pressure. This runs on the
    # model's OWN lane (extraction_jobs.submit_model_pass), after the spotter's proposals are
    # filed — so waiting here holds back only other model passes, never ingest or extraction.
    def _deferred(reason):
        if js is not None:
            js.set_conductor(doc_id, version, DEFERRED, {"ran": False, "reason": reason},
                             f"paused: {reason}")
    if not schedule.wait_until_allowed(still_wanted=_still_wanted(), on_wait=_deferred):
        rep = {"ran": False, "reason": MODEL_OFF}
        if js is not None:
            js.set_conductor(doc_id, version, SKIPPED, rep, rep["reason"])
        return rep
    if js is not None:
        js.set_conductor(doc_id, version, RUNNING)
    # VETO AFTER, AND FIRST (2.1): the fast lane already wrote this document's gate-passing
    # findings as TENTATIVE. The model's one-pass check of each (~0.1 s a finding) runs BEFORE the
    # slow filling pass, so a doubted fact leaves the graph within seconds of the model lane
    # reaching the document, not minutes.
    _score_and_veto(S, doc_id, rep_early := {}, "scoring")
    try:
        # 2.1: relations from engine-enumerated pairs, scored in one pass each (conductor/pairs.py)
        items, rep = plan_document(doc_id, per_chunk, S._topo(), _ask, score=llm.score,
                                   known_props=_known_props(S))
    except llm.ModelUnavailable as exc:
        # NOTHING is filed: the plan is discarded whole, so a half-read document leaves no trace.
        rep = {"ran": False, "reason": f"{MODEL_OFF}: {exc}"}
        if js is not None:
            js.set_conductor(doc_id, version, FAILED, rep, rep["reason"])
        return rep
    except Exception as exc:
        _log.warning("conductor pass over %s failed", doc_id, exc_info=True)
        rep = {"ran": False, "reason": f"{type(exc).__name__}: {exc}"}
        if js is not None:
            js.set_conductor(doc_id, version, FAILED, rep, rep["reason"])
        return rep
    rep["ran"] = True
    rep.update(rep_early)
    if items:
        filed = S._propose_batch("document_extraction", items)
        rep["filed"] = {k: filed[k] for k in ("proposed", "deduped", "auto_accepted", "failed",
                                               "first_error")}
    # 2.3: text-level contradictions — passage pairs about the same entity that never became
    # comparable facts, judged by the model (canongraph/conflicts/text.py). Model lane only.
    try:
        from ..conflicts import text as _ctext
        rep["text_conflicts"] = _ctext.score_pairs(S)
    except Exception as exc:
        _log.warning("text-level conflict pass failed", exc_info=True)
        rep["text_conflicts"] = {"ran": False, "reason": f"{type(exc).__name__}: {exc}"}
    # ...and again for what the filling pass itself filed (its findings are never auto-accepted,
    # but a scored one is a better spot-check candidate).
    _score_and_veto(S, doc_id, rep, "scoring_after_fill")
    # Adjudication LAST. It used to run before the after-fill veto — and a veto is exactly what
    # turns a pending finding into a contest ("reopened": the engine-vouched value it disagreed
    # with is back with a person), so the contests the veto created were never characterised.
    state, reason = _adjudicate_safe(S, rep, doc_id=doc_id,
                                     limit=env_int("CG_CONDUCTOR_ADVICE_PER_DOC", 5))
    rep["elapsed_ms"] = int((time.monotonic() - t0) * 1000)
    if js is not None:
        js.set_conductor(doc_id, version, state, rep, reason)
    return rep
