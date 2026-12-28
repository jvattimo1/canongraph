"""cg219 - a plural acronym (OEMs, ISVs, MNOs, VARs) names a kind of customer, not a customer.
Invented names only; each test fails without the rule."""
import pytest

from canongraph.overview import factsheet as F


@pytest.mark.parametrize("name", ["OEMs", "ISVs", "MNOs", "VARs", "European OEMs"])
def test_a_plural_acronym_is_a_segment(name):
    assert F.is_segment(name, f"our largest group of customers is {name} in Europe") is True


@pytest.mark.parametrize("name", ["Brookes Holdings", "Alpha Systems", "ABC Industries", "IBX Corp", "Marlow OEM Supplies"])
def test_a_company_that_ends_in_s_or_holds_an_acronym_is_still_a_customer(name):
    assert F.is_segment(name, f"{name} ordered 40 units") is False
