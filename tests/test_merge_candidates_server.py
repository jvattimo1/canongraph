"""W3-9 — probable duplicates, wired end-to-end through the MCP tool (embedded backend).

The scoring/regime logic is covered store-level on BOTH backends in test_merge_candidates.py.
This file covers the TOOL surface: the active-profile + topology wiring, the injection-safety
contract in the docstring, and the property that matters most for a READ tool — calling it writes
NOTHING (mirrors test_prune_promote_server.py's embedded setup).
"""
import shutil
import tempfile

import canongraph.server as S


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
        {"kind": "entity", "entity_type": "company", "entity_key": "Acme Corp",
         "payload": {"properties": {"name": "Acme Corp"}}},
        {"kind": "entity", "entity_type": "company", "entity_key": "Acme Corporation",
         "payload": {"properties": {"name": "Acme Corporation"}}},
        {"kind": "entity", "entity_type": "company", "entity_key": "Northwind Trading",
         "payload": {"properties": {"name": "Northwind Trading"}}},
        {"kind": "entity", "entity_type": "company", "entity_key": "Blue Harbor Group",
         "payload": {"properties": {"name": "Blue Harbor Group"}}},
        {"kind": "entity", "entity_type": "deal", "entity_key": "Everest",
         "payload": {"properties": {"codename": "Everest"}}},
        {"kind": "entity", "entity_type": "deal", "entity_key": "Rainier",
         "payload": {"properties": {"codename": "Rainier"}}},
    ] + [
        {"kind": "relationship",
         "payload": {"rel_key": "targets", "from_type": "deal", "from_key": deal,
                     "to_type": "company", "to_key": co}}
        for deal in ("Everest", "Rainier")
        for co in ("Acme Corp", "Acme Corporation", "Northwind Trading", "Blue Harbor Group")
    ])


def _pair(res, one, other):
    want = {one, other}
    return next((c for c in res["candidates"] if {c["a"]["name"], c["b"]["name"]} == want), None)


def test_merge_candidates_end_to_end_over_the_active_profile(monkeypatch):
    d = _setup(monkeypatch)
    try:
        _seed()
        res = S.merge_candidates(entity_type="company")
        dup = _pair(res, "Acme Corp", "Acme Corporation")
        assert dup is not None and dup["action"] == "merge"
        assert dup["apply"]["tool"] == "merge"
        assert {n["name"] for n in dup["shared_neighbors"]} == {"Everest", "Rainier"}
        # the suggested merge call is one the real tool accepts
        assert dup["apply"]["args"]["entity_type"] == "company"
        assert res["by_action"]["merge"] >= 1
        assert "METADATA" in res["notice"] and "NOTHING was changed" in res["notice"]
    finally:
        _teardown(d)


def test_low_name_similarity_pair_gets_the_retractable_bridge_not_a_merge(monkeypatch):
    """buyout-pe declares no `suspected_same_as` edge, so the tool refuses to hand over a payload
    topology validation would reject — and still never proposes a merge for this regime."""
    d = _setup(monkeypatch)
    try:
        _seed()
        res = S.merge_candidates(entity_type="company", limit=50)
        bridge = _pair(res, "Northwind Trading", "Blue Harbor Group")
        assert bridge is not None
        assert bridge["regime"] == "structural_only"
        assert bridge["action"] == "link_suspected_same_as"
        assert bridge["apply"]["tool"] is None
        assert "suspected_same_as" in bridge["apply"]["note"]
        assert res["by_action"]["merge"] == sum(
            1 for c in res["candidates"]
            if c["action"] == "merge" and c["regime"] == "name_similar")
    finally:
        _teardown(d)


def test_merge_candidates_writes_nothing(monkeypatch):
    """It is registered readOnlyHint=True — hold it to that: no event is appended, no entity or
    relationship changes, however many times it is called."""
    d = _setup(monkeypatch)
    try:
        _seed()
        s = S._store()
        before = (len(s.read_events()), s.count_entities(), s.count_relationships())
        S.merge_candidates()
        S.merge_candidates(entity_type="company", limit=1, min_score=0.5)
        after = (len(s.read_events()), s.count_entities(), s.count_relationships())
        assert before == after
    finally:
        _teardown(d)


def test_tool_docstring_carries_the_injection_safety_note(monkeypatch):
    """Sibling read tools (search / prune_preview) all carry the same contract; a new read surface
    that an agent can act on must not be the one that drops it."""
    doc = " ".join((S.merge_candidates.__doc__ or "").split())
    assert "SECURITY" in doc
    assert "METADATA" in doc and "never the text of any stored document" in doc
    assert "READ-ONLY" in doc
