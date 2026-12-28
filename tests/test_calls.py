"""cg50 — calls and transcripts (canongraph/calls), on FICTIONAL transcripts in every format.

Harbor Foods' management call (Dana Kline, CFO; Marcus Webb, CTO) with Priya Rao of Meridian
Capital, against Harbor Foods' information memorandum. The call says gross churn is 8.2 percent;
the memorandum says 5.1.
"""
import asyncio
import re

import pytest
from starlette.testclient import TestClient

from tests import calls_fixtures as F
from canongraph.calls import digest as D, parsers as PA, people as PE, render as R, service as SV
from canongraph.extract import from_bytes
from tests._calm_memory import calm_memory  # noqa: F401  (cg292: memory pressure reads "ok", not this Mac's)

TS_LOCATOR = re.compile(r"^\d{1,2}:\d{2}(?::\d{2})? · \S")


# ── parsers ──────────────────────────────────────────────────────────────────────────────────

@pytest.mark.parametrize("name", sorted(F.ALL))
def test_every_format_reads_into_the_same_call(name):
    tr = PA.detect(F.ALL[name](), name)
    assert tr is not None, name
    # consecutive turns of one speaker are merged: 12 spoken turns, Dana speaks twice in a row
    assert len(tr.segments) == 11
    assert len(tr.speakers()) == 3
    assert tr.segments[0].start_s == 5 or name == "chat.txt"
    assert "8.2 percent last year" in tr.segments[1].text
    assert "Net revenue retention is 104 percent" in tr.segments[1].text
    if name not in ("speaker_n.txt",):
        assert {"Dana Kline", "Marcus Webb", "Priya Rao"} == set(tr.speakers())


def test_voice_tags_and_name_prefix_cues():
    teams = PA.detect(F.teams_vtt(), "x.vtt")
    zoom = PA.detect(F.zoom_vtt(), "x.vtt")
    assert [s.speaker for s in teams.segments] == [s.speaker for s in zoom.segments]
    assert teams.started_at == "2026-09-14" and teams.date_basis == "header"   # a NOTE line
    assert zoom.started_at is None                                             # nothing says when


def test_dates_come_from_the_file_not_its_stamp():
    tr = PA.detect(F.zoom_vtt(), "GMT20260914-150000_Recording.transcript.vtt")
    assert (tr.started_at, tr.date_basis) == ("2026-09-14", "file name")
    assert tr.platform == "Zoom"
    tr = PA.detect(F.srt(), "Harbor Foods call 2026-09-14.srt")
    assert (tr.started_at, tr.date_basis) == ("2026-09-14", "file name")
    assert PA.detect(F.srt(), "call.srt").started_at is None


def test_headers_title_date_duration_participants():
    tr = PA.detect(F.otter_txt(), "otter.txt")
    assert tr.title == F.TITLE and tr.started_at == "2026-09-14"
    tr = PA.detect(F.teams_docx(), "t.docx")
    assert tr.title == F.TITLE and tr.duration_s == 320 and tr.started_at == "2026-09-14"
    tr = PA.detect(F.wrapped_json(), "w.json")
    assert [p.email for p in tr.participants if p.name == "Dana Kline"] == ["dana.kline@harborfoods.example"]
    assert [p.org for p in tr.participants if p.name == "Priya Rao"] == ["Meridian Capital"]


def test_srt_without_speakers_is_one_unknown_speaker_per_stretch():
    tr = PA.detect(F.srt_no_speakers(), "x.srt")
    assert tr is not None and tr.speakers() == ["Unknown speaker"]
    text = R.to_text(tr)[0]
    assert "[00:05] Unknown speaker:" in text


def test_label_with_org_and_email():
    p = PA.split_label("Dana Kline (Harbor Foods) <Dana.Kline@harborfoods.example>")
    assert (p.name, p.org, p.email) == ("Dana Kline", "Harbor Foods", "dana.kline@harborfoods.example")


def test_ordinary_files_are_not_calls():
    notes = (b"Date: 2026-09-14\nParticipants: A, B\nAgenda: budget\nNote: next review in March\n"
             b"Owner: Joe\nStatus: open\nRevenue: up\nCosts: down\nTotal: 5\n")
    assert PA.detect(notes, "notes.txt") is None
    assert PA.detect(b"plain prose\nwith lines\nand nothing else\n" * 5, "a.txt") is None
    assert PA.detect(b'{"a": 1, "b": [1, 2, 3]}', "a.json") is None
    assert PA.detect(b'[{"speaker": "A", "text": "x"}]', "a.json") is None     # one line is not a call
    two = "\n".join(f"Name: Dana\nCity: Oslo" for _ in range(3)).encode()
    assert PA.detect(two, "form.txt") is None
    assert PA.detect(b"WEBVTT\n\n", "empty.vtt") is None
    assert PA.detect(b"", "empty.txt") is None
    for junk in (b"\x00\x01\x02" * 100, b"PK\x03\x04junk"):
        assert PA.detect(junk, "j.docx") is None


def test_a_plain_docx_is_still_a_document():
    import docx, io
    d = docx.Document()
    d.add_paragraph("Board memo, 10:30 meeting")
    d.add_paragraph("The budget is 5 million.")
    buf = io.BytesIO()
    d.save(buf)
    doc = from_bytes(buf.getvalue(), "memo.docx")
    assert not (doc.meta or {}).get("call") and "budget" in doc.text


def test_bad_caption_file_is_reported_not_a_crash():
    from canongraph.extract import NotReadable
    with pytest.raises(NotReadable):
        from_bytes(b"WEBVTT\n\n00:00:01.000 --> 00:00:02.000\nhello\n", "x.vtt")


# ── rendering ────────────────────────────────────────────────────────────────────────────────

def test_render_round_trips_and_sections_are_locators():
    doc = from_bytes(F.wrapped_json(), "t.json")
    lines = R.parse_rendered(doc.text)
    assert len(lines) >= 11 and lines[0]["speaker"] == "Priya Rao" and lines[0]["ts"] == "00:05"
    assert doc.text[lines[1]["char_start"]:lines[1]["char_end"]].startswith("[00:21] Dana Kline:")
    heads = [s.heading for s in doc.sections]
    assert heads[0] == "Call details" and all(TS_LOCATOR.match(h) for h in heads[1:])
    assert doc.text.startswith("Call transcript: Harbor Foods management call\nDate: 2026-09-14")
    assert doc.meta["call"]["speakers"] == 3 and len(str(doc.meta)) < 4000


def test_untimed_chat_is_cited_by_turn():
    doc = from_bytes(F.chat_txt(), "chat.txt")
    assert "[turn 1] Priya Rao:" in doc.text
    assert all(re.match(r"^turn \d+ · ", s.heading) for s in doc.sections[1:])
    assert doc.meta["call"]["timed"] is False


def test_long_calls_use_hours_and_split_long_turns():
    from canongraph.calls.model import Segment, Transcript
    long = " ".join(f"Sentence number {i} says something about churn." for i in range(60))
    tr = Transcript(title="Long", duration_s=4000, segments=[
        Segment("A B", 0, 10, "Hello there."), Segment("C D", 3700, 3800, long)])
    text = R.to_text(tr)[0]
    assert "[1:01:40] C D:" in text and text.count("[1:01:40]") + text.count("[1:0") >= 1
    assert max(len(l) for l in text.split("\n")) < 700


# ── a memory with the call in it ─────────────────────────────────────────────────────────────

@pytest.fixture()
def S(tmp_path, monkeypatch):
    monkeypatch.setenv("CANONGRAPH_HOME", str(tmp_path / "home"))
    monkeypatch.setenv("CG_INGEST_ROOTS", str(tmp_path))
    for v in ("CG_TOPOLOGY", "CG_DATA_DIR", "CG_BACKEND", "CANONGRAPH_PROFILE", "CG_READ_ONLY",
              "CG_TOKENS", "CG_AUTH_TOKEN"):
        monkeypatch.delenv(v, raising=False)
    monkeypatch.setenv("CG_SPOTTER", "off")
    from canongraph import profile as P
    import canongraph.server as Srv
    P.create_profile("calls", topology_src="canongraph/topologies/universal.yaml")
    P.set_active_profile("calls")
    Srv._reset_backend()
    Srv.tmp = tmp_path
    yield Srv
    Srv._reset_backend()


def _add(S, name, data):
    p = S.tmp / name
    p.write_bytes(data if isinstance(data, bytes) else data.encode())
    return S.ingest_file(str(p))


def _entities(S, names):
    S.ingest([{"kind": "entity", "entity_type": "person", "entity_key": n,
               "payload": {"properties": {"name": n}}} for n in names])
    S.ingest([{"kind": "entity", "entity_type": "organization", "entity_key": "Harbor Foods",
               "payload": {"properties": {"name": "Harbor Foods"}}}])


DISTRACTORS = {
    "Operations review.md": "Operations review. The warehouse network moved 2.1 million cases in the "
                            "year. Three distribution centres serve the northern region.\n",
    "Technology overview.md": "Technology overview. The engineering team maintains the order "
                              "platform and the billing system. Cloud hosting runs in two regions.\n",
    "Org chart notes.md": "Management team. Dana Kline is the chief financial officer. Marcus Webb "
                          "leads technology. The board meets quarterly.\n",
    "Customer segments.md": "Customer segments: restaurants, grocery retailers and institutions. "
                            "Contracts renew annually. Customers value delivery reliability.\n",
}


def test_a_call_is_a_source_with_the_call_date_and_minute_citations(S):
    out = _add(S, "2026-09-14 Harbor Foods management call.vtt", F.zoom_vtt())
    assert out["extracted"] and out["parser"].startswith("call-transcript")
    assert out["call"] == {"title": "Harbor Foods management call", "date": "2026-09-14", "speakers": 3, "turns": 11}
    did = out["doc_id"]
    doc = next(d for d in S._store().current_documents() if d["doc_id"] == did)
    assert SV.is_call(doc) and doc["extraction_meta"]["call"]["started_at"] == "2026-09-14"
    # as_of is the call's own date (the name), never the file's stamp
    d = SV._dates(S._store())[did]
    assert d["display"] == "14 Sep 2026" and d["basis"] in ("title", "text", "filename")
    res = S.search("gross churn last year", top_k=3)["passages"]
    assert res and res[0]["doc_id"] == did and TS_LOCATOR.match(res[0]["locator"])


def test_an_undated_call_stays_undated(S):
    out = _add(S, "call.srt", F.srt())
    d = SV._dates(S._store()).get(out["doc_id"])
    assert not d or d.get("basis") in (None, "user") or "metadata" not in str(d.get("basis"))
    assert SV.list_calls(S)["calls"][0]["date"] in (None, "")


@pytest.mark.parametrize("name", sorted(F.ALL))
def test_every_format_imports_through_the_ordinary_path(S, name):
    out = _add(S, name, F.ALL[name]())
    assert out["extracted"] and out["chunks_indexed"] >= 2, out
    calls = SV.list_calls(S)["calls"]
    assert len(calls) == 1 and calls[0]["speakers"] == 3
    # re-dropping the same file is a no-op
    assert _add(S, name, F.ALL[name]()).get("unchanged")


def test_churn_question_ranks_the_call_passage_with_its_timestamp(S):
    for n, t in DISTRACTORS.items():
        _add(S, n, t)
    _add(S, "Harbor Foods CIM.md", F.CIM)
    _add(S, "2026-09-14 Harbor Foods management call.vtt", F.teams_vtt())
    ranks = {}
    for q in ("what did management say about churn on the call",
              "what did management say about churn", "churn on the management call",
              "how did the CFO describe customer churn"):
        passages = S.search(q, top_k=5)["passages"]
        hit = next((i for i, p in enumerate(passages, 1)
                    if p["doc_id"].endswith(".vtt") and "8.2 percent" in p["text"]), None)
        ranks[q] = hit
        assert hit is not None and hit <= 3, (q, [(p["doc_id"], p["locator"]) for p in passages])
        assert TS_LOCATOR.match(passages[hit - 1]["locator"])
    assert ranks["what did management say about churn on the call"] <= 3


def test_participants_resolve_exactly_or_not_at_all(S):
    _entities(S, ["Dana Kline", "Marcus Webb"])
    _add(S, "2026-09-14 call.json", F.wrapped_json())
    row = SV.list_calls(S)["calls"][0]
    by = {p["name"]: p for p in row["participants"]}
    assert by["Dana Kline"]["match"] == "exact" and by["Dana Kline"]["entity_id"]
    assert by["Marcus Webb"]["match"] == "exact"
    assert by["Priya Rao"]["match"] is None and by["Priya Rao"]["entity_id"] is None   # not in memory
    assert by["Dana Kline"]["org_domain"] == "harborfoods"
    assert by["Dana Kline"]["org_entity_id"]            # Harbor Foods, by name


def test_no_guessing_between_similar_names_or_two_people(S):
    _entities(S, ["Dana Klein", "Marcus Webb"])
    S.ingest([{"kind": "entity", "entity_type": "person", "entity_key": "Marcus Webb Jr",
               "payload": {"properties": {"name": "Marcus Webb"}}}])
    _add(S, "c.json", F.wrapped_json())
    by = {p["name"]: p for p in SV.list_calls(S)["calls"][0]["participants"]}
    assert by["Dana Kline"]["match"] is None             # "Dana Klein" is not "Dana Kline"
    assert by["Marcus Webb"]["match"] in ("ambiguous", "exact")


def test_aliases_resolve(S):
    _entities(S, ["Dana Kline"])
    S.ingest([{"kind": "entity", "entity_type": "person", "entity_key": "Priya Rao Senior",
               "payload": {"properties": {"name": "Priya Rao Senior"}}}])
    S.alias("person", "Priya Rao Senior", "Priya Rao")
    _add(S, "c.json", F.wrapped_json())
    by = {p["name"]: p for p in SV.list_calls(S)["calls"][0]["participants"]}
    assert by["Priya Rao"]["match"] == "exact"


def test_free_mail_domain_names_no_employer():
    assert PE.domain_label("a@gmail.com") is None
    assert PE.domain_label("a@harborfoods.example") == "harborfoods"
    assert PE.domain_label("a@mail.harborfoods.co.uk") == "harborfoods"
    assert PE.domain_label("nobody") is None


# ── digest ───────────────────────────────────────────────────────────────────────────────────

def test_digest_figures_decisions_actions():
    doc = from_bytes(F.teams_vtt(), "t.vtt")
    lines = R.parse_rendered(doc.text)
    figs = {(f["measure"], f["text"]): f for f in D.call_figures(lines)}
    assert ("churn", "8.2%") in figs and figs[("churn", "8.2%")]["locator"] == "00:21 · Dana Kline"
    assert ("net_retention", "104%") in figs and ("headcount", "140 FTEs") in figs
    dec, act = D.call_cues(lines)
    assert any("complete the migration by the end of March" in d["text"] for d in dec)
    owners = {a["owner"]: a for a in act}
    assert owners["Dana Kline"]["due"] == "by Friday"
    assert owners["Priya"]["due"] == "next week"


def test_digest_says_where_the_call_differs_from_a_document(S):
    _add(S, "Harbor Foods CIM.md", F.CIM)
    out = _add(S, "2026-09-14 call.vtt", F.teams_vtt())
    got = SV.get_call(S, out["doc_id"], digest=True)["digest"]
    diffs = {d["label"]: d for d in got["differences"]}
    assert diffs["churn"]["call"]["text"] == "8.2%" and diffs["churn"]["document"]["text"] == "5.1%"
    assert diffs["churn"]["document"]["document"] == "Harbor Foods CIM"
    assert diffs["headcount"]["call"]["text"] == "140 FTEs" and diffs["headcount"]["document"]["text"] == "120 FTEs"
    assert "cloud cost" not in diffs                     # 3.4 million both: they agree
    assert got["agree"] >= 1


def test_what_changed_card_for_a_call(S):
    from canongraph import changes as CH
    _add(S, "Harbor Foods CIM.md", F.CIM)
    import time
    time.sleep(2.1)
    _add(S, "2026-09-14 call.vtt", F.teams_vtt())
    out = CH.what_changed(S, import_id=CH.imports(CH.arrivals(S._store()))[-1]["id"],
                          build_index=False)
    kinds = {l["kind"] for l in out["lines"]}
    assert {"call", "call_difference", "call_decision", "call_action"} <= kinds
    line = next(l for l in out["lines"] if l["kind"] == "call_difference" and "churn" in l["text"])
    assert "put churn at 8.2%" in line["text"] and "5.1%" in line["text"]
    assert any(TS_LOCATOR.match(c.get("locator") or "") for c in line["citations"])
    for c in line["citations"]:             # each citation reads exactly as the sentence has it
        assert CH.cite_text(c) in line["text"]
    assert out["calls"][0]["digest"]["counts"]["figures"] >= 4
    assert "Call: 2026-09-14 call (14 Sep 2026), 3 speakers, 05:00 long. 6 figures stated" in out["text"]
    for w in CH._JARGON:
        assert w not in " ".join(l["text"] for l in out["lines"] if l["kind"].startswith("call")).lower().split(), w


# ── get_call, REST, MCP ──────────────────────────────────────────────────────────────────────

def test_get_call_ranges_and_errors(S):
    did = _add(S, "2026-09-14 call.vtt", F.teams_vtt())["doc_id"]
    whole = SV.get_call(S, did)
    assert whole["turns_total"] == len(whole["lines"]) >= 11
    assert whole["lines"][0]["locator"] == "00:05 · Priya Rao"
    part = SV.get_call(S, did, range="01:00-02:00")
    assert [l["ts"] for l in part["lines"]] == ["01:01", "01:17", "01:52"]
    assert [l["ts"] for l in SV.get_call(S, did, range="04:00-")["lines"]][0] == "04:11"
    assert len(SV.get_call(S, did, range="turns 2-3")["lines"]) == 2
    assert SV.get_call(S, did, max_turns=2)["more"] >= 9
    with pytest.raises(ValueError):
        SV.get_call(S, did, range="soon")
    assert SV.get_call(S, "nope")["code"] == "not_found"
    _add(S, "plain.md", "Just a document about Harbor Foods.")
    assert SV.get_call(S, "plain.md")["code"] == "not_a_call"


def test_rest_and_mcp(S):
    did = _add(S, "2026-09-14 call.vtt", F.teams_vtt())["doc_id"]
    c = TestClient(S.build_rest_app())
    r = c.get("/v1/calls")
    assert r.status_code == 200 and r.json()["calls"][0]["doc_id"] == did
    assert c.get("/v1/calls?query=nobody").json()["total"] == 0
    r = c.get("/v1/calls/get", params={"id": did, "range": "00:00-00:30"})
    assert r.status_code == 200 and len(r.json()["lines"]) == 2
    assert c.get("/v1/calls/get", params={"id": "zzz"}).status_code == 404
    assert c.get("/v1/calls/get").status_code == 400
    assert c.get("/v1/calls/get", params={"id": did, "range": "x"}).status_code == 400
    r = c.get("/v1/calls/digest", params={"id": did})
    assert r.status_code == 200 and r.json()["counts"]["figures"] >= 4
    from canongraph import lanes
    assert lanes.is_heavy("GET", "/api/v1/calls/digest") and not lanes.is_heavy("GET", "/api/v1/calls/get")
    assert S.list_calls()["calls"][0]["doc_id"] == did
    got = S.get_call(did, range="turns 1-2", digest=True)
    assert got["notice"] and len(got["lines"]) == 2 and got["digest"]["counts"]["figures"] >= 4
    assert S.get_call(did, range="bad")["code"] == "invalid_request"
    from tests.mcp_surface import assert_read_verb
    assert_read_verb("list_calls")    # cg54: a run_script binding on the lean surface
    assert_read_verb("get_call")


def test_search_finds_calls_in_the_ordinary_documents_list(S):
    did = _add(S, "2026-09-14 call.vtt", F.teams_vtt())["doc_id"]
    rows = S.list_documents()["documents"]
    assert any(r["doc_id"] == did for r in rows)
