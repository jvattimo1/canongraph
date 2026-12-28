"""cg221 - the risks cg216's review left open, and written summaries for calls not yet filed.
Every name is invented. Each test fails without its change."""
import json
import time
from pathlib import Path

import pytest
from starlette.testclient import TestClient

from canongraph.calls import calllist, importer, jobs, sorting, summary
from tests.test_cg154_calls_to_sort import S  # noqa: F401  (the fixture: two projects, a queue folder)
from tests.test_cg211_call_list import Sx, _call, _files_with  # noqa: F401


@pytest.fixture()
def client(Sx, monkeypatch):
    monkeypatch.setenv("CG_AUTH_TOKEN", "t")
    c = TestClient(Sx.build_http_app())
    c.headers.update({"Authorization": "Bearer t"})
    return c


def _other(Sx):
    return next(n for n in ("tidewater", "copperline") if n != Sx._active_name())


@pytest.fixture()
def opens(Sx, monkeypatch):
    """What opening a project costs: bundle opens and the recovery that can start an extraction worker."""
    n = {"bundles": 0, "recover": 0}
    real_open, real_rec = Sx._open_bundle, Sx._recover_extractions

    def count_open(name):
        n["bundles"] += 1
        return real_open(name)

    def count_rec(resolved):
        n["recover"] += 1
        return real_rec(resolved)
    monkeypatch.setattr(Sx, "_open_bundle", count_open)
    monkeypatch.setattr(Sx, "_recover_extractions", count_rec)
    return n


# ── 1. reading a call of another project opens nothing ───────────────────────────────────────

def test_reading_a_call_of_another_project_opens_no_bundle_and_starts_no_worker(Sx, client, opens):
    other = _other(Sx)
    doc = _call("Alder sync", "2026-11-02T10:00:00Z", other)["doc_id"]
    # a stored summary and a tick, made while that project was open (as they are in life)
    with Sx._bind_profile(other):
        item = summary.view(Sx, doc)["action_items"][0]["id"]
        summary.tick(Sx, doc, item, True)
    Sx._reset_backend()                                   # the other project is no longer open
    opens.update(bundles=0, recover=0)
    r = client.get("/api/v1/calls/get", params={"id": doc, "project": other})
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["title"] == "Alder sync" and body["project"] == other
    assert [t["speaker"] for t in body["lines"]][:2] == ["Mara Lind", "Pat Okoro"]
    assert body["lines"][0]["locator"].endswith("Mara Lind")
    s = client.get("/api/v1/calls/summary", params={"id": doc, "project": other})
    assert s.status_code == 200, s.text
    view = s.json()["view"]
    assert any(a["done"] for a in view["action_items"])   # the tick, read from that project's own file
    d = client.get("/api/v1/calls/digest", params={"id": doc, "project": other})
    assert d.status_code == 200 and d.json()["documents_compared"] is False
    assert opens == {"bundles": 0, "recover": 0}
    # a call of the OPEN project reads as before
    mine = _call("Birch review", "2026-11-05T10:00:00Z")  # unfiled; filed into the open project below
    ok = calllist.file_many(Sx, [mine["id"]], Sx._active_name())["results"][0]
    assert ok["ok"]
    assert client.get("/api/v1/calls/get", params={"id": ok["doc_id"]}).status_code == 200


def test_reading_a_missing_or_not_call_of_another_project_is_a_404_and_opens_nothing(Sx, client, opens):
    other = _other(Sx)
    assert client.get("/api/v1/calls/get", params={"id": "nope", "project": other}).status_code == 404
    assert client.get("/api/v1/calls/summary", params={"id": "nope", "project": other}).status_code == 404
    assert opens == {"bundles": 0, "recover": 0}


# ── 2. a walled project's call cannot be read by id ─────────────────────────────────────────

def test_manage_calls_by_id_obeys_the_cross_project_rule(Sx):
    from canongraph import cards
    active = Sx._active_name()
    other = _other(Sx)
    walled_doc = _call("Walled call", "2026-11-03T10:00:00Z", other)["doc_id"]
    cid = _call("Waiting call", "2026-11-04T10:00:00Z")["id"]
    calllist.file_many(Sx, [cid], other)                              # filed ONLY into the other project
    calllist.reset()
    cards.set_share(other, "off")                                     # a wall
    with jobs._LOCK:
        job = next(j for j in jobs._JOBS.values() if j.get("id") == cid)
    for ident in (job["id"], f"{other}/{walled_doc}"):
        got = importer.list_calls(Sx, ident)
        assert got.get("code") == "not_found", got                    # as a call that does not exist
        assert set(got) == {"error", "code"}                          # nothing of the call, only the caller's own id
    # the same ids once the project may be opened from here
    cards.set_share(other, "linked")
    cards.link(active, other, True)
    got = importer.list_calls(Sx, job["id"])
    assert got.get("title") == "Waiting call" and got["filed_in"][0]["project"] == other
    got2 = importer.list_calls(Sx, f"{other}/{walled_doc}")
    assert got2.get("title") == "Walled call"


def test_rest_reads_of_an_unfiled_call_follow_the_credentials_visibility(Sx, client, monkeypatch):
    from canongraph.curator import tokens as ct
    cid = _call("Waiting call", "2026-11-04T10:00:00Z")["id"]
    assert client.get("/api/v1/calls/get", params={"id": "@" + cid}).status_code == 200
    grant = type("G", (), {"profile": Sx._active_name()})()
    tok = ct.CURRENT.set(grant)                                       # a curation run: one project, no unfiled call
    try:
        assert client.get("/api/v1/calls/get", params={"id": "@" + cid}).status_code == 404
        assert client.get("/api/v1/calls/summary", params={"id": "@" + cid}).status_code == 404
    finally:
        ct.CURRENT.reset(tok)


# ── 4. ticks and title follow the call, once ─────────────────────────────────────────────────

def _first_item(Sx, project, doc):
    with Sx._bind_profile(project):
        return summary.view(Sx, doc)["action_items"][0]["id"]


def test_a_call_taken_out_brings_back_the_ticks_and_title_it_has_now_not_the_old_ones(Sx):
    cid = _call("Alder sync", "2026-11-02T10:00:00Z")["id"]
    calllist.set_title(Sx, "@" + cid, None, "Quillfeather board call")
    # one tick made while unfiled
    v = calllist.view_unfiled(Sx, cid)
    item = v["action_items"][0]["id"]
    calllist.tick_unfiled(Sx, cid, item, True)
    doc = calllist.file_many(Sx, [cid], "tidewater")["results"][0]["doc_id"]
    kept = sorting.kept_folder(cid)
    assert not (kept / "ticks.json").exists()                       # moved, not copied
    assert "title_edit" not in jobs._JOBS[cid]
    # in the project the person unticks it and retitles the call
    with Sx._bind_profile("tidewater"):
        assert [a["done"] for a in summary.view(Sx, doc)["action_items"] if a["id"] == item] == [True]
        summary.tick(Sx, doc, item, False)
    calllist.set_title(Sx, doc, "tidewater", "Renamed in project")
    out = calllist.unfile(Sx, doc, "tidewater")
    assert out["ok"]
    back = calllist.view_unfiled(Sx, cid)
    assert [a["done"] for a in back["action_items"] if a["id"] == item] == [False]   # not the old tick
    assert calllist.list_all(Sx)["calls"][0]["title"] == "Renamed in project"
    # filed again: the one record goes back into the project, once
    doc2 = calllist.file_many(Sx, [cid], "copperline")["results"][0]["doc_id"]
    assert calllist.list_all(Sx, project="copperline")["calls"][0]["title"] == "Renamed in project"
    assert not (sorting.kept_folder(cid) / "ticks.json").exists()
    assert doc2


def test_a_call_made_in_a_project_and_taken_out_keeps_its_tick_and_title(Sx):
    other = _other(Sx)
    doc = _call("Alder sync", "2026-11-02T10:00:00Z", other)["doc_id"]
    item = _first_item(Sx, other, doc)
    with Sx._bind_profile(other):
        summary.tick(Sx, doc, item, True)
    calllist.set_title(Sx, doc, other, "Typed title")
    out = calllist.unfile(Sx, doc, other)
    jid = out["job_id"]
    v = calllist.view_unfiled(Sx, jid)
    assert [a["done"] for a in v["action_items"] if a["id"] == item] == [True]
    assert jobs._JOBS[jid]["title_edit"] == "Typed title"


def test_the_typed_title_is_searched_and_shown_by_the_project_calls_and_the_overview(Sx):
    from canongraph.calls import service
    from canongraph.overview import timeline
    active = Sx._active_name()
    cid = _call("Alder sync", "2026-11-02T10:00:00Z")["id"]
    doc = calllist.file_many(Sx, [cid], active)["results"][0]["doc_id"]
    calllist.set_title(Sx, doc, active, "Quillfeather <b>board</b>\ncall")
    got = service.list_calls(Sx, "quillfeather")
    assert [c["doc_id"] for c in got["calls"]] == [doc]
    assert [c["title"] for c in calllist.list_all(Sx, query="quillfeather")["calls"]] == [got["calls"][0]["title"]]
    # cg321: the next steps are the open actions of the Findings list: a written summary's items only
    summary._store(Sx, {"doc_id": doc, "engine": "claude", "model": "m", "created_at": 1, "summary": {
        "title": "t", "action_items": [{"text": "Send the notes", "owner": None, "ts": "00:05", "due": None, "due_date": None}]}})
    steps, _n = timeline.next_steps(Sx)
    assert steps and all("<" not in s["call"] and ">" not in s["call"] and "\n" not in s["call"] for s in steps)
    assert "Quillfeather" in steps[0]["call"]


# ── 5. the summary control follows the call's project; session audio moves with the call ────

def test_the_session_audio_of_a_live_recording_moves_with_the_call_taken_out(Sx):
    from canongraph.calls import recording
    sid = "20261105-100000-abc123"
    folder = recording.root() / sid
    folder.mkdir(parents=True)
    (folder / "session.json").write_text(json.dumps({"id": sid, "state": "done"}))
    (folder / "mic.wav").write_bytes(b"x")
    doc = _call("Birch review", "2026-11-05T10:00:00Z", "copperline")["doc_id"]
    with jobs._LOCK:
        for k in [k for k, j in jobs._JOBS.items() if j.get("doc_id") == doc]:
            jobs.remove(k)
        jobs._JOBS["eeeeeeeeeeee"] = {"id": "eeeeeeeeeeee", "name": "Birch review", "state": "done",
                                      "created_at": time.time(), "profile": "copperline", "doc_id": doc,
                                      "unsorted": False, "session": sid, "kept_audio": str(folder)}
    calllist.reset()
    out = calllist.unfile(Sx, doc, "copperline")
    new = jobs._JOBS[out["job_id"]]
    assert new["session"] == sid and new["kept_audio"] == str(folder)
    assert "session" not in jobs._JOBS["eeeeeeeeeeee"]
    sorting.discard(out["job_id"])                                  # discarding the call removes its audio
    assert not folder.exists()


def test_write_with_claude_follows_the_calls_project_not_the_open_one(Sx, client, monkeypatch):
    from canongraph import consent
    from canongraph.calls import recording
    monkeypatch.setattr(summary, "claude_available", lambda *a, **k: {"ready": True, "why": None})
    other = _other(Sx)
    doc = _call("Alder sync", "2026-11-02T10:00:00Z", other)["doc_id"]
    summary.set_writer("claude-code", agreed=consent.disclosure_version("call_summary_app", "claude-code"))
    # cg279: the one choice is the Mac's; only "no model for this project" is the project's own
    r = client.get("/api/v1/calls/summary", params={"id": doc, "project": other}).json()
    assert r["writer"]["will_send"] is True and r["writer"]["code"] == "ready"
    with Sx._bind_profile(other):
        summary.save_memory_settings(Sx, no_model=True)
    r = client.get("/api/v1/calls/summary", params={"id": doc, "project": other}).json()
    assert r["writer"]["will_send"] is False and r["writer"]["code"] == "project-off"


# ── 6. written summaries for calls not yet filed (opt-in, Mac-wide) ──────────────────────────

@pytest.fixture()
def claude(monkeypatch):
    seen = {"prompts": []}

    def stub(prompt, model, budget):
        seen["prompts"].append(prompt)
        return json.dumps({"title": "x", "layout_used": "internal",
                           "highlights": [{"text": "Revenue grew eight percent.", "ts": "00:20"}],
                           "decisions": [],
                           "action_items": [{"text": "Send the revised forecast", "owner": "Mara Lind", "ts": "01:00"}],
                           "figures": [], "open_questions": []}), {"cost_usd": 0.01}
    monkeypatch.setattr(summary, "CALLER", stub)
    monkeypatch.setattr(summary, "claude_available", lambda *a, **k: {"ready": True, "why": None})
    summary._DAY.clear()
    yield seen
    summary._DAY.clear()


def _agree_claude():
    from canongraph import consent
    summary.set_writer("claude-code", agreed=consent.disclosure_version("call_summary_app", "claude-code"))


def test_before_the_disclosure_an_unfiled_call_never_goes_to_claude(Sx, client, claude):
    cid = _call("Alder sync", "2026-11-02T10:00:00Z")["id"]
    out = summary.generate_unfiled(Sx, cid)
    assert out["engine"] == "rules" and not out["stored"] and claude["prompts"] == []
    assert out["note"] == summary.CHOOSE_LINE
    summary.after_unfiled_recording(Sx, cid)
    assert claude["prompts"] == [] and not summary._DAY
    assert calllist.view_unfiled(Sx, cid)["kind"] == "rules"


def test_an_unfiled_call_gets_one_call_counted_against_the_shared_limit(Sx, client, claude):
    from canongraph import consent
    cid = _call("Alder sync", "2026-11-02T10:00:00Z")["id"]
    ver = consent.disclosure_version("call_summary_app", "claude-code")
    r = client.post("/api/v1/calls/recording/settings", json={"summary_writer": "claude-code", "agreed": ver})
    assert r.status_code == 200 and r.json()["unfiled"]["no_model"] is False
    # the disclosure is the same sentence the per-project switch showed, recorded on the Mac's own record
    assert r.json()["disclosures"]["claude-code"]["text"] == consent.DISCLOSURE["call_summary_app"]["text"]
    assert consent.consent_state_mac("call_summary_app")["last_change"]["state"] == "on"
    for _ in range(100):                                     # the import above wrote it already, in the background
        if summary.stored_unfiled(cid):
            break
        time.sleep(0.05)
    claude["prompts"].clear()
    summary._DAY.clear()
    out = summary.generate_unfiled(Sx, cid)
    assert out["engine"] == "claude" and len(claude["prompts"]) == 1
    assert "<title>\nAlder sync\n</title>" in claude["prompts"][0]           # fenced like a filed call's
    assert sum(summary._DAY.values()) == 1                                      # the projects' own allowance
    assert consent.last_sent_mac("call_summary_unfiled")["calls"] >= 1          # the egress, recorded on the Mac
    v = calllist.view_unfiled(Sx, cid)
    assert v["kind"] == "claude" and v["action_items"][0]["text"] == "Send the revised forecast"
    # the shared limit: with the day's allowance spent, no call is made
    summary._DAY[next(iter(summary._DAY))] = summary.DAILY_LIMIT
    cid2 = _call("Birch review", "2026-11-05T10:00:00Z")["id"]
    for _ in range(200):                     # cg280: the import's own write holds the transcript until it ends
        with summary._AUTO_LOCK:
            if not summary._WRITING:
                break
        time.sleep(0.02)
    again = summary.generate_unfiled(Sx, cid2)
    assert again["engine"] == "rules" and "limit" in again["note"] and len(claude["prompts"]) == 1
    # the built-in summary chosen stops the calls
    client.post("/api/v1/calls/recording/settings", json={"summary_writer": "rules"})
    assert summary.unfiled_on() is False


def test_filing_keeps_the_written_summary_and_makes_no_new_call_for_a_project_with_its_switch_off(Sx, client, claude):
    _agree_claude()
    cid = _call("Alder sync", "2026-11-02T10:00:00Z")["id"]
    for _ in range(100):
        if summary.stored_unfiled(cid):
            break
        time.sleep(0.05)
    assert len(claude["prompts"]) == 1
    with Sx._bind_profile("tidewater"):
        summary.save_memory_settings(Sx, no_model=True)                             # tidewater says no model
    doc = calllist.file_many(Sx, [cid], "tidewater")["results"][0]["doc_id"]
    with Sx._bind_profile("tidewater"):
        assert summary.memory_settings(Sx)["no_model"] is True
        rec = summary.stored(Sx, doc)
        assert rec and rec["engine"] == "claude" and rec["doc_id"] == doc           # kept, under the document's id
        assert summary.view(Sx, doc)["kind"] == "claude"
    assert len(claude["prompts"]) == 1                                              # no new call
    assert not (sorting.kept_folder(cid) / "summary.json").exists()
    row = calllist.list_all(Sx, project="tidewater")["calls"][0]
    assert row["has_summary"] is True and row["action_items_open"] == 1
