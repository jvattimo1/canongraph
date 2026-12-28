"""A number format's spacing and fill codes are not a currency: `_€` leaves a gap, it shows no sign."""
import pytest

from canongraph.extract.workbook import format_unit


@pytest.mark.parametrize("fmt, unit", [
    ("#,##0.00\\ _€", None),                 # the accounting format that put a euro sign on dollars
    ('"$"* #,##0.00\\ _€', "$"),             # the shown sign wins over the gap's character
    ("_($* #,##0.00_)", "$"),
    ('_("$"* #,##0_)', "$"),
    ("#,##0_);(#,##0)", None),
    ("#,##0.00 €", "€"),
    ("[$€-407]#,##0", "€"),
    ('_-* #,##0.00\\ "€"_-', "€"),
    ("#,##0\\€", "€"),                       # an escaped sign is shown
    ("*€#,##0", None),                       # a fill character is not a unit
    ("0.0%", "%"),
    ("[$USD] #,##0", "USD"),
])
def test_unit_of_a_number_format(fmt, unit):
    assert format_unit(fmt) == unit
