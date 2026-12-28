"""CG 2.3 — the dossier's fact actions over REST (canongraph/facts_rest.py), by entity id.

Retract / Merge / Alias / Distrust / Confirm were disabled buttons in the app ("Arrives with the
Phase 4 schema & fact editor"). These drive the real router against a throwaway memory."""
import pytest
from starlette.testclient import TestClient

import canongraph.server as S


@pytest.fixture()
def client(tmp_path, monkeypatch):
    monkeypatch.setenv("CANONGRAPH_HOME", str(tmp_path / "cg"))
    for v in ("CG_TOPOLOGY", "CG_DATA_DIR", "CG_BACKEND", "CANONGRAPH_PROFILE", "CG_READ_ONLY",
              "CG_AUTH_TOKEN", "CG_TOKENS", "CG_SPOTTER", "CANONGRAPH_LOCK_MEMORIES"):
        monkeypatch.delenv(v, raising=False)
    from canongraph import profile as P
    P.create_profile("facts", topology_src="topologies/tech-diligence.yaml")
    P.set_active_profile("facts")
    S._reset_backend()
    S.ingest([_ent("organization", "Acme"), _ent("organization", "Acme Corp"),
              _ent("person", "Maya Okonkwo"), _ent("organization", "Harbor Analytics"),
              _rel("works_at", "person", "Maya Okonkwo", "organization", "Acme Corp"),
              _rel("works_at", "person", "Maya Okonkwo", "organization", "Harbor Analytics")])
    yield TestClient(S.build_rest_app())
    S._reset_backend()


def _ent(etype, name, **props):
    return {"kind": "entity", "entity_type": etype, "entity_key": name,
            "payload": {"properties": {"name": name, **props}}}


def _rel(rk, ft, fk, tt, tk):
    return {"kind": "relationship", "payload": {"rel_key": rk, "from_type": ft, "from_key": fk,
                                                "to_type": tt, "to_key": tk}}


def _id(etype, name):
    return S._store().find_endpoint_id(etype, name)


def test_impact_reports_what_a_retract_would_touch(client):
    body = client.get(f"/v1/facts/impact?entity_id={_id('person', 'Maya Okonkwo')}").json()
    assert body["name"] == "Maya Okonkwo" and body["entity_type"] == "person"
    assert body["relationships"] == 2 and body["retract_refused"] is None
    assert body["demoted"] is False and body["verified"] is False
    assert client.get("/v1/facts/impact?entity_id=person:nope").status_code == 404


def test_retract_entity_removes_it_and_cascades_its_edges(client):
    maya = _id("person", "Maya Okonkwo")
    r = client.post("/v1/facts/retract", json={"entity_id": maya})
    assert r.status_code == 200, r.text
    assert r.json()["relationships"] == 2
    assert _id("person", "Maya Okonkwo") is None
    assert S._store().count_relationships() == 0
    assert S._store().count_entities() == 3


def test_retract_one_relationship_keeps_both_endpoints(client):
    maya, acme = _id("person", "Maya Okonkwo"), _id("organization", "Acme Corp")
    r = client.post("/v1/facts/retract", json={"rel_key": "works_at", "from_id": maya,
                                              "to_id": acme})
    assert r.status_code == 200, r.text
    assert S._store().count_relationships() == 1 and S._store().count_entities() == 4
    again = client.post("/v1/facts/retract", json={"rel_key": "works_at", "from_id": maya,
                                                  "to_id": acme})
    assert again.status_code == 404


def test_merge_folds_the_loser_into_the_winner_and_rewires_edges(client):
    """DELIBERATE-BREAK (applied, failed, restored): swapping winner/loser in `merge_entities`'
    call to `S.merge` left `Acme Corp` as the survivor and the first assertion failed."""
    acme, corp = _id("organization", "Acme"), _id("organization", "Acme Corp")
    r = client.post("/v1/facts/merge", json={"winner_id": acme, "loser_id": corp})
    assert r.status_code == 200, r.text
    assert r.json()["winner_id"] == acme
    assert _id("organization", "Acme Corp") == acme        # the loser's key lands on the winner
    maya = _id("person", "Maya Okonkwo")
    ends = {(x["from_entity_id"], x["to_entity_id"]) for x in S._store().current_relationships()}
    assert (maya, acme) in ends
    # the survivor now has a folded-in identity: a retract is refused, with a reason, and nothing
    # is deleted
    imp = client.get(f"/v1/facts/impact?entity_id={acme}").json()
    assert imp["retract_refused"]
    refused = client.post("/v1/facts/retract", json={"entity_id": acme})
    assert refused.status_code == 409 and refused.json()["reason"] == "retract_refused"
    assert _id("organization", "Acme") == acme
    # a stale id the app still holds for the loser follows the redirect
    assert client.get(f"/v1/facts/impact?entity_id={corp}").json()["entity_id"] == acme


def test_merge_refuses_across_types_and_self(client):
    acme, maya = _id("organization", "Acme"), _id("person", "Maya Okonkwo")
    assert client.post("/v1/facts/merge", json={"winner_id": acme, "loser_id": maya}).status_code == 400
    assert client.post("/v1/facts/merge", json={"winner_id": acme, "loser_id": acme}).status_code == 400


def test_alias_points_a_new_name_at_the_entity_and_refuses_an_existing_one(client):
    harbor = _id("organization", "Harbor Analytics")
    r = client.post("/v1/facts/alias", json={"entity_id": harbor, "alias": "Harbor"})
    assert r.status_code == 200, r.text
    assert _id("organization", "Harbor") == harbor
    # ...and the dossier lookup by the alternate name lands on the entity (found by the e2e:
    # describe_entity matched only name / natural key / id, so an alias 404'd)
    assert client.get("/v1/entity/Harbor").json()["entity_id"] == harbor
    clash = client.post("/v1/facts/alias", json={"entity_id": harbor, "alias": "Acme"})
    assert clash.status_code == 409 and "merge" in clash.json()["error"]


def test_distrust_demotes_reversibly_and_confirm_vouches(client):
    """The `trust == "confirmed"` assertion FAILED before autonomy/trust.py read the marker's
    `natural_key` (it re-derived `key`, found nothing, and a person's confirmation showed `agent`)."""
    maya = _id("person", "Maya Okonkwo")
    r = client.post("/v1/facts/distrust", json={"entity_id": maya})
    assert r.status_code == 200 and r.json()["changed"]
    assert client.get(f"/v1/facts/impact?entity_id={maya}").json()["demoted"] is True
    assert S.describe_entity(maya)["demoted"] is True
    # idempotent: a second distrust appends nothing
    assert client.post("/v1/facts/distrust", json={"entity_id": maya}).json()["changed"] is False
    r = client.post("/v1/facts/distrust", json={"entity_id": maya, "undo": True})
    assert r.json()["changed"] and S.describe_entity(maya)["demoted"] is False

    c = client.post("/v1/facts/confirm", json={"entity_id": maya})
    assert c.status_code == 200 and c.json()["confirmed"] is True
    assert client.get(f"/v1/facts/impact?entity_id={maya}").json()["verified"] is True
    assert S.describe_entity(maya)["trust"] == "confirmed"
    client.post("/v1/facts/confirm", json={"entity_id": maya, "undo": True})
    assert client.get(f"/v1/facts/impact?entity_id={maya}").json()["verified"] is False


def test_fact_writes_are_gated(client, monkeypatch):
    maya = _id("person", "Maya Okonkwo")
    monkeypatch.setenv("CG_READ_ONLY", "1")
    for path, body in (("/v1/facts/retract", {"entity_id": maya}),
                       ("/v1/facts/distrust", {"entity_id": maya})):
        assert client.post(path, json=body).status_code == 403
    assert _id("person", "Maya Okonkwo") == maya


def test_find_duplicates_files_merge_proposals_for_review(client):
    """Merge SUGGESTIONS, not merges: nothing is folded until a person accepts one."""
    S.ingest([_ent("organization", "Northwind Mobility"), _ent("organization", "Northwind Mobility Inc")])
    before = S._store().count_entities()
    r = client.post("/v1/proposals/duplicates", json={})
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["proposed_count"] == 1, body
    pending = S._store().query("SELECT * FROM proposal WHERE status='pending'")
    assert any("duplicate" in p["proposal_id"] for p in pending)
    assert S._store().count_entities() == before
    again = client.post("/v1/proposals/duplicates", json={}).json()
    assert again["proposed_count"] == 0 and again["deduped"] == 1   # never piles up
