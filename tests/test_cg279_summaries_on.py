"""cg279 - written call summaries are on by default, with ONE app-wide choice of who writes them, one
disclosure once per provider before the first transcript leaves, the built-in summary as the fallback
with a plain reason, and a summary that reads like meeting notes. Every name is invented (plants and
trees); the provider is a fake one that returns a fixed reply: nothing is sent anywhere. Each test fails
without its change."""
import json
from pathlib import Path

import pytest
from starlette.testclient import TestClient

from canongraph import consent, providers
from canongraph.calls import calllist, importer, recording, summary
from canongraph.calls.model import fmt_ts
from tests.test_cg154_calls_to_sort import S  # noqa: F401  (the fixture: two projects, a queue folder)
from tests.test_cg211_call_list import Sx  # noqa: F401
from tests._calm_memory import calm_memory  # noqa: F401  (cg292: memory pressure reads "ok", not this Mac's)

CALL_DAY = "2026-03-04"                      # a Wednesday
HB, RF, LO = "Hazel Birchfield", "Rowan Fernley", "Linden Oakhurst"

# the invented call: twelve minutes, three people, marking up a services agreement
LINES = [
    (2, HB, "Good morning both, did the rain stop at your end? The garden show was drenched."),
    (14, RF, "Ha, finally dry. The hazel hedge survived. Shall we start?"),
    (40, HB, "Yes. We are marking up the services agreement with Fernley Mill, and the review deadline has moved from the twelfth to the twentieth of March."),
    (130, LO, "I would rather compare two approaches for the term: a flat twenty-four months, or twelve months with yearly renewals."),
    (160, RF, "I prefer the flat twenty-four months, because it locks the rate and saves a renewal negotiation each year."),
    (200, LO, "Agreed, twenty-four months it is, as the rate stays fixed."),
    (300, HB, "On liability, we cap it at the annual fees, because anything higher the insurer will not cover."),
    (330, RF, "Agreed on the cap at annual fees."),
    (380, LO, "Should we ask for auto-renewal for five years?"),
    (410, HB, "No, five years is too long, we will not propose that; the board would never accept it."),
    (470, RF, "Payment on net forty-five days, agreed, because their finance team closes the books on the thirtieth."),
    (540, HB, "I will send the marked-up agreement to Fernley Mill by next Friday."),
    (570, RF, "I will check the notice period with finance tomorrow."),
    (600, LO, "I will draft the liability cap wording by the end of the week."),
    (630, HB, "Linden, please also book the review meeting for the twentieth of March."),
    (650, RF, "I will collect the insurer letter."),
    (690, HB, "I am not sure the deal proceeds if the insurer refuses the cap."),
]


def ts(sec):
    return fmt_ts(sec)


REPLY = {
    "title": "Services agreement markup",
    "layout_used": "internal",
    "action_items": [
        {"text": "Send the marked-up agreement to **Fernley Mill**", "owner": HB, "due": "next Friday", "due_date": "2026-03-06", "ts": ts(540)},
        {"text": "Check the notice period with finance", "owner": RF, "due": "tomorrow", "ts": ts(570)},
        {"text": "Draft the liability cap wording", "owner": LO, "due": "by the end of the week", "ts": ts(600)},
        {"text": "Book the review meeting", "owner": LO, "due": "20 March", "due_date": "2026-03-20", "ts": ts(630)},
        {"text": "Collect the insurer letter", "owner": RF, "due": None, "ts": ts(650)},
        {"text": "Invent a task nobody said", "owner": "Ivy Mossgrove", "due": None, "ts": "59:59"},
    ],
    "context": [
        {"text": "Marking up the services agreement with Fernley Mill; the review deadline moved from the twelfth to **20 March**.", "ts": ts(40)},
        {"text": "It is uncertain whether the deal proceeds if the insurer refuses the cap.", "ts": ts(690)},
    ],
    "topics": [
        {"heading": "Auto-renewal", "points": [
            {"text": "Linden asked about a five-year auto-renewal; Hazel rejected it as too long for the board.", "ts": ts(410)}]},
        {"heading": "Choosing the term", "points": [
            {"text": "Linden compared a flat 24 months with 12 months renewing yearly.", "ts": ts(130)},
            {"text": "Rowan preferred the flat term because it locks the rate and saves a yearly negotiation.", "ts": ts(160)}]},
        {"heading": "Liability and insurance", "points": [
            {"text": "Hazel proposed capping liability at the annual fees because the insurer will not cover more.", "ts": ts(300)}]},
    ],
    "positions": [
        {"label": "Term", "text": "A flat 24 months, because it locks the rate.", "ts": ts(200)},
        {"label": "Liability cap", "text": "Capped at the annual fees, because the insurer will not cover more.", "ts": ts(330)},
        {"label": "Payment", "text": "Net 45 days, because their finance team closes the books on the thirtieth.", "ts": ts(470)},
    ],
    "open_questions": [{"text": "Does the deal proceed if the insurer refuses the cap?", "ts": ts(690)}],
}


class Fake:
    """The fake provider: records every prompt, answers with a fixed reply."""

    def __init__(self):
        self.prompts = []
        self.reply = json.dumps(REPLY)
        self.raises = None

    def __call__(self, prompt, model, budget):
        self.prompts.append(prompt)
        if self.raises:
            raise self.raises
        return self.reply, {"cost_usd": 0.01}


_FAKE = []
READY = {"claude-code": True, "codex": True, "local": False, "command": False}


@pytest.fixture()
def fake(monkeypatch):
    f = Fake()
    _FAKE[:] = [f]
    ready = dict(READY)
    f.ready = ready
    monkeypatch.setattr(summary, "CALLER", f)
    monkeypatch.setattr(summary, "provider_available",
                        lambda pid=None, display=False: {"ready": ready.get(pid or "claude-code", False),
                                                         "why": None if ready.get(pid or "claude-code") else "not signed in"})
    summary._DAY.clear()
    yield f
    summary._DAY.clear()


@pytest.fixture()
def client(Sx, monkeypatch):
    monkeypatch.setenv("CG_AUTH_TOKEN", "t")
    c = TestClient(Sx.build_http_app())
    c.headers.update({"Authorization": "Bearer t"})
    return c


def invented_call(project=None, title="Services agreement markup", started=CALL_DAY + "T10:00:00Z"):
    segs = [{"speaker": who, "start_s": s, "text": text} for s, who, text in LINES]
    args = {"title": title, "started": started,
            "source": {"platform": "Larch Meet"}, "participants": [{"name": HB}, {"name": RF}, {"name": LO}],
            "segments": segs}
    if project:
        args["project"] = project
    from tests.test_cg211_call_list import _S
    out = importer.import_call(_S[0] if project else None, args)
    assert out.get("added") or out.get("already_imported"), out
    return out


def filed_call(Sx, quiet=True):
    """An invented call filed in the open project. `quiet`: whatever the filing wrote by itself is
    forgotten, so a test starts from a call with only the built-in summary (the item 6 tests do not)."""
    cid = invented_call()["id"]
    doc = calllist.file_many(Sx, [cid], Sx._active_name())["results"][0]["doc_id"]
    if quiet:
        settle()
        d = Path(Sx._resolved().data_dir)
        summary.drop_counts(str(d), doc)
        if _FAKE:
            _FAKE[0].prompts.clear()
        summary._DAY.clear()
        for f in summary._auto_dir().glob("*"):
            f.unlink()
        summary._KNOWN.clear()
    return doc


def agree(pid="claude-code"):
    summary.set_writer(pid, agreed=consent.disclosure_version("call_summary_app", pid))


def legacy_project_file(Sx, **raw):
    d = Path(Sx._resolved().data_dir)
    (d / "call-summary-settings.json").write_text(json.dumps(raw))


# ── item 1: on by default, one choice ───────────────────────────────────────────────────────

def test_never_chosen_the_default_is_a_model_the_first_ready_provider(Sx, fake):
    w = summary.writer_state(Sx)
    assert w["choice"] is None and w["provider"] == "claude-code" and w["source"] == "default-first"
    fake.ready["claude-code"] = False
    assert summary.writer_state(Sx)["provider"] == "codex"             # the first one that is ready
    fake.ready["codex"] = False
    w = summary.writer_state(Sx)
    assert w["provider"] is None and w["source"] == "none" and w["label"] == "Built-in (no model)"


def test_the_default_is_the_provider_already_agreed_to_for_reading(Sx, fake):
    from canongraph import reading
    reading.save_settings(Sx, engine="codex")
    w = summary.writer_state(Sx)
    assert w["provider"] == "codex" and w["source"] == "default-reading"
    fake.ready["codex"] = False                                         # the choice stands; readiness is a separate matter
    assert summary.writer_state(Sx)["provider"] == "codex"


def test_one_choice_for_the_whole_app_replaces_the_two_switches(Sx, client, fake):
    r = client.get("/api/v1/calls/recording/settings").json()
    assert r["writer"]["provider"] == "claude-code" and r["writer"]["choice"] is None
    assert "unfiled_summaries" not in r and "memory_engines" not in r
    assert set(r["memory"]) == {"instructions", "layout", "no_model"}
    for old in ({"summary_engine": "claude"}, {"unfiled_summaries": True}, {"memory_summary_engine": "claude"}):
        assert client.post("/api/v1/calls/recording/settings", json=old).status_code == 400
    r = client.post("/api/v1/calls/recording/settings", json={"summary_writer": "rules"}).json()
    assert r["writer"]["choice"] == "rules" and r["writer"]["provider"] is None
    assert client.post("/api/v1/calls/recording/settings", json={"summary_writer": "gpt"}).status_code == 400
    # the same answer for a filed call and for a call not yet filed
    assert summary.plan(Sx)["code"] == "built-in" and summary.plan(Sx, unfiled=True)["code"] == "built-in"


def test_a_project_may_say_no_model_for_this_project_and_keep_its_instructions(Sx, client, fake):
    agree()
    doc = filed_call(Sx)
    r = client.post("/api/v1/calls/recording/settings",
                    json={"memory_no_model": True, "instructions": "Name the owners first."}).json()
    assert r["memory"] == {"instructions": "Name the owners first.", "layout": "auto", "no_model": True}
    assert r["memory_no_model"][Sx._active_name()] is True
    out = summary.generate(Sx, doc)
    assert out["engine"] == "rules" and fake.prompts == []
    assert "no model" in out["note"] and out["stored"] is True
    assert client.post("/api/v1/calls/recording/settings", json={"memory_no_model": "yes"}).status_code == 400
    client.post("/api/v1/calls/recording/settings", json={"memory_no_model": False})
    assert summary.generate(Sx, doc)["engine"] == "claude" and len(fake.prompts) == 1
    assert "Name the owners first." in fake.prompts[0]                  # the custom instructions are kept


def test_the_sample_project_never_calls_a_model(Sx, fake, monkeypatch):
    from canongraph import sample
    agree()
    doc = filed_call(Sx)
    monkeypatch.setattr(sample, "is_sample", lambda S: True)
    out = summary.generate(Sx, doc)
    assert out["engine"] == "rules" and fake.prompts == [] and "sample" in out["note"]
    assert summary.plan(Sx)["code"] == "sample"


# ── the migration table: settings from before, read and never rewritten ─────────────────────

def test_migration_a_person_who_had_it_on_keeps_their_provider_but_agrees_once_more(Sx, fake):
    recording.save_settings(summary_engine="codex")
    legacy_project_file(Sx, summary_engine="codex", instructions="", layout="auto")
    w = summary.writer_state(Sx)
    assert w["provider"] == "codex" and w["source"] == "kept" and w["choice"] is None
    assert "codex" not in summary.agreed_providers()                    # cg284: the old click was for one scope
    assert summary.plan(Sx)["code"] == "needs-choice" and summary.plan(Sx)["will_send"] is False
    summary.set_writer("codex", agreed=consent.disclosure_version("call_summary_app", "codex"))
    assert summary.plan(Sx)["will_send"] is True                        # one "Continue", then automatic
    assert summary.memory_settings(Sx)["no_model"] is False


def test_migration_a_person_on_rules_who_never_chose_is_moved_to_the_default(Sx, fake):
    assert recording.settings()["summary_engine"] == "rules"           # the old default, never chosen
    legacy_project_file(Sx, summary_engine="rules", instructions="x", layout="auto")
    w = summary.writer_state(Sx)
    assert w["provider"] == "claude-code" and w["source"].startswith("default")
    assert summary.memory_settings(Sx)["no_model"] is False
    assert summary.memory_settings(Sx)["instructions"] == "x"
    assert summary.plan(Sx)["code"] == "needs-choice"                   # moved to a model, but asks first


def test_migration_a_project_turned_off_after_it_was_on_stays_off(Sx, fake):
    recording.save_settings(summary_engine="claude")
    consent.record_change(Sx, "call_summary", False, True, "app")
    consent.record_change(Sx, "call_summary", True, False, "app")      # the person turned this project off
    legacy_project_file(Sx, summary_engine="rules", instructions="", layout="auto")
    assert summary.memory_settings(Sx)["no_model"] is True
    assert summary.plan(Sx)["code"] == "project-off"
    # a project that was on stays on; one the person never touched is not set to no model
    legacy_project_file(Sx, summary_engine="claude", instructions="", layout="auto")
    assert summary.memory_settings(Sx)["no_model"] is False
    # the person's own later choice wins over the history
    summary.save_memory_settings(Sx, no_model=False)
    legacy_project_file(Sx, **{**json.loads((Path(Sx._resolved().data_dir) / "call-summary-settings.json").read_text())})
    assert summary.memory_settings(Sx)["no_model"] is False


def test_migration_a_person_who_turned_the_mac_wide_choice_back_off_stays_built_in(Sx, fake):
    recording.save_settings(summary_engine="rules")                    # turned off again ...
    legacy_project_file(Sx, summary_engine="claude", instructions="", layout="auto")   # ... after a project had it on
    w = summary.writer_state(Sx)
    assert w["provider"] is None and w["source"] == "turned-off" and w["label"] == "Built-in (no model)"
    assert summary.plan(Sx)["code"] == "built-in"
    summary.set_writer("claude-code", agreed=consent.disclosure_version("call_summary_app", "claude-code"))
    assert summary.writer_state(Sx)["source"] == "chosen"


def test_migration_calls_not_yet_filed_turned_off_on_purpose_stay_built_in_until_cleared(Sx, client, fake):
    agree()
    consent.record_change_mac("call_summary_unfiled", False, True, "app")
    consent.record_change_mac("call_summary_unfiled", True, False, "app")
    assert summary.unfiled_no_model() is True
    cid = invented_call()["id"]
    out = summary.generate_unfiled(Sx, cid)
    assert out["engine"] == "rules" and fake.prompts == [] and "not filed" in out["note"]
    r = client.get("/api/v1/calls/recording/settings").json()
    assert r["unfiled"]["no_model"] is True
    client.post("/api/v1/calls/recording/settings", json={"unfiled_no_model": False})
    assert summary.generate_unfiled(Sx, cid)["engine"] == "claude" and len(fake.prompts) == 1
    # a person who never touched it is not kept off
    assert summary.unfiled_no_model() is False


# ── item 2: one disclosure, once per provider, before the first transcript leaves ───────────

def test_nothing_is_sent_before_the_disclosure_and_the_call_says_so(Sx, client, fake):
    doc = filed_call(Sx)
    out = summary.generate(Sx, doc)
    assert fake.prompts == [] and out["engine"] == "rules" and out["stored"] is False
    assert out["note"] == "A written summary is ready to be made: choose who writes it."
    r = client.get("/api/v1/calls/summary", params={"id": doc}).json()
    w = r["writer"]
    assert w["choose"] is True and w["will_send"] is False and w["provider"] == "claude-code"
    assert r["note"] == summary.CHOOSE_LINE and r["view"]["note"] == summary.CHOOSE_LINE
    assert w["disclosure"]["text"] == consent.DISCLOSURE["call_summary_app"]["text"]
    assert "Anthropic" in w["disclosure"]["text"] and "your own Claude Code" in w["disclosure"]["text"]
    assert w["disclosure"]["version"] == consent.disclosure_version("call_summary_app", "claude-code")
    summary.after_recording(Sx, doc, Sx._active_name(), None)
    assert fake.prompts == [] and not summary._DAY


def test_continue_records_the_agreement_once_and_then_the_call_is_written(Sx, client, fake):
    doc = filed_call(Sx)
    bad = client.post("/api/v1/calls/recording/settings", json={"summary_writer": "claude-code"})
    assert bad.status_code == 400 and "disclosure" in bad.json()["error"]
    bad = client.post("/api/v1/calls/recording/settings", json={"summary_writer": "claude-code", "agreed": "stale-1"})
    assert bad.status_code == 400
    ver = consent.disclosure_version("call_summary_app", "claude-code")
    ok = client.post("/api/v1/calls/recording/settings", json={"summary_writer": "claude-code", "agreed": ver})
    assert ok.status_code == 200 and ok.json()["writer"]["agreed"] == ["claude-code"]
    row = consent.consent_state_mac("call_summary_app")["last_change"]
    assert row["state"] == "on" and row["provider"] in (None, "claude-code") and row["disclosure_version"] == ver
    out = summary.generate(Sx, doc)
    assert out["engine"] == "claude" and len(fake.prompts) == 1
    sent = consent.last_sent(Sx, "call_summary")                        # every send is in the egress log
    assert sent["calls"] == 1 and sent["provider"] == "claude-code" and sent["characters"] == len(fake.prompts[0])
    # the same provider again: no new disclosure, and no new agreement record
    n_rows = len(consent._mac_rows(consent.CONSENT, "call_summary_app"))
    summary.set_writer("claude-code")
    assert len(consent._mac_rows(consent.CONSENT, "call_summary_app")) == n_rows


def test_each_provider_has_its_own_disclosure_shown_once(Sx, client, fake):
    agree("claude-code")
    r = client.get("/api/v1/calls/recording/settings").json()
    assert r["disclosures"]["claude-code"]["needs_agreement"] is False
    cx = r["disclosures"]["codex"]
    assert cx["needs_agreement"] is True and "Codex" in cx["text"] and cx["text"] != r["disclosures"]["claude-code"]["text"]
    with pytest.raises(ValueError):
        summary.set_writer("codex")
    summary.set_writer("codex", agreed=cx["version"])
    summary.set_writer("claude-code")                                   # back to the first: not asked again
    summary.set_writer("codex")                                         # nor the second
    assert summary.agreed_providers() == {"claude-code", "codex"}


def test_the_model_on_this_mac_needs_no_disclosure_because_nothing_leaves(Sx, fake):
    fake.ready["local"] = True
    summary.set_writer("local")                                         # no `agreed`, nothing recorded
    assert consent._mac_rows(consent.CONSENT, "call_summary_app") == []
    assert providers.get("local").off_mac is False
    doc = filed_call(Sx)
    assert summary.generate(Sx, doc)["engine"] == "local" and len(fake.prompts) == 1


def test_a_call_not_yet_filed_follows_the_same_disclosure_and_is_recorded_on_the_mac(Sx, fake):
    cid = invented_call()["id"]
    out = summary.generate_unfiled(Sx, cid)
    assert fake.prompts == [] and out["note"] == summary.CHOOSE_LINE
    assert "choose who writes" in calllist.view_unfiled(Sx, cid)["note"]
    agree()
    out = summary.generate_unfiled(Sx, cid)
    assert out["engine"] == "claude" and len(fake.prompts) == 1
    assert consent.last_sent_mac("call_summary_unfiled")["calls"] == 1


def test_a_walled_project_is_written_like_any_other_as_reading_does(Sx, fake):
    # Reading has no rule of its own for a wall: a wall stops OTHER projects opening this one
    # (cards.may_open); the project's own calls go to the chosen provider like any project's
    from canongraph import cards
    agree()
    cards.set_share(Sx._active_name(), "off")
    doc = filed_call(Sx)
    assert summary.generate(Sx, doc)["engine"] == "claude" and len(fake.prompts) == 1


# ── item 3: never worse than before when the model cannot run ──────────────────────────────

def test_no_provider_ready_shows_the_built_in_summary_with_the_reason_and_try_again(Sx, client, fake):
    agree()
    fake.ready["claude-code"] = False
    doc = filed_call(Sx)
    out = summary.generate(Sx, doc)
    assert fake.prompts == [] and out["engine"] == "rules" and out["retry"] is True
    assert out["note"] == "Claude Code is not ready on this Mac (not signed in). The built-in summary is shown."
    r = client.get("/api/v1/calls/summary", params={"id": doc}).json()
    assert r["writer"]["retry"] is True and r["writer"]["code"] == "not-ready" and r["note"] == out["note"]
    assert r["view"]["action_items"] and r["view"]["kind"] == "rules"     # never worse than today
    fake.ready["claude-code"] = True                                     # Try again, once it is fixed
    again = summary.generate(Sx, doc)
    assert again["engine"] == "claude" and "not ready" not in (again.get("note") or "")


def test_no_provider_at_all_says_so(Sx, fake):
    fake.ready.update({k: False for k in fake.ready})
    out = summary.generate(Sx, filed_call(Sx))
    assert out["engine"] == "rules" and "No model is available" in out["note"] and out["retry"] is True


def test_the_daily_limit_a_timeout_and_an_invalid_reply_each_fall_back_with_one_sentence(Sx, fake, monkeypatch):
    agree()
    doc = filed_call(Sx)
    monkeypatch.setattr(summary, "DAILY_LIMIT", 0)
    out = summary.generate(Sx, doc)
    assert out["engine"] == "rules" and "limit of 0" in out["note"] and out["retry"] and fake.prompts == []
    monkeypatch.setattr(summary, "DAILY_LIMIT", 40)
    fake.raises = TimeoutError("timed out")
    out = summary.generate(Sx, doc)
    assert out["engine"] == "rules" and out["note"] == "Claude Code took too long to answer. The built-in summary is shown."
    fake.raises = None
    fake.reply = "no json here"
    n = len(fake.prompts)
    out = summary.generate(Sx, doc)
    assert out["note"] == "Claude Code did not give a usable summary. The built-in summary is shown." and len(fake.prompts) == n + 2
    assert summary.view(Sx, doc)["note"] == out["note"]                 # the call page shows it, stored with the call


def test_a_built_in_summary_gets_write_summary_and_a_written_one_is_not_rewritten_by_the_change(Sx, client, fake):
    doc = filed_call(Sx)
    summary.generate(Sx, doc, None, "rules")                            # a summary from before: the built-in one
    r = client.get("/api/v1/calls/summary", params={"id": doc}).json()
    assert r["engine"] == "rules" and r["writer"]["choose"] is True     # one click away: nothing was rewritten
    agree()
    r = client.get("/api/v1/calls/summary", params={"id": doc}).json()
    assert r["writer"]["will_send"] is True and r["engine"] == "rules"  # the page offers "Write summary"
    assert fake.prompts == []
    client.post("/api/v1/calls/summary", json={"id": doc})
    import time
    for _ in range(100):
        if fake.prompts:
            break
        time.sleep(0.05)
    for _ in range(100):
        got = client.get("/api/v1/calls/summary", params={"id": doc}).json()
        if not got["running"]:
            break
        time.sleep(0.05)
    assert got["engine"] == "claude"
    # a written summary is kept as it is when the person changes who writes
    summary.set_writer("rules")
    assert summary.get(Sx, doc)["engine"] == "claude" and len(fake.prompts) == 1
    summary.after_recording(Sx, doc, Sx._active_name(), None)
    assert len(fake.prompts) == 1


# ── item 4: the summary reads like meeting notes ────────────────────────────────────────────

def written(Sx, fake):
    agree()
    doc = filed_call(Sx)
    out = summary.generate(Sx, doc)
    assert out["engine"] == "claude", out
    return doc, out


def test_the_prompt_text_is_pinned():
    lines = [{"ts": "00:05", "speaker": HB, "text": "Good morning, shall we start?", "start_s": 5.0},
             {"ts": "00:40", "speaker": RF, "text": "I will send the draft by next Friday.", "start_s": 40.0}]
    prompt, cut = summary.build_prompt("Alder markup", lines, [{"at_s": 12, "text": "ask about the cap"}],
                                       "internal", "Keep it short.", None, "2026-03-04")
    assert cut is False
    assert prompt == (Path(__file__).parent / "data_cg279_prompt.txt").read_text()


def test_the_prompt_asks_for_the_notes_in_order_and_fences_the_data(Sx, fake):
    doc, _ = written(Sx, fake)
    p = fake.prompts[0]
    order = [p.index(k) for k in ("1. takeaways", "2. action_items", "3. figures", "4. context", "5. topics", "6. positions",
                                   "7. open_questions")]
    assert order == sorted(order)
    assert "The call took place on Wednesday 4 March 2026." in p
    assert p.index("<transcript>") > p.index('"open_questions"') and "</transcript>" in p
    assert "<title>\nServices agreement markup\n</title>" in p


def test_the_stored_summary_and_what_an_ai_app_is_served_are_in_the_order_of_meeting_notes(Sx, client, fake):
    doc, out = written(Sx, fake)
    keys = [k for k in out["summary"] if k in ("action_items", "context", "topics", "positions", "open_questions")]
    assert keys == ["action_items", "context", "topics", "positions", "open_questions"]
    got = client.get("/api/v1/calls/get", params={"id": doc}).json()
    notes = got["summary"]["notes"]
    heads = [notes.index(h) for h in ("Action items", "Context", "Choosing the term", "Positions agreed", "Open questions")]
    assert heads == sorted(heads)
    assert "**" not in notes                                            # plain text for an AI app
    for line in notes.splitlines():
        if line.startswith("- "):
            assert line.rstrip().endswith("]"), line                    # every item still cites its minute


def test_relative_dates_become_real_dates_with_the_day_of_the_week(Sx, fake):
    doc, out = written(Sx, fake)
    acts = {a["owner"] + a["text"][:6]: a for a in out["summary"]["action_items"]}
    by = {a["text"].split(" ")[0]: a for a in out["summary"]["action_items"]}
    assert by["Send"]["due"] == "Friday 13 March 2026" and by["Send"]["due_said"] == "next Friday"
    assert by["Send"]["due_date"] == "2026-03-13"                       # computed here: the model's own date (6 March) is not taken
    assert by["Check"]["due"] == "Thursday 5 March 2026" and by["Check"]["due_said"] == "tomorrow"
    assert by["Draft"]["due"] == "Friday 6 March 2026"
    assert by["Book"]["due"] == "Friday 20 March 2026"                  # a date said in full
    assert by["Collect"]["due"] is None
    assert len(out["summary"]["action_items"]) == 5 and len(acts) == 5
    v = summary.view(Sx, doc)
    assert [a["due"] for a in v["action_items"]][:2] == ["Friday 13 March 2026", "Thursday 5 March 2026"]


@pytest.mark.parametrize("phrase,said_on,want", [
    ("today", "2026-03-04", "2026-03-04"), ("tomorrow", "2026-03-04", "2026-03-05"),
    ("Friday", "2026-03-04", "2026-03-06"), ("by Wednesday", "2026-03-04", "2026-03-11"),
    ("this Friday", "2026-03-04", "2026-03-06"), ("this Monday", "2026-03-04", "2026-03-09"),
    ("next Monday", "2026-03-04", "2026-03-09"), ("next Friday", "2026-03-04", "2026-03-13"),
    ("next Friday", "2026-03-08", "2026-03-13"), ("end of the week", "2026-03-04", "2026-03-06"),
    ("end of the week", "2026-03-07", "2026-03-13"), ("end of next week", "2026-03-04", "2026-03-13"),
    ("in two weeks", "2026-03-04", "2026-03-18"), ("in 3 days", "2026-03-04", "2026-03-07"),
    ("end of the month", "2026-03-04", "2026-03-31"), ("EOD", "2026-03-04", "2026-03-04"),
])
def test_resolve_due(phrase, said_on, want):
    assert summary.resolve_due(phrase, said_on).isoformat() == want


def test_a_timing_that_is_not_a_known_form_is_kept_as_said_and_no_date_is_invented():
    assert summary.resolve_due("when legal is back", CALL_DAY) is None
    assert summary.resolve_due("next Friday", None) is None
    lines = [{"ts": "00:40", "start_s": 40.0, "speaker": HB, "text": "I will do it when legal is back."}]
    out, dropped = summary.validate({"action_items": [{"text": "Do it", "owner": HB, "due": "when legal is back",
                                                       "due_date": "2026-04-01", "ts": "00:40"}]}, lines, "t", "auto", CALL_DAY)
    assert out["action_items"][0]["due"] == "when legal is back" and "due_date" not in out["action_items"][0]


def test_the_rejected_position_is_not_listed_as_agreed_and_small_talk_is_absent(Sx, client, fake):
    doc, out = written(Sx, fake)
    pos = out["summary"]["positions"]
    assert [p["label"] for p in pos] == ["Term", "Liability cap", "Payment"]
    blob = json.dumps(pos).lower()
    assert "auto-renewal" not in blob and "five" not in blob
    notes = client.get("/api/v1/calls/get", params={"id": doc}).json()["summary"]["notes"]
    agreed = notes.split("Positions agreed")[1].split("Open questions")[0]
    assert "renewal" not in agreed
    assert "garden" not in notes.lower() and "rain" not in notes.lower() and "hedge" not in notes.lower()
    assert "Auto-renewal" in notes                                      # described where it belongs: in a topic
    assert [t["heading"] for t in out["summary"]["topics"]] == ["Choosing the term", "Liability and insurance", "Auto-renewal"]


def test_every_item_cites_a_real_minute_and_an_unsaid_owner_or_minute_is_dropped(Sx, fake):
    doc, out = written(Sx, fake)
    s = out["summary"]
    assert out["dropped_uncited"] == 1                                  # the task with a minute that is not in the call
    assert all(a["text"] != "Invent a task nobody said" for a in s["action_items"])
    real = {ts(sec) for sec, _w, _t in LINES}
    for sec in ("action_items", "context", "positions", "open_questions"):
        assert s[sec] and all(x["ts"] in real for x in s[sec])
    assert all(p["ts"] in real for t in s["topics"] for p in t["points"])
    lines = [{"ts": "00:40", "start_s": 40.0, "speaker": HB, "text": "I will send it."}]
    v, _ = summary.validate({"action_items": [{"text": "Send it", "owner": "Ivy Mossgrove", "ts": "00:40"}],
                             "positions": [{"label": "", "text": "x", "ts": "00:40"},
                                           {"label": "Term", "text": "no minute", "ts": None}]}, lines, "t", "auto")
    assert v["action_items"][0]["owner"] is None and v["positions"] == []


def test_a_summary_stored_in_the_old_shape_is_still_read(Sx):
    rec = {"doc_id": "d", "engine": "claude", "created_at": 1, "provider_label": "Claude Code", "summary": {
        "overview": [{"text": "They met.", "ts": "00:05", "speaker": HB}],
        "decisions": [{"text": "Keep the term.", "ts": "00:40", "speaker": RF}],
        "action_items": [{"text": "Send it", "owner": HB, "due": "Friday", "ts": "00:40"}],
        "figures": [{"measure": "Fees", "value": "10", "ts": "00:40", "speaker": RF}], "topics": [], "open_questions": []}}
    v = summary.view_of("d", "Old call", rec, "claude", {}, [], [{"speaker": HB, "ts": "00:05", "start_s": 5.0}])
    assert v["what"]["highlights"][0]["text"] == "They met." and v["context"] == [] and v["positions"] == []
    assert v["decisions"][0]["text"] == "Keep the term." and v["action_items"][0]["due"] == "Friday"
    assert "Action items" in summary.render_notes(rec["summary"])


def test_bold_is_kept_in_the_text_for_the_page_to_style_and_never_becomes_markup(Sx, fake):
    doc, out = written(Sx, fake)
    first = out["summary"]["action_items"][0]["text"]
    assert first == "Send the marked-up agreement to **Fernley Mill**"
    lines = [{"ts": "00:40", "start_s": 40.0, "speaker": HB, "text": "x"}]
    v, _ = summary.validate({"context": [{"text": "<script>alert(1)</script> **term**", "ts": "00:40"}]}, lines, "t", "auto")
    assert "<" not in v["context"][0]["text"] and "**term**" in v["context"][0]["text"]


# ── item 6: automatic ───────────────────────────────────────────────────────────────────────

import threading
import time


def settle(timeout=8.0):
    """Wait for the background writes to finish."""
    end = time.time() + timeout
    while time.time() < end:
        with summary._AUTO_LOCK:
            if not summary._WRITING:
                return
        time.sleep(0.02)
    raise AssertionError("a background write did not finish")


class Gate(Fake):
    """A provider that holds its answer until released: to see "Writing the summary..." in between."""

    def __init__(self):
        super().__init__()
        self.release, self.started = threading.Event(), threading.Event()

    def __call__(self, prompt, model, budget):
        self.started.set()
        self.release.wait(5)
        return super().__call__(prompt, model, budget)


@pytest.fixture()
def auto(fake):
    summary._GAVE_UP.clear()
    summary._KNOWN.clear()
    summary._WRITING.clear()
    summary._INFLIGHT.clear()
    yield fake


def test_6a_a_call_that_lands_is_written_at_once_in_the_background_and_shows_it_while_it_is(Sx, client, auto, monkeypatch):
    agree()
    gate = Gate()
    monkeypatch.setattr(summary, "CALLER", gate)
    cid = invented_call()["id"]                                          # an import, in no project
    assert gate.started.wait(5)
    rows = client.get("/api/v1/calls/all").json()["calls"]
    row = next(r for r in rows if r["job_id"] == cid)
    assert row["writing"] is True                                       # the row says it is being written
    page = client.get("/api/v1/calls/summary", params={"id": "@" + cid}).json()
    assert page["running"] is True                                      # the page polls, no reload
    gate.release.set()
    settle()
    page = client.get("/api/v1/calls/summary", params={"id": "@" + cid}).json()
    assert page["running"] is False and page["view"]["kind"] == "claude" and page["view"]["action_items"][0]["due"]
    assert len(gate.prompts) == 1
    rows = client.get("/api/v1/calls/all").json()["calls"]
    assert next(r for r in rows if r["job_id"] == cid)["writing"] is False


def test_6a_a_recording_that_ends_filed_is_written_at_once(Sx, auto):
    agree()
    doc = filed_call(Sx, quiet=False)                                    # the filing's after-steps wrote it
    settle()
    assert summary.stored(Sx, doc)["engine"] == "claude" and len(auto.prompts) == 1
    summary.after_recording(Sx, doc, Sx._active_name(), None)           # the recording's own call: nothing more
    settle()
    assert len(auto.prompts) == 1


def test_6a_an_import_filed_straight_into_a_project_is_written_too(Sx, auto):
    agree()
    out = invented_call(Sx._active_name())
    settle()
    doc = out["doc_id"]
    assert summary.stored(Sx, doc)["engine"] == "claude" and len(auto.prompts) == 1


def test_6b_filing_moves_the_written_summary_and_the_ticks_and_sends_nothing_new(Sx, auto):
    agree()
    cid = invented_call()["id"]
    settle()
    assert len(auto.prompts) == 1
    item = calllist.view_unfiled(Sx, cid)["action_items"][0]["id"]
    calllist.tick_unfiled(Sx, cid, item, True)
    with Sx._bind_profile("tidewater"):
        summary.save_memory_settings(Sx, no_model=True)                  # this project says no model
    doc = calllist.file_many(Sx, [cid], "tidewater")["results"][0]["doc_id"]
    settle()
    with Sx._bind_profile("tidewater"):
        rec = summary.stored(Sx, doc)
        assert rec["engine"] == "claude" and rec["summary"]["positions"]   # kept and shown, not reverted
        v = summary.view(Sx, doc)
        assert v["kind"] == "claude" and next(a for a in v["action_items"] if a["id"] == item)["done"] is True
    assert len(auto.prompts) == 1                                        # no second model call


def test_6b_a_call_filed_while_only_built_in_is_written_in_the_project_after_filing(Sx, auto):
    cid = invented_call()["id"]                                          # nothing agreed yet: built-in
    assert auto.prompts == []
    agree()
    doc = calllist.file_many(Sx, [cid], Sx._active_name())["results"][0]["doc_id"]
    settle()
    assert summary.stored(Sx, doc)["engine"] == "claude" and len(auto.prompts) == 1


def _three_old_calls():
    ids = []
    for i, day in enumerate(("2026-02-02", "2026-02-09", "2026-02-16")):
        ids.append(invented_call(title=f"Alder review {i}", started=day + "T09:00:00Z")["id"])
    return ids                                                           # oldest first


def test_6c_the_catch_up_writes_older_calls_newest_first_one_at_a_time_and_stops_at_the_limit(Sx, auto, monkeypatch):
    old, mid, new = _three_old_calls()
    assert auto.prompts == []
    agree()
    monkeypatch.setattr(summary, "DAILY_LIMIT", 2)
    monkeypatch.setattr(summary, "FRESH_RESERVE", 0)                     # (cg284: the catch-up's reserve is its own test)
    assert summary.queue_state(Sx)["waiting"] == 3
    first = summary.catchup_once(Sx)
    assert first["did"] == "written" and first["call"] == "@" + new      # newest first
    assert summary.stored_unfiled(new) and not summary.stored_unfiled(mid)   # one at a time
    assert summary.queue_state(Sx)["waiting"] == 2
    assert summary.catchup_once(Sx)["call"] == "@" + mid
    stop = summary.catchup_once(Sx)                                      # the day's allowance is spent: quiet
    assert stop == {"did": None, "reason": "limit"} and len(auto.prompts) == 2
    assert not summary.stored_unfiled(old)


def test_6c_never_during_a_recording_an_import_or_low_memory_and_the_person_can_pause(Sx, client, auto, monkeypatch):
    from canongraph import sysmem
    from canongraph.calls import jobs
    _three_old_calls()
    agree()
    with monkeypatch.context() as m:
        m.setattr(recording, "call_in_progress", lambda *a, **k: True)
        assert summary.catchup_once(Sx)["reason"] == "recording"
    with jobs._LOCK:
        jobs._JOBS["f" * 12] = {"id": "f" * 12, "state": "transcribing", "created_at": time.time()}
    assert summary.catchup_once(Sx)["reason"] in ("recording", "importing")   # a transcribing job counts as a call in progress
    with jobs._LOCK:
        jobs._JOBS.pop("f" * 12)
    with monkeypatch.context() as m:
        m.setattr(sysmem, "pressure", lambda *a, **k: "critical")
        m.setattr(sysmem, "available_bytes", lambda *a, **k: 1 << 30)      # really short, not only old swap
        assert summary.catchup_once(Sx)["reason"] == "memory"
    assert auto.prompts == []
    q = client.get("/api/v1/calls/all").json()["summary_queue"]
    assert q["waiting"] == 3 and q["paused"] is False
    r = client.post("/api/v1/calls/recording/settings", json={"summary_catchup_paused": True})
    assert r.status_code == 200 and client.get("/api/v1/calls/all").json()["summary_queue"]["paused"] is True
    assert summary.catchup_once(Sx)["reason"] == "paused" and auto.prompts == []
    client.post("/api/v1/calls/recording/settings", json={"summary_catchup_paused": False})
    assert summary.catchup_once(Sx)["did"] == "written"


def test_6c_a_call_of_the_open_project_with_only_the_built_in_summary_is_caught_up_too(Sx, auto):
    cid = invented_call()["id"]
    doc = calllist.file_many(Sx, [cid], Sx._active_name())["results"][0]["doc_id"]      # built-in: nothing agreed
    summary.generate(Sx, doc, None, "rules")
    agree()
    assert summary.queue_state(Sx)["waiting"] == 1
    assert summary.catchup_once(Sx)["did"] == "written" and summary.stored(Sx, doc)["engine"] == "claude"
    assert summary.queue_state(Sx)["waiting"] == 0


def test_6d_before_the_disclosure_nothing_is_sent_by_any_automatic_path(Sx, client, auto):
    cid = invented_call()["id"]
    doc = calllist.file_many(Sx, [cid], Sx._active_name())["results"][0]["doc_id"]
    summary.after_recording(Sx, doc, Sx._active_name(), None)
    summary.after_unfiled_recording(Sx, cid)
    settle()
    assert summary.catchup_once(Sx)["did"] is None and summary.queue_state(Sx)["waiting"] == 0
    assert auto.prompts == [] and not summary._DAY
    page = client.get("/api/v1/calls/summary", params={"id": doc}).json()
    assert page["note"] == summary.CHOOSE_LINE and page["running"] is False
    # built-in chosen on purpose, and a project with no model: also nothing, and nothing waits
    summary.set_writer("rules")
    assert summary.catchup_once(Sx)["did"] is None and auto.prompts == []


def _boom(auto):
    auto.raises = TimeoutError("timed out")


def test_6e_a_failed_attempt_is_retried_twice_with_a_growing_wait_then_left_with_try_again(Sx, auto):
    agree()
    doc = filed_call(Sx)
    _boom(auto)
    text = summary._call_text(Sx, doc)[0]
    h = summary.source_hash(text)
    scope = Sx._active_name()
    assert summary.auto_write(Sx, doc) == "failed" and len(auto.prompts) == 1
    a1 = summary.read_attempts(scope, h)
    assert a1["n"] == 1 and 50 <= a1["next_at"] - time.time() <= 61      # the first wait: about a minute
    assert summary.auto_write(Sx, doc) == "waiting" and len(auto.prompts) == 1     # not before its turn
    summary._write_attempts(scope, h, 1, 0)
    assert summary.auto_write(Sx, doc) == "failed" and len(auto.prompts) == 2
    a2 = summary.read_attempts(scope, h)
    assert a2["n"] == 2 and 250 <= a2["next_at"] - time.time() <= 301    # a longer one: about five minutes
    summary._write_attempts(scope, h, 2, 0)
    assert summary.auto_write(Sx, doc) == "failed" and len(auto.prompts) == 3
    summary._write_attempts(scope, h, 3, 0)
    assert summary.auto_write(Sx, doc) == "gave-up" and len(auto.prompts) == 3     # never a loop
    rec = summary.stored(Sx, doc)
    assert rec["engine"] == "rules" and "took too long" in rec["note"] and rec["retry"] is True
    assert summary.catchup_once(Sx)["did"] is None and len(auto.prompts) == 3
    assert summary.queue_state(Sx)["waiting"] == 0                       # not counted as waiting
    auto.raises = None                                                   # "Try again": the person's own, a fresh start
    again = summary.generate(Sx, doc)
    assert again["engine"] == "claude" and len(auto.prompts) == 4


def test_6f_a_summary_is_never_written_twice_for_the_same_transcript(Sx, client, auto, monkeypatch):
    agree()
    doc = filed_call(Sx, quiet=False)
    settle()
    assert len(auto.prompts) == 1
    # a re-open, a second look by the catch-up, the recording's own hook, a second engine's call
    for _ in range(3):
        assert summary.auto_write(Sx, doc) == "have"
        summary.after_recording(Sx, doc, Sx._active_name(), None)
        assert summary.catchup_once(Sx)["did"] is None
        client.get("/api/v1/calls/summary", params={"id": doc})
    settle()
    assert len(auto.prompts) == 1
    # only the person's own "Write it again" makes another
    summary.generate(Sx, doc)
    assert len(auto.prompts) == 2


def test_6f_two_writers_at_once_make_one_provider_call(Sx, auto, monkeypatch):
    agree()
    cid = invented_call()["id"]
    settle()
    # a fresh call nobody has written yet, with a provider that holds its answer
    cid = invented_call(title="Alder second", started="2026-02-23T09:00:00Z")["id"]
    settle()
    assert len(auto.prompts) == 2
    gate = Gate()
    monkeypatch.setattr(summary, "CALLER", gate)
    new = invented_call(title="Alder third", started="2026-03-02T09:00:00Z")
    assert gate.started.wait(5)
    # the import's own write is in flight: a second writer (the catch-up, another thread) gets "busy"
    assert summary.auto_write(Sx, "@" + new["id"], None, new["id"]) == "busy"
    gate.release.set()
    settle()
    assert len(gate.prompts) == 1


def test_6f_another_engine_holding_the_transcript_blocks_us_until_its_claim_lapses(Sx, auto):
    agree()
    old = invented_call(title="Alder fourth", started="2026-01-12T09:00:00Z")
    settle()
    # forget what was written, as for a call whose write was cut off by a restart
    kept = summary._unfiled_path(old["id"])
    kept.unlink()
    text = calllist._unfiled_doc(old["id"])[2].text or ""
    h = summary.source_hash(text)
    lock = summary._auto_dir() / f"{h}.lock"
    lock.write_text("")                                                  # the other engine's claim, fresh
    n = len(auto.prompts)
    assert summary.auto_write(Sx, "@" + old["id"], None, old["id"]) == "busy" and len(auto.prompts) == n
    import os
    stale = time.time() - summary.LOCK_STALE_S - 5
    os.utime(lock, (stale, stale))                                       # that engine died: its claim lapses
    summary._write_attempts("@", h, 1, 0)                                # and its cut-off attempt counts
    assert summary.auto_write(Sx, "@" + old["id"], None, old["id"]) == "written" and len(auto.prompts) == n + 1
    assert summary.read_attempts("@", h)["n"] == 0                       # cleared by the success
