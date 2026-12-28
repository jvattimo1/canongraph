"""cg285 - independent review of cg281 (an action on a call acts in the call's own project; an agenda
is not a call). Every name is invented (plants and trees). No model is called."""
import json
import threading
import time
from pathlib import Path

import pytest
from starlette.testclient import TestClient

from canongraph.calls import importer as IM, notcall, parsers as PA, rest as RST, service, summary
from tests.test_cg154_calls_to_sort import S  # noqa: F401  (two projects, a queue folder)
from tests.test_cg211_call_list import Sx, _call  # noqa: F401
from tests._calm_memory import calm_memory  # noqa: F401  (cg292: memory pressure reads "ok", not this Mac's)


@pytest.fixture()
def client(Sx, monkeypatch):
    monkeypatch.setenv("CG_AUTH_TOKEN", "t")
    RST._SUMMARY_LAST.clear()
    RST._SUMMARIZING.clear()
    c = TestClient(Sx.build_http_app())
    c.headers.update({"Authorization": "Bearer t"})
    return c


def _other(Sx):
    return next(n for n in ("tidewater", "copperline") if n != Sx._active_name())


def _data_dir(name):
    from canongraph.profile import resolve_read_profile
    return Path(resolve_read_profile(name).data_dir)


def _is_call_in(Sx, project, doc):
    with Sx._bind_profile(project):
        ems = next((d for d in Sx._store().current_documents() if d["doc_id"] == doc), None)
        return bool(ems) and service.is_call(ems)


def _doc_ids(Sx, project):
    with Sx._bind_profile(project):
        return sorted(d["doc_id"] for d in Sx._store().current_documents())


def _in_both(Sx, title, started):
    """One call filed into BOTH projects (the same document id in each)."""
    from canongraph.calls import sorting
    jid = _call(title, started)["id"]
    res = sorting.file(Sx, jid, ["copperline", "tidewater"])
    ids = {r["project"]: r["doc_id"] for r in res["results"] if r.get("ok")}
    assert len(ids) == 2, res
    return ids


def _switch(Sx, name):
    from canongraph import profile as P
    P.set_active_profile(name)
    Sx._reset_backend()


def _settle(timeout=20):
    end = time.time() + timeout
    while RST._SUMMARIZING and time.time() < end:
        time.sleep(0.05)
    assert not RST._SUMMARIZING


# ── 2. "not a call" on a call of project B while A is open: B changes, A does not ───────────────

def test_not_a_call_in_another_project_touches_only_that_project_and_undo_restores_it(Sx, client):
    a = Sx._active_name()
    b = _other(Sx)
    doc = _call("Alder agenda", "2026-11-02T10:00:00Z", b)["doc_id"]
    a_docs = _doc_ids(Sx, a)
    r = client.post("/api/v1/calls/title", json={"id": doc, "title": "Alder review", "project": b})
    assert r.status_code == 200
    view = client.get("/api/v1/calls/summary", params={"id": doc, "project": b}).json()["view"]
    item = view["action_items"][0]["id"]
    assert client.post("/api/v1/calls/summary/tick",
                       json={"id": doc, "item": item, "done": True, "project": b}).status_code == 200
    r = client.post("/api/v1/calls/not-a-call", json={"id": doc, "project": b})
    assert r.status_code == 200, r.text
    # B's own not-calls list holds it; A has none, and A's documents are as they were
    assert (_data_dir(b) / "not-calls.json").exists()
    assert not (_data_dir(a) / "not-calls.json").exists()
    assert _doc_ids(Sx, a) == a_docs and Sx._active_name() == a
    assert doc in _doc_ids(Sx, b) and not _is_call_in(Sx, b, doc)
    r = client.post("/api/v1/calls/not-a-call/undo", json={"id": doc, "project": b})
    assert r.status_code == 200, r.text
    assert _is_call_in(Sx, b, doc) and _doc_ids(Sx, a) == a_docs
    assert json.loads((_data_dir(b) / "not-calls.json").read_text()) == []
    got = client.get("/api/v1/calls/summary", params={"id": doc, "project": b}).json()
    ticked = {a_["id"]: a_.get("done") for a_ in got["view"]["action_items"]}
    assert ticked.get(item) is True                           # the person's tick came back with it
    assert got.get("stored") is True                          # and the summary that was written
    from canongraph.calls import calllist
    assert calllist.titles_of(str(_data_dir(b))).get(doc) == "Alder review"


def test_the_same_call_in_two_projects_not_a_call_in_one_leaves_the_other(Sx, client):
    a = Sx._active_name()
    b = _other(Sx)
    ids = _in_both(Sx, "Birch sync", "2026-11-03T10:00:00Z")
    da, db = ids[a], ids[b]
    r = client.post("/api/v1/calls/not-a-call", json={"id": db, "project": b})
    assert r.status_code == 200, r.text
    assert _is_call_in(Sx, a, da) and not _is_call_in(Sx, b, db)
    # A's undo has nothing: the undo is B's
    assert client.post("/api/v1/calls/not-a-call/undo", json={"id": db}).status_code == 404
    assert client.post("/api/v1/calls/not-a-call/undo", json={"id": db, "project": b}).status_code == 200
    assert _is_call_in(Sx, a, da) and _is_call_in(Sx, b, db)


# ── 3. "write it again" tells the truth ─────────────────────────────────────────────────────────

def test_the_ending_of_one_projects_write_never_shows_on_another_projects_call_after_a_switch(Sx, client):
    a = Sx._active_name()
    b = _other(Sx)
    ids = _in_both(Sx, "Cedar sync", "2026-11-04T10:00:00Z")
    da, db = ids[a], ids[b]
    assert da == db                                           # the same id in two projects
    r = client.post("/api/v1/calls/summary", json={"id": da, "engine": "rules"})     # A's, A open
    assert r.status_code == 200 and r.json()["last"]["ok"] is True
    _switch(Sx, b)
    # B is open now: B's call of the same id was never written again
    got = client.get("/api/v1/calls/summary", params={"id": db}).json()
    assert got.get("last") is None
    # and A's ending is still A's, read from A while B is open
    got = client.get("/api/v1/calls/summary", params={"id": da, "project": a}).json()
    assert got["last"] and got["last"]["ok"] is True


def test_a_write_running_in_one_project_does_not_silently_swallow_the_same_id_in_another(Sx, client, monkeypatch):
    a = Sx._active_name()
    b = _other(Sx)
    ids = _in_both(Sx, "Elm sync", "2026-11-05T10:00:00Z")
    da, db = ids[a], ids[b]
    assert da == db
    gate = threading.Event()
    seen = []
    real = summary.generate

    def slow(S, cid, layout=None, engine=None, *a_, **k):
        seen.append(S._active_name())
        if S._active_name() == a:
            gate.wait(10)
        return real(S, cid, layout, "rules")
    monkeypatch.setattr(summary, "generate", slow)
    assert client.post("/api/v1/calls/summary", json={"id": da, "engine": "claude"}).json()["running"]
    time.sleep(0.2)
    assert client.post("/api/v1/calls/summary", json={"id": db, "engine": "claude", "project": b}).json()["running"]
    end = time.time() + 5
    while b not in seen and time.time() < end:
        time.sleep(0.05)
    gate.set()
    _settle()
    assert b in seen                                          # B's write really ran
    got = client.get("/api/v1/calls/summary", params={"id": db, "project": b}).json()
    assert got["last"] and got["last"]["ok"] is True


# ── 4. an agenda is not a call; a call is still a call ─────────────────────────────────────────

def _segs(pairs):
    return [{"speaker": sp, "start_s": 10 * i, "text": tx} for i, (sp, tx) in enumerate(pairs)]


@pytest.mark.parametrize("names", [
    ("Am", "Pat Okoro"), ("Pm", "Mara Lind"), ("Est", "Mara Lind"), ("Pat AM Desk", "Mara Lind"),
    ("Art", "Mara Lind"), ("Cat", "Pat Okoro")])
def test_people_with_time_like_names_are_still_a_call(names):
    pairs = [(names[0], "Thanks for joining, the alder quote moved again."),
             (names[1], "Yes, it is up eight percent since the spring."),
             (names[0], "Then we hold the maple tier until Friday."),
             (names[1], "Agreed, I will send the note.")]
    tr, _i, _m = IM.build({"title": "Alder sync", "source": {"platform": "Notion"}, "segments": _segs(pairs)})
    assert len(tr.segments) >= 2


def test_a_stand_up_where_people_read_out_a_schedule_is_still_a_call():
    pairs = [("Mara Lind", "9:00 the birch crew starts on the north field."),
             ("Pat Okoro", "10:30 the cedar delivery arrives at the gate."),
             ("Mara Lind", "11:00 we walk the willow beds with the growers."),
             ("Pat Okoro", "13:00 lunch, then 14:00 the fir inspection."),
             ("Mara Lind", "Anything blocking? No? Good, thanks all.")]
    tr, _i, _m = IM.build({"title": "Morning stand-up", "source": {"platform": "Notion"}, "segments": _segs(pairs)})
    assert {s.speaker for s in tr.segments} == {"Mara Lind", "Pat Okoro"}


def test_a_two_turn_call_is_a_call():
    pairs = [("Mara Lind", "Is the larch order in?"), ("Pat Okoro", "Yes, it went out at 9:30 this morning.")]
    tr, _i, _m = IM.build({"title": "Larch check", "source": {"platform": "Notion"}, "segments": _segs(pairs)})
    assert len(tr.segments) == 2


def test_a_plain_text_call_where_every_turn_carries_a_time_stamp_is_a_call():
    lines = ["[09:00:05] Mara Lind: Morning, the alder numbers are in.",
             "[09:00:21] Pat Okoro: Good, what is the yield?",
             "[09:01:02] Mara Lind: Up four percent on the spring.",
             "[09:01:40] Pat Okoro: Then we keep the maple tier as it is.",
             "[09:02:15] Mara Lind: Agreed, I will write it up."]
    tr = PA.detect("\n".join(lines).encode(), "alder-sync.txt")
    assert tr is not None and {s.speaker for s in tr.segments} == {"Mara Lind", "Pat Okoro"}


def test_a_24_hour_stamped_vtt_call_is_a_call():
    cues = ["13:00:01.000 --> 13:00:09.000\n<v Mara Lind>The cedar shipment is late.",
            "13:00:10.000 --> 13:00:19.000\n<v Pat Okoro>How late? The fir crew is waiting.",
            "13:00:20.000 --> 13:00:29.000\n<v Mara Lind>Two days. I will call the yard.",
            "13:00:30.000 --> 13:00:39.000\n<v Pat Okoro>Thanks, send me the new date."]
    tr = PA.detect(("WEBVTT\n\n" + "\n\n".join(cues)).encode(), "cedar.vtt")
    assert tr is not None


def test_an_agenda_with_names_after_the_time_sent_as_segments_is_refused():
    pairs = [("Mara Lind", "9:00 - 9:15 Welcome and the year in review"),
             ("Pat Okoro", "9:15 - 10:00 Alder yields: what changed this season?"),
             ("Mara Lind", "10:00 - 10:30 Break"),
             ("Pat Okoro", "10:30 - 11:15 Maple pricing: how do we set the tier?"),
             ("Mara Lind", "11:15 - 12:00 Closing questions")]
    with pytest.raises(IM.ImportRefused):
        IM.build({"title": "Growers forum", "source": {"platform": "Notion"}, "segments": _segs(pairs)})


def test_an_agenda_whose_speakers_are_bare_clock_times_is_refused():
    pairs = [("9:00", "Welcome and the year in review"), ("9:15", "Alder yields: what changed?"),
             ("10:00", "Break"), ("10:30", "Maple pricing: how do we set the tier?")]
    with pytest.raises(IM.ImportRefused):
        IM.build({"title": "Growers forum", "source": {"platform": "Notion"}, "segments": _segs(pairs)})


def test_an_agenda_as_a_text_table_is_not_a_call():
    rows = ["| Time | Session | Lead |", "|---|---|---|",
            "| 9:00 AM | Welcome | Mara Lind |", "| 9:45 AM | Alder yields: what changed? | Pat Okoro |",
            "| 10:30 AM | Maple pricing: how do we set the tier? | Mara Lind |",
            "| 11:15 AM | Larch roadmap | Pat Okoro |", "| 12:00 PM | Lunch | |"]
    assert PA.detect("\n".join(rows).encode(), "forum.md") is None


def test_an_agenda_as_bullets_with_names_after_the_time_is_not_a_call():
    rows = ["- 9:00 Pat: welcome and the year in review", "- 9:30 Mara: alder yields, what changed?",
            "- 10:15 Pat: maple pricing, how do we set the tier?", "- 11:00 Mara: larch roadmap",
            "- 11:45 Pat: closing questions"]
    assert PA.detect("\n".join(rows).encode(), "forum.txt") is None


def test_a_stand_up_where_some_turns_read_out_times_of_day_is_still_a_call():
    pairs = [("Mara Lind", "Morning all. Quick round on the day."),
             ("Pat Okoro", "9:00 AM the birch crew starts on the north field."),
             ("Mara Lind", "Good. And the cedar truck?"),
             ("Pat Okoro", "10:30 AM at the gate, then 11:00 AM we walk the willow beds."),
             ("Mara Lind", "2:00 PM I am with the growers, so call me before."),
             ("Pat Okoro", "Will do."), ("Mara Lind", "Anything blocking?"), ("Pat Okoro", "No, thanks."),
             ("Ilan Brook", "4:15 PM fir inspection, I will join."), ("Mara Lind", "Great, thanks all.")]
    tr, _i, _m = IM.build({"title": "Stand-up", "source": {"platform": "Notion"}, "segments": _segs(pairs)})
    assert {s.speaker for s in tr.segments} == {"Mara Lind", "Pat Okoro", "Ilan Brook"}


def test_an_agenda_sent_as_turns_by_named_leads_is_refused_with_a_sentence_that_fits():
    pairs = [("Mara Lind", "9:00 AM Welcome and the year in review"),
             ("Pat Okoro", "9:45 AM Alder yields: what changed this season?"),
             ("Mara Lind", "10:30 AM Maple pricing: how do we set the tier?"),
             ("Pat Okoro", "11:15 AM Larch roadmap"), ("Mara Lind", "12:00 PM Lunch")]
    with pytest.raises(IM.ImportRefused) as e:
        IM.build({"title": "Growers forum", "source": {"platform": "Notion"}, "segments": _segs(pairs)})
    assert "most turns open with a time of day" in str(e.value)
