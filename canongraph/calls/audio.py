"""Audio and video files -> 16 kHz mono float32 samples, the one input every model here reads.

Decoding is macOS's own `afconvert` (a subprocess): it ships with the OS, so nothing is bundled and
no LGPL decoder is linked. It reads m4a / aac / mp3 / wav / aiff / caf / flac AND the audio track of
.mp4 / .mov directly (verified, including files that carry a video track). It does NOT read .webm
(Matroska/Opus is not a Core Audio container): that is refused with a reason that says what to save
it as, never a silent empty transcript. A future Swift/AVFoundation helper could widen this; the
seam is `decode()`.

The decode writes a temporary WAV the process reads back and deletes — the source file is only ever
READ.
"""
from __future__ import annotations

import os
import shutil
import subprocess
import tempfile
import wave
from typing import Optional, Tuple

import numpy as np

SAMPLE_RATE = 16000
AUDIO_EXTS = {".m4a", ".mp3", ".wav", ".aac", ".aif", ".aiff", ".caf", ".flac", ".mp4", ".mov",
              ".m4v", ".mpga"}
UNSUPPORTED_EXTS = {".webm": "a .webm recording cannot be read on this Mac — save or export it as "
                             ".mp4, .m4a or .wav and drop that",
                    ".ogg": "an .ogg recording cannot be read on this Mac — export it as .m4a "
                            "or .wav and drop that",
                    ".opus": "an .opus recording cannot be read on this Mac — export it as .m4a "
                             "or .wav and drop that"}
MAX_SECONDS = 6 * 3600       # a file longer than this is refused, not silently half-read


class AudioError(Exception):
    def __init__(self, message: str, code: str = "audio_unreadable"):
        super().__init__(message)
        self.code = code


def is_audio_name(name: str) -> bool:
    return os.path.splitext(name)[1].lower() in AUDIO_EXTS | set(UNSUPPORTED_EXTS)


def _afconvert() -> str:
    exe = shutil.which("afconvert") or "/usr/bin/afconvert"
    if not os.path.exists(exe):
        raise AudioError("audio decoding needs macOS (afconvert was not found)", "no_decoder")
    return exe


def decode(path: str, timeout: Optional[float] = None) -> Tuple[np.ndarray, float]:
    """(float32 samples in [-1, 1] at 16 kHz mono, duration in seconds)."""
    ext = os.path.splitext(path)[1].lower()
    if ext in UNSUPPORTED_EXTS:
        raise AudioError(UNSUPPORTED_EXTS[ext], "unsupported_audio")
    if not os.path.isfile(path):
        raise AudioError("the audio file is no longer there", "not_found")
    exe = _afconvert()
    fd, tmp = tempfile.mkstemp(suffix=".wav", prefix="cg-stt-")
    os.close(fd)
    try:
        r = subprocess.run([exe, "-f", "WAVE", "-d", f"LEI16@{SAMPLE_RATE}", "-c", "1", path, tmp],
                           capture_output=True, text=True, timeout=timeout or 3600)
        if r.returncode != 0 or not os.path.getsize(tmp):
            tail = (r.stderr or r.stdout or "").strip().splitlines()[-1:] or ["unknown format"]
            raise AudioError(f"this file has no audio CanonGraph can read ({tail[0][:120]})")
        with wave.open(tmp, "rb") as w:
            if w.getframerate() != SAMPLE_RATE or w.getsampwidth() != 2:
                raise AudioError("the decoded audio was not 16 kHz 16-bit")
            frames = w.readframes(w.getnframes())
        pcm = np.frombuffer(frames, dtype="<i2")
    except subprocess.TimeoutExpired:
        raise AudioError("decoding the audio took too long", "audio_timeout")
    finally:
        try:
            os.unlink(tmp)
        except OSError:
            pass
    if pcm.size == 0:
        raise AudioError("the file has no audio in it", "no_audio")
    dur = pcm.size / float(SAMPLE_RATE)
    if dur > MAX_SECONDS:
        raise AudioError(f"this recording is {dur / 3600:.1f} hours long; the limit is "
                         f"{MAX_SECONDS // 3600} hours — split it first", "too_long")
    return (pcm.astype(np.float32) / 32768.0), dur
