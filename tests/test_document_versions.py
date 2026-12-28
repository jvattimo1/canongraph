"""Task 4 — document versions and persisted chunks, DERIVED on replay.

Until now a document's chunk boundaries were ephemeral: `_prepare_documents` re-ran
`chunk_text(document.text)` on every projection, so nothing durable existed for a citation to
point AT. A re-parse that shifted a boundary silently repointed every later citation at
different text — in a product whose whole claim is that a search result resolves to the exact
span it came from.

This pins the fix's two load-bearing properties:
  * the rows EXIST (a version per ingest, chunks per version), and
  * they are DERIVED FROM THE LOG — a full `rebuild_from_log()` reconstructs them byte-for-byte.
The second is the one that matters: a row written by a one-time INSERT on the write path would
look identical today and VANISH on the next rebuild, taking every citation with it.

Runs on the EMBEDDED backend (profile wiring, zero external services), mirroring
tests/test_enum_value_warnings.py.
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
    P.create_profile("vault", )
    P.set_active_profile("vault")
    srv._reset_backend()
    yield srv
    srv._reset_backend()


def test_legacy_text_ingest_creates_a_version_and_chunks(S):
    S.ingest_document(doc_id="d1", text="alpha beta gamma", source="note")
    v = S._store().document_versions("d1")
    assert len(v) == 1 and v[0]["asset_id"] is None       # direct text: no asset
    assert S._store().document_chunks(v[0]["document_version_id"])


def test_response_is_byte_identical_without_new_fields(S):
    """The compatibility contract. Every existing caller must see today's shape."""
    assert sorted(S.ingest_document(doc_id="d2", text="hi")) == ["chunks_indexed", "doc_id"]


def test_rows_are_derived_from_events_not_one_time_sql(S):
    """Authority: no durable row may exist that a rebuild cannot reconstruct. If these rows were
    written by direct INSERT rather than derived on replay, a rebuild would silently lose them."""
    S.ingest_document(doc_id="d3", text="alpha beta")
    before = S._store().document_chunks_all()
    with S._store().write_lock():
        S._projector().rebuild_from_log()
    assert S._store().document_chunks_all() == before


# ── beyond the three above: the properties Task 5's citations will lean on ────────────────────

def test_reingest_creates_a_new_version_and_keeps_the_old_chunks(S):
    """A re-ingest is a NEW version, not an overwrite. The prior version's chunks SURVIVE, so a
    citation written against v1 still resolves to the text it was actually made from — the whole
    reason chunk ids are content-addressed rather than positional."""
    S.ingest_document(doc_id="d4", text="original wording here.")
    S.ingest_document(doc_id="d4", text="revised wording here, at greater length.")
    versions = S._store().document_versions("d4")
    assert [v["ordinal"] for v in versions] == [1, 2]
    v1_chunks = S._store().document_chunks(versions[0]["document_version_id"])
    v2_chunks = S._store().document_chunks(versions[1]["document_version_id"])
    assert [c["text"] for c in v1_chunks] == ["original wording here."]
    assert [c["text"] for c in v2_chunks] == ["revised wording here, at greater length."]
    # Content-addressed ids: same position, different text -> different id.
    assert v1_chunks[0]["chunk_id"] != v2_chunks[0]["chunk_id"]


def test_persisted_chunks_are_what_the_projection_indexes(S):
    """Step 4: the Projector reads the PERSISTED chunk rows instead of re-chunking `document.text`.
    If it still re-chunked, this would pass vacuously — so drive it through the real projector and
    compare against the persisted set, which is the only thing a citation can point at."""
    text = "First sentence. Second sentence. Third sentence."
    S.ingest_document(doc_id="d5", text=text)
    v = S._store().document_versions("d5")[-1]
    persisted = [c["text"] for c in S._store().document_chunks(v["document_version_id"])]
    prepared = {d["doc_id"]: d["chunks"] for d in S._projector()._prepare_documents()}
    assert prepared["d5"] == persisted


def test_persisted_chunks_carry_offsets_that_resolve_against_the_document_text(S):
    """Task 4b: the citation primitive, end to end through the real write path.

    `document.text[char_start:char_end] == chunk.text` is the whole promise — a passage traces to
    the exact span of source it came from. Asserted against the STORED document body and the
    STORED chunk rows (not against the chunker in isolation), because that is the pair a citation
    actually resolves, and a payload that lost or shifted the offsets on the way to the row would
    pass a chunker-only test.

    The doubled spaces are load-bearing: under the old text-transforming chunker they were
    normalized away and NO chunk — chunk 0 included — appeared verbatim in the source."""
    text = ("Chunk offsets  point back.   The source keeps its spacing.  "
            "A citation highlights this exact range. " * 30)
    S.ingest_document(doc_id="d7", text=text)
    v = S._store().document_versions("d7")[-1]
    rows = S._store().document_chunks(v["document_version_id"])
    stored_text = S._store().get_document("d7")["text"]
    assert len(rows) > 1                                   # multi-chunk: seams are exercised
    for r in rows:
        assert r["char_start"] is not None and r["char_end"] is not None
        assert stored_text[r["char_start"]:r["char_end"]] == r["text"]


def test_offsets_survive_a_rebuild_from_the_log(S):
    """Offsets are DERIVED like every other column on these rows: they are read back off the
    events, never recomputed. If a rebuild re-chunked, boundaries would move and every citation
    made against the old ones would silently repoint."""
    S.ingest_document(doc_id="d8", text="First sentence here.  Second sentence here.")
    before = S._store().document_chunks_all()
    with S._store().write_lock():
        S._projector().rebuild_from_log()
    assert S._store().document_chunks_all() == before
    assert all(r["char_start"] is not None for r in before)


def test_a_chunk_event_without_offsets_still_appends_and_materializes_as_null(S):
    """Offsets are ADDITIVE. Every chunk event written before the chunker became span-selecting
    lacks them, and so does a log segment synced from a peer still on the old version — those
    must keep replaying, not hard-fail, or a schema addition would strand existing history.

    NULL, deliberately not a backfilled guess: there is no offset pair that is TRUE of a chunk the
    old chunker produced (it rejoined and re-spaced the text), so a computed one would aim a
    citation at a span that is not the text the row holds. 'Unknown' is the honest value."""
    store = S._store()
    with store.write_lock():
        store.append_events([
            {"kind": "document_version_created",
             "payload": {"document_version_id": "dv-legacy", "doc_id": "d9", "ordinal": 1,
                         "asset_id": None, "content_sha256": "0" * 64, "source": None}},
            {"kind": "chunk_set_created",
             "payload": {"document_version_id": "dv-legacy", "doc_id": "d9",
                         "chunks": [{"chunk_id": "ck-legacy", "index": 0,
                                     "text": "no offsets here"}]}},
        ])
        S._projector().rebuild_from_log()
    rows = store.document_chunks("dv-legacy")
    assert [r["text"] for r in rows] == ["no offsets here"]
    assert rows[0]["char_start"] is None and rows[0]["char_end"] is None


def test_a_malformed_offset_pair_is_rejected_before_it_reaches_the_log(S):
    """Absent offsets are tolerated; NONSENSICAL ones are not. An end before its start would
    append cleanly and then hand a citation a range that highlights nothing — and the log is the
    source of truth, so it must never be able to express that."""
    store = S._store()
    with store.write_lock():
        with pytest.raises(ValueError):
            store.append_events([
                {"kind": "chunk_set_created",
                 "payload": {"document_version_id": "dv-bad", "doc_id": "d10",
                             "chunks": [{"chunk_id": "ck-bad", "index": 0, "text": "x",
                                         "char_start": 9, "char_end": 4}]}},
            ])


def test_redaction_purges_the_version_and_chunk_rows_too(S):
    """Redaction is a PHYSICAL purge for privacy. Persisting chunk text in its own events would
    have quietly re-created the leak redact_document exists to close, so the chunk events are
    purged with the document's and the derived rows disappear on the rebuild that follows."""
    S.ingest_document(doc_id="d6", text="secret alpha content")
    S.redact(doc_id="d6")
    assert S._store().document_versions("d6") == []
    assert S._store().document_chunks_all() == []
    assert not any("secret alpha content" in str(e["payload"])
                   for e in S._store().read_events())
