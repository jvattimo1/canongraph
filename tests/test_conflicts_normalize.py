"""Conflicts (2.3), piece 1: claim normalization, scope keys and verdicts — pure functions."""
import math

import pytest

from canongraph.conflicts import normalize as N
from canongraph.conflicts.detect import judge
from canongraph.conflicts.scope import aspect_in, scope_difference, scope_of


@pytest.mark.parametrize("text,value,cur,unit,qual", [
    ("ARR was $38.4M", 38.4e6, "USD", "currency", "exact"),
    ("$38,400,000", 38.4e6, "USD", "currency", "exact"),
    ("£3.2bn", 3.2e9, "GBP", "currency", "exact"),
    ("EUR 4.1 billion", 4.1e9, "EUR", "currency", "exact"),
    ("19% of revenue", 19.0, None, "%", "exact"),
    ("about 40%", 40.0, None, "%", "approximate"),
    ("over 200 customers", 200.0, None, None, "lower_bound"),
    ("up to 50 engineers", 50.0, None, None, "upper_bound"),
    ("12.5 per cent", 12.5, None, "%", "exact"),
])
def test_numbers(text, value, cur, unit, qual):
    got = N.parse_number(text)
    assert got["value"] == pytest.approx(value) and got["currency"] == cur
    assert got["unit"] == unit and got["qualifier"] == qual


def test_a_year_is_not_a_quantity():
    assert N.parse_number("founded in 2017") is None


def test_the_tolerance_model():
    """DELIBERATE-BREAK (applied, failed, restored): `numbers_agree` comparing exact values only —
    "$38.4M" vs "$38,412,000" read as different and the first assert failed."""
    p = N.parse_number
    assert N.numbers_agree(p("$38.4M"), p("$38,412,000"))[0]           # shown precision
    assert not N.numbers_agree(p("$38.4M"), p("$38.6M"))[0]
    assert N.numbers_agree(p("about 40%"), p("38%"))[0]                  # approximate ±10%
    assert N.numbers_agree(p("over 200"), p("240"))[0]                    # bound
    assert not N.numbers_agree(p("over 200"), p("180"))[0]
    assert math.isinf(p("over 200")["high"])


@pytest.mark.parametrize("text,label", [("Q2 2026", "2026-Q2"), ("FY26", "FY2026"),
                                        ("H1 2026", "2026-H1"), ("as of June 30, 2026", "2026-06"),
                                        ("2022", "2022"), ("LTM revenue", "LTM")])
def test_periods(text, label):
    assert N.parse_period(text, 2026)["label"] == label


def test_statuses():
    assert N.normalize_status("the migration is underway") == "in_progress"
    assert N.normalize_status("Completed") == N.normalize_status("done") == "complete"
    assert N.normalize_status("purple") is None


def test_aspects_and_scopes():
    assert aspect_in("Annual recurring revenue was $38.4M")[0] == "arr"
    assert aspect_in("Net revenue retention is 112%")[0] == "nrr"
    s = scope_of("Enterprise segment revenue in Q2 2026 was $4M on a constant currency basis",
                 "revenue", 2026)
    assert s["period"] == "2026-Q2" and s["segment"] == "enterprise"
    assert "constant_currency" in s["definition"]
    assert scope_difference(scope_of("net revenue was $3M", "revenue"),
                            scope_of("revenue was $4M", "revenue"), "flow")
    assert scope_difference(scope_of("revenue in Q2 2026", "revenue", 2026),
                            scope_of("revenue in Q3 2026", "revenue", 2026), "flow")
    assert scope_difference(scope_of("ARR in Q2 2026", "arr", 2026),
                            scope_of("ARR in Q3 2026", "arr", 2026), "stock") is None


def _c(value, aspect="arr", kind="stock", quote="", doc_date=None, cid=None):
    v = N.parse_number(value)
    return {"id": cid or value, "vtype": "number", "value": v, "value_text": value,
            "aspect": aspect, "kind": kind, "quote": quote or value,
            "scope": scope_of(quote or value, aspect, 2026), "doc_date": doc_date}


def test_verdicts():
    """conflict · rounding · same_value · different_scope · change_over_time.

    DELIBERATE-BREAK (applied, failed, restored): `judge` ignoring `scope_difference` — net vs
    gross revenue read `conflict` and the different_scope assert failed."""
    assert judge(_c("$38.4M"), _c("$41.0M"))["verdict"] == "conflict"
    assert judge(_c("$38.4M"), _c("$38,412,000"))["verdict"] == "rounding"
    assert judge(_c("$38.4M"), _c("$38.4M", cid="x"))["verdict"] == "same_value"
    assert judge(_c("$38.4M"), _c("£30.1M"))["verdict"] == "different_scope"
    assert judge(_c("$3M", "revenue", "flow", "net revenue was $3M"),
                 _c("$4M", "revenue", "flow", "gross revenue was $4M"))["verdict"] == \
        "different_scope"
    q2 = (2026 * 12 + 3, 2026 * 12 + 5)
    assert judge(_c("$38.4M", quote="ARR was $38.4M at the end of June 2026"),
                 _c("$41.0M", quote="ARR reached $41.0M in September 2026"))["verdict"] == \
        "change_over_time"
    # two documents' dates alone never order two values
    assert judge(_c("$38.4M", doc_date=q2),
                 _c("$41.0M", doc_date=(q2[0] + 6, q2[1] + 6)))["verdict"] == "conflict"
