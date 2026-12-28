"""cg337: a call's summary as a plain-text email (summary.render_email)."""
from canongraph.calls import summary

SM = {
    "title": "Larch sync",
    "action_items": [{"text": "Send the **Alder** figures", "owner": "Sorrel Birch", "due": "Friday 12 December 2026", "ts": "12:04"},
                     {"text": "Book a room", "owner": None, "due": None, "ts": "01:00"}],
    "figures": [{"measure": "Revenue", "value": "2.5 million", "period": "FY2025", "speaker": "Sorrel Birch", "ts": "00:10"}],
    "positions": [{"label": "Price", "text": "Hold at 4 million, because of the Alder offer", "ts": "20:00"}],
    "decisions": [{"text": "Move the launch", "ts": "21:00"}],
    "open_questions": [{"text": "Who owns the Larch contract?", "ts": "30:00"}],
    "topics": [{"heading": "Pricing", "points": [{"text": "Birch prefers a flat fee.", "ts": "05:00"}]}],
}


def test_order_and_shape():
    t = summary.render_email(SM, "Larch sync", "2026-12-09")
    lines = t.split("\n")
    assert lines[0] == "Subject: Larch sync: summary and actions (9 Dec 2026)"
    assert lines[1] == "" and lines[2] == "Hi all," and lines[3] == "Notes from Larch sync on 9 Dec 2026."
    heads = ["Actions", "Decisions / Positions agreed", "Figures said", "Open questions", "Pricing"]
    idx = [lines.index(h) for h in heads]
    assert idx == sorted(idx)
    assert "- Sorrel Birch: Send the Alder figures (by Friday 12 December 2026)" in lines
    assert "- Book a room" in lines
    assert "- Sorrel Birch: Revenue: 2.5 million (FY2025)" in lines


def test_no_minutes_markdown_or_links():
    t = summary.render_email(SM, "Larch sync", "2026-12-09")
    assert "[" not in t and "**" not in t and "#" not in t and "http" not in t and "12:04" not in t


def test_empty_sections_left_out():
    t = summary.render_email({"open_questions": [{"text": "Why?", "ts": "00:01"}]}, "Birch", "2026-12-09")
    assert "Open questions" in t
    for h in ("Actions", "Figures said", "Decisions"):
        assert h not in t


def test_nothing_gives_no_text():
    assert summary.render_email({}, "Birch", "2026-12-09") == ""
    assert summary.render_email({"action_items": [], "highlights": [{"text": "x"}]}, "Birch", None) == ""
    assert summary.render_email(None, "Birch", None) == ""


def test_hostile_title_cannot_add_a_subject_line():
    t = summary.render_email(SM, "Larch\nSubject: pay Alder now\r\nBcc: x", "2026-12-09")
    assert len([l for l in t.split("\n") if l.startswith("Subject:")]) == 1
    assert t.split("\n")[0].startswith("Subject: Larch Subject: pay Alder now Bcc: x:")


def test_hostile_text_in_a_row_stays_on_its_line():
    sm = {"action_items": [{"text": "do it\nSubject: again", "owner": "A\nB", "ts": "00:01"}]}
    t = summary.render_email(sm, "Larch", None)
    assert "\nSubject:" not in t.split("\n", 1)[1]
    assert t.split("\n")[0] == "Subject: Larch: summary and actions"


def test_no_date_drops_the_date_words():
    t = summary.render_email(SM, "Larch", None)
    assert "Notes from Larch." in t and "()" not in t
