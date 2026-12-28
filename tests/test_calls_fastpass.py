"""cg79 — the incremental ("fast") pass: words and voices kept while the call runs, assembled at Stop.

Most tests use a fake speech finder (energy based, deterministic, stream-safe) and a fake decoder,
so they pin the chunk-boundary, de-duplication, resume and fallback logic without the models. The
last one runs the real models on fictional audio (skipped when they are absent)."""
from __future__ import annotations

import json
import os
import sys
from pathlib import Path

import numpy as np
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))
from test_calls_record import (S, SID, _models_ready, make_session, mac_audio, needs_models,  # noqa: E402,F401
                               support, two_tracks, write_track)  # noqa: F401

from canongraph.calls import fastpass as FP, recording as REC, stt  # noqa: E402

SR = 16000


class FakeVad:
    """Speech = |x| > 0.1; a piece ends after 0.45 s of quiet; fed window by window like VadRun."""
    WIN = 512

    def __init__(self, base=0):
        self.base, self.fed = base, 0
        self.carry = np.zeros(0, dtype=np.float32)
        self.start = None
        self.last_speech = None
        self.quiet = 0
        self.out = []

    def _window(self, w, at):
        if float(np.abs(w).max()) > 0.1:
            if self.start is None:
                self.start = at
            self.last_speech, self.quiet = at + len(w), 0
        elif self.start is not None:
            self.quiet += len(w)
            if self.quiet >= int(0.45 * SR):
                self.out.append((self.base + self.start, self.base + self.last_speech))
                self.start = None

    def feed(self, x, cancel=None):
        if cancel is not None and cancel.is_set():
            raise stt.Cancelled()
        x = np.concatenate([self.carry, x])
        n = len(x) // self.WIN * self.WIN
        for i in range(0, n, self.WIN):
            self._window(x[i:i + self.WIN], self.fed + i)
        self.fed += n
        self.carry = x[n:]
        out, self.out = self.out, []
        return out

    def flush(self):
        if len(self.carry):
            self._window(self.carry, self.fed)
            self.fed += len(self.carry)
            self.carry = np.zeros(0, dtype=np.float32)
        if self.start is not None:
            self.out.append((self.base + self.start, self.base + self.last_speech))
            self.start = None
        out, self.out = self.out, []
        return out


class FakeRec:
    def vad_run(self, base=0):
        return FakeVad(base)

    def decode_pieces(self, x, pieces, cancel=None, progress=None):
        pad = int(stt.PAD_S * SR)
        # the "text" is how many loud samples the decoder was given: proves the piece's audio is whole
        return [stt.SttSegment(a / SR, b / SR, f"n{int((np.abs(x[max(0, a - pad):b + pad]) > 0.1).sum()) // 1000}",
                               [(a / SR, "w")]) for a, b in pieces]


def tone(n):
    return (0.5 * np.sin(np.arange(n) * 0.3)).astype(np.float32)


def track_with(spans, total_s):
    x = np.zeros(int(total_s * SR), dtype=np.float32)
    for a, b in spans:
        x[int(a * SR):int(b * SR)] = tone(int(b * SR) - int(a * SR))
    return x


def run_live(d, upto_chunks, chunk_secs=15, fp=None):
    """Advance as if only `upto_chunks` chunks had closed (the rest are not on disk yet)."""
    fp = fp or FP.FastPass(d, chunk_secs)
    fp.step(FakeRec(), {})
    return fp


SPANS = [(1.0, 4.0), (13.0, 19.0), (28.0, 31.0), (44.0, 47.5), (52.0, 58.0)]   # 13-19 crosses 15; 28-31 crosses 30


def reference(x):
    """One pass over the finished track: the answer the incremental pass must reproduce."""
    v = FakeVad()
    pieces = v.feed(x) + v.flush()
    return [(a / SR, b / SR, t.text) for (a, b), t in zip(pieces, FakeRec().decode_pieces(x, pieces))]


def segs_of(fp, track):
    return [(round(s.start_s, 3), round(s.end_s, 3), s.text) for s in fp.tracks[track].segs]


@pytest.fixture()
def sess(support):
    x = track_with(SPANS, 60)
    d = make_session(SID, "recording", mic=x, system=np.zeros_like(x))
    return d, x


def test_a_word_across_a_chunk_edge_is_whole_and_said_once(sess):
    d, x = sess
    fp = FP.FastPass(d, 15)
    # closed chunks only (the last is a .part while recording): 1..3 closed, 4 open
    fp.step(FakeRec(), {})
    fp.advance_track(FakeRec(), "mic", final=True)
    want = [(round(a, 3), round(b, 3), t) for a, b, t in reference(x)]
    assert segs_of(fp, "mic") == want
    assert len(set(segs_of(fp, "mic"))) == len(SPANS)


def test_chunks_arriving_one_at_a_time_give_the_single_pass_answer(support):
    x = track_with(SPANS, 60)
    d = make_session(SID, "recording")
    fp = FP.FastPass(d, 15)
    rec = FakeRec()
    per = 15 * SR
    pcm = (np.clip(x, -1, 1) * 32767).astype("<i2")
    from test_calls_record import _wav
    for k in range(4):
        _wav(d / "mic" / f"{k + 1:06d}.wav", pcm[k * per:(k + 1) * per])
        _wav(d / "system" / f"{k + 1:06d}.wav", np.zeros(per, dtype="<i2"))
        fp.step(rec, {})
        # after each chunk what is settled never changes later (no rewriting, no duplicates)
    got = segs_of(fp, "mic")
    fp.advance_track(rec, "mic", final=True)
    assert segs_of(fp, "mic")[:len(got)] == got
    assert segs_of(fp, "mic") == [(round(a, 3), round(b, 3), t) for a, b, t in reference(x)]


def test_a_piece_waits_for_its_trailing_audio_before_it_is_decoded(support):
    x = track_with([(2.0, 5.0)], 15)
    d = make_session(SID, "recording", mic=x, system=np.zeros_like(x))
    fp = FP.FastPass(d, 15)
    fp.step(FakeRec(), {})
    assert segs_of(fp, "mic") == []          # chunk 1 is a .part: nothing is closed, nothing settled
    fp.advance_track(FakeRec(), "mic", final=True)
    assert len(fp.tracks["mic"].segs) == 1


def test_a_crash_and_resume_gives_the_same_transcript(support):
    x = track_with(SPANS, 60)
    pcm = (np.clip(x, -1, 1) * 32767).astype("<i2")
    from test_calls_record import _wav
    d = make_session(SID, "recording")
    per = 15 * SR
    fp = FP.FastPass(d, 15)
    for k in range(2):
        _wav(d / "mic" / f"{k + 1:06d}.wav", pcm[k * per:(k + 1) * per])
        _wav(d / "system" / f"{k + 1:06d}.wav", np.zeros(per, dtype="<i2"))
        fp.step(FakeRec(), {})
    fp.save()
    del fp                                    # the engine dies; a new process reads fast.json
    for k in range(2, 4):
        _wav(d / "mic" / f"{k + 1:06d}.wav", pcm[k * per:(k + 1) * per])
        _wav(d / "system" / f"{k + 1:06d}.wav", np.zeros(per, dtype="<i2"))
    fp2 = FP.FastPass.load(d, 15)
    assert fp2.tracks["mic"].segs                       # what was settled survived
    fp2.advance_track(FakeRec(), "mic", final=True)
    assert segs_of(fp2, "mic") == [(round(a, 3), round(b, 3), t) for a, b, t in reference(x)]


def test_work_from_other_code_or_settings_is_ignored(sess):
    d, _x = sess
    fp = FP.FastPass(d, 15)
    fp.advance_track(FakeRec(), "mic", final=True)
    fp.save()
    assert FP.FastPass.load(d, 15).tracks["mic"].segs
    assert not FP.FastPass.load(d, 10).tracks["mic"].segs            # chunk size changed
    o = json.loads((d / FP.FILE).read_text())
    o["algo"] = FP.ALGO - 1
    (d / FP.FILE).write_text(json.dumps(o))
    assert not FP.FastPass.load(d, 15).tracks["mic"].segs
    (d / FP.FILE).write_text("{not json")
    assert not FP.FastPass.load(d, 15).tracks["mic"].segs


def test_a_gap_in_the_chunks_is_silence_not_a_shift(support):
    x = track_with([(1.0, 3.0), (31.0, 33.0)], 45)
    d = make_session(SID, "stopped", mic=x, system=np.zeros_like(x))
    os.remove(d / "mic" / "000002.wav")                    # chunk 2 was never written
    fp = FP.FastPass(d, 15)
    fp.advance_track(FakeRec(), "mic", final=True)
    got = segs_of(fp, "mic")
    assert [round(a) for a, _b, _t in got] == [1, 31]


def test_behind_counts_only_what_live_has_not_scanned(sess):
    d, _x = sess
    fp = FP.FastPass(d, 15)
    full = fp.behind_s()
    assert full == pytest.approx(120.0, abs=1)               # both tracks, 60 s each
    fp.step(FakeRec(), {})
    assert fp.behind_s() < full
    fp.advance_track(FakeRec(), "mic", final=True)
    fp.advance_track(FakeRec(), "system", final=True)
    assert fp.behind_s() == 0


# ── voices across windows: only a re-labelling ───────────────────────────────────────────────

def _unit(i, n=8):
    v = np.zeros(n, dtype=np.float32)
    v[i] = 1.0
    return v


def test_the_same_voice_in_two_windows_is_one_speaker_and_another_voice_is_another():
    a1, a2, b1 = _unit(0), _unit(0) + 0.1 * _unit(1), _unit(2)
    ids = [(0, "0"), (0, "1"), (1, "0"), (1, "1")]
    got = FP.cluster_voices(ids, [a1, b1, b1 * 1.0, a2], [10, 10, 10, 10], 0.55)
    assert got[(0, "0")] == got[(1, "1")] and got[(0, "1")] == got[(1, "0")]
    assert got[(0, "0")] != got[(0, "1")]
    assert got[(0, "0")] == 0                              # numbered by first appearance


def test_two_voices_a_window_told_apart_merge_only_when_plainly_one_voice():
    close = [_unit(0), _unit(0) + 0.3 * _unit(1)]          # cosine ~0.96: one person split by the window
    assert len(set(FP.cluster_voices([(0, "0"), (0, "1")], close, [5, 5], 0.55).values())) == 1
    apart = [_unit(0), _unit(0) + 1.5 * _unit(1)]          # cosine ~0.55: two people
    assert len(set(FP.cluster_voices([(0, "0"), (0, "1")], apart, [5, 5], 0.4).values())) == 2


def test_turns_are_relabelled_not_retimed():
    fp = FP.FastPass(Path("/nonexistent"), 15)
    fp.windows = [
        {"turns": [[0.0, 4.0, 0], [4.5, 9.0, 1]], "voices": {"0": {"emb": _unit(0).tolist(), "secs": 4},
                                                              "1": {"emb": _unit(1).tolist(), "secs": 4}}},
        {"turns": [[90.0, 95.0, 0]], "voices": {"0": {"emb": _unit(1).tolist(), "secs": 5}}}]
    t = fp.turns()
    assert [(r.start_s, r.end_s, r.speaker) for r in t] == [(0.0, 4.0, 0), (4.5, 9.0, 1), (90.0, 95.0, 1)]


# ── which path Stop takes ────────────────────────────────────────────────────────────────────

def test_stop_uses_the_live_work_and_falls_back_to_the_full_pass_without_it(sess, monkeypatch):
    d, _x = sess
    REC.set_state(SID, "stopped")
    called = []
    monkeypatch.setattr(REC, "_build_full", lambda *a, **k: called.append("full") or "FULL")
    monkeypatch.setattr(REC, "_build_fast", lambda *a, **k: called.append("fast") or "FAST")
    assert REC.build_transcript(SID) == "FULL"             # nothing was done live
    fp = FP.FastPass(d, 15)
    fp.advance_track(FakeRec(), "mic", final=True)
    fp.advance_track(FakeRec(), "system", final=True)
    fp.save()
    assert REC.build_transcript(SID) == "FAST"             # all of it was
    o = json.loads((d / FP.FILE).read_text())
    for tk in o["tracks"].values():
        tk["scanned"] = 0                                   # live covered less than half
    (d / FP.FILE).write_text(json.dumps(o))
    assert REC.build_transcript(SID) == "FULL"
    monkeypatch.setenv("CG_FASTCALLS", "0")                 # the escape hatch
    fp.save()
    assert REC.build_transcript(SID) == "FULL"
    assert called == ["full", "fast", "full", "full"]


def test_removing_the_audio_removes_the_kept_work_too(sess):
    d, _x = sess
    FP.FastPass(d, 15).save()
    REC.remove_audio(SID)
    assert not (d / FP.FILE).exists() and not (d / "mic").exists()


# ── the real models ──────────────────────────────────────────────────────────────────────────

@mac_audio
@needs_models
def test_the_live_pass_reproduces_the_full_pass_with_real_models(support, two_tracks):
    d = make_session(SID, "stopped", mic=two_tracks["mic"], system=two_tracks["system"])
    rec = stt.Recognizer()
    fp = FP.FastPass(d, 15)
    for t in ("mic", "system"):
        fp.advance_track(rec, t, final=True)
    for t, key in (("mic", "mic"), ("system", "system")):
        full = rec.transcribe(REC.load_track(d, t, 15))
        assert [(round(s.start_s, 2), s.text) for s in full] == \
               [(round(s.start_s, 2), s.text) for s in fp.tracks[key].segs]
    rec.close()


@mac_audio
@needs_models
def test_a_call_recorded_with_live_work_is_finished_from_it(S, two_tracks, monkeypatch):
    """Record (live pass runs), Stop, finish: the job assembles from the kept work — the full
    re-transcription must not run — and the call is the same as before: both people, their words."""
    import time
    from canongraph.calls import jobs, service as SV, sttmodels as M
    M.save_settings(enabled=True)
    make_session(SID, "recording", mic=two_tracks["mic"], system=two_tracks["system"])
    out = REC.live_sync(SID)
    t0 = time.time()
    while time.time() - t0 < 120:
        out = REC.live_sync(SID)
        if out["state"] == "running" and out["behind_chunks"] == 0 and out["segments"]:
            break
        time.sleep(0.5)
    assert out["segments"]
    REC.set_state(SID, "stopped")                    # Stop: the open chunk closes
    d = REC.root() / SID
    for tr in ("mic", "system"):
        for p in (d / tr).glob("*.wav.part"):
            os.replace(p, str(p)[:-5])
    monkeypatch.setattr(REC, "_build_full", lambda *a, **k: pytest.fail("the full pass ran"))
    r = REC.finish(S, SID)
    assert jobs.wait_idle(300)
    j = jobs.get(r["job"]["id"])
    assert j["state"] == "done", j
    got = SV.get_call(S, j["doc_id"], max_turns=50)
    assert {l["speaker"] for l in got["lines"]} == {"Priya Rao", "Dana Kline"}
    words = " ".join(l["text"] for l in got["lines"]).lower()
    for phrase in ("gross churn", "pricing plan", "cohort analysis"):
        assert phrase in words


def test_a_cancel_mid_step_loses_no_piece_and_feeds_no_audio_twice(sess):
    d, x = sess
    import threading
    fp = FP.FastPass(d, 15)

    class Boom(FakeRec):
        n = 0

        def decode_pieces(self, x, pieces, cancel=None, progress=None):
            Boom.n += 1
            if Boom.n == 1:
                raise stt.Cancelled()
            return super().decode_pieces(x, pieces, cancel, progress)
    with pytest.raises(stt.Cancelled):
        fp.advance_track(Boom(), "mic", final=True)
    fp.advance_track(Boom(), "mic", final=True)              # the next step picks up where it was
    assert segs_of(fp, "mic") == [(round(a, 3), round(b, 3), t) for a, b, t in reference(x)]
    ev = threading.Event()
    ev.set()
    fp2 = FP.FastPass(d, 15)
    with pytest.raises(stt.Cancelled):
        fp2.advance_track(FakeRec(), "mic", final=True, cancel=ev)
