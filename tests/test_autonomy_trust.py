"""Deliverable 1 — trust states. Every accepted fact records HOW it was accepted (`confirmed` by a
person, `agent` by an agent's explicit write, `auto` by the policy); the states are folded from
the log (replay-deterministic) and exposed in describe_entity, viewdata, search mentions (and so
answers, which carry search's passages). An `auto` fact can never make a new finding read as
"known" on its own word, and a finding that contradicts it RE-OPENS it."""
import pytest
from starlette.testclient import TestClient

from canongraph.autonomy import engine, trust
from tests.autonomy_fixtures import find, mem, proposals  # noqa: F401

DOC_A = "Maya Okonkwo is the Chief Executive Officer of Harbor Analytics."
DOC_B = "Harbor Analytics is led by Maya Okonkwo, the Chief Executive Officer, since 2017."


def _ent(etype, name, **props):
    return {"kind": "entity", "entity_type": etype, "entity_key": name,
            "payload": {"properties": {"name": name, **props}}}


def test_each_acceptance_path_records_its_trust_state(mem):
    """confirmed (a review accept, a verified write), agent (a direct ingest, a D9 agent-confidence
    acceptance), auto (the policy).

    DELIBERATE-BREAK (applied, failed, restored): `trust.resolution_trust` returning CONFIRMED for
    every accepted proposal — the auto-accepted Maya read `confirmed` and the first assert failed."""
    S = mem
    engine.set_override(S, "entity", "person", "trust", "tester")
    S.ingest_document("a.md", DOC_A, source="a.md")
    maya = S.describe_entity("Maya Okonkwo")
    assert maya["trust"] == "auto" and maya["property_trust"]["role"]["trust"] == "auto"

    S.ingest([_ent("organization", "Cortland Freight")])                     # an agent writes
    assert S.describe_entity("Cortland Freight")["trust"] == "agent"
    S.ingest([{**_ent("organization", "Tidewater Logistics"), "verified": True}])
    assert S.describe_entity("Tidewater Logistics")["trust"] == "confirmed"

    passage = S.search("Harbor Analytics", top_k=1)["passages"][0]
    ev = [{"chunk_id": passage["chunk_id"], "doc_id": passage["doc_id"]}]
    pid = S.propose(origin="document_extraction", change={
        "kind": "entity", "entity_type": "organization", "entity_key": "Northbeam Ventures",
        "properties": {"name": "Northbeam Ventures"}}, evidence=ev)["proposal_id"]
    S.accept_proposal(pid, actor="joe")                                        # a person
    assert S.describe_entity("Northbeam Ventures")["trust"] == "confirmed"
    # round 2: the spotter's single-source organization finding was written as TENTATIVE
    assert S.describe_entity("Harbor Analytics")["trust"] == "tentative"

    d9 = S.propose(origin="document_extraction", change={
        "kind": "entity", "entity_type": "organization", "entity_key": "Meridian Freight",
        "properties": {"name": "Meridian Freight"}}, evidence=ev, confidence=0.97)
    assert d9["auto_accepted"]                                  # D9: the agent's own confidence
    assert S.describe_entity("Meridian Freight")["trust"] == "agent"


def test_trust_is_replay_deterministic(mem):
    """Rebuild the memory from its log: every state comes back the same."""
    S = mem
    engine.set_override(S, "entity", "person", "trust", "tester")
    S.ingest_document("a.md", DOC_A, source="a.md")
    S.ingest([_ent("organization", "Cortland Freight")])
    before = {n: S.describe_entity(n) for n in ("Maya Okonkwo", "Cortland Freight")}
    S._projector().rebuild_from_log(floor=S._demote_floor())
    S._reset_backend()
    after = {n: S.describe_entity(n) for n in before}
    for n in before:
        assert (after[n]["trust"], after[n].get("property_trust")) == \
            (before[n]["trust"], before[n].get("property_trust"))


def test_viewdata_nodes_and_search_mentions_carry_trust(mem):
    S = mem
    engine.set_override(S, "entity", "person", "trust", "tester")
    S.ingest_document("a.md", DOC_A, source="a.md")
    S.ingest([_ent("organization", "Harbor Analytics")])
    body = TestClient(S.build_rest_app()).get("/v1/viewdata").json()
    trusts = {n.get("label") or n.get("name"): n.get("trust") for n in body["graph"]["nodes"]}
    assert "auto" in trusts.values() and "agent" in trusts.values(), trusts
    got = S.search("Maya Okonkwo chief executive", top_k=3)["passages"]
    mentions = [m for p in got for m in p.get("mentions") or []]
    assert {m.get("trust") for m in mentions} >= {"auto"}, mentions


def test_an_auto_fact_with_one_source_does_not_make_a_finding_known(mem):
    """reconcile's NOOP ("already known") must not be earned by matching an `auto` fact that has
    no second source: from an independent document the finding CORROBORATES; from a copy of the
    same source it REPEATS. (An IDENTICAL finding from another document collides with the first
    proposal's content-addressed id; that document is kept as a `finding_sighted` source instead.)

    DELIBERATE-BREAK (applied, failed, restored): `review.adjust` returning the verdict unchanged
    for NOOP rows — both rows read "noop" and the verb assert failed."""
    S = mem
    engine.set_override(S, "entity", "person", "trust", "tester")
    S.ingest_document("a.md", DOC_A, source="a.md")
    engine.set_override(S, "entity", "person", "review", "tester")   # stop accepting
    S.ingest_document("b.md", "The founder, Maya Okonkwo, spoke first at the Lisbon offsite "
                      "about customer retention.", source="b.md")
    S.ingest_document("copy.md", DOC_A, source="copy.md")      # the same file, renamed
    p = S.search("Maya Okonkwo", top_k=5)["passages"]
    cp = next(x for x in p if x["doc_id"] == "copy.md")
    i = cp["text"].index("Maya Okonkwo")
    S.propose(origin="document_extraction", change={
        "kind": "entity", "entity_type": "person", "entity_key": "Maya Okonkwo",
        "properties": {"name": "Maya Okonkwo", "role": "CEO"}}, evidence=[{
            "chunk_id": cp["chunk_id"], "doc_id": "copy.md", "char_start": cp["char_start"] + i,
            "char_end": cp["char_start"] + i + len("Maya Okonkwo")}])
    body = TestClient(S.build_rest_app()).get("/v1/proposals?facets=1").json()
    verbs = {}
    for r in body["proposals"]:
        if r["change"].get("entity_key") == "Maya Okonkwo" and r["status"] == "pending":
            verbs[r["evidence"][0]["doc_id"]] = r["reconcile"]["verb"]
    assert verbs.get("b.md") == "corroborate", verbs
    assert verbs.get("copy.md") == "repeats", verbs
    assert body["reconcile"].get("corroborate", 0) >= 1


def test_a_finding_contradicting_an_auto_value_reopens_it_and_never_overwrites(mem):
    """The auto CEO value is disputed by a pending finding: the row says `reopens`, the value
    shows `contested` + `reopened` in describe_entity, and the graph still holds the old value
    (the newcomer is neither suppressed nor silently applied)."""
    S = mem
    engine.set_override(S, "entity", "person", "trust", "tester")
    S.ingest_document("a.md", DOC_A, source="a.md")
    S.ingest_document("c.md", "Maya Okonkwo is the Chief Operating Officer.", source="c.md")
    maya = S.describe_entity("Maya Okonkwo")
    assert maya["properties"]["role"] == "Chief Executive Officer"
    rt = maya["property_trust"]["role"]
    assert rt["trust"] == "auto" and rt["contested"] and rt["reopened"]
    body = TestClient(S.build_rest_app()).get("/v1/proposals?facets=1").json()
    row = next(p for p in body["proposals"] if p["reconcile"]["verb"] == "conflict")
    assert row["reconcile"]["reopens"]


def test_resolution_payloads_stay_byte_identical_for_a_person(mem):
    """A person's decision carries no trust field (it is `confirmed` by definition), so every
    human accept's payload is exactly what it was before 2.1."""
    from canongraph import proposals as P
    out = P.build_resolution("prop:x", "accepted", resolved_by="joe", resolved_at="t")
    assert set(out) == {"proposal_id", "status", "resolved_by", "resolved_at", "reason"}
    import pytest
    with pytest.raises(ValueError):
        P.build_resolution("prop:x", "accepted", resolved_by="joe", trust="auto")


def test_tentative_facts_are_usable_visible_and_down_weighted(mem):
    """Round 2: a single-source finding that passes the gates is IN the graph at once as
    `tentative` — describe_entity shows it with its trust and evidence, search mentions carry
    the state — and the graph arm counts a tentative entity at half weight.

    DELIBERATE-BREAK (applied, failed, restored): `graph_arm.reach` ignoring `trust_of` — the
    tentative seed weighed 0.5 instead of 0.25 and the weight assert failed."""
    from canongraph import graph_arm
    S = mem
    S.ingest_document("a.md", DOC_A, source="a.md")
    maya = S.describe_entity("Maya Okonkwo")
    assert maya["found"] and maya["trust"] == "tentative"
    assert maya["property_trust"]["role"]["trust"] == "tentative" and maya["evidence"]
    assert not [p for p in S.list_proposals("pending", None, 100)["proposals"]
                if p["change"].get("entity_key") == "Maya Okonkwo"]      # not in the queue
    mentions = [m for p in S.search("Maya Okonkwo", top_k=3)["passages"]
                for m in p.get("mentions") or []]
    assert "tentative" in {m.get("trust") for m in mentions}
    eid = maya["entity_id"]
    ti = trust.index(S._store())
    full = graph_arm.reach(S._store(), {eid: 1.0}, {}, set(), 0)
    half = graph_arm.reach(S._store(), {eid: 1.0}, {}, set(), 0, ti.entity)
    assert half[eid][1] == pytest.approx(full[eid][1] / 2)


def test_a_contradiction_reopens_a_tentative_value_and_is_all_the_queue_holds(mem):
    """The tentative CEO is disputed by a second document: the disputing finding is the ONE row
    in the queue (the agreeing ones were written as tentative facts), it re-opens the tentative
    value, and nothing is overwritten."""
    S = mem
    S.ingest_document("a.md", DOC_A, source="a.md")
    S.ingest_document("c.md", "Maya Okonkwo is the Chief Operating Officer.", source="c.md")
    pending = S.list_proposals("pending", None, 100)["proposals"]
    assert [p["change"]["properties"].get("role") for p in pending] == ["Chief Operating Officer"]
    maya = S.describe_entity("Maya Okonkwo")
    rt = maya["property_trust"]["role"]
    assert maya["properties"]["role"] == "Chief Executive Officer"
    assert rt["trust"] == "tentative" and rt["contested"] and rt["reopened"]
    body = TestClient(S.build_rest_app()).get("/v1/proposals?facets=1").json()
    assert body["proposals"][0]["reconcile"]["reopens"]
