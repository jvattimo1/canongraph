"""The health monitor's timer thread can be stopped, so it never ticks into another test's home."""
import time

from canongraph import health


class _S:
    def _resolved(self):
        raise RuntimeError("no memory")


def test_the_monitor_thread_stops_when_asked():
    m = health.Monitor(_S())
    m.ensure()
    t = m._thread
    assert t is not None and t.is_alive()
    m.stop()
    deadline = time.time() + 5
    while t.is_alive() and time.time() < deadline:
        time.sleep(0.02)
    assert not t.is_alive()
    # and it can be started again
    m.ensure()
    assert m._thread is not t and m._thread.is_alive()
    m.stop()


def test_stop_monitor_stops_the_process_monitor():
    s = _S()
    m = health.monitor(s)
    m.ensure()
    t = m._thread
    health.stop_monitor()
    t.join(5)
    assert not t.is_alive()
    health.stop_monitor()          # nothing running: a no-op
