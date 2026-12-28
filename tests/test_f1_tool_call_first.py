"""While an AI app's tool call is in flight, the project's whole-project jobs wait at the store."""
import threading
import time

from canongraph import bgpriority as bgp


def _timed(name, holds_lock=False):
    out = {}

    def run():
        t = time.monotonic()
        bgp.stand_aside_for_tool(holds_lock)
        out["s"] = time.monotonic() - t
    th = threading.Thread(target=run, name=name)
    th.start()
    return th, out


def test_a_whole_project_job_waits_for_the_call_and_goes_on_when_it_ends():
    bgp.tool_enter()
    try:
        th, out = _timed("cg-subject-pages")
        time.sleep(0.15)
        assert th.is_alive()                      # it is waiting
    finally:
        bgp.tool_leave()
    th.join(5)
    assert not th.is_alive() and 0.1 < out["s"] < 3


def test_the_callers_own_thread_helpers_and_lock_holders_never_wait():
    bgp.tool_enter()
    try:
        t = time.monotonic()
        bgp.stand_aside_for_tool()                # the call's own thread
        assert time.monotonic() - t < 0.05
        for name, holds in (("ThreadPoolExecutor-0_0", False), ("cg-subject-pages", True)):
            th, out = _timed(name, holds)
            th.join(5)
            assert out["s"] < 0.05
    finally:
        bgp.tool_leave()


def test_nothing_waits_when_no_call_is_in_flight_and_no_wait_is_for_ever(monkeypatch):
    th, out = _timed("cg-derived-build-x")
    th.join(5)
    assert out["s"] < 0.05
    monkeypatch.setattr(bgp, "_MAX_TOOL_ASIDE", 0.2)
    bgp.tool_enter()
    try:
        th, out = _timed("canongraph-quiet-pass")
        th.join(5)
        assert not th.is_alive() and 0.15 < out["s"] < 2      # the call is still in flight
    finally:
        bgp.tool_leave()
    assert bgp.tools_in_flight() == 0
