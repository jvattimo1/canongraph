"""A built file looks right: no false "will not fit", a table off the slide is reported, added rows
and slides match the template, sources show on tables, line breaks and bullets are kept, and the
sample templates are laid out for their shape. Invented data only."""
import copy

import pytest

pytest.importorskip("pptx")
pytest.importorskip("docx")

from pptx import Presentation  # noqa: E402
from pptx.util import Inches, Pt  # noqa: E402

from canongraph.templates import fill as FILL, samples  # noqa: E402

A = "{http://schemas.openxmlformats.org/drawingml/2006/main}"
P = "{http://schemas.openxmlformats.org/presentationml/2006/main}"


def _fill(path, kind, spec, tmp_path, name="out"):
    out = str(tmp_path / f"{name}.{kind}")
    rep, _book = FILL.fill(path, kind, spec, out, None)
    return out, rep


def _branded(tmp_path, rows=4):
    """24 pt titles and 14 pt body in the master, company layout names with the divider second, a
    slide number and footer on the slides."""
    from pptx.dml.color import RGBColor
    prs = Presentation()
    m = prs.slide_master._element
    ts = m.find(P + "txStyles")
    for style, size in (("titleStyle", "2400"), ("bodyStyle", "1400")):
        for r in ts.find(P + style).iter(A + "defRPr"):
            r.set("sz", size)
    for lay, nm in zip(prs.slide_layouts, ("HR Cover", "HR Text", "HR Divider")):
        lay._element.cSld.set("name", nm)
    ids = m.find(P + "sldLayoutIdLst")
    els = list(ids)
    ids.remove(els[2])
    ids.insert(1, els[2])
    lays = {lay.name: lay for lay in prs.slide_layouts}
    for i, title in enumerate(("{{headline}}", "Costs", "Close")):
        s = prs.slides.add_slide(lays["Title Only"])
        s.shapes.title.text = title
        for ph in s.slide_layout.placeholders:
            if str(ph.placeholder_format.type).startswith(("SLIDE_NUMBER", "FOOTER")):
                s.shapes._spTree.append(copy.deepcopy(ph._element))
        if i == 1:
            gf = s.shapes.add_table(rows, 3, Inches(0.6), Inches(1.7), Inches(8.8), Inches(0.37 * rows))
            gf.name = "Cost Table"
            for r in range(rows):
                for c in range(3):
                    cell = gf.table.cell(r, c)
                    cell.text = "Vendor" if r == 0 else "xx"
                    cell.text_frame.paragraphs[0].runs[0].font.size = Pt(12)
            last = [gf.table.cell(rows - 1, c) for c in range(3)]
            for cell, text in zip(last, ("Total", "0", "0")):
                cell.text = text
                cell.fill.solid()
                cell.fill.fore_color.rgb = RGBColor(0xE8, 0x6A, 0x10)
                cell.text_frame.paragraphs[0].runs[0].font.bold = True
            tb = s.shapes.add_textbox(Inches(0.6), Inches(6.5), Inches(8), Inches(0.4))
            tb.name = "note"
            tb.text_frame.text = "Source: fee schedule"
    p = str(tmp_path / "brand.pptx")
    prs.save(p)
    return p


def test_no_false_overflow_on_a_branded_deck(tmp_path):
    out, rep = _fill(_branded(tmp_path), "pptx", {"fields": {
        "headline": "Hosting falls 3.5% while payroll rises 9.0% in FY26"}}, tmp_path)
    assert rep["overflow"] == [], rep


def test_a_table_that_runs_off_the_slide_is_reported(tmp_path):
    rows = [[f"Vendor {i}", i, i] for i in range(1, 26)]
    out, rep = _fill(_branded(tmp_path), "pptx", {"fields": {"headline": "x", "table:Cost Table": {"rows": rows}}},
                     tmp_path)
    assert any("Cost Table" in o and "past the bottom" in o for o in rep["overflow"]) and not rep["ok"]


def test_added_rows_look_like_data_rows_and_the_total_stays_last(tmp_path):
    rows = [["A", 412500, -0.035152], ["B", 2, 2], ["C", 3, 3], ["D", 4, 4], ["Total", 5, 5]]
    out, rep = _fill(_branded(tmp_path), "pptx", {"fields": {"headline": "x", "table:Cost Table": {
        "rows": rows, "cites": ["fees.md · p.1"]}}}, tmp_path)
    tbl = [s for s in Presentation(out).slides[1].shapes if s.has_table][0].table
    bold = [bool(r.cells[0].text_frame.paragraphs[0].runs[0].font.bold) for r in tbl.rows][1:]
    assert bold == [False, False, False, False, True]
    assert tbl.cell(0, 0).text == "Vendor [1]" and tbl.cell(1, 1).text == "412,500"
    # no total row given: the styled one is not used for data
    out, rep = _fill(_branded(tmp_path), "pptx", {"fields": {"headline": "x", "table:Cost Table": {
        "rows": rows[:3]}}}, tmp_path, "nt")
    tbl = [s for s in Presentation(out).slides[1].shapes if s.has_table][0].table
    assert [bool(r.cells[0].text_frame.paragraphs[0].runs[0].font.bold) for r in tbl.rows][1:] == [False] * 3
    assert any("total row" in n for n in rep["notes"])


def _ph(slide):
    return {str(s.placeholder_format.type).split(" ")[0] for s in slide.placeholders}


def test_added_slides_match_the_deck_and_go_where_asked(tmp_path):
    spec = {"fields": {"headline": "H"}, "remove": [3], "slides": [
        {"title": "Why now", "body": ["a"], "after": 1, "cites": ["fees.md · p.1"]},
        {"layout": "HR Text", "title": "Then", "body": ["b"], "after": 1}]}
    out, rep = _fill(_branded(tmp_path), "pptx", spec, tmp_path)
    prs = Presentation(out)
    titles = [s.shapes.title.text for s in prs.slides]
    assert titles == ["H", "Why now", "Then", "Costs", "Sources"], rep
    for s in list(prs.slides)[1:3] + [prs.slides[4]]:
        assert {"SLIDE_NUMBER", "FOOTER"} <= _ph(s), s.shapes.title.text
    assert prs.slides[4].slide_layout.name not in ("HR Divider", "HR Cover")
    assert prs.slides[1].slide_layout.name not in ("HR Divider", "HR Cover")


def test_line_breaks_and_bullets_in_word(tmp_path):
    import docx
    from docx.oxml import parse_xml
    from docx.oxml.ns import nsdecls, qn
    d = docx.Document()
    st = d.styles.add_style("HR Body", 1)
    st.base_style = d.styles["Normal"]
    d.add_paragraph("{{findings}}", style="HR Body")
    d.element.body.insert(len(d.element.body) - 1, parse_xml(
        '<w:sdt %s><w:sdtPr><w:tag w:val="note"/></w:sdtPr><w:sdtContent><w:p><w:r><w:t>x</w:t></w:r></w:p>'
        '</w:sdtContent></w:sdt>' % nsdecls("w")))
    p = str(tmp_path / "m.docx")
    d.save(p)
    out, rep = _fill(p, "docx", {"fields": {"findings": ["One", "Two"], "note": "First.\n\nSecond."}}, tmp_path)
    got = docx.Document(out)
    paras = [x for x in got.paragraphs if x.text in ("One", "Two")]
    assert [x.style.name for x in paras] == ["HR Body"] * 2
    assert all(x._p.pPr.find(qn("w:numPr")) is not None for x in paras)
    assert len(list(got.element.body.iter(qn("w:br")))) == 2


def test_the_sample_templates_are_laid_out_for_their_shape(tmp_path):
    built = samples.build_all(str(tmp_path / "s"))
    prs = Presentation(built["project-update-deck"])
    assert round(prs.slide_width / prs.slide_height, 2) == 1.78
    for lay in [prs.slide_layouts[i] for i in (0, 1, 5)]:
        title = [s for s in lay.placeholders if "TITLE" in str(s.placeholder_format.type)][0]
        assert abs(title.left + title.width / 2 - prs.slide_width / 2) < Inches(0.1), lay.name
    assert b"Georgia" in [r.target_part for r in prs.slide_master.part.rels.values()
                          if r.reltype.endswith("/theme")][0].blob
    titles = [s.shapes.title.text for s in prs.slides]
    assert all("{{" in t for t in titles), titles                       # each title is written: it states a point
