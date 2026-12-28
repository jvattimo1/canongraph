"""Document dates: the document's own date wins over a stale file stamp (fictional fixtures)."""
from canongraph.docdates import resolve as R

OLD = {"created": "2013-12-23T10:00:00Z", "modified": "2013-12-23T10:00:00Z"}
NEW = {"created": "2013-12-23T10:00:00Z", "modified": "2026-10-05T09:30:00Z"}


def test_a_title_date_beats_a_template_creation_stamp_when_the_file_was_saved_since():
    # created by a 2013 template, last saved in Oct 2026: a June 2026 cover date is no "target"
    text = "Fictional Orchard Review\nPrepared for advisers | June 2026\nbody text"
    d = R.resolve(text, "orchard-review.docx", NEW)
    assert d["label"].startswith("2026-06") and d["basis"] in ("title", "metadata_modified")
    assert d["basis"] != "metadata_created"


def test_a_stated_date_is_still_a_target_when_it_is_after_every_file_stamp():
    text = "Fleet Vision\nOur 2030 Fleet Vision\nbody"
    d = R.resolve(text, "vision.docx", {"created": "2025-03-01T00:00:00Z",
                                         "modified": "2025-03-02T00:00:00Z"})
    assert d["label"].startswith("2025")          # the stamp, labelled as such
    assert d["basis"].startswith("metadata")


def test_filename_date_survives_an_ancient_created_stamp_when_modified_is_recent():
    d = R.resolve("", "Freight Brief - Mar 2026.docx", NEW)
    assert d["label"].startswith("2026-03")


def test_agreement_and_period_markers_are_read_from_the_text():
    pad = "".join(f"Clause {i}. The parties agree to something long enough to fill a line of text.\n"
                  for i in range(12))
    t = "FICTIONAL SUPPLY AGREEMENT\n" + pad + "This agreement is made on 4 March 2025 between A and B."
    assert R.resolve(t, "supply.docx", {})["label"] == "2025-03-04"
    t = "Management accounts\n" + pad + "For the year ended 31 March 2026\nrevenue 1,234"
    assert R.resolve(t, "accounts.xlsx", {})["label"] == "2026-03-31"
    t = "Schedule A\n" + pad + "Effective date: 1 July 2024\nterms"
    assert R.resolve(t, "sched.docx", {})["label"] == "2024-07-01"


def test_a_file_stamp_used_alone_says_so():
    d = R.resolve("plain text with no date at all", "notes.docx",
                  {"created": "2024-05-06T00:00:00Z"})
    assert d["basis"] == "metadata_created"
    assert "file" in (d.get("note") or "").lower()


def test_an_exact_cover_date_beats_a_template_stamp_that_was_never_updated():
    stamp = {"created": "2013-12-23T23:15:00Z", "modified": "2013-12-23T23:15:00Z"}
    text = "Fictional Orchard Technology Analysis\nIndependent assessment | 21 October 2026\nbody"
    d = R.resolve(text, "orchard-analysis.docx", stamp)
    assert d["label"] == "2026-10-21" and d["basis"] == "title"


def test_a_vague_future_year_stays_a_target_even_for_a_template_stamp():
    # the template stamp is no evidence, and a year after today is a target, not a date
    stamp = {"created": "2013-12-23T23:15:00Z", "modified": "2013-12-23T23:15:00Z"}
    d = R.resolve("Orchard 2030 Vision\nbody", "vision.docx", stamp)
    assert d is None


# python-docx / python-pptx stamp every file they build with their own template's dates. Those
# stamps say nothing about the document, so they are no evidence at all (not an upper bound).
PY_DOCX = {"created": "2013-12-23T23:15:00Z", "modified": "2013-12-23T23:15:00Z"}
PY_PPTX = {"created": "2013-01-27T09:14:16Z", "modified": "2013-01-27T09:15:58Z"}


def test_a_library_template_stamp_is_never_the_documents_date():
    for stamp in (PY_DOCX, PY_PPTX):
        assert R.resolve("plain text with no date at all", "notes.docx", stamp) is None


def test_a_stated_year_dates_a_file_whose_only_stamp_is_a_library_template():
    text = "Fictional Orchard Technology Carve-out Analysis 2026\nbody text"
    d = R.resolve(text, "orchard-analysis.docx", PY_DOCX)
    assert d is not None and d["label"].startswith("2026")


def test_a_real_2013_stamp_is_still_a_date():
    d = R.resolve("no date here", "old.docx", {"created": "2013-12-23T10:00:00Z"})
    assert d["label"].startswith("2013") and d["basis"] == "metadata_created"
