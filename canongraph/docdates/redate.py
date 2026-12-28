"""Re-date existing documents from what the memory already stores — no file, no re-chunk, no
re-embed.

A document indexed before the resolver learnt to read its own cover / file name / labelled dates
keeps the "as of" date the OLD resolver recorded (a file-creation stamp, a template's 2013).
`run` re-runs the CURRENT resolver (`resolve.resolve`) over each current document's stored text,
source name and the file metadata recorded on its resolver event, and appends one `document_dated`
event (`redate: true`) for every document whose automatic date would change.

  * REVERSIBLE: every event of a run carries the run id (`_prov.run`); `undo` purges exactly those
    events (one `activity_undone` marker, like `table-links --undo`) and the previous date is back.
  * A PERSON'S CORRECTION IS KEPT: a `redate` event replaces the automatic date only (the fold,
    `docdates.fold`, does not end a correction for it, as a new document version does).
  * IDEMPOTENT: a document whose automatic date already equals the current resolver's is left
    alone, so a second run appends nothing.
  * Dependent reads (older badges, supersession, conflict periods, the digest, ranking) all fold
    their dates from the log (`fold.dates`), so they follow the new events; nothing else is
    rewritten.

The report: changed / unchanged / still_stamp_only (the document's date is still only a file
stamp: nothing in its text or name dates it) / kept_correction (a person's date is in force).
"""
from __future__ import annotations

import uuid
from datetime import date, datetime, timezone, timedelta
from typing import Any, Dict, List, Optional

from . import fold as F
from .events import KIND
from .. import deferred as _deferred

_SAME = ("label", "from_month", "to_month", "precision", "day", "basis")


def _same(a: Optional[Dict], b: Optional[Dict]) -> bool:
    if not a or not b:
        return not a and not b
    return all(a.get(k) == b.get(k) for k in _SAME)


def _brief(d: Optional[Dict]) -> Optional[Dict[str, Any]]:
    return {"display": d.get("display"), "basis": d.get("basis")} if d else None


def _day(ts) -> Optional[date]:
    try:
        return date.fromisoformat(str(ts)[:10]) + timedelta(days=1)     # UTC: it may be tomorrow already where the person is
    except ValueError:
        return None


def plan(store) -> Dict[str, Any]:
    """What a run would do, without writing: {"counts", "documents": [row], "events": [event]}."""
    from . import resolve as R
    folded = F.fold_events(F._events(store))
    rows: List[Dict[str, Any]] = []
    events: List[Dict[str, Any]] = []
    counts = {"documents": 0, "changed": 0, "unchanged": 0, "still_stamp_only": 0,
              "kept_correction": 0, "undated": 0}
    # a document is never dated after the day it was imported, however late it is re-dated
    stamped = {r["event_id"]: r["ts"] for r in
               store.query("SELECT event_id, ts FROM event_log WHERE kind = %s", (KIND,))}
    for doc in sorted(store.current_documents(), key=lambda d: d["doc_id"]):
        counts["documents"] += 1
        st = folded.get(doc["doc_id"]) or {}
        old = st.get("auto") if st.get("auto_seen") else None
        text = doc.get("text") or ""
        new = R.resolve(text, doc.get("source") or doc["doc_id"], st.get("meta"),
                        today=_day(stamped.get(st.get("event_id"))))
        if not st.get("auto_seen"):
            # never recorded by an event: it is computed by this same resolver on every read
            old = new
        changed = not _same(old, new)
        if st.get("user"):
            counts["kept_correction"] += 1
        if new is None:
            counts["undated"] += 1
        elif str(new.get("basis", "")).startswith("metadata"):
            counts["still_stamp_only"] += 1
        counts["changed" if changed else "unchanged"] += 1
        if not changed:
            continue
        payload: Dict[str, Any] = {"doc_id": doc["doc_id"], "actor": "resolver", "date": new,
                                   "redate": True}
        if st.get("version"):
            payload["document_version_id"] = st["version"]
        events.append({"kind": KIND, "actor": "resolver", "source": doc.get("source"),
                       "payload": payload})
        rows.append({"doc_id": doc["doc_id"], "source": doc.get("source"),
                     "from": _brief(old), "to": _brief(new),
                     "kept_correction": bool(st.get("user"))})
    return {"counts": counts, "documents": rows, "events": events}


def run(S, dry_run: bool = False) -> Dict[str, Any]:
    """Re-date the memory `S` is bound to. Returns the report (and, written, its run id)."""
    from ..backends.log_base import run_tag
    s = S._store()
    p = plan(s)
    out: Dict[str, Any] = {**p["counts"], "dry_run": bool(dry_run), "documents_changed": p["documents"]}
    if dry_run or not p["events"]:
        out["state"] = "dry_run" if dry_run else "nothing_to_do"
        return out
    run_id = f"rd{s.head_event_id()}-{uuid.uuid4().hex[:8]}"
    with _deferred.section(S, s):
        with run_tag(run_id):
            s.append_events(p["events"])
        s.apply_incremental(floor=S._demote_floor())
        S._projector().project()
    out.update(state="done", run_id=run_id, events=len(p["events"]))
    return out


def runs(S) -> List[Dict[str, Any]]:
    """Earlier runs still in force: [{run_id, at, documents}]."""
    s = S._store()
    with s._lock:
        rows = s._conn.execute(
            "SELECT json_extract(payload, '$._prov.run'), MIN(event_id), COUNT(*) FROM event_log "
            "WHERE kind = ? AND json_extract(payload, '$.redate') = 1 "
            "AND json_extract(payload, '$._prov.run') IS NOT NULL "
            "GROUP BY 1 ORDER BY 2", (KIND,)).fetchall()
    return [{"run_id": r[0], "first_event": r[1], "documents": r[2]} for r in rows]


def undo(S, run_id: Optional[str] = None, actor: str = "cli") -> Dict[str, Any]:
    """Take a run back (the latest, or `run_id`): purge the events it appended, one marker."""
    live = runs(S)
    if run_id:
        live = [r for r in live if r["run_id"] == run_id]
    if not live:
        return {"state": "nothing_to_undo"}
    rid = live[-1]["run_id"]
    s = S._store()
    with _deferred.section(S, s):
        with s._lock:
            victims = [r[0] for r in s._conn.execute(
                "SELECT event_id FROM event_log WHERE kind = ? AND "
                "json_extract(payload, '$._prov.run') = ? AND json_extract(payload, '$.redate') = 1 "
                "ORDER BY event_id", (KIND, rid)).fetchall()]
        removed = s.purge_events(victims, "activity_undone", {
            "group_id": f"redate:{rid}", "proposal_ids": [], "actor": actor,
            "at": datetime.now(timezone.utc).isoformat(), "event_count": len(victims),
            "title": "Undid the document re-dating"}) if victims else 0
    if victims:
        _deferred.rebuild_or_defer(S, "redate-undo")
    return {"state": "undone", "run_id": rid, "removed": removed}
