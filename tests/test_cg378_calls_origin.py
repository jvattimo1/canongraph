"""cg378 — a call is only what was recorded in the app or deliberately brought in as a call.

A recording that arrived with documents (a folder import, a watched folder, a drop on Documents, an AI
app's ingest_file) is transcribed and kept as a searchable document; it is not a call. Every name here
is invented."""
import json
import os

import pytest
from starlette.testclient import TestClient

from canongraph.calls import audio, audio_transcript as AT, calllist, importer, jobs, origin, service, transcribe
from canongraph.calls import recording as REC
from canongraph.calls.model import Segment, Transcript
import canongraph.server as Srv
from tests.test_cg154_calls_to_sort import S, SID, _fake_build, make_session  # noqa: F401  (S: the fixture)

LINE = "The larch kiln upgrade is on track and Alder Works will send the plan on Friday."


def _tr():
    segs = [Segment("Speaker 1", 1.0, 8.0, "Where are we on the kiln upgrade?", [(1.0, "Where are we on the kiln upgrade?")]),
            Segment("Speaker 2", 9.0, 30.0, LINE, [(9.0, LINE)]),
            Segment("Speaker 1", 31.0, 40.0, "Good, thank you.", [(31.0, "Good, thank you.")])]
    return Transcript(title="Larch standup", started_at="2026-11-20", date_basis="file name",
                      duration_s=40.0, platform="Recording", segments=segs, format="audio")


STATS = {"audio_s": 40.0, "x_realtime": 40.0, "speakers": 2, "words": 30, "diarized": True}


@pytest.fixture()
def T(S, monkeypatch, tmp_path):
    monkeypatch.setattr(transcribe, "transcribe_file", lambda *a, **k: (_tr(), dict(STATS)))
    calllist.reset()
    yield S
    calllist.reset()


def _media(tmp_path, name="Larch standup.m4a"):
    p = tmp_path / name
    p.write_bytes(b"\0" * 64)
    return str(p)


def _docs(S):
    return [d["doc_id"] for d in S.list_documents(limit=500)["documents"]]


def _meta(S, doc_id):
    d = next(d for d in S._store().current_documents() if d["doc_id"] == doc_id)
    return d.get("extraction_meta") or {}


def _calls(S):
    return [c["doc_id"] for c in calllist.list_all(S)["calls"]]


# ── a recording that came with documents ─────────────────────────────────────────────────────

def test_folder_import_media_is_a_document_and_never_a_call(T, tmp_path):
    from canongraph import import_queue
    out = import_queue.enqueue(T, [_media(tmp_path)])
    assert jobs.wait_idle(30)
    j = jobs.jobs()[0]
    assert j["origin"] == "documents" and j["state"] == "done" and j["unsorted"] is False
    assert "Larch standup.m4a" in _docs(T)
    assert _meta(T, "Larch standup.m4a")["call"]["origin"] == "documents"      # a record, not a call for the person
    assert "kiln upgrade" in T._store().get_document("Larch standup.m4a")["text"]
    listing = calllist.list_all(T)
    assert listing["calls"] == [] and listing["total"] == 0 and listing["not_filed"] == 0
    assert calllist.not_filed_count() == 0
    assert service.person_call_documents(T._store()) == []
    assert [d["doc_id"] for d in service.call_documents(T._store())] == ["Larch standup.m4a"]   # privacy: still covered
    assert T.search("kiln upgrade Alder Works")                      # searchable
    assert out["queued"] == 1 and T._job_store().get_import(out["ids"][0])["state"] == "done"


def test_a_documents_job_is_saved_in_its_own_project_never_unsorted(T, tmp_path):
    from canongraph import import_queue
    import_queue.enqueue(T, [_media(tmp_path)], memory="tidewater")
    assert jobs.wait_idle(30)
    j = jobs.jobs()[0]
    assert j["profile"] == "tidewater" and j["unsorted"] is False and j["origin"] == "documents"
    assert "Larch standup.m4a" in [d["doc_id"] for d in T.list_documents(profile="tidewater", limit=50)["documents"]]
    assert "Larch standup.m4a" not in _docs(T)
    assert jobs.get(j["id"])["state"] == "done" and not [x for x in jobs.jobs() if x["state"] == "to_sort"]


def test_no_summary_or_follow_up_work_is_made_for_it(T, tmp_path, monkeypatch):
    from canongraph.calls import summary
    from canongraph import import_queue
    seen = []
    monkeypatch.setattr(summary, "after_recording", lambda *a, **k: seen.append(a))
    monkeypatch.setattr(summary, "after_unfiled_recording", lambda *a, **k: seen.append(a))
    import_queue.enqueue(T, [_media(tmp_path)])
    assert jobs.wait_idle(30)
    assert seen == []
    assert calllist.list_all(T)["calls"] == []
    assert service.list_calls(T)["calls"] == []


def test_the_answer_says_documents_not_calls(T, tmp_path):
    out = T.ingest_file(_media(tmp_path))
    assert out["transcribing"] is True and out["extracted"] is True
    assert "Documents" in out["reason"] and "Calls" not in out["reason"]
    assert jobs.wait_idle(30)
    from canongraph import import_queue
    rows = import_queue.enqueue(T, [_media(tmp_path, "Sorrel retro.m4a")])
    r = T._job_store().get_import(rows["ids"][0])
    assert "Documents" in json.dumps(r.get("result") or {}) and "Calls" not in json.dumps(r.get("result") or {})
    assert jobs.wait_idle(30)


def test_a_failed_documents_job_is_not_in_calls_but_on_its_import_row(T, tmp_path, monkeypatch):
    from canongraph import import_queue

    def boom(*a, **k):
        raise audio.AudioError("the sound could not be decoded", "audio_unreadable")
    monkeypatch.setattr(transcribe, "transcribe_file", boom)
    out = import_queue.enqueue(T, [_media(tmp_path)])
    assert jobs.wait_idle(30)
    j = jobs.jobs()[0]
    assert j["state"] == "failed" and j["origin"] == "documents"
    assert calllist.list_all(T)["calls"] == [] and calllist.list_all(T)["total"] == 0
    iid = out["ids"][0]
    row = T._job_store().get_import(iid)
    assert row["state"] == "failed" and "decoded" in (row.get("reason") or "")


# ── what IS a call ───────────────────────────────────────────────────────────────────────────

def test_a_file_added_on_the_calls_screen_is_a_call(T, tmp_path, monkeypatch):
    monkeypatch.setenv("CG_AUTH_TOKEN", "t")
    c, h = TestClient(T.build_http_app()), {"Authorization": "Bearer t"}
    r = c.post("/api/v1/calls/transcribe", headers=h, json={"paths": [_media(tmp_path)]}).json()
    assert r["refused"] == [] and r["queued"][0]["origin"] == "calls"
    assert jobs.wait_idle(30)
    did = jobs.jobs()[0]["doc_id"]                    # s1b: a file job has an id of its own
    assert did.startswith("Larch standup.m4a") and _calls(T) == [did]
    assert _meta(T, did)["call"]["origin"] == "calls"


def test_the_calls_screen_add_with_no_project_waits_to_be_filed_and_is_still_a_call(T, tmp_path, monkeypatch):
    from canongraph.calls import sorting
    monkeypatch.setenv("CG_AUTH_TOKEN", "t")
    c, h = TestClient(T.build_http_app()), {"Authorization": "Bearer t"}
    r = c.post("/api/v1/calls/transcribe", headers=h, json={"paths": [_media(tmp_path)], "unsorted": True}).json()
    jid = r["queued"][0]["id"]
    assert jobs.wait_idle(30)
    assert calllist.list_all(T)["not_filed"] == 1
    sorting.file(T, jid, ["tidewater"])
    got = calllist.list_all(T)
    assert [x["project"] for x in got["calls"]] == ["tidewater"] and got["not_filed"] == 0


def test_a_call_imported_from_another_platform_is_a_call(T):
    out = importer.import_call(T, {"title": "Alder weekly", "started": "2026-11-02T10:00:00Z",
                                   "source": {"platform": "Larch Meet"},
                                   "participants": [{"name": "Mara Lind"}, {"name": "Pat Okoro"}],
                                   "segments": [{"speaker": "Mara Lind", "start_s": 1, "text": LINE},
                                                {"speaker": "Pat Okoro", "start_s": 20, "text": "Revenue grew eight percent."},
                                                {"speaker": "Mara Lind", "start_s": 60, "text": "I will send the forecast."}]})
    assert out.get("added"), out
    assert [c["title"] for c in calllist.list_all(T)["calls"]] == ["Alder weekly"]


def test_a_recording_made_in_the_app_is_a_call(T, monkeypatch):
    _fake_build(monkeypatch)
    make_session(SID)
    out = REC.finish(T, SID)
    assert out["job"]["origin"] == "recorded"
    assert jobs.wait_idle(30)
    assert calllist.list_all(T)["total"] == 1 and calllist.list_all(T)["calls"][0]["source"] == "recorded"


# ── treat as a call, and back ─────────────────────────────────────────────────────────────────

def _tables(S):
    store = S._store()
    names = [r["name"] for r in store.query("SELECT name FROM sqlite_master WHERE type='table' "
                                            "AND name NOT LIKE 'sqlite_%' AND name NOT LIKE '%fts%' "
                                            "AND name NOT IN ('index_meta', 'chunk_ctx')")]
    from canongraph import namebook      # built by its own background worker, whenever that gets to it
    return {n: store.query(f'SELECT COUNT(*) AS n FROM "{n}"')[0]["n"] for n in names if n not in namebook.TABLES}


def _files(dd):
    import os
    out = {}
    for root, _dirs, names in os.walk(dd):
        for n in names:
            if "sqlite" in n or n in (origin.FILE_NAME, origin.LOCK_NAME) or n.endswith(".tmp"):
                continue
            p = os.path.join(root, n)
            with open(p, "rb") as fh:
                out[os.path.relpath(p, dd)] = fh.read()
    return out


def _seed_side_data(T, did):
    """What a person may have made of a call: a summary, a ticked action item, a note file."""
    from canongraph.calls import summary
    dd = T._resolved().data_dir
    d = __import__("pathlib").Path(dd) / "call-summaries"
    d.mkdir(parents=True, exist_ok=True)
    (d / f"{summary._key(did)}.json").write_text(json.dumps({"doc_id": did, "summary": "Alder sends the plan."}))
    (d / f"{summary._key(did)}.ticks.json").write_text(json.dumps({"doc_id": did, "events": [{"i": 1}]}))
    (__import__("pathlib").Path(dd) / "doc-notes-larch.json").write_text(json.dumps({did: ["pin", "a correction"]}))
    return dd


def test_switching_there_and_back_deletes_and_re_reads_nothing(T, tmp_path):
    from canongraph import import_queue
    import_queue.enqueue(T, [_media(tmp_path)])
    assert jobs.wait_idle(30)
    did = "Larch standup.m4a"
    dd = _seed_side_data(T, did)
    before_files, before_tables = _files(dd), _tables(T)
    n_jobs, n_imports = len(jobs.jobs()), len(T._job_store().imports())
    assert _calls(T) == []
    out = origin.treat_as_call(T, did)
    assert out == {"doc_id": did, "is_call": True}
    assert _calls(T) == [did]
    assert _files(dd) == before_files and _tables(T) == before_tables
    assert origin.overrides_of(dd) == {did: "calls"}
    again = origin.treat_as_call(T, did)
    assert again.get("unchanged") is True
    back = origin.treat_as_document(T, did)
    assert back == {"doc_id": did, "is_call": False}
    assert _calls(T) == [] and did in _docs(T)
    assert _files(dd) == before_files and _tables(T) == before_tables      # byte for byte, count for count
    assert len(jobs.jobs()) == n_jobs and len(T._job_store().imports()) == n_imports   # no ingest job made
    assert "kiln upgrade" in T._store().get_document(did)["text"]
    assert origin.overrides_of(dd) == {did: "documents"}


def test_a_kept_summary_stays_and_a_switched_call_is_listed(T, tmp_path):
    from canongraph import import_queue
    import_queue.enqueue(T, [_media(tmp_path)])
    assert jobs.wait_idle(30)
    did = "Larch standup.m4a"
    _seed_side_data(T, did)
    assert calllist.list_all(T)["calls"] == []
    origin.treat_as_call(T, did)
    got = calllist.list_all(T)["calls"]
    assert [c["doc_id"] for c in got] == [did]
    assert got[0]["can_treat_as_document"] is True
    assert (__import__("pathlib").Path(T._resolved().data_dir) / "call-summaries").is_dir()   # kept, not shown while a document


def test_the_document_row_says_plainly_whether_it_can_be_treated_as_a_call(T, tmp_path):
    from canongraph import import_queue
    import_queue.enqueue(T, [_media(tmp_path)])
    assert jobs.wait_idle(30)
    did = "Larch standup.m4a"

    def row():
        return next(d for d in T.documents_page(limit=100)["documents"] if d["doc_id"] == did)
    assert row()["can_treat_as_call"] is True
    origin.treat_as_call(T, did)
    assert row()["can_treat_as_call"] is False
    origin.treat_as_document(T, did)
    assert row()["can_treat_as_call"] is True


def test_a_hidden_older_call_carries_the_boolean_and_the_switch_brings_it_back(T, tmp_path):
    quiet = _old_call(T, tmp_path, "Larch quiet.m4a")
    calllist.reset()
    assert _calls(T) == []
    row = next(d for d in T.documents_page(limit=100)["documents"] if d["doc_id"] == quiet)
    assert row["can_treat_as_call"] is True
    assert origin.treat_as_call(T, quiet)["is_call"] is True
    assert _calls(T) == [quiet]


def test_no_ai_app_tool_or_action_can_switch_the_origin(T, tmp_path):
    import asyncio
    from canongraph import import_queue, slim
    from canongraph.calls import rest
    import_queue.enqueue(T, [_media(tmp_path)])
    assert jobs.wait_idle(30)
    did = "Larch standup.m4a"
    dd = T._resolved().data_dir
    # the tool surface an AI app sees: no tool by that name or about the origin
    tools = asyncio.run(Srv.mcp.list_tools())
    assert not [t.name for t in tools if "treat" in t.name or "origin" in t.name or "switch" in t.name]
    # the action surface (`manage`): every spelling is refused as an unknown action, and nothing is written
    for act in ("treat_as_call", "treat_as_document", "set_origin", "call_origin"):
        for args in ({"id": did}, {"doc_id": did}, {"id": did, "origin": "calls"}):
            out = slim.manage(act, args)
            assert isinstance(out, str) and "is_call" not in out       # the help text, not a switch
            assert origin.overrides_of(dd) == {}
    # `calls(id=)` and `call_import` cannot carry a switch either: a call_import record is never switchable
    assert _calls(T) == []
    assert not origin.path_of(dd).exists()
    # the engine route is the person's: the only callers are the two routes of the page
    assert {r.path for r in rest.routes() if "treat-as" in r.path} == {"/v1/calls/treat-as-call",
                                                                       "/v1/calls/treat-as-document"}
    allowed = open("desktop/src-tauri/allowed_routes.txt", encoding="utf-8").read()
    assert "POST /api/v1/calls/treat-as-call\n" in allowed and "POST /api/v1/calls/treat-as-document\n" in allowed


# ── H2: the origin and the recorded-here marker cannot be dropped by a big record ───────────

def _big_recording(origin_name="recorded"):
    names = {}
    segs = []
    for i in range(1, 13):
        who = f"Speaker {i}"
        names[who] = f"Zoë Ångström-Øberg {i:02d}"
        segs.append(Segment(who, float(i), float(i) + 0.9, f"Item {i} on the larch plan.", [(float(i), f"Item {i} on the larch plan.")]))
    tr = Transcript(title="Larch weekly", started_at="2026-11-20", date_basis="recording", duration_s=60.0,
                    platform="Recorded on this Mac", segments=segs, format="audio")
    rec = {"session": "sess-big", "me": "Rhea Okafor", "consent_told": True, "layout": "management",
           "system_audio": True, "partial": {"label": "began late " + "x" * 190}}
    return AT.build(tr, dict(transcribe.ENGINE, diarized=True, audio_s=60.0), names=names, recording=rec)


def test_a_big_recorded_call_still_lists_as_a_call(T, tmp_path):
    p = tmp_path / "Larch big.transcript.json"
    p.write_bytes(_big_recording())
    out = T.ingest_own_file(str(p), "Larch big.m4a")
    assert out["extracted"], out
    call = _meta(T, "Larch big.m4a")["call"]
    assert len(json.dumps(AT.parse(p.read_bytes(), "x").extra)) >= 1200          # over the cap
    assert call["origin"] == "recorded" and call["recording"]["session"] == "sess-big"
    calllist.reset()
    assert _calls(T) == ["Larch big.m4a"]
    assert origin.switchable(call) is False


def test_older_stored_shapes_that_lost_their_markers_are_recognised_where_a_field_allows():
    side = origin.Side(None)
    # an older live recording whose `extra` was dropped: only the platform is left
    rec = {"format": "audio", "platform": "Recorded on this Mac", "speakers": 3}
    assert origin.effective_origin(rec, "a", "a.transcript.json", side) == "calls"
    assert origin.switchable(rec) is False
    # an older FILE call whose `extra` was dropped, with named speakers still in `participants`: acted on
    named = {"format": "audio", "platform": "Recording", "participants": [{"name": "Mara Lind"}]}
    assert origin.effective_origin(named, "b", "b.transcript.json", side) == "calls"
    # one with nothing left is a document, as before
    bare = {"format": "audio", "platform": "Recording", "participants": []}
    assert origin.effective_origin(bare, "c", "c.transcript.json", side) == "documents"
    # (not recoverable: a typed title lives in a side file and is found; a ticked item too; but a
    # renamed speaker of a file call whose record lost both `audio` and its participants is not)


# ── H3: the privacy list covers every call record, whatever its origin ───────────────────────

def test_the_privacy_list_holds_a_documents_origin_transcript(T, tmp_path):
    from canongraph import import_queue, rereading
    import_queue.enqueue(T, [_media(tmp_path)])
    assert jobs.wait_idle(30)
    did = "Larch standup.m4a"
    assert did not in [d["doc_id"] for d in service.person_call_documents(T._store())]
    assert did in [d["doc_id"] for d in service.call_documents(T._store())]
    assert did in rereading._call_ids(T)
    origin.treat_as_call(T, did)
    origin.treat_as_document(T, did)
    assert did in rereading._call_ids(T)


def test_an_older_hidden_call_stays_on_the_privacy_list(T, tmp_path):
    quiet = _old_call(T, tmp_path, "Larch quiet.m4a")
    from canongraph import rereading
    assert quiet in rereading._call_ids(T)


# ── M1: a job made before the upgrade is a call ──────────────────────────────────────────────

def test_a_job_with_no_origin_is_a_call_unless_it_is_a_session():
    assert origin.job_origin({"state": "queued"}) == "calls"
    assert origin.job_origin({"state": "failed", "unsorted": True}) == "calls"
    assert origin.job_origin({"state": "queued", "session": "s1"}) == "recorded"
    assert origin.job_origin({"origin": "documents"}) == "documents"


def test_an_old_queued_job_saves_as_a_call_and_an_old_failed_job_is_listed(T, tmp_path, monkeypatch):
    p = _media(tmp_path)
    j = jobs.submit(T, p)
    with jobs._LOCK:
        jobs._JOBS[j["id"]].pop("origin", None)               # as a job stored before the upgrade
    assert jobs.wait_idle(30)
    did = jobs.jobs()[0]["doc_id"]                    # s1b: a file job has an id of its own
    assert did.startswith("Larch standup.m4a") and _calls(T) == [did]
    assert _meta(T, did)["call"]["origin"] == "calls"

    def boom(*a, **k):
        raise audio.AudioError("the sound could not be decoded", "audio_unreadable")
    monkeypatch.setattr(transcribe, "transcribe_file", boom)
    j2 = jobs.submit(T, _media(tmp_path, "Sorrel old.m4a"))
    with jobs._LOCK:
        jobs._JOBS[j2["id"]].pop("origin", None)
    assert jobs.wait_idle(30)
    assert jobs.get(j2["id"])["state"] == "failed"
    rows = calllist.list_all(T)["calls"]
    assert any(r.get("job_id") == j2["id"] and r["state"] == "failed" for r in rows)


# ── M2: a failed recording row retries as a transcription ────────────────────────────────────

def test_retrying_a_failed_audio_import_row_queues_a_transcription(T, tmp_path, monkeypatch):
    from canongraph import import_queue
    state = {"fail": True}

    def flaky(*a, **k):
        if state["fail"]:
            raise audio.AudioError("the sound could not be decoded", "audio_unreadable")
        return _tr(), dict(STATS)
    monkeypatch.setattr(transcribe, "transcribe_file", flaky)
    out = import_queue.enqueue(T, [_media(tmp_path)])
    assert jobs.wait_idle(30)
    iid = out["ids"][0]
    assert T._job_store().get_import(iid)["state"] == "failed"
    state["fail"] = False
    assert import_queue.retry_failed(T, [iid]) == 1
    assert jobs.wait_idle(30)
    assert T._job_store().get_import(iid)["state"] in ("done", "searchable")
    assert "Larch standup.m4a" in _docs(T)
    assert _calls(T) == []


def test_a_failed_ingest_file_transcription_leaves_a_failed_import_row(T, tmp_path, monkeypatch):
    def boom(*a, **k):
        raise audio.AudioError("the sound could not be decoded", "audio_unreadable")
    monkeypatch.setattr(transcribe, "transcribe_file", boom)
    out = T.ingest_file(_media(tmp_path))
    assert out["transcribing"] is True
    assert jobs.wait_idle(30)
    rows = [r for r in T._job_store().imports() if r["state"] == "failed"]
    assert len(rows) == 1 and "decoded" in (rows[0].get("reason") or "")
    assert calllist.list_all(T)["calls"] == []


def test_the_routes_switch_and_refuse_what_cannot_switch(T, tmp_path, monkeypatch):
    from canongraph import import_queue
    monkeypatch.setenv("CG_AUTH_TOKEN", "t")
    c, h = TestClient(T.build_http_app()), {"Authorization": "Bearer t"}
    import_queue.enqueue(T, [_media(tmp_path)])
    assert jobs.wait_idle(30)
    assert c.post("/api/v1/calls/treat-as-call", headers=h, json={"id": "Larch standup.m4a"}).json()["is_call"] is True
    assert c.post("/api/v1/calls/treat-as-call", headers=h, json={}).status_code == 400
    assert c.post("/api/v1/calls/treat-as-call", headers=h, json={"id": "nothing.m4a"}).status_code == 404
    _fake_build(monkeypatch)
    make_session(SID)
    REC.finish(T, SID)
    assert jobs.wait_idle(30)
    recorded = [x for x in _calls(T) if x != "Larch standup.m4a"]
    assert len(recorded) == 1
    r = c.post("/api/v1/calls/treat-as-document", headers=h, json={"id": recorded[0]})
    assert r.status_code == 409                                   # recorded in the app: always a call


# ── older data: read at the time of listing, nothing rewritten ───────────────────────────────

def _old_call(S, tmp_path, name):
    """A call as the old code stored it: a recording FILE's record with no origin."""
    data = AT.build(_tr(), dict(transcribe.ENGINE, diarized=True, audio_s=40.0))
    p = tmp_path / (name + ".transcript.json")
    p.write_bytes(data)
    out = S.ingest_own_file(str(p), name)
    assert out["extracted"] and out.get("call"), out
    return out["doc_id"]


def test_an_old_file_call_nobody_touched_leaves_the_list_one_with_a_typed_title_stays(T, tmp_path):
    quiet = _old_call(T, tmp_path, "Larch quiet.m4a")
    titled = _old_call(T, tmp_path, "Larch titled.m4a")
    calllist.reset()
    assert _calls(T) == []                                   # no origin, no action: both are documents now
    calllist.set_title(T, titled, None, "Larch kiln review")
    assert _calls(T) == [titled]
    assert quiet in _docs(T) and titled in _docs(T)          # nothing was removed or rewritten
    assert "call" in _meta(T, quiet)
    assert quiet not in [d["doc_id"] for d in service.person_call_documents(T._store())]
    assert quiet in [d["doc_id"] for d in service.call_documents(T._store())]      # privacy list keeps it
    back = origin.treat_as_call(T, quiet)
    assert back["is_call"] is True
    assert set(_calls(T)) == {quiet, titled}


# ═══ fix round 2 ═════════════════════════════════════════════════════════════════════════════

def _add_on_calls_screen(T, tmp_path, monkeypatch, name="Larch standup.m4a", unsorted=False):
    monkeypatch.setenv("CG_AUTH_TOKEN", "t")
    c, h = TestClient(T.build_http_app()), {"Authorization": "Bearer t"}
    r = c.post("/api/v1/calls/transcribe", headers=h, json={"paths": [_media(tmp_path, name)], "unsorted": unsorted}).json()
    assert r["refused"] == []
    assert jobs.wait_idle(30)
    return c, h


# ── M1: a switch does not outlive its document, and binds only a call that can be switched ──

def test_a_switch_leaves_with_its_document_so_the_same_name_added_later_is_a_call(T, tmp_path, monkeypatch):
    _add_on_calls_screen(T, tmp_path, monkeypatch)
    did = jobs.jobs()[0]["doc_id"]
    assert _calls(T) == [did]
    assert origin.treat_as_document(T, did)["is_call"] is False
    assert _calls(T) == [] and origin.overrides_of(T._resolved().data_dir) == {did: "documents"}
    T.forget_document(did, cascade=True)
    assert origin.overrides_of(T._resolved().data_dir) == {}        # the entry went with the document
    _add_on_calls_screen(T, tmp_path, monkeypatch)
    assert jobs.jobs()[0]["doc_id"] == did                          # s1b: the same recording again keeps its id
    assert _calls(T) == [did]                                       # a deliberate call is not demoted


def test_a_stale_entry_on_a_recorded_call_is_ignored(T, monkeypatch):
    _fake_build(monkeypatch)
    make_session(SID)
    REC.finish(T, SID)
    assert jobs.wait_idle(30)
    [did] = _calls(T)
    dd = T._resolved().data_dir
    origin._put(dd, did, "documents")                  # an entry left behind by a document of the same name
    calllist.reset()
    assert _calls(T) == [did]
    row = next(d for d in T.documents_page(limit=100)["documents"] if d["doc_id"] == did)
    assert row["can_treat_as_call"] is False           # and it is not offered as a document either


# ── M2: a retry that succeeds closes the import row; "Retry failed" never transcribes twice ──

def _row_is(T, iid, state, within=10.0):
    """The row is written just after its job ends, so an idle queue does not mean it is there yet."""
    import time
    end = time.monotonic() + within
    while T._job_store().get_import(iid)["state"] != state and time.monotonic() < end:
        time.sleep(0.02)
    assert T._job_store().get_import(iid)["state"] == state


def test_a_documents_job_that_succeeds_on_retry_marks_its_row_done(T, tmp_path, monkeypatch):
    from canongraph import import_queue
    state = {"fail": True}

    def flaky(*a, **k):
        if state["fail"]:
            raise audio.AudioError("the sound could not be decoded", "audio_unreadable")
        return _tr(), dict(STATS)
    monkeypatch.setattr(transcribe, "transcribe_file", flaky)
    out = import_queue.enqueue(T, [_media(tmp_path)])
    assert jobs.wait_idle(30)
    iid = out["ids"][0]
    _row_is(T, iid, "failed")
    jid = jobs.jobs()[0]["id"]
    state["fail"] = False
    assert jobs.retry(T, jid) is not None
    assert jobs.wait_idle(30)
    _row_is(T, iid, "done")
    n = len(jobs.jobs())
    assert import_queue.retry_failed(T) == 0                  # nothing failed: no second transcription
    assert len(jobs.jobs()) == n


def test_retry_failed_skips_a_row_whose_job_already_succeeded(T, tmp_path, monkeypatch):
    from canongraph import import_queue
    out = import_queue.enqueue(T, [_media(tmp_path)])
    assert jobs.wait_idle(30)
    iid = out["ids"][0]
    jid = jobs.jobs()[0]["id"]
    T._job_store().finish_import(iid, "failed", reason="stale", result={"job_id": jid})   # a row left saying failed
    n = len(jobs.jobs())
    assert import_queue.retry_failed(T, [iid]) == 0
    assert len(jobs.jobs()) == n


# ── M3: a documents job that fails with no trace, twice over ────────────────────────────────

def test_a_job_lost_in_restart_recovery_closes_its_row_as_failed(T, tmp_path):
    from canongraph.private_fs import write_private
    import time
    js = T._job_store()
    path = _media(tmp_path)
    iid = js.add_imports([path])[0]["import_id"]
    js.finish_import(iid, "done", result={"extracted": True, "transcribing": True})
    jobs.reset()
    job = {"id": "lost00000001", "name": "Larch standup.m4a", "state": "queued", "progress": 0.0, "stage": "x",
           "created_at": time.time(), "started_at": None, "finished_at": None,
           "staged": str(tmp_path / "gone" / "Larch standup.m4a"), "profile": T._resolved().name,
           "data_dir": T._resolved().data_dir, "keep_audio": False, "error": None, "code": None, "doc_id": None,
           "origin": "documents", "import_id": iid, "src_path": path}
    write_private(jobs._state_file(), json.dumps([job]))
    os.utime(jobs._state_file(), (time.time() - 1200, time.time() - 1200))      # written by an older version, untouched for 20 minutes (L4)
    jobs.recover()
    assert jobs.get("lost00000001")["state"] == "failed"
    row = js.get_import(iid)
    assert row["state"] == "failed" and "lost" in json.dumps(row.get("result") or {})


def test_a_failure_whose_import_row_was_cleared_makes_a_new_failed_row(T, tmp_path, monkeypatch):
    import threading
    from canongraph import import_queue
    gate = threading.Event()

    def slow_fail(*a, **k):
        gate.wait(20)
        raise audio.AudioError("the sound could not be decoded", "audio_unreadable")
    monkeypatch.setattr(transcribe, "transcribe_file", slow_fail)
    out = import_queue.enqueue(T, [_media(tmp_path)])
    iid = out["ids"][0]
    assert T._job_store().clear_imports() >= 1                 # the person clears the settled row while the job waits
    assert T._job_store().get_import(iid) is None
    gate.set()
    assert jobs.wait_idle(30)
    failed = [r for r in T._job_store().imports() if r["state"] == "failed"]
    assert len(failed) == 1 and "decoded" in (failed[0].get("reason") or "")


# ── M4: what counts as a person's action, and which project's hand-filing counts ────────────

def test_a_follow_up_mark_keeps_an_older_call_and_a_stored_summary_alone_does_not(T, tmp_path):
    from pathlib import Path
    from canongraph.calls import summary
    marked = _old_call(T, tmp_path, "Larch marked.m4a")
    summed = _old_call(T, tmp_path, "Larch summed.m4a")
    idle = _old_call(T, tmp_path, "Larch idle.m4a")
    calllist.reset()
    assert _calls(T) == []
    d = Path(T._resolved().data_dir) / "call-summaries"
    d.mkdir(parents=True, exist_ok=True)
    (d / "_since_marks.json").write_text(json.dumps({marked: {"abc": {"status": "done"}}}))
    (d / f"{summary._key(summed)}.json").write_text(json.dumps({"doc_id": summed, "summary": {}}))
    calllist.reset()
    # a stored summary is no sign the person acted: the catch-up writes one for every listed call
    assert set(_calls(T)) == {marked} and idle not in _calls(T) and summed not in _calls(T)
    ids = [x["doc_id"] for x in service.person_call_documents(T._store(), T._resolved().name)]
    assert set(ids) == {marked}


def _write_filed_job(T, doc_id, project):
    import time
    from canongraph.private_fs import write_private
    jobs.reset()                                             # an engine that has not listed the jobs yet
    j = {"id": "hand00000001", "name": doc_id, "state": "done", "progress": 1.0, "stage": "Done",
         "created_at": time.time(), "started_at": None, "finished_at": time.time(), "staged": None,
         "profile": None, "data_dir": None, "keep_audio": False, "error": None, "code": None, "doc_id": None,
         "unsorted": True, "filed": [{"project": project, "doc_id": doc_id, "at": time.time()}], "suggestions": []}
    write_private(jobs._state_file(), json.dumps([j]))


def test_filed_by_hand_is_read_with_the_job_list_loaded_and_for_the_calls_own_project(T, tmp_path):
    did = _old_call(T, tmp_path, "Larch hand.m4a")
    calllist.reset()
    name = T._resolved().name
    _write_filed_job(T, did, name)
    assert [x["doc_id"] for x in service.person_call_documents(T._store(), name)] == [did]    # jobs loaded on demand
    assert [x["doc_id"] for x in service.list_calls(T)["calls"]] == [did]
    _write_filed_job(T, did, "tidewater")                    # hand-filed in ANOTHER project with the same id
    assert service.person_call_documents(T._store(), name) == []
    assert service.list_calls(T)["calls"] == []


# ── L3: no staged copy left behind ──────────────────────────────────────────────────────────

def _staged_dirs():
    q = jobs.queue_dir()
    return [p for p in os.listdir(q) if os.path.isdir(q / p)] if q.exists() else []


def test_a_failed_queuing_leaves_no_staged_copy(T, tmp_path):
    before = _staged_dirs()

    def boom(job):
        raise RuntimeError("the row could not be written")
    with pytest.raises(RuntimeError):
        jobs.submit(T, _media(tmp_path), origin="documents", on_queued=boom)
    assert _staged_dirs() == before


def test_a_retry_that_makes_a_new_job_drops_the_old_staged_copy(T, tmp_path, monkeypatch):
    from canongraph import import_queue
    state = {"fail": True}

    def flaky(*a, **k):
        if state["fail"]:
            raise audio.AudioError("the sound could not be decoded", "audio_unreadable")
        return _tr(), dict(STATS)
    monkeypatch.setattr(transcribe, "transcribe_file", flaky)
    out = import_queue.enqueue(T, [_media(tmp_path)])
    assert jobs.wait_idle(30)
    old = jobs.jobs()[0]["id"]
    old_dir = os.path.dirname(jobs._JOBS[old]["staged"])
    assert os.path.isdir(old_dir)
    state["fail"] = False
    assert import_queue.retry_failed(T, out["ids"]) == 1
    assert jobs.wait_idle(30)
    assert not os.path.exists(old_dir)


# ── L4: the person-facing call routes answer "not a call" for a documents-origin transcript ──

def test_call_routes_say_not_a_call_for_a_documents_origin_transcript(T, tmp_path, monkeypatch):
    from canongraph import import_queue
    monkeypatch.setenv("CG_AUTH_TOKEN", "t")
    c, h = TestClient(T.build_http_app()), {"Authorization": "Bearer t"}
    import_queue.enqueue(T, [_media(tmp_path)])
    assert jobs.wait_idle(30)
    did = "Larch standup.m4a"
    for path in ("digest", "speakers", "summary"):
        assert c.get(f"/api/v1/calls/{path}", headers=h, params={"id": did}).status_code == 404, path
    assert c.post("/api/v1/calls/summary", headers=h, json={"id": did, "engine": "rules"}).status_code == 404
    assert importer.one(T, did)["code"] == "not_a_call"
    assert service.get_call(T, did).get("error") is None            # the document reader's turn view still works
    assert c.get("/api/v1/calls/get", headers=h, params={"id": did}).status_code == 200
    origin.treat_as_call(T, did)                                     # once the person treats it as a call, they answer
    assert c.get("/api/v1/calls/digest", headers=h, params={"id": did}).status_code == 200
    assert c.get("/api/v1/calls/speakers", headers=h, params={"id": did}).status_code == 200
    assert "error" not in importer.one(T, did)


# ── L6: a corrupt side file is never written over ──────────────────────────────────────────

def test_a_corrupt_side_file_refuses_the_switch_and_is_kept(T, tmp_path):
    from canongraph import import_queue
    import_queue.enqueue(T, [_media(tmp_path)])
    assert jobs.wait_idle(30)
    dd = T._resolved().data_dir
    p = origin.path_of(dd)
    p.write_text('{"Alder old.m4a": "documents", "oops', encoding="utf-8")
    before = p.read_bytes()
    out = origin.treat_as_call(T, "Larch standup.m4a")
    assert out.get("code") == "side_file_unreadable" and "nothing was changed" in out["error"]
    assert p.read_bytes() == before
    assert origin.drop(dd, "Larch standup.m4a") is False and p.read_bytes() == before
    p.write_text(json.dumps({"Alder old.m4a": "documents"}), encoding="utf-8")     # a good file: the switch adds to it
    assert origin.treat_as_call(T, "Larch standup.m4a")["is_call"] is True
    assert origin.overrides_of(dd) == {"Alder old.m4a": "documents", "Larch standup.m4a": "calls"}
    assert (p.parent / origin.LOCK_NAME).exists()                                     # taken under the cross-process lock


# ── L7: a call of another visible project can be treated as a document ─────────────────────

def test_a_call_in_another_project_says_it_can_be_treated_as_a_document(T, tmp_path):
    data = transcribe.build_bytes(_tr(), dict(STATS), origin="calls")
    p = tmp_path / "Alder weekly.m4a.transcript.json"
    p.write_bytes(data)
    out = T.ingest_own_file(str(p), "Alder weekly.m4a", "tidewater")
    assert out["extracted"], out
    calllist.reset()
    got = calllist.read_project_call(T, "tidewater", "Alder weekly.m4a")
    assert got["can_treat_as_document"] is True
    rec = transcribe.build_bytes(_tr(), dict(STATS), origin="documents")
    p2 = tmp_path / "Birch sync.m4a.transcript.json"
    p2.write_bytes(rec)
    assert T.ingest_own_file(str(p2), "Birch sync.m4a", "tidewater")["extracted"]
    assert calllist.read_project_call(T, "tidewater", "Birch sync.m4a")["can_treat_as_document"] is False


def test_a_hand_filed_call_switched_to_a_document_can_still_be_unfiled(T, tmp_path, monkeypatch):
    from canongraph.calls import sorting
    _add_on_calls_screen(T, tmp_path, monkeypatch, unsorted=True)
    jid = jobs.jobs()[0]["id"]
    sorting.file(T, jid, ["tidewater"])
    did = jobs.get(jid)["doc_id"]
    assert origin.treat_as_document(T, did, "tidewater")["is_call"] is False
    out = calllist.unfile(T, did, "tidewater")
    assert out["ok"] is True


# ── review 3 ───────────────────────────────────────────────────────────────────────────────

def test_the_switch_is_kept_and_put_back_with_what_not_a_call_keeps(T, tmp_path):
    """"Not a call" then Undo forgets and re-adds the document; the person's switch must come back with it."""
    from canongraph.calls import notcall, origin
    dd = T._resolved().data_dir
    origin._put(dd, "Rowan sync.m4a", "calls")
    kept = notcall._kept_beside(T, "Rowan sync.m4a")
    assert kept["switch"] == "calls"
    assert origin.drop(dd, "Rowan sync.m4a") and "Rowan sync.m4a" not in origin.overrides_of(dd)
    notcall._put_back_beside(T, "Rowan sync.m4a", kept)
    assert origin.overrides_of(dd).get("Rowan sync.m4a") == "calls"


def test_retry_failed_reads_the_saved_jobs_before_deciding(T, monkeypatch):
    seen = []
    monkeypatch.setattr(jobs, "refresh", lambda: seen.append(1))
    jobs.release_failed("0123456789ab")
    assert seen == [1]
