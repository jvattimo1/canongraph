"""Speech models drop a spoken point and swap -teen for -ty, so a call figure can sit exactly ten
times, or a teen away, from the document. Such a pair is flagged as a possible mishearing; it stays
a difference, since a person might really have said it."""
import pytest

from canongraph.calls.digest import may_be_misheard


@pytest.mark.parametrize("call,doc", [
    (61e6, 6.1e6), (6.1e6, 61e6), (480e3, 48e3), (15e6, 50e6), (50e6, 15e6), (1.7e6, 7e6), (90, 19),
])
def test_a_slip_of_the_ear_is_flagged(call, doc):
    assert may_be_misheard(call, doc)


@pytest.mark.parametrize("call,doc", [
    (46e6, 48e6), (6.1e6, 6.4e6), (12e6, 20e6), (100e6, 15e6), (61e6, 6.4e6), (0, 5), (21e6, 20e6),
])
def test_an_ordinary_difference_is_not(call, doc):
    assert not may_be_misheard(call, doc)
