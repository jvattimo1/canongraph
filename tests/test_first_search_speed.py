"""The first search of a session builds whole-project state in memory. These tests hold the amount
of WORK down (counted, not timed): a large project repeats each name many times."""
from canongraph import namebook as NB


def _row(gid, surface, doc, rule="seen", status=NB.SAME, eid=None):
    return (NB.exact_key(surface), gid, surface, rule, doc, "p.1", eid, status)


def test_the_name_book_reads_each_written_name_once_however_often_it_is_used(monkeypatch):
    names = ["Larch Holdings Ltd", "Larch-Holdings Ltd", "Fern Ledger"]
    rows = [_row("g1" if "Larch" in n else "g2", n, f"d{i}") for i in range(200) for n in names]
    calls = []
    real = NB.node
    monkeypatch.setattr(NB, "node", lambda s: calls.append(s) or real(s))
    b = NB.Book(rows)
    assert len(calls) <= 6 * len(names), len(calls)
    assert len(b.rows) == 600 and len(b) == 2


def test_the_name_book_still_answers_the_same_from_repeated_rows():
    rows = [
        _row("g1", "Larch Holdings", "d1"), _row("g1", "Larch Holdings", "d2"),
        _row("g1", "LARCH HOLDINGS", "d3", rule="case_space"),
        _row("g1", "Lho", "d4", rule="defined"), _row("g1", "Lho", "d5", rule="defined"),
        _row("g2", "Fern Led", "d1"), _row("g3", "Fern LED", "d1"),
        _row("g2", "Fern Led Ltd", "d1", rule="legal_form", status=NB.CANDIDATE),
        _row("g3", "Lho", "d6"),                       # one form in two groups: the first keeps the node
    ]
    b = NB.Book(rows)
    assert b.group_of("larch holdings") == "g1"
    assert b.group_of("larch-holdings") == "g1"         # a hyphen read as a space
    assert b.group_of("Fern Led") == "g2" and b.group_of("Fern LED") == "g3"
    assert b.group_of("fern led") is None               # two groups: ambiguous
    assert b.group_of("Lho") == "g1"
    assert b.forms("g1") == ["LARCH HOLDINGS", "Larch Holdings", "Lho"]
    assert b.defined_in == {"Lho": {"d4", "d5"}}
    assert "Fern Led Ltd" in b.held and b.group_of("Fern Led Ltd") is None
    assert len(b.candidates("g2")) == 1
