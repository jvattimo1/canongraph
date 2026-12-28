"""The calls of a memory: list them, read one (a stretch of it), with who was on it.

A call is a document whose extraction record carries `call` (see render.meta_of); everything shown
here is read from the stored document, so nothing can disagree with search or with a citation.
"""
from __future__ import annotations

import re
from typing import Any, Dict, List, Optional, Tuple

from . import people as PE, render as R
from ..private_fs import private_dir, write_private
from .model import fmt_ts, parse_ts


def is_call(doc: Dict[str, Any]) -> bool:
    em = doc.get("extraction_meta")
    return isinstance(em, dict) and isinstance(em.get("call"), dict)


def call_documents(store) -> List[Dict[str, Any]]:
    """The call documents (doc_id, source, extraction_meta), doc_id order. cg156: a keyed read of
    the rows whose record names a call - `current_documents` read the whole text of every document
    (hundreds of MB on a data room) on every poll of the Calls screen. The SQL filter is a superset;
    `is_call` decides, exactly as before."""
    try:
        from ..conflicts.authority import _CALL_SQL
        from ..backends.sqlite_log_store import _decode_extraction_meta
        rows = store.query(f"SELECT doc_id, source, extraction_meta FROM document "
                           f"WHERE {_CALL_SQL} ORDER BY doc_id")
        for r in rows:
            r["extraction_meta"] = _decode_extraction_meta(r.get("extraction_meta"))
    except Exception:  # noqa: BLE001 - a store without the SQL surface
        return [d for d in store.current_documents() if is_call(d)]
    return [r for r in rows if is_call(r)]


def person_call_documents(store, project: Optional[str] = None) -> List[Dict[str, Any]]:
    """cg378: the call documents a PERSON sees as calls: `call_documents` that are not, at the moment,
    documents (calls/origin.py). Only lists and features shown as calls use this; every privacy gate (call
    text kept from a model) uses `call_documents`, which covers EVERY document with a call record."""
    import os
    from . import origin
    docs = call_documents(store)
    dd = os.path.dirname(str(getattr(store, "db_path", "") or "")) or None
    side = origin.Side(dd, project)       # the call's own project: "filed by hand" is read for it alone
    return [r for r in docs if origin.is_person_call(r["extraction_meta"]["call"], r["doc_id"], r.get("source"), side)]


def _is_person_call(S, ems: Dict[str, Any]) -> bool:
    """Is this call document (a `current_documents` row) a call for the person, in the open project?"""
    from . import origin
    res = S._resolved()
    side = origin.Side(getattr(res, "data_dir", None), getattr(res, "name", None))
    return origin.is_person_call(ems["extraction_meta"]["call"], ems["doc_id"], ems.get("source"), side)


def _doc_date(store, doc_id: str) -> Optional[Dict[str, Any]]:
    try:
        from ..docdates import fold as _df
        d = _df.dates(store).get(doc_id)
        return d if isinstance(d, dict) else None
    except Exception:  # noqa: BLE001
        return None


def _title_of(S, doc_id: str, call: Dict[str, Any], titles: Optional[Dict[str, str]] = None) -> str:
    """The person's own title when they typed one (cg211), else the call's. `titles` (s6a O3): the
    titles file already read once for a whole list; without it the file is read for this call."""
    try:
        from . import calllist
        if titles is not None:
            return titles.get(doc_id) or call.get("title") or ""
        return calllist.title_override(S, doc_id) or call.get("title") or ""
    except Exception:  # noqa: BLE001
        return call.get("title") or ""


def _switchable(call) -> bool:
    from . import origin
    return origin.switchable(call)


def _row(S, store, doc: Dict[str, Any], link_dict, dates: Dict[str, Any],
         titles: Optional[Dict[str, str]] = None) -> Dict[str, Any]:
    call = dict(doc["extraction_meta"]["call"])
    d = dates.get(doc["doc_id"])
    parts = PE.resolve_participants(link_dict, call.get("participants") or [])
    return {
        "doc_id": doc["doc_id"], "source": doc.get("source"),
        "title": _title_of(S, doc["doc_id"], call, titles), "format": call.get("format"),
        "started_at": call.get("started_at"),
        "date": (d or {}).get("display") if isinstance(d, dict) else None,
        "date_day": (d or {}).get("day") if isinstance(d, dict) else None,
        "date_basis": (d or {}).get("basis") if isinstance(d, dict) else None,
        "duration_s": call.get("duration_s"), "platform": call.get("platform"),
        "turns": call.get("turns"), "speakers": call.get("speakers"),
        "timed": call.get("timed", True),
        "participants": parts,
        "audio": call.get("audio") if isinstance(call.get("audio"), dict) else None,
        "partial": call.get("partial"),
        "imported_from": call.get("imported_from") if isinstance(call.get("imported_from"), dict) else None,
        "at_your_word": bool(call.get("at_your_word")),
        "can_treat_as_document": _switchable(call),
    }


def _dates(store) -> Dict[str, Any]:
    try:
        from ..docdates import fold as _df
        return _df.dates(store) or {}
    except Exception:  # noqa: BLE001
        return {}


def _titles(S) -> Optional[Dict[str, str]]:
    """The titles file, read once for a list (None when it cannot be read: each row then asks)."""
    try:
        from . import calllist
        return calllist.titles_of(S._resolved().data_dir)
    except Exception:  # noqa: BLE001
        return None


def list_calls(S, query: Optional[str] = None, limit: int = 100) -> Dict[str, Any]:
    """Every call in the memory, newest first (undated last): date, title, participants (with who
    the memory already knows), duration."""
    store = S._store()
    docs = person_call_documents(store, getattr(S._resolved(), "name", None))
    ld = S._link_dictionary() if docs else None
    dates = _dates(store) if docs else {}
    titles = _titles(S) if docs else None
    rows = [_row(S, store, d, ld, dates, titles) for d in docs]
    if query:
        q = query.strip().casefold()
        rows = [r for r in rows if q in (r["title"] or "").casefold()
                or q in (r["doc_id"] or "").casefold()
                or any(q in (p.get("name") or "").casefold() for p in r["participants"])]
    rows.sort(key=lambda r: (r["date_day"] or "", r["doc_id"]), reverse=True)
    rows.sort(key=lambda r: 0 if r["date_day"] else 1)
    total = len(rows)
    return {"calls": rows[:max(1, int(limit))], "total": total}


_RANGE = re.compile(r"^\s*(?:turns?\s+)?(\d+)?\s*[-–]\s*(\d+)?\s*$", re.IGNORECASE)


def parse_range(rng: Optional[str]) -> Tuple[str, Optional[float], Optional[float]]:
    """"12:30-20:00" / "12:30-" / "-5:00" -> ("time", lo, hi); "turns 10-30" -> ("turn", 10, 30)."""
    if not rng or not str(rng).strip():
        return "time", None, None
    s = str(rng).strip()
    if s.lower().startswith("turn"):
        m = _RANGE.match(s)
        if not m:
            raise ValueError(f"cannot read range {rng!r} — use '12:30-20:00' or 'turns 10-30'")
        return "turn", (float(m.group(1)) if m.group(1) else None), \
            (float(m.group(2)) if m.group(2) else None)
    a, sep, b = s.partition("-") if "–" not in s else s.partition("–")
    if not sep:
        raise ValueError(f"cannot read range {rng!r} — use '12:30-20:00' or 'turns 10-30'")
    lo = parse_ts(a.strip()) if a.strip() else None
    hi = parse_ts(b.strip()) if b.strip() else None
    if (a.strip() and lo is None) or (b.strip() and hi is None):
        raise ValueError(f"cannot read range {rng!r} — use '12:30-20:00' or 'turns 10-30'")
    return "time", lo, hi


def pick_turns(lines: List[Dict[str, Any]], range: Optional[str],  # noqa: A002
               max_turns: int = 200) -> Tuple[List[Dict[str, Any]], int]:
    """The turns of a call inside `range` (all by default), at most `max_turns`, each with its
    locator; and how many more there were."""
    mode, lo, hi = parse_range(range)
    if mode == "turn":
        picked = [t for t in lines if (lo is None or t["n"] >= lo) and (hi is None or t["n"] <= hi)]
    else:
        picked = [t for t in lines if (lo is None or (t["start_s"] is not None and t["start_s"] >= lo))
                  and (hi is None or (t["start_s"] is not None and t["start_s"] <= hi))] \
            if (lo is not None or hi is not None) else lines
    cap = max(1, min(int(max_turns or 200), 2000))
    more = max(0, len(picked) - cap)
    picked = picked[:cap]
    for t in picked:
        t["locator"] = f"{t['ts']} · {t['speaker']}"
    return picked, more


def get_call(S, doc_id: str, range: Optional[str] = None, max_turns: int = 200,  # noqa: A002
             digest: bool = False, person: bool = False) -> Dict[str, Any]:
    """One call: its row and the turns in `range` (all of it by default, capped at `max_turns`).
    Each turn carries the locator a search result would show for it ("12:34 · Speaker")."""
    if doc_id.startswith("@"):                  # cg211: a call in no project, read from its kept transcript
        from . import calllist, sorting
        try:
            return calllist.get_unfiled(S, doc_id[1:], max_turns)
        except sorting.SortError as e:
            return {"error": str(e), "code": "not_found"}
    store = S._store()
    doc = store.get_document(doc_id)
    if doc is None:
        return {"error": f"no call {doc_id!r}", "code": "not_found"}
    doc = dict(doc)
    ems = next((d for d in store.current_documents() if d["doc_id"] == doc_id), None)
    if ems is None or not is_call(ems):
        return {"error": f"{doc_id!r} is a document, not a call", "code": "not_a_call"}
    if person and not _is_person_call(S, ems):          # cg378: a transcript that is a document is no call for a person
        return {"error": f"{doc_id!r} is a document, not a call", "code": "not_a_call"}
    lines = R.parse_rendered(doc.get("text") or "")
    total = len(lines)
    picked, more = pick_turns(lines, range, max_turns)
    row = _row(S, store, ems, S._link_dictionary(), _dates(store))
    out: Dict[str, Any] = {**row, "turns_total": total, "range": range or None,
                           "lines": picked, "more": more,
                           "text_header": R.header_of(doc.get("text") or "")}
    if digest:
        from . import digest as D
        out["digest"] = D.call_digest(S, doc_id, doc.get("text") or "", row)
    aud = (ems["extraction_meta"]["call"] or {}).get("audio")
    if isinstance(aud, dict):
        out["audio"] = aud
    rec = (ems["extraction_meta"]["call"] or {}).get("recording")
    if isinstance(rec, dict):
        out["recording"] = rec
    # cg208: what the other platform said about its own call (shown as theirs, never as ours)
    if row.get("imported_from"):
        try:
            from . import importer as _imp
            info = _imp.imported_info(S, doc_id)
            if info and (info.get("summary") or info.get("action_items")):
                out["imported_summary"] = {"platform": info.get("platform"), "text": info.get("summary"),
                                           "action_items": info.get("action_items") or []}
        except Exception:  # noqa: BLE001
            pass
    # calls2b: the person's notes (in the text, so searched like the rest) and the stored summary
    notes = R.parse_notes(doc.get("text") or "")
    if notes:
        out["notes"] = notes
    try:
        from . import summary as _sm
        sm = _sm.stored(S, doc_id)
        if sm:
            out["summary"] = {k: sm.get(k) for k in ("engine", "model", "created_at", "summary")}
            out["summary"]["notes"] = _sm.render_notes(sm.get("summary") or {})   # cg279: in the order of meeting notes
            try:                                               # cg317: what happened to the last call's items
                from . import followup as _fu
                since = _fu.render_text(_fu.view_block(S, doc_id))
                if since:
                    out["summary"]["notes"] = (out["summary"]["notes"] + "\n\n" + since).strip()
            except Exception:  # noqa: BLE001
                pass
    except Exception:  # noqa: BLE001
        pass
    return out


# ── speakers of a call made from a recording (cg52) ──────────────────────────────────────────

def _audio_source(S, doc_id: str):
    """(bytes of the stored audio-transcript file, error dict) for a call made from a recording."""
    store = S._store()
    ems = next((d for d in store.current_documents() if d["doc_id"] == doc_id), None)
    if ems is None:
        return None, {"error": f"no call {doc_id!r}", "code": "not_found"}
    if not is_call(ems):
        return None, {"error": f"{doc_id!r} is a document, not a call", "code": "not_a_call"}
    if not _is_person_call(S, ems):                      # cg378: a transcript that is a document is no call for a person
        return None, {"error": f"{doc_id!r} is a document, not a call", "code": "not_a_call"}
    if (ems["extraction_meta"]["call"] or {}).get("format") != "audio":
        return None, {"error": "speakers can be named only on a call made from a recording",
                      "code": "not_audio"}
    vs = store.document_versions(doc_id)
    aid = vs[-1].get("asset_id") if vs else None
    assets = S._asset_store()
    if not aid or assets is None or not assets.exists(aid):
        return None, {"error": "the transcript's stored file is missing", "code": "no_source"}
    with open(assets.path_for(aid), "rb") as fh:
        return fh.read(), None


def list_speakers(S, doc_id: str) -> Dict[str, Any]:
    """The speakers of a recording-made call: label ("Speaker 1"), the name given (or None),
    turns, seconds, and whether the name is a person the memory already knows."""
    from . import audio_transcript as AT
    data, err = _audio_source(S, doc_id)
    if err:
        return err
    rows = AT.speakers(data)
    ld = S._link_dictionary()
    named = [{"name": r["name"]} for r in rows if r["name"]]
    res = {p["name"]: p for p in PE.resolve_participants(ld, named)} if named else {}
    for r in rows:
        hit = res.get(r["name"]) if r["name"] else None
        r["match"] = hit.get("match") if hit else None
        r["entity_id"] = hit.get("entity_id") if hit else None
    obj = AT.load(data) or {}
    return {"doc_id": doc_id, "speakers": rows, "history": (obj.get("history") or [])[-50:]}


def rename_speaker(S, doc_id: str, label: str, name: Optional[str]) -> Dict[str, Any]:
    """Show speaker `label` as `name` (empty/None = back to the label). A rename is a NEW VERSION of
    the call (an event in the log): passages, citations and the digest follow, `history` in the
    stored file says who/when, and renaming back undoes it — nothing is overwritten. The name is
    checked against the memory's people (exact or alias only): the answer says whether it is
    someone the memory already knows, ambiguous, or new. Two labels given one name become one
    speaker (the fix for a voice the separation split in two)."""
    import os
    import shutil
    from . import audio_transcript as AT, jobs
    label = (label or "").strip()
    name = " ".join((name or "").split())
    if len(name) > 120 or "\n" in (name or ""):
        return {"error": "a name is one line of at most 120 characters", "code": "bad_name"}
    data, err = _audio_source(S, doc_id)
    if err:
        return err
    new = AT.rename(data, label, name or None)
    if new is None:
        return {"error": f"no speaker {label!r} in this call", "code": "no_such_speaker"}
    import uuid
    folder = jobs.queue_dir() / f"rename-{uuid.uuid4().hex[:10]}"
    private_dir(folder)
    path = str(folder / (os.path.basename(doc_id) + ".transcript.json"))
    try:
        write_private(path, new)
        out = S.ingest_own_file(path, doc_id)
    finally:
        shutil.rmtree(folder, ignore_errors=True)
    if not out.get("extracted"):
        return {"error": out.get("reason") or "the rename was not saved", "code": "not_saved"}
    try:                                   # voice memory: a named voice is recognised next time
        from . import voices as VO
        if name:
            VO.add(S, name, AT.voice_of(data, label) or [], doc_id, label, "user")
        else:
            VO.drop(S, doc_id, label)
    except Exception:  # noqa: BLE001 - a bonus; the rename stands
        pass
    info = list_speakers(S, doc_id)
    row = next((r for r in info.get("speakers", []) if r["label"] == label), {})
    return {"doc_id": doc_id, "label": label, "name": name or None, "match": row.get("match"),
            "entity_id": row.get("entity_id"), "speakers": info.get("speakers"),
            "unchanged": bool(out.get("unchanged"))}
