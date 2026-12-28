"""Saved notes in order of time, headings that open, and codes written with a space."""
import pytest

from canongraph import slim
from canongraph.tabular import rowindex


@pytest.fixture
def S(tmp_path, monkeypatch):
    monkeypatch.setenv("CANONGRAPH_HOME", str(tmp_path / "home"))
    from canongraph import server as mem
    mem._reset_backends() if hasattr(mem, "_reset_backends") else None
    mem.create_profile("notes-check") if hasattr(mem, "create_profile") else None
    mem.use_profile("notes-check")
    yield mem


def _note(S, monkeypatch, stamp, title, text):
    monkeypatch.setattr(slim.time, "strftime", lambda *a: stamp)
    out = slim.remember(text, title)
    monkeypatch.undo() if False else None
    assert out.startswith("saved")


def test_the_newer_of_two_notes_leads_and_the_older_says_so(S, monkeypatch):
    _note(S, monkeypatch, "20261101-101010", "Accounts contact", "Per-Olav is the main contact for the accounts team.")
    _note(S, monkeypatch, "20261201-101010", "Accounts contact", "The contact is now Tove Aas; Per-Olav has left.")
    text = slim.search("who is the main contact for the accounts team")
    new, old = text.index("accounts-contact-20261201"), text.index("accounts-contact-20261101")
    assert new < old
    assert "(2026-12-01)" in text and "(2026-11-01)" in text
    assert "[a newer note has this title: notes/accounts-contact-20261201-101010]" in text
    assert "Tove Aas" in slim.read("Accounts contact")          # opened by its title: the newest


def test_a_heading_search_prints_can_be_opened(S):
    body = "\n\n".join(["# Lease", "Intro words about the harbour."] + ["Filler line about the quay. " * 40] * 12
                       + ["## Schedule 2", "The deposit is 410."] + ["More filler for the pier. " * 40] * 12
                       + ["## 10. Litigation", "No claim is pending."])
    S.ingest_document("lease.md", body)
    assert "The deposit is 410." in slim.read("lease.md", at="Schedule 2")
    assert "No claim is pending." in slim.read("lease.md", at="Lease > 10. Litigation")
    assert "The deposit is 410." in slim.read("lease.md", at="Schedule 2 (2026-01-02)")
    assert "no " in slim.read("lease.md", at="Schedule 9").lower()[:200]


@pytest.mark.parametrize("q,want", [
    ("asset HM 4417", ["hm 4417"]), ("HM-4417", ["hm 4417"]), ("revenue FY 24", []), ("USD 5000 fee", []),
    ("SLA 2024", []), ("room B 12", []), ("room B 124", ["b 124"]), ("top 10 vendors", []), ("GDP 45%", []),
])
def test_codes_written_with_a_space(q, want):
    assert rowindex._terms(q)[0] == want


def test_the_heading_under_the_named_parent_opens_and_an_unclear_one_opens_nothing(S):
    fill = ["Filler line about the pier. " * 40] * 12
    S.ingest_document("rates.md", "\n\n".join(["# Mooring", "Boats.", "## Fees", "The fee is 510."] + fill
                                               + ["# Storage", "Crates.", "## Fees", "The fee is 935."] + fill))
    assert "935" in slim.read("rates.md", at="Storage > Fees")
    got = slim.read("rates.md", at="Mooring > Fees")
    assert "510" in got and "935" not in got
    both = slim.read("rates.md", at="Fees")
    assert not ("510" in both) ^ ("935" in both)            # never one of the two, unsaid


def test_notes_with_other_titles_are_not_one_note(S, monkeypatch):
    long = "Decision on the harbour mooring and storage contract for the "
    _note(S, monkeypatch, "20261101-101010", long + "renewal", "Renew the mooring contract at 510.")
    _note(S, monkeypatch, "20261201-101010", long + "termination", "End the mooring contract in May.")
    assert "a newer note" not in slim.search("harbour mooring contract")
    _note(S, monkeypatch, "20261202-101010", "Plan", "Older plan for the quay.")
    _note(S, monkeypatch, "20261203-101010", "Plan 2", "Second plan for the quay.")
    assert "Older plan" in slim.read("Plan")


def test_a_section_is_the_one_inside_every_parent_named(S):
    fill = "\n\n".join(["Filler line about the pier. " * 40] * 12)
    S.ingest_document("sites.md", f"# Site A\n\n## Terms\n\n### Fees\n\nThe fee is 510.\n\n{fill}\n\n# Site B\n\n## Terms\n\n### Fees\n\n"
                                  f"The fee is 935.\n\n{fill}\n\n# Mooring\n\nBoats only.\n\n# Storage\n\n## Rates\n\nThe rate is 77.\n\n{fill}\n")
    got = slim.read("sites.md", at="Site B > Terms > Fees")
    assert "935" in got and "510" not in got
    assert "The rate is 77" not in slim.read("sites.md", at="Mooring > Rates")
