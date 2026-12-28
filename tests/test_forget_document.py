"""Removing a document, and the facts only it supported.

A user, after filling a memory from a real SOW: "Can we make a way to remove context as well so I can
also upload things again... deleting a document should have the same workflow where it then deletes
the graph?"

`redact` already forgot a document's TEXT — chunks, vectors, the stored file. It left every fact
that document produced standing in the graph, now uncited. That is the state a user lands in after
deleting a document and finding its claims still there with nothing to trace them to.

⚠️ THE SPLIT IS THE WHOLE DESIGN. A fact two documents cite is not orphaned when one goes.
Retracting it would delete a claim the surviving document still makes, invisibly.
"""
import pytest

from canongraph import server as S


@pytest.fixture()
def memory(tmp_path, monkeypatch):
    monkeypatch.setenv("CANONGRAPH_HOME", str(tmp_path / "cg"))
    for v in ("CG_TOPOLOGY", "CG_DATA_DIR", "CG_BACKEND", "CANONGRAPH_PROFILE",
              "CG_READ_ONLY", "CG_SPOTTER"):
        monkeypatch.delenv(v, raising=False)
    from canongraph import profile as P
    P.create_profile("rm", topology_src="topologies/personal.yaml")
    P.set_active_profile("rm")
    S._reset_backend()
    yield S
    S._reset_backend()


def _doc_with_fact(mem, doc_id, text, name, span):
    """Ingest a document and attach a cited fact to it, the way extraction does."""
    mem.ingest_document(doc_id, text, source=doc_id)
    chunk = mem._store().query(
        "SELECT chunk_id FROM document_chunk WHERE doc_id=?", (doc_id,))[0]["chunk_id"]
    mem.propose("document_extraction",
                {"kind": "entity", "entity_type": "organization", "entity_key": name,
                 "properties": {"name": name}},
                evidence=[{"chunk_id": chunk, "doc_id": doc_id,
                           "char_start": span[0], "char_end": span[1]}],
                confidence=0.99)


def test_removing_a_document_takes_the_facts_only_it_supported(memory):
    """The workflow a user asked for: the document goes, and so does what it put in the graph.

    DELIBERATE-BREAK (applied, failed, restored): calling `_redact_document` before the cascade
    destroys the evidence rows that say which facts came from this document, so the cascade then
    finds nothing — the document disappears and its claims become permanent. Fails on the entity
    count.
    """
    text = "Ashford engaged the firm."
    _doc_with_fact(memory, "a.md", text, "Ashford", (0, 7))
    assert any((e.get("properties") or {}).get("name") == "Ashford"
               for e in memory._store().current_entities())

    out = memory.forget_document("a.md")
    assert out["retracted_count"] == 1
    assert "organization: Ashford" in out["retracted"]
    assert not any((e.get("properties") or {}).get("name") == "Ashford"
                   for e in memory._store().current_entities()), \
        "the document went but its fact stayed, uncited"


def test_identical_facts_from_two_documents_record_only_the_first_citation(memory):
    """⚠️ A LIMITATION, PINNED AS A TEST SO IT CANNOT BE FORGOTTEN — I wrote this test expecting the
    opposite and it failed, which is how the gap was found.

    Proposals are content-addressed, so the SAME fact proposed from a second document DEDUPES and
    the second proposal's evidence is DISCARDED. `assertion_evidence` therefore records only the
    FIRST document to state a fact, and entity provenance does not fill the gap (`source_doc_id` is
    null on the accept path).

    CONSEQUENCE FOR REMOVAL: a fact two documents state IDENTICALLY looks sole-sourced, so removing
    the first source retracts it even though the second document still says it.

    NOT FIXED HERE because evidence rows are DERIVED from the event log — accumulating a second
    citation means appending an EVENT, not inserting a row. Recoverable in the meantime: the
    surviving document is still present, so re-ingesting it re-proposes the fact.

    THE DAY THAT IS FIXED, this test should fail. That is the point of writing it this way rather
    than not writing it.
    """
    _doc_with_fact(memory, "a.md", "Acme signed first.", "Acme", (0, 4))
    _doc_with_fact(memory, "b.md", "Acme signed again.", "Acme", (0, 4))

    rows = memory._store().query("SELECT DISTINCT doc_id FROM assertion_evidence")
    assert {r["doc_id"] for r in rows} == {"a.md"}, (
        "evidence now accumulates across documents — good. Update this test and the caveat in "
        "document_removal_preview, which both exist only because it did not.")

    preview = memory.document_removal_preview("a.md")
    assert preview["will_retract_count"] == 1     # the limitation, made visible
    assert "caveat" in preview, "the limitation is not disclosed to whoever presses the button"


def test_a_fact_two_documents_support_THROUGH_DIFFERENT_PROPOSALS_survives(memory):
    """The split DOES work when the two documents produce genuinely different proposals — a
    different key, a different type, a different relationship. That is the common case for real
    documents, which rarely phrase a fact identically.

    DELIBERATE-BREAK (applied, failed, restored): dropping the `docs == {doc_id}` test in
    `_facts_from_document` retracts the shared fact and fails this.
    """
    memory.ingest_document("a.md", "Acme signed first.", source="a.md")
    memory.ingest_document("b.md", "Acme signed again.", source="b.md")
    subject_docs = []
    for doc in ("a.md", "b.md"):
        c = memory._store().query(
            "SELECT chunk_id FROM document_chunk WHERE doc_id=?", (doc,))[0]["chunk_id"]
        subject_docs.append((doc, c))
    # One shared subject, cited from BOTH documents, via the store directly — the shape the log
    # would produce once evidence accumulation exists.
    s = memory._store()
    with s.write_lock():
        conn = s._conn
        for i, (doc, chunk) in enumerate(subject_docs):
            conn.execute(
                "INSERT INTO assertion_evidence (evidence_id, subject, chunk_id, doc_id, "
                "char_start, char_end, proposal_id) VALUES (?,?,?,?,?,?,?) "
                "ON CONFLICT(evidence_id) DO NOTHING",
                (f"ev{i}", "organization:Acme", chunk, doc, 0, 4, f"p{i}"))
        conn.commit()

    preview = memory.document_removal_preview("a.md")
    assert preview["will_retract_count"] == 0, "a fact both documents cite was listed for removal"
    assert "organization: Acme" in preview["will_keep"]


def test_the_preview_says_what_will_happen_before_it_happens(memory):
    """A destructive action whose scope is only visible afterwards is one users learn to fear
    rather than use — the same rule D13 applied to bulk accept: the set being acted on is visible
    and counted BEFORE the button is pressed."""
    _doc_with_fact(memory, "a.md", "Ashford engaged the firm.", "Ashford", (0, 7))
    preview = memory.document_removal_preview("a.md")
    assert preview["will_retract"] == ["organization: Ashford"]
    # ...and it CHANGED NOTHING.
    assert any((e.get("properties") or {}).get("name") == "Ashford"
               for e in memory._store().current_entities()), "the preview was not read-only"


def test_cascade_can_be_declined(memory):
    """"Forget the source, keep what I learned from it" is a legitimate thing to want — a document
    under a retention limit whose conclusions survive it."""
    _doc_with_fact(memory, "a.md", "Ashford engaged the firm.", "Ashford", (0, 7))
    out = memory.forget_document("a.md", cascade=False)
    assert out["retracted_count"] == 0
    assert any((e.get("properties") or {}).get("name") == "Ashford"
               for e in memory._store().current_entities())


def test_the_document_itself_is_gone_and_search_cannot_resurface_it(memory):
    """The point of removing a document is that it stops coming back. `redact` physically removes
    text, chunks and vectors — this asserts the composition still does."""
    _doc_with_fact(memory, "a.md", "Ashford engaged the firm on Tuesday.", "Ashford", (0, 7))
    memory.forget_document("a.md")
    ids = {d.get("doc_id") for d in (memory.list_documents().get("documents") or [])}
    assert "a.md" not in ids
    hits = memory.search("Ashford engaged the firm", top_k=5).get("passages") or []
    assert not any("Tuesday" in (p.get("text") or "") for p in hits), \
        "a removed document's text is still searchable"


def test_an_unparseable_subject_is_skipped_rather_than_guessed(memory):
    """`_parse_subject` returns None for anything it does not recognise. A subject we cannot parse
    is a fact we must not claim to be able to remove — silently mis-parsing one would retract the
    wrong thing."""
    assert S._parse_subject("no-colon-here") is None
    assert S._parse_subject("") is None
    assert S._parse_subject("organization:Acme") == {
        "target": "entity", "entity_type": "organization", "key": "Acme",
        "label": "organization: Acme"}
    assert S._parse_subject("works_for:Dana->Acme")["target"] == "relationship"


def test_removing_a_document_that_produced_nothing_is_not_an_error(memory):
    """A document nobody extracted from is the common case for a plain text note."""
    memory.ingest_document("plain.md", "Nothing structured here at all.", source="plain.md")
    out = memory.forget_document("plain.md")
    assert out["retracted_count"] == 0
    assert "plain.md" not in {d.get("doc_id")
                              for d in (memory.list_documents().get("documents") or [])}


def test_removal_rebuilds_the_projection_ONCE_not_once_per_fact(memory):
    """⚠️ THE FIRST REAL DELETION SAT ON "Removing…" FOR MINUTES.

    `_retract_entity` and `_retract_relationship` each take the write lock and then run a FULL
    `rebuild_from_log()`. Correct for one deliberate retract; catastrophic in a loop — a document
    with 50 cited facts meant 50 complete rebuilds of the entire log.

    The rebuild is IDEMPOTENT, so running it once after N scrubs leaves exactly the state N
    sequential rebuilds would. MEASURED after the fix: 40 facts removed in 0.25 s with 2 rebuilds
    (one for the cascade, one inside redaction) instead of 40.

    Asserts a BOUND, not an exact count: redaction legitimately rebuilds too, and pinning the exact
    number would make this test fail on an unrelated change to redaction rather than on the
    regression it exists to catch.

    DELIBERATE-BREAK (applied, failed, restored): reverting the cascade to call `_retract_entity`
    per fact reports one rebuild per fact and fails this.
    """
    memory.ingest_document("many.md", " ".join(f"Org{i} signed." for i in range(12)),
                           source="many.md")
    chunk = memory._store().query(
        "SELECT chunk_id FROM document_chunk WHERE doc_id=?", ("many.md",))[0]["chunk_id"]
    for i in range(12):
        memory.propose("document_extraction",
                       {"kind": "entity", "entity_type": "organization",
                        "entity_key": f"Org{i}", "properties": {"name": f"Org{i}"}},
                       evidence=[{"chunk_id": chunk, "doc_id": "many.md",
                                  "char_start": 0, "char_end": 4}],
                       confidence=0.99)

    proj = memory._projector()
    original, calls = proj.rebuild_from_log, []

    def counted(*a, **k):
        calls.append(1)
        return original(*a, **k)

    proj.rebuild_from_log = counted
    try:
        out = memory.forget_document("many.md")
    finally:
        proj.rebuild_from_log = original

    assert out["retracted_count"] == 12
    assert len(calls) <= 3, (
        f"{len(calls)} full rebuilds for 12 facts — the cascade is rebuilding per fact again")
    assert not memory._store().current_entities(), "the facts were not actually removed"


def test_schema_and_identity_decisions_are_not_offered_for_retraction(memory):
    """⚠️ A REAL REMOVAL PREVIEW OFFERED TO RETRACT `extend: organization:concerns`.

    `proposals.subject_of` writes some subjects with a KIND PREFIX — `extend:`, `merge:`, `alias:`
    — because they are schema and identity DECISIONS, not facts about the world. `_parse_subject`
    split on the first colon and read `extend:organization:concerns` as an ENTITY of type "extend"
    with key "organization:concerns": a thing that does not exist, so the retract would fail and be
    reported as an error on a removal the user had already confirmed.

    They are also not retractable in principle. Accepting a schema extension GREW the topology, and
    the graph is additive-only — un-extending is not an operation.

    DELIBERATE-BREAK (applied, failed, restored): removing the `_NON_FACT_SUBJECT_PREFIXES` guard
    parses them as entities and fails this.
    """
    for subject in ("extend:organization:concerns", "merge:organization:Acme",
                    "alias:person:JS", "drift:project:status"):
        assert S._parse_subject(subject) is None, f"{subject} was offered as a retractable fact"
    # ...and an ordinary entity of a type that merely STARTS with a safe word still parses.
    assert S._parse_subject("extension_point:Foo") is not None


def test_removing_a_document_also_clears_its_PENDING_PROPOSALS(memory):
    """⚠️ MISSING THIS MADE REMOVAL LOOK BROKEN, and it took a real session to see why.

    Retracting facts and redacting text left the REVIEW QUEUE untouched. A memory that had been
    "cleared" still held hundreds of rows citing documents that no longer existed — and, worse,
    rows produced by an OLDER build. A user re-uploaded after a fix that stopped the spotter proposing
    composite-key types, and the queue still offered `implementation:Deliverables`, which then
    failed on accept with "needs identifying properties". The bug was fixed; its output was not.

    REJECTED, not deleted: the log is append-only and "dropped because its source was removed" is a
    better record than a row that silently vanishes. Only PENDING ones — an accepted proposal
    already became a fact, and the cascade handles facts.

    DELIBERATE-BREAK (applied, failed, restored): removing the rejection loop leaves the proposal
    pending and fails this.
    """
    memory.ingest_document("a.md", "Ashford engaged the firm.", source="a.md")
    chunk = memory._store().query(
        "SELECT chunk_id FROM document_chunk WHERE doc_id=?", ("a.md",))[0]["chunk_id"]
    memory.propose("document_extraction",
                   {"kind": "entity", "entity_type": "organization", "entity_key": "Ashford",
                    "properties": {"name": "Ashford"}},
                   evidence=[{"chunk_id": chunk, "doc_id": "a.md",
                              "char_start": 0, "char_end": 7}],
                   confidence=0.4)          # below any bar: stays pending
    assert len(memory.list_proposals().get("proposals", [])) == 1

    out = memory.forget_document("a.md")
    assert out["proposals_dropped"] == 1
    assert memory.list_proposals().get("proposals", []) == [], \
        "the queue still offers proposals citing a document that no longer exists"


def test_a_proposal_from_ANOTHER_document_is_left_alone(memory):
    """Removal is scoped to one document. Dropping a queue row that cites a different source would
    silently discard work the user had not asked to lose."""
    for doc, name in (("a.md", "Ashford"), ("b.md", "Ridgeline")):
        memory.ingest_document(doc, f"{name} engaged the firm.", source=doc)
        chunk = memory._store().query(
            "SELECT chunk_id FROM document_chunk WHERE doc_id=?", (doc,))[0]["chunk_id"]
        memory.propose("document_extraction",
                       {"kind": "entity", "entity_type": "organization", "entity_key": name,
                        "properties": {"name": name}},
                       evidence=[{"chunk_id": chunk, "doc_id": doc,
                                  "char_start": 0, "char_end": len(name)}],
                       confidence=0.4)
    memory.forget_document("a.md")
    left = memory.list_proposals().get("proposals", [])
    assert len(left) == 1
    assert (left[0].get("change") or {}).get("entity_key") == "Ridgeline"
