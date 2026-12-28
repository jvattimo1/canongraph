"""cg178: a spreadsheet fill keeps the template's charts, images, pivots and macros (the package is
filled in place, every part the fill had no reason to change is copied byte for byte). Invented data."""
import io
import posixpath
import time
import zipfile

import pytest

pytest.importorskip("openpyxl")
pytest.importorskip("lxml")
pytest.importorskip("PIL")

from lxml import etree  # noqa: E402

from canongraph.templates import fill as FILL  # noqa: E402
from canongraph.templates import samples  # noqa: E402
from canongraph.templates.xlsx_inplace import fill_xlsx_inplace  # noqa: E402

PIVOT_CACHE_DEF = (
    '<pivotCacheDefinition xmlns="{main}" xmlns:r="{r}" r:id="rId1" recordCount="2">'
    '<cacheSource type="worksheet"><worksheetSource ref="A1:C3" sheet="Lines"/></cacheSource>'
    '<cacheFields count="2"><cacheField name="Line" numFmtId="0"><sharedItems/></cacheField>'
    '<cacheField name="Amount" numFmtId="0"><sharedItems containsSemiMixedTypes="0" containsString="0" '
    'containsNumber="1" containsInteger="1" minValue="8000" maxValue="12000"/></cacheField></cacheFields>'
    '</pivotCacheDefinition>')
PIVOT_RECORDS = ('<pivotCacheRecords xmlns="{main}" count="2"><r><s v="Procurement"/><n v="12000"/></r>'
                 '<r><s v="Facilities"/><n v="8000"/></r></pivotCacheRecords>')
PIVOT_TABLE = ('<pivotTableDefinition xmlns="{main}" name="LarchPivot" cacheId="1" dataCaption="Values">'
               '<location ref="F3:G5" firstHeaderRow="1" firstDataRow="1" firstDataCol="1"/>'
               '<pivotFields count="2"><pivotField axis="axisRow" showAll="0"><items count="1"><item t="default"/>'
               '</items></pivotField><pivotField dataField="1" showAll="0"/></pivotFields></pivotTableDefinition>')


def _parts(path):
    with zipfile.ZipFile(path) as z:
        return {n: z.read(n) for n in z.namelist()}


def _ns_of(blob):
    return etree.fromstring(blob).nsmap


def _rel_ns(parts):
    """The relationships namespace used by the workbook's own `r:id` attributes, read from its XML."""
    for el in etree.fromstring(parts["xl/workbook.xml"]).iter():
        for k in el.attrib:
            if k.startswith("{") and k.endswith("}id"):
                return k[1:-3]


def _main_ns(parts):
    return etree.QName(etree.fromstring(parts["xl/workbook.xml"])).namespace


def _types_ns(parts):
    return etree.QName(etree.fromstring(parts["[Content_Types].xml"])).namespace


def _pkg_rels_ns(parts):
    return etree.QName(etree.fromstring(parts["xl/_rels/workbook.xml.rels"])).namespace


def _add_rel(parts, rels_path, rid, typ, target):
    root = etree.fromstring(parts[rels_path]) if rels_path in parts else etree.Element(
        "{%s}Relationships" % _pkg_rels_ns(parts), nsmap={None: _pkg_rels_ns(parts)})
    e = etree.SubElement(root, "{%s}Relationship" % etree.QName(root).namespace)
    e.set("Id", rid); e.set("Type", typ); e.set("Target", target)
    parts[rels_path] = etree.tostring(root, xml_declaration=True, encoding="UTF-8", standalone=True)


def _add_override(parts, part, ctype):
    root = etree.fromstring(parts["[Content_Types].xml"])
    e = etree.SubElement(root, "{%s}Override" % etree.QName(root).namespace)
    e.set("PartName", "/" + part); e.set("ContentType", ctype)
    parts["[Content_Types].xml"] = etree.tostring(root, xml_declaration=True, encoding="UTF-8", standalone=True)


def _write(parts, path):
    with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as z:
        for n, b in parts.items():
            z.writestr(n, b)
    return path


def _to_shared_strings(parts, main, base):
    """Move every inline string into a shared strings part (as a real workbook has), and make two
    cells share one entry, so the fill must not edit that part."""
    q = "{%s}" % main
    sst, index = [], {}
    for n in sorted(parts):
        if not (n.startswith("xl/worksheets/sheet") and n.endswith(".xml")):
            continue
        root = etree.fromstring(parts[n])
        for c in root.iter(q + "c"):
            if c.get("t") == "inlineStr":
                txt = "".join(t.text or "" for t in c.iter(q + "t"))
                i = index.setdefault(txt, len(index))
                if i == len(sst):
                    sst.append(txt)
                for ch in list(c):
                    c.remove(ch)
                c.set("t", "s")
                etree.SubElement(c, q + "v").text = str(i)
        parts[n] = etree.tostring(root, xml_declaration=True, encoding="UTF-8", standalone=True)
    root = etree.Element(q + "sst", nsmap={None: main})
    root.set("count", str(len(sst))); root.set("uniqueCount", str(len(sst)))
    for t in sst:
        si = etree.SubElement(root, q + "si")
        etree.SubElement(si, q + "t").text = t
    parts["xl/sharedStrings.xml"] = etree.tostring(root, xml_declaration=True, encoding="UTF-8", standalone=True)
    _add_rel(parts, "xl/_rels/workbook.xml.rels", "rIdSs", base + "/sharedStrings", "sharedStrings.xml")
    _add_override(parts, "xl/sharedStrings.xml",
                  "application/vnd.openxmlformats-officedocument.spreadsheetml.sharedStrings+xml")


def _rich_template(tmp_path, name="Larch model.xlsx", macros=False, chain=False):
    """A workbook with a chart, an image, a defined name, a table, formulas, a token and hand-made pivot parts."""
    import openpyxl
    from openpyxl.chart import BarChart, Reference
    from openpyxl.drawing.image import Image
    from openpyxl.workbook.defined_name import DefinedName
    from openpyxl.worksheet.table import Table
    from PIL import Image as PILImage
    wb = openpyxl.Workbook()
    inp = wb.active
    inp.title = "Inputs"
    inp.append(["Input", "Value"])
    for lab, v in (("Revenue", 1000000), ("Cost base", 400000), ("Takeout rate", 0.1), ("Headcount", 50)):
        inp.append([lab, v])
    inp["A8"] = "Larch note"
    for nm, ref in (("Revenue", "Inputs!$B$2"), ("CostBase", "Inputs!$B$3"), ("TakeoutRate", "Inputs!$B$4")):
        wb.defined_names[nm] = DefinedName(nm, attr_text=ref)
    ln = wb.create_sheet("Lines")
    ln.append(["Line", "Amount", "Note"])
    ln.append(["Procurement", 12000, "n1"])
    ln.append(["Facilities", 8000, "n2"])
    ln.add_table(Table(displayName="SavingsLines", ref="A1:C3"))
    ch = BarChart()
    ch.add_data(Reference(ln, min_col=2, min_row=1, max_row=3), titles_from_data=True)
    ln.add_chart(ch, "E10")
    sm = wb.create_sheet("Summary")
    sm["A1"] = "{{company}}: savings summary"
    sm["A2"] = "{{owner}}"
    sm["A3"], sm["B3"] = "Gross takeout", "=CostBase*TakeoutRate"
    sm["A4"], sm["B4"] = "Identified lines", "=SUM(Lines!B2:B3)"
    sm["A5"], sm["B5"] = "Per head", "=B3/Inputs!B5"
    buf = io.BytesIO()
    PILImage.new("RGB", (4, 4), (200, 10, 10)).save(buf, "PNG")
    buf.seek(0)
    sm.add_image(Image(buf), "D2")
    p = str(tmp_path / "base.xlsx")
    wb.save(p)
    parts = _parts(p)
    main, r = _main_ns(parts), _rel_ns(parts)
    # the relationship type base, read from the package itself
    rels_root = etree.fromstring(parts["xl/_rels/workbook.xml.rels"])
    ws_type = next(e.get("Type") for e in rels_root if e.get("Type").endswith("/worksheet"))
    base = ws_type.rsplit("/", 1)[0]
    _to_shared_strings(parts, main, base)
    # hand-made pivot parts: opaque to the fill, except for refreshOnLoad
    parts["xl/pivotCache/pivotCacheDefinition1.xml"] = PIVOT_CACHE_DEF.format(main=main, r=r).encode()
    parts["xl/pivotCache/pivotCacheRecords1.xml"] = PIVOT_RECORDS.format(main=main).encode()
    parts["xl/pivotTables/pivotTable1.xml"] = PIVOT_TABLE.format(main=main).encode()
    _add_rel(parts, "xl/pivotCache/_rels/pivotCacheDefinition1.xml.rels", "rId1", base + "/pivotCacheRecords",
             "pivotCacheRecords1.xml")
    _add_rel(parts, "xl/pivotTables/_rels/pivotTable1.xml.rels", "rId1", base + "/pivotCacheDefinition",
             "../pivotCache/pivotCacheDefinition1.xml")
    sheet_rels = "xl/worksheets/_rels/sheet2.xml.rels"
    _add_rel(parts, sheet_rels, "rIdPv", base + "/pivotTable", "../pivotTables/pivotTable1.xml")
    _add_rel(parts, "xl/_rels/workbook.xml.rels", "rIdPc", base + "/pivotCacheDefinition",
             "pivotCache/pivotCacheDefinition1.xml")
    wbx = etree.fromstring(parts["xl/workbook.xml"])
    q = "{%s}" % main
    pcs = etree.SubElement(wbx, q + "pivotCaches")
    pc = etree.SubElement(pcs, q + "pivotCache")
    pc.set("cacheId", "1"); pc.set("{%s}id" % r, "rIdPc")
    parts["xl/workbook.xml"] = etree.tostring(wbx, xml_declaration=True, encoding="UTF-8", standalone=True)
    pre = "application/vnd.openxmlformats-officedocument.spreadsheetml."
    _add_override(parts, "xl/pivotCache/pivotCacheDefinition1.xml", pre + "pivotCacheDefinition+xml")
    _add_override(parts, "xl/pivotCache/pivotCacheRecords1.xml", pre + "pivotCacheRecords+xml")
    _add_override(parts, "xl/pivotTables/pivotTable1.xml", pre + "pivotTable+xml")
    if chain:
        parts["xl/calcChain.xml"] = ('<calcChain xmlns="%s"><c r="B3" i="3"/><c r="B4" i="3"/></calcChain>' % main).encode()
        _add_rel(parts, "xl/_rels/workbook.xml.rels", "rIdCc", base + "/calcChain", "calcChain.xml")
        _add_override(parts, "xl/calcChain.xml", pre + "calcChain+xml")
    if macros:
        ct = parts["[Content_Types].xml"].decode()
        ct = ct.replace(pre + "sheet.main+xml", "application/vnd.ms-excel.sheet.macroEnabled.main+xml")
        ct = ct.replace("</Types>", '<Default Extension="bin" ContentType="application/vnd.ms-office.vbaProject"/></Types>')
        parts["[Content_Types].xml"] = ct.encode()
        parts["xl/vbaProject.bin"] = b"\x00Larch macro bytes\xff" * 5
        _add_rel(parts, "xl/_rels/workbook.xml.rels", "rIdVba", base + "/vbaProject", "vbaProject.bin")
    return _write(parts, str(tmp_path / name))


SPEC = {"fields": {
    "company": "Larch", "owner": {"text": "Ana Larch", "cites": ["fees.xlsx · Fees!B2"]},
    "Inputs!B2": {"value": 2000000, "format": "#,##0", "cites": ["fees.xlsx · Fees!B2"]},
    "TakeoutRate": {"value": 0.2, "cites": ["call.vtt · 00:10"]},
    "table:SavingsLines": {"rows": [["Travel", 5000, "x"], {"Line": "IT", "Amount": 2000, "Note": "y"},
                                    ["Legal", 700, "z"]], "cites": ["register.pdf · p.2"]}}}


def _fill(path, spec, out, kind="xlsx"):
    rep, book = FILL.fill(path, kind, spec, out)
    return rep, book


def _changed(a, b):
    pa, pb = _parts(a), _parts(b)
    return ({n for n in pa if n in pb and pa[n] != pb[n]}, set(pb) - set(pa), set(pa) - set(pb))


# ── what changes, what does not ─────────────────────────────────────────────────────────────

def test_only_the_parts_a_fill_must_change_differ(tmp_path):
    import openpyxl
    src = _rich_template(tmp_path)
    out = str(tmp_path / "out.xlsx")
    rep, _ = _fill(src, SPEC, out)
    assert rep["ok"], rep
    assert not any("cannot preserve" in w for w in rep["warnings"])
    changed, added, removed = _changed(src, out)
    assert removed == set()
    assert added == {"xl/worksheets/sheet4.xml"}                     # the Sources sheet
    assert changed == {"[Content_Types].xml", "xl/workbook.xml", "xl/_rels/workbook.xml.rels", "xl/styles.xml",
                       "xl/worksheets/sheet1.xml", "xl/worksheets/sheet2.xml", "xl/worksheets/sheet3.xml",
                       "xl/tables/table1.xml", "xl/pivotCache/pivotCacheDefinition1.xml",
                       "xl/charts/chart1.xml"}                                        # its series reach the new row
    pa, pb = _parts(src), _parts(out)
    for n in pa:                                                     # everything else: the very same bytes
        if n not in changed:
            assert pa[n] == pb[n], n
    assert any(n.startswith("xl/charts/") for n in pa) and any(n.startswith("xl/media/") for n in pa)
    assert pa["xl/sharedStrings.xml"] == pb["xl/sharedStrings.xml"]
    wb = openpyxl.load_workbook(out)                                # still loads
    assert wb["Inputs"]["B2"].value == 2000000 and wb["Inputs"]["B2"].number_format == "#,##0"
    assert wb["Inputs"]["B4"].value == 0.2
    assert wb["Summary"]["A1"].value == "Larch: savings summary" and wb["Summary"]["A2"].value == "Ana Larch"
    assert wb["Summary"]["B3"].value == "=CostBase*TakeoutRate"      # still a formula
    assert [c.value for c in wb["Lines"][3]] == ["IT", 2000, "y"] and wb["Lines"]["A4"].value == "Legal"
    assert wb["Lines"].tables["SavingsLines"].ref == "A1:C4"
    assert wb.calculation.fullCalcOnLoad is True
    assert "refreshOnLoad=\"1\"" in pb["xl/pivotCache/pivotCacheDefinition1.xml"].decode()
    assert any("Excel refreshes" in n for n in rep["notes"]) and any("Sources sheet" in n for n in rep["notes"])
    src_s = wb["Sources"]
    assert [c.value for c in src_s[1]] == ["#", "Document", "Locator", "Quote", "Cells"]
    cells = {src_s.cell(i, 2).value: src_s.cell(i, 5).value for i in range(2, src_s.max_row + 1)}
    assert cells["fees.xlsx"] == "Summary!A2, Inputs!B2" or set(cells["fees.xlsx"].split(", ")) == {"Inputs!B2", "Summary!A2"}
    assert cells["register.pdf"] == "Lines!A2:C4"


def test_number_format_adds_one_cell_format_that_differs_only_in_its_number_format(tmp_path):
    src = _rich_template(tmp_path)
    out = str(tmp_path / "out.xlsx")
    _fill(src, {"fields": {"Inputs!B2": {"value": 5, "format": "#,##0.0 \"k\""}}}, out)
    a = etree.fromstring(_parts(src)["xl/styles.xml"])
    b = etree.fromstring(_parts(out)["xl/styles.xml"])
    q = "{%s}" % etree.QName(a).namespace
    xa, xb = a.find(q + "cellXfs"), b.find(q + "cellXfs")
    assert len(xb) == len(xa) + 1 and xb.get("count") == str(len(xb))
    new, old = xb[-1], xa[0]
    assert new.get("numFmtId") != old.get("numFmtId") and new.get("applyNumberFormat") == "1"
    for k, v in old.attrib.items():
        if k not in ("numFmtId", "applyNumberFormat"):
            assert new.get(k) == v
    assert any(n.get("formatCode") == "#,##0.0 \"k\"" for n in b.find(q + "numFmts"))
    sheet = etree.fromstring(_parts(out)["xl/worksheets/sheet1.xml"])
    cell = [c for c in sheet.iter("{%s}c" % etree.QName(sheet).namespace) if c.get("r") == "B2"][0]
    assert cell.get("s") == str(len(xb) - 1)


def test_new_rows_and_cells_are_sorted_and_the_dimension_grows(tmp_path):
    import openpyxl
    src = _rich_template(tmp_path)
    out = str(tmp_path / "out.xlsx")
    _fill(src, {"fields": {"Inputs!D12": "far", "Inputs!C3": {"text": "mid"}, "Inputs!A7": 3}}, out)
    sheet = etree.fromstring(_parts(out)["xl/worksheets/sheet1.xml"])
    q = "{%s}" % etree.QName(sheet).namespace
    rows = [int(r.get("r")) for r in sheet.find(q + "sheetData")]
    assert rows == sorted(rows) and {7, 12} <= set(rows)
    for r in sheet.find(q + "sheetData"):
        cols = [c.get("r") for c in r]
        keys = [openpyxl.utils.column_index_from_string("".join(ch for ch in x if ch.isalpha())) for x in cols]
        assert keys == sorted(keys)
    assert sheet.find(q + "dimension").get("ref") == "A1:D12"
    wb = openpyxl.load_workbook(out)
    assert wb["Inputs"]["D12"].value == "far" and wb["Inputs"]["C3"].value == "mid" and wb["Inputs"]["A7"].value == 3


def test_a_formula_cell_is_kept_unless_asked_and_then_the_calc_chain_goes(tmp_path):
    import openpyxl
    src = _rich_template(tmp_path, chain=True)
    out = str(tmp_path / "out.xlsx")
    rep, _ = _fill(src, {"fields": {"Summary!B3": 5}}, out)
    assert any("holds a formula" in w for w in rep["warnings"]) and "Summary!B3" in rep["unused_keys"]
    assert "xl/calcChain.xml" in _parts(out)
    out2 = str(tmp_path / "out2.xlsx")
    _fill(src, {"fields": {"Summary!B3": {"value": 5, "overwrite_formula": True}}}, out2)
    p2 = _parts(out2)
    assert "xl/calcChain.xml" not in p2 and b"calcChain" not in p2["xl/_rels/workbook.xml.rels"] \
        and b"calcChain" not in p2["[Content_Types].xml"]
    assert openpyxl.load_workbook(out2)["Summary"]["B3"].value == 5
    assert openpyxl.load_workbook(out2)["Summary"]["B4"].value == "=SUM(Lines!B2:B3)"


def test_a_macro_workbook_keeps_its_macro_part_and_an_xltx_becomes_a_workbook(tmp_path):
    import openpyxl
    src = _rich_template(tmp_path, name="Larch macros.xlsm", macros=True)
    out = str(tmp_path / "out.xlsm")
    rep, _ = _fill(src, SPEC, out)
    assert rep["ok"], rep
    assert _parts(src)["xl/vbaProject.bin"] == _parts(out)["xl/vbaProject.bin"]
    assert "xl/vbaProject.bin" not in _changed(src, out)[0]
    with pytest.raises(ValueError, match="xlsm"):
        _fill(src, SPEC, str(tmp_path / "wrong.xlsx"))
    # a template: its content type says so, the output is a workbook
    plain = _rich_template(tmp_path, name="Larch plain.xlsx")
    parts = _parts(plain)
    ct = parts["[Content_Types].xml"].decode()
    main_ct = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet.main+xml"
    assert main_ct in ct
    parts["[Content_Types].xml"] = ct.replace(main_ct, main_ct.replace("sheet.main", "template.main")).encode()
    tpl = _write(parts, str(tmp_path / "Larch tpl.xltx"))
    out3 = str(tmp_path / "from_tpl.xlsx")
    rep3, _ = _fill(tpl, SPEC, out3)
    assert rep3["ok"], rep3
    assert main_ct in _parts(out3)["[Content_Types].xml"].decode()
    assert openpyxl.load_workbook(out3)["Inputs"]["B4"].value == 0.2


# ── same Report as the openpyxl path ────────────────────────────────────────────────────────

def _both(path, spec, tmp_path):
    import openpyxl  # noqa: F401
    res = []
    for i, fn in enumerate((FILL._fill_xlsx_openpyxl, fill_xlsx_inplace)):
        book, rep = FILL.Book(None), FILL.Report()
        out = str(tmp_path / f"cmp{i}.xlsx")
        fn(path, out, spec, book, rep)
        d = rep.as_dict(book)
        res.append({"filled": d["filled"], "unused_keys": d["unused_keys"], "uncited": d["uncited"],
                    "formula_warn": [w for w in d["warnings"] if "formula" in w],
                    "formula_errors": d["formula_errors"], "computed": d["computed"],
                    "citations": d["citations"], "overflow": d["overflow"]})
    return res


@pytest.mark.parametrize("spec", [
    {"fields": {"company": "Orvana", "Inputs!B2": {"value": 2000000, "format": "#,##0", "cites": ["fees.xlsx · Fees!B2"]},
                "TakeoutRate": {"value": 0.2, "cites": ["call.vtt · 00:10"]},
                "table:SavingsLines": {"rows": [["Travel", 5000, "x"], {"Line": "IT", "Amount": 2000, "Note": "y"}],
                                       "cites": ["register.pdf · p.2"]}}},
    {"fields": {"Summary!B3": 5, "Inputs!B3": 0, "Inputs!B5": 0}},
    {"fields": {"Summary!B3": {"value": 5, "overwrite_formula": True}, "nope": 1, "Nowhere!A1": 2,
                "table:Missing": {"rows": [[1]]}}},
    {"fields": {"Inputs!A9:B10": {"rows": [["a", 1], ["b", 2]], "cites": ["x.pdf · 1"]},
                "Inputs!B2:B3": {"rows": [[1], [2]]}, "company": "Larch Co", "Inputs!D1": "word " * 30}},
    {"fields": {"company": {"text": "A", "cites": ["user"]}}, "sources_section": False},
])
def test_same_report_as_the_openpyxl_path_without_charts(built_model, tmp_path, spec):
    a, b = _both(built_model, spec, tmp_path)
    assert a == b


@pytest.fixture()
def built_model(tmp_path):
    return samples.build_model(str(tmp_path / "plain.xlsx"))


# ── speed, structure ────────────────────────────────────────────────────────────────────────

def test_45000_defined_names_fill_in_under_three_seconds(tmp_path):
    import openpyxl
    from openpyxl.workbook.defined_name import DefinedName
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "Inputs"
    ws["A1"], ws["B2"] = "Input", 1
    for i in range(45000):
        wb.defined_names[f"Larch_{i}"] = DefinedName(f"Larch_{i}", attr_text=f"Inputs!$A${(i % 50) + 1}")
    wb.defined_names["TargetCell"] = DefinedName("TargetCell", attr_text="Inputs!$B$2")
    src = str(tmp_path / "names.xlsx")
    wb.save(src)
    spec = {"fields": {"TargetCell": {"value": 42, "cites": ["a.pdf · 1"]}, "Larch_44999": "x"}}
    book, rep = FILL.Book(None), FILL.Report()
    t = time.perf_counter()
    fill_xlsx_inplace(src, str(tmp_path / "o.xlsx"), spec, book, rep)
    took = time.perf_counter() - t
    assert took < 3.0, took
    assert openpyxl.load_workbook(str(tmp_path / "o.xlsx"))["Inputs"]["B2"].value == 42


def _content_types_ok(parts):
    root = etree.fromstring(parts["[Content_Types].xml"])
    defaults = {e.get("Extension").lower() for e in root if e.tag.endswith("}Default")}
    overrides = {e.get("PartName").lstrip("/") for e in root if e.tag.endswith("}Override")}
    for o in overrides:
        assert o in parts, f"content type for a missing part: {o}"
    for n in parts:
        if n == "[Content_Types].xml":
            continue
        assert n in overrides or n.rsplit(".", 1)[-1].lower() in defaults, f"no content type: {n}"


def _rels_ok(parts):
    for n, blob in parts.items():
        if not n.endswith(".rels"):
            continue
        d = posixpath.dirname(posixpath.dirname(n))
        for r in etree.fromstring(blob):
            if r.get("TargetMode") == "External":
                continue
            t = r.get("Target")
            tgt = t[1:] if t.startswith("/") else posixpath.normpath(posixpath.join(d, t))
            assert tgt in parts, f"{n} points at the missing part {tgt}"


def test_the_output_package_is_well_formed_and_consistent(tmp_path):
    src = _rich_template(tmp_path, chain=True)
    out = str(tmp_path / "out.xlsx")
    _fill(src, dict(SPEC, fields=dict(SPEC["fields"], **{"Summary!B3": {"value": 1, "overwrite_formula": True}})), out)
    parts = _parts(out)
    for n, blob in parts.items():
        if n.endswith((".xml", ".rels")):
            etree.fromstring(blob)                                   # every XML part re-parses
    _content_types_ok(parts)
    _rels_ok(parts)
    _content_types_ok(_parts(src))                                   # the fixture itself is sound


# ── the fallback ────────────────────────────────────────────────────────────────────────────

def test_the_openpyxl_path_runs_only_when_the_in_place_path_raises(tmp_path, monkeypatch):
    import openpyxl
    src = _rich_template(tmp_path)

    def boom(*a, **k):
        raise KeyError("cannot parse")
    monkeypatch.setattr("canongraph.templates.xlsx_inplace.fill_xlsx_inplace", boom)
    out = str(tmp_path / "fb.xlsx")
    rep, book = _fill(src, SPEC, out)
    assert any("cannot preserve" in w for w in rep["warnings"])      # today's warning, kept on this path
    assert any("fallback" in n for n in rep["notes"])
    assert len(book.items) == 3 and rep["citations"] == 3            # nothing counted twice
    assert openpyxl.load_workbook(out)["Inputs"]["B4"].value == 0.2


# ── review fixes ────────────────────────────────────────────────────────────────────────────

def _edit_part(src, part, fn, name):
    parts = _parts(src)
    root = etree.fromstring(parts[part])
    fn(root, "{%s}" % etree.QName(root).namespace)
    parts[part] = etree.tostring(root, xml_declaration=True, encoding="UTF-8", standalone=True)
    return _write(parts, str(posixpath.join(posixpath.dirname(src), name)))


def test_a_formula_other_cells_share_is_never_taken_away(tmp_path):
    """B3 holds a shared formula that B4 rests on. Overwriting B3 would leave B4 pointing at nothing
    (Excel then repairs the file): it is refused even when the fill asks to replace formulas."""
    def share(root, q):
        cells = {c.get("r"): c for c in root.iter(q + "c")}
        f3, f4 = cells["B3"].find(q + "f"), cells["B4"].find(q + "f")
        f3.set("t", "shared"); f3.set("ref", "B3:B4"); f3.set("si", "0")
        f4.text = None
        f4.set("t", "shared"); f4.set("si", "0")
    src = _edit_part(_rich_template(tmp_path, chain=True), "xl/worksheets/sheet3.xml", share, "shared.xlsx")
    out = str(tmp_path / "out.xlsx")
    rep, _ = _fill(src, {"fields": {"Summary!B3": {"value": 5, "overwrite_formula": True}}}, out)
    assert any("other cells share" in w for w in rep["warnings"]) and "Summary!B3" in rep["unused_keys"]
    p = _parts(out)
    assert p["xl/worksheets/sheet3.xml"] == _parts(src)["xl/worksheets/sheet3.xml"]   # the sheet is untouched
    assert "xl/calcChain.xml" in p
    # the cell that only USES the shared formula can be replaced: nothing rests on it
    out2 = str(tmp_path / "out2.xlsx")
    rep2, _ = _fill(src, {"fields": {"Summary!B4": {"value": 7, "overwrite_formula": True}}}, out2)
    sheet = etree.fromstring(_parts(out2)["xl/worksheets/sheet3.xml"])
    q = "{%s}" % etree.QName(sheet).namespace
    cells = {c.get("r"): c for c in sheet.iter(q + "c")}
    assert cells["B4"].find(q + "f") is None and cells["B4"].find(q + "v").text == "7"
    assert cells["B3"].find(q + "f").get("ref") == "B3:B4"
    assert not any("other cells share" in w for w in rep2["warnings"])


def test_only_a_pivot_fed_from_this_workbook_is_told_to_refresh(tmp_path):
    """A pivot cache fed from a connection or another file is left exactly as it is: telling Excel to
    refresh it would make it ask for that source when the filled file is opened."""
    src = _rich_template(tmp_path)
    parts = _parts(src)
    main = _main_ns(parts)
    ext = ('<pivotCacheDefinition xmlns="%s" recordCount="0"><cacheSource type="external" connectionId="1"/>'
           '<cacheFields count="0"/></pivotCacheDefinition>' % main).encode()
    parts["xl/pivotCache/pivotCacheDefinition2.xml"] = ext
    _add_override(parts, "xl/pivotCache/pivotCacheDefinition2.xml",
                  "application/vnd.openxmlformats-officedocument.spreadsheetml.pivotCacheDefinition+xml")
    src2 = _write(parts, str(tmp_path / "two caches.xlsx"))
    out = str(tmp_path / "out.xlsx")
    _fill(src2, {"fields": {"Inputs!B2": 5}}, out)
    p = _parts(out)
    assert p["xl/pivotCache/pivotCacheDefinition2.xml"] == ext
    assert b'refreshOnLoad="1"' in p["xl/pivotCache/pivotCacheDefinition1.xml"]


def test_no_sources_sheet_and_no_note_about_one_when_nothing_is_cited(tmp_path):
    src = _rich_template(tmp_path)
    out = str(tmp_path / "out.xlsx")
    rep, _ = _fill(src, {"fields": {"company": "Larch"}}, out)
    _changed_parts, added, _removed = _changed(src, out)
    assert added == set() and not any("Sources sheet" in n for n in rep["notes"])
