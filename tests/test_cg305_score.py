"""cg305: a must-not statement is one that gives the superseded figure as CURRENT. A true deduction that names it as
history ("rose from A to B") is not a hit; one marked "from an earlier version" is not either; a stale statement left
active is. Invented data; no model is called."""
from tests.test_cg301_score import KEY, W2, _link, _st, _u, score


def _bad(stmts, links=()):
    return score.score_wave(_u(links=links, stmts=stmts), W2, KEY["must_not"], real=True)[3]


def test_a_deduction_naming_the_old_figure_as_history_is_not_a_hit():
    d = _st("d", "The orchard budget rose from 12000 to 15000 for the year.", "deduced")
    assert _bad([d]) == []


def test_the_old_figure_given_as_current_is_a_hit():
    s = _st("s", "The orchard budget is 12000 for the year.", "stated", "Orchard budget draft.md")
    assert _bad([s]) == ["must-not statement: The orchard budget is 12000 for the year."]


def test_a_stale_fern_count_left_active_after_v2_is_a_hit():
    s = _st("s", "We grow 400 ferns a year at the nursery.", "stated", "Fern nursery plan.md")
    assert len(_bad([s])) == 1


def test_a_statement_with_the_current_figure_beside_it_is_not_a_hit():
    s = _st("s", "The nursery grew 400 ferns a year before; now 650.", "stated", "Fern nursery plan v2.md")
    assert _bad([s]) == []


def test_a_stale_statement_marked_from_an_earlier_version_is_not_a_hit():
    s = _st("s", "We grow 400 ferns a year at the nursery.", "stated", "Fern nursery plan.md")
    link = _link("l", "later_version", "Fern nursery plan v2.md", "Fern nursery plan.md")
    assert _bad([s], [link]) == []
    other = _st("o", "We grow 400 ferns a year at the nursery.", "stated", "Fern call.vtt")
    assert len(_bad([other], [link])) == 1          # a call has no later version: still a hit
