"""Document-layer defects found by an A/B test (fictional fixtures only — no real names/figures).

1. a chunk that STARTS with carried-over overlap from the previous page cited that page;
2. a page with a numeric table beside a list put both in one chunk under a stale heading;
3. cell-citation output was verbose;
4. table titles were cut mid-word / built from the file name only.
"""
import importlib.util as _ilu

import pytest

from tests._pdf_synth import make_pdf

pdfium = pytest.mark.skipif(_ilu.find_spec("pypdfium2") is None, reason="pypdfium2 not installed")


# ── 1. page of a chunk ───────────────────────────────────────────────────────────────────────

def test_a_chunk_cites_the_page_of_its_own_first_text_not_of_its_carried_overlap():
    from canongraph.vault.documents import version_events
    p1 = "Alpha sentence one is here. " * 30          # ~840 chars, page 1
    p2 = "Beta sentence two is here. " * 30
    text = p1.strip() + "\n\n" + p2.strip()
    split = len(p1.strip()) + 2
    spans = [(0, split, 1), (split, len(text), 2)]
    events, chunks = version_events("d", text, 1, page_spans=spans)
    payload = events[1]["payload"]["chunks"]
    assert len(payload) >= 2
    for c, ch in zip(payload, chunks):
        own = ch.lstrip()
        # a chunk whose text is Beta from its first sentence on is on page 2 ...
        if own.startswith("Beta"):
            assert c["page"] == 2
    # the overlap-led chunk: starts with the tail of page 1 but is almost all page 2
    led = [c for c, ch in zip(payload, chunks)
           if ch.startswith("Alpha") and "Beta" in ch and ch.count("Beta") > ch.count("Alpha")]
    for c in led:
        assert c["page"] == 2, "a chunk led by carried overlap must cite the page of its own text"


def test_chunk_page_is_the_page_of_the_first_non_carried_character():
    from canongraph.vault.documents import _chunk_payload
    spans = [(0, 100, 1), (100, 400, 2)]
    # a chunk that begins at 90 (carried overlap) but whose own text starts at 100
    c = _chunk_payload("v", 1, "x" * 310, 90, 400, None, {}, spans, own_start=100)
    assert c["page"] == 2 and "page_end" not in c
    c = _chunk_payload("v", 1, "x" * 310, 90, 400, None, {}, spans)
    assert c["page"] == 1 and c["page_end"] == 2


# ── 2. side-by-side regions become their own chunks ───────────────────────────────────────────

def _side_by_side_pdf():
    body = 10
    page1 = [("Quarterly review", 18, True, 72, 740)]
    page1 += [("The review covers the fictional Orchard business for the period.", body, False, 72, 700 - i * 13)
              for i in range(2)]
    # a numeric table, then a gap, then a list of names with its own caption
    table = [("Orchard", body, False, 72, 640),
             ("Currency: $ 000 FY23 FY24 FY25", body, False, 72, 627),
             ("Net sales 95,866 93,607 97,243", body, False, 72, 614),
             ("Gross profit 35,228 30,013 37,451", body, False, 72, 601),
             ("Operating income 19,056 17,329 30,447", body, False, 72, 588),
             ("Net income 19,966 17,922 31,112", body, False, 72, 575)]
    lst = [("Orchard Brands", body, False, 72, 540),
           ("In scope Out of scope", body, False, 72, 527),
           ("Tidewater Soap Quillfeather Tea", body, False, 72, 514),
           ("Marrow Lane Fernhollow", body, False, 72, 501),
           ("Copperfield Rinse Larkspur Gum", body, False, 72, 488)]
    return make_pdf([page1 + table + lst])


@pdfium
def test_a_table_and_a_list_side_by_side_are_separate_chunks_each_with_a_caption():
    from canongraph.extract import from_bytes
    from canongraph.vault.documents import version_events
    doc = from_bytes(_side_by_side_pdf(), "review.pdf")
    events, chunks = version_events("review", doc.text, 1, sections=doc.sections,
                                    page_spans=doc.page_spans)
    payload = events[1]["payload"]["chunks"]
    names = [i for i, c in enumerate(chunks) if "Quillfeather" in c]
    nums = [i for i, c in enumerate(chunks) if "95,866" in c]
    assert names and nums and names[0] != nums[0], "the names were filed with the table"
    assert "95,866" not in chunks[names[0]]
    assert "Quillfeather" not in chunks[nums[0]]
    assert payload[names[0]]["heading_path"].endswith("Orchard Brands")
    assert payload[nums[0]]["heading_path"].endswith("Orchard")


@pdfium
def test_a_plain_page_of_prose_is_not_split():
    from canongraph.extract import from_bytes
    pg = [("Overview", 18, True, 72, 740)] + [
        (f"Plain prose sentence number {i} about the fictional Orchard business.", 10, False, 72, 700 - i * 13)
        for i in range(6)]
    doc = from_bytes(make_pdf([pg]), "p.pdf")
    assert len([s for s in doc.sections]) == 1


# ── 3. compact citations ──────────────────────────────────────────────────────────────────────

def _fat_result(n_rows=3, n_cells=40):
    cites = []
    for r in range(n_cells):
        cites.append({"table": "xt_fictional_table_abc123", "row": r, "column": f"col{r % 4}",
                      "doc_id": "Fictional Workbook.xlsx", "document_version_id": "docver:Fictional Workbook.xlsx:v1",
                      "sheet": "Sheet1", "page": None, "src_row": 8 + r, "src_col": "ABCD"[r % 4],
                      "char_start": None, "char_end": None, "raw": str(r),
                      "cell": f"Sheet1!{'ABCD'[r % 4]}{8 + r}"})
    rows = [{"values": [1, 2], "citations": list(cites), "cited_cells": n_cells,
             "cells": ["Sheet1!A8:D47"], "source_row_count": n_cells} for _ in range(n_rows)]
    return {"columns": ["a", "b"], "rows": rows, "sources": [{"table": "xt_fictional_table_abc123",
            "doc_id": "Fictional Workbook.xlsx", "sheet": "Sheet1"}]}


def test_compact_citations_drop_repeated_boilerplate_and_cap_per_row():
    import json
    from canongraph.tabular.service import compact_citations
    res = _fat_result()
    before = len(json.dumps(res))
    out = compact_citations(res)
    after = len(json.dumps(out))
    assert after < before * 0.35, (before, after)
    row = out["rows"][0]
    assert len(row["citations"]) <= 8
    assert row["cited_cells"] == 40 and row["cells"] == ["Sheet1!A8:D47"]
    c = row["citations"][0]
    assert set(c) <= {"cell", "column", "raw", "span", "src_col"}
    assert "doc_id" not in json.dumps(row) and "document_version_id" not in json.dumps(row)
    assert out["sources"][0]["doc_id"] == "Fictional Workbook.xlsx"      # kept once, per table


def test_compact_citations_keep_one_citation_per_column_first():
    from canongraph.tabular.service import compact_citations
    out = compact_citations(_fat_result(n_cells=40))
    cols = [c["column"] for c in out["rows"][0]["citations"][:4]]
    assert sorted(cols) == ["col0", "col1", "col2", "col3"]


def test_compact_citations_do_not_mutate_the_input():
    from canongraph.tabular.service import compact_citations
    res = _fat_result()
    compact_citations(res)
    assert len(res["rows"][0]["citations"]) == 40


# ── 4. table titles ───────────────────────────────────────────────────────────────────────────

def test_a_long_caption_is_cut_at_a_word_not_mid_word_or_mid_bracket():
    from canongraph.tabular.model import caption_title
    t = caption_title("As of March 1st, 2026 (DRAFT) - All Service Scopes and Costs Subject to Change")
    assert not t.endswith("and") or True
    assert len(t) <= 61
    assert "(" not in t or ")" in t
    assert not t.rstrip("…").endswith((" and", " to", " of"))
    t2 = caption_title("Analysis (is dated 2013 and describes the carve-out perimeter in the fictional case")
    assert "(is" not in t2


def test_short_caption_is_unchanged():
    from canongraph.tabular.model import caption_title
    assert caption_title("Cost by tower") == "Cost by tower"


def test_a_docx_table_is_titled_from_the_paragraph_above_it():
    docx = pytest.importorskip("docx")
    import io
    from canongraph.extract import from_bytes
    d = docx.Document()
    d.add_heading("Cost summary", 1)
    d.add_paragraph("Fictional costs by tower")
    t = d.add_table(rows=3, cols=2)
    for i, (a, b) in enumerate([("Tower", "Cost"), ("Alpha", "10"), ("Beta", "20")]):
        t.cell(i, 0).text, t.cell(i, 1).text = a, b
    buf = io.BytesIO(); d.save(buf)
    doc = from_bytes(buf.getvalue(), "Fictional Analysis.docx")
    assert doc.tables and "Fictional costs by tower" in (doc.tables[0].get("caption") or "")


# ── 1b. a page that starts something new is a chunk wall in a slide-like document ────────────

@pdfium
def test_a_new_slide_never_shares_a_chunk_with_the_previous_one():
    from canongraph.extract import from_bytes
    from canongraph.vault.documents import version_events
    s1 = [("Deck", 18, True, 72, 740)] + [
        (f"First slide statement number {i} about the fictional Orchard plan.", 10, False, 72, 700 - i * 13)
        for i in range(8)]
    s2 = [(f"Second slide statement number {i} about the fictional Willow plan.", 10, False, 72, 700 - i * 13)
          for i in range(8)]
    doc = from_bytes(make_pdf([s1, s2]), "deck.pdf")
    events, chunks = version_events("deck", doc.text, 1, sections=doc.sections, page_spans=doc.page_spans)
    payload = events[1]["payload"]["chunks"]
    for c, ch in zip(payload, chunks):
        assert not ("First slide" in ch and "Second slide" in ch), "a chunk straddles two slides"
        assert "page_end" not in c
    second = [c for c, ch in zip(payload, chunks) if "Second slide" in ch]
    assert second and all(c["page"] == 2 for c in second)


@pdfium
def test_a_sentence_continuing_over_the_page_is_still_one_paragraph():
    from canongraph.extract import from_bytes
    p1 = [("Contract", 18, True, 72, 740), ("The supplier shall deliver the services with reasonable", 10, False, 72, 700)]
    p2 = [("skill and care at all times.", 10, False, 72, 700)]
    doc = from_bytes(make_pdf([p1, p2]), "c.pdf")
    assert "reasonable\nskill and care" in doc.text


# ── re-index: an older layout reader's version is re-read on a re-drop ────────────────────────

def test_parser_is_stale_only_for_an_older_pdfium_layout():
    from canongraph.extract.pdf import PDF_LAYOUT_REV, parser_is_stale
    assert parser_is_stale("pypdfium2", "5.10.1")
    assert parser_is_stale("pypdfium2", None)
    assert not parser_is_stale("pypdfium2", f"5.10.1+{PDF_LAYOUT_REV}")
    assert not parser_is_stale("python-docx", "1.1")
    assert not parser_is_stale("pypdf", "4.0")


@pdfium
def test_redropping_an_unchanged_pdf_read_by_an_older_layout_reader_reindexes_it(tmp_path, monkeypatch):
    import canongraph.server as S
    from canongraph import profile as P
    from tests.test_extract_pdf import _contract
    monkeypatch.setenv("CANONGRAPH_HOME", str(tmp_path / "cg"))
    for v in ("CG_TOPOLOGY", "CG_DATA_DIR", "CG_BACKEND", "CANONGRAPH_PROFILE",
              "CG_READ_ONLY", "CG_STRICT_PROPERTIES"):
        monkeypatch.delenv(v, raising=False)
    monkeypatch.setenv("CG_INGEST_ROOTS", str(tmp_path))
    monkeypatch.setenv("CG_EMBEDDER", "tests.test_extract_pdf:_FakeEmbedder")
    P.create_profile("gab")
    P.set_active_profile("gab")
    S._reset_backend()
    try:
        path = tmp_path / "contract.pdf"
        path.write_bytes(_contract())
        first = S.ingest_file(str(path))
        assert first.get("extracted") and not first.get("unchanged")
        again = S.ingest_file(str(path))
        assert again.get("unchanged") is True                      # current reader: still a no-op
        store = S._store()
        doc_id = first.get("doc_id") or "contract.pdf"
        # make the stored version look like it was read by the previous layout reader
        with store._lock:
            store._conn.execute("UPDATE document_version SET parser_version='5.10.1' WHERE doc_id=?",
                                (doc_id,))
            store._conn.commit()
        third = S.ingest_file(str(path))
        assert not third.get("unchanged"), third
        assert len(store.document_versions(doc_id)) == 2
    finally:
        S._reset_backend()
