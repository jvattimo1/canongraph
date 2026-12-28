"""cg222 - the independent review of cg221: the defects it confirmed. Every name is invented; no call
reaches Claude (the caller is a stub). Each test fails without its fix."""
import json

import pytest
from starlette.testclient import TestClient

from canongraph.calls import calllist, importer, jobs, summary
from tests.test_cg154_calls_to_sort import S  # noqa: F401  (the fixture: two projects, a queue folder)
from tests.test_cg211_call_list import Sx, _call  # noqa: F401


@pytest.fixture()
def client(Sx, monkeypatch):
    monkeypatch.setenv("CG_AUTH_TOKEN", "t")
    c = TestClient(Sx.build_http_app())
    c.headers.update({"Authorization": "Bearer t"})
    return c


def _other(Sx):
    return next(n for n in ("tidewater", "copperline") if n != Sx._active_name())


# ── the cross-project rule: "@<job>" is the same call as "<job>" ─────────────────────────────

def test_an_ai_app_cannot_read_a_walled_projects_call_by_its_at_job_id(Sx):
    """A call filed ONLY into a walled project answers as a missing call to an AI app under every id it
    has: the job id, and the "@<job>" form that `get_call` and `manage(action="calls")` also take."""
    from canongraph import cards
    other = _other(Sx)
    cid = _call("Waiting call", "2026-11-04T10:00:00Z")["id"]
    calllist.file_many(Sx, [cid], other)                              # filed only into the other project
    calllist.reset()
    cards.set_share(other, "off")                                     # a wall
    missing = Sx.get_call("@" + "0" * 12)
    for got in (importer.list_calls(Sx, "@" + cid), Sx.get_call("@" + cid)):
        assert got.get("code") == "not_found", got
        assert "lines" not in got and "Waiting" not in json.dumps(got)
    assert Sx.get_call("@" + cid)["error"] == missing["error"]       # the same words as a call that is not there
    # a call in no project is still readable, and the person's own Calls screen still reads every call
    free = _call("Free call", "2026-11-06T10:00:00Z")["id"]
    assert Sx.get_call("@" + free).get("title") == "Free call"
    assert calllist.get_unfiled(Sx, cid).get("title") == "Waiting call"


# ── the switch for calls not yet filed ───────────────────────────────────────────────────────

@pytest.fixture()
def claude(monkeypatch):
    seen = {"prompts": []}

    def stub(prompt, model, budget):
        seen["prompts"].append(prompt)
        return json.dumps({"title": "x", "layout_used": "internal",
                           "highlights": [{"text": "Revenue grew eight percent.", "ts": "00:20"}],
                           "decisions": [], "action_items": [], "figures": [], "open_questions": []}), {"cost_usd": 0.01}
    monkeypatch.setattr(summary, "CALLER", stub)
    monkeypatch.setattr(summary, "claude_available", lambda *a, **k: {"ready": True, "why": None})
    summary._DAY.clear()
    yield seen
    summary._DAY.clear()


def _agree():
    from canongraph import consent
    summary.set_writer("claude-code", agreed=consent.disclosure_version("call_summary_app", "claude-code"))


def test_an_unfiled_call_sends_nothing_while_this_mac_says_built_in(Sx, client, claude):
    """Settings › Calls › Summaries: "Built-in (no model)" is the app-wide choice every written summary
    needs: nothing about a call not yet filed gets round it."""
    cid = _call("Alder sync", "2026-11-02T10:00:00Z")["id"]
    assert client.post("/api/v1/calls/recording/settings", json={"summary_writer": "rules"}).status_code == 200
    out = summary.generate_unfiled(Sx, cid)
    assert out["engine"] == "rules" and not out["stored"] and claude["prompts"] == []
    summary.after_unfiled_recording(Sx, cid)
    assert claude["prompts"] == [] and not summary._DAY
    st = client.get("/api/v1/calls/summary", params={"id": "@" + cid}).json()["writer"]
    assert st["will_send"] is False and st["code"] == "built-in"
    # with a model chosen for this Mac, the same call is written
    _agree()
    assert summary.generate_unfiled(Sx, cid)["engine"] == "claude" and len(claude["prompts"]) == 1


# ── a call of a project that is not open: the rules' summary says what it did not compare ─────

def test_the_rules_summary_of_a_call_read_without_opening_its_project_says_documents_were_not_compared(Sx, client):
    other = _other(Sx)
    doc = _call("Alder sync", "2026-11-02T10:00:00Z", other)["doc_id"]
    Sx._reset_backend()
    body = client.get("/api/v1/calls/summary", params={"id": doc, "project": other}).json()
    assert body["stored"] is False
    assert body["note"] and "not compared" in body["note"] and body["view"]["note"] == body["note"]


# ── the consent and egress of unfiled calls belong to this Mac, not to the open project ──────

def test_unfiled_consent_and_egress_are_recorded_on_the_mac_not_in_the_open_project(Sx, client, claude):
    from canongraph import consent
    from canongraph.calls import sttmodels as M
    cid = _call("Alder sync", "2026-11-02T10:00:00Z")["id"]
    _agree()
    assert summary.generate_unfiled(Sx, cid)["engine"] == "claude"
    # nothing about a call in no project is written into the project that happened to be open
    assert consent.consent_state(Sx, "call_summary_unfiled")["last_change"] is None
    assert consent.last_sent(Sx, "call_summary_unfiled") is None and consent.last_sent(Sx, "call_summary") is None
    # it is in the Mac's own record, with the same validated shapes and no text
    assert consent.consent_state_mac("call_summary_app")["last_change"]["state"] == "on"
    sent = consent.last_sent_mac("call_summary_unfiled")
    assert sent["documents"] == 1 and sent["calls"] == 1
    raw = (M.support_dir() / consent.MAC_LOG).read_text(encoding="utf-8")
    assert "Alder" not in raw and "Mara" not in raw
    assert (M.support_dir() / consent.MAC_LOG).stat().st_mode & 0o077 == 0
    st = client.get("/api/v1/calls/recording/settings").json()["unfiled"]
    assert st["sent_line"].startswith("Last sent: 1 document")
    # and with no project open at all, the choice can still be changed
    Sx._reset_backend()
    summary.set_writer("rules")
    assert summary.writer_state()["provider"] is None


def test_a_summary_written_unfiled_and_then_filed_says_where_it_came_from(Sx, client, claude):
    _agree()
    cid = _call("Alder sync", "2026-11-02T10:00:00Z")["id"]
    import time
    for _ in range(100):
        if summary.stored_unfiled(cid):
            break
        time.sleep(0.05)
    doc = calllist.file_many(Sx, [cid], "tidewater")["results"][0]["doc_id"]
    with Sx._bind_profile("tidewater"):
        rec = summary.stored(Sx, doc)
        assert rec["origin"] == "unfiled" and "before this call was filed" in rec["note"]
        assert "before this call was filed" in (summary.view(Sx, doc)["note"] or "")
    assert len(claude["prompts"]) == 1
