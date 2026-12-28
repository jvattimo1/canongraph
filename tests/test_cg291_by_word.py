"""cg291 item 1 - "It is a call: import it anyway", and a speaker written "AM" / "PM" / "A.M." is not,
on its own, a refusal. Every name is invented (plants and trees). No model is called."""
import json

import pytest
from starlette.testclient import TestClient

from canongraph.calls import calllist, importer as IM, inword, parsers as PA, rest as RST, service
from tests.test_cg154_calls_to_sort import S  # noqa: F401  (two projects, a queue folder)
from tests._calm_memory import calm_memory  # noqa: F401  (cg292: memory pressure reads "ok", not this Mac's)

_AT = ["9:00", "9:45", "10:30", "11:15", "11:45", "12:00"]
_QS = ["Why did the alder yield drop?", "How do we price the maple tier?", "What does the larch roadmap need?",
       "Who owns the cedar rollout?", "Where do we hold the fir sale?", "What is left for lunch?"]


def _agenda_vtt():
    cues = [f"00:0{i}:00.000 --> 00:0{i}:50.000\n<v {hm} AM ET>Session {i + 1}: {q} (45 min)</v>"
            for i, (hm, q) in enumerate(zip(_AT, _QS))]
    return ("WEBVTT\n\n" + "\n\n".join(cues)).encode()


def _agenda_json():
    return json.dumps({"title": "Larch Growers forum", "segments": [
        {"speaker": f"{hm} AM ET", "start": hm, "text": f"Session {i + 1}: {q} (45 min)"}
        for i, (hm, q) in enumerate(zip(_AT, _QS))]}).encode()


def _speech(n):
    return " ".join(f"The {w} order is in and we will review it with the growers." for w in ("alder", "maple", "larch")[:n])


# ── the "AM" rule ────────────────────────────────────────────────────────────────────────────

@pytest.mark.parametrize("label", ["AM", "PM", "A.M."])
def test_a_speaker_written_am_pm_with_ordinary_speech_is_a_person(label):
    pairs = [(label, _speech(3)), ("Pat Okoro", _speech(2)), (label, _speech(3)), ("Pat Okoro", _speech(2))]
    segs = [{"speaker": sp, "start_s": 10 * i, "text": tx} for i, (sp, tx) in enumerate(pairs)]
    tr, _i, _m = IM.build({"title": "Alder sync", "source": {"platform": "Notion"}, "segments": segs})
    assert label in {s.speaker for s in tr.segments}


def test_the_same_speaker_in_a_text_transcript_is_a_person():
    lines = ["AM: " + _speech(3), "Pat Okoro: " + _speech(2)] * 6
    tr = PA.detect("\n".join(lines).encode(), "alder-sync.txt")
    assert tr is not None and "AM" in {s.speaker for s in tr.segments}


@pytest.mark.parametrize("label", ["AM", "PM", "A.M."])
def test_one_sentence_turns_under_that_label_are_still_refused(label):
    segs = [{"speaker": label, "start_s": 1, "text": "Welcome to the larch pricing review."},
            {"speaker": "Mara Lind", "start_s": 9, "text": "Thanks, the alder quote is up eight percent."}]
    with pytest.raises(IM.ImportRefused):
        IM.build({"title": "Larch sync", "source": {"platform": "Notion"}, "segments": segs})


def test_a_schedule_line_anywhere_keeps_the_refusal_even_for_long_turns():
    pairs = [("AM", _speech(3)), ("Pat Okoro", "9:30 AM the cedar crew starts."), ("AM", _speech(3)),
             ("Pat Okoro", _speech(2))]
    segs = [{"speaker": sp, "start_s": 10 * i, "text": tx} for i, (sp, tx) in enumerate(pairs)]
    with pytest.raises(IM.ImportRefused):
        IM.build({"title": "Alder sync", "source": {"platform": "Notion"}, "segments": segs})


@pytest.mark.parametrize("label", ["AM ET", "9:30 AM", "PM EST", "12:00 noon ET"])
def test_other_time_labels_are_refused_whatever_the_turns_say(label):
    segs = [{"speaker": label, "start_s": 1, "text": _speech(3)}, {"speaker": "Mara Lind", "start_s": 9, "text": _speech(3)}]
    with pytest.raises(IM.ImportRefused):
        IM.build({"title": "Larch sync", "source": {"platform": "Notion"}, "segments": segs})


# ── a file refused as an agenda, and the person's word ───────────────────────────────────────

def test_a_refused_caption_file_says_so_in_its_reason_code(S, tmp_path):
    p = tmp_path / "forum-agenda.vtt"
    p.write_bytes(_agenda_vtt())
    out = S.ingest_file(str(p))
    assert out["extracted"] is False and out["reason_code"] == "call_refused" and out["call_refused"] is True


def test_a_refused_text_file_is_a_document_that_carries_the_offer(S, tmp_path):
    p = tmp_path / "forum-agenda.json"
    p.write_bytes(_agenda_json())
    out = S.ingest_file(str(p))
    assert out["extracted"] and out["call_refused"] is True and "call" not in out


def test_import_anyway_reads_the_vtt_as_a_call_marked_at_your_word(S, tmp_path):
    p = tmp_path / "forum-agenda.vtt"
    p.write_bytes(_agenda_vtt())
    S.ingest_file(str(p))
    out = inword.import_anyway(S, str(p))
    assert out["at_your_word"] is True and out["call"]["turns"] == 6
    ems = next(d for d in S._store().current_documents() if d["doc_id"] == out["doc_id"])
    assert service.is_call(ems) and ems["extraction_meta"]["call"]["at_your_word"] is True
    calllist.reset()
    row = next(c for c in calllist.list_all(S)["calls"] if c["doc_id"] == out["doc_id"])
    assert row["source"] == "word"


def test_import_anyway_turns_the_document_the_json_became_into_a_call(S, tmp_path):
    p = tmp_path / "forum-agenda.json"
    p.write_bytes(_agenda_json())
    first = S.ingest_file(str(p))
    out = inword.import_anyway(S, str(p), first["doc_id"])
    assert out["at_your_word"] is True
    ems = [d for d in S._store().current_documents() if d["doc_id"] == first["doc_id"]]
    assert len(ems) == 1 and service.is_call(ems[0])


def test_the_word_is_for_that_one_file_in_that_project(S, tmp_path):
    a = tmp_path / "forum-agenda.vtt"
    a.write_bytes(_agenda_vtt())
    inword.import_anyway(S, str(a))
    b = tmp_path / "other-agenda.vtt"                  # another file: still refused
    b.write_bytes(_agenda_vtt().replace(b"Session 1", b"Session One"))
    assert S.ingest_file(str(b))["call_refused"] is True
    with S._bind_profile("tidewater"):                 # the same bytes in another project: still refused
        again = S.ingest_file(str(a), profile="tidewater")
    assert again.get("call_refused") is True and not again["extracted"]


def test_the_same_file_dropped_again_is_still_a_call(S, tmp_path):
    a = tmp_path / "forum-agenda.vtt"
    a.write_bytes(_agenda_vtt())
    inword.import_anyway(S, str(a))
    S.forget_document("forum-agenda.vtt", cascade=True)
    out = S.ingest_file(str(a))
    assert out["extracted"] and out["call"]["turns"] == 6


def test_a_file_that_is_not_there_is_one_sentence(S, tmp_path):
    out = inword.import_anyway(S, str(tmp_path / "gone.vtt"))
    assert out["code"] in ("not_found", "refused") and out["error"]


def test_an_ai_apps_call_import_has_no_such_switch_and_says_who_can():
    args = {"title": "Larch Growers forum", "started": "2026-12-03", "source": {"platform": "Notion"},
            "segments": [{"speaker": f"{hm} AM ET", "start_s": 60 * i, "text": f"Session {i}: {q}"}
                         for i, (hm, q) in enumerate(zip(_AT, _QS))]}
    with pytest.raises(IM.ImportRefused) as e:
        IM.build(args)
    assert "import the file in CanonGraph" in str(e.value)
    with pytest.raises(IM.ImportRefused) as e2:
        IM.build(dict(args, anyway=True))
    assert e2.value.code == "unknown_field"
    with pytest.raises(IM.ImportRefused):
        IM.build(dict(args, source={"platform": "Notion", "at_your_word": True}))


@pytest.fixture()
def client(S, monkeypatch):
    monkeypatch.setenv("CG_AUTH_TOKEN", "t")
    c = TestClient(S.build_http_app())
    c.headers.update({"Authorization": "Bearer t"})
    return c


def test_the_page_route_imports_it_and_the_row_the_page_reads_says_so(S, client, tmp_path):
    p = tmp_path / "forum-agenda.vtt"
    p.write_bytes(_agenda_vtt())
    r = client.post("/api/v1/calls/import-anyway", json={"path": str(p)})
    assert r.status_code == 200 and r.json()["at_your_word"] is True
    got = client.get("/api/v1/calls/get", params={"id": r.json()["doc_id"]}).json()
    assert got["at_your_word"] is True


def test_the_page_route_needs_a_path(client):
    assert client.post("/api/v1/calls/import-anyway", json={}).status_code == 400


# ── cg292 review ─────────────────────────────────────────────────────────────────────────────

def test_import_anyway_refuses_a_file_that_was_not_refused_and_leaves_its_document_alone(S, client, tmp_path):
    """Only a file the reader refused as an agenda: an ordinary document is not forgotten, re-read or
    marked, whatever path or id is sent."""
    p = tmp_path / "willow-notes.md"
    p.write_bytes(b"# Willow notes\n\nThe willow order is in. The alder quote is up eight percent.\n")
    first = S.ingest_file(str(p))
    assert first["extracted"] and not first.get("call_refused")
    before = S._store().query("SELECT COUNT(*) AS n FROM event_log")[0]["n"]
    r = client.post("/api/v1/calls/import-anyway", json={"path": str(p), "id": first["doc_id"]})
    assert r.status_code == 422
    assert S._store().query("SELECT COUNT(*) AS n FROM event_log")[0]["n"] == before   # not forgotten, not re-read
    assert not inword.is_marked(p.read_bytes())


def test_an_agenda_whose_only_speakers_are_am_and_pm_is_still_refused():
    """Two sentences under each half-day label and no time of day in the turns: still a schedule."""
    pairs = [("AM", "Coffee and badges in the larch room. The welcome follows."),
             ("PM", "Workshops on alder pricing. Bring the maple samples."),
             ("AM", "The cedar crew tours the nursery. Boots are needed."),
             ("PM", "Closing words from the growers. Buses leave after.")]
    segs = [{"speaker": sp, "start_s": 10 * i, "text": tx} for i, (sp, tx) in enumerate(pairs)]
    with pytest.raises(IM.ImportRefused):
        IM.build({"title": "Larch Growers day", "source": {"platform": "Notion"}, "segments": segs})
    text = "\n".join(f"{sp}: {tx}" for sp, tx in pairs * 3)
    assert PA.detect(text.encode(), "growers-day.txt") is None
