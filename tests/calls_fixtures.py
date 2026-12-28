"""FICTIONAL call transcripts in every supported format, generated from one list of turns.

Nothing here is real: Harbor Foods, Meridian Capital, the people and the figures are invented.
"""
from __future__ import annotations

import io
import json
from typing import List, Tuple

TURNS: List[Tuple[str, int, str]] = [
    ("Priya Rao", 5, "Thanks for making time, Dana. I would like to start with retention before we get to the cost plan."),
    ("Dana Kline", 21, "Of course. Gross customer churn ran at 8.2 percent last year, and it is trending down this quarter."),
    ("Dana Kline", 38, "Net revenue retention is 104 percent, which is driven by the price increase we took in March."),
    ("Priya Rao", 61, "The information memorandum says churn was 5.1 percent. Can you reconcile that?"),
    ("Dana Kline", 77, "The memorandum measures logo churn for enterprise accounts only. Across all accounts the figure is 8.2 percent."),
    ("Marcus Webb", 112, "From the technology side, we run 140 FTEs in engineering and the annual cloud bill is 3.4 million dollars."),
    ("Priya Rao", 140, "Understood. What is the plan for the data centre exit?"),
    ("Marcus Webb", 155, "We agreed to complete the migration by the end of March. The decision was to keep the legacy billing system for one more year."),
    ("Dana Kline", 190, "I will send the customer cohort file by Friday so your team can check the churn numbers themselves."),
    ("Priya Rao", 220, "Great. Action: Priya to circulate the revised model to the deal team next week."),
    ("Marcus Webb", 251, "One more point on list prices: they rose 6 percent, but discounting offset about half of that."),
    ("Priya Rao", 280, "Thank you both. Let us follow up on the cohort file on Monday."),
]
TITLE = "Harbor Foods management call"
DATE = "2026-09-14"
PARTICIPANTS = [("Dana Kline", "Harbor Foods", "dana.kline@harborfoods.example"),
                ("Marcus Webb", "Harbor Foods", "marcus.webb@harborfoods.example"),
                ("Priya Rao", "Meridian Capital", "priya.rao@meridian.example")]

CIM = ("Harbor Foods - Confidential Information Memorandum, August 2026\n\n"
       "Harbor Foods sells packaged ingredients to restaurants and retailers.\n\n"
       "Customer churn was 5.1 percent in FY2025 (enterprise logo churn).\n\n"
       "Engineering headcount is 120 FTEs and the annual cloud bill is 3.4 million dollars.\n")


def _vtt_ts(s: int, comma: bool = False) -> str:
    h, r = divmod(s, 3600)
    m, sec = divmod(r, 60)
    return f"{h:02d}:{m:02d}:{sec:02d}{',' if comma else '.'}000"


def _hms(s: int) -> str:
    h, r = divmod(s, 3600)
    m, sec = divmod(r, 60)
    return f"{h}:{m:02d}:{sec:02d}" if h else f"{m}:{sec:02d}"


def _end(i: int) -> int:
    return TURNS[i + 1][1] - 1 if i + 1 < len(TURNS) else TURNS[i][1] + 20


def zoom_vtt() -> bytes:
    out = ["WEBVTT", ""]
    for i, (sp, t, tx) in enumerate(TURNS, start=1):
        half = len(tx) // 2
        cut = tx.rfind(" ", 0, half) or half
        for j, piece in enumerate((tx[:cut], tx[cut + 1:])):      # two cues per turn
            a = t + j * 3
            out += [str(i * 2 + j - 1), f"{_vtt_ts(a)} --> {_vtt_ts(a + 3)}", f"{sp}: {piece}", ""]
    return "\n".join(out).encode()


def teams_vtt() -> bytes:
    out = ["WEBVTT", "", "NOTE Recorded " + DATE, ""]
    for i, (sp, t, tx) in enumerate(TURNS, start=1):
        out += [f"{i}/aaaa-bbbb-{i}", f"{_vtt_ts(t)} --> {_vtt_ts(_end(i - 1))}",
                f"<v {sp}>{tx}</v>", ""]
    return "\n".join(out).encode()


def srt() -> bytes:
    out = []
    for i, (sp, t, tx) in enumerate(TURNS, start=1):
        out += [str(i), f"{_vtt_ts(t, True)} --> {_vtt_ts(_end(i - 1), True)}", f"{sp}: {tx}", ""]
    return "\n".join(out).encode()


def srt_no_speakers() -> bytes:
    out = []
    for i, (_sp, t, tx) in enumerate(TURNS, start=1):
        out += [str(i), f"{_vtt_ts(t, True)} --> {_vtt_ts(_end(i - 1), True)}", tx, ""]
    return "\n".join(out).encode()


def otter_txt() -> bytes:
    out = [TITLE, "Sep 14, 2026 at 2:00 PM", ""]
    for sp, t, tx in TURNS:
        out += [f"{sp}  {_hms(t)}", tx, ""]
    return "\n".join(out).encode()


def fireflies_txt() -> bytes:
    out = [f"Meeting: {TITLE}", f"Date: {DATE}", ""]
    for sp, t, tx in TURNS:
        out += [f"{sp} ({_vtt_ts(t)[:8]})", tx, ""]
    return "\n".join(out).encode()


def bracket_txt() -> bytes:
    out = []
    for sp, t, tx in TURNS:
        out.append(f"[{_hms(t)}] {sp}: {tx}")
    return "\n".join(out).encode()


def speaker_n_txt() -> bytes:
    names = {"Priya Rao": "Speaker 1", "Dana Kline": "Speaker 2", "Marcus Webb": "Speaker 3"}
    out = []
    for sp, t, tx in TURNS:
        out += [f"{names[sp]} ({_vtt_ts(t)[:8]})", tx, ""]
    return "\n".join(out).encode()


def chat_txt() -> bytes:
    return "\n".join(f"{sp}: {tx}" for sp, _t, tx in TURNS).encode()


def generic_json() -> bytes:
    return json.dumps([{"speaker": sp, "start": t, "end": _end(i), "text": tx}
                       for i, (sp, t, tx) in enumerate(TURNS)]).encode()


def wrapped_json() -> bytes:
    return json.dumps({"title": TITLE, "date": DATE, "duration": 300, "platform": "Fireflies",
                       "participants": [{"name": n, "email": e, "organization": o}
                                        for n, o, e in PARTICIPANTS],
                       "sentences": [{"speaker_name": sp, "start_time": t, "text": tx}
                                     for sp, t, tx in TURNS]}).encode()


def teams_docx() -> bytes:
    import docx
    d = docx.Document()
    d.add_paragraph(TITLE)
    d.add_paragraph("September 14, 2026, 2:00PM")
    d.add_paragraph("5m 20s")
    for sp, t, tx in TURNS:
        d.add_paragraph(f"{sp}   {_hms(t)}")
        d.add_paragraph(tx)
    buf = io.BytesIO()
    d.save(buf)
    return buf.getvalue()


ALL = {
    "zoom.vtt": zoom_vtt, "teams.vtt": teams_vtt, "call.srt": srt, "otter.txt": otter_txt,
    "fireflies.txt": fireflies_txt, "bracket.txt": bracket_txt, "speaker_n.txt": speaker_n_txt,
    "chat.txt": chat_txt, "generic.json": generic_json, "wrapped.json": wrapped_json,
    "teams.docx": teams_docx,
}
