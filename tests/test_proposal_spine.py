"""Plan 4 Task 1 — the proposal spine: two kinds, one table, and replay.

A proposal is NOT a low-confidence write. The confidence machinery demotes facts that are
probably WRONG; a proposal is a fact nobody has CLAIMED. Writing one into the graph — at any
confidence — makes it findable by `search` and traversable by `describe_entity`, which is exactly
what an unreviewed LLM extraction must not be. So proposals live OUTSIDE the graph until accepted,
and the first test below is what pins that.

Runs on the EMBEDDED backend against the buyout-pe topology, mirroring
tests/test_document_versions.py. The topology matters: `company` is a DECLARED type there, so a
proposal that leaked into the graph really would be resolvable — the invariant is tested against a
type the graph could actually hold, not one it would have rejected anyway.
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
    P.create_profile("proposals", topology_src="topologies/buyout-pe.yaml")
    P.set_active_profile("proposals")
    srv._reset_backend()
    yield srv
    srv._reset_backend()


def test_a_proposal_does_not_touch_the_graph(S):
    """THE invariant. An unreviewed extraction must not be findable or traversable — that is the
    whole difference between a proposal and a low-confidence write."""
    S.propose(origin="document_extraction",
              change={"kind": "entity", "entity_type": "company",
                      "properties": {"name": "Acme Corporation"}})
    assert S._store().proposals(), "the proposal was not recorded"
    assert not (S.resolve("Acme Corporation", "company") or {}).get("entity_id")


def test_the_same_finding_proposed_twice_is_one_proposal(S):
    """Content-addressed ids: re-running extraction over the same document must not pile up
    duplicates for a human to wade through."""
    change = {"kind": "entity", "entity_type": "company",
              "properties": {"name": "Beta Industries"}}
    a = S.propose(origin="document_extraction", change=change)
    b = S.propose(origin="document_extraction", change=change)
    assert a["proposal_id"] == b["proposal_id"]
    assert len(S._store().proposals()) == 1


def test_proposals_are_rebuilt_from_the_log(S):
    """No durable row may exist that a rebuild cannot reconstruct."""
    S.propose(origin="duplicate", change={"kind": "merge", "entity_type": "company",
                                          "loser_key": "Acme Inc", "winner_key": "Acme Corporation"})
    before = S._store().proposals()
    with S._store().write_lock():
        S._projector().rebuild_from_log()
    assert S._store().proposals() == before


def test_re_proposing_a_rejected_finding_does_not_reopen_it(S):
    """First creation wins — the reason `_materialize_proposal_row` inserts ON CONFLICT DO NOTHING
    while every other materializer in that file upserts.

    Re-running extraction over an unchanged document re-appends the SAME content-addressed id. If
    that insert upserted, it would reset `status` to 'pending' and resurrect a proposal a human had
    already dismissed — undoing the scarcest thing in this pipeline, a review decision.

    The ORDER is what gives this teeth. The re-proposal arrives AFTER the resolution, so a full
    replay (created, resolved, created) still ends at 'rejected' on log order alone; only the
    INCREMENTAL path can expose an upsert. That is exactly the path a re-import takes, which is why
    a test that only rebuilt would pass against the bug it is meant to catch.
    """
    from canongraph.proposals import build_resolution
    change = {"kind": "entity", "entity_type": "company",
              "properties": {"name": "Gamma Holdings"}}
    pid = S.propose(origin="document_extraction", change=change)["proposal_id"]

    s = S._store()
    with s.write_lock():
        s.append_events([{"kind": "proposal_resolved", "actor": "reviewer",
                          "payload": build_resolution(pid, "rejected", resolved_by="reviewer")}])
        s.apply_incremental()
    assert s.proposal(pid)["status"] == "rejected"

    again = S.propose(origin="document_extraction", change=change)
    assert again["proposal_id"] == pid
    # The CALLER is told, too: "you already decided this" is a different answer from "queued for
    # review", and propose() reads the row back rather than echoing its payload precisely so the
    # re-proposer cannot be left believing a dismissed finding is waiting for a human again.
    assert again["status"] == "rejected"
    assert s.proposal(pid)["status"] == "rejected"
    assert len(s.proposals()) == 1

    with s.write_lock():
        S._projector().rebuild_from_log()
    assert s.proposal(pid)["status"] == "rejected"


def test_an_unknown_origin_is_rejected(S):
    import pytest
    with pytest.raises(ValueError, match="origin"):
        S.propose(origin="astrology", change={"kind": "entity", "entity_type": "company",
                                              "properties": {"name": "X"}})
