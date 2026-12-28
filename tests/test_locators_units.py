"""A duration column's unit follows its heading (fictional fixtures)."""
import pytest

from canongraph.tabular import mapspec as MS
from canongraph.tabular import expand as X


@pytest.mark.parametrize("label,want", [
    ("Duration (months)", "months"), ("Term - Months", "months"), ("Notice period (days)", "days"),
    ("Initial term, years", "years"), ("Headcount", None), ("Monthly fee (k$)", None), ("", None)])
def test_duration_unit_from_the_heading(label, want):
    assert MS.duration_unit(label) == want


def test_a_model_mapping_that_says_count_for_a_months_column_is_read_as_months():
    assert X._unit({"column": "Duration (months)", "unit": "count"}) == "months"
    assert X._unit({"column": "Duration (months)"}) == "months"
    assert X._unit({"column": "Seats", "unit": "count"}) == "count"
    assert X._unit({"column": "Fee", "unit": "USD"}) == "USD"
    assert X._unit({"column": "Share", "unit": "percent"}) == "%"
