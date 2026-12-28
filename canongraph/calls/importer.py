"""cg208 — a call brought in from another platform by the person's AI app.

The AI app is the bridge: it reads the other platform (Notion, Fireflies, Otter, a Teams export ...)
with ITS OWN connector and hands the call here through ONE action, `manage(action="call_import")`.
CanonGraph never holds another platform's credentials and makes no network call.

    import_call(S, args)       validate, build the call, add it to the person's list (and file it in a
                               project when one is named); the answer says what was added and where
    list_calls(S, ...)         `manage(action="calls")`: what is already there, one call in full
    imported_info(S, id)       the other platform's own summary and action items of one call

An imported call goes through the SAME path as a recording that is waiting to be sorted (sorting.py):
the transcript is kept in the Mac-wide calls area as a job in `to_sort`, in no project, until the
person files it (or the AI app names a project, which files it at once). So it is a call exactly like
an imported transcript file: same store, same states, same filing and un-filing.

The other platform's summary and action items are stored with the transcript FILE and served as
theirs ("Summary from <platform>"); they are never written into the call's text, never searched as
the call's words and never shown as CanonGraph's own summary.
"""
from __future__ import annotations

import hashlib
import html
import math
import json
import re
import time
import uuid
from datetime import datetime, timedelta
from typing import Any, Dict, List, Optional, Tuple

from . import audio_transcript as AT, jobs, parsers, sorting
from .model import Participant, Segment, Transcript, UNKNOWN_SPEAKER, clean_text

MAX_TRANSCRIPT_CHARS = 2_000_000
MAX_SEGMENTS = 20_000
MAX_PARTICIPANTS = 200
MAX_ACTION_ITEMS = 200
MAX_TITLE = 200
MAX_NAME = 120
MAX_SUMMARY = 50_000
MAX_ITEM_TEXT = 1_000
MAX_PLATFORM = 40
MAX_URL = 500
MAX_ID = 200
MAX_DURATION_S = 7 * 24 * 3600

# cg210: only HTML (and WebVTT's own <v>, <c>, <lang>) tags are markup; "<draft>" or "a < b" in what
# someone said are words and stay
_HTML_TAGS = ("a abbr address article aside b bdi bdo big blockquote body br button c caption center "
              "cite code col colgroup dd del details dfn div dl dt em embed fieldset figcaption figure "
              "font footer form h1 h2 h3 h4 h5 h6 head header hr html i iframe img input ins kbd label "
              "lang legend li link main mark meta nav noscript object ol optgroup option p param pre q "
              "rp rt ruby s samp script section select small source span strike strong style sub "
              "summary sup svg table tbody td template textarea tfoot th thead time title tr tt u ul "
              "v var video wbr").split()
_TAG = re.compile(r"<!--.*?-->|<![^>]*>|<\?[^>]*>|<\s*/?\s*(?:" + "|".join(_HTML_TAGS)
                  + r")(?=[\s/>.])[^>]*>", re.I | re.S)
_BLOCK = re.compile(r"(?is)<\s*(script|style)\b.*?<\s*/\s*\1\s*>")
_ID = re.compile(r"[0-9a-f]{12}")


class ImportRefused(Exception):
    def __init__(self, message: str, code: str = "refused"):
        super().__init__(message)
        self.code = code


# ── cleaning ────────────────────────────────────────────────────────────────────────────────

def plain(s: Any) -> str:
    """Text with no markup kept: tags (and the content of script / style) are dropped, entities are
    read as the characters they stand for, whitespace is collapsed."""
    t = str(s if s is not None else "")
    for _ in range(2):
        t = _TAG.sub(" ", _BLOCK.sub(" ", t))
        t = html.unescape(t)
    return clean_text(t)


def _text(v: Any, what: str, cap: int, required: bool = False) -> Optional[str]:
    if v is None or (isinstance(v, str) and not v.strip()):
        if required:
            raise ImportRefused(f"{what} is required.", "missing")
        return None
    if not isinstance(v, (str, int, float)) or isinstance(v, bool):
        raise ImportRefused(f"{what} must be text.", "bad_type")
    t = plain(v)
    if not t and required:
        raise ImportRefused(f"{what} is required.", "missing")
    if len(t) > cap:
        raise ImportRefused(f"{what} is too long: {len(t):,} characters, at most {cap:,}.", "too_long")
    return t or None


def local_stamp(s: str) -> str:
    """cg291: the time stamp as the PERSON lived it, so its first ten characters (the day shown, the day
    "by Friday" is resolved from, the sort order) are the day where they were. A stamp with its own
    offset keeps that offset; one in UTC ("Z", "+00:00", which says nothing of where the person was) and
    one with no offset are read in the Mac's time zone. A date alone is a day already."""
    t = (s or "").strip()
    if not t or re.fullmatch(r"\d{4}-\d{2}-\d{2}", t):
        return t
    try:
        d = datetime.fromisoformat(t.replace("Z", "+00:00").replace(" ", "T", 1))
        off = d.utcoffset()
        if off is None or off == timedelta(0):
            d = d.astimezone()                       # no offset: already the Mac's wall clock; UTC: moved into it
        return d.isoformat(timespec="seconds")
    except (ValueError, OverflowError, OSError):
        return t[:40]


def _when(v: Any) -> Tuple[Optional[str], Optional[str]]:
    """(started_at as ISO, the start minute to compare duplicates by)."""
    if v is None or v == "":
        return None, None
    s = str(v).strip()
    try:
        if re.fullmatch(r"\d{4}-\d{2}-\d{2}", s):
            datetime.strptime(s, "%Y-%m-%d")
            return s, s
        d = datetime.fromisoformat(s.replace("Z", "+00:00").replace(" ", "T", 1))
    except ValueError:
        raise ImportRefused(f"started must be an ISO date (2026-11-03) or date and time "
                            f"(2026-11-03T14:30:00Z); got {s[:40]!r}.", "bad_date")
    return local_stamp(s[:40]), d.strftime("%Y-%m-%dT%H:%M")


def _seconds(v: Any, what: str) -> Optional[float]:
    if v is None or v == "":
        return None
    if isinstance(v, bool) or not isinstance(v, (int, float)):
        try:
            v = float(str(v))
        except ValueError:
            raise ImportRefused(f"{what} must be a number of seconds.", "bad_number")
    if not math.isfinite(v) or v < 0 or v > MAX_DURATION_S:
        raise ImportRefused(f"{what} must be between 0 and {MAX_DURATION_S:,} seconds.", "bad_number")
    return float(v)


def _participants(v: Any) -> List[Participant]:
    if v is None:
        return []
    if not isinstance(v, list):
        raise ImportRefused("participants must be a list of {name, email?, org?}.", "bad_type")
    if len(v) > MAX_PARTICIPANTS:
        raise ImportRefused(f"Too many participants: {len(v):,}, at most {MAX_PARTICIPANTS}.", "too_many")
    out: List[Participant] = []
    seen = set()
    for p in v:
        if isinstance(p, str):
            p = {"name": p}
        if not isinstance(p, dict):
            raise ImportRefused("each participant must be {name, email?, org?}.", "bad_type")
        name = _text(p.get("name"), "A participant's name", MAX_NAME, required=True)
        email = _text(p.get("email"), "A participant's email", 254)
        org = _text(p.get("org"), "A participant's org", MAX_NAME)
        if name.casefold() in seen:
            continue
        seen.add(name.casefold())
        out.append(Participant(name, email.lower() if email else None, org))
    return out


def _action_items(v: Any) -> List[Dict[str, str]]:
    if v is None:
        return []
    if not isinstance(v, list):
        raise ImportRefused("action_items must be a list of {text, owner?, due?}.", "bad_type")
    if len(v) > MAX_ACTION_ITEMS:
        raise ImportRefused(f"Too many action items: {len(v):,}, at most {MAX_ACTION_ITEMS}.", "too_many")
    out = []
    for a in v:
        if isinstance(a, str):
            a = {"text": a}
        if not isinstance(a, dict):
            raise ImportRefused("each action item must be {text, owner?, due?}.", "bad_type")
        row = {"text": _text(a.get("text"), "An action item's text", MAX_ITEM_TEXT, required=True)}
        for k in ("owner", "due"):
            val = _text(a.get(k), f"An action item's {k}", MAX_NAME)
            if val:
                row[k] = val
        out.append(row)
    return out


def _source(v: Any) -> Dict[str, str]:
    if not isinstance(v, dict):
        raise ImportRefused("source is required: {platform, url?, id?} - the platform the call "
                            "came from, for example {\"platform\": \"Notion\"}.", "missing")
    platform = _text(v.get("platform"), "source.platform", MAX_PLATFORM, required=True)
    out = {"platform": platform}
    url = _text(v.get("url"), "source.url", MAX_URL)
    if url:
        if not re.match(r"^https?://", url, re.I):
            raise ImportRefused("source.url must be a web link (https://...).", "bad_url")
        out["url"] = url
    ident = _text(v.get("id"), "source.id", MAX_ID)
    if ident:
        out["id"] = ident
    return out


def _segments(v: Any) -> List[Tuple[str, Optional[float], str]]:
    if not isinstance(v, list):
        raise ImportRefused("segments must be a list of {speaker?, start_s?, text}.", "bad_type")
    if len(v) > MAX_SEGMENTS:
        raise ImportRefused(f"Too many segments: {len(v):,}, at most {MAX_SEGMENTS:,}. Send the call "
                            "as fewer, longer turns.", "too_many")
    out, chars = [], 0
    for s in v:
        if not isinstance(s, dict):
            raise ImportRefused("each segment must be {speaker?, start_s?, text}.", "bad_type")
        tx = plain(s.get("text"))
        if not tx:
            continue
        chars += len(tx)
        if chars > MAX_TRANSCRIPT_CHARS:
            raise ImportRefused(f"The transcript is too long: more than {MAX_TRANSCRIPT_CHARS:,} "
                                "characters.", "too_long")
        sp = _text(s.get("speaker"), "A speaker's name", MAX_NAME) or UNKNOWN_SPEAKER
        out.append((sp, _seconds(s.get("start_s"), "A segment's start_s"), tx))
    if not out:
        raise ImportRefused("The segments carry no text.", "no_text")
    return out


_NOT_A_TRANSCRIPT = ("That text does not read as a transcript: CanonGraph found no turns where a "
                     "person speaks (lines like \"Mara Lind: ...\", a name with a time, or timed "
                     "cues). A schedule, an agenda or meeting notes are not transcripts. Send the "
                     "turns as `segments` instead, or leave the page out of the calls.")

_NOT_A_CALL_TIMES = ("This does not look like a call: the speakers are times of day (such as \"9:30 AM\" "
                     "or \"ET\"), which are never people, or most turns open with a time of day, so it "
                     "reads like an agenda or a schedule. Ask the person whether it really is a call. "
                     "If it is, only the person can say so, in CanonGraph: ask them to import the file in "
                     "CanonGraph (the app offers \"It is a call: import it anyway\"); if not, leave it "
                     "out of the calls.")


# ── building the call ───────────────────────────────────────────────────────────────────────

def build(args: Dict[str, Any]) -> Tuple[Transcript, Dict[str, Any], str]:
    """(the Transcript, what the other platform said itself, the start minute). Raises ImportRefused."""
    if not isinstance(args, dict):
        raise ImportRefused("call_import takes an object: {title, source, segments or transcript, ...}.")
    unknown = set(args) - {"title", "started", "duration_s", "participants", "segments", "transcript",
                           "summary", "action_items", "source", "project"}
    if unknown:
        raise ImportRefused("Unknown field(s): " + ", ".join(sorted(map(str, unknown))) + ".", "unknown_field")
    title = _text(args.get("title"), "title", MAX_TITLE, required=True)
    started, minute = _when(args.get("started"))
    duration = _seconds(args.get("duration_s"), "duration_s")
    people = _participants(args.get("participants"))
    summary = _text(args.get("summary"), "summary", MAX_SUMMARY)
    items = _action_items(args.get("action_items"))
    src = _source(args.get("source"))
    segs_in, text_in = args.get("segments"), args.get("transcript")
    if segs_in not in (None, []) and text_in not in (None, ""):
        raise ImportRefused("Send either `segments` or `transcript`, not both.", "both")
    if segs_in in (None, []) and text_in in (None, ""):
        raise ImportRefused("The call has no transcript: send `segments` ([{speaker?, start_s?, text}]) "
                            "or `transcript` (plain text).", "no_transcript")
    if text_in not in (None, ""):
        if not isinstance(text_in, str):
            raise ImportRefused("transcript must be text.", "bad_type")
        if len(text_in) > MAX_TRANSCRIPT_CHARS:
            raise ImportRefused(f"The transcript is too long: {len(text_in):,} characters, at most "
                                f"{MAX_TRANSCRIPT_CHARS:,}.", "too_long")
        if text_in.lstrip("\ufeff").lstrip().upper().startswith("WEBVTT"):
            # cg210: a WebVTT file's <v Name> tags ARE its speakers: the parser reads them
            read = parsers.detect(text_in.encode("utf-8"), "transcript.vtt")
        else:
            read = parsers.detect(_strip_markup(text_in).encode("utf-8"), "transcript.txt")
        if read is not None:
            for seg in read.segments:                    # no markup is kept, whatever the layout
                seg.text = plain(seg.text)
                seg.parts = [(st, plain(tx)) for st, tx in seg.parts]
            read.segments = [seg for seg in read.segments if seg.text]
        if read is None or not read.segments:
            raise ImportRefused(_NOT_A_TRANSCRIPT, "not_a_transcript")
        if len(read.segments) > MAX_SEGMENTS:
            raise ImportRefused(f"Too many turns: {len(read.segments):,}, at most {MAX_SEGMENTS:,}.", "too_many")
        segs = read.segments
        tr = Transcript(segments=segs, format="imported")
        tr.participants = people or list(read.participants)
        if started is None and read.started_at:
            started, minute = local_stamp(read.started_at), read.started_at
            tr.date_basis = read.date_basis
        duration = duration if duration is not None else read.duration_s
    else:
        cues = [(sp, st, None, tx) for sp, st, tx in _segments(segs_in)]
        segs = parsers.merge_cues(cues)
        if parsers.times_of_day_speak(segs):         # cg281: an agenda sent as turns, times of day as speakers
            raise ImportRefused(_NOT_A_CALL_TIMES, "not_a_transcript")
        tr = Transcript(segments=segs, format="imported")
        tr.participants = people
    tr.title = title
    tr.started_at = started
    if started and not tr.date_basis:
        tr.date_basis = "import"
    tr.platform = src["platform"]
    if duration is None:
        starts = [s.start_s for s in segs if s.start_s is not None]
        duration = float(max(starts)) if starts and max(starts) > 0 else None
    tr.duration_s = duration
    have = {p.name.casefold() for p in tr.participants}
    for s in segs:          # the people who spoke are on the call, listed or not
        if s.speaker != UNKNOWN_SPEAKER and s.speaker.casefold() not in have:
            tr.participants.append(Participant(s.speaker))
            have.add(s.speaker.casefold())
    imported: Dict[str, Any] = dict(src)
    if summary:
        imported["summary"] = summary
    if items:
        imported["action_items"] = items
    imported["imported_at"] = int(time.time())
    return tr, imported, minute or ""


def _strip_markup(t: str) -> str:
    """A pasted transcript may carry markup from the other platform's page: keep the words."""
    if "<" not in t:
        return t
    out = []
    for ln in t.split("\n"):
        out.append(html.unescape(_TAG.sub(" ", _BLOCK.sub(" ", ln))) if "<" in ln else ln)
    return "\n".join(out)


def content_key(title: str, minute: str, tr: Transcript) -> str:
    # cg210: with no start time the opening words alone would make every undated "Weekly sync" that
    # opens the same way one call: compare the whole transcript then
    first = " ".join(s.text for s in tr.segments)
    if minute:
        first = first[:200]
    raw = "\x1f".join([clean_text(title).casefold(), minute, clean_text(first).casefold()])
    return hashlib.sha1(raw.encode("utf-8")).hexdigest()


# query parameters that track a click, never name a page (Notion's pvs, utm_*, ...)
_TRACKING = re.compile(r"^(?:utm_\w+|pvs|ref|ref_src|source|fbclid|gclid|mc_\w+|si|share|s)$", re.I)


def _norm_url(u: Optional[str]) -> str:
    """One page, one key: no fragment, no tracking parameters, no trailing slash, any case."""
    from urllib.parse import parse_qsl, urlencode, urlsplit
    t = (u or "").strip()
    try:
        p = urlsplit(t)
    except ValueError:
        return t.rstrip("/").casefold()
    q = sorted((k, v) for k, v in parse_qsl(p.query, keep_blank_values=True) if not _TRACKING.match(k))
    out = f"{p.scheme}://{p.netloc}{p.path.rstrip('/')}" + (f"?{urlencode(q)}" if q else "")
    return out.casefold()


def find_duplicate(src: Dict[str, str], ckey: str) -> Optional[Dict[str, Any]]:
    """The imported call this one repeats: the same (platform, id), or the same url; with neither
    on the new call, the same title, start minute and opening words."""
    jobs.refresh()
    with jobs._LOCK:
        rows = [j for j in jobs._JOBS.values() if isinstance(j.get("imported"), dict)]
    for j in sorted(rows, key=lambda r: r.get("created_at") or 0):
        old = j["imported"]
        same_id = bool(src.get("id") and old.get("id")
                       and src["platform"].casefold() == str(old.get("platform") or "").casefold()
                       and src["id"] == old["id"])
        same_url = bool(src.get("url") and old.get("url") and _norm_url(src["url"]) == _norm_url(old["url"]))
        same_content = (not src.get("id") and not src.get("url") and old.get("content") == ckey)
        if same_id or same_url or same_content:
            return j
    return None


# ── the action ──────────────────────────────────────────────────────────────────────────────

def doc_name(title: str, started: Optional[str], platform: str, jid: str) -> str:
    base = re.sub(r"[\\/\x00-\x1f]+", " ", title).strip()[:100] or "Call"
    day = (started or "")[:10]
    if day:
        base += f", {day}"
    return f"{base} ({platform[:20]} {jid[:4]})"


def import_call(S, args: Dict[str, Any]) -> Dict[str, Any]:
    """Add one call. Never raises: a refusal is `{"error": sentence, "code": ...}`."""
    try:
        tr, imported, minute = build(args)
        project = args.get("project")
        if project not in (None, ""):
            project = _text(project, "project", MAX_NAME)
            if project not in sorting._project_names():
                raise ImportRefused(f"There is no project called {project!r}. Leave `project` out to "
                                    "add the call to the person's list without filing it, or use "
                                    "the name of a project that exists.", "no_such_project")
            try:               # cg351: an AI app files into a walled project (or from one): refused
                S._refuse_wall_from_ai_app(project)
            except Exception as e:  # noqa: BLE001
                raise ImportRefused(str(e), "walled")
            try:               # cg354: filing a call IS a change: an AI app files into the open project only
                S._refuse_named_from_ai_app(project, True)
            except Exception as e:  # noqa: BLE001
                raise ImportRefused(str(e), "other_project")
        else:
            project = None
        ckey = content_key(tr.title, minute, tr)
        dup = find_duplicate(imported, ckey)
        if dup is not None:
            return _already(dup)
    except ImportRefused as e:
        return {"error": str(e), "code": e.code}
    imported["content"] = ckey
    jobs.refresh()
    jid = uuid.uuid4().hex[:12]
    name = doc_name(tr.title, tr.started_at, imported["platform"], jid)
    data = AT.build(tr, {"stt": None, "diarized": False}, imported=imported)
    now = time.time()
    job = {"id": jid, "name": name, "state": "saving", "progress": 1.0, "stage": "Adding the call",
           "created_at": now, "started_at": now, "finished_at": None, "staged": None,
           "profile": None, "data_dir": None, "keep_audio": False, "error": None, "code": None,
           "doc_id": None, "unsorted": True, "filed": [], "suggestions": [],
           "imported": {k: imported[k] for k in ("platform", "url", "id", "content") if imported.get(k)},
           "call_title": tr.title[:140], "call_date": tr.started_at,
           "turns": len(tr.segments), "speakers": len(tr.speakers()),
           "call_people": [p.name for p in tr.participants if p.name][:40],
           "call_duration_s": int(tr.duration_s) if tr.duration_s else None}
    try:
        sorting.hold(job, data, tr, {"title": tr.title})
    except Exception as e:  # noqa: BLE001
        return {"error": f"The call could not be kept: {str(e)[:200]}", "code": "keep_failed"}
    with jobs._LOCK:
        jobs._JOBS[jid] = job
        jobs._CANCEL[jid] = __import__("threading").Event()
        jobs._finish(job, "to_sort", stage="To sort")
    out = {"added": True, "id": jid, "title": tr.title, "date": tr.started_at,
           "source": imported["platform"], "turns": len(tr.segments), "speakers": tr.speakers()[:12],
           "participants": len(tr.participants), "filed": False,
           "summary_from_source": bool(imported.get("summary")),
           "action_items": len(imported.get("action_items") or [])}
    extra = (f" {imported['platform']}'s own summary is kept and shown as \"Summary from "
             f"{imported['platform']}\"" + (f", with {out['action_items']} action item(s)" if out["action_items"] else "")
             + "." if out["summary_from_source"] or out["action_items"] else "")
    if project:
        res = sorting.file(S, jid, [project])
        r0 = (res.get("results") or [{}])[0]
        if r0.get("ok"):
            out.update(filed=True, project=project, doc_id=r0.get("doc_id"))
            out["say_to_the_person"] = (
                f"Added the call \"{tr.title}\" from {imported['platform']} to CanonGraph and filed it "
                f"in the project \"{project}\" ({out['turns']} turns). Find it in CanonGraph under "
                f"Calls." + extra)
        else:
            out["say_to_the_person"] = (
                f"Added the call \"{tr.title}\" from {imported['platform']} to CanonGraph, but it "
                f"could not be filed in \"{project}\" ({r0.get('error') or 'unknown reason'}). It is "
                "in Calls under To sort; the person can file it there." + extra)
            out["file_error"] = r0.get("error")
    else:
        out["say_to_the_person"] = (
            f"Added the call \"{tr.title}\" from {imported['platform']} to the person's own list of "
            f"calls ({out['turns']} turns). It is not in any project yet: find it in CanonGraph under "
            "Calls, in To sort, where it can be filed into a project." + extra)
    out["nothing_else_changed"] = "No document, project or earlier call was changed."
    try:                                    # cg279: a clean summary at once, with no click, filed or not
        from . import summary
        if not out.get("filed"):
            summary.after_unfiled_recording(S, jid)
    except Exception:  # noqa: BLE001
        pass
    return out


def _already(j: Dict[str, Any]) -> Dict[str, Any]:
    filed = [{"project": f["project"], "doc_id": f["doc_id"]} for f in j.get("filed") or []]
    where = (f"filed in {', '.join(repr(f['project']) for f in filed)}" if filed
             else "in Calls, in To sort")
    return {"added": False, "already_imported": True, "id": j["id"], "title": j.get("call_title"),
            "date": j.get("call_date"), "source": (j.get("imported") or {}).get("platform"),
            "filed": bool(filed), "filed_in": filed,
            "say_to_the_person": (f"That call is already in CanonGraph (\"{j.get('call_title')}\", "
                                  f"{where}). Nothing was added and nothing was changed.")}


# ── reading what is there ───────────────────────────────────────────────────────────────────

def _row_of_job(j: Dict[str, Any]) -> Dict[str, Any]:
    imp = j.get("imported") or {}
    return {"id": j["id"], "title": j.get("call_title") or j.get("name"), "date": j.get("call_date"),
            "source": imp.get("platform") or ("Recorded on this Mac" if j.get("session") else "Recording"),
            "url": imp.get("url"), "filed": False, "state": "to_sort"}


def _source_label(call_row: Dict[str, Any]) -> str:
    imp = call_row.get("imported_from")
    if isinstance(imp, dict) and imp.get("platform"):
        return str(imp["platform"])
    return str(call_row.get("platform") or "")


def list_calls(S, id: Optional[str] = None, query: Optional[str] = None,  # noqa: A002
               limit: int = 50) -> Dict[str, Any]:
    """cg211: the same list the Calls screen shows (`calllist.list_all`), newest first, kept (cg216)
    to the open project, the calls in no project, and the projects the owner lets a question look
    into from the open one (`calllist.projects_for_ai`). `id` reads one call in full."""
    from . import calllist
    jobs.refresh()
    if id:
        return one(S, str(id))
    got = calllist.list_all(S, query=query, limit=max(1, min(int(limit or 50), 200)),
                            scope=calllist.projects_for_ai(S))        # cg216: never across the owner's rules
    return {"calls": got["calls"], "total": got["total"], "not_filed": got["not_filed"]}


def _job_bytes(j: Dict[str, Any]) -> Optional[bytes]:
    try:
        return sorting.kept_path(j).read_bytes()
    except (OSError, sorting.SortError):
        return None


def _gone(cid: str) -> Dict[str, Any]:
    """The one answer for a call that does not exist and a call this reader may not see (cg221)."""
    return {"error": f"no call {cid!r}", "code": "not_found"}


def one(S, cid: str) -> Dict[str, Any]:
    """One call, in full, for an AI app. cg221: by the SAME rule as the list - the open project, the calls
    in no project, and the projects `calllist.projects_for_ai` allows - whatever id the app holds (a job
    id, a document id, or the list's `project/document` key); anything else answers exactly as a call
    that does not exist."""
    from . import calllist, service
    allowed = calllist.projects_for_ai(S)
    _all, show_unfiled = calllist.visible_projects()
    active = S._active_name()
    project, doc_id = None, cid
    if calllist.hidden_from_ai(S, cid):                 # cg222: "@<job>" is the same call as "<job>"
        return {"error": "no such call", "code": "not_found"}
    if _ID.fullmatch(cid):
        j = jobs._JOBS.get(cid)
        if j and j.get("unsorted"):
            if not calllist.job_visible(j, allowed, show_unfiled):
                return _gone(cid)
            row = _row_of_job(j)
            filed = [f for f in j.get("filed") or [] if f.get("project") in allowed]
            if filed:
                row["filed"] = True
                row["filed_in"] = [{"project": f["project"], "doc_id": f["doc_id"]} for f in filed]
            data = _job_bytes(j)
            info = AT.imported_info(data) if data else None
            row.update(turns=j.get("turns"), speakers=j.get("speakers"))
            if info:
                row.update(_theirs(info))
            return row
        if j and j.get("profile") and j.get("doc_id"):            # recorded straight into a project
            project, doc_id = j["profile"], j["doc_id"]
    else:
        head, sep, rest = cid.partition("/")
        if sep and head in calllist.visible_projects()[0]:
            project, doc_id = head, rest
    if project is not None and project not in allowed:
        return _gone(cid)
    if project is not None and project != active:
        try:
            got = calllist.read_project_call(S, project, doc_id, None, 1)
        except sorting.SortError:
            return _gone(cid)
    else:
        got = service.get_call(S, doc_id, None, 1, False, person=True)
    if got.get("error"):
        return {"error": got["error"], "code": got.get("code") or "not_found"}
    row = {"id": got["doc_id"], "title": got["title"], "date": got.get("date") or got.get("started_at"),
           "source": _source_label(got), "url": (got.get("imported_from") or {}).get("url"),
           "filed": True, "turns": got.get("turns_total"), "speakers": got.get("speakers")}
    if got.get("summary"):
        row["summary"] = got["summary"].get("summary")
        row["summary_by"] = "CanonGraph (" + str(got["summary"].get("engine")) + ")"
    if project is not None and project != active:
        info = got.get("imported_summary")
        if info:
            row.update(_theirs({"summary": info.get("text"), "action_items": info.get("action_items")}))
        return row
    info = imported_info(S, got["doc_id"])
    if info:
        row.update(_theirs(info))
    return row


def _theirs(info: Dict[str, Any]) -> Dict[str, Any]:
    out: Dict[str, Any] = {}
    if info.get("summary"):
        out["summary_from_source"] = {"platform": info.get("platform"), "text": info["summary"]}
    if info.get("action_items"):
        out["action_items_from_source"] = info["action_items"]
    return out


def imported_info(S, doc_id: str) -> Optional[Dict[str, Any]]:
    """The other platform's own summary and action items of a filed call (read from the stored
    transcript file), or None."""
    try:
        store = S._store()
        vs = store.document_versions(doc_id)
        aid = vs[-1].get("asset_id") if vs else None
        assets = S._asset_store()
        if not aid or assets is None or not assets.exists(aid):
            return None
        with open(assets.path_for(aid), "rb") as fh:
            return AT.imported_info(fh.read())
    except Exception:  # noqa: BLE001 - a missing file is "no summary of theirs", never an error
        return None
