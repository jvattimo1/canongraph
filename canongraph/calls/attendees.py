"""Who was on the call, found without typing: the calendar's invitees, what was said, remembered voices.

    invited(m)          names expected on the call: the calendar event that overlapped the start of
                        the recording (read on the Mac by the app, offline) plus anyone typed under
                        "Who is on it". INVITED IS NOT PROOF OF ATTENDANCE: they are candidates for
                        a voice and a ceiling on how many voices to expect, never speakers.
    expected_cap(m)     the most voices the OTHER side should have: invitees (without the person
                        recording) plus a little slack for people who joined uninvited.
    annotate(...)       the suggestions per voice (cues.py: what was said; voices.py: remembered
                        voices), the confident ones applied as names the person can change.

A name a person set is never touched; an applied name is marked in the history (`by`: "auto:cue" /
"auto:voice") and clearing it is an ordinary rename.
"""
from __future__ import annotations

import re
import time
from typing import Any, Dict, List, Optional, Tuple

from . import cues, voices as V

APPLY_AT = 0.85                 # confidence at which a suggestion becomes the voice's name
GENERIC = re.compile(r"^(?:speaker \d+|others?|unknown speaker)$", re.IGNORECASE)


def _clean(names) -> List[str]:
    out: List[str] = []
    for a in names or []:
        if isinstance(a, str) and a.strip():
            n = " ".join(a.split())[:120]
            if n.casefold() not in {x.casefold() for x in out}:
                out.append(n)
    return out


def calendar_of(m: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    c = m.get("calendar")
    return c if isinstance(c, dict) else None


def invited(m: Dict[str, Any]) -> List[str]:
    """Calendar invitees and typed attendees, without the person recording."""
    me = " ".join(str(m.get("user_name") or "").split()).casefold()
    names = _clean((calendar_of(m) or {}).get("invited")) + _clean(m.get("attendees"))
    seen, out = set(), []
    for n in names:
        k = n.casefold()
        if k == me or k in seen:
            continue
        seen.add(k)
        out.append(n)
    return out


def expected_cap(m: Dict[str, Any]) -> Optional[int]:
    """Voices to expect on the system track, at most: the invitees plus slack. None when nobody is
    known (the count is then found from the sound alone)."""
    n = len(invited(m))
    if n < 1:
        return None
    slack = 0 if n <= 2 else (1 if n <= 7 else 2)
    return n + slack


def _merge(a: List[Dict[str, Any]], b: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    by: Dict[str, Dict[str, Any]] = {}
    for r in a + b:
        k = r["name"].casefold()
        if k in by:
            miss = (1 - by[k]["conf"]) * (1 - r["conf"])
            by[k] = {**by[k], "conf": round(min(0.97, 1 - miss), 2),
                     "why": by[k]["why"] + " and " + r["why"]}
        else:
            by[k] = dict(r)
    return sorted(by.values(), key=lambda r: -r["conf"])[:3]


def annotate(S, m: Dict[str, Any], segments: List[Any], names: Dict[str, str],
             prints: Dict[str, Dict[str, Any]], use_voices: bool = True,
             skip_labels=None, keep_in_memory: bool = True
             ) -> Tuple[Dict[str, str], Dict[str, List[Dict[str, Any]]], List[Dict[str, Any]]]:
    """(names with the confident suggestions applied, the remaining suggestions per label, history
    rows for what was applied). `segments`: the call's turns (labels "Speaker N" + the microphone's).
    `use_voices=False` (cg154, a call in no project yet): no project's remembered voices are read."""
    me = " ".join(str(m.get("user_name") or "").split()) or "Me"
    labels = sorted({s.speaker for s in segments if GENERIC.match(s.speaker or "")} - set(skip_labels or ()))
    pool = invited(m)
    by_cue = cues.suggest(segments, labels, pool, me, named=names)
    try:
        by_voice = V.suggest(S, {k: v for k, v in prints.items() if k in labels and k not in names}) \
            if use_voices else {}
    except Exception:  # noqa: BLE001 - voice memory is a bonus
        by_voice = {}
    # a one-to-one call: the one voice is the one invitee (a guess the person can fix)
    solo: Dict[str, List[Dict[str, Any]]] = {}
    if len(labels) == 1 and len(pool) == 1 and labels[0] not in names:
        solo[labels[0]] = [{"name": pool[0], "conf": 0.8, "why": "the only person invited"}]
    out: Dict[str, List[Dict[str, Any]]] = {}
    for lab in labels:
        if lab in names:
            continue
        rows = _merge(_merge(by_cue.get(lab, []), by_voice.get(lab, [])), solo.get(lab, []))
        if rows:
            out[lab] = rows
    applied: Dict[str, str] = dict(names)
    hist: List[Dict[str, Any]] = []
    used = {n.casefold() for n in applied.values()}
    for lab, rows in sorted(out.items(), key=lambda kv: -kv[1][0]["conf"]):
        top = rows[0]
        runner = rows[1]["conf"] if len(rows) > 1 else 0.0
        if top["conf"] >= APPLY_AT and top["conf"] - runner >= 0.15 and top["name"].casefold() not in used:
            applied[lab] = top["name"]
            used.add(top["name"].casefold())
            src = "voice" if "earlier call" in top["why"] else "cue"
            hist.append({"at": int(time.time()), "label": lab, "from": None, "to": top["name"],
                         "by": f"auto:{src}", "conf": top["conf"], "why": top["why"]})
    if not keep_in_memory:      # separation stopped part-way: nothing from this call is stored as a voice
        for h in hist:
            h["memory"] = False
    return applied, out, hist


def remember(S, doc_id: str, applied: Dict[str, str], names_before: Dict[str, str],
             prints: Dict[str, Dict[str, Any]], hist: List[Dict[str, Any]]) -> int:
    """Store the fingerprint of every voice named with confidence (by a cue; a voice recognised from
    memory is already stored)."""
    n = 0
    for h in hist:
        lab = h["label"]
        if h.get("memory") is False:
            continue
        why = str(h.get("why") or "")
        if ("addressed" in why or "thanked" in why) and "introduced" not in why and "only person invited" not in why:
            continue          # named only from being addressed or thanked: a guess, never kept as that name's voice
        if h["by"] == "auto:cue" and lab in prints and V.add(S, applied[lab], prints[lab].get("emb") or [],
                                                              doc_id, lab, "cue"):
            n += 1
    return n
