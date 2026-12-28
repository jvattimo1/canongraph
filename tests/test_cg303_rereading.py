"""cg303: independent review of the re-reading tuning (cg301, cg302). Each test fails without its fix. Invented data
(plants and trees); fake provider; no model, no network."""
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


# -- 2: a statement that a matter is open is not reworded into a question by code ---------------------------------

def test_an_open_matter_offered_as_a_statement_never_becomes_a_question_in_statement_words(S, fake):
    S.ingest_document("Hazel memo.md", "# Hazel memo\n\nThe hazel hedge contractor for the north field is still "
                      "undecided and the parish board meets next month about it.\n", source="Hazel memo.md")
    _setup(S)
    fake.reply = lambda pr: {"statements": [{
        "id": None, "mark": "stated", "source": find(pr, "hazel hedge", "d"),
        "text": "The hazel hedge contractor for the north field is still undecided and the parish board meets next month.",
        "quote": "The hazel hedge contractor for the north field is still undecided"}]}
    out = run(S)
    u = RR.load(S)
    assert not [s for s in u["stmts"].values() if s["active"]]
    assert not u["questions"], [q["text"] for q in u["questions"].values()]
    assert out["dropped"] == 1


def test_the_question_the_model_words_itself_is_kept(S, fake):
    S.ingest_document("Hazel memo.md", "# Hazel memo\n\nThe hazel hedge contractor is still undecided.\n",
                      source="Hazel memo.md")
    _setup(S)
    fake.reply = {"questions": [{"id": None, "text": "Who will cut the hazel hedge?"}]}
    run(S)
    assert [q["text"] for q in RR.load(S)["questions"].values() if q["open"]] == ["Who will cut the hazel hedge?"]


# -- 1: what code states itself from a later_version / updates link ------------------------------------------------

def _pair(S, old_text, new_text, old="Rowan budget draft.md", new="Rowan budget final.md"):
    S.ingest_document(old, f"# Rowan budget\n\n{old_text}\n", source=old)
    S.ingest_document(new, f"# Rowan budget\n\n{new_text}\n", source=new)
    AT.update({old: 1.0, new: 5.0})


def _updates(qa, qb, why="The final replaces the draft."):
    return lambda pr: {"links": [{"op": "add", "type": "updates", "a": find(pr, qa, "d"), "b": find(pr, qb, "d"),
                                  "later": find(pr, qa, "d"), "why": why, "quote_a": qa, "quote_b": qb}]}


def _code_made(S):
    return [s["text"] for s in RR.load(S)["stmts"].values() if s["active"]]


def test_code_states_the_later_sentence_in_the_sources_words_not_the_raw_line(S, fake):
    _pair(S, "DRAFT. The rowan budget is 12000 for the year. Pending.",
          "FINAL. The rowan budget is 15000 for the year. Approved.")
    _setup(S)
    fake.reply = _updates("FINAL. The rowan budget is 15000 for the year. Approved.",
                          "DRAFT. The rowan budget is 12000 for the year. Pending.")
    run(S)
    assert _code_made(S) == ["The rowan budget is 15000 for the year."]
    (s,) = [x for x in RR.load(S)["stmts"].values() if x["active"]]
    assert s["mark"] == "stated" and s["doc"] == "Rowan budget final.md" and s["quote"] == s["text"]


@pytest.mark.parametrize("old_text,new_text", [
    ("The rowan hedge is 20 metres long.", "The rowan hedge cost 30 pounds to plant."),          # another measure
    ("The rowan budget is 12000 pounds.", "The rowan budget is 12000 euros."),                   # same figure, unit
    ("The rowan budget is 12 thousand pounds.", "The rowan budget is 15000 pounds."),            # another unit
    ("The rowan survey of 2024 covers the north field.", "The rowan survey of 2025 covers the north field."),  # a year
    ("The rowan budget is 12000 for 40 trees.", "The rowan budget is 15000 for 55 trees."),     # two figures
    ("The rowan budget is 12000 for 2024.", "The rowan budget is 15000 for 2025."),             # another period
])
def test_code_states_nothing_unless_the_same_measure_changed_figure(S, fake, old_text, new_text):
    _pair(S, old_text, new_text)
    _setup(S)
    fake.reply = _updates(new_text.rstrip("."), old_text.rstrip("."))
    run(S)
    assert len(RR.load(S)["links"]) == 1
    assert _code_made(S) == []


def test_code_does_not_state_again_a_figure_the_person_said_is_not_right(S, fake):
    new_text = "FINAL. The rowan budget is 15000 for the year."
    _pair(S, "DRAFT. The rowan budget is 12000 for the year.", new_text)
    _setup(S)

    def first(pr):
        out = _updates(new_text, "DRAFT. The rowan budget is 12000 for the year.")(pr)
        out["statements"] = [{"id": None, "mark": "stated", "source": find(pr, "15000", "d"),
                              "text": "The final rowan budget is 15000.", "quote": "The rowan budget is 15000"}]
        return out
    fake.reply = first
    run(S)
    assert _code_made(S) == ["The final rowan budget is 15000."]
    (sid,) = [k for k, s in RR.load(S)["stmts"].items() if s["active"]]
    assert RR.not_right(S, sid)
    _tick(S)
    fake.reply = _updates(new_text, "DRAFT. The rowan budget is 12000 for the year.", why="The final is approved.")
    run(S)
    assert _code_made(S) == []


# -- 4: the pruning rules -------------------------------------------------------------------------------------------

def _two(S):
    S.ingest_document("Willow accounts.md", "# Willow accounts\n\nWillow revenue for the year was 10 million in 2024. "
                      "Willow cost for the year was 10 million in 2024.\n", source="Willow accounts.md")
    S.ingest_document("Willow call notes.md", "# Willow call notes\n\nThe willow accounts were read on the call.\n",
                      source="Willow call notes.md")
    AT.update({"Willow accounts.md": 1.0, "Willow call notes.md": 2.0})


def _tie(pr):
    return {"op": "add", "type": "discusses", "a": find(pr, "were read on the call", "d"), "b": find(pr, "revenue", "d"),
            "why": "The notes are about the accounts.", "quote_a": "The willow accounts were read on the call",
            "quote_b": "Willow revenue for the year was 10 million in 2024"}


def test_two_facts_with_the_same_source_and_figures_are_not_merged_as_one(S, fake):
    _two(S)
    _setup(S)
    fake.reply = lambda pr: {"links": [_tie(pr)], "statements": [
        _stated(pr, "Willow revenue for the year was 10 million in 2024.", "revenue",
                "Willow revenue for the year was 10 million in 2024"),
        _stated(pr, "Willow cost for the year was 10 million in 2024.", "revenue",
                "Willow cost for the year was 10 million in 2024")]}
    run(S)
    assert sorted(_active(S)) == ["Willow cost for the year was 10 million in 2024.",
                                  "Willow revenue for the year was 10 million in 2024."]


def test_the_same_fact_said_again_in_more_words_is_one(S, fake):
    _two(S)
    _setup(S)
    fake.reply = lambda pr: {"links": [_tie(pr)], "statements": [
        _stated(pr, "Willow revenue was 10 million in 2024.", "revenue", "Willow revenue for the year was 10 million in 2024"),
        _stated(pr, "Willow revenue for the year was 10 million in 2024.", "revenue",
                "Willow revenue for the year was 10 million in 2024")]}
    run(S)
    assert _active(S) == ["Willow revenue for the year was 10 million in 2024."]


def _versions(S, old, new):
    S.ingest_document("Aspen plan.md", f"# Aspen plan\n\n{old}\n", source="Aspen plan.md")
    S.ingest_document("Aspen plan v2.md", f"# Aspen plan v2\n\n{new}\n", source="Aspen plan v2.md")
    AT.update({"Aspen plan.md": 1.0, "Aspen plan v2.md": 5.0})


def _older_stated(S, text, quote):
    u = RR.load(S)
    u["stmts"]["told1"] = {"id": "told1", "text": text, "mark": "stated", "active": True, "notright": False,
                           "doc": "Aspen plan.md", "name": "Aspen plan.md", "quote": quote, "sig": "s", "history": [],
                           "order": 1}
    RR._save(S, u)


@pytest.mark.parametrize("old,new,old_stmt,new_stmt,kept", [
    # another measure from the newer version replaces nothing
    ("The aspen grove has 40 trees.", "The aspen grove has 40 trees. The aspen grove has 12 ponds.",
     "The aspen grove has 40 trees.", "The aspen grove has 12 ponds.", True),
    # another year replaces nothing
    ("Aspen revenue for the year was 10 in 2024.", "Aspen revenue for the year was 10 in 2024. Aspen revenue was 12 in 2025.",
     "Aspen revenue for the year was 10 in 2024.", "Aspen revenue was 12 in 2025.", True),
    # the same measure, a new figure: replaced
    ("The aspen grove has 40 trees.", "The aspen grove has 55 trees.",
     "The aspen grove has 40 trees.", "The aspen grove has 55 trees.", False),
])
def test_a_statement_is_replaced_only_by_a_newer_figure_of_the_same_measure_and_year(S, fake, old, new, old_stmt,
                                                                                      new_stmt, kept):
    _versions(S, old, new)
    _setup(S)
    _older_stated(S, old_stmt, old_stmt.rstrip("."))
    q = new_stmt.rstrip(".")
    fake.reply = lambda pr: {"links": [_link(pr, "later_version", "v2", "Aspen plan\n", new.split(". ")[0].rstrip("."),
                                             old.split(". ")[0].rstrip("."), later=None)],
                             "statements": [_stated(pr, new_stmt, q, q)]}
    run(S)
    act = _active(S)
    assert new_stmt in act
    assert (old_stmt in act) is kept


# -- 5: run-to-run stability: what the code does must not hang on the order of a reply or of batches ----------------

def _yew(S):
    S.ingest_document("Yew survey.md", "# Yew survey\n\nThe yew hedge along the lane is 80 metres long.\n",
                      source="Yew survey.md")
    S.ingest_document("Yew order.md", "# Yew order\n\nPlants were ordered for 80 metres of yew hedge.\n",
                      source="Yew order.md")
    AT.update({"Yew survey.md": 1.0, "Yew order.md": 2.0})


def _yew_reply(deduced_first):
    def reply(pr):
        a = _stated(pr, "The yew hedge along the lane is 80 metres long.", "along the lane",
                    "The yew hedge along the lane is 80 metres long")
        b = _stated(pr, "Plants were ordered for 80 metres of yew hedge.", "were ordered",
                    "Plants were ordered for 80 metres of yew hedge")
        d = {"id": None, "mark": "deduced", "text": "The yew order covers the whole hedge.",
             "why": "The order is for the length the survey measured."}
        if deduced_first:
            return {"statements": [dict(d, **{"from": ["n2", "n3"]}), a, b]}
        return {"statements": [a, b, dict(d, **{"from": ["n1", "n2"]})]}
    return reply


@pytest.mark.parametrize("deduced_first", [False, True])
def test_a_deduction_may_rest_on_statements_of_the_same_reply_in_any_order(S, fake, deduced_first):
    """The first pass over two sources the model did not link: before, both statements fell to the one-source rule
    and the deduction had nothing to rest on, so a first pass kept nothing."""
    _yew(S)
    _setup(S)
    fake.reply = _yew_reply(deduced_first)
    out = run(S)
    u = RR.load(S)
    act = {s["text"]: s for s in u["stmts"].values() if s["active"]}
    assert sorted(act) == ["Plants were ordered for 80 metres of yew hedge.", "The yew hedge along the lane is 80 metres long.",
                           "The yew order covers the whole hedge."]
    ded = act["The yew order covers the whole hedge."]
    assert ded["mark"] == "deduced" and {u["stmts"][x]["doc"] for x in ded["from"]} == {"Yew survey.md", "Yew order.md"}
    assert out["dropped"] == 0


def test_a_one_source_statement_a_deduction_does_not_tie_to_another_source_is_still_not_kept(S, fake):
    _yew(S)
    _setup(S)
    fake.reply = lambda pr: {"statements": [
        _stated(pr, "The yew hedge along the lane is 80 metres long.", "along the lane",
                "The yew hedge along the lane is 80 metres long"),
        _stated(pr, "Plants were ordered for 80 metres of yew hedge.", "were ordered",
                "Plants were ordered for 80 metres of yew hedge"),
        {"id": None, "mark": "deduced", "text": "The yew hedge is long.", "why": "w", "from": ["n1", "n1"]}]}
    out = run(S)
    assert _active(S) == [] and out["dropped"] == 3


def test_the_first_batch_of_a_run_is_not_withdrawn_by_the_cap_for_its_later_batches(S, fake, monkeypatch):
    monkeypatch.setattr(RR, "BATCH_CHARS", 10)                  # each source its own call
    for n in ("a", "b"):
        S.ingest_document(f"Elm {n}.md", f"# Elm {n}\n\nThe elm row {n} was planted.\n", source=f"Elm {n}.md")
    _setup(S)
    seen = []

    def reply(pr):
        seen.append(1)
        k = len(seen)
        return {"statements": [{"id": None, "text": f"Elm row batch {k} item {i} may need staking.", "mark": "assumed",
                                "why": "w", "confirm": "c"} for i in range(8)]}
    fake.reply = reply
    out = run(S)
    assert out["calls"] == 2
    act = _active(S)
    assert len(act) == 12
    assert sum(1 for t in act if "batch 1 " in t) == 8         # before: 4 of the first batch withdrawn by the cap


# -- 3: undo of a run brings back exactly what was there -------------------------------------------------------------

def _snap(S):
    u = RR.load(S)
    return ({k: (s["active"], s["text"], s["mark"]) for k, s in u["stmts"].items()},
            {k: q["open"] for k, q in u["questions"].items()}, sorted(u["links"]), u["meta"])


def test_undo_of_a_run_restores_code_made_statements_cap_and_superseded_withdrawals_and_closed_questions(S, fake):
    _pair(S, "DRAFT. The rowan budget is 12000 for the year.", "FINAL. The rowan budget is 15000 for the year.")
    _setup(S)
    fake.reply = {}
    run(S)
    u = RR.load(S)
    for i in range(11):
        u["stmts"][f"ta{i:02d}"] = {"id": f"ta{i:02d}", "text": f"Rowan row {i} may need staking.", "mark": "assumed",
                                    "active": True, "notright": False, "why": "w", "confirm": "c", "sig": f"s{i}",
                                    "history": [], "order": i + 1}
    u["stmts"]["told1"] = {"id": "told1", "text": "The rowan budget is 12000 for the year.", "mark": "stated",
                           "active": True, "notright": False, "doc": "Rowan budget draft.md", "name": "Rowan budget draft.md",
                           "quote": "The rowan budget is 12000 for the year", "sig": "s", "history": [], "order": 20}
    u["questions"]["qbud"] = {"id": "qbud", "text": "What is the rowan budget for the year?", "open": True, "run": "r0",
                              "at": 1.0}
    u["order"] = 20
    RR._save(S, u)
    before = _snap(S)
    _tick(S)

    def reply(pr):
        out = _updates("FINAL. The rowan budget is 15000 for the year.", "DRAFT. The rowan budget is 12000 for the year.")(pr)
        out["statements"] = [{"id": None, "text": "Rowan row 99 may need netting.", "mark": "assumed", "why": "w",
                              "confirm": "c"}]
        return out
    fake.reply = reply
    out = run(S)
    u = RR.load(S)
    kinds = sorted(c["kind"] for c in RR.runs(S)[0]["changes"])
    assert "The rowan budget is 15000 for the year." in _active(S)                      # code-made
    assert not u["stmts"]["told1"]["active"] and not u["stmts"]["ta00"]["active"]      # superseded, and the cap
    assert not u["questions"]["qbud"]["open"]                                           # closed by the pass
    assert kinds.count("statement_withdrawn") == 2 and "question_closed" in kinds
    assert RR.undo_run(S, out["run"]) >= 6
    assert _snap(S) == before


def test_two_people_doing_the_same_thing_are_not_one_statement(S, fake):
    S.ingest_document("Fir rota.md", "# Fir rota\n\nAda waters the fir plot. Tom waters the fir plot.\n", source="Fir rota.md")
    S.ingest_document("Fir notes.md", "# Fir notes\n\nThe fir rota was agreed at the meeting.\n", source="Fir notes.md")
    AT.update({"Fir rota.md": 1.0, "Fir notes.md": 2.0})
    _setup(S)
    fake.reply = lambda pr: {"links": [{"op": "add", "type": "discusses", "a": find(pr, "was agreed", "d"),
                                        "b": find(pr, "Ada waters", "d"), "why": "The notes are about the rota.",
                                        "quote_a": "The fir rota was agreed at the meeting",
                                        "quote_b": "Ada waters the fir plot. Tom waters the fir plot"}],
                             "statements": [_stated(pr, "Ada waters the fir plot.", "Ada waters", "Ada waters the fir plot"),
                                            _stated(pr, "Tom waters the fir plot.", "Ada waters", "Tom waters the fir plot")]}
    run(S)
    assert _active(S) == ["Ada waters the fir plot.", "Tom waters the fir plot."]


def test_the_prompt_says_the_added_date_is_not_a_date_of_the_source():
    t = RR.RULES
    assert "not by when it was added here" in t and "otherwise ask which is current" in t
