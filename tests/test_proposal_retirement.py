"""Removing a document must not make its findings unaskable forever.

WHERE THIS CAME FROM. A user cleared a memory and re-uploaded the same documents, and got nothing. Their
One test memory: 0 entities, 24 chunks still present, 85 accepted + 77 rejected proposals, "Needs review (0)".
He read it as the extraction being bad. It was not — the memory had permanently lost the ability to
be asked about any of those 162 facts.

⚠️ THE MECHANISM. Proposal ids are content-addressed over (origin, change), and creation never
overwrites an existing row. That is CORRECT for its original purpose: a re-scan of an unchanged
document must not re-offer what you already declined. But a RESOLVED proposal then owns its id
forever, so `propose()` returns `deduped=True` and the queue stays empty. Removal reported success
and produced silence.

⚠️ RETIRE IS NOT A THIRD REVIEW VERDICT, and these tests exist to keep that true:

    REJECT   "I looked at this and said no."               durable while the evidence stands
    RETIRE   "The evidence is gone; my answer no longer binds."

The distinction is the entire design. If retirement ever becomes reachable as a way to un-reject
something whose document is still present, the durable-rejection guarantee is gone and the queue
starts re-offering things people already declined.
"""
import pytest


@pytest.fixture()
def S(tmp_path, monkeypatch):
    monkeypatch.setenv("CANONGRAPH_HOME", str(tmp_path / "cg"))
    for v in ("CG_TOPOLOGY", "CG_DATA_DIR", "CG_BACKEND", "CANONGRAPH_PROFILE",
              "CG_READ_ONLY", "CG_STRICT_PROPERTIES"):
        monkeypatch.delenv(v, raising=False)
    import canongraph.server as srv
    from canongraph import profile as P
    P.create_profile("retire", topology_src="topologies/tech-diligence.yaml")
    P.set_active_profile("retire")
    srv._reset_backend()
    yield srv
    srv._reset_backend()


CH = {"kind": "entity", "entity_type": "organization", "properties": {"name": "VELCO"}}


def _propose(S, doc="deck.md", **kw):
    return S.propose(origin="document_extraction", change=dict(CH),
                     evidence=[{"doc_id": doc, "chunk_id": "c1",
                                "char_start": 0, "char_end": 5}],
                     confidence=kw.get("confidence", 0.5))


# ── the bug, pinned ─────────────────────────────────────────────────────────────────────────────

def test_a_rejected_proposal_cannot_be_re_proposed_until_it_is_retired(S):
    """⚠️ THE EXACT FAILURE JOE HIT, as a test. The first assertion is the bug; the second is the fix."""
    r = _propose(S)
    S.reject_proposal(r["proposal_id"], reason="not salient", actor="joe")

    assert S.propose(origin="document_extraction", change=dict(CH))["deduped"] is True, \
        "guard: a resolved id must still dedupe — that is the durable-rejection guarantee"

    S.retire_proposal(r["proposal_id"], reason="its document was removed", actor="joe")
    assert S.propose(origin="document_extraction", change=dict(CH))["deduped"] is False, \
        "after retirement the finding must be offerable again"
    assert S.list_proposals(status="pending")["total"] == 1


def test_an_accepted_proposal_is_also_freed(S):
    """⚠️ THE HALF THAT MATTERS MOST. A user had ACCEPTED 85 of their 162. Retiring only pending rows
    would have fixed the case he did not hit and left the one he did."""
    r = _propose(S)
    S.accept_proposal(r["proposal_id"], actor="joe")
    S.retire_proposal(r["proposal_id"], reason="its document was removed", actor="joe")
    assert S.propose(origin="document_extraction", change=dict(CH))["deduped"] is False


def test_forget_document_then_re_upload_offers_the_finding_again(S):
    """The whole workflow, end to end — the one a user explicitly asked for because they have a limited
    number of real documents to test with."""
    S.ingest_document(doc_id="deck.md", text="VELCO is a parking operator in Stuttgart.")
    r = _propose(S)
    S.accept_proposal(r["proposal_id"], actor="joe")
    assert (S.resolve("VELCO", "organization") or {}).get("entity_id"), "setup: the fact should land"

    out = S.forget_document("deck.md")
    assert out["proposals_dropped"] >= 1, out

    S.ingest_document(doc_id="deck.md", text="VELCO is a parking operator in Stuttgart.")
    again = _propose(S)
    assert again["deduped"] is False, "re-upload produced nothing — the memory is still poisoned"


# ── what retirement must NOT do ─────────────────────────────────────────────────────────────────

def test_a_proposal_two_documents_cite_is_not_freed(S):
    """⚠️ SOLE-SOURCED ONLY, the same rule the fact cascade uses. A finding another document still
    supports must not become offerable again — that would re-ask a question whose answer is still
    evidenced."""
    S.ingest_document(doc_id="a.md", text="VELCO is a parking operator.")
    S.ingest_document(doc_id="b.md", text="VELCO operates car parks.")
    S.propose(origin="document_extraction", change=dict(CH),
              evidence=[{"doc_id": "a.md", "chunk_id": "c1", "char_start": 0, "char_end": 5},
                        {"doc_id": "b.md", "chunk_id": "c2", "char_start": 0, "char_end": 5}],
              confidence=0.5)

    out = S.forget_document("a.md")
    assert out["proposals_dropped"] == 0, "a shared proposal was freed"
    assert S.propose(origin="document_extraction", change=dict(CH))["deduped"] is True, \
        "the finding became offerable again while b.md still cites it"


def test_retirement_requires_a_reason(S):
    """⚠️ THE ONE PATH THAT MAKES A RECORDED HUMAN DECISION STOP APPLYING. A retirement with no
    explanation is a hole in the audit trail at exactly the moment someone asks "why is it asking me
    this again?"."""
    r = _propose(S)
    for bad in ("", "   ", None):
        with pytest.raises(ValueError):
            S.retire_proposal(r["proposal_id"], reason=bad, actor="joe")


def test_retiring_something_absent_is_a_no_op_not_an_error(S):
    """Matches accept and reject — a repeat operation is normal, not a failure."""
    got = S.retire_proposal("prop:document_extraction:doesnotexist", reason="x", actor="joe")
    assert got["retired"] is False and got["already_absent"] is True


def test_retirement_is_not_exposed_as_an_agent_tool(S):
    """⚠️ IT FREES AN ID, which is the one operation that can make the queue re-ask a settled
    question. That belongs to document removal, not to anything a document's own text could reach."""
    import canongraph.server as srv
    tools = getattr(srv.mcp, "_tool_manager", None)
    names = set()
    if tools is not None:
        names = set(getattr(tools, "_tools", {}) or {})
    assert "retire_proposal" not in names, "retire_proposal is registered as an MCP tool"


# ── the invariant everything rests on ───────────────────────────────────────────────────────────

def test_a_rebuild_reproduces_the_retirement(S):
    """⚠️ `rebuild(log) == projection` IS THE INVARIANT THE WHOLE PRODUCT RESTS ON. A retirement that
    only existed in the materialized table would come back on the next rebuild, and the memory would
    silently re-poison itself."""
    r = _propose(S)
    S.reject_proposal(r["proposal_id"], reason="no", actor="joe")
    S.retire_proposal(r["proposal_id"], reason="its document was removed", actor="joe")
    fresh = _propose(S)
    assert fresh["deduped"] is False

    before = {p["proposal_id"]: p["status"]
              for p in S.list_proposals(status=None, limit=99)["proposals"]}
    S._projector().rebuild_from_log()
    after = {p["proposal_id"]: p["status"]
             for p in S.list_proposals(status=None, limit=99)["proposals"]}
    assert before == after, f"rebuild diverged: {set(before) ^ set(after)}"


def test_the_retirement_survives_in_the_log_even_though_the_row_is_gone(S):
    """The row goes; the record does not. "This was dropped because its source was removed" is the
    audit trail the earlier reject-based version was reaching for, and it is kept."""
    r = _propose(S)
    S.retire_proposal(r["proposal_id"], reason="its document was removed", actor="joe")
    kinds = [e.get("kind") for e in S._store().read_events()]
    assert "proposal_retired" in kinds, "nothing in the log records why the row disappeared"
