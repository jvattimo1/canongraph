"""The review queue says what each row MEANS relative to what the memory already holds.

A user: *"upload a call transcript and it raises conflicting information in a previously uploaded doc."*

⚠️ THE GAP CONTENT-ADDRESSING LEAVES. Re-proposing an identical (origin, change) dedupes and the
queue does not grow. The same fact from a DIFFERENT document hashes differently and becomes a fresh
row asking a human about something the graph already asserts — which is the multi-document case, and
where a data room lands.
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
    P.create_profile("rec", topology_src="topologies/tech-diligence.yaml")
    P.set_active_profile("rec")
    srv._reset_backend()
    yield srv
    srv._reset_backend()


def _q(S):
    return S._faceted_proposals("pending", None, 50, None, None)


def _verbs(body):
    return [(p.get("reconcile") or {}).get("verb") for p in body["proposals"]
            if p.get("reconcile")]


def test_a_fact_already_in_the_graph_is_marked_already_known(S):
    """The multi-document case: doc A put VELCO in the graph, doc B names it again."""
    S.propose(origin="document_extraction",
              change={"kind": "entity", "entity_type": "organization",
                      "properties": {"name": "VELCO"}}, confidence=0.99)   # auto-accepts
    S.propose(origin="drift",
              change={"kind": "entity", "entity_type": "organization",
                      "properties": {"name": "VELCO"}}, confidence=0.5)

    assert _q(S)["reconcile"]["noop"] == 1


def test_a_transcript_that_contradicts_an_earlier_document_says_so(S):
    """⚠️ THE FEATURE JOE ASKED FOR, END TO END."""
    S.propose(origin="document_extraction",
              change={"kind": "entity", "entity_type": "workstream",
                      "properties": {"name": "AI disruption", "status": "active",
                                     "owner": "Marisa"}}, confidence=0.99)
    S.propose(origin="drift",
              change={"kind": "entity", "entity_type": "workstream",
                      "properties": {"name": "AI disruption", "status": "closed"}},
              confidence=0.6)

    body = _q(S)
    assert body["reconcile"]["conflict"] == 1
    row = [p for p in body["proposals"] if (p.get("reconcile") or {}).get("verb") == "conflict"][0]
    c = row["reconcile"]["conflicts"]["status"]
    assert (c["known"], c["incoming"]) == ("active", "closed"), c
    # Phase 3a: each side carries its evidence (none here — neither proposal cited a span, and an
    # empty list says so rather than borrowing someone else's quote).
    assert c["known_evidence"] == [] and c["incoming_evidence"] == []


def test_a_new_property_on_a_known_entity_reads_as_an_enrichment(S):
    S.propose(origin="document_extraction",
              change={"kind": "entity", "entity_type": "organization",
                      "properties": {"name": "VELCO"}}, confidence=0.99)
    S.propose(origin="drift",
              change={"kind": "entity", "entity_type": "organization",
                      "properties": {"name": "VELCO", "headquarters": "Stuttgart"}},
              confidence=0.5)

    body = _q(S)
    assert body["reconcile"]["update"] == 1
    row = [p for p in body["proposals"] if (p.get("reconcile") or {}).get("verb") == "update"][0]
    assert row["reconcile"]["new_properties"] == {"headquarters": "Stuttgart"}


def test_nothing_is_suppressed(S):
    """⚠️ THE INVARIANT THIS FILE EXISTS FOR, AND IT IS CORRECTNESS RATHER THAN CAUTION.

    Dropping a NOOP would discard the second document's citation. `_facts_from_document` uses those
    citations to decide whether removing a document RETRACTS a fact or merely removes one of its
    sources — so suppressing here would make `forget_document` retract facts a second, still present
    document supports. Reporting loses nothing."""
    S.propose(origin="document_extraction",
              change={"kind": "entity", "entity_type": "organization",
                      "properties": {"name": "VELCO"}}, confidence=0.99)
    for origin in ("drift", "duplicate"):
        S.propose(origin=origin,
                  change={"kind": "entity", "entity_type": "organization",
                          "properties": {"name": "VELCO"}}, confidence=0.5)

    body = _q(S)
    assert body["reconcile"]["noop"] == 2
    assert body["matched"] == 2, "a row the reconciler called 'already known' was removed"


def test_the_identity_key_is_derived_the_same_way_the_write_path_derives_it(S):
    """⚠️ AN EARLIER VERSION COMPARED THE BARE SURFACE ("VELCO") AGAINST THE STORED NATURAL KEY
    ("name=velco"). Nothing ever matched, so every row reported ADD and the whole feature silently
    did nothing — present and confidently wrong rather than missing, which is worse. Found by
    running it, not by reading it."""
    S.propose(origin="document_extraction",
              change={"kind": "entity", "entity_type": "organization",
                      "properties": {"name": "VELCO"}}, confidence=0.99)
    S.propose(origin="drift",
              change={"kind": "entity", "entity_type": "organization",
                      "properties": {"name": "VELCO"}}, confidence=0.5)

    assert "add" not in _verbs(_q(S)), \
        "an entity that IS in the graph was reported as new — the key derivation disagrees"


def test_case_differences_in_the_name_still_resolve_to_already_known(S):
    S.propose(origin="document_extraction",
              change={"kind": "entity", "entity_type": "organization",
                      "properties": {"name": "VELCO"}}, confidence=0.99)
    S.propose(origin="drift",
              change={"kind": "entity", "entity_type": "organization",
                      "properties": {"name": "velco"}}, confidence=0.5)
    assert _q(S)["reconcile"]["noop"] == 1


def test_a_genuinely_new_entity_is_still_new(S):
    """The signal has to discriminate — a reconciler that calls everything known is useless."""
    S.propose(origin="document_extraction",
              change={"kind": "entity", "entity_type": "organization",
                      "properties": {"name": "VELCO"}}, confidence=0.99)
    S.propose(origin="drift",
              change={"kind": "entity", "entity_type": "organization",
                      "properties": {"name": "Cobalt"}}, confidence=0.5)
    assert _q(S)["reconcile"]["add"] == 1


def test_resolved_rows_are_not_annotated(S):
    """A verb is a statement about a DECISION still to be made. On an accepted row it would describe
    a graph state that no longer applies — and the row's own acceptance is what created it."""
    r = S.propose(origin="document_extraction",
                  change={"kind": "entity", "entity_type": "organization",
                          "properties": {"name": "Cobalt"}}, confidence=0.5)
    S.accept_proposal(r["proposal_id"], actor="joe")
    body = S._faceted_proposals("accepted", None, 50, None, None)
    assert all("reconcile" not in p for p in body["proposals"])


def test_the_summary_counts_every_pending_row(S):
    for i in range(4):
        S.propose(origin="document_extraction",
                  change={"kind": "entity", "entity_type": "organization",
                          "properties": {"name": f"Co {i}"}}, confidence=0.5)
    total = sum(_q(S)["reconcile"].values())
    assert total == 4
