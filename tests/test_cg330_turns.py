"""cg330 (review of cg325): a turn held too long never lets two passes run at once while its pass still
runs; a turn from before a reset clears nothing after it. Invented data, no model."""
import threading

import pytest

from canongraph import idle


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


def test_a_pass_still_running_past_the_bound_is_reported_but_keeps_the_turn(gate):
    # Reading a 1,500-document project can take longer than 30 minutes: another pass must not start
    # beside it (two heavy passes at once)
    long = idle.turn("reading")
    gate.t += idle.HOLD_MAX_S + 1
    s = idle.status()
    assert s["overran"] == "reading"
    assert s["running"] == "reading"
    gate.t += idle.gap_s() + 1
    assert idle.turn("overview") is None and idle.refusal("overview")["code"] == "held"
    long.release()
    gate.t += idle.gap_s() + 1
    assert idle.turn("overview") is not None


def test_a_turn_whose_pass_is_gone_is_released_at_the_bound(gate):
    box = {}
    t = threading.Thread(target=lambda: box.setdefault("tk", idle.turn("reading")))
    t.start()
    t.join()
    assert box["tk"] is not None                       # its thread ended without releasing it
    gate.t += idle.HOLD_MAX_S + 1
    assert idle.status()["running"] is None
    gate.t += idle.gap_s() + 1
    assert idle.turn("overview") is not None


def test_a_hung_pass_is_released_at_the_hard_bound(gate):
    hung = idle.turn("reading")
    gate.t += idle.HOLD_HARD_S + 1
    assert idle.status()["running"] is None
    gate.t += idle.gap_s() + 1
    assert idle.turn("overview") is not None
    hung.release()
    assert idle.status()["running"] == "overview"


def test_a_turn_from_before_a_reset_clears_nothing_after_it(gate):
    # the test suite resets the gate before it waits for the Overview worker a test left running; that
    # worker's click ending afterwards must not start a gap in front of the next test's passes
    old = idle.turn("overview", click=True)
    idle._reset()
    old.release()
    assert idle.turn("reading") is not None, idle.refusal("reading")
