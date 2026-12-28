"""cg299 - re-reading, the risks the cg298 review left. A fake provider; no model, no network. Invented data."""
import json

import pytest

from canongraph import rereading as RR, reading
from tests._calm_memory import calm_memory  # noqa: F401
from tests.test_cg167_overview import S, _on  # noqa: F401
from tests.test_cg297_rereading import (  # noqa: F401
    CALL, DRAFT, FINAL, MEMO, NOTE, AT, Fake, _clock, _docs, _setup, _tick, fake, find, handles, run, stated,
    updates_link)

def note_h(pr):
    return next(h for h in handles(pr) if h.startswith("d") and f'handle="{h}" kind="note"' in pr)


LONG36, LONG24 = "The larch supply contract runs for 36 months", "The larch supply contract runs for 24 months"


# -- 1. a quote must carry meaning ------------------------------------------------------------------------

@pytest.mark.parametrize("q,ok", [("runs for 36 months", False), ("36 months", False), ("Signed 4 March", False),
                                  ("the larch contract", False), ("larch", False),
                                  ("Revenue 412,300", True), ("Net revenue: $412,300", True),
                                  (LONG36, True), ("The contract runs for 36 months.", True)])
def test_a_quote_carries_meaning_or_is_a_figure_with_its_label(q, ok):
    assert RR._carries(q) is ok


def test_a_short_quote_supports_no_link_and_no_stated_statement_and_is_counted(S, fake):
    _docs(S)
    _setup(S)
    fake.reply = lambda pr: {
        "links": [updates_link(pr, quote_a="runs for 36 months"), updates_link(pr, quote_b="24 months")],
        "statements": [stated(pr, "The larch contract is 36 months.", "36 months", "36 months"),
                       stated(pr, "The larch contract runs 36 months.", "36 months", LONG36)]}
    out = run(S)
    assert out["made"] == 1 and out["dropped"] == 3
    assert RR.load(S)["links"] == {} and [s["text"] for s in RR.load(S)["stmts"].values()] == \
        ["The larch contract runs 36 months."]


def test_a_figure_with_its_label_can_be_a_stated_quote(S, fake):
    S.ingest_document("Fern sheet.md", "# Fern sheet\n\nRevenue 412,300\nCost 100,000\n", source="Fern sheet.md")
    _setup(S)
    fake.reply = lambda pr: {"statements": [stated(pr, "Fern revenue is 412,300.", "Revenue 412,300", "Revenue 412,300")]}
    assert run(S)["made"] == 1


# -- 2. "stated" means a document or a call said it -------------------------------------------------------------

def test_a_statement_resting_only_on_a_note_is_from_a_note_never_stated(S, fake):
    _docs(S)
    _setup(S)
    fake.reply = lambda pr: {"statements": [
        {"id": None, "text": "The larch term was agreed at 24 months.", "mark": "stated",
         "source": note_h(pr),
         "quote": "The larch supply contract runs for 24 months"}]}
    run(S)
    st = list(RR.load(S)["stmts"].values())
    assert [s["mark"] for s in st] == ["note"] and st[0]["doc"] == NOTE
    v = RR.view(S)["statements"][0]
    assert v["mark"] == "note" and v["source"]["doc_id"] == NOTE
    from canongraph.overview import text
    lines = text._understanding_lines({"understanding": RR.view(S)})
    assert any(ln.startswith("- from a note: The larch term") for ln in lines)
    assert not any(ln.startswith("- stated:") for ln in lines) and "from a note" in lines[0]
    fake.reply = lambda pr: {}
    _tick(S)
    run(S)
    assert "from a note: The larch term" in fake.prompts[-1]


def test_nothing_is_deduced_from_a_statement_that_rests_on_a_note(S, fake):
    _docs(S)
    _setup(S)
    fake.reply = lambda pr: {"statements": [
        {"id": None, "text": "The larch term was agreed at 24 months.", "mark": "stated", "source": note_h(pr),
         "quote": "The larch supply contract runs for 24 months"}]}
    run(S)
    _tick(S)
    fake.reply = lambda pr: {"statements": [{"id": None, "text": "Half of it is a year.", "mark": "deduced",
                                             "from": [find(pr, "larch term", "t")], "why": "24 months is 2 years"}]}
    out = run(S)
    assert out["dropped"] == 1 and len(RR.load(S)["stmts"]) == 1


def test_a_document_still_states(S, fake):
    _docs(S)
    _setup(S)
    fake.reply = lambda pr: {"statements": [stated(pr, "The larch contract runs 36 months.", "36 months", LONG36)]}
    run(S)
    assert [s["mark"] for s in RR.load(S)["stmts"].values()] == ["stated"]


# -- 3. manual means manual -------------------------------------------------------------------------------------

def test_with_reading_set_to_manual_re_reading_runs_only_on_the_click(S, fake):
    _docs(S)
    _setup(S)
    reading.change_settings(S, auto=False)
    g = RR.plan(S, now=1e9)
    assert g["run"] is False and g["code"] == "manual" and "only when you ask" in g["note"]
    out = RR.run(S, now=1e9)
    assert out["ran"] is False and out["code"] == "manual" and fake.calls == 0
    assert RR.status(S)["now"]["code"] != "manual"           # the person's own click is allowed
    assert RR.run(S, click=True)["ran"] is True and fake.calls == 1


def test_with_reading_automatic_re_reading_still_runs_by_itself(S, fake):
    _docs(S)
    _setup(S)
    assert RR.plan(S, now=1e9)["run"] is True


# -- 4. "Not right" survives ------------------------------------------------------------------------------------

def _rejected(prompt):
    return prompt.split("<rejected>")[1].split("</rejected>")[0]


def _state_after_not_right(S, fake):
    _docs(S)
    _setup(S)
    fake.reply = lambda pr: {"statements": [stated(pr, "The larch contract runs 36 months.", "36 months", LONG36)]}
    r1 = run(S)["run"]
    _tick(S)
    fake.reply = lambda pr: {"statements": [stated(pr, "The larch contract runs 36 months, signed 4 March.", "36 months",
                                                   LONG36 + ". Signed 4 March") | {"id": find(pr, "runs 36 months", "t")}]}
    r2 = run(S)["run"]
    sid = next(iter(RR.load(S)["stmts"]))
    assert RR.load(S)["stmts"][sid]["text"].endswith("signed 4 March.")
    assert RR.not_right(S, sid) is True
    return sid, r1, r2


def test_not_right_stays_withdrawn_when_a_later_run_is_undone(S, fake):
    sid, r1, r2 = _state_after_not_right(S, fake)
    assert RR.undo_run(S, r2) >= 1
    assert RR.view(S)["statements"] == [] and RR.load(S)["stmts"][sid]["active"] is False
    fake.reply = {}
    _tick(S)
    run(S)
    assert "The larch contract runs 36 months." in _rejected(fake.prompts[-1])      # the text it went back to


def test_not_right_survives_the_undo_of_the_run_that_made_the_statement(S, fake):
    sid, r1, r2 = _state_after_not_right(S, fake)
    RR.undo_run(S, r1)                                   # takes the statement and every later change to it back
    assert RR.view(S)["statements"] == []
    fake.reply = {}
    _tick(S)
    run(S)
    assert "signed 4 March" in _rejected(fake.prompts[-1])


def test_not_right_survives_a_base_version_rebuild_and_a_restart(S, fake, monkeypatch):
    sid, r1, r2 = _state_after_not_right(S, fake)
    from canongraph.overview import build as B, view as OV
    monkeypatch.setattr(B, "BASE_VERSION", B.BASE_VERSION + 1)       # a rebuild of the Overview under a new base
    OV.refresh_text(S)
    assert RR.view(S) is None or RR.view(S)["statements"] == []
    RR._HELD.clear()                                                  # an engine restart: nothing but the disk is left
    RR._WATCH.clear()
    RR._ACT.update(t=0.0, w=0.0)
    S._reset_backend()
    assert RR.load(S)["stmts"][sid]["active"] is False
    fake.reply = {}
    _tick(S)
    run(S)
    assert "signed 4 March" in _rejected(fake.prompts[-1])


def test_the_rejection_is_kept_on_its_own_record_and_no_undo_brings_the_statement_back(S, fake):
    sid, r1, r2 = _state_after_not_right(S, fake)
    u = RR.load(S)
    assert u["rejected"][sid]["text"].endswith("signed 4 March.")
    RR.undo_run(S, r2)
    assert not [s for s in RR.load(S)["stmts"].values() if s["active"]]


def test_forgetting_the_document_removes_the_rejected_words_too(S, fake):
    sid, r1, r2 = _state_after_not_right(S, fake)
    RR.forget_document(S._resolved().data_dir, FINAL)
    assert RR.load(S)["rejected"] == {}


# -- 5. the sent line tells the truth ---------------------------------------------------------------------------

def _sent_rows(S):
    from canongraph import consent
    return [r for r in consent._rows(S, consent.SENT) if r.get("feature") == "reading"]


def test_the_record_of_what_was_sent_names_each_kind_with_its_own_count(S, fake):
    _docs(S)
    S.ingest_document("Fern call.vtt", "WEBVTT\n\n00:00:05.000 --> 00:00:12.000\nAda Birch: We grow 400 ferns a year.\n\n",
                      source="Fern call.vtt")
    _setup(S)
    run(S)                                            # everything is read once
    _tick(S)
    S.ingest_document("notes/birch-20260102-000000", "Birch\n\nThe birch order is 40 trees for the spring.",
                      source="session notes")
    AT["notes/birch-20260102-000000"] = 30.0
    from canongraph import session_log as SL
    SL.record_call("search", None, "how many birch trees are ordered?", {"returned": [], "written": []}, 10, 1.0)
    fake.reply = {}
    run(S)
    row = _sent_rows(S)[-1]
    assert row["calls"] == 1 and row["notes"] == 1 and row["documents"] == 1 and row["questions"] >= 0
    assert row["context"] >= 1 and row["transcripts"] == 0
    assert "characters" in row
    from canongraph import consent
    line = consent.summary_line("reading", consent.last_sent(S, "reading"))
    assert "1 document" in line and "1 note" in line and "shown as context" in line


def test_a_batch_that_the_last_check_stops_records_nothing_as_sent(S, fake, monkeypatch):
    _docs(S)
    _setup(S)
    orig, agreed = RR._shared_count, RR.agreed

    def flip(S_, *a, **k):
        r = orig(S_, *a, **k)
        if a and a[0] == 1:
            monkeypatch.setattr(RR, "agreed", lambda s: False)      # the person withdrew their agreement just now
        return r
    monkeypatch.setattr(RR, "_shared_count", flip)
    out = run(S)
    assert fake.calls == 0 and _sent_rows(S) == []
    assert out["failed"] and RR._state(S)["sent"] == {}             # never left: it may go once the agreement is back
    monkeypatch.setattr(RR, "agreed", agreed)
    monkeypatch.setattr(RR, "_shared_count", orig)
    assert run(S)["ran"] is True and len(_sent_rows(S)) == 1


# -- 6. a restart in the middle of a run ------------------------------------------------------------------------

class Crash(BaseException):
    pass


def _crash(monkeypatch):
    def die(prompt, model, budget):
        raise Crash()
    monkeypatch.setattr(reading, "CALLER", die)


def _restart():
    RR._HELD.clear()
    RR._WATCH.clear()


def test_a_lost_batch_is_sent_again_at_the_next_run_once_more_that_day_and_counted(S, fake, monkeypatch):
    _docs(S)
    _setup(S)
    _crash(monkeypatch)
    with pytest.raises(Crash):
        run(S)
    _restart()
    (RR._dir(S) / "run.lock").unlink(missing_ok=True)
    assert RR.calls_today(S) == 1
    _crash(monkeypatch)
    with pytest.raises(Crash):                          # lost again: the one more send of the day
        run(S)
    _restart()
    (RR._dir(S) / "run.lock").unlink(missing_ok=True)
    assert RR.calls_today(S) == 2                       # the second send was counted in the day's limit
    f = Fake()
    monkeypatch.setattr(reading, "CALLER", f)
    assert run(S)["ran"] is False and f.calls == 0      # no third send today
    assert RR.calls_today(S) == 2


def test_a_lost_batch_does_not_wait_a_day_but_respects_the_daily_limit(S, fake, monkeypatch):
    _docs(S)
    _setup(S, per_day=1)
    _crash(monkeypatch)
    with pytest.raises(Crash):
        run(S)
    _restart()
    (RR._dir(S) / "run.lock").unlink(missing_ok=True)
    f = Fake()
    monkeypatch.setattr(reading, "CALLER", f)
    assert run(S)["ran"] is False and f.calls == 0      # the limit of 1 is used up, so nothing more goes
    RR.save_settings(S, per_day=2)
    assert run(S)["ran"] is True and f.calls == 1       # the same day, well before 24 hours


def test_kinds_counts_each_kind_by_itself():
    src = [{"kind": "document", "changed": True}, {"kind": "call", "changed": True}, {"kind": "call", "changed": True},
           {"kind": "note", "changed": True}, {"kind": "document", "changed": False}, {"kind": "note", "changed": False}]
    assert RR._kinds(src, [{"q": 1}, {"q": 2}, {"q": 3}]) == {"documents": 1, "transcripts": 2, "notes": 1,
                                                              "questions": 3, "context": 2}
    from canongraph import consent
    line = consent.summary_line("reading", {"at": "2026-12-01T10:00:00+00:00", "documents": 1, "transcripts": 2,
                                            "notes": 1, "questions": 3, "context": 2})
    assert line == ("Last sent: 1 document, 2 calls, 1 note, 3 questions asked in AI apps, "
                    "2 older documents shown as context on 1 Dec.")


# -- 7. calls kept on this Mac: what was saved in a session that was handed a call's text -------------------------

N_A, N_B = "notes/rowan-a-20260103-000000", "notes/rowan-b-20260103-000100"
Q_A, Q_B = "what did Ada say about the rowan order?", "how many birch trees are ordered?"


def _log_row(monkeypatch, tool, query, returned=(), written=(), new_session=False):
    from canongraph import session_log as SL
    monkeypatch.setattr(SL, "GAP_S", -1 if new_session else 1800)
    SL.record_call(tool, None, query, {"returned": [(d, "") for d in returned], "written": [("note", w) for w in written]},
                   10, 1.0)


def _two_sessions(S, tmp_path, monkeypatch):
    from tests.test_cg297_rereading import _call_file
    _call_file(tmp_path, S)
    S.ingest_document(N_A, "Rowan A\n\nAda wants the rowan order doubled.", source="session notes")
    S.ingest_document(N_B, "Birch B\n\nThe birch order is 40 trees for the spring.", source="session notes")
    call = sorted(RR._call_ids(S))
    assert call
    _log_row(monkeypatch, "search", Q_A, returned=call, new_session=True)        # session A: a call's text came back
    _log_row(monkeypatch, "remember", None, written=[N_A])
    _log_row(monkeypatch, "search", Q_B, returned=[FINAL], new_session=True)     # session B: only a document
    _log_row(monkeypatch, "remember", None, written=[N_B])


def _keep_calls(monkeypatch, on=True):
    from canongraph.calls import summary
    monkeypatch.setattr(summary, "memory_settings", lambda S_: {"no_model": on})


def test_a_note_and_a_question_saved_in_a_session_that_was_handed_a_call_stay_out_of_the_prompt(S, fake, tmp_path,
                                                                                            monkeypatch):
    _docs(S)
    _setup(S)
    _two_sessions(S, tmp_path, monkeypatch)
    _keep_calls(monkeypatch)
    sc = RR.scan(S)
    assert [n["id"] for n in sc["notes"] if n["id"] in (N_A, N_B)] == [N_B]
    assert N_A not in sc["hashes"] and N_B in sc["hashes"]
    assert [r["query"] for r in sc["log"]] == [Q_B]
    out = run(S)
    assert out["ran"] is True
    sent = "\n".join(fake.prompts)
    assert "rowan order doubled" not in sent and Q_A not in sent and "rowan" not in sent.lower()
    assert "birch order is 40 trees" in sent and Q_B in sent


def test_when_calls_may_be_sent_the_same_note_and_question_go(S, fake, tmp_path, monkeypatch):
    _docs(S)
    _setup(S)
    _two_sessions(S, tmp_path, monkeypatch)
    _keep_calls(monkeypatch, on=False)
    sc = RR.scan(S)
    assert {n["id"] for n in sc["notes"]} >= {N_A, N_B} and {r["query"] for r in sc["log"]} == {Q_A, Q_B}


def test_what_an_earlier_pass_made_from_a_held_back_note_is_not_shown_either(S, fake, tmp_path, monkeypatch):
    _docs(S)
    _setup(S)
    _two_sessions(S, tmp_path, monkeypatch)
    fake.reply = lambda pr: {"statements": [{"id": None, "text": "Ada wants the rowan order doubled.", "mark": "stated",
                                             "source": find(pr, "rowan order doubled", "d"),
                                             "quote": "Ada wants the rowan order doubled"}]}
    run(S)
    assert [s["mark"] for s in RR.load(S)["stmts"].values()] == ["note"]
    _keep_calls(monkeypatch)
    fake.reply = {}
    _tick(S)
    run(S)
    assert "rowan" not in fake.prompts[-1].lower()


def test_settings_say_in_one_sentence_that_hand_written_notes_about_a_call_are_still_sent(S, monkeypatch):
    _setup(S)
    _keep_calls(monkeypatch, on=False)
    assert RR.status(S)["calls_kept_note"] == ""
    _keep_calls(monkeypatch)
    note = RR.status(S)["calls_kept_note"]
    assert "notes you write by hand about a call are still sent" in note and "switch re-reading off" in note
    assert note.count(".") == 1
