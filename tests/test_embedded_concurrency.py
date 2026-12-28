"""Settle the SUSPECTED embedded-backend concurrency race before launch (settle-before-launch
review item): `KuzuGraphStore` (canongraph/backends/kuzu_graph_store.py) holds ONE unsynchronized
`self._conn = kuzu.Connection(...)`. Write tools (`ingest`/`ingest_document`) serialize with each
other via the log-store `write_lock` and call `graph.project()`/`project_incremental()` on that
shared connection under it — but READ tools (`search`/`describe_entity`/`query`/`benchmark`) take
NO lock at all and hit the SAME connection (`server._graph()` returns the one cached backend graph
object; see `_graph().vector_search(...)` in `search()`, `_graph().run_read_query(...)` in
`query()`). On the HTTP transport (streamable-http, see the comment at server.py ~line 2540)
concurrent MCP tool calls run as real Python threads in one process, so a reader can call into
Kùzu while a writer's `project()` is mid-flight on the same `Connection` — a documented-unsafe
combination for Kùzu's Python `Connection` object.

This test drives that scenario for REAL: a writer thread repeatedly calling `ingest`/
`ingest_document` (each `ingest_document` call rebuilds the whole Chunk table + vector index via
`_write_documents`, and each `ingest` call rewrites entities via `project()` — both funnel through
`self._conn`) while several reader threads concurrently hammer `search`/`describe_entity`/`query`
on the exact same embedded backend/connection — actual `threading.Thread`s racing the GIL across
hundreds of read/write interleavings, NOT a simulated/sequential interleaving (the existing
registry/concurrency tests simulate interleavings sequentially; this one is real threads).

If this reproduces a crash/exception/corrupt result, `KuzuGraphStore` gets a `threading.RLock`
guarding all `self._conn` access (reads AND writes) — see the store's `_lock`/`_guarded` doc if
present. If it does NOT reproduce, this test still stands as a regression guard proving the
current (real-thread) behavior is safe."""
import threading

import pytest

import canongraph.cli as C
import canongraph.server as S


@pytest.fixture
def home(monkeypatch, tmp_path):
    monkeypatch.setenv("CANONGRAPH_HOME", str(tmp_path))
    monkeypatch.setenv("CG_EMBEDDER", "model2vec")
    for var in ("CG_BACKEND", "CANONGRAPH_PROFILE", "CG_READ_ONLY", "CG_DATA_DIR"):
        monkeypatch.delenv(var, raising=False)
    S._reset_backend()
    yield tmp_path
    S._reset_backend()


def _seed():
    """Init the default (embedded, bundled `personal` topology) profile and give both the reader
    paths (search / describe_entity / query) and the writer path something real to act on."""
    C.main(["init", "--name", "default"])
    S._reset_backend()
    S.ingest([{"kind": "entity", "entity_type": "person", "entity_key": "Alice",
               "payload": {"properties": {"name": "Alice", "role": "eng"}}},
              {"kind": "entity", "entity_type": "organization", "entity_key": "Acme",
               "payload": {"properties": {"name": "Acme", "kind": "company"}}},
              {"kind": "relationship",
               "payload": {"rel_key": "member_of", "from_type": "person", "from_key": "Alice",
                           "to_type": "organization", "to_key": "Acme", "properties": {}}}])
    S.ingest_document(
        "seed", "Alice works on the Aurora project with the perception team at Acme.",
        source="seed")


WRITE_ITERS = 40
N_READER_THREADS = 6
READER_TAIL_ITERS = 15   # extra read iterations each reader keeps doing after the writer finishes


def test_concurrent_reads_during_writes_on_shared_kuzu_connection(home):
    """Real-thread hammer of the suspected race: one writer thread alternates `ingest_document`
    (triggers `_write_documents`: DROP/CREATE the Chunk table + CREATE_VECTOR_INDEX on
    `self._conn`) and `ingest` (triggers `project()`'s MERGE writes on `self._conn`), while
    N_READER_THREADS reader threads concurrently call `search`/`describe_entity`/`query` — all
    against the SAME embedded backend object, so every call funnels through the one
    `KuzuGraphStore._conn`. Runs WRITE_ITERS writes interleaved with a continuous flood of reads
    from every reader thread (each reader does 3 read calls per loop, so WRITE_ITERS=40 writes
    race against on the order of many hundreds of concurrent read calls — well past the "few
    hundred interleavings" bar). Any exception from either side, or a thread that never returns
    (deadlock), fails the test."""
    _seed()
    errors = []
    errors_lock = threading.Lock()
    stop = threading.Event()

    def record(label, exc):
        with errors_lock:
            errors.append((label, repr(exc)))

    def writer():
        for i in range(WRITE_ITERS):
            try:
                if i % 2 == 0:
                    S.ingest_document(
                        f"doc{i}",
                        f"Iteration {i}: Aurora perception team note about Alice and Acme, "
                        f"revision {i}.",
                        source=f"doc{i}")
                else:
                    S.ingest([{"kind": "entity", "entity_type": "person",
                               "entity_key": f"Person{i}",
                               "payload": {"properties": {"name": f"Person{i}", "role": "eng"}}}])
            except Exception as e:      # noqa: BLE001 - deliberately catch-all: any write failure
                record("writer", e)     # under concurrent reads is exactly what we're hunting for
        stop.set()

    def reader(idx):
        i = 0
        # Keep reading for the whole writer run, then a fixed tail afterward so the LAST writes
        # (including the final project()/_write_documents call) are also raced against, not just
        # the early ones.
        #
        # NOTE (FIXED): describe_entity never touches the Kùzu graph at all in this codebase — it
        # reads exclusively from the SQLite log store (`current_entities`/
        # `relationships_with_endpoints`, via `_describe_entity_impl`). That store previously had
        # its OWN unsynchronized shared connection: read methods took NO lock against the log
        # store's `write_lock()`-protected writes (only the write path serialized, on
        # `self._lock`), which could surface as a rare (~1-in-10+ runs, observed empirically)
        # `json.loads(None)` TypeError from THIS call. `sqlite_log_store.py` now guards EVERY
        # `self._conn` access (reads and writes) with a single reentrant `threading.RLock` —
        # mirroring the `KuzuGraphStore` RLock fix above — so this race is closed too. search/query
        # below exercise the Kùzu connection this test also targets; describe_entity here exercises
        # the SQLite log-store connection, and both are expected to be race-free.
        while not stop.is_set() or i < READER_TAIL_ITERS:
            try:
                S.search("Aurora perception", top_k=3)
                S.describe_entity("Alice")
                S.query("people_in_org", {"name": "Acme"})
            except Exception as e:      # noqa: BLE001 - same rationale as the writer side
                record(f"reader-{idx}", e)
            if stop.is_set():
                i += 1

    threads = [threading.Thread(target=writer, name="writer")]
    threads += [threading.Thread(target=reader, args=(idx,), name=f"reader-{idx}")
                for idx in range(N_READER_THREADS)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(timeout=180)
    hung = [t.name for t in threads if t.is_alive()]
    assert not hung, f"thread(s) never returned — possible deadlock: {hung}"
    assert errors == [], (
        f"race reproduced: {len(errors)} error(s) from concurrent reads during writes on the "
        f"shared Kùzu connection (first 5): {errors[:5]}")
