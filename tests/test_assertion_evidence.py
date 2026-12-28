"""Plan 4 Task 4 — `assertion_evidence`: an accepted fact remembers the span that justified it.

This is the table Plan 2 deferred, and the payoff of doing proposals AFTER Plans 2 and 3: "why do
you believe Acme is acquiring Beta?" becomes answerable with the exact sentence rather than a
document name.

It also CREATES a leak surface. Evidence points into a document, so redacting that document has to
take the pointers with it — in the materialized table AND in the log that would re-derive them.
The last two tests here are the load-bearing ones.
"""
import json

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
    P.create_profile("evidence", topology_src="topologies/buyout-pe.yaml")
    P.set_active_profile("evidence")
    srv._reset_backend()
    yield srv
    srv._reset_backend()


def _propose_with_evidence(S, tmp_path, name, text, query, filename):
    p = tmp_path / filename
    p.write_text(text)
    S.ingest_file(str(p))
    passage = S.search(query, top_k=1)["passages"][0]
    r = S.propose(origin="document_extraction",
                  change={"kind": "entity", "entity_type": "company",
                          "properties": {"name": name}},
                  evidence=[{"chunk_id": passage["chunk_id"], "doc_id": passage["doc_id"],
                             "char_start": passage["char_start"],
                             "char_end": passage["char_end"]}])
    return r, passage


def test_an_accepted_fact_can_show_the_sentence_it_came_from(S, tmp_path):
    """THE payoff. The answer is a span of real text, not a filename."""
    r, passage = _propose_with_evidence(
        S, tmp_path, "Acme Corporation",
        "# Deal\n\nAcme Corporation is acquiring Beta Industries.\n", "acquiring", "deal.md")
    S.accept_proposal(r["proposal_id"], actor="joe")
    ev = S._store().assertion_evidence_for("company:Acme Corporation")
    assert ev, "the accepted fact kept no pointer to its source"
    body = S.get_document(passage["doc_id"])["text"]
    assert "Acme" in body[ev[0]["char_start"]:ev[0]["char_end"]]


def test_a_rejected_proposal_leaves_no_evidence(S, tmp_path):
    """Evidence is a citation on a fact. A rejected proposal produced no fact, so a citation for
    it would be a reference to something nobody asserted."""
    r, _ = _propose_with_evidence(
        S, tmp_path, "Ghost Corp", "# D\n\nGhost Corp does not exist.\n", "Ghost", "d.md")
    S.reject_proposal(r["proposal_id"], reason="the document says it does not exist")
    assert not S._store().assertion_evidence_for("company:Ghost Corp")


def test_redacting_the_source_document_removes_its_evidence(S, tmp_path):
    """Evidence quotes a span of a document. If the document is forgotten, so is the pointer —
    otherwise redaction leaves a trail back to text that is supposed to be gone."""
    r, passage = _propose_with_evidence(
        S, tmp_path, "Secret Holdings", "# S\n\nSecret Holdings owns everything.\n",
        "Secret Holdings", "secret.md")
    S.accept_proposal(r["proposal_id"])
    assert S._store().assertion_evidence_for("company:Secret Holdings")
    S.redact(passage["doc_id"])
    assert not S._store().assertion_evidence_for("company:Secret Holdings")


def test_a_rebuild_after_redaction_does_not_resurrect_the_evidence(S, tmp_path):
    """The one that decides whether the purge is real.

    `assertion_evidence` is DERIVED, like every other materialized table here. Deleting the rows
    alone leaves the `proposal_created` / `proposal_resolved` payloads in the log still carrying
    the spans — so the very next rebuild faithfully reconstructs every citation into the redacted
    document, and the purge silently undoes itself. A privacy guarantee that survives only until
    the next rebuild is not one.

    Nothing else in this file can catch that: the test above never rebuilds."""
    r, passage = _propose_with_evidence(
        S, tmp_path, "Erased Ltd", "# E\n\nErased Ltd was mentioned once.\n",
        "Erased", "erased.md")
    S.accept_proposal(r["proposal_id"])
    S.redact(passage["doc_id"])
    with S._store().write_lock():
        S._projector().rebuild_from_log()
    assert not S._store().assertion_evidence_for("company:Erased Ltd"), \
        "a rebuild re-derived evidence pointing into a redacted document"


def test_redaction_keeps_the_review_history_it_does_not_need_to_destroy(S, tmp_path):
    """The purge is surgical, not a demolition. A proposal is also the record that a human
    reviewed something; redacting the source removes the pointers INTO the document, and leaves
    the fact that a decision was made. Deleting the proposal outright would overshoot what the
    user asked for — they asked to forget a document, not to forget that they had read it."""
    r, passage = _propose_with_evidence(
        S, tmp_path, "Kept Co", "# K\n\nKept Co is real.\n", "Kept", "kept.md")
    S.accept_proposal(r["proposal_id"], actor="joe")
    S.redact(passage["doc_id"])
    row = S._store().proposal(r["proposal_id"])
    assert row is not None and row["status"] == "accepted"
    assert row["evidence"] == [], "the span pointers should be gone from the proposal too"
    # And the FACT itself survives: redaction forgets a source, not every conclusion drawn from it.
    assert (S.resolve("Kept Co", "company") or {}).get("entity_id")


def test_describe_entity_shows_where_the_text_actually_says_so(S, tmp_path):
    """`provenance` answers "who recorded this and when"; `evidence` answers "where does the text
    say so". A reviewer checking a claim is asking the second question, and the browse surface is
    where they ask it."""
    r, _ = _propose_with_evidence(
        S, tmp_path, "Cited Corp", "# C\n\nCited Corp acquired a rival.\n", "Cited", "c.md")
    S.accept_proposal(r["proposal_id"], actor="joe")
    d = S.describe_entity("Cited Corp")
    assert d["found"] and d["evidence"], "the browse surface shows no citation"
    assert d["evidence"][0]["doc_id"]


def test_a_directly_asserted_fact_simply_has_no_evidence(S):
    """Facts that never came through the queue are normal, not broken. The key is always present
    so a consumer never has to guess whether an absent list means "no citation" or "this build
    does not report citations" — the same contract Plan 3 set for `page`/`heading_path`."""
    S.ingest([{"kind": "entity", "entity_type": "company", "entity_key": "Direct Co",
               "payload": {"properties": {"name": "Direct Co"}}}])
    d = S.describe_entity("Direct Co")
    assert d["found"] and d["evidence"] == []


def test_evidence_for_one_document_does_not_purge_another(S, tmp_path):
    """A redaction must be exactly as wide as the document it names. The purge prefilters payloads
    with a LIKE, which is deliberately loose — this pins that the precise check behind it holds,
    so forgetting one source cannot strip citations belonging to a different one."""
    keep, keep_passage = _propose_with_evidence(
        S, tmp_path, "Survivor Inc", "# A\n\nSurvivor Inc endures.\n", "Survivor", "a.md")
    S.accept_proposal(keep["proposal_id"])
    drop, drop_passage = _propose_with_evidence(
        S, tmp_path, "Doomed Inc", "# B\n\nDoomed Inc vanishes.\n", "Doomed", "b.md")
    S.accept_proposal(drop["proposal_id"])

    S.redact(drop_passage["doc_id"])
    assert not S._store().assertion_evidence_for("company:Doomed Inc")
    assert S._store().assertion_evidence_for("company:Survivor Inc"), \
        "redacting one document stripped another document's citations"
    assert S._store().proposal(keep["proposal_id"])["evidence"], \
        "redacting one document stripped another proposal's spans"


# ---- a malformed span must never reach the log -------------------------------------------------
#
# `assertion_evidence.chunk_id` is TEXT NOT NULL. Before the boundary check, a span without one
# validated, appended DURABLY, and only then failed materialization — so apply_incremental and
# every future rebuild_from_log() raised forever, on an event that redact/retract/prune could not
# remove because they all rebuild. The memory was unrecoverable short of hand-editing event_log.
#
# The fix is a write-path refusal, so what these tests really pin is that NOTHING WAS APPENDED.

_BRICK_CHANGE = {"kind": "entity", "entity_type": "company",
                 "properties": {"name": "Brick Co"}}


def _logged_proposal_events(S) -> int:
    rows = S._store().query(
        "SELECT COUNT(*) AS n FROM event_log WHERE kind = 'proposal_created'")
    return rows[0]["n"]


@pytest.mark.parametrize("span, field", [
    ({"doc_id": "d1"}, "chunk_id"),                                  # the reproduction, exactly
    ({"chunk_id": "c1"}, "doc_id"),
    ("para 2", r"evidence\[0\]"),                                    # a model emitting bare strings
    ({"chunk_id": "c1", "doc_id": "d1", "char_start": 40, "char_end": 12}, "char_end"),
    ({"chunk_id": "c1", "doc_id": "d1", "char_start": "40", "char_end": "51"}, "char_start"),
    ({"chunk_id": "", "doc_id": "d1"}, "chunk_id"),
])
def test_a_malformed_span_is_refused_at_propose(S, span, field):
    """Rejected AT THE BOUNDARY, with the field NAMED — the caller here is a model or a person, and
    the message is the whole repair instruction they get."""
    with pytest.raises(ValueError, match=field):
        S.propose(origin="document_extraction", change=_BRICK_CHANGE, evidence=[span])
    assert _logged_proposal_events(S) == 0, \
        "the malformed proposal reached the append-only log, where it can never be applied"


def test_the_reproduction_no_longer_bricks_the_memory(S):
    """The exact reported sequence, end to end: refuse, then prove the memory is still ALIVE.

    Rejection alone is not the claim being made. The defect was that a refusal came too late — the
    event was already durable — so the thing worth asserting is that the log still replays and the
    engine still accepts writes afterwards."""
    with pytest.raises(ValueError, match="chunk_id"):
        S.propose(origin="document_extraction", change=_BRICK_CHANGE,
                  evidence=[{"doc_id": "d1"}])
    with S._store().write_lock():
        S._projector().rebuild_from_log()          # would raise forever, before
    S.ingest([{"kind": "entity", "entity_type": "company", "entity_key": "Still Works",
               "payload": {"properties": {"name": "Still Works"}}}])
    assert (S.resolve("Still Works", "company") or {}).get("entity_id")


def _append_unvalidated(S, kind, payload):
    """Write an event to the log BYPASSING validation — i.e. exactly the log an OLDER version
    (one without the boundary check) would have left behind. append_events now refuses this
    payload, which is the point: the only way to hold a bad span is to have written it before."""
    store = S._store()
    with store._transaction():
        store._conn.execute("INSERT INTO event_log (kind, payload) VALUES (?, ?)",
                            (kind, json.dumps(payload, sort_keys=True)))


def test_a_log_that_already_contains_a_bad_span_can_still_be_rebuilt(S, tmp_path):
    """THE RECOVERY TEST — the one that decides whether upgrading actually REPAIRS anything.

    Refusing new bad spans protects fresh memories. It does nothing for a memory already bricked by
    the old code, whose log holds an unapplicable event that no rebuild-based tool can remove. So
    apply SKIPS a span it cannot materialize instead of raising: the rebuild completes, the
    usable citation still lands, and the damaged memory comes back to life."""
    p = tmp_path / "recover.md"
    p.write_text("# R\n\nRecovered Corp survived the bad span.\n")
    S.ingest_file(str(p))
    passage = S.search("Recovered Corp", top_k=1)["passages"][0]
    good = {"chunk_id": passage["chunk_id"], "doc_id": passage["doc_id"],
            "char_start": passage["char_start"], "char_end": passage["char_end"]}
    # One event carrying BOTH: the unusable spans an old version let through, and a real one.
    bad_spans = [{"doc_id": "d1"}, "para 2", {"chunk_id": "c9"}]
    _append_unvalidated(S, "proposal_created", {
        "proposal_id": "prop:document_extraction:legacy", "origin": "document_extraction",
        "status": "pending", "change": _BRICK_CHANGE, "evidence": bad_spans + [good],
        "rationale": None, "actor": "old-version"})
    _append_unvalidated(S, "proposal_resolved", {
        "proposal_id": "prop:document_extraction:legacy", "status": "accepted",
        "resolved_by": "joe", "resolved_at": "2026-01-01T00:00:00+00:00", "reason": None,
        "subject": "company:Brick Co", "evidence": bad_spans + [good]})

    with S._store().write_lock():
        S._projector().rebuild_from_log()      # raised IntegrityError forever, before the fix

    row = S._store().proposal("prop:document_extraction:legacy")
    assert row is not None and row["status"] == "accepted", \
        "the rebuild did not reconstruct the legacy proposal"
    ev = S._store().assertion_evidence_for("company:Brick Co")
    assert len(ev) == 1, f"expected the one usable span to survive and the rest to be skipped, got {ev}"
    assert ev[0]["chunk_id"] == good["chunk_id"] and ev[0]["doc_id"] == good["doc_id"]
    # And the repaired memory is WRITABLE again, not merely readable once.
    S.ingest([{"kind": "entity", "entity_type": "company", "entity_key": "After Repair",
               "payload": {"properties": {"name": "After Repair"}}}])
    assert (S.resolve("After Repair", "company") or {}).get("entity_id")


def test_a_well_formed_span_still_materializes_unchanged(S, tmp_path):
    """The no-regression pin. A boundary strict enough to reject `{"doc_id": ...}` is also strict
    enough to reject the real thing by accident, and this is the case the feature exists for."""
    r, passage = _propose_with_evidence(
        S, tmp_path, "Intact Inc", "# I\n\nIntact Inc is unaffected.\n", "Intact", "intact.md")
    S.accept_proposal(r["proposal_id"], actor="joe")
    ev = S._store().assertion_evidence_for("company:Intact Inc")
    assert len(ev) == 1
    assert ev[0]["chunk_id"] == passage["chunk_id"] and ev[0]["doc_id"] == passage["doc_id"]
    assert ev[0]["char_start"] == passage["char_start"]


def test_a_span_may_still_omit_its_offsets(S, tmp_path):
    """Offsets stay OPTIONAL. A citation that names the chunk without slicing it is honest — and
    every span written before offsets existed omits them — so tightening the required keys must not
    quietly promote `char_start`/`char_end` to mandatory."""
    p = tmp_path / "nooffsets.md"
    p.write_text("# N\n\nNo Offsets Ltd is cited by chunk alone.\n")
    S.ingest_file(str(p))
    passage = S.search("No Offsets", top_k=1)["passages"][0]
    r = S.propose(origin="document_extraction",
                  change={"kind": "entity", "entity_type": "company",
                          "properties": {"name": "No Offsets Ltd"}},
                  evidence=[{"chunk_id": passage["chunk_id"], "doc_id": passage["doc_id"]}])
    S.accept_proposal(r["proposal_id"])
    assert S._store().assertion_evidence_for("company:No Offsets Ltd")
