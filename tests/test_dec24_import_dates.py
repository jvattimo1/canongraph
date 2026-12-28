"""24 Dec: a document was dated from a loan maturity or a target, so newer versions looked older."""
from datetime import date

import pytest

from canongraph.docdates import resolve as D

TODAY = date(2026, 12, 24)


def _day(text, name="plan.docx", meta=None):
    got = D.resolve(text, name, meta, today=TODAY)
    return got and got.get("day")


@pytest.mark.parametrize("text,day", [
    ("Integration plan\nVersion 1, 10 January 2026\nTarget closing 30 November 2026\n", "2026-01-10"),
    ("Integration plan\nVersion 2, 20 March 2026\nTarget closing 30 September 2026\n", "2026-03-20"),
    ("Loan facilities at 31 December 2025\nBank loan matures 31 March 2028\n", "2025-12-31"),
    ("Loan facilities at 31 December 2025\nBank loan matures 31 March 2026\n", "2025-12-31"),
    ("Supply terms\nDraft of 5 May 2026\nEffective 1 January 2027\n", "2026-05-05"),
    ("Supply terms\nContract ends 31 May 2026\nPrepared 4 March 2025\n", "2025-03-04"),
    ("Status 3 June 2026\nDate: 9 June 2026\n", "2026-06-09"),
    ("Lease\nEffective 1 March 2024\n", "2024-03-01"),                 # nothing else dates it
    ("Closing balance as of 31 January 2026\n", "2026-01-31"),
])
def test_the_documents_own_date(text, day):
    for meta in (None, {"created": "2026-01-10T00:00:00Z", "modified": "2026-07-20T00:00:00Z"}):
        got = D.resolve(text, "plan.docx", meta, today=TODAY)
        assert got["from_month"] == int(day[:4]) * 12 + int(day[5:7]) - 1
        assert got.get("day") == day


@pytest.mark.parametrize("text", ["Targets\nTarget closing 30 November 2025\n",
                                  "Outlook\n31 March 2028\n", "Outlook 2028\n"])
def test_never_after_the_import_day_and_never_a_target(text):
    assert _day(text) is None


def test_a_stamp_from_the_future_is_not_used():
    assert _day("No date here.\n", meta={"created": "2031-05-01T00:00:00Z"}) is None


def test_re_dating_uses_the_day_of_the_import():
    from canongraph.docdates import redate
    from canongraph.docdates.events import KIND

    class Store:
        def current_documents(self):
            return [{"doc_id": "a.md", "source": "a.md", "text": "Notes\n3 June 2025\n"}]

        def query(self, sql, args=()):
            row = {"event_id": 1, "ts": "2025-01-05T10:00:00+00:00", "payload":
                   {"doc_id": "a.md", "actor": "resolver", "date": None}}
            return [row]

    got = redate.plan(Store())
    assert KIND and not got["events"]          # June 2025 is after the January import: still undated
