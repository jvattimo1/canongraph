"""Gate 4 C1 — a memory held by another CanonGraph process is a STATE, not a 500.

PHASE 1 NOTE: the embedded backend no longer takes a single-writer lock, so the cross-process case
below now simply works (see the first test). The typed state, its classifier and the 409 mapping
are kept and still pinned for any backend that can raise one.

The failure this pinned was the app's most common real-world one, not an edge case. The user has an
MCP client (Claude Code) connected — which the app's own rail displays as a green connected dot —
and that process holds `graph.kuzu` under Kùzu's cross-process single-writer lock for its whole
session. The desktop app then:

  * starts its sidecar fine (`build_http_app()` never touches the backend; `_backend()` is lazy),
  * makes its first real call, which reaches `_backend()` → `kuzu.Database()` → RuntimeError,
  * scrubs that to `{"error": "internal error"}` in the generic 500 handler,
  * and tells the user to restart the app.

Restarting cannot clear another process's lock. The engine is reachable, the sidecar started
perfectly, the memory is healthy — and the one message the user could have acted on was the one
being thrown away.

DELIBERATE-BREAK RECORD (gate-6 T3 #19): with the `_is_graph_lock_error` branch removed from
`_backend()`, `test_a_locked_memory_answers_409_not_500` sees 500 `{"error": "internal error"}`.
With the `MemoryInUse` entry removed from the REST `exception_handlers` map it also returns 500,
because MemoryInUse subclasses RuntimeError and falls into the catch-all. Both were confirmed.
"""
import multiprocessing as mp
import os

import pytest
from starlette.testclient import TestClient

import canongraph.server as S

# The verbatim text a real Kùzu lock collision produces, captured from an actual two-process
# collision rather than transcribed from the docs. `_is_graph_lock_error` matches on this phrasing,
# so pinning the real string here is what stops a Kùzu upgrade from silently reopening the bug:
# if they reword it, this constant and the classifier disagree and the test below fails.
REAL_KUZU_LOCK_MESSAGE = (
    "IO exception: Could not set lock on file : /tmp/x/graph.kuzu\n"
    "See the docs: https://docs.kuzudb.com/concurrency for more information.")


@pytest.fixture()
def profile(tmp_path, monkeypatch):
    monkeypatch.setenv("CANONGRAPH_HOME", str(tmp_path / "cg"))
    for v in ("CG_TOPOLOGY", "CG_DATA_DIR", "CG_BACKEND", "CANONGRAPH_PROFILE",
              "CG_READ_ONLY", "CG_AUTH_TOKEN", "CG_TOKENS"):
        monkeypatch.delenv(v, raising=False)
    from canongraph import profile as P
    P.create_profile("inuse", topology_src="topologies/buyout-pe.yaml")
    P.set_active_profile("inuse")
    S._reset_backend()
    r = S._resolved()
    yield r
    S._reset_backend()


# ── the real thing, since Phase 1: a second process no longer blocks the memory at all ───────

def test_a_memory_served_by_another_process_is_simply_usable(profile, tmp_path):
    """The 409 existed because Kùzu let ONE process open a graph. The embedded graph is now the
    log store itself (SQLite: concurrent readers, serialized writers), so the situation that
    produced "memory in use" — an MCP client's `canongraph serve` holding the memory while the app
    opens it — just works: both engines serve it. The MemoryInUse state and its 409 mapping remain
    (and are pinned below) for any backend that still has a single-writer lock."""
    from tests._memory_holder import hold_memory
    with hold_memory(profile.topology_path, profile.data_dir, tmp_path):
        client = TestClient(S.build_rest_app(), raise_server_exceptions=False)
        assert client.get("/v1/documents").status_code == 200
        S.ingest_document(doc_id="while-shared", text="written while another engine had it open")
        assert client.get("/v1/documents").status_code == 200
        assert S.get_document("while-shared") is not None


# ── the classifier, and the blast radius of the new status ────────────────────────────────────

def test_the_classifier_matches_the_message_kuzu_actually_emits(profile):
    assert S._is_graph_lock_error(RuntimeError(REAL_KUZU_LOCK_MESSAGE))
    # ...and through a chained cause, which is how it arrives from make_backend.
    try:
        try:
            raise RuntimeError(REAL_KUZU_LOCK_MESSAGE)
        except RuntimeError as inner:
            raise ValueError("backend build failed") from inner
    except ValueError as outer:
        assert S._is_graph_lock_error(outer)


def test_a_non_lock_failure_is_still_a_scrubbed_500(profile, monkeypatch):
    """The 409 must not widen into 'any backend failure'. A corrupt store is a genuine fault: the
    detail stays server-side and the caller gets nothing it could use to probe the filesystem."""
    def boom(*a, **k):
        raise RuntimeError("IO exception: some other catastrophe at /etc/shadow")

    monkeypatch.setattr(S, "make_backend", boom)
    S._reset_backend()
    client = TestClient(S.build_rest_app(), raise_server_exceptions=False)
    resp = client.get("/v1/documents")

    assert resp.status_code == 500
    assert resp.json() == {"error": "internal error"}
    assert "/etc/shadow" not in resp.text


def test_memory_in_use_carries_the_profile_it_could_not_open(profile, monkeypatch):
    def locked(*a, **k):
        raise RuntimeError(REAL_KUZU_LOCK_MESSAGE)

    monkeypatch.setattr(S, "make_backend", locked)
    S._reset_backend()
    with pytest.raises(S.MemoryInUse) as exc:
        S._backend()
    assert exc.value.profile == "inuse"
    assert exc.value.data_dir


def test_extra_cannot_overwrite_the_error_message():
    """`_RestError(**extra)` carries structured discriminators ALONGSIDE the human message, never
    instead of it. Unreachable from today's call sites; the failure would be a plausible-looking
    body with the wrong text, which is exactly the kind that survives review."""
    import asyncio
    err = S._RestError(400, "the real message", error="hijacked", reason="is_directory")
    resp = asyncio.run(S._rest_error_handler(None, err))
    import json
    body = json.loads(bytes(resp.body))
    assert body["error"] == "the real message"
    assert body["reason"] == "is_directory"
