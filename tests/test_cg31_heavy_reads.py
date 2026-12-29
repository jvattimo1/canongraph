"""cg31 — the schema plan (it runs the extraction model over documents) is never computed in the
desktop engine's API process: the worker builds it, the engine serves the saved one.

Deliberate break (applied, seen to fail, reverted): auto_schema_plan_view ignoring
`derived.stale_reads_ok()` (always computing) -> test_the_engine_never_plans_on_the_request fails
(1 call to the planner on the request).
"""
import pytest
from starlette.testclient import TestClient


@pytest.fixture()
def S(tmp_path, monkeypatch):
    monkeypatch.setenv("CANONGRAPH_HOME", str(tmp_path / "home"))
    for v in ("CG_TOPOLOGY", "CG_DATA_DIR", "CG_BACKEND", "CANONGRAPH_PROFILE", "CG_READ_ONLY",
              "CG_TOKENS", "CG_AUTH_TOKEN", "CG_SPOTTER", "CG_EXTRACTION_MODE"):
        monkeypatch.delenv(v, raising=False)
    from canongraph import profile as P
    import canongraph.server as Srv
    P.create_profile("h", topology_src="canongraph/topologies/universal.yaml")
    P.set_active_profile("h")
    Srv._reset_backend()
    Srv.ingest_document("a.md", "Brindle Analytics reported revenue of $4M.", source="a.md")
    yield Srv
    Srv._reset_backend()


def test_the_engine_never_plans_on_the_request(S, monkeypatch):
    from canongraph import derived
    calls, asked = [], []
    monkeypatch.setattr(S, "_auto_schema_pass", lambda *a, **k: calls.append(a) or {"apply": []})
    monkeypatch.setattr(derived, "request", lambda S_, name, force=False: asked.append(name))
    monkeypatch.setenv("CG_EXTRACTION_MODE", "process")
    cl = TestClient(S.build_rest_app())
    first = cl.get("/v1/schema/auto").json()
    assert first.get("pending") is True and calls == [] and asked == ["schema_auto_plan"]
    derived.build(S, "schema_auto_plan")          # what the worker does
    assert len(calls) == 1
    got = cl.get("/v1/schema/auto").json()
    assert got.get("pending") is None and got["stale"] is False and len(calls) == 1
    S.ingest_document("b.md", "Brindle Analytics has 40 employees.", source="b.md")
    again = cl.get("/v1/schema/auto").json()
    assert again["stale"] is True and len(calls) == 1


def test_elsewhere_the_plan_is_computed_on_the_call(S, monkeypatch):
    calls = []
    monkeypatch.setattr(S, "_auto_schema_pass", lambda *a, **k: calls.append(a) or {"apply": []})
    got = TestClient(S.build_rest_app()).get("/v1/schema/auto").json()
    assert got["dry_run"] is True and len(calls) == 1 and not got.get("pending")


def _other_process_appends(S, name):
    from canongraph.viewer import _open_log_store
    log = _open_log_store(S._resolved())
    try:
        log.append_events([{"kind": "entity", "entity_type": "organization", "entity_key": name,
                            "payload": {"properties": {"name": name}}}])
    finally:
        log.close()


def test_reads_are_served_as_of_the_last_build_only_while_others_write(S, monkeypatch):
    """Deliberate break (applied, seen to fail, reverted): readcache.cached not checking
    `external_only` -> after the person's own write the old queue was served."""
    import time as _t
    from canongraph import namebook, readcache
    readcache.clear()
    assert namebook.settle(S._store())          # the import's own name book is this process writing too
    built = []

    def build():
        built.append(1)
        return {"n": len(built)}
    monkeypatch.setenv("CG_EXTRACTION_MODE", "process")
    assert readcache.cached(S, "q", "k", build) == {"n": 1}
    assert readcache.cached(S, "q", "k", build) == {"n": 1}          # same log: reused
    _other_process_appends(S, "Worker Co")
    assert readcache.cached(S, "q", "k", build) == {"n": 1}          # the worker wrote: as of before
    deadline = _t.time() + 10
    while len(built) < 2 and _t.time() < deadline:                    # ... refreshed off the request
        _t.sleep(0.05)
    assert len(built) == 2
    S.ingest([{"kind": "entity", "entity_type": "organization", "entity_key": "Mine",
               "payload": {"properties": {"name": "Mine"}}}])        # THIS process wrote
    assert readcache.cached(S, "q", "k", build)["n"] == 3            # rebuilt on the request
    monkeypatch.delenv("CG_EXTRACTION_MODE")
    readcache.cached(S, "q", "k", build)
    readcache.cached(S, "q", "k", build)
    assert len(built) == 5, "outside the desktop engine nothing is cached"


def test_an_accept_hands_the_linked_refresh_to_the_worker(S, monkeypatch):
    """In the desktop engine a person's accept answers without re-linking mentions; the worker's
    `relink` task does it, and the result equals re-linking on the spot.

    Deliberate break (applied, seen to fail, reverted): project.HANDOFF ignored in project() ->
    the API process re-linked on the request (refresh_linked called)."""
    from canongraph import bgworker, project
    text = "Brindle Analytics hired Dana Reyes as Chief Revenue Officer."
    S.ingest_document("c.md", text, source="c.md")
    ch = next(c for c in S._store().document_chunks_all() if c["doc_id"] == "c.md")
    p = S.propose(origin="document_extraction", confidence=0.1, change={
        "kind": "entity", "entity_type": "person", "entity_key": "Dana Reyes",
        "properties": {"name": "Dana Reyes"}}, evidence=[{
            "chunk_id": ch["chunk_id"], "doc_id": "c.md", "char_start": text.index("Dana"),
            "char_end": text.index("Dana") + 10}])
    monkeypatch.setenv("CG_EXTRACTION_MODE", "process")
    monkeypatch.setattr(bgworker, "ensure", lambda *a, **k: None)
    S._PROJ = None                                   # installs the hand-off for this process
    calls = []
    real = project.Projector._refresh_linked
    monkeypatch.setattr(project.Projector, "_refresh_linked",
                        lambda self, *a, **k: (calls.append(a), real(self, *a, **k))[1])
    S.accept_proposal(p["proposal_id"])
    assert calls == [], "the accept re-linked on the request"
    js = S._job_store()
    task = js.claim_task("test-owner")
    assert task and task["kind"] == "relink"
    q = "SELECT doc_id, entity_id, source FROM mention WHERE source='linked' ORDER BY 1, 2"
    monkeypatch.delenv("CG_EXTRACTION_MODE")
    bgworker._run_task(S, js, task)                  # what the worker does
    after = [tuple(r.values()) for r in S._store().query(q)]
    S._projector()._refresh_linked(None)             # re-link everything on the spot
    assert [tuple(r.values()) for r in S._store().query(q)] == after
    assert any(r[0] == "c.md" for r in after)


def test_the_trust_index_is_served_recent_in_the_desktop_engine_only(S, monkeypatch):
    """Deliberate break (applied, seen to fail, reverted): trust.index ignoring
    `stale_reads_ok` -> outside the desktop engine the old index was served after a write."""
    import time as _t
    from canongraph.autonomy import trust
    s = S._store()
    first = trust.index(s)
    _other_process_appends(S, "Other Co")
    assert trust.index(s) is not first, "outside the desktop engine the index is exact"
    monkeypatch.setenv("CG_EXTRACTION_MODE", "process")
    second = trust.index(s)
    _other_process_appends(S, "Third Co")
    assert trust.index(s) is second                       # served recent, refreshed off the request
    deadline = _t.time() + 10
    while trust.index(s) is second and _t.time() < deadline:
        _t.sleep(0.05)
    assert trust.index(s) is not second
