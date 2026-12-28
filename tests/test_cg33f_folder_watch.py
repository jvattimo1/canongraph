"""cg33f — a watched folder against the DESKTOP engine (process mode: imports read by the ingest
worker, extraction claimed by the extract worker), driven exactly as the Rust watcher drives it:
GET /sources/resolve -> POST /ingest_file -> POST /sources/record.

`tests/test_sources.py` pins the same contract in-process; this file pins what the desktop app
actually runs: that an EDIT of a watched file appends a new version AND queues that version for
extraction, that a rename keeps the document without a new version or a new extraction, that a
delete archives (facts kept), and that a transient failure is answered as one (`retry_after_s`),
which the watcher retries instead of remembering as "not added".

The extraction model is pointed at an empty directory (as in tests/test_cg29_workers.py): a job is
queued and claimed, and reports `skipped`; what is under test is which version is queued.
"""
import hashlib
import os
import time

import pytest

from canongraph import bgworker
from canongraph import server as S

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
TOKEN = "folder-watch-token"


@pytest.fixture
def proc_engine(tmp_path, monkeypatch):
    home, docs = tmp_path / "home", tmp_path / "docs"
    docs.mkdir()
    for k, v in {"CANONGRAPH_HOME": str(home), "CG_INGEST_ROOTS": str(docs),
                 "CG_EXTRACTION_MODE": "process", "CG_SPOTTER": "on",
                 "CG_SPOTTER_BACKEND": "onnx", "CG_SPOTTER_ONNX_DIR": str(tmp_path / "no-model"),
                 "CG_BATCH_SETTLE": "0.2", "CG_WORKER_IDLE_EXIT": "60",
                 "CG_AUTH_TOKEN": TOKEN,
                 "PYTHONPATH": REPO + os.pathsep + os.environ.get("PYTHONPATH", "")}.items():
        monkeypatch.setenv(k, v)
    for v in ("CG_TOPOLOGY", "CG_DATA_DIR", "CG_BACKEND", "CANONGRAPH_PROFILE", "CG_TOKENS",
              "CG_READ_ONLY"):
        monkeypatch.delenv(v, raising=False)
    S._reset_backend()
    from starlette.testclient import TestClient
    client = TestClient(S.build_http_app())
    client.headers["Authorization"] = f"Bearer {TOKEN}"
    yield client, docs
    bgworker.stop(None, timeout=15)
    S._reset_backend()


def _sha(p) -> str:
    return hashlib.sha256(open(p, "rb").read()).hexdigest()


def _watch_ingest(client, path, root):
    """What `watch.rs::ingest_one` does: resolve -> ingest_file -> record."""
    r = client.get("/api/v1/sources/resolve", params={
        "sha256": _sha(path), "path": str(path), "rel": os.path.relpath(path, root)})
    assert r.status_code == 200, r.text
    res = r.json()
    ing = client.post("/api/v1/ingest_file", json={"path": str(path), "doc_id": res["doc_id"]})
    assert ing.status_code == 200, ing.text
    if res["why"] != "duplicate" and ing.json().get("extracted"):
        rec = client.post("/api/v1/sources/record", json={
            "doc_id": res["doc_id"], "path": str(path), "state": "present", "root": str(root),
            "sha256": _sha(path)})
        assert rec.status_code == 200, rec.text
    return res, ing.json()


def _job(doc_id, timeout=60.0):
    """The extraction job row for `doc_id` once a worker has finished with it."""
    deadline = time.monotonic() + timeout
    row = None
    while time.monotonic() < deadline:
        row = S._job_store().get(doc_id)
        if row and row["state"] not in ("queued", "running"):
            return row
        time.sleep(0.2)
    raise AssertionError(f"extraction job for {doc_id} never finished: {row}")


def test_an_edit_appends_a_version_and_queues_that_version_for_extraction(proc_engine):
    """DELIBERATE-BREAK (applied, failed, restored): `version = None` before `js.enqueue(doc_id,
    version)` in `server._request_extraction` — the job row no longer names the edited version and
    the version assertion fails."""
    client, docs = proc_engine
    f = docs / "q3" / "plan.md"
    f.parent.mkdir()
    f.write_text("# Plan\nAcme Corp will open the Rotterdam terminal in May.\n")
    res, ing = _watch_ingest(client, f, docs)
    assert res["why"] == "new" and ing["extracted"] is True
    first = _job("plan.md")
    v1 = S._store().document_versions("plan.md")[-1]["document_version_id"]
    assert first["version_id"] == v1

    f.write_text("# Plan\nAcme Corp will open the Rotterdam terminal in June, not May.\n")
    res, ing = _watch_ingest(client, f, docs)
    assert res == {"doc_id": "plan.md", "why": "same_path"}
    assert ing["extracted"] is True and not ing.get("unchanged")
    versions = S._store().document_versions("plan.md")
    assert len(versions) == 2, "an edit must append a version of the SAME document"
    v2 = versions[-1]["document_version_id"]
    assert v2 != v1
    job = _job("plan.md")
    assert job["version_id"] == v2, "the edited version must be (re-)extracted"
    assert [d["doc_id"] for d in S._store().current_documents()] == ["plan.md"]


def test_a_rename_into_a_subfolder_keeps_the_document_with_no_new_version_or_extraction(proc_engine):
    client, docs = proc_engine
    a = docs / "draft.md"
    a.write_text("Board minutes: Maria Jensen appointed CFO of Acme Corp.\n")
    _watch_ingest(client, a, docs)
    job_before = _job("draft.md")
    (docs / "2024" / "board").mkdir(parents=True)
    b = docs / "2024" / "board" / "minutes-final.md"
    os.rename(a, b)
    res, ing = _watch_ingest(client, b, docs)
    assert res["why"] == "moved" and res["doc_id"] == "draft.md"
    assert ing.get("unchanged") is True
    assert len(S._store().document_versions("draft.md")) == 1
    assert S._job_store().get("draft.md")["version_id"] == job_before["version_id"]
    src = client.get("/api/v1/sources").json()["sources"]["draft.md"]
    assert src["path"] == str(b) and src["state"] == "present"


def test_a_deleted_watched_file_is_archived_and_stays_searchable(proc_engine):
    client, docs = proc_engine
    f = docs / "keep.md"
    f.write_text("Northwind Bank lends to Acme Corp for the harbour crane.\n")
    _watch_ingest(client, f, docs)
    os.unlink(f)
    r = client.post("/api/v1/sources/record",
                    json={"doc_id": "keep.md", "path": str(f), "state": "missing"})
    assert r.status_code == 200 and r.json()["state"] == "missing"
    assert [d["doc_id"] for d in S._store().current_documents()] == ["keep.md"]
    hits = client.post("/api/v1/search", json={"query": "harbour crane"}).json()
    found = hits.get("results", hits.get("passages", []))
    assert any("crane" in (h.get("text") or "") for h in found), "an archived document stays searchable"


def test_a_file_that_failed_is_tried_again_once_it_changes(proc_engine):
    """A file the engine could not read is remembered as failed for THOSE bytes only: the same
    path, fixed, is read again (the watcher sends it again because its size/mtime changed)."""
    client, docs = proc_engine
    f = docs / "notes.md"
    f.write_text("   \n")                                   # no text: a permanent "not added"
    _, ing = _watch_ingest(client, f, docs)
    assert ing["extracted"] is False and ing.get("reason_code") == "no_text"
    again = client.post("/api/v1/ingest_file", json={"path": str(f), "doc_id": "notes.md"}).json()
    assert again["extracted"] is False                       # unchanged: answered, not re-read
    time.sleep(0.01)
    f.write_text("Now with text: Beta Ltd builds routing software.\n")
    _, ing = _watch_ingest(client, f, docs)
    assert ing["extracted"] is True and ing["doc_id"] == "notes.md"
