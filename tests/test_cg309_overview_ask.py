"""cg309 part A — an AI app can propose everything a person can do to the Overview: hide / show / move
tabs and blocks, width, rename, edit a question, remove what is the person's own, restore the default and
correct a fact; one proposal may carry several ops and is approved or declined as a whole. Nothing is
written before the approval and nothing here calls a model. Invented names only (Larch, Alder)."""
import json
import re

import pytest

from canongraph.overview import agent as AG, build as BD, layout as L, personal as PS, view as V
from tests.test_cg167_overview import S, _on  # noqa: F401
from tests.test_cg174_overview_routes import _built, _client, fake  # noqa: F401

WAITS = "Proposed. The user approves it in CanonGraph"


def manage(action, args=None, topic=None):
    from canongraph import slim
    return slim.manage(action, args, topic)


def propose(op, summary="Tidy the page"):
    return manage("overview_propose", {"summary": summary, "op": op})


def _ok(text):
    assert text.startswith(WAITS), text
    m = re.search(r"Proposal id: (pr[0-9a-f]+)", text)
    assert m, text
    return m.group(1)


def _refused(text, words):
    assert text.startswith("overview_propose: error: ") and words in text, text


def page(S):  # noqa: F811
    return V.read(S, build=False)["page"]["tabs"]


def tab(S, tid):  # noqa: F811
    return next(t for t in page(S) if t["id"] == tid)


def block(S, bid):  # noqa: F811
    return next(b for t in page(S) for b in t["blocks"] if b["id"] == bid)


def waiting(S):  # noqa: F811
    return PS.proposals(S._store())


def approve(S, pid):  # noqa: F811
    assert PS.answer_proposal(S, pid, True)


@pytest.fixture()
def ready(S, fake):  # noqa: F811
    _built(S, fake)
    PS.add_op(S, {"op": "tab_add", "tab": {"id": "tlarch", "title": "Larch notes"}},
              {"op": "block_add", "tab": "tlarch", "block": {"id": "nlarch", "kind": "note", "title": "Terms",
                                                             "text": "Larch terms"}},
              {"op": "block_add", "tab": "tlarch", "block": {"id": "qlarch", "kind": "question",
                                                             "question": "Who owns Larch?", "shape": "value"}})
    return S


def _app_block(S):  # noqa: F811
    return next((t["id"], b["id"]) for t in page(S) if not t.get("custom") for b in t["blocks"] if not b.get("custom"))


# ── each op: proposed, nothing written, approved, applied, ids of the page ───────────────

def test_hide_and_show_a_tab(ready):
    S = ready  # noqa: F811
    tid = "tlarch"
    pid = _ok(propose({"type": "hide_tab", "tab_id": tid}))
    assert not tab(S, tid).get("hidden")                               # nothing before the approval
    approve(S, pid)
    assert tab(S, tid)["hidden"] is True
    approve(S, _ok(propose({"type": "show_tab", "tab_id": tid})))
    assert not tab(S, tid).get("hidden")


def test_move_a_tab_to_a_place_and_in_front_of_another(ready):
    S = ready  # noqa: F811
    ids = [t["id"] for t in page(S)]
    assert ids[-1] == "tlarch"
    approve(S, _ok(propose({"type": "move_tab", "tab_id": "tlarch", "to": 0})))
    assert [t["id"] for t in page(S)][0] == "tlarch"
    approve(S, _ok(propose({"type": "move_tab", "tab_id": "tlarch", "before": ids[1]})))
    now = [t["id"] for t in page(S)]
    assert now.index("tlarch") == now.index(ids[1]) - 1


def test_hide_and_show_a_block_even_an_apps_own(ready):
    S = ready  # noqa: F811
    _t, bid = _app_block(S)
    approve(S, _ok(propose({"type": "hide_block", "block_id": bid})))
    assert block(S, bid)["hidden"] is True
    approve(S, _ok(propose({"type": "show_block", "block_id": bid})))
    assert not block(S, bid).get("hidden")


def test_move_a_block_within_a_tab_and_to_another_tab(ready):
    S = ready  # noqa: F811
    approve(S, _ok(propose({"type": "move_block", "block_id": "qlarch", "to": 0})))
    assert [b["id"] for b in tab(S, "tlarch")["blocks"]] == ["qlarch", "nlarch"]
    approve(S, _ok(propose({"type": "move_block", "block_id": "nlarch", "tab_id": "glance", "to": 0})))
    assert tab(S, "glance")["blocks"][0]["id"] == "nlarch" and [b["id"] for b in tab(S, "tlarch")["blocks"]] == ["qlarch"]
    approve(S, _ok(propose({"type": "move_block", "block_id": "nlarch", "tab_id": "tlarch", "before": "qlarch"})))
    assert [b["id"] for b in tab(S, "tlarch")["blocks"]] == ["nlarch", "qlarch"]


def test_set_width(ready):
    S = ready  # noqa: F811
    approve(S, _ok(propose({"type": "set_width", "block_id": "nlarch", "width": "half"})))
    assert block(S, "nlarch")["width"] == "half"
    _refused(propose({"type": "set_width", "block_id": "nlarch", "width": "half"}), "already half width")
    _refused(propose({"type": "set_width", "block_id": "nlarch", "width": "huge"}), "width must be one of")


def test_rename_a_persons_own_block_only(ready):
    S = ready  # noqa: F811
    approve(S, _ok(propose({"type": "rename_block", "block_id": "nlarch", "title": "Alder terms"})))
    assert block(S, "nlarch")["title"] == "Alder terms"
    _t, bid = _app_block(S)
    _refused(propose({"type": "rename_block", "block_id": bid, "title": "Mine"}), "app's own blocks")


def test_edit_a_question_text_and_shape(ready):
    S = ready  # noqa: F811
    approve(S, _ok(propose({"type": "edit_question", "block_id": "qlarch", "text": "Who are the Larch carriers?",
                            "shape": "table"})))
    b = block(S, "qlarch")
    assert b["question"] == "Who are the Larch carriers?" and b["shape"] == "table"
    approve(S, _ok(propose({"type": "edit_question", "block_id": "qlarch", "shape": "list"})))
    assert block(S, "qlarch")["question"] == "Who are the Larch carriers?" and block(S, "qlarch")["shape"] == "list"
    _refused(propose({"type": "edit_question", "block_id": "qlarch"}), "needs a new text")
    _refused(propose({"type": "edit_question", "block_id": "nlarch", "text": "x"}), "Only a question block")
    _refused(propose({"type": "edit_question", "block_id": "qlarch", "shape": "grid"}), "shape must be one of")


def test_a_long_question_is_kept_whole_like_the_persons_own_edit(ready):
    S = ready  # noqa: F811
    q = ("Who are the Alder carriers " + "and what do they carry " * 14).strip()
    assert 300 < len(q) <= L.QUESTION_MAX
    approve(S, _ok(propose({"type": "edit_question", "block_id": "qlarch", "text": q})))
    assert block(S, "qlarch")["question"] == q
    _refused(propose({"type": "edit_question", "block_id": "qlarch", "text": "q" * (L.QUESTION_MAX + 1)}), "at most 500")


def test_remove_only_what_the_person_or_a_proposal_added(ready):
    S = ready  # noqa: F811
    tid, bid = _app_block(S)
    _refused(propose({"type": "remove_block", "block_id": bid}), "can only be hidden")
    _refused(propose({"type": "remove_tab", "tab_id": tid}), "can only be hidden")
    approve(S, _ok(propose({"type": "remove_block", "block_id": "nlarch"})))
    assert not any(b["id"] == "nlarch" for b in tab(S, "tlarch")["blocks"])
    approve(S, _ok(propose({"type": "remove_tab", "tab_id": "tlarch"})))
    assert not any(t["id"] == "tlarch" for t in page(S))
    assert tab(S, tid)                                                  # the app's tab is still there


def test_a_block_a_proposal_added_can_be_removed_by_a_later_one(ready):
    S = ready  # noqa: F811
    pid = _ok(propose({"type": "add_block", "tab_id": "glance", "block": {"kind": "note", "text": "Alder note"}}))
    approve(S, pid)
    added = next(b for b in tab(S, "glance")["blocks"] if b.get("text") == "Alder note")
    approve(S, _ok(propose({"type": "remove_block", "block_id": added["id"]})))
    assert not any(b.get("text") == "Alder note" for b in tab(S, "glance")["blocks"])


def test_restore_default_undoes_what_was_proposed(ready):
    S = ready  # noqa: F811
    _t, bid = _app_block(S)
    approve(S, _ok(propose({"type": "hide_block", "block_id": bid})))
    approve(S, _ok(propose({"type": "move_tab", "tab_id": "glance", "to": 3})))
    approve(S, _ok(propose({"type": "restore_default"})))
    assert not any(t["id"] == "tlarch" for t in page(S))                # the person's own tab goes
    assert not block(S, bid).get("hidden") and page(S)[0]["id"] == "glance"
    assert [t["id"] for t in page(S)] == ["glance"] + [t["id"] for t in page(S)][1:] and not any(
        t.get("hidden") for t in page(S))


def test_correct_a_fact_the_same_correction_a_person_makes(ready):
    S = ready  # noqa: F811
    base = V.saved(S)
    fid, f = next((k, v) for k, v in base["cells"].items() if v.get("doc_id") and v.get("value"))
    txt = manage("overview", {"facts": True})
    assert fid in txt                                                   # an AI app can find the id
    pid = _ok(propose({"type": "correct_fact", "fact_id": fid, "value": "99.9", "note": "per the CFO"}))
    assert PS.corrections(S._store()) == {}                             # nothing before the approval
    stored = waiting(S)[0]
    assert PS.ops_of(stored)[0]["doc_id"] == f["doc_id"]                # the document it rests on is recorded
    approve(S, pid)
    got = PS.corrections(S._store())[f["slot"]]
    assert got["value"] == "99.9" and got["note"] == "per the CFO" and got["doc_ids"] == [f["doc_id"]]
    # the same as the person's own correction
    other = next((k, v) for k, v in base["cells"].items() if v.get("doc_id") and k != fid and v.get("value"))
    PS.correct(S, other[0], "88.8", None, index=base["cells"])
    assert PS.corrections(S._store())[other[1]["slot"]]["doc_ids"] == [other[1]["doc_id"]]


def test_correct_a_fact_refusals(ready):
    S = ready  # noqa: F811
    base = V.saved(S)
    fid, f = next((k, v) for k, v in base["cells"].items() if v.get("doc_id") and v.get("value"))
    _refused(propose({"type": "correct_fact", "fact_id": "nope", "value": "1"}), 'no fact "nope"')
    _refused(propose({"type": "correct_fact", "fact_id": fid, "value": str(f["value"])}), "already says that")
    _refused(propose({"type": "correct_fact", "fact_id": fid, "value": ""}), "missing")
    _refused(propose({"type": "correct_fact", "fact_id": fid, "value": "<b>9</b>"}), "HTML")
    _refused(propose({"type": "correct_fact", "fact_id": fid, "value": "9" * 201}), "at most 200")


# ── refusals ─────────────────────────────────────────────────────────────────────────────

def test_ops_naming_something_gone_or_already_so(ready):
    S = ready  # noqa: F811
    _refused(propose({"type": "hide_tab", "tab_id": "no-such"}), 'no tab "no-such"')
    _refused(propose({"type": "show_tab", "tab_id": "tlarch"}), "is not hidden")
    _refused(propose({"type": "move_block", "block_id": "gone", "to": 0}), 'no block "gone"')
    _refused(propose({"type": "move_block", "block_id": "nlarch", "tab_id": "nowhere", "to": 0}), 'no tab "nowhere"')
    _refused(propose({"type": "move_tab", "tab_id": "tlarch", "before": "nowhere"}), "to go in front of")
    _refused(propose({"type": "move_tab", "tab_id": "tlarch"}), "exactly one of")
    _refused(propose({"type": "move_tab", "tab_id": "tlarch", "to": 0, "before": "glance"}), "exactly one of")
    _refused(propose({"type": "move_tab", "tab_id": "tlarch", "to": -1}), "whole number")
    _refused(propose({"type": "move_tab", "tab_id": "tlarch", "to": True}), "whole number")
    _refused(propose({"type": "move_tab", "tab_id": "tlarch", "to": 99999}), "whole number")
    approve(S, _ok(propose({"type": "hide_tab", "tab_id": "tlarch"})))
    _refused(propose({"type": "hide_tab", "tab_id": "tlarch"}), "already hidden")
    assert waiting(S) == []


def test_text_is_data_in_every_new_op(ready):
    S = ready  # noqa: F811
    for op, words in (({"type": "rename_block", "block_id": "nlarch", "title": "<img src=x onerror=1>"}, "HTML"),
                      ({"type": "edit_question", "block_id": "qlarch", "text": "see https://alder.example"}, "HTML, a link"),
                      ({"type": "rename_block", "block_id": "nlarch", "title": "T" * 121}, "at most 120")):
        _refused(propose(op), words)
    # invisible and control characters are removed from what is stored
    pid = _ok(propose({"type": "rename_block", "block_id": "nlarch", "title": "Al‮der​\x07 terms"}))
    assert PS.ops_of(waiting(S)[0])[0]["title"] == "Alder terms"
    assert PS.answer_proposal(S, pid, False)


def test_summary_and_pending_caps_still_hold(ready):
    S = ready  # noqa: F811
    op = {"type": "hide_tab", "tab_id": "tlarch"}
    assert "at most 300" in manage("overview_propose", {"summary": "s" * 301, "op": op})
    for i in range(AG.PENDING_MAX):
        PS.propose(S, "x", "s", {"type": "rename_tab", "tab_id": "tlarch", "title": f"T{i}"})
    _refused(propose(op), "proposals already wait")


def test_the_answer_is_still_the_proposed_wording_and_nothing_is_written(ready):
    S = ready  # noqa: F811
    n = len(S._store().read_events())
    out = propose([{"type": "hide_tab", "tab_id": "tlarch"}, {"type": "rename_block", "block_id": "nlarch", "title": "Z"}])
    assert out.startswith(AG.PROPOSED) and "Do not say it is done" in out
    assert tab(S, "tlarch").get("hidden") is None or tab(S, "tlarch").get("hidden") is False
    assert block(S, "nlarch")["title"] == "Terms"
    assert len(S._store().read_events()) == n + 1                         # the proposal itself, nothing else


# ── several ops in one proposal ──────────────────────────────────────────────────────────

def test_a_multi_op_proposal_is_applied_in_order_as_a_whole(ready):
    S = ready  # noqa: F811
    pid = _ok(propose([
        {"type": "rename_block", "block_id": "nlarch", "title": "First"},
        {"type": "rename_block", "block_id": "nlarch", "title": "Second"},          # the later one wins: order
        {"type": "move_block", "block_id": "qlarch", "to": 0},
        {"type": "add_tab", "title": "Alder one"},
        {"type": "add_tab", "title": "Alder two"},                                  # two new tabs, two ids
        {"type": "add_date", "date": "2027-03-31", "label": "Closing"},
        {"type": "hide_tab", "tab_id": "tlarch"}]))
    assert len(waiting(S)) == 1 and len(PS.ops_of(waiting(S)[0])) == 7
    assert block(S, "nlarch")["title"] == "Terms"
    approve(S, pid)
    assert block(S, "nlarch")["title"] == "Second"
    assert [b["id"] for b in tab(S, "tlarch")["blocks"]] == ["qlarch", "nlarch"] and tab(S, "tlarch")["hidden"]
    titles = [t["title"] for t in page(S)]
    assert "Alder one" in titles and "Alder two" in titles
    from canongraph.overview import dates as DT
    assert [r["label"] for r in DT.serve(S._store())] == ["Closing"]
    assert waiting(S) == []


def test_later_ops_see_the_page_the_earlier_ones_leave(ready):
    S = ready  # noqa: F811
    _refused(propose([{"type": "hide_tab", "tab_id": "tlarch"}, {"type": "hide_tab", "tab_id": "tlarch"}]),
             "Step 2 of 2")
    _ok(propose([{"type": "hide_tab", "tab_id": "tlarch"}, {"type": "show_tab", "tab_id": "tlarch"}]))
    _refused(propose([{"type": "remove_block", "block_id": "nlarch"}, {"type": "rename_block", "block_id": "nlarch",
                                                                       "title": "x"}]), "Step 2 of 2")


def test_more_than_twelve_ops_is_refused(ready):
    S = ready  # noqa: F811
    ops = [{"type": "rename_block", "block_id": "nlarch", "title": f"T{i}"} for i in range(13)]
    _refused(propose(ops), "at most 12")
    _ok(propose(ops[:12]))
    _refused(propose([]), "op must be an object")
    _refused(propose(["hide_tab"]), "op must be an object")


def test_one_op_that_no_longer_applies_refuses_the_whole_proposal(ready):
    S = ready  # noqa: F811
    pid = _ok(propose([{"type": "rename_block", "block_id": "nlarch", "title": "Renamed"},
                       {"type": "hide_tab", "tab_id": "tlarch"},
                       {"type": "edit_question", "block_id": "qlarch", "text": "New words?"}]))
    PS.add_op(S, {"op": "block_remove", "block": "qlarch"})              # the person removes the question meanwhile
    ov = V.read(S, build=False)
    assert ov["proposals"][0]["applies"] is False
    with pytest.raises(AG.Gone) as e:
        PS.answer_proposal(S, pid, True)
    assert "step 3 of 3" in str(e.value) and "\n" not in str(e.value)
    assert block(S, "nlarch")["title"] == "Terms" and not tab(S, "tlarch").get("hidden")   # nothing was changed
    assert len(waiting(S)) == 1                                           # it can still be dismissed
    assert PS.answer_proposal(S, pid, False) and waiting(S) == []


def test_the_route_refuses_it_with_one_sentence(ready):
    S = ready  # noqa: F811
    c = _client(S)
    pid = _ok(propose([{"type": "hide_tab", "tab_id": "tlarch"}, {"type": "remove_block", "block_id": "nlarch"}]))
    PS.add_op(S, {"op": "block_remove", "block": "nlarch"})
    r = c.post(f"/v1/overview/proposals/{pid}/approve", json={})
    assert r.status_code == 409 and "no longer applies" in r.text
    assert not tab(S, "tlarch").get("hidden")


def test_declining_a_multi_op_proposal_changes_nothing(ready):
    S = ready  # noqa: F811
    pid = _ok(propose([{"type": "hide_tab", "tab_id": "tlarch"}, {"type": "add_tab", "title": "Never"}]))
    assert PS.answer_proposal(S, pid, False)
    assert not tab(S, "tlarch").get("hidden") and not any(t["title"] == "Never" for t in page(S))


def test_the_card_lists_every_op_in_plain_words_in_order(ready):
    S = ready  # noqa: F811
    _ok(propose([{"type": "hide_tab", "tab_id": "tlarch"},
                 {"type": "move_block", "block_id": "qlarch", "to": 0},
                 {"type": "rename_block", "block_id": "nlarch", "title": "Alder terms"},
                 {"type": "restore_default"}]))
    row = V.read(S, build=False)["proposals"][0]
    steps = [s["text"] for s in row["steps"]]
    assert steps[0] == "Hide the tab “Larch notes”"
    assert steps[1] == "Move “Who owns Larch?” to the top of Larch notes" or steps[1].startswith("Move ")
    assert steps[2] == "Rename the block “Terms” to “Alder terms”"
    assert "1 tab and 2 blocks of yours are removed" in steps[3]           # cg311: what goes, by name
    assert {"k": "Removed: your tab", "t": "Larch notes"} in row["steps"][3]["lines"]
    assert any(x["t"] == "Alder terms" for x in row["steps"][3]["lines"])   # as the steps before it leave it
    assert [o["type"] for o in row["ops"]] == ["hide_tab", "move_block", "rename_block", "restore_default"]
    assert row["op"] == row["ops"][0]                                      # an older reader still finds one op


def test_a_single_old_style_proposal_is_unchanged(ready):
    S = ready  # noqa: F811
    pid = _ok(propose({"type": "add_tab", "title": "Once", "blocks": [{"kind": "note", "text": "a"}]}))
    stored = waiting(S)[0]
    assert stored["op"]["type"] == "add_tab" and PS.ops_of(stored) == [stored["op"]]
    approve(S, pid)
    assert sum(1 for t in page(S) if t["title"] == "Once") == 1


def test_an_older_stored_proposal_with_only_op_still_works(ready):
    S = ready  # noqa: F811
    PS._write(S, {"action": "proposal", "pid": "pr0000aa11", "by": "old", "summary": "s",
                  "op": {"type": "rename_tab", "tab_id": "tlarch", "title": "Old style"}, "doc_ids": []})
    row = V.read(S, build=False)["proposals"][0]
    assert row["ops"] == [row["op"]] and row["applies"] is True
    approve(S, "pr0000aa11")
    assert tab(S, "tlarch")["title"] == "Old style"


def test_same_proposal_twice_is_not_added_twice(ready):
    S = ready  # noqa: F811
    ops = [{"type": "hide_tab", "tab_id": "tlarch"}, {"type": "rename_block", "block_id": "nlarch", "title": "Z"}]
    a = _ok(propose(ops))
    out = propose(ops)
    assert a in out and "already waiting" in out and len(waiting(S)) == 1


# ── the read and the words an AI app sees ────────────────────────────────────────────────

def test_the_read_shows_hidden_blocks_and_which_are_the_users(ready):
    S = ready  # noqa: F811
    approve(S, _ok(propose({"type": "hide_block", "block_id": "nlarch"})))
    st = json.loads(manage("overview", {"format": "json"}))
    t = next(x for x in st["tabs"] if x["id"] == "tlarch")
    row = next(b for b in t["blocks"] if b["id"] == "nlarch")
    assert row["hidden"] is True and row["yours"] is True and t["yours"] is True
    txt = manage("overview")
    assert "hidden" in txt and "yours" in txt
    approve(S, _ok(propose({"type": "show_block", "block_id": "nlarch"})))          # it can be found to be shown


def test_help_and_skill_have_every_op_with_an_example():
    h = manage("help", topic="overview_propose")
    for typ in AG.OP_TYPES:
        assert f'"type":"{typ}"' in h, typ
    assert "list of up to 12" in h and "as a whole" in h
    import os
    s = open(os.path.join(os.path.dirname(__file__), "..", "skills", "extend", "SKILL.md"), encoding="utf-8").read()
    for typ in AG.OP_TYPES:
        assert typ in s, typ
    assert "up to 12" in s and "as a whole" in s


def test_no_new_op_applies_without_the_persons_approval_and_none_calls_a_model(ready, monkeypatch):
    S = ready  # noqa: F811
    from canongraph.overview import factsheet as F
    monkeypatch.setattr(F, "CALLER", lambda *a, **k: (_ for _ in ()).throw(AssertionError("a model was called")))
    before = json.dumps(page(S), sort_keys=True, default=str)
    for op in ({"type": "hide_tab", "tab_id": "tlarch"}, {"type": "restore_default"},
               {"type": "remove_block", "block_id": "nlarch"}):
        propose(op)
    assert json.dumps(page(S), sort_keys=True, default=str) == before
