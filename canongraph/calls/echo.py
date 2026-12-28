"""Is what the microphone heard the Mac's own sound coming back through the speakers?

Decided from the SOUND of the two tracks. The word comparison (`recording.is_echo`) lets an echo
through whenever the microphone's fainter, reverberant copy is transcribed differently from the clean
copy, and the other side's sentence then appears a second time as the person speaking (a real call,
2 Dec 2026). An echo is the Mac's sound passed through the speakers, the room and the microphone:
frequency by frequency it stays in step with what the Mac played a moment earlier. A person's own
voice does not. `share()` measures how much of the microphone's energy is in step with the Mac's
sound (magnitude-squared coherence, weighted by the microphone's spectrum) after lining the two up.

numpy only, no model. Reads the 15-second chunks the recorder wrote, a few at a time.
"""
from __future__ import annotations

from collections import OrderedDict
from pathlib import Path
from typing import Dict, Optional, Tuple

import numpy as np

SR = 16000
WIN = 1024                 # 64 ms: long enough to hold a desk's early reflections
HOP = 256
MAX_LAG_S = 0.5            # the microphone hears the speakers this much later, at most
CONTEXT_S = 1.0            # sound around the line used to find the delay
MIN_S = 1.0                # shorter lines ("Yeah.") are measured over this much, centred
SYS_FLOOR = 10 ** (-60 / 20)   # the Mac quieter than this (RMS): nothing to echo
# A line is an echo when at least this much of the microphone's energy is the Mac's sound. Dropping
# a line the person really said is the worse mistake. Measured on invented speech-like signals over
# 1 s and 3 s (2 Dec 2026, 40 trials each): an echo reads 0.50-0.97 (median 0.62 in a very
# reverberant room, 0.93 at a desk); the person alone or two unrelated voices read at most 0.21;
# the person talking over an echo of equal loudness reads about 0.4.
ECHO_SHARE = 0.4
# ... or this much, when the words also overlap what the other side said at that moment
ECHO_SHARE_WITH_WORDS = 0.25
WORDS_WITH_SOUND = 0.3
_BAND = (300.0, 3400.0)    # speech; laptop speakers carry little below


def _delay(mic: np.ndarray, system: np.ndarray) -> int:
    """Samples by which the microphone lags the Mac's sound (0..MAX_LAG_S), from the peak of their
    phase-weighted cross-correlation."""
    n = 1 << int(np.ceil(np.log2(len(mic) + len(system))))
    a, b = np.fft.rfft(mic, n), np.fft.rfft(system, n)
    x = a * np.conj(b)
    x /= np.maximum(np.abs(x), 1e-12)
    cc = np.fft.irfft(x, n)
    top = int(MAX_LAG_S * SR)
    return int(np.argmax(cc[:top + 1]))


def share(mic: np.ndarray, system: np.ndarray, lead: int = 0, tail: int = 0) -> float:
    """0..1: the part of the microphone's energy that is the Mac's sound. `mic` and `system` cover the
    same stretch of the call; `lead`/`tail` samples at each end are context for finding the delay
    and are left out of the measure. 0.0 when the Mac played nothing or there is too little sound."""
    n = min(len(mic), len(system))
    if n < WIN * 2:
        return 0.0
    mic, system = np.asarray(mic[:n], dtype=np.float64), np.asarray(system[:n], dtype=np.float64)
    a, b = lead, n - tail
    if b - a < WIN:
        a, b = 0, n
    if float(np.sqrt(np.mean(system[a:b] ** 2))) < SYS_FLOOR or not float(np.abs(mic[a:b]).max(initial=0.0)):
        return 0.0
    d = _delay(mic, system)
    # line the Mac's sound up with the microphone's copy of it
    sys_al = np.zeros(n)
    sys_al[d:] = system[:n - d] if d else system
    m, s = mic[a:b], sys_al[a:b]
    frames = 1 + (len(m) - WIN) // HOP
    if frames < 4:
        return 0.0
    w = np.hanning(WIN)
    idx = np.arange(WIN)[None, :] + HOP * np.arange(frames)[:, None]
    M, S = np.fft.rfft(m[idx] * w, axis=1), np.fft.rfft(s[idx] * w, axis=1)
    f = np.fft.rfftfreq(WIN, 1.0 / SR)
    band = (f >= _BAND[0]) & (f <= _BAND[1])
    pmm = np.mean(np.abs(M[:, band]) ** 2, axis=0)
    pss = np.mean(np.abs(S[:, band]) ** 2, axis=0)
    pms = np.mean(M[:, band] * np.conj(S[:, band]), axis=0)
    den = pmm * pss
    ok = den > 0
    if not ok.any() or not float(pmm[ok].sum()):
        return 0.0
    msc = np.zeros_like(pmm)
    msc[ok] = np.abs(pms[ok]) ** 2 / den[ok]
    # an estimate from K frames reads about 1/K for unrelated sound: take that off
    k = max(frames * HOP / WIN, 1.0)
    msc = np.clip((msc - 1.0 / k) / (1.0 - 1.0 / k), 0.0, 1.0) if k > 1 else np.zeros_like(msc)
    return float((msc * pmm).sum() / pmm.sum())


class Sound:
    """The two tracks of one recording, read from its chunks on demand. `share(start_s, end_s)` is
    the measure for one transcript line, remembered (a line's chunks do not change once closed)."""

    def __init__(self, session_dir: Path, chunk_secs: int = 15, keep: int = 8):
        self.dir = Path(session_dir)
        self.per = max(int(chunk_secs), 1) * SR
        self._chunks: "OrderedDict[Tuple[str, int], np.ndarray]" = OrderedDict()
        self._keep = keep
        self._seen: Dict[Tuple[int, int], float] = {}

    def _chunk(self, track: str, i: int) -> Optional[np.ndarray]:
        key = (track, i)
        if key in self._chunks:
            self._chunks.move_to_end(key)
            return self._chunks[key]
        from .recording import read_pcm
        p = self.dir / track / f"{i:06d}.wav"
        if not p.is_file():
            return None                          # still being written, or already deleted
        x = read_pcm(p)
        self._chunks[key] = x
        while len(self._chunks) > self._keep:
            self._chunks.popitem(last=False)
        return x

    def _span(self, track: str, a: int, b: int) -> Optional[np.ndarray]:
        out = np.zeros(b - a, dtype=np.float32)
        for i in range(a // self.per + 1, (b - 1) // self.per + 2):   # chunk k starts at (k-1) x per
            x = self._chunk(track, i)
            if x is None:
                return None
            c0 = (i - 1) * self.per
            lo, hi = max(a, c0), min(b, c0 + len(x))
            if hi > lo:
                out[lo - a:hi - a] = x[lo - c0:hi - c0]
        return out

    def share(self, start_s: float, end_s: float) -> Optional[float]:
        """None when the sound is not there to measure (a chunk still open or gone): the caller then
        decides from the words alone."""
        a, b = int(max(start_s, 0.0) * SR), int(max(end_s, start_s) * SR)
        if (b - a) < int(MIN_S * SR):
            mid = (a + b) // 2
            a, b = max(mid - int(MIN_S * SR) // 2, 0), mid + int(MIN_S * SR) // 2
        key = (a, b)
        if key in self._seen:
            return self._seen[key]
        ctx = int(CONTEXT_S * SR)
        a0 = max(a - ctx, 0)
        b0 = b + ctx
        mic, system = self._span("mic", a0, b0), self._span("system", a0, b0)
        if mic is None or system is None:        # the context runs into an open chunk: try without,
            mic, system = self._span("mic", a, b), self._span("system", a, b)
            if mic is None or system is None:
                return None
            return share(mic, system)            # and measure again once that chunk is closed
        v = share(mic, system, lead=a - a0, tail=b0 - b)
        self._seen[key] = v
        return v
