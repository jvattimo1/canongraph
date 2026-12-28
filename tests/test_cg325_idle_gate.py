"""cg325: one pacing rule for the app's own background passes (`canongraph/idle.py`). Invented data, no model."""
import pytest

from canongraph import idle
from canongraph.calls import recheck as RC, summary


class Clock:
    def __init__(self):
        self.t = 1000.0

    def __call__(self):
        return self.t


@pytest.fixture(autouse=True)
def gate(monkeypatch):
    idle._reset()
    clock = Clock()
    monkeypatch.setattr(idle, "_now", clock)
    monkeypatch.setattr(idle, "busy_reason", lambda *a, **k: None)
    monkeypatch.delenv("CG_IDLE_GAP_S", raising=False)
    yield clock
    idle._reset()


def test_two_due_at_once_one_runs_the_other_waits_then_runs_after_the_gap(gate):
    a = idle.turn("reading")
    assert a is not None
    assert idle.turn("rereading") is None
    r = idle.refusal("rereading")
    assert r["code"] == "held" and r["holder"] == "reading" and "Reading" in r["note"]
    a.release()
    assert idle.turn("rereading") is None                      # just ended: the gap
    assert idle.refusal("rereading")["code"] == "gap"
    gate.t += idle.gap_s() + 1
    b = idle.turn("rereading")
    assert b is not None and idle.refusal("rereading") is None
    b.release()


def test_the_gap_follows_CG_IDLE_GAP_S(gate, monkeypatch):
    monkeypatch.setenv("CG_IDLE_GAP_S", "5")
    idle.turn("reading").release()
    gate.t += 4
    assert idle.turn("overview") is None
    gate.t += 2
    assert idle.turn("overview") is not None


def test_the_same_pass_going_on_is_not_held_by_the_gap(gate):
    idle.turn("summaries").release()
    t = idle.turn("summaries")
    assert t is not None
    t.release()


def test_precedence_when_several_are_due(gate):
    holder = idle.turn("summaries")
    backwards = ("recheck", "recallcheck", "rereading", "overview", "reading")
    for name in backwards:
        assert idle.turn(name) is None                        # all due, all waiting
    holder.release()
    gate.t += idle.gap_s() + 1
    order = []
    for _ in range(len(backwards)):
        for name in backwards:                                # the lowest pass polls first, every time
            if name in order:
                continue
            t = idle.turn(name)
            if t is not None:
                order.append(name)
                t.release()
                gate.t += idle.gap_s() + 1
                break
            assert idle.refusal(name)["code"] == "waiting"
    assert order == ["reading", "overview", "rereading", "recallcheck", "recheck"]


def test_a_pass_that_is_no_longer_due_stops_holding_the_others_back(gate):
    idle._WAIT["summaries"] = gate.t
    assert idle.turn("reading") is None
    assert idle.refusal("reading")["holder"] == "summaries"
    gate.t += idle.WAIT_TTL_S + 1                             # it stopped asking
    assert idle.turn("reading") is not None


def test_a_click_is_never_refused_and_goes_first(gate, monkeypatch):
    held = idle.turn("reading")
    monkeypatch.setattr(idle, "busy_reason", lambda *a, **k: "recording")
    c = idle.turn("rereading", click=True)                    # held, busy and inside the gap: still granted
    assert c is not None
    held.release()
    monkeypatch.setattr(idle, "busy_reason", lambda *a, **k: None)
    gate.t += idle.gap_s() + 1
    assert idle.turn("overview") is None                      # nothing self-started beside the click
    assert idle.refusal("overview")["code"] == "click"
    assert idle.status()["running"] == "rereading"
    c.release()
    gate.t += idle.gap_s() + 1
    assert idle.turn("overview") is not None


def test_a_recording_an_import_or_memory_holds_every_pass_with_one_reason(gate, monkeypatch):
    monkeypatch.undo()                                        # the real busy_reason, with its inputs set by hand
    from canongraph import import_queue, sysmem
    from canongraph.calls import recording
    monkeypatch.setattr(recording, "call_in_progress", lambda *a, **k: False)
    monkeypatch.setattr(import_queue, "readers_alive", lambda: False)
    monkeypatch.setattr(sysmem, "pressed_for_idle_work", lambda *a, **k: False)
    monkeypatch.setattr(sysmem, "pressure", lambda *a, **k: "ok")
    monkeypatch.setattr(idle, "_now", gate)
    assert idle.busy_reason() is None
    for fake, want in ((lambda: monkeypatch.setattr(recording, "call_in_progress", lambda *a, **k: True), "recording"),
                       (lambda: monkeypatch.setattr(import_queue, "readers_alive", lambda: True), "importing"),
                       (lambda: monkeypatch.setattr(sysmem, "pressed_for_idle_work", lambda *a, **k: True), "memory")):
        fake()
        assert idle.busy_reason() == want
        for name in idle.ORDER:
            assert idle.turn(name) is None
            assert idle.refusal(name)["code"] == want
        assert idle.status()["held"] == idle.REASONS[want]
        monkeypatch.setattr(recording, "call_in_progress", lambda *a, **k: False)
        monkeypatch.setattr(import_queue, "readers_alive", lambda: False)
        monkeypatch.setattr(sysmem, "pressed_for_idle_work", lambda *a, **k: False)
        idle._reset()


def test_heavy_keeps_the_stricter_memory_check(gate, monkeypatch):
    monkeypatch.undo()
    from canongraph import import_queue, sysmem
    from canongraph.calls import recording
    monkeypatch.setattr(recording, "call_in_progress", lambda *a, **k: False)
    monkeypatch.setattr(import_queue, "readers_alive", lambda: False)
    monkeypatch.setattr(sysmem, "pressed_for_idle_work", lambda *a, **k: False)
    monkeypatch.setattr(sysmem, "pressure", lambda *a, **k: "warn")
    assert idle.busy_reason() is None
    assert idle.busy_reason(heavy=True) == "memory"
    assert summary._busy_reason() is None and summary._busy_reason(True) == "memory"


def test_a_pass_that_raises_releases_the_turn(gate):
    with pytest.raises(RuntimeError):
        with idle.turn("reading"):
            raise RuntimeError("boom")
    assert idle.status()["running"] is None
    gate.t += idle.gap_s() + 1
    assert idle.turn("rereading") is not None


def test_a_turn_held_too_long_is_reported_and_released_for_self_started_passes(gate):
    import threading                                           # cg330: released at the bound once its thread is gone
    box = {}
    th = threading.Thread(target=lambda: box.setdefault("tk", idle.turn("reading")))
    th.start()
    th.join()
    stuck = box["tk"]
    assert idle.turn("overview") is None
    gate.t += idle.HOLD_MAX_S + 1
    assert idle.status()["overran"] == "reading"
    assert idle.status()["running"] is None
    gate.t += idle.gap_s() + 1
    new = idle.turn("overview")
    assert new is not None
    stuck.release()                                            # the late exit clears nothing of the new holder
    assert idle.status()["running"] == "overview"
    new.release()


def test_status_read(gate, monkeypatch):
    assert idle.status() == {"running": None, "since": None, "waiting": [], "held": None, "line": "",
                             "overran": None, "labels": {}}
    t = idle.turn("reading")
    assert idle.turn("recheck") is None and idle.turn("overview") is None
    s = idle.status()
    assert s["running"] == "reading" and s["since"] is not None
    assert s["waiting"] == ["overview", "recheck"]
    assert s["held"] == "Reading your documents has the turn."
    assert s["line"].startswith("Reading your documents")
    t.release()
    s = idle.status()
    assert s["running"] is None and s["waiting"] == ["overview", "recheck"]
    assert s["held"] == "Resting for a moment between background jobs."
    assert "Waiting:" in s["line"]
    monkeypatch.setattr(idle, "busy_reason", lambda *a, **k: "importing")
    assert idle.status()["held"] == "An import is running."


def test_the_calls_list_carries_the_idle_read(gate):
    from canongraph.calls import rest
    import inspect
    assert 'out["idle"] = idle.status(S)' in inspect.getsource(rest)


def test_the_recheck_look_takes_the_shared_turn(gate, monkeypatch):
    monkeypatch.setattr(RC, "busy", lambda S=None: None)
    monkeypatch.setattr(RC, "project_order", lambda S: ["p"])
    monkeypatch.setattr(RC, "project_due", lambda n: True)
    seen = []

    class S:
        def _bind_profile(self, n):
            import contextlib
            return contextlib.nullcontext()
    monkeypatch.setattr(RC, "check_project", lambda S, stop=None: seen.append(idle.status()["running"]) or {"checked": 0})
    held = idle.turn("summaries")
    assert RC.run_once(S(), gate=True) == {"did": None, "reason": "waiting"} and seen == []
    held.release()
    gate.t += idle.gap_s() + 1
    assert RC.run_once(S(), gate=True)["did"] == "p"
    assert seen == ["recheck"] and idle.status()["running"] is None     # its turn ended with the pass
    assert RC.run_once(S())["did"] == "p"                               # an ungated look (a test, a click) is not held
