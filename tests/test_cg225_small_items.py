"""cg225: three small Overview rules the cg214 review left open (invented names): who counts as the
top of a company, which of two labels of one step stays on the timeline, and the key of an adviser
whose whole name is made of role words."""
import pytest

from canongraph.overview import factsheet as FS
from canongraph.overview import people as PE
from canongraph.overview import timeline as TL


@pytest.mark.parametrize("role,tier", [
    ("Owner", 0), ("Founder and owner", 0), ("Co-owner", 0), ("Managing Director & Owner", 0),
    ("Sole owner, Larch Werke", 0), ("Inhaberin", 0),
    ("Product Owner", 2), ("Process owner, order to cash", 2), ("System Owner (ERP)", 2),
    ("Senior Product Owner and Scrum Master", 2), ("Business owner of the billing platform", 2),
    ("President", 0), ("President and CEO", 0), ("Président", 0), ("Präsidentin des Verwaltungsrats", 0),
    ("Vice President Finance", 1), ("Senior Vice President, Operations", 1), ("Vice-President Sales", 1),
    ("Vice-président", 1), ("Vizepräsident Vertrieb", 1), ("Executive Vice President", 1),
    ("Vorstandsvorsitzender", 0), ("Geschäftsführerin", 0), ("Gérant", 0),
    ("Chief Financial Officer", 0), ("Head of IT", 1), ("Analyst", 2), ("", 2), (None, 2)])
def test_who_is_the_top_of_a_company(role, tier):
    assert PE.seniority(role) == tier


def _facts(*rows):
    return {"process_dates": {"items": [{"date": d, "value": w, "document": "Process letter.pdf", "doc_id": "d1",
                                         "where": "p.1", "quote": w, "fid": f"f{i}"} for i, (d, w) in enumerate(rows)]}}


@pytest.mark.parametrize("first,second,stays", [
    ("Signing", "Signing and closing", "Signing and closing"),
    ("Signing and closing", "Signing", "Signing and closing"),
    ("Board meeting", "Board meeting cancelled", "Board meeting cancelled"),
    ("Bid deadline", "Final bid deadline", "Final bid deadline"),
    ("Management presentation day", "Management presentations", "Management presentation day")])
def test_of_one_step_said_twice_the_label_that_says_more_stays(first, second, stays):
    got = TL.items(_facts(("2027-03-04", first), ("2027-03-04", second)))
    assert [x["what"] for x in got] == [stays]


def test_two_steps_of_one_day_and_one_step_on_two_days_stay_apart():
    got = TL.items(_facts(("2027-03-04", "Phase 1 bid deadline"), ("2027-03-04", "Phase 2 bid deadline"),
                          ("2027-03-05", "Signing"), ("2027-03-09", "Signing and closing")))
    assert [x["what"] for x in got] == ["Phase 1 bid deadline", "Phase 2 bid deadline", "Signing", "Signing and closing"]


def test_the_label_that_stays_keeps_its_own_source():
    facts = _facts(("2027-03-04", "Signing"), ("2027-03-04", "Signing and closing"))
    facts["process_dates"]["items"][1].update(document="Timetable.xlsx", doc_id="d2", where="Plan!B4")
    got = TL.items(facts)
    assert (got[0]["document"], got[0]["doc_id"], got[0]["where"], got[0]["fid"]) == ("Timetable.xlsx", "d2", "Plan!B4", "f1")


def test_a_firm_named_only_with_role_words_has_its_own_key():
    a, b = FS.adviser_key("Independent Counsel LLP"), FS.adviser_key("Lead Advisors")
    assert a and b and a != b
    assert FS.adviser_key("Independent Counsel LLP (legal adviser to the seller)") == a
    assert FS.adviser_key("Legal adviser: Independent Counsel LLP") == a
    assert FS.adviser_key("Lead Advisors (financial adviser)") == b
    assert FS.adviser_key("Financial adviser: Lead Advisors") == b
    assert FS.adviser_key("Lead Advisors - sell-side") == b


def test_ordinary_adviser_keys_are_unchanged():
    assert FS.adviser_key("Hawthorn LLP") == FS.adviser_key("Hawthorn LLP (legal counsel to the seller)") == "hawthorn"
    assert FS.adviser_key("Legal adviser: Hawthorn LLP") == "hawthorn"
    assert FS.adviser_key("Sorrel & Partners AG - financial adviser") == FS.adviser_key("Sorrel & Partners")
    assert FS.adviser_key("") == ""
