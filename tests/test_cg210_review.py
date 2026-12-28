"""cg210 — independent review of cg208: defects found and fixed. Every name is invented."""
import pytest

from canongraph.calls import parsers as PA
from canongraph.extract import from_bytes

# ── 1. things laid out like a dialogue that are not people speaking ─────────────────────────────

NOT_CALLS = {
    "agenda_24h.txt": (
        "Larch Offsite\n09:30 Opening remarks: welcome and goals for the day\n"
        "10:45 Product review: roadmap and pricing changes\n12:00 Lunch: in the main hall downstairs\n"
        "13:00 Breakouts: three rooms on the second floor\n15:30 Wrap-up: next steps and owners for each\n"),
    "agenda_24h_owners.txt": (
        "09:00 Mara Lind: opening remarks and the goals for today\n"
        "09:30 Pat Okafor: pricing review and the new discount table\n"
        "10:15 Jo Berg: roadmap for next year and hiring plan\n"
        "11:00 Mara Lind: open questions from the floor and close\n"),
    "run_of_show.txt": (
        "RUN OF SHOW\n18:00 Doors open\n18:30 Host: welcomes the audience and introduces the band\n"
        "18:45 Band: first set of four songs on main stage\n19:30 Host: thanks sponsors and announces raffle\n"
        "19:40 Band: second set of five songs on main stage\n20:30 Host: closing remarks and safe travels home\n"),
    "faq.txt": (
        "Frequently asked questions\nQ: Can I return an order after thirty days?\n"
        "A: Yes, with the receipt and the original packaging intact.\nQ: Do you ship outside the country to Europe?\n"
        "A: We ship to most of Europe within ten working days.\nQ: How do I change my delivery address later?\n"
        "A: Write to support with your order number and the new address.\n"),
    "interview.txt": (
        "An interview with Mara Lind, founder of Larch\nQ: How did you start the company in the first place?\n"
        "A: I was frustrated with the timber supply chain and saw a gap.\nQ: What was the hardest part of the first year?\n"
        "A: Hiring. Finding people who cared about the craft was hard.\nQ: What comes next for Larch this year?\n"
        "A: Expanding into two new regions and a new product line.\n"),
    "contract.txt": (
        "SUPPLY AGREEMENT\nParty A: Larch Timber Ltd, a company registered in the region\n"
        "Party B: Birch Holdings Ltd, a company registered in the region\n"
        "Party A: shall deliver the goods described in Schedule 1 on time\n"
        "Party B: shall pay the invoice within thirty days of delivery\n"
        "Party A: warrants the goods are free from defects for one year\n"
        "Party B: may terminate on ninety days written notice to Party A\n"),
    "screenplay.txt": (
        "INT. LARCH OFFICE - DAY\nMARA: I told you the shipment would be late again.\n"
        "PAT: You did, and I didn't listen to you at all.\nMARA: Well now we have a client waiting on us.\n"
        "PAT: Then let's call them before they call us first.\nMARA: Fine, but you are doing the talking this time.\n"
        "PAT: Deal, hand me the phone and the order sheet.\n"),
}


@pytest.mark.parametrize("name", sorted(NOT_CALLS))
def test_dialogue_shaped_documents_are_not_calls(name):
    data = NOT_CALLS[name].encode()
    assert PA.detect(data, name) is None
    doc = from_bytes(data, name)
    assert not (doc.meta or {}).get("call") and doc.parser == "stdlib-text"


IS_CALLS = {
    "otter_first_names.txt": (
        "Weekly sync\nMara  0:01\nMorning everyone, let's start with the pricing update today.\n"
        "Pat  0:14\nSure, the new table is ready and I shared it yesterday.\n"
        "Mara  0:40\nGreat, any pushback from the regional teams so far?\n"
        "Pat  1:02\nA little from the north, they want a longer transition.\n"),
    "initials.txt": (
        "[00:00:01] ML: Morning everyone, let's start with the pricing update.\n"
        "[00:00:14] PO: Sure, the new table is ready and I shared it yesterday.\n"
        "[00:00:40] ML: Great, any pushback from the regional teams so far?\n"
        "[00:01:02] PO: A little from the north, they want a longer transition.\n"),
    "accents.txt": (
        "Réunion hebdomadaire\nZoë Lefèvre  0:01\nBonjour à tous, on commence par la mise à jour des prix.\n"
        "Søren Ødegård  0:14\nOui, le nouveau tableau est prêt, je l'ai partagé hier.\n"
        "Zoë Lefèvre  0:40\nTrès bien, des objections des équipes régionales jusqu'ici ?\n"
        "Søren Ødegård  1:02\nUn peu au nord, ils veulent une transition plus longue.\n"),
    "five_second_marks.txt": (     # a real call whose offsets happen to fall on 5-second marks
        "[0:00] Mara Lind: Morning everyone, let's start with the pricing update.\n"
        "[0:15] Pat Okafor: Sure, the new table is ready and I shared it yesterday.\n"
        "[0:40] Mara Lind: Great, any pushback from the regional teams so far?\n"
        "[1:05] Pat Okafor: A little from the north, they want a longer transition.\n"),
}


@pytest.mark.parametrize("name", sorted(IS_CALLS))
def test_people_speaking_are_still_calls(name):
    tr = PA.detect(IS_CALLS[name].encode(), name)
    assert tr is not None and len(tr.speakers()) == 2


# ── 4. two processes share the calls list (the app's engine and an AI app's own engine) ─────────

import json  # noqa: E402
import os  # noqa: E402
import subprocess  # noqa: E402
import sys  # noqa: E402

from canongraph.calls import jobs  # noqa: E402

_CHILD = r"""
import json, sys
from canongraph.calls import importer
out = importer.import_call(None, json.loads(sys.argv[1]))
print(json.dumps(out))
"""


def _env(tmp_path):
    env = dict(os.environ)
    for v in ("CG_TOPOLOGY", "CG_DATA_DIR", "CG_BACKEND", "CANONGRAPH_PROFILE", "CG_READ_ONLY",
              "CG_TOKENS", "CG_AUTH_TOKEN"):
        env.pop(v, None)
    env.update(CG_SUPPORT_DIR=str(tmp_path / "support"),
               CG_CALL_QUEUE_DIR=str(tmp_path / "support" / "call-queue"),
               CG_STT_MODELS_DIR=str(tmp_path / "models"), CANONGRAPH_HOME=str(tmp_path / "home"),
               CG_SPOTTER="off", PYTHONPATH=os.getcwd())
    return env


def _import_in_other_process(tmp_path, title, pid):
    args = {"title": title, "started": "2026-11-03T14:30:00Z",
            "source": {"platform": "Notion", "id": pid},
            "segments": [{"speaker": "Mara Lind", "start_s": 1, "text": "Welcome to the Larch sync."},
                         {"speaker": "Pat Okoro", "start_s": 9, "text": "The Alder quote is up."}]}
    r = subprocess.run([sys.executable, "-c", _CHILD, json.dumps(args)], env=_env(tmp_path),
                       capture_output=True, text=True, timeout=120)
    assert r.returncode == 0, r.stderr[-2000:]
    return json.loads(r.stdout.strip().splitlines()[-1])


@pytest.fixture()
def app(tmp_path, monkeypatch):
    for k, v in _env(tmp_path).items():
        if k.startswith(("CG_", "CANONGRAPH_")):
            monkeypatch.setenv(k, v)
    for v in ("CG_TOPOLOGY", "CG_DATA_DIR", "CG_BACKEND", "CANONGRAPH_PROFILE", "CG_READ_ONLY"):
        monkeypatch.delenv(v, raising=False)
    jobs.reset()
    yield
    jobs.reset()


def _own_job(jid):
    return {"id": jid, "name": "recording", "state": "failed", "progress": 0.0, "stage": "x",
            "created_at": 1.0, "error": "x", "code": "x"}


def test_a_call_imported_by_another_process_shows_in_the_app_and_survives_its_next_save(app, tmp_path):
    assert jobs.jobs() == []                                  # the app has read the (empty) queue
    got = _import_in_other_process(tmp_path, "Larch pricing sync", "pg-1")
    assert got.get("added"), got
    # the running app sees it without a restart
    assert got["id"] in [j["id"] for j in jobs.jobs()]
    # the app writes its jobs file (a recording of its own): the imported call is not lost
    with jobs._LOCK:
        jobs._JOBS["aaaaaaaaaaaa"] = _own_job("aaaaaaaaaaaa")
    jobs._save(True)
    on_disk = json.loads((tmp_path / "support" / "call-queue" / "jobs.json").read_text())
    assert {got["id"], "aaaaaaaaaaaa"} <= {r.get("id") for r in on_disk}
    # and a second import of the same page from the other process is a duplicate, not a new call
    again = _import_in_other_process(tmp_path, "Larch pricing sync", "pg-1")
    assert again.get("already_imported") and again["id"] == got["id"]
    # the app's own job, written after the other process loaded, survives the other's next write
    other = _import_in_other_process(tmp_path, "Larch hiring sync", "pg-2")
    on_disk = json.loads((tmp_path / "support" / "call-queue" / "jobs.json").read_text())
    assert {got["id"], other["id"], "aaaaaaaaaaaa"} <= {r.get("id") for r in on_disk}


def test_a_call_removed_by_one_process_is_not_written_back_by_the_other(app, tmp_path):
    got = _import_in_other_process(tmp_path, "Larch pricing sync", "pg-1")
    assert got["id"] in [j["id"] for j in jobs.jobs()]        # the app holds it
    # the other process discards it
    code = ("import sys\nfrom canongraph.calls import jobs, sorting\njobs.recover()\n"
            "sorting.discard(sys.argv[1])\n")
    r = subprocess.run([sys.executable, "-c", code, got["id"]], env=_env(tmp_path),
                       capture_output=True, text=True, timeout=120)
    assert r.returncode == 0, r.stderr[-2000:]
    assert got["id"] not in [j["id"] for j in jobs.jobs()]    # the app sees it gone
    with jobs._LOCK:
        jobs._JOBS["aaaaaaaaaaaa"] = _own_job("aaaaaaaaaaaa")
    jobs._save(True)
    on_disk = json.loads((tmp_path / "support" / "call-queue" / "jobs.json").read_text())
    assert got["id"] not in {r.get("id") for r in on_disk}


# ── 2. "this is not a call" on a recording that was filed from To sort ─────────────────────────

from tests.test_cg154_calls_to_sort import S, _unsorted_call  # noqa: E402,F401
from canongraph.calls import notcall, service as SV, sorting  # noqa: E402


def test_not_a_call_on_a_filed_recording_does_not_put_it_back_in_to_sort(S, monkeypatch):
    j = _unsorted_call(S, monkeypatch)
    res = sorting.file(S, j["id"], ["copperline"])
    did = res["results"][0]["doc_id"]
    assert SV.list_calls(S)["total"] == 1
    out = notcall.not_a_call(S, did)
    assert out["is_call"] is False
    # nothing of it is listed as a call anywhere: not in the project, not waiting to be sorted
    assert SV.list_calls(S)["total"] == 0
    assert [x for x in jobs.jobs() if x["id"] == j["id"]] == []
    assert not sorting.kept_folder(j["id"]).exists()
    # undo puts the call back where it was: filed in the project, its record as it was
    back = notcall.undo(S, did)
    assert back["restored"] and SV.list_calls(S)["total"] == 1
    again = jobs.get(j["id"])
    assert again and again["state"] == "done" and [f["project"] for f in again["filed"]] == ["copperline"]
    assert sorting.kept_path(jobs._JOBS[j["id"]]).is_file()


# ── 3. call_import keeps every word and every speaker ──────────────────────────────────────────

from canongraph.calls import importer as IM  # noqa: E402

_SRC = {"platform": "Teams"}


def test_a_pasted_webvtt_transcript_keeps_its_speakers():
    vtt = ("WEBVTT\n\n00:00:01.000 --> 00:00:04.000\n<v Mara Lind>Morning, the pricing table is ready now.\n\n"
           "00:00:05.000 --> 00:00:09.000\n<v Pat Okafor>Good, I will send it to the north today.\n\n"
           "00:00:10.000 --> 00:00:14.000\n<v Mara Lind>Great, and the discount for Larch stays at five.</v>\n")
    tr, _, _ = IM.build({"title": "Larch sync", "source": _SRC, "transcript": vtt})
    assert [s.speaker for s in tr.segments] == ["Mara Lind", "Pat Okafor", "Mara Lind"]
    assert all("<" not in s.text for s in tr.segments)


def test_angle_brackets_that_are_not_html_keep_their_words():
    segs = [{"speaker": "Mara Lind", "text": "the <draft> goes out and margin < 5% holds"},
            {"speaker": "Pat Okafor", "text": "<p>Fine</p> <script>alert(1)</script>by <b>Friday</b>"}]
    tr, _, _ = IM.build({"title": "Larch sync", "source": _SRC, "segments": segs})
    assert tr.segments[0].text == "the <draft> goes out and margin < 5% holds"
    assert tr.segments[1].text == "Fine by Friday"


@pytest.mark.parametrize("bad", ["nan", float("nan"), "inf", float("-inf")])
def test_a_number_that_is_not_a_number_is_refused(bad):
    with pytest.raises(IM.ImportRefused):
        IM.build({"title": "t", "source": _SRC, "duration_s": bad,
                  "segments": [{"speaker": "Mara", "text": "hello there"}]})
    with pytest.raises(IM.ImportRefused):
        IM.build({"title": "t", "source": _SRC,
                  "segments": [{"speaker": "Mara", "start_s": bad, "text": "hello there"}]})


def test_one_page_link_with_a_tracking_parameter_or_fragment_is_the_same_call():
    n = IM._norm_url
    assert n("https://www.notion.so/Larch-sync-abc123?pvs=4") == n("https://www.notion.so/Larch-sync-abc123/")
    assert n("https://otter.example/u/abc#summary") == n("https://otter.example/u/abc")
    assert n("https://x.example/a?utm_source=mail&id=7") == n("https://x.example/a?id=7")
    # a parameter that names the recording is kept: two recordings stay two calls
    assert n("https://larch.sharepoint.example/stream.aspx?id=rec-1") != \
        n("https://larch.sharepoint.example/stream.aspx?id=rec-2")


def test_two_undated_weekly_calls_with_the_same_title_and_opening_are_not_one_call():
    def tr(last):
        t, _, m = IM.build({"title": "Weekly sync", "source": _SRC, "segments": [
            {"speaker": "Mara Lind", "text": "Morning everyone, same agenda as always, let us go round the table. " * 3},
            {"speaker": "Pat Okafor", "text": last}]})
        return IM.content_key(t.title, m, t)
    assert tr("This week the Alder quote came in.") != tr("This week we hired two people.")


def test_not_a_call_in_one_project_does_not_stop_the_same_transcript_being_a_call_in_another(S, tmp_path):
    from pathlib import Path
    from tests import calls_fixtures as F
    data = F.otter_txt()
    p = Path(tmp_path) / "in" / "Harbor review.txt"
    p.parent.mkdir(exist_ok=True)
    p.write_bytes(data)
    did = S.ingest_file(str(p))["doc_id"]                      # the open project: copperline
    assert notcall.not_a_call(S, did)["is_call"] is False
    assert from_bytes(data, "Harbor review.txt").parser == "stdlib-text"   # here it stays a document
    # the very same bytes in the other project are a call there
    out = S.ingest_file(str(p), None, "tidewater")
    assert out["extracted"]
    with S._bind_profile("tidewater"):
        assert [d for d in S._store().current_documents() if d["doc_id"] == out["doc_id"] and SV.is_call(d)]
    # and the list of files said not to be calls lives in the project, not Mac-wide
    assert not (jobs.queue_dir() / "not-calls.json").exists()
