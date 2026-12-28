"""Task 7 — a chunk remembers WHERE IN ITS SOURCE it came from.

A citation that can only say "characters 4180-5230" is a citation nobody can act on. `page` and
`heading_path` are what let it say "page 4, Architecture > Retention" instead — and they are
STRUCTURAL, read off the document's own headings and pagination, never generated, because the
engine has no LLM and a generated label would be a claim the source never made.

The second test is the one with teeth. A plain-text document HAS no page and no heading, and the
tempting fix — a placeholder, an empty string, a "page 1" — would make every citation on it assert
structure its source never had. Absent is the honest answer, so both columns are NULLABLE and
neither is backfilled.

Runs on the EMBEDDED backend through the real server write path, like tests/test_ingest_file.py.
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
    P.create_profile("chunkmeta")
    P.set_active_profile("chunkmeta")
    srv._reset_backend()
    yield srv
    srv._reset_backend()


def test_chunks_carry_the_page_and_heading_they_came_from(S, tmp_path):
    p = tmp_path / "doc.md"
    p.write_text("# Architecture\n\nThe datastore is PostgreSQL.\n\n"
                 "# Retention\n\nRecords are kept ninety days.\n")
    S.ingest_file(str(p))
    rows = S._store().document_chunks_all()
    by_heading = {r.get("heading_path"): r["text"] for r in rows}
    assert any(h and "Architecture" in h for h in by_heading)
    hit = [t for h, t in by_heading.items() if h and "Architecture" in h][0]
    assert "PostgreSQL" in hit


def test_metadata_is_absent_not_invented_for_structureless_documents(S):
    """A plain-text document has no page or heading. Writing a placeholder would make a
    citation claim structure the source never had."""
    S.ingest_document(doc_id="plain", text="Just prose, no headings at all.", source="n")
    rows = [r for r in S._store().document_chunks_all() if r["doc_id"] == "plain"]
    assert rows
    for r in rows:
        assert r.get("page") is None
        assert r.get("heading_path") in (None, "")


def test_heading_path_names_the_ancestors_not_just_the_leaf(S, tmp_path):
    """"Retention" alone is ambiguous across a document that retains several different things.
    The path is what disambiguates it, so a nested heading carries its lower-level ancestors."""
    p = tmp_path / "nested.md"
    p.write_text("# Architecture\n\nOverview of the system.\n\n"
                 "## Retention\n\nRecords are kept ninety days.\n\n"
                 "# Operations\n\nOn-call rotates weekly.\n")
    S.ingest_file(str(p))
    paths = {r.get("heading_path") for r in S._store().document_chunks_all()}
    assert "Architecture > Retention" in paths
    assert "Architecture" in paths
    # A sibling top-level heading is NOT nested under the previous one.
    assert "Operations" in paths


def test_a_chunk_never_straddles_two_headings(S, tmp_path):
    """The reason the metadata can be a single value at all: structure-aware chunking means one
    chunk belongs to exactly one section, so `heading_path` is not a lie by averaging."""
    p = tmp_path / "split.md"
    p.write_text("# Alpha\n\nThe alpha fact.\n\n# Beta\n\nThe beta fact.\n")
    S.ingest_file(str(p))
    rows = S._store().document_chunks_all()
    for r in rows:
        if r.get("heading_path") == "Alpha":
            assert "beta fact" not in r["text"]
        if r.get("heading_path") == "Beta":
            assert "alpha fact" not in r["text"]


def test_page_and_heading_survive_a_rebuild_from_the_log(S, tmp_path):
    """Authority: no durable row may exist that a rebuild cannot reconstruct. If these columns
    were written by a one-time INSERT on the write path they would look right today and vanish at
    the next rebuild, taking every citation's "where" with them."""
    p = tmp_path / "rebuild.md"
    p.write_text("# Architecture\n\nThe datastore is PostgreSQL.\n\n"
                 "## Retention\n\nRecords are kept ninety days.\n")
    S.ingest_file(str(p))
    before = S._store().document_chunks_all()
    assert any(r.get("heading_path") for r in before), "nothing to prove without a heading"
    with S._store().write_lock():
        S._projector().rebuild_from_log()
    assert S._store().document_chunks_all() == before
