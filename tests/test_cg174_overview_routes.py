"""cg174 — the Overview on the engine: GET reads a saved view and never computes, every POST is
visible at once on the next GET, builds / questions / the analysis run behind (never on a request),
the project switching or closing mid-work writes nothing into another project, forgetting drops the
saved view and the text, one schema for the engine and the page's mocks. Invented names only."""
import json
import os
import re
import time

import jsonschema
import pytest
from starlette.testclient import TestClient

from canongraph import profile as P
from canongraph.overview import build as BD, factsheet as F, opportunities as OP, personal as PS, view as V
from canongraph.overview.events import KIND
from tests.test_cg167_overview import S, GOOD, _on, _doc_of  # noqa: F401
from tests.test_cg170_overview_page import Smart, GOODQ, Q1, IMD  # noqa: F401
from tests.test_cg170_overview_tables import ROWS, _deal_tables  # noqa: F401

SCHEMA = json.load(open(os.path.join(os.path.dirname(__file__), "fixtures", "overview.schema.json")))
SORREL = "Sorrel information memorandum.md"


def _script():
    return {SORREL: ROWS, "Sorrel management presentation.md": []}


@pytest.fixture()
def fake(S, monkeypatch):  # noqa: F811
    f = Smart(script=_script())
    monkeypatch.setattr(F, "CALLER", f)
    return f


def _client(S):  # noqa: F811
    return TestClient(S.build_rest_app())


def _built(S, fake):  # noqa: F811
    _on(S)
    _deal_tables(S)
    assert V.schedule(S, now=True)
    V.join(S)
    return V.saved(S)


def _walk(o, fn):
    if isinstance(o, dict):
        fn(o)
        for v in o.values():
            _walk(v, fn)
    elif isinstance(o, list):
        for v in o:
            _walk(v, fn)


def test_get_never_computes_and_asks_for_a_build_behind(S, monkeypatch):  # noqa: F811
    _on(S)
    c = _client(S)
    r = c.get("/v1/overview")
    assert r.status_code == 200 and r.json()["header"]["state"] == "empty"      # no documents
    _deal_tables(S)

    def boom(*a, **k):
        raise AssertionError("computed on the request")
    monkeypatch.setattr(BD, "collect", boom)
    t0 = time.monotonic()
    r = c.get("/v1/overview")
    assert r.status_code == 200 and r.json()["header"]["state"] == "building"
    assert time.monotonic() - t0 < 2.0
    V.join(S)                                       # the build behind it raised, nothing was saved
    assert V.saved(S) is None
    assert c.get("/v1/overview").json()["header"]["state"] == "building"


def test_a_build_behind_makes_the_page_and_the_engine_output_matches_the_schema(S, fake):  # noqa: F811
    base = _built(S, fake)
    assert base and fake.calls >= 1 and fake.calls <= F.BUILD_CALLS
    ov = _client(S).get("/v1/overview").json()
    jsonschema.validate(ov, SCHEMA)

    def fact_shape(d):
        if "slot" in d and "source" in d and "value" in d:
            jsonschema.validate(d, {**SCHEMA, "$ref": "#/$defs/Fact", "required": [], "properties": {}} if False
                                else {"$ref": "#/$defs/Fact", "$defs": SCHEMA["$defs"]})
    _walk(ov, fact_shape)
    assert ov["header"]["state"] == "ready" and ov["financials"]["metrics"]
    # a second build asks nothing: every answer is stored at its document's version
    before = fake.calls
    V.schedule(S, now=True)
    V.join(S)
    assert fake.calls == before


def test_reading_off_makes_no_call_and_says_so(S, monkeypatch):  # noqa: F811
    f = Smart(script=_script())
    monkeypatch.setattr(F, "CALLER", f)
    _deal_tables(S)
    V.schedule(S, now=True)
    V.join(S)
    ov = _client(S).get("/v1/overview").json()
    assert f.calls == 0 and ov["needs_reading"] and ov["header"]["reading"] == "off"
    assert ov["key_documents"] and not ov["tiles"]
    assert any(b["key"] == "reading" for t in ov["page"]["tabs"] for b in t["blocks"] if b.get("key"))


def test_every_post_is_visible_on_the_next_get(S, fake):  # noqa: F811
    _built(S, fake)
    c = _client(S)
    ov = c.get("/v1/overview").json()
    # pin
    doc = next(d for d in ov["key_documents"])
    assert c.post("/v1/overview/pin", json={"doc_id": doc["doc_id"], "pinned": True}).status_code == 200
    V.join(S)
    assert next(d for d in c.get("/v1/overview").json()["key_documents"] if d["doc_id"] == doc["doc_id"])["pinned"]
    # correct and undo
    rev = next(m for m in ov["financials"]["metrics"] if "revenue" in m["label"].lower())
    cell = next(f for f in rev["cells"].values() if f)
    r = c.post("/v1/overview/correct", json={"fact_id": cell["id"], "value": "99.9", "note": "per the CFO"})
    assert r.status_code == 200 and r.json()["fact"]["value"] == "99.9"
    ov = c.get("/v1/overview").json()
    got = next(f for m in ov["financials"]["metrics"] for f in m["cells"].values() if f and f["id"] == cell["id"])
    assert got["corrected"]["original"]["value"] == cell["value"] and got["value"] == "99.9"
    assert c.post("/v1/overview/correct/undo", json={"fact_id": cell["id"]}).status_code == 200
    got = next(f for m in c.get("/v1/overview").json()["financials"]["metrics"] for f in m["cells"].values()
               if f and f["id"] == cell["id"])
    assert not got.get("corrected") and got["value"] == cell["value"]
    # layout: a tab, a note, a panel, a re-point, rename, hide, restore
    ops = [{"op": "tab_add", "tab": {"id": "t1", "title": "Mine"}},
           {"op": "block_add", "tab": "t1", "block": {"id": "n1", "kind": "note", "text": "call Ana"}},
           {"op": "block_add", "tab": "t1", "block": {"id": "pn1", "kind": "panel", "panel": "Renewals"}},
           {"op": "tab_rename", "tab": "glance", "title": "Start"}]
    assert c.post("/v1/overview/layout", json={"ops": ops}).status_code == 200
    ov = c.get("/v1/overview").json()
    tabs = {t["id"]: t for t in ov["page"]["tabs"]}
    assert tabs["glance"]["title"] == "Start" and [b["id"] for b in tabs["t1"]["blocks"]] == ["n1", "pn1"]
    c.post("/v1/overview/layout", json={"ops": [{"op": "block_edit", "block": "pn1", "panel": "Other"}]})
    assert next(b for t in c.get("/v1/overview").json()["page"]["tabs"] for b in t["blocks"]
                if b["id"] == "pn1")["panel"] == "Other"
    c.post("/v1/overview/layout", json={"ops": [{"op": "block_remove", "block": "n1"},
                                                 {"op": "tab_move", "tab": "t1", "before": "glance"}]})
    ids = [t["id"] for t in c.get("/v1/overview").json()["page"]["tabs"]]
    assert ids.index("t1") < ids.index("glance")
    c.post("/v1/overview/layout", json={"restore": True})
    assert c.get("/v1/overview").json()["layout"] is None
    # bad input is a 400, not a crash
    assert c.post("/v1/overview/layout", json={"ops": "x"}).status_code == 400
    assert c.post("/v1/overview/correct", json={"fact_id": "nope", "value": "1"}).status_code == 404


def test_a_question_and_the_analysis_run_behind_and_show_working(S, fake):  # noqa: F811
    _built(S, fake)
    fake.qscript = {(SORREL, Q1): {"items": []}}
    c = _client(S)
    import threading
    gate = threading.Event()
    orig = F.CALLER

    def slow(prompt, model, budget):
        gate.wait(5)
        return orig(prompt, model, budget)
    F.CALLER = slow
    try:
        t0 = time.monotonic()
        r = c.post("/v1/overview/questions", json={"block_id": "q1", "question": Q1, "shape": "value"})
        assert r.status_code == 200 and r.json()["answer"]["state"] == "asked"
        assert time.monotonic() - t0 < 2.0                    # did not wait for Claude
        ov = c.get("/v1/overview").json()
        assert ov["answers"]["q1"]["state"] == "working"
        r = c.post("/v1/overview/analyses", json={"kind": "ai-opportunities"})
        assert r.status_code == 200 and r.json()["analysis"]["state"] == "working"
        assert c.get("/v1/overview").json()["analyses"][0]["state"] == "working"
    finally:
        gate.set()
    V.join(S, 30)
    ov = c.get("/v1/overview").json()
    assert ov["answers"]["q1"]["state"] in ("answered", "not_stated")
    a = ov["analyses"][0]
    assert a["state"] == "draft" and a["points"] and a["points"][0]["rests_on"]
    jsonschema.validate(ov, SCHEMA)
    # keep, edit (the person's words), drop
    assert c.post("/v1/overview/analyses/ai-opportunities/keep", json={}).json()["analysis"]["state"] == "kept"
    pts = [{**a["points"][0], "title": "My own title"}]
    r = c.post("/v1/overview/analyses/ai-opportunities/edit", json={"points": pts}).json()["analysis"]
    assert r["points"][0]["title"] == "My own title" and r["mark"] == "yours"
    assert c.post("/v1/overview/analyses/ai-opportunities/drop", json={}).json()["analysis"] is None
    assert c.get("/v1/overview").json()["analyses"] == []


def test_a_proposal_waits_for_the_person(S, fake):  # noqa: F811
    _built(S, fake)
    c = _client(S)
    pid = PS.propose(S, "an AI app", "add a note", {"type": "add_block", "tab_id": "glance",
                                                    "block": {"kind": "note", "text": "check the ERP version"}})
    ov = c.get("/v1/overview").json()
    assert [p["id"] for p in ov["proposals"]] == [pid] and "check the ERP" not in json.dumps(ov["page"])
    assert c.post(f"/v1/overview/proposals/{pid}/approve", json={}).json() == {"applied": True}
    ov = c.get("/v1/overview").json()
    assert ov["proposals"] == [] and "check the ERP" in json.dumps(ov["page"])
    assert c.post(f"/v1/overview/proposals/{pid}/decline", json={}).status_code == 404


def test_a_redaction_drops_the_saved_view_the_text_and_every_stored_answer(S, fake):  # noqa: F811
    _built(S, fake)
    c = _client(S)
    c.post("/v1/overview/questions", json={"block_id": "q1", "question": Q1, "shape": "value"})
    V.join(S)
    s = S._store()
    assert V.read_text(os.path.dirname(os.path.abspath(s.db_path)))
    assert any(p for p in F.payloads(s, "answers"))
    for d in list(s.query("SELECT doc_id FROM document")):
        S._redact_document(d["doc_id"])
    assert V.saved(S) is None
    assert V.read_text(os.path.dirname(os.path.abspath(s.db_path))) == ""
    assert not [p for p in F.payloads(s) if p.get("action") in ("answers", "answer", "summary")]
    assert c.get("/v1/overview").json()["header"]["state"] == "empty"


def test_switching_the_project_mid_build_writes_nothing_into_the_other(S, monkeypatch):  # noqa: F811
    _on(S)
    _deal_tables(S)
    first = S._store()
    P.create_profile("alder", topology_src="canongraph/topologies/universal.yaml")
    base = Smart(script=_script())
    state = {"n": 0}

    def switching(prompt, model, budget):
        state["n"] += 1
        if state["n"] == 1:
            P.set_active_profile("alder")
            S._reset_backend()
        return base(prompt, model, budget)
    monkeypatch.setattr(F, "CALLER", switching)
    V.schedule(S, now=True)
    t = V._sched(first).thread
    if t is not None:
        t.join(30)
    other = S._store()
    assert other is not first
    assert not F.payloads(other) and V.saved(S) is None
    assert not os.path.exists(os.path.join(os.path.dirname(os.path.abspath(other.db_path)), "derived", "overview.json"))


def test_closing_the_project_mid_ask_stops_the_worker(S, fake, monkeypatch):  # noqa: F811
    _built(S, fake)
    s = S._store()
    P.create_profile("alder", topology_src="canongraph/topologies/universal.yaml")
    S.ingest_document("a.md", "x", source="a.md") if False else None
    P.set_active_profile("alder")
    S._reset_backend()
    st = V._sched(s)
    ran = []
    st.jobs.append(("ask:z", lambda: ran.append(1)))
    t = __import__("threading").Thread(target=V._loop, args=(S, s, st))
    t.start()
    t.join(10)
    assert ran == []                      # the old project's queue is not run for the new one


def test_a_dead_epoch_saves_nothing(S, fake, monkeypatch):  # noqa: F811
    _on(S)
    _deal_tables(S)
    s = S._store()
    orig = BD.collect

    def collect_then_bump(*a, **k):
        out = orig(*a, **k)
        V.bump(s)                          # a redaction lands while the build reads, every time
        return out
    monkeypatch.setattr(BD, "collect", collect_then_bump)
    assert V.build_now(S) is None
    assert V.saved(S) is None and "_overview_base" not in s.__dict__


def test_session_text_has_the_documents_and_corrections_and_never_the_analysis(S, fake):  # noqa: F811
    _built(S, fake)
    c = _client(S)
    ov = c.get("/v1/overview").json()
    rev = next(m for m in ov["financials"]["metrics"] if "revenue" in m["label"].lower())
    cell = next(f for f in rev["cells"].values() if f)
    c.post("/v1/overview/correct", json={"fact_id": cell["id"], "value": "77.7"})
    c.post("/v1/overview/layout", json={"ops": [{"op": "tab_add", "tab": {"id": "t9", "title": "x"}},
                                                 {"op": "block_add", "tab": "t9", "block": {"id": "n9", "kind": "note", "text": "SECRETNOTE"}}]})
    c.post("/v1/overview/analyses", json={"kind": "ai-opportunities"})
    V.join(S)
    txt = V.read_text(os.path.dirname(os.path.abspath(S._store().db_path)))
    assert "77.7" in txt and "corrected" in txt and "SECRETNOTE" not in txt
    assert "Automate reporting" not in txt and len(txt) <= 2900
