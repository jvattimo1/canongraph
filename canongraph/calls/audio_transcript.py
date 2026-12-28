"""A transcribed recording as a file: the one record a call made from audio is built from.

    {"canongraph_audio_transcript": 1, "title": ..., "started_at": ..., "duration_s": ...,
     "engine": {...}, "names": {"Speaker 1": "Dana Kline"}, "history": [...],
     "segments": [{"speaker": "Speaker 1", "start": 0.6, "end": 9.9, "parts": [[0.6, "text"], ...]}]}

The transcription job writes this JSON and imports it like any other call file, so a call made
from a recording goes through the very same path as an Otter export (render, chunks, citations
"12:34 · Speaker 1", digest) and nothing else needs to know where it came from. The stored original
of the document IS this file.

Speaker names are NOT edited into `segments`: `names` maps a diarization label to the name a person
gave it and is applied when the file is read. So a rename is a new version of the document (an
event in the log), `history` says who/what/when, and un-naming is a rename back to the label —
nothing is ever overwritten. No audio is in this file.
"""
from __future__ import annotations

import json
import re
import time
from typing import Any, Dict, List, Optional

from .model import Segment, Transcript

MAGIC = "canongraph_audio_transcript"
MAX_HISTORY = 200
# cg378: where a transcribed recording came from. `recorded` = made in the app; `calls` = added on the Calls
# screen (or filed from its not-filed list); `documents` = arrived with a folder, a watch, a drop on
# Documents or an AI app's ingest_file. The person's later switch is NOT written here (it is a side file,
# calls/origin.py): the stored record is never rewritten. A record with none (older ones) is judged there too.
ORIGINS = ("calls", "documents", "recorded")


def origin_of(data: bytes) -> Optional[str]:
    obj = load(data)
    o = obj.get("origin") if obj else None
    return o if o in ORIGINS else None



def sniff(data: bytes) -> bool:
    return MAGIC.encode() in data[:400]


def build(tr: Transcript, engine: Dict[str, Any], names: Optional[Dict[str, str]] = None,
          history: Optional[List[Dict[str, Any]]] = None,
          recording: Optional[Dict[str, Any]] = None,
          suggestions: Optional[Dict[str, Any]] = None,
          voices: Optional[Dict[str, Any]] = None,
          imported: Optional[Dict[str, Any]] = None,
          origin: Optional[str] = None) -> bytes:
    obj = {
        MAGIC: 1, "title": tr.title, "started_at": tr.started_at, "date_basis": tr.date_basis,
        "duration_s": tr.duration_s, "engine": engine, "names": dict(names or {}),
        "history": list(history or [])[-MAX_HISTORY:],
        "segments": [{"speaker": s.speaker, "start": s.start_s, "end": s.end_s,
                      "parts": [[p[0], p[1]] for p in (s.parts or [(s.start_s, s.text)])]}
                     for s in tr.segments],
    }
    if origin in ORIGINS:
        obj["origin"] = origin           # cg378: where the recording came from (see `origin_of`)
    if tr.notes:
        obj["notes"] = [[a, t] for a, t in tr.notes]
    if recording:
        obj["recording"] = recording
        obj["origin"] = "recorded"
    if suggestions:
        obj["suggestions"] = suggestions
    if imported:
        # cg208: a call an AI app brought in from another platform (calls/importer.py): where it came
        # from, that platform's own summary and action items, and the people it listed
        obj["imported"] = imported
        obj["participants"] = [p.to_dict() for p in tr.participants]
        obj["format"] = "imported"
    if voices:                       # what each voice sounds like (a fingerprint, never audio)
        obj["voices"] = {k: {"emb": v.get("emb"), "secs": v.get("secs")} for k, v in voices.items()
                         if isinstance(v, dict) and v.get("emb")}
    return json.dumps(obj, ensure_ascii=False, separators=(",", ":")).encode("utf-8")


def load(data: bytes) -> Optional[Dict[str, Any]]:
    try:
        obj = json.loads(data.decode("utf-8", "replace"))
    except ValueError:
        return None
    return obj if isinstance(obj, dict) and obj.get(MAGIC) == 1 else None


def parse(data: bytes, filename: str = "") -> Optional[Transcript]:
    """The Transcript, with each speaker shown under the name a person gave it."""
    obj = load(data)
    if obj is None:
        return None
    if isinstance(obj.get("imported"), dict):
        return _parse_imported(obj)
    names = {k: v for k, v in (obj.get("names") or {}).items() if isinstance(v, str) and v.strip()}
    segs: List[Segment] = []
    for s in obj.get("segments") or []:
        label = str(s.get("speaker") or "Speaker 1")
        who = names.get(label, label)
        parts = [(p[0], str(p[1])) for p in (s.get("parts") or []) if len(p) == 2]
        text = " ".join(t for _, t in parts)
        if not text.strip():
            continue
        if segs and segs[-1].speaker == who:                 # two labels given the same name merge
            segs[-1].parts.extend(parts)
            segs[-1].text += " " + text
            segs[-1].end_s = s.get("end")
        else:
            segs.append(Segment(who, s.get("start"), s.get("end"), text, parts))
    if not segs:
        return None
    from .parsers import _title_from_name, find_date
    tr = Transcript(title=obj.get("title") or _title_from_name(filename),
                    started_at=obj.get("started_at"), date_basis=obj.get("date_basis"),
                    duration_s=obj.get("duration_s"), platform="Recording", segments=segs,
                    format="audio")
    if not tr.started_at:
        d = find_date(filename or "") or find_date(tr.title or "")
        if d:
            tr.started_at, tr.date_basis = d, "file name"
    from .model import Participant
    seen: List[str] = []
    for s in segs:
        if s.speaker not in seen:
            seen.append(s.speaker)
    rec = obj.get("recording") if isinstance(obj.get("recording"), dict) else None
    for a in ((rec or {}).get("attendees") or []) + ((rec or {}).get("invited") or []):
        # invited per the calendar, named on the call or not: they are the people of the call
        # (invited, which is not the same as having spoken: the speaker count never includes them)
        if isinstance(a, str) and a.strip() and a.strip() not in seen:
            seen.append(a.strip())
    # an unnamed voice ("Speaker 3") is not a participant: it is listed under "Who is who"
    tr.participants = [Participant(n) for n in seen if not re.match(r"^Speaker \d+$", n)]
    tr.notes = [(n[0] if isinstance(n[0], (int, float)) else None, str(n[1]))
                for n in (obj.get("notes") or []) if isinstance(n, list) and len(n) == 2
                and str(n[1]).strip()]
    if rec:
        tr.platform = "Recorded on this Mac"

    tr.extra = {"voices": len(speakers(data)),
                "audio": {"engine": (obj.get("engine") or {}).get("stt"),
                          "diarized": bool((obj.get("engine") or {}).get("diarized", True)),
                          "diarized_until_s": (obj.get("engine") or {}).get("diarized_until_s"),
                          "speakers": [{"label": r["label"], "name": r["name"]}
                                       for r in speakers(data)][:12],
                          "renames": len(obj.get("history") or [])}}
    if obj.get("origin") in ORIGINS:
        tr.extra["origin"] = obj["origin"]
    if rec and isinstance(rec.get("partial"), dict) and rec["partial"].get("label"):
        tr.extra["partial"] = str(rec["partial"]["label"])[:200]
    if rec:
        # calls2b: what a live recording adds (bounded: meta_of drops `extra` over 1200 bytes)
        tr.extra["recording"] = {"session": rec.get("session"), "me": rec.get("me"),
                                 "consent_told": bool(rec.get("consent_told")),
                                 "layout": rec.get("layout"), "notes": len(tr.notes),
                                 "system_audio": rec.get("system_audio")}
    return tr


def _parse_imported(obj: Dict[str, Any]) -> Optional[Transcript]:
    """A call brought in from another platform: its turns as the other platform wrote them (no
    renaming, no voices), its own summary kept apart (`imported_info`)."""
    from .model import Participant
    segs: List[Segment] = []
    for s in obj.get("segments") or []:
        parts = [(p[0] if isinstance(p[0], (int, float)) else None, str(p[1]))
                 for p in (s.get("parts") or []) if isinstance(p, list) and len(p) == 2]
        text = " ".join(t for _, t in parts)
        if text.strip():
            segs.append(Segment(str(s.get("speaker") or "Unknown speaker"), s.get("start"),
                                s.get("end"), text, parts))
    if not segs:
        return None
    imp = obj["imported"]
    tr = Transcript(title=obj.get("title") or "", started_at=obj.get("started_at"),
                    date_basis=obj.get("date_basis"), duration_s=obj.get("duration_s"),
                    platform=str(imp.get("platform") or "")[:40] or None, segments=segs,
                    format="imported")
    tr.participants = [Participant(str(p.get("name")), p.get("email"), p.get("org"))
                       for p in obj.get("participants") or [] if isinstance(p, dict) and p.get("name")]
    tr.extra = {"imported_from": {k: imp.get(k) for k in ("platform", "url", "id") if imp.get(k)}}
    return tr


def imported_info(data: bytes) -> Optional[Dict[str, Any]]:
    """What the other platform said about its own call: {platform, url, id, summary, action_items},
    or None when the file is not an imported call."""
    obj = load(data)
    imp = obj.get("imported") if obj else None
    return dict(imp) if isinstance(imp, dict) else None


def rename(data: bytes, label: str, name: Optional[str], actor: str = "person") -> Optional[bytes]:
    """The file with speaker `label` shown as `name` (None/"" = back to the label), and the change
    appended to `history`. Returns None when the file is not an audio transcript or `label` is not
    one of its speakers."""
    obj = load(data)
    if obj is None:
        return None
    labels = {str(s.get("speaker")) for s in obj.get("segments") or []}
    if label not in labels:
        return None
    names = dict(obj.get("names") or {})
    before = names.get(label)
    name = (name or "").strip()
    if name:
        names[label] = name
    else:
        names.pop(label, None)
    hist = list(obj.get("history") or [])
    hist.append({"at": int(time.time()), "label": label, "from": before, "to": name or None,
                 "by": actor})
    obj["names"], obj["history"] = names, hist[-MAX_HISTORY:]
    return json.dumps(obj, ensure_ascii=False, separators=(",", ":")).encode("utf-8")


def voice_of(data: bytes, label: str) -> Optional[List[float]]:
    obj = load(data) or {}
    v = (obj.get("voices") or {}).get(label)
    return list(v["emb"]) if isinstance(v, dict) and v.get("emb") else None


def speakers(data: bytes) -> List[Dict[str, Any]]:
    """[{label, name, turns, seconds}] for the file's speakers, in order of first appearance."""
    obj = load(data)
    if obj is None:
        return []
    names = obj.get("names") or {}
    sugg = obj.get("suggestions") if isinstance(obj.get("suggestions"), dict) else {}
    taken = {str(v).casefold() for v in names.values() if v}
    out: Dict[str, Dict[str, Any]] = {}
    for s in obj.get("segments") or []:
        lab = str(s.get("speaker"))
        row = out.setdefault(lab, {"label": lab, "name": names.get(lab), "turns": 0, "seconds": 0.0,
                                   "suggestions": [] if names.get(lab) else
                                   [x for x in (sugg.get(lab) or []) if isinstance(x, dict)
                                    and str(x.get("name") or "").casefold() not in taken][:3]})
        row["turns"] += 1
        row["seconds"] += max(0.0, float((s.get("end") or 0) - (s.get("start") or 0)))
    return [dict(r, seconds=round(r["seconds"], 1)) for r in out.values()]
