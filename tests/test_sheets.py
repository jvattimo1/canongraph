"""Workbooks as data (CG 3.0, cg30/sheets): the robust reader, table regions, the `tables` tool.

Every guard here was checked by a DELIBERATE BREAK — the mutation named in its docstring was
applied, the test seen to fail, and the mutation reverted.
"""
import datetime as dt
import io
import re
import time
import zipfile

import pytest

from canongraph.extract import from_bytes


# ── fixtures ──────────────────────────────────────────────────────────────────────────────────

def _save(wb) -> bytes:
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


def _patch_part(data: bytes, part: str, fn) -> bytes:
    zin = zipfile.ZipFile(io.BytesIO(data))
    out = io.BytesIO()
    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as z:
        for it in zin.infolist():
            body = zin.read(it.filename)
            if it.filename == part:
                body = fn(body)
            z.writestr(it, body)
    return out.getvalue()


def _break_names(data: bytes) -> bytes:
    bad = (b'<definedNames><definedName name="_xlnm.Print_Titles" localSheetId="0">#N/A'
           b'</definedName></definedNames>')
    return _patch_part(data, "xl/workbook.xml", lambda b: b.replace(b"<definedNames/>", b"")
                       .replace(b"</sheets>", b"</sheets>" + bad))


def savings_book() -> bytes:
    """The cost-savings layout measured on a real summary: header, a blank row, phase sections,
    actions, an UNLABELLED subtotal after a blank row, a labelled grand total after blank rows, and
    a status block side by side."""
    from openpyxl import Workbook
    wb = Workbook()
    ws = wb.active
    ws.title = "COST SAVINGS"
    ws["A1"] = "Cost savings programme"
    for j, h in enumerate(["ID", "Action", "Phase", "Status", "Annual saving ($)"]):
        ws.cell(row=3, column=1 + j, value=h)
    r = 5
    data = {"Phase 1": [("A1", "Cloud", "Committed", 100.0), ("A2", "Seats", "Pending", 50.0)],
            "Phase 2": [("B1", "Offices", "Committed", 300.0), ("B2", "Teams", "Identified", 25.0),
                        ("B3", "Vendors", "Pending", 75.0)]}
    for phase, acts in data.items():
        ws.cell(row=r, column=1, value=phase)
        r += 1
        for a, name, st, v in acts:
            for j, x in enumerate([a, name, phase, st, v]):
                c = ws.cell(row=r, column=1 + j, value=x)
                if j == 4:
                    c.number_format = '"$"#,##0'
            r += 1
        r += 1
        ws.cell(row=r, column=5, value=sum(v for *_x, v in acts))   # unlabelled subtotal
        r += 2
    r += 2
    ws.cell(row=r, column=2, value="Total programme")
    ws.cell(row=r, column=5, value=550.0)
    for j, h in enumerate(["Status", "Count"]):
        ws.cell(row=3, column=8 + j, value=h)
    for i, (st, n) in enumerate([("Committed", 2), ("Pending", 2), ("Identified", 1)]):
        ws.cell(row=4 + i, column=8, value=st)
        ws.cell(row=4 + i, column=9, value=n)
    return _save(wb)


def pl_book() -> bytes:
    """A P&L: a merged fiscal-year heading over 'Actual'/'Budget' month columns (repeating
    labels), a units row, a blank-headed row-label column, a hidden sheet, percentages."""
    from openpyxl import Workbook
    wb = Workbook()
    ws = wb.active
    ws.title = "P&L"
    ws["A1"] = "Profit and loss"
    ws.cell(row=3, column=2, value="FY26")
    ws.merge_cells(start_row=3, start_column=2, end_row=3, end_column=3)
    ws.cell(row=3, column=4, value="FY27")
    ws.merge_cells(start_row=3, start_column=4, end_row=3, end_column=5)
    for j, h in enumerate(["Actual", "Budget", "Actual", "Budget"]):
        ws.cell(row=4, column=2 + j, value=h)
    for j in range(4):
        ws.cell(row=5, column=2 + j, value="USD")
    for i, (line, vals) in enumerate([("Revenue", [10.0, 11.0, 12.0, 13.0]),
                                      ("Costs", [-4.0, -4.5, -5.0, -5.5]),
                                      ("Margin %", [0.6, 0.59, 0.58, 0.577])]):
        ws.cell(row=6 + i, column=1, value=line)
        for j, v in enumerate(vals):
            c = ws.cell(row=6 + i, column=2 + j, value=v)
            if line.endswith("%"):
                c.number_format = "0.0%"
    hid = wb.create_sheet("Workings")
    hid.sheet_state = "hidden"
    hid.append(["Driver", "Value"])
    hid.append(["Growth", 0.1])
    return _save(wb)


def tb_book(tabs: int = 40, rows: int = 120) -> bytes:
    """A trial-balance workbook: many tabs, accounts x per-entity numeric blocks behind spacer
    columns — the shape that used to become thousands of chunks."""
    from openpyxl import Workbook
    wb = Workbook()
    wb.remove(wb.active)
    for k in range(tabs):
        ws = wb.create_sheet(f"TB {k + 1}")
        for e in range(3):
            ws.cell(row=1, column=3 + e * 3, value=f"Entity {e + 1}")
            ws.cell(row=2, column=3 + e * 3, value="Debit")
            ws.cell(row=2, column=4 + e * 3, value="Credit")
        for a in range(rows):
            ws.cell(row=3 + a, column=1, value=1000 + a)
            ws.cell(row=3 + a, column=2, value=f"Account {1000 + a}")
            for e in range(3):
                ws.cell(row=3 + a, column=3 + e * 3, value=float(a * 10 + e))
                ws.cell(row=3 + a, column=4 + e * 3, value=float(a + e))
    return _save(wb)


def _tables(doc):
    return {(t["sheet"], t["range"]): t for t in doc.tables}


# ── the reader ──────────────────────────────────────────────────────────────────────────────

def test_broken_defined_names_are_repaired_in_memory_not_failed():
    """Deliberate break: `open_workbook` without the strip-and-retry -> this raises ValueError
    ("could not assign names"), the failure that kept most real finance workbooks out."""
    import openpyxl
    data = _break_names(savings_book())
    with pytest.raises(Exception):                      # the fixture really is broken
        openpyxl.load_workbook(io.BytesIO(data), read_only=True, data_only=True)
    doc = from_bytes(data, "plan.xlsx")
    assert doc.meta["repairs"] == ["defined_names_removed"]
    assert doc.tables and doc.inventory["repairs"] == ["defined_names_removed"]


def test_a_workbook_with_thousands_of_defined_names_is_stripped_before_the_first_load(monkeypatch):
    from canongraph.extract import workbook as W
    monkeypatch.setattr(W, "MAX_DEFINED_NAMES", 0)
    names = b"".join(b'<definedName name="n%d">Sheet!$A$1</definedName>' % i for i in range(5))
    data = _patch_part(savings_book(), "xl/workbook.xml",
                       lambda b: b.replace(b"<definedNames/>", b"").replace(
                           b"</sheets>", b"</sheets><definedNames>" + names + b"</definedNames>"))
    doc = from_bytes(data, "x.xlsx")
    assert doc.meta["repairs"] == ["defined_names_removed"]


def test_a_phantom_dimension_does_not_pad_rows_to_16k_columns():
    """Pins the reader's row source: rows come from the sheet XML's own cells, never from openpyxl's
    dimension-padded iterator, which would pad every row of this sheet to 16,384 columns."""
    data = _patch_part(savings_book(), "xl/worksheets/sheet1.xml",
                       lambda b: re.sub(rb'<dimension ref="[^"]*"/>',
                                        b'<dimension ref="A1:XFD1048576"/>', b))
    t0 = time.time()
    doc = from_bytes(data, "x.xlsx")
    assert time.time() - t0 < 10
    assert doc.inventory["sheets"][0]["max_col"] <= 9


def test_one_unreadable_sheet_is_reported_and_the_rest_is_read():
    """Deliberate break: drop both per-sheet excepts (the parse-level one in _read_sheet and the
    sheet-level one in read_workbook) -> the whole file fails."""
    from openpyxl import Workbook
    wb = Workbook()
    wb.active.title = "Good"
    wb.active.append(["Name", "Value"])
    wb.active.append(["a", 1])
    bad = wb.create_sheet("Bad")
    bad.append(["x", "y"])
    data = _patch_part(_save(wb), "xl/worksheets/sheet2.xml", lambda b: b[: len(b) // 2])
    doc = from_bytes(data, "x.xlsx")
    sheets = {s["name"]: s for s in doc.inventory["sheets"]}
    assert sheets["Bad"].get("error")
    assert not sheets["Good"].get("error") and sheets["Good"]["tables"] == 1
    assert doc.meta["sheet_errors"] == 1


def test_hidden_sheets_are_read_and_flagged():
    doc = from_bytes(pl_book(), "pl.xlsx")
    states = {s["name"]: s["state"] for s in doc.inventory["sheets"]}
    assert states == {"P&L": "visible", "Workings": "hidden"}
    hid = next(t for t in doc.tables if t["sheet"] == "Workings")
    assert hid["hidden"] is True and doc.meta["hidden_sheets"] == 1
    assert "(hidden sheet)" in doc.text


def test_xlsm_is_read_like_xlsx():
    doc = from_bytes(savings_book(), "plan.xlsm")
    assert doc.parser == "openpyxl" and doc.tables


# ── table regions ───────────────────────────────────────────────────────────────────────────

def test_sections_totals_and_unlabelled_subtotals_are_marked_not_summed():
    """Deliberate break: drop the unlabelled-subtotal rule in _one_table -> the two subtotal rows
    are data rows, and a sum of the column counts 550 twice."""
    doc = from_bytes(savings_book(), "plan.xlsx")
    main = next(t for t in doc.tables if t["range"].startswith("A3"))
    kinds = main["row_kinds"]
    assert kinds.count("section") == 2 and kinds.count("total") == 3
    data = [r for r, k in zip(main["rows"], kinds) if k is None]
    assert sum(r[4] for r in data) == 550.0
    assert main["header"][-1] == "Section"            # the derived column
    assert [r[-1] for r, k in zip(main["rows"], kinds) if k is None][:2] == ["Phase 1"] * 2
    assert main["col_units"][4] == "$"


def test_a_block_beside_a_table_is_its_own_table():
    """Deliberate break: join every column run in _col_runs -> one table spanning A:I."""
    doc = from_bytes(savings_book(), "plan.xlsx")
    ranges = sorted(t["range"] for t in doc.tables)
    assert any(r.startswith("A3:E") for r in ranges) and any(r.startswith("H3:I") for r in ranges)


def test_numeric_blocks_behind_spacer_columns_stay_with_their_row_labels():
    """Deliberate break: never join numeric-only runs in _col_runs -> three label-less tables."""
    doc = from_bytes(tb_book(tabs=1, rows=10), "tb.xlsx")
    assert len(doc.tables) == 1
    t = doc.tables[0]
    assert t["header"][:3] == ["Column A", "Column B", "Entity 1 Debit"]
    assert len(t["header"]) == 8


def test_a_merged_year_heading_over_repeating_labels_names_each_column():
    """Repeating sub-labels ("Actual"/"Budget" under each year) take the year above them; a units
    row ("USD") becomes the columns' unit, not a row of data."""
    doc = from_bytes(pl_book(), "pl.xlsx")
    t = next(t for t in doc.tables if t["sheet"] == "P&L")
    assert t["header"][1:5] == ["FY26 Actual", "FY26 Budget", "FY27 Actual", "FY27 Budget"]
    assert t["header"][0] == "Column A"
    assert t["col_units"][1:5] == ["USD"] * 4         # the units row, not a data row
    margin = next(r for r in t["rows"] if r[0] == "Margin %")
    assert margin[1] == pytest.approx(60.0)           # a 0.6 formatted as % reads 60 (%)


def test_a_value_merged_down_several_rows_labels_each_of_them():
    """Deliberate break: skip _fill_merged -> only the first of the three rows has its phase, and a
    sum by phase puts two actions under no phase."""
    from openpyxl import Workbook
    wb = Workbook()
    ws = wb.active
    ws.append(["Phase", "Action", "Saving"])
    for ph, act, v in [("Phase 1", "a", 10.0), (None, "b", 20.0), (None, "c", 30.0),
                       ("Phase 2", "d", 5.0)]:
        ws.append([ph, act, v])
    ws.merge_cells("A2:A4")
    doc = from_bytes(_save(wb), "m.xlsx")
    assert [r[0] for r in doc.tables[0]["rows"]] == ["Phase 1"] * 3 + ["Phase 2"]


def test_dates_as_column_headings_make_a_table():
    from openpyxl import Workbook
    wb = Workbook()
    ws = wb.active
    ws.append([None, None, "Line"] + [dt.datetime(2026, m, 1) for m in (1, 2, 3)])
    ws.append([None, None, "Bookings", 1.0, 2.0, 3.0])
    ws.append([None, None, "Churn", 0.5, 0.25, 0.75])
    doc = from_bytes(_save(wb), "b.xlsx")
    assert doc.tables[0]["header"] == ["Line", "2026-01-01", "2026-02-01", "2026-03-01"]


# ── text: one region per table, bounded ─────────────────────────────────────────────────────

def test_a_40_tab_trial_balance_is_a_few_chunks_per_tab_not_thousands():
    """Before CG 3.0 this workbook's text was every row of every tab: measured 1,000+ chunks.
    Deliberate break: set CG_XLSX_REGION_CHARS huge -> the chunk count is back in the hundreds+."""
    from canongraph.chunk import chunk_spans_structured
    doc = from_bytes(tb_book(), "tb.xlsx")
    chunks = chunk_spans_structured(doc.text, doc.sections)
    assert len(doc.tables) == 40 and sum(len(t["rows"]) for t in doc.tables) == 4800
    assert len(chunks) <= 3 * 40
    assert doc.meta["rows_in_tables_only"] > 4000


def test_region_text_cells_still_cite_their_exact_characters():
    doc = from_bytes(savings_book(), "plan.xlsx")
    for t in doc.tables:
        for row, spans in zip(t["rows"], t["spans"]):
            for v, sp in zip(row, spans):
                if sp:
                    assert doc.text[sp[0]:sp[1]].lstrip("$") in (str(v), str(int(v))
                                                                 if isinstance(v, float) else "")
    assert "Table 1 on sheet COST SAVINGS" in doc.text and "Total programme" in doc.text


# ── the engine: ingest, the `tables` tool, search ───────────────────────────────────────────

@pytest.fixture()
def mem(tmp_path, monkeypatch):
    monkeypatch.setenv("CANONGRAPH_HOME", str(tmp_path / "home"))
    monkeypatch.setenv("CG_BACKEND", "embedded")
    monkeypatch.setenv("CG_DATA_DIR", str(tmp_path / "data"))
    monkeypatch.setenv("CG_TOPOLOGY", "topologies/universal.yaml")
    monkeypatch.setenv("CG_INGEST_ROOTS", str(tmp_path))
    for v in ("CG_READ_ONLY", "CG_TOKENS", "CG_AUTH_TOKEN", "CG_SPOTTER"):
        monkeypatch.delenv(v, raising=False)
    import canongraph.server as S
    S._reset_backend()
    (tmp_path / "plan.xlsx").write_bytes(_break_names(savings_book()))
    (tmp_path / "pl.xlsx").write_bytes(pl_book())
    yield S, tmp_path
    S._reset_backend()


def _savings_table(S):
    return next(t for t in S.tables(op="list", query="cost savings annual saving")["tables"]
                if t["range"].startswith("A3"))


def test_a_broken_workbook_imports_with_its_tables_and_sheets(mem):
    S, d = mem
    out = S.ingest_file(str(d / "plan.xlsx"))
    assert out["extracted"] and len(out["tables"]["created"]) == 2
    sh = S.tables(op="sheets", doc_id="plan.xlsx")
    assert [s["name"] for s in sh["sheets"]] == ["COST SAVINGS"] and len(sh["tables"]) == 2


def test_aggregate_excludes_the_sheets_own_totals_and_reports_them(mem):
    """Deliberate break: drop `"_kind" IS NULL` from service.aggregate -> 1650 (550 counted three
    times: the rows, the two subtotals, the grand total)."""
    S, d = mem
    S.ingest_file(str(d / "plan.xlsx"))
    t = _savings_table(S)
    r = S.tables(op="aggregate", table=t["table"], metrics=["sum:Annual saving"])
    assert r["rows"][0]["values"] == [550.0]
    assert r["excluded_rows"]["total_and_section_rows"] == 5
    assert [x["values"]["annual_saving"] for x in r["sheet_totals"]] == [150.0, 400.0, 550.0]
    every = S.tables(op="aggregate", table=t["table"], metrics=["sum:Annual saving"],
                     include_totals=True)
    assert every["rows"][0]["values"] == [1650.0]


def test_group_by_filters_and_cell_range_citations(mem):
    S, d = mem
    S.ingest_file(str(d / "plan.xlsx"))
    t = _savings_table(S)
    r = S.tables(op="aggregate", table=t["table"], metrics=[{"fn": "sum", "column": "Annual saving"}],
                 group_by="Status", where=[["Status", "in", ["committed", "PENDING"]]])
    got = {row["values"][0]: row["values"][1] for row in r["rows"]}
    assert got == {"Committed": 400.0, "Pending": 125.0}
    committed = next(row for row in r["rows"] if row["values"][0] == "Committed")
    assert "COST SAVINGS!E6" in committed["cells"] and "COST SAVINGS!E12" in committed["cells"]
    src = r["sources"][0]
    assert src["doc_id"] == "plan.xlsx" and src["sheet"] == "COST SAVINGS"
    assert src["range"].startswith("A3:")


def test_read_rows_by_label_with_ops_and_citations(mem):
    S, d = mem
    S.ingest_file(str(d / "plan.xlsx"))
    t = _savings_table(S)
    r = S.tables(op="read", table=t["table"], columns=["ID", "annual saving"],
                 where=[["Annual saving ($)", ">=", 75], ["Status", "!=", "identified"]],
                 order_by="-Annual saving", include_totals=False)
    assert [row["values"][1] for row in r["rows"]] == ["B1", "A1", "B3"]
    assert all(row["citations"] and row["cells"] for row in r["rows"])
    assert r["matched_rows"] == 3


def test_column_errors_name_the_columns(mem):
    S, d = mem
    S.ingest_file(str(d / "plan.xlsx"))
    t = _savings_table(S)
    r = S.tables(op="aggregate", table=t["table"], metrics=["sum:Nope"])
    assert r["code"] == "unknown_column" and "annual_saving" in r["error"]
    r = S.tables(op="aggregate", table=t["table"], metrics=["sum:Status"])
    assert r["code"] == "not_numeric"


def test_sql_is_read_only_allowlisted_and_time_limited(mem, monkeypatch):
    """Deliberate break: remove the wall-clock check from sql._execute -> the cross join runs
    for minutes."""
    S, d = mem
    S.ingest_file(str(d / "plan.xlsx"))
    t = _savings_table(S)["table"]
    assert S.tables(op="sql", sql="DELETE FROM " + t)["code"] == "invalid_sql"
    assert S.tables(op="sql", sql="SELECT * FROM event_log")["code"] == "not_allowed"
    monkeypatch.setenv("CG_TABLE_QUERY_TIMEOUT_S", "0.05")
    monkeypatch.setenv("CG_TABLE_QUERY_MAX_STEPS", "100000000")
    slow = (f'SELECT count(*) FROM "{t}" a, "{t}" b, "{t}" c, "{t}" d, "{t}" e, "{t}" f, '
            f'"{t}" g, "{t}" h')
    t0 = time.time()
    r = S.tables(op="sql", sql=slow)
    assert r["code"] == "too_expensive" and time.time() - t0 < 5


def test_search_surfaces_the_table_and_marks_table_passages(mem):
    S, d = mem
    S.ingest_file(str(d / "plan.xlsx"))
    out = S.search("cost savings by status", 5)
    hits = out.get("table_hits") or []
    assert hits and hits[0]["doc_id"] == "plan.xlsx" and hits[0]["sheet"] == "COST SAVINGS"
    assert any(p.get("table") for p in out["passages"])


def test_question_mapper_sums_do_not_count_total_rows(mem):
    """Deliberate break: drop the `_kind` condition in nlq.plan -> 1650."""
    S, d = mem
    S.ingest_file(str(d / "plan.xlsx"))
    from canongraph.tabular import service
    r = service.answer_question(S._store(), "total annual saving", allow_model=False)
    assert r is not None and r["rows"][0]["values"] == [550.0]


def test_replay_rebuilds_kinds_sheets_and_extras_identically(mem):
    S, d = mem
    S.ingest_file(str(d / "plan.xlsx"))
    S.ingest_file(str(d / "pl.xlsx"))
    conn = S._store()._conn

    def snap():
        names = sorted(r[0] for r in conn.execute(
            "SELECT name FROM sqlite_master WHERE type='table' AND name LIKE 'xt\\_%' ESCAPE '\\'"))
        return ({n: conn.execute(f'SELECT * FROM "{n}" ORDER BY _row').fetchall() for n in names},
                conn.execute("SELECT * FROM table_catalog ORDER BY sql_name").fetchall(),
                conn.execute("SELECT * FROM table_sheets ORDER BY doc_id, idx").fetchall())
    before = snap()
    S._store().replay()
    assert snap() == before and before[2]


def test_redaction_drops_the_sheet_inventory(mem):
    S, d = mem
    S.ingest_file(str(d / "plan.xlsx"))
    S.redact(doc_id="plan.xlsx")
    assert S.tables(op="sheets", doc_id="plan.xlsx")["sheets"] == []
    assert S.tables(op="list")["tables"] == []


def test_an_older_table_event_without_the_new_fields_still_applies():
    import sqlite3
    from canongraph.tabular import project
    conn = sqlite3.connect(":memory:")
    project.apply(conn, {"doc_id": "d", "tables": [{
        "table_id": "t", "sql_name": "xt_old_abc123", "title": "old", "sheet": None,
        "page": None, "header_row": 1, "columns": [{"name": "a", "label": "A", "type": "INTEGER",
                                                    "unit": None}],
        "rows": [[1], [2]], "raw": [["1"], ["2"]], "src_rows": [2, 3], "src_cols": ["A"],
        "spans": [[None], [None]], "row_count": 2, "truncated": False}]})
    assert conn.execute('SELECT SUM(a), COUNT("_kind") FROM xt_old_abc123').fetchone() == (3, 0)
    assert project.catalog(conn)[0]["totals"] == 0


def test_rest_read_aggregate_and_sheets(mem, monkeypatch):
    from starlette.testclient import TestClient
    S, d = mem
    S.ingest_file(str(d / "plan.xlsx"))
    monkeypatch.setenv("CG_AUTH_TOKEN", "tok")
    monkeypatch.setenv("CG_READ_ONLY", "1")            # reads keep working under read-only
    c = TestClient(S.build_http_app())
    h = {"Authorization": "Bearer tok"}
    t = _savings_table(S)["table"]
    r = c.post("/api/v1/tables/aggregate", headers=h,
               json={"table": t, "metrics": ["sum:Annual saving"], "group_by": "Phase"})
    assert r.status_code == 200 and {x["values"][0] for x in r.json()["rows"]} == {"Phase 1",
                                                                                  "Phase 2"}
    r = c.post("/api/v1/tables/read", headers=h, json={"table": t, "limit": 2})
    assert r.status_code == 200 and len(r.json()["rows"]) == 2
    r = c.get("/api/v1/tables/sheets?doc_id=plan.xlsx", headers=h)
    assert r.status_code == 200 and r.json()["sheets"][0]["name"] == "COST SAVINGS"
    r = c.post("/api/v1/tables/aggregate", headers=h, json={"table": t, "metrics": ["sum:nope"]})
    assert r.status_code == 400


def test_the_cell_budget_is_shared_fairly_and_the_inventory_survives_it(monkeypatch):
    """Deliberate break: restore the first-come budget (break at room == 0) -> the small tables
    after the big one vanish, and so does the sheet inventory listed after them."""
    from canongraph.tabular import model
    monkeypatch.setenv("CG_TABLE_MAX_CELLS", "1000")
    big = {"sheet": "Cube", "header": ["a", "b"], "rows": [[i, i] for i in range(2000)]}
    small = [{"sheet": f"S{k}", "header": ["x", "y"], "rows": [[1, 2], [3, 4]]} for k in range(5)]
    inv = {"inventory": "sheets", "sheets": [{"name": "Cube"}], "repairs": []}
    p = model.build_payload("d", None, "d.xlsx", [big] + small + [inv])
    assert len(p["tables"]) == 6 and p["sheets"] == [{"name": "Cube"}]
    cube = p["tables"][0]
    assert cube["truncated"] and cube["row_count"] == (1000 - 5 * 4) // 2
    assert all(not t["truncated"] for t in p["tables"][1:])


def test_discovery_ranks_by_sheet_caption_and_column_labels_with_related_words(mem):
    """'headcount by department' finds the per-employee salaries tab (Name, Department) over an
    overheads tab that also has a Department column. Deliberate break: empty _RELATED -> the
    overheads tab ranks first."""
    from openpyxl import Workbook
    S, d = mem
    wb = Workbook()
    oh = wb.active
    oh.title = "Overheads"
    oh.append(["GL code", "Department", "Cost line", "Amount"])
    for i in range(30):
        oh.append([4000 + i, f"Dept {i % 4}", f"Line {i}", float(i)])
    sal = wb.create_sheet("Salaries")
    sal.append(["Name", "Department", "Salary"])
    for i in range(10):
        sal.append([f"Person {i}", f"Dept {i % 3}", 50000.0])
    (d / "book.xlsx").write_bytes(_save(wb))
    S.ingest_file(str(d / "book.xlsx"))
    top = S.tables(op="list", query="headcount by department")["tables"][0]
    assert top["sheet"] == "Salaries"
    r = S.tables(op="aggregate", table=top["table"], metrics=["count"], group_by="Department")
    assert sum(x["values"][1] for x in r["rows"]) == 10


# ── cg92: a column of numbers with a few "TBD" cells still adds up ───────────────────────────

def _mixed_book() -> bytes:
    from openpyxl import Workbook
    wb = Workbook()
    ws = wb.active
    ws.title = "Services"
    ws.append(["Service", "Owner", "Monthly cost (k$)"])
    for name, owner, cost in (("Payroll run", "Finance", "$4.50"), ("Help desk", "IT", 10),
                              ("Network", "IT", "1,200.25"), ("Label design", "Marketing", "TBD"),
                              ("Archive", "IT", None), ("Hosting", "IT", "(3.75)"),
                              ("Audit support", "Finance", "tbc")):
        ws.append([name, owner, cost])
    return _save(wb)


def test_a_text_column_of_numbers_is_summed_and_the_cells_left_out_are_named(mem):
    S, d = mem
    (d / "services.xlsx").write_bytes(_mixed_book())
    S.ingest_file(str(d / "services.xlsx"))
    t = S.tables(op="list", doc_id="services.xlsx")["tables"][0]
    col = next(c for c in t["columns"] if c["label"].startswith("Monthly cost"))
    assert col["type"] == "TEXT"                      # the reason this needed handling
    r = S.tables(op="aggregate", table=t["table"], metrics=["sum:Monthly cost (k$)", "count"])
    assert r["rows"][0]["values"] == [pytest.approx(4.50 + 10 + 1200.25 - 3.75), 7]
    left = r["not_numbers"][0]
    assert left["column"] == col["name"] and left["cells"] == 2 and left["blank"] == 1
    assert sorted(x["text"] for x in left["examples"]) == ["TBD", "tbc"]
    by = S.tables(op="aggregate", table=t["table"], metrics=["sum:Monthly cost (k$)"],
                  group_by=["Owner"])
    got = {row["values"][0]: row["values"][1] for row in by["rows"]}
    assert got["IT"] == pytest.approx(10 + 1200.25 - 3.75) and got["Finance"] == pytest.approx(4.5)


def test_a_column_with_no_numbers_still_refuses_a_sum(mem):
    S, d = mem
    (d / "services.xlsx").write_bytes(_mixed_book())
    S.ingest_file(str(d / "services.xlsx"))
    t = S.tables(op="list", doc_id="services.xlsx")["tables"][0]
    r = S.tables(op="aggregate", table=t["table"], metrics=["sum:Owner"])
    assert r["code"] == "not_numeric"


def test_order_by_accepts_a_metric_name_only_if_the_query_made_it():
    from canongraph.tabular.service import TableToolError, _order_sql
    t = {"sql_name": "xt_demo", "columns": [{"name": "amount", "label": "Amount", "type": "REAL"}]}
    assert _order_sql(t, "-amount") == ' ORDER BY "amount" DESC'
    assert _order_sql(t, "__metric_1", aliases=["__metric_1"]) == ' ORDER BY "__metric_1"'
    for bad in ('__metric" , (SELECT 1) --', "__metric_1"):
        with pytest.raises(TableToolError) as e:
            _order_sql(t, bad)
        assert e.value.code == "unknown_column"
