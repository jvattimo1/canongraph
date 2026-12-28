"""Gate 5 F7 + F8 — the two ways a proposal could enter the queue already lying.

F8: an evidence span was never checked against the LENGTH of the document it points into. Only
its shape was (`char_start >= 0`, `char_end >= char_start`). A span running past the end renders
as a silently TRUNCATED or EMPTY quote (`desktop/ui/review.js:387-408` slices to `char_end`,
`_get_document_impl` clamps `text[start:start+window]` with no error), while the row still reads
as a verified citation. Citations are the product's central honesty claim, so a citation that
cannot be materialized must be refused where it is minted, not clamped where it is read.

F7: a raw or team-sync-imported `proposal_created` carrying `status: "accepted"` produced a row
that was already resolved — invisible to the review queue, unacceptable/unrejectable
(`already_resolved`), attributed to NOBODY — and told the next legitimate producer of the same
finding "deduped, accepted". That is a claim that a human decided, when none did.

Runs on the EMBEDDED backend (SQLite + Kuzu) against buyout-pe, the same stack the desktop app
ships, so the store reads these guards depend on are the real ones.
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
    P.create_profile("valgaps", topology_src="topologies/buyout-pe.yaml")
    P.set_active_profile("valgaps")
    srv._reset_backend()
    yield srv
    srv._reset_backend()


_CHANGE = {"kind": "entity", "entity_type": "company",
           "properties": {"name": "Span Co"}}


def _ingest(S, tmp_path, name="deal.md",
            body="# Deal\n\nAcme Corporation is acquiring Beta Industries.\n"):
    """Ingest one document and return (doc_id, chunk_id, len(document text))."""
    p = tmp_path / name
    p.write_text(body)
    S.ingest_file(str(p))
    passage = S.search("acquiring", top_k=1)["passages"][0]
    doc = S._store().get_document(passage["doc_id"])
    return passage["doc_id"], passage["chunk_id"], len(doc["text"])


def _created(proposal_id, evidence, status="pending", origin="document_extraction"):
    return {"kind": "proposal_created",
            "payload": {"proposal_id": proposal_id, "origin": origin, "status": status,
                        "change": _CHANGE, "evidence": evidence,
                        "rationale": None, "actor": "peer"}}


# ── F8 — the span must fit the document it names ──────────────────────────────────────────────

def test_an_evidence_span_past_the_end_of_its_document_is_refused(S, tmp_path):
    """DELIBERATE BREAK — deleting the length comparison in `proposals.validate_evidence`
    (changing `if v is not None and v > length:` to `if False:`) makes this test fail with:

        Failed: DID NOT RAISE ValueError

    Value-pinned, not status-pinned: the message must carry BOTH the offending offset and the
    real document length, because the caller is a model and the message is the entire repair
    instruction it gets — "invalid span" would not tell it what number to use instead.
    """
    doc_id, chunk_id, length = _ingest(S, tmp_path)
    over = length + 500
    with pytest.raises(ValueError) as exc:
        S.propose(origin="document_extraction", change=_CHANGE,
                  evidence=[{"chunk_id": chunk_id, "doc_id": doc_id,
                             "char_start": 0, "char_end": over}])
    msg = str(exc.value)
    assert f"char_end is {over}" in msg, msg
    assert f"only {length} characters long" in msg, msg
    assert doc_id in msg, msg
    # And it was refused at the BOUNDARY: nothing reached the queue, so no reviewer is ever shown
    # a truncated quote for it.
    assert S._store().proposals() == []


def test_a_char_start_past_the_end_is_refused_even_with_no_char_end(S, tmp_path):
    """The `char_end`-only case is not the whole defect: a lone `char_start` beyond the end
    renders as an EMPTY quote, which reads as "the document says nothing here" rather than "this
    citation is broken".

    DELIBERATE BREAK — narrowing the loop to only `("char_end", end)` in
    `proposals.validate_evidence` makes this test fail with:

        Failed: DID NOT RAISE ValueError
    """
    doc_id, chunk_id, length = _ingest(S, tmp_path)
    with pytest.raises(ValueError) as exc:
        S.propose(origin="document_extraction", change=_CHANGE,
                  evidence=[{"chunk_id": chunk_id, "doc_id": doc_id,
                             "char_start": length + 1}])
    msg = str(exc.value)
    assert f"char_start is {length + 1}" in msg, msg
    assert f"only {length} characters long" in msg, msg


def test_a_span_that_exactly_reaches_the_end_of_the_document_still_lands(S, tmp_path):
    """DO NOT WIDEN (standing rule 4). `char_end == len(text)` is the last legal slice — Python's
    end-exclusive convention — and an off-by-one here would refuse the citation for the final
    sentence of every document, which is exactly the kind of span a closing summary produces.

    DELIBERATE BREAK — changing the comparison in `proposals.validate_evidence` from
    `v > length` to `v >= length` makes this test fail with:

        ValueError: proposal_created payload.evidence[0].char_end is 55 but document
        'deal.md' is only 55 characters long — a span past the end of its document renders as a
        truncated or empty quote

    Offsets are read back from the stored row, not from the call, so a guard that silently
    dropped or rewrote them would show up here too.
    """
    doc_id, chunk_id, length = _ingest(S, tmp_path)
    res = S.propose(origin="document_extraction", change=_CHANGE,
                    evidence=[{"chunk_id": chunk_id, "doc_id": doc_id,
                               "char_start": 0, "char_end": length}])
    stored = S._store().proposal(res["proposal_id"])
    assert stored["status"] == "pending"
    assert stored["evidence"] == [{"chunk_id": chunk_id, "doc_id": doc_id,
                                   "char_start": 0, "char_end": length}]


def test_a_span_into_a_document_this_store_has_never_seen_is_still_recorded(S):
    """DO NOT WIDEN, second half. `validate_evidence`'s docstring makes a deliberate promise —
    "a span into a document imported later is a citation waiting to resolve, not a malformed
    one" — and the range check must not quietly convert that into "the document must exist".
    It cannot: both backends validate an ENTIRE append batch before inserting any of it, so a
    `document` event sitting ahead of a `proposal_created` in one team-sync segment is not yet
    queryable, and a must-exist rule would refuse legitimate peer segments wholesale.

    DELIBERATE BREAK — making `kinds._document_length`'s resolver raise instead of returning
    None for an unknown document (`raise ValueError(f"unknown document {doc_id!r}")` in place of
    `return None`) makes this test fail with:

        ValueError: unknown document 'not-imported-yet.md'
    """
    res = S.propose(origin="document_extraction", change=_CHANGE,
                    evidence=[{"chunk_id": "chunk:1", "doc_id": "not-imported-yet.md",
                               "char_start": 100_000, "char_end": 200_000}])
    stored = S._store().proposal(res["proposal_id"])
    assert stored["status"] == "pending"
    assert stored["evidence"][0]["doc_id"] == "not-imported-yet.md"
    assert stored["evidence"][0]["char_end"] == 200_000


# ── F7 — a proposal is created PENDING or not at all ──────────────────────────────────────────

def test_a_raw_proposal_created_claiming_accepted_is_refused(S):
    """The review queue's whole job is that nothing enters the graph unreviewed, and its whole
    credibility is that "accepted" means a human accepted. A created-with-accepted row is
    already resolved: it never appears in the queue, `already_resolved` blocks accept and
    reject, and `resolved_by`/`resolved_at` are None — accepted by nobody.

    DELIBERATE BREAK — reverting `kinds._validate_proposal_created` to the old membership test
    (`if payload["status"] not in STATUSES:`) makes this test fail with:

        Failed: DID NOT RAISE ValueError

    Pinned by VALUE on both sides: the message must name the required status (the operator's
    repair is "send the pending create plus its proposal_resolved"), and the row must be ABSENT
    rather than merely not-accepted.
    """
    with pytest.raises(ValueError) as exc:
        S._store().append_events([_created("prop:document_extraction:forged", [],
                                           status="accepted")])
    msg = str(exc.value)
    assert "proposal_created status must be 'pending', got 'accepted'" in msg, msg
    assert S._store().proposal("prop:document_extraction:forged") is None
    assert S._store().proposals() == []


def test_a_raw_proposal_created_claiming_rejected_is_refused_too(S):
    """`rejected` is the same lie pointed the other way: it buries a finding no human declined,
    and — because creation is first-wins and the id is content-addressed — it also POISONS the
    id, so the genuine local producer of that same finding is permanently told "already
    rejected".

    DELIBERATE BREAK — same mutation as above (`if payload["status"] not in STATUSES:`) makes
    this test fail with:

        Failed: DID NOT RAISE ValueError
    """
    with pytest.raises(ValueError) as exc:
        S._store().append_events([_created("prop:document_extraction:buried", [],
                                           status="rejected")])
    assert "proposal_created status must be 'pending', got 'rejected'" in str(exc.value)
    assert S._store().proposal("prop:document_extraction:buried") is None


def test_a_batch_carrying_one_forged_create_imports_nothing(S):
    """This is what makes REJECT the right call rather than a silent downgrade to pending.

    Downgrading would mean a validator MUTATING the payload, and this payload is
    content-addressed: `event_idem_key` is computed from it immediately after validation, and
    team-sync import appends with `canonicalize=False` precisely so the stored bytes equal the
    wire bytes its dedup key was computed over. Rewriting a field here would make the stored key
    disagree with the sender's and re-append the same proposal on every re-sync forever.
    Rejecting instead rides the append's existing validate-first atomicity: the operator is told,
    and the log is untouched — including the GOOD event that shared the batch, which is the
    behaviour `sync.import_segment` already documents ("imports NOTHING").

    Deliberately NOT written with `pytest.raises`: the point of this test is the STATE the
    downgrade alternative would leave behind, so the append is caught and the assertions are made
    against the queue afterwards.

    DELIBERATE BREAK — replacing the raise in `kinds._validate_proposal_created` with
    `payload["status"] = "pending"` (the downgrade alternative) makes this test fail with:

        AssertionError: assert ['prop:docume...ction:honest'] == []

          Left contains 2 more items, first extra item: 'prop:document_extraction:forged'
          Use -v to get more diff

    i.e. both events land — the forged one silently reappearing as a pending proposal nobody
    sent, under an id whose stored idem_key no longer matches the wire.
    """
    raised = None
    try:
        S._store().append_events([
            _created("prop:document_extraction:honest", []),
            _created("prop:document_extraction:forged", [], status="accepted"),
        ])
    except ValueError as exc:
        raised = str(exc)
    S._store().apply_incremental()
    assert [p["proposal_id"] for p in S._store().proposals()] == []
    assert raised is not None and "must be 'pending', got 'accepted'" in raised


def test_the_two_event_accept_shape_is_untouched(S):
    """DO NOT WIDEN. A REAL accept is two events — a `proposal_created` that is pending and a
    later `proposal_resolved` carrying the decision, the decider and the time — and that shape,
    which is the one an honest peer's log already has, must keep working end to end.

    DELIBERATE BREAK — tightening the new check to `if payload["status"] != "accepted":` (the
    inverted guard) makes this test fail with:

        ValueError: proposal_created status must be 'pending', got 'pending' — a resolution is
        recorded by a separate proposal_resolved event, so a proposal created as
        already-resolved would never be reviewed by anyone
    """
    r = S.propose(origin="document_extraction", change=_CHANGE)
    assert S._store().proposal(r["proposal_id"])["status"] == "pending"
    S.accept_proposal(r["proposal_id"], actor="joe")
    stored = S._store().proposal(r["proposal_id"])
    assert stored["status"] == "accepted"
    assert stored["resolved_by"] == "joe"
    assert (S.resolve("Span Co", "company") or {}).get("entity_id")
