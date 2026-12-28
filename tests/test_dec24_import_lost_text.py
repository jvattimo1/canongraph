"""24 Dec: text a document holds that import left out without a word. Every name is invented."""
import io

import docx
import openpyxl
import pptx
import pytest
from docx.oxml import parse_xml
from docx.oxml.ns import nsdecls

from canongraph.extract import from_bytes
from tests import _pdf_synth as synth


def _bytes(obj) -> bytes:
    out = io.BytesIO()
    obj.save(out)
    return out.getvalue()


def _x(inner: str):
    return parse_xml(f"<w:p {nsdecls('w')}>{inner}</w:p>")


def _t(text: str) -> str:
    return f'<w:r><w:t xml:space="preserve">{text}</w:t></w:r>'


def _add(d, inner: str) -> None:
    body = d.element.body
    body.insert(len(body) - 1, _x(inner))


def test_word_tracked_changes_controls_and_form_fields():
    d = docx.Document()
    _add(d, _t("The provision is ") +
         '<w:ins w:id="1" w:author="A"><w:r><w:t>NOK 3.4 million</w:t></w:r></w:ins>' +
         '<w:del w:id="2" w:author="A"><w:r><w:delText>NOK 9.9 million</w:delText></w:r></w:del>' +
         '<w:moveFrom w:id="3" w:author="A"><w:r><w:t> old place</w:t></w:r></w:moveFrom>')
    _add(d, _t("Effective date: ") + "<w:sdt><w:sdtPr/><w:sdtContent>" + _t("2 May 2026") +
         "</w:sdtContent></w:sdt>")
    _add(d, _t("Signed on: ") + "<w:sdt><w:sdtPr><w:showingPlcHdr/></w:sdtPr><w:sdtContent>" +
         _t("Click here") + "</w:sdtContent></w:sdt>")
    _add(d, _t("Renews: ") + '<w:r><w:fldChar w:fldCharType="begin"><w:ffData><w:checkBox>'
         '<w:checked/></w:checkBox></w:ffData></w:fldChar></w:r>'
         '<w:r><w:instrText> FORMCHECKBOX </w:instrText></w:r>'
         '<w:r><w:fldChar w:fldCharType="end"/></w:r>')
    table = d.add_table(rows=1, cols=2)
    table.cell(0, 0).text = "Fee"
    table.cell(0, 1)._tc.p_lst[0].append(parse_xml(
        f'<w:ins {nsdecls("w")} w:id="4" w:author="A"><w:r><w:t>120</w:t></w:r></w:ins>'))
    text = from_bytes(_bytes(d), "a.docx").text
    assert "The provision is NOK 3.4 million\n" in text
    assert "9.9" not in text and "old place" not in text
    assert "Effective date: 2 May 2026" in text
    assert "Click here" not in text
    assert "Renews: [x]" in text
    assert "Fee | 120" in text


def _with_footnote_comment_and_box():
    from docx.opc.constants import RELATIONSHIP_TYPE as RT
    from docx.opc.packuri import PackURI
    from docx.opc.part import Part
    d = docx.Document()
    d.add_heading("Scope", 1)
    foot = (f'<w:footnotes {nsdecls("w")}><w:footnote w:type="separator" w:id="0"><w:p/></w:footnote>'
            f'<w:footnote w:id="1"><w:p><w:r><w:t>Excludes the depot.</w:t></w:r></w:p></w:footnote>'
            f'</w:footnotes>').encode()
    d.part.relate_to(Part(PackURI("/word/footnotes.xml"),
                          "application/vnd.openxmlformats-officedocument.wordprocessingml.footnotes+xml",
                          foot, d.part.package), RT.FOOTNOTES)
    _add(d, _t("The fleet is covered.") + '<w:r><w:footnoteReference w:id="1"/></w:r>')
    p = d.add_paragraph("The price is fixed.")
    d.add_comment(p.runs, text="Check against the term sheet.", author="Mette Dahl")
    _add(d, _t("See the box.") +
         '<w:r><w:pict><v:shape xmlns:v="urn:schemas-microsoft-com:vml"><v:textbox><w:txbxContent>'
         '<w:p><w:r><w:t>Cap: 2 million</w:t></w:r></w:p></w:txbxContent></v:textbox></v:shape>'
         '</w:pict></w:r>')
    d.sections[0].header.paragraphs[0].text = "Project Skerry - confidential"
    d.sections[0].footer.paragraphs[0].text = "Page 1"
    d.add_paragraph("Last line.")
    return _bytes(d)


def test_word_notes_boxes_and_headers_are_labelled_and_in_place():
    doc = from_bytes(_with_footnote_comment_and_box(), "a.docx")
    t = doc.text
    assert "The fleet is covered.\n[footnote] Excludes the depot.\n" in t
    assert "The price is fixed.\n[comment by Mette Dahl] Check against the term sheet.\n" in t
    assert "See the box.\n[text box] Cap: 2 million\n" in t
    assert t.count("[header] Project Skerry - confidential") == 1
    assert "[footer]" not in t                         # a bare page number says nothing
    body = next(s for s in doc.sections if s.heading == "Scope")
    assert "[header]" not in t[body.start:body.end]


def test_word_plain_file_is_unchanged():
    d = docx.Document()
    d.add_heading("Scope", 1)
    d.add_paragraph("The fleet is covered.")
    doc = from_bytes(_bytes(d), "a.docx")
    assert doc.text == "Scope\nThe fleet is covered.\n"
    assert "warnings" not in doc.meta


def test_powerpoint_notes_are_read():
    p = pptx.Presentation()
    s = p.slides.add_slide(p.slide_layouts[1])
    s.shapes.title.text = "Fleet"
    s.notes_slide.notes_text_frame.text = "Two cranes are leased."
    other = p.slides.add_slide(p.slide_layouts[1])
    other.shapes.title.text = "Depot"
    doc = from_bytes(_bytes(p), "a.pptx")
    assert doc.text == "Fleet\nNotes: Two cranes are leased.\nDepot\n"
    first = doc.sections[0]
    assert "leased" in doc.text[first.start:first.end]


def test_powerpoint_smartart_words_are_read():
    from pptx.opc.package import Part
    from pptx.opc.packuri import PackURI
    from pptx.oxml import parse_xml as pparse
    p = pptx.Presentation()
    s = p.slides.add_slide(p.slide_layouts[5])
    s.shapes.title.text = "Process"
    d = "http://schemas.openxmlformats.org/drawingml/2006/diagram"
    a = "http://schemas.openxmlformats.org/drawingml/2006/main"
    r = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"
    blob = (f'<dgm:dataModel xmlns:dgm="{d}" xmlns:a="{a}"><dgm:ptLst>'
            f'<dgm:pt modelId="1"><dgm:t><a:p><a:r><a:t>Order intake</a:t></a:r></a:p></dgm:t></dgm:pt>'
            f'<dgm:pt modelId="2" type="pres"><dgm:t><a:p><a:r><a:t>layout</a:t></a:r></a:p></dgm:t></dgm:pt>'
            f'</dgm:ptLst></dgm:dataModel>').encode()
    part = Part(PackURI("/ppt/diagrams/data1.xml"),
                "application/vnd.openxmlformats-officedocument.drawingml.diagramData+xml",
                p.part.package, blob)
    rid = s.part.relate_to(part, r + "/diagramData")
    s.shapes._spTree.append(pparse(
        f'<p:graphicFrame xmlns:p="http://schemas.openxmlformats.org/presentationml/2006/main" '
        f'xmlns:a="{a}" xmlns:r="{r}"><p:nvGraphicFramePr><p:cNvPr id="9" name="d"/>'
        f'<p:cNvGraphicFramePr/><p:nvPr/></p:nvGraphicFramePr><p:xfrm><a:off x="0" y="0"/>'
        f'<a:ext cx="1" cy="1"/></p:xfrm><a:graphic><a:graphicData uri="{d}">'
        f'<dgm:relIds xmlns:dgm="{d}" r:dm="{rid}"/></a:graphicData></a:graphic></p:graphicFrame>'))
    text = from_bytes(_bytes(p), "a.pptx").text
    assert text == "Process\nOrder intake\n"


def test_excel_cell_comments_are_read():
    from openpyxl.comments import Comment
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "Fleet"
    ws.append(["Vessel", "Calls"])
    ws.append(["Petrel", 12])
    plain = from_bytes(_bytes(wb), "a.xlsx").text
    ws["B2"].comment = Comment("Includes two test calls.", "Siv Berg")
    text = from_bytes(_bytes(wb), "a.xlsx").text
    assert "[comment by Siv Berg] B2 (12): Includes two test calls.\n" in text
    assert text.replace("[comment by Siv Berg] B2 (12): Includes two test calls.\n", "") == plain


def _form_pdf() -> bytes:
    from pypdf import PdfReader, PdfWriter
    from pypdf.generic import (ArrayObject, DictionaryObject, FloatObject, NameObject,
                               NumberObject, TextStringObject)
    w = PdfWriter(clone_from=PdfReader(io.BytesIO(synth.make_pdf([
        [("Monthly fee:", 10, False, 72, 700), ("Notice period follows.", 10, False, 72, 600)]]))))

    def annot(subtype, rect, **keys):
        d = DictionaryObject({NameObject("/Type"): NameObject("/Annot"),
                              NameObject("/Subtype"): NameObject(subtype),
                              NameObject("/Rect"): ArrayObject([FloatObject(v) for v in rect])})
        for k, v in keys.items():
            d[NameObject("/" + k)] = v
        return w._add_object(d)

    field = annot("/Widget", (150, 697, 250, 712), FT=NameObject("/Tx"), T=TextStringObject("fee"),
                  V=TextStringObject("NOK 5,000"), F=NumberObject(4))
    note = annot("/FreeText", (72, 650, 300, 665), Contents=TextStringObject("Agreed by phone."),
                 F=NumberObject(4))
    w.pages[0][NameObject("/Annots")] = ArrayObject([field, note])
    w._root_object[NameObject("/AcroForm")] = w._add_object(DictionaryObject(
        {NameObject("/Fields"): ArrayObject([field])}))
    return _bytes_pdf(w)


def _bytes_pdf(w) -> bytes:
    out = io.BytesIO()
    w.write(out)
    return out.getvalue()


def test_pdf_form_values_and_typed_notes_sit_where_they_are_on_the_page():
    pytest.importorskip("pypdfium2")
    doc = from_bytes(_form_pdf(), "a.pdf")
    t = doc.text
    assert (t.index("Monthly fee:") < t.index("[form field] NOK 5,000")
            < t.index("[note] Agreed by phone.") < t.index("Notice period"))
    assert "warnings" not in doc.meta
