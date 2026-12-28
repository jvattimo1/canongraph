"""cg179 — Reading never starts by itself while a call is being recorded or transcribed.

2 Dec 2026: two automatic reads of a large project ran during a live call recording.
"""
import json
import os
import time

import pytest

from canongraph import reading as RD
from canongraph.calls import jobs, recording as REC

SID = "20260914-140305-a1b2c3"


@pytest.fixture()
def support(tmp_path, monkeypatch):
    monkeypatch.setenv("CG_SUPPORT_DIR", str(tmp_path / "support"))
    monkeypatch.setenv("CG_CALL_QUEUE_DIR", str(tmp_path / "support" / "call-queue"))
    jobs.reset()
    yield tmp_path
    jobs.reset()


def session(state, age_s=0.0, sid=SID):
    d = REC.root() / sid
    (d / "mic").mkdir(parents=True, exist_ok=True)
    (d / "session.json").write_text(json.dumps({"id": sid, "state": state}), encoding="utf-8")
    chunk = d / "mic" / "000001.wav.part"
    chunk.write_bytes(b"RIFF")
    t = time.time() - age_s
    os.utime(chunk, (t, t))
    os.utime(d / "session.json", (t, t))
    return d


def test_no_recordings_folder_is_no_call(support):
    assert REC.call_in_progress() is False


@pytest.mark.parametrize("state,age,want", [
    ("recording", 5, True),                       # audio written five seconds ago
    ("recording", REC.LIVE_FRESH_S + 60, False),  # left behind by a crash: nothing is being written
    ("paused", 600, True),                        # paused ten minutes ago: the call is still on
    ("paused", REC.PAUSED_FRESH_S + 60, False),
    ("stopped", 5, False),
    ("done", 5, False),
])
def test_a_call_is_in_progress_only_while_its_recording_is_alive(support, state, age, want):
    session(state, age)
    assert REC.call_in_progress() is want


def test_a_transcript_being_made_counts_as_a_call_in_progress(support, monkeypatch):
    session("stopped")
    monkeypatch.setattr(jobs, "jobs", lambda: [{"state": "done"}, {"state": "transcribing"}])
    assert REC.call_in_progress() is True
    monkeypatch.setattr(jobs, "jobs", lambda: [{"state": "done"}, {"state": "to_sort"}])
    assert REC.call_in_progress() is False


def test_an_automatic_read_waits_for_the_call_and_is_still_due_after_it(support, monkeypatch):
    class S:                                      # only what due() touches before the call check
        @staticmethod
        def _store():
            return object()
    monkeypatch.setattr(RD, "settings", lambda s: {"engine": "claude", "auto": True})
    monkeypatch.setattr("canongraph.glossary._sig", lambda store: "sig-1")
    monkeypatch.setattr(RD, "_backing_off", lambda s, now: False)
    monkeypatch.setattr(RD, "_covered", lambda s: {})
    monkeypatch.setattr(RD, "_mapped", lambda s: {})
    monkeypatch.setattr(RD, "_now_docs", lambda s: {"d1": "h1", "d2": "h2"})   # two unread documents
    RD._WATCH.clear()
    RD._STATE.pop("running", None)
    t = 1000.0
    assert RD.due(S, now=t) is False                              # the quiet clock starts
    d = session("recording", 5)
    assert RD.due(S, now=t + RD.QUIET_S + 1) is False             # quiet long enough, but a call is on
    assert RD.due(S, now=t + RD.QUIET_S + 61) is False            # and at the next poll
    (d / "session.json").write_text(json.dumps({"id": SID, "state": "done"}), encoding="utf-8")
    assert RD.due(S, now=t + RD.QUIET_S + 121) is True            # the call is over: the read is due
    RD._WATCH.clear()


def test_the_suite_never_looks_at_the_persons_own_recordings():
    assert "Application Support" not in str(REC.root())
