import pytest
from canongraph.extract import from_bytes

docx = pytest.importorskip("docx", reason="python-docx not installed")
openpyxl = pytest.importorskip("openpyxl", reason="openpyxl not installed")


def _docx_bytes(paragraphs):
    import io
    from docx import Document
    d = Document()
    for style, txt in paragraphs:
        d.add_paragraph(txt, style=style) if style else d.add_paragraph(txt)
    buf = io.BytesIO(); d.save(buf); return buf.getvalue()


def test_docx_headings_become_sections_that_slice_out_of_the_text():
    data = _docx_bytes([("Heading 1", "Architecture"), (None, "The datastore is PostgreSQL."),
                        ("Heading 2", "Retention"), (None, "Ninety days.")])
    doc = from_bytes(data, "a.docx")
    assert "The datastore is PostgreSQL." in doc.text
    assert [s.heading for s in doc.sections] == ["Architecture", "Retention"]
    assert [s.level for s in doc.sections] == [1, 2]
    for s in doc.sections:
        assert doc.text[s.start:s.end].startswith(s.heading)


def test_docx_reports_unread_images_so_the_coverage_warning_can_fire():
    """The whole point of the coverage claim: an image-borne fact is invisible to text
    extraction, and the caller must be told rather than shown clean-looking prose."""
    import io
    from docx import Document
    from docx.shared import Inches
    d = Document(); d.add_paragraph("Body text.")
    # python-docx parses the PNG chunk structure itself (IHDR/IDAT/IEND) rather than delegating
    # to Pillow, so a hand-rolled byte string with a valid signature but no real chunks raises
    # UnexpectedEndOfFileError. Build an actual 2x2 PNG via Pillow (already present as a
    # python-pptx transitive dependency) so the fixture is a real embeddable image.
    try:
        from PIL import Image
        png_buf = io.BytesIO()
        Image.new("RGB", (2, 2), color="red").save(png_buf, format="PNG")
        png_buf.seek(0)
        d.add_picture(png_buf, width=Inches(1))
    except Exception:
        pytest.skip("python-docx could not embed the synthetic PNG")
    buf = io.BytesIO(); d.save(buf)
    doc = from_bytes(buf.getvalue(), "img.docx")
    assert doc.meta["assets"] >= 1
    assert doc.meta["assets_read"] == 0


def test_docx_table_cells_are_extracted_not_silently_dropped():
    """`d.paragraphs` EXCLUDES paragraphs inside tables, so a DOCX whose numbers live in a table
    extracted clean-looking prose with the table gone — and `meta` said `assets: 0,
    assets_read: 0`, so the coverage warning stayed silent and the document looked fully read.

    Structurally identical to the diagram-only PDF this branch exists to catch, on the format where
    tables usually carry the numbers."""
    import io
    from docx import Document
    d = Document()
    d.add_paragraph("Prose before the table.")
    t = d.add_table(rows=2, cols=2)
    t.cell(0, 0).text = "Region"; t.cell(0, 1).text = "Revenue"
    t.cell(1, 0).text = "EMEA"; t.cell(1, 1).text = "TABLECELLALPHA"
    d.add_paragraph("Prose after the table.")
    buf = io.BytesIO(); d.save(buf)
    doc = from_bytes(buf.getvalue(), "table.docx")
    assert "Prose before the table." in doc.text and "Prose after the table." in doc.text
    assert "TABLECELLALPHA" in doc.text, f"table cell dropped silently: {doc.text!r}"
    assert "Region" in doc.text and "EMEA" in doc.text
    assert doc.meta.get("tables") == 1, f"the table went unclaimed in meta: {doc.meta!r}"
    assert doc.meta.get("tables_read") == 1


def test_docx_table_content_lands_inside_the_heading_section_that_owns_it():
    """Reading tables moves every offset after them. If sections were still measured against a
    paragraphs-only text, a heading's span would point at the wrong bytes — the citation drift the
    CRLF regression already cost this branch once."""
    import io
    from docx import Document
    d = Document()
    d.add_paragraph("Architecture", style="Heading 1")
    d.add_paragraph("Overview prose.")
    t = d.add_table(rows=1, cols=2)
    t.cell(0, 0).text = "datastore"; t.cell(0, 1).text = "PostgreSQL"
    d.add_paragraph("Retention", style="Heading 1")
    d.add_paragraph("Ninety days.")
    buf = io.BytesIO(); d.save(buf)
    doc = from_bytes(buf.getvalue(), "sectioned.docx")
    assert [s.heading for s in doc.sections] == ["Architecture", "Retention"]
    arch = doc.text[doc.sections[0].start:doc.sections[0].end]
    assert arch.startswith("Architecture")
    assert "PostgreSQL" in arch, f"table text fell outside its own section: {arch!r}"
    assert "Ninety days." not in arch


def test_xlsx_sheets_become_sections_and_every_sheet_is_read():
    import io
    from openpyxl import Workbook
    wb = Workbook()
    wb.active.title = "Revenue"; wb.active["A1"] = "Q1"; wb.active["B1"] = 42
    wb.create_sheet("Costs")["A1"] = "rent"
    buf = io.BytesIO(); wb.save(buf)
    doc = from_bytes(buf.getvalue(), "b.xlsx")
    assert "Revenue" in doc.text and "rent" in doc.text
    assert [s.heading for s in doc.sections] == ["Revenue", "Costs"]
    assert doc.meta["sheets"] == 2
