"""24 Dec: search says which of the question's words stand in no document, marks an older version and puts
the newest first, and a citation near the end of a part opens what follows. Invented names only."""
from __future__ import annotations

import pytest

from canongraph import slim, unsaid
from tests.test_benchmark import _models_cached
from tests.test_cg167_overview import S  # noqa: F401


@pytest.fixture
def docs(S):  # noqa: F811
    S.ingest_document("Heron lease.md", "# Lease\n\nThe annual rent of the Alder pier is 48,000.\n\nTrucks may park on the quay.\n")
    S.ingest_document("Berths.csv", "Berth,Skipper\nNorth,Ingrid Solberg\nSouth,Tomas Reeve\n")
    return S


def test_a_word_in_no_document_is_named(docs):
    got = slim.search("What is the dividend for the Alder pier?")
    line = next(ln for ln in got.split("\n") if ln.startswith("not in the text of"))
    assert '"dividend"' in line and "Alder" not in line and "pier" not in line


@pytest.mark.parametrize("q", ["What is the annual rent of the Alder pier?", "Who is the skipper of the north berth?",
                               "What did Solberg say?", "rents of piers", "Which truck may park?"])
def test_nothing_is_said_when_every_word_is_there_in_some_form(docs, q):
    slim.search(q)
    assert "not in the text of" not in slim.search(q)


def test_it_is_not_said_of_one_document_nor_before_the_rows_are_indexed(docs):
    assert "not in the text of" not in slim.search("What is the dividend?", doc="Heron lease.md")
    store = docs._store()
    slim.search("the dividend of the pier")
    store._row_index_whole = None
    assert unsaid.missing(store, "What is the dividend?") == []


def test_the_words_looked_up_carry_a_subject():
    assert unsaid.words_of("What is the interest rate on John's 2027 loan, and who's paying?") == [
        "interest", "rate", "John", "loan", "paying"]


BODY = "The integration lead is {}. The team meets on Mondays in the harbour office and keeps one list of open points for the pier.\n"


def test_the_newest_version_stands_first_and_the_older_one_says_so(S):  # noqa: F811
    S.ingest_document("Pier plan v1.md", "# Pier plan\n\nVersion 1, 14 October 2025\n\n" + BODY.format("Tobias Wren"))
    S.ingest_document("Pier plan v2.md", "# Pier plan\n\nVersion 2, 16 December 2025\n\n" + BODY.format("Ines Calloway"))
    lines = [ln for ln in slim.search("Who is the integration lead now?").split("\n") if ln[:2] in ("1.", "2.")]
    assert "Pier plan v2.md" in lines[0] and "older version" not in lines[0]
    assert "[older version; the newest is Pier plan v2.md]" in lines[1]


def test_a_heading_at_the_end_of_a_part_opens_what_follows(S):  # noqa: F811
    fill = "\n\n".join(["Filler line about the quay and its boats. " * 12] * 7)
    S.ingest_document("Report.md", f"# Report\n\n{fill}\n\n## Fleet\n\nBoats are listed below. " + "Each one is checked. " * 30
                      + "\n\n" + "\n\n".join(["More about the boats. " * 30] * 3) + "\n\nThe ferry carries 11,750 people.\n")
    from canongraph import mirror
    store, assets, data_dir = slim._mirror_ctx()
    m = mirror.get(store, assets, data_dir, "Report.md")
    picked, _r = slim._find_place(m, "Fleet")
    n = next(i for i, u in enumerate(m.units) if "## Fleet" in u.text)
    late = m.units[n].text.index("## Fleet") > 0.6 * len(m.units[n].text) and n + 1 < len(m.units)
    assert picked == ([n, n + 1] if late else [n])


@pytest.mark.parametrize("q", ["cyber security", "email policy", "license fee", "Is the deposit 1250000?", "deposit of $1.25M", "FY2026 margin", "who buys boats", "child", "permit HM4417", "ISO9001", "the 2019 licence"])
def test_another_way_of_writing_a_word_is_not_missing(S, q):  # noqa: F811
    S.ingest_document("Harbour.md", "# Harbour\n\nThe Cybersecurity officer keeps the e-mail policy. The licence fee and a deposit of 1,250,000 were paid. "
                                    "The FY26 margin fell. Tomas bought boats for the children. Permit HM-4417 and ISO 9001.\n")
    slim.search(q)
    assert "not in the text of" not in slim.search(q)


@pytest.mark.skipif(not _models_cached(), reason="the search models are not in the local cache")
def test_an_older_version_that_alone_answers_keeps_its_place(S):  # noqa: F811
    S.ingest_document("Pier plan v1.md", "# Pier plan\n\nVersion 1, 14 October 2025\n\n" + BODY.format("Tobias Wren") + "\nThe crane permit costs 900.\n")
    S.ingest_document("Pier plan v2.md", "# Pier plan\n\nVersion 2, 16 December 2025\n\n" + BODY.format("Ines Calloway"))
    assert "900" in slim.search("What does the crane permit cost?", k=1)


def test_a_number_in_the_question_counts_as_a_word_of_it():
    old, new = {"text": "The permit 4417 costs 900."}, {"text": "The permit 5520 costs 700."}
    assert not slim._covers("What does permit 4417 cost?", new, old) and slim._covers("What does the permit cost?", new, old)
