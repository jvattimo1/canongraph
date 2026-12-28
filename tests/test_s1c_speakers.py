"""s1c: speakers on recorded calls. Invented names only; no audio, no models."""
from __future__ import annotations

import numpy as np

from canongraph.calls import fastpass as FP


def _unit(v):
    v = np.asarray(v, dtype=float)
    return v / np.linalg.norm(v)


def _two_voices(cos, secs=(600.0, 500.0)):
    """Two windows of one voice each; the two voices have the given cosine."""
    a = _unit([1.0, 0.0])
    b = _unit([cos, np.sqrt(1 - cos * cos)])
    ids = [(0, "0"), (1, "0")]
    return ids, [a, b], [secs[0], secs[1]], list(secs)


# ---- item 1: the attendee cap must not merge two unlike voices -------------------------------

def test_cap_does_not_merge_two_unlike_voices():
    ids, vecs, wts, talk = _two_voices(-0.02)
    got = FP.cluster_voices(ids, vecs, wts, FP.MERGE_SIM, talk=talk, cap=1)
    assert len(set(got.values())) == 2
def test_one_voice_split_just_above_the_floor_still_merges_under_the_cap():
    # one person whose voice changed mid-call (headset to phone line): cosine 0.25 > CAP_MERGE_FLOOR
    ids, vecs, wts, talk = _two_voices(0.25)
    got = FP.cluster_voices(ids, vecs, wts, FP.MERGE_SIM, talk=talk, cap=1)
    assert len(set(got.values())) == 1


def test_two_voices_just_below_the_floor_stay_two_under_the_cap():
    ids, vecs, wts, talk = _two_voices(0.15)
    got = FP.cluster_voices(ids, vecs, wts, FP.MERGE_SIM, talk=talk, cap=1)
    assert len(set(got.values())) == 2


def test_a_refused_pair_does_not_stop_a_mergeable_pair_being_merged():
    a = _unit([1.0, 0.0, 0.0])
    a2 = _unit([0.45, np.sqrt(1 - 0.45 ** 2), 0.0])      # the same person after a line change
    b = _unit([0.1, 0.0, 1.0])                            # a quiet, plainly different person
    ids = [(0, "0"), (1, "0"), (2, "0")]
    talk = [600.0, 300.0, 120.0]
    got = FP.cluster_voices(ids, [a, a2, b], talk, FP.MERGE_SIM, talk=talk, cap=2)
    assert got[(0, "0")] == got[(1, "0")] != got[(2, "0")]


def test_the_most_alike_pair_merges_first_not_the_quietest_voice():
    a = _unit([1.0, 0.0, 0.0])
    a2 = _unit([0.45, np.sqrt(1 - 0.45 ** 2), 0.0])      # the same person after a line change
    c = _unit([0.25, 0.0, np.sqrt(1 - 0.25 ** 2)])        # a quiet different person, a little like A
    ids = [(0, "0"), (1, "0"), (2, "0")]
    talk = [600.0, 300.0, 60.0]
    got = FP.cluster_voices(ids, [a, a2, c], talk, FP.MERGE_SIM, talk=talk, cap=2)
    assert got[(0, "0")] == got[(1, "0")] != got[(2, "0")]


def test_an_ordinary_call_reaches_the_cap_code_and_merges_only_the_split_voice():
    # three people; the first person's voice is fingerprinted two ways in different windows
    # (cosine 0.45, under MERGE_SIM so clustering leaves them apart): four clusters, cap 3
    p = [_unit([1, 0, 0, 0]), _unit([0, 1, 0, 0]), _unit([0, 0, 1, 0])]
    p0b = _unit([0.45, 0, 0, np.sqrt(1 - 0.45 ** 2)])
    ids = [(0, "0"), (0, "1"), (0, "2"), (1, "0"), (1, "1"), (1, "2")]
    vecs = [p[0], p[1], p[2], p0b, p[1], p[2]]
    talk = [120.0, 90.0, 80.0, 100.0, 90.0, 80.0]
    base = FP.cluster_voices(ids, vecs, talk, FP.MERGE_SIM, talk=talk)
    assert len(set(base.values())) == 4                    # without a cap: the split stays
    got = FP.cluster_voices(ids, vecs, talk, FP.MERGE_SIM, talk=talk, cap=3)
    assert len(set(got.values())) == 3 and got[(0, "0")] == got[(1, "0")]


# ---- item 2: a name applied only from "was addressed by name" is never saved to voice memory ---

from dataclasses import dataclass  # noqa: E402

from canongraph.calls import attendees as AT, voices as V  # noqa: E402


@dataclass
class Seg:
    speaker: str
    text: str
    start_s: float
    end_s: float


MANIFEST = {"user_name": "Rowan Fern", "attendees": ["Chris Lowe", "Dana Kline"]}
PRINTS = {"Speaker 1": {"emb": [0.1] * 8}}


def _annotate(segs):
    return AT.annotate(None, MANIFEST, segs, {}, PRINTS, use_voices=False)


def _remembered(monkeypatch, hist, applied):
    saved = []
    monkeypatch.setattr(V, "add", lambda S, name, emb, doc, label, src: saved.append(name) or True)
    AT.remember(None, "doc", applied, {}, PRINTS, hist)
    return saved


def test_a_name_from_addressing_only_is_not_saved_to_voice_memory(monkeypatch):
    segs = []
    for k in range(3):                      # Rowan asks Chris three times; Dana answers each time
        segs.append(Seg("Rowan Fern", "Chris, what is the churn figure?", k * 20.0, k * 20.0 + 4))
        segs.append(Seg("Speaker 1", "About eight percent.", k * 20.0 + 5, k * 20.0 + 9))
    applied, _out, hist = _annotate(segs)
    assert applied.get("Speaker 1") == "Chris Lowe"          # the behaviour that stays (naming)
    assert _remembered(monkeypatch, hist, applied) == []     # but the wrong voice is not memorised


def test_a_self_introduction_is_still_saved(monkeypatch):
    segs = [Seg("Speaker 1", "Hi, this is Dana Kline from Larch.", 0, 4),
            Seg("Rowan Fern", "Welcome Dana.", 5, 7)]
    applied, _out, hist = _annotate(segs)
    assert applied.get("Speaker 1") == "Dana Kline"
    assert _remembered(monkeypatch, hist, applied) == ["Dana Kline"]


def test_history_rows_without_a_reason_keep_the_old_behaviour(monkeypatch):
    hist = [{"label": "Speaker 1", "by": "auto:cue"}]
    assert _remembered(monkeypatch, hist, {"Speaker 1": "Dana Kline"}) == ["Dana Kline"]


# ---- item 3: a failed separation window must not wipe the windows already separated ----------

import pytest  # noqa: E402

from canongraph.calls import recording as REC  # noqa: E402


def _fp_with_windows(dia_failed):
    from pathlib import Path
    fp = FP.FastPass(Path("/nonexistent"), 15)
    fp.tracks["system"].segs = [FP.Seg(1.0, 3.0, "hello there", [(1.0, "hello"), (2.0, "there")]),
                                FP.Seg(10.0, 12.0, "good morning", [(10.0, "good"), (11.0, "morning")])]
    fp.windows = [{"lo": 0.0, "turns": [[0.0, 5.0, 0], [8.0, 14.0, 1]],
                   "voices": {"0": {"emb": [1.0, 0.0, 0.0], "secs": 5.0},
                              "1": {"emb": [0.0, 1.0, 0.0], "secs": 6.0}}}]
    fp.dia_failed = dia_failed
    fp.frontier = lambda track, final: 20 * FP.SR
    fp.advance_track = lambda *a, **k: True
    fp.save = lambda: None
    fp.behind_s = lambda: 0.0
    return fp


def _build(monkeypatch, fp):
    seen = {}

    def fake_assemble(sid, m, mic, sys_segments, dia_err, dur, t0, mode, extra=None, voices=None):
        seen.update(speakers=[s.speaker for s in sys_segments], dia_err=dia_err, voices=voices)
        return None
    monkeypatch.setattr(REC, "_assemble", fake_assemble)
    REC._build_fast("sid", {}, None, fp, None, None, object())
    return seen


def test_windows_separated_before_a_failure_are_kept(monkeypatch):
    seen = _build(monkeypatch, _fp_with_windows("MemoryError"))
    assert len(set(seen["speakers"])) == 2          # the two voices of the stored window survive
    assert seen["dia_err"] == "MemoryError"         # and the call still says separation did not finish
    assert seen["voices"]                           # voice prints of the finished windows are kept


def test_a_call_with_no_failure_is_assembled_as_before(monkeypatch):
    seen = _build(monkeypatch, _fp_with_windows(None))
    assert len(set(seen["speakers"])) == 2 and seen["dia_err"] is None and seen["voices"]


def test_a_failure_before_any_window_gives_one_voice_and_no_prints(monkeypatch):
    fp = _fp_with_windows("MemoryError")
    fp.windows = []
    seen = _build(monkeypatch, fp)
    assert len(set(seen["speakers"])) == 1 and seen["voices"] == {}


# ---- item 4: the same action wording with different owners are two items ----------------------

from canongraph.calls import summary as SM  # noqa: E402

_REC = {"created_at": 1, "engine": "rules", "summary": {"action_items": [
    {"text": "Send the updated model by Friday", "owner": "Rowan"},
    {"text": "Send the updated model by Friday", "owner": "Birch"},
    {"text": "Book the room", "owner": "Alder"}]}}


def _view(rec, done=None):
    return SM.view_of("doc", "Call", rec, "rules", done or {}, [], [])


def test_same_wording_different_owners_are_two_items_with_two_ids():
    items = _view(_REC)["action_items"]
    assert [i["owner"] for i in items] == ["Rowan", "Birch", "Alder"]
    assert len({i["id"] for i in items}) == 3
    assert items[0]["id"] == SM.item_id("Send the updated model by Friday")   # listed first (Rowan) keeps the old id


def test_a_tick_on_one_owners_item_does_not_tick_the_other():
    items = _view(_REC)["action_items"]
    ticked = _view(_REC, {items[1]["id"]: True})["action_items"]
    assert [i["done"] for i in ticked] == [False, True, False]


def test_a_true_duplicate_or_one_with_no_owner_is_still_one_item():
    rec = {"created_at": 1, "summary": {"action_items": [
        {"text": "Send the deck", "owner": "Rowan"}, {"text": "Send the deck.", "owner": "rowan"},
        {"text": "Send the deck", "owner": None}]}}
    assert len(_view(rec)["action_items"]) == 1


def test_ordinary_items_keep_their_ids_and_order():
    rec = {"created_at": 1, "summary": {"action_items": [
        {"text": "Book the room", "owner": "Alder"}, {"text": "Send the deck", "owner": "Rowan"}]}}
    items = _view(rec)["action_items"]
    assert [i["id"] for i in items] == [SM.item_id("Book the room"), SM.item_id("Send the deck")]


def test_the_tick_check_and_the_counts_know_both_items():
    assert len(SM.keyed_items(_REC["summary"]["action_items"])) == 3


# ---- item 5: the person's short replies are not dropped as an echo by the words alone ----------

from canongraph.calls import recording as _R  # noqa: E402,F811
from canongraph.calls.model import Segment  # noqa: E402

_SYS = [(10.0, 16.0, "So are we agreed on the twelve million for the Larch renewal, yes? Okay, right, thanks.")]


@pytest.mark.parametrize("reply", ["Yes, agreed.", "Okay.", "Right, thanks.", "Twelve million, yes.",
                                   "Yes, the twelve million."])
def test_a_short_reply_made_of_words_just_heard_is_kept(reply):
    assert not _R.is_echo(reply, 16.2, 17.5, _SYS)


def test_a_long_echo_is_still_dropped_by_the_words_and_other_lines_are_kept():
    # the common case: laptop speakers, a whole sentence heard back
    assert _R.is_echo("so are we agreed on the twelve million for the Larch renewal", 10.3, 15.0, _SYS)
    assert not _R.is_echo("We will send the Alder numbers on Monday morning.", 16.2, 19.0, _SYS)
    mic = [Segment("Rowan Fern", 10.4, 15.0, "so are we agreed on the twelve million for the Larch renewal"),
           Segment("Rowan Fern", 16.2, 17.0, "Yes, agreed.")]
    sysg = [Segment("Speaker 1", 10.0, 16.0, _SYS[0][2])]
    assert [m.start_s for m in _R.drop_echo(mic, sysg)] == [16.2]


# ---- round 2, item 1: words after a failed window are one voice of their own ---------------

def _fp_with_tail():
    fp = _fp_with_windows("MemoryError")
    fp.dia_committed = 14 * FP.SR
    fp.tracks["system"].segs.append(
        FP.Seg(30.0, 32.0, "hi this is Dana Kline from Larch", [(30.0, "hi"), (30.5, "this"), (30.8, "is"),
                                                                 (31.0, "Dana"), (31.3, "Kline"), (31.5, "from"), (31.7, "Larch")]))
    fp.frontier = lambda track, final: 40 * FP.SR
    return fp


def _build_full(monkeypatch, fp):
    seen = {}

    def fake_assemble(sid, m, mic, sys_segments, dia_err, dur, t0, mode, extra=None, voices=None):
        seen.update(segs=sys_segments, extra=extra or {}, voices=voices)
        return None
    monkeypatch.setattr(REC, "_assemble", fake_assemble)
    REC._build_fast("sid", {}, None, fp, None, None, object())
    return seen


def test_words_after_a_failed_window_are_one_separate_voice_with_no_print(monkeypatch):
    seen = _build_full(monkeypatch, _fp_with_tail())
    labels = [s.speaker for s in seen["segs"]]
    tail = seen["segs"][-1]
    assert "Dana" in tail.text and labels.count(tail.speaker) == 1     # alone, not an earlier voice
    assert len(set(labels)) == 3
    assert tail.speaker not in seen["voices"]                          # no print: cannot be matched
    assert seen["extra"]["separation_tail_label"] == tail.speaker
    assert seen["extra"]["diarized_until_s"] == 14.0


def test_no_windows_keeps_todays_behaviour_and_no_until_field(monkeypatch):
    fp = _fp_with_tail()
    fp.windows = []
    seen = _build_full(monkeypatch, fp)
    assert len({s.speaker for s in seen["segs"]}) == 1 and "diarized_until_s" not in seen["extra"]


def test_a_partly_separated_call_saves_nothing_to_voice_memory_and_never_names_the_tail(monkeypatch):
    segs = [Seg("Speaker 1", "Hello, I'm Dana Kline from Larch, nice to meet you.", 0, 5),
            Seg("Speaker 2", "Hi this is Sorrel Vane from Alder.", 6, 9)]
    prints = {"Speaker 1": {"emb": [0.1] * 8}, "Speaker 2": {"emb": [0.2] * 8}}
    m = {"user_name": "Rowan Fern", "attendees": ["Dana Kline", "Sorrel Vane"]}
    applied, _o, hist = AT.annotate(None, m, segs, {}, prints, use_voices=False,
                                    skip_labels={"Speaker 2"}, keep_in_memory=False)
    assert "Speaker 2" not in applied and applied.get("Speaker 1") == "Dana Kline"
    saved = []
    monkeypatch.setattr(V, "add", lambda S, n, e, d, l, s: saved.append(n) or True)
    AT.remember(None, "doc", applied, {}, prints, hist)
    assert saved == []
    # and an ordinary call still saves the self-introduction
    applied, _o, hist = AT.annotate(None, m, segs, {}, prints, use_voices=False)
    AT.remember(None, "doc", applied, {}, prints, hist)
    assert "Dana Kline" in saved


# ---- round 2, item 3: "the only person invited" is remembered as before -----------------------

def test_the_only_person_invited_is_still_remembered_but_addressing_alone_is_not(monkeypatch):
    prints = {"Speaker 1": {"emb": [0.1] * 8}}
    solo = [{"label": "Speaker 1", "by": "auto:cue", "why": "the only person invited"}]
    assert _remembered(monkeypatch, solo, {"Speaker 1": "Dana Kline"}) == ["Dana Kline"]
    thanked = [{"label": "Speaker 1", "by": "auto:cue", "why": "was thanked by name"}]
    assert _remembered(monkeypatch, thanked, {"Speaker 1": "Dana Kline"}) == []


# ---- round 2, item 4: owner spellings, listing order, cached follow-up list --------------------

def test_two_spellings_of_one_owner_are_one_item():
    rec = {"created_at": 1, "summary": {"action_items": [
        {"text": "Send the deck", "owner": "Rowan"}, {"text": "Send the deck", "owner": "Rowan Fern"}]}}
    assert len(SM.keyed_items(rec["summary"]["action_items"])) == 1


def test_the_first_listed_owner_keeps_the_old_id_so_ticks_already_made_stay_on_the_item_that_was_shown():
    a = {"text": "Send the model", "owner": "Rowan"}
    b = {"text": "Send the model", "owner": "Birch"}
    ids = {x["owner"]: i for i, x in SM.keyed_items([a, b])}
    assert ids["Rowan"] == SM.item_id("Send the model")           # listed first: the item people saw and ticked
    assert ids["Birch"] != ids["Rowan"]


def test_a_bare_first_name_never_joins_two_different_people():
    items = [{"text": "Send the deck", "owner": "Rowan Fern"}, {"text": "Send the deck", "owner": "Rowan Birch"},
             {"text": "Send the deck", "owner": "Rowan"}]
    assert len(SM.keyed_items(items)) == 2
    assert len(SM.keyed_items(items[::-1])) == 2


def test_the_cached_follow_up_list_carries_a_version():
    from canongraph.calls import followup as FU
    assert FU.SINCE_VERSION
