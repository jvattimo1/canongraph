"""cg34 — conflict values are SHOWN formatted, kept exact. A table cell's 19869.0218691781 reads
"$19,869" in the card sentence and the value rows; the exact value stays in `value` (the tooltip).

Deliberate break (applied, seen to fail, reverted): `format_value` returning `raw` unchanged fails
every test here; `questions.sentence` reading `v['value']` instead of the display fails
test_the_card_sentence_reads_formatted_values."""
import pytest

from canongraph.conflicts import questions as Q
from canongraph.conflicts.display import format_value


@pytest.mark.parametrize("text,claim,want", [
    ("19869.0218691781", {"unit": "currency", "value": {"currency": "USD"}}, "$19,869"),
    ("54771247.51479376", {"unit": "currency", "value": {"currency": "USD"}}, "$54.8M"),
    ("54771247.51479376", {"unit": "currency"}, "$54.8M"),
    ("1260000000", {"unit": "currency", "value": {"currency": "GBP"}}, "£1.3B"),
    ("1250.5", {"unit": "currency", "value": {"currency": "CHF"}}, "CHF 1,250"),
    ("4.5", {"unit": "currency", "value": {"currency": "USD"}}, "$4.50"),
    ("12.3456", {"unit": "percent"}, "12.3%"),
    ("12.0", {"unit": "percent"}, "12%"),
    ("27351.533377272728", {"unit": "count"}, "27,352"),
    ("27351.533377272728", {"unit": "number"}, "27,352"),
    ("54771247.5", {"unit": "number"}, "54.8M"),
    ("1234567", {"unit": "count"}, "1.2M"),
    ("19.5", {"unit": "number"}, "19.50"),
    # already how a person wrote it, or not a number at all: untouched
    ("$41.0M", {"unit": "currency"}, "$41.0M"),
    ("12%", {"unit": "percent"}, "12%"),
    ("Chief Business Officer", {}, "Chief Business Officer"),
    ("FY26", {}, "FY26"),
    ("2026-04-13", {"unit": None}, "2026-04-13"),
])
def test_values_are_formatted_by_unit_and_kind(text, claim, want):
    assert format_value(text, claim) == want


def test_a_rounding_edge_does_not_print_1000m():
    assert format_value("999990000", {"unit": "currency"}) == "$1B"


def _conflict(entity_id, aspect, sides):
    return {"id": f"c{sides[0]['claim_id']}", "entity_id": entity_id, "entity": "Fjord Freight",
            "aspect": aspect, "verdict": "conflict", "materiality": 1.0, "sides": sides}


def _side(claim_id, raw, doc, date, claim=None):
    return {"claim_id": claim_id, "value": raw, "display": format_value(raw, claim or {}),
            "doc_id": doc, "document": f"{doc}.xlsx", "document_date": date, "quote": None,
            "trust": None, "reliability": {"weight": 1.0}}


def test_the_card_sentence_reads_formatted_values_and_values_keep_the_exact_one():
    cur = {"unit": "currency", "value": {"currency": "USD"}}
    a = _side("1", "19869.0218691781", "d1", "2025-09", cur)
    b = _side("2", "54771247.51479376", "d2", "2026-04", cur)
    qs = Q.build([_conflict("e1", "arr", [a, b])])
    q = qs[0]
    assert "$19,869" in q["sentence"] and "$54.8M" in q["sentence"]
    assert "19869.0218691781" not in q["sentence"] and "54771247" not in q["sentence"]
    assert sorted(v["value"] for v in q["values"]) == ["19869.0218691781", "54771247.51479376"]
    assert sorted(v["display"] for v in q["values"]) == ["$19,869", "$54.8M"]


def test_wordings_of_one_value_all_carry_a_display_form():
    cur = {"unit": "currency", "value": {"currency": "USD"}}
    a = _side("1", "Principal", "d1", "2025-09")
    a2 = _side("3", "Principal Consultant", "d3", "2025-10")
    b = _side("2", "Analyst", "d2", "2026-04")
    q = Q.build([_conflict("e1", "prop:role", [a, b]), _conflict("e1", "prop:role", [a2, b])])[0]
    v = next(v for v in q["values"] if v["documents"] == 2)
    assert len(v["forms"]) == len(v["forms_display"]) == 2 and v["display"] == "Principal Consultant"


def test_findings_saved_without_a_display_get_one_on_read():
    from canongraph.conflicts.display import ensure
    old = {"aspect": "arr", "sides": [{"value": "19869.0218691781"}, {"value": "$41.0M"}],
           "update": {"from": {"value": "19869.0218691781"}, "to": {"value": "54771247.5"}}}
    got = ensure(old)
    assert [s["display"] for s in got["sides"]] == ["$19,869", "$41.0M"]
    assert got["update"]["to"]["display"] == "$54.8M" and "display" not in old["sides"][0]
    assert ensure(got) is got
