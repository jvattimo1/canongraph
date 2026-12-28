"""B2b: extraction misreads the model mapper cannot override. Synthetic workbooks only.

  * a pivot whose heading ends in a row of MONTH NUMBERS (4 5 ... 12 1 2 3) keeps that row in the
    heading (it was read as the first data row) and the numbers are columns, not stray cells;
  * a heading stack whose second row is really data ("Acme | Freight | Vega Fleet" over a column
    repeating those words) is cut at the data row;
  * a section code ("1.3") in an upper heading row is no label and is not carried right;
  * a legend column ("ZQA / YES / ZQB / YES / S5" down the margin of a statement) has no name;
    a column is named by its lowest heading cell when no other column has that cell;
  * month NAMES under a year written once over the first month are periods;
  * a lone number is not a column name.
"""
import io

import openpyxl

from canongraph.extract.workbook import extract as extract_xlsx
from canongraph.tabular import profile as P


def _doc(fill, sheet="S"):
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = sheet
    fill(ws)
    buf = io.BytesIO()
    wb.save(buf)
    return extract_xlsx(buf.getvalue(), "t.xlsx")


def _prof(fill, sheet="S", pick=0):
    return P.profile_table(_doc(fill, sheet).tables[pick])


def _pivot(ws, months=(4, 5, 6, 7, 8, 9, 10, 11, 12, 1, 2, 3), rows=4):
    ws.cell(1, 1, "Product Category")
    ws.cell(1, 2, "Services")
    ws.cell(3, 1, "Sum of Revenue")
    ws.cell(3, 2, "Column Labels")
    ws.cell(4, 1, "Row Labels")
    for k, m in enumerate(months):
        ws.cell(4, 2 + k, m)
    ws.cell(4, 2 + len(months), "Grand Total")
    for r in range(rows):
        ws.cell(5 + r, 1, f"Customer {r}")
        for k in range(len(months)):
            ws.cell(5 + r, 2 + k, 100.5 + r + k)
        ws.cell(5 + r, 2 + len(months), 999.5 + r)


def test_month_number_row_is_part_of_the_pivot_heading():
    prof = _prof(_pivot)
    assert prof["header_rows"][-1][0] == "Row Labels"
    labels = P.mapped_labels(prof)
    assert labels == ["Row Labels", "4", "5", "6", "7", "8", "9", "10", "11", "12", "1", "2", "3",
                      "Grand Total"]
    assert prof["body"][0][0] == "Customer 0"           # the first body row is data
    mn = prof["month_numbers"]
    assert mn["count"] == 12 and (mn["first"], mn["last"]) == (4, 3)


def test_a_pivot_with_two_months_needs_a_fiscal_year_start():
    # a year in progress (April, May) is a pivot; two arbitrary numbers are not a time axis
    prof = _prof(lambda ws: _pivot(ws, months=(4, 5)))
    assert P.mapped_labels(prof) == ["Row Labels", "4", "5", "Grand Total"]
    assert prof["body"][0][0] == "Customer 0"
    assert _prof(lambda ws: _pivot(ws, months=(2, 3)))["month_numbers"] is None


def test_counting_data_rows_are_not_a_heading():
    def fill(ws):
        for c, h in enumerate(["Region", "Q1 count", "Q2 count", "Q3 count"], 1):
            ws.cell(1, c, h)
        for r, vals in enumerate([("North", 1, 2, 3), ("South", 4, 5, 6), ("East", 7, 8, 9)], 2):
            for c, v in enumerate(vals, 1):
                ws.cell(r, c, v)
    prof = _prof(fill)
    assert prof["header_rows"][-1][0] == "Region" and prof["body"][0][0] == "North"
    assert prof["month_numbers"] is None


def test_a_data_row_under_the_heading_is_not_a_second_heading_row():
    def fill(ws):
        for c, h in enumerate(["Company Name", "Brand Tag", "Type", "Group"], 1):
            ws.cell(1, c, h)
        rows = [("Acme Freight Ltd", "Acme Freight Ltd", "Freight", "Group A"),
                ("Borealis Lines", "Borealis Lines", "Freight", "Group A"),
                ("Cobalt Tankers", "Cobalt Tankers", "Offshore", "Group B"),
                ("Delta Marine", "Delta Marine", "Freight", "Group B"),
                ("Ember Carriers", "Ember Carriers", "Offshore", "Group A")]
        for r, vals in enumerate(rows, 2):
            for c, v in enumerate(vals, 1):
                ws.cell(r, c, v)
        # the second row of the table is a 'Freight / Group A' row which repeats beneath
        ws.cell(2, 3, "Freight")
        ws.cell(2, 4, "Group A")
        for c, v in enumerate(("Ghost Co", "Ghost Co", "Freight", "Group A"), 1):
            ws.cell(7, c, v)
        ws.cell(8, 3, "Freight")
    prof = _prof(fill)
    assert P.mapped_labels(prof) == ["Company Name", "Brand Tag", "Type", "Group"]
    assert len(prof["header_rows"]) == 1


def test_a_text_row_repeating_beneath_is_dropped_from_the_heading_stack():
    from canongraph.tabular import extract as X
    rows = {1: {1: "Company Name", 2: "Cobalt Tag", 3: "Type", 4: "Sub-type", 5: "Start Date"},
            2: {1: "Acme Freight", 2: "Acme Freight", 3: "Freight", 4: "Alpha", 5: 201906},
            3: {1: "Borealis", 2: "Borealis", 3: "Freight", 4: "Alpha", 5: 0},
            4: {1: "Cobalt", 2: "Cobalt", 3: "Offshore", 4: "Beta", 5: 201504},
            5: {1: "Delta", 2: "Delta", 3: "Freight", 4: "Beta", 5: 0},
            6: {1: "Ember", 2: "Ember", 3: "Offshore", 4: "Alpha", 5: 201504}}
    t = X.detect_grid_tables("S", rows, lambda c: "ABCDEFGH"[c - 1])[0]
    assert t["header"] == ["Company Name", "Cobalt Tag", "Type", "Sub-type", "Start Date"]
    assert t["header_rows"] == 1 and len(t["rows"]) == 5


def test_a_section_code_in_an_upper_heading_row_is_no_label():
    from canongraph.tabular import extract as X
    rows = {2: {1: 1.3, 5: 2024, 6: 2024, 7: 2025},
            3: {5: "Q1", 6: "Q2", 7: "Q3"},
            4: {2: "Product", 3: "Start Date", 4: "Start Amount", 5: "Actual", 6: "Actual", 7: "Actual"}}
    for r in range(5, 9):
        rows[r] = {1: f"Customer {r}", 2: "Alpha", 3: 202307, 4: 500 + r, 5: 10.5 * r, 6: 11.5 * r, 7: 12.5 * r}
    t = X.detect_grid_tables("S", rows, lambda c: "ABCDEFGH"[c - 1])[0]
    assert t["header"][1:4] == ["Product", "Start Date", "Start Amount"]
    assert "1.3" not in " ".join(t["header"])             # not a label, not carried across


def _statement(ws):
    legend = ["ZQA", "YES", "ZQB", "YES", "S5"]
    for r, v in enumerate(legend, 1):
        ws.cell(r, 1, v)
    ws.cell(3, 2, "ACME HOLDINGS - CONSOLIDATED")
    ws.cell(4, 2, "(USD in '000s)")
    for k in range(6):
        ws.cell(2, 4 + k, 2024)
        ws.cell(4, 4 + k, f"2024-{k + 1:02d}-28")
        ws.cell(5, 4 + k, "Actual")
    for r in range(6, 12):
        ws.cell(r, 1, "YES")
        ws.cell(r, 2, ["Revenue", "Cost of sales", "Gross profit", "Opex", "EBITDA", "Capex"][r - 6])
        for k in range(6):
            ws.cell(r, 4 + k, 100.5 * (r + k))


def test_a_statement_margin_legend_and_title_never_become_labels():
    labels = P.mapped_labels(_prof(_statement))
    assert labels == ["(USD in '000s)"]                  # not "ZQA YES ZQB S5", not the title joined


def test_month_names_under_a_year_written_once_are_periods():
    def fill(ws):
        ws.cell(1, 3, 2024)
        ws.cell(1, 6, 2025)
        ws.cell(2, 1, "Flag")
        ws.cell(2, 2, "Type")
        months = ["Oct", "Nov", "Dec", "Jan", "Feb", "Mar"]
        for k, m in enumerate(months):
            ws.cell(2, 3 + k, m)
        for r in range(3, 8):
            ws.cell(r, 1, f"Flag {r}")
            ws.cell(r, 2, "Cert")
            for k in range(len(months)):
                ws.cell(r, 3 + k, 10.5 * (r + k))
    prof = _prof(fill)
    assert P.mapped_labels(prof) == ["Flag", "Type"]
    assert prof["periods"]["count"] == 6
    assert (prof["periods"]["first"], prof["periods"]["last"]) == ("2024-10", "2025-03")


def test_month_names_without_a_year_stay_labels():
    def fill(ws):
        ws.cell(1, 1, "Item")
        for k, m in enumerate(["Jan", "Feb", "Mar", "Apr"]):
            ws.cell(1, 2 + k, m)
        for r in range(2, 6):
            ws.cell(r, 1, f"Item {r}")
            for k in range(4):
                ws.cell(r, 2 + k, 1.5 * (r + k))
    prof = _prof(fill)
    assert prof["periods"] is None
    assert P.mapped_labels(prof) == ["Item", "Jan", "Feb", "Mar", "Apr"]


def test_a_lone_number_is_not_a_column_name():
    prof = {"headerless": False, "month_numbers": None,
            "cols": [{"i": 0, "label": "1", "period": None, "derived": False, "placeholder": False},
                     {"i": 1, "label": "FX", "period": None, "derived": False, "placeholder": False},
                     {"i": 2, "label": "1.25", "period": None, "derived": False, "placeholder": False}]}
    assert P.mapped_labels(prof) == ["FX"]


def _rect(rows):
    from canongraph.tabular import extract as X
    return X.detect_grid_tables("S", rows, lambda c: __import__("openpyxl").utils.get_column_letter(c))


def test_a_record_split_by_a_spacer_column_is_one_table():
    rows = {1: {1: "Title"}, 3: {1: "Company", 2: "Group", 8: "Type", 9: "Start", 10: "Amount"}}
    for r in range(4, 16):
        rows[r] = {1: f"Customer {r}", 2: r, 8: "Standard", 9: 202301, 10: 10.5 * r}
    t = _rect(rows)
    assert len(t) == 1 and t[0]["header"] == ["Company", "Group", "Type", "Start", "Amount"]


def test_independent_tables_side_by_side_stay_apart():
    rows = {1: {1: "Region", 2: "Sales", 8: "Cost centre", 9: "Spend"}}
    for r in range(2, 14):
        rows[r] = {1: f"Region {r}", 2: 10.5 * r, 8: f"Centre {r}", 9: 3.5 * r}
    t = _rect(rows)
    assert len(t) == 2 and t[0]["header"] == ["Region", "Sales"] and t[1]["header"] == ["Cost centre", "Spend"]


def test_a_stray_zero_in_a_wide_heading_row_does_not_make_it_data():
    head = ["Company", "Region", "Start"] + [f"Seg {k}" for k in range(9)]
    rows = {1: {1: "ACME", **{c: "Plan" for c in range(4, 13)}},
            2: {c: h for c, h in enumerate(head, 1)}}
    rows[2][12] = 0                                   # one stray 0 among twelve heading cells
    for r in range(3, 9):
        rows[r] = {1: f"Customer {r}", 2: "North", 3: 202301, **{c: 1.5 * r + c for c in range(4, 13)}}
    t = _rect(rows)[0]
    assert t["header"][:3] == ["Company", "Region", "Start"] and t["header_rows"] == 2


def test_a_title_in_the_first_column_is_not_carried_over_the_label_columns():
    from canongraph.tabular import extract as X
    rows = {1: {1: "HARBOR DIVISION", 6: "Q1-A", 7: "Q1-A", 8: "Q2-A", 9: "Q2-A"},
            2: {1: "Company", 2: "Type", 3: "Type", 6: 201504, 7: 201505, 8: 201506, 9: 201507}}
    for r in range(3, 9):
        rows[r] = {1: f"Customer {r}", 2: "Retail", 3: "Retail", 6: 1.5 * r, 7: 2.5 * r, 8: 3.5 * r, 9: 4.5 * r}
    t = _rect(rows)[0]
    assert t["header"][:3] == ["Company", "Type", "Type"]       # not "HARBOR DIVISION Type"


def test_side_by_side_pivot_blocks_with_sparse_group_cells_stay_apart():
    rows = {1: {1: "Atlantis", 10: "Lemuria"}, 3: {1: "Years", 2: "Months", 3: "Revenue", 10: "Years", 11: "Months", 12: "Revenue"}}
    for r in range(4, 18):
        rows[r] = {2: f"M{r}", 3: 10.5 * r, 11: f"M{r}", 12: 4.5 * r}
    rows[4].update({1: "2024", 10: "2024"})
    t = _rect(rows)
    assert len(t) == 2


def test_a_merged_title_repeated_down_adjacent_heading_rows_is_not_a_legend():
    rows = {1: {1: "Atlantis", 6: "Zephyr"}, 2: {1: "Atlantis", 6: "Zephyr"},
            3: {1: "Flag", 2: "Cat", 6: "Fee"}, 4: {1: "Years", 2: "Months", 6: "Revenue GBP"}}
    for r in range(5, 12):
        rows[r] = {1: "2024", 2: f"M{r}", 6: 10.5 * r}
    t = _rect(rows)
    assert t and "Years" in t[0]["header"]


# ── fix round 1: guards against over-triggering ──────────────────────────────────────────────

def test_independent_tables_with_date_or_id_first_columns_stay_apart():
    """A second table starting with a unique date or ID column is its own table, even one blank
    column away from a table with the same number of rows."""
    import datetime as dt
    for key in (lambda r: dt.date(2024, 1, 1) + dt.timedelta(days=r), lambda r: 5000 + r):
        rows = {1: {1: "Customer", 2: "Region", 4: "Key", 5: "Owner", 6: "Value"}}
        for r in range(2, 16):
            rows[r] = {1: f"Customer {r}", 2: f"Region {r % 4}", 4: key(r), 5: f"Owner {r}",
                       6: 3.5 * r}
        t = _rect(rows)
        assert len(t) == 2, t
        assert t[1]["header"] == ["Key", "Owner", "Value"]


def test_two_blocks_separated_by_a_blank_column_stay_apart():
    rows = {1: {1: "Product", 2: "Price", 4: "Order No", 5: "Buyer", 6: "Qty"}}
    for r in range(2, 14):
        rows[r] = {1: f"Item {r}", 2: 2.5 * r, 4: 9000 + r, 5: f"Buyer {r}", 6: r}
    assert len(_rect(rows)) == 2


def test_quarter_named_real_columns_are_kept():
    def fill(ws):
        for c, h in enumerate(["Region", "Q1", "Q2", "Q3", "Q4"], 1):
            ws.cell(1, c, h)
        for r in range(2, 8):
            ws.cell(r, 1, f"Region {r}")
            for c in range(2, 6):
                ws.cell(r, c, 1.5 * r + c)
    assert P.mapped_labels(_prof(fill)) == ["Region", "Q1", "Q2", "Q3", "Q4"]

    def fy(ws):
        for c, h in enumerate(["Account", "FY24", "H1", "Owner"], 1):
            ws.cell(1, c, h)
        for r in range(2, 8):
            ws.cell(r, 1, f"Account {r}")
            ws.cell(r, 2, 10.5 * r)
            ws.cell(r, 3, 2.5 * r)
            ws.cell(r, 4, f"Pat {r}")
    assert P.mapped_labels(_prof(fy)) == ["Account", "FY24", "H1", "Owner"]


def test_a_rating_pivot_is_not_a_month_axis():
    assert _prof(lambda ws: _pivot(ws, months=(1, 2, 3, 4, 5)))["month_numbers"] is None


def test_three_numbers_without_a_cue_are_not_months_but_a_december_tail_is():
    assert _prof(lambda ws: _pivot(ws, months=(2, 3, 4)))["month_numbers"] is None
    assert _prof(lambda ws: _pivot(ws, months=(10, 11, 12)))["month_numbers"]["count"] == 3


def test_the_month_number_heuristic_lives_in_one_module():
    from canongraph.tabular import extract as X
    assert X._month_number_run({1: "Row Labels", 2: 1, 3: 2, 4: 3, 5: 4, 6: 5}) is False
    assert X._month_number_run({1: "Row Labels", 2: 10, 3: 11, 4: 12}) is True
    assert X.longest_month_run is P.longest_month_run      # one copy of the run logic
    assert X.is_month_axis is P.is_month_axis


def test_a_wide_text_heavy_data_row_is_not_a_second_heading_row():
    head = ["Name", "Role", "Dept", "Site", "Manager", "Status", "Level", "Grade", "Cost Centre",
            "Region", "Country", "Notes"]
    rows = {1: {c: h for c, h in enumerate(head, 1)}}
    first = {c: f"v{c}" for c in range(1, 13)}
    first[12] = 4                                        # one number among twelve cells
    rows[2] = first
    for r in range(3, 10):
        rows[r] = {c: f"w{r}{c}" for c in range(1, 13)}
        rows[r][12] = r
    t = _rect(rows)[0]
    assert t["header_rows"] == 1 and len(t["rows"]) == 8


# ── fix round 1b: a numbers-only block behind a spacer joins only when it is the same rows ───

def test_a_numbers_only_table_with_its_own_heading_beside_a_text_table_stays_apart():
    rows = {1: {1: "Customer", 2: "Region"}, 2: {4: "Monthly figures"}, 3: {4: "Units", 5: "Cost"}}
    rows[1].update({})
    for r in range(4, 16):
        rows[r] = {4: 10 + r, 5: 2.5 * r}
    for r in range(2, 16):
        rows.setdefault(r, {}).update({1: f"Customer {r}", 2: f"Region {r % 3}"})
    t = _rect(rows)
    assert len(t) == 2, [x["header"] for x in t]


def test_a_dates_only_table_misaligned_with_a_numbers_table_stays_apart():
    import datetime as dt
    rows = {1: {1: "Start", 2: "End"}, 2: {4: "Units", 5: "Cost"}}
    for r in range(2, 14):
        rows.setdefault(r, {}).update({1: dt.date(2024, 1, 1) + dt.timedelta(days=r),
                                       2: dt.date(2024, 2, 1) + dt.timedelta(days=r)})
    for r in range(3, 20):                                 # starts a row later, runs 6 rows longer
        rows.setdefault(r, {}).update({4: 10 + r, 5: 2.5 * r})
    assert len(_rect(rows)) == 2


def test_a_left_table_with_a_total_column_before_the_spacer_stays_apart():
    rows = {1: {1: "Account", 2: "Q1", 3: "Total", 5: "Units", 6: "Cost"}}
    for r in range(2, 14):
        rows[r] = {1: f"Account {r}", 2: 1.5 * r, 3: 1.5 * r, 5: r, 6: 2.5 * r}
    assert len(_rect(rows)) == 2


def test_a_numbers_only_block_on_the_same_rows_is_still_one_record():
    rows = {1: {1: "Company", 2: "Group", 4: "Start", 5: "Amount", 6: "Fee"}}
    for r in range(2, 16):
        rows[r] = {1: f"Customer {r}", 2: f"Group {r % 3}", 4: 202301 + r % 3, 5: 10.5 * r, 6: 1.5 * r}
    t = _rect(rows)
    assert len(t) == 1 and t[0]["header"] == ["Company", "Group", "Start", "Amount", "Fee"]
