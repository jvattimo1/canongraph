"""cg311 — independent review of cg309: each test failed before its fix. Invented names only (Larch, Alder,
Rowan). Fake callers only: no model, no network."""
import json

import pytest

from canongraph import consent
from canongraph.overview import agent as AG, dates as DT, personal as PS, request as RQ, view as V
from tests.test_cg167_overview import S, _on  # noqa: F401
from tests.test_cg174_overview_routes import _built, _client, fake  # noqa: F401
from tests.test_cg309_overview_ask import _ok, _refused, approve, block, page, propose, tab, waiting
from tests.test_cg309_overview_request import HIDE, Model, agreed, good, sent_events


@pytest.fixture()
def ready(S, fake, monkeypatch, tmp_path):  # noqa: F811
    _built(S, fake)
    agreed(S, monkeypatch, tmp_path)
    from canongraph.calls import summary as sm
    monkeypatch.setattr(sm, "provider_available", lambda pid, display=False: {"ready": True, "why": None})
    PS.add_op(S, {"op": "tab_add", "tab": {"id": "tlarch", "title": "Larch notes"}},
              {"op": "block_add", "tab": "tlarch", "block": {"id": "nlarch", "kind": "note", "title": "Terms",
                                                             "text": "Larch terms"}},
              {"op": "block_add", "tab": "tlarch", "block": {"id": "qlarch", "kind": "question",
                                                             "question": "Who owns Larch?", "shape": "value"}})
    return S


# ── check 4: all or nothing, also when something fails midway ─────────────────────────────

def test_a_failure_midway_leaves_the_page_and_the_timeline_unchanged(ready, monkeypatch):
    S = ready  # noqa: F811
    monkeypatch.setattr(DT, "MAX_DATES", 1)                     # room for ONE more date on the timeline
    pid = _ok(propose([{"type": "hide_tab", "tab_id": "tlarch"},
                       {"type": "add_date", "date": "2027-03-31", "label": "Rowan closing"},
                       {"type": "add_date", "date": "2027-04-30", "label": "Rowan signing"}]))
    with pytest.raises(ValueError):
        PS.answer_proposal(S, pid, True)
    assert not tab(S, "tlarch").get("hidden")                   # the first op was NOT written
    assert DT.serve(S._store()) == []                           # nor the second
    assert len(waiting(S)) == 1                                 # still waiting; it can be declined


def test_an_approval_is_one_write_with_its_answer(ready, monkeypatch):
    S = ready  # noqa: F811
    from canongraph.overview import factsheet as F
    pid = _ok(propose([{"type": "hide_tab", "tab_id": "tlarch"},
                       {"type": "add_date", "date": "2027-03-31", "label": "Rowan closing"}]))
    calls = []
    real = F.write
    monkeypatch.setattr(F, "write", lambda *a, **k: calls.append(a[2]) or real(*a, **k))
    approve(S, pid)
    assert len(calls) == 1                                      # page, timeline and the answer together
    assert tab(S, "tlarch")["hidden"] and [d["label"] for d in DT.serve(S._store())] == ["Rowan closing"]
    assert waiting(S) == []



# ── check 2: what an AI app may not do, and what the card must say ────────────────────────

def test_an_ai_app_may_propose_renaming_an_app_tab(ready):
    S = ready  # noqa: F811
    _ok(propose({"type": "rename_tab", "tab_id": "glance", "title": "Rowan"}))        # a person can; so may a proposal
    _ok(propose({"type": "rename_tab", "tab_id": "tlarch", "title": "Rowan notes"}))


def test_a_correction_must_rest_on_a_document_that_exists(ready, monkeypatch):
    S = ready  # noqa: F811
    cells = {"f:nodoc": {"slot": "x", "value": "12", "label": "Rowan count", "source": {}, "doc_id": None},
             "f:gone": {"slot": "y", "value": "13", "label": "Rowan size", "source": {"document": "rowan.md"},
                        "doc_id": "doc-that-is-gone"}}
    monkeypatch.setattr(AG, "_cells", lambda S_: cells)
    _refused(propose({"type": "correct_fact", "fact_id": "f:nodoc", "value": "14"}), "document")
    _refused(propose({"type": "correct_fact", "fact_id": "f:gone", "value": "14"}), "document")


def test_the_restore_default_card_names_what_is_lost(ready):
    S = ready  # noqa: F811
    _t, bid = next((t["id"], b["id"]) for t in page(S) if not t.get("custom") for b in t["blocks"])
    PS.add_op(S, {"op": "block_hide", "block": bid, "hidden": True})
    _ok(propose({"type": "restore_default"}))
    step = V.read(S, build=False)["proposals"][0]["steps"][0]
    words = step["text"] + " " + " ".join(f'{x["k"]} {x["t"]}' for x in step.get("lines") or [])
    assert "Larch notes" in words                                 # the person's tab that goes, by name
    assert "Terms" in words and "Who owns Larch?" in words       # and what is on it
    assert block(S, bid).get("hidden") and "shown again" in words


# ── check 7: never for a project marked "no model" ────────────────────────────────────────

def test_nothing_is_sent_for_a_project_marked_no_model(ready):
    S = ready  # noqa: F811
    from canongraph.calls import summary as sm
    sm.save_memory_settings(S, no_model=True)
    m = Model(good(HIDE))
    with pytest.raises(RQ.Refused) as e:
        RQ.ask(S, "Hide it", caller=m)
    assert "Nothing was sent." in str(e.value)
    assert m.prompts == [] and sent_events(S) == []


# ── check 8: a Cancel that reaches the engine before the request does still stops it ──────

def test_a_cancel_that_arrives_first_stops_the_send(ready):
    S = ready  # noqa: F811
    assert RQ.cancel(S, token="tok-rowan-1") is False             # nothing waits yet ...
    m = Model(good(HIDE))
    with pytest.raises(RQ.Cancelled):
        RQ.ask(S, "Hide it", caller=m, token="tok-rowan-1")       # ... and the request it was for sends nothing
    assert m.prompts == [] and sent_events(S) == [] and waiting(S) == []
    RQ.ask(S, "Hide it", caller=m, token="tok-rowan-2")          # another request is not affected
    assert len(m.prompts) == 1 and len(waiting(S)) == 1


def test_the_routes_carry_the_token(ready, monkeypatch):
    S = ready  # noqa: F811
    c = _client(S)
    r = c.post("/v1/overview/change/cancel", json={"token": "tok-rowan-3"})
    assert r.status_code == 200
    from canongraph.overview import factsheet as F
    m = Model(good(HIDE))
    monkeypatch.setattr(F, "CALLER", m)
    r = c.post("/v1/overview/change", json={"request": "Hide it", "token": "tok-rowan-3"})
    assert r.status_code == 200 and r.json()["state"] == "cancelled"      # cg313: answered at once, nothing sent
    assert m.prompts == [] and sent_events(S) == []


# ── check 9: the box says who receives what, from the provider's label ─────────────────────

def test_the_page_is_told_who_receives_the_request(ready):
    S = ready  # noqa: F811
    hdr = V.read(S, build=False)["header"]
    assert hdr.get("change_to") == {"id": "claude-code", "label": "Claude Code"}


def test_the_network_inventory_and_agents_name_this_send():
    from pathlib import Path
    root = Path(__file__).resolve().parents[1]
    inv = (root / "legal" / "NETWORK_INVENTORY.md").read_text(encoding="utf-8")
    agents = (root / "AGENTS.md").read_text(encoding="utf-8")
    assert "Change this page" in inv and "overview_request" in inv
    assert "Change this page" in agents


# ── check 5: the examples name ids the page has ───────────────────────────────────────────

def test_the_help_and_skill_examples_name_the_timeline_block_by_its_real_id():
    from pathlib import Path
    from canongraph import server
    root = Path(__file__).resolve().parents[1]
    skill = (root / "skills" / "extend" / "SKILL.md").read_text(encoding="utf-8")
    doc = server.overview_propose.__doc__ if hasattr(server.overview_propose, "__doc__") else ""
    doc = getattr(server.overview_propose, "__wrapped__", server.overview_propose).__doc__ or doc
    assert "b:timeline" not in skill and "b:timeline" not in doc
    assert "b:keydates" in skill and "b:keydates" in doc
    assert json.dumps("b:keydates")


@pytest.fixture(autouse=True)
def _change_page_on(monkeypatch):
    monkeypatch.setenv("CG_OVERVIEW_CHANGE", "1")


def test_change_this_page_is_off_when_turned_off(ready, monkeypatch):
    S = ready  # noqa: F811
    monkeypatch.setenv("CG_OVERVIEW_CHANGE", "0")
    m = Model(good(HIDE))
    with pytest.raises(RQ.Refused) as e:
        RQ.ask(S, "Hide it", caller=m)
    assert "not turned on" in str(e.value) and m.prompts == [] and sent_events(S) == []
    assert "change_on" not in V.read(S, build=False)["header"]
