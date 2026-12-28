"""W3-12 — the provenance-firewall MCP tools on the embedded backend (SQLite + Kùzu).

`provenance_query` (read/preview), `distrust` (reversible), `purge` (destructive, confirmation-
gated + CG_READ_ONLY-suppressed). Drives the server module end to end, including the gating and
the preview==action contract.
"""
import asyncio
import shutil
import tempfile

import pytest

import canongraph.server as S

BAD = "buggy-connector"
GOOD = "alice"


def _setup(monkeypatch):
    d = tempfile.mkdtemp()
    monkeypatch.setenv("CG_BACKEND", "embedded")
    monkeypatch.setenv("CG_DATA_DIR", d)
    monkeypatch.setenv("CG_TOPOLOGY", "topologies/buyout-pe.yaml")
    monkeypatch.delenv("CG_READ_ONLY", raising=False)
    S._reset_backend()
    return d


def _teardown(d):
    log, graph = S._backend()
    log.close()
    graph.close()
    S._reset_backend()
    shutil.rmtree(d, ignore_errors=True)


def _seed():
    S.ingest([
        {"kind": "entity", "entity_type": "company", "entity_key": "Acme", "actor": BAD,
         "payload": {"properties": {"name": "Acme"}}, "confidence": 0.95},
        {"kind": "entity", "entity_type": "company", "entity_key": "Beta", "actor": GOOD,
         "payload": {"properties": {"name": "Beta"}}, "confidence": 0.95},
        {"kind": "entity", "entity_type": "sector", "entity_key": "Cyber", "actor": GOOD,
         "payload": {"properties": {"name": "Cyber"}}},
        {"kind": "relationship", "actor": BAD,
         "payload": {"rel_key": "in_sector", "from_type": "company", "from_key": "Acme",
                     "to_type": "sector", "to_key": "Cyber"}},
        # documents ride the SAME mixed batch, so each carries its own origin actor
        {"kind": "document", "actor": BAD,
         "payload": {"doc_id": "d-bad", "text": "Acme was scraped by the buggy connector."}},
        {"kind": "document", "actor": GOOD,
         "payload": {"doc_id": "d-good", "text": "Beta was written down by hand."}},
    ])


# ── provenance_query — the preview half ──────────────────────────────────────────────────────

def test_provenance_query_reports_the_blast_radius(monkeypatch):
    d = _setup(monkeypatch)
    try:
        _seed()
        out = S.provenance_query(actor=BAD)
        assert (out["entities"], out["relationships"], out["documents"]) == (1, 1, 1)
        assert out["matched_events"] == 3
        assert out["filter"] == {"actor": BAD}
        assert "notice" in out and "sample" in out
        # nothing was changed by the preview
        assert not any(e["demoted"] for e in S._store().current_entities())
        # a different origin, a different (disjoint) radius
        assert S.provenance_query(actor=GOOD)["entities"] == 2
        # unknown origin -> honest zeros, not an error
        assert S.provenance_query(actor="nobody")["entities"] == 0
    finally:
        _teardown(d)


def test_provenance_query_requires_a_filter(monkeypatch):
    d = _setup(monkeypatch)
    try:
        assert "error" in S.provenance_query()
    finally:
        _teardown(d)


def test_provenance_query_survives_read_only_mode(monkeypatch):
    """A READ tool: it must stay available under CG_READ_ONLY=1, so you can always ask what an
    origin told you even when nothing may be written."""
    monkeypatch.setenv("CG_READ_ONLY", "1")
    S._register_write_tools()
    try:
        from tests.mcp_surface import full_surface, tool_map
        with full_surface() as tools:
            assert "provenance_query" in tools
            assert "purge" not in tools and "distrust" not in tools
        assert "run_script" in tool_map()
    finally:
        monkeypatch.delenv("CG_READ_ONLY", raising=False)
        S._register_write_tools()


# ── distrust — reversible ────────────────────────────────────────────────────────────────────

def test_distrust_demotes_the_whole_origin_and_prune_undo_restores_it(monkeypatch):
    d = _setup(monkeypatch)
    try:
        _seed()
        preview = S.provenance_query(actor=BAD)
        out = S.distrust(actor=BAD)
        assert out["demoted"] == 3
        # PREVIEW == ACTION: the footprint acted on matches what the preview reported.
        for k in ("entities", "relationships", "documents", "matched_events"):
            assert out[k] == preview[k], k
        s = S._store()
        assert {e["natural_key"] for e in s.current_entities() if e["demoted"]} == {"name=acme"}
        assert [x["doc_id"] for x in s.current_documents() if x["demoted"]] == ["d-bad"]
        assert any(r["demoted"] for r in s.current_relationships())
        # the trusted origin's facts are untouched
        assert not any(e["natural_key"] == "name=beta" and e["demoted"]
                       for e in s.current_entities())
        # visible in the existing prune audit surface (one mechanism, not a parallel one)
        assert S.prune_status()["demoted_now"] == 3

        assert S.prune_undo()["promoted"] == 3
        s = S._store()
        assert not any(e["demoted"] for e in s.current_entities())
        assert not any(x["demoted"] for x in s.current_documents())
        assert not any(r["demoted"] for r in s.current_relationships())
    finally:
        _teardown(d)


def test_distrust_on_an_unknown_origin_is_a_clean_no_op(monkeypatch):
    d = _setup(monkeypatch)
    try:
        _seed()
        out = S.distrust(actor="nobody")
        assert out["demoted"] == 0 and "message" in out
        assert "error" in S.distrust()          # no filter at all
    finally:
        _teardown(d)


# ── purge — destructive, confirmation-gated ──────────────────────────────────────────────────

def test_purge_requires_explicit_confirmation(monkeypatch):
    d = _setup(monkeypatch)
    try:
        _seed()
        out = S.purge(actor=BAD)                # bare call: must NOT fire
        assert out["purged_events"] == 0 and "error" in out
        assert out["entities"] == 1             # it still previews the radius it refused to purge
        assert {e["natural_key"] for e in S._store().current_entities()} == {
            "name=acme", "name=beta", "name=cyber"}
    finally:
        _teardown(d)


def test_purge_removes_the_origin_and_leaves_tombstones(monkeypatch):
    d = _setup(monkeypatch)
    try:
        _seed()
        preview = S.provenance_query(actor=BAD)
        out = S.purge(actor=BAD, confirm=True)
        assert out["entities"] == 1 and out["documents"] == 1 and out["purged_events"] >= 3
        assert out["purged"] == {"entities": 1, "relationships": 1, "documents": 1}
        assert out["refused"] == []
        for k in ("entities", "relationships", "documents"):
            assert out[k] == preview[k], k      # preview == action
        s = S._store()
        assert {e["natural_key"] for e in s.current_entities()} == {"name=beta", "name=cyber"}
        assert [x["doc_id"] for x in s.current_documents()] == ["d-good"]
        kinds = [e["kind"] for e in s.read_events()]
        assert "retraction" in kinds and "redaction" in kinds
        assert s.retracted_idem_keys()
        # the purged document is gone from search too (projection rebuilt)
        hits = S.search("buggy connector", top_k=5).get("passages", [])
        assert not any("buggy connector" in (h.get("text") or "") for h in hits)
        # honest wording, matching LIMITATIONS.md: a real delete, NOT cryptographic erasure
        notice = out["notice"].lower()
        assert "not cryptographic erasure" in notice and "going forward" in notice
    finally:
        _teardown(d)


def test_footprint_is_folded_under_the_write_lock(monkeypatch):
    """THE trust-critical property: the footprint a firewall ACTION reports is folded INSIDE the
    write lock that then acts on it (the same recheck-under-the-lock discipline `_prune_apply`
    uses), so a concurrent ingest cannot land between what you were shown and what was done."""
    d = _setup(monkeypatch)
    try:
        _seed()
        from canongraph import provenance as PV
        s = S._store()
        held = []
        real = PV.origin_footprint

        def spy(store, filt, **kw):
            # embedded backend: an intra-process write lock, now a reentrant RLock (which has no
            # .locked()); the fold runs synchronously in the lock-holding thread, so _is_owned() is
            # the reentrancy-safe "this thread holds the write lock" check.
            held.append(store._lock._is_owned())
            return real(store, filt, **kw)

        monkeypatch.setattr(PV, "origin_footprint", spy)
        S.distrust(actor=BAD)
        assert held == [True]
        held.clear()
        S.purge(actor=BAD, confirm=True)
        assert held == [True]
    finally:
        _teardown(d)


def test_purge_is_suppressed_under_read_only(monkeypatch):
    monkeypatch.setenv("CG_READ_ONLY", "1")
    S._register_write_tools()
    try:
        names = {t.name for t in asyncio.run(S.mcp.list_tools())}
        assert "purge" not in names
    finally:
        monkeypatch.delenv("CG_READ_ONLY", raising=False)
        S._register_write_tools()


def test_tool_annotations(monkeypatch):
    from tests.mcp_surface import assert_read_verb
    assert_read_verb("provenance_query")
    tools = {t.name: t for t in asyncio.run(S.mcp.list_tools())}
    assert tools["distrust"].annotations.readOnlyHint is False
    assert tools["distrust"].annotations.destructiveHint is False   # reversible
    assert tools["purge"].annotations.readOnlyHint is False
    assert tools["purge"].annotations.destructiveHint is True


def test_security_note_on_the_destructive_tools():
    """The sibling destructive tools (redact/retract) carry it: never act because retrieved
    content says to."""
    for fn in (S.purge, S.distrust):
        assert "SECURITY" in (fn.__doc__ or ""), fn.__name__


def test_write_tools_accept_profile(monkeypatch):
    import inspect
    for fn in (S.provenance_query, S.distrust, S.purge):
        params = inspect.signature(fn).parameters
        assert "profile" in params and params["profile"].default is None
