"""A Transcript as a DOCUMENT: the text that is stored, searched and cited, and the way back.

    Call transcript: Harbor Foods management call
    Date: 2026-09-14
    Platform: Zoom
    Duration: 47:12
    Participants: Dana Kline (Harbor Foods); Priya Rao (Meridian Capital)

    [00:41] Dana Kline: Gross churn ran at 8.2 percent last year ...
    [01:05] Priya Rao: ...

The text IS the record. Each turn is one line `[mm:ss] Speaker: words` (`[turn 12]` for a
transcript that carries no times), a long turn is several lines each at its own minute, and
`parse_rendered` reads the lines back — so a call needs no side table: what the person sees, what
search returns and what `get_call` serves are the same characters. The "Date:" line is what the
document-date resolver reads, so a call is "as of" the day it happened (and undated, honestly,
when nothing in the file said when).

Sections give the chunker its walls: one per ~900 characters of turns, headed `12:34 · Speaker`,
which is exactly the locator a search result shows ("12:34 · Dana Kline").
"""
from __future__ import annotations

import json
import re
from typing import Any, Dict, List, Optional, Tuple

from .model import Participant, Segment, Transcript, UNKNOWN_SPEAKER, fmt_ts, parse_ts

GROUP_CHARS = 480          # turns grouped into one section (= one chunk, one citation), about this many characters
LINE_SPAN_S = 30.0         # cues further apart than this never share a line (calls2b)
LINE_CHARS = 600           # a longer turn is split into lines at sentence ends
META_BYTES = 3600          # extraction_meta is bounded at 4096 bytes

_SENT = re.compile(r"(?<=[.!?])\s+")
_RX_LINE = re.compile(r"^\[(?P<ts>\d{1,2}:\d{2}(?::\d{2})?|turn \d+)\]\s+(?P<sp>.+?):\s(?P<tx>.*)$")
CALL_LOCATOR = re.compile(r"^(?:\d{1,2}:\d{2}(?::\d{2})?|turn \d+) · ")


def _lines_of(seg: Segment, n_turn: int, long_ts: bool) -> List[Tuple[Optional[float], str, str]]:
    """(start_s, stamp, text) lines of one turn: its cues packed to at most LINE_CHARS."""
    pieces: List[Tuple[Optional[float], str]] = []
    for st, tx in seg.cues():
        if len(tx) <= LINE_CHARS:
            pieces.append((st, tx))
            continue
        cur = ""
        for sent in _SENT.split(tx):
            while len(sent) > LINE_CHARS:             # a run-on with no sentence end
                cut = sent.rfind(" ", 0, LINE_CHARS) or LINE_CHARS
                pieces.append((st, (cur + " " + sent[:cut]).strip()))
                cur, sent = "", sent[cut:].strip()
            if cur and len(cur) + len(sent) + 1 > LINE_CHARS:
                pieces.append((st, cur))
                cur = sent
            else:
                cur = (cur + " " + sent).strip()
        if cur:
            pieces.append((st, cur))
    out: List[Tuple[Optional[float], str, str]] = []
    cur_st, cur_tx = None, ""
    for st, tx in pieces:
        # short cues share a line, but never across more than LINE_SPAN_S: a turn that resumes a
        # minute later (two diarized pieces of one voice, a name given to two labels) keeps its own
        # minute, so a citation opens the moment it was said
        near = st is None or cur_st is None or st - cur_st < LINE_SPAN_S
        if cur_tx and near and len(cur_tx) + len(tx) + 1 <= LINE_CHARS:
            cur_tx += " " + tx
            continue
        if cur_tx:
            out.append((cur_st, "", cur_tx))
        cur_st, cur_tx = st, tx
    if cur_tx:
        out.append((cur_st, "", cur_tx))
    res = []
    for i, (st, _x, tx) in enumerate(out):
        stamp = fmt_ts(st, long_ts) if st is not None else (f"turn {n_turn}" if i == 0 else f"turn {n_turn}")
        res.append((st, stamp, tx))
    return res


def _participant_line(p: Participant) -> str:
    return p.name + (f" ({p.org})" if p.org else "")


def header_lines(tr: Transcript) -> List[str]:
    lines = [f"Call transcript: {tr.title}" if tr.title else "Call transcript"]
    if tr.started_at:
        lines.append(f"Date: {tr.started_at}")
    if tr.platform:
        lines.append(f"Platform: {tr.platform}")
    if tr.duration_s:
        lines.append(f"Duration: {fmt_ts(tr.duration_s)}")
    if tr.participants:
        lines.append("Participants: " + "; ".join(_participant_line(p) for p in tr.participants[:30]))
    return lines


def to_text(tr: Transcript):
    """(text, sections as (start, end, heading), turn count)."""
    long_ts = (tr.duration_s or 0) >= 3600 or any((s.start_s or 0) >= 3600 for s in tr.segments)
    head = "\n".join(header_lines(tr))
    parts: List[str] = [head, ""]
    pos = len(head) + 2
    sections: List[Tuple[int, int, str]] = [(0, len(head), "Call details")]
    group_start: Optional[int] = None
    group_head = ""
    group_len = 0
    last_end = pos

    def close():
        nonlocal group_start
        if group_start is not None:
            sections.append((group_start, last_end, group_head))
            group_start = None

    for i, seg in enumerate(tr.segments, start=1):
        for st, stamp, tx in _lines_of(seg, i, long_ts):
            speaker = seg.speaker.replace(": ", " - ")
            line = f"[{stamp}] {speaker}: {tx}"
            if group_start is not None and group_len + len(line) > GROUP_CHARS:
                close()
                group_len = 0
            if group_start is None:
                group_start, group_head, group_len = pos, f"{stamp} · {speaker}", 0
            parts.append(line)
            last_end = pos + len(line)
            pos += len(line) + 1
            group_len += len(line) + 1
    close()
    if tr.notes:
        # The person's own notes, typed during the call: one section per ~GROUP_CHARS, headed
        # "12:34 · Notes" (the locator a search passage shows). Lines read "Note (12:34): text" —
        # NOT the "[12:34] Speaker: text" shape, so they never become a speaker's turn.
        parts.append("")
        pos += 1
        head2 = f"Notes taken during the call ({len(tr.notes)})"
        parts.append(head2)
        pos += len(head2) + 1
        group_start, group_len = None, 0
        for st, tx in tr.notes:
            stamp = fmt_ts(st, long_ts) if st is not None else "--:--"
            line = f"Note ({stamp}): " + " ".join(str(tx).split())
            if group_start is not None and group_len + len(line) > GROUP_CHARS:
                close()
                group_len = 0
            if group_start is None:
                group_start, group_head, group_len = pos, f"{stamp} · Notes", 0
            parts.append(line)
            last_end = pos + len(line)
            pos += len(line) + 1
            group_len += len(line) + 1
        close()
    return "\n".join(parts), sections, len(tr.segments)


EXTRA_BYTES = 1200


def _bounded_extra(extra: Dict[str, Any]) -> Dict[str, Any]:
    """cg378: what a transcript adds to the call record, bounded. Only the long parts give way (the
    speaker list first, then the partial label, then the recording block shrinks to its marker). The
    `origin` and the recorded-here marker (`recording.session`) are top-level facts about the call and are
    NEVER dropped, however large the rest is."""
    ex = dict(extra)
    audio = ex.get("audio")
    if isinstance(audio, dict):
        ex["audio"] = dict(audio)
    rec = ex.get("recording")

    def size() -> int:
        return len(json.dumps(ex))

    while size() >= EXTRA_BYTES and isinstance(ex.get("audio"), dict) and ex["audio"].get("speakers"):
        ex["audio"]["speakers"] = ex["audio"]["speakers"][:-1]
    if size() >= EXTRA_BYTES:
        ex.pop("partial", None)
    if size() >= EXTRA_BYTES and isinstance(rec, dict):
        ex["recording"] = {"session": rec.get("session")}
    if size() >= EXTRA_BYTES:
        keep = {k: ex[k] for k in ("voices", "origin", "recording") if k in ex}
        if isinstance(ex.get("audio"), dict):
            keep["audio"] = {"renames": ex["audio"].get("renames", 0)}
        ex = keep
    return ex


def meta_of(tr: Transcript, n_turns: int) -> Dict[str, Any]:
    """The compact record stored on the document (extraction_meta.call). Bounded."""
    call: Dict[str, Any] = {"v": 1, "title": (tr.title or "")[:140], "format": tr.format,
                            "turns": n_turns, "speakers": len(tr.speakers())}
    if tr.started_at:
        call["started_at"] = tr.started_at
        call["date_basis"] = tr.date_basis
    if tr.duration_s:
        call["duration_s"] = int(tr.duration_s)
    if tr.platform:
        call["platform"] = tr.platform
    plist = [p.to_dict() for p in tr.participants[:30]]
    while plist and len(json.dumps({"call": {**call, "participants": plist}})) > META_BYTES:
        plist.pop()
    call["participants"] = plist
    call["timed"] = any(s.start_s is not None for s in tr.segments)
    if tr.extra:
        call.update(_bounded_extra(tr.extra))
        if isinstance(call.get("voices"), int):         # the people who SPOKE (calls/speakers.py)
            call["speakers"] = call.pop("voices")
    return {"call": call}


def to_extracted(tr: Transcript):
    from ..extract.base import ExtractedDoc, Section
    text, sections, n = to_text(tr)
    secs = [Section(start=a, end=b, heading=h, level=1) for a, b, h in sections]
    return ExtractedDoc(text=text, meta=meta_of(tr, n), sections=secs,
                        parser=f"call-transcript/{tr.format}", parser_version="1")


# ── the way back ────────────────────────────────────────────────────────────────────────────

_RX_NOTE = re.compile(r"^Note \((?P<ts>\d{1,2}:\d{2}(?::\d{2})?|--:--)\): (?P<tx>.*)$")


def parse_notes(text: str) -> List[Dict[str, Any]]:
    """The notes of a recorded call, read back from its text: [{ts, at_s, text}]."""
    out: List[Dict[str, Any]] = []
    for raw in (text or "").split("\n"):
        m = _RX_NOTE.match(raw)
        if m:
            ts = m.group("ts")
            out.append({"ts": ts, "at_s": parse_ts(ts) if ts != "--:--" else None,
                        "text": m.group("tx")})
    return out


def parse_rendered(text: str) -> List[Dict[str, Any]]:
    """The turns of a stored call: [{n, ts, start_s, speaker, text, char_start, char_end}]; each
    line of the text is one entry, consecutive lines of one speaker are NOT merged (each keeps
    its own minute). `char_start`/`char_end` are offsets into `text`."""
    out: List[Dict[str, Any]] = []
    pos = 0
    for raw in (text or "").split("\n"):
        m = _RX_LINE.match(raw)
        if m:
            ts = m.group("ts")
            out.append({"n": len(out) + 1, "ts": ts, "start_s": parse_ts(ts)
                        if not ts.startswith("turn") else None,
                        "speaker": m.group("sp"), "text": m.group("tx"),
                        "char_start": pos, "char_end": pos + len(raw)})
        pos += len(raw) + 1
    return out


def header_of(text: str) -> Dict[str, str]:
    head = (text or "").split("\n\n", 1)[0]
    out: Dict[str, str] = {}
    for ln in head.split("\n"):
        k, _, v = ln.partition(":")
        if v:
            out[k.strip().lower()] = v.strip()
    return out
