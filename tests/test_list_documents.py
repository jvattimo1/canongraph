"""list_documents — the document/asset register view (Vault Task 7).

The API a desktop app's document library is built on: every document currently in this memory,
one row per doc_id, WITHOUT any document text. Complements `get_document` (one document's full
text) and `search` (ranked passages).

Three properties matter most:
  * a vault-ingested document (through `ingest_document`) carries its version/asset fields;
  * a document written through a bare `document` event (predates the vault, or written by
    `ingest`/team-sync/the CLI) still lists, degraded (those fields null) rather than omitted;
  * a redacted document is gone, and none of its text leaks through any field.

Runs on the EMBEDDED backend through the real server write path, mirroring
tests/test_document_versions.py and tests/test_vault_redaction.py.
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
    P.create_profile("vault")
    P.set_active_profile("vault")
    srv._reset_backend()
    yield srv
    srv._reset_backend()


# ── empty store ────────────────────────────────────────────────────────────────────────────────

def test_empty_store_returns_empty_list_not_an_error(S):
    out = S.list_documents()
    assert out["documents"] == []
    assert out["total"] == 0
    assert out["truncated"] is False
    assert "cursor" not in out


# ── a vault-ingested document ─────────────────────────────────────────────────────────────────

def test_vault_ingested_document_carries_version_and_asset_fields(S):
    S.ingest_document(doc_id="d1", text="alpha beta gamma delta", source="note.md")
    out = S.list_documents()
    assert out["total"] == 1
    row = out["documents"][0]
    assert row["doc_id"] == "d1"
    assert row["source"] == "note.md"
    assert row["byte_size"] == len("alpha beta gamma delta".encode("utf-8"))
    assert row["document_version_id"] is not None
    assert row["document_version_id"].startswith("docver:") or row["document_version_id"]
    assert row["chunk_count"] is not None and row["chunk_count"] >= 1
    # ingest_document receives TEXT, never a file: no asset backs it.
    assert row["asset_id"] is None
    assert row["demoted"] is False


def test_document_version_id_is_the_latest_version_after_a_reingest(S):
    S.ingest_document(doc_id="d1", text="v1 text here.")
    S.ingest_document(doc_id="d1", text="v2 text here, revised and longer than before.")
    versions = S._store().document_versions("d1")
    assert len(versions) == 2
    out = S.list_documents()
    row = next(r for r in out["documents"] if r["doc_id"] == "d1")
    assert row["document_version_id"] == versions[-1]["document_version_id"]
    latest_chunks = S._store().document_chunks(versions[-1]["document_version_id"])
    assert row["chunk_count"] == len(latest_chunks)
    assert out["total"] == 1   # one doc_id, not one row per version


# ── a bare `document`-event document (no vault rows) ────────────────────────────────────────────

def test_bare_document_event_still_lists_with_vault_fields_null(S):
    """Documents from server.ingest, team-sync import, the CLI, and many tests append a bare
    `document` event with NO version/chunk rows. They must still list, degraded not omitted."""
    store = S._store()
    with store.write_lock():
        store.append_events([
            {"kind": "document",
             "payload": {"doc_id": "legacy-1", "text": "some legacy body text",
                         "source": "legacy-source", "links": []}},
        ])
        S._projector().rebuild_from_log()
    assert store.document_versions("legacy-1") == []   # confirms: genuinely no vault rows

    out = S.list_documents()
    row = next(r for r in out["documents"] if r["doc_id"] == "legacy-1")
    assert row["source"] == "legacy-source"
    assert row["byte_size"] == len("some legacy body text".encode("utf-8"))
    assert row["document_version_id"] is None
    assert row["chunk_count"] is None
    assert row["asset_id"] is None


def test_vault_and_bare_documents_coexist_in_one_listing(S):
    S.ingest_document(doc_id="vaulted", text="has a version")
    store = S._store()
    with store.write_lock():
        store.append_events([
            {"kind": "document", "payload": {"doc_id": "bare", "text": "no version",
                                             "source": None, "links": []}},
        ])
        S._projector().rebuild_from_log()
    out = S.list_documents()
    ids = {r["doc_id"] for r in out["documents"]}
    assert ids == {"vaulted", "bare"}
    assert out["total"] == 2


# ── redaction: must not resurrect, must not leak text ───────────────────────────────────────────

def test_redacted_document_does_not_appear_and_leaks_no_text(S):
    secret = "the launch codes are alpha-nine-seven-delta"
    S.ingest_document(doc_id="secret-doc", text=secret, source="classified.txt")
    assert any(r["doc_id"] == "secret-doc" for r in S.list_documents()["documents"])

    S.redact(doc_id="secret-doc")

    out = S.list_documents()
    assert not any(r["doc_id"] == "secret-doc" for r in out["documents"])
    assert out["total"] == 0
    # None of the secret text leaks through ANY field of ANY row, ever.
    assert secret not in repr(out)


def test_redaction_does_not_affect_other_documents_in_the_listing(S):
    S.ingest_document(doc_id="keep-me", text="innocuous content", source="a.txt")
    S.ingest_document(doc_id="forget-me", text="secret content", source="b.txt")
    S.redact(doc_id="forget-me")
    out = S.list_documents()
    ids = {r["doc_id"] for r in out["documents"]}
    assert ids == {"keep-me"}
    assert out["total"] == 1


def test_sabotage_proof_redaction_assertions_are_not_vacuous(S, monkeypatch):
    """Non-vacuity proof for the two redaction tests above. `redact_document` PHYSICALLY deletes
    the `document`/`document_version_created`/`chunk_set_created` events (see
    SqliteLogStore.redact_document), so the raw log itself no longer names the document either —
    there is no "read the log instead" substitution that would leak it. The one thing that
    actually decides whether `list_documents` can resurrect a redacted document is which
    SNAPSHOT of the `document` table it reads.

    Simulate the bug directly: monkeypatch the store's `current_documents` to return a snapshot
    captured BEFORE redaction (i.e. "a source that includes redacted rows") and confirm
    `list_documents` then DOES leak the row and its text — proving the assertions above, which
    run against the real (post-redaction) source, are exercising real protection rather than
    trivially passing because nothing was ever looked up."""
    secret = "the launch codes are alpha-nine-seven-delta"
    S.ingest_document(doc_id="secret-doc", text=secret, source="classified.txt")
    store = S._store()
    pre_redaction_snapshot = store.current_documents()
    assert any(d["doc_id"] == "secret-doc" for d in pre_redaction_snapshot)

    S.redact(doc_id="secret-doc")
    assert not any(d["doc_id"] == "secret-doc" for d in store.current_documents())

    # the register reads `document_register` (the same table, without the text) since cg147
    real_register = store.document_register
    monkeypatch.setattr(store, "document_register", lambda: pre_redaction_snapshot)
    try:
        out = S.list_documents()
        assert any(r["doc_id"] == "secret-doc" for r in out["documents"])   # leak reproduced
    finally:
        monkeypatch.setattr(store, "document_register", real_register)

    # And with the REAL (un-sabotaged) source restored, the leak is gone again.
    out2 = S.list_documents()
    assert not any(r["doc_id"] == "secret-doc" for r in out2["documents"])


# ── paging ────────────────────────────────────────────────────────────────────────────────────

def _seed_many(S, n):
    for i in range(n):
        S.ingest_document(doc_id=f"doc-{i:03d}", text=f"body {i}")


def test_limit_is_honoured(S):
    _seed_many(S, 5)
    out = S.list_documents(limit=2)
    assert len(out["documents"]) == 2
    assert out["truncated"] is True
    assert "cursor" in out


def test_paging_via_cursor_is_stable_no_drops_no_duplicates(S):
    _seed_many(S, 12)
    seen = []
    cursor = None
    for _ in range(20):   # generous bound; loop breaks on truncated=False
        out = S.list_documents(limit=5, cursor=cursor)
        seen.extend(r["doc_id"] for r in out["documents"])
        if not out["truncated"]:
            assert "cursor" not in out
            break
        cursor = out["cursor"]
    assert len(seen) == len(set(seen)) == 12   # no duplicates, none dropped
    assert set(seen) == {f"doc-{i:03d}" for i in range(12)}


def test_last_page_has_no_cursor(S):
    _seed_many(S, 3)
    out = S.list_documents(limit=50)
    assert out["truncated"] is False
    assert "cursor" not in out
    assert len(out["documents"]) == 3


# ── query / status filters ───────────────────────────────────────────────────────────────────

def test_query_filters_by_doc_id_or_source_substring(S):
    S.ingest_document(doc_id="alpha-report", text="x", source="quarterly.pdf")
    S.ingest_document(doc_id="beta-notes", text="x", source="misc.txt")
    out = S.list_documents(query="quarterly")
    assert {r["doc_id"] for r in out["documents"]} == {"alpha-report"}
    out2 = S.list_documents(query="beta")
    assert {r["doc_id"] for r in out2["documents"]} == {"beta-notes"}


def test_invalid_status_raises(S):
    with pytest.raises(ValueError):
        S.list_documents(status="bogus")


# ── malformed asset id degrades one row, not the whole listing ──────────────────────────────────

def test_malformed_asset_id_degrades_one_row_without_breaking_the_listing(S):
    S.ingest_document(doc_id="fine-doc", text="a perfectly normal document")
    store = S._store()
    with store.write_lock():
        store.append_events([
            {"kind": "document", "payload": {"doc_id": "bad-asset-doc",
                                             "text": "has a bogus asset reference",
                                             "source": None, "links": []}},
            {"kind": "document_version_created",
             "payload": {"document_version_id": "docver:bad-1", "doc_id": "bad-asset-doc",
                         "ordinal": 1, "asset_id": "not-a-real-asset-id",
                         "content_sha256": "0" * 64, "source": None}},
            {"kind": "chunk_set_created",
             "payload": {"document_version_id": "docver:bad-1", "doc_id": "bad-asset-doc",
                         "chunks": [{"chunk_id": "chunk:bad-1", "index": 0,
                                     "text": "has a bogus asset reference"}]}},
        ])
        S._projector().rebuild_from_log()

    out = S.list_documents()   # must not raise
    ids = {r["doc_id"] for r in out["documents"]}
    assert ids == {"fine-doc", "bad-asset-doc"}

    bad = next(r for r in out["documents"] if r["doc_id"] == "bad-asset-doc")
    assert bad["asset_id"] == "not-a-real-asset-id"   # reported as-is, not hidden
    assert "asset_error" in bad
    # Degraded to the text-derived byte_size rather than crashing on the bad id.
    assert bad["byte_size"] == len("has a bogus asset reference".encode("utf-8"))

    fine = next(r for r in out["documents"] if r["doc_id"] == "fine-doc")
    assert "asset_error" not in fine
    assert fine["asset_id"] is None


# ── registration / read-only mode ───────────────────────────────────────────────────────────────

def test_list_documents_registered_read_only_and_survives_read_only_mode(monkeypatch):
    import asyncio
    import canongraph.server as S
    from tests.mcp_surface import assert_read_verb, full_surface, tool_map
    assert_read_verb("list_documents")
    monkeypatch.setenv("CG_READ_ONLY", "1")
    S._register_write_tools()
    try:
        with full_surface() as tools:
            assert "list_documents" in tools
        assert "run_script" in tool_map()
    finally:
        monkeypatch.delenv("CG_READ_ONLY", raising=False)
        S._register_write_tools()
