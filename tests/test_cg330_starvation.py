"""cg330 (review of cg325): no background pass waits for ever behind the others. Invented data, no model."""
import pytest

from canongraph import idle
from canongraph.calls import summary


def _starve():
    return getattr(idle, "starve_s", lambda: 600.0)()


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
    monkeypatch.delenv("CG_IDLE_STARVE_S", raising=False)
    yield clock
    idle._reset()


def _simulate(gate, worker_poll, worker_run, others, horizon, worker="summaries", worker_nothing=False):
    """Every pass polls on its own period; `worker` is always due (a backlog) and runs `worker_run`
    seconds per turn; each name in `others` is always due, polls every 60 s and runs 30 s.
    Returns {name: first time (relative) it got a turn}."""
    start = gate.t
    got, next_ask = {}, {worker: start}
    for i, n in enumerate(others):
        next_ask[n] = start + 7 + 13 * i            # out of phase with the worker
    holding = None                                   # (name, turn, ends)
    while gate.t - start < horizon:
        if holding and gate.t >= holding[2]:
            if holding[0] == worker and worker_nothing:
                holding[1].nothing()
            holding[1].release()
            next_ask[holding[0]] = gate.t + (worker_poll if holding[0] == worker else 60)
            holding = None
        for n in sorted(next_ask, key=next_ask.get):
            if gate.t < next_ask[n] or (holding and holding[0] == n):
                continue
            if n in got and n != worker:
                continue
            tk = idle.turn(n)
            if tk is None:
                next_ask[n] = gate.t + (worker_poll if n == worker else 60)
                continue
            got.setdefault(n, gate.t - start)
            holding = (n, tk, gate.t + (worker_run if n == worker else 30))
        gate.t += 1
    if holding:
        holding[1].release()
    return got


def test_a_long_summary_backlog_cannot_hold_every_other_pass_for_ever(gate):
    # the catch-up polls every 20 s and writes one call per turn; the same pass going on is not held
    # by the gap, so before the fix nothing else ever got a turn while a backlog lasted
    others = ["reading", "overview", "rereading", "recallcheck", "recheck"]
    got = _simulate(gate, worker_poll=20, worker_run=40, others=others, horizon=4 * 3600)
    bound = _starve() + len(others) * (30 + idle.gap_s() + 60) + 40 + idle.gap_s() + 60
    for n in others:
        assert n in got, f"{n} never got a turn behind a summary backlog"
        assert got[n] <= bound, (n, got[n], bound)


def test_the_last_pass_waits_a_bounded_time_behind_a_pass_due_every_poll(gate):
    # the search check due at every poll (its stored fingerprint never catches up) and the call re-check behind it
    got = _simulate(gate, worker_poll=60, worker_run=5, others=["recheck"], horizon=3 * 3600, worker="recallcheck")
    assert "recheck" in got and got["recheck"] <= _starve() + idle.gap_s() + 2 * 60 + 5


def test_a_turn_that_did_nothing_leaves_no_gap(gate):
    # a pass that takes its turn and finds nothing to do (every waiting call gave up, say) must not
    # hold the others for the gap after it, every poll
    t = idle.turn("summaries")
    t.nothing()
    t.release()
    assert idle.turn("reading") is not None


def test_the_catchup_marks_a_step_that_wrote_nothing(gate, monkeypatch):
    monkeypatch.setattr(summary, "paused", lambda: False)
    monkeypatch.setattr(summary, "_writes_on_this_mac", lambda S: False)
    monkeypatch.setattr(summary, "limit_reached", lambda: False)
    monkeypatch.setattr(summary, "_catchup_rows",
                        lambda S: [{"project": "p", "doc_id": "d1", "job_id": "j1", "key": "k1"},
                                   {"project": "p", "doc_id": "d2", "job_id": "j2", "key": "k2"}])
    monkeypatch.setattr(summary, "plan", lambda S, unfiled=False: {"will_send": True})
    monkeypatch.setattr(summary, "auto_write", lambda *a, **k: "gave-up")
    assert summary.catchup_once(object(), gate=True) == {"did": None, "reason": "idle"}
    assert idle.turn("reading") is not None, "a catch-up step that wrote nothing held the others for the gap"
    idle._reset()
    monkeypatch.setattr(summary, "auto_write", lambda *a, **k: "written")
    assert summary.catchup_once(object(), gate=True)["did"] == "written"
    assert idle.turn("reading") is None and idle.refusal("reading")["code"] == "gap"   # real work: the gap holds


def test_a_pass_held_by_its_own_reason_does_not_hold_back_the_others(gate, monkeypatch):
    # the catch-up that writes on this Mac keeps the stricter memory check (swap in use): it may be
    # held all day; the passes after it must not wait behind it
    monkeypatch.setattr(idle, "busy_reason", lambda S=None, heavy=False: "memory" if heavy else None)
    assert idle.turn("summaries", heavy=True) is None
    assert idle.refusal("summaries")["code"] == "memory"
    tk = idle.turn("reading")
    assert tk is not None, idle.refusal("reading")
    tk.release()


def test_precedence_still_holds_before_anyone_starves(gate):
    h = idle.turn("summaries")
    assert idle.turn("recheck") is None
    assert idle.turn("reading") is None
    h.release()
    gate.t += idle.gap_s() + 1
    assert idle.turn("recheck") is None and idle.refusal("recheck")["holder"] == "reading"
    assert idle.turn("reading") is not None


def test_the_one_waiting_longest_goes_first_once_it_starves(gate):
    h = idle.turn("summaries")
    assert idle.turn("recheck") is None                         # waits from now
    for _ in range(int(_starve() // 60) + 1):             # it keeps asking at its poll
        gate.t += 60
        assert idle.turn("recheck") is None
    assert idle.turn("reading") is None                         # waits from now: not starved
    h.release()
    gate.t += idle.gap_s() + 1
    assert idle.turn("reading") is None
    assert idle.refusal("reading")["holder"] == "recheck"
    assert idle.turn("summaries") is None                       # even the first in order, even the same pass
    tk = idle.turn("recheck")
    assert tk is not None
    tk.release()
