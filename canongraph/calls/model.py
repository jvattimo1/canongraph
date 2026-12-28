"""The one normalised shape every call transcript is read into, whatever file it came from.

    Transcript {title, started_at, duration_s, platform, participants[{name, email?, org?}],
                segments[{speaker, start_s, end_s, text}]}

`segments` are SPEAKER TURNS: consecutive cues of one speaker are merged (start of the first, end
of the last). A turn remembers the cues it was made of (`parts`: `(start_s, text)`), because a long
monologue must still be cited at the minute it was said, not at the minute the turn began.
`start_s` is None for a transcript that carries no times at all (a plain "Name: text" chat log);
the turns are then cited by their number.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional, Tuple

UNKNOWN_SPEAKER = "Unknown speaker"
# every capital letter, for a character class: a name may start with Å, Ø, É or Ł as well as A-Z
CAPITALS = "".join(c for c in map(chr, range(0x41, 0x2000)) if c.isupper())


@dataclass
class Participant:
    name: str
    email: Optional[str] = None
    org: Optional[str] = None

    def to_dict(self) -> Dict[str, Any]:
        out: Dict[str, Any] = {"name": self.name}
        if self.email:
            out["email"] = self.email
        if self.org:
            out["org"] = self.org
        return out


@dataclass
class Segment:
    speaker: str
    start_s: Optional[float]
    end_s: Optional[float]
    text: str
    parts: List[Tuple[Optional[float], str]] = field(default_factory=list)

    def cues(self) -> List[Tuple[Optional[float], str]]:
        return self.parts or [(self.start_s, self.text)]


@dataclass
class Transcript:
    title: str = ""
    started_at: Optional[str] = None          # "2026-09-14" or a full ISO timestamp
    date_basis: Optional[str] = None          # where the date came from: header | file name | title | text
    duration_s: Optional[float] = None
    platform: Optional[str] = None
    participants: List[Participant] = field(default_factory=list)
    segments: List[Segment] = field(default_factory=list)
    format: str = ""                          # vtt | srt | docx | txt | json | audio
    extra: Dict[str, Any] = field(default_factory=dict)   # merged into extraction_meta.call
    # calls2b: notes the person typed during a recorded call, (call time in seconds, text). Rendered
    # after the turns (render.to_text) so they are searched and cited like the rest of the call.
    notes: List[Tuple[Optional[float], str]] = field(default_factory=list)

    def speakers(self) -> List[str]:
        seen: List[str] = []
        for s in self.segments:
            if s.speaker not in seen:
                seen.append(s.speaker)
        return seen


_TS = re.compile(r"^\s*(?:(\d+):)?(\d{1,2}):(\d{2})(?:[.,](\d{1,3}))?\s*$")
_TS_ANY = r"\d{1,2}:\d{2}(?::\d{2})?(?:[.,]\d{1,3})?"


def parse_ts(s: Any) -> Optional[float]:
    """"1:02:03.5" / "02:03" / "00:00:01,000" -> seconds; a number is taken as seconds."""
    if isinstance(s, bool):
        return None
    if isinstance(s, (int, float)):
        return float(s) if s >= 0 else None
    m = _TS.match(str(s or ""))
    if not m:
        return None
    h, mi, se, ms = m.groups()
    if h is None and mi is not None and se is not None:
        total = int(mi) * 60 + int(se)
    else:
        total = int(h or 0) * 3600 + int(mi) * 60 + int(se)
    if ms:
        total += int(ms.ljust(3, "0")) / 1000.0
    return float(total)


def fmt_ts(sec: Optional[float], long: bool = False) -> str:
    """Seconds -> "12:34", or "1:02:03" once an hour has passed (or when `long`)."""
    if sec is None:
        return ""
    t = int(sec)
    h, rem = divmod(t, 3600)
    m, s = divmod(rem, 60)
    return f"{h}:{m:02d}:{s:02d}" if (h or long) else f"{m:02d}:{s:02d}"


def fmt_duration(sec: Optional[float]) -> str:
    return fmt_ts(sec) if sec is not None else ""


def clean_text(t: str) -> str:
    return " ".join(str(t or "").split())
