"""cg228 follow-up: a system called by its maker's or brand's name alone in one document and by its
full product name in another is one row; a maker with two products is not guessed (invented names)."""
from canongraph.overview import systems as SY


def _row(name, doc, vendor=None, category=None):
    return {"fields": {"name": name, "vendor": vendor, "category": category}, "doc_id": doc, "document": doc,
            "where": "p.1", "quote": name}


def _names(rows):
    return sorted(r["fields"]["name"] for r in rows)


def test_the_brand_alone_is_the_one_product_of_that_brand():
    rows = [_row("Larch Finance Ledger", "list.xlsx", vendor="Larch", category="erp"),
            _row("Alder Customer Hub", "list.xlsx", vendor="Alder", category="crm"),
            _row("Larch", "report.pptx"), _row("Alder", "report.pptx", category="crm")]
    got = SY.merge_short_names(rows, rows)
    assert _names(got) == ["Alder Customer Hub", "Larch Finance Ledger"]
    host = next(r for r in got if r["fields"]["name"] == "Larch Finance Ledger")
    assert host["also_written"] == ["Larch"]
    assert {s["doc_id"] for s in host["sources"]} == {"list.xlsx", "report.pptx"}


def test_the_brand_without_a_vendor_cell_is_still_known_as_a_brand():
    # no vendor column anywhere: "Sorrel" begins two different names, which is what makes it a maker word
    rows = [_row("Sorrel Treasury Desk", "list.xlsx"), _row("Sorrel", "report.pptx")]
    assert _names(SY.merge_short_names(rows, rows)) == ["Sorrel Treasury Desk"]


def test_a_maker_with_two_products_is_not_guessed():
    rows = [_row("Larch Finance Ledger", "list.xlsx", vendor="Larch"), _row("Larch Payroll Desk", "list.xlsx", vendor="Larch"),
            _row("Larch", "report.pptx")]
    assert _names(SY.merge_short_names(rows, rows)) == ["Larch", "Larch Finance Ledger", "Larch Payroll Desk"]


def test_two_rows_of_one_document_stay_two_systems():
    rows = [_row("Larch Finance Ledger", "list.xlsx", vendor="Larch"), _row("Larch", "list.xlsx", vendor="Larch")]
    assert _names(SY.merge_short_names(rows, rows)) == ["Larch", "Larch Finance Ledger"]


def test_contradicting_categories_stay_apart():
    rows = [_row("Larch Finance Ledger", "list.xlsx", vendor="Larch", category="erp"), _row("Larch", "report.pptx", category="crm")]
    assert _names(SY.merge_short_names(rows, rows)) == ["Larch", "Larch Finance Ledger"]


def test_the_brand_inside_a_longer_name_is_not_its_beginning():
    # "Birch" is a maker (a vendor cell), but "Rowan Birch Connector" does not BEGIN with it
    rows = [_row("Rowan Birch Connector", "list.xlsx", vendor="Rowan"), _row("Birch Archive", "list.xlsx", vendor="Birch"),
            _row("Birch Vault", "list.xlsx", vendor="Birch"), _row("Birch", "report.pptx")]
    assert "Birch" in _names(SY.merge_short_names(rows, rows))
