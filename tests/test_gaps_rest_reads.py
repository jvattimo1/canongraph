"""2.1 gap 3: GET /v1/gaps and GET /v1/contradictions over the MCP verbs."""
from starlette.testclient import TestClient

from canongraph.autonomy import engine
from tests.autonomy_fixtures import mem  # noqa: F401


def test_contradictions_route_matches_the_verb(mem):
    """DELIBERATE-BREAK (applied, failed, restored): the route passing no `property` filter —
    the filtered call returned the unfiltered count and the equality assert failed (checked with
    a property that matches nothing)."""
    S = mem
    engine.set_override(S, "entity", "person", "trust", "tester")
    S.ingest_document("a.md", "Daniel Ferreira is the Chief Financial Officer.", source="a.md")
    S.ingest_document("b.md", "Daniel Ferreira is the Chief Operating Officer.", source="b.md")
    pend = [p for p in S.list_proposals("pending", None, 10)["proposals"]]
    S.accept_proposal(pend[0]["proposal_id"], actor="joe")
    client = TestClient(S.build_rest_app())
    body = client.get("/v1/contradictions?entity_type=person").json()
    assert body == S.contradictions(entity_type="person")
    none = client.get("/v1/contradictions?property=headquarters").json()
    assert none["contradiction_count"] == 0
    assert client.get("/v1/contradictions?max_gap_days=x").status_code == 400


def test_gaps_route_matches_the_verb(mem):
    S = mem
    S.ingest([{"kind": "entity", "entity_type": "person", "entity_key": f"P{i}",
               "payload": {"properties": {"name": f"P{i}", "role": "Engineer"}}}
              for i in range(6)] + [{"kind": "entity", "entity_type": "person",
                                     "entity_key": "Q", "payload": {"properties": {"name": "Q"}}}])
    client = TestClient(S.build_rest_app())
    got = client.get("/v1/gaps?entity_type=person").json()
    want = S.gaps(entity_type="person")
    got.pop("generated_at", None), want.pop("generated_at", None)
    assert got == want
    assert client.get("/v1/gaps?threshold=abc").status_code == 400
