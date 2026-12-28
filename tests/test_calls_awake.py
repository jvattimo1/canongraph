"""cg122 - a transcription job holds the Mac awake, and its speed stat says what it measures.

Measured: a 26.6 min recording took 35 min of wall clock while the Mac slept (pmset: dark-wakes
only), yet the engine reported 8.4x real time, because time.monotonic() stops during sleep. All
audio here is silence/stub: no models, no real recordings.
"""
import threading
import time

import numpy as np

from canongraph import awake
from canongraph.calls import audio, jobs, stt, transcribe


class _StubRec:
    def __init__(self, skew):
        self.skew = skew

    def transcribe(self, x, cancel, progress):
        self.skew[0] += 600.0                    # ten minutes pass on the wall clock, not the awake clock
        return [stt.SttSegment(0.0, 1.0, "hello there", [(0.0, "hello"), (0.5, "there")])]


def test_stats_report_wall_time_and_sleep(monkeypatch):
    skew = [0.0]
    real = time.time
    monkeypatch.setattr(transcribe.time, "time", lambda: real() + skew[0])
    monkeypatch.setattr(audio, "decode", lambda p: (np.zeros(16000, dtype=np.float32), 60.0))
    _, st = transcribe.transcribe_file("x.wav", "x.wav", recognizer=_StubRec(skew), do_diarize=False)
    assert st["asleep_s"] >= 599.0 and st["wall_s"] >= 600.0
    assert st["seconds"] < 30 and st["x_realtime"] > 2          # awake speed is unchanged and labelled so
    assert "wall_s" in jobs._public({"wall_s": 1.0, "asleep_s": 0.0})


def test_worker_holds_awake_while_running_a_job(monkeypatch):
    held, seen = [], []
    import contextlib

    @contextlib.contextmanager
    def fake_hold():
        held.append(1)
        yield
        held.append(-1)

    job = {"id": "j", "state": "queued", "created_at": 0}
    calls = iter([job, None])
    monkeypatch.setattr(awake, "hold", fake_hold)
    monkeypatch.setattr(jobs, "_next", lambda: next(calls, None))
    monkeypatch.setattr(jobs, "_run", lambda j: seen.append(sum(held)))
    monkeypatch.setattr(jobs, "_claim", lambda j: True)          # s1b: a job is claimed before it runs (a stub job is not in the file)
    monkeypatch.setattr(jobs, "_WAKE", threading.Event())
    monkeypatch.setattr(jobs.time, "monotonic", iter([0.0, 0.0, 999.0, 999.0, 999.0]).__next__)
    jobs._loop()
    assert seen == [1] and sum(held) == 0                     # held during the job, released after
