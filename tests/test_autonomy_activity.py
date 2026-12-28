"""Deliverable 7 — the activity feed and exact group undo.

Undo purges a group's accepted facts and their decisions (the sanctioned retract-style exception to
append-only), appends a contentless `activity_undone` marker and rebuilds: the memory is then
EXACTLY what the same documents produce with autonomy off (replay equality), a rebuild changes
nothing, and an undone finding is never auto-accepted again."""
import pytest
from starlette.testclient import TestClient

from canongraph.autonomy import engine
from tests.autonomy_fixtures import find, mem  # noqa: F401

DOC_A = "Kestrel Growth Partners signed the letter of intent with Maya Okonkwo."
DOC_B = "The buyer, Kestrel Growth Partners, met Maya Okonkwo in Boston."


def _snapshot(S):
    s = S._store()
    q = lambda sql: [tuple(r.values()) for r in s.query(sql)]  # noqa: E731
    return {
        "entity": q("SELECT entity_id, entity_type, natural_key, properties FROM entity "
                    "ORDER BY entity_id"),
        "relationship": q("SELECT rel_key, from_entity_id, to_entity_id, properties FROM "
                          "relationship ORDER BY rel_key, from_entity_id, to_entity_id"),
        "proposal": q("SELECT proposal_id, status, resolved_by FROM proposal ORDER BY "
                      "proposal_id"),
        "evidence": q("SELECT evidence_id, subject, doc_id FROM assertion_evidence ORDER BY "
                      "evidence_id"),
        "identifiers": q("SELECT entity_type, entity_id FROM entity_identifier ORDER BY "
                         "entity_type, entity_id"),
    }


def _run(S):
    S.ingest_document("a.md", DOC_A, source="a.md")
    S.ingest_document("b.md", DOC_B, source="b.md")


def test_the_feed_says_what_the_engine_did_in_a_sentence(mem, monkeypatch):
    """Round 1 (tentative writes off): the second document is the second independent source for
    two findings of the first, so its entry says it added them as earlier findings confirmed by
    a second source.

    DELIBERATE-BREAK (applied, failed, restored): `server._resolution_meta` dropping the activity
    field — the acceptances belonged to no group and the b.md entry's count assert failed."""
    monkeypatch.setenv("CG_AUTONOMY_TENTATIVE", "off")
    S = mem
    _run(S)
    feed = TestClient(S.build_rest_app()).get("/v1/activity").json()
    b = next(e for e in feed["entries"] if e["group_id"].startswith("x:b.md:"))
    assert b["counts"]["auto_accepted"] == 2 and b["counts"]["corroborated_earlier"] == 2, b
    assert b["title"].startswith("Added 2 facts from b.md") and "second source" in b["title"]
    assert b["undo"]["available"] and len(b["undo"]["event_ids"]) == 4     # 2 facts + 2 decisions
    since = TestClient(S.build_rest_app()).get(
        f"/v1/activity?since={b['last_event_id']}").json()
    assert all(e["group_id"] != b["group_id"] for e in since["entries"])


def test_the_feed_reports_tentative_facts_and_their_upgrades(mem):
    """Round 2 (the default): the first document's gate-passing findings are written at once as
    TENTATIVE ("Added 2 tentative facts from a.md · 0 need you"); the second document, an
    independent source for both, upgrades them to `auto`."""
    S = mem
    _run(S)
    entries = TestClient(S.build_rest_app()).get("/v1/activity").json()["entries"]
    a = next(e for e in entries if e["group_id"].startswith("x:a.md:"))
    b = next(e for e in entries if e["group_id"].startswith("x:b.md:"))
    assert a["counts"]["tentative"] == 2 and a["counts"]["need_review"] == 0, a
    assert a["title"] == "Added 2 tentative facts from a.md · 0 need you", a["title"]
    assert b["counts"]["upgraded"] == 2 and "now confirmed by the policy" in b["title"], b
    assert S.describe_entity("Kestrel Growth Partners")["trust"] == "auto"


def _undo(S, prefix):
    client = TestClient(S.build_rest_app())
    gid = next(e["group_id"] for e in client.get("/v1/activity").json()["entries"]
               if e["group_id"].startswith(prefix) and e["undo"]["available"])
    r = client.post("/v1/activity/undo", json={"group_id": gid})
    assert r.status_code == 200, r.text
    return r.json()


@pytest.mark.parametrize("tentative", ["off", "on"])
def test_undo_restores_exactly_what_autonomy_off_produces(mem, tmp_path, monkeypatch,
                                                          tentative):
    """Replay equality, three ways: (1) after undoing the engine's groups, the memory equals the
    same two documents ingested with autonomy OFF; (2) a full rebuild of the undone memory
    changes nothing; (3) the undone findings are pending again and the sweep never re-accepts
    them. With tentative writes on, undoing b.md removes the UPGRADES (the facts are tentative
    again and never re-upgraded), and undoing a.md removes the tentative facts themselves.

    DELIBERATE-BREAK (applied, failed, restored): `_undo_targets` purging only the decisions and
    not their fact events — (tentative off) the undo removed 2 events instead of 4 and the first
    assert failed. DELIBERATE-BREAK (applied, failed, restored): not recording an undone
    upgrade's proposal as undone — (tentative on) the next sweep re-upgraded Kestrel."""
    monkeypatch.setenv("CG_AUTONOMY_TENTATIVE", tentative)
    S = mem
    _run(S)
    if tentative == "off":
        assert _undo(S, "x:b.md:")["undone"] == 4
    else:
        assert _undo(S, "x:b.md:")["undone"] == 2                # the two upgrade events
        assert S.describe_entity("Kestrel Growth Partners")["trust"] == "tentative"
        assert engine.sweep(S)["upgraded"] == 0
        assert S.describe_entity("Kestrel Growth Partners")["trust"] == "tentative"
        assert _undo(S, "x:a.md:")["undone"] == 4                # 2 facts + 2 decisions
    undone = _snapshot(S)
    S._projector().rebuild_from_log(floor=S._demote_floor())
    assert _snapshot(S) == undone                                           # (2)
    sw = engine.sweep(S)
    assert sw["auto_accepted"] == 0 and sw.get("tentative", 0) == 0          # (3)
    assert {p["status"] for p in find(S, "Kestrel Growth Partners")} == {"pending"}
    f = next(x for x in engine.evaluate(S) if x["proposal_id"] ==
             find(S, "Kestrel Growth Partners")[0]["proposal_id"])
    assert "undone" in f["verdict"]["reason"]

    # (1) the same documents, autonomy off, in a fresh memory
    from canongraph import profile as P
    monkeypatch.setenv("CG_AUTONOMY", "off")
    P.create_profile("off", topology_src="topologies/tech-diligence.yaml")
    P.set_active_profile("off")
    S._reset_backend()
    _run(S)
    assert _snapshot(S) == undone


def test_undo_refuses_what_it_cannot_undo(mem):
    S = mem
    client = TestClient(S.build_rest_app())
    assert client.post("/v1/activity/undo", json={"group_id": "x:nope:1"}).status_code == 400
    assert client.post("/v1/activity/undo", json={}).status_code == 400


def test_the_undo_appears_in_the_feed_and_a_person_s_review_is_its_own_entry(mem):
    S = mem
    _run(S)
    S.ingest_document("c.md", "Tom Albrecht runs sales.", source="c.md")
    passage = S.search("Tom Albrecht", top_k=1)["passages"][0]
    pid = S.propose(origin="document_extraction", change={
        "kind": "entity", "entity_type": "organization", "entity_key": "Cortland Freight",
        "properties": {"name": "Cortland Freight"}}, evidence=[
            {"chunk_id": passage["chunk_id"], "doc_id": passage["doc_id"]}])["proposal_id"]
    S.accept_proposal(pid, actor="joe")
    client = TestClient(S.build_rest_app())
    gid = next(e["group_id"] for e in client.get("/v1/activity").json()["entries"]
               if e["group_id"].startswith("x:a.md:"))
    client.post("/v1/activity/undo", json={"group_id": gid})
    entries = client.get("/v1/activity").json()["entries"]
    kinds = [e["kind"] for e in entries]
    assert kinds[0] == "undo" and "review" in kinds
    review = next(e for e in entries if e["kind"] == "review")
    assert review["title"].startswith("joe reviewed 1 findings")


def test_the_undo_entry_says_what_was_undone_in_words(mem):
    """2.1 gap 7: "Undid: Added 2 tentative facts from a.md · …" — the undone entry's own sentence,
    captured before its events were purged; never an internal group id.

    DELIBERATE-BREAK (applied, failed, restored): not storing `title` on the marker — the entry
    fell back to "Undid: the facts added from a.md" and the equality assert failed."""
    S = mem
    S.ingest_document("a.md", DOC_A, source="a.md")
    client = TestClient(S.build_rest_app())
    a = next(e for e in client.get("/v1/activity").json()["entries"]
             if e["group_id"].startswith("x:a.md:"))
    client.post("/v1/activity/undo", json={"group_id": a["group_id"]})
    top = client.get("/v1/activity").json()["entries"][0]
    assert top["kind"] == "undo"
    assert top["title"].startswith("Undid: " + a["title"]), top["title"]
    assert "x:a.md" not in top["title"]
