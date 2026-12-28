"""Who spoke when: sherpa-onnx speaker diarization, merged with the speech-to-text words.

    pyannote segmentation-3.0 (int8)  finds speech and speaker changes in 10 s windows
    3D-Speaker ERes2Net               a voice fingerprint per stretch
    fast clustering (threshold 0.7)   groups the fingerprints into Speaker 1..N

Picked by measurement on the fictional two-voice test call (tests/_call_audio.py): of five
embedding models and six thresholds, ERes2Net held 100% frame accuracy across 0.6-0.8 (CAM++
variants 57-85%). The synthetic voices flatter every model; real calls will be worse, which is why
speaker names are editable.

`assign()` gives each WORD the speaker whose turn overlaps it most, then groups runs of one
speaker into the turns the Transcript model holds. A speaker change INSIDE one speech piece is
cut at the word where it happens.
"""
from __future__ import annotations

import threading
from dataclasses import dataclass
from typing import Callable, List, Optional, Tuple

import numpy as np

from . import sttmodels as M
from .model import Segment

THRESHOLD = 0.7
MIN_ON = 0.3
MIN_OFF = 0.5
SR = 16000
Progress = Callable[[float, str], None]


@dataclass
class Turn:
    start_s: float
    end_s: float
    speaker: int


class Diarizer:
    def __init__(self, num_speakers: int = -1, threshold: float = THRESHOLD, threads: int = 2) -> None:
        self.threads = threads
        self.num_speakers = num_speakers
        self.threshold = threshold
        self._sd = None

    def _load(self):
        if self._sd is not None:
            return
        import sherpa_onnx as so
        cfg = so.OfflineSpeakerDiarizationConfig(
            segmentation=so.OfflineSpeakerSegmentationModelConfig(
                pyannote=so.OfflineSpeakerSegmentationPyannoteModelConfig(
                    model=M.path_of("segment", "model.int8.onnx")), num_threads=self.threads),
            embedding=so.SpeakerEmbeddingExtractorConfig(
                model=M.path_of("embedding", "eres2net.onnx"), num_threads=self.threads),
            clustering=so.FastClusteringConfig(num_clusters=self.num_speakers,
                                               threshold=self.threshold),
            min_duration_on=MIN_ON, min_duration_off=MIN_OFF)
        if not cfg.validate():
            raise RuntimeError("the speaker models could not be loaded")
        self._sd = so.OfflineSpeakerDiarization(cfg)

    def close(self) -> None:
        self._sd = None

    def run(self, x: np.ndarray, cancel: Optional[threading.Event] = None,
            progress: Optional[Progress] = None) -> List[Turn]:
        self._load()

        def cb(done, total):
            if progress and total:
                progress(min(done / total, 1.0), "Telling the voices apart")
            return 1 if (cancel is not None and cancel.is_set()) else 0
        res = self._sd.process(x, cb)
        if cancel is not None and cancel.is_set():
            from .stt import Cancelled
            raise Cancelled()
        return [Turn(float(s.start), float(s.end), int(s.speaker)) for s in res.sort_by_start_time()]


def _speaker_at(turns: List[Turn], t0: float, t1: float, last: Optional[int]) -> Optional[int]:
    best, best_ov = None, 0.0
    for tr in turns:
        if tr.start_s >= t1:
            break
        ov = min(t1, tr.end_s) - max(t0, tr.start_s)
        if ov > best_ov:
            best, best_ov = tr.speaker, ov
    if best is not None:
        return best
    mid = (t0 + t1) / 2.0                       # in a gap: the nearest turn within 1.5 s
    near, dist = None, 1.5
    for tr in turns:
        d = 0.0 if tr.start_s <= mid <= tr.end_s else min(abs(mid - tr.start_s), abs(mid - tr.end_s))
        if d < dist:
            near, dist = tr.speaker, d
    return near if near is not None else last


MIN_RUN_WORDS = 4         # a speaker change INSIDE one speech piece must last this many words ...
MIN_RUN_SECONDS = 1.2     # ... and this long, or it is the diarizer flickering, not a new voice


def assign(stt_segments, turns: List[Turn], label_map: Optional[dict] = None) -> List[Segment]:
    """STT pieces + diarization -> speaker turns ("Speaker 1", ...), numbered by first appearance.
    With no turns at all (diarization off or failed) everything is Speaker 1."""
    turns = sorted(turns, key=lambda t: t.start_s)
    # 1. one [start, end, speaker, word, piece] per word
    items: List[List] = []
    last: Optional[int] = None
    for pi, seg in enumerate(stt_segments):
        words = seg.words or [(seg.start_s, seg.text)]
        for i, (st, w) in enumerate(words):
            en = words[i + 1][0] if i + 1 < len(words) else max(seg.end_s, st + 0.2)
            sp = _speaker_at(turns, st, max(en, st + 0.05), last) if turns else 0
            sp = 0 if sp is None else sp
            last = sp
            items.append([st, en, sp, w, pi])
    if not items:
        return []
    # 2. smooth. A run of one speaker that is only part of a piece and is short is absorbed by its
    # neighbour: a whole piece ("Right.") is a real turn however short; a 2-word wobble in the
    # middle of a sentence is not.
    for _ in range(4):
        runs: List[List[List]] = []
        for it in items:
            if runs and runs[-1][0][2] == it[2] and runs[-1][0][4] == it[4]:
                runs[-1].append(it)
            else:
                runs.append([it])
        # runs here are (speaker, piece) runs; a piece with one run is a whole piece
        per_piece: dict = {}
        for r in runs:
            per_piece[r[0][4]] = per_piece.get(r[0][4], 0) + 1
        changed = False
        for ri, r in enumerate(runs):
            if per_piece[r[0][4]] == 1:
                continue
            dur = r[-1][1] - r[0][0]
            if len(r) >= MIN_RUN_WORDS and dur >= MIN_RUN_SECONDS:
                continue
            # absorb into the previous run of the same piece, else the next of the same piece
            nb = None
            if ri > 0 and runs[ri - 1][0][4] == r[0][4]:
                nb = runs[ri - 1][0][2]
            elif ri + 1 < len(runs) and runs[ri + 1][0][4] == r[0][4]:
                nb = runs[ri + 1][0][2]
            if nb is not None and nb != r[0][2]:
                for it in r:
                    it[2] = nb
                changed = True
        if not changed:
            break
    # 3. number speakers by first appearance, then group
    order: List[int] = []
    for it in items:
        if it[2] not in order:
            order.append(it[2])
    label = {sp: f"Speaker {n}" for n, sp in enumerate(order, start=1)}
    if label_map is not None:
        label_map.update(label)
    out: List[Segment] = []
    for st, en, sp, w, _pi in items:
        who = label[sp]
        if out and out[-1].speaker == who and st - (out[-1].end_s or st) < 8.0:
            seg = out[-1]
            seg.text += " " + w
            seg.end_s = en
            if st - (seg.parts[-1][0] or 0) >= 15.0 or len(seg.parts[-1][1]) > 400:
                seg.parts.append((st, w))
            else:
                seg.parts[-1] = (seg.parts[-1][0], seg.parts[-1][1] + " " + w)
        else:
            out.append(Segment(speaker=who, start_s=st, end_s=en, text=w, parts=[(st, w)]))
    return out
