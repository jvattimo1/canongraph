"""cg166 item 6 — the launch storm (extends cg156's import storm): an invented 1,500-document
project is opened by a fresh engine and every list route is asked for at once, again and again,
while the first builds run. Every answer comes within 2 s (data, the last run's saved value, or
"building"); the first computes run one at a time; a second launch answers from saved values.
Invented data only ("Larch Timber")."""
import asyncio
import threading
import time

from canongraph import derived, lastgood, startup
from tests.test_cg156_stall import S  # noqa: F401

N_DOCS = 1500
ROUTES = ["/v1/documents?limit=50", "/v1/gaps?limit=25", "/v1/contradictions?limit=25",
          "/v1/what-changed?since=1&limit=6", "/v1/what-changed/imports?limit=10",
          "/v1/activity?limit=60", "/v1/briefing", "/v1/overview", "/v1/conflicts/issues", "/v1/conflicts",
          "/v1/graph2", "/v1/memory_status", "/v1/health", "/v1/schema", "/v1/subject"]
FIRST_BUILDS = ("documents", "gaps", "contradictions", "what-changed", "what-changed-imports",
                "activity")


ABSOLUTE_S = 10.0     # only a real stall crosses this, on any Mac


def _unit():
    x = 0
    for i in range(60_000):
        x += i * i
    return x


def _calibrate():
    """Seconds one fixed unit of CPU work takes right now, in this process (best of 5)."""
    best = 9.0
    for _ in range(5):
        t0 = time.perf_counter()
        _unit()
        best = min(best, time.perf_counter() - t0)
    return best


def _bound(factor):
    """cg223: a route may take 2 s on an idle Mac, and as much longer as THIS process was slowed
    at the same moment (a busy Mac, one that just slept), never more than ABSOLUTE_S. A route that
    blocks on the startup work waits for it, and that is many seconds, not a multiple."""
    return min(ABSOLUTE_S, 2.0 * max(1.0, min(factor, 4.0)))


# cg226: the STRUCTURAL check. The time bound above scales with a slowdown measured in this
# process, and the start-up work itself slows that probe (the GIL): a documents route made to wait
# on the start-up queue for 4.8 s passed it. So, besides the time, no request thread may wait on
# the start-up work at all (on `startup.join`, or on a last-good entry's compute lock while the
# start-up thread holds it) nor run a first build itself.
WAIT_S = 0.2
_STORM = [False]
_WAITS: list = []


def _request_thread() -> bool:
    return _STORM[0] and not threading.current_thread().name.startswith("cg-")


class _TimedLock:
    """`threading.Lock` that records a request thread waiting behind the start-up thread."""

    def __init__(self):
        self._l = threading.Lock()
        self.holder = None

    def acquire(self, blocking=True, timeout=-1):
        h = self.holder
        t0 = time.perf_counter()
        got = self._l.acquire(blocking, timeout)
        dt = time.perf_counter() - t0
        if got:
            if dt > WAIT_S and h == "cg-startup" and _request_thread():
                _WAITS.append(("compute lock", threading.current_thread().name, round(dt, 2)))
            self.holder = threading.current_thread().name
        return got

    def release(self):
        self.holder = None
        self._l.release()

    def locked(self):
        return self._l.locked()

    def __enter__(self):
        self.acquire()
        return self

    def __exit__(self, *exc):
        self.release()


def _watch_startup_waits(monkeypatch):
    _WAITS.clear()
    real_init, real_join = lastgood._Entry.__init__, startup.join

    def init(self):
        real_init(self)
        self.lock = _TimedLock()

    def join(timeout=30.0):
        t0 = time.perf_counter()
        try:
            return real_join(timeout)
        finally:
            dt = time.perf_counter() - t0
            if dt > WAIT_S and _request_thread():
                _WAITS.append(("startup.join", threading.current_thread().name, round(dt, 2)))
    monkeypatch.setattr(lastgood._Entry, "__init__", init)
    monkeypatch.setattr(startup, "join", join)
    return _WAITS


def _launch_storm(S, seconds, cal=None):
    import httpx
    app = S.build_rest_app()
    worst, codes, bodies = {}, [], {}
    base = _calibrate()
    stop = threading.Event()
    slow = [base]

    def probe():                       # the same fixed work, run all through the storm
        while not stop.is_set():
            t0 = time.perf_counter()
            _unit()
            slow[0] = max(slow[0], time.perf_counter() - t0)
            time.sleep(0.02)
    th = threading.Thread(target=probe, daemon=True)
    th.start()

    async def main():
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app),
                                     base_url="http://cg") as c:
            t_end = time.monotonic() + seconds

            async def ask(p):
                while time.monotonic() < t_end:
                    t0 = time.monotonic()
                    r = await c.get(p)
                    dt = time.monotonic() - t0
                    worst[p] = max(worst.get(p, 0.0), dt)
                    if r.status_code != 200:
                        codes.append((p, r.status_code, r.text[:120]))
                    else:
                        bodies.setdefault(p, r.json())
                    # the app asks each screen's route at most every few seconds; 0.2 s is a
                    # storm well beyond it (a denser one measures the test process's own GIL:
                    # 28 clients at 0.05 s put memory_status, 0.1 s alone, at 2.2-2.3 s)
                    await asyncio.sleep(0.2)
            await asyncio.gather(*[ask(p) for p in ROUTES for _ in range(2)])
    _STORM[0] = True
    try:
        asyncio.run(main())
    finally:
        _STORM[0] = False
        stop.set()
        th.join(5)
    if cal is not None:
        cal.append(slow[0] / base)
    return worst, codes, bodies


def test_launch_storm_on_a_1500_document_project(S, monkeypatch):  # noqa: F811
    for i in range(N_DOCS):
        S.ingest_document(doc_id=f"larch-{i:04d}.md", source=f"Larch memo {i:04d}.md",
                          text=f"Larch Timber memo {i}. Revenue was {i} thousand in FY2025. " * 2)
    monkeypatch.setenv("CG_EXTRACTION_MODE", "process")
    monkeypatch.setenv("CG_HEALTH_FIRST_WAIT_S", "0")
    monkeypatch.setattr(derived, "request", lambda *a, **k: None)     # no worker processes here
    # every first build is slow, as on a loaded Mac; count how many run at once
    st = {"now": 0, "max": 0, "n": 0}
    lk = threading.Lock()
    real_run = lastgood._run

    def run(store, e, name, compute, reason):
        if name in FIRST_BUILDS:
            if _request_thread():          # cg226: a first build computed ON a request
                _WAITS.append(("first build on a request", name,
                               threading.current_thread().name))
            with lk:
                st["now"] += 1
                st["n"] += 1
                st["max"] = max(st["max"], st["now"])
            try:
                time.sleep(0.4)
                return real_run(store, e, name, compute, reason)
            finally:
                with lk:
                    st["now"] -= 1
        return real_run(store, e, name, compute, reason)
    monkeypatch.setattr(lastgood, "_run", run)
    waits = _watch_startup_waits(monkeypatch)

    S._reset_backend()                                    # the launch: a fresh engine, nothing in memory
    t_open = time.monotonic()
    S._store()                                            # the project opens (its checks queue behind)
    took_open = time.monotonic() - t_open
    assert took_open < 5.0, took_open
    t0 = time.monotonic()
    cal = []
    worst, codes, bodies = _launch_storm(S, 8.0, cal)
    print("\nlaunch storm: worst s", {p: round(v, 3) for p, v in sorted(worst.items())},
          "first builds:", st, "open s:", round(took_open, 2))
    assert not codes, codes[:5]
    assert not waits, ("a request waited on the startup work", waits[:5])
    for p in ROUTES:
        assert worst[p] < _bound(cal[0]), (p, worst[p], "process slowdown", round(cal[0], 1))
    assert st["max"] <= 1, st                               # one first build at a time
    assert startup.join(120)
    took = time.monotonic() - t0
    # after the queue: real data
    worst2, codes2, bodies2 = _launch_storm(S, 1.0)
    assert not codes2
    assert len(bodies2["/v1/documents?limit=50"]["documents"]) == 50
    assert "startup" not in bodies2["/v1/documents?limit=50"]
    # a second launch serves what the first one saved, at once
    S._reset_backend()
    S._store()
    cal3 = []
    worst3, codes3, bodies3 = _launch_storm(S, 2.0, cal3)
    assert not codes3
    assert not waits, ("a request waited on the startup work", waits[:5])
    for p in ("/v1/documents?limit=50", "/v1/activity?limit=60", "/v1/what-changed/imports?limit=10"):
        assert "startup" not in bodies3[p], p                # the saved value, not "building"
        assert worst3[p] < _bound(cal3[0]), (p, worst3[p], round(cal3[0], 1))
    assert len(bodies3["/v1/documents?limit=50"]["documents"]) == 50
    assert startup.join(120)
    print("queue drained in", round(took, 1), "s; second launch worst s",
          {p: round(v, 3) for p, v in sorted(worst3.items())})


def test_a_route_that_blocks_on_the_startup_work_fails_the_storm(S, monkeypatch):  # noqa: F811
    """cg223: the relaxed bound still catches what the test protects. One route is made to wait
    (a stand-in for waiting on the startup lock); the storm must report it as over the bound
    even at the largest allowance."""
    for i in range(20):
        S.ingest_document(doc_id=f"larch-{i:02d}.md", source=f"Larch memo {i:02d}.md",
                          text=f"Larch Timber memo {i}. Revenue was {i} thousand in FY2025. ")
    monkeypatch.setenv("CG_EXTRACTION_MODE", "process")
    monkeypatch.setattr(derived, "request", lambda *a, **k: None)
    release = threading.Event()
    real = S.schema if hasattr(S, "schema") else None
    import canongraph.server as srv
    orig = srv.build_rest_app

    def blocked_app():
        from starlette.middleware.base import BaseHTTPMiddleware

        app = orig()

        async def hold(request, call_next):
            if request.url.path == "/v1/schema":
                await asyncio.get_running_loop().run_in_executor(None, release.wait, ABSOLUTE_S - 0.5 + 1.0)
            return await call_next(request)
        app.add_middleware(BaseHTTPMiddleware, dispatch=hold)
        return app
    monkeypatch.setattr(S, "build_rest_app", blocked_app)
    cal = []
    worst, codes, _ = _launch_storm(S, 0.5, cal)
    release.set()
    assert worst["/v1/schema"] >= _bound(cal[0])
    assert worst["/v1/schema"] >= ABSOLUTE_S - 0.5
    assert _bound(1.0) == 2.0 and _bound(100.0) == 8.0 and _bound(3.0) == 6.0


def test_a_route_that_waits_on_the_startup_work_fails_the_storm(S, monkeypatch):  # noqa: F811
    """cg226: the defect the storm protects against, made real (not a sleep): the documents route
    queues its first build as usual and then insists on the exact value (`fresh`), so it waits
    for the start-up thread's compute or runs the first build itself. The storm must fail on it
    whatever the measured slowdown."""
    import pytest
    real = lastgood.route

    def route(S_, name, key, build, **kw):
        got = real(S_, name, key, build, **kw)
        if name == "documents":
            lastgood.serve(S_._store(), name, key, build, fresh=True)
        return got
    monkeypatch.setattr(lastgood, "route", route)
    with pytest.raises(AssertionError, match="startup work"):
        test_launch_storm_on_a_1500_document_project(S, monkeypatch)
