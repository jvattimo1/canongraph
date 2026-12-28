"""cg33 — imports that cannot storm, and Office files that survive a damaged font.

The owner's memory held 32,282 failed import rows for ONE deck (`BadZipFile: Bad CRC-32 for file
'ppt/fonts/font1.fntdata'`): the parse raised, the engine answered 500, the folder watcher retried
every few seconds and every retry made a new row and re-read the file. These tests pin:

  * a damaged NON-content part (a font) no longer fails pptx/docx/xlsx — the text is read and the
    repair is recorded; a damaged CONTENT part fails with a reason that names it;
  * a failure is an ANSWER (`extracted: false` + reason_code), never a 500;
  * one row per file, however often it is queued; a known-failed unchanged file is not read again
    by re-imports or watcher calls; a changed file is; Retry always works;
  * transient failures are retried with back-off, a bounded number of times;
  * the migration collapses an existing storm to one row per file;
  * the queue snapshot shows the NEWEST rows (a fresh import is never hidden behind old ones).
"""
import errno
import json
import os
import sqlite3
import time

import pytest

from canongraph import extraction_jobs as X
from canongraph import import_failures as F
from canongraph import server as S
from tests import ooxml_damage as D

TOKEN = "cg33-token"


# ── B. tolerant Office reading ───────────────────────────────────────────────────────────────

@pytest.mark.parametrize("make,name,needle", [
    (D.pptx_with_bad_font, "deck.pptx", "Revenue grew 12% in Q3"),
    (D.docx_with_bad_font, "memo.docx", "renewed the contract"),
    (D.xlsx_with_bad_font, "book.xlsx", "North"),
])
def test_a_damaged_font_part_does_not_sink_an_office_file(make, name, needle):
    """Deliberate break: `return entry.fn(fixed, filename)` -> `return entry.fn(data, filename)` in
    extract/registry.py makes the pptx and docx cases raise BadZipFile again."""
    from canongraph.extract import from_bytes
    doc = from_bytes(make(), name)
    assert needle in doc.text
    if name.endswith((".pptx", ".docx")):
        # python-pptx / python-docx read every part up front: these needed the repair
        assert any(r.startswith("damaged_part_skipped:") for r in doc.meta["repairs"])


def test_the_unrepaired_libraries_really_refuse_the_file():
    """The fixture reproduces the owner's exact error (else the test above proves nothing)."""
    import io
    import zipfile
    import pptx
    with pytest.raises(zipfile.BadZipFile, match="Bad CRC-32 for file 'ppt/fonts/font1.fntdata'"):
        pptx.Presentation(io.BytesIO(D.pptx_with_bad_font()))


def test_a_damaged_content_part_is_a_clear_permanent_failure():
    from canongraph.extract import from_bytes
    from canongraph.extract.ooxml import DamagedFile
    with pytest.raises(DamagedFile, match="ppt/slides/slide1.xml"):
        from_bytes(D.pptx_with_bad_slide(), "deck.pptx")
    with pytest.raises(DamagedFile, match="not a readable Office package"):
        from_bytes(b"PK\x03\x04 this is not a zip at all", "deck.pptx")


# ── an in-process engine (the queue read by a thread) ───────────────────────────────────────

@pytest.fixture
def engine(tmp_path, monkeypatch):
    home, docs = tmp_path / "home", tmp_path / "docs"
    docs.mkdir()
    for k, v in {"CANONGRAPH_HOME": str(home), "CG_INGEST_ROOTS": str(docs),
                 "CG_SPOTTER": "off", "CG_AUTH_TOKEN": TOKEN}.items():
        monkeypatch.setenv(k, v)
    for v in ("CG_TOPOLOGY", "CG_DATA_DIR", "CG_BACKEND", "CANONGRAPH_PROFILE", "CG_TOKENS",
              "CG_READ_ONLY", "CG_EXTRACTION_MODE"):
        monkeypatch.delenv(v, raising=False)
    S._reset_backend()
    from starlette.testclient import TestClient
    client = TestClient(S.build_http_app())
    client.headers["Authorization"] = f"Bearer {TOKEN}"
    yield client, docs
    S._reset_backend()


def _drain(client, timeout=60.0):
    from canongraph import import_queue as Q
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if not S._job_store().imports_pending() and not Q.readers_alive():
            return client.get("/api/v1/imports").json()
        time.sleep(0.05)
    raise AssertionError("the import queue never drained")


class _Count:
    """Counts reads of one file name through the real extractor."""

    def __init__(self, monkeypatch, name):
        import canongraph.extract as E
        self.n = 0
        real = E.from_bytes

        def spy(data, filename):
            if filename == name:
                self.n += 1
            return real(data, filename)
        monkeypatch.setattr(E, "from_bytes", spy)


def test_the_corrupt_deck_imports_with_its_repair_recorded(engine):
    client, docs = engine
    p = docs / "Quarterly deck.pptx"
    p.write_bytes(D.pptx_with_bad_font())
    r = client.post("/api/v1/imports", json={"paths": [str(p)]}).json()
    assert r["queued"] == 1
    snap = _drain(client)
    item = next(i for i in snap["items"] if i["id"] == r["ids"][0])
    assert item["state"] in ("searchable", "done"), item
    doc = S._store().get_document("Quarterly deck.pptx")
    assert "Revenue grew 12% in Q3" in doc["text"]
    assert doc["extraction_meta"]["repairs"] == ["damaged_part_skipped:ppt/fonts/font1.fntdata"]


def test_a_permanently_failing_file_is_read_once_across_rescans_and_watcher_calls(engine,
                                                                                 monkeypatch):
    """The storm, replayed: the same unreadable file queued by 10 folder re-imports and offered
    10 times by the watcher route. Before cg33: 20 rows, 20 reads (and 500s for the watcher).
    Deliberate break: `F.blocks_requeue(...)` -> `False` in JobStore.add_imports -> 20 reads."""
    client, docs = engine
    bad = docs / "broken.pptx"
    bad.write_bytes(D.pptx_with_bad_slide())
    good = docs / "fine.md"
    good.write_text("A fine note about the renewal.")
    spy = _Count(monkeypatch, "broken.pptx")
    first = client.post("/api/v1/imports", json={"paths": [str(bad), str(good)]}).json()
    _drain(client)
    assert spy.n == 1
    for _ in range(10):
        r = client.post("/api/v1/imports", json={"paths": [str(bad), str(good)]}).json()
        assert r["queued"] == 0 and r["skipped_failed"] == 1 and r["skipped_unchanged"] == 1, r
        assert r["ids"] == first["ids"]
        _drain(client)
    rows = S._job_store().imports(0)
    assert len([x for x in rows if x["path"] == str(bad)]) == 1
    row = next(x for x in rows if x["path"] == str(bad))
    assert row["state"] == "failed" and row["failure"] == F.PERMANENT
    assert row["result"]["reason_code"] == "damaged"
    assert "ppt/slides/slide1.xml" in row["reason"]
    assert spy.n == 1, "a known-failed, unchanged file was read again"

    # the file CHANGES: read again (and now it is fine)
    bad.write_bytes(D.pptx_bytes(body="Fixed deck"))
    os.utime(bad, ns=(time.time_ns(), time.time_ns() + 10_000_000))
    r = client.post("/api/v1/imports", json={"paths": [str(bad)]}).json()
    assert r["queued"] == 1 and r["ids"] == first["ids"][:1]
    _drain(client)
    assert spy.n == 2
    assert S._job_store().get_import(first["ids"][0])["state"] == "searchable"


def test_retry_reads_a_known_failed_file_again(engine, monkeypatch):
    client, docs = engine
    bad = docs / "broken.pptx"
    bad.write_bytes(D.pptx_with_bad_slide())
    spy = _Count(monkeypatch, "broken.pptx")
    ids = client.post("/api/v1/imports", json={"paths": [str(bad)]}).json()["ids"]
    _drain(client)
    assert client.post("/api/v1/imports/retry", json={"ids": ids}).json()["retried"] == 1
    _drain(client)
    assert spy.n == 2
    assert S._job_store().get_import(ids[0])["fail_count"] == 1     # a person's retry starts over


def test_a_failure_answers_the_ingest_route_never_a_500(engine, monkeypatch):
    """Any reader exception is an answer about the file (`extracted: false`, permanent), not a
    500 the watcher would retry. Deliberate break: remove the `except Exception` arm after
    `from_bytes` in server.ingest_file -> 500, this test fails."""
    client, docs = engine
    bad = docs / "garbage.docx"
    bad.write_bytes(b"PK\x03\x04 not really a document")
    r = client.post("/api/v1/ingest_file", json={"path": str(bad)})
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["extracted"] is False and body["reason_code"] == "damaged"

    import canongraph.extract as E

    def boom(data, filename):
        raise KeyError("There is no item named 'ppt/slides/slide9.xml' in the archive")
    monkeypatch.setattr(E, "from_bytes", boom)
    odd = docs / "odd.pptx"
    odd.write_bytes(b"whatever")
    r = client.post("/api/v1/ingest_file", json={"path": str(odd)})
    assert r.status_code == 200, r.text
    assert r.json()["reason_code"] == "unreadable_content"
    assert F.classify("unreadable_content") == F.PERMANENT


def test_transient_failures_back_off_and_are_bounded(engine, monkeypatch):
    """Deliberate break: drop `fail_count < ?` from JobStore.requeue_due -> the file is retried
    past MAX_TRANSIENT_ATTEMPTS and this test fails."""
    client, docs = engine
    f = docs / "locked.md"
    f.write_text("Being synced by the cloud provider.")
    calls = {"n": 0}

    def busy(path, doc_id=None, profile=None):
        calls["n"] += 1
        raise OSError(errno.EDEADLK, "Resource deadlock avoided", path)
    monkeypatch.setattr(S, "ingest_file", busy)
    js = S._job_store()
    iid = client.post("/api/v1/imports", json={"paths": [str(f)]}).json()["ids"][0]
    _drain(client)
    row = js.get_import(iid)
    assert row["failure"] == F.TRANSIENT and row["result"]["reason_code"] == "file_busy"
    assert row["next_attempt_at"] > time.time() + 20          # 30 s back-off, not 3 s
    # unchanged + backing off: a re-import does not queue it
    assert client.post("/api/v1/imports", json={"paths": [str(f)]}).json()["skipped_failed"] == 1
    for _ in range(20):                                        # time passes, many times over
        js._conn.execute("UPDATE import_item SET next_attempt_at=? WHERE import_id=?",
                         (time.time() - 1, iid))
        if js.requeue_due():
            from canongraph import import_queue as Q
            Q._start_reader(S)
            _drain(client)
    assert calls["n"] == F.MAX_TRANSIENT_ATTEMPTS
    assert js.get_import(iid)["fail_count"] == F.MAX_TRANSIENT_ATTEMPTS
    assert client.post("/api/v1/imports", json={"paths": [str(f)]}).json()["skipped_failed"] == 1


def test_the_snapshot_shows_the_newest_rows_and_any_tracked_ids(engine):
    """Before cg33 the snapshot was the OLDEST 2,000 rows: behind a storm, a fresh import never
    appeared and the app showed it waiting forever."""
    client, docs = engine
    js = S._job_store()
    with js._lock:
        js._conn.executemany(
            "INSERT INTO import_item (path, name, state, requested_at, failure, fail_count) "
            "VALUES (?,?,'failed',?,'permanent',1)",
            [(f"/old/{i}.pptx", f"{i}.pptx", X._now()) for i in range(2500)])
    f = docs / "new.md"
    f.write_text("Fresh note.")
    iid = client.post("/api/v1/imports", json={"paths": [str(f)]}).json()["ids"][0]
    _drain(client)
    snap = client.get("/api/v1/imports").json()
    assert any(i["id"] == iid for i in snap["items"])
    snap = client.get(f"/api/v1/imports?ids={iid},1").json()
    assert sorted(i["id"] for i in snap["items"]) == [1, iid]


# ── the migration ────────────────────────────────────────────────────────────────────────────

def _legacy_db(path):
    c = sqlite3.connect(path)
    c.execute("CREATE TABLE import_item (import_id INTEGER PRIMARY KEY AUTOINCREMENT,"
              " path TEXT NOT NULL, name TEXT, state TEXT NOT NULL, doc_id TEXT, reason TEXT,"
              " requested_at TEXT, started_at TEXT, finished_at TEXT, owner TEXT,"
              " attempts INTEGER NOT NULL DEFAULT 0, result TEXT, req_doc_id TEXT)")
    rows = [("/w/deck.pptx", "failed", "BadZipFile: Bad CRC-32 for file 'ppt/fonts/font1.fntdata'",
             "deck.pptx")] * 3000
    rows += [("/w/locked.xlsx", "failed", "OSError: [Errno 11] Resource deadlock avoided", None)] * 7
    rows += [("/w/a.md", "unchanged", None, None)] * 4 + [("/w/a.md", "queued", None, None)]
    rows += [("/w/b.md", "searchable", None, None)]
    c.executemany("INSERT INTO import_item (path, name, state, reason, requested_at, req_doc_id)"
                  " VALUES (?, 'x', ?, ?, '2026-10-02', ?)", rows)
    c.commit()
    c.close()


def test_the_migration_collapses_a_storm_to_one_row_per_file(tmp_path):
    """Deliberate break: `return 0` at the top of `_collapse_duplicate_imports` -> 3,000 rows."""
    p = str(tmp_path / "extraction_jobs.sqlite")
    _legacy_db(p)
    js = X.JobStore(p)
    rows = js.imports(0, limit=10000)
    by = {}
    for r in rows:
        by.setdefault(r["path"], []).append(r)
    assert {k: len(v) for k, v in by.items()} == {"/w/deck.pptx": 1, "/w/locked.xlsx": 1,
                                                  "/w/a.md": 1, "/w/b.md": 1}
    deck = by["/w/deck.pptx"][0]
    assert deck["failure"] == F.PERMANENT and deck["fail_count"] == 3000
    assert deck["import_id"] == 3000                        # the newest row is the one kept
    locked = by["/w/locked.xlsx"][0]
    assert locked["failure"] == F.TRANSIENT and locked["fail_count"] == 7
    assert by["/w/a.md"][0]["state"] == "queued"            # an unsettled row is never dropped
    assert js.collapsed == 3000 - 1 + 7 - 1 + 4
    js.close()
    assert X.JobStore(p).collapsed == 0                     # idempotent


def test_a_legacy_failed_row_blocks_its_file_until_it_changes(tmp_path, engine, monkeypatch):
    """The storm's own rows: after the migration a re-import of the same unchanged file (whose
    legacy row has no fingerprint) is tried ONCE more, which records the fingerprint, and never
    again."""
    client, docs = engine
    bad = docs / "deck.pptx"
    bad.write_bytes(D.pptx_with_bad_slide())
    js = S._job_store()
    with js._lock:
        js._conn.execute("INSERT INTO import_item (path, name, state, reason, requested_at, "
                         "failure, fail_count) VALUES (?, 'deck.pptx', 'failed', 'BadZipFile: x', "
                         "'2026-10-02', 'permanent', 3000)", (str(bad),))
    spy = _Count(monkeypatch, "deck.pptx")
    for _ in range(5):
        client.post("/api/v1/imports", json={"paths": [str(bad)]})
        _drain(client)
    assert spy.n == 1


# ── the desktop engine: worker processes (the watcher's real path) ──────────────────────────

@pytest.fixture
def proc_engine(tmp_path, monkeypatch):
    from canongraph import bgworker
    repo = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    home, docs = tmp_path / "home", tmp_path / "docs"
    docs.mkdir()
    for k, v in {"CANONGRAPH_HOME": str(home), "CG_INGEST_ROOTS": str(docs),
                 "CG_EXTRACTION_MODE": "process", "CG_SPOTTER": "off",
                 "CG_WORKER_IDLE_EXIT": "60", "CG_AUTH_TOKEN": TOKEN,
                 "PYTHONPATH": repo + os.pathsep + os.environ.get("PYTHONPATH", "")}.items():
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


def test_a_watched_folders_failing_file_is_attempted_once_across_n_rescans(proc_engine):
    """The storm's own path: the folder watcher offers the same corrupt file on every rescan
    through `POST /ingest_file` (read by the ingest WORKER process). Before cg33 each offer was a
    500, a new row and a re-read. Now: one row, read once, every answer a 200 `extracted: false`.
    Deliberate break: `F.blocks_requeue(...)` -> `False` in JobStore.add_imports -> fail_count 8."""
    client, docs = proc_engine
    bad = docs / "deck.pptx"
    bad.write_bytes(D.pptx_with_bad_slide())
    for _ in range(8):
        r = client.post("/api/v1/ingest_file", json={"path": str(bad), "doc_id": "deck.pptx"})
        assert r.status_code == 200, r.text
        body = r.json()
        assert body["extracted"] is False and body["reason_code"] == "damaged", body
    rows = [x for x in S._job_store().imports(0) if x["path"] == str(bad)]
    assert len(rows) == 1
    assert rows[0]["fail_count"] == 1, "the worker re-read a known-failed, unchanged file"

    # and the good deck next to it goes in, through the same path
    good = docs / "ok.pptx"
    good.write_bytes(D.pptx_with_bad_font())
    body = client.post("/api/v1/ingest_file", json={"path": str(good), "doc_id": "ok.pptx"}).json()
    assert body["extracted"] is True, body


def test_a_success_clears_the_files_stale_failures(engine):
    """The storm's 32k-row failure (now one collapsed row, another caller's doc_id) must not keep
    saying "failed" once the file has been read. Deliberate break: remove the DELETE in
    JobStore.finish_import's success branch -> the stale row stays."""
    client, docs = engine
    f = docs / "deck.pptx"
    f.write_bytes(D.pptx_with_bad_font())
    js = S._job_store()
    with js._lock:
        js._conn.execute("INSERT INTO import_item (path, name, state, reason, requested_at, "
                         "req_doc_id, failure, fail_count) VALUES (?, 'deck.pptx', 'failed', "
                         "'BadZipFile: x', '2026-10-02', 'deck.pptx', 'permanent', 32281)",
                         (str(f),))
    client.post("/api/v1/imports", json={"paths": [str(f)]})
    _drain(client)
    rows = [r for r in js.imports(0) if r["path"] == str(f)]
    assert [r["state"] for r in rows] == ["searchable"]
