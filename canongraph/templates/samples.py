"""Three FICTIONAL sample templates, built in code (no binary files in the repo): a 5-slide project
update deck, a 2-page memo and a small summary model. Used by the tests and offered on first run
(`canongraph templates samples`)."""
from __future__ import annotations

import os
from typing import Dict

SAMPLES = {
    "project-update-deck": ("pptx", "Five-slide project update (fictional): title, status, milestones, risks, budget.",
                            ["deck", "update"]),
    "memo-two-page": ("docx", "Two-page memo (fictional): header block, summary, findings, key figures, next steps.",
                      ["memo", "writing"]),
    "savings-summary-model": ("xlsx", "Small summary model (fictional): inputs, a lines table, formulas.",
                              ["model", "finance"]),
}


_A = "http://schemas.openxmlformats.org/drawingml/2006/main"
_COLOURS = {"dk2": "1F3A4D", "lt2": "F3F1EC", "accent1": "1F6F78", "accent2": "C8702A", "accent3": "6B8F71",
            "accent4": "7A6C8F", "accent5": "4A7A9B", "accent6": "A8893C"}


def _theme(owner_part) -> None:
    """A restrained palette and type pair in the theme the part points at."""
    from lxml import etree
    part = next(r.target_part for r in owner_part.rels.values() if r.reltype.endswith("/theme"))
    root = etree.fromstring(part.blob)
    for name, rgb in _COLOURS.items():
        el = root.find(f".//{{{_A}}}clrScheme/{{{_A}}}{name}")
        for child in list(el):
            el.remove(child)
        etree.SubElement(el, f"{{{_A}}}srgbClr").set("val", rgb)
    for tag, face in (("majorFont", "Georgia"), ("minorFont", "Arial")):
        root.find(f".//{{{_A}}}{tag}/{{{_A}}}latin").set("typeface", face)
    part._blob = etree.tostring(root, xml_declaration=True, encoding="UTF-8", standalone=True)


def _style_deck(prs) -> None:
    """The library's default deck is drawn for 4:3: widen its layouts, then set the theme, left-aligned
    titles in the dark colour and a rule under them."""
    from pptx.dml.color import RGBColor
    from pptx.enum.text import PP_ALIGN
    from pptx.oxml import parse_xml
    from pptx.oxml.ns import nsdecls, qn
    from pptx.util import Emu, Inches, Pt
    wider = prs.slide_width / Inches(10)
    for owner in [prs.slide_master] + list(prs.slide_layouts):
        for sh in owner.shapes:
            if sh._element.find(qn("p:spPr") + "/" + qn("a:xfrm")) is not None:
                sh.left, sh.width = Emu(int(sh.left * wider)), Emu(int(sh.width * wider))
    _theme(prs.slide_master.part)
    styles = prs.slide_master._element.find(qn("p:txStyles"))
    title = styles.find(qn("p:titleStyle") + "/" + qn("a:lvl1pPr"))
    title.set("algn", "l")
    rpr = title.find(qn("a:defRPr"))
    rpr.set("sz", "2800")
    rpr.find(qn("a:solidFill") + "/" + qn("a:schemeClr")).set("val", "tx2")
    for level, size in ((1, "2800"), (2, "2400"), (3, "2000")):
        styles.find(qn("p:bodyStyle") + "/" + qn(f"a:lvl{level}pPr") + "/" + qn("a:defRPr")).set("sz", size)
    space = styles.find(qn("p:bodyStyle") + "/" + qn("a:lvl1pPr") + "/" + qn("a:spcBef"))
    if space is not None:                                    # room between points
        for child in list(space):
            space.remove(child)
        space.append(space.makeelement(qn("a:spcPts"), {"val": "1800"}))
    # the cover lines up with every other slide: same left edge, left aligned
    edge = next(p for p in prs.slide_master.placeholders if p.placeholder_format.idx == 0)
    for ph in prs.slide_layouts[0].placeholders:
        idx = ph.placeholder_format.idx
        if idx not in (0, 1):
            continue
        ph.left, ph.top, ph.width, ph.height = edge.left, ph.top, edge.width, ph.height
        style = ph.text_frame._txBody.find(qn("a:lstStyle"))
        for old in list(style):
            style.remove(old)
        style.append(parse_xml('<a:lvl1pPr %s algn="l" marL="0" indent="0">%s<a:defRPr sz="%s"/></a:lvl1pPr>'
                               % (nsdecls("a"), "" if idx == 0 else "<a:buNone/>", 4000 if idx == 0 else 2400)))
    # the rule: drawn once on the text layouts, not on the cover
    for i in (1, 5):
        lay = prs.slide_layouts[i]
        head = next(p for p in lay.placeholders if p.placeholder_format.idx == 0)
        lay.shapes._spTree.append(parse_xml(
            '<p:sp %s><p:nvSpPr><p:cNvPr id="%d" name="rule"/><p:cNvSpPr/><p:nvPr/></p:nvSpPr><p:spPr>'
            '<a:xfrm><a:off x="%d" y="%d"/><a:ext cx="%d" cy="%d"/></a:xfrm><a:prstGeom prst="rect"><a:avLst/>'
            '</a:prstGeom><a:solidFill><a:schemeClr val="accent1"/></a:solidFill><a:ln><a:noFill/></a:ln>'
            '</p:spPr></p:sp>' % (nsdecls("p", "a"), 90 + i, head.left + Inches(0.1), head.top + head.height,
                                  Inches(1.2), Pt(3))))


def _foot(slide) -> None:
    """The footer and page number the layout offers, put on the slide (they show only when a slide has them)."""
    from pptx.oxml import parse_xml
    from pptx.oxml.ns import nsdecls, qn
    for spot in slide.slide_layout.placeholders:
        kind = str(spot.placeholder_format.type).split()[0]
        if kind not in ("FOOTER", "SLIDE_NUMBER"):
            continue
        text = "<a:r><a:t>Project update</a:t></a:r>" if kind == "FOOTER" else \
            '<a:fld id="{B6F15528-21DE-4FAA-801E-634DDDAF4B2B}" type="slidenum"><a:t>1</a:t></a:fld>'
        n = max(s.shape_id for s in slide.shapes) + 1
        slide.shapes._spTree.append(parse_xml(
            '<p:sp %s><p:nvSpPr><p:cNvPr id="%d" name="%s"/><p:cNvSpPr/><p:nvPr><p:ph type="%s" sz="quarter" '
            'idx="%d"/></p:nvPr></p:nvSpPr><p:spPr/><p:txBody><a:bodyPr/><a:lstStyle/><a:p>%s</a:p></p:txBody></p:sp>'
            % (nsdecls("p", "a"), n, kind.title(), "ftr" if kind == "FOOTER" else "sldNum",
               spot.placeholder_format.idx, text)))


def build_deck(path: str) -> str:
    from pptx import Presentation
    from pptx.enum.dml import MSO_THEME_COLOR
    from pptx.enum.text import PP_ALIGN
    from pptx.oxml.ns import qn
    from pptx.util import Inches
    prs = Presentation()
    prs.slide_width, prs.slide_height = Inches(13.333), Inches(7.5)
    _style_deck(prs)
    L = prs.slide_layouts
    s = prs.slides.add_slide(L[0])
    s.shapes.title.text = "{{project_name}}: project update"
    s.placeholders[1].text = "{{period}} | {{owner}}"
    for key in ("status", "milestones", "risks"):            # each title is written to state a point
        sl = prs.slides.add_slide(L[1])
        sl.shapes.title.text = "{{%s_headline}}" % key
        key = "status_summary" if key == "status" else key
        sl.placeholders[1].text = "{{%s}}" % key
        if key == "status_summary":                          # one line, so no bullet
            p = sl.placeholders[1].text_frame.paragraphs[0]._p.get_or_add_pPr()
            p.set("marL", "0")
            p.set("indent", "0")
            p.insert(0, p.makeelement(qn("a:buNone"), {}))
        _foot(sl)
    s5 = prs.slides.add_slide(L[5])                          # title only
    s5.shapes.title.text = "{{budget_headline}}"
    gf = s5.shapes.add_table(3, 3, Inches(0.9), Inches(1.9), Inches(11.5), Inches(1.2))
    gf.name = "budget_table"
    for i, h in enumerate(("Item", "Planned", "Actual")):
        gf.table.cell(0, i).text = h
    for i, h in enumerate(("{{item}}", "{{planned}}", "{{actual}}"), 0):
        gf.table.cell(1, i).text = h
    for i, cell in enumerate(gf.table.rows[2].cells):        # the total row: bold, on its own
        cell.text = "Total" if not i else ""
        p = cell.text_frame.paragraphs[0]
        p.font.bold = True
        if not i:
            p.runs[0].font.bold = True
        else:
            p.add_run().font.bold = True
        cell.fill.solid()
        cell.fill.fore_color.theme_color = MSO_THEME_COLOR.BACKGROUND_2
    for row in gf.table.rows:                                # figures line up on the right
        for cell in list(row.cells)[1:]:
            cell.text_frame.paragraphs[0].alignment = PP_ALIGN.RIGHT
    _foot(s5)
    tb = s5.shapes.add_textbox(Inches(0.9), Inches(4.9), Inches(11.5), Inches(1.0))
    tb.name = "budget_note"
    tb.text_frame.text = "{{budget_summary}}"
    prs.save(path)
    return path


def build_memo(path: str) -> str:
    import docx
    from docx.enum.text import WD_ALIGN_PARAGRAPH
    from docx.oxml import parse_xml
    from docx.oxml.ns import nsdecls, qn
    d = docx.Document()
    _theme(d.part)
    from docx.shared import Pt, RGBColor
    d.styles["Normal"].font.name, d.styles["Normal"].font.size = "Arial", Pt(11)
    for name in ("Title", "Heading 1"):
        d.styles[name].font.name, d.styles[name].font.color.rgb = "Georgia", RGBColor(0x1F, 0x3A, 0x4D)
    rule = d.styles["Title"].element.find(qn("w:pPr") + "/" + qn("w:pBdr") + "/" + qn("w:bottom"))
    if rule is not None:                                     # the rule under the title, in the palette
        for a in (qn("w:themeColor"), qn("w:themeShade"), qn("w:themeTint")):
            rule.attrib.pop(a, None)
        rule.set(qn("w:color"), _COLOURS["accent1"])
    d.add_heading("MEMORANDUM", level=0)
    for lab, key in (("To", "to"), ("From", "from"), ("Date", "date"), ("Re", "subject")):
        d.add_paragraph(f"{lab}: {{{{{key}}}}}")
    d.add_heading("Summary", level=1)
    d.add_paragraph("{{summary}}")
    d.add_heading("Findings", level=1)
    d.add_paragraph("{{findings}}")
    d.add_page_break()
    d.add_heading("Key figures", level=1)
    t = d.add_table(rows=2, cols=3)
    t.style = "Table Grid"
    for i, h in enumerate(("Measure", "Value", "Source")):
        t.cell(0, i).text = h
        head = t.cell(0, i)
        head.paragraphs[0].runs[0].font.bold = True
        head.paragraphs[0].runs[0].font.color.rgb = RGBColor(0xFF, 0xFF, 0xFF)
        head._tc.get_or_add_tcPr().append(parse_xml('<w:shd %s w:val="clear" w:fill="1F3A4D"/>' % nsdecls("w")))
    sec = d.sections[0]
    wide = sec.page_width - sec.left_margin - sec.right_margin
    t.autofit = False
    width = t._tbl.tblPr.find(qn("w:tblW"))
    width.set(qn("w:type"), "pct")
    width.set(qn("w:w"), "5000")
    for row in t.rows:
        for i, share in enumerate((0.45, 0.2, 0.35)):
            row.cells[i].width = int(wide * share)
        row.cells[1].paragraphs[0].alignment = WD_ALIGN_PARAGRAPH.RIGHT
    for col, share in zip(t._tbl.tblGrid.findall(qn("w:gridCol")), (0.45, 0.2, 0.35)):
        col.w = int(wide * share)
    d.add_heading("Next steps", level=1)
    d.add_paragraph("{{next_steps}}")
    sdt = parse_xml(
        '<w:sdt %s><w:sdtPr><w:alias w:val="Appendix note"/><w:tag w:val="appendix_note"/></w:sdtPr>'
        '<w:sdtContent><w:p><w:r><w:t>Appendix note</w:t></w:r></w:p></w:sdtContent></w:sdt>' % nsdecls("w"))
    d.element.body.insert(len(d.element.body) - 1, sdt)
    p = d.add_paragraph()
    p.add_run("Closing line: ")
    start = parse_xml('<w:bookmarkStart %s w:id="91" w:name="closing_line"/>' % nsdecls("w"))
    end = parse_xml('<w:bookmarkEnd %s w:id="91"/>' % nsdecls("w"))
    p._p.append(start)
    r = p.add_run("Thank you.")
    p._p.append(end)
    d.save(path)
    return path


def build_model(path: str) -> str:
    import openpyxl
    from openpyxl.styles import Font, PatternFill
    from openpyxl.workbook.defined_name import DefinedName
    from openpyxl.worksheet.table import Table
    wb = openpyxl.Workbook()
    inp = wb.active
    inp.title = "Inputs"
    inp["A1"], inp["B1"] = "Input", "Value"
    for i, (lab, v) in enumerate((("Revenue", 1000000), ("Cost base", 400000), ("Takeout rate", 0.1),
                                  ("Headcount", 50)), 2):
        inp.cell(i, 1, lab)
        inp.cell(i, 2, v)
    inp["A1"].font = inp["B1"].font = Font(bold=True)
    for nm, ref in (("Revenue", "Inputs!$B$2"), ("CostBase", "Inputs!$B$3"), ("TakeoutRate", "Inputs!$B$4")):
        wb.defined_names[nm] = DefinedName(nm, attr_text=ref)
    ln = wb.create_sheet("Lines")
    ln.append(["Line", "Amount", "Note"])
    ln.append(["Procurement", 12000, ""])
    ln.append(["Facilities", 8000, ""])
    tab = Table(displayName="SavingsLines", ref="A1:C3")
    ln.add_table(tab)
    sm = wb.create_sheet("Summary")
    sm["A1"] = "{{company}}: savings summary"
    sm["A3"], sm["B3"] = "Gross takeout", "=CostBase*TakeoutRate"
    sm["A4"], sm["B4"] = "Identified lines", "=SUM(Lines!B2:B3)"
    sm["A5"], sm["B5"] = "Coverage", "=IF(B3=0,0,B4/B3)"
    sm["A6"], sm["B6"] = "Per head", "=B3/Inputs!B5"
    sm["B5"].number_format = "0.0%"
    for ws, widths in ((inp, (22, 16)), (ln, (22, 14, 30)), (sm, (26, 18))):
        for i, w in enumerate(widths):
            ws.column_dimensions["ABC"[i]].width = w
    head = PatternFill("solid", fgColor="1F3A4D")
    for row in (inp[1], ln[1]):
        for c in row:
            c.fill, c.font = head, Font(bold=True, color="FFFFFF")
    sm["A1"].font = Font(name="Georgia", size=14, bold=True, color="1F3A4D")
    for cell in (inp["B2"], inp["B3"], ln["B2"], ln["B3"], sm["B3"], sm["B4"], sm["B6"]):
        cell.number_format = "#,##0"
    inp["B4"].number_format = "0.0%"
    wb.save(path)
    return path


_BUILDERS = {"project-update-deck": ("pptx", build_deck), "memo-two-page": ("docx", build_memo),
             "savings-summary-model": ("xlsx", build_model)}


def build_all(dest_dir: str) -> Dict[str, str]:
    os.makedirs(dest_dir, exist_ok=True)
    out = {}
    for name, (ext, fn) in _BUILDERS.items():
        out[name] = fn(os.path.join(dest_dir, f"{name}.{ext}"))
    return out
