"""cg81 — call quality: one honest speaker count, automatic attendees (calendar, what was said,
remembered voices), the engine driving the live pass, checked links, period-aware figures, partial
recordings and source authority (a call never replaces a document). Fictional data only."""
from __future__ import annotations

import json
import os
import stat
import sys
import types
from pathlib import Path

import numpy as np
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))
from test_calls_record import S, SID, make_session, support  # noqa: E402,F401
from test_calls import _add  # noqa: E402,F401

from canongraph.calls import (attendees as AD, audio_transcript as AT, cues, digest as D, fastpass as FP,
                              partial as PT, recording as REC, speakers as SPK, summary as SM, voices as VO)
from canongraph.calls.model import Segment, Transcript


def seg(spk, t, text, dur=3.0):
    return Segment(spk, t, t + dur, text, [(t, text)])


# ── 1. the speaker count ────────────────────────────────────────────────────────────────────────

def _unit(v):
    v = np.asarray(v, dtype=np.float32)
    return v / np.linalg.norm(v)


def _voices(rng, centres, per, noise=0.03):
    """Fingerprints around some centres: ids (window, 'k'), vecs, weights."""
    ids, vecs, wts = [], [], []
    for ci, c in enumerate(centres):
        for w in range(per[ci]):
            ids.append((w * 10 + ci, "0"))
            vecs.append(_unit(np.asarray(c) + rng.normal(0, noise, len(c))))
            wts.append(10.0)
    return ids, vecs, wts


def _basis(n, d=48, seed=3):
    rng = np.random.default_rng(seed)
    return [_unit(rng.normal(0, 1, d)) for _ in range(n)]


def test_a_fragment_of_a_few_seconds_joins_the_nearest_real_voice(monkeypatch):
    rng = np.random.default_rng(1)
    c = _basis(3)
    ids, vecs, wts = _voices(rng, c, [3, 3, 3])
    # a noisy 4-second fragment that is nowhere near anyone (the over-split that made 29 chips)
    ids.append((99, "0"))
    vecs.append(_unit(rng.normal(0, 1, 48)))
    wts.append(4.0)
    talk = [60.0] * 9 + [4.0]
    monkeypatch.setattr(FP, "TINY_TALK_SHARE", 0.0)
    legacy = FP.cluster_voices(ids, vecs, wts, 0.55, talk=talk, tiny_s=-1.0)
    monkeypatch.undo()
    fixed = FP.cluster_voices(ids, vecs, wts, 0.55, talk=talk)
    assert len(set(legacy.values())) == 4            # before: the fragment is a "speaker"
    assert len(set(fixed.values())) == 3             # after: it joined a real voice
    assert fixed[(99, "0")] in {fixed[i] for i in ids[:9]}


def test_a_real_person_who_speaks_enough_is_kept():
    rng = np.random.default_rng(2)
    ids, vecs, wts = _voices(rng, _basis(4), [4, 3, 3, 2])
    talk = [50.0] * 8 + [40.0] * 4 + [30.0]
    talk = talk[:len(ids)]
    got = FP.cluster_voices(ids, vecs, wts, 0.55, talk=talk)
    assert len(set(got.values())) == 4


def test_the_expected_attendees_cap_the_count():
    rng = np.random.default_rng(3)
    c = _basis(5)
    ids, vecs, wts = _voices(rng, c, [3, 3, 3, 3, 3])
    talk = [100.0, 100.0, 100.0, 80.0, 80.0, 80.0, 60.0, 60.0, 60.0, 50.0, 50.0, 50.0, 40.0, 40.0, 40.0]
    assert len(set(FP.cluster_voices(ids, vecs, wts, 0.55, talk=talk).values())) == 5
    assert len(set(FP.cluster_voices(ids, vecs, wts, 0.55, talk=talk, cap=3).values())) == 5   # s1c: unlike voices are never forced together
    assert len(set(FP.cluster_voices(ids, vecs, wts, 0.55, talk=talk, cap=9).values())) == 5   # a ceiling only


def test_the_cap_comes_from_the_invitees_with_slack_and_leaves_out_the_person_recording():
    m = {"user_name": "Priya Rao", "attendees": ["Dana Kline"],
         "calendar": {"invited": ["Priya Rao", "Dana Kline", "Marcus Webb", "Sarah Chen"]}}
    assert AD.invited(m) == ["Dana Kline", "Marcus Webb", "Sarah Chen"]
    assert AD.expected_cap(m) == 4                 # three invitees + one for somebody uninvited
    assert AD.expected_cap({"user_name": "P", "attendees": ["Dana Kline"]}) == 1
    assert AD.expected_cap({"user_name": "P"}) is None


def test_the_count_is_voices_that_spoke_and_never_the_silent_invitees(tmp_path):
    segs = [seg("Priya Rao", 0, "Hello."), seg("Speaker 1", 5, "Hi."), seg("Speaker 2", 9, "Yes."),
            seg("Speaker 1", 14, "Right.")]
    assert SPK.voice_count(s.speaker for s in segs) == 3
    tr = Transcript(title="t", duration_s=20, segments=segs, format="audio")
    data = AT.build(tr, {}, recording={"attendees": [], "invited": ["Grace Liu", "Noah Patel", "Dana Kline"]})
    back = AT.parse(data, "x.json")
    assert [p.name for p in back.participants] == ["Priya Rao", "Grace Liu", "Noah Patel", "Dana Kline"]
    from canongraph.calls import render as R
    assert R.meta_of(back, len(back.segments))["call"]["speakers"] == 3      # the header
    assert len(AT.speakers(data)) == 3                                       # the chips


def test_unnamed_voices_are_not_participants():
    segs = [seg("Speaker 1", 0, "Hello there."), seg("Speaker 2", 4, "Hi.")]
    data = AT.build(Transcript(title="t", segments=segs, format="audio"), {}, names={"Speaker 1": "Dana Kline"})
    assert [p.name for p in AT.parse(data, "x.json").participants] == ["Dana Kline"]


# ── 2b. names from what was said ────────────────────────────────────────────────────────────────

POOL = ["Dana Kline", "Marcus Webb", "Sarah Chen", "Chris Ortega", "Chris Webb"]


def test_a_self_introduction_names_the_voice():
    segs = [seg("Speaker 1", 1, "Hi everyone, this is Sarah Chen from Northwind Logistics."),
            seg("Speaker 2", 8, "Hello, my name is Dana Kline.")]
    out = cues.suggest(segs, ["Speaker 1", "Speaker 2"], POOL, me="Priya Rao")
    assert out["Speaker 1"][0]["name"] == "Sarah Chen" and out["Speaker 1"][0]["conf"] >= 0.85
    assert out["Speaker 2"][0]["name"] == "Dana Kline"


def test_a_first_name_resolves_to_the_one_invitee_and_the_next_voice_gets_it():
    segs = [seg("Speaker 1", 1, "Sarah, do you have the churn figure for the last quarter?"),
            seg("Speaker 2", 6, "Yes, it is eight percent."),
            seg("Speaker 1", 12, "Thanks, Sarah. Marcus, what about headcount?"),
            seg("Speaker 3", 17, "Headcount is one forty.")]
    out = cues.suggest(segs, ["Speaker 1", "Speaker 2", "Speaker 3"], POOL, me="Priya Rao")
    assert out["Speaker 2"][0]["name"] == "Sarah Chen"
    assert out["Speaker 3"][0]["name"] == "Marcus Webb"
    assert out["Speaker 2"][0]["conf"] > 0.6


def test_a_first_name_two_invitees_share_is_not_guessed():
    segs = [seg("Speaker 1", 1, "Chris, can you walk us through it?"), seg("Speaker 2", 5, "Sure.")]
    assert cues.suggest(segs, ["Speaker 1", "Speaker 2"], POOL, me="Priya Rao") == {}


def test_ordinary_capitalised_words_are_not_names():
    segs = [seg("Speaker 1", 1, "However, we expect it to land in March. Yes, I'm Happy with that."),
            seg("Speaker 2", 6, "Right, that is fine. Thanks, Monday works.")]
    assert cues.suggest(segs, ["Speaker 1", "Speaker 2"], POOL, me="Priya Rao") == {}


def test_a_name_somebody_gave_a_voice_is_left_alone_and_the_person_recording_is_never_a_voice():
    segs = [seg("Speaker 1", 1, "This is Sarah Chen from Northwind."), seg("Speaker 2", 6, "Priya, thanks for joining.")]
    out = cues.suggest(segs, ["Speaker 1", "Speaker 2"], POOL + ["Priya Rao"], me="Priya Rao",
                       named={"Speaker 1": "Someone Else"})
    assert "Speaker 1" not in out and "Speaker 2" not in out


def test_confident_names_are_applied_with_a_history_row_and_the_rest_stay_suggestions():
    segs = [seg("Priya Rao", 0, "Welcome."),
            seg("Speaker 1", 2, "Hi, this is Dana Kline from Harbor Foods."),
            seg("Speaker 2", 8, "Marcus, are you there?"),   # said by Speaker 2 about someone else
            seg("Speaker 3", 12, "Yes I am.")]
    m = {"user_name": "Priya Rao", "calendar": {"invited": POOL[:3]}}
    names, sugg, hist = AD.annotate(None, m, segs, {}, {})
    assert names == {"Speaker 1": "Dana Kline"}
    assert hist and hist[0]["by"] == "auto:cue" and hist[0]["label"] == "Speaker 1"
    assert sugg["Speaker 3"][0]["name"] == "Marcus Webb" and "Speaker 3" not in names     # 0.62: a suggestion
    # a name a person already set is never replaced
    names2, _s, hist2 = AD.annotate(None, m, segs, {"Speaker 1": "D. Kline"}, {})
    assert names2["Speaker 1"] == "D. Kline" and not hist2


# ── 2c. voice memory ────────────────────────────────────────────────────────────────────────────

class FakeS:
    def __init__(self, d):
        self._d = d

    def _resolved(self):
        return types.SimpleNamespace(data_dir=str(self._d))


def test_a_named_voice_is_recognised_next_time_and_can_be_forgotten(tmp_path):
    S_ = FakeS(tmp_path)
    c = _basis(3)
    assert VO.add(S_, "Dana Kline", list(c[0]), "call-1", "Speaker 1", "user")
    assert VO.add(S_, "Marcus Webb", list(c[1]), "call-1", "Speaker 2", "cue")
    p = tmp_path / VO.FILE
    assert stat.S_IMODE(p.stat().st_mode) == 0o600
    near = list(_unit(c[0] + np.random.default_rng(1).normal(0, 0.02, 48)))
    got = VO.suggest(S_, {"Speaker 4": {"emb": near}, "Speaker 5": {"emb": list(c[2])}})
    assert list(got) == ["Speaker 4"] and got["Speaker 4"][0]["name"] == "Dana Kline"
    assert got["Speaker 4"][0]["conf"] >= 0.84
    assert [r["name"] for r in VO.people(S_)] == ["Dana Kline", "Marcus Webb"]
    assert "emb" not in json.dumps(VO.people(S_))                      # names and counts only
    assert VO.forget_person(S_, "Dana Kline") == 1
    assert VO.suggest(S_, {"Speaker 4": {"emb": near}}) == {}
    assert VO.forget_doc(S_, "call-1") == 1 and VO.people(S_) == []    # redaction of a call


def test_taking_a_name_back_forgets_the_fingerprint_it_gave(tmp_path):
    S_ = FakeS(tmp_path)
    VO.add(S_, "Dana Kline", [1.0] + [0.0] * 47, "c", "Speaker 1", "user")
    assert VO.drop(S_, "c", "Speaker 1") == 1 and VO.people(S_) == []


def test_one_person_is_never_suggested_for_two_voices(tmp_path):
    S_ = FakeS(tmp_path)
    c = _basis(1)[0]
    VO.add(S_, "Dana Kline", list(c), "c", "Speaker 1", "user")
    a = list(_unit(c + np.random.default_rng(1).normal(0, 0.02, 48)))
    b = list(_unit(c + np.random.default_rng(2).normal(0, 0.15, 48)))
    got = VO.suggest(S_, {"Speaker 1": {"emb": a}, "Speaker 2": {"emb": b}})
    assert len(got) == 1


def test_a_recognised_voice_is_applied_when_plainly_close(tmp_path):
    S_ = FakeS(tmp_path)
    c = _basis(2)
    VO.add(S_, "Dana Kline", list(c[0]), "c", "Speaker 1", "user")
    segs = [seg("Speaker 1", 0, "Good morning everybody.")]
    names, sugg, hist = AD.annotate(S_, {"user_name": "P"}, segs, {}, {"Speaker 1": {"emb": list(c[0])}})
    assert names == {"Speaker 1": "Dana Kline"} and hist[0]["by"] == "auto:voice"


# ── 5. partial recordings ───────────────────────────────────────────────────────────────────────

def test_a_late_start_is_labelled_from_the_calendar():
    m = {"started_at": "2026-09-14T14:12:00Z",
         "calendar": {"starts_at": int(__import__("datetime").datetime(2026, 9, 14, 14, 0, tzinfo=__import__("datetime").timezone.utc).timestamp())}}
    got = PT.detect(m, {"start_s": 6.0, "text": "Welcome."})
    assert got["late_start_min"] == 12 and "recording started ~12 min into the meeting" in got["label"]


def test_speech_that_begins_mid_sentence_at_the_start_is_partial():
    got = PT.detect({"started_at": "2026-09-14T14:00:00Z"}, {"start_s": 0.2, "text": "and that is why the margin moved"})
    assert got and "mid-conversation" in got["label"] and got["late_start_min"] is None
    assert PT.detect({"started_at": "2026-09-14T14:00:00Z"}, {"start_s": 0.2, "text": "Hello everyone."}) is None
    assert PT.detect({"started_at": "2026-09-14T14:00:00Z"}, {"start_s": 9.0, "text": "and so on"}) is None


def test_an_on_time_start_is_not_partial():
    m = {"started_at": "2026-09-14T14:00:30Z",
         "calendar": {"starts_at": int(__import__("datetime").datetime(2026, 9, 14, 14, 0, tzinfo=__import__("datetime").timezone.utc).timestamp())}}
    assert PT.detect(m, {"start_s": 3.0, "text": "Hi."}) is None


def test_the_partial_label_reaches_the_call_metadata_and_the_summary(S):
    segs = [seg("Dana Kline", 1, "and that is why gross churn ran at 8.2 percent last year."),
            seg("Priya Rao", 9, "Understood, can you confirm the retention figure?")]
    tr = Transcript(title="Harbor call", started_at="2026-09-14", duration_s=30, segments=segs, format="audio")
    data = AT.build(tr, {"stt": "x"}, recording={"session": "s", "partial": {"label": "partial — recording started ~12 min into the meeting"}})
    (S.tmp / "p.transcript.json").write_bytes(data)
    out = S.ingest_file(str(S.tmp / "p.transcript.json"), "2026-09-14 Harbor call · 14.00")
    from canongraph.calls import service as SV
    got = SV.get_call(S, out["doc_id"])
    assert got["partial"].startswith("partial — recording started ~12 min")
    summ = SM.get(S, out["doc_id"])["summary"]
    assert summ["partial"].startswith("partial —")


# ── 3. the engine drives the live pass ──────────────────────────────────────────────────────────

def test_the_engine_starts_the_live_pass_of_a_recording_without_the_app_asking(support, monkeypatch):
    make_session("20260914-140305-aaaaaa", state="recording")
    make_session("20260914-150305-bbbbbb", state="stopped")
    called = []
    monkeypatch.setattr(REC, "live_sync", lambda sid: called.append(sid) or {})
    assert REC.watch_once() == ["20260914-140305-aaaaaa"] and called == ["20260914-140305-aaaaaa"]


def test_the_watcher_leaves_a_session_alone_when_live_is_off_or_already_running(support, monkeypatch):
    make_session("20260914-140305-aaaaaa", state="recording")
    monkeypatch.setattr(REC, "live_sync", lambda sid: {})
    lv = REC._Live("20260914-140305-aaaaaa")
    lv.thread = object()
    REC._LIVE["20260914-140305-aaaaaa"] = lv
    try:
        assert REC.watch_once() == []
        REC._LIVE.clear()
        REC.save_settings(live_transcript=False)
        assert REC.watch_once() == []
    finally:
        REC._LIVE.clear()


def test_the_watcher_thread_starts_once_and_stops(support, monkeypatch):
    monkeypatch.setattr(REC, "WATCH_EVERY_S", 0.05)
    try:
        assert REC.start_watcher() is True and REC.start_watcher() is False
    finally:
        REC.stop_watcher()


# ── 4. checked links and periods ────────────────────────────────────────────────────────────────

def test_a_figure_is_verified_in_the_document_or_called_unverified():
    doc = "Overview.\n\nCustomer churn was 5.1 percent in FY2025 (enterprise logo churn).\n\nMore."
    q = "Customer churn was 5.1 percent in FY2025 (enterprise logo churn)."
    ok = D.verify_in_document(doc, doc.index(q), q, "5.1%", "churn", "%", 5.1)
    assert ok["verified"] and ok["where"] == doc.index(q)
    assert not D.verify_in_document(doc.replace("5.1", "6.3"), 0, q, "5.1%", "churn", "%", 5.1)["verified"]
    assert not D.verify_in_document(doc, 0, "A passage that is nowhere in it.", "5.1%")["verified"]


def test_spend_that_dropped_over_several_years_is_not_a_difference_from_one_years_figure(S):
    _add(S, "Cloud cost review.md", "Cloud cost review, October 2026\n\nCloud spend was 12 percent of revenue in FY24.\n")
    call = ("[00:10] Dana Kline: Our cloud spend dropped 50 percent over several years as we moved to reserved capacity.\n")
    figs = [{"measure": "cloud_cost", "label": "cloud cost", "unit": "%", "value": 50.0, "text": "50%", "delta": True,
             "speaker": "Dana Kline", "ts": "00:10", "locator": "00:10 · Dana Kline",
             "quote": "Our cloud spend dropped 50 percent over several years as we moved to reserved capacity."}]
    ctx: list = []
    diffs, agree = D.conflicts_with_documents(S, "call.vtt", figs, ctx)
    assert diffs == [] and agree == 0
    assert len(ctx) == 1 and ctx[0]["call"]["period"].startswith("over several years")
    assert ctx[0]["document"]["period"] == "FY2024" and ctx[0]["why"] == "different periods"


def test_a_change_is_not_set_against_a_level_even_with_no_period(S):
    _add(S, "Ops memo.md", "Ops memo\n\nCloud cost is 12 percent of revenue.\n")
    figs = [{"measure": "cloud_cost", "label": "cloud cost", "unit": "%", "value": 50.0, "text": "50%", "delta": True,
             "speaker": "A", "ts": "00:10", "locator": "00:10 · A", "quote": "Cloud cost dropped 50 percent."}]
    ctx: list = []
    diffs, _ = D.conflicts_with_documents(S, "call.vtt", figs, ctx)
    assert diffs == [] and ctx and ctx[0]["why"] == "a change is not set against a level"


def test_a_real_difference_in_the_same_period_is_still_reported_and_verified(S):
    _add(S, "Ops memo.md", "Ops memo\n\nCloud cost was 12 percent of revenue in FY24.\n")
    figs = [{"measure": "cloud_cost", "label": "cloud cost", "unit": "%", "value": 20.0, "text": "20%", "delta": False,
             "speaker": "A", "ts": "00:10", "locator": "00:10 · A", "quote": "Cloud cost was 20 percent of revenue in FY24."}]
    diffs, _ = D.conflicts_with_documents(S, "call.vtt", figs, [])
    assert len(diffs) == 1 and diffs[0]["verified"] and diffs[0]["status"] == "verified"
    assert diffs[0]["document"]["locator"]


def test_summary_questions_link_checked_documents_and_say_what_was_only_said(S):
    _add(S, "Harbor Foods CIM.md",
         "Harbor Foods - Confidential Information Memorandum, August 2026\n\nCustomer churn was 5.1 percent in FY2025 (enterprise logo churn).\n")
    seg_ = [seg("Dana Kline", 21, "Gross customer churn ran at 8.2 percent in FY2025.")]
    tr = Transcript(title="Call", started_at="2026-09-14", duration_s=60, segments=seg_, format="audio")
    (S.tmp / "c.transcript.json").write_bytes(AT.build(tr, {}))
    out = S.ingest_file(str(S.tmp / "c.transcript.json"), "2026-09-14 Call")
    summ = SM.get(S, out["doc_id"])["summary"]
    q = [x for x in summ["open_questions"] if x.get("link")]
    assert q and q[0]["link"]["verified"] is True and q[0]["link"]["document"] == "Harbor Foods CIM"
    assert "said on 2026-09-14 call by Dana Kline" in q[0]["text"] and "document stands" in q[0]["text"]
    assert summ["figures"][0]["said"].startswith("said on 2026-09-14 call by Dana Kline")


def test_an_unverified_link_is_labelled_and_is_neither_a_match_nor_a_difference(S, monkeypatch):
    _add(S, "Harbor Foods CIM.md",
         "Harbor Foods - Confidential Information Memorandum, August 2026\n\nCustomer churn was 5.1 percent in FY2025 (enterprise logo churn).\n")
    seg_ = [seg("Dana Kline", 21, "Gross customer churn ran at 8.2 percent in FY2025.")]
    tr = Transcript(title="Call", started_at="2026-09-14", duration_s=60, segments=seg_, format="audio")
    (S.tmp / "c.transcript.json").write_bytes(AT.build(tr, {}))
    out = S.ingest_file(str(S.tmp / "c.transcript.json"), "2026-09-14 Call")
    monkeypatch.setattr(D, "verify_in_document", lambda *a, **k: {"verified": False, "where": None, "why": "not found"})
    from canongraph.calls import service as SV
    dg = SV.get_call(S, out["doc_id"], digest=True)["digest"]
    assert dg["differences"] == [] and dg["agree"] == 0
    assert len(dg["unverified"]) == 1 and dg["unverified"][0]["status"] == "unverified"
    summ = SM.get(S, out["doc_id"])["summary"]
    assert summ["open_questions"][0]["text"].startswith("Unverified:")
    assert summ["open_questions"][0]["link"]["status"] == "unverified"


# ── 6. source authority ─────────────────────────────────────────────────────────────────────────

def test_tiers_rank_records_over_management_documents_over_calls():
    from canongraph.conflicts import authority as AU
    assert AU.tier_of("audited_accounts") == 3 and AU.tier_of("contract") == 3 and AU.tier_of("crm_export") == 3
    assert AU.tier_of("deck") == 2 and AU.tier_of("board_pack") == 2 and AU.tier_of(None) == 2
    assert AU.tier_of("meeting_notes") == 1 and AU.tier_of("email") == 1 and AU.tier_of("audited_accounts", True) == 1
    assert AU.source_kind("FY25 audited accounts.pdf", "")["tier"] == 3
    assert AU.source_kind("Q3 board deck.pptx", "")["tier"] == 2
    assert AU.source_kind("2026-09-14 Harbor call", "", None, True)["kind"] == "call"


def test_a_call_figure_never_replaces_a_document_even_when_the_gap_is_large(S):
    from canongraph.conflicts import classify as K, authority as AU
    st = AU.fold([], "data_room")
    doc = {"name": "FY25 audited accounts", "cls": "audited_accounts", "is_call": False}
    call = {"name": "2026-09-14 call", "cls": "meeting_notes", "is_call": True}
    r = K._authority(call, doc, 0.5, True, st)             # 50% apart: normally "a person decides"
    assert r["klass"] == "authority" and r["current"] == 1 and r["klass_code"] == "call_vs_document"
    assert r["check_call"] and "question to check" in r["klass_reason"] or "check it" in r["klass_reason"]
    r2 = K._authority(doc, call, 0.5, True, st)
    assert r2["current"] == 0
    assert K._authority(call, dict(call), 0.5, True, st) is None      # two calls: no rule


def test_search_ties_prefer_the_higher_authority_source():
    import canongraph.server as Srv
    vec = [{"chunk_id": "a#c1", "text": "x", "source": "a"}]
    kw = [{"chunk_id": "b#c1", "text": "y", "source": "b"}]
    plain = [r["chunk_id"] for r in Srv._rrf_fuse(vec, kw, 2)]
    ranked = [r["chunk_id"] for r in Srv._rrf_fuse(vec, kw, 2, authority={"a#c1": 1, "b#c1": 3})]
    assert plain == ["a#c1", "b#c1"] and ranked == ["b#c1", "a#c1"]
    # a real gap is never reordered
    vec2 = [{"chunk_id": "a#c1", "text": "x"}, {"chunk_id": "c#c1", "text": "z"}]
    out = [r["chunk_id"] for r in Srv._rrf_fuse(vec2, [], 2, authority={"a#c1": 1, "c#c1": 3})]
    assert out == ["a#c1", "c#c1"]


def test_doc_kinds_and_ledger_basis_mark_what_is_only_a_call(S):
    from canongraph.conflicts import authority as AU
    seg_ = [seg("Dana Kline", 21, "We are on track.")]
    tr = Transcript(title="Call", started_at="2026-09-14", duration_s=60, segments=seg_, format="audio")
    (S.tmp / "c.transcript.json").write_bytes(AT.build(tr, {}))
    call = S.ingest_file(str(S.tmp / "c.transcript.json"), "2026-09-14 Call")["doc_id"]
    memo = _add(S, "Plan.md", "Management plan\n\nWe are on track.\n")["doc_id"]
    kinds = AU.doc_kinds(S._store())
    assert kinds[call]["kind"] == "call" and kinds[call]["tier"] == 1 and kinds[memo]["tier"] == 2
    assert AU.cites_kind(S._store(), [{"doc_id": call}]) == "call"
    assert AU.cites_kind(S._store(), [{"doc_id": call}, {"doc_id": memo}]) == "mixed"
    assert AU.cites_kind(S._store(), [{"doc_id": memo}]) is None


# ── what a rename does to voice memory ──────────────────────────────────────────────────────────

def test_naming_a_voice_stores_its_fingerprint_and_forgetting_the_call_removes_it(S):
    c = _basis(1)[0]
    segs = [seg("Speaker 1", 1, "Good morning everyone, this is the first call."), seg("Speaker 2", 6, "Hello.")]
    tr = Transcript(title="Call", started_at="2026-09-14", duration_s=60, segments=segs, format="audio")
    data = AT.build(tr, {}, voices={"Speaker 1": {"emb": [round(float(v), 4) for v in c], "secs": 20.0}},
                    suggestions={"Speaker 2": [{"name": "Marcus Webb", "conf": 0.7, "why": "was addressed by name"}]}, origin="calls")
    (S.tmp / "n.transcript.json").write_bytes(data)
    doc = S.ingest_file(str(S.tmp / "n.transcript.json"), "2026-09-14 Call")["doc_id"]
    from canongraph.calls import service as SV
    rows = {r["label"]: r for r in SV.list_speakers(S, doc)["speakers"]}
    assert rows["Speaker 2"]["suggestions"][0]["name"] == "Marcus Webb"
    SV.rename_speaker(S, doc, "Speaker 1", "Dana Kline")
    assert [p["name"] for p in VO.people(S)] == ["Dana Kline"]
    S.redact(doc)                                           # forgetting the call forgets the voice
    assert VO.people(S) == []


# ── the whole-track fallback is repaired the same way ──────────────────────────────────────────

class FakeEmbedder:
    """One fixed fingerprint per speaker id (the test's own table), None when there is too little speech."""
    def __init__(self, table):
        self.table = table

    def voice(self, x, turns):
        spk = turns[0].speaker
        v = self.table.get(spk)
        if v is None:
            return None
        return {"emb": list(v), "secs": 20.0, "talk": sum(t.end_s - t.start_s for t in turns)}


def test_the_fallback_path_merges_fragments_and_applies_the_cap():
    from canongraph.calls.diarize import Turn
    c = _basis(3)
    rng = np.random.default_rng(5)
    table = {0: c[0], 1: c[1], 2: c[2], 3: _unit(rng.normal(0, 1, 48))}      # 3 is a noisy fragment
    turns = [Turn(0, 40, 0), Turn(40, 80, 1), Turn(80, 120, 2), Turn(120, 124, 3), Turn(124, 160, 0),
             Turn(160, 161, 4)]                                              # 4: too short to fingerprint
    out, prints = SPK.relabel_turns(np.zeros(160 * 16000, dtype=np.float32), turns, FakeEmbedder(table), None)
    assert len({t.speaker for t in out}) == 3
    assert out[3].speaker in (out[0].speaker, out[1].speaker, out[2].speaker)
    assert out[5].speaker == out[4].speaker                                  # the unfingerprinted blip follows its neighbour
    assert set(prints) == {t.speaker for t in out} and all(len(p["emb"]) == 48 for p in prints.values())
    capped, _ = SPK.relabel_turns(np.zeros(160 * 16000, dtype=np.float32), turns, FakeEmbedder(table), 2)
    assert len({t.speaker for t in capped}) == 3   # s1c: unlike voices stay apart under a cap


def test_catching_up_separates_voices_window_by_window(tmp_path):
    fp = FP.FastPass(tmp_path, 15)
    t = fp.tracks["system"]
    for k in range(40):                                  # 40 pieces of 5 s: 200 s of speech
        t.segs.append(FP.Seg(k * 5.0, k * 5.0 + 4.0, "x", [(k * 5.0, "x")]))
    t.committed = 200 * FP.SR
    fp.frontier = lambda track, final: 200 * FP.SR
    fp.read = lambda track, lo, hi, final: np.ones(hi - lo, dtype=np.float32) * 0.1

    class Dz:
        def run(self, x, cancel, prog):
            from canongraph.calls.diarize import Turn
            return [Turn(0.0, 3.0, 0)]

    class Em:
        def voice(self, x, turns):
            return {"emb": [1.0] + [0.0] * 47, "secs": 3.0, "talk": 3.0}
    while fp.advance_diarization(Dz(), Em(), False):
        pass
    assert len(fp.windows) >= 2 and all(w["lo"] <= 200 for w in fp.windows)
    assert fp.windows[1]["lo"] <= FP.DIA_WINDOW_S + 1


def test_calls_and_documents_share_the_conflicts_classifier_for_change_period_and_basis():
    from canongraph.calls import digest as DG
    from canongraph.conflicts import classify as K1
    s = "Cloud spend dropped 50 percent last year."
    i = s.index("50 percent")
    assert DG.is_delta(s, i, i + 10) is K1.is_change(DG._claim(s, "50 percent")) is True
    assert DG.is_delta("Churn was 5% in the quarter.", 10, 12) is False
    assert DG.same_scope("FY26 budget revenue is $28m.", "FY26 actual revenue was $24m.") is False
    assert DG.same_scope("FY25 revenue was $26m.", "FY24 revenue was $24m.") is False
    assert DG.same_scope("Revenue is already $9m to date.", "Revenue was $24m.") is False
    assert DG.same_scope("FY25 revenue was $26m.", "Revenue was $24m.") is True
