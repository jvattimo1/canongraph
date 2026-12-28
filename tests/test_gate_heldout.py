"""The held-out replay's scoring (scripts/gate/heldout.py): pure functions, fictional documents."""
from scripts.gate import heldout as h


def _p(source, text):
    return {"source": source, "text": text}


def test_a_passage_from_the_gold_file_holding_the_quote_is_found():
    passages = [_p("Board Minutes - Q2 2026.md", "The board met."),
                _p("/rooms/harbor/Harbor Analytics - Management Overview.PDF",
                   "Revenue grew to\n$42.1m in FY25, up 12%.")]
    s = h.score_question([{"file": "Harbor Analytics - Management Overview.pdf", "quote": "Revenue grew to $42.1m in FY25"}], passages)
    assert s == {"document": 2, "passage": 2}


def test_the_right_file_without_the_quote_is_a_document_hit_only():
    passages = [_p("Harbor Analytics - Management Overview.pdf", "Headcount was 214 at year end.")]
    s = h.score_question([{"file": "Harbor Analytics - Management Overview.pdf", "quote": "Revenue grew to $42.1m in FY25"}], passages)
    assert s == {"document": 1, "passage": None}


def test_the_quote_in_another_file_does_not_count():
    passages = [_p("Leadership Update - July 2026.md", "Revenue grew to $42.1m in FY25")]
    s = h.score_question([{"file": "Harbor Analytics - Management Overview.pdf", "quote": "Revenue grew to $42.1m in FY25"}], passages)
    assert s == {"document": None, "passage": None}


def test_a_quote_broken_differently_by_the_two_readers_still_matches_on_its_words():
    text = "Meridian Freight renewed its master services agreement for a further three years in March"
    quote = "Meridian Freight renewed the master services agreement for a further three years"
    assert h.holds_quote(text, quote)
    assert not h.holds_quote("Meridian Freight is a customer", quote)
    assert not h.holds_quote(text, "for five years"), "a short quote must match exactly as written"
    assert h.holds_quote(text, "three years in")


def test_a_question_across_two_documents_needs_both():
    passages = [_p("Tech DD - Platform Findings.md", "The platform runs on a single region."),
                _p("Board Minutes - Q2 2026.md", "The board approved a second region.")]
    two = [{"file": "Tech DD - Platform Findings.md", "quote": "runs on a single region"},
           {"file": "Board Minutes - Q2 2026.md", "quote": "approved a second region"}]
    assert h.score_question(two, passages) == {"document": 2, "passage": 2}
    assert h.score_question(two, passages[:1]) == {"document": None, "passage": None}


def test_a_question_with_no_source_is_not_a_retrieval_question():
    assert h.score_question([], [_p("a.md", "x")]) is None
    rows = [{"id": "H1", "type": "fact", "score": {"document": 1, "passage": 1}},
            {"id": "H2", "type": "fact", "score": {"document": 4, "passage": None}},
            {"id": "H3", "type": "absent", "score": None}]
    assert h.rates(rows) == {"n": 2, "document@8": 1.0, "passage@8": 0.5, "passage@3": 0.5}
    assert h.rates([]) == {"n": 0}


def test_no_sealed_set_is_a_loud_skip_not_a_pass(tmp_path):
    from scripts.gate.common import Checks
    checks = Checks()
    args = h._parser().parse_args(["--dir", str(tmp_path / "nothing-here")])
    h.heldout(checks, args)
    assert [c["status"] for c in checks.items] == ["skip"] and "NOT RUN" in checks.items[0]["detail"]


def test_a_quote_the_memory_never_read_is_told_apart_from_one_search_missed():
    chunks = [_p("Customer Revenue - FY2026.csv", "A9: Meridian Freight | B9: 1,204,000"),
              _p("Board Minutes - Q2 2026.md", "The board approved a second region.")]
    assert h.in_index([{"file": "Customer Revenue - FY2026.csv", "quote": "Meridian Freight | 1,204,000"}], chunks)
    assert not h.in_index([{"file": "Customer Revenue - FY2026.csv", "quote": "Northwind 880,500"}], chunks)
    assert not h.in_index([{"file": "Customer Revenue - FY2026.csv", "quote": "1,204,000"},
                           {"file": "Board Minutes - Q2 2026.md", "quote": "approved a third region"}], chunks)
    rows = [{"id": "H1", "type": "fact", "score": {"document": 1, "passage": 1, "indexed": True}},
            {"id": "H2", "type": "fact", "score": {"document": 4, "passage": None, "indexed": False}}]
    assert h.rates(rows)["in the index"] == 0.5


def test_the_answer_is_in_the_first_reply_when_every_quote_can_be_read_there():
    reply = ("[a1b2c3d4] Customer Revenue - FY2026.csv · Revenue!A9:C9 — top customers\n"
             "  row: A9: Meridian Freight | B9: 1,204,000 | C9: renewed\n"
             "[e5f6a7b8] Board Minutes - Q2 2026.md · p.2 — The board approved a second region for the platform.")
    assert h.in_reply([{"file": "Customer Revenue - FY2026.csv", "quote": "1,204,000"}], reply)
    assert h.in_reply([{"file": "x", "quote": "1,204,000"}, {"file": "y", "quote": "approved a second region"}], reply)
    assert not h.in_reply([{"file": "x", "quote": "1,204,000"}, {"file": "y", "quote": "approved a third region"}], reply)
    assert not h.in_reply([], reply)
    rows = [{"id": "H1", "type": "fact", "score": {"document": 1, "passage": 1, "reply": True, "reply_tokens": 400}},
            {"id": "H2", "type": "fact", "score": {"document": 4, "passage": None, "reply": False, "reply_tokens": 600}}]
    r = h.rates(rows)
    assert r["first reply"] == 0.5 and r["reply tokens"] == 500


def test_a_figure_matches_as_the_reader_shows_it_and_only_as_a_whole_number():
    line = "row: A9: Meridian Freight | B9: 57.13% | C9: $110.68 | D9: 13,065.23 | E9: 2012"
    for raw in ("0.5713", "110.676", "13065.227", "57.13%", "2012"):
        assert h.holds_quote(line, raw), raw
    assert not h.holds_quote(line, "12"), "the digits inside 2012 are not the figure 12"
    assert not h.holds_quote(line, "0.5731")
    assert not h.holds_quote(line, "110.9")
    # words and a figure: both must be there
    assert h.holds_quote("Revenue grew to $42.1m in FY25, up 12%", "Revenue grew 12%")
    assert not h.holds_quote("Revenue grew to $42.1m in FY25, up 12%", "Revenue grew 14%")
    assert not h.holds_quote("Meridian Freight renewed the master services agreement for three years",
                             "Meridian Freight renewed the master services agreement for 5 years")
