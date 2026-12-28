"""cg150 - last-good answers, single-flight, redaction safety, and the engine log. Invented data only."""
import os
import threading
import time

import pytest

from canongraph import enginelog, lastgood


class FakeStore:
    """log_signature() = (head, count, rewrites)."""
    def __init__(self):
        self.head = 0
        self.rw = 0

    def log_signature(self):
        return (self.head, self.head, self.rw)

    def write(self, n=1):
        self.head += n


@pytest.fixture(autouse=True)
def _fast(monkeypatch):
    monkeypatch.setenv("CG_LASTGOOD_MIN_INTERVAL_S", "0.3")
    monkeypatch.setenv("CG_LASTGOOD_OWN_FLOOR_S", "0.3")
    monkeypatch.setenv("CG_LASTGOOD_OWN_WAIT_S", "0")


def _wait(pred, t=5.0):
    end = time.time() + t
    while time.time() < end:
        if pred():
            return True
        time.sleep(0.02)
    return False


def test_exact_when_stale_not_allowed():
    s = FakeStore()
    n = [0]

    def comp():
        n[0] += 1
        return {"v": s.head}
    assert lastgood.serve(s, "x", 1, comp, stale_ok=False) == ({"v": 0}, False)
    s.write()
    assert lastgood.serve(s, "x", 1, comp, stale_ok=False) == ({"v": 1}, False)
    assert n[0] == 2


def test_stale_served_at_once_then_converges_without_another_call():
    s = FakeStore()
    calls = []

    def comp():
        calls.append(s.head)
        time.sleep(0.05)
        return {"v": s.head}
    assert lastgood.serve(s, "x", 1, comp, stale_ok=True)[0] == {"v": 0}
    s.write(3)
    t = time.monotonic()
    val, stale = lastgood.serve(s, "x", 1, comp, stale_ok=True)
    assert stale and val == {"v": 0} and time.monotonic() - t < 0.04
    # nobody asks again: the refresher brings it level on its own
    assert _wait(lambda: lastgood.serve(s, "x", 1, comp, stale_ok=True)[1] is False)
    assert lastgood.serve(s, "x", 1, comp, stale_ok=True)[0] == {"v": 3}


def test_fresh_is_exact_even_while_stale_is_allowed():
    s = FakeStore()
    lastgood.serve(s, "x", 1, lambda: s.head, stale_ok=True)
    s.write()
    assert lastgood.serve(s, "x", 1, lambda: s.head, stale_ok=True, fresh=True) == (1, False)


def test_single_flight_and_min_interval_under_writes():
    s = FakeStore()
    n = [0]

    def comp():
        n[0] += 1
        time.sleep(0.05)
        return s.head
    lastgood.serve(s, "x", 1, comp, stale_ok=True)
    t0 = time.monotonic()
    while time.monotonic() - t0 < 1.5:
        s.write()
        lastgood.serve(s, "x", 1, comp, stale_ok=True)
        time.sleep(0.005)
    # 1.5 s of continuous writes, 0.3 s interval: a handful, never one per write
    assert n[0] <= 8
    assert _wait(lambda: lastgood.serve(s, "x", 1, comp, stale_ok=True)[1] is False)
    assert lastgood.serve(s, "x", 1, comp, stale_ok=True)[0] == s.head


def test_first_callers_share_one_computation():
    s = FakeStore()
    n = [0]
    gate = threading.Event()

    def comp():
        n[0] += 1
        gate.wait(2)
        return "ok"
    out = []
    ts = [threading.Thread(target=lambda: out.append(lastgood.serve(s, "x", 1, comp, stale_ok=True)))
          for _ in range(6)]
    for t in ts:
        t.start()
    time.sleep(0.2)
    gate.set()
    for t in ts:
        t.join()
    assert n[0] == 1 and all(o == ("ok", False) for o in out)


def test_never_stale_across_a_rewrite_and_drop_removes_values():
    s = FakeStore()
    lastgood.serve(s, "x", 1, lambda: ["secret doc"], stale_ok=True)
    s.rw += 1
    s.write()      # a redaction: rewrites moved
    val, stale = lastgood.serve(s, "x", 1, lambda: [], stale_ok=True)
    assert val == [] and stale is False
    lastgood.serve(s, "y", 1, lambda: ["secret doc"], stale_ok=True)
    lastgood.drop(s)
    s.write()
    assert lastgood.serve(s, "y", 1, lambda: [], stale_ok=True) == ([], False)


def test_mark_updating_copies():
    body = {"a": 1}
    out = lastgood.mark_updating(body, True)
    assert out["updating"] is True and "updating" not in body
    assert lastgood.mark_updating(body, False) is body


def test_log_has_no_content(tmp_path, monkeypatch):
    monkeypatch.setenv("CG_LOG_DIR", str(tmp_path))
    monkeypatch.setenv("CG_SLOW_REQUEST_S", "0")
    enginelog.shutdown()
    assert enginelog.init("engine")
    try:
        enginelog.event("slow", route=enginelog.template("/api/v1/entity/Zorblax Holdings Ltd",
                                                         {"api", "v1", "entity"}),
                        status=200, seconds=3.2, note="Zorblax Holdings secret.pdf")
        enginelog.recompute("families", 1.5, "log_moved")
        enginelog.dump_stacks("manual")
        text = open(tmp_path / "engine.log").read()
        assert "Zorblax" not in text and "secret" not in text
        assert "/api/v1/entity/{}" in text and "recompute name=families" in text
        assert "start" in text
        assert os.path.getsize(tmp_path / "stacks.log") > 0
    finally:
        enginelog.shutdown()


def test_request_middleware_logs_slow_only_and_drops_query(tmp_path, monkeypatch):
    import asyncio
    monkeypatch.setenv("CG_LOG_DIR", str(tmp_path))
    monkeypatch.setenv("CG_SLOW_REQUEST_S", "0.05")
    enginelog.shutdown()
    enginelog.init("engine")

    async def app(scope, receive, send):
        await asyncio.sleep(0.1 if b"slow" in scope["query_string"] else 0)
        await send({"type": "http.response.start", "status": 200, "headers": []})
        await send({"type": "http.response.body", "body": b""})
    mw = enginelog.RequestLog(app, literals_from=None)
    mw._lit = {"api", "v1", "documents"}

    async def go(q):
        async def rcv():
            return {}

        async def snd(m):
            pass
        await mw({"type": "http", "path": "/api/v1/documents", "query_string": q, "method": "GET"},
                 rcv, snd)
    try:
        asyncio.run(go(b"query=Zorblax&slow=1"))
        asyncio.run(go(b"query=Zorblax"))
        text = open(tmp_path / "engine.log").read()
        assert text.count(" slow ") == 1 and "Zorblax" not in text and "route=/api/v1/documents" in text
        assert "status=200" in text
    finally:
        enginelog.shutdown()
