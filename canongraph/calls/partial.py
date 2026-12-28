"""A call recorded from the middle: say so.

Two independent signs, either is enough:

  * the CALENDAR says the meeting began earlier (the event's start is at least two minutes before the
    recording started): "partial — recording started ~12 min into the meeting";
  * SPEECH AT THE VERY START that is mid-sentence (the first word is lower case, or a joining word
    such as "and" / "so" / "because"): "partial — the recording starts mid-conversation".

The label goes into the summary and the call's metadata (`call.partial`), so nobody reads a missing
beginning as "nothing was agreed before".
"""
from __future__ import annotations

import re
from datetime import datetime, timezone
from typing import Any, Dict, Optional

LATE_MIN_S = 120.0
START_S = 1.0
_JOIN = re.compile(r"^(?:and|but|so|because|which|that|or|then|also|well|yeah and|right and|to|of|with|"
                   r"for|in|on|at|by|as|if|when|where|while|whereas|since|although|though|than)\b", re.IGNORECASE)


def _epoch(iso: Any) -> Optional[float]:
    s = str(iso or "").strip()
    if not s:
        return None
    try:
        d = datetime.fromisoformat(s.replace("Z", "+00:00"))
    except ValueError:
        return None
    if d.tzinfo is None:
        d = d.replace(tzinfo=timezone.utc)
    return d.timestamp()


def mid_sentence(text: str) -> bool:
    t = (text or "").strip()
    if not t:
        return False
    return t[0].islower() or bool(_JOIN.match(t))


def detect(m: Dict[str, Any], first_speech: Optional[Dict[str, Any]]) -> Optional[Dict[str, Any]]:
    """`m`: the session record; `first_speech`: {start_s, text} of the earliest words on either track.
    -> {label, late_start_min, evidence} or None."""
    evidence = []
    late_min: Optional[int] = None
    cal = m.get("calendar") if isinstance(m.get("calendar"), dict) else None
    started = _epoch(m.get("started_at"))
    cs = cal.get("starts_at") if cal else None
    if isinstance(cs, (int, float)) and started is not None:
        late = started - float(cs)
        if late >= LATE_MIN_S:
            late_min = int(round(late / 60.0))
            evidence.append("calendar")
    speech = False
    if first_speech and (first_speech.get("start_s") or 0.0) <= START_S and mid_sentence(first_speech.get("text") or ""):
        speech = True
        evidence.append("speech at the start")
    if not evidence:
        return None
    if late_min is not None:
        label = f"partial — recording started ~{late_min} min into the meeting"
    else:
        label = "partial — the recording starts mid-conversation (the beginning is missing)"
    return {"label": label, "late_start_min": late_min, "evidence": evidence, "speech_at_start": speech}
