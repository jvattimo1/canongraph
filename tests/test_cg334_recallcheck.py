"""cg334: the search self-check still finds what it found when every document is an earned template (the factor
reorders, it never drops). Uses the self-check's own fixture (invented plants and trees)."""
from canongraph import recallcheck as RC, rereading_trust as RT
from tests.test_recallcheck import S  # noqa: F401


def test_the_search_check_holds_with_every_document_an_earned_template(S, monkeypatch):
    base = RC.check(S)
    assert base["probes"]
    monkeypatch.setattr(RT, "search_weights", lambda S_, docs: {d: RT.SEARCH_FACTOR for d in docs})
    with_labels = RC.check(S)
    assert with_labels["probes"] == base["probes"] and with_labels["found"] >= base["found"]
    assert with_labels["missed"] == base["missed"] if "missed" in base else True
