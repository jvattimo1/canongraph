"""cg76 — the subject card answers promptly while a large import (and the cg71 re-index) runs.

THE FIELD REPORT: Confirm on "This memory is about <company> — also called:" showed "the engine did
not answer /api/v1/subject within 60s" during a 500-file import (1.9k entities). THE CAUSE:
`subject_links.confirm` ran a FULL REBUILD of the projection (alias / merge force one) inside the
request, under the store's write lock, and `GET /subject` recomputed the whole-memory linker scan
inside the request every time the log head moved (every document of an import moves it).

NOW: the request is the log append (a few statements under the lock, bounded wait); the projection
catches up in the background subject refresh and the answer/GET say `applying`; GET serves the last
view (stale-while-revalidate, single flight) and never waits behind the scan.

DELIBERATE-BREAK checks (each applied, seen to fail, reverted):
  * rest_subject calling `_sl.confirm` (record + rebuild in the request) -> the latency test fails
    (the POST waits the slow rebuild);
  * `status()` computing inline (no flight / stale view) -> test_get_never_waits_for_the_scan fails;
  * `apply_pending` never rebuilding -> test_the_confirmation_lands_after_the_background_apply fails
    (the alias does not resolve);
  * `applying()` always False -> the applying assertions fail.
Fictional data only.
"""
import threading
import time

import pytest
from starlette.testclient import TestClient

from canongraph import server as S
from canongraph import subject_links as SL
import time as _t
from tests.test_subject_links import mem  # noqa: F401  (fixture: the fictional Tern Ocean memory)

import os
import pathlib
import re
import shutil

from canongraph import reindex, spotter as SP

BULK = int(os.getenv("CG76_BULK", "150"))
_NAME = re.compile(r"\b[A-Z][a-z]{3,9} (?:Marine|Freight|Logistics|Shipping) Ltd\b")


class _Dyn:
    """A fictional extractor: every 'Xxxx Marine Ltd'-style name in the text is an organization."""
    def create_schema(self):
        return self

    def __getattr__(self, name):
        return lambda *a, **k: self

    def extract(self, text, schema, **kw):
        orgs = [{"text": m.group(0), "start": m.start(), "end": m.end(), "confidence": 0.99}
                for m in _NAME.finditer(text)]
        return {"entities": {"organization": orgs}, "relation_extraction": {}}


def _nm(i):
    a = ["Kelda", "Varno", "Ostra", "Pelmo", "Trinn", "Brask", "Quill", "Narvik", "Solme", "Dunro"]
    b = ["Marine", "Freight", "Logistics", "Shipping"]
    return f"{a[i % 10]}{i // 10 % 40} {b[i % 4]} Ltd".replace("0", "o").replace("1", "i") \
        if False else f"{a[i % 10]} {b[(i // 10) % 4]} Ltd" if i < 40 else \
        f"{a[i % 10]}{chr(97 + i // 40 % 26)} {b[(i // 10) % 4]} Ltd"


def _bulk_docs(n):
    for i in range(n):
        yield (f"Seaquell note {i}.md",
               f"Seaquell note {i}\n\nHarrowgate Shipping and Brightwake discussed lane {i}. "
               f"Calderon Data renewal {i} is pending. Dana Whitfield approved item {i}. "
               f"{_nm(i)} and {_nm(i * 7 + 3)} supply Tern Ocean Analytics. "
               f"{_nm(i * 3 + 1)} competes with {_nm(i * 5 + 2)}.\n" + ("Filler sentence. " * 25))


def _busy_ingest(stop, stats, cap=30):
    """The import in flight: a document at a time, extraction queued behind each."""
    for name, text in _bulk_docs(cap):
        if stop.is_set():
            break
        S.ingest_document(name, text, source=name + ".import")
        stats["n"] += 1


@pytest.fixture()
def busy(mem, monkeypatch):  # noqa: F811
    monkeypatch.setenv("CG_AUTH_TOKEN", "t")
    monkeypatch.setattr(SP, "model", lambda: _Dyn())
    S._subject_refresh()
    seed = os.getenv("CG76_SEED")
    home = pathlib.Path(os.environ["CANONGRAPH_HOME"])
    if seed and pathlib.Path(seed).exists():
        S._reset_backend()
        shutil.rmtree(home)
        shutil.copytree(seed, home)
        S._reset_backend()
    else:
        t0 = time.time()
        real_after = S._after_batch_passes
        monkeypatch.setattr(S, "_after_batch_passes", lambda: None)
        for name, text in _bulk_docs(BULK):
            S.ingest_document(name, text, source=name)
        monkeypatch.setattr(S, "_after_batch_passes", real_after)
        real_after()
        print(f"bulk ingest {BULK} docs {time.time() - t0:.1f}s")
        if seed:
            S._reset_backend()
            shutil.copytree(home, seed)
            S._reset_backend()
    ents = S._store().query("SELECT count(*) AS n FROM entity")[0]["n"]
    print(f"entities={ents}")
    stop, stats = threading.Event(), {"n": 0}
    th = threading.Thread(target=_busy_ingest, args=(stop, stats), daemon=True)
    th.start()
    time.sleep(0.5)
    yield TestClient(S.build_http_app()), {"Authorization": "Bearer t"}, stats
    stop.set()
    th.join(30)




def _timed(fn):
    t = time.time()
    r = fn()
    return time.time() - t, r


class _SlowRebuild:
    """Stands in for a 1.9k-entity memory's full rebuild: the real one, after a delay."""
    delay = 3.0

    def __init__(self, monkeypatch):
        from canongraph.project import Projector
        self.real = Projector.rebuild_from_log
        self.calls = 0
        outer = self

        def slow(proj, *a, **k):
            outer.calls += 1
            time.sleep(outer.delay)
            return outer.real(proj, *a, **k)
        monkeypatch.setattr(Projector, "rebuild_from_log", slow)


@pytest.fixture()
def busy_app(mem, monkeypatch):  # noqa: F811
    """The fictional memory with an import in flight: documents arriving continuously, extraction
    running on its worker thread, the cg71 re-index running, and every full rebuild slow."""
    monkeypatch.setenv("CG_AUTH_TOKEN", "t")
    monkeypatch.setattr(SP, "model", lambda: _Dyn())
    S._subject_refresh()
    for name, text in list(_bulk_docs(12)):
        S.ingest_document(name, text, source=name)
    monkeypatch.setenv("CG_EXTRACTION_MODE", "background")       # the real thread mode
    # the desktop engine reads on per-thread connections, off the write lock (cg31); the test
    # engine shares one connection, where any read would queue behind the slow rebuild
    monkeypatch.setenv("CG_STORE_READERS", "1")
    S._reset_backend()
    slow = _SlowRebuild(monkeypatch)
    stop, stats = threading.Event(), {"n": 0}
    th = threading.Thread(target=_busy_ingest, args=(stop, stats), daemon=True)
    th.start()
    reindex.start(S)
    time.sleep(0.5)
    yield TestClient(S.build_http_app()), {"Authorization": "Bearer t"}, stats, slow
    stop.set()
    th.join(120)
    S.wait_for_extraction(180)
    from canongraph import extraction_jobs as _xj
    _xj.wait_idle(60)
    for rt in list(reindex._THREADS.values()):
        rt.join(60)
    for tt in threading.enumerate():
        if tt.name == "cg-subject-status":
            tt.join(30)


def test_get_never_waits_for_the_scan(busy_app):
    c, h, stats, _slow = busy_app
    worst = 0.0
    for _ in range(6):
        dt, r = _timed(lambda: c.get("/api/v1/subject", headers=h))
        assert r.status_code == 200
        worst = max(worst, dt)
        time.sleep(0.3)               # the import keeps moving the log head between requests
    assert worst < 2.0, f"GET /subject took {worst:.1f}s during an import"
    assert stats["n"] > 0


def test_confirm_answers_fast_during_an_import_and_applies_in_the_background(busy_app):
    c, h, stats, slow = busy_app
    c.get("/api/v1/subject", headers=h)
    dt, r = _timed(lambda: c.post("/api/v1/subject", headers=h, json={
        "subject": "Tern Ocean Analytics", "forms": ["Tern Ocean Global", "TOA"]}))
    assert r.status_code == 200, r.text
    body = r.json()
    assert dt < 2.0, f"confirm took {dt:.1f}s (a rebuild is {slow.delay:.0f}s)"
    assert body["applying"] is True and body["refresh"]["status"] == "running"
    assert body["aliased"] == ["TOA"] and body["merged"] == ["Tern Ocean Global"]
    # the click shows at once: confirmed, with its forms, while the graph is still catching up
    dt, st = _timed(lambda: c.get("/api/v1/subject", headers=h))
    st = st.json()
    assert dt < 2.0
    assert st["state"] == "confirmed" and st["subject"]["name"] == "Tern Ocean Analytics", st
    assert set(st["forms"]) == {"Tern Ocean Global", "TOA"}
    # ... and "applying" ends once the background refresh has rebuilt
    end = time.time() + 120
    while time.time() < end:
        st = c.get("/api/v1/subject", headers=h).json()
        if not st["applying"]:
            break
        time.sleep(0.5)
    assert st["applying"] is False, "the background apply never finished"


def test_the_confirmation_lands_after_the_background_apply(busy_app):
    c, h, stats, slow = busy_app
    r = c.post("/api/v1/subject", headers=h, json={"subject": "Tern Ocean Analytics",
                                                    "forms": ["TOA", "Tern Ocean Global"]})
    assert r.status_code == 200, r.text
    end = time.time() + 120
    while time.time() < end and c.get("/api/v1/subject", headers=h).json()["applying"]:
        time.sleep(0.5)
    s = S._store()
    sid = s.find_endpoint_id("organization", "Tern Ocean Analytics")
    assert s.find_endpoint_id("organization", "TOA") == sid           # the alias resolves
    assert s.find_endpoint_id("organization", "Tern Ocean Global") == sid   # the merge landed


def test_replay_equals_incremental_after_the_deferred_apply(busy_app):
    c, h, stats, slow = busy_app
    slow.delay = 0.0
    assert c.post("/api/v1/subject", headers=h, json={
        "subject": "Tern Ocean Analytics", "forms": ["TOA"]}).status_code == 200
    # a replacement (Edit) is deferred too: the old fold is taken back, then the new one recorded
    r = c.post("/api/v1/subject", headers=h, json={"subject": "Tern Ocean Analytics",
                                                    "forms": ["Tern Ocean Global"]})
    assert r.status_code == 200, r.text
    end = time.time() + 120
    while time.time() < end and c.get("/api/v1/subject", headers=h).json()["applying"]:
        time.sleep(0.5)
    st = c.get("/api/v1/subject", headers=h).json()
    assert st["state"] == "confirmed" and st["forms"] == ["Tern Ocean Global"], st
    # stop the import, let everything settle, then compare the incremental state to a full replay
    from tests.test_subject_links import _live
    S.wait_for_extraction(180)
    time.sleep(1.0)
    before = _live()
    S._projector().rebuild_from_log(floor=S._demote_floor())
    after = _live()
    assert before[1] == after[1]
    assert {k: v for k, v in before[0].items()} == {k: v for k, v in after[0].items()}


def test_a_stuck_write_lock_answers_busy_instead_of_queueing(mem, monkeypatch):
    """The confirm waits for the store's write lock at most CG_SUBJECT_LOCK_WAIT seconds."""
    monkeypatch.setenv("CG_AUTH_TOKEN", "t")
    monkeypatch.setenv("CG_SUBJECT_LOCK_WAIT", "1")
    s = S._store()
    c = TestClient(S.build_http_app(), raise_server_exceptions=False)
    holder = threading.Event()
    release = threading.Event()

    def hold():
        with s.write_lock():
            holder.set()
            release.wait(30)
    th = threading.Thread(target=hold, daemon=True)
    th.start()
    holder.wait(5)
    try:
        dt, r = _timed(lambda: c.post("/api/v1/subject", headers={"Authorization": "Bearer t"},
                                      json={"subject": "Tern Ocean Analytics", "forms": []}))
    finally:
        release.set()
        th.join(5)
    assert dt < 5.0
    assert r.status_code in (409, 503), (r.status_code, r.text)
    assert r.json().get("busy") is True or r.json().get("reason") == "engine_busy"


def test_another_process_holding_the_database_answers_busy_in_seconds(mem, monkeypatch):
    """THE 60 s: the desktop engine's busy timeout is 60 s (so a click outlasts a worker's batch),
    which is also the shell's request timeout. A worker PROCESS holding a write transaction made
    the confirm's log append wait the whole minute. It now waits CG_SUBJECT_BUSY_MS, then 409s."""
    import sqlite3
    monkeypatch.setenv("CG_AUTH_TOKEN", "t")
    monkeypatch.setenv("CG_SUBJECT_BUSY_MS", "500")
    monkeypatch.setenv("CG_SQLITE_BUSY_MS", "60000")
    S._reset_backend()
    s = S._store()
    c = TestClient(S.build_http_app(), raise_server_exceptions=False)
    other = sqlite3.connect(s.db_path, isolation_level=None, timeout=1)
    other.execute("BEGIN IMMEDIATE")          # a worker process in the middle of its batch
    try:
        dt, r = _timed(lambda: c.post("/api/v1/subject", headers={"Authorization": "Bearer t"},
                                      json={"subject": "Tern Ocean Analytics", "forms": ["TOA"]}))
    finally:
        other.execute("ROLLBACK")
        other.close()
    assert dt < 5.0, f"waited {dt:.1f}s behind another process's write"
    assert r.status_code == 409 and r.json().get("busy") is True, (r.status_code, r.text)
    # nothing was half-recorded: once the writer is gone the same request succeeds
    r = c.post("/api/v1/subject", headers={"Authorization": "Bearer t"},
               json={"subject": "Tern Ocean Analytics", "forms": ["TOA"]})
    assert r.status_code == 200, r.text


@pytest.mark.skipif(not os.getenv("CG76_SEED"), reason="large-memory measurement (CG76_SEED)")
def test_measure_large(mem, monkeypatch):  # noqa: F811
    """Before/after latency on a big seeded memory; run with CG76_SEED=<dir> CG76_BULK=<n> -s."""
    monkeypatch.setenv("CG_AUTH_TOKEN", "t")
    monkeypatch.setattr(SP, "model", lambda: _Dyn())
    monkeypatch.setenv("CG_EXTRACTION_MODE", "background")
    monkeypatch.setenv("CG_STORE_READERS", "1")
    seed = pathlib.Path(os.environ["CG76_SEED"])
    home = pathlib.Path(os.environ["CANONGRAPH_HOME"])
    if seed.exists():
        S._reset_backend()
        shutil.rmtree(home)
        shutil.copytree(seed, home)
        S._reset_backend()
    else:
        real_after = S._after_batch_passes
        monkeypatch.setattr(S, "_after_batch_passes", lambda: None)
        for name, text in _bulk_docs(BULK):
            S.ingest_document(name, text, source=name)
        monkeypatch.setattr(S, "_after_batch_passes", real_after)
        real_after()
        S._reset_backend()
        shutil.copytree(home, seed)
        S._reset_backend()
    s = S._store()
    ents = s.query("SELECT count(*) AS n FROM entity")[0]["n"]
    docs = s.query("SELECT count(*) AS n FROM document")[0]["n"]
    print(f"\nmemory: {ents} entities, {docs} documents")
    stop, stats = threading.Event(), {"n": 0}
    th = threading.Thread(target=_busy_ingest, args=(stop, stats, 400), daemon=True)
    th.start()
    reindex.start(S)
    time.sleep(1.0)
    c, h = TestClient(S.build_http_app()), {"Authorization": "Bearer t"}
    try:
        for i in range(4):
            dt, r = _timed(lambda: c.get("/api/v1/subject", headers=h))
            print(f"GET {i}: {dt:.2f}s state={r.json().get('state')} stale={r.json().get('stale')}")
            time.sleep(1.0)
        dt, r = _timed(lambda: c.post("/api/v1/subject", headers=h, json={
            "subject": "Tern Ocean Analytics", "forms": ["TOA"]}))
        print(f"POST confirm: {dt:.2f}s status={r.status_code}")
        t0 = time.time()
        while time.time() < t0 + 300:
            st = c.get("/api/v1/subject", headers=h).json()
            if not st.get("applying", False) and st.get("state") == "confirmed":
                break
            time.sleep(1)
        print(f"applied after {time.time() - t0:.1f}s, ingested meanwhile {stats['n']}")
    finally:
        stop.set()
        th.join(60)
