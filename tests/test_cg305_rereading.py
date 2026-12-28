"""cg305: a superseded statement stays active. The model says what a new statement replaces (code checks it against
the links), a statement from an older version is shown as such, and "which is current?" between a document and its
later version is not asked. Invented data (plants and trees); fake provider; no model, no network."""
import pytest

from canongraph import rereading as RR
from canongraph.overview import text as OT
from tests._calm_memory import calm_memory  # noqa: F401
from tests.test_cg297_rereading import (  # noqa: F401  (fixtures and helpers)
    AT, S, _clock, _setup, _tick, fake, find, handles, run)
from tests.test_cg301_rereading import _active, _link, _plan, _stated


@pytest.fixture(autouse=True)
def _across_only(_clock, monkeypatch):
    monkeypatch.setattr(RR, "ACROSS_ONLY", True)
    # the code's own current value (cg303) would state the v2 sentence by itself here; these tests are about what the
    # MODEL says, so it is off (a real model's wording rarely meets its one-sentence rule)
    monkeypatch.setattr(RR._Pass, "current_values", lambda self: None)


OLD = "Ada counted 40 trees in the birch grove."
NEW = "The birch grove has 55 trees."


def _first(S, fake, extra_old=None):
    """Pass 1: the link (v2 is a later version of v1) and a statement from v1 in words the code's own pruning
    would not match to the v2 statement."""
    _plan(S)
    _setup(S)
    fake.reply = lambda pr: {
        "links": [_link(pr, "later_version", "55 trees", "40 trees", "The birch grove has 55 trees",
                        "The birch grove has 40 trees")],
        "statements": [_stated(pr, OLD, "40 trees", "The birch grove has 40 trees", **(extra_old or {}))]}
    run(S)
    assert _active(S) == [OLD]


def _second(S, fake, new_extra=None, text=NEW, needle="55 trees", quote="The birch grove has 55 trees"):
    _tick(S)
    fake.reply = lambda pr: {"statements": [
        _stated(pr, text, needle, quote, replaces=[find(pr, "40 trees", "t")], **(new_extra or {}))]}
    return run(S)


def test_the_model_names_what_a_new_statement_replaces_and_code_withdraws_it(S, fake):
    _first(S, fake)
    _second(S, fake)
    assert _active(S) == [NEW]
    old = [s for s in RR.load(S)["stmts"].values() if s["text"] == OLD][0]
    assert not old["active"] and "newer version" in old["history"][-1]["note"]


def test_a_statement_the_model_names_that_is_not_from_the_older_side_of_a_link_stays(S, fake):
    _first(S, fake)
    S.ingest_document("Cedar guide.md", "# Cedar guide\n\nCedars are pruned in late winter by Tom Elm.\n", source="Cedar guide.md")
    AT["Cedar guide.md"] = 2.0
    _tick(S)
    # the model names the birch statement while the new one comes from a source that no link makes newer than v1
    fake.reply = lambda pr: {"links": [_link(pr, "same_subject", "Cedars are pruned", "40 trees",
                                             "Cedars are pruned in late winter", "The birch grove has 40 trees")],
                             "statements": [_stated(pr, "Cedars are pruned in late winter.", "Cedars are pruned",
                                                    "Cedars are pruned in late winter", replaces=[find(pr, "40 trees", "t")])]}
    run(S)
    assert OLD in _active(S) and "Cedars are pruned in late winter." in _active(S)


def test_nothing_is_withdrawn_when_the_new_statement_is_not_kept(S, fake):
    _first(S, fake)
    out = _second(S, fake, quote="The birch grove has 99 trees")           # a quote that is not in v2
    assert _active(S) == [OLD] and out["dropped"] >= 1


def test_a_statement_the_person_confirmed_is_not_withdrawn(S, fake):
    _first(S, fake)
    u = RR.load(S)
    for s in u["stmts"].values():
        s["confirmed"] = True
    RR._save(S, u)
    _second(S, fake)
    assert OLD in _active(S) and NEW in _active(S)


def test_an_unknown_handle_replaces_nothing(S, fake):
    _first(S, fake)
    _tick(S)
    fake.reply = lambda pr: {"statements": [_stated(pr, NEW, "55 trees", "The birch grove has 55 trees", replaces=["t99", 7, None])]}
    run(S)
    assert OLD in _active(S)


def test_a_deduction_that_names_both_is_history_and_stays(S, fake):
    _first(S, fake)
    _tick(S)

    def reply(pr):
        return {"statements": [
            _stated(pr, NEW, "55 trees", "The birch grove has 55 trees", replaces=[find(pr, "40 trees", "t")]),
            {"id": None, "text": "The grove count rose by 15 trees.", "mark": "deduced",
             "from": [find(pr, "40 trees", "t"), "n1"], "why": "55 is 15 more than 40."}]}
    fake.reply = reply
    run(S)
    assert _active(S) == sorted([NEW, "The grove count rose by 15 trees."])


def test_undo_of_the_run_restores_the_replaced_statement(S, fake):
    _first(S, fake)
    out = _second(S, fake)
    assert _active(S) == [NEW]
    assert RR.undo_run(S, out["run"]) >= 1
    assert OLD in _active(S) and NEW not in _active(S)


# -- 2: "from an earlier version" ---------------------------------------------------------------------------------

def test_a_statement_from_the_older_side_of_a_later_version_is_shown_from_an_earlier_version(S, fake):
    _first(S, fake)
    v = RR.view(S)
    (st,) = v["statements"]
    assert st["earlier"] is True
    ov = {"understanding": v}
    assert any(ln == "- stated (from an earlier version): " + OLD for ln in OT._understanding_lines(ov))


def test_the_words_go_away_with_the_withdrawal_and_never_show_on_the_newer_one(S, fake):
    _first(S, fake)
    _tick(S)
    fake.reply = lambda pr: {"statements": [_stated(pr, NEW, "55 trees", "The birch grove has 55 trees")]}
    run(S)
    by = {s["text"]: s["earlier"] for s in RR.view(S)["statements"]}
    assert by[OLD] is True and by[NEW] is False
    _second(S, fake)
    assert [s["text"] for s in RR.view(S)["statements"]] == [NEW]
    assert "from an earlier version" not in "\n".join(OT._understanding_lines({"understanding": RR.view(S)}))


def test_the_prompt_tells_the_model_which_statements_are_from_an_earlier_version(S, fake):
    _first(S, fake)
    _tick(S)
    fake.reply = {}
    run(S)
    assert "from an earlier version" in fake.prompts[-1]


def test_an_update_link_is_not_a_version(S, fake):
    _plan(S, v2=False)
    S.ingest_document("Birch final.md", "# Birch final\n\nFINAL. The birch grove has 55 trees.\n", source="Birch final.md")
    AT["Birch final.md"] = 5.0
    _setup(S)
    fake.reply = lambda pr: {
        "links": [_link(pr, "updates", "55 trees", "40 trees", "FINAL. The birch grove has 55 trees",
                        "The birch grove has 40 trees")],
        "statements": [_stated(pr, OLD, "40 trees", "The birch grove has 40 trees")]}
    run(S)
    assert [s["earlier"] for s in RR.view(S)["statements"]] == [False]


# -- 3: the link answers "which is current?" ----------------------------------------------------------------------

def _ask(S, fake, text):
    fake.reply = {"questions": [{"id": None, "text": text}]}
    _tick(S)
    return run(S)


def test_which_is_current_between_a_document_and_its_later_version_is_not_asked(S, fake):
    _first(S, fake)
    out = _ask(S, fake, "Which tree count is current: 40 trees (Birch plan) or 55 trees (Birch plan v2)?")
    assert not [q for q in RR.load(S)["questions"].values() if q["open"]] and out["dropped"] >= 1


def test_which_is_current_between_a_call_and_a_document_is_still_asked(S, fake, tmp_path):
    from tests.test_cg301_rereading import _vtt
    _plan(S, v2=False)
    _vtt(S, tmp_path, "Birch call.vtt", "Ada Birch: Welcome to the grove review.", "Tom Elm: The birch grove now has 55 trees.",
         "Ada Birch: Noted, we will see.", "Tom Elm: Thank you all for joining the review today.")
    _setup(S)
    out = _ask(S, fake, "Which tree count is current: 40 trees (Birch plan) or 55 trees (Birch call)?")
    assert len([q for q in RR.load(S)["questions"].values() if q["open"]]) == 1, out


def test_another_question_between_the_two_versions_is_still_asked(S, fake):
    _first(S, fake)
    _ask(S, fake, "When will the grove grow from 40 trees to 55 trees at the north fence?")
    assert len([q for q in RR.load(S)["questions"].values() if q["open"]]) == 1
