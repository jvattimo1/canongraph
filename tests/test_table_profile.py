"""Graph 2.0 B1 — table profile, header signature and mapping spec. Synthetic tables only.

The bug this guards: on a cube / pivot sheet the dataset's `columns` property filled with period
label rows ("2023 Q4 2 202302, 22Q4") and on a sheet with a merged title the title was the header.
A dataset lists real header labels, nothing else — never a period, a title, a placeholder or a cell
of data.

DELIBERATE-BREAK checks (each applied, seen to fail, reverted):
  * `mapped_labels` not skipping `c["period"]` columns -> test_cube_columns_are_labels_only fails.
  * `_repeated_title` returning False -> test_merged_title_rows_are_captions fails.
  * `header_looks_like_data` returning None -> test_headerless_csv_puts_no_data_in_columns fails.
  * `header_signature` hashing every period label -> test_signature_survives_a_new_month fails.
  * `_data_like_row` returning False -> test_numbers_over_numbers_is_not_a_header fails.
  * `_merge_followers` returning an empty set -> test_merged_title_rows_are_captions fails.
"""
import io

import pytest

openpyxl = pytest.importorskip("openpyxl")

from canongraph.extract.text import extract_csv
from canongraph.extract.workbook import extract as extract_xlsx
from canongraph.tabular import mapspec as MS
from canongraph.tabular import profile as P
from canongraph.tabular.graph import dataset_events
from canongraph.tabular.model import build_payload
from canongraph.topology import load_topology


def _xlsx(sheets):
    """`{sheet: [(row, col, value), ...] | callable(ws)}` -> ExtractedDoc."""
    wb = openpyxl.Workbook()
    wb.remove(wb.active)
    for name, fill in sheets.items():
        ws = wb.create_sheet(name)
        fill(ws)
    buf = io.BytesIO()
    wb.save(buf)
    return extract_xlsx(buf.getvalue(), "t.xlsx")


def _payload(doc, name="t.xlsx"):
    return build_payload("doc1", "v1", name, doc.tables)


def _topo():
    return load_topology("topologies/universal.yaml")


def _cube(ws, months=12, start_year=2024):
    """Five stacked heading rows (fiscal label, year, quarter, month number, YYYYMM) over a label
    column, an account column, a type column and `months` month columns."""
    ws.cell(1, 1, "ARR cube (synthetic)")
    heads = {2: "Fiscal", 3: "Year", 4: "Quarter", 5: "Month"}
    for r, t in heads.items():
        ws.cell(r, 1, None)
    ws.cell(6, 2, "Account")
    ws.cell(6, 3, "Type")
    for k in range(months):
        y, m = start_year + k // 12, k % 12 + 1
        c = 4 + k
        ws.cell(2, c, f"{str(y)[2:]}Q{(m - 1) // 3 + 1}")
        ws.cell(3, c, y)
        ws.cell(4, c, f"Q{(m - 1) // 3 + 1}")
        ws.cell(5, c, m)
        ws.cell(6, c, y * 100 + m)
    for i in range(1, 7):
        ws.cell(6 + i, 2, f"Customer {i} Ltd")
        ws.cell(6 + i, 3, "Government" if i % 2 else "Commercial")
        for k in range(months):
            ws.cell(6 + i, 4 + k, 12345.5 * i + k * 17)


# ── periods ──────────────────────────────────────────────────────────────────────────────────

@pytest.mark.parametrize("label,expect", [
    ("201504", "2015-04"), ("15Q1", "FY15-Q1"), ("Q1 2024", "FY24-Q1"), ("2023-06-30", "2023-06-30"),
    ("Jan-24", "2024-01"), ("FY25", "FY25"), ("2026", "FY26"), ("Dec 2025", "2025-12"),
    ("Total", None), ("Actual", None), ("Start Date", None), ("12", None), ("Company Name", None),
    ("LTM", None), ("", None), ("(000s $)", None), ("Owner", None),
])
def test_period_labels(label, expect):
    assert P.period_of(label) == expect


# ── cube / pivot ─────────────────────────────────────────────────────────────────────────────

def test_cube_columns_are_labels_only():
    doc = _xlsx({"Cube": _cube})
    t = _payload(doc)["tables"][0]
    prof = P.profile_table(t)
    assert prof["periods"]["count"] == 12
    assert (prof["periods"]["first"], prof["periods"]["last"]) == ("2024-01", "2024-12")
    labels = P.mapped_labels(prof)
    assert labels == ["Account", "Type"]
    spec = MS.build_spec(prof, t["rows"])
    assert spec["kind"] == "wide_time_series" and MS.validate_spec(spec) == []
    assert spec["columns"] == ["Account", "Type"]
    assert spec["header_rows"] == [2, 3, 4, 5, 6] and spec["body_starts"] == 7
    assert spec["period"]["axis"] == "columns" and spec["period"]["header_row"] == 6
    # no data cell, no period label, no code ever reaches the dataset's `columns`
    ev, _why = dataset_events(_topo(), _FakeStore(), {"doc_id": "d", "tables": [t]})
    cols = ev[0]["payload"]["properties"]["columns"]
    assert cols == "Account, Type"
    assert not any(ch.isdigit() for ch in cols)


def test_signature_survives_a_new_month():
    a = _payload(_xlsx({"Cube": lambda ws: _cube(ws, 12)}))["tables"][0]
    b = _payload(_xlsx({"Cube": lambda ws: _cube(ws, 13)}))["tables"][0]
    sa, sb = (P.header_signature(P.profile_table(x)) for x in (a, b))
    assert sa == sb and len(sa) == 16
    other = _payload(_xlsx({"Renamed": lambda ws: _cube(ws, 12)}))["tables"][0]
    assert P.header_signature(P.profile_table(other)) != sa


def test_signature_changes_with_a_header():
    def sheet(h):
        def fill(ws):
            for j, v in enumerate(h, start=1):
                ws.cell(1, j, v)
            for i in range(2, 5):
                ws.cell(i, 1, f"Row {i}")
                ws.cell(i, 2, i * 10)
        return fill
    p1 = _payload(_xlsx({"S": sheet(["Name", "Amount"])}))["tables"][0]
    p2 = _payload(_xlsx({"S": sheet(["Name", "Revenue"])}))["tables"][0]
    p3 = _payload(_xlsx({"S": sheet(["name ", "AMOUNT"])}))["tables"][0]
    sig = lambda t: P.header_signature(P.profile_table(t))      # noqa: E731
    assert sig(p1) != sig(p2)
    assert sig(p1) == sig(p3)                      # case and spacing are not a different header


def test_bookings_matrix_with_dates_over_units_label():
    def fill(ws):
        ws.cell(4, 1, "(000s $)")
        for k in range(8):
            ws.cell(4, 2 + k, __import__("datetime").date(2024, k + 1, 28))
        for i, bu in enumerate(["Alpha", "Beta", "Gamma", "Total"]):
            ws.cell(5 + i, 1, bu)
            for k in range(8):
                ws.cell(5 + i, 2 + k, 100 * (i + 1) + k)
    t = _payload(_xlsx({"Exit": fill}))["tables"][0]
    spec = MS.spec_for_table(t)["spec"]
    assert spec["kind"] == "wide_time_series"
    assert spec["columns"] == ["(000s $)"]
    assert spec["measures"][0]["scale"] == 1000 and spec["measures"][0]["unit"] == "USD"
    assert spec["skip_rows"] == ["Total*"]


# ── titles and banners ───────────────────────────────────────────────────────────────────────

def test_merged_title_rows_are_captions():
    def fill(ws):
        ws.cell(1, 1, "SUPPLIER SCHEDULE, SYNTHETIC EXAMPLE")
        ws.merge_cells(start_row=1, start_column=1, end_row=1, end_column=4)
        ws.cell(2, 1, "Prepared for the review")
        ws.merge_cells(start_row=2, start_column=1, end_row=2, end_column=4)
        for j, h in enumerate(["Supplier", "Service", "Start", "Notes"], start=1):
            ws.cell(3, j, h)
        ws.cell(4, 1, "Harbor Data Ltd")
        ws.cell(4, 2, "Feed")
        ws.cell(4, 3, "2024-01-01")
        ws.cell(4, 4, "n/a")
        ws.cell(5, 1, "North Signal Inc")
        ws.cell(5, 2, "Alerts")
        ws.cell(5, 3, "2024-02-01")
        ws.cell(5, 4, "x")
    doc = _xlsx({"Schedule": fill})
    t = _payload(doc)["tables"][0]
    assert t["header_rows"] == 1 and t["header_row"] == 3 if "header_row" in t else True
    spec = MS.spec_for_table(t)["spec"]
    assert spec["columns"] == ["Supplier", "Service", "Start", "Notes"]
    assert spec["header_rows"] == [3]
    assert "SCHEDULE" in (t.get("caption") or "")
    # the merge fill repeats a title in every cell it spans; the sheet's text says it once as a
    # line and once more in the table's caption (a text 18 columns wide bloated the document and
    # moved the subject inference) — exactly two, not one per merged column
    assert doc.text.count("SUPPLIER SCHEDULE, SYNTHETIC EXAMPLE") == 2


def test_single_cell_title_row():
    def fill(ws):
        ws.cell(1, 1, "Headcount by team")
        ws.cell(3, 1, "Team")
        ws.cell(3, 2, "People")
        for i, (a, b) in enumerate([("Platform", 12), ("Data", 7), ("Sales", 9)], start=4):
            ws.cell(i, 1, a)
            ws.cell(i, 2, b)
    t = _payload(_xlsx({"S": fill}))["tables"][0]
    assert MS.spec_for_table(t)["spec"]["columns"] == ["Team", "People"]


def test_banner_rows_with_gaps_are_captions():
    def fill(ws):
        for c in range(1, 5):
            ws.cell(1, c, "Stage definitions and the probability framework")
        for c in range(6, 9):
            ws.cell(1, c, "Additional scenario: midpoint weighting")
        for j, h in enumerate(["Stage", "Description", "Count", "", "Value", "Share"], start=1):
            if h:
                ws.cell(2, j, h)
        for i, s in enumerate(["Qualification", "Diagnostic", "Proposal"], start=3):
            ws.cell(i, 1, s)
            ws.cell(i, 2, "text about the stage")
            ws.cell(i, 3, i)
            ws.cell(i, 5, 1000 * i)
            ws.cell(i, 6, 0.1 * i)
    t = _payload(_xlsx({"S": fill}))["tables"][0]
    cols = MS.spec_for_table(t)["spec"]["columns"]
    assert "Stage" in cols and not any("framework" in c.lower() for c in cols)


def test_numbers_over_numbers_is_not_a_header():
    def fill(ws):
        rows = [("New", 2, 7, 3, 3, 3), ("Upsell", 170, 110, 151, 132, 100),
                ("Churn", 4, 5, 6, 7, 8)]
        for i, r in enumerate(rows, start=1):
            for j, v in enumerate(r, start=1):
                ws.cell(i, j, v)
    doc = _xlsx({"S": fill})
    for t in doc.tables:                            # whatever is kept, no data row is its header
        assert t["header"][0] not in ("New", "Upsell", "Churn")


# ── headerless / title CSV ───────────────────────────────────────────────────────────────────

def test_headerless_csv_puts_no_data_in_columns():
    csv = ("Harbor Co,Jane Roe,2024-01-05,1200\nNorth Ltd,John Poe,2024-02-11,830\n"
           "West LLC,Ann Lee,2024-03-02,990\n")
    doc = extract_csv(csv.encode(), "d.csv")
    t = _payload(doc, "d.csv")["tables"][0]
    assert t["headerless"] is True
    assert t["row_count"] == 3                       # the first row stayed a body row
    prof = P.profile_table(t)
    spec = MS.build_spec(prof, t["rows"])
    assert spec["headerless"] and spec["columns"] == [] and spec["header_rows"] == []
    assert MS.validate_spec(spec) == []
    ev, _ = dataset_events(_topo(), _FakeStore(), {"doc_id": "d", "tables": [t]})
    assert "columns" not in ev[0]["payload"]["properties"]      # an empty value is not written
    blob = repr(ev)
    for cell in ("Harbor Co", "Jane Roe", "1200"):
        assert cell not in blob.replace("t_", "")  # no data cell reaches the node


def test_real_csv_header_is_kept():
    doc = extract_csv(b"Account,Owner,Amount\nHarbor Co,Jane Roe,1200\nNorth Ltd,John Poe,830\n",
                      "d.csv")
    t = _payload(doc, "d.csv")["tables"][0]
    assert not t.get("headerless")
    assert MS.spec_for_table(t)["spec"]["columns"] == ["Account", "Owner", "Amount"]


def test_title_row_csv_never_puts_the_title_or_data_in_columns():
    txt = "Quarterly report\n\nAccount,Owner,Amount\nHarbor Co,Jane Roe,1200\nNorth Ltd,John Poe,830\n"
    doc = extract_csv(txt.encode(), "d.csv")
    t = _payload(doc, "d.csv")["tables"][0]
    assert [c["label"] for c in t["columns"]] == ["Account", "Owner", "Amount"]
    assert t["row_count"] == 2 and t["header_row"] == 3
    assert MS.spec_for_table(t)["spec"]["columns"] == ["Account", "Owner", "Amount"]


def test_a_year_heading_over_numbers_is_a_header():
    doc = extract_csv(b"Account,2024,2025\nHarbor Co,100,120\nNorth Ltd,50,60\n", "d.csv")
    t = _payload(doc, "d.csv")["tables"][0]
    assert not t.get("headerless")


def test_notes_block_is_not_a_table_of_columns():
    prof = P.profile_table({"header": ["1.)", "The company has a branch office in the territory of Exampleland"],
                            "rows": [["2.)", "A second note that reads like a sentence of prose here"],
                                     ["3.)", "A third note of the same kind and the same shape"]]})
    assert prof["headerless"] and P.mapped_labels(prof) == []


# ── the spec ─────────────────────────────────────────────────────────────────────────────────

def test_record_list_spec():
    def fill(ws):
        for j, h in enumerate(["Opportunity Name", "Account", "Owner", "ARR ($)", "Stage", "Close Date"],
                              start=1):
            ws.cell(1, j, h)
        stages = ["Won", "Lost", "Open"]
        for i in range(2, 32):
            ws.cell(i, 1, f"Deal Number {i}")
            ws.cell(i, 2, f"Account Holdings {i % 7} Ltd")
            ws.cell(i, 3, ["Jane Roe", "John Poe", "Ann Lee"][i % 3])
            ws.cell(i, 4, 12500 * i)
            ws.cell(i, 5, stages[i % 3])
            ws.cell(i, 6, __import__("datetime").date(2024, 1 + i % 12, 1))
        ws.cell(32, 1, "Total")
        ws.cell(32, 4, 99999)
    t = _payload(_xlsx({"Pipeline": fill}))["tables"][0]
    spec = MS.spec_for_table(t)["spec"]
    assert spec["kind"] == "record_list" and MS.validate_spec(spec) == []
    assert spec["record_column"] == "Opportunity Name"
    assert spec["entity_columns"]["Account"]["type"] == "organization"
    assert spec["entity_columns"]["Account"]["rel"] == "customer_of"
    assert spec["entity_columns"]["Owner"]["type"] == "person"
    assert spec["group_columns"].get("Stage") == "category"
    m = next(x for x in spec["measures"] if x["column"] == "ARR ($)")
    assert m["measure"] == "arr" and m["unit"] == "USD" and m["scale"] == 1
    assert spec["period"] == {"axis": "column", "column": "Close Date"}
    assert spec["skip_rows"] == ["Total*"]
    assert spec["admission"] == {"all": True}                  # 7 accounts: all admitted
    assert spec["signature"] == P.header_signature(P.profile_table(t))


def test_long_account_lists_are_admitted_top_n():
    def fill(ws):
        for j, h in enumerate(["Account", "ARR ($)"], start=1):
            ws.cell(1, j, h)
        for i in range(2, 202):
            ws.cell(i, 1, f"Account Group {i} Ltd")
            ws.cell(i, 2, 12500 + 10 * i)
    t = _payload(_xlsx({"S": fill}))["tables"][0]
    adm = MS.spec_for_table(t)["spec"]["admission"]
    assert adm == {"top_n_by": "ARR ($)", "n": MS.ADMISSION_TOP_N}


def test_kinds_key_value_and_glossary():
    def kv(ws):
        ws.cell(1, 1, "Field")
        ws.cell(1, 2, "Value")
        for i, (a, b) in enumerate([("Fiscal year end", "March"), ("Currency", "GBP"),
                                    ("Reporting basis", "IFRS")], start=2):
            ws.cell(i, 1, a)
            ws.cell(i, 2, b)

    def gl(ws):
        ws.cell(1, 1, "Term")
        ws.cell(1, 2, "Definition")
        for i, (a, b) in enumerate([("ARR", "Annual recurring revenue"), ("NRR", "Net revenue retention"),
                                    ("GRR", "Gross revenue retention")], start=2):
            ws.cell(i, 1, a)
            ws.cell(i, 2, b)
    ts = _payload(_xlsx({"KV": kv, "GL": gl}))["tables"]
    kinds = {t["sheet"]: MS.spec_for_table(t)["spec"]["kind"] for t in ts}
    assert kinds == {"KV": "key_value", "GL": "glossary"}


def test_pivot_matrix():
    def fill(ws):
        for j, h in enumerate(["Region", "Alpha", "Beta", "Gamma", "Delta"], start=1):
            ws.cell(1, j, h)
        for i, r in enumerate(["North", "South", "East", "West"], start=2):
            ws.cell(i, 1, r)
            for j in range(2, 6):
                ws.cell(i, j, i * j)
    t = _payload(_xlsx({"S": fill}))["tables"][0]
    assert MS.spec_for_table(t)["spec"]["kind"] == "pivot"


def test_validate_spec_rejects_bad_specs():
    good = MS.spec_for_table(_payload(_xlsx({"Cube": _cube}))["tables"][0])["spec"]
    assert MS.validate_spec(good) == []
    assert MS.validate_spec({**good, "kind": "table"})
    assert MS.validate_spec({**good, "header_rows": [3, 4], "body_starts": 4})
    assert MS.validate_spec({**good, "header_rows": list(range(1, 9))})
    assert MS.validate_spec({**good, "period": {"axis": "never"}})
    assert MS.validate_spec({**good, "admission": {}})
    assert MS.validate_spec({**good, "headerless": True})
    assert MS.validate_spec({**good, "measures": [{"scale": 1}]})
    assert MS.validate_spec({**good, "entity_columns": {"A": {}}})
    assert MS.validate_spec("nope")


def test_spec_is_json_and_deterministic():
    import json
    t = _payload(_xlsx({"Cube": _cube}))["tables"][0]
    a = json.dumps(MS.spec_for_table(t)["spec"], sort_keys=True)
    b = json.dumps(MS.spec_for_table(t)["spec"], sort_keys=True)
    assert a == b


def test_profile_is_small_and_bounded():
    t = _payload(_xlsx({"Cube": lambda ws: _cube(ws, 120)}))["tables"][0]
    prof = P.profile_table(t)
    assert len(prof["header_rows"]) <= P.MAX_HEADER_ROWS
    assert all(len(r) <= P.PROMPT_COLS for r in prof["header_rows"])
    assert len(prof["body"]) <= P.BODY_SAMPLE
    assert all(len(r) <= P.PROMPT_COLS for r in prof["body"])
    assert prof["shape"] == {"rows": 6, "cols": 122}


class _FakeStore:
    def entities_by_ids(self, ids):
        return []


# ── FIX ROUND 1 ──────────────────────────────────────────────────────────────────────────────
# DELIBERATE-BREAK checks (each applied, seen to fail, reverted):
#   * `_text_mirror` returning 0 -> the all-text headerless tests fail.
#   * `_drop_data_heading_rows` a no-op in tabular/extract.py -> test_year_like_first_body_row_*.
#   * `build_spec` not setting `basis` -> test_spec_carries_a_basis.
#   * `_is_title_line` returning False in extract/text.py -> test_csv_title_line_with_two_cells.
#   * `header_signature` dropping the period granularity -> test_signature_tells_months_from_years.

_TEXT_CSV = ("Harbor Co,Jane Roe,Berlin\nNorth Ltd,John Poe,Paris\nWest LLC,Ann Lee,London\n"
             "East Inc,Sam Kay,Berlin\n")


def _no_cell_in_columns(spec, cells):
    cols = " | ".join(spec["columns"])
    for c in cells:
        assert c not in cols, (c, spec["columns"])


def test_headerless_all_text_csv_puts_no_data_in_columns():
    t = _payload(extract_csv(_TEXT_CSV.encode(), "d.csv"), "d.csv")["tables"][0]
    assert t["headerless"] is True and t["row_count"] == 4
    spec = MS.spec_for_table(t)["spec"]
    assert spec["headerless"] and spec["columns"] == [] and MS.validate_spec(spec) == []
    ev, _ = dataset_events(_topo(), _FakeStore(), {"doc_id": "d", "tables": [t]})
    assert "columns" not in ev[0]["payload"]["properties"]


def test_headerless_all_text_sheet_puts_no_data_in_columns():
    def fill(ws):
        for i, r in enumerate(_TEXT_CSV.strip().split("\n"), start=1):
            for j, v in enumerate(r.split(","), start=1):
                ws.cell(i, j, v)
    doc = _xlsx({"S": fill})
    assert doc.tables
    for t in _payload(doc)["tables"]:
        prof = P.profile_table(t)
        assert prof["headerless"]
        assert P.mapped_labels(prof) == []
        _no_cell_in_columns(MS.spec_for_table(t)["spec"], ["Harbor Co", "Jane Roe", "Berlin"])
        ev, _ = dataset_events(_topo(), _FakeStore(), {"doc_id": "d", "tables": [t]})
        assert "Harbor Co" not in repr(ev)


@pytest.mark.parametrize("head", [
    "Account,Owner,City",
    "Customer Name,Deal Owner,Home City",
    "Product,Segment,Region",
])
def test_real_all_text_header_is_still_a_header(head):
    csv = head + "\n" + _TEXT_CSV
    t = _payload(extract_csv(csv.encode(), "d.csv"), "d.csv")["tables"][0]
    assert not t.get("headerless")
    assert MS.spec_for_table(t)["spec"]["columns"] == head.split(",")


def test_year_like_first_body_row_is_not_a_second_header_row():
    def fill(ws):
        for j, h in enumerate(["Account", "Region", "Amount"], start=1):
            ws.cell(1, j, h)
        rows = [("Harbor Co", 2024, 1200), ("North Ltd", "East", 830), ("West LLC", "East", 990),
                ("East Inc", "West", 410)]
        for i, r in enumerate(rows, start=2):
            for j, v in enumerate(r, start=1):
                ws.cell(i, j, v)
    t = _payload(_xlsx({"S": fill}))["tables"][0]
    assert t.get("header_rows", 1) == 1 and t["row_count"] == 4
    spec = MS.spec_for_table(t)["spec"]
    assert spec["columns"] == ["Account", "Region", "Amount"]
    assert spec["header_rows"] == [1]


def test_year_over_text_row_in_the_body_is_not_a_second_header_row():
    def fill(ws):
        for j, h in enumerate(["Account", "Region", "Segment"], start=1):
            ws.cell(1, j, h)
        rows = [("Harbor Co", 2024, "East"), ("North Ltd", "East", "SMB"), ("West LLC", "East", "SMB"),
                ("East Inc", "West", "Ent")]
        for i, r in enumerate(rows, start=2):
            for j, v in enumerate(r, start=1):
                ws.cell(i, j, v)
    t = _payload(_xlsx({"S": fill}))["tables"][0]
    assert t.get("header_rows", 1) == 1 and t["row_count"] == 4
    spec = MS.spec_for_table(t)["spec"]
    assert spec["columns"] == ["Account", "Region", "Segment"]


def test_stacked_headings_survive_the_data_row_check():
    # a real two-row heading (year over Actual/Budget) is kept whole
    def fill(ws):
        ws.cell(1, 1, "Account")
        for j, (y, b) in enumerate([(2024, "Actual"), (2024, "Budget"), (2025, "Actual"),
                                    (2025, "Budget")], start=2):
            ws.cell(1, j, y)
            ws.cell(2, j, b)
        for i, a in enumerate(["Harbor Co", "North Ltd", "West LLC"], start=3):
            ws.cell(i, 1, a)
            for j in range(2, 6):
                ws.cell(i, j, i * j * 10)
    t = _payload(_xlsx({"S": fill}))["tables"][0]
    assert t["header_rows"] == 2


def test_a_data_row_in_a_stored_multi_row_heading_never_reaches_columns():
    # a payload written before the extractor fix: a row of data sits among the heading rows
    t = {"sheet": "S", "header": ["Account", "Region", "Segment"],
         "header_cells": [["Harbor Co", "2024", "East"], ["Account", "Region", "Segment"]],
         "header_src_rows": [1, 2],
         "rows": [["North Ltd", "East", "SMB"], ["West LLC", "East", "SMB"], ["East Inc", "West", "Ent"]]}
    prof = P.profile_table(t)
    assert prof["headerless"]
    assert P.mapped_labels(prof) == []              # nothing is listed rather than a data cell


def test_spec_carries_a_basis():
    def sheet(name, head, caption=None):
        def fill(ws):
            ws.title = name
            r0 = 1
            if caption:
                ws.cell(1, 1, caption)
                r0 = 2
            for j, h in enumerate(head, start=1):
                ws.cell(r0, j, h)
            for i in range(r0 + 1, r0 + 4):
                ws.cell(i, 1, f"Row {i}")
                ws.cell(i, 2, i * 10)
        return fill
    def spec(**kw):
        t = _payload(_xlsx({"S": sheet(**kw)}))["tables"][0]
        s = MS.spec_for_table(t)["spec"]
        assert MS.validate_spec(s) == []
        return s
    assert spec(name="Budget FY25", head=["Line", "Amount"])["basis"] == "budget"
    assert spec(name="S", head=["Line", "Amount"], caption="Actuals, audited")["basis"] == "actual"
    assert spec(name="S", head=["Line", "Forecast ($)"])["basis"] == "forecast"
    assert spec(name="S", head=["Line", "Amount"])["basis"] is None
    both = spec(name="S", head=["Line", "Actual", "Budget"])
    assert both["basis"] is None                     # two bases in one table: per column, not the table's
    bad = dict(both, basis="hopeful")
    assert MS.validate_spec(bad)


def test_csv_title_line_with_two_cells_is_not_the_header():
    txt = "Report,Q3 2024\nAccount,Owner,Amount\nHarbor Co,Jane Roe,1200\nNorth Ltd,John Poe,830\n"
    doc = extract_csv(txt.encode(), "d.csv")
    t = _payload(doc, "d.csv")["tables"][0]
    assert [c["label"] for c in t["columns"]] == ["Account", "Owner", "Amount"]
    assert t["row_count"] == 2
    assert doc.meta["columns"] == 3                  # the width of the header actually used
    assert MS.spec_for_table(t)["spec"]["columns"] == ["Account", "Owner", "Amount"]


def test_csv_with_a_short_but_real_header_row_keeps_it():
    # a header with a blank first cell (labels the columns, not the row labels) is not a title
    txt = ",Q1 2024,Q2 2024\nHarbor Co,100,120\nNorth Ltd,50,60\n"
    t = _payload(extract_csv(txt.encode(), "d.csv"), "d.csv")["tables"][0]
    assert t["header_row"] == 1


def test_merged_title_is_said_once_exactly():
    def fill(ws):
        ws.cell(1, 1, "SUPPLIER SCHEDULE, SYNTHETIC EXAMPLE")
        ws.merge_cells(start_row=1, start_column=1, end_row=1, end_column=4)
        ws.cell(3, 1, "x")
    assert _xlsx({"Schedule": fill}).text.count("SUPPLIER SCHEDULE, SYNTHETIC EXAMPLE") == 1


def test_a_repeated_long_cell_outside_a_merge_is_kept():
    def fill(ws):
        ws.cell(1, 1, "See the diligence data room index")
        ws.cell(1, 2, "See the diligence data room index")      # two real cells, not a merge
    doc = _xlsx({"Schedule": fill})
    assert doc.text.count("See the diligence data room index") == 2


def test_signature_tells_months_from_years():
    def sheet(labels):
        def fill(ws):
            ws.cell(1, 1, "Account")
            for j, v in enumerate(labels, start=2):
                ws.cell(1, j, v)
            for i in range(2, 5):
                ws.cell(i, 1, f"Row {i}")
                for j in range(2, 2 + len(labels)):
                    ws.cell(i, j, i * j)
        return fill
    sig = lambda labels: P.header_signature(P.profile_table(          # noqa: E731
        _payload(_xlsx({"S": sheet(labels)}))["tables"][0]))
    months = sig(["Jan-24", "Feb-24", "Mar-24"])
    years = sig(["FY2022", "FY2023", "FY2024"])
    assert months != years                           # same shape, different time axis
    assert months == sig(["Jan-24", "Feb-24", "Mar-24", "Apr-24"])


def test_signature_ignores_the_caption_and_reads_the_unit_row():
    def sheet(caption=None, unit=None):
        def fill(ws):
            r = 1
            if caption:
                ws.cell(1, 1, caption)
                r = 2
            ws.cell(r, 1, "Account")
            ws.cell(r, 2, "Revenue")
            ws.cell(r, 3, "Cost")
            if unit:
                ws.cell(r + 1, 2, unit)
                ws.cell(r + 1, 3, unit)
                r += 1
            for i in range(r + 1, r + 4):
                ws.cell(i, 1, f"Row {i}")
                ws.cell(i, 2, i * 10)
                ws.cell(i, 3, i * 7)
        return fill
    sig = lambda **kw: P.header_signature(P.profile_table(            # noqa: E731
        _payload(_xlsx({"S": sheet(**kw)}))["tables"][0]))
    assert sig() == sig(caption="Prepared for the review")           # a retitled export keeps its mapping
    assert sig(unit="USD 000s") != sig(unit="EUR 000s")          # a unit row changes what a number means
    assert sig(unit="USD 000s") == sig(unit="usd 000s")
