"""An output says what is wrong with it: fields left anywhere in the file, sample content that
stayed, citations that do not check out. Invented data only."""
import json

import pytest

pytest.importorskip("pptx")
pytest.importorskip("docx")
pytest.importorskip("openpyxl")

from canongraph.templates import fill as FILL, structure as ST  # noqa: E402


def _fill(path, kind, spec, tmp_path, name="out", check=None):
    ext = {"pptx": "pptx", "docx": "docx", "xlsx": "xlsx", "text": "txt"}[kind]
    out = str(tmp_path / f"{name}.{ext}")
    rep, book = FILL.fill(path, kind, spec, out, check)
    return out, rep, book


def _memo(tmp_path):
    import docx
    from docx.oxml import parse_xml
    from docx.oxml.ns import nsdecls
    from docx.shared import Inches
    d = docx.Document()
    sec = d.sections[0]
    sec.different_first_page_header_footer = True
    d.settings.odd_and_even_pages_header_footer = True
    sec.first_page_header.paragraphs[0].text = "Larch | {{first_head}}"
    sec.even_page_header.paragraphs[0].text = "{{even_head}}"
    sec.first_page_footer.add_table(1, 1, Inches(5)).cell(0, 0).text = "{{foot_cell}}"
    outer = d.add_table(2, 2)
    outer.cell(1, 1).add_table(1, 1).cell(0, 0).text = "{{nested}}"
    body = d.element.body
    for xml in (
        '<w:p %s xmlns:v="urn:schemas-microsoft-com:vml"><w:r><w:pict><v:shape><v:textbox><w:txbxContent><w:p><w:r>'
        '<w:t>Note: {{boxed}}</w:t></w:r></w:p></w:txbxContent></v:textbox></v:shape></w:pict></w:r></w:p>',
        '<w:sdt %s><w:sdtContent><w:p><w:r><w:t>{{untagged}}</w:t></w:r></w:p></w:sdtContent></w:sdt>',
        '<w:p %s><w:hyperlink w:anchor="x"><w:r><w:t>{{linked}}</w:t></w:r></w:hyperlink></w:p>'):
        body.insert(len(body) - 1, parse_xml(xml % nsdecls("w")))
    p = str(tmp_path / "memo.docx")
    d.save(p)
    return p


MEMO_KEYS = ["first_head", "even_head", "foot_cell", "nested", "boxed", "untagged", "linked"]


def test_memo_fields_everywhere_are_listed_filled_and_reported(tmp_path):
    from canongraph.templates.parts import scan_tokens
    p = _memo(tmp_path)
    assert set(MEMO_KEYS) <= set(ST.read_structure(p)["tokens"])
    out, rep, _ = _fill(p, "docx", {"fields": {}}, tmp_path, "empty")
    assert {"{{%s}}" % k for k in MEMO_KEYS} <= set(rep["unfilled"]) and not rep["ok"]
    out, rep, _ = _fill(p, "docx", {"fields": {k: "v-" + k for k in MEMO_KEYS}}, tmp_path)
    assert rep["ok"], rep
    assert scan_tokens(out, "docx") == [] and rep["unused_keys"] == []


def _deck(tmp_path):
    from pptx import Presentation
    from pptx.chart.data import CategoryChartData
    from pptx.enum.chart import XL_CHART_TYPE
    from pptx.util import Inches
    prs = Presentation()
    s = prs.slides.add_slide(prs.slide_layouts[5])
    s.shapes.title.text = "Spend"
    cd = CategoryChartData()
    cd.categories = ["Q1", "Q2"]
    cd.add_series("Spend", (11, 22))
    gf = s.shapes.add_chart(XL_CHART_TYPE.COLUMN_CLUSTERED, Inches(1), Inches(2), Inches(5), Inches(4), cd)
    gf.name = "Spend chart"
    gf.chart.has_title = True
    gf.chart.chart_title.text_frame.text = "{{chart_title}}"
    g = s.shapes.add_group_shape()
    g.shapes.add_shape(1, Inches(7), Inches(2), Inches(2), Inches(1)).text_frame.text = "{{kpi_1}}"
    t = s.shapes.add_table(2, 2, Inches(7), Inches(4), Inches(4), Inches(1))
    t.name = "side table"
    t.table.cell(1, 0).text = "sample"
    mbox = prs.slide_master.shapes
    from pptx.oxml import parse_xml
    from pptx.oxml.ns import nsdecls
    mbox._spTree.append(parse_xml(
        '<p:sp %s><p:nvSpPr><p:cNvPr id="90" name="brand"/><p:cNvSpPr txBox="1"/><p:nvPr/></p:nvSpPr><p:spPr/>'
        '<p:txBody><a:bodyPr/><a:p><a:r><a:t>{{master_line}}</a:t></a:r></a:p></p:txBody></p:sp>'
        % nsdecls("p", "a")))
    p = str(tmp_path / "deck.pptx")
    prs.save(p)
    return p


def test_deck_tiles_chart_titles_and_master_text_and_what_stays(tmp_path):
    from canongraph.templates.parts import scan_tokens
    p = _deck(tmp_path)
    assert {"kpi_1", "chart_title", "master_line"} <= set(ST.read_structure(p)["tokens"])
    out, rep, _ = _fill(p, "pptx", {"fields": {}}, tmp_path, "empty")
    assert {"{{kpi_1}}", "{{chart_title}}", "{{master_line}}"} <= set(rep["unfilled"])
    out, rep, _ = _fill(p, "pptx", {"fields": {"kpi_1": "12%", "chart_title": "Spend fell", "master_line": "Larch"}},
                        tmp_path)
    assert rep["ok"] and scan_tokens(out, "pptx") == [], rep
    left = " | ".join(rep["left_as_in_template"])
    assert "chart 'Spend chart'" in left and "table 'side table'" in left


def test_workbook_reports_header_tokens_charts_and_inputs_not_set(tmp_path):
    import openpyxl
    from openpyxl.chart import BarChart, Reference
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "Inputs"
    ws["A1"], ws["B1"], ws["B2"] = "Revenue", 1000, 0.4
    ws.oddHeader.left.text = "{{client}}"
    ch = BarChart()
    ch.add_data(Reference(ws, min_col=2, min_row=1, max_row=2))
    ws.add_chart(ch, "E2")
    p = str(tmp_path / "m.xlsx")
    wb.save(p)
    assert "client" in ST.read_structure(p)["tokens"]
    out, rep, _ = _fill(p, "xlsx", {"fields": {}}, tmp_path, "empty")
    assert "{{client}}" in rep["unfilled"]
    out, rep, _ = _fill(p, "xlsx", {"fields": {"client": "Larch & Co", "Inputs!B1": 5}}, tmp_path)
    assert rep["ok"], rep
    left = " | ".join(rep["left_as_in_template"])
    assert "chart" in left and "B2=0.4" in left and "B1=" not in left
    assert "Larch && Co" == openpyxl.load_workbook(out)["Inputs"].oddHeader.left.text.replace("Larch & Co", "Larch && Co")


def _check(c):
    q = c.get("quote")
    return "the quoted words are not in the document text" if q and "nine million" in q else None


def _text(tmp_path, body="{{a}}\n{{b}}\n"):
    p = tmp_path / "t.md"
    p.write_text(body)
    return str(p)


def test_every_quote_is_checked_and_a_bad_one_is_not_ok(tmp_path):
    spec = {"fields": {"a": {"text": "x", "cites": ["fees.md · p.1"]},
                       "b": {"text": "y", "cites": [{"doc": "fees.md", "loc": "p.1", "quote": "nine million"}]}}}
    out, rep, book = _fill(_text(tmp_path), "text", spec, tmp_path, check=_check)
    assert not rep["ok"] and "citation" in rep["reason"] and any("not in the document" in w for w in rep["warnings"])
    assert book.items[0]["quote"] == "" and "nine million" not in open(out).read()


@pytest.mark.parametrize("text, quote, ok", [
    ("Hosting costs $893,000 in FY26", "$398,000 in FY26", False),
    ("Hosting costs $398k in FY26", "$398,000 in FY26", True),
    ("Hosting is 0.4m", "costs $398,000", True),
    ("Hosting is about $400,000", "costs $398,000", True),
    ("Hosting is 398,000", "Hosting ($000) 398", True),
    ("Margin is 3.5%", "margin of 0.035", True),
    ("The contract ends on 30 June 2027 (Q2, FY27)", "ends in mid 2027", True),
    ("Payroll is $104,900", "payroll of $96,200", False),
])
def test_a_cited_figure_must_be_in_its_quote(tmp_path, text, quote, ok):
    spec = {"fields": {"a": {"text": text, "cites": [{"doc": "f.md", "quote": quote}]}, "b": "z"}}
    _, rep, _ = _fill(_text(tmp_path), "text", spec, tmp_path, check=_check)
    # a figure may be worked out from cited inputs: listed to be looked at, never a failure
    assert rep["ok"] and bool(rep["figures_not_in_quote"]) is not ok, rep


def test_a_cited_table_cell_is_checked_too(built, tmp_path):
    spec = {"fields": {"table:budget_table": {"rows": [["Hosting", {"value": 893000, "cites": [
        {"doc": "f.md", "quote": "$398,000"}]}, "1"]]}}}
    _, rep, _ = _fill(built["project-update-deck"], "pptx", spec, tmp_path, check=_check)
    assert any("893" in w and "quote" in w for w in rep["figures_not_in_quote"]), rep
    assert "citation" not in rep["reason"] and "other problems" not in rep["reason"]


@pytest.fixture()
def built(tmp_path):
    from canongraph.templates import samples
    return samples.build_all(str(tmp_path / "samples"))


def test_a_stopped_formula_check_says_so(tmp_path):
    import openpyxl
    wb = openpyxl.Workbook()
    ws = wb.active
    for i in range(1, 4101):
        ws.cell(i, 1, "=1+1")
    ws["B1"] = "{{client}}"
    p = str(tmp_path / "big.xlsx")
    wb.save(p)
    _, rep, _ = _fill(p, "xlsx", {"fields": {"client": "a"}}, tmp_path)
    assert not rep["ok"] and any("first 4,000 formulas" in w for w in rep["warnings"])


def test_rows_sent_to_a_new_slide_are_reported_not_dropped(built, tmp_path):
    spec = {"slides": [{"layout": "Title and Content", "title": "Detail", "body": {"rows": [["a", "b"]]}}]}
    _, rep, _ = _fill(built["project-update-deck"], "pptx", spec, tmp_path)
    assert any("table cannot be added" in u for u in rep["unfilled"])
    assert not any(f.endswith(": body") for f in rep["filled"]) and not rep["ok"]


def test_more_than_60_fields_says_how_many_more(tmp_path):
    p = _text(tmp_path, "".join("{{f%03d}}\n" % i for i in range(70)))
    st = ST.read_structure(p)
    out = ST.render_compact({"name": "t"}, st)
    assert "10 more" in out and "f069" not in out
    assert "f069" in ST.render_compact({"name": "t"}, st, at="tokens")


def test_an_html_template_fills_fields_with_values_escaped(tmp_path):
    from canongraph.templates import store as TS
    assert TS.kind_of("page.html") == "text" and TS.kind_of("page.htm") == "text"
    p = tmp_path / "page.html"
    p.write_text('<html><body>\n<h1>{{title}}</h1>\n<a title="{{tip}}" href="{{link}}">x</a>\n<ul>\n{{points}}\n</ul>\n'
                 '<script>var a = "{{code}}";</script>\n<p>{{left}}</p>\n<div title={{bare}}></div>\n</body></html>\n')
    out = str(tmp_path / "out.html")
    rep, _ = FILL.fill(str(p), "text", {"fields": {
        "bare": "a onclick=x", "title": "<b>Costs & fees</b>", "tip": 'say "hi"', "link": "javascript:alert(1)", "code": "x",
        "points": {"bullets": ["a<b", {"text": "c", "cites": ["f<1>.md · p.1"]}]}}}, out)
    got = open(out).read()
    assert "<h1>&lt;b&gt;Costs &amp; fees&lt;/b&gt;</h1>" in got
    assert 'title="{{tip}}"' in got and "{{tip}}" in rep["unfilled"]          # nothing inside a tag is filled
    assert "<li>a&lt;b</li>" in got and "<li>c [1]</li>" in got
    assert "f&lt;1&gt;.md" in got and got.index("Sources") < got.index("</body>")
    assert "onclick" not in got and "javascript:" not in got and 'var a = "{{code}}"' in got
    assert {"{{left}}", "{{link}}", "{{code}}"} <= set(rep["unfilled"]) and not rep["ok"]
    assert any("not filled" in w for w in rep["warnings"])


@pytest.mark.parametrize("page", [
    '<a href="{{x}}">a</a>', '<a href="\n{{x}}">a</a>', '<a\n href="\n{{x}}">a</a>', '<iframe srcdoc="{{x}}"></iframe>',
    '<object data="{{x}}"></object>', '<button formaction="{{x}}">b</button>', '<svg><a xlink:href="{{x}}">s</a></svg>',
    '<button onclick="\n go(\'{{x}}\')">b</button>', '<img alt="{{x}}">', '<div title={{x}}></div>', '<div {{x}}></div>',
    '<a title="a>b" href="{{x}}">a</a>', '<a ="\'" href="{{x}}">a</a>', '<div title="{{x}}', '<script>\nvar a = `\n{{x}}\n`;\n</script>', '<SCRIPT >go("{{x}}")</SCRIPT >', '<script>{{x}}',
    '<script><!--<script></script>{{x}}</script>', '<style>a { {{x}} }</style>', '<!-- {{x}} -->', '<!-- a --!>\n<a b="{{x}}">',
    '<template><p>{{x}}</p></template>', '<![CDATA[ > {{x}} ]]>',
])
def test_an_html_value_goes_only_between_tags(tmp_path, page):
    p = tmp_path / "page.html"
    p.write_text(page)
    for value in ("javascript:alert(1)", {"bullets": ["alert(8)"]}):
        rep, _ = FILL.fill(str(p), "text", {"fields": {"x": value}}, str(tmp_path / "out.html"), None)
        assert open(tmp_path / "out.html").read() == page and not rep["ok"], rep


def test_html_text_after_tags_comments_and_scripts_is_filled(tmp_path):
    p = tmp_path / "page.html"
    p.write_text('<!DOCTYPE html><title>{{x}}</title><!-- </body> --><style>p{}</style><script>var a = "</body>";</script>\n'
                 '<body><a href="/a>b">{{x}}</a> 1 < 2 and {{x}}\n<template><i></i></template><br/>{{x}}</body>')
    out = tmp_path / "out.html"
    rep, _ = FILL.fill(str(p), "text", {"fields": {"x": {"text": "a<b", "cites": ["d.md · p.1"]}}}, str(out), None)
    got = out.read_text()
    assert rep["ok"] and got.count("a&lt;b [1]") == 4 and "{{" not in got, rep
    assert 'var a = "</body>";' in got and got.index("<h2>Sources</h2>") > got.index("<br/>")


@pytest.mark.parametrize("text, quote", [
    ("Savings of 20%", "saves 24%"), ("100% complete", "55% complete"), ("$10m fee", "fee of $14.9m"),
    ("$500k", "$540,000"), ("$1,000,000", "1,400,000"), ("50 sites", "51 sites"), ("$398m", "398 vendors"),
    ("$398", "398,000"),
])
def test_a_wrong_figure_is_listed(text, quote):
    assert FILL.figures_not_in(text, quote), (text, quote)


@pytest.mark.parametrize("text, quote", [
    ("398", "$398,000"), ("$398 (in $000)", "$398,000"), ("12 vendors", "twelve vendors"),
    ("By June 30, 2026 fees reach $398k", "fees reach $398,000"), ("clause 14.2 sets $398k", "fee $398,000"),
    ("24 months", "two years"), ("0.4", "40%"), ("40%", "0.4"), ("€1.234,56", "€1.234,56"),
    ("EUR 1,234.56", "EUR 1.234,56"), ("398 000", "398,000"), ("398,000", "398 000"), ("12. Payroll moves", "x"),
    ("Phase 10 costs $2m", "costs $2,000,000"), ("$1.2-1.5m", "between $1.2 million and $1.5 million"),
    ("150 bps", "1.5%"), ("ISO 27001 certified, $5m", "$5 million"), ("33%", "one third"),
    ("33%", "33.3 per cent"), ("$2.5MM", "$2.5M"), ("12k", "12.4 thousand"), ("Rs 1,23,456", "1,23,456"),
    ("2.5 tn", "2.5 trillion"), ("$1'234", "$1'234"), ("65%", "0.65"), ("$0.40m", "398,000"),
])
def test_a_figure_said_another_way_is_not_listed(text, quote):
    assert not FILL.figures_not_in(text, quote), (text, quote)


def test_the_reply_lists_figures_not_in_their_quote_apart_from_faults():
    from canongraph.templates.service import _compact_report
    rep = FILL.Report().as_dict(FILL.Book())
    rep["figures_not_in_quote"] = ["893000 is not in the quote cited for it"]
    out = _compact_report(rep)
    assert out["ok"] and out["figures_not_in_quote"] and "warnings" not in out
