"""Additive auto-specialization (CG 2.1 B1) — canongraph/auto_schema.py.

The GLiNER2 model is replaced by a FAKE spotter here (CI has no weights): it types nothing with
the base schema (so every mined span is "poorly typed") and, once a candidate type is in the
schema, types every occurrence of the candidate's instances as that type. That isolates what this
module decides — mining, the bars, the duplicate checks, the budget, the apply/undo path — from
what the model happens to say. `scripts/demo_zero_config.py` runs the real model end to end.
"""
import re

import pytest

from canongraph import auto_schema as A

VESSEL_DOCS = {
    "fleet-report.md": (
        "Fleet report. Our vessels such as MV Aurora Star, MV Coral Bay and MV Baltic Dawn "
        "completed 41 voyages in Q2. The vessel MV Aurora Star was dry-docked in May. "
        "MV Coral Bay, a bulk carrier, moved 80,000 tonnes."),
    "ops-memo.md": (
        "Operations memo. Charter rates rose for vessels including MV Baltic Dawn and MV Northern "
        "Light. The vessel MV Northern Light is a tanker based in Rotterdam. MV Coral Bay and "
        "other vessels will be inspected in July."),
    "copy-of-fleet-report.md": None,     # filled below: an exact copy — NOT independent
}
VESSEL_DOCS["copy-of-fleet-report.md"] = VESSEL_DOCS["fleet-report.md"]


class _FakeSchema:
    def __init__(self):
        self.keys = []

    def entities(self, d):
        self.keys = list(d)
        return self

    def relations(self, d):
        return self

    def structure(self, *_a, **_k):
        return self


class _FakeModel:
    def create_schema(self):
        return _FakeSchema()


class FakeSpotter:
    """Types nothing under the base schema; under a schema holding `target`, types every
    occurrence of `instances` as `target` at 0.95."""

    def __init__(self, target_instances):
        self.target_instances = target_instances    # {type_key: [surface, ...]}
        self._m = _FakeModel()

    def model(self):
        return self._m

    def find_threshold(self):
        return 0.85

    def _raw(self, text, schema, threshold):
        return {"keys": list(schema.keys), "text": text}

    def _all_typed_spans(self, text, raw):
        out = []
        for key, names in self.target_instances.items():
            if key not in raw["keys"]:
                continue
            for n in names:
                for m in re.finditer(re.escape(n), text):
                    out.append({"start": m.start(), "end": m.end(), "text": n,
                                "entity_type": key, "confidence": 0.95})
        return out


@pytest.fixture()
def mem(tmp_path, monkeypatch):
    monkeypatch.setenv("CANONGRAPH_HOME", str(tmp_path / "home"))
    for v in ("CG_TOPOLOGY", "CG_DATA_DIR", "CG_BACKEND", "CANONGRAPH_PROFILE", "CG_READ_ONLY",
              "CG_TOKENS", "CG_SPOTTER", "CANONGRAPH_LOCK_MEMORIES", "CG_AUTO_SCHEMA_BUDGET"):
        monkeypatch.delenv(v, raising=False)
    import canongraph.server as S
    from canongraph.profile import set_active_profile
    S._reset_backend()
    S.create_profile("ships")             # no template -> the universal default
    set_active_profile("ships")
    S._reset_backend()
    yield S
    S._reset_backend()


def _ingest(S, docs):
    for doc_id, text in docs.items():
        S.ingest_document(doc_id, text, source=doc_id)


VESSELS = ["MV Aurora Star", "MV Coral Bay", "MV Baltic Dawn", "MV Northern Light"]


# ── mining ────────────────────────────────────────────────────────────────────────────────────

def test_mining_finds_instances_of_a_kind_from_hearst_style_patterns():
    chunk = {"text": VESSEL_DOCS["fleet-report.md"], "doc_id": "d", "chunk_id": "c"}
    spans = A.mine(chunk, "k")
    vessel = {s.surface for s in spans if s.head == "vessel"}
    assert {"MV Aurora Star", "MV Coral Bay", "MV Baltic Dawn"} <= vessel
    assert all(chunk["text"][s.start:s.end] == s.surface for s in spans)
    assert "carrier" in {s.head for s in spans}              # the appositive "a bulk carrier"


def test_vague_heads_and_org_suffixes_are_never_kinds():
    chunk = {"text": "Things such as Alpha Beta and Gamma Delta. Acme Inc, Bolt Inc and Crux Inc "
                     "and other companies.", "doc_id": "d", "chunk_id": "c"}
    heads = {s.head for s in A.mine(chunk, "k")}
    assert not heads & {"thing", "company", "inc"}


def test_poorly_typed_means_unmatched_low_confidence_generic_or_ambiguous():
    s = A.Span("MV Coral Bay", "vessel", "d", "k", "c", 10, 22, "x")
    assert A.poorly_typed(s, [], 0.85)
    assert A.poorly_typed(s, [{"start": 10, "end": 22, "entity_type": "product", "confidence": 0.6}], 0.85)
    assert A.poorly_typed(s, [{"start": 10, "end": 22, "entity_type": "topic", "confidence": 0.99}], 0.85)
    assert A.poorly_typed(s, [{"start": 10, "end": 22, "entity_type": "product", "confidence": 0.95},
                              {"start": 10, "end": 22, "entity_type": "place", "confidence": 0.93}], 0.85)
    assert not A.poorly_typed(s, [{"start": 10, "end": 22, "entity_type": "product",
                                   "confidence": 0.97}], 0.85)


def test_a_word_an_existing_description_already_claims_is_a_duplicate():
    from canongraph.topology import load_topology
    topo = load_topology("topologies/universal.yaml")
    assert A.lexical_duplicate("company", topo) == "organization"     # its description lists it
    assert A.lexical_duplicate("framework", topo) is None          # technology is a PACK type
    assert A.pack_claims("framework", topo) == "software"            # ... so the pack claims it
    assert A.lexical_duplicate("vessel", topo) is None


# ── the pass ──────────────────────────────────────────────────────────────────────────────────

def test_a_grounded_kind_is_planned_and_copies_do_not_count_as_independent(mem):
    """DELIBERATE-BREAK (applied, failed, restored): keying independence by doc_id instead of the
    version's content hash in `current_chunks` let the exact copy count as a second document and
    the vessel type was planned from one real source."""
    S = mem
    _ingest(S, {"fleet-report.md": VESSEL_DOCS["fleet-report.md"],
                "copy-of-fleet-report.md": VESSEL_DOCS["copy-of-fleet-report.md"]})
    rep = A.plan_pass(S._store(), S._topo(), spotter=FakeSpotter({"vessel": VESSELS}),
                      use_llm=False)
    # one document + its exact copy = ONE independent source: below the 2-document bar
    assert not rep["apply"]
    _ingest(S, {"ops-memo.md": VESSEL_DOCS["ops-memo.md"]})
    rep = A.plan_pass(S._store(), S._topo(), spotter=FakeSpotter({"vessel": VESSELS}),
                      use_llm=False)
    (c,) = rep["apply"]
    assert c.key == "vessel" and c.grounding["gliner2_documents"] == 2
    assert c.grounding["gliner2_spans"] >= 5


def test_spans_the_ontology_already_types_confidently_are_not_evidence(mem):
    S = mem
    _ingest(S, {k: v for k, v in VESSEL_DOCS.items()})

    class Confident(FakeSpotter):
        def _all_typed_spans(self, text, raw):
            # the base schema types every vessel as a product at 0.97
            return [{**t, "entity_type": "product", "confidence": 0.97}
                    for t in FakeSpotter({"x": VESSELS})._all_typed_spans(
                        text, {"keys": ["x"], "text": text})]

    rep = A.plan_pass(S._store(), S._topo(), spotter=Confident({}), use_llm=False)
    assert not rep["apply"]
    assert any(c["type"] == "vessel" and c["status"] == "well_typed" for c in rep["candidates"])


def test_gliner2_must_attest_the_candidate_itself(mem):
    S = mem
    _ingest(S, {k: v for k, v in VESSEL_DOCS.items()})
    rep = A.plan_pass(S._store(), S._topo(), spotter=FakeSpotter({}), use_llm=False)
    assert not rep["apply"]
    assert any(c["type"] == "vessel" and c["status"] == "ungrounded" for c in rep["candidates"])


def test_the_budget_caps_auto_types(mem, monkeypatch):
    """DELIBERATE-BREAK (applied, failed, restored): replacing `min(room, MAX_PER_PASS)` with
    `MAX_PER_PASS` in plan_pass applied the vessel type with a budget of 0 and this test failed."""
    S = mem
    _ingest(S, {k: v for k, v in VESSEL_DOCS.items()})
    monkeypatch.setattr(A, "auto_types", lambda log: [{"type": f"t{i}"} for i in range(8)])
    rep = A.plan_pass(S._store(), S._topo(), spotter=FakeSpotter({"vessel": VESSELS}),
                      use_llm=False)
    assert not rep["apply"] and rep["budget"]["left"] == 0
    assert any(c["status"] == "over_budget" for c in rep["candidates"])


def test_apply_is_an_undoable_schema_event_by_system_auto_schema(mem, monkeypatch):
    """DELIBERATE-BREAK (applied, failed, restored): passing `actor=None` in apply_candidates made
    the event's actor the configured user, `auto_types`/`activity` came back empty and this test
    failed."""
    S = mem
    from canongraph import schema_ops
    _ingest(S, {k: v for k, v in VESSEL_DOCS.items()})
    seen = []
    A.on_activity(seen.append)
    try:
        rep = A.plan_pass(S._store(), S._topo(), spotter=FakeSpotter({"vessel": VESSELS}),
                          use_llm=False)
        done = A.apply_candidates(
            S._resolved(), rep["apply"],
            apply_fn=lambda r, op, p, **kw: S._schema_apply_sync(schema_ops.apply, r, op, p, **kw))
    finally:
        A._LISTENERS.remove(seen.append)
    assert done[0]["applied"], done
    S._reset_backend()
    topo = S._topo()
    assert topo.entity("vessel") is not None and topo.entity("vessel").description
    act = A.activity(S._store())
    assert act[0]["kind"] == "type_added" and act[0]["undoable"]
    assert [t["type"] for t in A.auto_types(S._store())] == ["vessel"]
    assert seen and seen[0]["kind"] == "auto_schema.type_added" and seen[0]["undo"]["change_id"]
    # a second pass adds nothing (it exists now)
    rep2 = A.plan_pass(S._store(), S._topo(), spotter=FakeSpotter({"vessel": VESSELS}),
                       use_llm=False)
    assert not rep2["apply"]
    # UNDO: the add is retired (data kept), and it no longer counts against the budget
    out = S._schema_apply_sync(schema_ops.undo, S._resolved(), act[0]["change_id"])
    assert not out.get("error"), out
    S._reset_backend()
    assert S._topo().entity("vessel").retired
    assert A.auto_types(S._store()) == []


def test_auto_schema_never_renames_merges_or_retires():
    """Only `add_type` is ever applied automatically — the verbs that change a person's mental
    model stay proposals."""
    import inspect
    src = inspect.getsource(A.apply_candidates)
    assert '"add_type"' in src
    for verb in ("rename_type", "retire_type", "merge", "rename_property", "retarget"):
        assert verb not in src


def test_the_server_pass_is_refused_when_memories_are_locked(mem, monkeypatch):
    S = mem
    monkeypatch.setenv("CANONGRAPH_LOCK_MEMORIES", "1")
    out = S._auto_schema_pass(force=True)
    assert "skipped" in out and "LOCK_MEMORIES" in out["skipped"]


def test_rest_auto_schema_activity_and_dry_run(mem, monkeypatch):
    from starlette.testclient import TestClient
    S = mem
    monkeypatch.setenv("CG_AUTH_TOKEN", "secret")
    c = TestClient(S.build_http_app())
    h = {"Authorization": "Bearer secret"}
    r = c.get("/api/v1/schema/auto/activity", headers=h).json()
    assert r["activity"] == [] and r["budget"] == 8
    r = c.post("/api/v1/schema/auto", headers=h, json={"dry_run": True})
    assert r.status_code == 200


def test_a_recurring_attribute_is_proposed_as_a_property_never_applied(mem):
    """Properties are PROPOSED: schema_ops has no inverse for `property_added`, and every
    automatic change must be undoable."""
    S = mem
    docs = {
        "a.md": "MV Aurora Star's gross tonnage is 41,000. MV Coral Bay's gross tonnage is 9,500. "
                "The gross tonnage of MV Baltic Dawn is 38,200.",
        "b.md": "MV Northern Light's gross tonnage is 62,000. MV Coral Bay's gross tonnage was "
                "9,400 before the refit.",
    }
    _ingest(S, docs)

    class Typed(FakeSpotter):
        def _all_typed_spans(self, text, raw):
            return [{**t, "entity_type": "organization"} for t in FakeSpotter({"x": VESSELS})
                    ._all_typed_spans(text, {"keys": ["x"], "text": text})]

    rep = A.plan_pass(S._store(), S._topo(), spotter=Typed({}), use_llm=False)
    (p,) = rep["property_proposals"]
    assert (p["type"], p["property"], p["documents"]) == ("organization", "gross_tonnage", 2)
    assert not rep["apply"]
    import inspect
    assert "add_property" not in inspect.getsource(A.apply_candidates)


def test_an_automatic_schema_change_keeps_the_extraction_queue(mem, monkeypatch):
    """Job safety: the auto pass applies through `_apply_schema_job_safe`, which never calls
    `_reset_backend()` — queued extraction jobs, the job store and the store handle all survive,
    and the new type is live on the SAME store.

    DELIBERATE-BREAK (applied, failed, restored): pointing `_auto_schema_pass` back at
    `_schema_apply_sync(schema_ops.apply, …)` bumped the extraction generation (queued jobs
    dropped) and this test failed on the generation / queued-job assertions."""
    S = mem
    from canongraph import extraction_jobs as xj
    _ingest(S, {k: v for k, v in VESSEL_DOCS.items()})
    store_before = S._store()
    # a queued job that must survive (a worker that never runs, so it stays queued)
    # its own queue: a real worker left by an earlier test still waits on the shared one
    import queue
    monkeypatch.setattr(xj, "_Q", queue.Queue())
    monkeypatch.setattr(xj, "_THREAD", type("T", (), {"is_alive": lambda self: True})())
    xj.submit({"profile": "ships", "data_dir": S._resolved().data_dir, "doc_id": "later.md",
               "version_id": None})
    gen, queued = xj.generation(), xj._Q.qsize()
    monkeypatch.setattr(A, "plan_pass", lambda *a, **k: _real_plan(S))
    from canongraph import packs
    monkeypatch.setattr(packs, "plan", lambda *a, **k: {"activate": [], "packs": {}})
    rep = S._auto_schema_pass(force=True)
    assert [a["applied"] for a in rep["applied"]] == [True], rep.get("applied")
    assert xj.generation() == gen and xj._Q.qsize() == queued     # nothing dropped
    assert S._store() is store_before                               # same handle, re-bound
    assert S._topo().entity("vessel") is not None
    S.ingest([{"kind": "entity", "entity_type": "vessel", "entity_key": "MV Coral Bay",
               "payload": {"properties": {"name": "MV Coral Bay"}}}])   # the store accepts it
    xj.reset()


def _real_plan(S):
    return _ORIG_PLAN(S._store(), S._topo(), spotter=FakeSpotter({"vessel": VESSELS}),
                      use_llm=False)


_ORIG_PLAN = A.plan_pass


def test_the_auto_schema_plan_is_a_read_any_reader_may_make(mem, monkeypatch):
    """2.1 gap 6: `GET /v1/schema/auto` is the dry run — readable by a reader token, writes
    nothing (not even the in-process 'already handled' marker), and says WHY; applying stays a
    POST, admin-gated.

    DELIBERATE-BREAK (applied, failed, restored): the GET calling `_auto_schema_pass` with the
    admin gate on — the reader got `skipped` with no plan and the `why` assert failed."""
    from starlette.testclient import TestClient
    S = mem
    monkeypatch.setenv("CG_TOKENS", "r:tokR:reader")
    head = S._store().head_event_id()
    c = TestClient(S.build_http_app())
    h = {"Authorization": "Bearer tokR"}
    r = c.get("/api/v1/schema/auto", headers=h)
    assert r.status_code == 200, r.text
    body = r.json()
    assert "skipped" not in body and body["dry_run"] is True and "why" in body, body
    assert S._store().head_event_id() == head
    assert S._AUTO_SCHEMA_SEEN.get(S._resolved().data_dir or S._resolved().name) is None
    assert c.post("/api/v1/schema/auto", headers=h, json={}).status_code == 403
