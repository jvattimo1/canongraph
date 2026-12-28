"""cg119 - prose links the old local tagger auto-accepted are put back for review, once, undoably.
All names invented."""
import json

import pytest
from starlette.testclient import TestClient

from canongraph.autonomy import legacy_prose as LP
from canongraph.backends import kinds
from tests.autonomy_fixtures import FakeModel, mem  # noqa: F401

TEXT = "Tom Albrecht joined the team of Harbor Analytics last spring."


def _old_edge(S, monkeypatch, doc="a.md", text=TEXT, rel=("works_at", "Tom Albrecht",
                                                          "Harbor Analytics")):
    """An edge accepted the way builds before cg104 did it."""
    monkeypatch.setenv("CG_TAGGER_RELATIONS", "auto")
    FakeModel.rels = [rel]
    S.ingest_document(doc, text, source=doc)
    monkeypatch.delenv("CG_TAGGER_RELATIONS")
    FakeModel.rels = []


def _edges(S):
    return S._store().query("SELECT rel_key FROM relationship")


def _kinds(S):
    return [r["kind"] for r in S._store().query("SELECT kind FROM event_log ORDER BY event_id")]


def _snap(S):
    q = lambda sql: [tuple(r.values()) for r in S._store().query(sql)]  # noqa: E731
    return (q("SELECT * FROM relationship ORDER BY 1,2,3"),
            q("SELECT proposal_id, status FROM proposal ORDER BY proposal_id"))


def _rel_proposal(S):
    return next(p for p in S.list_proposals(None, None, 100)["proposals"]
                if p["change"].get("kind") == "relationship")


def test_an_old_auto_accepted_prose_edge_goes_back_for_review_and_undo_restores_it(mem,
                                                                                  monkeypatch):
    S = mem
    _old_edge(S, monkeypatch)
    before = _snap(S)
    assert len(_edges(S)) == 1 and _rel_proposal(S)["status"] == "accepted"
    out = LP.run(S)
    assert out["state"] == "ran" and out["demoted"] == 1
    assert _edges(S) == [] and _rel_proposal(S)["status"] == "pending"
    # reads: not a fact any more (describe, graph), present wherever held items are
    assert not (S.describe_entity("Tom Albrecht").get("relationships") or [])
    app = TestClient(S.build_rest_app())
    assert not [e for e in app.get("/v1/viewdata").json()["graph"]["edges"]
                if e.get("rel") == "works_at"]
    assert _rel_proposal(S)["proposal_id"] in {
        p["proposal_id"] for p in app.get("/v1/proposals?status=pending").json()["proposals"]}
    entries = app.get("/v1/activity").json()["entries"]
    assert entries[0]["kind"] == "veto" and entries[0]["undo"]["available"]
    assert entries[0]["title"] == "1 link from the old tagger was put back for review"
    # the policy does not take it again, and the quiet pass sets it aside like any held item
    from canongraph.autonomy import engine
    assert engine.sweep_all(S)["auto_accepted"] == 0 and _edges(S) == []
    assert S._quiet_migration().get("legacy_prose") is None
    assert _edges(S) == []
    assert _rel_proposal(S)["status"] in ("pending", "set_aside")
    # undo restores it exactly
    r = app.post("/v1/activity/undo", json={"group_id": entries[0]["group_id"]})
    assert r.status_code == 200, r.text
    assert _snap(S) == before
    assert LP.run(S)["state"] == "done" and _edges(S)         # never runs again after an undo


def test_idempotent_and_dry_run_writes_nothing(mem, monkeypatch):
    S = mem
    _old_edge(S, monkeypatch)
    n = len(_kinds(S))
    d = LP.run(S, dry_run=True)
    assert d["state"] == "dry_run" and d["would_demote"] == 1 and len(_kinds(S)) == n
    assert LP.run(S)["demoted"] == 1
    after = _kinds(S)
    assert after.count(LP.KIND) == 1
    again = LP.run(S)
    assert again["state"] == "done" and again["demoted"] == 1 and _kinds(S) == after
    assert "legacy_prose" not in S._quiet_migration()      # nothing to say the second time


def test_a_person_confirmed_edge_is_left(mem, monkeypatch):
    from canongraph.autonomy import spotcheck
    S = mem
    _old_edge(S, monkeypatch)
    spotcheck.answer(S, _rel_proposal(S)["proposal_id"], "right", actor="joe")
    out = LP.run(S)
    assert out["demoted"] == 0 and out["left"] == {"person": 1} and len(_edges(S)) == 1


def test_an_edge_a_pattern_also_states_is_left(mem, monkeypatch):
    S = mem
    _old_edge(S, monkeypatch, text="Tom Albrecht works at Harbor Analytics.")
    out = LP.run(S, dry_run=True)
    assert out["would_demote"] == 0 and out["left"] == {"second_source": 1}, out


def test_an_edge_two_independent_documents_state_is_left(mem, monkeypatch):
    S = mem
    rel = ("works_at", "Rachel Kim", "Cortland Freight")
    _old_edge(S, monkeypatch, doc="b.md", rel=rel,
              text="Rachel Kim joined the team of Cortland Freight in the spring of last year, "
                   "after a long career in shipping.")
    _old_edge(S, monkeypatch, doc="c.md", rel=rel,
              text="The quarterly report notes that Rachel Kim joined the team of Cortland "
                   "Freight and now leads the Rotterdam desk.")
    out = LP.run(S, dry_run=True)
    assert out["would_demote"] == 0 and out["left"] == {"second_source": 1}, out
    assert LP.run(S)["demoted"] == 0 and len(_edges(S)) == 1


def test_agent_and_non_prose_edges_are_never_touched(mem, monkeypatch):
    S = mem
    S.ingest([{"kind": "entity", "entity_type": "person", "entity_key": "Tom Albrecht",
               "payload": {"properties": {"name": "Tom Albrecht"}}},
              {"kind": "entity", "entity_type": "organization", "entity_key": "Harbor Analytics",
               "payload": {"properties": {"name": "Harbor Analytics"}}},
              {"kind": "relationship", "payload": {
                   "rel_key": "works_at", "from_type": "person", "from_key": "Tom Albrecht",
                   "to_type": "organization", "to_key": "Harbor Analytics"}}])
    n = len(_edges(S))
    out = LP.run(S)
    assert n == 1 and out["demoted"] == 0 and len(_edges(S)) == 1
    p = {"change": {"kind": "relationship"}, "origin": "document_extraction",
         "signals": {"extractor": "table"}}
    assert LP._is_prose(p) is False
    assert LP._is_prose({**p, "signals": {"extractor": "gliner2", "table": {"t": 1}}}) is False
    assert LP._is_prose({**p, "signals": {"extractor": "model"}}) is False
    assert LP._is_prose({**p, "signals": {}}) is None          # not recorded: left, counted


def test_unclear_provenance_and_imported_projects_are_left(mem, monkeypatch):
    S = mem
    _old_edge(S, monkeypatch)
    monkeypatch.setattr(LP, "_imported", lambda S_: True)
    out = LP.run(S, dry_run=True)
    assert out["would_demote"] == 0 and out["left"] == {"imported": 1}


def test_skipped_while_an_import_runs_and_runs_after(mem, monkeypatch):
    S = mem
    _old_edge(S, monkeypatch)
    monkeypatch.setattr(LP, "import_running", lambda S_: True)
    out = LP.run(S)
    assert out["state"] == "skipped" and out["retry"] and _kinds(S).count(LP.KIND) == 0
    monkeypatch.undo()
    monkeypatch.setattr(LP, "import_running", lambda S_: False)
    assert LP.run(S)["state"] == "ran"


def test_switch_and_old_behaviour_env_skip(mem, monkeypatch):
    S = mem
    _old_edge(S, monkeypatch)
    monkeypatch.setenv("CG_TAGGER_RELATIONS", "auto")
    assert LP.run(S)["state"] == "skipped"
    monkeypatch.delenv("CG_TAGGER_RELATIONS")
    monkeypatch.setenv("CG_LEGACY_PROSE", "off")
    assert LP.run(S)["state"] == "skipped" and len(_edges(S)) == 1


def test_replay_full_incremental_and_a_build_without_the_kind(mem, monkeypatch):
    S = mem
    _old_edge(S, monkeypatch)
    LP.run(S)
    want = _snap(S)
    S._projector().rebuild_from_log(floor=S._demote_floor())
    assert _snap(S) == want
    s = S._store()
    s.apply_incremental(floor=S._demote_floor())
    assert _snap(S) == want
    handler = kinds.KIND_REGISTRY.pop(LP.KIND)             # an old build does not know the kind
    try:
        S._projector().rebuild_from_log(floor=S._demote_floor())
        assert _snap(S) == want
    finally:
        kinds.KIND_REGISTRY[LP.KIND] = handler
    assert not kinds.forces_full_replay(LP.KIND)
    assert not kinds.KIND_REGISTRY[LP.KIND].materializes
