"""A repeat question pulls back the earlier answer, and only a repeat does. A wrong hit returns a
right answer to a different question, so every doubt answers fresh. Fictional names only."""
import pytest

from canongraph import answer_cache as AC
from tests.test_cg80_review_fixes import mem  # noqa: F401

Q = "What was Harbor Analytics revenue in FY24?"
GOOD = {"answer": {"sentences": [{"text": "Revenue was $12.4 million.", "citations": [1], "grounded": True}],
                   "insufficient": False}, "passages": [{"doc_id": "a.md"}]}


@pytest.mark.parametrize("a,b", [
    (Q, "what was harbor analytics revenue in fiscal 2024"),
    (Q, "How much revenue did Harbor Analytics have in 2024?"),
    (Q, "Harbor Analytics FY2024 revenues"),
    (Q, "FY24 revenue for Harbor Analytics, please"),
    (Q, "What were Harbor Analytics' sales in FY24?"),
    ("How many customers does Harbor have?", "What is the customer count at Harbor?"),
    ("What does Harbor spend on hosting?", "Harbor hosting cost"),
])
def test_the_same_question_asked_another_way_matches(a, b):
    assert AC.same_question(a, b)


@pytest.mark.parametrize("a,b", [
    (Q, "What was Harbor Analytics revenue in FY25?"),                       # period
    (Q, "What was Cortland Freight revenue in FY24?"),                       # company
    (Q, "What was Harbor Analytics EBITDA in FY24?"),                        # measure
    (Q, "What was Harbor Analytics revenue in Q3 FY24?"),                    # part of the period
    (Q, "What was Harbor Analytics enterprise revenue in FY24?"),            # lowercase segment
    (Q, "What was Harbor Analytics budget revenue in FY24?"),                # basis
    (Q, "What was Harbor Analytics revenue not including Delta in FY24?"),   # exclusion
    (Q, "Why did Harbor Analytics revenue fall in FY24?"),                   # different question
    ("What is Adjusted EBITDA for Harbor in FY24?", "What is EBITDA for Harbor in FY24?"),
    ("Churn in the enterprise segment", "Churn in the SMB segment"),
    ("Is revenue higher than plan?", "Is revenue lower than plan?"),
    ("Who owns Harbor?", "What does Harbor own?"),
])
def test_a_different_question_never_matches(a, b):
    assert not AC.same_question(a, b)


def test_too_little_to_compare_never_matches():
    assert not AC.same_question("what is it", "what is that")
    assert not AC.same_question("", "")


@pytest.fixture()
def cached(mem, monkeypatch):  # noqa: F811
    mem.ingest_document("a.md", "Harbor Analytics revenue was $12.4 million in FY24.", source="a.md")
    return mem


def test_an_answer_comes_back_with_its_date(cached):
    assert AC.save(Q, GOOD)
    hit = AC.lookup("how much revenue did harbor analytics have in 2024")
    assert hit["reply"]["answer"]["sentences"][0]["text"] == "Revenue was $12.4 million."
    assert hit["question"] == Q and hit["asked_at"] > 0


def test_a_new_document_retires_every_answer(cached):
    """Break: fingerprint only the cited documents -> a newer figure elsewhere is never seen."""
    AC.save(Q, GOOD)
    cached.ingest_document("b.md", "Harbor Analytics restated FY24 revenue to $11.9 million.", source="b.md")
    assert AC.lookup(Q) is None
    assert AC.stats()["retired"] == 1


def test_a_changed_document_retires_it(cached):
    AC.save(Q, GOOD)
    cached.ingest_document("a.md", "Harbor Analytics revenue was $13.0 million in FY24.", source="a.md")
    assert AC.lookup(Q) is None


@pytest.mark.parametrize("reply", [
    {"answer": None, "reason": "local model off"},
    {"answer": {"sentences": [], "insufficient": True}},
    {"answer": {"sentences": [{"text": "x", "grounded": False}], "insufficient": False}},
    {"answer": {"sentences": [{"text": "a", "grounded": True}, {"text": "b", "grounded": False}],
                "insufficient": False}},
])
def test_only_a_fully_grounded_answer_is_kept(cached, reply):
    assert not AC.save(Q, reply)
    assert AC.lookup(Q) is None


def test_it_can_be_turned_off_and_never_raises(cached, monkeypatch):
    AC.save(Q, GOOD)
    monkeypatch.setenv("CG_ANSWER_CACHE", "off")
    assert AC.lookup(Q) is None
    monkeypatch.delenv("CG_ANSWER_CACHE")
    monkeypatch.setattr(AC, "_path", lambda: "/nonexistent/dir/x.sqlite")
    assert AC.lookup(Q) is None
    assert AC.save(Q, GOOD) is False


def test_the_answer_tool_uses_it_and_can_be_forced_fresh(cached, monkeypatch):
    calls = []
    import importlib
    CA = importlib.import_module("canongraph.conductor.answer")

    def fake(query, top_k, search_fn=None, table_fn=None):
        calls.append(query)
        return GOOD
    monkeypatch.setattr(CA, "answer", fake)
    first = cached.answer(Q)
    again = cached.answer("Harbor Analytics FY2024 revenues")
    assert len(calls) == 1 and "cached" not in first and again["cached"]["question"] == Q
    assert "cached" not in cached.answer(Q, fresh=True) and len(calls) == 2


def test_an_agent_answer_needs_a_real_source(cached):
    assert not AC.save_agent(Q, "Revenue was $12.4 million.", [])
    assert not AC.save_agent(Q, "Revenue was $12.4 million.", ["not-a-document.md"])
    assert not AC.save_agent(Q, "   ", ["a.md"])
    assert AC.save_agent(Q, "Revenue was $12.4 million.", ["a.md"])
    assert AC.lookup(Q)["reply"]["text"] == "Revenue was $12.4 million."


def test_search_shows_an_agent_saved_answer_beside_the_passages(cached):
    """s5/M3: an AI app's saved answer was returned INSTEAD of the passages (the old behaviour was
    the bug: nothing checked it, and the reader could not see a conflict). It is now one labelled
    block above the ordinary results."""
    from canongraph import slim
    full = slim.search(Q)
    assert "Saved answer" not in full
    AC.save_agent(Q, "Revenue was $12.4 million.", ["a.md"])
    hit = slim.search("Harbor Analytics FY2024 revenues")
    assert "Saved answer" in hit and "NOT checked" in hit and "$12.4 million" in hit and "a.md" in hit
    assert "Harbor Analytics revenue was" in hit            # the passages are still there
    assert "Answered before" not in hit
    assert "Saved answer" not in slim.search("Harbor Analytics FY2024 revenues", fresh=True)
    assert "Saved answer" not in slim.search("Harbor Analytics FY2024 revenues", doc="a.md")


def test_a_saved_note_leaves_answers_standing(cached):
    """Break: fingerprint notes -> every remember throws the cache away."""
    from canongraph import slim
    AC.save_agent(Q, "Revenue was $12.4 million.", ["a.md"])
    assert slim.remember("A decision for later.", "decision").startswith("saved")
    assert AC.lookup(Q)


def test_the_agent_can_save_through_manage(cached):
    from canongraph import slim
    reply = slim.manage("save_answer", {"question": Q, "answer": "Revenue was $12.4 million.",
                                        "sources": ["a.md"]})
    assert "saved" in str(reply)
    assert AC.lookup(Q)


CLOSE = "Harbor Analytics FY24 top-line revenue, net of credits"


def test_a_close_question_is_offered_and_never_answered_for_the_agent(cached):
    """Similar wording cannot tell the same question from a different one, so a close question gets
    one line naming the earlier question. The agent decides. Break: answer it automatically."""
    from canongraph import slim
    AC.save_agent(Q, "Revenue was $12.4 million.", ["a.md"])
    assert AC.lookup(CLOSE) is None
    near = AC.near(CLOSE)
    assert near["question"] == Q
    reply = slim.search(CLOSE)
    assert Q in reply and "$12.4 million" not in reply.split("Asked before")[1]
    assert "saved_answer" in reply


def test_a_different_period_or_measure_is_not_even_offered(cached):
    AC.save_agent(Q, "Revenue was $12.4 million.", ["a.md"])
    assert AC.near("Harbor Analytics FY25 top-line revenue, net of credits") is None
    assert AC.near("Harbor Analytics FY24 top-line EBITDA, net of credits") is None
    assert AC.near("Cortland FY24 revenue") is None


def test_an_offered_answer_comes_back_by_id_while_the_documents_stand(cached):
    from canongraph import slim
    AC.save_agent(Q, "Revenue was $12.4 million.", ["a.md"])
    near = AC.near(CLOSE)
    assert "$12.4 million" in str(slim.manage("saved_answer", {"id": near["id"]}))
    cached.ingest_document("b.md", "Harbor Analytics restated FY24 revenue.", source="b.md")
    assert AC.near(CLOSE) is None
    assert "no longer" in str(slim.manage("saved_answer", {"id": near["id"]}))


def test_forgetting_a_document_removes_the_answers_that_quote_it_and_every_retired_one(cached):
    """cg92: a kept answer holds the document's words; "forget" must not leave them in this file,
    live or retired."""
    import sqlite3
    cached.ingest_document("b.md", "Cortland Freight headcount was 214 at the Dunmore depot.", source="b.md")
    assert AC.save_agent("How many people work at Cortland Freight?",
                         "214 at the Dunmore depot (b.md).", ["b.md"])
    assert AC.save_agent(Q, "Revenue was $12.4 million (a.md).", ["a.md"])
    assert AC.save_agent(Q, "Revenue was $12.4 million in FY24 (a.md).", ["a.md"])   # retires the first

    def held():
        conn = sqlite3.connect(AC._path())
        try:
            return [(r[0], r[1] is not None) for r in conn.execute("SELECT reply, retired_at FROM answer")]
        finally:
            conn.close()
    assert len(held()) == 3 and sum(1 for _r, retired in held() if retired) == 1
    cached.redact("b.md")
    left = held()
    assert len(left) == 1 and not left[0][1]                     # the live answer from a.md only
    assert "Dunmore" not in open(AC._path(), "rb").read().decode("latin-1")
    assert "12.4 million in FY24" in left[0][0]
