"""cg154 — calls recorded without a project, sorted into projects afterwards.

    hold(job, data, tr, meta, after)   an unsorted job's transcript is KEPT in the Mac-wide calls area
                                       (`<call queue>/to-sort/<job id>/`, owner-only), never imported;
                                       the job finishes in the state `to_sort`
    suggest(job)                       up to 3 {project, score, reasons} from names on the call vs
                                       each project's people, organisations and document titles —
                                       on this Mac, read-only, no model, no network; [] when nothing
                                       matches (never a guess)
    file(S, job_id, projects)          import the kept transcript into each named project (the same
                                       `ingest_file` path as any call), per-project results
    unfile(S, job_id, project)         remove the call from one project (`forget_document`); the last
                                       one out puts the job back in `to_sort`
    discard(job_id)                    delete a `to_sort` job, its kept transcript and its audio

Filing is ONLY ever an explicit `file` naming the project: one client's call never lands in another
client's project by itself. Until it is filed an unsorted call is in no project's store, so no search,
no MCP tool and no documents list can see it; the calls REST list is the only place it shows.
"""
from __future__ import annotations

import json
import logging
import os
import re
import shutil
import sqlite3
import threading
import time
from pathlib import Path
from typing import Any, Dict, List, Optional

from ..private_fs import private_dir, write_private

_log = logging.getLogger("canongraph")
MAX_SUGGESTIONS = 3


class SortError(Exception):
    def __init__(self, message: str, code: str):
        super().__init__(message)
        self.code = code


# ── where the kept transcripts live ─────────────────────────────────────────────────────────

def sort_dir() -> Path:
    from . import jobs
    return jobs.queue_dir() / "to-sort"


def kept_folder(job_id: str) -> Path:
    if not re.fullmatch(r"[0-9a-f]{12}", job_id or ""):
        raise SortError("not a call id", "bad_id")
    return sort_dir() / job_id


def kept_path(job: Dict[str, Any]) -> Path:
    return kept_folder(job["id"]) / (job["name"] + ".transcript.json")


def _after_path(job: Dict[str, Any]) -> Path:
    return kept_folder(job["id"]) / "after.json"


def hold(job: Dict[str, Any], data: bytes, tr=None, meta: Optional[Dict[str, Any]] = None,
         after: Optional[Dict[str, Any]] = None) -> None:
    """Keep the built transcript (the bytes `_import` would have ingested) and what the after-steps
    need when the call is filed; store the suggestion on the job."""
    private_dir(kept_folder(job["id"]))
    write_private(kept_path(job), data)
    if after:
        write_private(_after_path(job), json.dumps(after))
    job["filed"] = []
    job["call_names"] = call_names(tr, meta or {}) if tr is not None else {}
    try:
        job["suggestions"] = suggest(job)
    except Exception:  # noqa: BLE001 - a suggestion is a bonus; the call waits to be sorted anyway
        _log.warning("suggesting a project for a call failed", exc_info=True)
        job["suggestions"] = []


def _after(job: Dict[str, Any]) -> Dict[str, Any]:
    try:
        obj = json.loads(_after_path(job).read_text(encoding="utf-8"))
        return obj if isinstance(obj, dict) else {}
    except (OSError, ValueError):
        return {}


# ── names on the call ───────────────────────────────────────────────────────────────────────

_CAP = re.compile(r"\b[A-Z][a-zA-Z&'\-]+(?:\s+(?:of\s+|&\s+)?[A-Z][a-zA-Z&'\-]+){0,3}")
_STOP = {w.casefold() for w in (
    "I", "I'm", "I'll", "I've", "I'd", "The", "A", "An", "And", "But", "So", "Yes", "No", "Okay", "OK",
    "Thanks", "Thank", "Hi", "Hello", "Well", "We", "We're", "We'll", "You", "You're", "It", "It's",
    "That", "This", "There", "What", "When", "Where", "Why", "How", "Who", "Our", "My", "Your", "They",
    "He", "She", "If", "Or", "Of", "In", "On", "At", "For", "To", "As", "Is", "Are", "Was", "Let",
    "Let's", "Just", "Also", "Then", "Now", "Right", "Sure", "Great", "Good", "Maybe", "Can", "Could",
    "Would", "Should", "Will", "Do", "Did", "Does", "Not", "All", "Any", "Some", "Speaker", "Note",
    "Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday", "January",
    "February", "March", "April", "May", "June", "July", "August", "September", "October",
    "November", "December", "Q1", "Q2", "Q3", "Q4", "Call", "Meeting", "Me", "Others", "Other")}
_LEGAL = re.compile(r"\b(inc|incorporated|ltd|limited|llc|llp|plc|gmbh|corp|corporation|co|company|"
                    r"sa|ag|bv|nv|group|holdings)\b\.?", re.I)


def _norm(s: str) -> str:
    s = re.sub(r"[^\w\s&]", " ", (s or "").casefold())
    return " ".join(s.split())


def _org_norm(s: str) -> str:
    return " ".join(_LEGAL.sub(" ", _norm(s)).split())


def _clean_phrase(p: str) -> str:
    words = p.split()
    while words and words[0].casefold() in _STOP:
        words = words[1:]
    while words and words[-1].casefold() in _STOP:
        words = words[:-1]
    return " ".join(words)


def call_names(tr, m: Dict[str, Any]) -> Dict[str, Any]:
    """What the call says about who was on it: people (invitees, typed attendees, named voices — not
    the person recording), the calendar title, and capitalised names that recur in the words."""
    from . import attendees
    me = _norm(str(m.get("user_name") or ""))
    people: List[str] = []
    for n in list(attendees.invited(m)) + [s.speaker for s in getattr(tr, "segments", []) or []]:
        if not isinstance(n, str) or attendees.GENERIC.match(n) or _norm(n) in ("", me, "me"):
            continue
        if _norm(n) not in {_norm(p) for p in people}:
            people.append(" ".join(n.split()))
    cal = attendees.calendar_of(m) or {}
    title = cal.get("title") if isinstance(cal.get("title"), str) else None
    counts: Dict[str, int] = {}
    shown: Dict[str, str] = {}
    for s in getattr(tr, "segments", []) or []:
        for raw in _CAP.findall(s.text or ""):
            p = _clean_phrase(raw)
            if not p or len(p) < 3:
                continue
            k = _norm(p)
            counts[k] = counts.get(k, 0) + 1
            shown.setdefault(k, p)
    recurring = [shown[k] for k, c in sorted(counts.items(), key=lambda kv: -kv[1])
                 if c >= 2 and k not in {_norm(p) for p in people} and k != me][:40]
    return {"people": people[:40], "title": title, "recurring": recurring,
            "call_title": getattr(tr, "title", None) or m.get("title")}


# ── the projects, read-only ─────────────────────────────────────────────────────────────────

def _project_names() -> List[str]:
    from ..profile import list_profiles
    try:
        return list(list_profiles())
    except Exception:  # noqa: BLE001
        return []


def project_index(name: str) -> Optional[Dict[str, Any]]:
    """People, organisations and document titles of one project, on a READ-ONLY connection (the
    project is never opened for writing and nothing in it changes)."""
    from ..profile import resolve_read_profile
    try:
        path = os.path.join(resolve_read_profile(name).data_dir, "log.sqlite")
    except Exception:  # noqa: BLE001
        return None
    if not os.path.exists(path):
        return {"people": {}, "orgs": {}, "titles": []}
    try:
        con = sqlite3.connect(f"file:{path}?mode=ro", uri=True, timeout=2.0)
    except sqlite3.Error:
        return None
    people: Dict[str, str] = {}
    orgs: Dict[str, str] = {}
    titles: List[str] = []
    try:
        con.execute("PRAGMA busy_timeout=2000")
        for et, nk, props in con.execute(
                "SELECT entity_type, natural_key, properties FROM entity "
                "WHERE entity_type IN ('person', 'organization')"):
            try:
                pr = json.loads(props) if isinstance(props, str) else (props or {})
            except ValueError:
                pr = {}
            nm = pr.get("name") if isinstance(pr, dict) and isinstance(pr.get("name"), str) else nk
            if not isinstance(nm, str) or not nm.strip():
                continue
            if et == "person":
                k = _norm(nm)
                if len(k.split()) >= 2:              # a first name alone identifies nobody
                    people.setdefault(k, nm)
            else:
                k = _org_norm(nm)
                if len(k) >= 4:
                    orgs.setdefault(k, nm)
        titles = [r[0] for r in con.execute("SELECT doc_id FROM document") if isinstance(r[0], str)]
    except sqlite3.Error:
        return None
    finally:
        con.close()
    return {"people": people, "orgs": orgs, "titles": titles}


def _phrase_in(needle: str, hay: str) -> bool:
    return bool(needle) and re.search(r"(?<!\w)" + re.escape(needle) + r"(?!\w)", hay) is not None


def _names(xs: List[str], n: int = 3) -> str:
    shown = ", ".join(xs[:n])
    return shown + (f" and {len(xs) - n} more" if len(xs) > n else "")


def score_project(cn: Dict[str, Any], idx: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    """Points: 3 per person on the call the project knows (full name, exact), 2 per organisation
    named on the call (calendar title, call title or recurring in the words) the project knows,
    1 per document whose title names one of the call's names (at most 3)."""
    people = [p for p in cn.get("people") or [] if _norm(p) in idx["people"]]
    phrases = [x for x in [cn.get("title"), cn.get("call_title")] if isinstance(x, str)]
    phrases += list(cn.get("recurring") or [])
    hay = " | ".join(_org_norm(x) for x in phrases)
    orgs = sorted({nm for k, nm in idx["orgs"].items() if _phrase_in(k, hay)})
    # a recurring capitalised name that is a person the project knows, though not on the invite
    said = [nm for nm in (cn.get("recurring") or [])
            if _norm(nm) in idx["people"] and _norm(nm) not in {_norm(p) for p in people}]
    keys = {_org_norm(o) for o in orgs} | {_norm(p) for p in people + said}
    keys |= {_org_norm(r) for r in cn.get("recurring") or [] if len(_org_norm(r).split()) >= 2}
    keys = {k for k in keys if len(k) >= 4}
    docs = [t for t in idx["titles"] if any(_phrase_in(k, _org_norm(t)) for k in keys)]
    pts = 3 * len(people) + 2 * len(orgs) + 2 * len(said) + min(len(docs), 3)
    if pts <= 0:
        return None
    reasons = []
    if people:
        reasons.append(f"{len(people)} {'person' if len(people) == 1 else 'people'} on the call "
                       f"{'is' if len(people) == 1 else 'are'} in this project: {_names(people)}")
    if said:
        reasons.append(f"named on the call and in this project: {_names(said)}")
    if orgs:
        reasons.append(f"{'company' if len(orgs) == 1 else 'companies'} in this project: {_names(orgs)}")
    if docs:
        reasons.append(f"{len(docs)} document{'s' if len(docs) != 1 else ''} here "
                       f"name{'s' if len(docs) == 1 else ''} them: {_names(docs, 2)}")
    return {"score": pts, "reasons": reasons}


def suggest(job: Dict[str, Any]) -> List[Dict[str, Any]]:
    """Up to 3 projects the call looks like it belongs to, best first; [] when none match."""
    cn = job.get("call_names") or {}
    if not cn:
        return []
    out = []
    for name in _project_names():
        idx = project_index(name)
        if not idx:
            continue
        s = score_project(cn, idx)
        if s:
            out.append({"project": name, **s})
    out.sort(key=lambda r: (-r["score"], r["project"]))
    return out[:MAX_SUGGESTIONS]


# ── file / unfile / discard ─────────────────────────────────────────────────────────────────

def _job(job_id: str) -> Dict[str, Any]:
    from . import jobs
    jobs.refresh()
    j = jobs._JOBS.get(job_id)
    if not j:
        raise SortError("no such call", "not_found")
    if not j.get("unsorted"):
        raise SortError("this call was recorded into a project; it is not sorted here", "not_unsorted")
    return j


# cg216: filing and taking out are one at a time in this process: two requests filing the same call
# into the same project at once both passed the "already filed" check and filed it twice (one row
# then outlived the document a later unfile removed)
FILING_LOCK = threading.RLock()


def file(S, job_id: str, projects: List[str]) -> Dict[str, Any]:
    """Import the kept transcript into each named project. One project failing is reported for that
    project and undoes nothing else."""
    with FILING_LOCK:
        return _file(S, job_id, projects)


def _file(S, job_id: str, projects: List[str]) -> Dict[str, Any]:
    from . import jobs
    j = _job(job_id)
    if j["state"] not in ("to_sort", "done"):
        raise SortError("the call is not transcribed yet", "not_ready")
    path = kept_path(j)
    if not path.is_file():
        raise SortError("the kept transcript of this call is gone", "transcript_lost")
    known = set(_project_names())
    default = getattr(S._resolved(), "name", None)
    after = _after(j)
    results = []
    for proj in projects:
        if proj not in known:
            results.append({"project": proj, "ok": False, "code": "no_such_project",
                            "error": "there is no project with that name"})
            continue
        if any(f["project"] == proj for f in j.get("filed") or []):
            results.append({"project": proj, "ok": True, "already": True,
                            "doc_id": next(f["doc_id"] for f in j["filed"] if f["project"] == proj)})
            continue
        try:
            doc = S.ingest_own_file(str(path), jobs.doc_id_of(j), proj if proj != default else None)
        except Exception as e:  # noqa: BLE001
            _log.warning("filing a call failed", exc_info=True)
            results.append({"project": proj, "ok": False, "code": "import_failed",
                            "error": f"could not add the transcript: {e}"[:300]})
            continue
        if not doc.get("extracted"):
            results.append({"project": proj, "ok": False,
                            "code": doc.get("reason_code") or "import_failed",
                            "error": doc.get("reason") or "the transcript was not added"})
            continue
        did = doc.get("doc_id") or jobs.doc_id_of(j)
        with jobs._LOCK:
            j.setdefault("filed", []).append({"project": proj, "doc_id": did, "at": time.time()})
            first = j["filed"][0]
            jobs._finish(j, "done", doc_id=first["doc_id"], profile=first["project"], stage="Filed")
        _after_steps(S, j, proj, did, after)
        results.append({"project": proj, "ok": True, "doc_id": did})
    if any(r.get("ok") and not r.get("already") for r in results):
        try:                          # cg280: carried into EVERY project filed now, then the kept copy goes
            from . import summary
            summary.drop_unfiled(job_id)
        except Exception:  # noqa: BLE001
            _log.debug("removing the kept summary of a filed call failed", exc_info=True)
    if j.get("session") and j.get("filed"):
        _session_state(j)
    return {"job": jobs.get(job_id), "results": results}


def _after_steps(S, j: Dict[str, Any], proj: str, did: str, after: Dict[str, Any]) -> None:
    """What a recording gets after it is saved, per project: voices named with confidence are
    remembered in THAT project, and the summary is written (for the open project; another project's
    is written when it is opened — as for any call recorded into another project)."""
    try:
        from . import calllist
        calllist.carry_ticks(S, j, proj, did)
    except Exception:  # noqa: BLE001 - the ticks are a bonus
        _log.debug("carrying the ticks of a call failed", exc_info=True)
    try:                              # cg221: a summary written while the call was unfiled is kept
        from . import summary
        from ..profile import resolve_read_profile
        summary.carry_unfiled(j["id"], resolve_read_profile(proj).data_dir, did, keep=True)
    except Exception:  # noqa: BLE001
        _log.debug("carrying the summary of a call failed", exc_info=True)
    if after.get("names") and after.get("history"):
        try:
            from . import attendees
            with S._bind_profile(proj):
                attendees.remember(S, did, after["names"], {}, after.get("prints") or {},
                                   after["history"])
        except Exception:  # noqa: BLE001
            _log.warning("remembering voices failed", exc_info=True)
    try:                              # cg279: a call filed with only the built-in summary is written at once
        from . import summary
        summary.after_recording(S, did, proj, after.get("layout"))
    except Exception:  # noqa: BLE001
        _log.warning("the call summary after filing failed", exc_info=True)


def _session_state(j: Dict[str, Any]) -> None:
    from . import recording
    try:
        filed = j.get("filed") or []
        if filed:
            recording.set_state(j["session"], "done", doc_id=filed[0]["doc_id"],
                                filed=[{"project": f["project"], "doc_id": f["doc_id"]} for f in filed])
        else:
            recording.set_state(j["session"], "to_sort", doc_id=None, filed=[], job_id=j["id"])
    except recording.RecordingError:
        pass


def unfile(S, job_id: str, project: str) -> Dict[str, Any]:
    """Remove the call from one project through the engine's own document removal (its facts that
    only the call supported, its text, its remembered voices). The kept transcript stays, so the
    call can be filed again; with no project left the call is back in `to_sort`."""
    with FILING_LOCK:
        return _unfile(S, job_id, project)


def _unfile(S, job_id: str, project: str) -> Dict[str, Any]:
    from . import jobs
    j = _job(job_id)
    row = next((f for f in j.get("filed") or [] if f["project"] == project), None)
    if row is None:
        raise SortError("the call is not filed in that project", "not_filed")
    default = getattr(S._resolved(), "name", None)
    out = S.forget_document(row["doc_id"], cascade=True,
                            profile=project if project != default else None)
    if isinstance(out, dict) and out.get("error") and "not found" not in str(out["error"]).lower():
        raise SortError(str(out["error"]), "remove_failed")
    with jobs._LOCK:
        j["filed"] = [f for f in j["filed"] if f is not row]
        if not j["filed"]:
            j.update(state="to_sort", stage="To sort", doc_id=None, profile=None)
        else:
            j.update(doc_id=j["filed"][0]["doc_id"], profile=j["filed"][0]["project"])
    jobs._save(True)
    if j.get("session"):
        _session_state(j)
    return {"job": jobs.get(job_id), "removed": {"project": project, "doc_id": row["doc_id"]}}


def discard(job_id: str) -> bool:
    """Delete a call waiting to be sorted: its kept transcript and its audio. A filed call is
    unfiled first (it is a document in a project, removed the ordinary way)."""
    from . import jobs, recording
    j = _job(job_id)
    if j["state"] != "to_sort":
        raise SortError("only a call waiting to be sorted can be discarded — remove it from its "
                        "projects first", "not_to_sort")
    shutil.rmtree(kept_folder(job_id), ignore_errors=True)
    if j.get("session"):
        try:
            recording.discard(j["session"])
        except recording.RecordingError:
            pass
    kept = j.get("kept_audio")
    if kept and not j.get("session"):
        shutil.rmtree(os.path.dirname(kept), ignore_errors=True)
    jobs._drop_staged(j)
    jobs.remove(job_id)
    jobs._save(True)
    return True
