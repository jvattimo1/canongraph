"""The ways a real statement writes a period. Each one must read as that period or not at all: a
near miss is worse than a gap, since FY24/25 read as FY2024 sits a year away from its own column
and H1 FY25 read as FY2025 compares a half with a whole year. Fictional labels only."""
import pytest

from canongraph.conflicts import claims as C
from canongraph.conflicts import normalize as N


@pytest.mark.parametrize("text,label", [
    ("FY24/25", "FY2025"), ("FY24/25B", "FY2025"), ("FY2024/25", "FY2025"), ("FY24-25", "FY2025"),
    ("FY25/26F", "FY2026"), ("2024/25", "FY2025"), ("FY2024/2025", "FY2025"),
    ("Jun25", "2025-06"), ("Jun-25", "2025-06"), ("Dec-24A", "2024-12"), ("Mar-25A", "2025-03"),
    ("May-25", "2025-05"), ("31-Dec-24", "2024-12"), ("Dec24", "2024-12"),
    ("Year to Dec-24", "FY2024"), ("Year to December 2024", "FY2024"), ("Year to Dec-24A", "FY2024"),
    ("Year to Jun-25", "FY2025-06"),
    ("YTD Sep-25", "YTD-2025-09"), ("Sep-25 YTD", "YTD-2025-09"),
    ("H1 FY25", "2025-H1"), ("H1-25", "2025-H1"), ("1H25", "2025-H1"), ("2H24", "2024-H2"),
    ("Q3 FY26", "2026-Q3"), ("Q3-25", "2025-Q3"), ("3Q25", "2025-Q3"), ("Q4 2024A", "2024-Q4"),
])
def test_a_written_period_reads_as_that_period(text, label):
    assert N.parse_period(text)["label"] == label
    assert C._period_column(text)


@pytest.mark.parametrize("text", ["FY24/26", "2024/26", "1234/25", "Mar 25 meeting", "Decor24"])
def test_a_near_miss_is_not_a_split_year_or_a_month(text):
    per = N.parse_period(text)
    assert per is None or (per["label"] not in ("FY2025", "FY2026", "2025-03", "2024-12"))


def test_prose_dates_keep_their_old_reading():
    assert N.parse_period("signed on March 25") is None
    assert N.parse_period("by 2026")["label"] == "2026"
