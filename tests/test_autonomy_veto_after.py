"""Veto AFTER (2.1): with a local model configured, gate-passing findings are written as
TENTATIVE at once — the fast lane never waits for the model; the model lane then checks each, and
a doubted tentative fact leaves the graph for Needs you through one undoable activity entry."""
import math

import pytest
from starlette.testclient import TestClient

from canongraph import llm
from canongraph.autonomy import engine, scoring
from tests.autonomy_fixtures import find, mem  # noqa: F401
from tests.test_llm_score import FakeLogprobs

DOC = "Tom Albrecht and Rachel Kim met Kestrel Growth Partners."


@pytest.fixture()
def model(monkeypatch):
    llm._reset_for_tests()
    f = FakeLogprobs()
    llm.set_endpoint(f.url, "k", "qwen3.5-4b-q4km", "a" * 64)
    monkeypatch.setenv("CG_CONDUCTOR", "on")
    monkeypatch.delenv("CG_AUTONOMY_TENTATIVE")        # the default: on, because a model can veto
    yield f
    f.close()
    llm._reset_for_tests()


def _snap(S):
    q = lambda sql: [tuple(r.values()) for r in S._store().query(sql)]  # noqa: E731
    return (q("SELECT entity_id, properties FROM entity ORDER BY entity_id"),
            q("SELECT proposal_id, status, resolved_by FROM proposal ORDER BY proposal_id"),
            q("SELECT evidence_id FROM assertion_evidence ORDER BY evidence_id"))


def test_the_graph_fills_at_once_and_a_veto_demotes_undoably(mem, model):
    """(1) the fast pass writes all three as tentative with NO scorer call; (2) the model lane's
    check doubts them (fake: p(no) 0.63) — they leave the graph, pending again, Needs you files
    them `vetoed` naming the model, and the feed says "The local model doubted 3 facts from
    a.md — moved to Needs you"; (3) undo puts them back exactly as they were, and they are never
    vetoed again; (4) a rebuild changes nothing.

    DELIBERATE-BREAK (applied, failed, restored): `policy.tentative` keeping the scorer gate (the
    round-3 order) — nothing was written before the check and the first assert failed.
    DELIBERATE-BREAK (applied, failed, restored): `restore_vetoed` re-appending only the
    decisions — only 1 of 3 facts came back (`restored` counts fact+decision pairs) and the
    restore assert failed."""
    S = mem
    S.ingest_document("a.md", DOC, source="a.md")
    assert {S.describe_entity(n)["trust"] for n in ("Tom Albrecht", "Rachel Kim",
                                                    "Kestrel Growth Partners")} == {"tentative"}
    assert not [r for r in model.requests if r[0] == "/v1/chat/completions"]  # nobody waited
    before = _snap(S)
    assert scoring.score_pending(S, doc_id="a.md")["scored"] == 3
    out = engine.apply_vetoes(S, doc_id="a.md")
    assert out["vetoed"] == 3
    assert S.describe_entity("Tom Albrecht").get("found") is False
    rows = TestClient(S.build_rest_app()).get("/v1/proposals?status=pending").json()["proposals"]
    assert {r["needs_you"]["category"] for r in rows} == {"vetoed"}
    assert all("local model" in r["needs_you"]["reason"] for r in rows)
    entries = TestClient(S.build_rest_app()).get("/v1/activity").json()["entries"]
    veto = entries[0]
    assert veto["kind"] == "veto" and veto["undo"]["available"]
    assert veto["title"] == "The local model doubted 3 facts from a.md — moved to Needs you"
    assert engine.sweep(S)["tentative"] == 0                  # the policy does not put them back
    r = TestClient(S.build_rest_app()).post("/v1/activity/undo", json={"group_id":
                                                                       veto["group_id"]})
    assert r.status_code == 200 and r.json()["restored"] == 3, r.text
    assert _snap(S) == before
    assert engine.apply_vetoes(S)["vetoed"] == 0              # a person overruled the model
    S._projector().rebuild_from_log(floor=S._demote_floor())
    assert _snap(S) == before
    entries = TestClient(S.build_rest_app()).get("/v1/activity").json()["entries"]
    assert entries[0]["kind"] == "undo" and entries[0]["title"].startswith("Undid: The local")
    assert not next(e for e in entries if e["kind"] == "veto")["undo"]["available"]


def test_a_clean_check_leaves_tentative_facts_and_auto_still_waits(mem, model):
    """p(no) below the bar: nothing is demoted. And `auto` — unlike tentative — still waits for
    the check: a corroborated finding is tentative until scored, auto after."""
    S = mem
    model.top = [{"id": 32, "token": "A", "logprob": math.log(0.9)},
                 {"id": 33, "token": "B", "logprob": math.log(0.05)},
                 {"id": 34, "token": "C", "logprob": math.log(0.05)}]
    S.ingest_document("a.md", "Kestrel Growth Partners signed.", source="a.md")
    S.ingest_document("b.md", "The buyer, Kestrel Growth Partners, is in diligence.",
                      source="b.md")
    assert S.describe_entity("Kestrel Growth Partners")["trust"] == "tentative"
    scoring.score_pending(S)
    assert engine.apply_vetoes(S)["vetoed"] == 0
    engine.sweep(S)
    assert S.describe_entity("Kestrel Growth Partners")["trust"] == "auto"


def test_the_document_pass_checks_before_it_fills(mem, model, monkeypatch):
    """The model lane scores + vetoes FIRST, then runs the slow filling pass."""
    from canongraph.conductor import jobs
    S = mem
    order = []
    monkeypatch.setattr("canongraph.conductor.fill.plan_document",
                        lambda *a, **k: (order.append("fill"), ([], {}))[1])
    real = engine.apply_vetoes
    monkeypatch.setattr(engine, "apply_vetoes",
                        lambda *a, **k: (order.append("veto"), real(*a, **k))[1])
    S.ingest_document("a.md", DOC, source="a.md")
    rep = jobs.document_pass(S, "a.md", [])
    assert order[:2] == ["veto", "fill"], order
    assert rep["vetoes"]["vetoed"] == 3


def test_the_fast_lane_hands_model_naming_to_the_model_lane(mem, model, monkeypatch):
    """The auto-schema pass may ask the model to NAME a type (up to 30 s per candidate). With a
    model configured it is queued on the model lane, never run in the extraction worker."""
    import canongraph.server as Srv
    from canongraph import extraction_jobs as XJ
    queued, ran = [], []
    monkeypatch.setattr(XJ, "submit_model_pass", lambda job, fn: queued.append(fn.__name__))
    monkeypatch.setattr(Srv, "_auto_schema_pass", lambda *a, **k: ran.append(1))
    monkeypatch.setattr(Srv, "_run_spotter_for_job", lambda *a, **k: None)

    class _JS:
        def claim(self, *a):
            return True
    monkeypatch.setattr(Srv, "_job_store", lambda: _JS())
    r = Srv._resolved()
    Srv._run_extraction_job({"profile": r.name, "data_dir": r.data_dir, "doc_id": "a.md"})
    assert queued == ["_run_auto_schema_model_job"] and not ran
