"""Task 8 — surfacing page/heading on search passages.

Task 7 persisted `page` and `heading_path` on `document_chunk` rows (structure-aware chunking).
This is where those columns reach the caller: `search()` passages already carry citation fields
from Plan 2 (`doc_id`, `document_version_id`, `chunk_id`, `char_start`, `char_end`, `cited`), and
the established rule there is that the fields are ALWAYS PRESENT, `None` when unknown — never
omitted, so a consumer never has to guess whether a missing key means "no heading" or "this build
does not report headings". `page`/`heading_path` follow the exact same contract.

Runs on the EMBEDDED backend, mirroring tests/test_citation_search.py.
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
    P.create_profile("vault")
    P.set_active_profile("vault")
    srv._reset_backend()
    yield srv
    srv._reset_backend()


def test_a_cited_passage_reports_where_in_the_document_it_came_from(S, tmp_path):
    p = tmp_path / "arch.md"
    p.write_text("# Architecture\n\nThe datastore is PostgreSQL and it matters.\n")
    S.ingest_file(str(p))
    passage = S.search("datastore", top_k=1)["passages"][0]
    assert passage["cited"] is True
    assert "Architecture" in (passage.get("heading_path") or "")


def test_the_fields_are_always_present_even_when_empty(S):
    """Same contract as `cited`: a consumer must never have to guess whether a missing key means
    'no heading' or 'this build does not report headings'."""
    S.ingest_document(doc_id="plain", text="Prose with no structure whatsoever.", source="n")
    for p in S.search("prose", top_k=3)["passages"]:
        assert "page" in p and "heading_path" in p
