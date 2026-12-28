"""Task 5 — citation-aware search: the payoff of the vault work.

CanonGraph's central product claim is that a search result can be traced to the EXACT span of
text it came from. Tasks 4/4b built the machinery (a span-selecting chunker; `document_chunk`
rows that persist `char_start`/`char_end`); this is where it reaches the caller.

The test that matters is `test_citation_resolves_to_the_quoted_text`: it asserts the citation is
TRUE, not merely present. A response that carries the fields but points them a few characters off
is worse than one that carries nothing, because the entire value of a citation is that it can be
trusted — so the checks here slice the document body and compare, rather than checking key
presence.

`test_offsets_are_not_shifted_by_whitespace_normalization` is the guard against the silent
failure mode. The offsets are computed against whatever string the chunker was handed; the
citation is indexed into whatever `get_document` returns. If ANY normalization sits between those
two points, every citation is quietly wrong by a few characters — and clean single-line fixtures
line up by luck and never notice.

Runs on the EMBEDDED backend (profile wiring, zero external services), mirroring
tests/test_document_versions.py.
"""
import pytest


@pytest.fixture()
def S(tmp_path, monkeypatch):
    """An isolated embedded profile driving the real server write + search path."""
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


def test_passages_carry_citation_fields(S):
    S.ingest_document(doc_id="arch", text="the datastore is PostgreSQL", source="arch.pdf")
    p = S.search("datastore", top_k=1)["passages"][0]
    for field in ("doc_id", "document_version_id", "chunk_id", "char_start", "char_end"):
        assert field in p, field
    assert p["text"][0:] and p["char_end"] > p["char_start"]


def test_citation_resolves_to_the_quoted_text(S):
    """The product's central claim, asserted: the span a citation names must actually contain
    the passage it was returned with."""
    S.ingest_document(doc_id="arch", text="alpha. the datastore is PostgreSQL. omega.")
    p = S.search("datastore", top_k=1)["passages"][0]
    full = S.get_document("arch")["text"]
    assert full[p["char_start"]:p["char_end"]] == p["text"]


# ── the failure the clean fixtures above cannot see ──────────────────────────────────────────

def test_offsets_are_not_shifted_by_whitespace_normalization(S):
    """THE integration risk, made loud.

    Both tests above use clean single-line strings — no leading whitespace, no doubled spaces —
    so an offset computed against a normalized copy of the text would still land on the right
    characters BY LUCK and the suite would report a working feature. This document is built to
    break that luck: leading whitespace shifts every offset, trailing whitespace moves the end,
    and internal double spaces shift everything after them. If `ingest_document` ever strips or
    re-spaces the text on one side of the store and not the other, the slice below stops matching.
    """
    text = "   alpha.   the datastore is PostgreSQL.   omega.  "
    S.ingest_document(doc_id="ws", text=text)
    full = S.get_document("ws")["text"]
    assert full == text                       # stored verbatim: nothing normalized on the way in
    p = S.search("datastore", top_k=1)["passages"][0]
    assert p["cited"] is True
    assert full[p["char_start"]:p["char_end"]] == p["text"]
    assert p["char_start"] > 0                # the leading whitespace is NOT part of the chunk


def test_every_passage_of_a_multi_chunk_document_resolves(S):
    """One passage resolving proves little — chunk 0 starts at 0 in most documents. Cite a whole
    multi-chunk document and check every returned span, so a citation that is right only at the
    first boundary fails here."""
    text = ("The datastore is PostgreSQL.  Deployments run nightly.   "
            "Retention is ninety days. " * 40)
    S.ingest_document(doc_id="big", text=text)
    full = S.get_document("big")["text"]
    passages = S.search("datastore retention deployments", top_k=10)["passages"]
    assert len({p["chunk_id"] for p in passages}) > 1     # genuinely multi-chunk
    for p in passages:
        assert p["cited"] is True
        assert full[p["char_start"]:p["char_end"]] == p["text"]


def test_a_truncated_passage_cites_only_what_it_returned(S, monkeypatch):
    """Passage text is capped (here 900 chars; s5: the real cap is now PASSAGE_CHARS) but a chunk may be longer. The citation must name the
    span of the text the caller is HOLDING — a `char_end` at the chunk's true end would name text
    that was never returned, and `full[start:end] == p["text"]` would be false."""
    text = "The datastore is PostgreSQL. " + ("Filler sentence for length. " * 60)
    S.ingest_document(doc_id="long", text=text)
    monkeypatch.setattr(S, "PASSAGE_CHARS", 900)
    full = S.get_document("long")["text"]
    p = S.search("datastore", top_k=1)["passages"][0]
    assert len(p["text"]) == 900                          # actually truncated
    assert p["char_end"] - p["char_start"] == 900
    assert full[p["char_start"]:p["char_end"]] == p["text"]


def test_reingest_cites_the_new_body_not_the_old_version(S):
    """A re-ingest is a new version. The passage returned is the CURRENT body's, so the citation
    must resolve against the current body — the old version's rows survive (a citation made
    against them still resolves) but must never be attached to a live passage."""
    S.ingest_document(doc_id="d", text="alpha. the datastore is MySQL. omega.")
    S.ingest_document(doc_id="d", text="prefix prefix prefix. the datastore is PostgreSQL. tail.")
    p = S.search("datastore", top_k=1)["passages"][0]
    full = S.get_document("d")["text"]
    assert "PostgreSQL" in p["text"]
    assert full[p["char_start"]:p["char_end"]] == p["text"]
    versions = S._store().document_versions("d")
    assert p["document_version_id"] == versions[-1]["document_version_id"]


# ── the two coverage realities: degrade, never fail ──────────────────────────────────────────

def test_a_document_with_no_persisted_chunks_still_searches(S):
    """Only `ingest_document` persists boundaries. A bare `document` event — a batched `ingest`,
    a team-sync import, the CLI — has none, and the projector falls back to re-chunking it. Such a
    passage must still come back, with its citation HONESTLY absent rather than invented."""
    S.ingest([{"kind": "document",
               "payload": {"doc_id": "bare", "text": "alpha. the datastore is PostgreSQL."}}])
    assert S._store().document_versions("bare") == []
    p = S.search("datastore", top_k=1)["passages"][0]
    assert "PostgreSQL" in p["text"]                      # searchable, unaffected
    assert p["doc_id"] == "bare"
    assert p["cited"] is False
    assert (p["char_start"], p["char_end"]) == (None, None)
    assert (p["document_version_id"], p["chunk_id"]) == (None, None)


def test_a_chunk_row_without_offsets_is_uncited_not_crashed(S):
    """Offsets are NULLABLE and were deliberately NOT backfilled: no offset pair is true of a row
    the old transforming chunker produced (see log_base migration v11). A passage from such a row
    must return, cite its chunk IDENTITY (which is known), and report no span — never a guess, and
    never an exception."""
    S.ingest_document(doc_id="legacy", text="alpha. the datastore is PostgreSQL. omega.")
    store = S._store()
    v = store.document_versions("legacy")[-1]
    rows = store.document_chunks(v["document_version_id"])
    # Simulate the pre-v11 shape: same chunk set, offsets absent from the payload.
    with store.write_lock():
        store.append_events([
            {"kind": "chunk_set_created",
             "payload": {"document_version_id": v["document_version_id"], "doc_id": "legacy",
                         "chunks": [{"chunk_id": r["chunk_id"], "index": r["chunk_index"],
                                     "text": r["text"]} for r in rows]}}])
        store.apply_incremental()
    assert store.document_chunks(v["document_version_id"])[0]["char_start"] is None
    p = S.search("datastore", top_k=1)["passages"][0]
    assert "PostgreSQL" in p["text"]
    assert p["cited"] is False
    assert (p["char_start"], p["char_end"]) == (None, None)
    assert p["chunk_id"] == rows[0]["chunk_id"]           # identity IS known; only the span isn't
    assert p["document_version_id"] == v["document_version_id"]


def test_citation_is_absent_when_the_body_moved_out_from_under_the_rows(S):
    """The guard that makes `cited` mean something. A bare `document` event can replace the body
    WITHOUT writing a companion version, leaving the previous version's rows describing text the
    document no longer contains — the projector re-chunks (its `content_sha256` check fails) and
    a naive citation would hand back the stale version's offsets against the new body."""
    S.ingest_document(doc_id="moved", text="alpha. the datastore is PostgreSQL. omega.")
    S.ingest([{"kind": "document",
               "payload": {"doc_id": "moved",
                           "text": "a much longer preamble here. the datastore is PostgreSQL."}}])
    full = S.get_document("moved")["text"]
    p = S.search("datastore", top_k=1)["passages"][0]
    assert p["text"] in full                              # the passage itself is still honest
    assert p["cited"] is False
    assert (p["char_start"], p["char_end"]) == (None, None)
    # Not even the IDENTITY may be borrowed: the surviving row describes different text, so
    # attaching its chunk_id here would label this passage as something it is not.
    assert (p["document_version_id"], p["chunk_id"]) == (None, None)


def test_existing_passage_shape_is_preserved(S):
    """Additive, not a restructuring: every key today's callers read is still there."""
    S.ingest_document(doc_id="shape", text="the datastore is PostgreSQL", source="arch.pdf")
    p = S.search("datastore", top_k=1)["passages"][0]
    for field in ("text", "score", "source", "mentions", "age_days"):
        assert field in p, field
    assert p["source"] == "arch.pdf"
