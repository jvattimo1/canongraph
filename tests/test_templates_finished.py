"""Finished samples, second round (25 Dec 2026): what a real run and an independent review found.
Each review reproduction is a test here. Invented names only: Fernwick is the sample's old subject."""
import io
import re
import struct
import zipfile
import zlib

import pytest

docx = pytest.importorskip("docx")
pytest.importorskip("pptx")
import openpyxl  # noqa: E402
from docx.opc.constants import RELATIONSHIP_TYPE as RT  # noqa: E402
from docx.opc.packuri import PackURI  # noqa: E402
from docx.opc.part import Part  # noqa: E402
from docx.oxml import parse_xml  # noqa: E402
from docx.oxml.ns import nsdecls, qn  # noqa: E402
from lxml import etree  # noqa: E402
from pptx import Presentation  # noqa: E402
from pptx.util import Inches  # noqa: E402

from canongraph.templates import fill as F  # noqa: E402
from canongraph.templates import pieces as P  # noqa: E402
from tests.test_templates_sample import env, memo  # noqa: E402,F401

W = nsdecls("w")


def png():
    def ch(t, d):
        return struct.pack(">I", len(d)) + t + d + struct.pack(">I", zlib.crc32(t + d))
    return io.BytesIO(b"\x89PNG\r\n\x1a\n" + ch(b"IHDR", struct.pack(">IIBBBBB", 1, 1, 8, 2, 0, 0, 0))
                      + ch(b"IDAT", zlib.compress(b"\0\xff\0\0")) + ch(b"IEND", b""))


def R(inner):
    return parse_xml(f"<w:r {W}>{inner}</w:r>")


FC = '<w:fldChar w:fldCharType="%s"/>'


def field(p, instr, result):
    for s in (FC % "begin", f'<w:instrText xml:space="preserve">{instr}</w:instrText>', FC % "separate",
              f"<w:t>{result}</w:t>", FC % "end"):
        p._p.append(R(s))


def go(tmp, d, edits, kind="docx", **spec):
    """Fill `d` by the words its paragraphs hold; -> (the opened result, the report, its path)."""
    ext = "." + kind
    src, out = str(tmp / ("s" + ext)), str(tmp / ("o" + ext))
    d.save(src)
    units, fields = P.listing(src, kind), {}
    for k, v in edits.items():
        fields[f"p:{next(u.n for u in units if k in u.text)}"] = v
    rep, _ = F.fill(src, kind, {"fields": fields, **spec}, out)
    return (docx.Document if kind == "docx" else Presentation)(out), rep, out


def count(d, tag):
    return len(list(d.element.body.iter(qn(tag))))


def texts(d):
    return [p.text for p in d.paragraphs]


def in_file(path, word):
    with zipfile.ZipFile(path) as z:
        return [n for n in z.namelist() if word.encode() in z.read(n)]


def cannot(rep):
    return " | ".join(rep["cannot_change"])


def left(rep):
    return " | ".join(rep["left_as_in_template"])


# ── Word: nothing is lost, nothing is doubled ───────────────────────────────────────────────

@pytest.mark.parametrize("apart", [True, False])
@pytest.mark.parametrize("value", ["new words", ["a", "b"], None])
def test_a_picture_in_a_rewritten_paragraph_stays_exactly_once(tmp_path, apart, value):
    d = docx.Document()
    p = d.add_paragraph()
    r = p.add_run("Fernwick chart caption")
    (p.add_run() if apart else r).add_picture(png())
    d.add_paragraph("tail")
    o, rep, _ = go(tmp_path, d, {"caption": value})
    assert count(o, "pic:pic") == 1
    assert "Fernwick" not in " ".join(texts(o))
    assert "picture" in cannot(rep)
    if value:
        assert (["new words"] if value == "new words" else ["a", "b"]) == [t for t in texts(o) if t and t != "tail"]


def test_a_paragraph_that_ends_a_section_becomes_lines_in_the_same_section(tmp_path):
    import copy
    d = docx.Document()
    p = d.add_paragraph("Fernwick ends section")
    p._p.get_or_add_pPr().append(copy.deepcopy(d.element.body.findall(qn("w:sectPr"))[-1]))
    d.add_paragraph("tail")
    o, _, _ = go(tmp_path, d, {"ends section": ["a", "b", "c"]})
    assert len(o.sections) == 2 and texts(o) == ["a", "b", "c", "tail"]
    assert o.paragraphs[2]._p.pPr.find(qn("w:sectPr")) is not None      # the section still ends after all of it
    d = docx.Document(tmp_path / "s.docx")
    o, _, _ = go(tmp_path, d, {"ends section": None})
    assert len(o.sections) == 2 and texts(o) == ["", "tail"]


def test_a_bookmark_stays_once(tmp_path):
    for value, want in ((["a", "b"], ["a", "b", "tail"]), (None, ["", "tail"])):
        d = docx.Document()
        p = d.add_paragraph("Fernwick marked", style="List Number")
        p._p.insert(1, parse_xml(f'<w:bookmarkStart {W} w:id="1" w:name="bm"/>'))
        p._p.append(parse_xml(f'<w:bookmarkEnd {W} w:id="1"/>'))
        d.add_paragraph("tail")
        o, _, _ = go(tmp_path, d, {"marked": value})
        assert (count(o, "w:bookmarkStart"), count(o, "w:bookmarkEnd")) == (1, 1) and texts(o) == want
        if value is None:
            assert o.paragraphs[0].style.name == "Normal"      # no stray number on the emptied line


BOX = ('<w:pict><v:shape xmlns:v="urn:schemas-microsoft-com:vml"><v:textbox><w:txbxContent><w:p><w:r><w:t>%s'
       '</w:t></w:r></w:p></w:txbxContent></v:textbox></v:shape></w:pict>')


def test_a_text_box_stays_once_and_takes_its_own_words(tmp_path):
    for value in (["a", "b"], None, "one"):
        d = docx.Document()
        d.add_paragraph("Fernwick anchor")._p.append(R(BOX % "Fernwick box"))
        d.add_paragraph("tail")
        o, rep, out = go(tmp_path, d, {"anchor": value, "Fernwick box": "New box words"})
        assert count(o, "w:txbxContent") == 1 and not in_file(out, "Fernwick")
        assert "New box words" in "".join(t.text or "" for t in o.element.body.iter(qn("w:t")))
        assert rep["ok"], rep


def two_copies(d, words):
    """A text box as Word writes it: the drawing, and the same box again for older readers."""
    ns = ('xmlns:mc="http://schemas.openxmlformats.org/markup-compatibility/2006" '
          'xmlns:wps="http://schemas.microsoft.com/office/word/2010/wordprocessingShape"')
    paras = "".join(f"<w:p><w:r><w:t>{w}</w:t></w:r></w:p>" for w in words)
    d.add_paragraph("anchor")._p.append(parse_xml(
        f'<w:r {W} {ns}><mc:AlternateContent><mc:Choice Requires="wps"><w:drawing><wps:txbx><w:txbxContent>{paras}'
        f'</w:txbxContent></wps:txbx></w:drawing></mc:Choice><mc:Fallback><w:pict><w:txbxContent>{paras}'
        '</w:txbxContent></w:pict></mc:Fallback></mc:AlternateContent></w:r>'))


def test_both_copies_of_a_text_box_are_one_piece_and_change_together(tmp_path):
    d = docx.Document()
    two_copies(d, ["Fernwick one", "Same", "Same"])
    d.save(tmp_path / "x.docx")
    assert [u.text for u in P.listing(str(tmp_path / "x.docx"), "docx")] == ["anchor", "Fernwick one", "Same", "Same"]
    rep, _ = F.fill(str(tmp_path / "x.docx"), "docx", {"fields": {"p:2": "New", "p:4": "Last"}}, str(tmp_path / "y.docx"))
    o = docx.Document(tmp_path / "y.docx")
    got = [[t.text for t in c.iter(qn("w:t"))] for c in o.element.body.iter(qn("w:txbxContent"))]
    assert got == [["New", "Same", "Last"]] * 2


def toc():
    d = docx.Document()
    ps = [d.add_paragraph() for _ in range(3)]
    for s in (FC % "begin", "<w:instrText>TOC \\o</w:instrText>", FC % "separate", "<w:t>Fernwick intro</w:t>"):
        ps[0]._p.append(R(s))
    ps[1].add_run("Fernwick two")
    ps[2].add_run("Fernwick three")
    ps[2]._p.append(R(FC % "end"))
    d.add_paragraph("tail")
    return d


@pytest.mark.parametrize("words", ["intro", "two", "three"])
@pytest.mark.parametrize("value", [None, ["a", "b"], "x"])
def test_a_table_of_contents_is_left_whole_and_the_refusal_says_why(tmp_path, words, value):
    o, rep, _ = go(tmp_path, toc(), {words: value})
    assert [e.get(qn("w:fldCharType")) for e in o.element.body.iter(qn("w:fldChar"))] == ["begin", "separate", "end"]
    assert texts(o) == ["Fernwick intro", "Fernwick two", "Fernwick three", "tail"]
    assert rep["ok"] is False and any(f"could not change p:{n}, because" in w for n in "123" for w in rep["warnings"])
    assert "p:1" not in rep["filled"]
    assert "table of contents" in cannot(rep)


def test_a_field_in_a_line_keeps_its_place(tmp_path):
    def foot():
        d = docx.Document()
        p = d.add_paragraph("Fernwick page ")
        field(p, "PAGE", "1")
        p.add_run(" of the Fernwick memo")
        return d
    d = foot()
    d.save(tmp_path / "k.docx")
    assert "keep \u201c1\u201d" in P.render("k", str(tmp_path / "k.docx"), "docx", 1, 4000)     # the reader is told beforehand
    o, rep, _ = go(tmp_path, foot(), {"page": "Orvana page 1 of 2021 pages"})
    assert o.paragraphs[0].text == "Orvana page 1 of 2021 pages" and rep["ok"]
    kids = [r for r in o.paragraphs[0]._p.iter(qn("w:r"))]
    marks = [r.find(qn("w:fldChar")).get(qn("w:fldCharType")) if r.find(qn("w:fldChar")) is not None else r.xpath("string(w:t)") for r in kids]
    assert marks == ["Orvana page ", "begin", "", "separate", "1", "end", " of 2021 pages"]
    o, rep, _ = go(tmp_path, foot(), {"page": "Orvana memo"})
    assert o.paragraphs[0].text == "Fernwick page 1 of the Fernwick memo"
    assert rep["ok"] is False and "could not change p:1, because" in " ".join(rep["warnings"])


def test_the_last_paragraph_of_a_cell_stays(tmp_path):
    d = docx.Document()
    c = d.add_table(1, 1).cell(0, 0)
    c.paragraphs[0].text = "first"
    c.add_table(1, 1).cell(0, 0).text = "nest"
    c.paragraphs[-1].text = "Fernwick after nested"
    o, _, _ = go(tmp_path, d, {"after nested": None, "nest": "kept"})
    assert [e.tag.split("}")[1] for e in o.tables[0].cell(0, 0)._tc][-1] == "p"
    d = docx.Document()
    d.add_table(1, 2).cell(0, 0).text = "Fernwick only"
    d.tables[0].cell(0, 1).text = "other"
    o, _, _ = go(tmp_path, d, {"Fernwick only": None})
    assert [c.text for c in o.tables[0].rows[0].cells] == ["", "other"] and len(o.tables[0].cell(0, 0).paragraphs) == 1


def test_a_table_whose_words_are_all_left_out_goes_too(tmp_path):
    d = docx.Document(memo(tmp_path / "m.docx"))
    cells = [c.text for row in d.tables[0].rows for c in row.cells]
    o, _, _ = go(tmp_path, d, {c: None for c in ["Service", "Fee", "Fernwick hosting", "12,000"]})
    # "Fernwick hosting" also begins the title: that one is matched first and taken out instead
    assert len(cells) == 4
    src = str(tmp_path / "s.docx")
    want = {f"p:{u.n}": None for u in P.listing(src, "docx") if u.where == "table"}
    F.fill(src, "docx", {"fields": want}, str(tmp_path / "o2.docx"))
    assert not docx.Document(tmp_path / "o2.docx").tables


# ── Word: new words never go into an old link, field or tracked change ──────────────────────

def linked():
    d = docx.Document()
    p = d.add_paragraph("See ")
    rid = d.part.relate_to("https://fernwick.example/secret", RT.HYPERLINK, is_external=True)
    p._p.append(parse_xml(f'<w:hyperlink {nsdecls("w", "r")} r:id="{rid}"><w:r><w:t>the Fernwick data room site</w:t>'
                          '</w:r></w:hyperlink>'))
    p.add_run(" today")
    d.add_paragraph("tail")
    return d


def test_a_rewritten_link_loses_its_old_address_and_the_notes_say_so(tmp_path):
    o, rep, out = go(tmp_path, linked(), {"data room": "Orvana starts in May."})
    assert o.paragraphs[0].text == "Orvana starts in May." and not o.paragraphs[0].hyperlinks
    assert not in_file(out, "fernwick.example") and any("link" in n for n in rep["notes"])


def test_a_link_whose_words_stay_is_kept_and_its_address_is_reported(tmp_path):
    o, rep, _ = go(tmp_path, linked(), {"data room": "See the Fernwick data room site tomorrow"})
    assert [h.address for h in o.paragraphs[0].hyperlinks] == ["https://fernwick.example/secret"]
    assert "https://fernwick.example/secret" in left(rep) + cannot(rep)


def test_a_new_address_can_be_given(tmp_path):
    o, rep, out = go(tmp_path, linked(), {"data room": {"text": "See the Orvana site now",
                                                         "link": {"text": "Orvana site", "url": "https://orvana.example/"}}})
    h = o.paragraphs[0].hyperlinks
    assert [(x.text, x.address) for x in h] == [("Orvana site", "https://orvana.example/")]
    assert o.paragraphs[0].text == "See the Orvana site now" and not in_file(out, "fernwick.example")
    assert "orvana.example" not in left(rep) + cannot(rep)
    _, rep, _ = go(tmp_path, linked(), {"data room": {"text": "x", "link": "javascript:alert(1)"}})
    assert rep["ok"] is False


def test_tracked_changes_of_a_finished_sample_are_accepted(tmp_path):
    d = docx.Document()
    p = d.add_paragraph("Fernwick pays 10. ")
    p._p.append(parse_xml(f'<w:del {W} w:id="5" w:author="Ann"><w:r><w:delText>Fernwick secret price 99</w:delText></w:r></w:del>'))
    p._p.append(parse_xml(f'<w:ins {W} w:id="6" w:author="Ann"><w:r><w:t>and a much longer tracked insertion here</w:t></w:r></w:ins>'))
    q = d.add_paragraph("joined ")                    # its paragraph mark was deleted
    q._p.get_or_add_pPr().append(parse_xml(f'<w:rPr {W}><w:del w:id="7" w:author="Ann"/></w:rPr>'))
    d.add_paragraph("line")
    o, rep, out = go(tmp_path, d, {"pays": "Orvana pays 5."})
    assert texts(o) == ["Orvana pays 5.", "joined line"]
    assert not in_file(out, "secret price") and not in_file(out, "Ann")
    assert any("tracked change" in n for n in rep["notes"])


# ── Word: every place with words is listed or reported ──────────────────────────────────────

def noted():
    d = docx.Document()
    cp = d.core_properties
    cp.author, cp.category, cp.last_modified_by = "Fern Wick", "Fernwick cat", "Fern Wick"
    p = d.add_paragraph("Fernwick commented")
    d.add_comment(p.runs[0], text="Fernwick is overpaying", author="Fern")
    d.add_paragraph("other")
    note = Part(PackURI("/word/footnotes.xml"),
                "application/vnd.openxmlformats-officedocument.wordprocessingml.footnotes+xml",
                (f'<w:footnotes {W}><w:footnote w:id="2"><w:p><w:r><w:footnoteRef/></w:r><w:r><w:t xml:space="preserve">'
                 " Fernwick source footnote</w:t></w:r></w:p></w:footnote></w:footnotes>").encode(), d.part.package)
    d.part.relate_to(note, RT.FOOTNOTES)
    p._p.append(R('<w:footnoteReference w:id="2"/>'))
    return d


def test_footnotes_are_pieces_and_comments_and_authors_do_not_go_along(tmp_path):
    o, rep, out = go(tmp_path, noted(), {"commented": "Orvana one", "other": "Orvana two", "source footnote": "Orvana ledger"})
    assert not in_file(out, "Fern") and rep["ok"], rep
    with zipfile.ZipFile(out) as z:
        fn = z.read("word/footnotes.xml").decode()
        assert " Orvana ledger" in fn and "footnoteRef" in fn
        assert not any("comments" in n for n in z.namelist())
    assert count(o, "w:footnoteReference") == 1
    notes = " ".join(rep["notes"])
    assert "comment" in notes and "author" in notes
    _, rep, _ = go(tmp_path, noted(), {"commented": "x"})
    assert "Fernwick source footnote" in left(rep)


def test_the_old_author_company_and_custom_properties_are_cleared_in_every_kind(tmp_path):
    def stain(path):
        with zipfile.ZipFile(path) as z:
            parts = {n: z.read(n) for n in z.namelist()}
        ns = 'xmlns="http://schemas.openxmlformats.org/officeDocument/2006/extended-properties"'
        parts["docProps/app.xml"] = (f"<Properties {ns}><Company>Fernwick AS</Company><Manager>Fernwick boss</Manager>"
                                     "<Application>x</Application></Properties>").encode()
        parts["docProps/custom.xml"] = (
            b'<Properties xmlns="http://schemas.openxmlformats.org/officeDocument/2006/custom-properties" '
            b'xmlns:vt="http://schemas.openxmlformats.org/officeDocument/2006/docPropsVTypes"><property fmtid="{D5CDD505-2E9C-101B-9397-08002B2CF9AE}" '
            b'pid="2" name="Client"><vt:lpwstr>Fernwick</vt:lpwstr></property></Properties>')
        rels = parts["_rels/.rels"].decode()
        if "extended-properties" not in rels:
            rels = rels.replace("</Relationships>", '<Relationship Id="rIdA" Type="http://schemas.openxmlformats.org/officeDocument/2006/'
                                'relationships/extended-properties" Target="docProps/app.xml"/></Relationships>')
        parts["_rels/.rels"] = rels.replace(
            "</Relationships>", '<Relationship Id="rIdC" Type="http://schemas.openxmlformats.org/officeDocument/2006/'
            'relationships/custom-properties" Target="docProps/custom.xml"/></Relationships>').encode()
        ct = parts["[Content_Types].xml"].decode()
        for n, t in (("app", "extended-properties"), ("custom", "custom-properties")):
            if f"/docProps/{n}.xml" not in ct:
                ct = ct.replace("</Types>", f'<Override PartName="/docProps/{n}.xml" ContentType="application/vnd.openxmlformats-officedocument.{t}+xml"/></Types>')
        parts["[Content_Types].xml"] = ct.encode()
        with zipfile.ZipFile(path, "w") as z:
            for n, b in parts.items():
                z.writestr(n, b)
    d = docx.Document()
    d.add_paragraph("one")
    d.core_properties.author = d.core_properties.last_modified_by = "Fernwick clerk"
    d.save(tmp_path / "a.docx")
    prs = Presentation()
    prs.slides.add_slide(prs.slide_layouts[0]).shapes.title.text = "one"
    prs.core_properties.author = prs.core_properties.last_modified_by = "Fernwick clerk"
    prs.save(tmp_path / "a.pptx")
    wb = openpyxl.Workbook()
    wb.active["A1"] = "one"
    wb.properties.creator = wb.properties.lastModifiedBy = "Fernwick clerk"
    wb.save(tmp_path / "a.xlsx")
    for kind in ("docx", "pptx", "xlsx"):
        src, out = str(tmp_path / f"a.{kind}"), str(tmp_path / f"b.{kind}")
        stain(src)
        spec = {"fields": {"p:1": "two"}} if kind != "xlsx" else {"fields": {"Sheet!A1": "two"}, "version": "v"}
        rep, _ = F.fill(src, kind, spec, out)
        assert not in_file(out, "Fernwick"), (kind, in_file(out, "Fernwick"))
        assert all(w in " ".join(rep["notes"]) for w in ("author", "company", "manager", "custom")), rep["notes"]
        {"docx": docx.Document, "pptx": Presentation, "xlsx": openpyxl.load_workbook}[kind](out)


# ── decks ────────────────────────────────────────────────────────────────────────────────────

def stained_deck():
    prs = Presentation()
    s = prs.slides.add_slide(prs.slide_layouts[1])
    s.shapes.title.text = "Fernwick title"
    p = s.placeholders[1].text_frame.paragraphs[0]
    r = p.add_run()
    r.text = "Fernwick site and its long link text"
    r.hyperlink.address = "https://fernwick.example/x"
    r = p.add_run()
    r.text = " short"
    p._p.append(etree.fromstring('<a:fld xmlns:a="http://schemas.openxmlformats.org/drawingml/2006/main" id="{5B0F8A10-1111-4222-8333-123456789012}" '
                                 'type="datetime1"><a:rPr/><a:t>Fernwick 3 May</a:t></a:fld>'))
    pic = s.shapes.add_picture(png(), 0, 0)
    pic._element.nvPicPr.cNvPr.set("descr", "Fernwick HQ photo")
    pic.click_action.hyperlink.address = "https://fernwick.example/photo"
    return prs


def test_a_deck_reports_what_it_cannot_change_and_drops_old_links(tmp_path):
    o, rep, out = go(tmp_path, stained_deck(), {"title": "Orvana", "long link": "Orvana\nline two"}, kind="pptx")
    p = o.slides[0].placeholders[1].text_frame.paragraphs[0]
    assert [x.tag.split("}")[1] for x in p._p if x.tag.split("}")[1] in ("r", "br", "fld")] == ["r", "br", "r", "fld"]
    assert "x000A" not in etree.tostring(p._p).decode() and "\n" not in "".join(r.text for r in p.runs)
    assert not any(r.hyperlink.address for r in p.runs)
    said = cannot(rep)
    for want in ("Fernwick HQ photo", "Fernwick 3 May", "https://fernwick.example/photo", "slide 1"):
        assert want in said, (want, said)
    assert "https://fernwick.example/x" not in said + left(rep)
    assert rep["ok"] is True                         # nothing here is the AI app's to fix
    assert set(in_file(out, "ernwick")) <= {"ppt/slides/slide1.xml", "ppt/slides/_rels/slide1.xml.rels"}


def test_the_old_slide_titles_and_the_preview_picture_do_not_go_along(tmp_path):
    prs = Presentation()
    prs.slides.add_slide(prs.slide_layouts[0]).shapes.title.text = "Fernwick"
    _, _, out = go(tmp_path, prs, {"Fernwick": "Orvana"}, kind="pptx")
    with zipfile.ZipFile(out) as z:
        assert not any("thumbnail" in n for n in z.namelist())
        assert b"TitlesOfParts" not in z.read("docProps/app.xml")


# ── workbooks and web pages ─────────────────────────────────────────────────────────────────

def stained_book(path):
    from openpyxl.comments import Comment
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "Summary"
    for a, v in (("A1", "Fernwick fees"), ("A2", "Hosting"), ("B2", 5), ("A3", "Total"), ("B3", "=B2")):
        ws[a] = v
    ws["A2"].comment = Comment("Fernwick pays too much", "Fern")
    ws["D1"] = "site"
    ws["D1"].hyperlink = "https://fernwick.example/b"
    ws.oddHeader.center.text = "Fernwick board"
    h = wb.create_sheet("Fernwick hidden")
    h["A1"] = "Fernwick margin 41%"
    h.sheet_state = "hidden"
    wb.properties.title = "Fernwick model"
    wb.save(path)
    return str(path)


def test_a_finished_workbook_reports_its_old_words_hidden_sheets_too(tmp_path):
    src, out = stained_book(tmp_path / "wb.xlsx"), str(tmp_path / "o.xlsx")
    rep, _ = F.fill(src, "xlsx", {"fields": {"Summary!B2": 9, "Summary!A1": "Orvana fees"}, "version": "v"}, out)
    assert "Hosting" in left(rep) and "Fernwick margin 41%" in left(rep) and "hidden" in left(rep)
    assert "Fernwick fees" not in left(rep) and not in_file(out, "Fernwick fees")      # not even as an unused string
    said = cannot(rep)
    for want in ("Fernwick hidden", "Fernwick board", "https://fernwick.example/b"):
        assert want in said, want
    assert not in_file(out, "pays too much") and not in_file(out, "Fernwick model")
    wb = openpyxl.load_workbook(out)
    assert wb["Summary"]["A1"].value == "Orvana fees" and wb["Summary"]["A2"].comment is None and wb["Summary"]["B3"].value == "=B2"
    # the listing shows the hidden sheet as one
    assert "hidden" in P.render("wb", src, "xlsx", 1, 4000)


def test_a_web_page_reports_the_words_between_no_tags(tmp_path):
    src = tmp_path / "h.html"
    src.write_text('<title>Fernwick t</title><meta name="description" content="Fernwick meta"><!-- Fernwick internal -->'
                   '<h1>Pay <b>Fernwick</b> now</h1><img alt="Fernwick logo" src="x.png"><a href="https://fernwick.example/">go</a>'
                   "<script>var a='Fernwick script'</script>")
    units = P.listing(str(src), "text")
    rep, _ = F.fill(str(src), "text", {"fields": {f"p:{u.n}": "new" for u in units}}, str(tmp_path / "o.html"))
    for want in ("Fernwick meta", "Fernwick internal", "Fernwick logo", "https://fernwick.example/", "script"):
        assert want in cannot(rep), want
    assert rep["ok"] is True


# ── formatting that stays (a real run lost the bold "To: ") ─────────────────────────────────

def looks(p):
    return [(r.text, bool(r.font.bold)) for r in p.runs]


def test_unchanged_leading_and_trailing_words_keep_their_own_look(tmp_path):
    def line():
        d = docx.Document()
        p = d.add_paragraph()
        p.add_run("To: ").bold = True
        p.add_run("Ingrid Fernwick, COO ")
        p.add_run("(draft)").bold = True
        return d
    o, _, _ = go(tmp_path, line(), {"To:": "To: Asha Orvana, Clinical Director (draft)"})
    assert looks(o.paragraphs[0]) == [("To: ", True), ("Asha Orvana, Clinical Director ", False), ("(draft)", True)]
    o, _, _ = go(tmp_path, line(), {"To:": "Asha Orvana"})
    assert looks(o.paragraphs[0]) == [("Asha Orvana", False)]
    prs = Presentation()
    tf = prs.slides.add_slide(prs.slide_layouts[6]).shapes.add_textbox(0, 0, Inches(5), Inches(1)).text_frame
    a, b = tf.paragraphs[0].add_run(), tf.paragraphs[0].add_run()
    a.text, a.font.bold, b.text = "Status: ", True, "Fernwick is late"
    o, _, _ = go(tmp_path, prs, {"Status": "Status: on time"}, kind="pptx")
    assert looks(o.slides[0].shapes[0].text_frame.paragraphs[0]) == [("Status: ", True), ("on time", False)]


def test_a_tab_after_a_label_stays_a_tab(tmp_path):
    d = docx.Document()
    d.add_paragraph("Owner:\tFernwick")
    o, _, _ = go(tmp_path, d, {"Owner": "Owner: Orvana"})
    assert o.paragraphs[0].text == "Owner:\tOrvana" and count(o, "w:tab") == 1


# ── versions ────────────────────────────────────────────────────────────────────────────────

def test_paragraph_numbers_belong_to_one_version_of_the_sample(env):  # noqa: F811
    S, c, tmp = env
    from canongraph import slim
    from canongraph.templates import service as SV
    f = tmp / "v.md"
    f.write_text("# T\n\nPrice clause\nLegal wording must stay\n")
    SV.template_add(str(f))
    said = slim.read("@template:v", at="text")
    old = re.search(r'"version": "(\w+)"', said)[1]
    f.write_text("# T\n\nNew intro\nPrice clause\nLegal wording must stay\n")
    SV.template_add(str(f), replace=True)
    for spec in ({"fields": {"p:3": None}}, {"fields": {"p:3": None}, "version": old}):
        r = SV.template_fill("v", spec)
        assert "output" not in r and 'at="text"' in r["error"], r
    new = re.search(r'"version": "(\w+)"', slim.read("@template:v", at="text"))[1]
    r = SV.template_fill("v", {"fields": {"p:2": None}, "version": new})
    assert open(r["output"]).read() == "# T\n\nPrice clause\nLegal wording must stay\n"
    assert not c.get("/v1/outputs").json()["outputs"][1:]                 # a refusal records nothing


# ── ordinary templates are not finished samples ─────────────────────────────────────────────

def test_controls_and_layout_fills_keep_the_files_own_properties(tmp_path):
    d = docx.Document()
    d.core_properties.title = "Board memo"
    d.add_paragraph("Standing legal wording.")
    d.element.body.insert(0, parse_xml(f'<w:sdt {W}><w:sdtPr><w:tag w:val="client"/></w:sdtPr><w:sdtContent><w:p><w:r><w:t>Client'
                                       "</w:t></w:r></w:p></w:sdtContent></w:sdt>"))
    d.save(tmp_path / "cc.docx")
    rep, _ = F.fill(str(tmp_path / "cc.docx"), "docx", {"fields": {"client": "Orvana"}}, str(tmp_path / "o.docx"))
    assert docx.Document(tmp_path / "o.docx").core_properties.title == "Board memo"
    assert not rep["left_as_in_template"] and "cannot_change" not in rep
    prs = Presentation()
    prs.core_properties.title = "House style"
    prs.slides.add_slide(prs.slide_layouts[0]).shapes.title.text = "House cover"
    prs.save(tmp_path / "c.pptx")
    rep, _ = F.fill(str(tmp_path / "c.pptx"), "pptx", {"slides": [{"layout": 1, "title": "T", "body": "B"}]}, str(tmp_path / "o.pptx"))
    assert Presentation(tmp_path / "o.pptx").core_properties.title == "House style"
    assert not rep["left_as_in_template"]


def test_paragraph_numbers_on_a_template_with_fields_report_but_do_not_strip(tmp_path):
    d = noted()
    d.add_paragraph("{{field}}")
    _, rep, out = go(tmp_path, d, {"other": "new"})
    assert in_file(out, "Fern Wick") and in_file(out, "overpaying")
    assert "Fern Wick" in cannot(rep) and "comment" in cannot(rep)


def test_more_than_25_kept_paragraphs_say_how_many_more(tmp_path):
    d = docx.Document()
    for i in range(40):
        d.add_paragraph(f"Fernwick line {i}")
    _, rep, _ = go(tmp_path, d, {"line 39": "x"})
    assert "39 paragraphs kept" in left(rep) and "and 14 more" in left(rep)


# ── quotes from a workbook, as read() shows them ────────────────────────────────────────────

def test_a_workbook_quote_as_read_shows_it_is_accepted_and_a_wrong_one_is_not(env):  # noqa: F811
    S, c, tmp = env
    from canongraph import slim
    from canongraph.templates import service as SV
    shown = slim.read("fees.xlsx", at="Fees!A3:C3")
    line = next(x for x in shown.split("\n") if x.startswith("A3: "))
    assert line == "A3: ERP hosting | B3: Keltrin Partners | C3: 61000"
    SV.template_samples()

    def ok(quote, loc="Fees!A3:C3", doc="fees.xlsx"):
        r = SV.template_fill("memo-two-page", {"fields": {"summary": {"text": "x", "cites": [{"doc": doc, "loc": loc, "quote": quote}]}}})
        return not any("quoted words" in w or "no place" in w for w in r["validation"].get("warnings", []))
    assert ok(line) and ok(line, "Fees!C3") and ok("C3: 61000") and ok("A2: Payroll processing\n" + line, "Fees!A2:C3")
    for bad in (line.replace("61000", "61001"), line.replace("61000", "6100"), line.replace("C3", "C2"), line + " | D3: 5",
                line + " and more"):
        assert not ok(bad), bad
    assert not ok(line, "Terms!A3:C3") and not ok(line, "Fees!A2:C2") and not ok(line, "p.1", "register.pdf")
    assert not ok(line, "note-a.md", "note-a.md")


# ── sources on the page, or not ─────────────────────────────────────────────────────────────

CITE = {"doc": "Orvana note", "loc": "p.1", "quote": "payroll moves"}


def test_a_deck_can_keep_its_sources_in_the_notes_only(tmp_path):
    prs = Presentation()
    prs.slides.add_slide(prs.slide_layouts[0]).shapes.title.text = "Fernwick"
    o, _, _ = go(tmp_path, prs, {"Fernwick": {"text": "Orvana", "cites": [CITE]}}, kind="pptx", source_marks=False)
    assert [s.shapes.title.text for s in o.slides] == ["Orvana"]
    notes = o.slides[0].notes_slide.notes_text_frame.text
    assert "Orvana note" in notes and "payroll moves" in notes and "[1]" not in notes
    prs = Presentation(tmp_path / "s.pptx")
    o, _, _ = go(tmp_path, prs, {"Fernwick": {"text": "Orvana", "cites": [CITE]}}, kind="pptx")
    assert o.slides[0].shapes.title.text == "Orvana [1]" and len(o.slides) == 2       # as before when it is not said


def test_a_documents_table_header_takes_no_mark(tmp_path):
    def with_table():
        d = docx.Document()
        d.add_paragraph("Fernwick")
        t = d.add_table(2, 2)
        for i, v in enumerate(["Item", "Fee", "Fernwick hosting", "12"]):
            t.cell(i // 2, i % 2).text = v
        d.add_paragraph("after")
        return d
    for edits, extra in (({"Item": {"text": "Service", "cites": [CITE]}, "12": {"text": "9", "cites": [CITE]}}, {}),):
        o, _, _ = go(tmp_path, with_table(), edits, source_marks=True, **extra)
        assert [c.text for c in o.tables[0].rows[0].cells] == ["Service", "Fee"]
        assert o.tables[0].cell(1, 1).text == "9 [1]"
        assert o.tables[0]._tbl.getnext().xpath("string(.)") == "Sources: [1]"
    spec = {"fields": {"table:0": {"rows": [["a", "b"]], "cites": [CITE]}}}
    rep, _ = F.fill(str(tmp_path / "s.docx"), "docx", {**spec, "source_marks": True}, str(tmp_path / "t.docx"))
    o = docx.Document(tmp_path / "t.docx")
    assert o.tables[0].cell(0, 0).text == "Item" and o.tables[0]._tbl.getnext().xpath("string(.)") == "Sources: [1]"
    rep, _ = F.fill(str(tmp_path / "s.docx"), "docx", spec, str(tmp_path / "t.docx"))
    assert "[1]" in docx.Document(tmp_path / "t.docx").tables[0].cell(0, 0).text     # an ordinary fill: as before
    rep, _ = F.fill(str(tmp_path / "s.docx"), "docx", {**spec, "source_marks": False}, str(tmp_path / "t.docx"))
    o = docx.Document(tmp_path / "t.docx")
    assert "[1]" not in o.element.body.xpath("string(.)") and "Orvana note" in o.element.body.xpath("string(.)")


# ── drafts of one job ───────────────────────────────────────────────────────────────────────

def test_drafts_of_one_job_are_one_row_and_jobs_of_different_days_are_two(env, monkeypatch):  # noqa: F811
    S, c, tmp = env
    import time as T
    from canongraph.templates import outputs as OUT, service as SV
    SV.template_samples()
    clock = [T.time()]
    monkeypatch.setattr(OUT, "now", lambda: T.strftime("%Y-%m-%dT%H:%M:%SZ", T.gmtime(clock[0])))

    def build(name="orvana-memo"):
        clock[0] += 60
        return SV.template_fill("memo-two-page", {"fields": {"summary": "x"}}, name=name)["file"]
    day1 = [build(), build(), build()]
    other = build("keltrin-memo")
    day1.append(build())
    clock[0] += 86400
    day2 = build()
    rows = c.get("/v1/outputs").json()
    assert [o["file"] for o in rows["outputs"]] == [day2, day1[3], other] and rows["count"] == 3
    assert [e["file"] for e in rows["outputs"][1]["earlier"]] == [day1[2], day1[1], day1[0]]
    assert all(e["exists"] for e in rows["outputs"][1]["earlier"]) and rows["outputs"][0]["earlier"] == []
    from canongraph.templates import rest as TR
    monkeypatch.setattr(TR, "_open_command", lambda p, r: ["/usr/bin/true"])
    assert c.post("/v1/outputs/open", json={"file": day1[0]}).status_code == 200         # an earlier one still opens


def test_a_file_with_only_things_that_cannot_change_needs_a_look(env):  # noqa: F811
    S, c, tmp = env
    from canongraph.templates import lookup as LU, service as SV, store as TS
    p = tmp / "d.pptx"
    stained_deck().save(p)
    SV.template_add(str(p))
    v = LU.version_of(TS.get("d"))
    r = SV.template_fill("d", {"fields": {"p:1": "Orvana", "p:2": "x"}, "version": v})
    assert r["validation"]["ok"] is True and r["validation"]["cannot_change"]
    o = c.get("/v1/outputs").json()["outputs"][0]
    assert o["valid"] is True and o["look"] is True


# ── the look-up ─────────────────────────────────────────────────────────────────────────────

def test_a_finished_decks_own_words_are_looked_up_not_its_old_subject(env):  # noqa: F811
    S, c, tmp = env
    S.ingest_document("status.md", "# Overall status\n\nOverall status is Green. The clinic went live on 12 October with 46 users.\n", source="status.md")
    S.ingest_document("budget.md", "Item, Budget (GBP), Spent (GBP), Forecast (GBP)\nTraining, 70000, 31000, 70000\n", source="budget.md")
    S.ingest_document("minutes.md", "# Decisions\n\nThe first go-live moves by four weeks.\n", source="minutes.md")
    prs = Presentation()

    def slide(title, *boxes, table=None):
        s = prs.slides.add_slide(prs.slide_layouts[5])
        s.shapes.title.text = title
        for i, t in enumerate((*boxes, "Fernwick Freight | Steering committee | May 2025")):
            s.shapes.add_textbox(0, Inches(2 + i), Inches(8), Inches(1)).text_frame.text = t
        if table:
            t = s.shapes.add_table(2, len(table), 0, Inches(5), Inches(8), Inches(1)).table
            for i, h in enumerate(table):
                t.cell(0, i).text = h
    prs.slides.add_slide(prs.slide_layouts[0]).shapes.title.text = "Fernwick Freight: warehouse rollout"
    slide("Rollout is two weeks late but inside budget", "Overall status: Amber", "Depot 1 went live on 3 March 2025")
    slide("Spend to date is NOK 4.2m of NOK 6.0m", table=["Item", "Budget (NOK m)", "Spent (NOK m)", "Forecast (NOK m)"])
    slide("Staff retention holds at 94%", "94%", "of warehouse staff stayed through the first go-live")
    slide("Decisions needed today", "Approve the move of Tromso go-live to 15 June 2025")
    prs.save(tmp / "steer.pptx")
    c.post("/v1/doc-templates", json={"path": str(tmp / "steer.pptx")})
    parts = c.post("/v1/doc-templates/look-up", json={"name": "steer"}).json()["parts"]
    assert [(p["place"], p["status"]) for p in parts] == [
        ("Slide 1", "skipped"), ("Slide 2", "found"), ("Slide 3", "found"), ("Slide 4", "none"), ("Slide 5", "found")]


def test_the_request_carries_what_was_not_found_as_hints_and_the_choice_of_marks(env):  # noqa: F811
    S, c, tmp = env
    c.post("/v1/doc-templates", json={"path": memo(tmp / "memo.docx")})
    look = c.post("/v1/doc-templates/look-up", json={"name": "memo"}).json()
    ids = {p["label"]: p["id"] for p in look["parts"]}

    def ask(**kw):
        return c.post("/v1/doc-templates/request", json={"name": "memo", "version": look["version"], **kw})
    t = ask(not_found=[ids["Warehouse automation"]], not_looked=[ids["Fernwick hosting memo"]]).json()["request"]
    hint = t.split("LOOK HARDER")[1].split("\n\n")[0]
    assert "Warehouse automation" in hint and "Fernwick hosting memo" in hint and "not a finding" in " ".join(hint.split())
    assert '"source_marks": true' in t and '"version"' in t and "cannot_change" in t
    assert '"source_marks": false' in ask(source_marks=False).json()["request"]
    assert "LOOK HARDER" not in ask().json()["request"]
    assert ask(not_found=["h:999"]).status_code == 409 and ask(source_marks="no").status_code == 400
    # a part left out is not one to look harder for
    t = ask(not_found=[ids["Warehouse automation"]], leave_out=[ids["Warehouse automation"]]).json()["request"]
    assert "LOOK HARDER" not in t


def test_a_request_too_long_to_hand_over_is_refused_early(env):  # noqa: F811
    S, c, tmp = env
    (tmp / "x.md").write_text("{{" + "a" * 320_000 + "}}\n\n{{b}}\n")
    c.post("/v1/doc-templates", json={"path": str(tmp / "x.md")})
    look = c.post("/v1/doc-templates/look-up", json={"name": "x"}).json()
    r = c.post("/v1/doc-templates/request", json={"name": "x", "version": look["version"], "leave_out": [look["parts"][0]["id"]]})
    assert r.status_code == 400 and r.json()["reason"] == "request_too_long"


def test_the_look_up_gives_way_to_a_person(env):  # noqa: F811
    from canongraph import bgpriority
    from canongraph.templates import lookup as LU
    assert LU.pool().submit(bgpriority.is_background).result() is True


def test_an_index_that_changed_under_the_look_up_is_asked_again():
    import sqlite3
    from canongraph.templates import lookup as LU

    class Store:
        asked = 0

        def fts_match(self, q):
            return "chunk_fts2", q

        def query(self, sql, params=()):
            Store.asked += 1
            if Store.asked == 1:
                raise sqlite3.OperationalError("database schema has changed")
            return [{"doc_id": "d", "source": "d", "page": None, "heading_path": None}]
    assert LU._find(Store(), LU.look_words("Payroll"))["doc_id"] == "d" and Store.asked == 2


def test_an_answer_for_a_project_that_was_closed_meanwhile_is_refused(env, monkeypatch):  # noqa: F811
    S, c, tmp = env
    from canongraph.templates import lookup as LU
    c.post("/v1/doc-templates", json={"path": memo(tmp / "memo.docx")})
    real, run = S._resolved, LU.run

    class Other:
        name = "another"

    def switched(*a):
        out = run(*a)
        monkeypatch.setattr(S, "_resolved", lambda *x, **k: Other)
        return out
    monkeypatch.setattr(LU, "run", switched)
    r = c.post("/v1/doc-templates/look-up", json={"name": "memo"})
    monkeypatch.setattr(S, "_resolved", real)
    assert r.status_code == 409 and r.json()["reason"] == "project_changed"


def test_the_listing_says_how_long_a_slide_title_may_be(tmp_path):
    """A real run needed a second build only because two titles were too long for their boxes."""
    prs = Presentation()
    for t in ("Short title", "Fernwick " * 12 + "title"):
        s = prs.slides.add_slide(prs.slide_layouts[5])
        s.shapes.title.text = t
    prs.save(tmp_path / "r.pptx")
    text = P.render("r", str(tmp_path / "r.pptx"), "pptx", 1, 4000)
    n = int(re.search(r"p:1 \[slide 1, title, room for about (\d+) characters\]", text)[1])
    long = re.search(r"p:2 \[slide 2, title, room for about (\d+) characters\]", text)
    assert int(long[1]) == len(("Fernwick " * 12 + "title"))            # never less than the sample itself has
    words = ("word " * 60)[:n].strip()
    rep, _ = F.fill(str(tmp_path / "r.pptx"), "pptx", {"fields": {"p:1": words}}, str(tmp_path / "o.pptx"))
    assert rep["overflow"] == []
    rep, _ = F.fill(str(tmp_path / "r.pptx"), "pptx", {"fields": {"p:1": words + " and quite a few words too many"}}, str(tmp_path / "o.pptx"))
    assert "characters fit" in rep["overflow"][0]


# ── round 3: pictures alone are not "Needs a look"; a slide added to a finished deck ────────

def picture_deck(descr="", series="Costs", title="Fernwick Freight plan"):
    from pptx.chart.data import CategoryChartData
    from pptx.enum.chart import XL_CHART_TYPE
    prs = Presentation()
    prs.core_properties.author = "Fern Wick"
    s = prs.slides.add_slide(prs.slide_layouts[5])
    s.shapes.title.text = title
    s.shapes.add_textbox(0, 0, Inches(4), Inches(1)).text_frame.text = "The plan of Fernwick for the depot"
    for i in range(3):
        s.shapes.add_picture(png(), 0, 0)._element.nvPicPr.cNvPr.set("descr", descr if not i else "")
    data = CategoryChartData()
    data.categories = ["Q1", "Q2"]
    data.add_series(series, (1, 2))
    s.shapes.add_chart(XL_CHART_TYPE.COLUMN_CLUSTERED, 0, 0, Inches(3), Inches(3), data)
    return prs


@pytest.mark.parametrize("descr,series,look", [
    ("", "Costs", False), ("Company logo", "Costs", False), ("Payroll team", "Costs", False),
    ("Fernwick HQ", "Costs", True), ("", "Fernwick costs", True)])
def test_a_picture_or_chart_alone_is_one_quiet_line_unless_it_names_the_old_subject(env, descr, series, look):  # noqa: F811
    S, c, tmp = env
    from canongraph.templates import lookup as LU, service as SV, store as TS
    picture_deck(descr, series).save(tmp / "d.pptx")
    SV.template_add(str(tmp / "d.pptx"))
    r = SV.template_fill("d", {"fields": {"p:1": "Payroll plan", "p:2": "The plan of Orvana"}, "version": LU.version_of(TS.get("d"))})
    said = " ".join(r["validation"]["cannot_change"])
    assert "picture" in said and "chart" in said                   # the AI app still names them
    o = c.get("/v1/outputs").json()["outputs"][0]
    assert (o["valid"], o["look"], o["kept_pictures"], o["kept_charts"]) == (True, look, 3, 1)


def test_an_old_name_the_project_also_has_or_that_cannot_be_checked_stays_quiet(tmp_path):
    for known, look in ((lambda w: False, 1), (lambda w: True, 0), (lambda w: None, 0), (None, 0)):
        picture_deck("Fernwick HQ").save(tmp_path / "s.pptx")
        rep, _ = F.fill(str(tmp_path / "s.pptx"), "pptx", {"fields": {"p:1": "Orvana", "p:2": "New"}}, str(tmp_path / "o.pptx"), known=known)
        assert rep["kept"] == {"pictures": 3, "charts": 1, "look": look}
    # a name still in the finished text may be the person's own firm: not told apart, so quiet
    rep, _ = F.fill(str(tmp_path / "s.pptx"), "pptx", {"fields": {"p:2": "New"}}, str(tmp_path / "o.pptx"), known=lambda w: False)
    assert rep["kept"]["look"] == 0


@pytest.mark.parametrize("spec", [{"fields": {"p:1": "Orvana"}}, {"version": "v"}])
def test_a_finished_deck_that_gets_a_new_slide_is_still_cleaned(tmp_path, spec):
    picture_deck().save(tmp_path / "s.pptx")
    slides = [{"layout": 1, "title": "T", "body": "B"}]
    F.fill(str(tmp_path / "s.pptx"), "pptx", {**spec, "slides": slides}, str(tmp_path / "o.pptx"))
    assert not in_file(tmp_path / "o.pptx", "Fern Wick") and len(Presentation(tmp_path / "o.pptx").slides) == 2
    F.fill(str(tmp_path / "s.pptx"), "pptx", {"slides": slides}, str(tmp_path / "o.pptx"))
    assert in_file(tmp_path / "o.pptx", "Fern Wick")               # layouts only, no version: as before


def test_the_version_alone_cleans_a_finished_memo_but_not_a_template_with_fields_or_controls(tmp_path):
    noted().save(tmp_path / "s.docx")
    rep, _ = F.fill(str(tmp_path / "s.docx"), "docx", {"version": "v"}, str(tmp_path / "o.docx"))
    assert not in_file(tmp_path / "o.docx", "Fern Wick") and not in_file(tmp_path / "o.docx", "overpaying")
    assert "Fernwick commented" in left(rep)
    d = noted()
    d.add_paragraph("{{field}}")
    d.save(tmp_path / "s.docx")
    rep, _ = F.fill(str(tmp_path / "s.docx"), "docx", {"fields": {"field": "x"}, "version": "v"}, str(tmp_path / "o.docx"))
    assert in_file(tmp_path / "o.docx", "Fern Wick") and "cannot_change" not in rep


# ── round 4: deleted and moved paragraph ends ───────────────────────────────────────────────

AT = 'w:id="9" w:author="Ann"'


def para(inner, mark="", style=""):
    look = (f'<w:pStyle w:val="{style}"/>' if style else "") + (f"<w:rPr><w:{mark} {AT}/></w:rPr>" if mark else "")
    return parse_xml(f"<w:p {W}>" + (f"<w:pPr>{look}</w:pPr>" if look else "") + inner + "</w:p>")


def run_(t):
    return f'<w:r><w:t xml:space="preserve">{t}</w:t></w:r>'


def body_of(*els):
    d = docx.Document()
    for e in els:
        d.element.body.insert(len(d.element.body) - 1, e)
    return d


def test_a_deleted_paragraph_end_makes_one_paragraph_with_one_number(tmp_path):
    def three():
        return body_of(para(run_("Old one "), "del"), para(run_("Following text")), para(run_("tail")))
    three().save(tmp_path / "x.docx")
    assert [(u.n, u.text) for u in P.listing(str(tmp_path / "x.docx"), "docx")] == [(1, "Old one Following text"), (2, "tail")]
    for value, want in ((["First line", "Second line"], ["First line", "Second line", "tail"]), ("New line.", ["New line.", "tail"]),
                        (None, ["tail"])):
        o, rep, _ = go(tmp_path, three(), {"Old one": value})
        assert texts(o) == want and any("tracked change" in n for n in rep["notes"])
    # three in a row, marks of other things between them, and a table after a deleted end
    mark = parse_xml(f'<w:bookmarkStart {W} w:id="4" w:name="q"/>')
    d = body_of(para(run_("a "), "del"), mark, para(run_("b "), "del"), para(run_("c") + '<w:bookmarkEnd w:id="4"/>'),
                para(run_("before the table"), "del"))
    d.add_table(1, 1).cell(0, 0).text = "cell"
    d.add_paragraph("end")
    o, _, _ = go(tmp_path, d, {"end": "End"})
    assert texts(o) == ["a b c", "before the table", "End"]
    assert (count(o, "w:bookmarkStart"), count(o, "w:bookmarkEnd")) == (1, 1)


def test_a_moved_paragraph_leaves_nothing_where_it_was(tmp_path):
    def moved(after=None):
        d = body_of(para(run_("A")), para(f'<w:moveFromRangeStart w:id="1" w:name="m" w:author="Ann"/><w:moveFrom {AT}>{run_("Moved words")}'
                                          '</w:moveFrom><w:moveFromRangeEnd w:id="1"/>', "moveFrom", "ListBullet"))
        if after:
            d.add_table(1, 1).cell(0, 0).text = "cell"
        for e in (para(run_("B")), para(f'<w:moveTo {AT}>{run_("Moved words")}</w:moveTo>', "moveTo"), para(run_("C"))):
            d.element.body.insert(len(d.element.body) - 1, e)
        return d
    for table in (False, True):
        o, _, _ = go(tmp_path, moved(table), {"A": "A2"})
        assert texts(o) == ["A2", "B", "Moved words", "C"]
        assert all(p.style.name == "Normal" for p in o.paragraphs)


# ── round 4: which sheet a quote is from ────────────────────────────────────────────────────

@pytest.fixture()
def asks(env):  # noqa: F811
    S, _c, tmp = env
    from canongraph.templates import service as SV

    def make(name, sheets):
        wb = openpyxl.Workbook()
        wb.remove(wb.active)
        for title, held in sheets.items():
            ws = wb.create_sheet(title)
            for at, v in held.items():
                ws[at] = v
        wb.save(tmp / name)
        assert not S.ingest_file(str(tmp / name)).get("error")
        return lambda loc, quote: SV._Checker(S._store())({"doc": name, "loc": loc, "quote": quote})
    return make


def test_a_quote_is_checked_on_the_sheet_it_names(asks):
    q = asks("bk.xlsx", {"Fees": {"A5": "Total", "B5": 500}, "Fees (old)": {"A5": "Total", "B5": 999, "A9": "Only old", "B9": 77}})
    assert q("Fees!B5", "A5: Total | B5: 500") is None and q("Fees (old)!B5", "A5: Total | B5: 999") is None
    assert q("fees!B5", "B5: 500") is None and q("Fees", "B5: 500") is None and q("Fees (old)", "B5: 999") is None
    for loc, quote in (("Fees!B5", "A5: Total | B5: 999"), ("Fees!B9", "A9: Only old | B9: 77"), ("Fees (old)!B5", "B5: 500"),
                       ("Fees", "B5: 999"), ("Costs!B5", "B5: 500")):
        assert q(loc, quote), (loc, quote)


def test_a_sheet_whose_own_name_ends_in_rows_is_a_sheet_of_its_own(asks):
    q = asks("rows.xlsx", {"Fees": {"B5": 500}, "Fees (rows 1-200)": {"B5": 999, "B9": 77}})
    assert q("Fees!B5", "B5: 500") is None and q("Fees (rows 1-200)!B5", "B5: 999") is None
    assert q("Fees!B5", "B5: 999") and q("Fees!B9", "B9: 77") and q("Fees (rows 1-200)!B5", "B5: 500")


def test_a_cell_with_no_sheet_needs_one_sheet_only(asks):
    q = asks("two.xlsx", {"Fees": {"B5": 500, "B6": 7, "B7": 1}, "Old": {"B5": 999, "B7": 1, "C1": 3}})
    assert q("B6", "B6: 7") is None and q("", "C1: 3") is None
    for loc, quote in (("B5", "B5: 500"), ("B5", "B5: 999"), ("", "B5: 500"), ("B7", "B7: 1")):
        assert "sheet" in q(loc, quote) and "(Fees, Old)" in q(loc, quote), (loc, quote)
    assert q("B6", "B6: 8")


def test_a_cell_quote_is_whole_values_never_part_of_a_number(asks):
    q = asks("n.xlsx", {"Fees": {"A5": "Total", "B5": 123456, "C5": "Q4: strong growth"}})
    assert q("Fees!B5", "B5: 123456") is None and q("Fees!B5", '\u201cB5: 123456\u201d') is None and q("Fees!C5", "Q4: strong growth") is None
    assert q("", "Q4: strong growth") is None and q("", "Q4: strong")
    for quote in ("B5: 1", "b5: 1", "A5: Total | B5: 1", "Total | B5: 1", "B5: 123", "A5: Tot"):
        assert q("Fees!B5", quote), quote


def test_a_cell_quote_in_a_text_document_is_whole_too(env):  # noqa: F811
    S, _c, tmp = env
    from canongraph.templates import service as SV
    (tmp / "cells.txt").write_text("Copied cells\nA5: Total | B5: 123456\nB6: 7.5 and more words\n")
    assert not S.ingest_file(str(tmp / "cells.txt")).get("error")
    q = lambda quote: SV._Checker(S._store())({"doc": "cells.txt", "loc": "", "quote": quote})  # noqa: E731
    assert q("A5: Total | B5: 123456") is None and q("B6: 7.5 and more") is None
    assert q("B5: 1") and q("B6: 7") and q("A5: Total | B5: 1234")


def test_sheet_names_with_quotes_brackets_accents_and_other_case(asks):
    names = ["Jan's fees", "Fees [EUR]", "Coûts été", "Costs (2024-12)", "A!B"]
    names[1] = "Fees {EUR}"                               # Excel does not allow square brackets in a sheet's name
    q = asks("names.xlsx", {n: {"B5": 100 + i} for i, n in enumerate(names)})
    import unicodedata
    for i, n in enumerate(x for x in names):
        spelled = (n, n.upper(), "'" + n.replace("'", "''") + "'", unicodedata.normalize("NFD", n))
        for s in spelled:
            assert q(f"{s}!B5", f"B5: {100 + i}") is None, s
            assert q(f"{s}!B5", f"B5: {101 + i}"), s


# ── round 4: the rest ───────────────────────────────────────────────────────────────────────

def test_a_workbook_filled_without_the_version_says_leftovers_were_not_checked(tmp_path):
    src, out = stained_book(tmp_path / "wb.xlsx"), str(tmp_path / "o.xlsx")
    rep, _ = F.fill(src, "xlsx", {"fields": {"Summary!B2": 9}}, out)
    assert rep["ok"] and "not checked" in rep["left_as_in_template"][0] and '"version"' in left(rep) and 'at="text"' in left(rep)
    assert "cannot_change" not in rep and in_file(out, "Fernwick model")          # the file itself is as before
    rep, _ = F.fill(src, "xlsx", {"fields": {"Summary!B2": 9}, "version": "v"}, out)
    assert "not checked" not in left(rep)
    wb = openpyxl.load_workbook(src)
    wb["Summary"]["C9"] = "{{client}}"
    wb.save(src)
    rep, _ = F.fill(src, "xlsx", {"fields": {"client": "Orvana", "Summary!B2": 9}}, out)
    assert "not checked" not in left(rep)


def test_the_comment_boxes_of_a_sheet_go_with_the_comments(tmp_path):
    src, out = stained_book(tmp_path / "wb.xlsx"), str(tmp_path / "o.xlsx")
    assert any("vml" in n.lower() for n in zipfile.ZipFile(src).namelist())
    F.fill(src, "xlsx", {"fields": {"Summary!B2": 9}, "version": "v"}, out)
    assert not [n for n in zipfile.ZipFile(out).namelist() if "vml" in n.lower() or "comment" in n.lower()]
    assert not in_file(out, "legacyDrawing") and not in_file(out, "vmlDrawing1")


def bare_deck():
    """Cells and boxes that hold only what the file format asks for."""
    from pptx.oxml.ns import qn as pq
    prs = Presentation()
    s = prs.slides.add_slide(prs.slide_layouts[5])
    s.shapes.title.text = "Fernwick title"
    frames = [s.shapes.add_table(1, 2, 0, 0, Inches(3), Inches(1)).table.cell(0, 0).text_frame,
              s.shapes.add_textbox(0, 0, Inches(3), Inches(1)).text_frame]
    for tf in frames:
        tf.paragraphs[0].add_line_break()
        tf.paragraphs[0].add_run().text = "Second line"
    cell = next(x for x in s.shapes if x.has_table).table.cell(0, 1)._tc
    cell.remove(cell.find(pq("a:txBody")))
    box = s.shapes.add_shape(1, 0, 0, Inches(1), Inches(1))._element
    box.remove(box.find(pq("p:txBody")))
    return prs


def test_measuring_a_deck_does_not_change_it(tmp_path):
    from canongraph.templates import looks as L
    bare_deck().save(tmp_path / "d.pptx")
    prs = Presentation(tmp_path / "d.pptx")
    xml = lambda: [etree.tostring(p._element) for s in prs.slides for p in (s, s.slide_layout, s.slide_layout.slide_master)]  # noqa: E731
    was = xml()
    P.of_deck(prs)
    F._too_full(prs)
    L.chrome_of(prs)
    for s in prs.slides:
        for sh in s.shapes:
            if sh.has_table:
                L.table_overflow(sh, s, prs, list(s.shapes))
            elif sh.has_text_frame and sh.name != "Rectangle 4":
                L.text_overflow(sh, s, prs)
    assert xml() == was


@pytest.mark.parametrize("fields", [{"p:1": "Orvana title"}, {}])
def test_a_filled_deck_keeps_the_parts_of_a_cell_in_order(tmp_path, fields):
    bare_deck().save(tmp_path / "d.pptx")
    F.fill(str(tmp_path / "d.pptx"), "pptx", {"fields": fields}, str(tmp_path / "o.pptx"))
    was, now = ([[c.tag.rsplit("}", 1)[-1] for c in x] for x in Presentation(tmp_path / f).slides[0]._element.iter() if x.tag.endswith(("}p", "}tc", "}sp"))]
                for f in ("d.pptx", "o.pptx"))
    assert was == now


def test_reading_a_word_file_does_not_change_it(tmp_path):
    noted().save(tmp_path / "s.docx")
    d = docx.Document(tmp_path / "s.docx")
    was = {str(p.partname): p.blob for p in d.part.package.iter_parts()}
    P.of_word(d)
    assert {str(p.partname): p.blob for p in d.part.package.iter_parts()} == was


@pytest.mark.parametrize("words,after,new,want", [
    ("the payroll ", "t", "See the payroll!", "See the payroll!"), ("the payroll ", "now", "See the payroll and go", "See the payroll and go"),
    (" the payroll", "now", "See (the payroll) now", "See (the payroll) now"), ("the payroll", " now", "See the payroll!", "See the payroll!")])
def test_the_space_at_a_links_end_follows_the_new_text(tmp_path, words, after, new, want):
    d = body_of(para(run_("See ") + f'<w:hyperlink w:anchor="x">{run_(words)}</w:hyperlink>' + run_(after)))
    o, _, _ = go(tmp_path, d, {"See": new})
    assert texts(o) == [want] and count(o, "w:hyperlink") == 1
    prs = Presentation()
    p = prs.slides.add_slide(prs.slide_layouts[6]).shapes.add_textbox(0, 0, Inches(3), Inches(1)).text_frame.paragraphs[0]
    for t in ("See ", words, after):
        p.add_run().text = t
    p.runs[1].hyperlink.address = "https://orvana.example/"
    o, _, _ = go(tmp_path, prs, {"See": new}, kind="pptx")
    assert o.slides[0].shapes[0].text_frame.text == want


def test_a_page_number_left_alone_on_its_line_is_said(tmp_path):
    d = docx.Document()
    field(d.add_paragraph("Fernwick page "), " PAGE ", "2")
    d.add_paragraph("tail")
    o, rep, _ = go(tmp_path, d, {"Fernwick": None})
    assert texts(o)[0].strip() == "2" and "p:1" in left(rep) and "\u201c2\u201d" in left(rep)
    _, rep, _ = go(tmp_path, d, {"Fernwick": "Orvana page 2"})
    assert "\u201c2\u201d" not in left(rep)


def test_excel_lists_prompts_and_names_and_word_choices_are_reported(tmp_path):
    from openpyxl.workbook.defined_name import DefinedName
    from openpyxl.worksheet.datavalidation import DataValidation
    wb = openpyxl.Workbook()
    ws = wb.active
    ws["A1"], ws["B1"], ws["A2"] = "Costs of Fernwick", 1, "Paid by Fernwick"
    dv = DataValidation(type="list", formula1='"Fernwick North,Two"', promptTitle="Fernwick site", prompt="Choose a depot")
    dv.add("B1")
    ws.add_data_validation(dv)
    wb.defined_names["FernwickFee"] = DefinedName("FernwickFee", attr_text="Sheet!$B$1")
    wb.save(tmp_path / "s.xlsx")
    spec = {"fields": {"Sheet!B1": 4, "Sheet!A1": "Costs", "Sheet!A2": "Paid"}, "version": "v"}
    for known, look in ((None, 0), (lambda w: False, 3)):
        rep, _ = F.fill(str(tmp_path / "s.xlsx"), "xlsx", spec, str(tmp_path / "o.xlsx"), known=known)
        for want in ("Fernwick North", "Fernwick site", "Choose a depot", "FernwickFee"):
            assert want in cannot(rep), want
        assert rep["kept"]["look"] == look
    choice = parse_xml(f'<w:sdt {W}><w:sdtPr><w:dropDownList><w:listItem w:displayText="Fernwick North" w:value="1"/>'
                       '<w:listItem w:value="Harbour site"/></w:dropDownList></w:sdtPr><w:sdtContent><w:p><w:r><w:t>pick</w:t></w:r></w:p>'
                       '</w:sdtContent></w:sdt>')
    _, rep, _ = go(tmp_path, body_of(choice, para(run_("tail"))), {"tail": "end"})
    assert "Fernwick North" in cannot(rep) and "Harbour site" in cannot(rep)
