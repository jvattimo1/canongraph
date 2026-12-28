"""24 Dec: what an independent review found in the day's import, date and call changes."""
import io
from datetime import date

import pytest

from canongraph.calls import parsers as P
from canongraph.calls.summary import agreed_against, numbers_not_said
from canongraph.docdates import resolve as D
from canongraph.extract import from_bytes, ocr

TODAY = date(2026, 12, 24)


@pytest.mark.parametrize("text,name,day", [
    ("Amendment No. 2\n4 June 2026\n\nThis amends the Services Agreement dated 3 May 2021 between A and B.\n", "a.docx", "2026-06-04"),
    ("Orvana Partners\n9 September 2026\n\nThank you for your letter dated 2 February 2025.\n", "l.docx", "2026-09-09"),
    ("Side letter\nTo the lease dated 1 April 2019\n", "2026-06-10 Side letter.docx", "2026-06-10"),
    ("Minutes, 3 June 2026\n\nThe minutes dated 6 May 2026 were approved.\n", "m.docx", "2026-06-03"),
    ("Board paper\n12 November 2026\n\nStaffing\nHeadcount as of 30 June 2025 was 40.\n", "p.docx", "2026-11-12"),
    ("Report 4 May 2026\n\nLast updated: 2 June 2026\n", "r.docx", "2026-06-02"),
    ("Policy\n12 November 2026\nBody.\n[footer] Template last updated: 3 January 2019\n[comment] Dated: 3 May 2021\n", "p.docx", "2026-11-12"),
    ("Balance sheet closing 31 March 2026\n", "b.docx", "2026-03-31"),
    ("Accounts: year ends 31 December 2025\n", "b.docx", "2025-12-31"),
])
def test_a_document_is_not_dated_by_one_it_names(text, name, day):
    assert D.resolve(text, name, None, today=TODAY)["day"] == day


def _csv(s):
    return [(t["header"], len(t["rows"])) for t in from_bytes(s.encode(), "f.csv").tables]


def test_a_row_after_a_spacer_is_not_a_heading():
    assert _csv("Item,Owner,Cost\nRent,Anna,100\nPower,Ola,90\n\nHeating,Per,pending\nWater,Ola,40\n") == [(["Item", "Owner", "Cost"], 4)]
    assert len(_csv("Site,Rent,Power\nOslo,100,20\n\nNorth,Rent,Power\nBodo,50,10\n")) == 2
    assert len(_csv("Site,Rent\nOslo,100\n\nVendor,Service,Fee\nOrvana,Payroll,42\n")) == 2
    assert len(_csv("Site,Rent\nOslo,100\n\nVendor,Fee\nOrvana,42\n")) == 2


def _heads(top):
    import openpyxl
    wb = openpyxl.Workbook()
    for r in ([None, *top], ["Site", "FY22", "FY23", "FY24", "FY25", "FY26", "FY27"], ["Oslo", 1, 2, 3, 4, 5, 6], ["Bodo", 2, 3, 4, 5, 6, 7]):
        wb.active.append(r)
    b = io.BytesIO()
    wb.save(b)
    return from_bytes(b.getvalue(), "f.xlsx").tables[0]["header"]


def test_a_heading_centred_over_its_group_never_names_the_next_groups_year():
    assert "Actual FY25" not in _heads([None, "Actual", None, None, "Budget", None])
    got = _heads(["Actual", None, None, "Budget", None, None])
    assert got[3] == "Actual FY24" and got[6] == "Budget FY27"


def test_scrambled_capitals_are_recognised_and_codes_are_not():
    en = "The monthly fee is forty thousand for every site and the term ends after three years unless a party objects. " * 4
    assert ocr._scrambled("".join(c if c == " " else chr(ord(c) - 29) for c in en))
    assert not ocr._scrambled("HM PDU UPS HVAC CRAC SITE PUMP VALVE RACK TOWER BOARD PANEL METER GENSET SPLIT " * 3)


def test_speakers_with_names_in_any_script():
    who = ["Anna Berg", "Per Lie", "李雷", "Anna Berg", "김민준", "Per Lie", "A\u030Ase Dahl", "محمد علي", "राज कुमार"]
    got = P.parse_text_lines([f"[00:{i:02d}] {n}: this is point number {i}" for i, n in enumerate(who)], "c.txt")
    assert [s.speaker for s in got.segments] == [n.replace("A\u030A", "Å") for n in who]


@pytest.mark.parametrize("text,said,ok", [
    ("Range £3m to £4m", "so three to four million", True), ("Up 20 percent", "twenty per cent up", True),
    ("Runs 18 months", "a year and a half", True), ("Fee 45k", "the fee is forty", False),
    ("Fee £5m", "three to four million", False)])
def test_what_was_said_another_way_is_said(text, said, ok):
    assert (numbers_not_said(text, said, said) == []) is ok


def test_what_was_agreed_after_a_no():
    line = "we haven't decided on Bergen, so Oslo it is"
    assert not agreed_against("Agreed to go with Oslo", line)
    assert agreed_against("Agreed to go with Bergen", line)
    assert agreed_against("Agreed the price", "we haven't agreed, the price is open")


def test_text_a_page_did_not_show_is_said_to_be_missing():
    tab = "<div style='display:none'><p>" + "Monthly terms apply. " * 15 + "</p></div><p>Shown</p>"
    assert from_bytes(tab.encode(), "f.html").meta["warnings"]
    assert "warnings" not in from_bytes(b"<nav hidden>Menu</nav><p>Shown</p>", "f.html").meta


@pytest.mark.parametrize("text,day", [
    ("Travel policy\nThis policy is dated 3 May 2026 and replaces the one of 1 June 2022.\n", "2026-05-03"),
    ("Lease\nThis lease is dated 3 May 2021\nPrior lease: 1 June 2009\n", "2021-05-03"),
    ("Report March 2026\nThis report is dated 4 June 2026 and is confidential.\n", "2026-06-04"),
    ("Amendment No. 2\n4 June 2026\nto the Services Agreement\ndated 3 May 2021\n", "2026-06-04"),
    ("Orvana\n9 September 2026\nRe: Services Agreement\nDated: 2 February 2025\n", "2026-09-09"),
    ("Invoice pack 4 May 2026\nOrders\nDate: 3 January 2023\n", "2026-05-04"),
    ("Policy 4 May 2026\nVersion 1, 3 March 2020\n", "2026-05-04"),
    ("Policy\nBody.\n[footer] Version 3, 12 March 2024\n", "2024-03-12"),
])
def test_an_older_labelled_date_never_wins(text, day):
    assert D.resolve(text, "x.docx", None, today=TODAY)["day"] == day


@pytest.mark.parametrize("cost", ["40k", "ca. 40", "1 200 (est)", "to follow", "disputed", "agreed", "flat", "withheld",
                                  "next year", "subject to review", "?", "x", "pending", "no", "no charge",
                                  "fee waived", "unit price", "week 3", "period 4", "end of year", "total loss"])
def test_no_word_in_a_cost_column_starts_a_table(cost):
    assert len(_csv(f"Item,Owner,Cost\nRent,Anna,100\nPower,Ola,90\n\nHeating,Per,{cost}\nWater,Ola,40\n")) == 1


def test_groups_of_unequal_length_are_not_guessed():
    got = _heads(["Actual", None, None, None, "Budget", None])
    assert "Actual FY25" not in got and "Budget FY26" in got


def test_what_was_not_agreed_or_said_stays_out():
    assert agreed_against("Agreed to go with Oslo", "we have not decided, Per wants to go with Oslo")
    assert agreed_against("Decided on Oslo", "we haven't decided. Oslo it is not")
    for text, said in (("Fee 12 million", "clause 12 and 3 million in fees"), ("Fee 20 million", "20 or 90 million")):
        assert numbers_not_said(text, said, said)
    assert not numbers_not_said("Fee £3m", "between three and four million", "between three and four million")


@pytest.mark.parametrize("text,day", [
    ("Supply agreement\nThat agreement dated 9 May 2026 is cited\nIssued 4 March 2024", "2024-03-04"),
    ("Memo 3 March 2024\nLease dated: 1 June 2025", "2024-03-03"),
    ("Lease dated: 1 June 2025\nThe rent is paid monthly.", "2025-06-01"),
    ("This policy is dated 3 May 2026 and replaces the one of 1 June 2022.", "2026-05-03")])
def test_a_later_date_of_another_document_does_not_win(text, day):
    from datetime import date
    from canongraph.docdates.resolve import resolve
    assert resolve(text, "x.docx", today=date(2026, 12, 24))["day"] == day


@pytest.mark.parametrize("amount", [200000, 200050, 195000, 20000000])
def test_a_round_amount_in_the_first_row_is_not_a_month_code(amount):
    from canongraph.tabular.extract import detect_grid_tables
    rows = {1: {1: "Year", 2: "Company", 3: "Work", 4: "Fees"}, 2: {1: 2026, 2: "Alder Foods", 3: "ERP", 4: amount},
            3: {1: 2026, 2: "Birch Health", 3: "CRM", 4: 317000}, 4: {1: "2026 Total", 4: 517000},
            5: {1: 2025, 2: "Sorrel Marine", 3: "Study", 4: 61000}}
    t, = detect_grid_tables("S", rows, lambda c: chr(64 + c))
    assert t["header_row"] == 1 and t["header"] == ["Year", "Company", "Work", "Fees"]


@pytest.mark.parametrize("head", [["Site", "Manager", "Unit price"], ["Vendor", "Lead", "Annual fee"], ["Site", "Manager", "Total cost"]])
def test_a_second_table_of_like_columns_is_still_its_own(head):
    from canongraph.extract.text import _table_starts
    assert _table_starts([["Item", "Owner", "Cost"], ["Rent", "Per", "10"], ["Power", "Ola", "20"], ["", "", ""], head, ["Hull", "Ines", "30"], ["Goole", "Omar", "40"]]) == [0, 4]


def test_a_reviews_own_date_stands_over_the_date_of_its_data():
    from datetime import date
    from canongraph.docdates.resolve import resolve
    text = "Alder Foods\nTechnology review dated 4 June 2026\nData as received 1 May 2026"
    assert resolve(text, "x.docx", today=date(2026, 12, 24))["day"] == "2026-06-04"
