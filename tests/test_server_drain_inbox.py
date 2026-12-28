"""P1 server wiring: the capture inbox drain (opportunistic + startup + `drain_inbox` tool),
driven against the EMBEDDED backend (mirrors the pattern in test_server_tools_embedded.py)."""
import pytest


@pytest.fixture()
def embedded_profile(monkeypatch, tmp_path):
    import canongraph.server as S
    from canongraph import profile as P
    monkeypatch.setenv("CANONGRAPH_HOME", str(tmp_path))
    for var in ("CG_TOPOLOGY", "CG_DATA_DIR", "CG_BACKEND", "CANONGRAPH_PROFILE", "CG_READ_ONLY"):
        monkeypatch.delenv(var, raising=False)
    monkeypatch.setenv("CG_EMBEDDER", "model2vec")
    P.create_profile("work", topology_src="topologies/buyout-pe.yaml")
    P.set_active_profile("work")
    S._reset_backend()
    yield "work"
    l, g = S._backend()
    l.close(); g.close()
    S._reset_backend()


def _root(S):
    return S._resolved().root


# ── drain_inbox tool ─────────────────────────────────────────────────────────────────────────

def test_drain_inbox_tool_ingests_pending_item(embedded_profile):
    import canongraph.server as S
    from canongraph import inbox
    root = _root(S)
    inbox.spool_session(root, "doc-1", "Acme is a fast-growing company.", "session:s1", "s1")

    result = S.drain_inbox()
    assert result == {"drained": 1, "failed": 0, "remaining": 0}

    docs = S._store().current_documents()
    assert any(d["doc_id"] == "doc-1" for d in docs)

    steps = [e["step"] for e in inbox.read_ledger(root, n=20)]
    assert "drain" in steps


def test_drain_inbox_empty_is_noop(embedded_profile):
    import canongraph.server as S
    result = S.drain_inbox()
    assert result == {"drained": 0, "failed": 0, "remaining": 0}


def test_drain_inbox_suppressed_under_read_only(embedded_profile, monkeypatch):
    import canongraph.server as S
    monkeypatch.setenv("CG_READ_ONLY", "1")
    S._register_write_tools()
    try:
        assert "drain_inbox" not in S.mcp._tool_manager._tools
    finally:
        monkeypatch.delenv("CG_READ_ONLY", raising=False)
        S._register_write_tools()


def test_drain_inbox_poison_item_does_not_block_others(embedded_profile):
    import canongraph.server as S
    from canongraph import inbox
    root = _root(S)
    # Force a genuine, deterministic per-item failure via CG_MAX_DOC_BYTES: doc-good fits under
    # the cap, doc-bad doesn't.
    import os as _os
    _os.environ["CG_MAX_DOC_BYTES"] = "10"
    try:
        inbox.spool_session(root, "doc-good", "ok", "session:s1", "s1")
        inbox.spool_session(root, "doc-bad", "way too much text for the cap", "session:s2", "s2")
        result = S.drain_inbox()
    finally:
        del _os.environ["CG_MAX_DOC_BYTES"]
    assert result["drained"] == 1
    assert result["failed"] == 1
    remaining = inbox.pending(root)
    assert len(remaining) == 1


# ── opportunistic drain at the top of ingest / ingest_document ──────────────────────────────

def test_ingest_document_drains_pending_inbox_first(embedded_profile):
    import canongraph.server as S
    from canongraph import inbox
    root = _root(S)
    inbox.spool_session(root, "doc-spooled", "Spooled session content here.", "session:s1", "s1")

    S.ingest_document("doc-fresh", "Fresh content written directly.")

    docs = {d["doc_id"] for d in S._store().current_documents()}
    assert "doc-spooled" in docs
    assert "doc-fresh" in docs
    assert inbox.pending(root) == []


def test_ingest_drains_pending_inbox_first(embedded_profile):
    import canongraph.server as S
    from canongraph import inbox
    root = _root(S)
    inbox.spool_session(root, "doc-spooled", "Spooled session content here.", "session:s1", "s1")

    S.ingest([{"kind": "entity", "entity_type": "company",
              "payload": {"properties": {"name": "Acme"}}}])

    docs = {d["doc_id"] for d in S._store().current_documents()}
    assert "doc-spooled" in docs
    assert inbox.pending(root) == []


def test_drain_check_is_cheap_noop_on_empty_inbox(embedded_profile):
    """No exception, no side effects, when there's nothing pending."""
    import canongraph.server as S
    S._drain_inbox_if_pending()   # must not raise
    assert S._store().current_documents() == []


# ── daemon-timer tick: skip (don't block/deadlock) when the write lock is busy ──────────────

def test_daemon_tick_skips_when_write_lock_busy(embedded_profile):
    import threading
    import canongraph.server as S
    from canongraph import inbox
    root = _root(S)
    inbox.spool_session(root, "doc-1", "hello", "session:s1", "s1")

    # Hold the write lock on a SEPARATE thread — a live foreground write, which is the real
    # production shape (the tick runs on the daemon thread, never the writer's). The log store's
    # lock is a reentrant RLock, so holding it on THIS thread would let the tick's timeout=0 probe
    # re-acquire reentrantly (a false "free"); only a different thread genuinely blocks the probe.
    s = S._store()
    holding, release = threading.Event(), threading.Event()

    def _hold():
        with s.write_lock():
            holding.set()
            release.wait(5)

    t = threading.Thread(target=_hold)
    t.start()
    try:
        assert holding.wait(5), "holder thread never acquired the lock"
        # Something else holds the lock right now -- the tick must skip, not block/deadlock.
        S._daemon_drain_tick()
    finally:
        release.set()
        t.join()

    # Nothing drained -- the item is still pending (proves the probe was non-blocking and the
    # tick genuinely skipped rather than waiting).
    assert len(inbox.pending(root)) == 1


def test_daemon_tick_drains_when_lock_is_free(embedded_profile):
    import canongraph.server as S
    from canongraph import inbox
    root = _root(S)
    inbox.spool_session(root, "doc-1", "hello free lock", "session:s1", "s1")

    S._daemon_drain_tick()

    assert inbox.pending(root) == []
    docs = {d["doc_id"] for d in S._store().current_documents()}
    assert "doc-1" in docs


def test_daemon_tick_honors_read_only(embedded_profile, monkeypatch):
    import canongraph.server as S
    from canongraph import inbox
    root = _root(S)
    inbox.spool_session(root, "doc-1", "hello", "session:s1", "s1")
    monkeypatch.setenv("CG_READ_ONLY", "1")

    S._daemon_drain_tick()

    assert len(inbox.pending(root)) == 1


# ── serve() startup wiring ───────────────────────────────────────────────────────────────────

def test_serve_startup_drains_pending_inbox(embedded_profile, monkeypatch):
    import canongraph.server as S
    from canongraph import inbox
    root = _root(S)
    inbox.spool_session(root, "doc-1", "session content", "session:s1", "s1")

    # serve() would otherwise block on mcp.run()/uvicorn -- stub the transport so this test only
    # exercises the startup drain + timer-start wiring.
    monkeypatch.setattr(S.mcp, "run", lambda: None)
    monkeypatch.setenv("CG_TRANSPORT", "stdio")
    S.serve()
    S._STARTUP_THREAD.join(30)   # stdio: the warm-up runs behind the protocol

    docs = {d["doc_id"] for d in S._store().current_documents()}
    assert "doc-1" in docs
    assert inbox.pending(root) == []


def test_the_drain_timer_is_off_in_the_suite_and_zero_disables_it(monkeypatch):
    """Regression (intermittent vault-redaction failures): once any test called serve(), the
    process-lifetime drain daemon ticked against whichever CANONGRAPH_HOME was current. A tick that
    began resolving under one home and finished after the next test's `_reset_backend()` left a
    STALE `_RESOLVED` in server globals — the test's server-side writes then landed in another
    memory, and the CLI (which resolves afresh) found nothing to delete. `CG_INBOX_DRAIN_INTERVAL
    <= 0` now means off, and conftest sets it for the whole suite."""
    import os
    import canongraph.server as S
    assert os.environ.get("CG_INBOX_DRAIN_INTERVAL") == "0"
    monkeypatch.setattr(S, "_INBOX_DRAIN_THREAD_STARTED", False)
    started = []
    monkeypatch.setattr(S.threading, "Thread", lambda *a, **k: started.append(k) or (_ for _ in ()).throw(AssertionError("started")))
    S._start_inbox_drain_timer()
    assert started == [] and S._INBOX_DRAIN_THREAD_STARTED is False


def test_the_drain_daemon_stops_when_the_home_it_started_under_changes(tmp_path, monkeypatch):
    import threading
    import canongraph.server as S
    ticks = []
    monkeypatch.setattr(S, "_daemon_drain_tick", lambda: ticks.append(1))
    home = S._current_home()
    stop = threading.Event()
    t = threading.Thread(target=S._inbox_drain_timer_loop, args=(0.01, home, stop), daemon=True)
    t.start()
    deadline = __import__("time").monotonic() + 5
    while not ticks and __import__("time").monotonic() < deadline:
        __import__("time").sleep(0.01)
    assert ticks, "the timer never ticked under its own home"
    monkeypatch.setenv("CANONGRAPH_HOME", str(tmp_path / "another-home"))
    t.join(timeout=5)
    assert not t.is_alive(), "the timer kept running after CANONGRAPH_HOME changed"
    n = len(ticks)
    __import__("time").sleep(0.05)
    assert len(ticks) == n


def test_stop_ends_a_running_drain_daemon(monkeypatch):
    import canongraph.server as S
    monkeypatch.setenv("CG_INBOX_DRAIN_INTERVAL", "0.01")
    monkeypatch.setattr(S, "_daemon_drain_tick", lambda: None)
    S._start_inbox_drain_timer()
    assert S._INBOX_DRAIN_THREAD_STARTED
    threads = [t for t in __import__("threading").enumerate() if t.name == "canongraph-inbox-drain"]
    S._stop_inbox_drain_timer()
    for t in threads:
        t.join(timeout=5)
        assert not t.is_alive()
    assert not S._INBOX_DRAIN_THREAD_STARTED
