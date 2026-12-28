"""cg286 item 3 - two companies' summary tables in one document with no year in common. Invented data only."""
from __future__ import annotations

import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from canongraph.overview import summary_table as ST  # noqa: E402

HEAD = "Year Revenue Gross Profit EBITDA (or Operating\nIncome)\n"
A = HEAD + "2024 $412,300 $188,900 (-$61,500)\n2025 $538,700 $247,100 (-$118,200)\n"
B = HEAD + "2021 $9,412,300 $4,188,900 $961,500\n2022 $9,538,700 $4,247,100 $970,000\n"


def test_two_tables_with_no_common_year_and_different_subjects_are_not_read():
    assert ST.read_text("d", "d", "Summary of Willow Ltd\n" + A + "\nSummary of the acquirer, Spruce Holdings\n" + B) is None


def test_two_tables_under_headings_naming_the_same_subject_are_read():
    rd = ST.read_text("d", "d", "Summary of Willow Ltd\n" + B + "\nWillow Ltd summary (continued)\n" + A)
    assert rd is not None and rd.cells[("net_sales", 2021)]["value"] == 9_412_300 and rd.cells[("net_sales", 2024)]["value"] == 412_300


def test_two_untitled_tables_with_no_common_year_are_not_read():
    assert ST.read_text("d", "d", "Summary\n" + A + "\nSummary\n" + B) is None


def test_a_single_table_still_reads():
    assert ST.read_text("d", "d", "Summary of Willow Ltd\n" + A) is not None
