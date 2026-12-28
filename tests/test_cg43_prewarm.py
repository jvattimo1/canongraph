"""cg43 — the first graph load on a large upgraded memory never shows an error.

Measured on a large upgraded memory (315 documents, 153k events, two table events of 640 MB between
them): the first /viewdata built the whole view base ON the request — a 60 s client timeout on a
loaded engine — and the curator's "Now" row counted 7,208 nodes while the spine graph is ~800,
because /health ran while the spine was still building and reported the un-admitted population.

Deliberate breaks (applied, seen to fail, reverted):
  * `_rest_viewdata` awaiting the build (wait=True)   -> test_cold_viewdata_answers_building_at_once
  * `_warm_read_caches` not starting the view build   -> test_opening_the_memory_prewarms_the_view
  * `_view_base_refresh` not recording a failure      -> test_a_failed_build_is_reported_not_hidden
  * `read_events(light=True)` decoding the heavy kinds -> test_light_read_skips_the_heavy_payloads
  * `health.report` ignoring a building spine         -> test_health_says_when_the_spine_is_building
"""
import threading
import time

import pytest
from starlette.testclient import TestClient

from tests.autonomy_fixtures import mem  # noqa: F401


def _person(name):
    return {"kind": "entity", "entity_type": "person", "entity_key": name,
            "payload": {"properties": {"name": name}}}


def _settle(timeout=20):
    end = time.monotonic() + timeout
    while time.monotonic() < end and any(
            t.is_alive() and t.name in ("cg-viewdata-refresh", "cg-warm", "cg-trust-refresh",
                                        "cg-ctx-refresh") for t in threading.enumerate()):
        time.sleep(0.05)


@pytest.fixture()
def app(mem, monkeypatch):
    S = mem
    monkeypatch.setenv("CG_EXTRACTION_MODE", "process")        # the desktop engine's API process
    S.ingest([_person(f"Person {i:03d}") for i in range(30)])
    _settle()                      # opening the memory itself prewarms: let that finish, then reset
    S._VIEW_CACHE.clear()
    S._VIEW_STATE.clear()
    S._VIEW_PATCHED.clear()
    S._WARMED.clear()
    yield S, TestClient(S.build_rest_app())
    deadline = time.monotonic() + 20
    while time.monotonic() < deadline and any(
            t.is_alive() and t.name in ("cg-viewdata-refresh", "cg-warm", "cg-trust-refresh",
                                        "cg-ctx-refresh") for t in threading.enumerate()):
        time.sleep(0.05)


def _slow_graph_base(monkeypatch, seconds, builds, boom=False):
    from canongraph import viewer
    real = viewer.graph_base

    def slow(*a, **k):
        builds.append(time.monotonic())
        time.sleep(seconds)
        if boom:
            raise RuntimeError("the build blew up")
        return real(*a, **k)
    monkeypatch.setattr(viewer, "graph_base", slow)


def _poll(cl, until, timeout=20, url="/v1/viewdata"):
    end = time.monotonic() + timeout
    body = None
    while time.monotonic() < end:
        body = cl.get(url).json()
        if until(body):
            return body
        time.sleep(0.1)
    raise AssertionError(f"never settled; last answer {str(body)[:300]}")


def test_cold_viewdata_answers_building_at_once(app, monkeypatch):
    S, cl = app
    builds: list = []
    _slow_graph_base(monkeypatch, 1.5, builds)
    t = time.monotonic()
    first = cl.get("/v1/viewdata", params={"limit": 1500})
    took = time.monotonic() - t
    body = first.json()
    assert first.status_code == 200
    assert took < 0.8, f"the cold request waited {took:.2f}s for the build"
    assert body["status"] == "building"
    assert body["graph"]["nodes"] == [] and body["graph"]["edges"] == []
    assert body["building"]["phase"] and body["building"]["elapsed"] >= 0
    # more requests while it builds: still immediate, and ONE build serves them all
    for _ in range(3):
        again = cl.get("/v1/viewdata").json()
        assert again["status"] == "building"
    ready = _poll(cl, lambda b: b.get("status") != "building")
    assert "status" not in ready or ready["status"] == "ready"
    assert len(ready["graph"]["nodes"]) >= 30
    assert len(builds) == 1, f"{len(builds)} builds for one cold start"


def test_a_failed_build_is_reported_not_hidden(app, monkeypatch):
    S, cl = app
    builds: list = []
    _slow_graph_base(monkeypatch, 0.2, builds, boom=True)
    cl.get("/v1/viewdata")
    failed = _poll(cl, lambda b: b.get("status") == "failed")
    assert "blew up" in failed["error"]
    # asking again starts a fresh build (the app's Try again), answered at once
    n = len(builds)
    retry = cl.get("/v1/viewdata").json()
    assert retry["status"] == "building"
    time.sleep(0.5)
    assert len(builds) > n


def test_opening_the_memory_prewarms_the_view(app, monkeypatch):
    S, cl = app
    builds: list = []
    _slow_graph_base(monkeypatch, 0.3, builds)
    S._warm_read_caches()                                       # what opening the memory calls
    end = time.monotonic() + 20
    while time.monotonic() < end and not S._VIEW_CACHE:
        time.sleep(0.1)
    assert S._VIEW_CACHE, "no view base was built without any /viewdata request"
    t = time.monotonic()
    body = cl.get("/v1/viewdata").json()
    assert time.monotonic() - t < 0.5
    assert body.get("status") in (None, "ready") and len(body["graph"]["nodes"]) >= 30
    assert len(builds) == 1


def test_light_read_skips_the_heavy_payloads(mem):
    S = mem
    st = S._store()
    st.ingest([_person("Light Reader")]) if hasattr(st, "ingest") else S.ingest([_person("Light Reader")])
    head = st.head_event_id()
    st._inject_raw_event(head + 1, "table_records", None, None, {"rows": ["x" * 1000] * 50})
    full = {e["event_id"]: e for e in st.read_events()}
    light = {e["event_id"]: e for e in st.read_events(light=True)}
    assert set(full) == set(light)
    assert full[head + 1]["payload"]["rows"]
    assert light[head + 1]["payload"] == {}
    for eid, e in full.items():                                 # every other kind is identical
        if e["kind"] != "table_records":
            assert light[eid]["payload"] == e["payload"]


def test_the_autonomy_fold_never_decodes_the_heavy_kinds(mem):
    S = mem
    S.ingest([_person("Fold Person")])
    st = S._store()
    head = st.head_event_id()
    st._inject_raw_event(head + 1, "table_records", None, None, {"rows": ["y" * 100] * 5})
    from canongraph.autonomy import logfold
    st._autonomy_fold = None
    st._events_memo = None
    logfold.cached(st)
    assert getattr(st, "_events_memo", None) is None, "the fold decoded the whole log"


def test_health_says_when_the_spine_is_building(mem, monkeypatch):
    S = mem
    S.ingest([_person(f"Health {i}") for i in range(5)])
    from canongraph import health, spine
    building = spine.Admission(False, set(), {}, set(), {"active": False, "building": True}, None)
    monkeypatch.setattr(spine, "admission", lambda *a, **k: building)
    rep = health.report(S, with_queues=False)
    assert rep["spine_building"] is True
    assert rep["nodes"] is None and rep["edges"] is None        # not the un-admitted population
    assert rep["documents"] is not None


def test_health_counts_the_spine_once_it_is_built(mem):
    S = mem
    S.ingest([_person(f"Health {i}") for i in range(5)])
    from canongraph import health
    rep = health.report(S, with_queues=False)
    assert not rep.get("spine_building")
    assert isinstance(rep["nodes"], int)


def test_endpoint_resolver_matches_find_endpoint_id_in_two_queries(mem):
    """The spine's fold resolved every accepted finding with 3-4 SQL statements (~5.5 s of a 7 s
    first admission on 20k findings). One snapshot of the identifier table answers them all —
    including aliases and merge chains — identically."""
    S = mem
    S.ingest([_person(f"Resolver {i:03d}") for i in range(40)])
    st = S._store()
    keys = [("person", f"Resolver {i:03d}") for i in range(40)] + [("person", "No Such Person"),
                                                                   ("organization", "Nobody")]
    # a merge chain and an alias, written straight to the identifier table
    ids = {k: st.find_endpoint_id(*k) for k in keys}
    win, lose = ids[keys[0]], ids[keys[1]]
    with st._lock:
        st._conn.execute("INSERT INTO entity_identifier (entity_type, source, source_id, entity_id) "
                         "VALUES ('person','merged_into',?,?)", (lose, win))
        st._conn.execute("INSERT INTO entity_identifier (entity_type, source, source_id, entity_id) "
                         "VALUES ('person','alias',?,?)", (st._normalize(st.derive_key("person", {st.resolution["person"][0]: "Resolver Alias"})), lose))
        st._conn.commit()
    keys.append(("person", "Resolver Alias"))
    expected = {k: st.find_endpoint_id(*k) for k in keys}
    assert expected[keys[1]] == win and expected[("person", "Resolver Alias")] == win
    n = {"q": 0}
    real_query = st.query

    def counting(*a, **k):
        n["q"] += 1
        return real_query(*a, **k)
    st.query = counting
    try:
        resolve = st.endpoint_resolver()
        got = {k: resolve(*k) for k in keys}
    finally:
        st.query = real_query
    assert got == expected
    assert n["q"] <= 2, f"{n['q']} statements for {len(keys)} lookups"
