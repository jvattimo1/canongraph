"""cg295 - review of cg294 item 2 (status words). A real name that IS such a word ("Notes" a system some firms use,
"Open" a product, "Status" a vendor) was dropped everywhere, though the rule is meant for a tracker's status cells;
"N / A" with spaces and "n.a." escaped. Invented data."""
from canongraph.overview import factsheet as F, names as NM, page as PG


def _row(tid, fid, doc="d1", **fields):
    return {"id": tid, "fid": fid, "fields": fields, "doc_id": doc, "document": doc + ".pptx", "quote": "q", "where": "s1"}


def test_a_real_name_that_is_such_a_word_stays_when_its_document_shows_no_status_words():
    sysr = [_row("t_systems", "s1", name="Notes", category="collaboration"), _row("t_systems", "s2", name="Quillwort", category="erp")]
    assert [t["name"] for t in PG.technology(sysr)] == ["Notes", "Quillwort"]
    assert [p["name"] for p in PG.products([_row("t_products", "p1", name="Open")])[0]["items"]] == ["Open"]
    assert [v["name"] for v in PG.vendors([_row("t_vendors", "v1", name="Status")])] == ["Status"]


def test_beside_a_status_word_of_the_same_document_it_is_dropped():
    def ans(tid, **fields):
        return {"id": tid, "fields": fields, "start": 0, "end": 5, "quote": "q", "where": "s1"}
    recs = {"tpl": {"answers": [ans("t_customers", name="Not Started"), ans("t_customers", name="Notes")]},
            "real": {"answers": [ans("t_systems", name="Notes", category="collaboration"), ans("t_systems", name="Quillwort", category="erp")]}}
    out = F.merge_tables([{"doc_id": "real", "name": "HES IT Overview.pptx"}, {"doc_id": "tpl", "name": "Shell.pptx"}], recs)
    assert "t_customers" not in out
    assert [r["fields"]["name"] for r in out["t_systems"]] == ["Notes", "Quillwort"]
    two = [_row("t_customers", "c1", name="Open"), _row("t_customers", "c2", name="Closed"), _row("t_customers", "c3", name="Elderberry Schools")]
    assert [c["name"] for c in PG.customers(two)] == ["Elderberry Schools"]


def test_n_a_written_with_spaces_or_dots_is_a_status_word():
    for w in ("N / A", "n.a.", "N / A", "TBD​"):
        assert NM.is_status_word(w), w
