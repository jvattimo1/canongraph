"""cg48 — reads stay responsive while documents are being imported.

THE BUG: dropping several documents into a memory froze the Graph tab (and search, and the
document list) until the import finished. One SQLite connection served the whole process behind
one RLock, so every read queued behind whichever thread was decoding the log, reading every
relationship or projecting a document — seconds each, back to back for as long as the import ran.

Deliberate breaks (applied, seen to fail, reverted):
  * `_reads_off_lock` returning False (every read back on the shared, locked connection) ->
    test_a_read_does_not_wait_for_a_thread_holding_the_store_lock and
    test_viewdata_search_and_documents_answer_while_documents_are_ingested fail;
  * `_reads_off_lock` ignoring `self._lock._is_owned()` -> test_a_write_transaction_reads_its_own_changes fails.
"""
import threading
import time

import pytest
from starlette.testclient import TestClient

from canongraph.backends.sqlite_log_store import SqliteLogStore


def _ev(name):
    return {"kind": "entity", "entity_type": "organization", "entity_key": name,
            "payload": {"properties": {"name": name}}}


@pytest.fixture
def lstore(tmp_path, monkeypatch):
    monkeypatch.setenv("CG_STORE_READERS", "1")      # off by default outside the desktop engine
    s = SqliteLogStore(str(tmp_path / "log.sqlite"), resolution={"organization": ["name"]},
                       entity_types=["organization"], relationships={})
    s.init_schema()
    s.append_events([_ev("Alpha Fictional Group"), _ev("Beta Fictional Group")])
    yield s
    s.close()


def test_a_read_does_not_wait_for_a_thread_holding_the_store_lock(lstore):
    held, release = threading.Event(), threading.Event()

    def hog():                                   # what read_events / a projection does for seconds
        with lstore._lock:
            held.set()
            release.wait(10)

    t = threading.Thread(target=hog, daemon=True)
    t.start()
    assert held.wait(5)
    try:
        t0 = time.monotonic()
        rows = lstore.query("SELECT COUNT(*) AS n FROM event_log")
        sig = lstore.log_signature()
        dv = lstore.data_version()
        assert time.monotonic() - t0 < 0.5, "a read queued behind the lock holder"
        assert rows[0]["n"] == 2 and sig[1] == 2 and dv is not None
    finally:
        release.set()
        t.join(5)


def test_an_open_transaction_reads_its_own_uncommitted_changes(lstore):
    with lstore._transaction():
        lstore._conn.execute("UPDATE log_rewrites SET n = 41 WHERE id = 1")
        # the same thread, inside the transaction: only the shared connection can see this
        assert lstore.query("SELECT n FROM log_rewrites WHERE id = 1")[0]["n"] == 41
        assert lstore.log_signature()[2] == 41
    assert lstore.query("SELECT n FROM log_rewrites WHERE id = 1")[0]["n"] == 41   # committed


def test_a_write_transaction_reads_its_own_changes(lstore):
    with lstore.write_lock():
        lstore.append_events([_ev("Gamma Fictional Group")])
        # same thread, lock held: the shared connection (it sees this thread's own transaction)
        assert lstore.query("SELECT COUNT(*) AS n FROM event_log")[0]["n"] == 3
        assert lstore.log_signature()[1] == 3
    # and from another thread, after the commit, a reader sees it
    out = []
    th = threading.Thread(target=lambda: out.append(lstore.query("SELECT COUNT(*) AS n FROM event_log")[0]["n"]))
    th.start()
    th.join(5)
    assert out == [3]


def test_a_reader_cannot_write(lstore):
    c = lstore.read_connection()
    assert c is not None
    with pytest.raises(Exception):
        c.execute("DELETE FROM event_log")


def test_the_signature_follows_writes_from_any_connection(lstore):
    s0 = lstore.log_signature()
    lstore.append_events([_ev("Delta Fictional Group")])
    s1 = lstore.log_signature()
    assert s1[1] == s0[1] + 1 and s1[0] > s0[0]
    other = SqliteLogStore(lstore.db_path, resolution={"organization": ["name"]},
                           entity_types=["organization"], relationships={})
    other.append_events([_ev("Epsilon Fictional Group")])
    other.close()
    assert lstore.log_signature()[1] == s1[1] + 1


def test_readers_can_be_switched_off(lstore, monkeypatch):
    monkeypatch.setenv("CG_STORE_READERS", "0")
    assert lstore.read_connection() is None
    assert lstore.query("SELECT COUNT(*) AS n FROM event_log")[0]["n"] == 2


# ── the whole thing, through the REST app: reads while documents are ingested ─────────────────

@pytest.fixture()
def engine(tmp_path, monkeypatch):
    monkeypatch.setenv("CANONGRAPH_HOME", str(tmp_path / "home"))
    for v in ("CG_TOPOLOGY", "CG_DATA_DIR", "CG_BACKEND", "CANONGRAPH_PROFILE", "CG_TOKENS",
              "CG_AUTH_TOKEN", "CG_READ_ONLY"):
        monkeypatch.delenv(v, raising=False)
    monkeypatch.setenv("CG_EXTRACTION_MODE", "inline")
    monkeypatch.setenv("CG_STORE_READERS", "1")
    from canongraph import server as S
    S._reset_backend()
    for i in range(6):
        S.ingest_document(f"seed{i}.md", f"Seed note {i}. Fictional Dynamics {i} Group employs Alex Sample{i}.",
                          source=f"seed{i}.md")
    yield S
    S._reset_backend()


def test_viewdata_search_and_documents_answer_while_documents_are_ingested(engine):
    S = engine
    cl = TestClient(S.build_rest_app())
    cl.get("/v1/viewdata")                           # the first snapshot exists
    stop = threading.Event()
    done = {"n": 0}

    def importer():                                  # the import: several documents, back to back
        for i in range(12):
            if stop.is_set():
                break
            body = "\n".join(f"Alex Sample{j} is the CFO of Fictional Dynamics {j} Group. It reported ARR of ${j}M."
                             for j in range(60))
            S.ingest_document(f"import{i}.md", f"# Board pack {i}\n{body}", source=f"import{i}.md")
            done["n"] += 1

    t = threading.Thread(target=importer, daemon=True)
    t.start()
    worst = {}
    try:
        for _ in range(6):
            for name, call in (("documents", lambda: cl.get("/v1/documents?limit=20")),
                               ("viewdata", lambda: cl.get("/v1/viewdata")),
                               ("search", lambda: cl.post("/v1/search", json={"query": "Fictional Dynamics ARR", "k": 3}))):
                t0 = time.monotonic()
                r = call()
                worst[name] = max(worst.get(name, 0.0), time.monotonic() - t0)
                assert r.status_code == 200, (name, r.text[:200])
    finally:
        stop.set()
        t.join(60)
    # a generous budget: the point is "not queued behind the whole import", which took minutes
    assert worst["documents"] < 3.0 and worst["viewdata"] < 5.0 and worst["search"] < 8.0, worst


def test_read_connections_do_not_leak_file_descriptors(tmp_path, monkeypatch):
    """Hundreds of stores opened and closed (a test run, a memory switch) must not run the process
    out of descriptors: the per-thread connections go with the store and with their thread."""
    import gc
    import os
    monkeypatch.setenv("CG_STORE_READERS", "1")

    def fds():
        return len(os.listdir("/dev/fd"))

    def cycle(i):
        s = SqliteLogStore(str(tmp_path / f"log{i}.sqlite"), resolution={"organization": ["name"]},
                           entity_types=["organization"], relationships={})
        s.init_schema()
        s.append_events([_ev(f"Org {i} Fictional")])
        s.query("SELECT COUNT(*) AS n FROM event_log")
        s.log_signature()
        t = threading.Thread(target=lambda: s.query("SELECT COUNT(*) AS n FROM event_log"))
        t.start()
        t.join()
        s.close()

    cycle(-1)
    gc.collect()
    before = fds()
    for i in range(25):
        cycle(i)
    gc.collect()
    assert fds() - before <= 6, (before, fds())
