"""cg302: re-reading, three leftovers from a second real run: an open matter is a question, not a statement;
an assumption and a question about the same thing are one (the assumption stays); a saved note and the current
value of what a later version changed survive the one-source rule. Invented data (plants and trees); fake provider."""
import pytest

from canongraph import rereading as RR
from tests._calm_memory import calm_memory  # noqa: F401
from tests.test_cg297_rereading import (  # noqa: F401  (fixtures and helpers)
    AT, S, _clock, _setup, _tick, fake, find, handles, run)
from tests.test_cg301_rereading import (  # noqa: F401
    _active, _by_name, _link, _plan, _stated, _vtt)


@pytest.fixture(autouse=True)
def _across_only(_clock, monkeypatch):
    monkeypatch.setattr(RR, "ACROSS_ONLY", True)


def _cedar(S):
    S.ingest_document("Cedar memo.md", "# Cedar memo\n\nWho owns the cedar lot? This is still open.\n", source="Cedar memo.md")
    S.ingest_document("Cedar deed.md", "# Cedar deed\n\nThe cedar lot is owned by Tom Elm.\n", source="Cedar deed.md")
    AT.update({"Cedar memo.md": 1.0, "Cedar deed.md": 5.0})


def _answers_link(pr):
    return {"op": "add", "type": "answers", "a": find(pr, "owned by Tom Elm", "d"), "b": find(pr, "Who owns", "d"),
            "later": find(pr, "owned by Tom Elm", "d"), "why": "The deed answers the memo.",
            "quote_a": "The cedar lot is owned by Tom Elm", "quote_b": "Who owns the cedar lot"}


# -- 1: an open matter is a question ------------------------------------------------------------------------------

def test_a_statement_that_a_matter_is_open_is_kept_as_an_open_question_never_a_statement(S, fake):
    _cedar(S)
    _setup(S)
    fake.reply = lambda pr: {"links": [_answers_link(pr)], "statements": [
        _stated(pr, "The memo says who owns the cedar lot is still open.", "Who owns", "Who owns the cedar lot? This is still open.")]}
    out = run(S)
    u = RR.load(S)
    assert _active(S) == []
    # cg303: nor is it turned into a question by code (its words are a statement's); the model asks it itself
    assert not u["questions"] and out["dropped"] == 1


def test_an_open_statement_and_the_statement_that_answers_it_leave_only_the_answer(S, fake):
    _cedar(S)
    _setup(S)
    fake.reply = lambda pr: {"links": [_answers_link(pr)], "statements": [
        _stated(pr, "The memo says who owns the cedar lot is still open.", "Who owns", "Who owns the cedar lot? This is still open."),
        _stated(pr, "The cedar lot is owned by Tom Elm.", "owned by Tom Elm", "The cedar lot is owned by Tom Elm")]}
    run(S)
    u = RR.load(S)
    assert _active(S) == ["The cedar lot is owned by Tom Elm."]
    assert not [q for q in u["questions"].values() if q["open"]]


def _legacy_open_statement(S):
    """An earlier pass left 'it is open' as a statement (an older engine did)."""
    u = RR.load(S)
    u["stmts"]["tlegacy01"] = {"id": "tlegacy01", "text": "The memo says who owns the cedar lot is still open.", "mark": "stated",
                               "active": True, "notright": False, "doc": "x", "name": "Cedar memo.md",
                               "quote": "Who owns the cedar lot? This is still open.", "sig": "s1", "history": [], "order": 1}
    u["order"] = 1
    RR._save(S, u)


def test_an_open_statement_from_an_earlier_pass_is_withdrawn_when_a_later_statement_answers_it(S, fake):
    _cedar(S)
    _setup(S)
    fake.reply = {}
    run(S)
    _legacy_open_statement(S)
    _tick(S)
    fake.reply = lambda pr: {"links": [_answers_link(pr)], "statements": [
        _stated(pr, "The cedar lot is owned by Tom Elm.", "owned by Tom Elm", "The cedar lot is owned by Tom Elm")]}
    run(S)
    u = RR.load(S)
    assert _active(S) == ["The cedar lot is owned by Tom Elm."]
    assert not u["stmts"]["tlegacy01"]["active"]


def test_the_prompt_says_an_open_matter_is_a_question():
    t = RR.RULES
    assert "is still open" in t and "never a statement" in t and "worded as a question" in t


# -- 2: not both an assumption and a question about the same thing -------------------------------------------------

def _alder(S):
    S.ingest_document("Alder quote.md", "# Alder quote\n\nSaplings are supplied by Alder Nursery Company.\n", source="Alder quote.md")
    S.ingest_document("Alder notes.md", "# Alder notes\n\nAlder Nursery will deliver the saplings in May.\n", source="Alder notes.md")
    AT.update({"Alder quote.md": 1.0, "Alder notes.md": 5.0})


_SAME = "Is the Alder Nursery in the notes the same firm as Alder Nursery Company in the quote?"
_ASSUME = {"id": None, "text": "Alder Nursery in the notes is the same firm as Alder Nursery Company in the quote.",
           "mark": "assumed", "why": "The names are alike and both concern the saplings.",
           "confirm": "a document that names Alder Nursery Company as the deliverer"}


def test_a_question_about_what_the_pass_assumed_is_not_asked_the_assumption_stays(S, fake):
    _alder(S)
    _setup(S)
    fake.reply = {"statements": [_ASSUME], "questions": [{"id": None, "text": _SAME}]}
    out = run(S)
    u = RR.load(S)
    assert [s["mark"] for s in u["stmts"].values() if s["active"]] == ["assumed"]
    assert not u["questions"] and out["dropped"] == 1


def test_a_question_about_other_names_is_still_asked_beside_an_assumption(S, fake):
    _alder(S)
    _setup(S)
    fake.reply = {"statements": [_ASSUME], "questions": [{"id": None, "text": "Is the Maple Nursery in the notes the same firm as Maple Nursery Company?"}]}
    run(S)
    assert len([q for q in RR.load(S)["questions"].values() if q["open"]]) == 1


def test_the_prompt_says_not_to_assume_and_ask_the_same_thing():
    assert "never both an assumption and a question about the same thing" in RR.RULES


# -- 3: the one-source rule keeps a saved note and the current value of what a later version changed ---------------

def _note(S):
    S.ingest_document("notes/pond-glass-20260101-000000", "Pond glass\n\nThe pond glass was replaced in April.\n",
                      source="session notes")
    AT["notes/pond-glass-20260101-000000"] = 2.0


def test_a_saved_note_is_kept_though_it_rests_on_one_source(S, fake):
    _note(S)
    _setup(S)
    fake.reply = lambda pr: {"statements": [_stated(pr, "The pond glass was replaced in April.", "pond glass was replaced",
                                                    "The pond glass was replaced in April")]}
    run(S)
    (s,) = [x for x in RR.load(S)["stmts"].values() if x["active"]]
    assert s["mark"] == "note"


def test_a_saved_note_is_the_last_to_be_withdrawn_for_the_cap(S, fake):
    _note(S)
    _setup(S)
    fake.reply = lambda pr: {"statements": [_stated(pr, "The pond glass was replaced in April.", "pond glass was replaced",
                                                    "The pond glass was replaced in April")]}
    run(S)
    for k in range(2):
        _tick(S)
        fake.reply = (lambda k: lambda pr: {"statements": [
            {"id": None, "text": f"Birch plot {k}-{i} may need thinning.", "mark": "assumed", "why": "w", "confirm": "c"}
            for i in range(8)]})(k)
        run(S)
    act = [s for s in RR.load(S)["stmts"].values() if s["active"]]
    assert len(act) == 12 and any(s["mark"] == "note" for s in act)


def test_the_prompt_keeps_notes_and_current_values():
    t = RR.RULES
    assert "A saved note is always kept" in t
    assert "the later source's figure is kept as stated" in t and "give the difference as deduced" in t


def test_the_current_value_a_later_version_states_is_kept_though_the_model_gave_none_that_survives(S, fake):
    _plan(S)
    _setup(S)
    fake.reply = lambda pr: {"links": [_v2(pr)], "statements": [      # a figure the quote lacks: refused by code
        _stated(pr, "The birch grove grew from 40 to 55 trees.", "55 trees", "The birch grove has 55 trees")]}
    run(S)
    (s,) = [x for x in RR.load(S)["stmts"].values() if x["active"]]
    assert s["mark"] == "stated" and "55 trees" in s["text"] and s["name"] == "Birch plan v2.md"
    assert "40" not in s["text"]


def _v2(pr):
    return _link(pr, "later_version", "55 trees", "40 trees", "The birch grove has 55 trees", "The birch grove has 40 trees")


def test_a_later_version_replaces_the_older_statement_with_the_current_value(S, fake):
    _plan(S)
    _setup(S)
    # the older plan's figure was stated earlier (its source is tied to a call, so the gate lets it through)
    u = RR.load(S)
    u["stmts"]["told1"] = {"id": "told1", "text": "The birch grove has 40 trees.", "mark": "stated", "active": True,
                           "notright": False, "doc": "Birch plan.md", "name": "Birch plan.md", "quote": "The birch grove has 40 trees",
                           "sig": "s", "history": [], "order": 1}
    RR._save(S, u)
    fake.reply = lambda pr: {"links": [_v2(pr)]}
    run(S)
    assert _active(S) == ["The birch grove has 55 trees."]   # cg303: the source's sentence


def test_nothing_is_added_for_a_link_whose_figures_do_not_differ(S, fake):
    _plan(S)
    S.ingest_document("Birch plan copy.md", "# Birch plan copy\n\nThe birch grove has 40 trees. Owner: Tom Elm.\n", source="Birch plan copy.md")
    AT["Birch plan copy.md"] = 6.0
    _setup(S)
    fake.reply = lambda pr: {"links": [_link(pr, "later_version", "Owner: Tom Elm", "40 trees. Owner: Ada",
                                             "The birch grove has 40 trees. Owner: Tom Elm", "The birch grove has 40 trees. Owner: Ada")]}
    run(S)
    assert _active(S) == []


def test_a_call_and_a_document_that_arrived_later_are_not_ordered_by_code(S, fake, tmp_path, monkeypatch):
    """cg303: "later" here is only the order in which the files came into the memory, not a date either states;
    code does not deduce which figure is current from that (cg302 did). The question stays; nothing is stated."""
    _by_name(monkeypatch)
    _plan(S, v2=False)
    _vtt(S, tmp_path, "Birch call.vtt", "Ada Birch: Welcome to the grove review.", "Tom Elm: The birch grove has 40 trees.",
         "Ada Birch: Noted, we will see.", "Tom Elm: Thank you all for joining the review today.")
    AT["Birch call.vtt"] = 2.0
    S.ingest_document("Birch survey.md", "# Birch survey\n\nThe birch grove has 55 trees.\n", source="Birch survey.md")
    AT["Birch survey.md"] = 9.0
    _setup(S)
    fake.reply = lambda pr: {"questions": [{"id": None, "text": "The call says the birch grove has 40 trees but the survey says 55: which is current?"}]}
    run(S)
    u = RR.load(S)
    assert len([q for q in u["questions"].values() if q["open"]]) == 1
    assert not u["stmts"]


def test_a_call_and_a_document_the_dates_do_not_order_stay_a_question(S, fake, tmp_path, monkeypatch):
    _by_name(monkeypatch)
    _plan(S, v2=False)
    _vtt(S, tmp_path, "Birch call.vtt", "Ada Birch: Welcome to the grove review.", "Tom Elm: The birch grove has 40 trees.",
         "Ada Birch: Noted, we will see.", "Tom Elm: Thank you all for joining the review today.")
    S.ingest_document("Birch survey.md", "# Birch survey\n\nThe birch grove has 55 trees.\n", source="Birch survey.md")
    AT["Birch call.vtt"] = AT["Birch survey.md"] = 5.0
    _setup(S)
    fake.reply = lambda pr: {"questions": [{"id": None, "text": "The call says the birch grove has 40 trees but the survey says 55: which is current?"}]}
    run(S)
    assert len([q for q in RR.load(S)["questions"].values() if q["open"]]) == 1
