"""cg189 — an upload belongs to the project it was dropped into, whatever is open afterwards.

The page used to send every chunk of an upload to the ACTIVE project, so files dropped into
"Larch" and sent after a switch landed in "Alder". `POST /v1/imports` now takes `memory`: the files
are queued in THAT project's job store and read by THAT project's ingest worker (or, without worker
processes, its reader thread). Non-active projects are read AT ONCE, not parked: the worker
supervisor runs one ingest worker per project (`bgworker.ensure(resolved, "ingest")`).
"""
import os
import time

import pytest
from starlette.testclient import TestClient

TOKEN = "cg189-token"


@pytest.fixture()
def api(tmp_path, monkeypatch):
    docs = tmp_path / "docs"
    docs.mkdir()
    monkeypatch.setenv("CANONGRAPH_HOME", str(tmp_path / "cg"))
    monkeypatch.setenv("CG_INGEST_ROOTS", str(docs))
    monkeypatch.setenv("CG_SPOTTER", "off")
    monkeypatch.setenv("CG_AUTH_TOKEN", TOKEN)
    for v in ("CG_TOPOLOGY", "CG_DATA_DIR", "CG_BACKEND", "CANONGRAPH_PROFILE", "CG_READ_ONLY",
              "CG_TOKENS", "CG_EXTRACTION_MODE"):
        monkeypatch.delenv(v, raising=False)
    import canongraph.server as S
    from canongraph import profile as P
    P.create_profile("Larch")
    P.create_profile("Alder")
    P.set_active_profile("Larch")
    S._reset_backend()
    client = TestClient(S.build_http_app())
    client.headers.update({"Authorization": f"Bearer {TOKEN}"})
    yield client, S, docs
    S._reset_backend()


def _file(docs, name, text):
    p = docs / name
    p.write_text(text)
    return str(p)


def _rows(S, memory):
    with S._bind_profile(memory):
        return S._job_store().imports(0)


def _docs(S, memory):
    with S._bind_profile(memory):
        return sorted(d["doc_id"] for d in S._store().current_documents())


def _drain(S, memories, timeout=90.0):
    from canongraph import import_queue as Q
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        pending = 0
        for m in memories:
            with S._bind_profile(m):
                pending += S._job_store().imports_pending()
        if not pending and not Q.readers_alive():
            return
        time.sleep(0.05)
    raise AssertionError("the import queues never drained")


def test_paths_posted_with_a_non_active_project_land_in_its_store_and_are_read_there(api):
    client, S, docs = api
    f = _file(docs, "lease.md", "# Lease\nThe Antwerp lease was approved in May.\n")
    r = client.post("/api/v1/imports", json={"paths": [f], "memory": "Alder"})
    assert r.status_code == 200, r.text
    assert r.json()["queued"] == 1 and len(r.json()["ids"]) == 1
    assert _rows(S, "Larch") == []                       # nothing in the active project's queue
    assert [x["path"] for x in _rows(S, "Alder")] == [f]
    _drain(S, ["Larch", "Alder"])
    # exactly one project holds the document (search both)
    assert _docs(S, "Alder") == ["lease.md"]
    assert _docs(S, "Larch") == []
    assert _rows(S, "Alder")[0]["state"] in ("searchable", "unchanged")


def test_a_non_active_project_is_read_at_once_by_its_own_ingest_worker(api, monkeypatch):
    """Desktop (process mode): the supervisor can run a worker for any project, so a project that
    is not open is read now. The worker asked for is the NAMED project's, never the active one's."""
    client, S, docs = api
    monkeypatch.setenv("CG_EXTRACTION_MODE", "process")
    from canongraph import bgworker
    asked = []
    monkeypatch.setattr(bgworker, "ensure", lambda resolved, lane: asked.append((resolved.name, lane)))
    f = _file(docs, "a.md", "Alder only.\n")
    r = client.post("/api/v1/imports", json={"paths": [f], "memory": "Alder"})
    assert r.status_code == 200, r.text
    assert set(asked) == {("Alder", "ingest")}            # a waiting import may ask for it again
    assert _rows(S, "Larch") == [] and len(_rows(S, "Alder")) == 1
    asked.clear()
    client.post("/api/v1/imports", json={"paths": [f]})   # no memory: the active project, as before
    assert set(asked) == {("Larch", "ingest")}


def test_two_projects_are_read_side_by_side_by_their_own_readers(api):
    client, S, docs = api
    fa = _file(docs, "one.md", "Larch file about harbours.\n")
    fb = _file(docs, "two.md", "Alder file about orchards.\n")
    assert client.post("/api/v1/imports", json={"paths": [fa], "memory": "Larch"}).status_code == 200
    assert client.post("/api/v1/imports", json={"paths": [fb], "memory": "Alder"}).status_code == 200
    _drain(S, ["Larch", "Alder"])
    assert _docs(S, "Larch") == ["one.md"]
    assert _docs(S, "Alder") == ["two.md"]


def test_an_unknown_project_is_404_and_nothing_is_queued(api):
    client, S, docs = api
    f = _file(docs, "x.md", "x\n")
    r = client.post("/api/v1/imports", json={"paths": [f], "memory": "Nowhere"})
    assert r.status_code == 404 and r.json()["reason"] == "unknown_memory"
    assert _rows(S, "Larch") == [] and _rows(S, "Alder") == []
    r = client.get("/api/v1/imports", params={"memory": "Nowhere"})
    assert r.status_code == 404 and r.json()["reason"] == "unknown_memory"
    r = client.post("/api/v1/imports/retry", json={"memory": "Nowhere"})
    assert r.status_code == 404
    r = client.post("/api/v1/imports/clear", json={"memory": "Nowhere"})
    assert r.status_code == 404
    r = client.post("/api/v1/imports", json={"paths": [f], "memory": 7})
    assert r.status_code == 400 and _rows(S, "Larch") == []


def test_get_with_memory_answers_that_projects_rows_not_the_active_ones(api):
    """import_id is numbered per project: id 1 names a DIFFERENT file in each."""
    client, S, docs = api
    fa = _file(docs, "larch-note.md", "Larch note.\n")
    fb = _file(docs, "alder-note.md", "Alder note.\n")
    client.post("/api/v1/imports", json={"paths": [fa]})
    client.post("/api/v1/imports", json={"paths": [fb], "memory": "Alder"})
    _drain(S, ["Larch", "Alder"])
    a = client.get("/api/v1/imports", params={"ids": "1", "memory": "Alder"}).json()
    b = client.get("/api/v1/imports", params={"ids": "1"}).json()
    c = client.get("/api/v1/imports", params={"ids": "1", "memory": "Larch"}).json()
    assert [i["name"] for i in a["items"]] == ["alder-note.md"]
    assert [i["name"] for i in b["items"]] == ["larch-note.md"]
    assert b["items"] == c["items"]                      # naming the active project = no memory


def test_without_memory_the_behaviour_is_unchanged(api):
    client, S, docs = api
    f = _file(docs, "plain.md", "Plain.\n")
    r = client.post("/api/v1/imports", json={"paths": [f]})
    assert r.status_code == 200
    assert sorted(r.json()) == ["ids", "queued", "refused", "skipped_failed", "skipped_unchanged"]
    assert r.json()["queued"] == 1 and r.json()["ids"] == [1]
    _drain(S, ["Larch"])
    snap = client.get("/api/v1/imports").json()
    assert sorted(snap) == ["counts", "extraction", "items", "stages", "total"]
    assert _docs(S, "Larch") == ["plain.md"] and _rows(S, "Alder") == []
    # an empty or absent `memory` is "the active project" too
    assert client.post("/api/v1/imports", json={"paths": [f], "memory": ""}).status_code == 200


def test_read_only_mode_refuses_before_anything_is_queued(api, monkeypatch):
    client, S, docs = api
    f = _file(docs, "ro.md", "ro\n")
    monkeypatch.setenv("CG_READ_ONLY", "1")
    r = client.post("/api/v1/imports", json={"paths": [f], "memory": "Alder"})
    assert r.status_code == 403
    assert client.post("/api/v1/imports/clear", json={"memory": "Alder"}).status_code == 403
    assert client.post("/api/v1/imports/retry", json={"memory": "Alder"}).status_code == 403
    monkeypatch.delenv("CG_READ_ONLY")
    assert _rows(S, "Larch") == [] and _rows(S, "Alder") == []


def test_a_path_outside_the_roots_is_refused_in_the_named_project_only(api, tmp_path):
    client, S, docs = api
    outside = tmp_path / "elsewhere.md"
    outside.write_text("nope\n")
    r = client.post("/api/v1/imports", json={"paths": [str(outside)], "memory": "Alder"})
    assert r.status_code == 200 and r.json()["refused"] == 1 and r.json()["queued"] == 0
    rows = _rows(S, "Alder")
    assert len(rows) == 1 and rows[0]["state"] == "failed"
    assert rows[0]["result"]["reason_code"] == "outside_ingest_roots"
    assert _rows(S, "Larch") == []
    _drain(S, ["Larch", "Alder"])
    assert _docs(S, "Alder") == [] and _docs(S, "Larch") == []


def test_retry_and_clear_act_on_the_named_project(api, tmp_path):
    client, S, docs = api
    outside = tmp_path / "elsewhere.md"
    outside.write_text("nope\n")
    client.post("/api/v1/imports", json={"paths": [str(outside)], "memory": "Alder"})
    client.post("/api/v1/imports", json={"paths": [str(outside)]})
    assert len(_rows(S, "Alder")) == 1 and len(_rows(S, "Larch")) == 1
    r = client.post("/api/v1/imports/clear", json={"memory": "Alder"})
    assert r.status_code == 200 and r.json()["cleared"] == 1
    assert _rows(S, "Alder") == [] and len(_rows(S, "Larch")) == 1
    # a bodyless clear is still the active project's
    assert client.post("/api/v1/imports/clear").json()["cleared"] == 1
    assert _rows(S, "Larch") == []


def test_the_legacy_single_file_route_already_takes_a_project(api):
    """The page's fallback for an engine without the queue sends `profile` (the route's own name
    for the project): the file is read into THAT project."""
    client, S, docs = api
    f = _file(docs, "legacy.md", "Legacy path.\n")
    r = client.post("/api/v1/ingest_file", json={"path": f, "profile": "Alder"})
    assert r.status_code == 200 and r.json()["extracted"] is True
    assert _docs(S, "Alder") == ["legacy.md"] and _docs(S, "Larch") == []


def test_a_recording_on_the_legacy_route_is_transcribed_for_the_named_project(api, monkeypatch):
    """cg190: `/v1/ingest_file` with `profile` (the page's legacy mode, a watched folder of another
    project) and a RECORDING: the transcription job must belong to the named project, not to the
    one that happens to be active (the job records `S._resolved()` when it is queued)."""
    client, S, docs = api
    from canongraph.calls import jobs as J
    seen = []

    def fake_submit(S_, path, *a, **k):
        seen.append(S_._resolved().name)
        return {"id": "job1"}
    monkeypatch.setattr(J, "submit", fake_submit)
    f = _file(docs, "standup.m4a", "not really audio")
    r = client.post("/api/v1/ingest_file", json={"path": f, "profile": "Alder"})
    assert r.status_code == 200, r.text
    assert seen == ["Alder"]
    r = client.post("/api/v1/ingest_file", json={"path": f, "profile": "Nowhere"})
    assert r.status_code == 404 and seen == ["Alder"]
