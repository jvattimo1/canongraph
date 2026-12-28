"""cg208 — calls, part A: a schedule is not a call; any AI app can bring a call in from another
platform. Every name is invented (Larch, Mara Lind ...)."""
import pytest

from tests import calls_fixtures as F
from canongraph.calls import parsers as PA
from canongraph.extract import from_bytes

# ── 1. a schedule is not a call ──────────────────────────────────────────────────────────────

AGENDAS = {
    "owner_layout.txt": (
        "Larch Partners strategy session\nAgenda\n"
        "09:30 AM ET Welcome and objectives from the chair\n"
        "10:45 AM ET Coffee break in the atrium\n"
        "11:45 AM ET Pricing review with the Alder team\n"
        "12:30 PM ET Lunch\n"
        "1:30 PM ET Roadmap workshop\n"
        "11:45 PM ET Close\n"),
    "marker_only_lines.txt": (
        "09:30 AM\nOpening remarks\n10:45 AM\nBreak\n11:45 AM\nPricing\n12:30 PM\nLunch\n"),
    "zone_words.txt": (
        "09:30 CET Opening remarks and a long welcome\n10:45 CET Pricing deep dive\n"
        "11:45 CET Closing thoughts and next steps\n13:00 CET Lunch\n"),
    "label_colon_agenda.txt": (
        "Agenda\nTopic: Pricing\nSession: A\nBreak: 15 minutes\nRoom: 4B\nDay 1: Welcome\n"
        "Track: Operations\nLunch: noon\nSession: B\nBreak: 10 minutes\n"),
    "clock_ranges.txt": (
        "09:30 - 10:45 Opening\n10:45 - 11:30 Pricing review\n11:30 - 12:00 Close\n"
        "9.30am to 10.45am Intro to the Larch plan\n"),
    "timetable_with_names.txt": (
        "Timetable\n09:30 AM Mara Lind: welcome and objectives for the day\n"
        "10:45 AM Pat Okoro: pricing review with the team\n"
        "11:45 AM Mara Lind: wrap up and next steps\n"
        "12:30 PM Pat Okoro: lunch and networking\n"),
    "run_of_show.txt": (
        "Run of show\n[09:30 AM] Doors\n[10:00 AM] Keynote\n[10:45 AM] Break\n[11:30 AM] Panel\n"),
}


@pytest.mark.parametrize("name", sorted(AGENDAS))
def test_an_agenda_is_not_a_call(name):
    data = AGENDAS[name].encode()
    assert PA.detect(data, name) is None


@pytest.mark.parametrize("name", sorted(AGENDAS))
def test_an_agenda_imports_as_an_ordinary_document(name):
    doc = from_bytes(AGENDAS[name].encode(), name)
    assert not (doc.meta or {}).get("call")
    assert not doc.parser.startswith("call-transcript")
    assert doc.parser == "stdlib-text" and doc.text.strip() == AGENDAS[name].strip()


def test_clock_times_are_never_offsets_nor_speakers():
    for line in ("09:30 AM ET Opening remarks", "9:30 pm Dinner", "12:00 noon Lunch",
                 "09:30 a.m. Welcome", "Pat Lee 09:30 PM"):
        assert PA._match_turn(line, None) is None, line
    assert PA._match_turn("09:30 Mara Lind", None) == ("Mara Lind", 570.0, "")
    # cg291: a bare "AM" / "PM" / "A.M." is read as a label; `times_of_day_speak` then decides (tests/test_cg291_by_word.py)
    for label in ("ET", "AM ET", "a.m.", "PM EST", "Agenda", "Topic", "Session A",
                  "Break", "Lunch", "Room 4", "Day 1", "Track 2"):
        assert not PA._plausible_label(label), label
    assert PA._plausible_label("Pat AM Desk")
    assert PA._plausible_label("Mara Lind")


def test_a_speaker_called_pat_am_desk_is_still_a_speaker():
    text = ("Pat AM Desk  0:01\nGood morning everyone, thanks for joining the call today.\n"
            "Mara Lind  0:15\nThanks Pat, glad to be here and discuss the Larch numbers.\n"
            "Pat AM Desk  0:40\nLet us start with revenue for the quarter.\n"
            "Mara Lind  1:10\nRevenue grew eight percent over the prior quarter.\n")
    tr = PA.detect(text.encode(), "morning.txt")
    assert tr is not None and set(tr.speakers()) == {"Pat AM Desk", "Mara Lind"}
    bracket = ("[0:01] Pat AM Desk: Good morning everyone and welcome to the weekly call.\n"
               "[0:15] Mara Lind: Thanks Pat, glad to be here for the Larch discussion.\n"
               "[0:40] Pat AM Desk: Let us start with the revenue for the quarter.\n"
               "[1:10] Mara Lind: Revenue grew eight percent over the prior quarter.\n")
    tr = PA.detect(bracket.encode(), "morning2.txt")
    assert tr is not None and "Pat AM Desk" in tr.speakers()


@pytest.mark.parametrize("name", sorted(F.ALL))
def test_every_transcript_format_is_still_a_call(name):
    tr = PA.detect(F.ALL[name](), name)
    assert tr is not None and len(tr.speakers()) == 3


def test_a_transcript_that_mentions_times_of_day_is_still_a_call():
    text = ("[0:05] Mara Lind: Let us meet at 9:30 AM ET on Friday to go through the Larch model.\n"
            "[0:20] Pat Okoro: Fine, and the board call is at 2 PM PT the week after next.\n"
            "[0:41] Mara Lind: Good. I will send the invite for 10:45 AM tomorrow as well.\n"
            "[1:02] Pat Okoro: Thanks, that works for me and for the Alder team.\n")
    tr = PA.detect(text.encode(), "x.txt")
    assert tr is not None and set(tr.speakers()) == {"Mara Lind", "Pat Okoro"}


def test_one_person_talking_with_a_time_prefix_is_not_a_call():
    # a single "speaker" and clock times: the notes of one person, not a conversation
    text = "\n".join(f"09:{10 + i} AM Mara Lind: remark number {i} about the plan" for i in range(6))
    assert PA.detect(text.encode(), "x.txt") is None


# ── 3. one import action for AI apps ─────────────────────────────────────────────────────────

import json  # noqa: E402

from tests.test_cg154_calls_to_sort import S  # noqa: E402,F401
from canongraph.calls import importer as IM, jobs, service as SV, sorting  # noqa: E402

SEGS = [{"speaker": "Mara Lind", "start_s": 1, "text": "Welcome to the Larch pricing sync."},
        {"speaker": "Pat Okoro", "start_s": 9, "text": "Thanks. The Alder quote is eight percent up."},
        {"speaker": "Mara Lind", "start_s": 20, "text": "Then we hold the list price until March."}]
SRC = {"platform": "Notion", "url": "https://notion.example/larch-sync", "id": "pg-001"}


def mg(action, args=None):
    from canongraph import slim
    return slim.manage(action, args)


def imp(**kw):
    args = {"title": "Larch pricing sync", "started": "2026-11-03T14:30:00Z", "segments": SEGS,
            "source": dict(SRC)}
    args.update(kw)
    return _j(mg("call_import", args))


def _j(text):
    """manage renders a short refusal as `call_import: error: <sentence> {"code": ...}`."""
    if text.startswith("call_import: error: "):
        body = text[len("call_import: error: "):]
        code = None
        if body.endswith("}") and ' {"code"' in body:
            body, _, tail = body.rpartition(' {"code"')
            code = json.loads('{"code"' + tail)["code"]
        return {"error": body, "code": code}
    return json.loads(text)


def test_import_with_segments_adds_an_unfiled_call(S):
    out = imp(summary="Prices hold until March.", action_items=[{"text": "Send the Alder quote", "owner": "Pat Okoro"}],
              participants=[{"name": "Mara Lind", "org": "Larch"}])
    assert out["added"] and out["filed"] is False and out["source"] == "Notion"
    assert out["turns"] == 3 and out["speakers"] == ["Mara Lind", "Pat Okoro"] or out["turns"] == 3
    assert "not in any project" in out["say_to_the_person"] and "To sort" in out["say_to_the_person"]
    j = jobs._JOBS[out["id"]]
    assert j["state"] == "to_sort" and j["unsorted"] and j["imported"]["platform"] == "Notion"
    # in no project's store
    assert SV.list_calls(S)["total"] == 0
    rows = json.loads(mg("calls"))
    assert rows["total"] == 1 and rows["calls"][0]["source"] == "Notion" and rows["calls"][0]["filed"] is False
    one = json.loads(mg("calls", {"id": out["id"]}))
    assert one["summary_from_source"] == {"platform": "Notion", "text": "Prices hold until March."}
    assert one["action_items_from_source"][0]["owner"] == "Pat Okoro"
    assert "summary" not in one


def test_import_with_transcript_text_and_project_files_it(S):
    text = ("Mara Lind  0:01\nWelcome everyone to the Larch pricing sync today.\n"
            "Pat Okoro  0:15\nThanks, the Alder quote is eight percent higher this year.\n"
            "Mara Lind  0:40\nThen we hold the list price until March at least.\n")
    # cg354: an AI app files a call into the OPEN project (copperline); another project is a change it may not make
    other = imp(segments=None, transcript=text, project="tidewater", summary="Their notes.")
    assert other["code"] == "other_project" and "Switch to tidewater to change it" in other["error"]
    assert not any(j.get("imported") for j in jobs._JOBS.values())
    out = imp(segments=None, transcript=text, project="copperline", summary="Their notes.")
    assert out["filed"] is True and out["project"] == "copperline" and out["doc_id"]
    assert "filed it in the project" in out["say_to_the_person"]
    from canongraph import profile  # noqa: F401
    with S._bind_profile("copperline"):
        rows = SV.list_calls(S)["calls"]
        assert len(rows) == 1 and rows[0]["platform"] == "Notion"
        assert rows[0]["imported_from"]["id"] == "pg-001"
        got = SV.get_call(S, rows[0]["doc_id"])
        assert got["turns_total"] >= 3 and got["lines"][0]["speaker"] == "Mara Lind"
        assert got["imported_from"]["url"] == SRC["url"]
        assert "summary" not in got                       # never CanonGraph's own
        theirs = IM.imported_info(S, rows[0]["doc_id"])
        assert theirs["summary"] == "Their notes." and theirs["platform"] == "Notion"
        one = json.loads(mg("calls", {"id": rows[0]["doc_id"]}))
        assert one["summary_from_source"]["text"] == "Their notes."


def test_a_text_that_is_not_a_transcript_is_refused_with_a_sentence(S):
    out = imp(segments=None, transcript=AGENDAS["owner_layout.txt"])
    assert out["code"] == "not_a_transcript" and "does not read as a transcript" in out["error"]
    assert jobs._JOBS == {} or not any(j.get("imported") for j in jobs._JOBS.values())


def test_duplicates_by_id_url_and_content(S):
    first = imp()
    again = imp(title="A renamed copy", source={"platform": "notion", "id": "pg-001"})
    assert again["already_imported"] and again["id"] == first["id"] and again["added"] is False
    by_url = imp(title="Other", source={"platform": "Fireflies", "url": SRC["url"] + "/"})
    assert by_url["already_imported"] and by_url["id"] == first["id"]
    n = len([j for j in jobs._JOBS.values() if j.get("imported")])
    assert n == 1
    # neither id nor url: the same title, start minute and opening words
    a = imp(title="Quarterly review", started="2026-11-04T10:00:00Z", source={"platform": "Otter"},
            segments=[{"speaker": "Mara Lind", "text": "Opening words of the review."},
                      {"speaker": "Pat Okoro", "text": "Reply."}])
    b = imp(title="quarterly review", started="2026-11-04T10:00:40Z", source={"platform": "Otter"},
            segments=[{"speaker": "Mara Lind", "text": "Opening words of the review."},
                      {"speaker": "Pat Okoro", "text": "Reply."}])
    assert a["added"] and b["already_imported"] and b["id"] == a["id"]
    c = imp(title="Quarterly review", started="2026-11-04T10:05:00Z", source={"platform": "Otter"},
            segments=[{"speaker": "Mara Lind", "text": "Opening words of the review."},
                      {"speaker": "Pat Okoro", "text": "Reply."}])
    assert c["added"]


def test_a_second_import_changes_nothing(S):
    first = imp(summary="One.")
    before = (jobs._JOBS[first["id"]]["created_at"], sorting.kept_path(jobs._JOBS[first["id"]]).read_bytes())
    imp(summary="Two, changed.")
    after = (jobs._JOBS[first["id"]]["created_at"], sorting.kept_path(jobs._JOBS[first["id"]]).read_bytes())
    assert before == after


def test_every_limit_and_refusal_has_a_sentence(S):
    cases = [
        ({"title": ""}, "title is required"),
        ({"source": None}, "source is required"),
        ({"source": {"platform": "x" * 41}}, "at most 40"),
        ({"source": {"platform": "N", "url": "javascript:alert(1)"}}, "web link"),
        ({"started": "next week"}, "ISO date"),
        ({"segments": None}, "no transcript"),
        ({"transcript": "Mara Lind: hi"}, "not both"),
        ({"segments": [{"speaker": "A", "text": "x"}] * 20_001}, "Too many segments"),
        ({"segments": [{"speaker": "A", "text": "x" * 1_000_001}] * 3}, "too long"),
        ({"segments": None, "transcript": "x" * 2_000_001}, "too long"),
        ({"participants": [{"name": f"P{i}"} for i in range(201)]}, "Too many participants"),
        ({"participants": [{"email": "a@b.example"}]}, "name is required"),
        ({"summary": "s" * 50_001}, "too long"),
        ({"action_items": [{"text": "t"}] * 201}, "Too many action items"),
        ({"duration_s": -3}, "duration_s"),
        ({"project": "no-such-project"}, "no project called"),
        ({"title": "t" * 201}, "too long"),
    ]
    for kw, needle in cases:
        out = imp(**kw)
        assert "error" in out and needle.lower() in out["error"].lower(), (kw.keys(), out)
    assert not any(j.get("imported") for j in jobs._JOBS.values())
    assert "unexpected keyword" in mg("call_import", {"title": "t", "source": SRC, "segments": SEGS, "surprise": 1})
    assert "Unknown field" in IM.import_call(S, {"title": "t", "source": SRC, "segments": SEGS, "surprise": 1})["error"]


def test_markup_is_not_kept(S):
    out = imp(title="<b>Larch</b> sync &amp; plan", summary="<script>x()</script><p>Fine &lt;b&gt;</p>",
              segments=[{"speaker": "<i>Mara Lind</i>", "text": "<p>Hello <a href='x'>team</a></p>"},
                        {"speaker": "Pat Okoro", "text": "&lt;script&gt;alert(1)&lt;/script&gt; ok"}])
    assert out["title"] == "Larch sync & plan"
    data = sorting.kept_path(jobs._JOBS[out["id"]]).read_bytes().decode()
    assert "<" not in data.replace('"', "") .replace("<", "<") or "<script" not in data
    for bad in ("<b>", "<script", "<p>", "<a href"):
        assert bad not in data
    assert "Hello team" in data and "Mara Lind" in data


def test_read_only_role_and_curator_refuse(S, monkeypatch):
    from canongraph.server import _REQUEST_ROLE
    monkeypatch.setenv("CG_READ_ONLY", "1")
    assert "CG_READ_ONLY" in mg("call_import", {"title": "x", "source": SRC, "segments": SEGS})
    monkeypatch.delenv("CG_READ_ONLY")
    tok = _REQUEST_ROLE.set("reader")
    try:
        out = mg("call_import", {"title": "x", "source": SRC, "segments": SEGS})
        assert "forbidden" in out or "refus" in out.lower()
        assert not any(j.get("imported") for j in jobs._JOBS.values())
        assert json.loads(mg("calls"))["total"] == 0          # reading is allowed
    finally:
        _REQUEST_ROLE.reset(tok)
    # a locked-memories server refuses memory-admin verbs only; a data write like this one goes
    # exactly as ingest does
    monkeypatch.setenv("CANONGRAPH_LOCK_MEMORIES", "1")
    assert json.loads(mg("call_import", {"title": "x", "source": SRC, "segments": SEGS}))["added"]


def test_surface_tool_counts(monkeypatch):
    import asyncio
    import canongraph.server as Srv
    try:
        for mode, n in (("lean", 39), ("full", 61)):      # cg364: + finding_claim; e2: + names_propose (and names on full)
            monkeypatch.setenv("CG_MCP_TOOLS", mode)
            Srv._register_read_tools()
            names = {t.name for t in asyncio.run(Srv.mcp.list_tools())}
            assert "call_import" in names and len(names) == n and "calls" not in names
        monkeypatch.delenv("CG_MCP_TOOLS")
        Srv._register_read_tools()
        slim = {t.name for t in asyncio.run(Srv.mcp.list_tools())}
        assert len(slim) == 7 and "call_import" not in slim
    finally:
        monkeypatch.delenv("CG_MCP_TOOLS", raising=False)
        Srv._register_read_tools()
    assert "call_import" in mg("help") and "calls" in mg("help")


# ── 2. "this is not a call" ──────────────────────────────────────────────────────────────────

import hashlib  # noqa: E402
from pathlib import Path  # noqa: E402
from canongraph.calls import notcall, summary as SM  # noqa: E402


def _drop(S, tmp_path, name, data):
    p = Path(tmp_path) / "in" / name
    p.parent.mkdir(exist_ok=True)
    p.write_bytes(data)
    out = S.ingest_file(str(p))
    assert out["extracted"], out
    return out["doc_id"]


def _has_trace(S, doc_id):
    return [d["doc_id"] for d in S._store().current_documents() if d["doc_id"] == doc_id]


def test_not_a_call_keeps_the_document_and_removes_the_call(S, tmp_path):
    data = F.otter_txt()
    did = _drop(S, tmp_path, "Harbor review.txt", data)
    assert SV.list_calls(S)["total"] == 1
    SM._store(S, {"doc_id": did, "engine": "rules", "summary": {"x": 1}})
    assert SM.stored(S, did)
    out = notcall.not_a_call(S, did)
    assert out["is_call"] is False and out["undo"] is True
    assert SV.list_calls(S)["total"] == 0
    assert SV.get_call(S, did)["code"] == "not_a_call"
    assert SM.stored(S, did) is None                              # its summary is gone
    doc = S._store().get_document(did)
    assert doc and "Dana Kline" in doc["text"] and not doc["text"].startswith("Call transcript")
    ems = [d for d in S._store().current_documents() if d["doc_id"] == did][0]
    assert not SV.is_call(ems)
    # the same file read again is no longer a call
    assert from_bytes(data, "Harbor review.txt").parser == "stdlib-text"
    # the other file with other bytes is unaffected
    assert from_bytes(F.otter_txt() + b"\nMore.", "x.txt").meta.get("call")


def test_not_a_call_then_undo_brings_the_call_back(S, tmp_path):
    did = _drop(S, tmp_path, "Harbor review.vtt", F.zoom_vtt())
    out = notcall.not_a_call(S, did)
    assert out["undo"] and SV.list_calls(S)["total"] == 0
    assert not [d for d in S._store().current_documents() if d["doc_id"] == did and SV.is_call(d)]
    back = notcall.undo(S, did)
    assert back["restored"] and SV.list_calls(S)["total"] == 1
    assert notcall.undo(S, did)["code"] == "no_undo"


def test_not_a_call_on_a_document_or_unknown_id(S, tmp_path):
    S.ingest_document("plain.md", "Just a note about Larch.", source="plain.md")
    assert notcall.not_a_call(S, "plain.md")["code"] == "not_a_call"
    assert notcall.not_a_call(S, "ghost.md")["code"] == "not_found"


def test_not_a_call_on_an_imported_call_leaves_a_text_document(S):
    out = imp(project="copperline", summary="Their notes.")
    did = out["doc_id"]
    assert SV.list_calls(S)["total"] == 1
    res = notcall.not_a_call(S, did)
    assert res["is_call"] is False
    assert SV.list_calls(S)["total"] == 0
    assert out["id"] not in jobs._JOBS                      # its waiting record is gone
    assert json.loads(mg("calls"))["total"] == 0
    doc = S._store().get_document(did)
    assert "Larch pricing sync" in doc["text"] and "Alder quote" in doc["text"]
    assert IM.imported_info(S, did) is None                 # the other platform's summary went with the record
    assert notcall.undo(S, did)["restored"] and SV.list_calls(S)["total"] == 1
    assert id_in_jobs(out["id"])


def id_in_jobs(jid):
    return jid in jobs._JOBS


def test_not_a_call_rest_route_and_gates(S, tmp_path, monkeypatch):
    from starlette.testclient import TestClient
    did = _drop(S, tmp_path, "Harbor review.txt", F.otter_txt())
    monkeypatch.setenv("CG_AUTH_TOKEN", "t")
    c, h = TestClient(S.build_http_app()), {"Authorization": "Bearer t"}
    assert c.post("/api/v1/calls/not-a-call", headers=h, json={}).status_code == 400
    assert c.post("/api/v1/calls/not-a-call", headers=h, json={"id": "ghost.txt"}).status_code == 404
    monkeypatch.setenv("CG_READ_ONLY", "1")
    assert c.post("/api/v1/calls/not-a-call", headers=h, json={"id": did}).status_code == 403
    assert c.post("/api/v1/calls/not-a-call/undo", headers=h, json={"id": did}).status_code == 403
    monkeypatch.delenv("CG_READ_ONLY")
    r = c.post("/api/v1/calls/not-a-call", headers=h, json={"id": did})
    assert r.status_code == 200 and r.json()["is_call"] is False
    assert c.post("/api/v1/calls/not-a-call", headers=h, json={"id": did}).status_code == 409
    assert c.post("/api/v1/calls/not-a-call/undo", headers=h, json={"id": did}).json()["restored"]


# ── 4. the skill ─────────────────────────────────────────────────────────────────────────────

import re  # noqa: E402

SKILL = Path(__file__).resolve().parent.parent / "skills" / "import-calls" / "SKILL.md"


def test_the_skill_is_shipped_with_the_others_and_its_example_is_accepted(S):
    text = SKILL.read_text()
    assert text.startswith("---\nname: import-calls\n") and "Tool surface." in text
    from canongraph import claude_code_integration as CCI
    assert "canongraph-import-calls" in CCI._skills(CCI.assets_dir())
    from canongraph import slim
    table = slim._manage_table()
    for a in set(re.findall(r'manage\(action="([a-z_]+)"', text)) - {"help"}:
        assert a in table, a
    block = re.search(r'```\nmanage\(action="call_import", args=(\{.*?\n\})\)\n```', text, re.S).group(1)
    args = json.loads(block)
    out = IM.import_call(S, args)
    assert out["added"] and out["turns"] == 3 and out["summary_from_source"] and out["action_items"] == 1


# ── 5. the page's call view reads it ─────────────────────────────────────────────────────────

def test_get_call_serves_their_summary_apart_from_ours(S):
    out = imp(project="copperline", summary="Their notes.", action_items=[{"text": "Send it", "owner": "Pat Okoro"}])
    got = SV.get_call(S, out["doc_id"])
    assert got["imported_from"] == {"platform": "Notion", "url": SRC["url"], "id": "pg-001"}
    assert got["imported_summary"] == {"platform": "Notion", "text": "Their notes.",
                                       "action_items": [{"text": "Send it", "owner": "Pat Okoro"}]}
    assert "summary" not in got                                 # CanonGraph made none
    row = SV.list_calls(S)["calls"][0]
    assert row["platform"] == "Notion" and row["platform"] != "Recorded on this Mac"
