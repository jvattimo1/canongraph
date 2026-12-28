"""S2 — token stat in the viewer data layer: the honest MEMORY (`corpus_tokens`) baseline in
`read_view_data` and the RECALLED (`recalled_tokens`) figure in `search_memory`. Additive only: these are NEW fields
alongside the existing snapshot/search-response shape — see tests/test_viewer.py and
tests/test_viewer_live.py for the existing-field assertions.

Both numbers come from the SAME ~4-chars/token estimate (`_est_tokens`, the same rule of thumb
scripts/benchmark_recall.py etc. already use for token-savings reporting elsewhere in this repo),
so the "~N× lighter" ratio the app shows is an honest, consistently-estimated relative comparison —
never a claim of an exact tokenizer count.
"""
import os

import pytest


@pytest.fixture()
def home(monkeypatch, tmp_path):
    """Isolated CANONGRAPH_HOME with ambient CG_* cleared (same pattern as test_viewer.py)."""
    monkeypatch.setenv("CANONGRAPH_HOME", str(tmp_path))
    for var in ("CG_TOPOLOGY", "CG_DATA_DIR", "CG_BACKEND", "CANONGRAPH_PROFILE"):
        monkeypatch.delenv(var, raising=False)
    return str(tmp_path)


def _open_log(resolved):
    from canongraph.backends.sqlite_log_store import SqliteLogStore
    from canongraph.topology import load_topology
    t = load_topology(resolved.topology_path)
    log = SqliteLogStore(
        os.path.join(resolved.data_dir, "log.sqlite"),
        resolution=t.resolution_map(),
        entity_types=[e.key for e in t.entities],
        relationships={r.key: (r.from_, r.to) for r in t.relationships})
    log.init_schema()
    return log


def _seed_token_corpus():
    """Create the 'default' profile and seed two documents with KNOWN text so `corpus_tokens`'
    arithmetic is checkable exactly, plus a chunk whose FULL text is well over the 200-char
    snippet cutoff (SNIPPET_CHARS) so `recalled_tokens` can be asserted to reflect the full
    chunk text, not the truncated display snippet."""
    from canongraph import profile as P

    P.create_profile("default", topology_src="topologies/buyout-pe.yaml")
    resolved = P.resolve_profile()

    doc1_text = "Acme widget factory in NYC. " * 10                    # 290 chars
    doc2_text = ("Globex operates a large widget factory near Berlin "
                 "producing advanced components for export markets. ") * 3   # > 200 chars

    log = _open_log(resolved)
    log.append_events([
        {"kind": "entity", "entity_type": "company", "entity_key": "Acme",
         "payload": {"properties": {"name": "Acme"}}},
        {"kind": "document", "entity_type": None, "entity_key": None,
         "payload": {"doc_id": "doc-1", "source": "memo.txt", "text": doc1_text, "links": []}},
        {"kind": "document", "entity_type": None, "entity_key": None,
         "payload": {"doc_id": "doc-2", "source": "notes.txt", "text": doc2_text, "links": []}},
    ])
    log.replay()
    log.index_chunks([
        {"doc_id": "doc-1", "source": "memo.txt", "chunks": [doc1_text]},
        {"doc_id": "doc-2", "source": "notes.txt", "chunks": [doc2_text]},
    ])
    log.close()
    return resolved, doc1_text, doc2_text


# --------------------------------------------------------------------------- corpus_tokens (Y)


def test_corpus_tokens_matches_real_arithmetic(home):
    from canongraph.viewer import _est_tokens, read_view_data
    resolved, doc1_text, doc2_text = _seed_token_corpus()

    data = read_view_data(resolved)

    expected = _est_tokens(doc1_text) + _est_tokens(doc2_text)
    assert data["corpus_tokens"] == expected
    assert data["corpus_tokens"] > 0
    # sanity: the estimate really is ~4 chars/token, not some other constant
    assert data["corpus_tokens"] == round(len(doc1_text) / 4) + round(len(doc2_text) / 4)


def test_corpus_tokens_zero_for_empty_memory(home):
    from canongraph import profile as P
    from canongraph.viewer import read_view_data

    P.create_profile("default", topology_src="topologies/buyout-pe.yaml")
    resolved = P.resolve_profile()
    data = read_view_data(resolved)
    assert data["corpus_tokens"] == 0


def test_corpus_tokens_is_additive_not_replacing_existing_fields(home):
    """Adding corpus_tokens must not disturb the trimmed SF-1 snapshot shape (nodes/edges,
    types, head, time_range, recent, profile, backend all still present)."""
    from canongraph.viewer import read_view_data
    resolved, _doc1, _doc2 = _seed_token_corpus()
    data = read_view_data(resolved)
    for key in ("profile", "backend", "recent", "graph", "types", "head", "time_range"):
        assert key in data
    assert "corpus_tokens" in data


# --------------------------------------------------------------------------- recalled_tokens (X)


def test_recalled_tokens_reflects_full_chunk_not_snippet(home):
    from canongraph.viewer import SNIPPET_CHARS, _est_tokens, search_memory
    resolved, doc1_text, doc2_text = _seed_token_corpus()
    assert len(doc2_text) > SNIPPET_CHARS

    log = _open_log(resolved)
    try:
        res = search_memory(log, "Berlin")   # a word that only appears in doc-2's long chunk
        hit = next(h for h in res["chunk_hits"] if h["doc_id"] == "doc-2")

        # the DISPLAY snippet is truncated to (at most) SNIPPET_CHARS + the ellipsis char
        assert len(hit["snippet"]) <= SNIPPET_CHARS + 1
        # the estimate a raw-snippet-only computation would give is strictly smaller...
        snippet_only_estimate = _est_tokens(hit["snippet"])
        assert snippet_only_estimate < _est_tokens(doc2_text)
        # ...but recalled_tokens is computed from the FULL chunk text, so it is at least as big
        # as the full-chunk estimate (other unrelated hits, if any, only add to it) and strictly
        # bigger than what a snippet-based (dishonest) computation would have produced.
        assert res["recalled_tokens"] >= _est_tokens(doc2_text)
        assert res["recalled_tokens"] > snippet_only_estimate
    finally:
        log.close()


def test_recalled_tokens_present_on_empty_query(home):
    from canongraph.viewer import search_memory
    resolved, _doc1, _doc2 = _seed_token_corpus()
    log = _open_log(resolved)
    try:
        res = search_memory(log, "")
        assert res["recalled_tokens"] == 0
        assert res["chunk_hits"] == []
    finally:
        log.close()


def test_recalled_tokens_zero_when_no_chunk_hits(home):
    from canongraph.viewer import search_memory
    resolved, _doc1, _doc2 = _seed_token_corpus()
    log = _open_log(resolved)
    try:
        res = search_memory(log, "zzzznonexistentword")
        assert res["chunk_hits"] == []
        assert res["recalled_tokens"] == 0
    finally:
        log.close()
