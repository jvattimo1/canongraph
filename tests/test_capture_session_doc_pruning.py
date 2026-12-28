"""Fable P5/F5: session documents are stamped at confidence 0.5 and, under the bundled
topology's default `pruning:` policy (documents: soft, ttl_days: 45, protect_verified: true),
age out via `prune apply` while a curated/verified document — and an explicit, non-transcript
`ingest_document` call — is unaffected.
"""
import shutil
import tempfile

import canongraph.server as S

OLD = "2019-01-01T00:00:00+00:00"   # far older than the 45-day topology TTL


def _setup(monkeypatch):
    d = tempfile.mkdtemp()
    monkeypatch.setenv("CG_BACKEND", "embedded")
    monkeypatch.setenv("CG_DATA_DIR", d)
    monkeypatch.setenv("CG_TOPOLOGY", "topologies/buyout-pe.yaml")
    monkeypatch.delenv("CG_READ_ONLY", raising=False)
    monkeypatch.delenv("CG_PRUNE_TTL_DAYS", raising=False)
    monkeypatch.delenv("CG_PRUNE_MIN_CONFIDENCE", raising=False)
    S._reset_backend()
    return d


def _teardown(d):
    log, graph = S._backend()
    log.close()
    graph.close()
    S._reset_backend()
    shutil.rmtree(d, ignore_errors=True)


def test_bundled_topology_carries_documents_pruning_policy(monkeypatch):
    d = _setup(monkeypatch)
    try:
        t = S._topo()
        assert t.pruning is not None
        assert t.pruning.documents.tier == "soft"
        assert t.pruning.documents.ttl_days == 45
        assert t.pruning.documents.protect_verified is True
        assert t.pruning.default.tier == "exempt"
    finally:
        _teardown(d)


def test_old_session_doc_demotes_curated_verified_doc_does_not(monkeypatch):
    d = _setup(monkeypatch)
    try:
        # An old session-transcript capture, stamped confidence 0.5 -- exactly what
        # ingest_transcript's write path does.
        S._ingest_document_impl("session-old", "A trivial old session archive.",
                               source="session:old-1", observed_at=OLD,
                               confidence=0.5)
        # An old, human-VERIFIED curated document -- protect_verified shields it even though
        # it's just as old.
        S.ingest([{"kind": "document", "observed_at": OLD, "verified": True,
                  "payload": {"doc_id": "curated-verified",
                              "text": "A deliberately curated, human-confirmed note.",
                              "source": "curated"}}])
        # An old, NON-verified curated document (no confidence stamp) -- this one is NOT
        # protected by protect_verified and DOES fall under the same documents: ttl_days=45
        # rule (pruning selects on age here, not on the session-vs-curated distinction).
        S.ingest([{"kind": "document", "observed_at": OLD,
                  "payload": {"doc_id": "curated-unverified",
                              "text": "An old curated note nobody ever verified.",
                              "source": "curated"}}])

        result = S.prune()   # no override -- relies on the bundled topology's own ttl_days=45
        assert result["demoted"] >= 1

        from canongraph import prune as P
        demoted_doc_ids = {p["target"]["doc_id"] for p in P.current_demotions(S._store())
                           if p["target"].get("type") == "document"}
        assert "session-old" in demoted_doc_ids
        assert "curated-unverified" in demoted_doc_ids
        assert "curated-verified" not in demoted_doc_ids   # shielded by protect_verified
    finally:
        _teardown(d)


def test_fresh_session_doc_not_demoted_by_age(monkeypatch):
    d = _setup(monkeypatch)
    try:
        S._ingest_document_impl("session-fresh", "A brand new session archive.",
                               source="session:new-1", confidence=0.5)
        result = S.prune()
        assert result["demoted"] == 0 or result.get("message")

        from canongraph import prune as P
        demoted_doc_ids = {p["target"]["doc_id"] for p in P.current_demotions(S._store())
                           if p["target"].get("type") == "document"}
        assert "session-fresh" not in demoted_doc_ids
    finally:
        _teardown(d)


def test_explicit_ingest_document_is_not_stamped_with_confidence(monkeypatch):
    """An explicit, user-driven ingest_document call (NOT the session-transcript path) keeps its
    unstamped (None) confidence — only ingest_transcript's write path stamps 0.5."""
    d = _setup(monkeypatch)
    try:
        S.ingest_document("my-note", "Something I want to remember.", source="me")
        log, _ = S._backend()
        doc_events = [ev for ev in log.read_events()
                     if ev["kind"] == "document"
                     and (ev["payload"] or {}).get("doc_id") == "my-note"]
        assert len(doc_events) == 1
        assert doc_events[0].get("confidence") is None
    finally:
        _teardown(d)
