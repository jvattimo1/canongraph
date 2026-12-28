"""Speech to text, on this Mac: sherpa-onnx (Apache-2.0) running NVIDIA Parakeet TDT 0.6B v3 (int8).

    samples (16 kHz mono) -> Silero VAD cuts speech from silence into pieces of at most ~24 s
                          -> Parakeet decodes the pieces in small batches
                          -> [SttSegment(start_s, end_s, text)]

Why VAD first: an ASR model fed an hour of audio at once either runs out of memory or drifts, and
fed silence it invents words. The VAD pieces bound both the memory (peak RSS is set by the longest
piece, not the file) and the hallucination. Whisper (sherpa-onnx has it too) is the planned
fallback ONLY if Parakeet were unavailable for a language; it is not wired in 2a.

Nothing here touches the network or the memory store: models are read from `sttmodels.models_root()`.
"""
from __future__ import annotations

import gc
import os
import threading
from dataclasses import dataclass, field
from typing import Callable, List, Optional, Tuple

import numpy as np

from . import sttmodels as M

SR = 16000
PAD_S = 0.15                 # context kept on each side of a VAD piece
MAX_PIECE_S = 24.0
BATCH = max(1, int(os.getenv("CG_STT_BATCH", "1")))   # pieces decoded together
Progress = Callable[[float, str], None]


@dataclass
class SttSegment:
    start_s: float
    end_s: float
    text: str
    # (start_s, word) from the model's own token times; lets diarization cut a piece where the
    # speaker changed inside it
    words: List[Tuple[float, str]] = field(default_factory=list)


def words_of(tokens, times, offset: float) -> List[Tuple[float, str]]:
    """Sentencepiece tokens -> words: a token with a leading space starts a word, punctuation and
    word-pieces attach to the one before."""
    words: List[Tuple[float, str]] = []
    new_word = True
    for tok, t in zip(tokens, times):
        if tok[:1] == " ":
            new_word = True
        body = tok.strip()
        if not body:
            continue                              # a lone space token only marks a word start
        if new_word or not words:
            words.append((offset + float(t), body))
            new_word = False
        else:
            st, tx = words[-1]
            words[-1] = (st, tx + body)
    return words


class Cancelled(Exception):
    pass


class SttUnavailable(Exception):
    """Models or runtime missing; `code` says which."""
    def __init__(self, message: str, code: str):
        super().__init__(message)
        self.code = code


def threads() -> int:
    try:
        n = int(os.getenv("CG_STT_THREADS", ""))
        return max(1, min(n, 16))
    except ValueError:
        return max(2, min(4, (os.cpu_count() or 4) // 2))


def set_qos(level: str = "utility") -> bool:
    """Run the CALLING thread (and the threads it creates after this) at a lower macOS QoS so a
    transcription never competes with the app the person is using. `background` = efficiency
    cores only (slow, but invisible); `utility` = all cores at a reduced priority (default; the
    measured trade-off is in the phase report)."""
    classes = {"background": 0x09, "utility": 0x11, "default": 0x15, "user-initiated": 0x19}
    code = classes.get((level or "").lower())
    if code is None:
        return False
    try:
        import ctypes
        lib = ctypes.CDLL("/usr/lib/libSystem.dylib")
        return lib.pthread_set_qos_class_self_np(code, 0) == 0
    except Exception:  # noqa: BLE001
        return False


class VadRun:
    """One Silero VAD kept alive across chunks. Positions are absolute samples (`base` + samples fed)."""

    def __init__(self, so, cfg, base: int = 0) -> None:
        self.vad = so.VoiceActivityDetector(cfg, buffer_size_in_seconds=60)
        self.win = cfg.silero_vad.window_size
        self.base = base
        self.fed = 0                      # samples fed so far (relative to base)
        self._carry = np.zeros(0, dtype=np.float32)

    def _drain(self, out) -> None:
        while not self.vad.empty():
            seg = self.vad.front
            out.append((self.base + int(seg.start), self.base + int(seg.start) + len(seg.samples)))
            self.vad.pop()

    def feed(self, x: np.ndarray, cancel: Optional[threading.Event] = None) -> List[Tuple[int, int]]:
        """Pieces completed by this audio. Whole detector windows only (a partial one waits for more)."""
        out: List[Tuple[int, int]] = []
        if cancel is not None and cancel.is_set():
            raise Cancelled()             # only before starting: a half-fed detector could not be resumed
        x = np.concatenate([self._carry, x]) if self._carry.size else x
        n = (len(x) // self.win) * self.win
        for i in range(0, n, self.win):
            self.vad.accept_waveform(x[i:i + self.win])
            if not self.vad.empty():
                self._drain(out)
        self._carry = x[n:]
        self.fed += n
        return out

    def flush(self) -> List[Tuple[int, int]]:
        out: List[Tuple[int, int]] = []
        if self._carry.size:
            self.vad.accept_waveform(self._carry)
            self._carry = np.zeros(0, dtype=np.float32)
        self.vad.flush()
        self._drain(out)
        return out


class Recognizer:
    """Loads the models on first use; `close()` frees them (the job queue closes it after each
    job so an idle app holds none of the ~2 GB the models take while working)."""

    def __init__(self) -> None:
        self._rec = None
        self._vad_cfg = None
        self._lock = threading.Lock()

    @staticmethod
    def available() -> bool:
        if not M.is_installed():
            return False
        try:
            import sherpa_onnx  # noqa: F401
        except Exception:  # noqa: BLE001
            return False
        return True

    def _load(self):
        if self._rec is not None:
            return
        if not M.is_installed():
            raise SttUnavailable("the call-transcription models are not installed — turn on "
                                 "call transcription in Settings", "models_missing")
        try:
            import sherpa_onnx as so
        except Exception as e:  # noqa: BLE001
            raise SttUnavailable(f"the speech engine could not be loaded ({e})", "engine_missing")
        self._so = so
        self._rec = so.OfflineRecognizer.from_transducer(
            encoder=M.path_of("parakeet", "encoder.int8.onnx"),
            decoder=M.path_of("parakeet", "decoder.int8.onnx"),
            joiner=M.path_of("parakeet", "joiner.int8.onnx"),
            tokens=M.path_of("parakeet", "tokens.txt"),
            num_threads=threads(), model_type="nemo_transducer", decoding_method="greedy_search")
        vc = so.VadModelConfig()
        vc.silero_vad.model = M.path_of("vad", "silero_vad.onnx")
        vc.silero_vad.min_silence_duration = 0.45
        vc.silero_vad.min_speech_duration = 0.25
        vc.silero_vad.max_speech_duration = MAX_PIECE_S
        vc.silero_vad.threshold = 0.5
        vc.sample_rate = SR
        vc.num_threads = 1
        self._vad_cfg = vc

    def close(self) -> None:
        with self._lock:
            self._rec = None
            self._vad_cfg = None
        gc.collect()

    # ── pieces ──────────────────────────────────────────────────────────────────────────────
    def speech_pieces(self, x: np.ndarray, cancel: Optional[threading.Event] = None,
                      progress: Optional[Progress] = None):
        """[(start_sample, end_sample)] of the speech in `x`."""
        self._load()
        so = self._so
        vad = so.VoiceActivityDetector(self._vad_cfg, buffer_size_in_seconds=60)
        win = self._vad_cfg.silero_vad.window_size
        out = []

        def drain():
            while not vad.empty():
                seg = vad.front
                out.append((int(seg.start), int(seg.start) + len(seg.samples)))
                vad.pop()
        n = len(x)
        # ONE window per call: fed in bigger gulps the detector loses its state between frames and
        # reports one long "speech" piece (measured: 6 turns became 1).
        for i in range(0, n, win):
            if (i // win) % 400 == 0:
                if cancel is not None and cancel.is_set():
                    raise Cancelled()
                if progress:
                    progress(min(i / n, 1.0), "Finding the speech")
            vad.accept_waveform(x[i:i + win])
            if not vad.empty():
                drain()
        vad.flush()
        drain()
        return out

    def vad_run(self, base: int = 0) -> "VadRun":
        """A streaming speech finder: feed audio in order, get each piece as it completes. Fed the
        whole track it finds exactly the pieces `speech_pieces` does (same detector, same windows)."""
        self._load()
        return VadRun(self._so, self._vad_cfg, base)

    def transcribe(self, x: np.ndarray, cancel: Optional[threading.Event] = None,
                   progress: Optional[Progress] = None) -> List[SttSegment]:
        """Text with times for every stretch of speech in `x` (float32, 16 kHz)."""
        self._load()
        cancel = cancel or threading.Event()
        pieces = self.speech_pieces(x, cancel, (lambda f, s: progress(0.0 + 0.05 * f, s))
                                    if progress else None)
        return self.decode_pieces(x, pieces, cancel, progress)

    def decode_pieces(self, x: np.ndarray, pieces, cancel: Optional[threading.Event] = None,
                      progress: Optional[Progress] = None) -> List[SttSegment]:
        """Parakeet over already-found speech pieces [(start_sample, end_sample)] of `x`. The same
        decode `transcribe` does; the incremental live pass calls it for the pieces it has settled."""
        self._load()
        cancel = cancel or threading.Event()
        total_speech = sum(b - a for a, b in pieces) or 1
        segs: List[SttSegment] = []
        done = 0
        pad = int(PAD_S * SR)
        for k in range(0, len(pieces), BATCH):
            if cancel.is_set():
                raise Cancelled()
            batch = pieces[k:k + BATCH]
            streams = []
            for a, b in batch:
                s = self._rec.create_stream()
                s.accept_waveform(SR, x[max(0, a - pad):min(len(x), b + pad)])
                streams.append(s)
            self._rec.decode_streams(streams)
            for (a, b), s in zip(batch, streams):
                text = " ".join((s.result.text or "").split())
                if text:
                    words = words_of(s.result.tokens, s.result.timestamps, max(0, a - pad) / SR)
                    segs.append(SttSegment(a / SR, b / SR, text, words))
                done += b - a
            if progress:
                progress(0.05 + 0.95 * done / total_speech, "Transcribing")
        return segs
