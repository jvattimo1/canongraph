"""Plan 4 Task 5 — the duplicate producer: probable duplicates become reviewable merge proposals.

A THIN ADAPTER over the existing `merge_candidates`, which already finds and scores probable
duplicates. The detection was built long ago; what it lacked was a review surface — it was a
read-only report you had to act on by hand.

The third test is the one that decides whether anyone keeps using the queue.
"""
import pytest


@pytest.fixture()
def S(tmp_path, monkeypatch):
    """An isolated embedded profile driving the real server write path."""
    monkeypatch.setenv("CANONGRAPH_HOME", str(tmp_path / "cg"))
    for v in ("CG_TOPOLOGY", "CG_DATA_DIR", "CG_BACKEND", "CANONGRAPH_PROFILE",
              "CG_READ_ONLY", "CG_STRICT_PROPERTIES"):
        monkeypatch.delenv(v, raising=False)
    import canongraph.server as srv
    from canongraph import profile as P
    P.create_profile("dupes", topology_src="topologies/buyout-pe.yaml")
    P.set_active_profile("dupes")
    srv._reset_backend()
    yield srv
    srv._reset_backend()


def _two_companies(S, a, b):
    S.ingest([{"kind": "entity", "entity_type": "company", "payload": {"properties": {"name": a}}},
              {"kind": "entity", "entity_type": "company", "payload": {"properties": {"name": b}}}])


def test_probable_duplicates_become_reviewable_merge_proposals(S):
    _two_companies(S, "Acme Corporation", "Acme Corporatn")
    res = S.propose_duplicates(entity_type="company")
    props = list(S._store().proposals(origin="duplicate"))
    assert props, f"no duplicate proposals created (candidates: {res})"
    assert props[0]["change"]["kind"] == "merge"
    assert props[0]["rationale"], "a merge proposal must say WHY it thinks they are the same"


def test_only_merge_recommended_candidates_are_proposed(S):
    """THE GATE. `merge_candidates` scores every pair and emits an `action`; one of its branches is
    literally "not confident enough to propose a merge — describe both entities and decide". This
    producer used to ignore `action` entirely and file a merge proposal for EVERY candidate, so the
    review queue offered a one-click Accept for merges the detector had explicitly declined to
    recommend — and accepting a merge is destructive and NOT undoable by `retract`.

    "Acme Corporation" / "Acme Corp" is exactly that case: similar enough to be a candidate
    (name_similarity ~0.72, above the 0.6 candidate bar) but below the 0.85 confidence bar, so its
    action is `review`. It must be counted, not queued."""
    _two_companies(S, "Acme Corporation", "Acme Corp")
    cands = S.merge_candidates(entity_type="company").get("candidates") or []
    assert cands, "precondition: the pair must be detected as a candidate at all"
    assert [c["action"] for c in cands] == ["review"], \
        f"precondition: the pair must score BELOW the merge bar, got {[c['action'] for c in cands]}"

    res = S.propose_duplicates(entity_type="company")
    assert res["candidates"] == 1
    assert res["proposed_count"] == 0
    assert res["not_recommended"] == 1
    assert res["not_recommended_by_action"] == {"review": 1}
    assert not list(S._store().proposals(origin="duplicate")), \
        "a candidate the detector refused to recommend must never become a one-click merge"


def test_a_confident_pair_still_gets_its_proposal(S):
    """The other half of the gate: it must not have become a producer that proposes nothing. A pair
    whose action IS `merge` still lands in the queue, and is not counted as skipped."""
    _two_companies(S, "Beta Industries", "Beta Industrie")
    cands = S.merge_candidates(entity_type="company").get("candidates") or []
    assert [c["action"] for c in cands] == ["merge"], "precondition: this pair is confident"

    res = S.propose_duplicates(entity_type="company")
    assert res["proposed_count"] == 1
    assert res["not_recommended"] == 0
    props = list(S._store().proposals(origin="duplicate"))
    assert len(props) == 1 and props[0]["change"]["kind"] == "merge"


def test_running_it_twice_does_not_duplicate_the_proposals(S):
    _two_companies(S, "Beta Industries", "Beta Industrie")
    S.propose_duplicates(entity_type="company")
    first = len(S._store().proposals(origin="duplicate"))
    assert first, "nothing was proposed, so the dedup claim below would be vacuous"
    S.propose_duplicates(entity_type="company")
    assert len(S._store().proposals(origin="duplicate")) == first


def test_a_rejected_duplicate_is_not_re_proposed(S):
    """Otherwise the queue re-offers what a human already said no to, every single run — the
    fastest way to make a review surface get ignored."""
    _two_companies(S, "Gamma Group", "Gamma Grp")
    S.propose_duplicates(entity_type="company")
    pid = S._store().proposals(origin="duplicate")[0]["proposal_id"]
    S.reject_proposal(pid, reason="different companies, similar names")
    S.propose_duplicates(entity_type="company")
    assert S._store().proposal(pid)["status"] == "rejected"
    assert len([p for p in S._store().proposals(origin="duplicate")
                if p["status"] == "pending"]) == 0


def test_the_merge_direction_is_deterministic(S):
    """The proposal id is content-addressed over the change, so an unstable winner/loser choice
    would mint a SECOND proposal for the same pair on the next run — and the dedup test above
    would only be passing by luck of dict ordering. Pinning the direction is what makes
    content-addressing actually collapse repeats."""
    _two_companies(S, "Delta Partners", "Delta Ptnrs")
    S.propose_duplicates(entity_type="company")
    first = S._store().proposals(origin="duplicate")[0]["change"]
    for _ in range(3):
        S.propose_duplicates(entity_type="company")
    props = S._store().proposals(origin="duplicate")
    assert len(props) == 1
    assert props[0]["change"] == first
    # The fuller name survives the merge: "Delta Partners" is the record a person recognises.
    assert first["winner_key"] == "Delta Partners"
    assert first["loser_key"] == "Delta Ptnrs"


def test_accepting_a_duplicate_proposal_actually_merges_them(S):
    """The queue has to close the loop. A proposal that cannot be acted on is a report with extra
    steps — and `merge` forces a full replay, a different projection path from the entity writes
    every other test here accepts, so it needs its own proof."""
    _two_companies(S, "Epsilon Holdings", "Epsilon Hldgs")
    S.propose_duplicates(entity_type="company")
    pid = S._store().proposals(origin="duplicate")[0]["proposal_id"]
    S.accept_proposal(pid, actor="joe")
    assert S._store().proposal(pid)["status"] == "accepted"
    # The loser is gone and its key now resolves to the winner.
    winner = S.resolve("Epsilon Holdings", "company") or {}
    loser = S.resolve("Epsilon Hldgs", "company") or {}
    assert winner.get("entity_id")
    assert loser.get("entity_id") in (None, winner.get("entity_id"))


def test_nothing_is_proposed_when_there_are_no_duplicates(S):
    """A producer that manufactures work when there is none is worse than one that stays quiet."""
    _two_companies(S, "Northwind Traders", "Zenith Robotics")
    S.propose_duplicates(entity_type="company")
    assert not [p for p in S._store().proposals(origin="duplicate")]
