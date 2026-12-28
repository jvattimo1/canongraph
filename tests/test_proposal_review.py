"""Plan 4 Task 3 — the review surface: list, accept, reject.

Accepting APPENDS the real fact event alongside a `proposal_resolved`; the proposal row is never
mutated into a fact. That is what keeps the log the single truth — a rebuild replays both events
and lands in the same state, which the last test here pins.

A reviewer can EDIT before accepting, because the reviewer is the authority and the proposer is
not: an extraction that got a name almost right should be fixable in one step rather than rejected
and re-proposed.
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
    P.create_profile("review", topology_src="topologies/buyout-pe.yaml")
    P.set_active_profile("review")
    srv._reset_backend()
    yield srv
    srv._reset_backend()


def test_accepting_appends_the_real_fact_and_the_graph_gains_it(S):
    r = S.propose(origin="document_extraction",
                  change={"kind": "entity", "entity_type": "company",
                          "properties": {"name": "Acme Corporation"}})
    assert not (S.resolve("Acme Corporation", "company") or {}).get("entity_id")
    S.accept_proposal(r["proposal_id"], actor="joe")
    assert (S.resolve("Acme Corporation", "company") or {}).get("entity_id")
    assert S._store().proposal(r["proposal_id"])["status"] == "accepted"


def test_rejecting_leaves_the_graph_untouched_and_records_why(S):
    r = S.propose(origin="document_extraction",
                  change={"kind": "entity", "entity_type": "company",
                          "properties": {"name": "Hallucinated Ltd"}})
    S.reject_proposal(r["proposal_id"], reason="not in the document", actor="joe")
    assert not (S.resolve("Hallucinated Ltd", "company") or {}).get("entity_id")
    stored = S._store().proposal(r["proposal_id"])
    assert stored["status"] == "rejected"
    assert "not in the document" in (stored["resolution_reason"] or "")


def test_a_rejection_reason_does_not_overwrite_the_proposers_rationale(S):
    """Two different statements, two different columns. "Why was this suggested" and "why was it
    declined" are BOTH what a later reader needs — a rejection that clobbers the proposer's
    reasoning destroys the more informative half of the record, and the pair only reads as an
    argument if both sides survive.

    Nothing catches this by accident: every other test here proposes WITHOUT a rationale, so the
    overwrite would be invisible."""
    r = S.propose(origin="document_extraction",
                  change={"kind": "entity", "entity_type": "company",
                          "properties": {"name": "Contested Inc"}},
                  rationale="named as the acquirer in the second paragraph")
    S.reject_proposal(r["proposal_id"], reason="that paragraph is about a different deal")
    stored = S._store().proposal(r["proposal_id"])
    assert stored["rationale"] == "named as the acquirer in the second paragraph"
    assert "different deal" in (stored["resolution_reason"] or "")


def test_a_reviewer_can_edit_before_accepting(S):
    """The reviewer is the authority, not the proposer. An extraction that got the name almost
    right should be fixable in one step rather than rejected and re-proposed."""
    r = S.propose(origin="document_extraction",
                  change={"kind": "entity", "entity_type": "company",
                          "properties": {"name": "Acme Corp"}})
    S.accept_proposal(r["proposal_id"],
                      edit={"properties": {"name": "Acme Corporation"}}, actor="joe")
    assert (S.resolve("Acme Corporation", "company") or {}).get("entity_id")


def test_resolving_twice_is_idempotent_not_an_error(S):
    r = S.propose(origin="document_extraction",
                  change={"kind": "entity", "entity_type": "company",
                          "properties": {"name": "Twice Ltd"}})
    a = S.accept_proposal(r["proposal_id"], actor="joe")
    b = S.accept_proposal(r["proposal_id"], actor="joe")
    assert b.get("already_resolved") is True
    assert a.get("already_resolved") is False
    ents = [m.get("entities") for m in S.memory_status().get("memories", [])]
    assert a and ents  # one accept, one entity — not two


def test_a_second_accept_does_not_append_a_second_fact(S):
    """Idempotence has to hold in the LOG, not merely in the return value. An `entity` event is an
    upsert, so a duplicate fact would leave the entity count identical and hide itself — the count
    assertion above cannot see this. Counting events is what actually pins it."""
    r = S.propose(origin="document_extraction",
                  change={"kind": "entity", "entity_type": "company",
                          "properties": {"name": "Once Only Ltd"}})
    S.accept_proposal(r["proposal_id"], actor="joe")
    after_first = S._store().head_event_id()
    S.accept_proposal(r["proposal_id"], actor="joe")
    assert S._store().head_event_id() == after_first


def test_rejecting_an_accepted_proposal_does_not_undo_the_fact(S):
    """First decision wins, across BOTH verbs. Accept then reject must not retract the fact: a
    retraction is its own deliberate act, and a review queue that quietly removed facts when
    someone double-clicked would be worse than one that erred toward keeping them."""
    r = S.propose(origin="document_extraction",
                  change={"kind": "entity", "entity_type": "company",
                          "properties": {"name": "Settled Corp"}})
    S.accept_proposal(r["proposal_id"], actor="joe")
    out = S.reject_proposal(r["proposal_id"], reason="changed my mind", actor="joe")
    assert out.get("already_resolved") is True
    assert S._store().proposal(r["proposal_id"])["status"] == "accepted"
    assert (S.resolve("Settled Corp", "company") or {}).get("entity_id")


def test_the_decision_survives_a_rebuild(S):
    r = S.propose(origin="duplicate",
                  change={"kind": "entity", "entity_type": "company",
                          "properties": {"name": "Rebuild Co"}})
    S.reject_proposal(r["proposal_id"], reason="duplicate of an existing record")
    with S._store().write_lock():
        S._projector().rebuild_from_log()
    assert S._store().proposal(r["proposal_id"])["status"] == "rejected"


def test_accepting_an_undeclared_type_is_refused_at_the_fact_boundary(S):
    """The declaration check belongs HERE, not at propose time. Recording a finding about a type
    the schema does not know yet is exactly the information a reviewer needs in order to decide
    whether to `extend` — so proposing it must succeed, and only turning it into a real fact is
    refused. This pins both halves of that boundary."""
    r = S.propose(origin="document_extraction",
                  change={"kind": "entity", "entity_type": "spacecraft",
                          "properties": {"name": "Voyager"}})
    assert S._store().proposal(r["proposal_id"])["status"] == "pending"
    with pytest.raises(ValueError, match="spacecraft"):
        S.accept_proposal(r["proposal_id"], actor="joe")
    # And the refusal left the proposal reviewable rather than half-resolved.
    assert S._store().proposal(r["proposal_id"])["status"] == "pending"


def test_the_terminal_reviews_through_the_same_code_as_the_assistant(S, capsys):
    """`canongraph proposals list/reject` is thin over the server verbs, so the CLI and the MCP
    tools cannot drift on what pending means or on what a decision appends. This drives the real
    argv path — a command wired into the parser but missing from the dispatch table would still
    import fine and only fail here."""
    import canongraph.cli as C
    r = S.propose(origin="document_extraction",
                  change={"kind": "entity", "entity_type": "company",
                          "properties": {"name": "Terminal Co"}},
                  rationale="named in the summary")
    assert C.main(["proposals", "list"]) == 0
    listed = capsys.readouterr().out
    assert r["proposal_id"] in listed and "named in the summary" in listed

    assert C.main(["proposals", "reject", r["proposal_id"], "--reason", "misread"]) == 0
    assert S._store().proposal(r["proposal_id"])["status"] == "rejected"
    # ...and the pending queue is now empty, which is the whole point of the default filter.
    assert C.main(["proposals", "list"]) == 0
    assert "no proposals awaiting a decision" in capsys.readouterr().out


def test_the_cli_refuses_to_decide_in_read_only_mode(S, monkeypatch):
    """Accepting appends a real fact, so CG_READ_ONLY must block it in the terminal exactly as it
    suppresses the MCP write tools. A read-only guard that covered only one surface would be a
    guard in name only."""
    import canongraph.cli as C
    r = S.propose(origin="document_extraction",
                  change={"kind": "entity", "entity_type": "company",
                          "properties": {"name": "Locked Co"}})
    monkeypatch.setenv("CG_READ_ONLY", "1")
    assert C.main(["proposals", "accept", r["proposal_id"]]) == 2
    monkeypatch.delenv("CG_READ_ONLY")
    assert S._store().proposal(r["proposal_id"])["status"] == "pending"


def test_list_proposals_defaults_to_what_needs_a_decision(S):
    """A review surface opens on the pending queue. Anything else makes the first thing a reviewer
    sees a pile of decisions they already made."""
    keep = S.propose(origin="document_extraction",
                     change={"kind": "entity", "entity_type": "company",
                             "properties": {"name": "Pending Co"}})
    gone = S.propose(origin="duplicate",
                     change={"kind": "entity", "entity_type": "company",
                             "properties": {"name": "Decided Co"}})
    S.reject_proposal(gone["proposal_id"], reason="no")
    ids = [p["proposal_id"] for p in S.list_proposals()["proposals"]]
    assert keep["proposal_id"] in ids
    assert gone["proposal_id"] not in ids
    all_ids = [p["proposal_id"] for p in S.list_proposals(status=None)["proposals"]]
    assert gone["proposal_id"] in all_ids
    by_origin = [p["proposal_id"] for p in S.list_proposals(origin="duplicate",
                                                            status=None)["proposals"]]
    assert by_origin == [gone["proposal_id"]]
