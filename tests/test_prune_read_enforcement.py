"""P2 — pruning read-enforcement: demoted documents rank LOWER in search (Fable #20).

A fast unit test for the RRF tier drop-if-zero, plus embedded-backend tests that a demoted document
is DOWN-RANKED (not hidden) by default — demotion is a staleness signal, not removal (that's redact)
— restored to full rank by include_cold, HARD-excluded when the user opts into CG_COLD_PENALTY=0,
and that describe_entity surfaces the demoted flag.
"""
import shutil
import tempfile

import canongraph.server as S


# ── fast unit test: the RRF tier multiply + true drop-if-factor-zero ──────────────────────────────
def test_rrf_tier_excludes_at_zero_downranks_above():
    vr = [{"chunk_id": "a#c0", "text": "a", "source": "A"},
          {"chunk_id": "b#c0", "text": "b", "source": "B"}]
    out = S._rrf_fuse(vr, [], top_k=5, tier={"a#c0": 0.0, "b#c0": 1.0})
    assert {o["chunk_id"] for o in out} == {"b#c0"}          # factor 0.0 truly excludes 'a'
    out2 = S._rrf_fuse(vr, [], top_k=5, tier={"a#c0": 0.5, "b#c0": 1.0})
    assert {o["chunk_id"] for o in out2} == {"a#c0", "b#c0"}  # 0.5 keeps both (down-ranks)
    a = next(o for o in out2 if o["chunk_id"] == "a#c0")
    b = next(o for o in out2 if o["chunk_id"] == "b#c0")
    assert a["score"] < b["score"]                           # demoted chunk ranks lower


def _setup(monkeypatch):
    d = tempfile.mkdtemp()
    monkeypatch.setenv("CG_BACKEND", "embedded")
    monkeypatch.setenv("CG_DATA_DIR", d)
    monkeypatch.setenv("CG_TOPOLOGY", "topologies/buyout-pe.yaml")
    monkeypatch.delenv("CG_READ_ONLY", raising=False)
    monkeypatch.delenv("CG_COLD_PENALTY", raising=False)
    S._reset_backend()
    return d


def _teardown(d):
    log, graph = S._backend()
    log.close()
    graph.close()
    S._reset_backend()
    shutil.rmtree(d, ignore_errors=True)


def _demote_doc(doc_id):
    s = S._store()
    with s.write_lock():
        s.append_events([{"kind": "demotion",
                          "payload": {"target": {"type": "document", "doc_id": doc_id},
                                      "actor": "pruner"}}])
        s.apply_incremental()


def _sources(res):
    return {p["source"] for p in res["passages"]}


TEXT = "Project Falcon revenue grew through enterprise cyber SOC automation"


def test_demoted_doc_downranked_by_default(monkeypatch):
    """New default (CG_COLD_PENALTY=0.3): a demoted (stale) document is DOWN-RANKED, not hidden. It
    stays findable but ranks below a live duplicate on identical text; include_cold restores it to
    full rank."""
    d = _setup(monkeypatch)
    try:
        S.ingest_document("keep", TEXT, source="KEEP")
        S.ingest_document("stale", TEXT, source="STALE")
        assert {"KEEP", "STALE"} <= _sources(S.search("revenue cyber automation", top_k=5))
        _demote_doc("stale")
        res = S.search("revenue cyber automation", top_k=5)
        srcs = _sources(res)
        assert "STALE" in srcs and "KEEP" in srcs            # down-ranked, NOT excluded
        rank = {p["source"]: i for i, p in enumerate(res["passages"])}
        assert rank["KEEP"] < rank["STALE"]                  # live doc outranks the demoted one
        # include_cold lifts the penalty entirely (both back at full rank)
        assert "STALE" in _sources(S.search("revenue cyber automation", top_k=5, include_cold=True))
    finally:
        _teardown(d)


def test_cold_penalty_zero_restores_hard_exclusion(monkeypatch):
    """CG_COLD_PENALTY=0 restores the old hide-from-search behavior for users who want a hard cut."""
    d = _setup(monkeypatch)
    monkeypatch.setenv("CG_COLD_PENALTY", "0")
    try:
        S.ingest_document("keep", TEXT, source="KEEP")
        S.ingest_document("stale", TEXT, source="STALE")
        _demote_doc("stale")
        after = _sources(S.search("revenue cyber automation", top_k=5))
        assert "STALE" not in after and "KEEP" in after      # excluded at penalty 0.0
        cold = _sources(S.search("revenue cyber automation", top_k=5, include_cold=True))
        assert "STALE" in cold                               # include_cold still bypasses
    finally:
        _teardown(d)


def test_old_doc_still_findable_when_best_match(monkeypatch):
    """Recency must NOT bury a relevant doc: an OLD document with a UNIQUE term still surfaces for a
    query only it answers, among a pool of fresher competing documents — the bounded _RECENCY_FLOOR
    keeps recall relevance-first (age re-orders comparable results, it doesn't exclude)."""
    from datetime import datetime, timedelta, timezone
    d = _setup(monkeypatch)
    try:
        old = (datetime.now(timezone.utc) - timedelta(days=2000)).isoformat()
        S.ingest_document("rare", "The zylophonics division led Project Falcon revenue.",
                          source="RARE", observed_at=old)
        for i in range(6):                                     # a pool of fresher competing docs
            S.ingest_document(f"noise{i}", f"General cyber SOC automation note {i}.",
                              source=f"NOISE{i}")
        res = S.search("zylophonics", top_k=5)
        assert "RARE" in {p["source"] for p in res["passages"]}   # still findable as the best match
    finally:
        _teardown(d)


def test_search_passages_carry_age_days(monkeypatch):
    """Age-aware recall: each returned passage reports how old it is (whole days) so the model can
    prefer recent information and reason about staleness explicitly."""
    from datetime import datetime, timedelta, timezone
    d = _setup(monkeypatch)
    try:
        old = (datetime.now(timezone.utc) - timedelta(days=100)).isoformat()
        S.ingest_document("aged", TEXT, source="AGED", observed_at=old)
        res = S.search("revenue cyber automation", top_k=3)
        assert res["passages"]
        p = next(p for p in res["passages"] if p["source"] == "AGED")
        assert p.get("age_days") is not None and p["age_days"] >= 99   # ~100 days old
    finally:
        _teardown(d)


def test_describe_entity_surfaces_demoted_flag(monkeypatch):
    d = _setup(monkeypatch)
    try:
        S.ingest([{"kind": "entity", "entity_type": "company", "entity_key": "Acme",
                   "payload": {"properties": {"name": "Acme"}}}])
        assert S.describe_entity("Acme")["demoted"] is False
        s = S._store()
        with s.write_lock():
            s.append_events([{"kind": "demotion",
                              "payload": {"target": {"type": "entity", "entity_type": "company",
                                                     "key": "Acme"}, "actor": "pruner"}}])
            s.apply_incremental()
        assert S.describe_entity("Acme")["demoted"] is True
    finally:
        _teardown(d)
