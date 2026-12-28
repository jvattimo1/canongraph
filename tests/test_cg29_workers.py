"""cg29 — the desktop engine's background work in worker PROCESSES (canongraph/bgworker.py) and
the engine-side import queue (canongraph/import_queue.py), end to end with real child processes.

The extraction model is pointed at an empty directory, so every document's GLiNER2 pass reports
"the extraction model would not load" (job `skipped`): what is under test is the plumbing — who
claims what, in which process, that nothing runs twice and nothing is lost across a crash or a
pause — not the model, which has its own tests.
"""
import json
import os
import socket
import sqlite3
import subprocess
import sys
import time

import pytest

from canongraph import bgworker
from canongraph import server as S

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
TOKEN = "worker-test-token"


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


def _wait(client, pred, timeout=180.0):
    deadline = time.monotonic() + timeout
    snap = None
    while time.monotonic() < deadline:
        snap = client.get("/api/v1/imports").json()
        if pred(snap):
            return snap
        time.sleep(0.3)
    raise AssertionError(f"timed out; last snapshot: {json.dumps(snap)[:2000]}")


def _settled(snap):
    return snap["total"] and all(i["state"] in ("done", "unchanged", "failed")
                                 for i in snap["items"])


def test_imports_are_read_and_extracted_by_worker_processes(proc_engine):
    client, docs = proc_engine
    (docs / "a.txt").write_text("Acme Corp is a logistics company. Jane Doe is the CEO of Acme.")
    (docs / "b.md").write_text("# Beta\n\nBeta Ltd builds routing software for Acme Corp.")
    (docs / "c.bin").write_bytes(b"\x00\x01binary")
    r = client.post("/api/v1/imports", json={"paths": [str(docs / "a.txt"), str(docs / "b.md"),
                                                       str(docs / "c.bin"), "/etc/hosts"]})
    assert r.status_code == 200, r.text
    assert r.json()["queued"] == 3 and r.json()["refused"] == 1
    snap = _wait(client, _settled)
    by = {i["name"]: i for i in snap["items"]}
    assert by["a.txt"]["state"] == "done" and by["b.md"]["state"] == "done"
    assert by["a.txt"]["extraction"]["state"] == "skipped"          # the model is absent
    assert "would not load" in (by["a.txt"]["extraction"]["reason"] or "")
    assert by["c.bin"]["state"] == "failed" and by["c.bin"]["reason"]
    assert by["hosts"]["state"] == "failed" and by["hosts"]["reason_code"] == "outside_ingest_roots"
    assert snap["stages"]["searchable"] == {"done": 2, "total": 2, "failed": 2}
    # read and extracted by OTHER processes, not this one
    st = client.get("/api/v1/extraction/status").json()
    owners = {row["owner"] for row in S._job_store().all()}
    assert owners and all(not o.endswith(f":{os.getpid()}") for o in owners)
    assert "extract" in (st.get("workers") or {}) or st["counts"]["skipped"] == 2
    # the documents are searchable in THIS process
    hits = client.post("/api/v1/search", json={"query": "routing software"}).json()
    assert any("routing" in (h.get("text") or "") for h in hits.get("results", hits.get("passages", [])))
    # nothing is left deferred once the lane is idle (the passes project too)
    deadline = time.monotonic() + 60
    while time.monotonic() < deadline:
        held = S._job_store().get_control("linked_pending") or {}
        if not held.get("docs") and not held.get("entities") and not \
                S._job_store().get_control("batch_pending"):
            break
        time.sleep(0.5)
    assert not (S._job_store().get_control("linked_pending") or {}).get("entities")
    # the same bytes again: unchanged, without being parsed
    r = client.post("/api/v1/imports", json={"paths": [str(docs / "a.txt")]})
    # cg33: the file's own row is reused (one row per file) and an unchanged file is answered
    # from its fingerprint, at once
    iid = r.json()["ids"][0]
    assert iid == by["a.txt"]["id"] and r.json()["skipped_unchanged"] == 1
    snap = _wait(client, lambda s: next(i for i in s["items"] if i["id"] == iid)["state"]
                 not in ("queued", "reading"))
    assert next(i for i in snap["items"] if i["id"] == iid)["state"] == "unchanged"


def test_pause_holds_extraction_and_a_dead_workers_job_runs_once_more(proc_engine):
    """Paused: files become searchable, nothing is extracted. A job a crashed worker held
    (`running`, owner gone) is re-queued and run again by the next worker; every other job runs
    exactly once.

    Deliberate break (applied, failed, reverted): `run_extract` skipping `js.recover()` — the
    orphaned job stayed `running` forever and the wait timed out."""
    client, docs = proc_engine
    assert client.post("/api/v1/extraction/pause", json={"paused": True}).json() == {"paused": True}
    for n in range(3):
        (docs / f"d{n}.txt").write_text(f"Document {n}: Gamma Inc partners with Delta Co.")
    client.post("/api/v1/imports", json={"paths": [str(docs / f"d{n}.txt") for n in range(3)]})
    snap = _wait(client, lambda s: s["total"] == 3 and all(
        i["state"] == "searchable" for i in s["items"]))
    time.sleep(2.0)
    assert all(r["state"] == "queued" for r in S._job_store().all())
    # a worker "crashed" holding d1: running, owned by a pid that does not exist
    js_path = os.path.join(S._resolved().data_dir, "extraction_jobs.sqlite")
    c = sqlite3.connect(js_path)
    c.execute("UPDATE extraction_job SET state='running', owner=?, attempts=1 WHERE doc_id='d1.txt'",
              (f"{socket.gethostname()}:999999",))
    c.commit()
    c.close()
    bgworker.stop(S._resolved().data_dir, timeout=15)      # the running extract worker goes too
    assert client.post("/api/v1/extraction/pause", json={"paused": False}).json() == {"paused": False}
    _wait(client, lambda s: all(i["state"] == "done" for i in s["items"]))
    attempts = {r["doc_id"]: r["attempts"] for r in S._job_store().all()}
    assert attempts == {"d0.txt": 1, "d1.txt": 2, "d2.txt": 1}


def test_a_schema_change_made_by_another_process_is_adopted(proc_engine):
    client, _docs = proc_engine
    S._store()
    assert "widget" not in {e.key for e in S._topo().entities}
    code = ("import canongraph.server as S, canongraph.schema_ops as O; "
            "r = S._resolved(); "
            "print(S._apply_schema_job_safe(r, 'add_type', {'type': 'widget', "
            "'description': 'a widget'}, actor='test'))")
    out = subprocess.run([sys.executable, "-c", code], env=dict(os.environ),
                         capture_output=True, text=True, timeout=120)
    assert out.returncode == 0, out.stderr[-2000:]
    time.sleep(1.2)                                        # the check runs at most once a second
    S._store()
    assert "widget" in {e.key for e in S._topo().entities}, out.stdout[-500:]


def test_ingest_file_in_the_engine_is_read_by_the_worker_and_keeps_its_contract(proc_engine):
    """The synchronous route (watched folders, agents' `ingest_file`) keeps its result and its
    structural refusals, while the PDF/DOCX parsing happens in the ingest worker process."""
    client, docs = proc_engine
    (docs / "w.txt").write_text("Northwind Bank lends to Acme Corp.")
    r = client.post("/api/v1/ingest_file", json={"path": str(docs / "w.txt"), "doc_id": "w-doc"})
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["extracted"] is True and body["doc_id"] == "w-doc" and body["chunks_indexed"] >= 1
    rows = S._job_store().imports()
    assert rows[-1]["req_doc_id"] == "w-doc" and not rows[-1]["owner"].endswith(f":{os.getpid()}")
    again = client.post("/api/v1/ingest_file", json={"path": str(docs / "w.txt"), "doc_id": "w-doc"})
    assert again.json().get("unchanged") is True
    gone = client.post("/api/v1/ingest_file", json={"path": str(docs / "missing.txt")})
    assert gone.status_code == 400 and gone.json()["reason"] == "not_found"
    out = client.post("/api/v1/ingest_file", json={"path": "/etc/hosts"})
    assert out.status_code == 400 and out.json()["reason"] == "outside_ingest_roots"
