"""Built outputs, recorded as an event: what was built, from which template, from which sources.

`output_built` is read straight off the log (it materializes nothing, forces no replay), like the
ledger's kinds. A source is {doc_id, version_id}: the document version the figures were taken
from. An output is STALE when a source has a newer version (or is gone): `what_changed` and
`template_outputs` say "deck X is stale: fees.xlsx changed since it was built".

Privacy: an event carries document ids and locators, never quotes or output text; a redaction of a
source document deletes the events that cite it (backends/sqlite_log_store.redact_document)."""
from __future__ import annotations

import json
import time
from typing import Any, Dict, List, Optional

from ..backends.kinds import KindHandler, register

KIND = "output_built"


def _validate(store, entity_type, entity_key, p) -> None:
    for f in ("output_id", "template", "file", "actor", "at"):
        if not isinstance(p.get(f), str) or not p[f].strip():
            raise ValueError(f"output_built payload.{f} must be a non-empty string")
    srcs = p.get("sources", [])
    if not isinstance(srcs, list):
        raise ValueError("output_built payload.sources must be a list")
    for s in srcs:
        if not isinstance(s, dict) or not isinstance(s.get("doc_id"), str) or not s["doc_id"]:
            raise ValueError("an output source names a doc_id")
        for f in ("version_id", "loc"):
            if s.get(f) is not None and not isinstance(s[f], str):
                raise ValueError(f"output source {f} must be a string")


register(KindHandler(KIND, _validate, is_marker=False, forces_full_replay=False, materializes=False))


SAME_JOB_S = 6 * 3600        # a build this soon after the last of the same name is another try at one job


def _seconds(at: Any) -> float:
    import calendar
    try:
        return calendar.timegm(time.strptime(str(at), "%Y-%m-%dT%H:%M:%SZ"))
    except ValueError:
        return 0.0


def now() -> str:
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())


def record(store, actor: str, *, template: str, kind: str, file: str, sources: List[Dict[str, str]],
           citations: int, validation: Dict[str, Any], output_id: str, job: Optional[str] = None) -> int:
    """`job` is the file's name without its time stamp: a build that follows another of the same sample
    and name within `SAME_JOB_S` is recorded as replacing it (nothing is deleted)."""
    at = now()
    payload = {"output_id": output_id, "template": template, "kind": kind, "file": file,
               "sources": sources, "citations": int(citations),
               "validation": {"ok": bool(validation.get("ok")),
                              "unfilled": len(validation.get("unfilled") or []),
                              "overflow": len(validation.get("overflow") or []),
                              "formula_errors": len(validation.get("formula_errors") or []),
                              "kept": dict(validation.get("kept") or {})},
               "actor": actor or "assistant", "at": at}
    if job:
        payload["job"] = job
        last = next((r for r in reversed(built(store)) if r.get("job") == job and r.get("template") == template), None)
        if last and 0 <= _seconds(at) - _seconds(last.get("at")) <= SAME_JOB_S:
            payload["replaces"] = last["file"]
    lock = getattr(store, "write_lock", None)
    ev = [{"kind": KIND, "payload": payload, "actor": payload["actor"]}]
    if lock is not None:
        with lock():
            return store.append_events(ev)[0]
    return store.append_events(ev)[0]


def built(store) -> List[Dict[str, Any]]:
    """Every recorded output, oldest first (the latest record of an output file wins in `status`)."""
    rows = store.query("SELECT event_id, payload FROM event_log WHERE kind = %s ORDER BY event_id", (KIND,))
    out = []
    for r in rows:
        p = r["payload"]
        if isinstance(p, str):
            try:
                p = json.loads(p)
            except ValueError:
                continue
        if isinstance(p, dict):
            p = dict(p)
            p["event_id"] = int(r["event_id"])
            out.append(p)
    return out


def _current_version(store, doc_id: str) -> Optional[str]:
    if store.get_document(doc_id) is None:
        return None
    try:
        vs = store.document_versions(doc_id)
    except Exception:  # noqa: BLE001
        return None
    return vs[-1]["document_version_id"] if vs else None


def status(store, rec: Dict[str, Any]) -> Dict[str, Any]:
    changed, gone = [], []
    for s in rec.get("sources") or []:
        cur = _current_version(store, s["doc_id"])
        if cur is None:
            gone.append(s["doc_id"])
        elif s.get("version_id") and cur != s["version_id"]:
            changed.append(s["doc_id"])
    return {"stale": bool(changed or gone), "changed": sorted(set(changed)), "removed": sorted(set(gone))}


def latest(store) -> List[Dict[str, Any]]:
    """The newest record per output file, newest first, each with its staleness."""
    by_file: Dict[str, Dict[str, Any]] = {}
    for rec in built(store):
        by_file[rec["file"]] = rec
    recs = sorted(by_file.values(), key=lambda r: -r["event_id"])
    for r in recs:
        r["status"] = status(store, r)
    return recs


def jobs(store) -> List[Dict[str, Any]]:
    """`latest`, with the earlier builds of one job under the newest of them (`earlier`, newest first)."""
    recs = latest(store)
    by = {r["file"]: r for r in recs}
    behind = {r["replaces"] for r in recs if r.get("replaces") in by and r["replaces"] != r["file"]}
    out = []
    for r in recs:
        if r["file"] in behind:
            continue
        r["earlier"], at, seen = [], r, {r["file"]}
        while at.get("replaces") in by and at["replaces"] not in seen:
            at = by[at["replaces"]]
            seen.add(at["file"])
            r["earlier"].append(at)
        out.append(r)
    return out


def stale_lines(store, limit: int = 6) -> List[str]:
    out = []
    for r in jobs(store):
        st = r["status"]
        if not st["stale"]:
            continue
        why = []
        if st["changed"]:
            why.append(", ".join(st["changed"][:3]) + " changed")
        if st["removed"]:
            why.append(", ".join(st["removed"][:3]) + " removed")
        out.append(f"- {r['file']} (built from template {r['template']}) is out of date: "
                   + "; ".join(why) + " since it was built.")
        if len(out) >= limit:
            break
    return out
