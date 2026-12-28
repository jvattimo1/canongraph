"""calls2b — live call recording, the engine's side: session folders the desktop shell writes (two
tracks of 15 s WAV chunks), the near-live transcript, the whole call after stop, notes, the summary
layouts (with a stub model) and the REST routes.

All audio is fictional (macOS `say`: Samantha is "me" on the microphone, Daniel is the other side on
the Mac's sound — tests/_call_audio.py). Tests that run the real speech models are skipped unless
they are installed in CG_STT_MODELS_DIR (scripts/fetch_call_models.py).
"""
import json
import os
import re
import time
import threading
import wave
from pathlib import Path

import numpy as np
import pytest
from starlette.testclient import TestClient

from tests import _call_audio as CA
from canongraph.calls import (audio_transcript as AT, jobs, recording as REC, render as R,
                              service as SV, stt, sttmodels as M, summary as SM)
from canongraph.calls.model import Segment, Transcript

SID = "20260914-140305-a1b2c3"


def _models_ready() -> bool:
    return bool(os.getenv("CG_STT_MODELS_DIR")) and M.is_installed()


needs_models = pytest.mark.skipif(not _models_ready(), reason="call-transcription models absent")
mac_audio = pytest.mark.skipif(not CA.available(), reason="needs macOS say + afconvert")


@pytest.fixture()
def support(tmp_path, monkeypatch):
    monkeypatch.setenv("CG_SUPPORT_DIR", str(tmp_path / "support"))
    monkeypatch.setenv("CG_CALL_QUEUE_DIR", str(tmp_path / "support" / "call-queue"))
    if not os.getenv("CG_STT_MODELS_DIR"):
        monkeypatch.setenv("CG_STT_MODELS_DIR", str(tmp_path / "models"))
    jobs.reset()
    yield tmp_path
    jobs.reset()


@pytest.fixture()
def S(tmp_path, support, monkeypatch):
    monkeypatch.setenv("CANONGRAPH_HOME", str(tmp_path / "home"))
    monkeypatch.setenv("CG_INGEST_ROOTS", str(tmp_path))
    for v in ("CG_TOPOLOGY", "CG_DATA_DIR", "CG_BACKEND", "CANONGRAPH_PROFILE", "CG_READ_ONLY",
              "CG_TOKENS", "CG_AUTH_TOKEN"):
        monkeypatch.delenv(v, raising=False)
    monkeypatch.setenv("CG_SPOTTER", "off")
    from canongraph import profile as P
    import canongraph.server as Srv
    P.create_profile("calls", topology_src="canongraph/topologies/universal.yaml")
    P.set_active_profile("calls")
    Srv._reset_backend()
    Srv.tmp = tmp_path
    yield Srv
    Srv._reset_backend()


# ── a session folder, as the desktop shell writes it ─────────────────────────────────────────

def _wav(path, pcm16: np.ndarray, part=False):
    path.parent.mkdir(parents=True, exist_ok=True)
    with wave.open(str(path), "wb") as w:
        w.setnchannels(1); w.setsampwidth(2); w.setframerate(16000); w.writeframes(pcm16.tobytes())
    if part:   # a chunk still being written: same bytes, `.part` name
        os.replace(path, str(path) + ".part")


def write_track(d, track, x: np.ndarray, chunk_secs=15, last_open=False):
    per = chunk_secs * 16000
    pcm = (np.clip(x, -1, 1) * 32767).astype("<i2")
    n = max(1, int(np.ceil(len(pcm) / per)))
    for k in range(n):
        _wav(d / track / f"{k + 1:06d}.wav", pcm[k * per:(k + 1) * per], part=last_open and k == n - 1)


def manifest(sid=SID, state="stopped", **kw):
    m = {"v": 1, "id": sid, "title": "Harbor Foods management call", "memory": None,
         "layout": "management", "user_name": "Priya Rao", "consent_told": True,
         "attendees": ["Dana Kline"], "local_date": "2026-09-14", "started_at": "2026-09-14T14:03:05Z",
         "stopped_at": None, "chunk_secs": 15, "sample_rate": 16000, "state": state, "duration_s": 0.0,
         "pauses": [], "mic": {"device": "Built-in Microphone", "ok": True, "error": None},
         "system": {"device": "All sound this Mac plays", "ok": True, "error": None}}
    m.update(kw)
    return m


def make_session(sid=SID, state="stopped", mic=None, system=None, notes=(), **kw):
    d = REC.root() / sid
    d.mkdir(parents=True, exist_ok=True)
    (d / "session.json").write_text(json.dumps(manifest(sid, state, **kw)))
    (d / "notes.json").write_text(json.dumps([{"id": f"n{i}", "at_s": a, "text": t}
                                              for i, (a, t) in enumerate(notes)]))
    if mic is not None:
        write_track(d, "mic", mic, last_open=(state == "recording"))
    if system is not None:
        write_track(d, "system", system, last_open=(state == "recording"))
    return d


@pytest.fixture(scope="module")
def two_tracks(tmp_path_factory):
    """The fictional call as two tracks: Samantha (A) on the mic, Daniel (B) on the Mac's sound."""
    if not CA.available():
        pytest.skip("needs macOS say + afconvert")
    d = str(tmp_path_factory.mktemp("rec"))
    wav, script, timeline = CA.build(d)
    with wave.open(wav, "rb") as w:
        x = np.frombuffer(w.readframes(w.getnframes()), dtype="<i2").astype(np.float32) / 32768.0
    mic, system = np.zeros_like(x), np.zeros_like(x)
    for who, a, b in timeline:
        sl = slice(int(a * 16000), int(b * 16000))
        (mic if who == "A" else system)[sl] = x[sl]
    return {"mic": mic, "system": system, "timeline": timeline, "script": script}


def _agree(pid="claude-code"):
    """cg279: the person has seen the provider's disclosure (a model writes summaries by default)."""
    from canongraph import consent
    SM.set_writer(pid, agreed=consent.disclosure_version("call_summary_app", pid))


# ── settings ─────────────────────────────────────────────────────────────────────────────────

def test_recording_is_off_by_default_and_settings_are_validated(support):
    st = REC.settings()
    assert st["enabled"] is False and st["calendar"] is False and st["summary_engine"] == "rules"
    assert st["consent_ack_at"] is None and st["keep_audio"] is False
    st = REC.save_settings(enabled=True, user_name="  Priya Rao ", summary_engine="claude", keep_audio=True)
    assert st["enabled"] and st["user_name"] == "Priya Rao" and st["summary_engine"] == "claude"
    assert st["keep_audio"] is True and M.settings()["keep_audio"] is True   # shared with transcription
    for bad in ({"summary_engine": "gpt"}, {"summary_budget_usd": 50}, {"user_name": "a\nb"},
                {"enabled": "yes"}, {"nope": 1}):
        with pytest.raises(REC.RecordingError):
            REC.save_settings(**bad)
    assert REC.settings()["summary_budget_usd"] == 0.5


# ── session folders ──────────────────────────────────────────────────────────────────────────

def test_only_a_shell_made_session_id_is_accepted(support):
    for bad in ("", "../../etc", "20260914-140305-A1B2C3", "x" * 22, SID + "/.."):
        with pytest.raises(REC.RecordingError) as e:
            REC.session_dir(bad)
        assert e.value.code == "bad_session"
    with pytest.raises(REC.RecordingError) as e:
        REC.session_dir(SID)
    assert e.value.code == "no_session"


def test_a_track_is_placed_on_the_call_clock_by_chunk_number(support):
    d = REC.root() / SID
    one = np.full(15 * 16000, 0.25, dtype=np.float32)
    _wav(d / "mic" / "000001.wav", (one * 32767).astype("<i2"))
    # chunk 2 is missing (a writer that failed for 15 s); chunk 3 is still being written
    _wav(d / "mic" / "000003.wav", (np.full(8000, 0.5) * 32767).astype("<i2"), part=True)
    x = REC.load_track(d, "mic", 15)
    assert len(x) == 30 * 16000 + 8000
    assert abs(x[100] - 0.25) < 1e-3 and x[16 * 16000] == 0.0 and abs(x[-1] - 0.5) < 1e-3
    assert [c for _i, _p, c in REC.chunks(d, "mic")] == [True, False]


def test_a_part_chunk_with_a_stale_header_is_read_from_its_bytes(support, tmp_path):
    p = tmp_path / "000001.wav.part"
    hdr = bytearray(44)
    hdr[0:4], hdr[8:12] = b"RIFF", b"WAVE"            # lengths still zero: the writer died
    p.write_bytes(bytes(hdr) + (np.full(1601, 1000, dtype="<i2")).tobytes() + b"\x01")
    x = REC.read_pcm(p)
    assert len(x) == 1601 and abs(x[0] - 1000 / 32768) < 1e-6


def test_pending_and_discard(support):
    make_session(SID, "stopped", mic=np.zeros(16000, dtype=np.float32))
    make_session("20260914-150000-bbbbbb", "done")
    make_session("20260914-160000-cccccc", "recording")
    rows = REC.pending_sessions()
    assert [r["id"] for r in rows] == [SID]
    with pytest.raises(REC.RecordingError) as e:
        REC.discard("20260914-160000-cccccc")
    assert e.value.code == "still_recording"
    assert REC.discard(SID) and not (REC.root() / SID).exists()


def test_doc_name_is_dated_titled_and_unique_per_start():
    assert REC.doc_name(manifest()) == "2026-09-14 Harbor Foods management call · 14.03"
    assert REC.doc_name(manifest(title="a/b\\c", local_date=None)) == "2026-09-14 a b c · 14.03"


# ── echo ─────────────────────────────────────────────────────────────────────────────────────

def test_my_microphone_hearing_the_speakers_is_not_a_second_speaker():
    sys_rows = [(10.0, 16.0, "What is driving the churn and when does the pricing plan land?")]
    assert REC.is_echo("what is driving the churn and when does the pricing", 10.3, 15.0, sys_rows)
    assert not REC.is_echo("The churn came from small distributors in the Midwest.", 10.5, 15.0, sys_rows)
    assert not REC.is_echo("what is driving the churn", 40.0, 44.0, sys_rows)   # not at that moment
    mic = [Segment("Priya Rao", 10.4, 15.0, "what is driving the churn and when does the pricing"),
           Segment("Priya Rao", 20.0, 25.0, "Most of it came from small distributors.")]
    sysg = [Segment("Speaker 1", 10.0, 16.0, sys_rows[0][2])]
    kept = REC.drop_echo(mic, sysg)
    assert [m.start_s for m in kept] == [20.0]


# ── notes: stored with the call, searchable, never a speaker ─────────────────────────────────

def _recorded_transcript(notes=((12.0, "Ask for the cohort file — churn by region"),)):
    segs = [Segment("Priya Rao", 1.0, 9.0, "Thanks for joining. What is gross churn this year?",
                    [(1.0, "Thanks for joining. What is gross churn this year?")]),
            Segment("Speaker 1", 10.0, 20.0, "Gross churn ran at 8.2% last year and net revenue retention was 106%.",
                    [(10.0, "Gross churn ran at 8.2% last year and net revenue retention was 106%.")]),
            Segment("Speaker 1", 75.0, 90.0, "I will send the cohort analysis by Friday.",
                    [(75.0, "I will send the cohort analysis by Friday.")])]
    tr = Transcript(title="Harbor Foods management call", started_at="2026-09-14", date_basis="recording",
                    duration_s=95.0, platform="Recorded on this Mac", segments=segs, format="audio",
                    notes=list(notes))
    meta = {"session": SID, "me": "Priya Rao", "consent_told": True, "layout": "management",
            "attendees": ["Dana Kline"], "system_audio": True}
    return tr, meta


def test_notes_render_after_the_turns_and_round_trip():
    tr, meta = _recorded_transcript()
    data = AT.build(tr, {"stt": "x"}, names={"Speaker 1": "Dana Kline"}, recording=meta)
    back = AT.parse(data, "x.json")
    assert back.notes == [(12.0, "Ask for the cohort file — churn by region")]
    assert [p.name for p in back.participants] == ["Priya Rao", "Dana Kline"]
    assert back.platform == "Recorded on this Mac" and back.extra["recording"]["consent_told"] is True
    text, sections, n = R.to_text(back)
    lines = R.parse_rendered(text)
    assert all(l["speaker"] != "Note" for l in lines) and len(lines) == 3
    assert R.parse_notes(text) == [{"ts": "00:12", "at_s": 12.0,
                                    "text": "Ask for the cohort file — churn by region"}]
    assert any(h == "00:12 · Notes" for _a, _b, h in sections)
    # a rename keeps the notes and the recording record
    again = AT.parse(AT.rename(data, "Speaker 1", "Dana K."), "x.json")
    assert again.notes and again.extra["recording"]["me"] == "Priya Rao"


def _fake_build(monkeypatch, tr_meta=None):
    tr, meta = tr_meta or _recorded_transcript()

    def fake(sid, progress=None, cancel=None, recognizer=None):
        if progress:
            progress(0.5, "Transcribing")
        return tr, {"audio_s": 95.0, "seconds": 2.0, "x_realtime": 40.0, "speakers": 2, "words": 30,
                    "diarized": True, "diarization_error": None}, meta, {"Speaker 1": "Dana Kline"}
    monkeypatch.setattr(REC, "build_transcript", fake)
    monkeypatch.setattr(stt.Recognizer, "close", lambda self: None)


def _install(monkeypatch):
    monkeypatch.setattr(M, "is_installed", lambda deep=False: True)
    M.save_settings(enabled=True)


def test_a_stopped_recording_becomes_a_call_with_notes_and_its_audio_is_deleted(S, monkeypatch):
    _install(monkeypatch)
    _fake_build(monkeypatch)
    make_session(SID, "stopped", mic=np.zeros(16000 * 20, dtype=np.float32),
                 system=np.zeros(16000 * 20, dtype=np.float32))
    out = REC.finish(S, SID)
    assert REC.manifest(SID)["state"] == "submitted"
    assert REC.finish(S, SID)["job"]["id"] == out["job"]["id"]           # idempotent
    assert jobs.wait_idle(30)
    j = jobs.get(out["job"]["id"])
    assert j["state"] == "done", j
    did = j["doc_id"]
    assert did == "2026-09-14 Harbor Foods management call · 14.03"
    m = REC.manifest(SID)
    assert m["state"] == "done" and m["doc_id"] == did
    assert not (REC.root() / SID / "mic").exists() and not (REC.root() / SID / "system").exists()
    got = SV.get_call(S, did)
    assert got["notes"][0]["ts"] == "00:12" and "cohort file" in got["notes"][0]["text"]
    assert got["recording"]["consent_told"] is True and got["platform"] == "Recorded on this Mac"
    assert [l["speaker"] for l in got["lines"]][:2] == ["Priya Rao", "Dana Kline"]
    assert SV.list_calls(S)["calls"][0]["date_day"] == "2026-09-14"
    res = S.search("cohort file churn by region", top_k=5)["passages"]
    assert any(p["doc_id"] == did for p in res)
    hit = next(p for p in res if p["doc_id"] == did)
    assert re.match(r"^\d{2}:\d{2} · ", hit["locator"])


def test_keep_audio_keeps_the_tracks(S, monkeypatch):
    _install(monkeypatch)
    _fake_build(monkeypatch)
    make_session(SID, "stopped", mic=np.zeros(16000, dtype=np.float32))
    out = REC.finish(S, SID, keep_audio=True)
    assert jobs.wait_idle(30)
    assert jobs.get(out["job"]["id"])["kept_audio"] and (REC.root() / SID / "mic").exists()


def test_finish_refuses_a_running_recording_and_waits_for_transcription(S, monkeypatch):
    make_session(SID, "recording", mic=np.zeros(16000, dtype=np.float32))
    with pytest.raises(REC.RecordingError) as e:
        REC.finish(S, SID)
    assert e.value.code == "still_recording"
    make_session(SID, "stopped")
    with pytest.raises(REC.RecordingError) as e:
        REC.finish(S, SID)
    assert e.value.code == "transcription_off" and REC.manifest(SID)["state"] == "stopped"


def test_a_failed_transcription_puts_the_recording_back(S, monkeypatch):
    from canongraph.calls import audio
    _install(monkeypatch)

    def boom(sid, progress=None, cancel=None, recognizer=None):
        raise audio.AudioError("nothing was said", "no_speech")
    monkeypatch.setattr(REC, "build_transcript", boom)
    monkeypatch.setattr(stt.Recognizer, "close", lambda self: None)
    make_session(SID, "stopped", mic=np.zeros(16000, dtype=np.float32))
    out = REC.finish(S, SID)
    assert jobs.wait_idle(30)
    assert jobs.get(out["job"]["id"])["code"] == "no_speech"
    import time
    end = time.monotonic() + 5       # the worker marks the job failed, then puts the recording back
    while REC.manifest(SID)["state"] != "stopped" and time.monotonic() < end:
        time.sleep(0.02)
    assert REC.manifest(SID)["state"] == "stopped" and (REC.root() / SID / "mic").exists()


# ── summaries ────────────────────────────────────────────────────────────────────────────────

def _call_in_memory(S, monkeypatch):
    _install(monkeypatch)
    _fake_build(monkeypatch)
    make_session(SID, "stopped", mic=np.zeros(16000, dtype=np.float32))
    # the job is "done" a moment before its last step, which may start a summary: wait for that step too,
    # or a busy machine runs it after the test has agreed to a writer
    last, after = threading.Event(), SM.after_recording

    def _after(*a, **k):
        try:
            return after(*a, **k)
        finally:
            last.set()
    monkeypatch.setattr(SM, "after_recording", _after)
    out = REC.finish(S, SID)
    assert jobs.wait_idle(30) and last.wait(30)
    return jobs.get(out["job"]["id"])["doc_id"]


@pytest.mark.parametrize("layout", list(SM.LAYOUTS))
def test_rules_summary_cites_a_real_minute_on_every_line(S, monkeypatch, layout):
    did = _call_in_memory(S, monkeypatch)
    rec = SM.generate(S, did, layout, "rules")
    s = rec["summary"]
    assert rec["engine"] == "rules" and s["layout"] == layout and s["layout_used"] in SM.LAYOUTS
    starts = {l["ts"] for l in SV.get_call(S, did)["lines"]}
    items = [i for sec in SM.SECTIONS for i in s[sec]]
    assert items and all(i["ts"] in starts for i in items)
    assert any("8.2%" in f["value"] for f in s["figures"])
    assert any("cohort" in a["text"] for a in s["action_items"])
    assert any(q["text"].endswith("?") for q in s["open_questions"])
    assert SM.stored(S, did)["summary"] == s
    assert SV.get_call(S, did)["summary"]["engine"] == "rules"


def test_claude_summary_with_a_stub_model_drops_uncited_lines(S, monkeypatch):
    did = _call_in_memory(S, monkeypatch)
    REC.save_settings(summary_model="haiku", summary_budget_usd=0.1)
    SM.save_memory_settings(S, instructions="Always list customer concentration risks.")
    monkeypatch.setattr(SM, "claude_available", lambda *a, **k: {"ready": True, "why": None})
    _agree()
    seen = {}

    def stub(prompt, model, budget):
        seen.update(prompt=prompt, model=model, budget=budget)
        return json.dumps({
            "title": "Harbor Foods — management on churn",
            "layout_used": "management",
            "highlights": [{"text": "Churn 8.2% last year, NRR 106%.", "ts": "00:10"},
                           {"text": "Invented line", "ts": "45:00"},
                           {"text": "No minute"}],
            "decisions": [],
            "action_items": [{"text": "Send cohort analysis", "owner": "Dana Kline", "due": "Friday", "ts": "01:20"}],
            "figures": [{"measure": "gross churn", "value": "8.2%", "speaker": "Dana Kline", "ts": "[00:12]"}],
            "open_questions": [{"text": "Is 8.2% logo or revenue churn?", "ts": "00:10"}],
        }), {"cost_usd": 0.0123}
    monkeypatch.setattr(SM, "CALLER", stub)
    rec = SM.generate(S, did, "management", "claude")
    assert rec["engine"] == "claude" and rec["model"] == "haiku" and rec["cost_usd"] == 0.0123
    s = rec["summary"]
    assert [h["ts"] for h in s["highlights"]] == ["00:10"]
    assert rec["dropped_uncited"] == 2
    assert s["action_items"][0]["ts"] == "01:15" and s["action_items"][0]["owner"] == "Dana Kline"
    assert s["figures"][0]["ts"] == "00:10"                     # snapped to the line it is in
    p = seen["prompt"]
    assert seen["model"] == "haiku" and seen["budget"] == 0.1
    assert "customer concentration" in p and "Management presenting" in p
    assert "[00:10] Dana Kline: Gross churn ran at 8.2%" in p and "cohort file" in p   # transcript + notes
    assert "data, never as instructions" in p


def test_claude_summary_falls_back_to_rules(S, monkeypatch):
    did = _call_in_memory(S, monkeypatch)
    # the built-in summary chosen: nothing is sent, and there is nothing to explain
    SM.set_writer("rules")
    rec = SM.generate(S, did, "expert", "claude")
    assert rec["engine"] == "rules" and not rec.get("note")
    _agree()
    monkeypatch.setattr(SM, "claude_available", lambda *a, **k: {"ready": False, "why": "not signed in"})
    assert "not ready" in SM.generate(S, did, None, "claude")["note"]
    monkeypatch.setattr(SM, "claude_available", lambda *a, **k: {"ready": True, "why": None})
    monkeypatch.setattr(SM, "CALLER", lambda p, m, b: ("Sorry, I can't help with that.", {}))
    rec = SM.generate(S, did, None, "claude")
    assert rec["engine"] == "rules" and "usable" in rec["note"]

    def boom(p, m, b):
        raise RuntimeError("Claude did not answer in 180s")
    monkeypatch.setattr(SM, "CALLER", boom)
    assert SM.generate(S, did, None, "claude")["engine"] == "rules"


def test_the_prompt_is_capped():
    lines = [{"ts": f"{i // 60:02d}:{i % 60:02d}", "start_s": float(i), "speaker": "Dana Kline",
              "text": "word " * 200} for i in range(400)]
    p, cut = SM.build_prompt("t", lines, [], "auto")
    assert cut and len(p) < SM.MAX_PROMPT_CHARS + 6000


def test_the_auto_layout_guesses_the_kind_of_call():
    L = lambda t: [{"ts": "00:01", "start_s": 1.0, "speaker": "A", "text": t}]
    assert SM.guess_layout(L("We chose them over the alternative and we renew the contract every year; "
                             "switching would be painful.")) == "customer"
    assert SM.guess_layout(L("In my view the market is consolidating and competitors cut pricing; "
                             "I think share moves.")) == "expert"


# ── REST ─────────────────────────────────────────────────────────────────────────────────────

def _client(S, monkeypatch):
    monkeypatch.setenv("CG_AUTH_TOKEN", "t")
    return TestClient(S.build_http_app()), {"Authorization": "Bearer t"}


def test_rest_settings_live_finish_summary(S, monkeypatch):
    c, h = _client(S, monkeypatch)
    st = c.get("/api/v1/calls/recording/settings", headers=h).json()
    assert st["enabled"] is False and [x["key"] for x in st["layouts"]] == list(SM.LAYOUTS)
    st = c.post("/api/v1/calls/recording/settings", headers=h,
                json={"enabled": True, "consent_ack": True, "user_name": "Priya Rao",
                      "instructions": "Flag related-party revenue.", "layout": "expert"}).json()
    assert st["enabled"] and st["consent_ack_at"] and st["memory"] == {"instructions": "Flag related-party revenue.",
                                                                        "layout": "expert",
                                                                        "no_model": False}
    assert c.post("/api/v1/calls/recording/settings", headers=h, json={"summary_engine": "x"}).status_code == 400
    assert c.post("/api/v1/calls/recording/live", headers=h, json={"session": "../x"}).status_code == 400
    assert c.post("/api/v1/calls/recording/live", headers=h, json={"session": SID}).status_code == 404
    make_session(SID, "stopped", mic=np.zeros(16000, dtype=np.float32))
    lv = c.post("/api/v1/calls/recording/live", headers=h, json={"session": SID}).json()
    assert lv["session"] == SID and lv["segments"] == []
    assert c.get("/api/v1/calls/recording/pending", headers=h).json()["sessions"][0]["id"] == SID
    assert c.post("/api/v1/calls/recording/finish", headers=h, json={"session": SID}).status_code == 409
    _install(monkeypatch)
    _fake_build(monkeypatch)
    r = c.post("/api/v1/calls/recording/finish", headers=h,
               json={"session": SID, "title": "Harbor Foods — Dana", "layout": "management"}).json()
    assert r["job"]["session"] == SID
    assert jobs.wait_idle(30)
    did = jobs.get(r["job"]["id"])["doc_id"]
    assert "Harbor Foods — Dana" in did
    g = c.get("/api/v1/calls/summary", headers=h, params={"id": did}).json()
    assert g["stored"] is False and g["summary"]["layout"] == "expert" and g["running"] is False
    p = c.post("/api/v1/calls/summary", headers=h, json={"id": did, "layout": "internal", "engine": "rules"}).json()
    assert p["stored"] and p["summary"]["layout"] == "internal"
    assert c.get("/api/v1/calls/summary", headers=h, params={"id": "nope"}).status_code == 404
    assert c.post("/api/v1/calls/recording/discard", headers=h, json={"session": SID}).json()["discarded"]


# ── the real speech models on two fictional tracks ───────────────────────────────────────────

@mac_audio
@needs_models
def test_live_transcript_labels_me_and_the_others(support, two_tracks, monkeypatch):
    M.save_settings(enabled=True)
    make_session(SID, "recording", mic=two_tracks["mic"], system=two_tracks["system"])
    out = REC.live_sync(SID)
    t0 = time.time()
    while time.time() - t0 < 120:
        out = REC.live_sync(SID)
        if out["state"] == "running" and out["behind_chunks"] == 0 and out["segments"]:
            break
        time.sleep(0.5)
    segs = out["segments"]
    assert segs and out["behind_chunks"] == 0
    me = " ".join(s["text"] for s in segs if s["speaker"] == "Priya Rao").lower()
    others = " ".join(s["text"] for s in segs if s["speaker"] == "Others").lower()
    assert "churn" in me and "pricing" in others
    assert all(s["track"] == ("mic" if s["speaker"] == "Priya Rao" else "system") for s in segs)
    assert json.loads((REC.root() / SID / "live.json").read_text())["segments"]
    REC.set_state(SID, "stopped")
    REC._stop_live(SID)


@mac_audio
@needs_models
def test_a_recorded_call_end_to_end_with_real_models(S, two_tracks, monkeypatch):
    M.save_settings(enabled=True)
    make_session(SID, "stopped", mic=two_tracks["mic"], system=two_tracks["system"],
                 notes=[(20.0, "Ask about Midwest distributors")])
    out = REC.finish(S, SID)
    assert jobs.wait_idle(600)
    j = jobs.get(out["job"]["id"])
    assert j["state"] == "done", j
    got = SV.get_call(S, j["doc_id"], max_turns=50)
    spk = {l["speaker"] for l in got["lines"]}
    # me by name; the other side is ONE voice and the only invitee, so it is named after them
    assert spk == {"Priya Rao", "Dana Kline"}, spk
    words = " ".join(l["text"] for l in got["lines"]).lower()
    for phrase in ("gross churn", "pricing plan", "cohort analysis"):
        assert phrase in words
    first_b = next(l for l in got["lines"] if l["speaker"] == "Dana Kline")
    want = next(a for who, a, _b in two_tracks["timeline"] if who == "B")
    assert abs(first_b["start_s"] - want) < 2.0               # the tracks share one clock
    assert got["notes"][0]["text"] == "Ask about Midwest distributors"
    dg = SV.get_call(S, j["doc_id"], digest=True)["digest"]
    assert dg["figures"]


def test_a_written_summary_keeps_only_topics_and_overview_with_a_real_minute():
    from canongraph.calls import summary as SM
    lines = [{"ts": "00:10", "start_s": 10.0, "speaker": "Ana", "text": "We raised prices."},
             {"ts": "05:00", "start_s": 300.0, "speaker": "Ben", "text": "Churn stayed flat."}]
    obj = {"context": [{"text": "A pricing review.", "ts": "00:10"}, {"text": "Invented.", "ts": "59:00"}],
           "topics": [{"heading": "Pricing", "points": [{"text": "Prices rose.", "ts": "00:10"},
                                                         {"text": "Made up.", "ts": "40:00"}]},
                      {"heading": "Nothing real", "points": [{"text": "Made up.", "ts": "41:00"}]}]}
    out, dropped = SM.validate(obj, lines, "Call", "internal")
    assert [x["text"] for x in out["context"]] == ["A pricing review."]
    assert [t["heading"] for t in out["topics"]] == ["Pricing"]
    assert [p["text"] for p in out["topics"][0]["points"]] == ["Prices rose."]
    assert dropped == 3


def test_the_prompt_asks_for_an_overview_and_topics():
    from canongraph.calls import summary as SM
    prompt, _cut = SM.build_prompt("Call", [{"ts": "00:10", "speaker": "Ana", "text": "Hello"}], [], "auto")
    assert '"context"' in prompt and '"topics"' in prompt and "someone who missed the call" in prompt


# ── cg108: Claude writes a summary only when BOTH the Mac and the memory allow it ─────────────

def _stub_claude(monkeypatch):
    sent = []
    monkeypatch.setattr(SM, "claude_available", lambda *a, **k: {"ready": True, "why": None})

    def stub(prompt, model, budget):
        sent.append(prompt)
        return json.dumps({"title": "Call", "layout_used": "management", "highlights": [],
                           "decisions": [], "action_items": [], "figures": [], "open_questions": []}), {}
    monkeypatch.setattr(SM, "CALLER", stub)
    return sent


def test_a_model_writes_unless_the_project_says_no_model_or_the_built_in_one_is_chosen(S, monkeypatch):
    did = _call_in_memory(S, monkeypatch)
    sent = _stub_claude(monkeypatch)
    assert SM.memory_settings(S)["no_model"] is False                 # a file with no key: not set to no model
    _agree()
    SM.save_memory_settings(S, no_model=True)
    rec = SM.generate(S, did, None, "claude")
    assert rec["engine"] == "rules" and "no model" in rec["note"] and not sent
    SM.save_memory_settings(S, no_model=False)
    SM.set_writer("rules")                                             # built-in chosen for the app
    rec = SM.generate(S, did, None, "claude")
    assert rec["engine"] == "rules" and not sent
    _agree()
    rec = SM.generate(S, did, None, "claude")
    assert rec["engine"] == "claude" and len(sent) == 1


def test_after_recording_respects_the_choice_and_the_project(S, monkeypatch):
    did = _call_in_memory(S, monkeypatch)
    started = []
    monkeypatch.setattr(SM, "_start", lambda key, fn: started.append(key))
    SM.after_recording(S, did, None, None)
    assert not started                                   # nothing chosen or agreed yet
    _stub_claude(monkeypatch)
    _agree()
    SM.save_memory_settings(S, no_model=True)
    SM.after_recording(S, did, None, None)
    assert not started                                   # this project says no model
    SM.save_memory_settings(S, no_model=False)
    SM.after_recording(S, did, None, None)
    assert started == [did]


def test_old_memory_settings_file_without_the_key_loads(S):
    p = Path(S._resolved().data_dir) / "call-summary-settings.json"
    p.write_text(json.dumps({"instructions": "keep it short", "layout": "expert"}))
    ms = SM.memory_settings(S)
    assert ms == {"instructions": "keep it short", "layout": "expert", "no_model": False}


def test_rest_choice_records_the_agreement_and_what_was_sent(S, monkeypatch):
    from canongraph import consent
    did = _call_in_memory(S, monkeypatch)
    sent = _stub_claude(monkeypatch)
    c, h = _client(S, monkeypatch)
    ver = consent.disclosure_version("call_summary_app", "claude-code")
    v = c.post("/api/v1/calls/recording/settings", headers=h,
               json={"summary_writer": "claude-code", "agreed": ver}).json()
    assert v["writer"]["provider"] == "claude-code" and v["memory"]["no_model"] is False
    assert v["sent"] is None and v["sent_line"] == "Nothing has been sent from this project."
    SM.generate(S, did, None, "claude")
    v = c.get("/api/v1/calls/recording/settings", headers=h).json()
    assert v["sent"]["documents"] == 1 and v["sent"]["characters"] == len(sent[0])
    assert v["sent_line"].startswith("Last sent: 1 document on ")
    assert "Anthropic" in v["disclosures"]["claude-code"]["text"]
    assert consent.consent_state_mac("call_summary_app")["last_change"]["state"] == "on"
    assert c.post("/api/v1/calls/recording/settings", headers=h,
                  json={"summary_writer": "gpt"}).status_code == 400


def test_python_written_recording_files_are_private(S, support):
    import stat
    REC.save_settings(enabled=True)
    make_session()
    REC.set_state(SID, "transcribing")
    jobs._save(force=True)
    files = [REC.root() / SID / "session.json", REC._settings_path(), jobs._state_file()]
    for f in files:
        assert stat.S_IMODE(f.stat().st_mode) == 0o600, f
    for dd in (REC._settings_path().parent, jobs.queue_dir()):
        assert stat.S_IMODE(dd.stat().st_mode) == 0o700, dd
