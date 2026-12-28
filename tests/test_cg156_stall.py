"""cg156 - the engine stays answerable during an import: single flight for every whole-project
computation, the per-document memo of the document types, last-good answers on the desktop
screens, light routes on threads of their own. Invented data only."""
import asyncio
import os
import threading
import time

import pytest

from tests import calls_fixtures as F


@pytest.fixture()
def S(tmp_path, monkeypatch):
    monkeypatch.setenv("CANONGRAPH_HOME", str(tmp_path / "cg"))
    monkeypatch.setenv("CG_INGEST_ROOTS", str(tmp_path))
    for v in ("CG_TOPOLOGY", "CG_DATA_DIR", "CG_BACKEND", "CANONGRAPH_PROFILE",
              "CG_READ_ONLY", "CG_STRICT_PROPERTIES", "CG_TOKENS", "CG_AUTH_TOKEN"):
        monkeypatch.delenv(v, raising=False)
    monkeypatch.setenv("CG_SPOTTER", "off")
    import canongraph.server as srv
    from canongraph import profile as P
    # the desktop engine's warm-up thread reads whichever memory is active when it gets there; it
    # is not under test here and must not outlive a test
    monkeypatch.setattr(srv, "_warm_read_caches", lambda: None)
    P.create_profile("stall", topology_src="canongraph/topologies/universal.yaml")
    P.set_active_profile("stall")
    srv._reset_backend()
    srv.tmp = tmp_path
    yield srv
    srv._reset_backend()


def _add(S, name, data):
    p = S.tmp / name
    p.write_bytes(data if isinstance(data, bytes) else data.encode())
    return S.ingest_file(str(p))


class _Box:
    """A store-like object for the helpers (they keep their state in its __dict__)."""

    def __init__(self):
        self.sig = (1, 1, 0)

    def log_signature(self):
        return self.sig


def _gauge():
    st = {"now": 0, "max": 0, "n": 0}
    lk = threading.Lock()

    def wrap(fn):
        def run(*a, **k):
            with lk:
                st["now"] += 1
                st["n"] += 1
                st["max"] = max(st["max"], st["now"])
            try:
                return fn(*a, **k)
            finally:
                with lk:
                    st["now"] -= 1
        return run
    return st, wrap


# ── the helpers ──────────────────────────────────────────────────────────────────────────────

def test_flight_runs_one_compute_for_callers_that_missed_together():
    from canongraph import lastgood
    box = _Box()
    st, wrap = _gauge()

    # The first compute is held until every caller has arrived, so "missed together" does not
    # depend on how fast a loaded machine starts threads (it failed once at 26 minutes into a
    # full run: a late thread arrived after the second compute began and rightly got a third).
    go = threading.Event()

    def slow():
        go.wait(30)
        return "v"
    compute = wrap(slow)
    outs = []
    arrived = []

    def call():
        arrived.append(1)
        outs.append(lastgood.flight(box, "x", compute))
    ts = [threading.Thread(target=call) for _ in range(10)]
    for t in ts:
        t.start()
    deadline = time.time() + 30
    while len(arrived) < 10 and time.time() < deadline:
        time.sleep(0.01)
    time.sleep(0.5)                           # every caller is now inside flight(), waiting
    go.set()
    for t in ts:
        t.join()
    assert outs == ["v"] * 10
    assert st["max"] == 1                     # never two at once
    assert st["n"] <= 2                       # the running one + at most one for the latecomers


def test_flight_never_hands_out_a_compute_older_than_the_caller():
    from canongraph import lastgood
    box = _Box()
    vals = iter(range(100))
    # sequential callers each start their own compute: nothing is shared across time
    assert [lastgood.flight(box, "y", lambda: next(vals)) for _ in range(3)] == [0, 1, 2]


def test_flight_after_a_redaction_drop_shares_nothing():
    from canongraph import lastgood
    box = _Box()
    assert lastgood.flight(box, "z", lambda: "before") == "before"
    lastgood.drop(box)
    assert lastgood.flight(box, "z", lambda: "after") == "after"


def test_serve_exact_callers_share_one_compute(monkeypatch):
    from canongraph import lastgood
    box = _Box()
    st, wrap = _gauge()

    def slow():
        time.sleep(0.2)
        return box.sig
    compute = wrap(slow)
    outs = []
    ts = [threading.Thread(target=lambda: outs.append(
        lastgood.serve(box, "e", None, compute, stale_ok=False))) for _ in range(8)]
    for t in ts:
        t.start()
        time.sleep(0.005)
    box.sig = (2, 2, 0)                       # the log moves while they wait
    for t in ts:
        t.join()
    assert st["max"] == 1 and st["n"] <= 3
    assert all(not stale for _v, stale in outs)


def test_refresh_behind_runs_once_at_a_time_and_converges(monkeypatch):
    from canongraph import lastgood
    monkeypatch.setenv("CG_LASTGOOD_MIN_INTERVAL_S", "0.05")
    box = _Box()
    st, wrap = _gauge()
    done = {"sig": None}

    def refresh():
        time.sleep(0.02)
        done["sig"] = box.sig
    r = wrap(refresh)
    for _ in range(20):
        lastgood.refresh_behind(box, "rb", r, lambda: done["sig"] != box.sig)
    box.sig = (3, 3, 0)
    lastgood.refresh_behind(box, "rb", r, lambda: done["sig"] != box.sig)
    end = time.monotonic() + 3
    while done["sig"] != box.sig and time.monotonic() < end:
        time.sleep(0.02)
    assert done["sig"] == box.sig and st["max"] == 1


# ── the document types: memo + single flight, identical to the uncached fold ─────────────────

def test_doctypes_memo_equals_the_uncached_classification(S):
    from canongraph.doctypes import fold as DT
    S.ingest_document(doc_id="nda.md", source="doc1.md",
                      text="WHEREAS the parties wish to exchange information. This Agreement is "
                           "made between Larchmont Ltd and Pelham Oy. " * 3)
    S.ingest_document(doc_id="notes.md", source="notes.md", text="Quarterly figures. " * 20)
    long_text = ("Board of Directors meeting. " + "é😀 " * 2500 + "due diligence report")
    S.ingest_document(doc_id="pack.md", source="Board pack Q3.md", text=long_text)
    s = S._store()
    first = DT.types(s)
    assert first == DT.compute(s, None)                     # memoized == classified afresh
    heads = {d: h for d, _s, h in DT._heads(s)}
    for d in s.current_documents():
        assert heads[d["doc_id"]] == (d.get("text") or "")[:4000]
    # a changed document is classified again; an unchanged one comes from the memo
    S.ingest_document(doc_id="nda.md", source="doc1.md", text="Shopping list. " * 10)
    again = DT.types(s)
    assert again == DT.compute(s, None)
    assert again["nda.md"]["type"] != first["nda.md"]["type"]
    # a person's correction is applied over the memo exactly as before
    from canongraph.doctypes import service as DS
    s.append_events([DS.correction_event("notes.md", "tester", "board_pack")])
    corrected = DT.types(s)
    assert corrected["notes.md"]["basis"] == "user" and corrected == DT.compute(s, None)


def test_doctypes_on_a_desktop_screen_never_recompute_on_the_request(S, monkeypatch):
    from canongraph.doctypes import fold as DT
    monkeypatch.setenv("CG_EXTRACTION_MODE", "process")
    monkeypatch.setenv("CG_LASTGOOD_MIN_INTERVAL_S", "0.2")
    S.ingest_document(doc_id="a.md", source="a.md", text="Plain text. " * 10)
    s = S._store()
    DT.types(s)
    st, wrap = _gauge()
    monkeypatch.setattr(DT, "compute", wrap(DT.compute))
    S.ingest_document(doc_id="b.md", source="b.md", text="More plain text. " * 10)
    t0 = time.monotonic()
    old = DT.types(s, stale_ok=True)                        # served at once, refreshed behind
    assert time.monotonic() - t0 < 0.5 and "b.md" not in old
    end = time.monotonic() + 5
    while "b.md" not in DT.types(s, stale_ok=True) and time.monotonic() < end:
        time.sleep(0.05)
    assert "b.md" in DT.types(s, stale_ok=True)
    assert st["max"] == 1
    assert DT.types(s) == DT.compute(s, None)


def test_memory_kind_is_not_recomputed_per_request(S, monkeypatch):
    from canongraph.conflicts import authority as AU
    S.ingest_document(doc_id="a.md", source="a.md", text="Plain text. " * 10)
    s = S._store()
    st, wrap = _gauge()
    monkeypatch.setattr(AU, "_memory_kind_now", wrap(AU._memory_kind_now))
    for _ in range(20):
        AU.setting(s, None, stale_ok=True)
    assert st["n"] == 1
    assert AU.setting(s)["kind"] == AU._memory_kind_now(s)


# ── keyed reads equal what they replaced ─────────────────────────────────────────────────────

def test_call_documents_equal_the_full_scan(S):
    from canongraph.calls import service as SV
    _add(S, "2026-09-14 Harbor Foods management call.vtt", F.zoom_vtt())
    S.ingest_document(doc_id="memo.md", source="memo.md",
                      text='A memo that quotes "call": {"x": 1} in its text.')
    s = S._store()
    want = [d for d in s.current_documents() if SV.is_call(d)]
    got = SV.call_documents(s)
    assert [d["doc_id"] for d in got] == [d["doc_id"] for d in want]
    assert [d["extraction_meta"] for d in got] == [d["extraction_meta"] for d in want]
    assert SV.list_calls(S)["total"] == 1


def test_activity_groups_incremental_equal_a_full_fold(S):
    from canongraph.autonomy import activity as A, logfold
    s = S._store()
    for i in range(6):
        S.ingest([{"kind": "entity", "entity_type": "organization", "entity_key": f"Org {i}",
                   "payload": {"properties": {"name": f"Org {i}"}}}])
        ev = s.read_events(light=True)
        fold = logfold.cached(s)
        assert A.groups_cached(s, ev, fold) == A.groups(ev, fold)
    assert A.feed(S, None, 50)["count"] >= 1


def test_list_tables_does_not_take_the_store_lock_on_the_desktop(S, monkeypatch):
    from canongraph.tabular import service as TS
    monkeypatch.setenv("CG_EXTRACTION_MODE", "process")
    s = S._store()
    TS.list_tables(s)                                       # the catalog schema, created once
    got = []
    with s._lock:                                           # a writer holds the store lock
        t = threading.Thread(target=lambda: got.append(TS.list_tables(s)))
        t.start()
        t.join(3)
        assert not t.is_alive() and got == [[]]


def test_the_suite_never_writes_to_the_persons_log():
    from canongraph import enginelog
    assert "Library/Logs/CanonGraph" not in enginelog.log_dir()
    assert os.environ.get("CG_LOG_DIR")


def _quiet(S):
    """Stop the background refreshers before the memory goes away (they read the active one)."""
    from canongraph import lastgood
    lastgood.drop(S._store())
    end = time.monotonic() + 30
    for th in threading.enumerate():
        if th.name.startswith(("cg-lastgood-", "cg-behind-", "cg-health-report",
                               "cg-viewdata-refresh", "cg-view-patch", "cg-spine-admission",
                               "cg-briefing-build")):
            th.join(max(0.0, end - time.monotonic()))


# ── the import storm ─────────────────────────────────────────────────────────────────────────

HEAVY = ["/v1/conflicts/issues", "/v1/conflicts", "/v1/gaps", "/v1/contradictions",
         "/v1/activity", "/v1/what-changed/imports"]
LIGHT = ["/v1/health", "/v1/memory_status", "/v1/profiles", "/v1/calls",
         "/v1/calls/transcription", "/v1/calls/recording/settings",
         # cg159: the graph view, Graph 2.0's status and the Reading routes answer from what they
         # have (the last snapshot / count / card) while the log moves
         "/v1/viewdata", "/v1/graph2", "/v1/reading/settings", "/v1/reading/card",
         # cg161: the Briefing reads its saved view only (built behind, after the index)
         "/v1/briefing"]


def test_import_storm(S, monkeypatch):
    """Documents keep arriving (written by "another process": a worker) while many requests hit
    every heavy route at once and the default thread pool is held by blocked work. Each heavy
    computation runs at most once at a time and at most about once per min-interval; the light
    routes answer under a small bound."""
    import httpx
    from canongraph import changes, derived
    from canongraph.autonomy import activity, logfold
    from canongraph.calls import service as CSV
    from canongraph.conflicts import authority as AU, issues as IS, service as CS
    from canongraph.doctypes import fold as DT
    monkeypatch.setenv("CG_EXTRACTION_MODE", "process")
    monkeypatch.setenv("CG_LASTGOOD_MIN_INTERVAL_S", "0.5")
    monkeypatch.setenv("CG_HEALTH_FIRST_WAIT_S", "0")
    monkeypatch.setattr(derived, "external_only", lambda *a, **k: True)   # the writer is a worker
    _add(S, "2026-09-14 Harbor Foods management call.vtt", F.zoom_vtt())
    for i in range(3):
        S.ingest_document(doc_id=f"seed{i}", source=f"seed{i}.md",
                          text=f"Kestrel Marine revenue was {10 + i} million in FY2025. " * 4)
    gauges = {}

    def gauge(mod, attr, name):
        st, wrap = _gauge()
        gauges[name] = st
        monkeypatch.setattr(mod, attr, wrap(getattr(mod, attr)))
    # the route-level computations, counted where lastgood runs them (name -> gauge)
    from canongraph import lastgood
    real_run = lastgood._run
    route_lk = threading.Lock()

    def run(store, e, name, compute, reason):
        with route_lk:
            g = gauges.setdefault(name, {"now": 0, "max": 0, "n": 0})
            g["now"] += 1
            g["n"] += 1
            g["max"] = max(g["max"], g["now"])
        try:
            return real_run(store, e, name, compute, reason)
        finally:
            with route_lk:
                g["now"] -= 1
    monkeypatch.setattr(lastgood, "_run", run)
    gauge(DT, "compute", "doctypes")
    gauge(logfold, "_build", "logfold")
    gauge(AU, "_memory_kind_now", "memory_kind_now")
    from canongraph.briefing import view as BV
    gauge(BV, "build_now", "briefing")       # cg161: one briefing build at a time, behind GETs
    app = S.build_rest_app()
    stop = threading.Event()
    n = [0]

    def writer():
        while not stop.is_set():
            n[0] += 1
            S.ingest_document(doc_id=f"d{n[0]}", source=f"memo{n[0]}.md",
                              text=f"Brindle Works memo number {n[0]}, revenue {n[0]} million. " * 6)
            time.sleep(0.02)

    light_worst = {}
    errors = []

    async def main():
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://cg") as c:
            for p in HEAVY + LIGHT:                          # the first values: callers may wait
                r = await c.get(p)
                assert r.status_code == 200, (p, r.status_code, r.text[:200])
            t_end = time.monotonic() + 5.0
            # the default pool held by blocked work, as the heavy routes held it in the app
            # (two rounds of it, whatever the machine: the pool has min(32, processors + 4) threads, and a
            # fixed 40 held a 3-processor runner for 36 s, past the 20 s a request is given below)
            pool = min(32, (os.process_cpu_count() or 1) + 4)
            blockers = [asyncio.create_task(asyncio.to_thread(time.sleep, 6.0)) for _ in range(2 * pool)]

            async def hammer(p):
                while time.monotonic() < t_end:
                    try:
                        r = await asyncio.wait_for(c.get(p), 20)
                        if r.status_code not in (200, 503):
                            errors.append((p, r.status_code))
                    except asyncio.TimeoutError:
                        errors.append((p, "timeout"))
                    await asyncio.sleep(0.01)

            async def light(p):
                while time.monotonic() < t_end:
                    t0 = time.monotonic()
                    r = await c.get(p)
                    dt = time.monotonic() - t0
                    light_worst[p] = max(light_worst.get(p, 0.0), dt)
                    if r.status_code != 200:
                        errors.append((p, r.status_code))
                    await asyncio.sleep(0.05)
            await asyncio.gather(*[hammer(p) for p in HEAVY for _ in range(3)],
                                 *[light(p) for p in LIGHT])
            for b in blockers:
                b.cancel()

    t = threading.Thread(target=writer)
    t.start()
    t0 = time.monotonic()
    try:
        asyncio.run(main())
    finally:
        stop.set()
        t.join()
        took = time.monotonic() - t0
        from canongraph import reading
        reading.stop_watch()
        _quiet(S)
    assert n[0] > 10, n[0]
    assert not errors, errors[:5]
    for name, g in gauges.items():
        assert g["max"] <= 1, (name, g)                  # never two of one computation at once
    # route-level computations: about once per min-interval (+ the first build)
    for name in ("conflicts-issues", "conflicts-list", "gaps", "contradictions", "activity",
                 "what-changed-imports", "calls"):
        assert gauges[name]["n"] <= took / 0.5 + 4, (name, gauges[name]["n"], took)
    print("\nstorm:", round(took, 1), "s,", n[0], "writes; computes:",
          {k: (g["n"], g["max"]) for k, g in sorted(gauges.items())},
          "; light worst s:", {p: round(v, 3) for p, v in light_worst.items()})
    for p in LIGHT:
        assert light_worst[p] < 2.0, (p, light_worst[p])
