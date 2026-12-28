"""Fictional two-voice deal call, spoken by macOS `say` (Samantha and Daniel) — test audio only.

Harbor Foods / Meridian Capital are invented. `build()` returns (wav_path, script, timeline): script is [(speaker_label, text)],
timeline [(speaker_label, start_s, end_s)]; the wav is 16 kHz mono with half a second of silence between turns.
"""
from __future__ import annotations

import os
import shutil
import subprocess
import wave

import numpy as np

SCRIPT = [
    ("A", "Thanks for joining the call. Let's start with the numbers. Gross churn ran at eight point two percent last year, and net revenue retention was one hundred and six percent."),
    ("B", "Understood. What is driving the churn, and when do you expect the new pricing plan to land? We need a decision before the end of the quarter."),
    ("A", "Most of the churn came from small distributors in the Midwest. The new pricing plan launches in March, and I will send you the cohort analysis by Friday."),
    ("B", "Good. Please also confirm the annual recurring revenue figure. Our model shows forty two million dollars at year end."),
    ("A", "That is right. Annual recurring revenue closed at forty two million dollars, up eighteen percent from the prior year."),
    ("B", "Thank you. We will review the technology stack with your engineering lead next week."),
]
VOICES = {"A": "Samantha", "B": "Daniel"}
KEY_PHRASES = ["gross churn", "eight point two percent", "net revenue retention", "pricing plan",
               "annual recurring revenue", "forty two million dollars", "cohort analysis",
               "technology stack"]


def available() -> bool:
    return bool(shutil.which("say")) and bool(shutil.which("afconvert"))


def build(out_dir: str, name: str = "call", script=SCRIPT, gap_s: float = 0.6):
    parts = []
    for i, (who, text) in enumerate(script):
        aiff = os.path.join(out_dir, f"{name}-{i}.aiff")
        wav = os.path.join(out_dir, f"{name}-{i}.wav")
        subprocess.run(["say", "-v", VOICES[who], "-o", aiff, text], check=True)
        subprocess.run(["afconvert", "-f", "WAVE", "-d", "LEI16@16000", "-c", "1", aiff, wav], check=True)
        with wave.open(wav, "rb") as w:
            parts.append(np.frombuffer(w.readframes(w.getnframes()), dtype="<i2"))
        os.unlink(aiff); os.unlink(wav)
    gap = np.zeros(int(16000 * gap_s), dtype="<i2")
    pcm = np.concatenate([x for p in parts for x in (gap, p)] + [gap])
    timeline, t = [], 0.0
    for (who, _text), p in zip(script, parts):
        t += gap_s
        timeline.append((who, t, t + len(p) / 16000.0))
        t += len(p) / 16000.0
    path = os.path.join(out_dir, f"{name}.wav")
    with wave.open(path, "wb") as w:
        w.setnchannels(1); w.setsampwidth(2); w.setframerate(16000); w.writeframes(pcm.tobytes())
    return path, script, timeline


def to_m4a(wav: str) -> str:
    out = wav[:-4] + ".m4a"
    subprocess.run(["afconvert", "-f", "m4af", "-d", "aac", wav, out], check=True)
    return out


def to_mp4(wav: str) -> str:
    out = wav[:-4] + ".mp4"
    subprocess.run(["afconvert", "-f", "mp4f", "-d", "aac", wav, out], check=True)
    return out
