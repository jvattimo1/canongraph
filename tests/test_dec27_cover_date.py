"""27 Dec: a report whose cover is page 2, behind a notice page, was dated by its file stamp."""
from datetime import date

import pytest

from canongraph.docdates import resolve as D

TODAY = date(2026, 12, 27)
META = {"created": "2026-03-31T22:29:54Z", "modified": "2026-03-31T22:29:54Z"}
NOTICE = "=== p.1 ===\n" + "This report is confidential and is for the use of the client only.\n" * 9 + "=== p.2 ===\n"


def _get(text, name="Alder Diligence Report v3.31.pdf", meta=META):
    return D.resolve(text, name, meta, today=TODAY)


def test_the_cover_behind_a_notice_page_dates_the_report():
    got = _get(NOTICE + "Prepared for Alder Ltd\n\nMarch 27, 2026\n\nProject Alder\n=== p.3 ===\nSummary\n")
    assert got["day"] == "2026-03-27" and got["basis"] == "text"


@pytest.mark.parametrize("body", [
    "March 27, 2026\nKick-off\nApril 9, 2026\nReview\n",          # a schedule
    "Due date\nMarch 27, 2026\n",
    "The lease\nstarts on March 27, 2026 and runs on\n",          # inside a sentence
    "27/03/2026\n",                                               # a table cell
    "March 2026\n",
])
def test_other_lines_do_not_date_it(body):
    got = _get(NOTICE + body)
    assert got["day"] == "2026-03-31" and got["basis"] == "metadata_created"


def test_a_stated_date_still_comes_first():
    got = _get(NOTICE + "March 27, 2026\n\nReport date: 2 April 2026\n")
    assert got["day"] == "2026-04-02"


def test_never_a_date_after_the_import_day():
    assert _get(NOTICE + "March 27, 2027\n")["basis"] == "metadata_created"


@pytest.mark.parametrize("body", [
    "You are invited to the Alder supplier day\nHarbour Hall\n20 May 2026\n",
    "Alder town hall\n20 May 2026\n",                               # after the file was made
    "Commencement Date\n1 April 2019\n", "Order date\n3 May 2021\n", "Submission deadline\n3 May 2024\n",
    "Date of birth\n3 May 1984\n", "Due date\nAmount\n14 March 2026\n", "14 June 2024\nExpiry date\n",
    "Signed for Alder Ltd\nJ. Birch\n14 June 2019\n", "We refer to your letter of\n3 May 2021\n",
    "Company history\nFounded in Leeds\n12 September 1994\n", "VALID UNTIL:\n30 June 2021\n",
])
def test_another_things_date_is_not_the_reports(body):
    assert _get(NOTICE + body, "Alder Paper.pdf")["basis"] == "metadata_created"


def test_a_plain_date_label_above_is_the_reports():
    assert _get(NOTICE + "Report date\n27 March 2026\n", "Alder Paper.pdf")["day"] == "2026-03-27"


def test_a_line_cut_short_is_not_a_date_line():
    pad = "x" * 70 + "\n"
    head = NOTICE + pad * ((2900 - len(NOTICE)) // len(pad))
    head += "y" * (3000 - len(head) - len("March 27, 2026") - 1) + "\n"
    assert len(head) + len("March 27, 2026") == 3000
    assert _get(head + "March 27, 2026 was the day the plan changed\n")["basis"] == "metadata_created"
