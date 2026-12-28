"""Call-transcript parsers, stdlib only (plus python-docx, already the Word reader's dependency).

Formats, detected by CONTENT (the extension only decides which sniffers are worth running):

    WebVTT   Zoom ("Name: text" cues), Teams (`<v Name>` voice tags), Meet, Otter exports
    SRT      with or without "Name:" prefixes
    DOCX     the Teams transcript export (and any Word file laid out as header lines + text)
    TXT      Otter / Fireflies / Granola ("Name  0:01" headers, "Speaker 1 (00:00:01)",
             "[00:01:23] Name: text") and plain "Name: text" chat logs
    JSON     generic {speaker, start, text} lists, and the wrappers vendors put around them

Conservative on purpose: a file is a call only when it reads as several speakers taking turns —
an ordinary note with a few "Field: value" lines must stay an ordinary document. `detect` returns
None for anything that is not clearly a conversation, and `parse_*` never raises on bad input.
"""
from __future__ import annotations

import io
import json
import os
import re
import unicodedata
import zipfile
from typing import Any, Dict, List, Optional, Tuple

from .model import (CAPITALS, Participant, Segment, Transcript, UNKNOWN_SPEAKER, _TS_ANY,
                    clean_text, parse_ts)

MIN_TURNS_TIMED = 3          # a VTT / SRT / header-style text with fewer cues is not worth a call
MIN_TURNS_PLAIN = 6          # an untimed "Name: text" log needs more evidence

_FIELD_LABELS = {
    "date", "time", "title", "subject", "note", "notes", "action", "actions", "decision",
    "decisions", "participants", "attendees", "agenda", "duration", "location", "summary",
    "topic", "topics", "re", "from", "to", "cc", "bcc", "sent", "meeting", "platform", "recorded",
    "recording", "transcript", "next", "status", "owner", "ps", "nb", "update", "question",
    "answer", "example", "warning", "important", "todo", "follow", "followup", "source", "link",
    "when", "where", "who", "what", "why", "how", "type", "version", "draft", "project",
    "company", "client", "name", "email", "phone", "address", "total", "amount", "price",
}

# ── a schedule is not a call ────────────────────────────────────────────────────────────────
# "09:30 AM ET Opening remarks" is a time of day, not 9 minutes 30 seconds into a recording, and
# "AM", "PM", "ET" are not people. A time followed or preceded by AM / PM / noon or a time-zone
# word is a clock time: never a cue's offset, and those words are never a speaker label.

_ZONES = ("ET EST EDT CT CST CDT MT MST MDT PT PST PDT AKST AKDT HST GMT UTC UT BST CET CEST EET "
          "EEST WET WEST MSK IST PKT SGT HKT JST KST AEST AEDT ACST AWST NZST NZDT CAT EAT "
          "WAT BRT ART CLT").split()
_ZONE_RX = "|".join(_ZONES)
_MERIDIEM = r"(?:[AaPp]\.?[Mm]\.?|[Nn]oon)"
# the words right AFTER a time that make it a time of day
_AFTER_CLOCK = re.compile(rf"^\s*(?:{_MERIDIEM}(?![A-Za-z])|(?:{_ZONE_RX})(?![A-Za-z]))")
# the word right BEFORE a time that makes it a time of day
_BEFORE_CLOCK = re.compile(rf"(?:^|[\s(\[])(?:{_MERIDIEM}|{_ZONE_RX})\s*[\[(]?\s*$")
_CLOCK_WORDS = {w.casefold() for w in _ZONES} | {"am", "pm", "a.m.", "p.m.", "a.m", "p.m", "noon"}
# words that head a schedule line, not a person (agenda items, timetable columns, run-of-show cues)
_SCHEDULE_WORDS = {
    "agenda", "topic", "topics", "session", "sessions", "break", "breaks", "lunch", "breakfast",
    "dinner", "coffee", "room", "rooms", "track", "tracks", "schedule", "timetable", "rota",
    "registration", "networking", "intermission", "recess", "workshop", "keynote", "panel",
    "itinerary", "programme", "program", "slot", "block", "venue",
}
_SCHEDULE_NUMBERED = re.compile(r"^(?:day|session|track|room|part|slot|block|week)\s*\d+\b", re.I)
# a line that is a time of day or a clock range, wherever it sits as the line's first thing
_CLOCK = r"\d{1,2}[:.]\d{2}"
_RX_SCHEDULE_LINE = re.compile(
    rf"^\W*(?:{_CLOCK}\s*(?:{_MERIDIEM}|(?:{_ZONE_RX}))(?![A-Za-z])"
    rf"|{_CLOCK}\s*{_MERIDIEM}?\s*(?:-|–|—|to|until)\s*{_CLOCK}(?![:\d]))")


def _is_clock_use(line: str, start: int, end: int) -> bool:
    """The time at line[start:end] is a time of day (AM / PM / noon / a zone right after it or
    right before it), not an offset into a recording."""
    if _AFTER_CLOCK.match(line[end:]):
        return True
    return bool(_BEFORE_CLOCK.search(line[:start]))


def _clock_label(label: str) -> bool:
    """A label that is nothing but clock words ("AM", "PM ET", "a.m.")."""
    words = [w.strip(".,:;()").casefold() for w in clean_text(label).split()]
    words = [w for w in words if w]
    return bool(words) and all(w in _CLOCK_WORDS or w in {"a.m", "p.m"} for w in words)


_BARE_MERIDIEM = {"AM", "PM", "A.M.", "P.M."}


def bare_meridiem(label: str) -> bool:
    """cg291: a label written exactly "AM", "PM", "A.M." or "P.M." (initials of a person, or the
    start of a schedule line): `times_of_day_speak` decides which, from what the turns say."""
    return clean_text(label).strip(":") in _BARE_MERIDIEM


# cg210: labels of documents laid out like a dialogue that are not people speaking: a FAQ or an
# interview article ("Q:" / "A:"), a contract's parties and clauses ("Party A:", "Clause 4:")
_DOC_LABELS = {"q", "a"}
_DOC_NUMBERED = re.compile(
    r"^(?:party|clause|section|article|exhibit|annex|appendix|item|step)\s+[\w.]{1,4}$", re.I)
# a screenplay's scene headings: its "MARA:" lines are a script, not a recording
_RX_SCENE = re.compile(r"^\s*(?:INT|EXT|INT\./EXT|I/E)\.\s|^\s*FADE (?:IN|OUT)\b")


def _schedule_label(label: str) -> bool:
    """A label that names a schedule column or item ("Agenda", "Break", "Day 1", "Session A"), or
    a FAQ's / contract's ("Q", "A", "Party A", "Clause 4")."""
    l = clean_text(label)
    first = l.split()[0].casefold().strip(":,.") if l.split() else ""
    if l.casefold().strip(":,. ") in _DOC_LABELS or _DOC_NUMBERED.match(l):
        return True
    return first in _SCHEDULE_WORDS or bool(_SCHEDULE_NUMBERED.match(l))


# "Q:" / "A:" is also how a FAQ and an edited interview article are set out (cg210), so those stay
# documents. They are a call when the lines are timed, the file says it is a call or a transcript, or
# the words are plainly spoken.
_RX_QA = re.compile(rf"^\s*([\[(]?{_TS_ANY}[\])]?\s*[-–—]?\s*)?([QA])\s*:\s+\S")
_QA_SAYS = re.compile(r"(?i)(?<![a-z])(?:transcript|recording|call)(?![a-z])")
_QA_SPOKEN = re.compile(r"(?i)\b(?:yeah|yep|um+|uh+|erm|mm+|you know|i mean|sort of|kind of|to be honest)\b"
                        r"|:\s*(?:so|well|okay|ok|right|look),")


def _questions_and_answers(lines: List[str], filename: str) -> bool:
    found = [(i, m) for i, m in ((i, _RX_QA.match(ln)) for i, ln in enumerate(lines)) if m]
    if len(found) < MIN_TURNS_PLAIN or {m.group(2) for _i, m in found} != {"Q", "A"}:
        return False
    if sum(1 for _i, m in found if m.group(1)) >= 0.6 * len(found):
        return True
    head = [os.path.basename(filename or "")] + lines[:found[0][0]]
    if any(_QA_SAYS.search(ln) for ln in head):
        return True
    return sum(1 for i, _m in found if _QA_SPOKEN.search(lines[i])) >= 0.25 * len(found)


def _schedule_line(line: str) -> bool:
    """A line that opens with a time of day (with AM / PM / a zone) or a clock range."""
    m = _RX_SCHEDULE_LINE.match(line or "")
    if not m:
        return False
    rest = line[m.end():]
    # "[09:30 - 10:45] Pat Lee: ..." could be mm:ss cue ranges; a speaker label after it says so
    if re.match(r"^\W*" + _NAME + r"\s*:\s", rest) and not _AFTER_CLOCK.match(rest) \
            and not re.search(_MERIDIEM, line[:m.end()]):
        return False
    return True


_NAME = (rf"[{CAPITALS}]" r"[\w.'’\-]*(?:[ \t]+[\w.'’\-&()@<>,/]+){0,5}")
# Hebrew, Arabic, Indic, Thai, Chinese, Japanese and Korean have no capitals, so any word could be a
# name: taken as one only beside a time and before what is said
_UNCASED = "\u05d0-\u08ff\u0900-\u0eff\u3040-\u30ff\u3400-\u9fff\uac00-\ud7af"
_NAME_T = (rf"(?:{_NAME}|[{_UNCASED}][\w{_UNCASED}.'’\-·]*(?:[ \t]+[\w{_UNCASED}.'’\-&()@<>,/·]+){{0,5}})")
_TS_PAT = _TS_ANY
_RX_A = re.compile(rf"^\s*[\[(]?({_TS_PAT})[\])]?\s*[-–—]?\s*({_NAME_T})\s*[:：]\s*(.*)$")
_RX_B = re.compile(rf"^\s*({_NAME_T}?)[ \t]*[\[(]\s*({_TS_PAT})\s*[\])][ \t]*:?[ \t]*(.*)$")
_RX_B2 = re.compile(rf"^\s*({_NAME})[ \t]{{2,}}({_TS_PAT})[ \t]*:?[ \t]*(.*)$")
_RX_B3 = re.compile(rf"^\s*({_NAME})[ \t]+({_TS_PAT})[ \t]*$")
_RX_C = re.compile(rf"^\s*({_TS_PAT})[ \t]+({_NAME})\s*$")
_RX_D = re.compile(rf"^\s*({_NAME})\s*:[ \t]+(\S.*)$")
_RX_EMAIL = re.compile(r"[\w.+-]+@[\w-]+(?:\.[\w-]+)+")
_RX_TAG = re.compile(r"<[^>]*>")
_RX_ARROW = re.compile(
    r"^\s*(\d{1,2}:\d{2}(?::\d{2})?[.,]?\d{0,3})\s*-->\s*(\d{1,2}:\d{2}(?::\d{2})?[.,]?\d{0,3})")
_RX_VOICE = re.compile(r"<v(?:\.[\w.\-]+)?\s+([^>]+)>", re.IGNORECASE)

_HEADER_KEYS = {
    "title": "title", "meeting": "title", "subject": "title", "call": "title",
    "date": "date", "start": "date", "started": "date", "recorded": "date", "time": "date",
    "when": "date", "duration": "duration", "length": "duration", "platform": "platform",
    "source": "platform", "participants": "participants", "attendees": "participants",
    "speakers": "participants",
}


# ── speaker labels ──────────────────────────────────────────────────────────────────────────

def split_label(raw: str) -> Participant:
    """"Priya Nair (Northwind Foods) <priya@x.example>" -> name, org, email."""
    s = clean_text(raw)
    email = None
    m = _RX_EMAIL.search(s)
    if m:
        email = m.group(0).lower()
        s = clean_text((s[:m.start()] + s[m.end():]).replace("<>", "").replace("()", ""))
    org = None
    m = re.match(r"^(.*?)\s*\(([^()]{2,60})\)\s*$", s)
    if m and m.group(1) and not re.search(r"\d", m.group(2)):
        s, org = clean_text(m.group(1)), clean_text(m.group(2))
    s = s.strip("-–—:;,. ").replace(": ", " - ")
    return Participant(name=s[:80] or UNKNOWN_SPEAKER, email=email, org=org)


def _plausible_label(label: str, qa: bool = False) -> bool:
    l = clean_text(label)
    if qa and l in ("Q", "A"):
        return True
    if not l or len(l) > 60 or len(l.split()) > 6:
        return False
    if l.casefold().rstrip(":") in _FIELD_LABELS:
        return False
    if (_clock_label(l) and not bare_meridiem(l)) or _schedule_label(l):   # "AM ET", "Agenda", "Day 1"
        return False                                   # cg291: a bare "AM" / "PM" is decided by `times_of_day_speak`
    if re.search(r"[.!?]\s", l) or l.endswith((".", "?", "!")) and len(l.split()) > 3:
        return False
    return True


# ── dates ───────────────────────────────────────────────────────────────────────────────────

def find_date(text: str) -> Optional[str]:
    """The first DAY-precision date in `text` (ISO "YYYY-MM-DD"), or None."""
    try:
        from ..docdates import parse as P
        for d in P.find(text or "", compact=True):
            if d.get("precision") == "day" and d.get("day") and not d.get("range"):
                return d["day"]
    except Exception:  # noqa: BLE001
        return None
    return None


def parse_duration(s: Any) -> Optional[float]:
    if isinstance(s, (int, float)) and not isinstance(s, bool):
        return float(s) if s > 0 else None
    t = str(s or "").strip()
    v = parse_ts(t)
    if v:
        return v
    m = re.match(r"^(?:(\d+)\s*h(?:ours?|rs?)?)?\s*(?:(\d+)\s*m(?:in(?:ute)?s?)?)?\s*(?:(\d+)\s*s(?:ec(?:ond)?s?)?)?$",
                 t, re.IGNORECASE)
    if m and any(m.groups()):
        h, mi, se = (int(x or 0) for x in m.groups())
        return float(h * 3600 + mi * 60 + se) or None
    return None


_GENERIC_NAMES = {"", "recording", "transcript", "zoom", "audio only", "audio_only", "captions",
                  "call", "meeting", "teams", "otter", "chat", "generic", "wrapped", "subtitles",
                  "meeting recording", "closed caption", "speaker n"}


def _title_from_name(filename: str) -> str:
    stem = os.path.splitext(os.path.basename(filename or ""))[0]
    stem = re.sub(r"\.(transcript|captions?|vtt|srt)$", "", stem, flags=re.IGNORECASE)
    stem = re.sub(r"GMT\d{8}-\d{6}_?", "", stem)
    stem = re.sub(r"\b\d{4}-\d{2}-\d{2}\b", "", stem)
    stem = re.sub(r"[_]+", " ", stem)
    stem = clean_text(stem).strip(" -–—")
    return "" if stem.casefold() in _GENERIC_NAMES else stem


def _platform_hint(filename: str, data_head: str, fmt: str) -> Optional[str]:
    n = (filename or "").lower()
    if "gmt" in n and re.search(r"gmt\d{8}", n):
        return "Zoom"
    if "zoom" in n or "zoom" in data_head[:400].lower():
        return "Zoom"
    if "teams" in n or "ms teams" in data_head[:800].lower():
        return "Teams"
    if "otter" in n or "otter.ai" in data_head[:400].lower():
        return "Otter"
    if "fireflies" in n or "fireflies" in data_head[:400].lower():
        return "Fireflies"
    if "granola" in n:
        return "Granola"
    if re.search(r"\bmeet\b", n):
        return "Meet"
    return None


# ── turn merging ────────────────────────────────────────────────────────────────────────────

def merge_cues(cues: List[Tuple[str, Optional[float], Optional[float], str]]) -> List[Segment]:
    """(speaker, start, end, text) cues -> speaker turns; consecutive cues of one speaker merge."""
    out: List[Segment] = []
    for sp, st, en, tx in cues:
        tx = clean_text(tx)
        if not tx:
            continue
        if out and out[-1].speaker == sp:
            cur = out[-1]
            cur.text = clean_text(cur.text + " " + tx)
            cur.parts.append((st, tx))
            if en is not None:
                cur.end_s = en
        else:
            out.append(Segment(sp, st, en, tx, [(st, tx)]))
    # an untimed end is the next turn's start
    for i, seg in enumerate(out):
        if seg.end_s is None and i + 1 < len(out):
            seg.end_s = out[i + 1].start_s
    return out


# ── WebVTT and SRT ──────────────────────────────────────────────────────────────────────────

def _cue_blocks(text: str) -> List[Tuple[float, Optional[float], List[str], Optional[str]]]:
    """(start, end, payload lines, cue id) per cue of a VTT / SRT body."""
    blocks = re.split(r"\n\s*\n", text.replace("\r\n", "\n").replace("\r", "\n").strip("\n"))
    out = []
    for b in blocks:
        lines = b.split("\n")
        idx = next((i for i, ln in enumerate(lines) if _RX_ARROW.match(ln)), None)
        if idx is None:
            continue
        m = _RX_ARROW.match(lines[idx])
        st, en = parse_ts(m.group(1)), parse_ts(m.group(2))
        if st is None:
            continue
        cid = lines[idx - 1].strip() if idx > 0 else None
        out.append((st, en, [ln for ln in lines[idx + 1:] if ln.strip()], cid))
    return out


def _cues_to_transcript(blocks, fmt: str, filename: str) -> Optional[Transcript]:
    raw: List[Tuple[Optional[str], float, Optional[float], str]] = []
    labelled: Dict[str, int] = {}
    prefix = re.compile(rf"^({_NAME})\s*:\s+(\S.*)$", re.S)
    for st, en, lines, _cid in blocks:
        body = "\n".join(lines)
        voices = list(_RX_VOICE.finditer(body))
        if voices:
            for i, v in enumerate(voices):
                end = voices[i + 1].start() if i + 1 < len(voices) else len(body)
                tx = _RX_TAG.sub("", body[v.end():end])
                raw.append((split_label(v.group(1)).name, st, en, tx))
            continue
        body = clean_text(_RX_TAG.sub("", body))
        body = re.sub(r"^\[([^\]]{1,40})\]\s*", lambda m: m.group(1) + ": ", body)   # "[Name] text"
        m = prefix.match(body)
        if m and _plausible_label(m.group(1)):
            lab = split_label(m.group(1)).name
            labelled[lab] = labelled.get(lab, 0) + 1
            raw.append((lab, st, en, m.group(2)))
        else:
            raw.append((None, st, en, body))
    # a "Label:" seen once is more likely a sentence than a speaker, unless nearly every cue is
    # labelled; accept labels used twice or more, or every label when they are nearly all there is
    ok = {k for k, v in labelled.items() if v >= 2}
    if sum(labelled.values()) >= 0.8 * max(1, len(raw)):
        ok = set(labelled)
    cues: List[Tuple[str, Optional[float], Optional[float], str]] = []
    last = UNKNOWN_SPEAKER
    for sp, st, en, tx in raw:
        if sp is not None and (sp in ok or sp not in labelled):
            last = sp
        elif sp is not None:           # an unaccepted one-off label is part of the sentence
            tx = f"{sp}: {tx}"
        cues.append((last, st, en, tx))
    segs = merge_cues(cues)
    if len(segs) < 1 or sum(len(s.parts) for s in segs) < MIN_TURNS_TIMED:
        return None
    return Transcript(segments=segs, format=fmt)


def parse_vtt(data: bytes, filename: str = "") -> Optional[Transcript]:
    text = _decode(data)
    if not text.lstrip("﻿").lstrip().upper().startswith("WEBVTT") and "-->" not in text[:2000]:
        return None
    head, notes = text, []
    for m in re.finditer(r"(?ms)^NOTE[ \t]*\n?(.*?)(?:\n\s*\n|\Z)", text):
        notes.append(clean_text(m.group(1)))
    body = re.sub(r"(?ms)^(?:NOTE|STYLE|REGION)\b.*?(?:\n\s*\n|\Z)", "", text)
    tr = _cues_to_transcript(_cue_blocks(body), "vtt", filename)
    if tr is None:
        return None
    _finish(tr, filename, head, "\n".join(notes))
    return tr


def parse_srt(data: bytes, filename: str = "") -> Optional[Transcript]:
    text = _decode(data)
    if not re.search(r"(?m)^\s*\d+\s*\n\s*\d{1,2}:\d{2}:\d{2}[,.]\d{1,3}\s*-->", text[:4000]):
        return None
    tr = _cues_to_transcript(_cue_blocks(text), "srt", filename)
    if tr is None:
        return None
    _finish(tr, filename, text, "")
    return tr


# ── header-style text (Otter, Fireflies, Granola, Teams, chat logs) ─────────────────────────

def _match_turn(line: str, accepted: Optional[set],
                qa: bool = False) -> Optional[Tuple[str, Optional[float], str]]:
    """(speaker label, start_s, text on the same line) when `line` opens a turn, else None."""
    if not line.strip() or len(line) > 4000:
        return None
    for rx, order in ((_RX_A, "ts-name"), (_RX_B, "name-ts"), (_RX_B2, "name-ts"),
                      (_RX_B3, "name-ts"), (_RX_C, "ts-name")):
        m = rx.match(line)
        if not m:
            continue
        if order == "ts-name":
            ts, name = m.group(1), m.group(2)
            rest = m.group(3) if m.lastindex and m.lastindex >= 3 else ""
        else:
            name, ts = m.group(1), m.group(2)
            rest = m.group(3) if m.lastindex and m.lastindex >= 3 else ""
        if rx is _RX_B and not (name or "").strip():
            continue
        if not _plausible_label(name, qa):
            continue
        t = parse_ts(ts)
        if t is None:
            continue
        if _is_clock_use(line, m.start(2 if order == "name-ts" else 1),
                         m.end(2 if order == "name-ts" else 1)):
            continue                                   # "09:30 AM ET ...": a time of day
        return name, t, clean_text(rest)
    m = _RX_D.match(line)
    if m and _plausible_label(m.group(1), qa):
        name = m.group(1)
        if accepted is None or split_label(name).name in accepted:
            return name, None, clean_text(m.group(2))
    return None


def _count_plain_labels(lines: List[str], qa: bool = False) -> Dict[str, int]:
    counts: Dict[str, int] = {}
    for ln in lines:
        m = _RX_D.match(ln)
        if m and _plausible_label(m.group(1), qa) and not _RX_A.match(ln):
            k = split_label(m.group(1)).name
            counts[k] = counts.get(k, 0) + 1
    return counts


MIN_SPOKEN_TURNS = 2          # turns of a person-like label with running text
MIN_SPOKEN_WORDS = 3


def _people_are_speaking(lines: List[str], turns: List[List[Any]], qa: bool = False) -> bool:
    """A text is a transcript only if people speak in it: at least two turns whose label is
    person-like and that carry running text, and not a schedule (most lines a time of day or a
    clock range, most "turns" a time plus a title)."""
    non_blank = [ln for ln in lines if ln.strip()]
    sched = sum(1 for ln in non_blank if _schedule_line(ln))
    if sched >= 3 and sched >= 0.3 * len(non_blank):
        return False
    if any(_RX_SCENE.match(ln) for ln in non_blank[:200]):
        return False                                   # a screenplay
    # cg210: bare 24-hour clock times ("09:30 Opening remarks: ...", "18:45 Band: first set") read
    # as minutes:seconds. A schedule's times fall on 5-minute marks and start hours into the "call";
    # a recording's offsets start near zero and land on any second.
    stamps = [t[1] for t in turns if t[1] is not None]
    if len(stamps) >= 3 and min(stamps) >= 300 and all(
            float(x).is_integer() and int(x) % 5 == 0 for x in stamps):
        return False
    spoken = [t for t in turns if _plausible_label(split_label(t[0]).name, qa)
              and len(" ".join(t[2]).split()) >= MIN_SPOKEN_WORDS]
    if len(spoken) < MIN_SPOKEN_TURNS or len({split_label(t[0]).name for t in spoken}) < 2:
        return False
    return len(spoken) >= 0.5 * len(turns)


def parse_text_lines(lines: List[str], filename: str = "", fmt: str = "txt") -> Optional[Transcript]:
    lines = [unicodedata.normalize("NFC", ln.rstrip()) for ln in lines]    # "Å" stored as A and a ring
    qa = _questions_and_answers(lines, filename)
    counts = _count_plain_labels(lines, qa)
    accepted = {k for k, v in counts.items() if v >= 2}
    header: List[str] = []
    turns: List[List[Any]] = []          # [label, start_s, [text lines]]
    for ln in lines:
        if not ln.strip():
            continue
        hit = _match_turn(ln, accepted, qa)
        if hit:
            name, t, rest = hit
            turns.append([name, t, [rest] if rest else []])
        elif turns:
            turns[-1][2].append(clean_text(ln))
        else:
            header.append(ln)
    timed = [t for t in turns if t[1] is not None]
    n_speakers = len({split_label(t[0]).name for t in turns})
    if n_speakers < 2:
        return None
    if not _people_are_speaking(lines, turns, qa):
        return None
    if timed:
        if len(timed) < MIN_TURNS_TIMED or len(timed) < 0.6 * len(turns):
            return None
    else:
        if len(turns) < MIN_TURNS_PLAIN:
            return None
        busy = {k for k, v in counts.items() if v >= 2}
        if len(busy) < 2:
            return None
        non_blank = [ln for ln in lines if ln.strip()]
        if len(turns) < 0.55 * len(non_blank):
            return None
    cues = [(split_label(t[0]).name, t[1], None, " ".join(t[2])) for t in turns]
    segs = merge_cues(cues)
    tr = Transcript(segments=segs, format=fmt)
    # participants carry the org / email the labels spelled
    seen: Dict[str, Participant] = {}
    for t in turns:
        p = split_label(t[0])
        cur = seen.get(p.name)
        if cur is None:
            seen[p.name] = p
        else:
            cur.org = cur.org or p.org
            cur.email = cur.email or p.email
    tr.participants = list(seen.values())
    _apply_header(tr, header)
    _finish(tr, filename, "\n".join(header), "")
    return tr


def _apply_header(tr: Transcript, header: List[str]) -> None:
    """Title / date / duration / participants out of the lines before the first turn."""
    first_free = True
    for raw in header[:40]:
        ln = clean_text(raw)
        if not ln:
            continue
        m = re.match(r"^([A-Za-z ]{3,20})\s*[:\-–]\s*(.+)$", ln)
        key = _HEADER_KEYS.get(m.group(1).strip().lower()) if m else None
        if key and m:
            val = m.group(2).strip()
            if key == "title" and not tr.title:
                tr.title = val[:140]
            elif key == "date":
                d = find_date(val)
                if d and not tr.started_at:
                    tr.started_at, tr.date_basis = d, "header"
            elif key == "duration":
                tr.duration_s = tr.duration_s or parse_duration(val)
            elif key == "platform":
                tr.platform = tr.platform or val[:40]
            elif key == "participants":
                known = {p.name for p in tr.participants}
                for piece in re.split(r"[;,]\s*(?![^()]*\))|\n", val):
                    p = split_label(piece)
                    if p.name and p.name not in known and len(p.name) > 1:
                        tr.participants.append(p)
                        known.add(p.name)
            continue
        dur = parse_duration(ln)
        if dur and tr.duration_s is None and len(ln) < 20:
            tr.duration_s = dur
            continue
        d = find_date(ln)
        if d and not tr.started_at and len(ln) < 80:
            tr.started_at, tr.date_basis = d, "header"
            continue
        if first_free and len(ln) <= 140:
            tr.title = tr.title or ln
            first_free = False


def parse_txt(data: bytes, filename: str = "") -> Optional[Transcript]:
    return parse_text_lines(_decode(data).replace("\r\n", "\n").replace("\r", "\n").split("\n"),
                            filename, "txt")


# ── Word ────────────────────────────────────────────────────────────────────────────────────

def parse_docx(data: bytes, filename: str = "") -> Optional[Transcript]:
    # s5: callers reach this directly ("It is a call: import it anyway", the background re-check),
    # not only through `from_bytes`, so the zip limits are checked here too, before any part is read
    try:
        from ..extract.archive import check_zip_limits
        check_zip_limits(data, "Word file")
    except ValueError:                         # NotReadable: too big to open; not a transcript
        return None
    # cheap pre-check on the raw XML: a transcript has many clock times in its first screens
    try:
        with zipfile.ZipFile(io.BytesIO(data)) as z:
            with z.open("word/document.xml") as fh:
                xml = fh.read(200_000).decode("utf-8", "replace")
    except Exception:  # noqa: BLE001
        return None
    if len(re.findall(r"(?<!\d)\d{1,2}:\d{2}(?::\d{2})?(?!\d)", re.sub(r"<[^>]+>", " ", xml))) < 4:
        return None
    try:
        import docx
        d = docx.Document(io.BytesIO(data))
    except Exception:  # noqa: BLE001
        return None
    lines: List[str] = []
    for p in d.paragraphs:
        for part in (p.text or "").split("\n"):
            if part.strip():
                lines.append(part.strip())
    for tbl in d.tables:                       # a two-column "speaker | text" layout
        for row in tbl.rows:
            cells = [c.text.strip() for c in row.cells]
            if len(cells) >= 2 and cells[0] and cells[-1]:
                lines.append(f"{cells[0]}: {cells[-1]}")
    tr = parse_text_lines(lines, filename, "docx")
    if tr is not None:
        tr.format = "docx"
    return tr


# ── JSON ────────────────────────────────────────────────────────────────────────────────────

_SPK = ("speaker", "speaker_name", "speakerName", "name", "participant", "user", "author", "who",
        "role")
_TXT = ("text", "content", "sentence", "utterance", "message", "transcript", "body", "words_text")
_START = ("start_s", "start", "start_time", "startTime", "start_seconds", "offset", "timestamp",
          "time", "from", "begin")
_END = ("end_s", "end", "end_time", "endTime", "end_seconds", "to")


def _pick(d: Dict, keys) -> Any:
    for k in keys:
        if k in d and d[k] not in (None, ""):
            return d[k]
    return None


def _speaker_of(v: Any) -> Optional[str]:
    if isinstance(v, dict):
        v = _pick(v, ("name", "display_name", "displayName", "speaker_name", "id"))
    return clean_text(v) if isinstance(v, (str, int)) and str(v).strip() else None


def _find_items(obj: Any, depth: int = 0) -> Optional[List[Dict]]:
    if depth > 3:
        return None
    if isinstance(obj, list):
        dicts = [x for x in obj if isinstance(x, dict)]
        if len(dicts) >= 3 and len(dicts) >= 0.8 * len(obj):
            ok = sum(1 for x in dicts if _pick(x, _TXT) is not None and
                     _speaker_of(_pick(x, _SPK)) is not None)
            if ok >= 0.7 * len(dicts):
                return dicts
        for x in obj[:5]:
            got = _find_items(x, depth + 1)
            if got:
                return got
        return None
    if isinstance(obj, dict):
        for k in ("segments", "utterances", "sentences", "transcript", "entries", "results",
                  "monologues", "items", "turns", "messages", "paragraphs"):
            if k in obj:
                got = _find_items(obj[k], depth + 1)
                if got:
                    return got
        for v in obj.values():
            if isinstance(v, (list, dict)):
                got = _find_items(v, depth + 1)
                if got:
                    return got
    return None


def parse_json(data: bytes, filename: str = "") -> Optional[Transcript]:
    try:
        obj = json.loads(_decode(data))
    except ValueError:
        return None
    items = _find_items(obj)
    if not items:
        return None
    cues = []
    for it in items:
        sp = _speaker_of(_pick(it, _SPK)) or UNKNOWN_SPEAKER
        raw = _pick(it, _TXT)
        if isinstance(raw, list):
            raw = " ".join(str(x.get("text", x)) if isinstance(x, dict) else str(x) for x in raw)
        st = parse_ts(_pick(it, _START))
        en = parse_ts(_pick(it, _END))
        # millisecond timestamps (start 83000, end 91500) are told apart from seconds by size
        cues.append([split_label(sp).name, st, en, str(raw or "")])
    starts = [c[1] for c in cues if c[1] is not None]
    if starts and max(starts) > 24 * 3600 and not any(isinstance(it.get("start"), str) for it in items):
        for c in cues:
            c[1] = c[1] / 1000.0 if c[1] is not None else None
            c[2] = c[2] / 1000.0 if c[2] is not None else None
    segs = merge_cues([tuple(c) for c in cues])
    if len(segs) < 2 or len({s.speaker for s in segs}) < 2 and len(segs) < 3:
        return None
    tr = Transcript(segments=segs, format="json")
    top = obj if isinstance(obj, dict) else {}
    tr.title = clean_text(_pick(top, ("title", "meeting_title", "meetingTitle", "topic", "subject", "name")) or "")[:140]
    when = _pick(top, ("started_at", "startedAt", "start_time", "startTime", "date", "created_at",
                       "createdAt", "dateString", "meeting_date", "recorded_at"))
    if when:
        w = str(when)
        if re.match(r"^\d{4}-\d{2}-\d{2}[T ]\d{2}:\d{2}", w):
            from .importer import local_stamp            # cg292: a stamp with a time: the day where the person is
            w = local_stamp(w[:40])
        d = find_date(w) if not re.match(r"^\d{4}-\d{2}-\d{2}", w) else w[:10]
        if d:
            tr.started_at, tr.date_basis = d, "header"
    tr.duration_s = parse_duration(_pick(top, ("duration", "duration_s", "duration_seconds", "length")))
    tr.platform = (clean_text(_pick(top, ("platform", "source", "provider")) or "") or None)
    plist = _pick(top, ("participants", "attendees", "speakers"))
    if isinstance(plist, list):
        for p in plist:
            if isinstance(p, str):
                tr.participants.append(split_label(p))
            elif isinstance(p, dict):
                nm = clean_text(_pick(p, ("name", "displayName", "display_name", "speaker_name")) or "")
                if nm:
                    tr.participants.append(Participant(
                        nm[:80], (_pick(p, ("email", "mail")) or None),
                        clean_text(_pick(p, ("org", "organization", "company")) or "") or None))
    _finish(tr, filename, "", "")
    return tr


# ── common ──────────────────────────────────────────────────────────────────────────────────

def _decode(data: bytes) -> str:
    for enc in ("utf-8-sig", "utf-16"):
        try:
            if enc == "utf-16" and not data[:2] in (b"\xff\xfe", b"\xfe\xff"):
                continue
            return data.decode(enc)
        except UnicodeDecodeError:
            continue
    return data.decode("utf-8", "replace")


def _finish(tr: Transcript, filename: str, head: str, notes: str) -> None:
    """Fill what the format did not say: participants, title, date (header > file name > title),
    duration, platform. A file's own timestamps are never used."""
    if not tr.participants:
        seen: Dict[str, Participant] = {}
        for s in tr.segments:
            if s.speaker != UNKNOWN_SPEAKER and s.speaker not in seen:
                seen[s.speaker] = Participant(s.speaker)
        tr.participants = list(seen.values())
    else:
        have = {p.name for p in tr.participants}
        for s in tr.segments:
            if s.speaker != UNKNOWN_SPEAKER and s.speaker not in have:
                tr.participants.append(Participant(s.speaker))
                have.add(s.speaker)
    if not tr.title:
        tr.title = _title_from_name(filename)
    if not tr.started_at:
        d = find_date(notes)
        if d:
            tr.started_at, tr.date_basis = d, "header"
    if not tr.started_at:
        d = find_date(os.path.basename(filename or ""))
        if d:
            tr.started_at, tr.date_basis = d, "file name"
    if not tr.started_at and tr.title:
        d = find_date(tr.title)
        if d:
            tr.started_at, tr.date_basis = d, "title"
    if tr.duration_s is None:
        ends = [s.end_s for s in tr.segments if s.end_s is not None]
        starts = [s.start_s for s in tr.segments if s.start_s is not None]
        last = max(ends or starts or [0.0])
        tr.duration_s = float(last) if last else None
    tr.platform = tr.platform or _platform_hint(filename, head, tr.format)


# ── detection ───────────────────────────────────────────────────────────────────────────────

_SNIFF_EXTS = {".vtt", ".srt", ".txt", ".log", ".json", ".docx", ".md", ".text"}

# cg323: the version of the reader's refusal rules (what `detect_ex` takes for a call and what it
# refuses: cg210, cg281, cg285, cg291, cg292). BUMP IT whenever one of those rules changes: every
# project's stored calls that came from a file are then looked at once more (calls/recheck.py).
READER_VERSION = 4
# cg327: the hash of this file's code (comments and docstrings left out) at each READER_VERSION, checked by
# tests/test_cg327_recheck_review.py: a change to the reader fails that test until the version is bumped.
READER_RULES_PINS = {1: "20c23e5dee93dc2fc38131da1e9191eddb148eb0246269c26c03380cc3c162d0",
                     2: "2a8c9ae220f0b5643c5066e7a7e4ebd34615f68cd6e009373df5409cd1043407",
                     3: "7e82c0451525c48ee1b09656042224e451c7cbe679bbef220f0a3d8239796ea2",
                     4: "ba02cd8fadcdc4a7fd7705ca57204367dde9907d50371b8d09d65d4b2bee30e3"}


def sniff_extensions():
    return set(_SNIFF_EXTS)


_RX_TIME_LABEL = re.compile(rf"^\W*{_CLOCK}\s*(?:{_MERIDIEM}|(?:{_ZONE_RX}))?(?:\s+(?:{_ZONE_RX}))?\W*$")


def _name_cased(label: str) -> bool:
    """Every word is written like a name: one capital, then small letters only ("Am", "Est")."""
    words = clean_text(label).split()
    return bool(words) and all(len(w) > 1 and w[0].isupper() and w[1:].isalpha() and w[1:].islower()
                               for w in words)


def _sentences(text: str) -> int:
    return len([x for x in re.split(r"(?<=[.!?])\s+", clean_text(text)) if x.strip()])


def times_of_day_speak(segments) -> bool:
    """cg281: True when the "speakers" of these segments are times of day ("AM ET", "PM", "9:30 AM"),
    or most of the turns are lines of a schedule (a time of day, or a clock range, opens them). Every
    reader ends here, so a format that never checked its labels (JSON, WebVTT voices, segments an AI
    app sends) cannot make a call of an agenda.

    cg291: a label written exactly "AM", "PM" or "A.M." is, on its own, not enough: when no turn is a
    schedule line and the turns under that label are ordinary speech (several sentences a turn on
    average) they are a person's initials."""
    segs = list(segments or [])
    bare: Dict[str, List[str]] = {}
    for s in segs:
        label = clean_text(getattr(s, "speaker", "") or "")
        # cg285: a label written like a name ("Am", "Est", "Art", "Cat") is a person: times of day and
        # zones are written "AM", "am", "a.m.", "EST"; only the digits of a clock make one regardless
        if label and bare_meridiem(label) and not _RX_TIME_LABEL.match(label):
            bare.setdefault(label, []).append(getattr(s, "text", "") or "")
        elif label and ((_clock_label(label) and not _name_cased(label)) or _RX_TIME_LABEL.match(label)):
            return True
    lines = [clean_text(getattr(s, "text", "") or "") for s in segs]
    sched = sum(1 for ln in lines if ln and _schedule_line(ln))
    if bare:
        if sched:
            return True
        # cg292: initials need someone else on the call; "AM" / "PM" alone (or both halves of a day) is
        # a schedule's headings, however long its lines
        others = {clean_text(getattr(s, "speaker", "") or "") for s in segs} - set(bare) - {""}
        halves = {clean_text(b).strip(":").replace(".", "")[:1] for b in bare}
        if not others or halves == {"A", "P"}:
            return True
        for texts in bare.values():
            if sum(_sentences(t) for t in texts) < 2 * len(texts):
                return True
    # cg285: MOST turns (more than half): a stand-up where people read out the day's times is still a call
    return sched >= 3 and sched > 0.5 * max(1, len([ln for ln in lines if ln]))


def detect(data: bytes, filename: str = "", ext: Optional[str] = None,
           force: bool = False) -> Optional[Transcript]:
    """The transcript `data` is, or None when it is not clearly a call. Content decides; the
    extension only orders the attempts. `force` (cg291: the person said "it is a call") skips the
    one check that reads times of day as an agenda."""
    return detect_ex(data, filename, ext, force)[0]


def detect_ex(data: bytes, filename: str = "", ext: Optional[str] = None,
              force: bool = False) -> Tuple[Optional[Transcript], bool]:
    """(the transcript or None, refused): `refused` is True when the file read as turns but its
    speakers are times of day or it is a schedule (cg291: the page offers "It is a call")."""
    tr = _detect(data, filename, ext)
    if tr is not None and not force and times_of_day_speak(tr.segments):
        return None, True                              # cg281: an agenda read as a call
    return tr, False


def _detect(data: bytes, filename: str = "", ext: Optional[str] = None) -> Optional[Transcript]:
    ext = (ext or os.path.splitext(filename or "")[1]).lower()
    if ext not in _SNIFF_EXTS or not data:
        return None
    try:
        if data[:2] == b"PK":
            return parse_docx(data, filename) if ext in (".docx", "") or ext == ".txt" else None
        head = data[:4096].decode("utf-8", "ignore").lstrip("﻿").lstrip()
        if ext == ".json" and head[:1] == "{":
            from . import audio_transcript as _at
            if _at.sniff(data):                       # a recording CanonGraph transcribed itself
                return _at.parse(data, filename)
        if head.upper().startswith("WEBVTT") or ext == ".vtt":
            return parse_vtt(data, filename)
        if ext == ".srt" or re.match(r"^\d+\s*\n\d{2}:\d{2}:\d{2},\d{3}\s*-->", head):
            return parse_srt(data, filename)
        if head[:1] in "{[" and ext in (".json", ".txt", ".log"):
            got = parse_json(data, filename)
            if got is not None or ext == ".json":
                return got
        if ext in (".docx",):
            return None
        if len(data) > 40_000_000:
            return None
        return parse_txt(data, filename)
    except Exception:  # noqa: BLE001 - sniffing never breaks an import: it is just not a call
        return None
