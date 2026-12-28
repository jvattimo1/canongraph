"""cg284 - two follow-ups from the cg280 review of automatic call summaries. Every name is invented
(plants and trees); the provider is a fake one: nothing is sent anywhere.
1. An agreement given before cg279 (for one project, or for calls not yet filed) is not read as
   agreement for every project: the one disclosure is seen once and "Continue" is clicked.
2. Fresh calls keep a reserve of the daily limit; one transcript is asked at most 3 times."""
import json
from pathlib import Path

import pytest

from canongraph import consent
from canongraph.calls import calllist, recording, summary
from tests.test_cg154_calls_to_sort import S  # noqa: F401
from tests.test_cg211_call_list import Sx  # noqa: F401
from tests.test_cg279_summaries_on import (  # noqa: F401
    Fake, REPLY, agree, auto, client, fake, filed_call, invented_call, legacy_project_file, settle)
from tests._calm_memory import calm_memory  # noqa: F401  (cg292: memory pressure reads "ok", not this Mac's)


def _before_one_project_ticked(Sx):
    """Settings from before cg279: the Mac-wide provider chosen, one project ticked with it."""
    recording.save_settings(summary_engine="claude")
    legacy_project_file(Sx, summary_engine="claude", instructions="", layout="auto")
    consent.record_change(Sx, "call_summary", False, True, "app")


def _before_unfiled_switch_on(Sx):
    """Settings from before cg279: the Mac-wide provider chosen, the switch for calls not yet filed on."""
    recording.save_settings(summary_engine="claude")
    consent.record_change_mac("call_summary_unfiled", False, True, "app")


def _wait_buttons(timeout=8.0):
    """The page's button writes in its own background thread: wait for it before the next step."""
    import time
    from canongraph.calls import rest
    end = time.time() + timeout
    while rest._SUMMARIZING and time.time() < end:
        time.sleep(0.02)
    settle()


def _every_path(Sx, client):
    """Every way a transcript could be sent, each tried once; returns nothing, the fake counts."""
    cid = invented_call(title="Alder markup")["id"]                      # import (unfiled)
    doc = calllist.file_many(Sx, [cid], Sx._active_name())["results"][0]["doc_id"]   # filing
    cid2 = invented_call(title="Birch markup", started="2026-03-05T10:00:00Z")["id"]  # a second, unfiled
    settle()
    summary.after_recording(Sx, doc, Sx._active_name(), None)           # end of a recording
    summary.after_unfiled_recording(Sx, cid2)
    settle()
    summary.catchup_once(Sx)                                             # the catch-up
    summary.auto_write(Sx, doc)
    summary.auto_write(Sx, "@" + cid2, None, cid2)
    client.post("/api/v1/calls/summary", json={"id": doc})               # the page's buttons
    _wait_buttons()
    client.post("/api/v1/calls/summary", json={"id": "@" + cid2})
    _wait_buttons()
    summary.generate(Sx, doc)
    summary.generate_unfiled(Sx, cid2)
    summary._INFLIGHT.clear()                                            # a second engine: same files, empty memory
    summary._DAY.clear()
    summary.catchup_once(Sx)
    settle()
    return doc, cid2


@pytest.mark.parametrize("before", [_before_one_project_ticked, _before_unfiled_switch_on])
def test_an_agreement_given_before_cg279_sends_nothing_until_continue_then_everything_is_automatic(
        Sx, client, auto, before):
    before(Sx)
    assert summary.agreed_providers() == set()                           # the old click is not an agreement
    pl = summary.plan(Sx)
    assert pl["provider"] == "claude-code" and pl["code"] == "needs-choice" and pl["will_send"] is False
    assert pl["disclosure"]["version"] == consent.disclosure_version("call_summary_app", "claude-code")
    doc, cid2 = _every_path(Sx, client)
    assert auto.prompts == [] and not summary._DAY                       # zero sends on every path
    # the disclosure is where the person meets it: on the call's summary and in Settings
    page = client.get("/api/v1/calls/summary", params={"id": doc}).json()
    assert page["writer"]["choose"] is True and page["writer"]["disclosure"]["text"]
    st = client.get("/api/v1/calls/recording/settings").json()
    assert st["disclosures"]["claude-code"]["needs_agreement"] is True
    # one click on "Continue" ...
    ver = consent.disclosure_version("call_summary_app", "claude-code")
    ok = client.post("/api/v1/calls/recording/settings", json={"summary_writer": "claude-code", "agreed": ver})
    assert ok.status_code == 200
    # ... and from then on it is automatic
    summary.after_recording(Sx, doc, Sx._active_name(), None)
    summary.after_unfiled_recording(Sx, cid2)
    settle()
    assert len(auto.prompts) == 2


def test_an_agreement_given_after_the_upgrade_still_counts_after_a_restart_and_in_a_second_engine(Sx, client, auto):
    agree()
    assert summary.agreed_providers() == {"claude-code"}
    for _ in range(2):                                                   # a restart, then a second engine
        summary._DAY.clear()
        summary._INFLIGHT.clear()
        summary._KNOWN.clear()
        assert summary.agreed_providers() == {"claude-code"}
        assert summary.plan(Sx)["will_send"] is True and summary.plan(Sx, unfiled=True)["will_send"] is True
    cid = invented_call()["id"]
    settle()
    assert len(auto.prompts) == 1


def test_a_project_turned_off_before_stays_off_after_continue_and_the_unfiled_switch_stays_built_in(Sx, client, auto):
    recording.save_settings(summary_engine="claude")
    consent.record_change(Sx, "call_summary", False, True, "app")
    consent.record_change(Sx, "call_summary", True, False, "app")        # this project turned off on purpose
    legacy_project_file(Sx, summary_engine="rules", instructions="", layout="auto")
    consent.record_change_mac("call_summary_unfiled", False, True, "app")
    consent.record_change_mac("call_summary_unfiled", True, False, "app")  # calls not yet filed turned off
    assert summary.agreed_providers() == set()
    agree()                                                              # the one click
    assert summary.plan(Sx)["code"] == "project-off"
    assert summary.plan(Sx, unfiled=True)["code"] == "project-off"
    _every_path(Sx, client)
    assert auto.prompts == []


# ── item 2: a reserve for fresh calls; a transcript is asked at most three times ───────────────

def _spend_today(n):
    import time
    got, added = summary._shared_count(time.strftime("%Y-%m-%d"), n)
    assert added and got >= n


def test_the_catch_up_stops_at_limit_minus_the_reserve_and_fresh_calls_and_the_button_keep_the_rest(Sx, client, auto):
    assert summary.DAILY_LIMIT == 40 and summary.FRESH_RESERVE == 10 and summary.catchup_limit() == 30
    old = invented_call(title="Cedar sync", started="2026-03-01T10:00:00Z")["id"]   # an older call, built-in only
    assert auto.prompts == []
    agree()                                                              # "Continue": nothing was sent before
    _spend_today(30)                                                     # the catch-up's 30 are used
    summary._DAY.clear()                                                 # a restart / a second engine: the count is on disk
    assert summary.catchup_once(Sx) == {"did": None, "reason": "limit"} and auto.prompts == []
    assert summary.auto_write(Sx, "@" + old, None, old, catchup=True) == "limit" and auto.prompts == []
    fresh = invented_call(title="Elm sync", started="2026-03-06T10:00:00Z")["id"]   # recorded or imported today
    settle()
    assert len(auto.prompts) == 1                                        # a fresh call is still written
    doc = filed_call(Sx)                                                 # (this clears the fake's record and the day's memory)
    n = len(auto.prompts)
    assert summary.generate(Sx, doc)["engine"] == "claude"               # and so is the person's own button
    assert len(auto.prompts) == n + 1
    got, _ = summary._shared_count(__import__("time").strftime("%Y-%m-%d"))
    _spend_today(39 - got)                                               # 39 of 40 spent (filed_call reset the file)
    assert summary.limit_reached() is False                              # ... the fresh path still has room
    _spend_today(1)
    assert summary.limit_reached() is True                               # ... and then the whole limit is spent


def test_the_catch_up_may_spend_exactly_its_thirty_across_engines(Sx, auto):
    first = invented_call(title="Fir sync", started="2026-03-01T10:00:00Z")["id"]   # two older calls, built-in only
    second = invented_call(title="Gorse sync", started="2026-02-20T10:00:00Z")["id"]
    assert auto.prompts == []
    agree()
    _spend_today(29)
    assert summary.catchup_once(Sx)["did"] == "written" and len(auto.prompts) == 1     # the 30th
    summary._DAY.clear()                                                 # a second engine: the count is on disk
    summary._INFLIGHT.clear()
    assert summary.catchup_once(Sx) == {"did": None, "reason": "limit"} and len(auto.prompts) == 1
    assert summary.queue_state(Sx)["waiting"] == 1 and not summary.stored_unfiled(second)


def test_an_unreadable_reply_is_asked_three_times_in_all_not_six(Sx, auto):
    agree()
    doc = filed_call(Sx)
    auto.reply = "this is not the JSON asked for"
    h = summary.source_hash(summary._call_text(Sx, doc)[0])
    scope = Sx._active_name()
    outs = []
    for _ in range(5):
        summary._write_attempts(scope, h, summary.read_attempts(scope, h)["n"], 0)   # the wait has passed
        outs.append(summary.auto_write(Sx, doc))
    assert len(auto.prompts) == 3                                        # counted in asks, not attempts
    assert outs[0] == "failed" and outs[-1] == "gave-up"
    assert summary.read_attempts(scope, h)["asks"] == 3
    assert summary.catchup_once(Sx)["did"] is None and len(auto.prompts) == 3
    assert summary.queue_state(Sx)["waiting"] == 0
    # "Try again" is the person's own: a fresh start
    auto.reply = json.dumps(REPLY)
    assert summary.generate(Sx, doc)["engine"] == "claude" and len(auto.prompts) == 4


def test_the_asks_are_kept_on_disk_so_a_restart_does_not_ask_again(Sx, auto):
    agree()
    doc = filed_call(Sx)
    auto.reply = "not json"
    h = summary.source_hash(summary._call_text(Sx, doc)[0])
    scope = Sx._active_name()
    summary._write_attempts(scope, h, 0, 0)
    summary._count_ask(scope, h)
    summary._count_ask(scope, h)                                         # two asks already made (this or another engine)
    summary.auto_write(Sx, doc)
    assert len(auto.prompts) == 1                                        # only one ask is left for this transcript
    summary._INFLIGHT.clear()
    summary._write_attempts(scope, h, 1, 0)
    assert summary.auto_write(Sx, doc) == "gave-up" and len(auto.prompts) == 1
