"""cg281 - actions on a call of ANOTHER project than the open one, and an agenda is not a call.
Every name is invented (plants and trees). Each test fails without its change."""
import json

import pytest

from canongraph.calls import importer as IM, parsers as PA

# ── 3. an agenda is not a call ───────────────────────────────────────────────────────────────

_QS = ["Why did the alder yield drop this season?", "How do we price the maple tier?",
       "What does the larch roadmap need?", "Who owns the cedar rollout?",
       "When can the birch pilot start?", "Where is the willow budget going?"]
_AT = [("9:00", "AM"), ("9:45", "AM"), ("10:30", "AM"), ("11:15", "AM"), ("11:45", "AM"), ("12:00", "PM")]


def _agenda_json():
    """An agenda export: session titles with times and durations, topics as questions, the time of
    day sitting where a name would."""
    return json.dumps({"title": "Larch Growers forum", "segments": [
        {"speaker": f"{ap} ET" if i % 2 else ap, "start": f"{hm}", "text": f"Session {i + 1}: {q} (45 min)"}
        for i, ((hm, ap), q) in enumerate(zip(_AT, _QS))]}).encode()


def _agenda_vtt():
    cues = []
    for i, ((hm, ap), q) in enumerate(zip(_AT, _QS)):
        cues.append(f"00:0{i}:00.000 --> 00:0{i}:50.000\n<v {ap} ET>Session {i + 1}: {q} (45 min)</v>")
    return ("WEBVTT\n\n" + "\n\n".join(cues)).encode()


def _agenda_segments():
    return [{"speaker": (f"{ap} ET" if i % 2 else ap), "start_s": (int(hm.split(":")[0]) * 60 + int(hm.split(":")[1])),
             "text": f"Session {i + 1}: {q} (45 min)"} for i, ((hm, ap), q) in enumerate(zip(_AT, _QS))]


def test_a_json_agenda_with_times_of_day_as_speakers_is_not_a_call():
    assert PA.detect(_agenda_json(), "forum-agenda.json") is None


def test_a_webvtt_agenda_with_times_of_day_as_voices_is_not_a_call():
    assert PA.detect(_agenda_vtt(), "forum-agenda.vtt") is None


def test_segments_with_times_of_day_as_speakers_are_refused_with_one_plain_sentence():
    args = {"title": "Larch Growers forum", "started": "2026-12-03", "source": {"platform": "Notion"},
            "segments": _agenda_segments()}
    with pytest.raises(IM.ImportRefused) as e:
        IM.build(args)
    assert e.value.code == "not_a_transcript"
    assert "times of day" in str(e.value) and "Ask the person" in str(e.value)


@pytest.mark.parametrize("label", ["AM", "PM", "AM ET", "PM EST", "9:30 AM", "12:00 noon ET", "a.m."])
def test_a_time_of_day_is_never_a_speaker(label):
    seg = [{"speaker": label, "start_s": 1, "text": "Welcome to the larch pricing review."},
           {"speaker": "Mara Lind", "start_s": 9, "text": "Thanks, the alder quote is up eight percent."}]
    with pytest.raises(IM.ImportRefused):
        IM.build({"title": "Larch sync", "source": {"platform": "Notion"}, "segments": seg})


def test_real_speakers_who_mention_times_are_still_a_call():
    seg = [{"speaker": "Mara Lind", "start_s": 1, "text": "Let us meet at 9:30 AM ET on Friday."},
           {"speaker": "Pat Okoro", "start_s": 9, "text": "Fine, the board call is at 2 PM PT."},
           {"speaker": "Pat AM Desk", "start_s": 20, "text": "Good morning, thanks for joining."}]
    tr, _imp, _min = IM.build({"title": "Larch sync", "source": {"platform": "Notion"}, "segments": seg})
    assert {s.speaker for s in tr.segments} == {"Mara Lind", "Pat Okoro", "Pat AM Desk"}


# ── 1 + 2. every action on a call works on the call in ITS project ───────────────────────────

import time  # noqa: E402
from pathlib import Path  # noqa: E402

from starlette.testclient import TestClient  # noqa: E402

from canongraph.calls import notcall, rest as RST, service, summary  # noqa: E402
from tests.test_cg154_calls_to_sort import S  # noqa: E402,F401  (two projects, a queue folder)
from tests.test_cg211_call_list import Sx, _call  # noqa: E402,F401
from tests._calm_memory import calm_memory  # noqa: E402,F401  (cg292: memory pressure reads "ok", not this Mac's)


@pytest.fixture()
def client(Sx, monkeypatch):
    monkeypatch.setenv("CG_AUTH_TOKEN", "t")
    RST._SUMMARY_LAST.clear()
    c = TestClient(Sx.build_http_app())
    c.headers.update({"Authorization": "Bearer t"})
    return c


def _other(Sx):
    return next(n for n in ("tidewater", "copperline") if n != Sx._active_name())


def _is_call_in(Sx, project, doc):
    with Sx._bind_profile(project):
        ems = next((d for d in Sx._store().current_documents() if d["doc_id"] == doc), None)
        return bool(ems) and service.is_call(ems)


def _settle(timeout=20):
    end = time.time() + timeout
    while RST._SUMMARIZING and time.time() < end:
        time.sleep(0.05)
    assert not RST._SUMMARIZING


def test_not_a_call_acts_on_the_call_in_its_own_project_and_opens_no_other(Sx, client):
    other = _other(Sx)
    active = Sx._active_name()
    doc = _call("Alder agenda", "2026-11-02T10:00:00Z", other)["doc_id"]
    assert _is_call_in(Sx, other, doc)
    # without the project it is not in the open one: ONE plain sentence, never the raw "no call '<name>'"
    r = client.post("/api/v1/calls/not-a-call", json={"id": doc})
    assert r.status_code == 404
    msg = r.json()["error"]
    assert "no call '" not in msg and "any more" in msg and "Reload the Calls list" in msg
    assert _is_call_in(Sx, other, doc)
    r = client.post("/api/v1/calls/not-a-call", json={"id": doc, "project": other})
    assert r.status_code == 200, r.text
    assert r.json()["is_call"] is False and r.json()["undo"] is True
    assert not _is_call_in(Sx, other, doc)
    assert Sx._active_name() == active                      # the open project was not switched
    # the undo is that project's own: asked of the open project it has nothing to undo
    r = client.post("/api/v1/calls/not-a-call/undo", json={"id": doc})
    assert r.status_code == 404
    r = client.post("/api/v1/calls/not-a-call/undo", json={"id": doc, "project": other})
    assert r.status_code == 200 and r.json()["restored"] is True
    assert _is_call_in(Sx, other, doc) and Sx._active_name() == active


def test_not_a_call_of_the_open_project_is_unchanged(Sx, client):
    active = Sx._active_name()
    doc = _call("Birch agenda", "2026-11-03T10:00:00Z", active)["doc_id"]
    r = client.post("/api/v1/calls/not-a-call", json={"id": doc})
    assert r.status_code == 200 and not _is_call_in(Sx, active, doc)
    r = client.post("/api/v1/calls/not-a-call", json={"id": doc, "project": active})
    assert r.status_code == 409 and "ordinary document" in r.json()["error"]


def test_write_it_again_on_a_call_of_another_project_writes_there_and_says_how_it_ended(Sx, client):
    other = _other(Sx)
    doc = _call("Cedar sync", "2026-11-04T10:00:00Z", other)["doc_id"]
    from canongraph.profile import resolve_read_profile
    folder = Path(resolve_read_profile(other).data_dir) / "call-summaries"
    r = client.post("/api/v1/calls/summary", json={"id": doc, "engine": "rules", "project": other})
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["running"] is False and body["last"]["ok"] is True and body["last"]["engine"] == "rules"
    assert any(p.name != "_counts.json" for p in folder.iterdir())        # written into THAT project's own folder
    got = client.get("/api/v1/calls/summary", params={"id": doc, "project": other}).json()
    assert got["last"]["ok"] is True and got["stored"] is True


def test_write_with_a_model_that_cannot_run_ends_with_the_reason_not_silence(Sx, client, monkeypatch):
    other = _other(Sx)
    doc = _call("Elm sync", "2026-11-05T10:00:00Z", other)["doc_id"]
    # an AI program is there to choose, whatever this machine has installed
    monkeypatch.setattr(summary, "provider_available", lambda *a, **k: {"ready": True, "why": None})
    # a model asked for, the Mac-wide choice left on rules: the rules stand and the note says why
    r = client.post("/api/v1/calls/summary", json={"id": doc, "engine": "claude", "project": other})
    assert r.status_code == 200 and r.json()["running"] is True
    _settle()
    last = client.get("/api/v1/calls/summary", params={"id": doc, "project": other}).json()["last"]
    # merged with cg279: with no choice made nothing is written or sent; the ending says why, never "written"
    assert last["ok"] is False and "choose who writes it" in last["error"], last
    # and a failure of the write itself is one plain sentence, never swallowed
    def boom(*a, **k):
        raise RuntimeError("disk said no")
    monkeypatch.setattr(summary, "generate", boom)
    client.post("/api/v1/calls/summary", json={"id": doc, "engine": "claude", "project": other})
    _settle()
    got = client.get("/api/v1/calls/summary", params={"id": doc, "project": other}).json()
    assert got["last"]["ok"] is False and got["last_error"] == got["last"]["error"]
    assert "could not be written" in got["last_error"] and "disk said no" not in got["last_error"]


def test_write_it_again_on_a_call_that_is_gone_says_so_in_one_sentence(Sx, client):
    other = _other(Sx)
    r = client.post("/api/v1/calls/summary", json={"id": "gone.txt", "engine": "rules", "project": other})
    assert r.status_code == 404 and "no call '" not in r.json()["error"] and "any more" in r.json()["error"]


def test_a_project_that_is_gone_or_going_away_gets_one_plain_sentence_and_no_change(Sx, client, monkeypatch):
    other = _other(Sx)
    doc = _call("Fir sync", "2026-11-06T10:00:00Z", other)["doc_id"]
    r = client.post("/api/v1/calls/not-a-call", json={"id": doc, "project": "nowhere"})
    assert r.status_code == 404 and "not available any more" in r.json()["error"]
    from canongraph import bgworker
    monkeypatch.setattr(bgworker, "is_going_away", lambda dd: True)
    for path, body in (("not-a-call", {"id": doc}), ("not-a-call/undo", {"id": doc}),
                       ("summary", {"id": doc, "engine": "rules"}), ("title", {"id": doc, "title": "x"}),
                       ("summary/tick", {"id": doc, "item": "x", "done": True}),
                       ("speakers", {"id": doc, "label": "Speaker 1", "name": "Pat"}),
                       ("unfile", {"id": doc})):
        body = dict(body, project=other)
        r = client.post(f"/api/v1/calls/{path}", json=body)
        assert r.status_code == 409, (path, r.text)
        assert "being deleted, renamed or archived" in r.json()["error"] and "Try again" in r.json()["error"]
    assert _is_call_in(Sx, other, doc)
    assert not RST._SUMMARY_LAST and not RST._SUMMARIZING


def test_title_tick_and_speakers_of_a_call_of_another_project(Sx, client):
    other = _other(Sx)
    doc = _call("Gum sync", "2026-11-07T10:00:00Z", other)["doc_id"]
    r = client.post("/api/v1/calls/title", json={"id": doc, "title": "Gum review", "project": other})
    assert r.status_code == 200 and r.json()["title"] == "Gum review"
    view = client.get("/api/v1/calls/summary", params={"id": doc, "project": other}).json()["view"]
    item = view["action_items"][0]["id"]
    r = client.post("/api/v1/calls/summary/tick", json={"id": doc, "item": item, "done": True, "project": other})
    assert r.status_code == 200, r.text
    # speakers: the route finds the call in ITS project (an imported call has no voices to name:
    # that answer, not "no call", proves it looked in the right project)
    r = client.get("/api/v1/calls/speakers", params={"id": doc, "project": other})
    assert r.status_code == 400 and "recording" in r.json()["error"]
    r = client.get("/api/v1/calls/speakers", params={"id": doc})
    assert r.status_code == 404 and "no call '" not in r.json()["error"]
    r = client.post("/api/v1/calls/speakers", json={"id": doc, "label": "Speaker 1", "name": "Pat", "project": other})
    assert r.status_code == 400 and "recording" in r.json()["error"]


def test_reading_a_call_that_is_gone_is_one_plain_sentence(Sx, client):
    r = client.get("/api/v1/calls/get", params={"id": "gone.txt"})
    assert r.status_code == 404 and "no call '" not in r.json()["error"] and "any more" in r.json()["error"]
    r = client.get("/api/v1/calls/digest", params={"id": "gone.txt"})
    assert r.status_code == 404 and "no call '" not in r.json()["error"]
