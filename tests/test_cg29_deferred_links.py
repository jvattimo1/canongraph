"""cg29 — the extract worker defers the 'linked'/'coref' mention refresh and re-links the union
later (canongraph/project.py). After the flush the mention table must be EXACTLY what refreshing
after every projection gives — which the incremental==rebuild invariant pins to a full rebuild.

Deliberate break (applied, failed, reverted): `flush_linked` re-linking only the pending DOCUMENTS
(dropping the pending entity ids) — the document that names a later-added company, but was not
itself in any changed batch, kept no linked row for it.
"""
import pytest


def _ent(entity_type, **props):
    return {"kind": "entity", "entity_type": entity_type, "payload": {"properties": props}}


def _mentions(S):
    return sorted((r["chunk_id"], r["entity_id"], r["source"], r["char_start"], r["char_end"])
                  for r in S._store().query(
                      "SELECT chunk_id, entity_id, source, char_start, char_end FROM mention "
                      "WHERE source IN ('linked', 'coref')"))


@pytest.fixture
def memory(monkeypatch, tmp_path):
    import canongraph.server as S
    from canongraph import profile as P
    monkeypatch.setenv("CANONGRAPH_HOME", str(tmp_path))
    for var in ("CG_TOPOLOGY", "CG_DATA_DIR", "CG_BACKEND", "CANONGRAPH_PROFILE",
                "CG_WORKER_LANE", "CG_SPOTTER"):
        monkeypatch.delenv(var, raising=False)
    monkeypatch.setenv("CG_EMBEDDER", "model2vec")
    P.create_profile("work", topology_src="topologies/buyout-pe.yaml")
    P.set_active_profile("work")
    S._reset_backend()
    yield S
    S._reset_backend()


def test_deferred_relinking_equals_a_full_rebuild(memory, monkeypatch):
    S = memory
    from canongraph import project
    S.ingest_document("memo.md", "Acme Corp signed with Beta Holdings. Acme Corp then hired "
                                 "Dana Reyes. The company grew. Beta Holdings invested again.")
    S.ingest_document("note.md", "Gamma Labs competes with Acme Corp. It is smaller.")
    monkeypatch.setenv("CG_WORKER_LANE", "extract")           # the extract worker's projections
    assert project.defer_linked_enabled()
    S.ingest([_ent("company", name="Acme Corp")])
    S.ingest([_ent("company", name="Beta Holdings"), _ent("company", name="Gamma Labs")])
    assert project.pending_linked(S._store())["entities"], "nothing was deferred"
    S._flush_linked()
    assert project.pending_linked(S._store()) == {"docs": [], "entities": []}
    deferred = _mentions(S)
    assert any(m[2] == "linked" for m in deferred)
    monkeypatch.delenv("CG_WORKER_LANE")
    with S._store().write_lock():
        S._projector().rebuild_from_log(floor=S._demote_floor())
    assert _mentions(S) == deferred


def test_the_extract_lane_flushes_what_its_passes_deferred_when_idle(memory, monkeypatch):
    """The whole-memory passes and worker tasks project too (deferred in the extract lane); an idle
    lane must re-link them rather than leave mention rows stale until the next batch.

    Deliberate break (applied, failed, reverted): removing the idle flush from `run_extract` —
    `linked_pending` still held the entities when the lane exited."""
    S = memory
    from canongraph import bgworker, project
    S.ingest_document("memo.md", "Acme Corp signed with Beta Holdings.")
    monkeypatch.setenv("CG_WORKER_LANE", "extract")
    monkeypatch.setenv("CG_WORKER_IDLE_EXIT", "5")
    monkeypatch.setenv("CG_EXTRACTION_MODE", "worker")
    S.ingest([_ent("company", name="Acme Corp")])           # a pass's projection, deferred
    assert project.pending_linked(S._store())["entities"]
    bgworker._STOP.clear()
    bgworker.run_extract(S)                                   # returns once idle
    assert project.pending_linked(S._store()) == {"docs": [], "entities": []}
    held = S._job_store().get_control("linked_pending") or {}
    assert not held.get("entities") and not held.get("docs")
    assert any(m[2] == "linked" for m in _mentions(S))
