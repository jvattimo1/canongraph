"""cg154 — record any call, sort it into a project afterwards (engine + REST).

A call queued with no project is transcribed, then waits in `to_sort` with its transcript kept in the
Mac-wide calls area; it is in no project (search, MCP, documents list) until a person files it.
Every name here is invented.
"""
import asyncio
import json
import os
import socket
import stat

import numpy as np
import pytest
from starlette.testclient import TestClient

from canongraph.calls import jobs, recording as REC, sorting, stt, sttmodels as M, transcribe
from canongraph.calls.model import Segment, Transcript

SID = "20261120-091500-c0ffee"
SID2 = "20261120-101500-beef01"


@pytest.fixture()
def S(tmp_path, monkeypatch):
    monkeypatch.setenv("CG_SUPPORT_DIR", str(tmp_path / "support"))
    monkeypatch.setenv("CG_CALL_QUEUE_DIR", str(tmp_path / "support" / "call-queue"))
    monkeypatch.setenv("CG_STT_MODELS_DIR", str(tmp_path / "models"))
    monkeypatch.setenv("CANONGRAPH_HOME", str(tmp_path / "home"))
    monkeypatch.setenv("CG_INGEST_ROOTS", str(tmp_path))
    for v in ("CG_TOPOLOGY", "CG_DATA_DIR", "CG_BACKEND", "CANONGRAPH_PROFILE", "CG_READ_ONLY",
              "CG_TOKENS", "CG_AUTH_TOKEN"):
        monkeypatch.delenv(v, raising=False)
    monkeypatch.setenv("CG_SPOTTER", "off")
    jobs.reset()
    from canongraph import profile as P
    import canongraph.server as Srv
    for name in ("tidewater", "copperline"):
        P.create_profile(name, topology_src="canongraph/topologies/universal.yaml")
    P.set_active_profile("copperline")
    Srv._reset_backend()

    def ent(t, name):
        return {"kind": "entity", "entity_type": t, "entity_key": name,
                "payload": {"properties": {"name": name}}}
    Srv.ingest([ent("person", "Nora Vance"), ent("person", "Ilan Brook"),
                ent("organization", "Tidewater Mills")], profile="tidewater")
    Srv.ingest_document("Tidewater Mills operating plan", "Tidewater Mills plans two new lines.",
                        profile="tidewater")
    Srv.ingest([ent("person", "Gus Ferro"), ent("organization", "Copperline Labs")])
    monkeypatch.setattr(M, "is_installed", lambda deep=False: True)
    M.save_settings(enabled=True)
    monkeypatch.setattr(stt.Recognizer, "close", lambda self: None)
    yield Srv
    jobs.reset()
    Srv._reset_backend()


def _manifest(sid, **kw):
    m = {"v": 1, "id": sid, "title": "Weekly check-in", "memory": None, "layout": "management",
         "user_name": "Rhea Okafor", "consent_told": True, "attendees": ["Nora Vance"],
         "calendar": {"title": "Tidewater Mills weekly", "invited": ["Rhea Okafor", "Nora Vance", "Ilan Brook"]},
         "local_date": "2026-11-20", "started_at": "2026-11-20T09:15:00Z", "chunk_secs": 15,
         "sample_rate": 16000, "state": "stopped", "duration_s": 0.0, "pauses": []}
    m.update(kw)
    return m


def make_session(sid=SID, **kw):
    d = REC.root() / sid
    (d / "mic").mkdir(parents=True, exist_ok=True)
    (d / "session.json").write_text(json.dumps(_manifest(sid, **kw)))
    (d / "notes.json").write_text("[]")
    (d / "mic" / "000001.wav").write_bytes(b"RIFF")
    return d


WORDS = ("Thanks for joining. The kiln upgrade at Tidewater Mills is on track for the spring. "
         "The quarry contract renews in March.")


def _fake_build(monkeypatch, words=WORDS, names=None):
    segs = [Segment("Rhea Okafor", 1.0, 8.0, "Where are we on the kiln upgrade?", [(1.0, "Where are we on the kiln upgrade?")]),
            Segment("Speaker 1", 9.0, 30.0, words, [(9.0, words)]),
            Segment("Speaker 1", 31.0, 40.0, "Tidewater Mills will send the capex sheet Friday.",
                    [(31.0, "Tidewater Mills will send the capex sheet Friday.")])]
    tr = Transcript(title="Weekly check-in", started_at="2026-11-20", date_basis="recording",
                    duration_s=40.0, platform="Recorded on this Mac", segments=segs, format="audio")
    meta = {"session": SID, "me": "Rhea Okafor", "consent_told": True, "layout": "management",
            "attendees": ["Nora Vance"], "system_audio": True}

    def fake(sid, progress=None, cancel=None, recognizer=None):
        return tr, {"audio_s": 40.0, "seconds": 1.0, "x_realtime": 40.0, "speakers": 2, "words": 30,
                    "diarized": True, "diarization_error": None}, dict(meta, session=sid), \
            dict(names if names is not None else {"Speaker 1": "Nora Vance"})
    monkeypatch.setattr(REC, "build_transcript", fake)


def _unsorted_call(S, monkeypatch, sid=SID, **kw):
    _fake_build(monkeypatch, **kw)
    make_session(sid)
    out = REC.finish(S, sid, unsorted=True)
    assert jobs.wait_idle(30)
    j = jobs.get(out["job"]["id"])
    assert j["state"] == "to_sort", j
    return j


def _docs(S, profile=None):
    return [d["doc_id"] for d in S.list_documents(profile=profile, limit=500)["documents"]]


def _searched(S, q, profile=None):
    return {p["doc_id"] for p in S.search(q, top_k=10, profile=profile).get("passages", [])}


# ── record without a project, transcribe, wait ──────────────────────────────────────────────

def test_an_unsorted_recording_waits_to_be_sorted_with_its_transcript_kept_privately(S, monkeypatch):
    j = _unsorted_call(S, monkeypatch)
    assert j["unsorted"] is True and j["profile"] is None and j["doc_id"] is None and j["filed"] == []
    kept = sorting.kept_path(jobs._JOBS[j["id"]])
    assert kept.is_file() and stat.S_IMODE(kept.stat().st_mode) == 0o600
    assert str(kept).startswith(str(jobs.queue_dir()))                    # the Mac-wide calls area
    for name in ("tidewater", "copperline"):                              # not in any project's folder
        from canongraph.profile import resolve_read_profile
        assert not str(kept).startswith(resolve_read_profile(name).data_dir)
    assert REC.manifest(SID)["state"] == "to_sort"
    assert not (REC.root() / SID / "mic").exists()                        # keep-audio off: audio gone
    assert REC.finish(S, SID)["job"]["id"] == j["id"]                     # idempotent, not re-queued


def test_an_unsorted_call_is_in_no_project_search_or_mcp_documents_listing(S, monkeypatch):
    j = _unsorted_call(S, monkeypatch)
    name = jobs._JOBS[j["id"]]["name"]
    for prof in (None, "tidewater"):
        assert name not in _docs(S, prof)
        assert name not in _searched(S, "kiln upgrade quarry contract", prof)
    # the MCP face: the documents listing and search tools answer without it, and with it once filed
    monkeypatch.setenv("CG_MCP_TOOLS", "full")
    S._register_read_tools()

    def mcp_ids():
        ids = set()
        for tool, args, key in (("list_documents", {}, "documents"),
                                ("list_documents", {"profile": "tidewater"}, "documents"),
                                ("search", {"query": "kiln upgrade quarry contract"}, "passages")):
            res = asyncio.run(S.mcp.call_tool(tool, args))
            content = res[0] if isinstance(res, tuple) else res
            out = json.loads("".join(getattr(c, "text", "") for c in content))
            ids |= {r["doc_id"] for r in out.get(key) or []}
        return ids
    from canongraph import cards as _cards
    _cards.link("copperline", "tidewater")            # cg354: an AI app reads another project only when linked
    try:
        assert name not in mcp_ids()
        sorting.file(S, j["id"], ["copperline"])
        assert name in mcp_ids()                       # the same probe sees a filed call
    finally:
        monkeypatch.setenv("CG_MCP_TOOLS", "lean")
        S._register_read_tools()


def test_a_waiting_call_survives_an_engine_restart(S, monkeypatch):
    j = _unsorted_call(S, monkeypatch)
    with jobs._LOCK:                                   # a restart: nothing in memory, the file stays
        jobs._JOBS.clear()
        jobs._CANCEL.clear()
        jobs._LOADED_FROM = None
    jobs.recover()
    back = jobs.get(j["id"])
    assert back["state"] == "to_sort" and back["suggestions"] == j["suggestions"]
    assert jobs.clear_finished() == 0 and jobs.get(j["id"])              # "clear" never drops it


def test_named_project_recordings_behave_as_before(S, monkeypatch):
    _fake_build(monkeypatch)
    make_session(SID)
    out = REC.finish(S, SID)
    assert jobs.wait_idle(30)
    j = jobs.get(out["job"]["id"])
    assert j["state"] == "done" and j["unsorted"] is False and j["profile"] == "copperline"
    assert j["doc_id"] in _docs(S)


# ── the suggestion ──────────────────────────────────────────────────────────────────────────

def test_the_suggestion_names_the_project_and_why_without_the_network(S, monkeypatch):
    def no_net(*a, **k):
        raise AssertionError("the suggestion touched the network")
    monkeypatch.setattr(socket.socket, "connect", no_net)
    j = _unsorted_call(S, monkeypatch)
    top = j["suggestions"][0]
    assert top["project"] == "tidewater"
    assert top["reasons"][0] == "2 people on the call are in this project: Nora Vance, Ilan Brook"
    assert any("Tidewater Mills" in r for r in top["reasons"])
    assert all(s["project"] != "copperline" for s in j["suggestions"])


def test_no_match_means_no_suggestion(S, monkeypatch):
    _fake_build(monkeypatch, words="We walked through the weather and the commute. Nothing else.",
                names={})
    make_session(SID, attendees=[], calendar=None)
    REC.finish(S, SID, unsorted=True)
    assert jobs.wait_idle(30)
    assert jobs.jobs()[0]["suggestions"] == []


def test_an_unsorted_call_does_not_read_the_open_projects_voices(S, monkeypatch):
    from canongraph.calls import voices as V
    seen = []
    monkeypatch.setattr(V, "suggest", lambda *a, **k: seen.append(1) or {})
    _unsorted_call(S, monkeypatch)
    assert seen == []


# ── file, move, unfile, discard ─────────────────────────────────────────────────────────────

def test_file_into_two_projects_then_move_and_unfile(S, monkeypatch):
    j = _unsorted_call(S, monkeypatch)
    out = sorting.file(S, j["id"], ["tidewater", "copperline", "no-such-project"])
    by = {r["project"]: r for r in out["results"]}
    assert by["tidewater"]["ok"] and by["copperline"]["ok"]
    assert by["no-such-project"] == {"project": "no-such-project", "ok": False, "code": "no_such_project",
                                     "error": "there is no project with that name"}
    did = by["tidewater"]["doc_id"]
    assert did in _docs(S, "tidewater") and did in _docs(S)
    assert did in _searched(S, "kiln upgrade quarry contract")
    job = out["job"]
    assert job["state"] == "done" and [f["project"] for f in job["filed"]] == ["tidewater", "copperline"]
    assert REC.manifest(SID)["state"] == "done"
    again = sorting.file(S, j["id"], ["tidewater"])["results"][0]           # filed already: no copy
    assert again["already"] and _docs(S, "tidewater").count(did) == 1
    # move out of copperline = unfile there (it was filed in tidewater above)
    sorting.unfile(S, j["id"], "copperline")
    assert did not in _docs(S) and did not in _searched(S, "kiln upgrade quarry contract")
    assert did in _docs(S, "tidewater")
    left = sorting.unfile(S, j["id"], "tidewater")["job"]
    assert left["state"] == "to_sort" and left["filed"] == [] and did not in _docs(S, "tidewater")
    assert sorting.kept_path(jobs._JOBS[j["id"]]).is_file()                 # can be filed again
    assert sorting.file(S, j["id"], ["copperline"])["results"][0]["ok"] and did in _docs(S)
    with pytest.raises(sorting.SortError) as e:
        sorting.unfile(S, j["id"], "tidewater")
    assert e.value.code == "not_filed"


def test_filing_remembers_named_voices_in_that_project_only(S, monkeypatch):
    from canongraph.calls import attendees, voices as V
    calls = []
    real_remember = attendees.remember

    def spy(S_, doc_id, applied, before, prints, hist):
        calls.append(S_._resolved().name)
        return real_remember(S_, doc_id, applied, before, prints, hist)
    monkeypatch.setattr(attendees, "remember", spy)
    j = _unsorted_call(S, monkeypatch)
    folder = sorting.kept_folder(j["id"])
    (folder / "after.json").write_text(json.dumps({"names": {"Speaker 1": "Nora Vance"}, "prints": {},
                                                   "history": [{"label": "Speaker 1", "by": "auto:cue"}]}))
    sorting.file(S, j["id"], ["tidewater"])
    assert calls == ["tidewater"]


def test_discard_removes_the_kept_transcript_and_the_audio(S, monkeypatch):
    j = _unsorted_call(S, monkeypatch)
    folder = sorting.kept_folder(j["id"])
    assert folder.is_dir() and (REC.root() / SID).is_dir()
    assert sorting.discard(j["id"]) is True
    assert not folder.exists() and not (REC.root() / SID).exists() and jobs.get(j["id"]) is None
    j2 = _unsorted_call(S, monkeypatch, sid=SID2)
    sorting.file(S, j2["id"], ["tidewater"])
    with pytest.raises(sorting.SortError) as e:
        sorting.discard(j2["id"])
    assert e.value.code == "not_to_sort"


def test_a_project_named_call_cannot_be_sorted(S, monkeypatch):
    _fake_build(monkeypatch)
    make_session(SID)
    out = REC.finish(S, SID)
    assert jobs.wait_idle(30)
    with pytest.raises(sorting.SortError) as e:
        sorting.file(S, out["job"]["id"], ["tidewater"])
    assert e.value.code == "not_unsorted"


# ── an audio file dropped with "no project", and the REST face ──────────────────────────────

def test_rest_an_unsorted_audio_file_is_listed_filed_unfiled_and_discarded(S, monkeypatch, tmp_path):
    _fake_build(monkeypatch)
    tr = REC.build_transcript(SID)[0]
    monkeypatch.setattr(transcribe, "transcribe_file", lambda *a, **k: (tr, {
        "audio_s": 40.0, "x_realtime": 40.0, "speakers": 2, "words": 30, "diarized": True}))
    wav = tmp_path / "Tidewater check-in.m4a"
    wav.write_bytes(b"\0" * 64)
    monkeypatch.setenv("CG_AUTH_TOKEN", "t")
    c, h = TestClient(S.build_http_app()), {"Authorization": "Bearer t"}
    r = c.post("/api/v1/calls/transcribe", headers=h, json={"paths": [str(wav)], "unsorted": True}).json()
    assert r["refused"] == [] and r["queued"][0]["unsorted"] is True
    jid = r["queued"][0]["id"]
    assert jobs.wait_idle(30)
    lst = c.get("/api/v1/calls/jobs", headers=h).json()
    row = next(x for x in lst["jobs"] if x["id"] == jid)
    assert lst["to_sort"] == 1 and row["state"] == "to_sort" and row["suggestions"][0]["project"] == "tidewater"
    assert "Tidewater check-in.m4a" not in _docs(S)
    assert c.post(f"/api/v1/calls/jobs/{jid}/file", headers=h, json={"projects": []}).status_code == 400
    assert c.post("/api/v1/calls/jobs/0123456789ab/file", headers=h,
                  json={"projects": ["tidewater"]}).status_code == 404
    f = c.post(f"/api/v1/calls/jobs/{jid}/file", headers=h, json={"projects": ["tidewater"]}).json()
    assert f["results"][0]["ok"] and f["job"]["filed"][0]["project"] == "tidewater"
    assert c.post(f"/api/v1/calls/jobs/{jid}/discard", headers=h).status_code == 409
    u = c.post(f"/api/v1/calls/jobs/{jid}/unfile", headers=h, json={"project": "tidewater"}).json()
    assert u["job"]["state"] == "to_sort" and u["removed"]["project"] == "tidewater"
    s = c.post(f"/api/v1/calls/jobs/{jid}/suggest", headers=h).json()
    assert s["job"]["suggestions"][0]["project"] == "tidewater"
    assert c.post(f"/api/v1/calls/jobs/{jid}/discard", headers=h).json() == {"discarded": True}
    assert not sorting.kept_folder(jid).exists()
    monkeypatch.setenv("CG_READ_ONLY", "1")
    assert c.post(f"/api/v1/calls/jobs/{jid}/file", headers=h, json={"projects": ["x"]}).status_code == 403


def test_rest_finish_accepts_no_project(S, monkeypatch):
    _fake_build(monkeypatch)
    make_session(SID)
    monkeypatch.setenv("CG_AUTH_TOKEN", "t")
    c, h = TestClient(S.build_http_app()), {"Authorization": "Bearer t"}
    r = c.post("/api/v1/calls/recording/finish", headers=h, json={"session": SID, "unsorted": True}).json()
    assert r["job"]["unsorted"] is True and r["job"]["profile"] is None
    assert jobs.wait_idle(30)
    assert jobs.get(r["job"]["id"])["state"] == "to_sort"
    assert REC.manifest(SID)["unsorted"] is True and REC.manifest(SID)["memory"] is None
