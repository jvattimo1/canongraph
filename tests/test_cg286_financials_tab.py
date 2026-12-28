"""cg286 item 1 (engine part) - the Financials tab exists to say why it is empty. Invented data only."""
from canongraph.overview import page as PG

SEC = {"tiles": [], "key_documents": [], "key_dates": [], "financials": None, "key_measures": None, "technology": [],
       "locations": [], "customers": [], "products": [], "people": [], "headcount": [], "vendors": []}
NOTE = "No statement of the company's own figures was found in its documents, so nothing is shown here."


def _fin(tabs):
    return next((t for t in tabs if t["id"] == "financials"), None)


def test_the_tab_is_built_for_the_sentence_when_there_are_no_figures():
    t = _fin(PG.default_tabs(dict(SEC), financials_note=NOTE))
    assert t is not None and [b["key"] for b in t["blocks"]] == ["financials"]


def test_without_figures_or_a_sentence_there_is_no_tab():
    assert _fin(PG.default_tabs(dict(SEC))) is None


def test_figures_still_build_the_tab_as_before():
    sec = dict(SEC, financials={"metrics": [{"id": "m"}]})
    assert _fin(PG.default_tabs(sec, financials_note=None)) is not None
