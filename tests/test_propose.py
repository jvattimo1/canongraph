"""Plan 4 Task 2 — `propose`, the caller-supplied producer.

The engine never calls an LLM, so document-extraction proposals arrive from the CALLER: the model
reads a document, decides what it found, and proposes with the chunk span that justifies it. That
span is the whole point of doing this AFTER Plans 2 and 3 — a reviewer can CHECK the claim against
the sentence it came from instead of trusting the model that made it.

Runs on the EMBEDDED backend against the buyout-pe topology, where `company` and `acquires` are
declared: a proposal that leaked into the graph really would be findable, so the third test below
is checking an invariant the graph could actually violate rather than one it would have rejected
on schema grounds anyway.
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
    P.create_profile("propose", topology_src="topologies/buyout-pe.yaml")
    P.set_active_profile("propose")
    srv._reset_backend()
    yield srv
    srv._reset_backend()


def test_a_document_extraction_proposal_carries_its_evidence(S, tmp_path):
    """A proposed fact can name the exact span it came from, so a reviewer can check the claim
    instead of trusting it."""
    p = tmp_path / "deal.md"
    p.write_text("# Deal\n\nAcme Corporation is acquiring Beta Industries.\n")
    S.ingest_file(str(p))
    passage = S.search("acquiring", top_k=1)["passages"][0]
    res = S.propose(
        origin="document_extraction",
        change={"kind": "relationship", "rel_key": "acquires",
                "from_type": "company", "from_key": "Acme Corporation",
                "to_type": "company", "to_key": "Beta Industries"},
        evidence=[{"chunk_id": passage["chunk_id"], "doc_id": passage["doc_id"],
                   "char_start": passage["char_start"], "char_end": passage["char_end"]}],
        rationale="stated directly in the deal summary")
    stored = S._store().proposal(res["proposal_id"])
    assert stored["status"] == "pending"
    assert stored["evidence"][0]["chunk_id"] == passage["chunk_id"]
    assert res["deduped"] is False


def test_a_malformed_change_is_rejected_with_a_useful_message(S):
    """Structural validation names the FIELD that is missing. A reviewer queue is only worth
    opening if the things in it are well-formed, and the caller is the only one who can fix a
    malformed change — so the error has to say which field, not merely that something was wrong."""
    with pytest.raises(ValueError, match="rel_key"):
        S.propose(origin="document_extraction",
                  change={"kind": "relationship", "from_type": "company"})


def test_proposing_never_writes_to_the_graph(S):
    """THE invariant, restated at the tool boundary: proposing must not move the entity or
    relationship counts. This is what separates a proposal from a low-confidence write."""
    before = S.memory_status()
    S.propose(origin="document_extraction",
              change={"kind": "entity", "entity_type": "company",
                      "properties": {"name": "Ghost Corp"}})
    after = S.memory_status()

    def counts(st):
        return [(m.get("entities"), m.get("relationships")) for m in st.get("memories", [])]

    assert counts(before) == counts(after)


def test_a_repeat_proposal_is_reported_as_deduped_not_raised(S):
    """A re-run of an extraction pass is NORMAL — a re-import, a rebuilt projection — so proposing
    the same finding twice is a no-op, not an error. But the caller has to be TOLD, or an agent
    driving this in a loop cannot tell "I found something new" from "I found the same thing again"
    and will report new findings it did not make."""
    change = {"kind": "entity", "entity_type": "company",
              "properties": {"name": "Delta Partners"}}
    first = S.propose(origin="document_extraction", change=change)
    second = S.propose(origin="document_extraction", change=change)
    assert first["deduped"] is False
    assert second["deduped"] is True
    assert second["proposal_id"] == first["proposal_id"]
    assert len(S._store().proposals()) == 1


def test_propose_is_registered_as_a_non_destructive_write_tool(S):
    """It CREATES a pending suggestion and destroys nothing, so a client must not prompt for
    confirmation the way it does for redact/retract/merge — and it must still be gated as a write,
    because an unreviewed queue an anonymous reader can stuff is a denial-of-review channel."""
    import canongraph.server as srv
    entry = [(fn, ann) for fn, ann in srv._WRITE_TOOLS if fn is srv.propose]
    assert entry, "propose is not registered in _WRITE_TOOLS"
    ann = entry[0][1]
    assert ann.readOnlyHint is False
    assert ann.destructiveHint is False
