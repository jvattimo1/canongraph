"""cg68 templates library: store, structure reading per format, the fill engine (round trips),
overflow, the formula checker, template content types. Fictional data only."""
import json
import os
import shutil
import zipfile

import pytest

pytest.importorskip("pptx")
pytest.importorskip("docx")
pytest.importorskip("openpyxl")

from canongraph.templates import calc, fill as FILL, samples, service as SV, store as TS, structure as ST  # noqa: E402


@pytest.fixture()
def home(tmp_path, monkeypatch):
    monkeypatch.setenv("CANONGRAPH_HOME", str(tmp_path / "home"))
    SV.use_ctx(SV.Ctx())                                                   # no memory: no citation checks
    yield tmp_path
    SV.use_ctx(None)


@pytest.fixture()
def built(tmp_path):
    return samples.build_all(str(tmp_path / "samples"))


# ── store ───────────────────────────────────────────────────────────────────────────────────

def test_store_add_list_show_remove(home, built):
    r = SV.template_add(built["memo-two-page"], name="Board Memo", description="2 pages", tags="memo, writing")
    assert r["added"]["name"] == "board-memo" and r["added"]["kind"] == "docx"
    assert "summary" in r["fields"]
    assert os.path.isfile(os.path.join(TS.root(), "files", "board-memo.docx"))
    assert os.path.isfile(os.path.join(TS.root(), "index.json"))
    assert SV.template_list()["count"] == 1
    assert SV.template_list(tag="memo")["count"] == 1 and SV.template_list(tag="deck")["count"] == 0
    assert SV.template_list(kind="xlsx")["count"] == 0
    assert "error" in SV.template_add(built["memo-two-page"], name="board-memo")      # no silent overwrite
    assert "added" in SV.template_add(built["memo-two-page"], name="board-memo", replace=True)
    assert "memo" in SV.template_show("board-memo")
    assert SV.template_remove("board-memo") == {"removed": "board-memo"}
    assert not os.path.exists(os.path.join(TS.root(), "files", "board-memo.docx"))
    assert "error" in SV.template_remove("board-memo")
    assert "no template" in SV.template_show("board-memo")


def test_store_refuses_bad_input(home, tmp_path):
    bad = tmp_path / "x.docx"
    bad.write_bytes(b"not a zip")
    assert "cannot read" in SV.template_add(str(bad))["error"]
    assert not os.listdir(os.path.join(TS.root(), "files"))                      # no half-added file
    odd = tmp_path / "x.exe"
    odd.write_bytes(b"x")
    assert "unsupported" in SV.template_add(str(odd))["error"]
    assert "no such file" in SV.template_add(str(tmp_path / "missing.pptx"))["error"]
    ok = tmp_path / "t.txt"
    ok.write_text("Hi {{name}}")
    r = SV.template_add(str(ok), name="../../etc/passwd")                         # a name is a slug, never a path
    assert r["added"]["name"] == "etc-passwd"
    assert os.path.isfile(os.path.join(TS.root(), "files", "etc-passwd.txt"))


def test_the_templates_live_outside_any_memory(home, built):
    SV.template_add(built["memo-two-page"])
    assert os.path.realpath(TS.root()).startswith(os.path.realpath(str(home / "home")))
    assert os.path.basename(TS.root()) == "templates"


# ── structure ───────────────────────────────────────────────────────────────────────────────

def test_structure_pptx(built):
    st = ST.read_structure(built["project-update-deck"])
    assert st["kind"] == "pptx" and len(st["slides"]) == 5
    lay = {l["name"]: l for l in st["layouts"]}
    assert "Title and Content" in lay
    ph = {p["name"]: p for p in lay["Title and Content"]["placeholders"]}
    assert ph["Title 1"]["type"] == "TITLE" and ph["Title 1"]["w_in"] > 5 and ph["Title 1"]["h_in"] > 0.5
    assert st["theme"]["fonts"]["major"] and st["theme"]["colors"]["accent1"]
    assert {"project_name", "status_summary", "risks", "planned"} <= set(st["tokens"])
    assert any(sh.get("table") for s in st["slides"] for sh in s["shapes"])
    txt = ST.render_compact({"name": "deck", "description": "d", "tags": []}, st, 3000)
    assert "Title and Content" in txt and "project_name" in txt
    assert len(ST.render_compact({"name": "d"}, st, 600)) <= 700


def test_structure_docx(built):
    st = ST.read_structure(built["memo-two-page"])
    assert st["kind"] == "docx"
    assert [h["text"] for h in st["headings"]][:2] == ["MEMORANDUM", "Summary"]
    assert st["content_controls"][0]["tag"] == "appendix_note"
    assert st["bookmarks"] == ["closing_line"]
    assert st["tables"][0]["header"] == ["Measure", "Value", "Source"]
    assert {"to", "summary", "findings"} <= set(st["tokens"]) and st["styles"]["Heading 1"] == 4


def test_structure_xlsx(built):
    st = ST.read_structure(built["savings-summary-model"])
    sh = {s["name"]: s for s in st["sheets"]}
    assert sh["Inputs"]["input_count"] == 4 and sh["Inputs"]["formula_count"] == 0
    assert sh["Summary"]["formula_count"] == 4
    assert {n["name"] for n in st["named_ranges"]} == {"Revenue", "CostBase", "TakeoutRate"}
    assert sh["Lines"]["tables"][0]["headers"] == ["Line", "Amount", "Note"]
    assert "company" in st["tokens"]


def test_structure_text(tmp_path):
    p = tmp_path / "m.md"
    p.write_text("# Memo\n\nTo: {{to}}\n\n## Summary\n{{summary}}\n\nDECISIONS:\n{{decisions}}\n{{to}}\n")
    st = ST.read_structure(str(p))
    assert st["tokens"] == ["to", "summary", "decisions"] and st["token_counts"]["to"] == 2
    assert [h["text"] for h in st["headings"]] == ["Memo", "Summary", "DECISIONS"]
    style = tmp_path / "style.txt"
    style.write_text("We write short. We cite sources. No adjectives.")
    st2 = ST.read_structure(str(style))
    assert st2["tokens"] == [] and "No adjectives" in ST.render_compact({"name": "s"}, st2)


# ── fill: pptx ──────────────────────────────────────────────────────────────────────────────

def _fill(path, kind, spec, tmp_path, name="out", ext=None, check=None):
    out = str(tmp_path / f"{name}.{ext or {'pptx': 'pptx', 'docx': 'docx', 'xlsx': 'xlsx', 'text': 'txt'}[kind]}")
    rep, book = FILL.fill(path, kind, spec, out, check)
    return out, rep, book


DECK_SPEC = {"fields": {
    "project_name": "Orvana transition", "period": "Q3", "owner": "Anna Ferro",
    "status_headline": "Payroll moves first", "milestones_headline": "Cutover is near",
    "risks_headline": "One fee is open", "budget_headline": "ERP runs over",
    "status_summary": {"text": "Payroll moves in month three.", "cites": ["call.vtt · 00:10"]},
    "milestones": {"bullets": ["Payroll cutover", "ERP review", "Close out"], "cites": ["fees.xlsx · Fees!B2"]},
    "risks": ["ERP hosting fee is open", "Keltrin staffing"],
    "table:budget_table": {"rows": [["Payroll", "42,000", "40,000"], ["ERP", "61,000", "65,000"],
                                    ["Other", 5, 6]], "cites": ["fees.xlsx · Fees!C3"]},
    "budget_summary": "ERP is over by 4,000."}}


def test_fill_pptx_roundtrip(built, tmp_path):
    from pptx import Presentation
    out, rep, book = _fill(built["project-update-deck"], "pptx", DECK_SPEC, tmp_path)
    assert rep["ok"] and rep["unfilled"] == [] and rep["unused_keys"] == []
    p = Presentation(out)
    tpl = Presentation(built["project-update-deck"])
    assert [s.slide_layout.name for s in p.slides][:5] == [s.slide_layout.name for s in tpl.slides]
    assert p.slide_width == tpl.slide_width
    texts = {s.shapes.title.text if s.shapes.title is not None else "": s for s in p.slides}
    assert "Orvana transition" in list(texts)[0] and "{{" not in "".join(
        sh.text_frame.text for s in p.slides for sh in s.shapes if sh.has_text_frame)
    ms = p.slides[2].placeholders[1].text_frame
    assert [pg.text for pg in ms.paragraphs][:2] == ["Payroll cutover", "ERP review"]
    assert ms.paragraphs[2].text.endswith("[2]")                                   # the field's cite on its last bullet
    tbl = [sh for sh in p.slides[4].shapes if sh.has_table][0].table
    assert [c.text for c in tbl.rows[0].cells] == ["Item [3]", "Planned", "Actual"]  # header kept, marked with the source
    assert [c.text for c in tbl.rows[3].cells] == ["Other", "5", "6"] and len(tbl.rows) == 4
    # citations: markers, speaker notes, a closing Sources slide
    assert "[1]" in p.slides[1].placeholders[1].text_frame.text
    assert "call.vtt · 00:10" in p.slides[1].notes_slide.notes_text_frame.text
    assert p.slides[-1].shapes.title.text == "Sources"
    assert "fees.xlsx · Fees!C3" in p.slides[-1].placeholders[1].text_frame.text
    assert rep["citations"] == 3


def test_fill_pptx_formatting_of_the_template_survives(built, tmp_path):
    from pptx import Presentation
    from pptx.util import Pt
    tpl = Presentation(built["project-update-deck"])
    tpl.slides[0].shapes.title.text_frame.paragraphs[0].runs[0].font.bold = True
    tpl.slides[0].shapes.title.text_frame.paragraphs[0].runs[0].font.size = Pt(31)
    p = str(tmp_path / "fmt.pptx")
    tpl.save(p)
    out, rep, _ = _fill(p, "pptx", DECK_SPEC, tmp_path)
    r = Presentation(out).slides[0].shapes.title.text_frame.paragraphs[0].runs[0]
    assert r.font.bold is True and r.font.size == Pt(31) and "Orvana" in r.text


def test_fill_pptx_split_runs_and_new_slides(built, tmp_path):
    from pptx import Presentation
    tpl = Presentation(built["project-update-deck"])
    para = tpl.slides[1].placeholders[1].text_frame.paragraphs[0]
    para.runs[0].text = "{{status"
    r2 = para.add_run()
    r2.text = "_summary}} tail"
    p = str(tmp_path / "split.pptx")
    tpl.save(p)
    spec = {"fields": {"status_summary": "OK"},
            "slides": [{"layout": "Title and Content", "title": "Extra", "body": ["one", "two"], "notes": "n"},
                       {"layout": "Title Only", "title": {"text": "Only", "cites": ["a.pdf · p.2"]}},
                       {"layout": "Nope"}, {"layout": "Title and Content", "placeholders": {"Ghost": "x"}}]}
    out, rep, _ = _fill(p, "pptx", spec, tmp_path)
    pr = Presentation(out)
    assert pr.slides[1].placeholders[1].text_frame.text == "OK tail"
    assert pr.slides[5].shapes.title.text == "Extra"
    assert [q.text for q in pr.slides[5].placeholders[1].text_frame.paragraphs] == ["one", "two"]
    assert pr.slides[5].notes_slide.notes_text_frame.text == "n"
    assert any("no layout" in w for w in rep["warnings"])
    assert "slide 8: Ghost" in rep["unused_keys"]
    assert any("left empty" in u for u in rep["unfilled"])                       # an empty placeholder is reported
    assert not rep["ok"]


def test_fill_pptx_overflow_is_detected(built, tmp_path):
    spec = {"fields": dict(DECK_SPEC["fields"], risks=["a long line of text about a risk " * 12] * 9)}
    out, rep, _ = _fill(built["project-update-deck"], "pptx", spec, tmp_path)
    assert rep["overflow"] and "Content Placeholder" in rep["overflow"][0] and not rep["ok"]
    ok_out, ok_rep, _ = _fill(built["project-update-deck"], "pptx", DECK_SPEC, tmp_path, name="ok")
    assert ok_rep["overflow"] == []


def test_fill_pptx_unfilled_and_unknown_keys(built, tmp_path):
    out, rep, _ = _fill(built["project-update-deck"], "pptx",
                        {"fields": {"project_name": "X", "nonsense": "y"}}, tmp_path)
    assert "{{status_summary}}" in rep["unfilled"] and "nonsense" in rep["unused_keys"] and not rep["ok"]


def test_fill_pptx_drop_template_slides(built, tmp_path):
    from pptx import Presentation
    spec = {"drop_template_slides": True, "fields": {},
            "slides": [{"layout": "Title Slide", "title": "Fresh", "placeholders": {"Subtitle 2": "sub"}}]}
    out, rep, _ = _fill(built["project-update-deck"], "pptx", spec, tmp_path)
    p = Presentation(out)
    assert len(p.slides) == 1 and p.slides[0].shapes.title.text == "Fresh" and rep["ok"]


def test_potx_fills_into_a_real_pptx(home, built, tmp_path):
    potx = str(tmp_path / "t.potx")
    with zipfile.ZipFile(built["project-update-deck"]) as zin, zipfile.ZipFile(potx, "w") as zout:
        for it in zin.infolist():
            data = zin.read(it.filename)
            if it.filename == "[Content_Types].xml":
                data = data.replace(b"presentationml.presentation.main+xml", b"presentationml.template.main+xml")
            zout.writestr(it, data)
    assert "added" in SV.template_add(potx, name="t")
    res = SV.template_fill("t", DECK_SPEC, out=str(tmp_path / "from_potx"))
    out = res["output"]
    assert out.endswith(".pptx")
    with zipfile.ZipFile(out) as z:
        ct = z.read("[Content_Types].xml").decode()
    assert "template.main" not in ct and "presentation.main+xml" in ct


# ── fill: docx ──────────────────────────────────────────────────────────────────────────────

MEMO_SPEC = {"fields": {
    "to": "Board", "from": "Joe", "date": "2026-10-26", "subject": "Payroll transition",
    "summary": {"text": "Payroll moves in month three.", "cites": ["call.vtt · 00:10"]},
    "findings": {"bullets": ["f1", "f2", "f3"], "cites": ["fees.xlsx · Fees!B2"]},
    "table:0": {"rows": [["Payroll fee", "42,000", "fees.xlsx"], ["ERP fee", "61,000", "fees.xlsx"],
                         ["Terms", 12, "fees.xlsx"]], "cites": ["fees.xlsx · Fees!B2"]},
    "next_steps": "Decide on ERP hosting.", "appendix_note": "See the fee schedule.", "closing_line": "Regards."}}


def test_fill_docx_roundtrip(built, tmp_path):
    import docx
    out, rep, _ = _fill(built["memo-two-page"], "docx", MEMO_SPEC, tmp_path)
    assert rep["ok"], rep
    d = docx.Document(out)
    lines = [(p.style.name, p.text) for p in d.paragraphs]
    assert ("Title", "MEMORANDUM") in lines and ("Normal", "To: Board") in lines
    assert [t for s, t in lines if s == "List Bullet"] == ["f1", "f2", "f3 [2]"]
    assert [p.text for p in d.paragraphs if p.style.name == "Heading 1"][:5] == [
        "Summary", "Findings", "Key figures", "Next steps", "Sources"]
    t = d.tables[0]
    assert [c.text for c in t.rows[0].cells] == ["Measure [2]", "Value", "Source"] and len(t.rows) == 4
    assert t.style.name == "Table Grid" and [c.text for c in t.rows[3].cells][0] == "Terms"
    body = d.element.xml
    assert "See the fee schedule." in body and "Regards." in body and "Thank you." not in body
    assert "Appendix note</w:t>" not in body
    assert [p.text for p in d.paragraphs][-2:] == ["[1] call.vtt · 00:10", "[2] fees.xlsx · Fees!B2"]
    assert ST.read_structure(out)["tokens"] == []


def test_fill_docx_unfilled_control_and_page_break_kept(built, tmp_path):
    import docx
    out, rep, _ = _fill(built["memo-two-page"], "docx", {"fields": {"to": "x"}}, tmp_path)
    assert "content control 'appendix_note'" in rep["unfilled"] and "{{summary}}" in rep["unfilled"]
    assert 'w:br w:type="page"' in docx.Document(out).element.xml


# ── fill: xlsx ──────────────────────────────────────────────────────────────────────────────

MODEL_SPEC = {"fields": {
    "company": "Orvana", "Inputs!B2": {"value": 2000000, "format": "#,##0", "cites": ["fees.xlsx · Fees!B2"]},
    "TakeoutRate": {"value": 0.2, "cites": ["call.vtt · 00:10"]},
    "table:SavingsLines": {"rows": [["Travel", 5000, "x"], {"Line": "IT", "Amount": 2000, "Note": "y"}],
                           "cites": ["register.pdf · p.2"]}}}


def test_fill_xlsx_keeps_formulas_and_recalculates(built, tmp_path):
    import openpyxl
    out, rep, _ = _fill(built["savings-summary-model"], "xlsx", MODEL_SPEC, tmp_path)
    assert rep["ok"], rep
    wb = openpyxl.load_workbook(out)
    assert wb["Summary"]["B3"].value == "=CostBase*TakeoutRate" and wb["Summary"]["B4"].value == "=SUM(Lines!B2:B3)"
    assert wb["Inputs"]["B2"].value == 2000000 and wb["Inputs"]["B4"].value == 0.2
    assert wb["Summary"]["A1"].value == "Orvana: savings summary"
    assert wb["Summary"]["B5"].number_format == "0.0%"
    assert [c.value for c in wb["Lines"][3]] == ["IT", 2000, "y"]
    assert wb.calculation.fullCalcOnLoad is True
    assert wb["Inputs"]["B2"].comment is None                  # the in-place fill adds no comments: the Sources sheet is the record
    assert wb["Sources"]["E1"].value == "Cells" and wb["Sources"]["E2"].value == "Inputs!B2"
    assert "Sources" in wb.sheetnames and wb["Sources"]["B2"].value == "fees.xlsx"
    assert wb["Lines"].tables["SavingsLines"].ref == "A1:C3"
    out3, rep3, _ = _fill(built["savings-summary-model"], "xlsx", {"fields": {"table:SavingsLines": {
        "rows": [["a", 1, ""], ["b", 2, ""], ["c", 3, ""], ["d", 4, ""]]}}}, tmp_path, name="grown")
    assert openpyxl.load_workbook(out3)["Lines"].tables["SavingsLines"].ref == "A1:C5"
    assert rep3["computed"]["Summary!B4"] == 10             # the sum reaches the new rows
    assert rep["computed"]["Summary!B3"] == pytest.approx(400000 * 0.2)           # the check evaluates formulas


def test_fill_xlsx_refuses_to_overwrite_a_formula_and_reports_errors(built, tmp_path):
    spec = {"fields": {"Summary!B3": 5, "Inputs!B3": 0, "Inputs!B5": 0}}
    out, rep, _ = _fill(built["savings-summary-model"], "xlsx", spec, tmp_path)
    assert any("holds a formula" in w for w in rep["warnings"]) and "Summary!B3" in rep["unused_keys"]
    errs = {e["cell"]: e["error"] for e in rep["formula_errors"]}
    assert errs == {"Summary!B6": "#DIV/0!"} and not rep["ok"]                    # headcount 0 breaks per-head
    spec2 = {"fields": {"Summary!B3": {"value": 5, "overwrite_formula": True}}}
    out2, rep2, _ = _fill(built["savings-summary-model"], "xlsx", spec2, tmp_path, name="o2")
    import openpyxl
    assert openpyxl.load_workbook(out2)["Summary"]["B3"].value == 5


def test_calc_evaluator():
    import openpyxl
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "S"
    ws["A1"], ws["A2"], ws["A3"] = 4, 6, "=SUM(A1:A2)*2"
    ws["B1"] = "=IF(A1=0,0,A3/A1)"
    ws["B2"] = "=A3/(A1-4)"
    ws["B3"] = "=Nope+1"
    ws["B4"] = "=B4+1"
    ws["B5"] = "=VLOOKUP(A1,A1:A2,1)"
    r = calc.evaluate(wb)
    assert r["values"]["S!A3"] == 20 and r["values"]["S!B1"] == 5
    errs = {e["cell"]: e["error"] for e in r["errors"]}
    assert errs == {"S!B2": "#DIV/0!", "S!B3": "#NAME?", "S!B4": "#REF!"} and r["unsupported"] == 1


# ── fill: text ──────────────────────────────────────────────────────────────────────────────

def test_fill_text(tmp_path):
    p = tmp_path / "email.md"
    p.write_text("# Update\n\nHi {{name}},\n\n## Points\n  {{points}}\n\n{{missing}}\n")
    spec = {"fields": {"name": "Anna", "points": {"bullets": ["a", {"text": "b", "cites": ["x.pdf · p.1"]}]},
                       "extra": "z"}}
    out, rep, book = _fill(str(p), "text", spec, tmp_path, ext="md")
    text = open(out).read()
    assert "Hi Anna," in text and "  - a\n  - b [1]" in text and "Sources\n[1] x.pdf · p.1" in text
    assert rep["unfilled"] == ["{{missing}}"] and rep["unused_keys"] == ["extra"]


# ── citations ───────────────────────────────────────────────────────────────────────────────

def test_cite_forms_and_checker_warnings(built, tmp_path):
    seen = []

    def check(c):
        seen.append(dict(c))
        return "no such document in this memory" if c["doc"] == "ghost.pdf" else None
    spec = {"fields": {"project_name": {"text": "X", "cites": [
        "a.pdf · p.3 · “hello there”", {"doc_id": "b.xlsx", "loc": "A1"}, "ghost.pdf · p.1", "user", 5]}}}
    out, rep, book = _fill(built["project-update-deck"], "pptx", spec, tmp_path, check=check)
    assert [c["doc"] for c in book.items] == ["a.pdf", "b.xlsx", "ghost.pdf", "user"]
    assert book.items[0]["quote"] == "hello there"
    assert any("ghost.pdf" in w and "no such document" in w for w in rep["warnings"])
    assert any("unreadable citation" in w for w in rep["warnings"])
    assert [s["doc"] for s in seen] == ["a.pdf", "b.xlsx", "ghost.pdf"]            # "user" is not looked up
    assert "uncited" in rep and "period" not in rep["uncited"]


def test_fmt_number():
    f = FILL.fmt_number
    assert f(2026) == "2026" and f(3.0) == "3" and f(0.125, "0.0%") == "12.5%" and f(1234567, "#,##0") == "1,234,567"
    assert f(1234.5, ",.1f") == "1,234.5" and f(0.1 + 0.2) == "0.3" and f("x") == "x"


def test_bad_spec(built, tmp_path):
    with pytest.raises(ValueError):
        FILL.fill(built["memo-two-page"], "docx", ["no"], str(tmp_path / "o.docx"))
    out, rep, _ = _fill(built["memo-two-page"], "docx", {"fields": {}, "bogus": 1}, tmp_path)
    assert any("bogus" in w for w in rep["warnings"])


# ── macro-enabled workbooks (.xlsm / .xltm) ──────────────────────────────────────────────────

_VBA = b"\xd0\xcf\x11\xe0 invented macro project bytes, never read or run " * 8


def _with_macros(src: str, dst: str, template: bool = False) -> str:
    """The sample model as a macro-enabled workbook: the same parts plus a VBA project and the
    macro-enabled content type (what Excel writes for .xlsm / .xltm)."""
    main = ("application/vnd.ms-excel.template.macroEnabled.main+xml" if template
            else "application/vnd.ms-excel.sheet.macroEnabled.main+xml")
    with zipfile.ZipFile(src) as zin, zipfile.ZipFile(dst, "w", zipfile.ZIP_DEFLATED) as zout:
        for item in zin.infolist():
            data = zin.read(item.filename)
            if item.filename == "[Content_Types].xml":
                ct = data.decode("utf-8")
                for old in ("application/vnd.openxmlformats-officedocument.spreadsheetml.sheet.main+xml",
                            "application/vnd.openxmlformats-officedocument.spreadsheetml.template.main+xml"):
                    ct = ct.replace(old, main)
                ct = ct.replace("</Types>", '<Default Extension="bin" ContentType='
                                '"application/vnd.ms-office.vbaProject"/></Types>')
                data = ct.encode("utf-8")
            zout.writestr(item, data)
        zout.writestr("xl/vbaProject.bin", _VBA)
    return dst


@pytest.mark.parametrize("ext, template", [(".xlsm", False), (".xltm", True)])
def test_a_macro_enabled_workbook_is_a_template_and_keeps_its_macros(home, built, tmp_path, ext, template):
    import openpyxl
    src = _with_macros(built["savings-summary-model"], str(tmp_path / f"Larch carve-out model{ext}"), template)
    assert TS.kind_of(src) == "xlsx"
    added = SV.template_add(src, "larch-model")
    assert not added.get("error"), added
    st = ST.read_structure(src, "xlsx")
    assert st["kind"] == "xlsx" and "Inputs" in [s["name"] for s in st["sheets"]]
    from canongraph.templates.ooxml import as_document
    with as_document(src) as doc:
        assert doc.endswith(".xlsm")
        out, rep, _ = _fill(doc, "xlsx", MODEL_SPEC, tmp_path, name="filled", ext="xlsm")
    assert rep["ok"], rep
    assert any("macros" in w for w in rep["warnings"])
    with zipfile.ZipFile(out) as z:
        assert z.read("xl/vbaProject.bin") == _VBA                 # carried through, byte for byte
        assert "application/vnd.ms-excel.sheet.macroEnabled.main+xml" in z.read("[Content_Types].xml").decode("utf-8")
    wb = openpyxl.load_workbook(out)
    assert wb["Inputs"]["B2"].value == 2000000 and wb["Summary"]["B3"].value == "=CostBase*TakeoutRate"
    from canongraph.templates import service as _svc
    assert _svc._OUT_EXT.get(ext, ext) == ".xlsm"                  # the output is named .xlsm


def test_a_workbook_with_macros_is_never_written_as_plain_xlsx(built, tmp_path):
    src = _with_macros(built["savings-summary-model"], str(tmp_path / "Larch model.xlsm"))
    with pytest.raises(ValueError, match="xlsm"):
        _fill(src, "xlsx", MODEL_SPEC, tmp_path, name="wrong", ext="xlsx")


def test_old_binary_workbooks_are_refused_with_what_to_do(tmp_path):
    for ext in (".xls", ".xlsb"):
        p = tmp_path / f"Larch model{ext}"
        p.write_bytes(b"\xd0\xcf\x11\xe0 not a zip")
        with pytest.raises(TS.TemplateError) as e:
            TS.kind_of(str(p))
        assert ext in str(e.value)
