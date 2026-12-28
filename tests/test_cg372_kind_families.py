"""cg372 - a project's kind is named from two lists (reading's, and the project map's or the person's
own words). They are compared as families, so "other projects of this kind" finds both. Invented names."""
from __future__ import annotations

import pytest

from canongraph import cards as C
from canongraph import projectmap as PM


@pytest.mark.parametrize("a,b", [
    ("carveout", "Carve-out / separation"),
    ("acquisition diligence", "Technology due diligence"),
    ("acquisition diligence", "Commercial due diligence"),
    ("sell-side", "Vendor due diligence (sell-side)"),
    ("integration", "Merger integration"),
    ("cost takeout", "Cost take-out"),
    ("Technology due diligence", "Commercial due diligence"),
    ("add-on acquisition", "Bolt-on"),
    ("ERP implementation", "  erp   IMPLEMENTATION "),
    ("Larch playbooks", "larch playbooks"),
])
def test_two_ways_of_writing_one_kind_are_the_same_kind(a, b):
    assert C.same_kind(a, b) and C.same_kind(b, a)


@pytest.mark.parametrize("a,b", [
    ("carveout", "Merger integration"),
    ("ERP implementation", "System selection"),
    ("other", "other"), (None, None), ("", "carveout"), ("other", "Other"),
    ("Technology due diligence", "Vendor due diligence (sell-side)"),
])
def test_different_kinds_and_no_kind_are_never_the_same(a, b):
    assert not C.same_kind(a, b)


def test_every_reading_kind_is_its_own_family_and_every_mapped_starter_kind_exists():
    for k in C.KINDS:
        assert C.kind_family(k) == (None if k == "other" else k)
    starters = {" ".join(k.casefold().split()) for k in PM.STARTER_KINDS}
    assert set(C._MAP_FAMILY) <= starters                    # a renamed starter kind cannot leave a dead row
    assert set(C._MAP_FAMILY.values()) <= set(C.KINDS)


def _cards():
    base = {"names": [], "linked": [], "share": "open"}
    return {"harbor": dict(base, memory="harbor", kind="carveout"),
            "alder": dict(base, memory="alder", kind="Carve-out / separation"),     # set on the map
            "sorrel": dict(base, memory="sorrel", kind="Merger integration"),
            "birch": dict(base, memory="birch", kind="Larch playbooks")}


def test_a_pattern_question_reaches_a_project_whose_kind_a_person_set_on_the_map():
    cards = _cards()
    got = dict((n, w) for n, _c, w in C.related("harbor", "What do we usually see on separation costs?", cards, mine=cards["harbor"]))
    assert "alder" in got and "also a" in got["alder"]
    assert "sorrel" not in got and "birch" not in got


def test_a_question_naming_a_kind_reaches_it_however_the_card_writes_it():
    cards = _cards()
    names = lambda q: [n for n, _c, _w in C.related("harbor", q, cards, mine=cards["harbor"])]  # noqa: E731
    assert "sorrel" in names("What happened on our other post-merger projects?")
    assert "birch" in names("Anything in our other Larch playbooks work?")
    assert "alder" in names("How did another carve-out handle payroll?")
