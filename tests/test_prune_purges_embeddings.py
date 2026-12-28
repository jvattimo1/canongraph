"""Gate 3 I3 — hard-tier `prune commit` left 100% of the purged documents' VECTORS behind.

`prune commit` is the most destructive path in the product and the one least likely to have a
human watching: triple-gated, past the undo deadline, archive written, then `redact_document` in a
loop. Of the four orchestrators that physically forget a document (redact, purge, and the two
prune-commit orchestrators), it was the one that never opened the embed cache AT ALL. Not the
key-derivation miss the redaction fix closed (hashing the wrong chunking, and so deleting nothing)
— simply an absent step. So every purged document's vectors stayed in `embed_cache.sqlite`, for
plain-text documents as much as structured ones, while the tool reported a successful purge and
`secure_scrub()` VACUUMed a cache that still held every one of them.

That matters because an embedding is not a checksum: embedding inversion recovers a usable
approximation of the source text. A cache that still holds the vectors has not forgotten the
document, whatever the log says.

Every assertion here reads `embed_cache.sqlite` DIRECTLY, with the same `sha256(chunk)` key the
cache is built on. Nothing is asserted from a return value — a purge that reports success over
rows still on disk is precisely the bug.

The non-ASCII doc_id is here for the second half of the same redaction fix: `contrat-café.md` is
stored JSON-escaped in the log, so anything selecting a document's rows by a raw-string match
misses it. The vector purge must resolve that document's chunks like any other.
"""
import hashlib
import os
import sqlite3

import pytest


OLD = "2019-01-01T00:00:00+00:00"

_DOOMED = (
    "# Acquisition Memo\n\n"
    "Acme Corporation is acquiring Beta Industries this quarter.\n\n"
    "## Consideration\n\n"
    "The undisclosed price is quokka phosphorescent ledger nightingale million.\n\n"
    "## Retention\n\n"
    "Deal papers are kept for ninety days and then destroyed.\n"
)
_CONTRACT = (
    "# Contrat\n\n"
    "Café Holdings signed the agreement in Paris.\n\n"
    "## Montant\n\n"
    "The consideration is marmoset iridescent abacus starling million.\n"
)
_SURVIVOR = "# Survivor\n\nBeta runs dental clinics.\n\n## Notes\n\nNothing to hide.\n"

NON_ASCII_DOC_ID = "contrat-café.md"


@pytest.fixture()
def S(tmp_path, monkeypatch):
    """An isolated embedded profile driving the real server write path, with the hard-tier purge
    gate open and the lightweight default embedder so the embed cache is genuinely populated."""
    monkeypatch.setenv("CANONGRAPH_HOME", str(tmp_path / "cg"))
    for v in ("CG_TOPOLOGY", "CG_DATA_DIR", "CG_BACKEND", "CANONGRAPH_PROFILE",
              "CG_READ_ONLY", "CG_STRICT_PROPERTIES", "CG_PRUNE_UNDO_DAYS"):
        monkeypatch.delenv(v, raising=False)
    monkeypatch.setenv("CG_EMBEDDER", "model2vec")
    monkeypatch.setenv("CG_PRUNE_HARD_TIER_ENABLED", "1")
    import canongraph.server as srv
    from canongraph import profile as P
    P.create_profile("pruneforget", topology_src="topologies/buyout-pe.yaml")
    P.set_active_profile("pruneforget")
    srv._reset_backend()
    yield srv
    l, g = srv._backend()
    l.close(); g.close()
    srv._reset_backend()


def _cache_path(S):
    from canongraph import profile as P
    return os.path.join(P.resolve_profile().data_dir, "embed_cache.sqlite")


def _cached_rows_for(S, chunks):
    """How many embed-cache rows exist for these exact chunk strings. Reads the cache file
    DIRECTLY: the cache is keyed by `sha256(chunk)`, so this asks the same question the purge has
    to answer, without going through the code under test."""
    hashes = [hashlib.sha256(c.encode()).hexdigest() for c in chunks]
    if not hashes:
        return 0
    con = sqlite3.connect(_cache_path(S))
    try:
        ph = ",".join("?" for _ in hashes)
        return con.execute(
            f"SELECT count(*) FROM embed_cache WHERE content_hash IN ({ph})", hashes).fetchone()[0]
    finally:
        con.close()


def _persisted_chunks(S, doc_id):
    """The chunk strings actually stored for `doc_id` — i.e. the ones the projector embedded.
    Must be read BEFORE the purge, which deletes the version and chunk events."""
    store = S._store()
    versions = store.document_versions(doc_id)
    assert versions, f"{doc_id} has no persisted version rows — the test is not on the file path"
    dvid = versions[-1]["document_version_id"]
    return [r["text"] for r in store.document_chunks(dvid)]


def _ingest(S, tmp_path, name, text):
    p = tmp_path / name
    p.write_text(text, encoding="utf-8")
    S.ingest_file(str(p))
    return _persisted_chunks(S, name)


def _make_hard_eligible(S, doc_ids):
    """Mark each document hard-tier-demoted with an ALREADY-ELAPSED undo window — the exact marker
    shape `hard_commit_targets` gates on (tier == 'hard', a parseable undo_deadline, elapsed)."""
    from canongraph import prune as P
    s = S._store()
    with s.write_lock():
        s.append_events([{"kind": "demotion",
                          "payload": {"target": {"type": "document", "doc_id": d},
                                      "actor": "pruner", "tier": "hard", "undo_deadline": OLD}}
                         for d in doc_ids])
        s.apply_incremental()
    from datetime import datetime, timezone
    eligible = P.commit_doc_ids(P.hard_commit_targets(s, datetime.now(timezone.utc)))
    assert sorted(eligible) == sorted(doc_ids), (
        f"the purge would not have targeted these documents at all ({eligible!r}) — the test "
        "would pass without purging anything")


def test_hard_prune_commit_purges_the_purged_documents_embeddings(S, tmp_path):
    """THE ONE THAT DECIDES WHETHER `prune commit` FORGETS THE VECTORS.

    Two documents are hard-purged — one ASCII, one with a non-ASCII doc_id (`contrat-café.md`,
    stored JSON-escaped in the log, the case a raw-string match silently skips) — and a third is
    left alone. Afterwards the embed cache must hold ZERO rows for either purged document's
    chunks, and ALL of the survivor's: a fix that cleared the whole cache would trade a privacy
    bug for re-embedding every surviving document on the next projection.

    The assertion is over the PERSISTED chunk strings (what was actually embedded), read before
    the purge deletes them — asserting over `chunk_text(text)` here would re-create the redaction
    defect inside the test, which is why the premise below pins that the two disagree.

    DELIBERATE BREAK (STANDING RULE 2): delete the `_purge_doc_embeddings(s, doomed_docs)` call
    from `server._prune_commit_apply` — i.e. restore the defect exactly. Result: FAILS on
    `_cached_rows_for(S, doomed)` with `assert 3 == 0` — three of memo.md's vectors still in the
    cache after a "successful" hard purge. Restored: passes.
    """
    from canongraph.chunk import chunk_text

    doomed = _ingest(S, tmp_path, "memo.md", _DOOMED)
    contract = _ingest(S, tmp_path, NON_ASCII_DOC_ID, _CONTRACT)
    survivor = _ingest(S, tmp_path, "survivor.md", _SURVIVOR)

    # PREMISE: the persisted (section-aware) chunks are NOT what the plain chunker produces, so a
    # purge that re-chunks the text itself would hash strings that were never embedded and this
    # test would catch it. Without this the test could pass over the wrong chunker.
    assert len(doomed) > 1 and doomed != chunk_text(S.get_document("memo.md")["text"]), (
        "structured and plain chunking agree on this document, so it cannot detect a purge that "
        "re-chunks with the wrong chunker — pick a document with more structure")

    assert _cached_rows_for(S, doomed) == len(doomed) > 0, \
        "memo.md's chunks were never embedded — the test cannot prove a purge"
    assert _cached_rows_for(S, contract) == len(contract) > 0, \
        f"{NON_ASCII_DOC_ID}'s chunks were never embedded — the test cannot prove a purge"
    assert _cached_rows_for(S, survivor) == len(survivor) > 0

    _make_hard_eligible(S, ["memo.md", NON_ASCII_DOC_ID])
    res = S.prune_commit()
    assert res["purged"] >= 2, f"prune commit purged nothing to speak of: {res!r}"

    # The documents really are gone from the memory — otherwise "the vectors are gone" would be a
    # claim about a purge that never happened.
    left = {d["doc_id"] for d in S._store().current_documents()}
    assert left == {"survivor.md"}, f"hard purge did not remove the documents: {left!r}"

    assert _cached_rows_for(S, doomed) == 0, (
        "embed_cache.sqlite still holds vectors for hard-purged memo.md: `prune commit` deletes "
        "the events and leaves the embeddings, which embedding inversion can read back")
    assert _cached_rows_for(S, contract) == 0, (
        f"embed_cache.sqlite still holds vectors for hard-purged {NON_ASCII_DOC_ID}: a non-ASCII "
        "doc_id is escaped in the stored payload and must still resolve to its own chunks")
    assert _cached_rows_for(S, survivor) == len(survivor), (
        "the hard purge evicted a surviving document's embeddings — the purge must be exactly as "
        "wide as the documents it names")


def test_prune_commit_purges_the_cache_through_the_shared_helper(S):
    """A behavioural test only catches the divergence AFTER someone reintroduces it. This pins the
    structural reason it should not come back: `prune commit` reaches the cache through the SAME
    `_purge_doc_embeddings` the origin purge uses — which hashes `effective_chunks`, the strings
    the projector embedded — rather than growing a fourth hand-rolled answer to "which strings
    represent this document". Three sites had already drifted apart once.

    DELIBERATE BREAK (STANDING RULE 2): delete the `_purge_doc_embeddings(s, doomed_docs)` call
    from `_prune_commit_apply` — which is also what replacing it with an inline
    `cache.purge(chunk_text(doc["text"]))` would do to this assertion. Result: FAILS with
    "does not purge the embed cache through _purge_doc_embeddings". Restored: passes.
    """
    import inspect
    from canongraph import server

    src = inspect.getsource(server._prune_commit_apply)
    assert "_purge_doc_embeddings(" in src, (
        "_prune_commit_apply does not purge the embed cache through _purge_doc_embeddings — the "
        "hard-tier purge is leaving the purged documents' vectors on disk")
    assert "effective_chunks" in inspect.getsource(server._purge_doc_embeddings), (
        "_purge_doc_embeddings no longer hashes effective_chunks, so every caller — prune commit "
        "included — is now purging strings that were never embedded")
