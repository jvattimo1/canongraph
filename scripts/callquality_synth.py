"""Fictional many-voice call builder for the call-quality work (test audio only, macOS `say`).

A harder cousin of fastcalls_synth: ten people (the person on the microphone + nine others on the
system track), some sparse speakers, two pairs of SIMILAR voices (one `say` voice pitch-shifted),
one speaker who is heard on two devices (the second one phone-filtered), crosstalk, spoken
introductions ("Hi everyone, this is Dana Kline from Harbor Foods.") and spoken cues
("Chris, do you have the churn figure?" answered by the next voice). Two invitees never speak.

Everything is invented. `build_session()` writes the session folder as the desktop shell does and
returns the truth: the timeline (label, start, end), who is who, the voices, the invitees.
"""
from __future__ import annotations

import datetime
import json
import random
import subprocess
import wave
from pathlib import Path
from typing import Dict, List, Tuple

import numpy as np

SR = 16000

# label -> (full name, org, say voice, pitch factor (resample), weight, phone-filtered second device)
PEOPLE: Dict[str, dict] = {
    "A": dict(name="Priya Rao", org="Meridian Capital", voice="Samantha", pitch=1.0, w=16),     # the mic
    "B": dict(name="Dana Kline", org="Harbor Foods", voice="Daniel", pitch=1.0, w=20),
    "C": dict(name="Marcus Webb", org="Harbor Foods", voice="Fred", pitch=1.0, w=12),
    "D": dict(name="Sarah Chen", org="Northwind Logistics", voice="Karen", pitch=1.0, w=14),
    "E": dict(name="Chris Ortega", org="Cobalt Freight", voice="Moira", pitch=1.0, w=10),
    "F": dict(name="Tomas Berg", org="Alder Packaging", voice="Rishi", pitch=1.0, w=4),
    "G": dict(name="Lena Park", org="Harbor Foods", voice="Tessa", pitch=1.0, w=10, phone=True),
    "H": dict(name="Omar Haddad", org="Northwind Logistics", voice="Ralph", pitch=1.0, w=3),
    "I": dict(name="Ingrid Voss", org="Cobalt Freight", voice="Daniel", pitch=1.16, w=7),       # ~ Dana
    "J": dict(name="Felix Mora", org="Alder Packaging", voice="Karen", pitch=0.86, w=3),        # ~ Sarah
}
INVITED_SILENT = ["Grace Liu", "Noah Patel"]
ME = "A"
EPOCH0 = int(datetime.datetime(2026, 9, 14, 14, 3, 5, tzinfo=datetime.timezone.utc).timestamp())

SENTENCES = [
    "Thanks for joining the call. Let's start with the numbers for the third quarter.",
    "Gross churn ran at eight point two percent last year, and net revenue retention was one hundred and six percent.",
    "What is driving the churn, and when do you expect the new pricing plan to land?",
    "Most of the churn came from small distributors in the Midwest region.",
    "The new pricing plan launches in March, and I will send you the cohort analysis by Friday.",
    "Please confirm the annual recurring revenue figure, our model shows forty two million dollars at year end.",
    "That is right, annual recurring revenue closed at forty two million dollars, up eighteen percent.",
    "We will review the technology stack with your engineering lead next week.",
    "The warehouse in Columbus handles about sixty percent of all frozen shipments.",
    "Can you walk me through the customer concentration, specifically the top five accounts?",
    "The top five accounts represent thirty one percent of revenue, and none is above nine percent.",
    "We signed a three year agreement with the regional grocery chain in September.",
    "Margins improved because we renegotiated freight contracts and consolidated two carriers.",
    "What does the capital expenditure plan look like for the next eighteen months?",
    "We plan to spend four million dollars on refrigeration upgrades and one million on software.",
    "I would like to see the audited financial statements before we schedule the management presentation.",
    "The audit was completed in February, and I will share the final report this afternoon.",
    "There is a pending dispute with a supplier, but legal counsel expects it to settle quickly.",
    "How many employees are there today, and what is the attrition rate on the logistics team?",
    "We have four hundred and twenty employees, and attrition on the logistics team is eleven percent.",
    "The board approved the budget on Tuesday, and the hiring plan adds thirty people.",
    "I think the main risk is the dependence on two large carriers for cold chain delivery.",
    "We are already onboarding a third carrier, which should be live by the spring.",
    "Could you clarify how you recognize revenue on the prepaid service contracts?",
    "Revenue is recognized monthly over the contract term, and deferred revenue sits on the balance sheet.",
    "The integration of the acquired bakery distributor is on track and ahead of the synergy target.",
    "We expect cost savings of about two point five million dollars in the first full year.",
    "Next steps are a site visit in Columbus and a call with the finance team on Monday.",
    "Does the forecast assume any price increases beyond the planned March change?",
    "No, the forecast assumes flat pricing after March and modest volume growth of four percent.",
    "Thank you all for the time today, this was very helpful.",
    "Agreed, we will speak again on Monday to close out the open questions.",
]


def first(label: str) -> str:
    return PEOPLE[label]["name"].split()[0]


def _say(voice: str, text: str, tmp: Path) -> np.ndarray:
    aiff = tmp.with_suffix(".aiff")
    subprocess.run(["say", "-v", voice, "-o", str(aiff), text], check=True)
    subprocess.run(["afconvert", "-f", "WAVE", "-d", "LEI16@16000", "-c", "1", str(aiff), str(tmp)], check=True)
    with wave.open(str(tmp), "rb") as w:
        x = np.frombuffer(w.readframes(w.getnframes()), dtype="<i2").astype(np.float32)
    aiff.unlink()
    return x


def _pitch(x: np.ndarray, f: float) -> np.ndarray:
    if abs(f - 1.0) < 1e-6:
        return x
    idx = np.arange(0, len(x) - 1, f)
    return np.interp(idx, np.arange(len(x)), x).astype(np.float32)


def _phone(x: np.ndarray, rng: np.random.Generator) -> np.ndarray:
    """A second device: telephone band (about 300-3400 Hz), a little noise, lower level."""
    n = len(x)
    spec = np.fft.rfft(x)
    f = np.fft.rfftfreq(n, 1.0 / SR)
    spec[(f < 300) | (f > 3400)] = 0
    y = np.fft.irfft(spec, n).astype(np.float32) * 0.8
    return y + rng.normal(0, 60, n).astype(np.float32)


def _render(cache: Path, who: str, key: str, text: str) -> np.ndarray:
    f = cache / f"{who}-{key}.npy"
    if not f.exists():
        p = PEOPLE[who]
        np.save(f, _pitch(_say(p["voice"], text, cache / "tmp.wav"), p["pitch"]))
    return np.load(f)


def write_wav(path: Path, pcm: np.ndarray) -> None:
    with wave.open(str(path), "wb") as w:
        w.setnchannels(1); w.setsampwidth(2); w.setframerate(SR)
        w.writeframes(np.clip(pcm, -32768, 32767).astype("<i2").tobytes())


def build_session(root: Path, sid: str, minutes: float, cache: Path, seed: int = 11,
                  chunk_secs: int = 15, state: str = "stopped", with_calendar: bool = True,
                  late_start_s: float = 0.0) -> dict:
    """Write <root>/<sid>/{session.json,mic/,system/} and return the truth."""
    cache.mkdir(parents=True, exist_ok=True)
    rng, nrng = random.Random(seed), np.random.default_rng(seed)
    total = int(minutes * 60 * SR)
    tracks = {"mic": np.zeros(total + 30 * SR, dtype=np.float32), "system": np.zeros(total + 30 * SR, dtype=np.float32)}
    timeline: List[Tuple[str, float, float, str]] = []     # (label, start, end, text)
    others = [k for k in PEOPLE if k != ME]

    def put(who: str, text: str, key: str, t: int, device: str = "main") -> int:
        x = _render(cache, who, key, text)
        if device == "phone":
            x = _phone(x, nrng)
        x = x * rng.uniform(0.75, 1.0)
        tr = tracks["mic" if who == ME else "system"]
        if t + len(x) >= len(tr) - SR:
            return -1
        tr[t:t + len(x)] += x
        timeline.append((who, t / SR, (t + len(x)) / SR, text))
        return t + len(x)

    t = int(late_start_s * SR) if late_start_s else int(1.0 * SR)
    # introductions: everybody who will speak says who they are (a minute or two in)
    if not late_start_s:
        order = list(PEOPLE)
        rng.shuffle(order)
        for who in order:
            p = PEOPLE[who]
            t = put(who, f"Hi everyone, this is {p['name']} from {p['org']}.", "intro", t)
            t += int(rng.uniform(0.5, 1.2) * SR)
    weights = [PEOPLE[k]["w"] for k in PEOPLE]
    prev = None
    next_cue_at = t + int(60 * SR)
    pending_reply = None
    while t < total:
        if pending_reply:
            who, pending_reply = pending_reply, None
        else:
            who = rng.choices(list(PEOPLE), weights=weights)[0]
            if who == prev:
                who = rng.choices(list(PEOPLE), weights=weights)[0]
        # a spoken cue now and then: someone addresses somebody, who answers next
        if t >= next_cue_at and who != prev:
            target = rng.choice([k for k in PEOPLE if k != who])
            q = f"{first(target)}, do you have the churn figure for the last quarter?"
            e = put(who, q, f"cue-{target}", t)
            if e < 0:
                break
            t = e + int(rng.uniform(0.3, 0.8) * SR)
            pending_reply = target
            prev = who
            next_cue_at = t + int(rng.uniform(70, 150) * SR)
            continue
        i = rng.randrange(len(SENTENCES))
        device = "phone" if (PEOPLE[who].get("phone") and t > total * 0.55 and rng.random() < 0.6) else "main"
        key = f"s{i:02d}" + ("" if device == "main" else "")
        e = put(who, SENTENCES[i], key, t, device)
        if e < 0:
            break
        prev = who
        t = e
        if rng.random() < 0.14:                    # crosstalk: the next one starts before this one ends
            t -= int(rng.uniform(0.4, 1.2) * SR)
        else:
            t += int(rng.uniform(0.3, 1.4) * SR)
        if rng.random() < 0.15:
            t += int(rng.uniform(1.0, 3.0) * SR)
    end = int(max(b for _w, _a, b, _t in timeline) * SR) + SR
    d = root / sid
    for name, tr in tracks.items():
        (d / name).mkdir(parents=True, exist_ok=True)
        per = chunk_secs * SR
        tr = tr[:end]
        for k in range(0, len(tr), per):
            write_wav(d / name / f"{k // per + 1:06d}.wav", tr[k:k + per])
    invited = [PEOPLE[k]["name"] for k in others] + INVITED_SILENT
    man = {"id": sid, "title": "Harbor Foods management call", "state": state, "chunk_secs": chunk_secs,
           "user_name": PEOPLE[ME]["name"], "memory": None, "duration_s": end / SR,
           "local_date": "2026-09-14", "started_at": "2026-09-14T14:03:05Z", "attendees": [],
           "layout": "management"}
    if with_calendar:
        man["calendar"] = {"title": "Harbor Foods management call", "starts_at": EPOCH0 - int(late_start_s),
                           "ends_at": EPOCH0 + 3600, "invited": invited}
    (d / "session.json").write_text(json.dumps(man), encoding="utf-8")
    return {"timeline": timeline, "duration_s": end / SR, "people": {k: v["name"] for k, v in PEOPLE.items()},
            "invited": invited, "me": ME, "others": others}
