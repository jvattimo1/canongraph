"""Search's figure line: how the figures in the shown passages compare across documents, from the
pairs the conflicts index already classified (fictional fixtures)."""
from canongraph.conflicts import service as C


def _side(value, doc, date, chunk):
    return {"value": value, "document": doc, "doc_id": doc, "document_date_display": date,
            "chunk_id": chunk}


def _idx(*items):
    return {"conflicts": list(items)}


VIEW = {"id": "v1", "klass": "different_view", "aspect": "it_run_rate_cost", "status": "auto",
        "klass_reason": "orchard-analysis.docx is an independent analysis; it-costs.pdf is "
                        "management's — two views kept side by side",
        "sides": [_side("$8.7M", "it-costs.pdf", "13 Aug 2026", "c1"),
                  _side("$9.10 million", "orchard-analysis.docx", "21 Oct 2026", "c2")]}
VIEW2 = {**VIEW, "id": "v2", "sides": [_side("$8.8M", "it-costs.pdf", "13 Aug 2026", "c3"),
                                         VIEW["sides"][1]]}
NEWER = {"id": "n1", "klass": "superseded", "basis": "newer_source", "current": 1,
         "aspect": "revenue", "status": "open",
         "sides": [_side("$40M", "plan-v1.pdf", "Mar 2026", "c4"),
                   _side("$42M", "plan-v2.pdf", "Jun 2026", "c5")]}
JUNK = {"id": "j1", "klass": "superseded", "basis": "newer_source", "current": 1,
        "aspect": "headcount", "status": "open",
        "sides": [_side("4", "dd.pdf", "Jun 2026", "c6"), _side("1", "deck.pdf", "Jul 2026", "c7")]}
OPEN = {"id": "g1", "klass": "genuine", "verdict": "conflict", "aspect": "ebitda", "status": "open",
        "sides": [_side("$5.0M", "a.pdf", "May 2026", "c8"), _side("$6.1M", "b.pdf", "May 2026", "c9")]}
BASIS = {"id": "b1", "klass": "different_basis", "aspect": "revenue", "status": "auto",
         "sides": [_side("$1M", "a.pdf", None, "c1"), _side("$2M", "b.pdf", None, "c2")]}


def test_two_views_name_both_documents_and_which_is_the_independent_analysis():
    out = C.figure_lines(None, ["c1"], idx=_idx(VIEW))
    assert len(out) == 1
    ln = out[0]
    assert "IT run rate cost" in ln and "$8.7M" in ln and "$9.10 million" in ln
    assert "it-costs.pdf (13 Aug 2026)" in ln and "orchard-analysis.docx (21 Oct 2026" in ln
    assert "independent analysis" in ln
    assert "our" not in ln.lower().split()


def test_one_line_per_measure_and_the_shown_passage_wins():
    out = C.figure_lines(None, ["c3", "c1"], idx=_idx(VIEW, VIEW2))
    assert len(out) == 1 and "$8.8M" in out[0]


def test_a_newer_document_reads_as_a_change_and_an_open_one_as_a_disagreement():
    out = C.figure_lines(None, ["c4", "c8"], idx=_idx(NEWER, OPEN))
    assert any("$40M" in x and "later" in x and "$42M" in x for x in out)
    assert any("$5.0M" in x and "$6.1M" in x and "disagree" in x for x in out)


def test_bare_counts_and_different_bases_stay_out():
    assert C.figure_lines(None, ["c6", "c1"], idx=_idx(JUNK, BASIS)) == []


def test_nothing_shown_nothing_said():
    assert C.figure_lines(None, ["zz"], idx=_idx(VIEW, NEWER)) == []
