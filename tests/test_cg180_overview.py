"""cg180 — what cg175 left open in the Overview wiring. Each test fails without its fix. Invented
names only (Larch, Sorrel, Alder)."""
import threading

import pytest

from canongraph import dailyspend, profile as P, reading
from canongraph.overview import factsheet as F, view as V
from tests.test_cg167_overview import S, _on  # noqa: F401
from tests.test_cg170_overview_page import Smart, Q1  # noqa: F401
from tests.test_cg170_overview_tables import _deal_tables  # noqa: F401
from tests.test_cg174_overview_routes import _built, _client, _script, fake  # noqa: F401


def _events(store):
    return [p for p in F.payloads(store) if p.get("action") in ("answers", "answer", "summary", "run")]


# ── 1. nothing on the worker opens a project ──────────────────────────────────────────────

@pytest.mark.parametrize("how", ["switch", "close"])
def test_a_question_in_flight_never_opens_a_project_from_the_worker(S, fake, monkeypatch, how):  # noqa: F811
    _built(S, fake)
    first = S._store()
    P.create_profile("alder", topology_src="canongraph/topologies/universal.yaml")
    state = {"after": False, "worker": [], "calls": 0}
    real = S._store

    def spy():
        if state["after"] and threading.current_thread().name == "cg-overview-build":
            state["worker"].append(threading.current_thread().name)
        return real()
    monkeypatch.setattr(S, "_store", spy)

    def waiting(prompt, model, budget):
        if "ONE question the person asked" in prompt:
            state["calls"] += 1
            if state["calls"] == 1:
                if how == "switch":
                    P.set_active_profile("alder")
                S._reset_backend()
                state["after"] = True
        return fake(prompt, model, budget)
    monkeypatch.setattr(F, "CALLER", waiting)
    n_before = len(_events(first))
    r = _client(S).post("/v1/overview/questions", json={"block_id": "q1", "question": Q1, "shape": "value"})
    assert r.status_code == 200
    t = V._sched(first).thread
    if t is not None:
        t.join(30)
    assert state["calls"] == 1, "the worker kept asking after the project was gone"
    assert state["worker"] == [], "the worker opened a project after the wait"
    state["after"] = False
    other = S._store()
    if how == "switch":
        assert not _events(other), "something was written to the project now open"
    for st in {id(first): first, id(other): other}.values():
        stale = [p for p in _events(st)[n_before if st is not other or how == "close" else 0:]
                 if p.get("action") != "run"]
        assert not stale, "an answer was stored for a project that is gone"
    # the worker is usable for the next project
    ran = []
    assert V.submit(S, "again", lambda: ran.append(1))
    V.join(S)
    assert ran == [1]


# ── 2. every call checks again ────────────────────────────────────────────────────────────

def _counting(fake, after, then):
    box = {"n": 0}

    def caller(prompt, model, budget):
        box["n"] += 1
        out = fake(prompt, model, budget)
        if box["n"] == after:
            then()
        return out
    return box, caller


def test_reading_switched_off_after_the_first_call_sends_no_second(S, fake, monkeypatch):  # noqa: F811
    _on(S)
    _deal_tables(S)
    box, caller = _counting(fake, 1, lambda: reading.change_settings(S, engine="off"))
    monkeypatch.setattr(F, "CALLER", caller)
    V.schedule(S, now=True)
    V.join(S)
    assert box["n"] == 1
    base = V.saved(S)
    assert base is not None and base["counts"]["outcome"] == "off"


def test_the_account_reaching_its_limit_mid_build_sends_no_more(S, fake, monkeypatch):  # noqa: F811
    _on(S)
    _deal_tables(S)
    box, caller = _counting(fake, 1, lambda: None)
    monkeypatch.setattr(F, "CALLER", caller)
    monkeypatch.setattr(dailyspend, "headroom", lambda S_: 5.0 if box["n"] < 1 else 0.0)
    V.schedule(S, now=True)
    V.join(S)
    assert box["n"] == 1
    assert V.saved(S)["counts"]["outcome"] == "limit"


def test_the_overviews_own_daily_count_reaching_its_limit_mid_build_sends_no_more(S, fake, monkeypatch):  # noqa: F811
    _on(S)
    _deal_tables(S)
    box, caller = _counting(fake, 1, lambda: None)
    monkeypatch.setattr(F, "CALLER", caller)
    monkeypatch.setattr(F, "calls_today", lambda store: 0 if box["n"] < 1 else 10 ** 6)
    V.schedule(S, now=True)
    V.join(S)
    assert box["n"] == 1
    assert V.saved(S)["counts"]["outcome"] == "ceiling"


def test_a_question_stops_when_reading_is_switched_off_between_documents(S, fake, monkeypatch):  # noqa: F811
    _built(S, fake)
    box, caller = _counting(fake, 1, lambda: reading.change_settings(S, engine="off"))
    monkeypatch.setattr(F, "CALLER", caller)
    _client(S).post("/v1/overview/questions", json={"block_id": "q1", "question": Q1, "shape": "value"})
    V.join(S)
    assert box["n"] == 1


# ── 4. request bodies are capped ──────────────────────────────────────────────────────────

def _note(text, bid="n1"):
    return {"ops": [{"op": "tab_add", "tab": {"id": "t1", "title": "Mine"}},
                    {"op": "block_add", "tab": "t1", "block": {"id": bid, "kind": "note", "text": text}}]}


def test_a_body_over_256_kb_is_refused_with_413_on_every_post(S):  # noqa: F811
    c = _client(S)
    big = "x" * (256 * 1024 + 1)
    for path in ("pin", "correct", "correct/undo", "layout", "questions", "analyses",
                 "analyses/ai-opportunities/edit", "proposals/p1/approve"):
        r = c.post(f"/v1/overview/{path}", content=('{"note": "%s"}' % big).encode(),
                   headers={"content-type": "application/json"})
        assert r.status_code == 413, path
        assert "too large" in r.json()["error"], path


def test_a_body_just_under_the_cap_is_read(S):  # noqa: F811
    c = _client(S)
    r = c.post("/v1/overview/layout", json=_note("x" * 20000))
    assert r.status_code == 200


def test_a_note_over_20000_characters_is_refused_with_a_readable_sentence(S):  # noqa: F811
    c = _client(S)
    r = c.post("/v1/overview/layout", json=_note("n" * 20001))
    assert r.status_code == 400
    assert r.json()["error"].startswith("A note can hold at most 20,000 characters")
    ok = c.post("/v1/overview/layout", json=_note("n" * 20000)).json()
    blocks = [b for t in ok["layout"]["tabs"] for b in t["blocks"]] if "tabs" in (ok.get("layout") or {}) else []
    assert not blocks or all(len(b.get("text") or "") <= 20000 for b in blocks)
    # edited too
    r = c.post("/v1/overview/layout", json={"ops": [{"op": "block_edit", "block": "n1", "text": "n" * 20001}]})
    assert r.status_code == 400 and "20,000" in r.json()["error"]


def test_a_note_is_kept_whole_up_to_the_cap(S):  # noqa: F811
    c = _client(S)
    c.post("/v1/overview/layout", json=_note("w" * 15000))
    from canongraph.overview import personal as PS, layout as L
    page = L.apply_layout([], PS.layout_events(S._store()))
    assert len(page[0]["blocks"][0]["text"]) == 15000


def test_a_question_over_500_characters_is_refused(S):  # noqa: F811
    c = _client(S)
    r = c.post("/v1/overview/questions", json={"block_id": "q1", "question": "q" * 501, "shape": "value"})
    assert r.status_code == 400 and r.json()["error"].startswith("A question can be at most 500 characters")
    r = c.post("/v1/overview/layout", json={"ops": [
        {"op": "block_add", "tab": "glance", "block": {"id": "q2", "kind": "question", "question": "q" * 501}}]})
    assert r.status_code == 400 and "500" in r.json()["error"]
    r = c.post("/v1/overview/questions", json={"block_id": "q3", "question": "q" * 500, "shape": "value"})
    assert r.status_code == 200


def test_a_title_over_120_characters_is_refused(S):  # noqa: F811
    c = _client(S)
    for op in ({"op": "tab_add", "tab": {"id": "t2", "title": "t" * 121}},
               {"op": "tab_rename", "tab": "glance", "title": "t" * 121},
               {"op": "block_add", "tab": "glance", "block": {"id": "n2", "kind": "note", "title": "t" * 121}},
               {"op": "block_edit", "block": "n2", "title": "t" * 121}):
        r = c.post("/v1/overview/layout", json={"ops": [op]})
        assert r.status_code == 400, op
        assert r.json()["error"].startswith("A title can be at most 120 characters"), op
    assert c.post("/v1/overview/layout", json={"ops": [
        {"op": "tab_add", "tab": {"id": "t3", "title": "t" * 120}}]}).status_code == 200


# ── 5. keep / edit / drop act only on {id} ────────────────────────────────────────────────

def _analysed(S, fake):  # noqa: F811
    _built(S, fake)
    c = _client(S)
    c.post("/v1/overview/analyses", json={"kind": "ai-opportunities"})
    V.join(S)
    return c


@pytest.mark.parametrize("act,body", [("keep", {}), ("drop", {}),
                                      ("edit", {"points": [{"id": "x", "kind": "risk", "title": "Changed", "text": "t"}]})])
def test_an_analysis_action_on_another_id_is_refused_and_changes_nothing(S, fake, act, body):  # noqa: F811
    from canongraph.overview import opportunities as OP
    c = _analysed(S, fake)
    before = OP.current(S._store())
    assert before is not None
    n = len(F.payloads(S._store()))
    r = c.post(f"/v1/overview/analyses/older-draft/{act}", json=body)
    assert r.status_code == 409 and "no longer the current" in r.json()["error"]
    assert OP.current(S._store()) == before and len(F.payloads(S._store())) == n


def test_an_analysis_action_on_the_current_id_still_works(S, fake):  # noqa: F811
    from canongraph.overview import opportunities as OP
    c = _analysed(S, fake)
    assert c.post("/v1/overview/analyses/ai-opportunities/keep", json={}).status_code == 200
    assert OP.current(S._store())["kept"]
    assert c.post("/v1/overview/analyses/ai-opportunities/drop", json={}).status_code == 200
    assert OP.current(S._store()) is None
    # nothing current any more: a stale page's keep is a conflict, not a silent no-op
    assert c.post("/v1/overview/analyses/ai-opportunities/keep", json={}).status_code == 409
