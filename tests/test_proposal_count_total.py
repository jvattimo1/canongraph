"""The Review badge must count the QUEUE, not the page it happens to have fetched.

WHERE THIS CAME FROM. A user's screenshot: the Review tab badge read `50` while the queue underneath it
read `Needs review (171)`. Both numbers came from the same engine and only one of them was true.

`list_proposals` returns `count: len(rows)` AFTER `LIMIT`, and the badge requested the default limit
of 50 — so it displayed `min(pending, 50)`. That is not merely off by some amount, it is a different
quantity: it saturates. Every memory with 50 or more pending showed exactly `50`, which reads as a
badge that is stuck rather than a number that is wrong, and it survived a memory switch looking
equally plausible. It had already been misdiagnosed once as a stale-render bug (the surface not
repainting) — this one is wrong even when freshly fetched.

⚠️ THE THRESHOLD IS THE TEST. Fewer than `limit` pending proposals and `count` and `total` are the
SAME NUMBER, so a test with a handful of rows passes against the bug it is meant to catch. Every
test here therefore creates MORE than the default limit. That is the entire reason this file builds
60 proposals instead of 3.
"""
import pytest


DEFAULT_LIMIT = 50          # list_proposals' default, and what the badge's bare request gets
OVER_LIMIT = 60             # deliberately > DEFAULT_LIMIT — see the file docstring


@pytest.fixture()
def S(tmp_path, monkeypatch):
    """An isolated embedded profile driving the real server write path."""
    monkeypatch.setenv("CANONGRAPH_HOME", str(tmp_path / "cg"))
    for v in ("CG_TOPOLOGY", "CG_DATA_DIR", "CG_BACKEND", "CANONGRAPH_PROFILE",
              "CG_READ_ONLY", "CG_STRICT_PROPERTIES"):
        monkeypatch.delenv(v, raising=False)
    import canongraph.server as srv
    from canongraph import profile as P
    P.create_profile("counting", topology_src="topologies/buyout-pe.yaml")
    P.set_active_profile("counting")
    srv._reset_backend()
    yield srv
    srv._reset_backend()


def _fill(S, n):
    """n distinct pending proposals. Distinct names matter: proposal ids are content-addressed, so
    proposing the same company twice DEDUPES and would quietly leave the queue shorter than asked."""
    for i in range(n):
        S.propose(origin="document_extraction",
                  change={"kind": "entity", "entity_type": "company",
                          "properties": {"name": f"Company {i:03d}"}})


def test_the_total_counts_the_whole_queue_not_the_returned_page(S):
    _fill(S, OVER_LIMIT)
    res = S.list_proposals()          # exactly what the badge asks for: no explicit limit

    assert res["total"] == OVER_LIMIT, (
        "total must count every pending proposal, independent of the page limit")
    assert res["count"] == DEFAULT_LIMIT, (
        "count still means 'rows returned on this page' — pagination depends on that meaning")
    assert res["count"] != res["total"], (
        "if these are equal the fixture is under the limit and this test cannot see the bug")


def test_the_total_ignores_an_explicit_limit_entirely(S):
    """The badge saturating at 50 was a special case of the general defect: any limit at all."""
    _fill(S, OVER_LIMIT)
    for limit in (1, 5, DEFAULT_LIMIT, OVER_LIMIT * 2):
        res = S.list_proposals(limit=limit)
        assert res["total"] == OVER_LIMIT, f"total moved with limit={limit}"
        assert res["count"] == min(limit, OVER_LIMIT), f"count wrong for limit={limit}"


def test_the_total_tracks_the_same_filter_the_list_does(S):
    """A number describing a different set than the list beneath it is worse than no number."""
    _fill(S, OVER_LIMIT)
    rows = S.list_proposals(limit=OVER_LIMIT)["proposals"]
    for r in rows[:12]:
        S.accept_proposal(r["proposal_id"], actor="joe")

    pending = S.list_proposals(status="pending", limit=OVER_LIMIT)
    accepted = S.list_proposals(status="accepted", limit=OVER_LIMIT)

    assert pending["total"] == OVER_LIMIT - 12
    assert accepted["total"] == 12
    # And the totals must agree with the rows actually returned when nothing is truncated.
    assert pending["total"] == len(pending["proposals"])
    assert accepted["total"] == len(accepted["proposals"])


def test_the_total_falls_as_the_queue_is_worked_through(S):
    """The badge's whole job is going down as you review. Pinned because the page-length version
    could not: it stayed at 50 until the queue dropped below 50, then finally started moving."""
    _fill(S, OVER_LIMIT)
    assert S.list_proposals()["total"] == OVER_LIMIT

    # Reject few enough that the queue STAYS above the page limit. Rejecting more would drop it
    # below 50, `count` would legitimately equal `total`, and the assertion below would be testing
    # nothing — the same saturation trap the file docstring warns about, hit from the other side.
    rejected = 5
    assert OVER_LIMIT - rejected > DEFAULT_LIMIT, "fixture must stay above the limit to be meaningful"

    rows = S.list_proposals(limit=OVER_LIMIT)["proposals"]
    for r in rows[:rejected]:
        S.reject_proposal(r["proposal_id"], reason="not salient", actor="joe")

    after = S.list_proposals()
    assert after["total"] == OVER_LIMIT - rejected, "rejecting must reduce the pending total"
    assert after["count"] == DEFAULT_LIMIT, "still a full page — which is exactly why count != total"


def test_the_store_count_and_the_store_list_cannot_describe_different_sets(S):
    """`proposal_count` and `proposals` must share filters and semantics — checked at the store
    boundary, below the server, because that is where the two could silently diverge."""
    _fill(S, OVER_LIMIT)
    st = S._store()
    assert st.proposal_count() == OVER_LIMIT
    assert st.proposal_count(status="pending") == OVER_LIMIT
    assert st.proposal_count(status="accepted") == 0
    assert st.proposal_count(origin="document_extraction") == OVER_LIMIT
    assert st.proposal_count(origin="drift") == 0
    # An unlimited page and the count must agree.
    assert len(st.proposals(limit=OVER_LIMIT * 2)) == st.proposal_count()
