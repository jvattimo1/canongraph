"""Citations always carry a usable locator, whatever the format (fictional fixtures)."""
import io

from canongraph.locators import locator


def test_locator_shapes_per_format():
    assert locator("a.pdf", page=12) == "p.12"
    assert locator("a.pdf", page=12, page_end=13) == "pp.12-13"
    assert locator("a.pptx", page=7, heading_path="Plan") == "slide 7"
    assert locator("a.xlsx", heading_path="Costs > A3:H24 · Cost lines") == "Costs!A3:H24"
    assert locator("a.xlsx", heading_path="Costs") == "Costs"
    text = "Title\nIntro\n\nBody one\nBody two\n"
    assert locator("a.docx", heading_path="Terms > Fees", text=text,
                   char_start=text.index("Body one")) == "Terms > Fees, para 4"
    assert locator("a.docx", heading_path="Terms", text=text, char_start=0, page=3) == \
        "Terms, para 1, p.3"
    assert locator("n.md", text=text, char_start=text.index("Body two")) == "line 5"
    assert locator("a.docx") is None


def _docx_with_breaks(rendered=True):
    import docx
    from docx.oxml import OxmlElement
    from docx.oxml.ns import qn
    d = docx.Document()
    d.add_heading("Alpha terms", 1)
    d.add_paragraph("First paragraph of the fictional agreement.")
    p = d.add_paragraph("Second paragraph, still page one.")
    if rendered:
        r = p.add_run()
        r._r.append(OxmlElement("w:lastRenderedPageBreak"))
    q = d.add_paragraph("Third paragraph on page two.")
    r2 = q.add_run(" tail")
    d.add_heading("Beta terms", 1)
    d.add_paragraph("Fourth paragraph on page two.")
    if rendered:
        br = OxmlElement("w:br")
        br.set(qn("w:type"), "page")
        d.add_paragraph().add_run()._r.append(br)
    d.add_paragraph("Fifth paragraph on page three.")
    buf = io.BytesIO()
    d.save(buf)
    return buf.getvalue()


def test_docx_pages_come_from_wordprocessing_page_breaks_when_present():
    from canongraph.extract import from_bytes
    doc = from_bytes(_docx_with_breaks(), "agreement.docx")
    assert doc.page_spans, "Word recorded page breaks"
    def page_of(needle):
        off = doc.text.index(needle)
        return next(pg for a, b, pg in doc.page_spans if a <= off < b)
    assert page_of("First paragraph") == 1
    assert page_of("Third paragraph") == 2
    assert page_of("Fifth paragraph") == 3
    assert doc.page_spans[0][0] == 0 and doc.page_spans[-1][1] == len(doc.text)
    assert all(doc.page_spans[i][1] == doc.page_spans[i + 1][0] for i in range(len(doc.page_spans) - 1))


def test_docx_without_page_breaks_claims_no_page():
    from canongraph.extract import from_bytes
    doc = from_bytes(_docx_with_breaks(rendered=False), "agreement.docx")
    assert not doc.page_spans


def test_xlsx_chunk_locates_to_sheet_and_range():
    import openpyxl
    from canongraph.extract import from_bytes
    from canongraph.vault.documents import version_events
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "Cost lines"
    ws.append(["Fictional cost model"])
    ws.append([])
    ws.append(["Line", "Owner", "Amount"])
    for i in range(6):
        ws.append([f"Item {i}", f"Team {i}", 100 + i])
    buf = io.BytesIO()
    wb.save(buf)
    doc = from_bytes(buf.getvalue(), "model.xlsx")
    events, chunks = version_events("model.xlsx", doc.text, 1, sections=doc.sections)
    locs = {locator("model.xlsx", heading_path=c.get("heading_path")) for c in events[1]["payload"]["chunks"]}
    assert any(l and l.startswith("Cost lines!A3:C9") for l in locs), locs
    assert all(l and l.startswith("Cost lines") for l in locs)


def test_docx_chunks_carry_their_word_page():
    from canongraph.extract import from_bytes
    from canongraph.vault.documents import version_events
    doc = from_bytes(_docx_with_breaks(), "agreement.docx")
    events, chunks = version_events("agreement.docx", doc.text, 1, sections=doc.sections,
                                    page_spans=doc.page_spans)
    pages = [c.get("page") for c in events[1]["payload"]["chunks"]]
    assert pages and all(p is not None for p in pages)


def test_office_parser_staleness():
    from canongraph.extract.office import OFFICE_LAYOUT_REV, parser_is_stale
    assert parser_is_stale("python-docx", "1.1.2")
    assert parser_is_stale("python-pptx", None)
    assert parser_is_stale("openpyxl", "3.1.5")
    assert not parser_is_stale("python-docx", f"1.1.2+{OFFICE_LAYOUT_REV}")
    assert not parser_is_stale("stdlib-text", "1")
    from canongraph.extract import from_bytes
    assert from_bytes(_docx_with_breaks(), "a.docx").parser_version.endswith("+" + OFFICE_LAYOUT_REV)


def test_redropping_an_unchanged_docx_read_by_an_older_reader_reindexes_it(tmp_path, monkeypatch):
    import canongraph.server as S
    from canongraph import profile as P
    monkeypatch.setenv("CANONGRAPH_HOME", str(tmp_path / "cg"))
    for v in ("CG_TOPOLOGY", "CG_DATA_DIR", "CG_BACKEND", "CANONGRAPH_PROFILE",
              "CG_READ_ONLY", "CG_STRICT_PROPERTIES"):
        monkeypatch.delenv(v, raising=False)
    monkeypatch.setenv("CG_INGEST_ROOTS", str(tmp_path))
    monkeypatch.setenv("CG_EMBEDDER", "tests.test_extract_pdf:_FakeEmbedder")
    P.create_profile("loc")
    P.set_active_profile("loc")
    S._reset_backend()
    try:
        path = tmp_path / "agreement.docx"
        path.write_bytes(_docx_with_breaks())
        first = S.ingest_file(str(path))
        assert first.get("extracted") and not first.get("unchanged")
        assert S.ingest_file(str(path)).get("unchanged") is True
        store = S._store()
        doc_id = first.get("doc_id") or "agreement.docx"
        with store._lock:
            store._conn.execute("UPDATE document_version SET parser_version='1.1.2' WHERE doc_id=?",
                                (doc_id,))
            store._conn.commit()
        third = S.ingest_file(str(path))
        assert not third.get("unchanged"), third
        assert len(store.document_versions(doc_id)) == 2
    finally:
        S._reset_backend()


def test_mentions_are_capped_deduplicated_and_strongest_first():
    from canongraph.server import _compact_mentions
    ms = [{"id": f"e{i}", "name": f"Name {i}", "type": "organization", "source": "link", "spans": []}
          for i in range(10)]
    ms.append({"id": "x", "name": "name 3", "type": "organization", "source": "evidence",
               "spans": [[0, 4], [9, 13]], "trust": "agent"})
    ms.append({"id": "y", "name": "Own Words", "type": "person", "source": "linked", "spans": [[1, 5]]})
    kept, more = _compact_mentions(ms)
    assert len(kept) == 6 and more == 5          # 11 distinct names, 6 shown
    assert kept[0]["source"] == "evidence" and kept[0]["id"] == "x"
    assert kept[1]["name"] == "Own Words"
    assert all("spans" not in m for m in kept)
    assert sum(1 for m in kept if m["name"].casefold() == "name 3") == 1
