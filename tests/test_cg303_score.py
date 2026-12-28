"""cg303: the scorer's --real matching by tokens cannot count a wrong statement as right: a figure is matched as a
whole number (14000 does not carry 400), a negated statement is wrong, and a statement from the wrong source is
wrong, not just missed. Invented data; no model is called."""
from tests.test_cg301_score import KEY, W2, _st, _u, score

W1 = KEY["waves"][0]


def _one(u, wk):
    return score.score_wave(u, wk, KEY["must_not"], real=True)


def test_a_figure_is_matched_whole_not_inside_another_number():
    right, wrong, missed, bad, extra = _one(_u(stmts=[_st("a", "The nursery grows 1400 ferns a year.", "stated",
                                                          "Fern nursery plan.md")]), W1)
    assert any(m.startswith("statement stated: The nursery grows 400") for m in missed)
    assert extra == ["extra statement (stated): The nursery grows 1400 ferns a year."]


def test_a_figure_written_with_a_thousands_comma_still_matches():
    u = _u(stmts=[_st("a", "The orchard budget for the year is 15,000.", "stated", "Orchard budget final.md")])
    _r, _w, missed, _b, _e = _one(u, W2)
    assert not any("15000" in m for m in missed if m.startswith("statement"))


def test_a_negated_statement_carrying_the_keys_words_is_wrong():
    u = _u(stmts=[_st("a", "The nursery does not grow 650 ferns a year.", "stated", "Fern nursery plan v2.md")])
    right, wrong, missed, bad, extra = _one(u, W2)
    assert wrong >= 1 and any(m.startswith("NEGATED") for m in missed)


def test_a_stated_statement_from_the_wrong_source_is_wrong():
    u = _u(stmts=[_st("a", "The orchard budget is 15000 for the year.", "stated", "Orchard report template.md")])
    right, wrong, missed, bad, extra = _one(u, W2)
    assert wrong == 1 and any("not from Orchard budget final.md" in m for m in missed)
