import tempfile
import shutil

import pytest


# ── Task 1: validation accepts the contentless 'redaction' marker kind ───────────────

def test_redaction_kind_validates():
    from canongraph.backends.log_base import LogStoreBase
    b = LogStoreBase()
    b._init_identity()
    b._validate_event("redaction", None, None, {"target": "d1", "actor": "user"})  # ok
    with pytest.raises(ValueError):
        b._validate_event("redaction", None, None, {})   # missing target


# ── Task 2: SqliteLogStore.redact_document + replay skips markers ─────────────────────

@pytest.fixture()
def sqlite_store():
    from canongraph.backends.sqlite_log_store import SqliteLogStore
    d = tempfile.mkdtemp()
    s = SqliteLogStore(f"{d}/log.sqlite")
    s.init_schema()
    yield s
    s.close()
    shutil.rmtree(d, ignore_errors=True)


def _doc(doc_id, text):
    return {"kind": "document", "source": "memo",
            "payload": {"doc_id": doc_id, "text": text, "source": "memo", "links": []}}


def test_sqlite_redact_document_physical_delete_and_marker(sqlite_store):
    s = sqlite_store
    s.append_events([_doc("d1", "secret alpha content"),
                     _doc("d2", "public beta content")])
    removed = s.redact_document("d1")
    assert removed == 1

    evs = s.read_events()
    # No surviving document event carries the redacted doc_id.
    assert not any(e["kind"] == "document" and e["payload"].get("doc_id") == "d1"
                   for e in evs)
    # d2's document event is untouched.
    assert any(e["kind"] == "document" and e["payload"].get("doc_id") == "d2" for e in evs)
    # A contentless redaction marker for d1 exists, with no document text.
    markers = [e for e in evs if e["kind"] == "redaction"]
    assert len(markers) == 1
    m = markers[0]
    assert m["payload"] == {"target": "d1", "actor": "user", "kind": "document"}
    assert "text" not in m["payload"]
    assert "secret alpha content" not in str(m["payload"])

    # After replay, only the surviving document materializes; the marker never does.
    s.replay()
    docs = s.current_documents()
    assert {d["doc_id"] for d in docs} == {"d2"}


def test_sqlite_redact_missing_document_returns_zero(sqlite_store):
    s = sqlite_store
    s.append_events([_doc("d1", "content")])
    assert s.redact_document("nope") == 0


# ── Fix 3: empty doc_id is rejected (no contentless target:"" marker) ────────────────

def test_sqlite_redact_empty_doc_id_rejected(sqlite_store):
    with pytest.raises(ValueError, match="non-empty doc_id"):
        sqlite_store.redact_document("")
    # No spurious redaction marker was written.
    assert not any(e["kind"] == "redaction" for e in sqlite_store.read_events())


# ── Task 4/5/6: server + MCP + CLI end-to-end (embedded backend) ─────────────────────

@pytest.fixture()
def embedded_profile(monkeypatch, tmp_path):
    """Isolated embedded (SQLite + Kùzu) profile with a rebuilt server singleton, mirroring
    the CLI embedded-server test pattern. Yields the profile name."""
    import canongraph.server as S
    from canongraph import profile as P
    monkeypatch.setenv("CANONGRAPH_HOME", str(tmp_path))
    for var in ("CG_TOPOLOGY", "CG_DATA_DIR", "CG_BACKEND", "CANONGRAPH_PROFILE"):
        monkeypatch.delenv(var, raising=False)
    monkeypatch.setenv("CG_EMBEDDER", "model2vec")
    P.create_profile("work", topology_src="topologies/buyout-pe.yaml")
    P.set_active_profile("work")
    S._reset_backend()
    yield "work"
    l, g = S._backend()
    l.close(); g.close()
    S._reset_backend()


def test_server_redact_document_drops_content_everywhere(embedded_profile):
    import canongraph.server as S
    S.ingest_document("d_cloud", "Acme grew revenue via cloud software subscriptions.",
                      source="cloud")
    S.ingest_document("d_dental", "Beta runs dental clinics in Denver.", source="dental")

    # The content is retrievable before redaction.
    assert S.search("cloud software revenue", top_k=3)["passages"]

    res = S._redact_document("d_cloud")
    assert res == {"doc_id": "d_cloud", "removed_events": 1}

    # Content gone from search + materialized documents; the other doc survives.
    passages = S.search("cloud software subscriptions", top_k=5)["passages"]
    assert all("cloud software subscriptions" not in p["text"] for p in passages)
    docs = {d["doc_id"] for d in S._store().current_documents()}
    assert docs == {"d_dental"}


def test_server_redact_missing_document_short_circuits(embedded_profile):
    import canongraph.server as S
    S.ingest_document("d1", "content here", source="x")
    res = S._redact_document("nope")
    assert res == {"doc_id": "nope", "removed_events": 0}
    # The real document is untouched.
    assert {d["doc_id"] for d in S._store().current_documents()} == {"d1"}


def test_mcp_redact_tool_removes_document(embedded_profile):
    import canongraph.server as S
    S.ingest_document("d1", "some sensitive content", source="s")
    S.ingest_document("d2", "keep this one", source="s")
    res = S.redact("d1")
    assert res == {"doc_id": "d1", "removed_events": 1}
    assert {d["doc_id"] for d in S._store().current_documents()} == {"d2"}
    # The audit marker records the assistant as the actor (MCP tool path).
    markers = [e for e in S._store().read_events() if e["kind"] == "redaction"]
    assert markers and markers[-1]["payload"]["actor"] == "assistant"


# ── Task 6: acceptance — content absent from search/list/show/export/rebuild ─────────

def test_redaction_acceptance_content_absent_everywhere(embedded_profile, tmp_path):
    """§9a/§11 acceptance: after redact, the content is gone from search, list --documents,
    export, and a FULL fresh rebuild-from-log; only a contentless marker remains (its payload
    has NO document text — keys are exactly {target, actor, kind})."""
    import io
    import contextlib
    import json as _json
    import canongraph.server as S
    import canongraph.cli as C
    from canongraph import profile as P
    from canongraph.backends.factory import make_backend
    from canongraph.project import Projector
    from canongraph.embed import make_embedder
    from canongraph.topology import load_topology

    SECRET = "quokka phosphorescent ledger nightingale"   # distinctive, unlikely to collide
    S.ingest_document("d_secret", f"Confidential: {SECRET} and other private notes.", source="s")
    S.ingest_document("d_keep", "Beta runs dental clinics in Denver.", source="k")

    removed = S._redact_document("d_secret")["removed_events"]
    assert removed == 1

    # 1) search never resurfaces the secret content.
    for p in S.search(SECRET, top_k=10)["passages"]:
        assert SECRET not in p["text"]

    # Release the server-held embedded graph before the CLI opens the same store.
    l, g = S._backend(); l.close(); g.close(); S._reset_backend()

    def _cli(argv):
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            code = C.main(argv)
        return code, buf.getvalue()

    # 2) list --documents excludes the redacted doc; keeps the other.
    code, out = _cli(["--profile", embedded_profile, "list", "--documents"])
    assert code == 0
    assert "d_secret" not in out and "d_keep" in out

    # 3) export --format json: neither the doc id, nor its text, appears anywhere.
    out_dir = str(tmp_path / "export")
    code, _ = _cli(["--profile", embedded_profile, "export", "--format", "json", "--out", out_dir])
    assert code == 0
    with open(f"{out_dir}/memory.json") as f:
        blob = f.read()
    assert SECRET not in blob and "d_secret" not in blob
    dumped = _json.loads(blob)
    assert {d["doc_id"] for d in dumped["documents"]} == {"d_keep"}

    # 4) A full fresh rebuild-from-log (brand-new backend + graph) never resurrects it, and the
    #    marker's payload carries no document text.
    r = P.resolve_profile(explicit=embedded_profile)
    topo = load_topology(r.topology_path)
    log2, graph2 = make_backend(topo, backend=r.backend, data_dir=r.data_dir)
    try:
        Projector(log2, graph2, topo, embedder=make_embedder()).rebuild_from_log()
        assert {d["doc_id"] for d in log2.current_documents()} == {"d_keep"}
        evs = log2.read_events()
    finally:
        log2.close(); graph2.close()

    assert not any(SECRET in _json.dumps(e["payload"]) for e in evs)
    markers = [e for e in evs if e["kind"] == "redaction"]
    assert len(markers) == 1
    # No sensitive content leaked into the marker: keys are EXACTLY {target, actor, kind}.
    assert set(markers[0]["payload"].keys()) == {"target", "actor", "kind"}
    assert markers[0]["payload"] == {"target": "d_secret", "actor": "user", "kind": "document"}


def test_server_redact_empty_doc_id_rejected(embedded_profile):
    import canongraph.server as S
    S.ingest_document("d1", "content here", source="x")
    with pytest.raises(ValueError, match="non-empty doc_id"):
        S._redact_document("")
    # The real document is untouched; no spurious marker written.
    assert {d["doc_id"] for d in S._store().current_documents()} == {"d1"}
    assert not any(e["kind"] == "redaction" for e in S._store().read_events())


# ── M1: redact purges the document's embedding vectors from embed_cache.sqlite ─────────

def test_redact_purges_embedding_from_embed_cache(embedded_profile):
    """redact must remove the doc's embedding vectors from <data_dir>/embed_cache.sqlite, not
    just the graph's Chunk vectors — otherwise a residual vector remains (inversion risk),
    contradicting the 'removes text+chunks+vectors' guarantee."""
    import os
    import sqlite3
    import hashlib
    import canongraph.server as S
    from canongraph.chunk import chunk_text
    from canongraph import profile as P

    SECRET = "quokka phosphorescent ledger nightingale vector"
    text = f"Confidential: {SECRET} and other private notes."
    S.ingest_document("d_vec", text, source="s")

    # The content is embedded + searchable before redaction.
    assert S.search(SECRET, top_k=5)["passages"]

    r = P.resolve_profile(explicit=embedded_profile)
    cache_path = os.path.join(r.data_dir, "embed_cache.sqlite")
    assert os.path.exists(cache_path)
    chunks = chunk_text(text)
    hashes = [hashlib.sha256(c.encode()).hexdigest() for c in chunks]

    def _cached_rows():
        con = sqlite3.connect(cache_path)
        try:
            ph = ",".join("?" for _ in hashes)
            return con.execute(
                f"SELECT count(*) FROM embed_cache WHERE content_hash IN ({ph})",
                hashes).fetchone()[0]
        finally:
            con.close()

    # The chunk embeddings are present in the cache.
    assert _cached_rows() == len(chunks) > 0

    S._redact_document("d_vec")

    # The embedding rows are GONE from embed_cache.sqlite ...
    assert _cached_rows() == 0
    # ... and search can never resurface the content.
    for p in S.search(SECRET, top_k=10)["passages"]:
        assert SECRET not in p["text"]


# ── Item 4: secure_delete hardening ──────────────────────────────────────────────────

def test_sqlite_log_store_secure_delete_pragma_on(sqlite_store):
    """secure_delete=ON so freed pages are zeroed on delete (hardening, not a guarantee)."""
    assert sqlite_store.query("PRAGMA secure_delete")[0]["secure_delete"] == 1


def test_embed_cache_secure_delete_pragma_on(tmp_path):
    from canongraph.embed_cache import EmbedCache
    c = EmbedCache(str(tmp_path / "c.sqlite"), "id-x")
    try:
        assert c._conn.execute("PRAGMA secure_delete").fetchone()[0] == 1
    finally:
        c.close()


def test_redact_scrubs_secret_from_raw_sqlite_bytes(embedded_profile):
    """Best-effort: after redact (secure_delete + wal_checkpoint(TRUNCATE) + VACUUM), the
    distinctive secret string is not found in a raw byte-scan of log.sqlite or its WAL. This is
    HARDENING, not proof of unrecoverability (SSD wear-leveling, backups, OS caches remain)."""
    import os
    import glob
    import canongraph.server as S
    from canongraph import profile as P

    SECRET = "quokka phosphorescent ledger nightingale rawbytes"
    S.ingest_document("d_raw", f"Confidential: {SECRET} and other private notes.", source="s")
    assert S.search(SECRET, top_k=5)["passages"]

    S._redact_document("d_raw")

    r = P.resolve_profile(explicit=embedded_profile)
    log_path = os.path.join(r.data_dir, "log.sqlite")
    blob = b""
    for path in [log_path] + glob.glob(log_path + "-wal") + glob.glob(log_path + "-shm"):
        if os.path.exists(path):
            with open(path, "rb") as f:
                blob += f.read()
    assert SECRET.encode() not in blob   # best-effort scrub of freed pages/WAL


def test_redact_scrubs_secret_from_every_sqlite_store_in_the_data_dir(embedded_profile):
    """The scrub claim in SECURITY.md is about ALL the embedded SQLite stores, not one of them.

    The vault branch added a THIRD one — `chunk_vec.sqlite`, which holds chunk plaintext next to
    its (invertible-ish) vector — beside `log.sqlite` and `embed_cache.sqlite`. A per-store scrub
    that reaches two of three is not the boundary SECURITY.md states ("the stores run with PRAGMA
    secure_delete=ON and, after a redact, checkpoint-truncate the WAL and VACUUM"), so this sweeps
    the WHOLE data dir rather than naming files: any SQLite store a later task adds is covered the
    day it appears, WAL and shm included.

    Kùzu (`graph.kuzu*`) is deliberately outside the sweep. It is not a SQLite store, has no
    secure_delete/VACUUM to run, and its WAL retention predates this branch — SECURITY.md scopes
    the claim to the SQLite stores for exactly that reason. Everything else under data_dir is fair
    game.

    HARDENING, not proof of unrecoverability (SSD wear-leveling, backups, OS caches remain)."""
    import os
    import canongraph.server as S
    from canongraph import profile as P

    SECRET = "marmoset heliotrope abacus quicksilver datadirsweep"
    S.ingest_document("d_sweep", f"Confidential: {SECRET} and other private notes.", source="s")
    assert S.search(SECRET, top_k=5)["passages"]

    S._redact_document("d_sweep")

    r = P.resolve_profile(explicit=embedded_profile)
    offenders = []
    for root, dirs, files in os.walk(r.data_dir):
        dirs[:] = [d for d in dirs if not d.startswith("graph.kuzu")]
        for name in files:
            if name.startswith("graph.kuzu"):
                continue
            path = os.path.join(root, name)
            with open(path, "rb") as f:
                if SECRET.encode() in f.read():
                    offenders.append(os.path.relpath(path, r.data_dir))
    assert offenders == [], f"redacted plaintext still on disk in: {offenders}"


def test_redact_purges_the_vectors_of_SUPERSEDED_versions_too(embedded_profile):
    """Re-dropping a changed file appends a new version; the old version's chunks were embedded
    while it was current, so their vectors sit in the cache. The purge used to hash only the
    CURRENT version's chunks, so redacting a document left every earlier version's vectors behind —
    the inversion risk the purge exists to close, for exactly the documents a user has edited.

    DELIBERATE-BREAK (applied, failed, restored): purging only `effective_chunks` of the current
    body (the old behaviour) leaves the v1 rows and fails the final assertion."""
    import os
    import sqlite3
    import hashlib
    import canongraph.server as S
    from canongraph import profile as P

    v1 = "Confidential v1: quokka phosphorescent ledger nightingale. Board approved the sale."
    v2 = "Public v2: the company hosted a picnic in the park for staff and families."
    S.ingest_document("d_ver", v1, source="s")
    S.ingest_document("d_ver", v2, source="s")

    s = S._store()
    versions = s.document_versions("d_ver")
    assert len(versions) == 2
    v1_chunks = [r["text"] for r in s.document_chunks(versions[0]["document_version_id"])]
    hashes = [hashlib.sha256(c.encode()).hexdigest() for c in v1_chunks]
    cache_path = os.path.join(P.resolve_profile(explicit=embedded_profile).data_dir,
                              "embed_cache.sqlite")

    def _rows():
        con = sqlite3.connect(cache_path)
        try:
            ph = ",".join("?" for _ in hashes)
            return con.execute(f"SELECT count(*) FROM embed_cache WHERE content_hash IN ({ph})",
                               hashes).fetchone()[0]
        finally:
            con.close()

    assert _rows() == len(v1_chunks) > 0, "precondition: v1 was embedded while it was current"
    S._redact_document("d_ver")
    assert _rows() == 0, "a superseded version's vectors survived redaction"
