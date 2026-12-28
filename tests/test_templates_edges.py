"""Smaller faults a review found: added slides, merged headers, content controls, fit checks.
Invented data only."""
import copy
import zipfile

import pytest

pytest.importorskip("pptx")
pytest.importorskip("docx")

from lxml import etree  # noqa: E402
from pptx import Presentation  # noqa: E402
from pptx.enum.text import MSO_AUTO_SIZE  # noqa: E402
from pptx.util import Inches  # noqa: E402

from canongraph.templates import fill as FILL, samples  # noqa: E402


def _deck():
    p = Presentation()
    p.slide_width, p.slide_height = Inches(13.333), Inches(7.5)
    return p


def _fill(src, spec, tmp_path, kind="pptx"):
    out = str(tmp_path / f"out.{kind}")
    rep, _ = FILL.fill(str(src), kind, spec, out, None)
    return out, rep


def test_a_copied_footer_keeps_no_link_it_cannot_follow(tmp_path):
    p = _deck()
    s = p.slides.add_slide(p.slide_layouts[1])
    s.shapes.title.text = "S1"
    s.placeholders[1].text = "b"
    foot = next(x for x in p.slide_layouts[1].placeholders if "FOOTER" in str(x.placeholder_format.type))
    s.shapes._spTree.append(copy.deepcopy(foot._element))
    run = next(x for x in s.placeholders if "FOOTER" in str(x.placeholder_format.type)) \
        .text_frame.paragraphs[0].add_run()
    run.text = "example.com"
    run.hyperlink.address = "https://example.com"
    p.save(tmp_path / "t.pptx")
    out, _ = _fill(tmp_path / "t.pptx", {"slides": [{"title": "New", "body": ["x"]}]}, tmp_path)
    with zipfile.ZipFile(out) as z:
        for n in z.namelist():
            if n.startswith("ppt/slides/slide") and n.endswith(".xml"):
                rels = z.read(n.replace("slides/", "slides/_rels/") + ".rels").decode()
                for el in etree.fromstring(z.read(n)).iter():
                    for k, v in el.attrib.items():
                        assert "relationships" not in k or f'Id="{v}"' in rels, (n, k, v)
    assert "example.com" in " ".join(x.text_frame.text for x in Presentation(out).slides[1].placeholders)


def test_a_header_merged_into_the_body_ends_at_the_header(tmp_path):
    p = _deck()
    s = p.slides.add_slide(p.slide_layouts[5])
    s.shapes.title.text = "T"
    g = s.shapes.add_table(4, 3, Inches(1), Inches(2), Inches(8), Inches(2))
    g.name = "t"
    g.table.cell(0, 0).merge(g.table.cell(1, 0))
    p.save(tmp_path / "t.pptx")
    out, _ = _fill(tmp_path / "t.pptx", {"fields": {"table:t": {"rows": [["A", 1, 2], ["B", 3, 4]]}}}, tmp_path)
    tbl = next(x for x in Presentation(out).slides[0].shapes if x.has_table).table
    assert tbl.cell(0, 0)._tc.get("rowSpan") is None and tbl.cell(1, 0)._tc.get("vMerge") is None


def test_boxes_that_do_not_wrap_or_grow_with_their_text_are_not_called_too_small(tmp_path):
    p = _deck()
    s = p.slides.add_slide(p.slide_layouts[5])
    s.shapes.title.text = "T"
    b = s.shapes.add_textbox(Inches(1), Inches(3), Inches(1.5), Inches(0.4))
    b.text_frame.word_wrap = False
    b.text_frame.text = "{{a}}"
    b = s.shapes.add_textbox(Inches(1), Inches(4), Inches(4), Inches(0.4))
    b.text_frame.word_wrap = True
    b.text_frame.auto_size = MSO_AUTO_SIZE.SHAPE_TO_FIT_TEXT
    b.text_frame.text = "{{b}}"
    p.save(tmp_path / "t.pptx")
    _, rep = _fill(tmp_path / "t.pptx", {"fields": {"a": "Prepared for the Larch board, 24 December",
                   "b": "A sentence that takes two lines in this four inch wide text box, no more."}}, tmp_path)
    assert not rep["overflow"], rep


def test_long_sources_are_spread_over_slides_that_hold_them(tmp_path):
    samples.build_deck(str(tmp_path / "d.pptx"))
    quote = ("The provider shall deliver the payroll transition within ninety days of signature and shall bear "
             "its own costs for the parallel run, as set out in schedule four of the agreement. ")
    bullets = [{"text": f"Risk {i}", "cites": [{"doc": f"Supplier agreement {i}.docx", "loc": "section 4.2",
                                                 "quote": quote}]} for i in range(9)]
    out, rep = _fill(tmp_path / "d.pptx", {"fields": {"risks": {"bullets": bullets}}}, tmp_path)
    assert not any("Sources" in o or "Content Placeholder" in o and "slide 6" in o for o in rep["overflow"]), rep
    assert len([s for s in Presentation(out).slides if s.shapes.title and s.shapes.title.text.startswith("Sources")]) > 1


def test_sources_are_written_even_with_no_layout_for_text(tmp_path):
    p = _deck()
    for lay in list(p.slide_layouts):
        if lay.name != "Blank":
            p.slide_layouts.remove(lay)
    s = p.slides.add_slide(p.slide_layouts[0])
    s.shapes.add_textbox(Inches(1), Inches(1), Inches(5), Inches(1)).text_frame.text = "{{a}}"
    p.save(tmp_path / "t.pptx")
    out, _ = _fill(tmp_path / "t.pptx", {"fields": {"a": {"text": "x", "cites": ["Plan.docx · p.1"]}}}, tmp_path)
    last = Presentation(out).slides[-1]
    assert "Plan.docx" in " ".join(x.text_frame.text for x in last.shapes if x.has_text_frame)


def test_a_removed_slide_leaves_the_section_list(tmp_path):
    p = _deck()
    for i in range(3):
        p.slides.add_slide(p.slide_layouts[5]).shapes.title.text = f"S{i + 1}"
    ids = [x.get("id") for x in p.slides._sldIdLst]
    ext = etree.fromstring(
        '<p:extLst xmlns:p="http://schemas.openxmlformats.org/presentationml/2006/main">'
        '<p:ext uri="{521415D9-36F7-43E2-AB2F-B90AF26B5E84}">'
        '<p14:sectionLst xmlns:p14="http://schemas.microsoft.com/office/powerpoint/2010/main">'
        '<p14:section name="A" id="{6F9619FF-8B86-D011-B42D-00C04FC964FF}"><p14:sldIdLst>'
        + "".join(f'<p14:sldId id="{i}"/>' for i in ids) +
        "</p14:sldIdLst></p14:section></p14:sectionLst></p:ext></p:extLst>")
    p.part._element.append(ext)
    p.save(tmp_path / "t.pptx")
    out, _ = _fill(tmp_path / "t.pptx", {"remove": [2], "slides": [{"title": "New", "body": ["x"], "after": 1}]},
                   tmp_path)
    live = [x.get("id") for x in Presentation(out).slides._sldIdLst]
    listed = [x.get("id") for x in Presentation(out).part._element.iter(
        "{http://schemas.microsoft.com/office/powerpoint/2010/main}sldId")]
    assert listed == live                                            # every slide, in order
    xml = zipfile.ZipFile(out).read("ppt/presentation.xml").decode()
    assert f'id="{ids[1]}"' not in xml and f'id="{ids[0]}"' in xml


def test_content_controls_around_cells_and_tables_keep_word_happy(tmp_path):
    import docx
    from docx.oxml import parse_xml
    from docx.oxml.ns import nsdecls, qn
    d = docx.Document()
    t = d.add_table(2, 2)
    tr = t.rows[1]._tr
    tc = tr.tc_lst[1]
    sdt = parse_xml('<w:sdt %s><w:sdtPr><w:tag w:val="cellctl"/></w:sdtPr><w:sdtContent/></w:sdt>' % nsdecls("w"))
    tr.replace(tc, sdt)
    sdt[1].append(tc)
    sd = parse_xml('<w:sdt %s><w:sdtPr><w:tag w:val="block"/></w:sdtPr><w:sdtContent/></w:sdt>' % nsdecls("w"))
    d.element.body.insert(0, sd)
    inner = d.add_table(1, 1)
    inner.cell(0, 0).text = "inner"
    sd[1].append(inner._tbl)
    d.save(tmp_path / "t.docx")
    out, rep = _fill(tmp_path / "t.docx", {"fields": {"cellctl": "42", "block": "hello"}}, tmp_path, "docx")
    body = docx.Document(out).element.body
    for content in body.iter(qn("w:sdtContent")):
        kids = {c.tag for c in content}
        assert not (qn("w:r") in kids and kids & {qn("w:tc"), qn("w:tbl")})
    assert "42" in "".join(x.text or "" for x in body.iter(qn("w:t")))
    assert any("block" in n and "not filled" in n for n in rep["notes"]) and not rep["ok"]


ROWS = [["Payroll", 42000, 40000], ["ERP hosting", 61000, 68300], ["Data migration", 25500, 24100],
        ["Licences", 9000, 9100], ["Total", 137500, 141500]]


def test_the_sample_deck_holds_four_lines_and_a_total_that_looks_like_one(tmp_path):
    samples.build_deck(str(tmp_path / "d.pptx"))
    out, rep = _fill(tmp_path / "d.pptx", {"fields": {"table:budget_table": {"rows": ROWS}}}, tmp_path)
    assert not rep["overflow"], rep
    prs = Presentation(out)
    tbl = next(x for x in prs.slides[4].shapes if x.has_table).table
    total = tbl.rows[len(tbl.rows) - 1]
    assert [c.text for c in total.cells] == ["Total", "137,500", "141,500"]
    assert all(r.font.bold for c in total.cells for p in c.text_frame.paragraphs for r in p.runs)


def test_the_sample_deck_lines_up_and_numbers_its_pages(tmp_path):
    samples.build_deck(str(tmp_path / "d.pptx"))
    prs = Presentation(str(tmp_path / "d.pptx"))
    slides = list(prs.slides)
    assert slides[0].shapes.title.left == slides[1].shapes.title.left
    for s in slides[1:]:
        kinds = {str(p.placeholder_format.type).split()[0] for p in s.placeholders}
        assert {"FOOTER", "SLIDE_NUMBER"} <= kinds, kinds
    assert slides[1].placeholders[1].text_frame.paragraphs[0]._p.find(
        "{*}pPr/{*}buNone") is not None                              # one line of summary, no bullet


def test_the_sample_memo_table_spans_the_page_with_figures_to_the_right(tmp_path):
    import docx
    samples.build_memo(str(tmp_path / "m.docx"))
    d = docx.Document(str(tmp_path / "m.docx"))
    sec, t = d.sections[0], d.tables[0]
    assert abs(sum(c.width for c in t.rows[0].cells) - (sec.page_width - sec.left_margin - sec.right_margin)) < 5000
    assert all(r.cells[1].paragraphs[0].alignment == 2 for r in t.rows)
    assert "4F81BD" not in d.styles["Title"].element.xml
