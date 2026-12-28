"""Fictional long-call session builder for the fast-calls benchmark (test audio only).

Builds a recording session folder exactly as the desktop shell writes it (mic/ + system/ 15 s
16 kHz WAV chunks + session.json) from macOS `say` utterances: the person is one voice on the mic
track, two other people share the system track. Everything spoken is invented (Harbor Foods /
Meridian Capital). Returns the reference transcript so a word error rate can be computed.
"""
from __future__ import annotations

import json
import os
import random
import subprocess
import wave
from pathlib import Path
from typing import Dict, List, Tuple

import numpy as np

SR = 16000
ME_VOICE = "Samantha"
OTHER_VOICES = {"B": "Daniel", "C": "Karen"}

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
    "Let's agree that Meridian will send the draft term sheet by the end of next week.",
    "I think the main risk is the dependence on two large carriers for cold chain delivery.",
    "We are already onboarding a third carrier, which should be live by the spring.",
    "Could you clarify how you recognize revenue on the prepaid service contracts?",
    "Revenue is recognized monthly over the contract term, and deferred revenue sits on the balance sheet.",
    "The integration of the acquired bakery distributor is on track and ahead of the synergy target.",
    "We expect cost savings of about two point five million dollars in the first full year.",
    "Who owns the relationship with the largest customer on your side?",
    "Our chief commercial officer has managed that account for nine years.",
    "Next steps are a site visit in Columbus and a call with the finance team on Monday.",
    "I will circulate the action items and the updated model after this call.",
    "Does the forecast assume any price increases beyond the planned March change?",
    "No, the forecast assumes flat pricing after March and modest volume growth of four percent.",
    "Thank you all for the time today, this was very helpful.",
    "Agreed, we will speak again on Monday to close out the open questions.",
]


def _say(voice: str, text: str, out_wav: Path) -> np.ndarray:
    aiff = out_wav.with_suffix(".aiff")
    subprocess.run(["say", "-v", voice, "-o", str(aiff), text], check=True)
    subprocess.run(["afconvert", "-f", "WAVE", "-d", "LEI16@16000", "-c", "1", str(aiff), str(out_wav)], check=True)
    with wave.open(str(out_wav), "rb") as w:
        x = np.frombuffer(w.readframes(w.getnframes()), dtype="<i2").copy()
    aiff.unlink()
    return x


def bank(cache: Path) -> Dict[Tuple[str, int], np.ndarray]:
    """One rendering of every sentence in every voice, cached as .npy."""
    cache.mkdir(parents=True, exist_ok=True)
    out = {}
    for who, voice in {"A": ME_VOICE, **OTHER_VOICES}.items():
        for i, s in enumerate(SENTENCES):
            f = cache / f"{who}-{i:02d}.npy"
            if not f.exists():
                np.save(f, _say(voice, s, cache / "tmp.wav"))
            out[(who, i)] = np.load(f)
    return out


def write_wav(path: Path, pcm: np.ndarray) -> None:
    with wave.open(str(path), "wb") as w:
        w.setnchannels(1); w.setsampwidth(2); w.setframerate(SR)
        w.writeframes(pcm.astype("<i2").tobytes())


def build_session(root: Path, sid: str, minutes: float, cache: Path, seed: int = 7,
                  chunk_secs: int = 15, state: str = "stopped") -> dict:
    """Write <root>/<sid>/{session.json,mic/,system/}; return {"reference": {track: [(label, text)]},
    "timeline": [(label, start, end)], "duration_s": ...}. Only the first `minutes` of the call."""
    rng = random.Random(seed)
    bk = bank(cache)
    total = int(minutes * 60 * SR)
    mic = np.zeros(total + 20 * SR, dtype="<i2")
    sysr = np.zeros(total + 20 * SR, dtype="<i2")
    t = int(1.0 * SR)
    timeline, ref = [], {"mic": [], "system": []}
    prev = None
    while t < total:
        who = rng.choice([w for w in "ABC" if w != prev] if prev else ["B"])
        prev = who
        for _ in range(rng.choice([1, 1, 2, 3])):
            i = rng.randrange(len(SENTENCES))
            x = bk[(who, i)]
            tr = mic if who == "A" else sysr
            if t + len(x) >= len(tr) - SR:
                t = total
                break
            tr[t:t + len(x)] += x
            timeline.append((who, t / SR, (t + len(x)) / SR))
            ref["mic" if who == "A" else "system"].append((who, SENTENCES[i]))
            t += len(x) + int(rng.uniform(0.3, 1.0) * SR)
        t += int(rng.uniform(0.6, 2.5) * SR)
    end = int(max(a for _w, _s, a in timeline) * SR) + SR if timeline else total
    mic, sysr = mic[:end], sysr[:end]
    d = root / sid
    for name, tr in (("mic", mic), ("system", sysr)):
        (d / name).mkdir(parents=True, exist_ok=True)
        per = chunk_secs * SR
        for k in range(0, len(tr), per):
            write_wav(d / name / f"{k // per + 1:06d}.wav", tr[k:k + per])
    dur = end / SR
    (d / "session.json").write_text(json.dumps({
        "id": sid, "title": "Harbor Foods management call", "state": state, "chunk_secs": chunk_secs,
        "user_name": "Priya Rao", "memory": None, "duration_s": dur, "local_date": "2026-09-14",
        "started_at": "2026-09-14T14:03:05", "attendees": ["Dana Kline", "Sam Ortiz"],
        "layout": "management"}), encoding="utf-8")
    return {"timeline": timeline, "reference": ref, "duration_s": dur}
