"""cg144 panel "Send to": xlsx and csv files from a panel. All data invented."""
import csv
import io
import os

import pytest

from tests.test_panels import mem, recipe, save, TABLE  # noqa: F401  (the fictional project)
from canongraph import panel_export as PE

CUR = {"type": "table", "options": {"columns": [
    {"key": "entity", "label": "Company"},
    {"key": "value", "label": "Revenue", "format": "currency", "currency": "EUR"},
    {"key": "day", "label": "As of", "format": "date"},
    {"key": "done", "label": "Reviewed"}]}}

RUN = {"name": "x", "title": "Evil =panel", "state": "fresh", "ran_at": "2026-11-17T10:00:00Z",
       "truncated": False, "uncited_rows": 1, "problems": [], "citations": [],
       "display": {"type": "table", "options": {"columns": [
           {"key": "n", "label": "=Name"}, {"key": "v", "label": "Fee", "format": "currency", "currency": "USD"},
           {"key": "p", "label": "Share", "format": "percent"}, {"key": "d", "label": "Date", "format": "date"},
           {"key": "t", "label": "Note"}]}},
       "rows": [
           {"cells": {"n": "=HYPERLINK(\"http://x\")", "v": 1234.5, "p": 25, "d": "2026-03-01", "t": "+cmd"},
            "cite": {"doc_id": "Harbor review.pdf", "locator": "p. 4"}},
           {"cells": {"n": "@SUM(A1)", "v": -3, "p": 40, "d": "FY25", "t": "-5 days"},
            "cite": {"doc_id": "folder/notes.md", "page": 2}},
           {"cells": {"n": "\ttab first", "v": None, "p": None, "d": None, "t": "café — ok"}, "cite": None}]}


def test_xlsx_round_trip_types_header_sources_about(tmp_path):
    import openpyxl
    dest = str(tmp_path / "o.xlsx")
    n = PE.write_xlsx(RUN, dest, PE._about(RUN, "Invented project", 3))
    assert n == 3
    wb = openpyxl.load_workbook(dest)
    assert wb.sheetnames == ["Evil =panel", "About"]
    ws = wb["Evil =panel"]
    assert ws["A1"].value == "Evil =panel"
    assert [c.value for c in ws[3]] == ["=Name", "Fee (USD)", "Share", "Date", "Note", "Source"]
    assert ws["B4"].value == 1234.5 and isinstance(ws["B4"].value, float)
    assert "$" not in ws["B4"].number_format and "USD" not in ws["B4"].number_format
    assert ws["C4"].value == 0.25 and ws["C4"].number_format == "0.0%"
    assert ws["C5"].value == pytest.approx(0.4)
    import datetime
    assert ws["D4"].value == datetime.datetime(2026, 3, 1) and ws["D4"].number_format == "yyyy-mm-dd"
    assert ws["D5"].value == "FY25"          # a period is kept as text
    assert ws["F4"].value == "Harbor review.pdf, p. 4"
    assert ws["F5"].value == "notes.md, p. 2"
    assert ws["F6"].value is None            # no source: empty, not invented
    about = {r[0].value: r[1].value for r in wb["About"].iter_rows()}
    assert about["Panel"] == "Evil =panel" and about["Project"] == "Invented project"
    assert about["State"] == "Up to date" and about["Panel ran"] == "2026-11-17T10:00:00Z"
    assert "documents" in about["Sources"]


def test_xlsx_formula_injection_is_text(tmp_path):
    import openpyxl
    dest = str(tmp_path / "o.xlsx")
    PE.write_xlsx(RUN, dest, [("Panel", "=bad"), ("Note", "@x")])
    wb = openpyxl.load_workbook(dest)
    ws = wb.worksheets[0]
    for ref in ("A1", "A3", "A4", "E4", "A5", "E5", "A6"):
        c = ws[ref]
        assert c.data_type == "s", (ref, c.data_type)
        assert isinstance(c.value, str)
    assert ws["A4"].value == '=HYPERLINK("http://x")' and ws["E5"].value == "-5 days"
    ab = wb["About"]
    assert ab["B1"].data_type == "s" and ab["B1"].value == "=bad" and ab["B2"].value == "@x"
    # and in the raw file there is no formula element at all
    import zipfile
    xml = zipfile.ZipFile(dest).read("xl/worksheets/sheet1.xml").decode()
    assert "<f>" not in xml


def test_csv_bom_guard_sources_and_numbers(tmp_path):
    dest = str(tmp_path / "o.csv")
    assert PE.write_csv(RUN, dest) == 3
    raw = open(dest, "rb").read()
    assert raw.startswith(b"\xef\xbb\xbf")
    rows = list(csv.reader(io.StringIO(raw.decode("utf-8-sig"))))
    assert rows[0] == ["'=Name", "Fee (USD)", "Share", "Date", "Note", "Source"]
    assert rows[1][0] == "'=HYPERLINK(\"http://x\")" and rows[1][4] == "'+cmd"
    assert rows[2][0] == "'@SUM(A1)" and rows[2][4] == "'-5 days"
    assert rows[3][0] == "'\ttab first"
    assert rows[1][1] == "1234.5" and rows[2][1] == "-3"      # real numbers are not prefixed
    assert rows[1][2] == "25%" and rows[2][2] == "40%"
    assert rows[1][5] == "Harbor review.pdf, p. 4" and rows[3][5] == "" and rows[3][4] == "café — ok"
    assert PE.guard("plain") == "plain" and PE.guard("") == ""


def test_columns_for_each_display_type():
    D = {"list": {"type": "list", "options": {"title": "a", "detail": "b"}},
         "number": {"type": "number", "options": {"value": "v", "label": "Total", "format": "currency", "currency": "GBP"}},
         "chart": {"type": "chart", "options": {"kind": "bar", "x": "k", "y": ["y1", "y2"], "currency": "EUR", "format": "currency"}},
         "timeline": {"type": "timeline", "options": {"date": "d", "label": "l"}},
         "checklist": {"type": "checklist", "options": {"label": "l", "done": "x"}}}
    assert [c["key"] for c in PE.columns(D["list"])] == ["a", "b"]
    assert PE._header(PE.columns(D["number"])[0]) == "Total (GBP)"
    assert [PE._header(c) for c in PE.columns(D["chart"])] == ["k", "y1 (EUR)", "y2 (EUR)"]
    assert PE.columns(D["timeline"])[0]["format"] == "date"
    assert [c["key"] for c in PE.columns(D["checklist"])] == ["l", "x"]


# ── through the engine ───────────────────────────────────────────────────────────────────────

def test_export_writes_into_outputs_records_and_opens(mem):
    import openpyxl
    from canongraph.templates import rest as TR, outputs as OUT
    recipe(mem)
    save(mem, display=CUR)
    out = PE.export(mem, "rev-table", "xlsx")
    assert out["format"] == "xlsx" and out["rows"] >= 1 and out["recorded"]
    assert os.path.dirname(out["output"]).endswith(os.sep + "outputs") and os.path.isfile(out["output"])
    ws = openpyxl.load_workbook(out["output"]).worksheets[0]
    assert [c.value for c in ws[3]] == ["Company", "Revenue (EUR)", "As of", "Reviewed", "Source"]
    assert ws["F4"].value is None and ws["E4"].value  # a cited source on every row
    assert any(r["file"] == out["file"] for r in TR.outputs_listing()["outputs"])
    rec = [r for r in OUT.latest(mem._store()) if r["file"] == out["file"]][0]
    assert rec["kind"] == "xlsx" and rec["sources"] and not rec["status"]["stale"]
    c = PE.export(mem, "rev-table", "csv")
    assert c["file"].endswith(".csv") and c["file"] != out["file"]


def test_redacting_a_source_forgets_the_record_not_the_file(mem):
    from canongraph.templates import outputs as OUT
    recipe(mem)
    save(mem, display=CUR)
    out = PE.export(mem, "rev-table", "csv")
    docs = {s["doc_id"] for r in OUT.latest(mem._store()) for s in r["sources"]}
    assert docs
    for d in docs:
        mem.redact(d)
    assert not [r for r in OUT.latest(mem._store()) if r["file"] == out["file"]]
    assert os.path.isfile(out["output"])        # the person's file is theirs to delete


def test_refused_on_problems_withheld_unknown_and_bad_format(mem):
    recipe(mem)
    mem.panel_save(name="bad", title="Bad", recipe="rev", display={"type": "table", "options": {
        "columns": [{"key": "nope", "label": "X"}]}}, validate=False)
    with pytest.raises(PE.ExportError) as e:
        PE.export(mem, "bad", "xlsx")
    assert e.value.code == "not_exportable" and "Nothing was exported" in str(e.value)
    with pytest.raises(PE.ExportError) as e:
        PE.export(mem, "ghost", "csv")
    assert e.value.code == "not_found"
    save(mem)
    with pytest.raises(PE.ExportError):
        PE.export(mem, "rev-table", "docx")
    mem.redact("brindle-note.md")  # nothing named it: still fine
    assert not os.path.isdir(os.path.join(mem._resolved().data_dir, "outputs")) or not [
        f for f in os.listdir(os.path.join(mem._resolved().data_dir, "outputs")) if f.startswith("bad")]
    held = {"name": "w", "title": "w", "state": "withheld", "rows": [], "problems": ["withheld"], "display": {"type": "table"}}
    with pytest.raises(PE.ExportError):
        PE.export(mem, "w", "csv", run=held)


def test_read_only_refuses(mem, monkeypatch):
    recipe(mem)
    save(mem)
    monkeypatch.setenv("CG_READ_ONLY", "1")
    with pytest.raises(PE.ExportError):
        PE.export(mem, "rev-table", "csv")


def test_row_cap_is_the_panels_and_says_so(mem, tmp_path):
    from canongraph import panels as P
    rows = [{"entity": f"Co {i}", "value": i, "doc_id": "d.md"} for i in range(P.MAX_ROWS + 25)]
    shaped = P.shape(TABLE, rows)
    run = {"name": "big", "title": "Big", "state": "fresh", "ran_at": None, "problems": [], "display": TABLE,
           "rows": shaped["rows"], "truncated": shaped["truncated"], "uncited_rows": 0}
    out = PE.export(mem, "big", "csv", run=run, outputs_dir=str(tmp_path / "o"))
    assert out["rows"] == P.MAX_ROWS and out["truncated"] is True
    x = PE.export(mem, "big", "xlsx", run=run, outputs_dir=str(tmp_path / "o"))
    import openpyxl
    wb = openpyxl.load_workbook(x["output"])
    assert "limit" in {r[0].value: r[1].value for r in wb["About"].iter_rows()}["Rows"]


def test_rest_export_and_open_route_listed(mem):
    from starlette.testclient import TestClient
    from canongraph.server_rest import build_rest_app
    recipe(mem)
    save(mem, display=CUR)
    c = TestClient(build_rest_app())
    r = c.post("/v1/panels/rev-table/export", json={"format": "csv"})
    assert r.status_code == 200 and r.json()["file"].endswith(".csv")
    assert c.post("/v1/panels/rev-table/export", json={}).json()["format"] == "xlsx"
    assert c.post("/v1/panels/rev-table/export", json={"format": "pdf"}).status_code == 400
    assert c.post("/v1/panels/ghost/export", json={"format": "csv"}).status_code == 404
    assert c.get("/v1/outputs").json()["count"] >= 2


def test_agent_action_is_a_gated_write(mem):
    from canongraph import slim
    recipe(mem)
    save(mem, display=CUR)
    acts = slim._manage_table() if hasattr(slim, "_manage_table") else None
    from canongraph.templates import service as SV
    assert SV.ACTIONS["panel_export"][1] == "write"
    out = SV.panel_export("rev-table", "csv")
    assert out["file"].endswith(".csv")
    assert "error" in SV.panel_export("ghost", "csv")
