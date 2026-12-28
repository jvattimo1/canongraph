"""Task 6 — redaction over the vault's rows, with asset-byte garbage collection.

Redaction is CanonGraph's privacy primitive: "forget this document" has to actually forget it.
The append-only log is otherwise immutable, and redaction is the one deliberate exception. Task 4
already extended it from the `document` event to the version/chunk events (persisting chunk text
had quietly re-opened the hole redaction exists to close). This closes the last one: the FILE the
document was extracted from, which lives on the filesystem and not in any transaction.

The asymmetry the asset store was built on INVERTS here. On the ingest path a referenced-but-
missing blob is unrecoverable while an unreferenced one is merely garbage, so `put_bytes` errs
toward keeping bytes. After a user has asked us to forget a document, bytes still on disk are a
PRIVACY FAILURE and not benign garbage — so redaction errs toward deleting.

The genuinely hard seam is that an unlink cannot join the log transaction. The log is the source
of truth and must stay correct, so the purge goes first and the unlink second — which means a
crash in between leaves the leak open. The compensating obligation, and the property these tests
pin, is that redaction is IDEMPOTENT AND COMPLETING: re-running it finishes the unlink, and the
sweep collects an orphan no surviving version references at all.

Assertions are against real filesystem state (`Path(...).exists()`), not return values: a
returned `assets_deleted: 1` over bytes still sitting on disk is precisely the bug.

Runs on the EMBEDDED backend through the real server write path, like tests/test_document_versions.py.
"""
import json
from pathlib import Path

import pytest

from canongraph.vault import documents as vault_docs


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


def _ingest_from_asset(S, doc_id, text, data, *, asset_id=None):
    """Ingest a document whose version row NAMES a vault asset — the file-backed shape.

    `ingest_document` cannot produce this yet (it takes text, never a file, so it always writes
    asset_id=None), so the events are built here with the same `vault.documents.version_events`
    the server uses and appended in one batch with the `document` event they describe. That is the
    real write path minus the extractor that does not exist yet — nothing about redaction depends
    on how the text was obtained.

    The bytes go in under the SAME write_lock span as the append, which is the contract asset GC
    imposes on any writer: a blob whose version event has not landed is indistinguishable from an
    orphan. `asset_id` overrides the store's own id (used to plant a malformed one).
    """
    store = S._store()
    with store.write_lock():
        rec = S._asset_store().put_bytes(data, f"{doc_id}.bin")
        evs, _chunks = vault_docs.version_events(
            doc_id, text, vault_docs.next_ordinal(store, doc_id),
            asset_id=asset_id or rec["asset_id"], source="file")
        store.append_events(
            [{"kind": "document", "source": "file",
              "payload": {"doc_id": doc_id, "text": text, "source": "file", "links": []}}] + evs)
        S._projector().rebuild_from_log()
    return rec["asset_id"]


def _asset_path(S, asset_id):
    return Path(S._asset_store().path_for(asset_id))


def _log_mentions(S, needle):
    return any(needle in json.dumps(e["payload"]) for e in S._store().read_events())


def _chunk_rows_mention(S, needle):
    return any(needle in r["text"] for r in S._store().document_chunks_all())


SECRET = "quokka phosphorescent ledger nightingale"


def test_redaction_removes_new_rows_and_the_asset(S, tmp_path):
    """The whole promise in one pass: the document text, the version + chunk rows Task 4 added,
    and the FILE on disk all go. The regression that matters most is the last two — chunk rows
    carry a copy of the body, and the asset carries the original bytes, so a redaction that only
    purged the `document` event would leave two readable copies behind."""
    doc_text = f"Confidential: {SECRET} and other private notes."
    asset_id = _ingest_from_asset(S, "d_secret", doc_text, doc_text.encode())

    # Before: text, derived rows, and bytes all present.
    assert S._store().get_document("d_secret")["text"] == doc_text
    versions = S._store().document_versions("d_secret")
    assert len(versions) == 1 and versions[0]["asset_id"] == asset_id
    assert S._store().document_chunks(versions[0]["document_version_id"])
    assert _asset_path(S, asset_id).exists()
    assert _chunk_rows_mention(S, SECRET)

    res = S._redact_document("d_secret")
    assert res["doc_id"] == "d_secret" and res["removed_events"] == 1
    assert res["assets_deleted"] == 1 and "asset_errors" not in res

    # After: the document is gone from materialized state ...
    assert S._store().get_document("d_secret") is None
    assert {d["doc_id"] for d in S._store().current_documents()} == set()
    # ... its version and chunk rows are gone ...
    assert S._store().document_versions("d_secret") == []
    assert S._store().document_chunks_all() == []
    # ... the BYTES are gone from the filesystem (not just unreferenced) ...
    assert not _asset_path(S, asset_id).exists()
    assert not S._asset_store().exists(asset_id)
    # ... and the secret survives in neither the event log nor the persisted chunk rows.
    assert not _log_mentions(S, SECRET)
    assert not _chunk_rows_mention(S, SECRET)


def test_a_shared_asset_survives_redacting_one_document(S):
    """Two documents, same bytes, deduped to one asset. Redacting one must NOT delete bytes the
    other still references — the refcount is the whole reason the asset store has one."""
    data = f"Shared file: {SECRET}".encode()
    a1 = _ingest_from_asset(S, "d_one", "Shared body one.", data)
    a2 = _ingest_from_asset(S, "d_two", "Shared body two.", data)
    assert a1 == a2                                    # identical bytes => ONE asset
    assert _asset_path(S, a1).exists()

    res = S._redact_document("d_one")
    assert res["removed_events"] == 1
    assert "assets_deleted" not in res                 # nothing was collectable

    # The survivor still has its rows AND its bytes: a refcount of 1 keeps the file.
    assert {d["doc_id"] for d in S._store().current_documents()} == {"d_two"}
    assert [v["asset_id"] for v in S._store().document_versions("d_two")] == [a1]
    assert _asset_path(S, a1).exists()
    assert _asset_path(S, a1).read_bytes() == data
    # The redacted document itself is fully gone.
    assert S._store().document_versions("d_one") == []
    assert not any(r["doc_id"] == "d_one" for r in S._store().document_chunks_all())

    # And the bytes are NOT leaked forever: once the last reference goes, so do they.
    res2 = S._redact_document("d_two")
    assert res2["assets_deleted"] == 1
    assert not _asset_path(S, a1).exists()


def test_redaction_is_idempotent_after_a_crash_at_the_unlink(S, monkeypatch):
    """The genuinely hard seam: a filesystem unlink cannot join the log transaction. Crash
    between the event and the unlink, re-run, and the outcome must be identical — not an error,
    not a half-state."""
    control_body = f"Control body: {SECRET} one."
    crash_body = f"Crash body: {SECRET} two."
    control = _ingest_from_asset(S, "d_control", control_body, b"control bytes")
    crashed = _ingest_from_asset(S, "d_crash", crash_body, b"crash bytes")

    def _end_state(doc_id, asset_id, body):
        s = S._store()
        return {
            "document": s.get_document(doc_id),
            "versions": s.document_versions(doc_id),
            "chunks": [r for r in s.document_chunks_all() if r["doc_id"] == doc_id],
            "asset_on_disk": _asset_path(S, asset_id).exists(),
            # The doc_id itself SURVIVES, in the contentless audit marker — that is the point of
            # the marker. What must not survive is the body, in the log or in a chunk row.
            "body_in_log": _log_mentions(S, body),
            "body_in_chunks": _chunk_rows_mention(S, body),
        }

    # (a) The reference: one uninterrupted redaction.
    S._redact_document("d_control")
    clean = _end_state("d_control", control, control_body)
    assert clean == {"document": None, "versions": [], "chunks": [], "asset_on_disk": False,
                     "body_in_log": False, "body_in_chunks": False}

    # (b) The crash. Fail the unlink of vault bytes only, so the failure is unambiguously AT the
    #     seam and not some incidental unlink elsewhere in the redaction path.
    real_unlink = Path.unlink

    def _boom(self, *a, **kw):
        if "assets" in self.parts:
            raise RuntimeError("crash: power lost between the log purge and the unlink")
        return real_unlink(self, *a, **kw)

    monkeypatch.setattr(Path, "unlink", _boom)
    with pytest.raises(RuntimeError):
        S._redact_document("d_crash")

    # The exact half-state the chosen ordering produces: the log is already correct (it is the
    # source of truth and was compacted first) while the BYTES ARE STILL THERE. That is the
    # privacy leak, and the reason the re-run below must complete rather than no-op.
    assert S._store().get_document("d_crash") is None
    assert S._store().document_versions("d_crash") == []
    assert not _log_mentions(S, crash_body)
    assert _asset_path(S, crashed).exists()
    assert _asset_path(S, crashed).read_bytes() == b"crash bytes"

    # (c) Re-run after the "reboot". No error, and it finishes the job.
    monkeypatch.undo()
    res = S._redact_document("d_crash")

    # Filesystem first, and on its own: a result dict claiming the bytes went while they sit on
    # disk is exactly the bug, so the disk is what the test believes.
    assert not _asset_path(S, crashed).exists()
    assert not _chunk_rows_mention(S, SECRET)
    # The end state is identical to the uninterrupted run's, key for key.
    assert _end_state("d_crash", crashed, crash_body) == clean

    assert res["removed_events"] == 0          # the log purge already happened; nothing to redo
    assert "asset_errors" not in res
    assert res["assets_deleted"] == 1          # the unlink DID happen this time


def test_an_orphan_left_by_a_crash_is_swept_by_any_later_redaction(S, monkeypatch):
    """Recovery must not depend on the user thinking to re-redact the SAME document. After a
    crashed unlink nothing in the log names those bytes any more — the filesystem is their only
    record — so every redaction sweeps blobs no surviving version references."""
    orphaned = _ingest_from_asset(S, "d_gone", "Body one.", b"orphan bytes")
    other = _ingest_from_asset(S, "d_other", "Body two.", b"other bytes")

    real_unlink = Path.unlink

    def _boom(self, *a, **kw):
        if "assets" in self.parts:
            raise RuntimeError("crash at the unlink")
        return real_unlink(self, *a, **kw)

    monkeypatch.setattr(Path, "unlink", _boom)
    with pytest.raises(RuntimeError):
        S._redact_document("d_gone")
    monkeypatch.undo()
    assert _asset_path(S, orphaned).exists()          # the leak

    # Redacting a DIFFERENT document collects it: both files go.
    res = S._redact_document("d_other")
    assert res["assets_deleted"] == 2                 # d_other's own + the swept orphan
    assert not _asset_path(S, orphaned).exists()
    assert not _asset_path(S, other).exists()


def test_a_malformed_asset_id_is_surfaced_and_does_not_strand_the_others(S):
    """Asset ids come back out of the log, i.e. untrusted input, and `path_for` raises on a
    malformed one (an unvalidated id once escaped the vault root). One bad id must not abort the
    redaction and leave every OTHER blob of the same document sitting on disk — and it must be
    REPORTED, because a privacy operation that partly failed in silence is the worst outcome."""
    # v2 re-ingests the SAME file (so put_bytes dedupes and no second blob exists) but its version
    # row names a crafted id — the shape a synced-from-a-peer or hand-edited log can produce.
    good = _ingest_from_asset(S, "d_mixed", "Version one body.", b"good bytes")
    _ingest_from_asset(S, "d_mixed", "Version two body.", b"good bytes",
                       asset_id="asset:sha256:../../escape.txt")
    assert _asset_path(S, good).exists()

    res = S._redact_document("d_mixed")

    assert res["assets_deleted"] == 1                                   # the good one still went
    assert not _asset_path(S, good).exists()
    assert [e["asset_id"] for e in res["asset_errors"]] == ["asset:sha256:../../escape.txt"]
    assert "malformed asset id" in res["asset_errors"][0]["error"]
    # Nothing outside the vault was touched by the malformed id.
    assert not (Path(S._resolved().data_dir).parent / "escape.txt").exists()


def test_the_cli_redact_command_deletes_the_asset_too(S):
    """`canongraph redact <doc_id>` is a SECOND redaction orchestrator over its own backend
    handles — the one SECURITY.md documents by name. It has to collect the bytes as well, or
    forgetting a document from the terminal would quietly leave the file the assistant's `redact`
    removes, which is exactly the kind of divergence a privacy primitive cannot have."""
    import contextlib
    import io

    import canongraph.cli as C

    asset_id = _ingest_from_asset(S, "d_cli", f"CLI body: {SECRET}", b"cli bytes")
    path = _asset_path(S, asset_id)
    assert path.exists()

    # Release the server-held embedded backend before the CLI opens the same store.
    log, graph = S._backend()
    log.close(); graph.close(); S._reset_backend()

    buf = io.StringIO()
    with contextlib.redirect_stdout(buf):
        code = C.main(["--profile", "vault", "redact", "d_cli"])
    assert code == 0
    assert "deleted 1 stored file" in buf.getvalue()
    assert not path.exists()


def test_redaction_purges_the_chunk_vector_store_too(S):
    """Chunk EMBEDDINGS live in their own sqlite-vec file now (`chunk_vec.sqlite`), not in a Kùzu
    column — so "forget this document" has one more physical place to reach. A vector is a lossy
    but real image of the text it came from, and a surviving row would also keep the redacted
    passage retrievable by similarity. Asserted against the file on disk, not against the search
    API, because a store that still HOLDS the row has not forgotten it.

    The survivor is the other half of the assertion: redaction is a per-id delete, not a wipe."""
    import sqlite3

    import sqlite_vec

    from canongraph.backends.sqlite_graph_store import vec_store_path

    S.ingest_document(doc_id="d_vec", text=f"Confidential: {SECRET} and nothing else.",
                      source="note")
    S.ingest_document(doc_id="d_keep", text="Perfectly ordinary retained content.", source="note")

    vec_path = vec_store_path(S._resolved().data_dir)

    def _read(sql):
        # A SEPARATE connection: what another process reading the file would see.
        con = sqlite3.connect(vec_path)
        try:
            con.enable_load_extension(True)
            sqlite_vec.load(con)
            con.enable_load_extension(False)
            return con.execute(sql).fetchall()
        finally:
            con.close()

    def _chunk_rows():
        return _read("SELECT chunk_id, doc_id, text FROM chunk_meta")

    before = _chunk_rows()
    assert any(r[1] == "d_vec" for r in before), "precondition: the doc's vectors were stored"
    assert any(SECRET in r[2] for r in before)

    S._redact_document("d_vec")

    after = _chunk_rows()
    assert not any(r[1] == "d_vec" for r in after)
    assert not any(SECRET in r[2] for r in after)
    # ... and the vector rows went with the metadata, not just the text alongside them.
    vec_ids = {r[0] for r in _read("SELECT chunk_id FROM chunk_vec")}
    assert not any(cid.startswith("d_vec") for cid in vec_ids)
    # The untouched document is still fully indexed — this is a delete, not a wipe.
    assert any(r[1] == "d_keep" for r in after)
    assert {r[0] for r in after if r[1] == "d_keep"} <= vec_ids


def test_text_only_documents_keep_the_two_key_result_shape(S):
    """The compatibility contract. Everything `ingest_document` can produce today is direct-text
    (asset_id NULL), and existing callers assert the result dict by EQUALITY — so the asset keys
    are additive and appear only when there was something to report."""
    S.ingest_document(doc_id="d_text", text="plain text, no file behind it", source="note")
    assert S._redact_document("d_text") == {"doc_id": "d_text", "removed_events": 1}


# ── F-3: EVERY path that forgets a document collects its bytes, not just `redact` ─────────────
#
# `redact` (server + CLI) was wired to the asset collector; the three OTHER paths that call
# `store.redact_document` and then rebuild — the provenance-firewall origin purge, the hard-tier
# prune commit, and the CLI's prune commit — were not. Those purge the log events that NAME the
# blob and leave the blob itself on disk, with no `asset_errors` and no warning: exactly the
# CLI/server asymmetry Task 6 already fixed once, in a different pair of paths.
#
# The bug is LATENT while `ingest_document` is text-only (asset_id is always None), which is why
# these tests build the file-backed shape by hand through `_ingest_from_asset`, the same way the
# redaction tests above do.

OLD_TS = "2019-01-01T00:00:00+00:00"


def _ingest_from_asset_as(S, doc_id, text, data, actor):
    """`_ingest_from_asset` with a provenance ACTOR on the document event, so the origin-purge
    firewall can select it. `append_events` folds `actor` into payload['_prov']."""
    store = S._store()
    with store.write_lock():
        rec = S._asset_store().put_bytes(data, f"{doc_id}.bin")
        evs, _chunks = vault_docs.version_events(
            doc_id, text, vault_docs.next_ordinal(store, doc_id),
            asset_id=rec["asset_id"], source="file")
        store.append_events(
            [{"kind": "document", "source": "file", "actor": actor,
              "payload": {"doc_id": doc_id, "text": text, "source": "file", "links": []}}] + evs)
        S._projector().rebuild_from_log()
    return rec["asset_id"]


def test_origin_purge_collects_the_asset_bytes(S):
    """`purge(actor=...)` forgets every document an origin contributed. A document's FILE is part
    of that document — leaving it on disk means the firewall forgot the log and kept the payload."""
    bad = _ingest_from_asset_as(S, "d_bad", f"Scraped: {SECRET}", b"bad connector bytes", "badbot")
    good = _ingest_from_asset_as(S, "d_good", "Written by hand.", b"hand written bytes", "alice")
    assert _asset_path(S, bad).exists() and _asset_path(S, good).exists()

    out = S.purge(actor="badbot", confirm=True)
    assert out["purged"]["documents"] == 1

    assert not _asset_path(S, bad).exists(), "the purged origin's file is still on disk"
    assert out.get("assets_deleted") == 1
    # The other origin is untouched — this is a targeted forget, not a vault wipe.
    assert _asset_path(S, good).exists()
    assert {d["doc_id"] for d in S._store().current_documents()} == {"d_good"}


def _demote_document_hard(S, doc_id):
    """A hard-tier demotion whose undo window has already elapsed — the third of the three gates
    `prune commit` checks, appended directly so the test doesn't need a TTL-shaped topology."""
    s = S._store()
    with s.write_lock():
        s.append_events([{"kind": "demotion", "payload": {
            "target": {"type": "document", "doc_id": doc_id},
            "actor": "pruner", "tier": "hard", "undo_deadline": OLD_TS}}])
        s.apply_incremental()


def test_hard_prune_commit_collects_the_asset_bytes(S, monkeypatch):
    """`prune commit` is the automated, unattended forget — the one least likely to have a human
    watching. Its blast radius has to include the bytes too."""
    monkeypatch.setenv("CG_PRUNE_HARD_TIER_ENABLED", "1")
    aid = _ingest_from_asset_as(S, "d_stale", f"Stale: {SECRET}", b"stale bytes", "pruner")
    keep = _ingest_from_asset_as(S, "d_fresh", "Still current.", b"fresh bytes", "alice")
    _demote_document_hard(S, "d_stale")

    out = S._prune_commit_apply(dry_run=False)
    assert out["purged"] >= 1

    assert not _asset_path(S, aid).exists(), "the purged document's file is still on disk"
    assert out.get("assets_deleted") == 1
    assert _asset_path(S, keep).exists()


def test_cli_prune_commit_collects_the_asset_bytes(S, monkeypatch, capsys):
    """The CLI half of the same operation. A privacy primitive that forgets bytes from the
    assistant but not from the terminal is the asymmetry Task 6 was written to end."""
    import canongraph.cli as C

    monkeypatch.setenv("CG_PRUNE_HARD_TIER_ENABLED", "1")
    aid = _ingest_from_asset_as(S, "d_stale", f"Stale: {SECRET}", b"stale cli bytes", "pruner")
    path = _asset_path(S, aid)
    _demote_document_hard(S, "d_stale")

    profile = S._resolved().name
    # Release the server-held embedded handles before the CLI opens the same store.
    log, graph = S._backend()
    log.close(); graph.close(); S._reset_backend()

    code = C.main(["--profile", profile, "prune", "commit", "--confirm-hard"])
    assert code == 0
    assert not path.exists(), "the CLI purged the log but left the document's file on disk"
    assert "stored file" in capsys.readouterr().out
