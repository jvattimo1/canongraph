"""A data room stamps every page with who downloaded it and when. Field test, 21 Dec: one fifth of a
project's passages carried that stamp as their heading, so the place shown for a hit was a person's
name and a time instead of the section."""
from canongraph.locators import locator

STAMP = "confidential Ada Example examplecapital.com Mar 03, 2031 09:15 GMT-05:00"
NOTICE = "© 2031 Example Partners  |  Reproduction and/or distribution prohibited"


def test_a_download_stamp_is_left_out_of_the_place():
    assert locator("report.pdf", page=7, heading_path=f"{STAMP} > Capex (1)") == "p.7 · Capex (1)"
    assert locator("report.pdf", page=7, heading_path=STAMP) == "p.7"
    assert locator("report.pdf", page=7, heading_path=f"Project > {NOTICE} > Plan") == "p.7 · Project > Plan"
    assert locator("notes.docx", page=2, heading_path=STAMP, text="a\n\nb", char_start=3) == "para 3, p.2"


def test_real_headings_are_kept():
    for h in ("Confidential information handling", "Contact: examplecapital.com", "Opening hours 09:15 to 17:00",
              "Copyright and licences", "3. Capex 2031"):
        assert locator("report.pdf", page=7, heading_path=h) == f"p.7 · {h}"
    assert locator("model.xlsx", heading_path="Summary > B4:H37") == "Summary!B4:H37"
    assert locator("call.txt", heading_path="12:05 · Speaker-1") == "12:05 · Speaker-1"
