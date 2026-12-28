"""A recording -> a Transcript with speakers: decode, find speech, transcribe, tell voices apart.

    audio.decode  ->  stt.Recognizer.transcribe  ||  diarize.Diarizer.run   (the two run side by
                                                                             side on separate threads)
                  ->  diarize.assign  ->  Transcript(format="audio")

Everything is local; the only inputs are the file and the installed models.
"""
from __future__ import annotations

import os
import threading
import time
from typing import Any, Callable, Dict, Optional, Tuple

from . import audio, audio_transcript, diarize, stt
from .model import Participant, Transcript
from .parsers import _title_from_name, find_date

Progress = Callable[[float, str], None]
ENGINE = {"stt": "nvidia/parakeet-tdt-0.6b-v3 (int8, sherpa-onnx)",
          "diarization": "pyannote-segmentation-3.0 + 3D-Speaker ERes2Net", "v": 1}


def transcribe_file(path: str, name: Optional[str] = None, progress: Optional[Progress] = None,
                    cancel: Optional[threading.Event] = None, qos: Optional[str] = None,
                    recognizer: Optional[stt.Recognizer] = None,
                    do_diarize: bool = True) -> Tuple[Transcript, Dict[str, Any]]:
    """(the Transcript, stats {audio_s, seconds, x_realtime, speakers, words}).
    Raises audio.AudioError, stt.SttUnavailable, stt.Cancelled."""
    cancel = cancel or threading.Event()
    progress = progress or (lambda f, s: None)
    name = name or os.path.basename(path)
    t0 = time.monotonic()
    w0 = time.time()                 # wall clock: keeps running while the Mac sleeps; monotonic does not
    if qos:
        stt.set_qos(qos)
    progress(0.0, "Reading the audio")
    x, dur = audio.decode(path)
    progress(0.04, "Reading the audio")
    rec = recognizer or stt.Recognizer()
    state = {"stt": 0.0, "dia": 0.0}

    def emit(label: str) -> None:
        # speech-to-text and voice separation take about the same time; the bar is their average
        done = (state["stt"] + (state["dia"] if do_diarize else state["stt"])) / 2.0
        progress(0.04 + 0.92 * done, label)

    def on_stt(f: float, s: str) -> None:
        state["stt"] = f
        emit(s)

    def on_dia(f: float, s: str) -> None:
        state["dia"] = f
        emit(s)

    turns, dia_err = [], []

    def run_dia() -> None:
        if qos:
            stt.set_qos(qos)
        try:
            d = diarize.Diarizer()
            turns.extend(d.run(x, cancel, on_dia))
            d.close()
        except stt.Cancelled:
            pass
        except Exception as e:  # noqa: BLE001 - voices unseparated is a degraded result, not a failure
            dia_err.append(e)

    th = None
    if do_diarize:
        th = threading.Thread(target=run_dia, name="cg-diarize", daemon=True)
        th.start()
    try:
        segs = rec.transcribe(x, cancel, on_stt)
    finally:
        if th is not None:
            th.join()
    if cancel.is_set():
        raise stt.Cancelled()
    if not segs:
        raise audio.AudioError("no speech was found in this recording", "no_speech")
    turns_out = diarize.assign(segs, turns if do_diarize and not dia_err else [])
    tr = Transcript(title=_title_from_name(name), duration_s=dur, platform="Recording",
                    segments=turns_out, format="audio")
    d = find_date(os.path.basename(name))
    if d:
        tr.started_at, tr.date_basis = d, "file name"
    seen = []
    for s in turns_out:
        if s.speaker not in seen:
            seen.append(s.speaker)
    tr.participants = [Participant(n) for n in seen]
    el = max(time.monotonic() - t0, 1e-6)       # AWAKE time: macOS monotonic stops while asleep
    wall = max(time.time() - w0, el)
    stats = {"audio_s": round(dur, 1), "seconds": round(el, 1), "x_realtime": round(dur / el, 1),
             "wall_s": round(wall, 1), "asleep_s": round(max(0.0, wall - el), 1),
             "speakers": len(seen), "words": sum(len(s.text.split()) for s in turns_out),
             "diarized": bool(do_diarize and not dia_err),
             "diarization_error": str(dia_err[0])[:160] if dia_err else None}
    return tr, stats


def build_bytes(tr: Transcript, stats: Dict[str, Any], origin: Optional[str] = None) -> bytes:
    engine = dict(ENGINE, diarized=stats.get("diarized", True), audio_s=stats.get("audio_s"))
    return audio_transcript.build(tr, engine, origin=origin)
