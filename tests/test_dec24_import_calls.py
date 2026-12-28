"""24 Dec: names with accented capitals, Q: / A: transcripts, plain action phrasings, and numbers or
agreements a summary made up. Every name is invented."""
import pytest

from canongraph.calls import digest as D, parsers as PA, summary as SM


def test_names_starting_with_any_capital_keep_their_own_words():
    timed = ("[00:00:01] Hanne Vik: Morning everyone, shall we start.\n"
             "[00:00:09] Øyvind Bø: I will send the pack on Monday.\n"
             "[00:00:20] Hanne Vik: Good, thank you.\n[00:00:31] Łukasz Åberg: Fine by me too.\n")
    tr = PA.detect(timed.encode(), "a.txt")
    assert [s.speaker for s in tr.segments] == ["Hanne Vik", "Øyvind Bø", "Hanne Vik", "Łukasz Åberg"]
    plain = "".join(f"Åse Nygård: we sent the pack again number {i}.\nØyvind Bø: thank you, that is fine.\n" for i in range(4))
    assert PA.detect(plain.encode(), "a.txt").speakers() == ["Åse Nygård", "Øyvind Bø"]


QA = [("Q", "How do you find the service?"), ("A", "Good mostly, but invoices are wrong at times."),
      ("Q", "Would you switch supplier?"), ("A", "Not this year, the team is too busy."),
      ("Q", "What would you change first?"), ("A", "The way credits are raised.")]


@pytest.mark.parametrize("name,head,filler,timed", [
    ("Customer call Nordvik.txt", "", "", False), ("a.txt", "Transcript", "", False),
    ("a.txt", "", "Yeah, ", False), ("a.txt", "", "", True)])
def test_q_and_a_that_is_spoken_is_a_call(name, head, filler, timed):
    lines = [head] + [(f"[00:0{i}:00] " if timed else "") + f"{who}: {filler if who == 'A' else ''}{said}"
                      for i, (who, said) in enumerate(QA)]
    tr = PA.detect("\n".join(lines).encode(), name)
    assert tr is not None and tr.speakers() == ["Q", "A"]


def test_a_q_and_a_document_is_still_a_document():
    text = "Frequently asked questions\n" + "".join(f"{w}: {s}\n" for w, s in QA)
    assert PA.detect(text.encode(), "faq.txt") is None


def _cues(*said):
    return D.call_cues([{"ts": f"00:{i:02d}", "speaker": who, "text": t} for i, (who, t) in enumerate(said)])


def test_action_and_decision_phrasings():
    decisions, actions = _cues(
        ("Ingrid", "Mette, could you check the backup and come back to us?"),
        ("Per", "We need to get the auditors in before May."),
        ("Tove", "We're going with the packaged system."),
        ("Tove", "Action: Per-Olav to share the audited accounts."))[:2]
    assert [d["text"] for d in decisions] == ["We're going with the packaged system."]
    assert [(a["owner"], a["speaker"]) for a in actions] == [("Mette", "Ingrid"), (None, "Per"), ("Per-Olav", "Tove")]


@pytest.mark.parametrize("said", [
    "Mette, could you explain what you meant by that?", "We need to think about the culture.",
    "Do we need to get the auditors in before May?", "We needed to get it signed before May.",
    "We need to understand why revenue fell before May.", "If we're going with that, the price changes.",
    "Frankly, the weather was poor before May.", "We are not going to change anything."])
def test_ordinary_sentences_are_not_actions_or_decisions(said):
    got = _cues(("Siv", said))
    assert not got[0] and not got[1]


LINES = [{"ts": "00:10", "start_s": 10, "speaker": "Siv", "text": "Revenue was 12.4 million and we have not agreed the depot move."},
         {"ts": "00:40", "start_s": 40, "speaker": "Per", "text": "We agreed to hold the price at 240."}]


def test_every_section_drops_numbers_nobody_said_and_agreements_the_line_denies():
    bad = [{"text": "Revenue was 14.2 million", "ts": "00:10"}, {"text": "The depot move is agreed", "ts": "00:10"},
           {"text": "Headcount is 512", "ts": "00:10"}]
    good = [{"text": "Revenue was 12.4 million", "ts": "00:10"}, {"text": "The depot move is not agreed", "ts": "00:10"},
            {"text": "Price agreed at 240", "ts": "00:40"}]
    rows = bad + good
    got, dropped = SM.validate({
        "takeaways": rows, "context": rows, "open_questions": rows, "action_items": rows,
        "topics": [{"heading": "Money", "points": rows}],
        "positions": [dict(r, label="Depot") for r in rows] + [{"label": "Price 420", "text": "Held", "ts": "00:40"}],
        "decisions": rows}, LINES, "T", "auto")
    want = [r["text"] for r in good]
    for section in ("takeaways", "context", "open_questions", "action_items", "positions", "decisions"):
        assert [x["text"] for x in got[section]] == want, section
    assert [x["text"] for x in got["topics"][0]["points"]] == want
    assert dropped >= 7 * len(bad)
