"""Fable P5: batched drain projection — draining N pending capture-inbox documents runs ONE
projection (the expensive chunk/vector reindex), not N, fixing the measured O(N^2) per-drain
cost (F5) while preserving P1's guarantees (remove-only-on-commit, idempotent-by-doc_id,
poison-item isolation). Single-document `ingest_document`/`ingest_transcript` calls still project
immediately, exactly once, unchanged.
"""
import pytest

import canongraph.project as PJ
import canongraph.server as S


@pytest.fixture()
def embedded_profile(monkeypatch, tmp_path):
    # A real ON-DISK named profile (not the ad-hoc CG_DATA_DIR case, which resolves an empty
    # `root` and can never spool/drain -- the capture inbox lives under the profile root).
    from canongraph import profile as P
    monkeypatch.setenv("CANONGRAPH_HOME", str(tmp_path))
    for var in ("CG_TOPOLOGY", "CG_DATA_DIR", "CG_BACKEND", "CANONGRAPH_PROFILE", "CG_READ_ONLY"):
        monkeypatch.delenv(var, raising=False)
    monkeypatch.setenv("CG_EMBEDDER", "model2vec")
    P.create_profile("work", topology_src="topologies/buyout-pe.yaml")
    P.set_active_profile("work")
    S._reset_backend()
    yield "work"
    log, graph = S._backend()
    log.close()
    graph.close()
    S._reset_backend()


def _root():
    return S._resolved().root


def _count_project_calls(monkeypatch):
    """Spy on Projector.project (class-level patch): counts every real invocation while still
    running the original implementation, so the test observes genuine end-to-end behavior
    (documents really get chunked/embedded/indexed), not a stub."""
    calls = []
    original = PJ.Projector.project

    def spy(self):
        calls.append(1)
        return original(self)

    monkeypatch.setattr(PJ.Projector, "project", spy)
    return calls


def test_drain_inbox_runs_one_projection_for_n_documents(embedded_profile, monkeypatch):
    from canongraph import inbox
    root = _root()
    n = 5
    for i in range(n):
        inbox.spool_session(root, f"doc-{i}",
                           f"Session content number {i} about Project Falcon revenue.",
                           f"session:s{i}", f"s{i}")

    calls = _count_project_calls(monkeypatch)
    result = S.drain_inbox()

    assert result == {"drained": n, "failed": 0, "remaining": 0}
    assert len(calls) == 1, f"expected exactly ONE projection for the batch, got {len(calls)}"

    docs = {doc["doc_id"] for doc in S._store().current_documents()}
    for i in range(n):
        assert f"doc-{i}" in docs

    # All N are genuinely searchable (chunked + embedded), not just materialized.
    hits = S.search("Project Falcon revenue", top_k=10)
    assert len(hits.get("passages", [])) > 0


def test_drain_inbox_batched_projection_runs_under_write_lock(embedded_profile, monkeypatch):
    """P5 review must-fix: the aggregate batched projection must hold the write lock — same as
    every other project() call site — so it can't race a concurrent foreground ingest's own
    project() on the single-writer graph (the exact watermark/single-writer hazard project.py's
    contract warns about)."""
    from canongraph import inbox
    root = _root()
    for i in range(2):
        inbox.spool_session(root, f"d{i}", f"content {i} about Project Falcon revenue",
                           f"session:s{i}", f"s{i}")

    observed = {}
    original = PJ.Projector.project

    def spy(self):
        # At the moment the batched projection runs, the write lock must already be held. Probe from
        # a SEPARATE thread: the log store's lock is a reentrant RLock, so a *same-thread* re-acquire
        # would succeed even while the lock is held (reentrancy) — a false "free". Only a DIFFERENT
        # thread is blocked by the held RLock, which is what actually proves single-writer exclusion.
        import threading
        probe = {}

        def _probe():
            try:
                with S._store().write_lock(timeout=0):
                    probe["held"] = False   # another thread acquired it -> NOT held (bug)
            except Exception:
                probe["held"] = True        # another thread blocked -> lock held (correct)

        t = threading.Thread(target=_probe)
        t.start()
        t.join()
        observed["held"] = probe.get("held")
        return original(self)

    monkeypatch.setattr(PJ.Projector, "project", spy)
    S.drain_inbox()
    assert observed.get("held") is True, "batched projection must run under the write lock"


def test_drain_inbox_batched_projection_preserves_remove_on_commit(embedded_profile, monkeypatch):
    """P1 guarantee: even in the batched path, a failing item is never removed, and succeeding
    items ARE removed even though their projection was deferred to the end of the batch."""
    from canongraph import inbox
    root = _root()
    monkeypatch.setenv("CG_MAX_DOC_BYTES", "10")
    inbox.spool_session(root, "doc-good", "ok", "session:s1", "s1")
    inbox.spool_session(root, "doc-bad", "way too much text for the tiny cap",
                       "session:s2", "s2")
    calls = _count_project_calls(monkeypatch)
    result = S.drain_inbox()

    assert result["drained"] == 1
    assert result["failed"] == 1
    assert len(calls) == 1                # ONE projection even though one item failed
    remaining = inbox.pending(root)
    assert len(remaining) == 1
    docs = {doc["doc_id"] for doc in S._store().current_documents()}
    assert "doc-good" in docs
    assert "doc-bad" not in docs


def test_drain_inbox_empty_batch_never_projects(embedded_profile, monkeypatch):
    calls = _count_project_calls(monkeypatch)
    result = S.drain_inbox()
    assert result == {"drained": 0, "failed": 0, "remaining": 0}
    assert len(calls) == 0


def test_drain_inbox_all_failed_batch_never_projects(embedded_profile, monkeypatch):
    from canongraph import inbox
    root = _root()
    monkeypatch.setenv("CG_MAX_DOC_BYTES", "1")
    inbox.spool_session(root, "doc-bad-1", "too big for the cap", "session:s1", "s1")
    inbox.spool_session(root, "doc-bad-2", "also too big for the cap", "session:s2", "s2")
    calls = _count_project_calls(monkeypatch)
    result = S.drain_inbox()
    assert result["drained"] == 0
    assert result["failed"] == 2
    assert len(calls) == 0                # nothing succeeded -- nothing to project


def test_single_doc_ingest_document_still_projects_exactly_once(embedded_profile, monkeypatch):
    calls = _count_project_calls(monkeypatch)
    S.ingest_document("solo-doc", "A single explicit document write.")
    assert len(calls) == 1


def test_opportunistic_drain_at_top_of_ingest_document_is_also_batched(embedded_profile,
                                                                       monkeypatch):
    """The opportunistic drain (`_drain_inbox_if_pending`, called at the top of `ingest`/
    `ingest_document`) uses the SAME batched projection path as the explicit `drain_inbox` tool."""
    from canongraph import inbox
    root = _root()
    for i in range(3):
        inbox.spool_session(root, f"spooled-{i}", f"Spooled content {i}.", f"session:s{i}",
                           f"s{i}")

    calls = _count_project_calls(monkeypatch)
    S.ingest_document("fresh-doc", "Freshly written content.")

    # ONE projection for the drained batch (opportunistic, at the top of ingest_document) plus
    # ONE for the fresh doc's own immediate write (defer_projection=False, unchanged) = 2.
    assert len(calls) == 2
    docs = {doc["doc_id"] for doc in S._store().current_documents()}
    for i in range(3):
        assert f"spooled-{i}" in docs
    assert "fresh-doc" in docs
    assert inbox.pending(root) == []


def test_drain_inbox_tool_still_reports_counts_matching_test_server_drain_inbox(embedded_profile):
    """Sanity check that the batched path didn't change drain_inbox's public return shape."""
    from canongraph import inbox
    root = _root()
    inbox.spool_session(root, "doc-1", "Acme is a fast-growing company.", "session:s1", "s1")
    result = S.drain_inbox()
    assert result == {"drained": 1, "failed": 0, "remaining": 0}
