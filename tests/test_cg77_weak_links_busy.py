"""cg77 - taking weak links back (POST /subject/links/remove) never waits behind an import.

The removal is a log append (`append_log_only`); its write section is bounded now: with another
process holding the database the request answers 409 busy in seconds and records nothing, and the
same request succeeds once the writer is gone. Fictional data only.

DELIBERATE-BREAK (applied, seen to fail, reverted): `engine.append_log_only` taking the plain
`s.write_lock()` -> the request waits the 60 s busy timeout and the elapsed-time assert fails."""
import sqlite3
import time

from starlette.testclient import TestClient

from canongraph import server as S
from canongraph import subject_links as SL
from tests.test_subject_links import _confirm, mem  # noqa: F401


def test_removing_weak_links_answers_busy_in_seconds_then_lands(mem, monkeypatch):  # noqa: F811
    _confirm()
    s = S._store()
    assert SL.weak_links(s), "the fixture should produce weak links"
    monkeypatch.setenv("CG_AUTH_TOKEN", "t")
    monkeypatch.setenv("CG_DEFER_ACTIONS", "1")
    monkeypatch.setenv("CG_ACTION_BUSY_MS", "500")
    monkeypatch.setenv("CG_SQLITE_BUSY_MS", "60000")
    monkeypatch.setenv("CG_EXTRACTION_MODE", "background")
    S._reset_backend()
    s = S._store()
    c = TestClient(S.build_http_app(), raise_server_exceptions=False)
    h = {"Authorization": "Bearer t"}
    other = sqlite3.connect(s.db_path, isolation_level=None, timeout=1)
    other.execute("BEGIN IMMEDIATE")
    try:
        t0 = time.time()
        r = c.post("/api/v1/subject/links/remove", headers=h, json={"all": True})
        dt = time.time() - t0
    finally:
        other.execute("ROLLBACK")
        other.close()
    assert dt < 8.0, f"waited {dt:.1f}s behind another process's write"
    assert r.status_code == 409 and r.json().get("busy") is True, (r.status_code, r.text)
    assert SL.weak_links(S._store()), "nothing may be half-recorded"
    t0 = time.time()
    r = c.post("/api/v1/subject/links/remove", headers=h, json={"all": True})
    assert r.status_code == 200 and r.json()["removed"] >= 1, r.text
    assert time.time() - t0 < 2.0
    assert SL.weak_links(S._store()) == []
