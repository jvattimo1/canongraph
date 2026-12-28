"""Who is who, from what was said: self-introductions and being addressed by name.

    "Hi everyone, this is Sarah Chen from Northwind."      -> this voice is Sarah Chen
    "Chris, do you have the churn figure?" ... (next voice) -> that voice is Chris (an invitee)
    "Thanks, Lena."  (right after a voice)                  -> that voice is Lena

Pure text rules, no model, nothing written. The result is SUGGESTIONS with a confidence, per voice
label; whether a suggestion becomes a name is decided elsewhere (calls/attendees.py), and a name a
person already gave a voice is never touched.

A name is trusted most when it is one of the people INVITED (the calendar, or "Who is on it"): a
spoken first name ("Chris") then resolves to the one invitee with that first name. A name nobody
invited is only taken from a self-introduction ("this is ..."), at a lower confidence; "Chris,
do you have ..." with nobody called Chris invited proves nothing, since a capitalised word before a
comma is mostly "However," / "Yes,".
"""
from __future__ import annotations

import difflib
import re
from typing import Any, Dict, Iterable, List, Optional, Tuple

_N = r"[A-Z][a-z'’\-]{1,20}"
_FULL = rf"{_N}(?:\s+{_N}){{0,2}}"

_INTRO = re.compile(
    rf"(?i:\b(?:this is|this's|it'?s|it is|my name is|my name's|i am|i'm|name is|name's|"
    rf"speaking is|joining is|here is|here's))\s+(?P<n>{_FULL})(?P<tail>\s+(?:from|with|at|here|speaking|"
    rf"joining|on the|of)\b|\s*[.,!]|\s*$)")
# "Chris, do you ..." / "Chris - can you" at the start of a sentence
_ADDR_START = re.compile(rf"(?:^|(?<=[.?!]\s))(?P<n>{_N})(?:\s+{_N})?\s*[,:\-]\s+(?=\w)")
# "... what do you think, Chris?" at the end of a sentence
_ADDR_END = re.compile(rf",\s*(?P<n>{_N}(?:\s+{_N})?)\s*[?.!]?\s*$")
_OVER_TO = re.compile(rf"(?i:\b(?:over to you|go ahead|your turn|let'?s hear from|handing (?:it )?(?:over )?to|"
                      rf"passing (?:it )?(?:over )?to|turn it over to|back to))[,\s]+(?P<n>{_N}(?:\s+{_N})?)")
_THANKS = re.compile(rf"(?i:\b(?:thanks|thank you|great|perfect|got it|understood|okay|ok|right|appreciate it|"
                     rf"good point|that'?s helpful))[,\s]+(?P<n>{_N}(?:\s+{_N})?)\s*[.!,]?\s*$")
_SENT = re.compile(r"(?<=[.!?])\s+")

STOP = {w.lower() for w in (
    "Happy Sorry Not Glad Just Going Here There Sure Fine Good Great Really Very Also The This That "
    "Yes No Okay Right Well So And But However Thanks Thank Please Hello Hi Hey Everyone Everybody "
    "Monday Tuesday Wednesday Thursday Friday Saturday Sunday January February March April May June "
    "July August September October November December Ready Back Done Looking Trying Calling Sitting "
    "Afraid Curious Excited Pleased Thrilled Delighted Wondering Thinking Hoping Worried Comfortable "
    "Gross Net Annual Revenue Agreed Absolutely Exactly Correct True Interesting Understood Perfect "
    "Next Last First Second Third Okay Fine Finance Harbor Meridian Northwind Cobalt Alder").split()}


def _norm(s: str) -> str:
    return re.sub(r"[^a-z]", "", s.casefold())


def resolve(spoken: str, pool: Iterable[str]) -> Tuple[Optional[str], float, bool]:
    """(canonical name, match quality, from_pool) for a spoken name against the people known."""
    pool = [p for p in pool if p]
    toks = spoken.split()
    sn = _norm(spoken)
    if not sn:
        return None, 0.0, False
    for p in pool:
        if _norm(p) == sn:
            return p, 1.0, True
    if len(toks) == 1:
        hits = [p for p in pool if p.split() and difflib.SequenceMatcher(None, _norm(p.split()[0]), sn).ratio() >= 0.84]
        exact = [p for p in hits if _norm(p.split()[0]) == sn]
        hits = exact or hits
        if len(hits) == 1:
            return hits[0], 0.9, True
        if len(hits) > 1:
            return None, 0.0, True            # two people share that first name: not a safe guess
        return spoken, 0.5, False
    best, ratio = None, 0.0
    for p in pool:
        r = difflib.SequenceMatcher(None, _norm(p), sn).ratio()
        if r > ratio:
            best, ratio = p, r
    if best and ratio >= 0.82:
        return best, 0.95, True
    return spoken, 0.6, False


def _name_ok(spoken: str) -> bool:
    toks = spoken.split()
    return bool(toks) and not any(t.casefold().strip("'’-") in STOP for t in toks)


def suggest(segments: List[Any], labels: Iterable[str], pool: Iterable[str],
            me: str = "", named: Optional[Dict[str, str]] = None) -> Dict[str, List[Dict[str, Any]]]:
    """{label: [{name, conf, why, ts}]} best first. `segments`: objects with .speaker .start_s
    .text in time order; `labels`: the voices that may be named (not the microphone's person);
    `pool`: the invited names; `me`: the person on the microphone (never suggested for a voice);
    `named`: labels that already carry a name (left out)."""
    labels = set(labels)
    named = named or {}
    pool = [p for p in pool if p and _norm(p) != _norm(me)]
    me_first = _norm(me.split()[0]) if me.split() else ""
    ev: Dict[str, Dict[str, List[Tuple[float, str, Optional[float]]]]] = {}

    def add(label: str, name: Optional[str], p: float, why: str, ts: Optional[float]) -> None:
        if not name or label not in labels or label in named:
            return
        if me_first and _norm(name.split()[0]) == me_first:
            return
        ev.setdefault(label, {}).setdefault(name, []).append((p, why, ts))

    segs = [s for s in segments if (s.text or "").strip()]
    heard: List[str] = []                         # names that introduced themselves (extend the pool)
    for s in segs:
        if s.speaker not in labels:
            continue
        words = s.text.split()
        head = " ".join(words[:40])
        for sent in _SENT.split(head):
            m = _INTRO.search(sent)
            if not m or not _name_ok(m.group("n")):
                continue
            spoken = m.group("n").strip()
            tail = (m.group("tail") or "").strip()
            name, q, from_pool = resolve(spoken, pool)
            if name is None:
                continue
            anchored = bool(re.match(r"(?i)(from|with|at|here|speaking|joining|of|on the)\b", tail)) or tail[:1] in ".,!" or not tail
            if from_pool:
                p = 0.9 if anchored else 0.7
            elif len(spoken.split()) >= 2:
                p = 0.78 if tail and re.match(r"(?i)(from|with|at|of)\b", tail) else 0.6
            else:
                p = 0.55 if tail and re.match(r"(?i)(from|with|at|here|speaking|joining)\b", tail) else 0.35
            add(s.speaker, name, p, "introduced themself", s.start_s)
            heard.append(name)
            break
    full_pool = list(pool) + [h for h in heard if h not in pool]
    for i, s in enumerate(segs):
        nxt = segs[i + 1] if i + 1 < len(segs) else None
        prev = segs[i - 1] if i > 0 else None
        for sent in _SENT.split(s.text.strip()):
            names: List[Tuple[str, str]] = []
            for rx, kind in ((_ADDR_START, "addr"), (_ADDR_END, "addr"), (_OVER_TO, "addr"), (_THANKS, "thanks")):
                for m in rx.finditer(sent):
                    spoken = m.group("n").strip()
                    if not _name_ok(spoken):
                        continue
                    name, q, from_pool = resolve(spoken, full_pool)
                    if name is not None and from_pool:
                        names.append((name, kind))
            for name, kind in names:
                if kind == "addr" and nxt is not None and nxt.speaker != s.speaker \
                        and (nxt.start_s or 0) - (s.end_s or s.start_s or 0) <= 20:
                    add(nxt.speaker, name, 0.62, "was addressed by name", nxt.start_s)
                elif kind == "thanks" and prev is not None and prev.speaker != s.speaker \
                        and (s.start_s or 0) - (prev.end_s or prev.start_s or 0) <= 12:
                    add(prev.speaker, name, 0.5, "was thanked by name", prev.start_s)
    out: Dict[str, List[Dict[str, Any]]] = {}
    for label, by in ev.items():
        rows = []
        for name, hits in by.items():
            miss = 1.0
            for p, _w, _t in hits:
                miss *= (1.0 - p)
            conf = min(0.97, 1.0 - miss)
            why = sorted({w for _p, w, _t in hits})
            ts = min((t for _p, _w, t in hits if t is not None), default=None)
            rows.append({"name": name, "conf": round(conf, 2), "why": " and ".join(why), "ts": ts})
        rows.sort(key=lambda r: -r["conf"])
        out[label] = rows[:3]
    # one name, one voice: the voice that is surest keeps it as its first suggestion
    best: Dict[str, Tuple[str, float]] = {}
    for label, rows in out.items():
        for r in rows:
            if r["name"] not in best or r["conf"] > best[r["name"]][1]:
                best[r["name"]] = (label, r["conf"])
    for label, rows in out.items():
        out[label] = [r for r in rows if best[r["name"]][0] == label or r["conf"] >= best[r["name"]][1] - 0.05]
    return {k: v for k, v in out.items() if v}
