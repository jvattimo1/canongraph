"""The Overview handed to an AI app printed a spreadsheet cell's stray decimals."""
import pytest

from canongraph.overview.text import _shown


@pytest.mark.parametrize("v,want", [
    (6181285.377519, "6,181,285"), ("6181285.377519", "6,181,285"), (-1030073.675066, "-1,030,074"),
    (42.434915, "42.43"), (12.5, "12.5"), (0.0, "0"), (0.00412, "0.0041"), (7, "7"), ("12.4%", "12.4%"),
    ("41.20", "41.20"), ("n/a", "n/a"), (None, "None"), (8157141, "8,157,141"),
    (1234.56, "1,234.56"), (2024, "2024"), (2024.0, "2024"), (45210, "45,210"), (98765.4321, "98,765.43")])
def test_a_figure_is_written_as_a_person_writes_it(v, want):
    assert _shown(v) == want
