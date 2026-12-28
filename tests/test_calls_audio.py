"""cg52 — calls from RECORDINGS: decode, models, diarization merge, the queue, speaker naming.

All audio is fictional (macOS `say`, two voices: Samantha and Daniel — tests/_call_audio.py).
Tests that run the real models are skipped unless the models are installed in
CG_STT_MODELS_DIR (fetch with scripts/fetch_call_models.py); everything else runs anywhere.
"""
import hashlib
import io
import json
import os
import re
import sys
import tarfile
import threading
import time
import wave

import numpy as np

import pytest
from starlette.testclient import TestClient

from tests import _call_audio as CA
from canongraph.calls import (audio, audio_transcript as AT, diarize, jobs, parsers as PA,
                              render as R, service as SV, stt, sttmodels as M, transcribe)
from canongraph.calls.model import Segment, Transcript

mac_audio = pytest.mark.skipif(not CA.available(), reason="needs macOS say + afconvert")


def _models_ready() -> bool:
    return bool(os.getenv("CG_STT_MODELS_DIR")) and M.is_installed()


needs_models = pytest.mark.skipif(not _models_ready(),
                                  reason="call-transcription models absent "
                                         "(CG_STT_MODELS_DIR + scripts/fetch_call_models.py)")


@pytest.fixture()
def support(tmp_path, monkeypatch):
    """A scratch Application Support: settings, models and the queue never touch the real one."""
    monkeypatch.setenv("CG_SUPPORT_DIR", str(tmp_path / "support"))
    monkeypatch.setenv("CG_CALL_QUEUE_DIR", str(tmp_path / "support" / "call-queue"))
    if not os.getenv("CG_STT_MODELS_DIR"):
        monkeypatch.setenv("CG_STT_MODELS_DIR", str(tmp_path / "models"))
    jobs.reset()
    yield tmp_path
    jobs.reset()


# ── decoding ─────────────────────────────────────────────────────────────────────────────────

@pytest.fixture(scope="module")
def call_files(tmp_path_factory):
    if not CA.available():
        pytest.skip("needs macOS say + afconvert")
    d = str(tmp_path_factory.mktemp("callaudio"))
    wav, script, timeline = CA.build(d)
    return {"wav": wav, "m4a": CA.to_m4a(wav), "mp4": CA.to_mp4(wav), "script": script,
            "timeline": timeline, "dir": d}


@mac_audio
@pytest.mark.parametrize("kind", ["wav", "m4a", "mp4"])
def test_decode_reads_audio_and_the_audio_track_of_video(call_files, kind):
    x, dur = audio.decode(call_files[kind])
    assert x.dtype == np.float32 and abs(x).max() <= 1.0
    assert 45 < dur < 52                                  # the scripted call is ~48.6 s
    assert abs(x).max() > 0.1                             # real speech, not silence


def test_webm_is_refused_with_what_to_save_it_as(tmp_path):
    p = tmp_path / "meeting.webm"
    p.write_bytes(b"\x1aE\xdf\xa3 not really")
    with pytest.raises(audio.AudioError) as e:
        audio.decode(str(p))
    assert e.value.code == "unsupported_audio" and ".mp4" in str(e.value)


@pytest.mark.skipif(sys.platform != "darwin", reason="decoding uses macOS afconvert")
def test_a_file_that_is_not_audio_says_so(tmp_path):
    p = tmp_path / "notes.m4a"
    p.write_bytes(b"this is text, not audio")
    with pytest.raises(audio.AudioError) as e:
        audio.decode(str(p))
    assert "no audio" in str(e.value)


# ── the transcript file, naming speakers, the parser hook ────────────────────────────────────

def _tr():
    segs = [Segment("Speaker 1", 1.0, 9.0, "Gross churn ran at 8.2% last year.",
                    [(1.0, "Gross churn ran at 8.2% last year.")]),
            Segment("Speaker 2", 10.0, 14.0, "Who owns the fix?", [(10.0, "Who owns the fix?")])]
    return Transcript(title="Harbor Foods diligence", duration_s=14.0, segments=segs, format="audio")


def test_one_speaker_and_two_turns_still_reads_as_a_call():
    # a recording is a call however short; the caption-file minimum (3 cues) does not apply
    data = AT.build(_tr(), {"stt": "x"})
    tr = PA.detect(data, "Harbor Foods diligence.m4a.transcript.json")
    assert tr is not None and tr.format == "audio"
    assert [s.speaker for s in tr.segments] == ["Speaker 1", "Speaker 2"]
    one = Transcript(title="t", segments=_tr().segments[:1], format="audio")
    assert PA.detect(AT.build(one, {}), "t.json") is not None


def test_rename_is_a_reversible_layer_not_an_edit():
    data = AT.build(_tr(), {"stt": "x"})
    named = AT.rename(data, "Speaker 1", "Dana Kline")
    tr = PA.detect(named, "c.json")
    assert [s.speaker for s in tr.segments] == ["Dana Kline", "Speaker 2"]
    obj = AT.load(named)
    assert obj["segments"][0]["speaker"] == "Speaker 1"       # the label underneath is untouched
    assert obj["history"][-1]["from"] is None and obj["history"][-1]["to"] == "Dana Kline"
    back = AT.rename(named, "Speaker 1", "")
    assert [s.speaker for s in PA.detect(back, "c.json").segments] == ["Speaker 1", "Speaker 2"]
    assert [h["to"] for h in AT.load(back)["history"]] == ["Dana Kline", None]
    assert AT.rename(data, "Speaker 9", "X") is None


def test_two_labels_given_one_name_become_one_speaker():
    data = AT.build(_tr(), {})
    both = AT.rename(AT.rename(data, "Speaker 1", "Priya Rao"), "Speaker 2", "Priya Rao")
    tr = PA.detect(both, "c.json")
    assert [s.speaker for s in tr.segments] == ["Priya Rao"]
    assert "Gross churn" in tr.segments[0].text and "Who owns" in tr.segments[0].text


def test_a_json_that_merely_mentions_the_marker_is_not_taken_for_a_recording():
    assert PA.detect(b'{"note": "canongraph_audio_transcript"}', "x.json") is None


# ── diarization merge (pure) ─────────────────────────────────────────────────────────────────

def _piece(a, b, words):
    step = (b - a) / max(1, len(words))
    return stt.SttSegment(a, b, " ".join(words), [(a + i * step, w) for i, w in enumerate(words)])


def test_assign_numbers_speakers_by_first_appearance_and_merges_runs():
    pieces = [_piece(0, 4, "we can start with the numbers".split()),
              _piece(4.5, 8, "what about churn this year".split()),
              _piece(8.5, 12, "it was eight percent overall".split())]
    turns = [diarize.Turn(0, 4.2, 7), diarize.Turn(4.3, 8.2, 3), diarize.Turn(8.3, 12, 7)]
    segs = diarize.assign(pieces, turns)
    assert [s.speaker for s in segs] == ["Speaker 1", "Speaker 2", "Speaker 1"]
    assert segs[1].text == "what about churn this year"


def test_assign_cuts_a_piece_where_the_speaker_really_changes_but_not_on_a_wobble():
    words = "yes that is right and then what did you say about the margin plan".split()
    p = [_piece(0, 13, words)]
    real = diarize.assign(p, [diarize.Turn(0, 6, 0), diarize.Turn(6, 13, 1)])
    assert [s.speaker for s in real] == ["Speaker 1", "Speaker 2"]
    wobble = diarize.assign(p, [diarize.Turn(0, 6, 0), diarize.Turn(6, 7.0, 1), diarize.Turn(7.0, 13, 0)])
    assert [s.speaker for s in wobble] == ["Speaker 1"]


def test_assign_without_diarization_is_one_speaker():
    segs = diarize.assign([_piece(0, 3, "hello there everyone".split())], [])
    assert [s.speaker for s in segs] == ["Speaker 1"]


# ── the model manager ────────────────────────────────────────────────────────────────────────

def _fake_artifacts(tmp_path, monkeypatch, corrupt=False):
    """Two tiny 'models' served from file:// so the real download code runs with no network."""
    blob = tmp_path / "srv"
    blob.mkdir()
    single = b"onnx-bytes" * 100
    (blob / "m.onnx").write_bytes(single)
    inner = {"a.bin": b"A" * 500, "LICENSE": b"MIT"}
    tgz = blob / "pack.tar.bz2"
    with tarfile.open(tgz, "w:bz2") as tf:
        for n, b in inner.items():
            ti = tarfile.TarInfo("pack/" + n)
            ti.size = len(b)
            tf.addfile(ti, io.BytesIO(b))
    sha = lambda b: hashlib.sha256(b).hexdigest()   # noqa: E731
    arcs = [
        M.Artifact("vad", (blob / "m.onnx").as_uri(), sha(b"WRONG") if corrupt else sha(single),
                   len(single), {"": ("m.onnx", sha(single))}, "vad"),
        M.Artifact("segment", tgz.as_uri(), sha(tgz.read_bytes()), tgz.stat().st_size,
                   {"a.bin": ("a.bin", sha(inner["a.bin"])), "LICENSE": ("LICENSE", sha(b"MIT"))},
                   "segment"),
    ]
    monkeypatch.setattr(M, "ARTIFACTS", arcs)
    monkeypatch.setattr(M, "DOWNLOAD_BYTES", sum(a.size for a in arcs))
    monkeypatch.setenv("CG_STT_MODELS_DIR", str(tmp_path / "dl"))
    monkeypatch.setattr(M.shutil, "disk_usage", lambda p: type("U", (), {"free": 10**12})())
    return arcs


def test_download_installs_verifies_and_reports_progress(tmp_path, monkeypatch):
    _fake_artifacts(tmp_path, monkeypatch)
    seen = []
    assert not M.is_installed()
    M.download(lambda f, s: seen.append((f, s)))
    assert M.is_installed(deep=True)
    assert seen[-1] == (1.0, "Ready") and all(a[0] <= b[0] for a, b in zip(seen, seen[1:]))
    assert (M.models_root() / "segment" / "LICENSE").read_bytes() == b"MIT"
    assert "CC-BY-4.0" in (M.models_root() / "ATTRIBUTION.txt").read_text()
    M.download()                                          # idempotent: nothing to fetch twice
    M.remove()
    assert not M.is_installed()


def test_a_download_that_fails_its_checksum_is_discarded_never_installed(tmp_path, monkeypatch):
    _fake_artifacts(tmp_path, monkeypatch, corrupt=True)
    with pytest.raises(M.ModelError) as e:
        M.download()
    assert e.value.code == "checksum_mismatch"
    assert not M.is_installed()
    assert not list(M.models_root().rglob("*.part"))


def test_a_cancelled_download_keeps_its_partial_file_to_resume(tmp_path, monkeypatch):
    _fake_artifacts(tmp_path, monkeypatch)
    ev = threading.Event()
    ev.set()
    with pytest.raises(M.Cancelled):
        M.download(cancel=ev)
    assert not M.is_installed()
    M.download()                                          # then completes
    assert M.is_installed(deep=True)


def test_the_real_pins_are_complete_and_licences_are_stated():
    keys = [a.key for a in M.ARTIFACTS]
    assert keys == ["vad", "segment", "embedding", "parakeet"]
    for a in M.ARTIFACTS:
        assert len(a.sha256) == 64 and a.url.startswith("https://github.com/k2-fsa/sherpa-onnx/")
        for _n, (_dest, sha) in a.members.items():
            assert len(sha) == 64
    lic = {x["component"].split(" (")[0]: x["licence"] for x in M.LICENCES}
    assert lic["NVIDIA Parakeet TDT 0.6B v3"] == "CC-BY-4.0"
    assert "CC-BY-4.0" in M.ATTRIBUTION and "nvidia/parakeet-tdt-0.6b-v3" in M.ATTRIBUTION
    assert 500e6 < M.DOWNLOAD_BYTES < 600e6


def test_settings_roundtrip_and_default_off(support):
    assert M.settings() == {"enabled": False, "keep_audio": False}
    M.save_settings(enabled=True, keep_audio=True, bogus=True)
    assert M.settings() == {"enabled": True, "keep_audio": True}


def test_memory_guard_blocks_below_the_floor(monkeypatch):
    monkeypatch.setattr(M, "available_ram_bytes", lambda: 3 * (1 << 30))
    assert M.memory_check()["ok"] is False
    monkeypatch.setenv("CG_STT_MIN_FREE_GB", "2")
    assert M.memory_check()["ok"] is True
    monkeypatch.setattr(M, "available_ram_bytes", lambda: None)
    assert M.memory_check()["ok"] is True                 # unreadable: do not block


# ── the memory under test ────────────────────────────────────────────────────────────────────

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


def _fake_install(monkeypatch):
    monkeypatch.setattr(M, "is_installed", lambda deep=False: True)
    M.save_settings(enabled=True)


FAKE_SEGS = [
    Segment("Speaker 1", 1.0, 20.0,
            "Thanks for joining. Gross churn ran at 8.2% last year and net revenue retention was 106%.",
            [(1.0, "Thanks for joining. Gross churn ran at 8.2% last year and net revenue retention was 106%.")]),
    Segment("Speaker 2", 21.0, 30.0, "What drives the churn? We need a decision by Friday.",
            [(21.0, "What drives the churn? We need a decision by Friday.")]),
    Segment("Speaker 1", 31.0, 50.0, "Small distributors in the Midwest. I will send the cohort analysis by Friday.",
            [(31.0, "Small distributors in the Midwest. I will send the cohort analysis by Friday.")]),
]


def _fake_pipeline(monkeypatch, delay=0.0, boom=None):
    def fake(path, name=None, progress=None, cancel=None, qos=None, recognizer=None, do_diarize=True):
        for i in range(10):
            if cancel is not None and cancel.is_set():
                raise stt.Cancelled()
            if progress:
                progress(i / 10, "Transcribing")
            time.sleep(delay / 10)
        if boom:
            raise boom
        tr = Transcript(title="Harbor Foods diligence call", duration_s=51.0, platform="Recording",
                        segments=[Segment(s.speaker, s.start_s, s.end_s, s.text, list(s.parts))
                                  for s in FAKE_SEGS], format="audio")
        return tr, {"audio_s": 51.0, "seconds": 2.0, "x_realtime": 25.0, "speakers": 2,
                    "words": 40, "diarized": True, "diarization_error": None}
    monkeypatch.setattr(transcribe, "transcribe_file", fake)
    monkeypatch.setattr(stt.Recognizer, "close", lambda self: None)


def _recording(S, name="Harbor Foods call 2026-09-14.m4a"):
    p = S.tmp / name
    p.write_bytes(b"\x00\x00\x00\x18ftypM4A fake audio bytes")
    return str(p)


# ── the queue ────────────────────────────────────────────────────────────────────────────────

def test_a_recording_becomes_a_call_and_its_copy_is_deleted(S, monkeypatch):
    _fake_install(monkeypatch)
    _fake_pipeline(monkeypatch)
    src = _recording(S)
    job = jobs.submit(S, src)
    assert job["state"] in ("queued", "transcribing")
    assert jobs.wait_idle(30)
    j = jobs.get(job["id"])
    assert j["state"] == "done" and j["progress"] == 1.0 and j["doc_id"].startswith(os.path.basename(src) + " \u00b7 ")   # s1b: its own id, the file name stays the title
    calls = SV.list_calls(S)["calls"]
    assert len(calls) == 1 and calls[0]["format"] == "audio" and calls[0]["date_day"] == "2026-09-14"
    got = SV.get_call(S, j["doc_id"])
    assert got["lines"][0]["locator"] == "00:01 · Speaker 1"
    assert not os.path.exists(os.path.join(str(jobs.queue_dir()), job["id"]))   # the copy is gone
    assert os.path.exists(src)                                                  # the original is not


def test_keep_audio_keeps_the_copy_and_says_where(S, monkeypatch):
    _fake_install(monkeypatch)
    _fake_pipeline(monkeypatch)
    job = jobs.submit(S, _recording(S), keep_audio=True)
    assert jobs.wait_idle(30)
    j = jobs.get(job["id"])
    assert j["state"] == "done" and j["kept_audio"] and os.path.isfile(j["kept_audio"])


def test_one_job_at_a_time_in_order(S, monkeypatch):
    _fake_install(monkeypatch)
    order = []
    _fake_pipeline(monkeypatch, delay=0.3)
    real = transcribe.transcribe_file

    def spy(path, name=None, *a, **k):
        order.append(("start", name))
        out = real(path, name, *a, **k)
        order.append(("end", name))
        return out
    monkeypatch.setattr(transcribe, "transcribe_file", spy)
    jobs.submit(S, _recording(S, "one 2026-09-01.m4a"))
    jobs.submit(S, _recording(S, "two 2026-09-02.m4a"))
    assert jobs.wait_idle(60)
    assert [o[0] for o in order] == ["start", "end", "start", "end"]


def test_cancel_a_running_job_and_a_queued_one(S, monkeypatch):
    _fake_install(monkeypatch)
    _fake_pipeline(monkeypatch, delay=3.0)
    a = jobs.submit(S, _recording(S, "a 2026-09-01.m4a"))
    b = jobs.submit(S, _recording(S, "b 2026-09-02.m4a"))
    time.sleep(0.4)
    assert jobs.cancel(b["id"]) and jobs.get(b["id"])["state"] == "cancelled"
    assert jobs.cancel(a["id"])
    assert jobs.wait_idle(30)
    assert jobs.get(a["id"])["state"] == "cancelled"
    assert SV.list_calls(S)["total"] == 0
    assert not jobs.cancel(a["id"])                       # nothing left to cancel


def test_submit_refuses_in_plain_words_when_off_or_unsupported(S, monkeypatch):
    with pytest.raises(ValueError, match="is off"):
        jobs.submit(S, _recording(S))
    _fake_install(monkeypatch)
    w = S.tmp / "x.webm"
    w.write_bytes(b"x")
    with pytest.raises(ValueError, match=r"\.mp4"):
        jobs.submit(S, str(w))


def test_a_failure_is_reported_with_its_reason_and_can_be_retried(S, monkeypatch):
    _fake_install(monkeypatch)
    _fake_pipeline(monkeypatch, boom=audio.AudioError("no speech was found in this recording", "no_speech"))
    job = jobs.submit(S, _recording(S))
    assert jobs.wait_idle(30)
    j = jobs.get(job["id"])
    assert j["state"] == "failed" and j["code"] == "no_speech" and "no speech" in j["error"]
    _fake_pipeline(monkeypatch)
    assert jobs.retry(S, job["id"])["state"] in ("queued", "transcribing")
    assert jobs.wait_idle(30) and jobs.get(job["id"])["state"] == "done"


def test_low_memory_waits_then_gives_up_with_the_numbers(S, monkeypatch):
    _fake_install(monkeypatch)
    _fake_pipeline(monkeypatch)
    monkeypatch.setattr(M, "available_ram_bytes", lambda: 2 * (1 << 30))
    monkeypatch.setenv("CG_STT_WAIT_MIN", "0.01")
    monkeypatch.setenv("CG_STT_MEM_POLL", "0.1")
    job = jobs.submit(S, _recording(S))
    assert jobs.wait_idle(30)
    j = jobs.get(job["id"])
    assert j["state"] == "failed" and j["code"] == "low_memory" and "2.0 GB free" in j["error"]


def test_low_memory_that_clears_lets_the_job_run(S, monkeypatch):
    _fake_install(monkeypatch)
    _fake_pipeline(monkeypatch)
    calls = {"n": 0}

    def ram():
        calls["n"] += 1
        return (2 if calls["n"] < 3 else 12) * (1 << 30)
    monkeypatch.setattr(M, "available_ram_bytes", ram)
    monkeypatch.setenv("CG_STT_MEM_POLL", "0.05")
    job = jobs.submit(S, _recording(S))
    assert jobs.wait_idle(30) and jobs.get(job["id"])["state"] == "done"


def test_missing_models_fail_the_job_without_a_crash(S, monkeypatch):
    _fake_install(monkeypatch)
    _fake_pipeline(monkeypatch)
    job = jobs.submit(S, _recording(S))
    monkeypatch.setattr(M, "is_installed", lambda deep=False: False)
    assert jobs.wait_idle(30)
    j = jobs.get(job["id"])
    assert j["state"] in ("failed", "done")               # the race: it may have started already
    if j["state"] == "failed":
        assert j["code"] == "models_missing"


def test_the_queue_survives_a_restart(S, monkeypatch):
    _fake_install(monkeypatch)
    _fake_pipeline(monkeypatch, delay=5.0)
    job = jobs.submit(S, _recording(S))
    time.sleep(0.3)
    jobs._save(True)
    on_disk = json.loads(jobs._state_file().read_text())
    assert on_disk[0]["id"] == job["id"] and on_disk[0]["state"] == "transcribing"
    jobs.cancel(job["id"])
    assert jobs.wait_idle(30)


# ── through the ordinary import queue and REST ───────────────────────────────────────────────

def test_dropping_a_recording_on_the_import_queue_transcribes_it(S, monkeypatch):
    from canongraph import import_queue as IQ
    _fake_install(monkeypatch)
    _fake_pipeline(monkeypatch)
    src = _recording(S)
    out = IQ.enqueue(S, [src])
    assert out["queued"] == 1
    deadline = time.monotonic() + 30
    while time.monotonic() < deadline:
        snap = IQ.snapshot(S, 0, None)
        if snap["items"] and snap["items"][0]["state"] in ("done", "failed", "searchable"):
            break
        time.sleep(0.1)
    assert snap["items"][0]["state"] in ("done", "searchable"), snap["items"]
    assert jobs.wait_idle(30)
    assert SV.list_calls(S)["total"] == 0                       # cg378: it arrived with documents: a document, not a call
    assert len(SV.call_documents(S._store())) == 1               # but its record is kept (privacy lists)


def test_dropping_a_recording_while_transcription_is_off_says_how_to_turn_it_on(S):
    from canongraph import import_queue as IQ
    src = _recording(S)
    IQ.enqueue(S, [src])
    deadline = time.monotonic() + 20
    while time.monotonic() < deadline:
        snap = IQ.snapshot(S, 0, None)
        if snap["items"] and snap["items"][0]["state"] == "failed":
            break
        time.sleep(0.1)
    it = snap["items"][0]
    assert it["state"] == "failed" and "Settings" in (it.get("reason") or "")


def test_ingest_file_of_a_recording_queues_a_transcription_instead_of_reading_it(S, monkeypatch):
    src = _recording(S)
    off = S.ingest_file(src)
    assert off["extracted"] is False and off["reason_code"] == "transcription_off" and "Settings" in off["reason"]
    _fake_install(monkeypatch)
    _fake_pipeline(monkeypatch)
    out = S.ingest_file(src)
    assert out["extracted"] is True and out["transcribing"] is True and out["job_id"]
    assert jobs.wait_idle(30)
    assert SV.list_calls(S)["total"] == 0                       # cg378: it arrived with documents: a document, not a call
    assert len(SV.call_documents(S._store())) == 1               # but its record is kept (privacy lists)


def test_an_import_worker_never_transcribes(S, monkeypatch):
    from canongraph import bgworker
    _fake_install(monkeypatch)
    monkeypatch.setattr(bgworker, "in_worker", lambda: True)
    with pytest.raises(ValueError, match="not by an import worker"):
        jobs.submit(S, _recording(S))


def _client(S, monkeypatch):
    monkeypatch.setenv("CG_AUTH_TOKEN", "t")
    return TestClient(S.build_http_app()), {"Authorization": "Bearer t"}


def test_rest_status_enable_transcribe_and_cancel(S, monkeypatch):
    monkeypatch.setattr(M, "is_installed", lambda deep=False: False)   # whatever the machine has
    c, h = _client(S, monkeypatch)
    st = c.get("/api/v1/calls/transcription", headers=h).json()
    assert st["enabled"] is False and st["installed"] is False and st["download_bytes"] > 5e8
    assert any(x["licence"] == "CC-BY-4.0" for x in st["licences"])
    assert c.post("/api/v1/calls/transcribe", headers=h, json={"paths": [_recording(S)]}).json()["refused"]
    _fake_install(monkeypatch)
    _fake_pipeline(monkeypatch)
    r = c.post("/api/v1/calls/transcribe", headers=h, json={"paths": [_recording(S)]}).json()
    assert len(r["queued"]) == 1 and not r["refused"]
    assert jobs.wait_idle(30)
    st = c.get("/api/v1/calls/transcription", headers=h).json()
    assert st["jobs"][0]["state"] == "done"
    assert c.post("/api/v1/calls/transcribe/job", headers=h, json={"action": "clear"}).json()["cleared"] == 1
    assert c.post("/api/v1/calls/transcribe", headers=h, json={"paths": []}).status_code == 400


def test_rest_enabling_starts_the_download(S, monkeypatch, tmp_path):
    started = []
    monkeypatch.setattr(M, "is_installed", lambda deep=False: False)
    from canongraph.calls import rest as CR
    monkeypatch.setattr(CR, "_start_download", lambda: started.append(1))
    c, h = _client(S, monkeypatch)
    out = c.post("/api/v1/calls/transcription", headers=h, json={"enabled": True}).json()
    assert out["enabled"] is True and started == [1]
    out = c.post("/api/v1/calls/transcription", headers=h, json={"enabled": False}).json()
    assert out["enabled"] is False


# ── naming speakers ──────────────────────────────────────────────────────────────────────────

def _make_call(S, monkeypatch):
    _fake_install(monkeypatch)
    _fake_pipeline(monkeypatch)
    job = jobs.submit(S, _recording(S))
    assert jobs.wait_idle(30)
    return jobs.get(job["id"])["doc_id"]


def test_naming_a_speaker_follows_into_passages_the_digest_and_back(S, monkeypatch):
    doc = _make_call(S, monkeypatch)
    before = SV.list_speakers(S, doc)
    assert [r["label"] for r in before["speakers"]] == ["Speaker 1", "Speaker 2"]
    out = SV.rename_speaker(S, doc, "Speaker 1", "Dana Kline")
    assert out["name"] == "Dana Kline" and out["match"] is None        # nobody by that name yet
    got = SV.get_call(S, doc)
    assert got["lines"][0]["speaker"] == "Dana Kline"
    top = [r for r in S.search("what did the CFO say about gross churn", top_k=5)["passages"]
           if r.get("doc_id") == doc]
    assert top and "Dana Kline" in json.dumps(top[0])
    from canongraph.calls import digest as D
    dg = D.call_digest(S, doc, S._store().get_document(doc)["text"], SV.get_call(S, doc, None, 1, False))
    assert "Dana Kline" in json.dumps(dg)
    versions = S._store().document_versions(doc)
    assert len(versions) == 2                                         # the rename is an event
    back = SV.rename_speaker(S, doc, "Speaker 1", "")
    assert back["name"] is None
    assert SV.get_call(S, doc)["lines"][0]["speaker"] == "Speaker 1"
    hist = SV.list_speakers(S, doc)["history"]
    assert [h["to"] for h in hist] == ["Dana Kline", None]


def test_a_name_that_is_a_person_the_memory_knows_is_matched_exactly_never_guessed(S, monkeypatch):
    S.ingest_document("team.txt", "Dana Kline is the CFO of Harbor Foods. "
                      "Marcus Webb is the CTO of Harbor Foods.", source="team.txt")
    doc = _make_call(S, monkeypatch)
    known = SV.rename_speaker(S, doc, "Speaker 1", "Dana Kline")
    assert known["match"] in ("exact", None)                          # exact when extraction ran
    other = SV.rename_speaker(S, doc, "Speaker 2", "Dana")
    assert other["match"] != "exact" or other["entity_id"]            # never an invented match


def test_rename_errors_are_plain(S, monkeypatch):
    doc = _make_call(S, monkeypatch)
    assert SV.rename_speaker(S, doc, "Speaker 7", "X")["code"] == "no_such_speaker"
    assert SV.rename_speaker(S, "nope.m4a", "Speaker 1", "X")["code"] == "not_found"
    assert SV.rename_speaker(S, doc, "Speaker 1", "x" * 200)["code"] == "bad_name"
    p = S.tmp / "plain.vtt"
    p.write_text("WEBVTT\n\n00:00:01.000 --> 00:00:03.000\nDana Kline: Hello there everyone today.\n\n"
                 "00:00:04.000 --> 00:00:06.000\nPriya Rao: Thanks for having us on the call.\n\n"
                 "00:00:07.000 --> 00:00:09.000\nDana Kline: Let us start with the numbers now.\n")
    S.ingest_file(str(p))
    assert SV.rename_speaker(S, "plain.vtt", "Dana Kline", "X")["code"] == "not_audio"


def test_rest_speakers_roundtrip(S, monkeypatch):
    doc = _make_call(S, monkeypatch)
    c, h = _client(S, monkeypatch)
    r = c.get("/api/v1/calls/speakers", headers=h, params={"id": doc}).json()
    assert [x["label"] for x in r["speakers"]] == ["Speaker 1", "Speaker 2"]
    r = c.post("/api/v1/calls/speakers", headers=h, json={"id": doc, "label": "Speaker 2", "name": "Priya Rao"})
    assert r.status_code == 200 and r.json()["name"] == "Priya Rao"
    assert c.post("/api/v1/calls/speakers", headers=h,
                  json={"id": doc, "label": "Speaker 9", "name": "X"}).status_code == 400
    assert c.get("/api/v1/calls/speakers", headers=h, params={"id": "zz"}).status_code == 404


# ── the real models on fictional speech (skipped without them) ───────────────────────────────

def _norm(t: str) -> str:
    t = t.lower().replace("%", " percent").replace("$", " dollars ")
    return re.sub(r"[^a-z0-9. ]+", " ", t.replace(",", ""))


@needs_models
@mac_audio
@pytest.mark.parametrize("kind", ["wav", "m4a", "mp4"])
def test_real_models_transcribe_and_separate_two_voices(call_files, kind):
    tr, stats = transcribe.transcribe_file(call_files[kind])
    text = _norm(" ".join(s.text for s in tr.segments))
    must = ["gross churn", "net revenue retention", "pricing plan", "annual recurring revenue",
            "cohort analysis", "technology stack"]
    assert [m for m in must if m not in text] == []
    assert "8.2 percent" in text or "eight point two percent" in text
    assert stats["speakers"] == 2
    # who spoke: Samantha (A) first, Daniel (B) second; each turn's speaker matches the script
    who = {}
    for lab, a, b in call_files["timeline"]:
        for s in tr.segments:
            mid = (s.start_s + s.end_s) / 2
            if a <= mid <= b:
                who.setdefault(lab, set()).add(s.speaker)
    assert len(who["A"]) == 1 and len(who["B"]) == 1 and who["A"] != who["B"]
    assert stats["x_realtime"] > 3


@needs_models
@mac_audio
def test_real_recording_end_to_end_figures_reach_the_digest(S, call_files, monkeypatch):
    monkeypatch.setattr(M, "memory_check", lambda: {"ok": True, "available_gb": 20.0, "needed_gb": 8.0})
    M.save_settings(enabled=True)
    src = S.tmp / "Harbor Foods management call 2026-09-14.m4a"
    src.write_bytes(open(call_files["m4a"], "rb").read())
    job = jobs.submit(S, str(src))
    assert jobs.wait_idle(300)
    j = jobs.get(job["id"])
    assert j["state"] == "done", j
    got = SV.get_call(S, j["doc_id"], digest=True)
    assert got["speakers"] == 2 and got["format"] == "audio"
    from canongraph.calls import digest as D
    dg = D.call_digest(S, j["doc_id"], S._store().get_document(j["doc_id"])["text"], got)
    blob = json.dumps(dg).lower()
    assert "8.2" in blob and "churn" in blob
    # a figure said aloud can be found by search, cited by minute and speaker
    rows = S.search("what was the gross churn last year", top_k=5)["passages"]
    assert any(r.get("doc_id") == j["doc_id"] and "8.2" in json.dumps(r) for r in rows)


@needs_models
def test_the_recognizer_frees_its_models(call_files):
    rec = stt.Recognizer()
    rec._load()
    assert rec._rec is not None
    rec.close()
    assert rec._rec is None


# ── seams: what the app is told, and what the build must carry ─────────────────────────────────

def test_recordings_are_offered_to_the_app_only_once_transcription_is_ready(support, monkeypatch):
    from canongraph import sources
    off = sources.formats()
    assert off["audio"] is False and ".m4a" not in off["extensions"]
    monkeypatch.setattr(M, "is_installed", lambda deep=False: True)
    M.save_settings(enabled=True)
    on = sources.formats()
    assert on["audio"] is True and {".m4a", ".mp3", ".wav", ".mp4", ".mov"} <= set(on["extensions"])


def test_the_sidecar_build_carries_the_speech_runtime_and_no_models():
    root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    spec = open(os.path.join(root, "desktop", "cg-sidecar.spec"), encoding="utf-8").read()
    assert '"sherpa_onnx"' in spec
    assert "encoder.int8.onnx" not in spec           # the models are downloaded, never bundled
    proj = open(os.path.join(root, "pyproject.toml"), encoding="utf-8").read()
    assert 'calls = ["sherpa-onnx' in proj
    build = open(os.path.join(root, "desktop", "build.sh"), encoding="utf-8").read()
    # the build installs from the hashed engine lock, and the lock carries the speech runtime
    assert "requirements-engine.lock" in build
    lock = open(os.path.join(root, "requirements-engine.lock"), encoding="utf-8").read()
    assert "\nsherpa-onnx==" in lock and "\nsherpa-onnx-core==" in lock
    refresh = open(os.path.join(root, "scripts", "refresh_locks.sh"), encoding="utf-8").read()
    assert "--extra calls" in refresh


def test_every_downloaded_model_is_in_the_licence_manifest_with_its_text():
    root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    man = open(os.path.join(root, "legal", "components.yaml"), encoding="utf-8").read()
    for ident in ("model-parakeet-tdt-0.6b-v3-int8", "model-pyannote-segmentation-3.0-int8",
                  "model-3dspeaker-eres2net-en-voxceleb", "model-silero-vad"):
        assert f"id: {ident}" in man, ident
    for a in M.ARTIFACTS:
        assert a.sha256 in man or any(sha in man for _n, (_d, sha) in a.members.items()), a.key
    for f in ("parakeet-CC-BY-4.0.txt", "pyannote-segmentation-MIT.txt", "silero-vad-MIT.txt",
              "3D-Speaker-Apache-2.0.txt"):
        assert os.path.getsize(os.path.join(root, "legal", "license-texts", f)) > 500
    net = open(os.path.join(root, "legal", "NETWORK_INVENTORY.md"), encoding="utf-8").read()
    assert "| A5 |" in net and "sherpa-onnx/releases" in net
