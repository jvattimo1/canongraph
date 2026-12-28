"""2.1 gap 4: every pending proposal carries `needs_you: {category, reason}` from the policy."""
from starlette.testclient import TestClient

from canongraph.autonomy import engine
from tests.autonomy_fixtures import mem  # noqa: F401


def _rows(S):
    body = TestClient(S.build_rest_app()).get("/v1/proposals?status=pending&limit=100").json()
    return body["proposals"]


def test_each_pending_row_says_why_it_needs_a_person(mem, monkeypatch):
    """A dispute of a TENTATIVE value is `reopened`; a merge is `merge_or_alias`; every row carries
    the policy's sentence.

    DELIBERATE-BREAK (applied, failed, restored): `Needs.of` checking `f["conflict"]` without
    `reopens` first — the disputed tentative value read "conflict", not "reopened"."""
    S = mem
    S.ingest_document("a.md", "Maya Okonkwo is the Chief Executive Officer.", source="a.md")
    S.ingest_document("b.md", "Maya Okonkwo is the Chief Operating Officer.", source="b.md")
    S.propose(origin="duplicate", change={"kind": "merge", "entity_type": "person",
                                          "loser_key": "M. Okonkwo", "winner_key": "Maya Okonkwo"})
    got = {r["change"].get("kind") + ":" + str(r["change"].get("entity_key")):
           r["needs_you"] for r in _rows(S)}
    maya = got["entity:Maya Okonkwo"]
    assert maya["category"] == "reopened" and "automatically" in maya["reason"], got
    assert got["merge:None"]["category"] == "merge_or_alias"
    assert all(v["reason"] for v in got.values())


def test_without_the_tentative_tier_a_clean_single_source_finding_says_so(mem, monkeypatch):
    S = mem
    monkeypatch.setenv("CG_AUTONOMY_TENTATIVE", "off")   # tentative is the default; turn it off
    S.ingest_document("a.md", "Tom Albrecht runs sales.", source="a.md")
    (row,) = [r for r in _rows(S) if r["change"].get("entity_key") == "Tom Albrecht"]
    assert row["needs_you"]["category"] == "single_source"
    assert "tentative writes are off" in row["needs_you"]["reason"]
    assert "CG_AUTONOMY_TENTATIVE=off" in row["needs_you"]["reason"]


def test_a_dispute_of_an_agents_value_is_a_conflict_and_an_agent_row_says_so(mem):
    S = mem
    engine.set_override(S, "entity", "person", "trust", "tester")
    S.ingest([{"kind": "entity", "entity_type": "person", "entity_key": "Daniel Ferreira",
               "payload": {"properties": {"name": "Daniel Ferreira",
                                          "role": "Chief Financial Officer"}}}])
    S.ingest_document("b.md", "Daniel Ferreira is the Chief Operating Officer.", source="b.md")
    passage = S.search("Daniel Ferreira", top_k=1)["passages"][0]
    S.propose(origin="document_extraction", change={
        "kind": "entity", "entity_type": "organization", "entity_key": "the vendor",
        "properties": {"name": "the vendor"}},
        evidence=[{"chunk_id": passage["chunk_id"], "doc_id": passage["doc_id"]}])
    got = {str(r["change"].get("entity_key")): r["needs_you"]["category"] for r in _rows(S)}
    assert got["Daniel Ferreira"] == "conflict"          # an agent's value: not re-opened
    assert got["the vendor"] == "agent_proposal"
