"""cg177 — a "Me" line that is the speakers heard by the microphone is found by its SOUND.

On a real call (2 Dec 2026) the other side played through laptop speakers; the microphone's copy
was transcribed differently from the clean copy, so the word comparison kept it and the same
sentence appeared twice, once as the person. All signals here are invented (numpy only).
"""
import numpy as np
import pytest

from canongraph.calls import echo as E, recording as REC
from canongraph.calls.model import Segment
from tests.test_calls_record import write_track

SR = 16000


def voice(seed: int, secs: float) -> np.ndarray:
    """A speech-like signal: a wandering pitch with harmonics and noise, in syllables with pauses."""
    rng = np.random.default_rng(seed)
    n = int(secs * SR)
    t = np.arange(n) / SR
    f0 = rng.uniform(100, 200) * (1 + 0.08 * np.sin(2 * np.pi * rng.uniform(0.3, 0.9) * t))
    ph = 2 * np.pi * np.cumsum(f0) / SR
    x = sum(np.sin(k * ph) / k for k in range(1, 14)) + 0.3 * rng.standard_normal(n)
    env = np.zeros(n)
    pos = 0
    while pos < n:
        syl, gap = int(rng.uniform(0.12, 0.3) * SR), int(rng.choice([0.04, 0.08, 0.4]) * SR)
        m = min(syl, n - pos)
        env[pos:pos + m] = np.hanning(syl)[:m]
        pos += syl + gap
    x = x * env
    return (x / np.abs(x).max() * 0.3).astype(np.float32)


def through_speakers(x: np.ndarray, seed: int, delay_s=0.09, gain=0.5) -> np.ndarray:
    """What a microphone on the same desk hears: later, quieter, with the room's tail and hiss."""
    rng = np.random.default_rng(seed)
    n = int(0.35 * SR)
    tail = rng.standard_normal(n) * np.exp(-6.9 * np.arange(n) / (0.3 * SR))
    h = np.zeros(int(delay_s * SR) + n + 1)
    h[int(delay_s * SR)] = 1.0
    h[int(delay_s * SR) + 1:] = tail / np.sqrt((tail ** 2).sum()) * 0.6
    y = np.convolve(x, h)[:len(x)] * gain
    return (y + rng.standard_normal(len(x)) * 1e-3).astype(np.float32)


OTHERS = voice(1, 40.0)
ME = voice(2, 40.0)


def test_an_echo_is_mostly_the_macs_sound_and_a_voice_of_ones_own_is_not():
    a, b = 5 * SR, 9 * SR
    echo = through_speakers(OTHERS, 3)
    assert E.share(echo[a:b], OTHERS[a:b]) >= 0.6
    assert E.share(ME[a:b], OTHERS[a:b]) <= 0.2                    # a headset: no echo at all
    assert E.share(ME[a:b], np.zeros(b - a, dtype=np.float32)) == 0.0   # the Mac played nothing
    # the person talking much louder than the echo under them is the person
    loud = echo + ME * 3.0
    assert E.share(loud[a:b], OTHERS[a:b]) < E.ECHO_SHARE


@pytest.fixture()
def session(tmp_path):
    """40 s: the other side talks throughout. 0-20 s through speakers (the mic hears them);
    20-40 s on a headset, where the person speaks over them at 24-28 s."""
    mic = through_speakers(OTHERS, 3)
    mic[20 * SR:] = 0.0
    mic[24 * SR:28 * SR] = ME[24 * SR:28 * SR]
    d = tmp_path / "20260914-140305-a1b2c3"
    write_track(d, "mic", mic)
    write_track(d, "system", OTHERS)
    return d


def test_the_recordings_chunks_are_measured_line_by_line(session):
    snd = E.Sound(session, 15)
    assert snd.share(6.0, 10.0) >= 0.6          # an echo, inside one chunk
    assert snd.share(13.0, 17.0) >= 0.6         # an echo across two chunks
    assert snd.share(24.0, 28.0) <= 0.2         # the person, while the other side talks
    assert snd.share(7.0, 7.3) >= 0.5           # a very short line is measured over a second
    assert snd.share(50.0, 52.0) is None        # past the last chunk: nothing to measure


def test_a_line_is_not_measured_for_good_until_the_chunk_after_it_is_closed(session):
    (session / "mic" / "000002.wav").rename(session / "mic" / "000002.wav.part")
    snd = E.Sound(session, 15)
    v = snd.share(13.5, 14.8)                   # its context runs into the open chunk
    assert v is not None and not snd._seen      # measured without it, and not remembered
    assert snd.share(16.0, 18.0) is None        # inside the open chunk: the words decide
    (session / "mic" / "000002.wav.part").rename(session / "mic" / "000002.wav")
    assert snd.share(13.5, 14.8) >= 0.6 and snd._seen


def test_a_differently_transcribed_echo_is_dropped_and_real_words_are_kept(session):
    snd = E.Sound(session, 15)
    sys_rows = [(5.0, 11.0, "The second warehouse opens in March and the lease runs for ten years"),
                (23.0, 29.0, "We can share the carrier contracts after the board meets on Friday")]
    garbled = "a second wear how supper in much"                         # what the faint copy became
    assert not REC.is_echo(garbled, 6.0, 10.0, sys_rows)                 # by the words alone: kept
    assert REC.is_echo(garbled, 6.0, 10.0, sys_rows, sound=snd)          # by the sound: an echo
    mine = "Please send the forklift maintenance log as well"
    assert not REC.is_echo(mine, 24.0, 28.0, sys_rows, sound=snd)        # said over the other side
    mic = [Segment("Me", 6.0, 10.0, garbled), Segment("Me", 24.0, 28.0, mine)]
    sysg = [Segment("Speaker 1", a, b, t) for a, b, t in sys_rows]
    assert [m.start_s for m in REC.drop_echo(mic, sysg, snd)] == [24.0]
    assert [m.start_s for m in REC.drop_echo(mic, sysg)] == [6.0, 24.0]  # no audio: as before


def test_sound_that_cannot_be_read_leaves_the_words_to_decide(session):
    class Broken:
        def share(self, a, b):
            raise OSError("gone")
    rows = [(5.0, 11.0, "what is driving the churn and when does the pricing plan land")]
    assert REC.is_echo("what is driving the churn and when", 6.0, 10.0, rows, sound=Broken())
    assert not REC.is_echo("a different thing entirely was said here", 6.0, 10.0, rows, sound=Broken())
    assert REC._sound_of("20260914-140305-zzzzzz", {}) is None           # no such recording
