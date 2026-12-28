"""Extraction off the request path (Phase 3a, deliverable 4) and a disagreement that reaches a
human with both quotes (deliverable 3c).

A fake model stands in for GLiNER2 — what is under test is the scheduling, batching, durability
and the reconcile path, none of which need 800 MB of weights.
"""
import threading
import time

import pytest
from starlette.testclient import TestClient

from canongraph import extraction_jobs as XJ
from canongraph import server as S
from canongraph import spotter as SP


def _span(text, surface, conf=0.99):
    i = text.index(surface)
    return {"text": surface, "start": i, "end": i + len(surface), "confidence": conf}


PEOPLE = ("Daniel Ferreira", "Samuel Ortega", "Maya Okonkwo", "Priya Venkataraman")
ORGS = ("Harbor Analytics", "Cortland Freight", "Meridian Freight")
ROLES = ("Chief Financial Officer", "Chief Operating Officer", "Chief Executive Officer")


class FakeModel:
    """Types every known name it finds; the property pass attaches every role phrase found.
    `gate` (an Event) blocks extraction until set — to prove ingest does not wait for it."""

    def __init__(self, gate=None):
        self.gate, self.calls = gate, 0

    def create_schema(self):
        return self

    def __getattr__(self, name):          # .entities(...).relations(...).structure(...).field(...)
        return lambda *a, **k: self

    def extract(self, text, schema, **kw):
        self.calls += 1
        if self.gate is not None:
            self.gate.wait(10)
        ents = {"person": [_span(text, p) for p in PEOPLE if p in text],
                "organization": [_span(text, o) for o in ORGS if o in text]}
        roles = [{"role": _span(text, r)} for r in ROLES if r in text]
        return {"entities": ents, "relation_extraction": {}, "person": roles}


@pytest.fixture(autouse=True)
def _clean_spotter():
    SP._reset_for_tests()
    yield
    SP._reset_for_tests()


@pytest.fixture()
def mem(tmp_path, monkeypatch):
    monkeypatch.setenv("CANONGRAPH_HOME", str(tmp_path / "cg"))
    for v in ("CG_TOPOLOGY", "CG_DATA_DIR", "CG_BACKEND", "CANONGRAPH_PROFILE", "CG_READ_ONLY",
              "CG_EXTRACTION_MODE", "CG_AUTO_ACCEPT_MIN", "CG_AUTH_TOKEN", "CG_TOKENS"):
        monkeypatch.delenv(v, raising=False)
    monkeypatch.setenv("CG_SPOTTER", "on")
    from canongraph import profile as P
    P.create_profile("xj", topology_src="topologies/tech-diligence.yaml")
    P.set_active_profile("xj")
    S._reset_backend()
    yield S
    S.wait_for_extraction(30)
    S._reset_backend()


def test_ingest_returns_while_the_model_is_still_running(mem, monkeypatch):
    """THE POINT: the fast path never waits on the model. The fake blocks until released; ingest
    must already have returned `queued`, with the document searchable.

    DELIBERATE-BREAK (applied, failed, restored): `_request_extraction` calling
    `_run_spotter_for_job` directly (the old inline behaviour) — ingest blocked on the gate for its
    full 10 s timeout and returned `done`, failing both the timing and the status assertion."""
    gate = threading.Event()
    monkeypatch.setattr(SP, "model", lambda: FakeModel(gate))
    t0 = time.monotonic()
    out = mem.ingest_document("a.md", "Daniel Ferreira is the Chief Financial Officer of Harbor "
                              "Analytics.", source="a.md")
    assert time.monotonic() - t0 < 5
    assert out["extraction"] == {"status": "queued"}
    assert "spotted" not in out
    assert mem.search("Chief Financial Officer", top_k=1)["passages"]
    st = mem.extraction_status()
    assert st["pending"] == 1 and st["documents"][0]["state"] in ("queued", "running")
    gate.set()
    assert mem.wait_for_extraction(30)
    st = mem.extraction_status()
    assert st["idle"] and st["documents"][0]["state"] == "done"
    assert st["documents"][0]["proposals"] >= 2


def test_findings_are_proposed_in_batches_not_one_projection_each(mem, monkeypatch):
    """Audit #9: 220 findings used to cost 220 projections. Now: one per batch (plus one for the
    batch of automatic acceptances), however many findings there are.

    DELIBERATE-BREAK (applied, failed, restored): `_PROPOSE_BATCH = 1` — seven projections for
    seven findings, failing the bound."""
    monkeypatch.setattr(SP, "model", lambda: FakeModel())
    calls = []
    real = S.Projector.project
    monkeypatch.setattr(S.Projector, "project", lambda self: (calls.append(1), real(self))[1])
    text = ("Daniel Ferreira, Samuel Ortega, Maya Okonkwo and Priya Venkataraman met Harbor "
            "Analytics, Cortland Freight and Meridian Freight.")
    mem.ingest_document("m.md", text, source="m.md")
    before = len(calls)
    assert mem.wait_for_extraction(30)
    rep = [d for d in mem.extraction_status()["documents"] if d["doc_id"] == "m.md"][0]
    assert rep["proposals"] == 7
    assert len(calls) - before <= 2, f"{len(calls) - before} projections for 7 findings"


def test_an_unfinished_job_survives_a_restart(mem, monkeypatch):
    """A job left `running` by a process that died is re-queued when the memory is next opened, and
    runs. DELIBERATE-BREAK (applied, failed, restored): `_recover_extractions` returning before
    `js.recover()` — the job stayed `running` forever."""
    monkeypatch.setattr(SP, "model", lambda: FakeModel())
    monkeypatch.setenv("CG_EXTRACTION_MODE", "inline")
    mem.ingest_document("r.md", "Maya Okonkwo runs Harbor Analytics.", source="r.md")
    monkeypatch.setenv("CG_EXTRACTION_MODE", "background")
    js = mem._job_store()
    version = mem._current_version_id("r.md")
    js.enqueue("r.md", version)
    assert js.claim("r.md", version, "some-other-host-never:999999") is True
    js._exec("UPDATE extraction_job SET owner=? WHERE doc_id='r.md'",
             (f"{__import__('socket').gethostname()}:999999",))    # this host, a dead pid
    mem._reset_backend()
    mem._store()                                  # open -> recover -> worker
    assert mem.wait_for_extraction(30)
    assert mem.extraction_status("r.md")["documents"][0]["state"] == "done"


def test_reingesting_changed_text_supersedes_the_queued_version(mem, monkeypatch):
    gate = threading.Event()
    monkeypatch.setattr(SP, "model", lambda: FakeModel(gate))
    mem.ingest_document("v.md", "Maya Okonkwo leads.", source="v.md")
    mem.ingest_document("v.md", "Maya Okonkwo leads Harbor Analytics.", source="v.md")
    gate.set()
    assert mem.wait_for_extraction(30)
    row = mem._job_store().get("v.md")
    assert row["state"] == "done" and row["version_id"] == mem._current_version_id("v.md")


def test_extraction_off_stays_silent_and_records_no_job(mem, monkeypatch):
    """The CG_SPOTTER off-switch is a configuration choice and stays silent: the response keeps
    its pre-extraction shape (the compatibility contract) and the status route says why."""
    monkeypatch.delenv("CG_SPOTTER")
    out = mem.ingest_document("o.md", "Maya Okonkwo.", source="o.md")
    assert sorted(out) == ["chunks_indexed", "doc_id"]
    st = mem.extraction_status()
    assert st["enabled"] is False and st["documents"][0]["state"] == "none"


def test_the_status_route(mem, monkeypatch):
    monkeypatch.setattr(SP, "model", lambda: FakeModel())
    mem.ingest_document("s.md", "Maya Okonkwo.", source="s.md")
    assert mem.wait_for_extraction(30)
    body = TestClient(S.build_rest_app()).get("/v1/extraction/status").json()
    assert body["enabled"] is True and body["idle"] is True
    assert body["counts"]["done"] == 1
    assert body["documents"][0]["doc_id"] == "s.md"
    one = TestClient(S.build_rest_app()).get("/v1/extraction/status?doc_id=s.md").json()
    assert [d["doc_id"] for d in one["documents"]] == ["s.md"]


# ── 3c: CFO in one document, COO in another ─────────────────────────────────────────────────

DOC_CFO = "Daniel Ferreira is the Chief Financial Officer of Harbor Analytics."
DOC_COO = ("Samuel Ortega said invoices are handled by Daniel Ferreira, whom he described as "
           "the Chief Operating Officer since July.")


def test_a_role_disagreement_across_two_documents_reaches_review_with_both_quotes(mem,
                                                                                  monkeypatch):
    """Measured on the real app before this: 0 conflicts. Two causes, both closed here — the COO
    finding AUTO-ACCEPTED and silently overwrote the CFO, and `role` was not single-valued, so even
    a queued one read as an enrichment. Now the second finding queues as a CONFLICT and each side
    carries the quote that supports it.

    DELIBERATE-BREAK (applied, failed, restored): `_graph_conflict` returning None — the COO row
    auto-accepted, the graph said COO, and no conflict row existed. Separately: dropping the
    property-sentence span from `_entity_evidence` — the known side quoted only "Daniel Ferreira".

    2.1: a single-source finding no longer auto-accepts by default (the type is `earning`), so the
    person type is put on a `trust` override first — the CFO then lands as an `auto` fact, and the
    disagreeing COO finding must RE-OPEN it rather than be suppressed by it or overwrite it.
    DELIBERATE-BREAK (applied, failed, restored): `policy.gates_pass` ignoring `changes_existing`
    and `conflict` — the COO finding auto-accepted over the CFO ("overwrote the graph unreviewed")."""
    from canongraph.autonomy import engine as _auto
    monkeypatch.setattr(SP, "model", lambda: FakeModel())
    _auto.set_override(S, "entity", "person", "trust", "tester")
    mem.ingest_document("minutes.md", DOC_CFO, source="minutes.md")
    assert mem.wait_for_extraction(30)
    dan = mem.describe_entity("Daniel Ferreira")
    assert dan["properties"]["role"] == "Chief Financial Officer"

    mem.ingest_document("call.txt", DOC_COO, source="call.txt")
    assert mem.wait_for_extraction(30)
    assert mem.describe_entity("Daniel Ferreira")["properties"]["role"] == \
        "Chief Financial Officer", "the disagreeing finding overwrote the graph unreviewed"

    body = TestClient(S.build_rest_app()).get("/v1/proposals?facets=1").json()
    assert body["reconcile"]["conflict"] == 1
    row = next(p for p in body["proposals"] if p["reconcile"]["verb"] == "conflict")
    c = row["reconcile"]["conflicts"]["role"]
    assert (c["known"], c["incoming"]) == ("Chief Financial Officer", "Chief Operating Officer")
    known_quotes = " ".join(e["quote"] for e in c["known_evidence"])
    incoming_quotes = " ".join(e["quote"] for e in c["incoming_evidence"])
    assert "Chief Financial Officer" in known_quotes and "minutes.md" in \
        {e["doc_id"] for e in c["known_evidence"]}
    assert "Chief Operating Officer" in incoming_quotes and "call.txt" in \
        {e["doc_id"] for e in c["incoming_evidence"]}
    # the CFO value was the ENGINE's (trust `auto`), so the conflict re-opens it
    assert row["reconcile"].get("reopens"), row["reconcile"]
    dan = mem.describe_entity("Daniel Ferreira")
    assert dan["property_trust"]["role"]["trust"] == "auto"
    assert dan["property_trust"]["role"]["contested"] and dan["property_trust"]["role"]["reopened"]


def test_an_edge_whose_endpoint_the_graph_holds_under_another_type_is_dropped(mem, monkeypatch):
    """Typed-but-wrong across the whole memory, not only the chunk: the model offered
    `measures(metric -> organization)` with head "Harbor Analytics", which it did not type in this
    chunk (unknown) — but the GRAPH holds Harbor Analytics as an organization. Unknown to the
    chunk is not unknown to the memory.

    DELIBERATE-BREAK (applied, failed, restored): `_graph_types` returning set() — the mistyped
    edge was proposed and `dropped_mistyped` stayed 0."""
    monkeypatch.setenv("CG_EXTRACTION_MODE", "inline")
    mem.ingest([{"kind": "entity", "entity_type": "organization", "entity_key": "Harbor Analytics",
                 "payload": {"properties": {"name": "Harbor Analytics"}}}])
    # (CG 2.7: the tail used to be the span "Harbor Analytics grew" — a phrase ending in a
    # lowercase word, which the admission gate now rejects before this check can see it.)
    text = "Harbor Analytics grew 70% of recurring revenue at Lantern Freight this year."

    class RelModel(FakeModel):
        def extract(self, t, schema, **kw):
            return {"entities": {}, "relation_extraction": {"measures": [
                {"head": _span(t, "Harbor Analytics"), "tail": _span(t, "Lantern Freight")}]}}

    monkeypatch.setattr(SP, "model", lambda: RelModel())
    out = mem.ingest_document("g.md", text, source="g.md")
    assert out["spotted"]["dropped_mistyped"] == 1
    assert not [p for p in mem.list_proposals()["proposals"]
                if p["change"].get("kind") == "relationship"]


def test_ingest_file_forwards_the_extraction_block(mem, monkeypatch, tmp_path):
    """The app's only ingest path. DELIBERATE-BREAK (applied, failed, restored): dropping the
    `extraction` forward in `ingest_file` — the frozen smoke gate reported "extraction was not
    queued: None" (which is how this was found)."""
    monkeypatch.setattr(SP, "model", lambda: FakeModel())
    monkeypatch.setenv("CG_INGEST_ROOTS", str(tmp_path))
    f = tmp_path / "n.txt"
    f.write_text("Maya Okonkwo runs Harbor Analytics.")
    out = mem.ingest_file(str(f))
    assert out["extraction"]["status"] == "queued"


def test_a_slow_model_pass_never_holds_up_the_next_documents_extraction():
    """⚠️ THE FAST PATH MUST NEVER WAIT ON THE MODEL. One worker used to run a document's GLiNER2
    pass AND its local-model pass before starting the next document — measured 428 s to 15+ min to
    get five documents in with the model on, against 4 s off. The model now has its own lane.

    DELIBERATE-BREAK (applied, failed, restored): calling the model pass inline inside the
    extraction runner (instead of `submit_model_pass`) blocks doc-2's extraction behind the gate
    and fails the `extracted` assertion."""
    import threading
    from canongraph import extraction_jobs as X

    X.reset()
    gate = threading.Event()
    extracted, modeled = [], []

    def model_pass(job):
        gate.wait(10)                       # a slow local model
        modeled.append(job["doc_id"])

    def runner(job):
        extracted.append(job["doc_id"])     # the fast GLiNER2 pass
        X.submit_model_pass({"doc_id": job["doc_id"]}, model_pass)

    X.set_runner(runner)
    try:
        X.submit({"doc_id": "d1"})
        X.submit({"doc_id": "d2"})
        deadline = __import__("time").monotonic() + 5
        while len(extracted) < 2 and __import__("time").monotonic() < deadline:
            __import__("time").sleep(0.01)
        assert extracted == ["d1", "d2"], "doc 2's extraction waited on doc 1's model pass"
        assert modeled == [] and not X.idle() and X.extraction_idle()
    finally:
        gate.set()
        assert X.wait_idle(10)
        X.set_runner(None)
    assert modeled == ["d1", "d2"]


def test_a_job_that_outlived_its_memory_home_creates_nothing(tmp_path, monkeypatch):
    """A job queued in one memory home and run after the process's home changed (a test's
    isolated home torn down) used to RESOLVE its profile under the new home — and resolving
    "default" where none exists creates it. The release gate caught a `default` memory appearing
    under the process-level home after the suite. The job is now dropped before any resolution.

    DELIBERATE-BREAK (applied, failed, restored): removing the `_job_home_ok` check from
    `server._run_extraction_job` — `default` was created in the second home."""
    import canongraph.server as S
    from canongraph import extraction_jobs as X
    a, b = tmp_path / "home-a", tmp_path / "home-b"
    b.mkdir()
    monkeypatch.setenv("CANONGRAPH_HOME", str(a))
    job = {"profile": "default", "data_dir": str(a / "default"), "doc_id": "x.md",
           "version_id": "v1", "home": X._home()}
    monkeypatch.setenv("CANONGRAPH_HOME", str(b))
    S._reset_backend()
    for run in (S._run_extraction_job, S._run_model_pass_job, S._run_auto_schema_model_job):
        run(dict(job, per_chunk=[]))
    assert list(b.iterdir()) == [], "a stale job created a memory in a home it never belonged to"


class _JitterModel(FakeModel):
    """FakeModel whose calls finish out of order (a random sleep per call)."""

    def extract(self, text, schema, **kw):
        import random
        time.sleep(random.random() * 0.02)
        return super().extract(text, schema, **kw)


def test_chunks_read_concurrently_give_the_same_findings_in_the_same_order(mem, monkeypatch):
    """cg29: the extract worker reads a document's chunks concurrently (`_spotter_parallel`). The
    findings — and so every proposal, in order — must equal the one-at-a-time pass.

    DELIBERATE-BREAK (applied, failed, restored): collecting results with `as_completed` instead of
    `map` — the per-chunk order followed completion order and the findings differed."""
    monkeypatch.setenv("CG_EXTRACTION_MODE", "inline")
    monkeypatch.setattr(SP, "model", lambda: _JitterModel())
    paras = [f"{PEOPLE[i % 4]} is the {ROLES[i % 3]} of {ORGS[i % 3]}. " * 3 for i in range(24)]
    text = "\n\n".join(p + ("filler words. " * 60) for p in paras)
    mem.ingest_document("long.md", text, source="long.md")

    def run(width):
        monkeypatch.setenv("CG_SPOTTER_PARALLEL", str(width))
        collect = {}
        mem._spotter_pass("long.md", collect=collect)
        return [(c["chunk_id"], sorted((e["text"], e.get("entity_type"), e["start"])
                                       for e in f.get("entities") or []))
                for c, f in collect["per_chunk"]]
    one = run(1)
    assert len(one) > 3
    assert run(4) == one
