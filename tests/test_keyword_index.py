"""Conformance for the lexical keyword index (#12 hybrid retrieval), parametrized across
BOTH log-store backends: SQLite FTS5 (embedded) and Postgres tsvector/GIN (server).

The keyword index is a rebuildable projection stored in the log-store DB. It holds one row
per chunk keyed by the VAULT chunk id (Phase 1: one namespace shared with vectors, mentions
and citations), so its ranking fuses with the vector ranking by chunk_id. index_chunks() fully REPLACES the
index (mirroring the graph's all-or-nothing chunk handling); keyword_search() returns
rank-ordered rows or [] when nothing matches / nothing indexed."""

import pytest

from canongraph.vault.ids import fallback_chunk_id


def _docs(*pairs):
    """(doc_id, [chunk, ...]) -> the index_chunks() document shape."""
    return [{"doc_id": d, "source": f"{d}.txt", "chunks": chunks} for d, chunks in pairs]


def test_keyword_search_empty_index_returns_empty(log_store):
    assert log_store.keyword_search("anything", 5) == []


def test_keyword_search_finds_rare_token(log_store):
    log_store.index_chunks(_docs(
        ("bluefin", ["Project Bluefin migrates the legacy billing platform."]),
        ("espresso", ["Espresso is a concentrated coffee brewed under high pressure."]),
    ))
    rows = log_store.keyword_search("Project Bluefin", 5)
    assert rows and rows[0]["doc_id"] == "bluefin"
    assert rows[0]["chunk_id"] == fallback_chunk_id(
        "bluefin", 0, "Project Bluefin migrates the legacy billing platform.")
    assert rows[0]["source"] == "bluefin.txt"


def test_keyword_search_or_semantics_partial_match(log_store):
    """A query token the target lacks must not sink the match: OR semantics still surfaces the
    doc on its other rare tokens (the doc says 'third quarter', not 'Q3')."""
    log_store.index_chunks(_docs(
        ("acme", ["Acme Corporation reported third quarter revenue of 47 million dollars."]),
        ("glacier", ["Glaciers are large bodies of ice that form where snow accumulates."]),
    ))
    rows = log_store.keyword_search("Acme Corporation Q3 revenue", 5)
    assert rows and rows[0]["doc_id"] == "acme"


def test_keyword_search_handles_punctuation_tokens(log_store):
    """Punctuation-bearing rare tokens (hyphenated ids) must not break the query parser."""
    log_store.index_chunks(_docs(
        ("ticket", ["Incident ticket 4471 hit us-east-2; postmortem filed under CR-8890."]),
        ("violin", ["The violin is a wooden string instrument played with a bow."]),
    ))
    for q in ("ticket 4471", "CR-8890 change request", "us-east-2 outage postmortem"):
        rows = log_store.keyword_search(q, 5)
        assert rows and rows[0]["doc_id"] == "ticket", q


def test_index_chunks_replaces_prior_content(log_store):
    log_store.index_chunks(_docs(("a", ["alpha content here"]), ("b", ["beta content here"])))
    assert log_store.keyword_search("alpha", 5)
    # Re-index with only b: a's chunk must be gone (full replace, like a graph rebuild).
    log_store.index_chunks(_docs(("b", ["beta content here"])))
    assert log_store.keyword_search("alpha", 5) == []
    assert log_store.keyword_search("beta", 5)


def test_index_chunks_without_ids_assigns_content_addressed_fallback_ids(log_store):
    """A prepared document that carries no `chunk_ids` still lands in the ONE chunk namespace
    (`chunk:docver:<doc>:v0:…`), never the retired positional `{doc_id}#c{i}` form."""
    log_store.index_chunks(_docs(("multi", ["first chunk about cats", "second chunk about dogs"])))
    cats = log_store.keyword_search("cats", 5)
    dogs = log_store.keyword_search("dogs", 5)
    assert cats[0]["chunk_id"] == fallback_chunk_id("multi", 0, "first chunk about cats")
    assert dogs[0]["chunk_id"] == fallback_chunk_id("multi", 1, "second chunk about dogs")


def test_index_chunks_uses_the_supplied_vault_chunk_ids_and_metadata(log_store):
    """The projector hands over the persisted chunk ids + page/heading_path; the index must key
    on exactly those ids (so a keyword hit joins mentions and citations) and carry the metadata."""
    docs = [{"doc_id": "spec", "source": "spec.pdf", "chunks": ["retention is ninety days"],
             "chunk_ids": ["chunk:docver:spec:v1:000000:abcdefabcdef"],
             "chunk_meta": [{"page": 4, "heading_path": "Architecture > Retention"}]}]
    log_store.index_chunks(docs)
    row = log_store.keyword_search("retention", 5)[0]
    assert row["chunk_id"] == "chunk:docver:spec:v1:000000:abcdefabcdef"
    if "heading_path" in row:            # SQLite FTS carries it; Postgres' tsvector table doesn't
        assert row["page"] == 4 and row["heading_path"] == "Architecture > Retention"
