"""cg301: re-reading says less (across sources, not a document restated), marks mean what they say, questions the
pass can answer are not asked, link types mean one thing each. Invented data (plants and trees); fake provider."""
import pytest

from canongraph import rereading as RR
from tests._calm_memory import calm_memory  # noqa: F401
from tests.test_cg297_rereading import (  # noqa: F401  (fixtures and helpers)
    AT, S, _clock, _setup, _tick, fake, find, handles, run)


def _vtt(S, tmp_path, name, *lines):
    p = tmp_path / name
    p.write_text("WEBVTT\n\n" + "".join(f"00:00:{5 + 10 * i:02d}.000 --> 00:00:{12 + 10 * i:02d}.000\n{ln}\n\n"
                                        for i, ln in enumerate(lines)))
    S.ingest_file(str(p))
    AT[name] = 6.0


@pytest.fixture(autouse=True)
def _across_only(_clock, monkeypatch):
    monkeypatch.setattr(RR, "ACROSS_ONLY", True)


def _by_name(monkeypatch):
    """Recency by file name (a call's document id carries its path)."""
    def recency(s, items):
        for i, it in enumerate(items):
            it["at"] = next((v for k, v in AT.items() if str(it["id"]).endswith(k)), float(i + 1))
    monkeypatch.setattr(RR, "_recency", recency)


def _plan(S, v2=True, call=None):
    S.ingest_document("Birch plan.md", "# Birch plan\n\nThe birch grove has 40 trees. Owner: Ada Birch.\n", source="Birch plan.md")
    AT["Birch plan.md"] = 1.0
    if v2:
        S.ingest_document("Birch plan v2.md", "# Birch plan v2\n\nThe birch grove has 55 trees. Owner: Ada Birch.\n",
                          source="Birch plan v2.md")
        AT["Birch plan v2.md"] = 5.0
    if call:
        _vtt(S, call, "Birch call.vtt", "Ada Birch: Welcome to the grove review.", "Tom Elm: The birch grove now has 55 trees.",
         "Ada Birch: Noted, we will see.", "Tom Elm: Thank you all for joining the review today.")


def _link(pr, typ, a, b, qa, qb, later=None):
    return {"op": "add", "type": typ, "a": find(pr, a, "d"), "b": find(pr, b, "d"), "later": find(pr, later or a, "d"),
            "why": "The later one changes the count.", "quote_a": qa, "quote_b": qb}


def test_a_newer_version_of_the_same_document_is_always_later_version(S, fake):
    _plan(S)
    _setup(S)
    fake.reply = lambda pr: {"links": [_link(pr, "updates", "55 trees", "40 trees", "The birch grove has 55 trees", "The birch grove has 40 trees")]}
    run(S)
    ln = list(RR.load(S)["links"].values())
    assert len(ln) == 1 and ln[0]["type"] == "later_version" and ln[0]["a"]["name"] == "Birch plan v2.md"


def test_a_call_is_never_a_later_version_of_a_document(S, fake, tmp_path, monkeypatch):
    _by_name(monkeypatch)
    _plan(S, v2=False, call=tmp_path)
    _setup(S)
    fake.reply = lambda pr: {"links": [_link(pr, "later_version", "now has 55 trees", "has 40 trees",
                                             "The birch grove now has 55 trees", "The birch grove has 40 trees")]}
    run(S)
    ln = list(RR.load(S)["links"].values())
    assert len(ln) == 1 and ln[0]["type"] == "updates" and ln[0]["a"]["name"] == "Birch call.vtt"


def test_the_prompt_says_in_one_line_when_each_link_type_applies():
    for typ in RR.LINK_TYPES:
        lines = [ln for ln in RR.RULES.split("\n") if ln.lstrip().startswith(f"- {typ}:")]
        assert len(lines) == 1, typ
    assert "newer version of the same document" in RR.RULES



def _v2(pr):
    return _link(pr, "later_version", "55 trees", "40 trees", "The birch grove has 55 trees", "The birch grove has 40 trees")


def _stmt_reply(pr, **kw):
    d = find(pr, "40 trees", "d")
    return {"statements": [{"id": None, "mark": "stated", "source": d, "quote": "The birch grove has 40 trees", **kw}]}


def test_stated_means_one_source_says_exactly_this_so_a_figure_it_does_not_hold_is_not_stated(S, fake):
    _plan(S)
    _setup(S)
    fake.reply = lambda pr: dict(_stmt_reply(pr, text="The birch grove grew from 40 to 55 trees."), links=[_v2(pr)])
    out = run(S)
    # the model's wording is refused; code states the later version's own figure (cg302)
    assert out["dropped"] == 1 and len(RR.load(S)["links"]) == 1
    assert [s["text"] for s in RR.load(S)["stmts"].values()] == ["The birch grove has 55 trees."]   # cg303: the source's sentence
    _tick(S)
    fake.reply = lambda pr: dict(_stmt_reply(pr, text="The birch grove has 40 trees."), links=[_v2(pr)])
    run(S)
    assert {s["mark"] for s in RR.load(S)["stmts"].values()} == {"stated"}


def test_a_speakers_expectation_on_a_call_is_assumed_not_stated(S, fake, tmp_path, monkeypatch):
    _by_name(monkeypatch)
    _plan(S, v2=False)
    _vtt(S, tmp_path, "Birch call.vtt", "Ada Birch: Welcome to the grove review.", "Tom Elm: I expect the birch grove to double next year.",
         "Ada Birch: Noted, we will see.", "Tom Elm: Thank you all for joining the review today.")
    _setup(S)
    fake.reply = lambda pr: {"statements": [{"id": None, "text": "Tom Elm expects the birch grove to double.", "mark": "stated",
                                             "source": find(pr, "to double", "d"), "quote": "I expect the birch grove to double next year"}]}
    run(S)
    (s,) = RR.load(S)["stmts"].values()
    assert s["mark"] == "assumed" and s["why"] and s["confirm"] and "double" in s["text"]


def test_the_prompt_defines_the_three_marks():
    t = RR.RULES
    assert "stated: one source says exactly this" in t
    assert "Never for a summary of two documents" in t
    assert "deduced: drawn from two or more sources" in t
    assert "assumed: a person's expectation or opinion on a call" in t


def test_a_question_the_pass_can_answer_from_its_own_statements_is_not_asked(S, fake):
    _plan(S)
    _setup(S)
    fake.reply = lambda pr: {
        "links": [_v2(pr)],
        "statements": [{"id": None, "text": "The birch grove has 55 trees.", "mark": "stated",
                        "source": find(pr, "55 trees", "d"), "quote": "The birch grove has 55 trees"}],
        "questions": [{"id": None, "text": "How many trees does the birch grove have?"},
                      {"id": None, "text": "Who owns the cedar lot?"}]}
    out = run(S)
    qs = [q["text"] for q in RR.load(S)["questions"].values() if q["open"]]
    assert qs == ["Who owns the cedar lot?"] and out["dropped"] == 1


def test_a_question_is_closed_in_the_pass_whose_sources_answer_it(S, fake):
    S.ingest_document("Cedar memo.md", "# Cedar memo\n\nWho owns the cedar lot? This is still open.\n", source="Cedar memo.md")
    AT["Cedar memo.md"] = 1.0
    _setup(S)
    fake.reply = {"questions": [{"id": None, "text": "Who owns the cedar lot?"}]}
    run(S)
    assert [q["open"] for q in RR.load(S)["questions"].values()] == [True]
    S.ingest_document("Cedar deed.md", "# Cedar deed\n\nThe cedar lot is owned by Tom Elm.\n", source="Cedar deed.md")
    AT["Cedar deed.md"] = 5.0
    _tick(S)
    fake.reply = lambda pr: {"statements": [{"id": None, "text": "Tom Elm owns the cedar lot.", "mark": "stated",
                                             "source": find(pr, "owned by Tom Elm", "d"),
                                             "quote": "The cedar lot is owned by Tom Elm"}]}
    run(S)
    (q,) = RR.load(S)["questions"].values()
    assert q["open"] is False and q["closed"]["name"] == "Cedar deed.md" and "owned by Tom Elm" in q["closed"]["quote"]


def test_the_prompt_asks_only_what_the_pass_cannot_answer():
    assert "Do not ask a question that your own statements in this reply answer" in RR.RULES
    assert "close it in the same reply" in RR.RULES


# -- statements: across sources, once, withdrawn when replaced, at most 12 ------------------------------------------

def _stated(pr, text, needle, quote, **kw):
    return {"id": None, "text": text, "mark": "stated", "source": find(pr, needle, "d"), "quote": quote, **kw}


def _active(S):
    return sorted(s["text"] for s in RR.load(S)["stmts"].values() if s["active"])


def test_a_statement_resting_on_one_unconnected_source_is_not_kept(S, fake):
    _plan(S, v2=False)
    S.ingest_document("Cedar guide.md", "# Cedar guide\n\nCedars are pruned in late winter by Tom Elm.\n", source="Cedar guide.md")
    AT["Cedar guide.md"] = 2.0
    _setup(S)
    fake.reply = lambda pr: {"statements": [
        _stated(pr, "Cedars are pruned in late winter.", "late winter", "Cedars are pruned in late winter"),
        _stated(pr, "The birch grove has 40 trees.", "40 trees", "The birch grove has 40 trees")]}
    out = run(S)
    assert _active(S) == [] and out["dropped"] == 2


def test_the_current_value_of_what_a_later_source_changed_is_kept(S, fake):
    _plan(S)
    _setup(S)
    fake.reply = lambda pr: {
        "links": [_link(pr, "later_version", "55 trees", "40 trees", "The birch grove has 55 trees", "The birch grove has 40 trees")],
        "statements": [_stated(pr, "The birch grove has 55 trees.", "55 trees", "The birch grove has 55 trees")]}
    run(S)
    assert _active(S) == ["The birch grove has 55 trees."]


def test_a_question_another_source_raised_is_answered_by_a_kept_statement(S, fake):
    S.ingest_document("Cedar memo.md", "# Cedar memo\n\nWho owns the cedar lot? This is still open.\n", source="Cedar memo.md")
    S.ingest_document("Cedar deed.md", "# Cedar deed\n\nThe cedar lot is owned by Tom Elm.\n", source="Cedar deed.md")
    AT.update({"Cedar memo.md": 1.0, "Cedar deed.md": 5.0})
    _setup(S)
    fake.reply = lambda pr: {"questions": [{"id": None, "text": "Who owns the cedar lot?"}]}
    run(S)
    S.ingest_document("Cedar deed copy.md", "# Cedar deed\n\nThe cedar lot is owned by Tom Elm.\n", source="Cedar deed copy.md")
    AT["Cedar deed copy.md"] = 6.0
    _tick(S)
    fake.reply = lambda pr: {"statements": [_stated(pr, "Tom Elm owns the cedar lot.", "owned by Tom Elm",
                                                    "The cedar lot is owned by Tom Elm")]}
    out = run(S)
    assert _active(S) == ["Tom Elm owns the cedar lot."] and out["dropped"] == 0


def test_two_statements_saying_the_same_thing_are_one_and_the_newer_is_kept(S, fake):
    _plan(S)
    _setup(S)
    link = lambda pr: _link(pr, "later_version", "55 trees", "40 trees", "The birch grove has 55 trees", "The birch grove has 40 trees")
    fake.reply = lambda pr: {"links": [link(pr)], "statements": [
        _stated(pr, "The birch grove has 55 trees.", "55 trees", "The birch grove has 55 trees")]}
    run(S)
    _tick(S)
    fake.reply = lambda pr: {"statements": [
        _stated(pr, "There are 55 trees in the birch grove.", "55 trees", "The birch grove has 55 trees")]}
    run(S)
    assert _active(S) == ["There are 55 trees in the birch grove."]
    old = [s for s in RR.load(S)["stmts"].values() if not s["active"]]
    assert len(old) == 1 and old[0]["text"] == "The birch grove has 55 trees." and old[0]["history"]


def test_a_superseded_statement_is_withdrawn_in_the_pass_that_states_its_replacement(S, fake):
    _plan(S, v2=False)
    S.ingest_document("Birch plan notes.md", "# Birch notes\n\nTom Elm walked the birch grove with Ada Birch.\n", source="Birch plan notes.md")
    AT["Birch plan notes.md"] = 3.0
    _setup(S)
    fake.reply = lambda pr: {
        "links": [{"op": "add", "type": "discusses", "a": find(pr, "walked the birch grove", "d"), "b": find(pr, "40 trees", "d"),
                   "why": "The notes are about the grove.", "quote_a": "Tom Elm walked the birch grove with Ada Birch",
                   "quote_b": "The birch grove has 40 trees"}],
        "statements": [_stated(pr, "The birch grove has 40 trees.", "40 trees", "The birch grove has 40 trees")]}
    run(S)
    assert _active(S) == ["The birch grove has 40 trees."]
    S.ingest_document("Birch plan v2.md", "# Birch plan v2\n\nThe birch grove has 55 trees. Owner: Ada Birch.\n", source="Birch plan v2.md")
    AT["Birch plan v2.md"] = 8.0
    fake.reply = lambda pr: {   # the model forgets to withdraw the old statement or to reuse its id
        "links": [_link(pr, "later_version", "55 trees", "40 trees", "The birch grove has 55 trees", "The birch grove has 40 trees")],
        "statements": [_stated(pr, "The birch grove has 55 trees.", "55 trees", "The birch grove has 55 trees")]}
    out = run(S)
    assert _active(S) == ["The birch grove has 55 trees."]
    wd = [s for s in RR.load(S)["stmts"].values() if not s["active"]]
    assert len(wd) == 1 and wd[0]["history"][-1]["run"].startswith(out["run"])


def test_at_most_12_active_statements_oldest_unreferenced_withdrawn_first_history_kept(S, fake):
    _plan(S, v2=False)
    _setup(S)
    mk = lambda lo, hi: lambda pr: {"statements": [
        {"id": None, "text": f"Birch plot {i} may need thinning.", "mark": "assumed", "why": f"plot {i}", "confirm": f"a count of plot {i}"}
        for i in range(lo, hi)]}
    fake.reply = mk(0, 12)
    run(S)
    assert len(_active(S)) == 12
    u = RR.load(S)
    first = min(u["stmts"].values(), key=lambda s: s["order"])
    first["pinned"] = True                       # the person pinned the oldest one
    RR._save(S, u)
    _tick(S)
    fake.reply = mk(12, 15)
    run(S)
    u = RR.load(S)
    act = [s for s in u["stmts"].values() if s["active"]]
    assert len(act) == 12 and first["id"] in {s["id"] for s in act}
    gone = [s for s in u["stmts"].values() if not s["active"]]
    assert sorted(s["text"] for s in gone) == [f"Birch plot {i} may need thinning." for i in (1, 2, 3)]
    assert all(s["history"] for s in gone)


def test_a_statement_another_one_rests_on_is_not_withdrawn_for_the_cap(S, fake):
    _plan(S)
    _setup(S)
    fake.reply = lambda pr: {"links": [_link(pr, "later_version", "55 trees", "40 trees", "The birch grove has 55 trees", "The birch grove has 40 trees")],
                             "statements": [_stated(pr, "The birch grove has 55 trees.", "55 trees", "The birch grove has 55 trees")]}
    run(S)
    base = next(iter(RR.load(S)["stmts"]))
    _tick(S)
    fake.reply = lambda pr: {"statements": [{"id": None, "text": "The grove has 15 more trees than it had.", "mark": "deduced",
                                             "from": [find(pr, "has 55 trees", "t")], "why": "55 is 15 more than 40."}]}
    run(S)
    u = RR.load(S)
    next(x for k, x in u["stmts"].items() if k != base)["pinned"] = True      # the person pinned the deduced one
    RR._save(S, u)
    for k in range(2):
        _tick(S)
        fake.reply = (lambda k: lambda pr: {"statements": [
            {"id": None, "text": f"Birch plot {k}-{i} may need thinning.", "mark": "assumed", "why": "w", "confirm": "c"}
            for i in range(6)]})(k)
        run(S)
    u = RR.load(S)
    assert u["stmts"][base]["active"] and sum(1 for s in u["stmts"].values() if s["active"]) == 12
    assert sum(1 for s in u["stmts"].values() if not s["active"]) == 2


def test_the_prompt_asks_for_what_is_learnt_across_sources():
    t = RR.RULES
    assert "at most 12 short statements" in t and "across sources or over time" in t.casefold()
    assert "Do not restate a single document" in t
    assert "withdraw" in t and "in the same reply" in t and "twice in other words" in t
