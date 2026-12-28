"""cg182 - a Reading run can be stopped, pauses by itself when a call is recorded, and a day's
limit can be counted in calls. The caller is always a stub; the documents are invented."""
import time
from datetime import datetime, timedelta, timezone

import pytest

from canongraph import reading as RD
from tests.test_reading import S  # noqa: F401 - the shared memory fixture
from tests.test_reading_robust import Stub, big, use, cards_in_log  # noqa: F401


@pytest.fixture(autouse=True)
def clean(monkeypatch):
    RD._STOP_REQ.clear()
    RD._STATE.update(running=False, stopping=False)
    RD._WATCH.clear()
    RD._CUR.clear()
    monkeypatch.setattr(RD, "_call_in_progress", lambda: False)
    yield
    RD._STOP_REQ.clear()
    RD._WATCH.clear()


class Acting(Stub):
    """A stub that does something once a given call has been answered."""

    def __init__(self, at, act, **kw):
        super().__init__(**kw)
        self.at, self.act = at, act

    def __call__(self, prompt, model, budget):
        out = super().__call__(prompt, model, budget)
        if self.n == self.at:
            self.act()
        return out


def six_calls(big):
    """A project that takes well over 2 calls: one card call per document on the cards route."""
    assert len(RD.documents(big)) >= 6


def test_a_stop_between_call_2_and_3_makes_exactly_2_calls_and_keeps_them(big, monkeypatch):
    six_calls(big)
    stub = use(monkeypatch, Acting(2, lambda: RD.stop(big)))
    full = Stub()
    rep = RD.run(big)
    assert stub.n == 2
    assert rep["outcome"] == "stopped"
    rec = RD.latest(big)
    assert rec["outcome"] == "stopped" and rec["calls"] == 2 and rec["attempts"] == 2
    assert len(cards_in_log(big)) == 2                       # what the two calls found is kept
    assert "stopped by you." in RD.progress_line(rec)
    assert RD.progress_line(rec).endswith("It carries on when you press Read now or add documents.")
    assert RD.status(big)["running"] is False and RD.status(big)["stopping"] is False
    assert full.n == 0


def test_status_says_stopping_between_the_request_and_the_end(big, monkeypatch):
    seen = {}

    def act():
        seen["before"] = RD.status(big)["stopping"]
        RD.stop(big)
        seen["after"] = RD.status(big)
    use(monkeypatch, Acting(1, act))
    RD.run(big)
    assert seen["before"] is False
    assert seen["after"]["stopping"] is True and seen["after"]["running"] is True
    assert RD.status(big)["stopping"] is False


def test_a_stop_with_no_run_going_changes_nothing(big):
    out = RD.stop(big)
    assert out["stopped"] is False and out["reason"]
    assert not RD._STOP_REQ.is_set() and RD._STATE.get("stopping") in (None, False)


def test_the_flag_does_not_leak_into_the_next_run(big, monkeypatch):
    use(monkeypatch, Acting(1, lambda: RD.stop(big)))
    assert RD.run(big)["outcome"] == "stopped"
    assert not RD._STOP_REQ.is_set()
    stub = use(monkeypatch, Stub())
    rep = RD.run(big, force=True)
    assert rep["outcome"] == "finished" and stub.n > 2


def test_a_stop_before_the_first_call_still_leaves_a_record(big, monkeypatch):
    def caller(*a):
        raise AssertionError("no call may be made")
    monkeypatch.setattr(RD, "CALLER", caller)
    orig = RD._Spend.call

    def call_after_stop(self, *a, **k):
        RD.stop(big)
        return orig(self, *a, **k)
    monkeypatch.setattr(RD._Spend, "call", call_after_stop)
    rep = RD.run(big)
    assert rep["outcome"] == "stopped"
    rec = RD.latest(big)
    assert rec["outcome"] == "stopped" and rec["calls"] == 0 and rec["held"]


def _due_at(S, t):
    return bool(RD.due(S, now=t) or RD.due(S, now=t + RD.QUIET_S + 1))


def test_after_a_stop_nothing_starts_by_itself_across_a_restart_until_documents_change(big, monkeypatch, tmp_path):
    RD.save_settings(big, auto=True)
    use(monkeypatch, Acting(1, lambda: RD.stop(big)))
    RD.run(big)
    t = time.time()
    for i in range(3):                                          # polls, minutes and hours apart
        t += 3 * RD.QUIET_S
        assert _due_at(big, t) is False, i
        RD._WATCH.update(sig=None, read_sig=None)               # the log moved again
    # an engine restart: every piece of module state is gone
    RD._WATCH.clear()
    RD._CUR.clear()
    RD._STATE.clear()
    RD._STATE["running"] = False
    t += 7 * 3600
    assert _due_at(big, t) is False
    # the set of documents changes: due again
    p = tmp_path / "new.txt"
    p.write_text("A note about the Larch depot and its opening hours. " * 8)
    big.ingest_file(str(p))
    RD._CUR.clear()
    RD._WATCH.clear()
    t += 3 * RD.QUIET_S
    assert _due_at(big, t) is True


def test_after_a_stop_a_forced_run_goes_ahead_and_lifts_the_hold(big, monkeypatch):
    RD.save_settings(big, auto=True)
    use(monkeypatch, Acting(1, lambda: RD.stop(big)))
    RD.run(big)
    assert RD._held_by_stop(big) is True
    stub = use(monkeypatch, Stub())
    assert RD.run(big, force=True)["outcome"] == "finished" and stub.n > 1
    assert RD._held_by_stop(big) is False


# ── pause for a call ──────────────────────────────────────────────────────────────────────

def test_an_automatic_run_pauses_when_a_call_starts_after_the_first_call(big, monkeypatch):
    live = {"on": False}
    monkeypatch.setattr(RD, "_call_in_progress", lambda: live["on"])
    stub = use(monkeypatch, Acting(1, lambda: live.update(on=True)))
    rep = RD.run(big)
    assert stub.n == 1
    assert rep["outcome"] == "paused"
    rec = RD.latest(big)
    assert rec["outcome"] == "paused" and rec["calls"] == 1
    assert RD.progress_line(rec).endswith("paused while a call is recorded. It carries on afterwards.") \
        or "paused while a call is recorded." in RD.progress_line(rec)
    assert "outcome" in rec and rec["outcome"] not in RD._BAD
    assert RD._backing_off(big, time.time() + 1) is False


def test_a_run_started_with_read_now_is_not_paused_by_a_call(big, monkeypatch):
    monkeypatch.setattr(RD, "_call_in_progress", lambda: True)
    stub = use(monkeypatch, Stub())
    rep = RD.run(big, force=True)
    assert rep["outcome"] == "finished" and stub.n > 1


def test_after_a_pause_the_read_is_due_again_once_the_call_is_over(big, monkeypatch):
    RD.save_settings(big, auto=True)
    live = {"on": False}
    monkeypatch.setattr(RD, "_call_in_progress", lambda: live["on"])
    use(monkeypatch, Acting(1, lambda: live.update(on=True)))
    t = time.time()
    assert _due_at(big, t) is True
    RD.run(big)
    assert RD.latest(big)["outcome"] == "paused"
    t += 3 * RD.QUIET_S
    assert _due_at(big, t) is False                              # the call is still on
    live["on"] = False
    t += 3 * RD.QUIET_S
    assert _due_at(big, t) is True                               # over, and the quiet time has passed


def test_a_pause_before_the_first_call_leaves_the_read_due(big, monkeypatch):
    RD.save_settings(big, auto=True)
    live = {"on": False}
    monkeypatch.setattr(RD, "_call_in_progress", lambda: live["on"])
    monkeypatch.setattr(RD, "CALLER", lambda *a: (_ for _ in ()).throw(AssertionError("no call")))
    t = time.time()
    assert _due_at(big, t) is True
    live["on"] = True                                            # a call starts as the run begins
    assert RD.run(big)["outcome"] == "paused"
    live["on"] = False
    t += 3 * RD.QUIET_S
    assert _due_at(big, t) is True


def test_a_call_check_that_raises_does_not_stop_a_run(big, monkeypatch):
    from canongraph.calls import recording

    def boom(*a, **k):
        raise RuntimeError("the calls folder is unreadable")
    monkeypatch.undo()                  # the real `_call_in_progress` over a raising check
    monkeypatch.setattr(recording, "call_in_progress", boom)
    stub = use(monkeypatch, Stub())
    assert RD._call_in_progress() is False
    assert RD.run(big)["outcome"] == "finished" and stub.n > 1


# ── a day's limit in calls ────────────────────────────────────────────────────────────────

def _seed_today(S, calls, days_ago=0):
    from canongraph.autonomy.engine import append_log_only
    at = (datetime.now(timezone.utc) - timedelta(days=days_ago)).isoformat(timespec="seconds")
    append_log_only(S, [{"kind": RD.RECORDED, "actor": "reading", "payload": {
        "run_id": f"rd:seed{days_ago}{calls}", "at": at, "docs": {}, "relations": [], "conflicts": [],
        "map_only": True, "calls": calls, "outcome": "budget", "cost_usd": 0.0}}])


def test_no_daily_calls_limit_changes_nothing(big, monkeypatch):
    assert RD.settings(big)["daily_calls"] is None
    _seed_today(big, 500)
    stub = use(monkeypatch, Stub())
    assert RD.run(big)["outcome"] == "finished" and stub.n > 3


def test_a_daily_limit_of_3_with_2_calls_today_allows_exactly_one_more(big, monkeypatch):
    RD.save_settings(big, daily_calls=3)
    _seed_today(big, 2)
    assert RD.status(big)["calls_today"] == 2
    stub = use(monkeypatch, Stub())
    rep = RD.run(big)
    assert stub.n == 1
    assert rep["outcome"] == "budget"
    rec = RD.latest(big)
    assert rec["outcome"] == "budget" and rec["calls"] == 1
    assert "stopped at today's limit of 3 calls." in RD.progress_line(rec)
    assert "this run's limit" not in RD.progress_line(rec)
    assert RD.status(big)["calls_today"] == 3


def test_due_does_not_start_a_run_at_the_days_limit_and_still_does_tomorrow(big, monkeypatch):
    RD.save_settings(big, auto=True, daily_calls=2)
    _seed_today(big, 2)
    t = time.time()
    assert _due_at(big, t) is False
    RD.save_settings(big, daily_calls=None)
    t += 3 * RD.QUIET_S
    assert _due_at(big, t) is True                               # nothing was marked as read


def test_calls_today_counts_only_today(big):
    _seed_today(big, 5)
    _seed_today(big, 7, days_ago=1)
    _seed_today(big, 9, days_ago=3)
    assert RD.status(big)["calls_today"] == 5


@pytest.mark.parametrize("bad", [0, -1, 100001, 1.5, True, "3"])
def test_the_daily_calls_setting_is_a_whole_number_or_null(big, bad):
    with pytest.raises(ValueError):
        RD.save_settings(big, daily_calls=bad)
    RD.save_settings(big, daily_calls=40)
    assert RD.settings(big)["daily_calls"] == 40
    RD.save_settings(big, daily_calls=None)
    assert RD.settings(big)["daily_calls"] is None


def test_the_stop_route_with_no_run_and_with_a_run(big, monkeypatch):
    from starlette.testclient import TestClient
    import canongraph.server as Srv
    c = TestClient(Srv.build_rest_app())
    r = c.post("/v1/reading/stop")
    assert r.status_code == 200 and r.json()["stopped"] is False and r.json()["reason"]
    assert not RD._STOP_REQ.is_set()
    use(monkeypatch, Acting(1, lambda: seen.update(c.post("/v1/reading/stop").json())))
    seen = {}
    assert RD.run(big)["outcome"] == "stopped" and seen == {"stopped": True}


def test_a_settings_post_sets_and_clears_the_days_limit(big):
    from starlette.testclient import TestClient
    import canongraph.server as Srv
    c = TestClient(Srv.build_rest_app())
    assert c.post("/v1/reading/settings", json={"daily_calls": 25}).json()["settings"]["daily_calls"] == 25
    assert c.post("/v1/reading/settings", json={"daily_calls": None}).json()["settings"]["daily_calls"] is None
    assert "calls_today" in c.get("/v1/reading/settings").json()
