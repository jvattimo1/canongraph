"""cg38 — the Graph tab and the entity panel never wait for a rebuild.

Measured on a large memory (8,800 entities) with a curator deciding every ~2 s and an extract worker
writing: /viewdata took 20-80 s and /entity/{id} 10-25 s, because every write by THIS process
(the curator's MCP decisions, a person's accept) made the next request rebuild the whole graph
snapshot — and the trust index, and the autonomy Context — under one lock.

Deliberate breaks (applied, seen to fail, reverted):
  * `_view_base_cached` serving stale only when `_derived.external_only` (the old rule)
      -> test_own_writes_never_make_a_request_wait_for_a_rebuild fails (the slow build is awaited);
  * `_view_apply_changes` returning `vb` unchanged
      -> test_a_persons_own_change_shows_in_the_stale_snapshot fails (the new entity is missing);
  * `_view_apply_changes` without the `merged` branch
      -> test_a_merge_shows_in_the_stale_snapshot_before_the_rebuild_lands fails (the loser stays);
  * `_view_request_refresh` starting a thread per call
      -> test_rebuilds_are_single_flight_and_coalesced fails (more than two builds);
  * `_describe_entity_impl` ignoring `evidence_limit`
      -> test_entity_pages_cap_the_first_response_and_the_sections_continue it fails.
"""
import threading
import time

import pytest
from starlette.testclient import TestClient

from tests.autonomy_fixtures import mem  # noqa: F401

N = 60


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
    S.ingest([_person(f"Person {i:03d}") for i in range(N)])
    _settle()                      # cg43: opening the memory prewarms the view — let that finish
    S._VIEW_CACHE.clear()
    S._VIEW_STATE.clear()
    S._VIEW_PATCHED.clear()
    S._WARMED.clear()
    yield S, TestClient(S.build_rest_app())
    # the engine's own background threads must be done before the memory is torn down
    deadline = time.monotonic() + 15
    while time.monotonic() < deadline and any(
            t.is_alive() and t.name in ("cg-viewdata-refresh", "cg-warm", "cg-trust-refresh",
                                        "cg-ctx-refresh") for t in threading.enumerate()):
        time.sleep(0.05)


def _ready(cl):
    """cg43: the first /viewdata with no snapshot answers `building` at once and the build runs in
    the background — wait for it (what these tests used to get by blocking)."""
    end = time.monotonic() + 30
    while True:
        body = cl.get("/v1/viewdata").json()
        if body.get("status") != "building":
            return body
        assert time.monotonic() < end, "the first snapshot never arrived"
        time.sleep(0.05)


def _slow_graph_base(monkeypatch, seconds, builds):
    from canongraph import viewer
    real = viewer.graph_base

    def slow(*a, **k):
        builds.append(time.monotonic())
        time.sleep(seconds)
        return real(*a, **k)
    monkeypatch.setattr(viewer, "graph_base", slow)


def test_own_writes_never_make_a_request_wait_for_a_rebuild(app, monkeypatch):
    S, cl = app
    _ready(cl)                                                 # the first one builds (nothing to serve)
    builds: list = []
    _slow_graph_base(monkeypatch, 1.5, builds)
    for i in range(4):
        S.ingest([_person(f"Curator Wrote {i}")])              # a write by THIS process, each time
        t = time.monotonic()
        body = cl.get("/v1/viewdata", params={"types": "person"}).json()
        took = time.monotonic() - t
        assert took < 0.6, f"request {i} waited {took:.2f}s for a rebuild"
        assert body["stale_seconds"] >= 0 and body["refreshing"] is True
    time.sleep(0.2)


def test_a_persons_own_change_shows_in_the_stale_snapshot(app, monkeypatch):
    S, cl = app
    _ready(cl)
    _slow_graph_base(monkeypatch, 2.0, [])
    S.ingest([_person("Ravi Shah"),
              {"kind": "entity", "entity_type": "person", "entity_key": "Person 001",
               "payload": {"properties": {"name": "Person 001", "role": "CFO"}}}])
    t = time.monotonic()
    body = cl.get("/v1/viewdata").json()
    assert time.monotonic() - t < 0.6
    labels = {n["label"]: n for n in body["graph"]["nodes"]}
    assert "Ravi Shah" in labels, "the new entity must show without waiting for the rebuild"
    assert labels["Person 001"]["props"].get("role") == "CFO"
    assert body["graph"]["counts"]["nodes"] == len(body["graph"]["nodes"]) == N + 1


def test_rebuilds_are_single_flight_and_coalesced(app, monkeypatch):
    S, cl = app
    _ready(cl)
    builds: list = []
    _slow_graph_base(monkeypatch, 0.6, builds)
    monkeypatch.setattr(S, "VIEW_REFRESH_AFTER", 0.2)
    S.ingest([_person("Writer 0")])
    ts = [threading.Thread(target=lambda: cl.get("/v1/viewdata")) for _ in range(12)]
    for t in ts:
        t.start()
    for t in ts:
        t.join()
    deadline = time.monotonic() + 8
    while time.monotonic() < deadline and S._VIEW_STATE[S._resolved().data_dir]["building"]:
        time.sleep(0.05)
    assert 1 <= len(builds) <= 2, f"{len(builds)} rebuilds for 12 requests: not single-flight"
    # and the refreshed snapshot is what the next request gets
    assert cl.get("/v1/viewdata").json().get("stale_seconds") is None


def test_no_snapshot_yet_means_one_shared_build(app, monkeypatch):
    S, cl = app
    builds: list = []
    _slow_graph_base(monkeypatch, 0.5, builds)
    out = []
    ts = [threading.Thread(target=lambda: out.append(cl.get("/v1/viewdata").status_code))
          for _ in range(5)]
    for t in ts:
        t.start()
    for t in ts:
        t.join()
    assert out == [200] * 5
    _ready(cl)
    assert len(builds) == 1


def test_a_merge_shows_in_the_stale_snapshot_before_the_rebuild_lands(app, monkeypatch):
    """The loser's node and edges go, its relationships appear on the winner, degrees follow —
    patched into the stale snapshot, so the person who merged sees it at once."""
    S, cl = app
    S.ingest([{"kind": "entity", "entity_type": "organization", "entity_key": f"Firm {i}",
               "payload": {"properties": {"name": f"Firm {i}"}}} for i in range(3)])
    S.ingest([{"kind": "relationship", "payload": {
        "rel_key": "advises", "from_type": "organization", "from_key": "Firm 1",
        "to_type": "organization", "to_key": "Firm 2"}}])
    _ready(cl)
    _slow_graph_base(monkeypatch, 3.0, [])
    s = S._store()
    with s.write_lock():
        s.append_events([{"kind": "merge", "actor": "t", "payload": {
            "entity_type": "organization", "winner_key": "Firm 0", "loser_key": "Firm 1",
            "actor": "t"}}])
        S._fold_merge()
    t = time.monotonic()
    body = cl.get("/v1/viewdata").json()
    assert time.monotonic() - t < 0.8 and body["refreshing"] is True
    labels = {n["label"]: n for n in body["graph"]["nodes"]}
    assert "Firm 1" not in labels and "Firm 0" in labels
    assert [(e["from"], e["to"]) for e in body["graph"]["edges"] if e["kind"] == "rel"] == \
        [(labels["Firm 0"]["id"], labels["Firm 2"]["id"])]
    assert labels["Firm 0"]["degree"] == 1 and labels["Firm 2"]["degree"] == 1
    assert body["graph"]["counts"]["nodes"] == N + 2 and body["graph"]["counts"]["relationships"] == 1


def test_a_retraction_is_left_to_the_rebuild(app, monkeypatch):
    """Nothing in the delta says what a retraction removed: the stale snapshot is served, flagged,
    and the refresh replaces it."""
    S, cl = app
    _ready(cl)
    _slow_graph_base(monkeypatch, 0.3, [])
    S._retract_entity("person", "Person 001")
    body = cl.get("/v1/viewdata").json()
    assert body["refreshing"] is True
    deadline = time.monotonic() + 8
    while time.monotonic() < deadline:
        body = cl.get("/v1/viewdata").json()
        if body.get("stale_seconds") is None:
            break
        time.sleep(0.1)
    assert "Person 001" not in {n["label"] for n in body["graph"]["nodes"]}


# ── the dossier ──────────────────────────────────────────────────────────────────────────────

def _hub(S, n_rels=7):
    S.ingest([_person("Hub Person")] + [
        {"kind": "entity", "entity_type": "organization", "entity_key": f"Org {i}",
         "payload": {"properties": {"name": f"Org {i}"}}} for i in range(n_rels)])
    S.ingest([{"kind": "relationship", "payload": {
        "rel_key": "advises", "from_type": "organization", "from_key": f"Org {i}",
        "to_type": "organization", "to_key": f"Org {(i + 1) % n_rels}"}} for i in range(n_rels)])


def test_entity_pages_cap_the_first_response_and_the_sections_continue_it(app):
    S, cl = app
    _hub(S)
    org = S._store().find_endpoint_id("organization", "Org 0")
    # cited facts: three citations for one entity
    S.ingest_document("d.md", "Org 0 is a firm. Org 0 advises Org 1. Org 0 again.", source="d.md")
    for i, phrase in enumerate(("Org 0 is a firm", "Org 0 advises Org 1", "Org 0 again")):
        passage = S.search(phrase, top_k=1)["passages"][0]
        r = S.propose(origin="document_extraction",
                      change={"kind": "entity", "entity_type": "organization",
                              "properties": {"name": "Org 0", "note": str(i)}},
                      evidence=[{"chunk_id": passage["chunk_id"], "doc_id": passage["doc_id"],
                                 "char_start": passage["char_start"], "char_end": passage["char_end"]}])
        S.accept_proposal(r["proposal_id"], actor="t")
    full = cl.get(f"/v1/entity/{org}").json()
    assert len(full["evidence"]) == full["evidence_total"] >= 3
    first = cl.get(f"/v1/entity/{org}", params={"evidence_limit": 1}).json()
    assert len(first["evidence"]) == 1 and first["evidence_truncated"] is True
    assert first["evidence_total"] == full["evidence_total"]
    got = list(first["evidence"])
    off = len(got)
    while True:
        page = cl.get(f"/v1/entity/{org}", params={"section": "evidence", "offset": off,
                                                    "limit": 1}).json()
        assert page["found"] and page["section"] == "evidence" and page["total"] == full["evidence_total"]
        got += page["items"]
        if page["next_offset"] is None:
            break
        off = page["next_offset"]
    assert [e["evidence_id"] for e in got] == [e["evidence_id"] for e in full["evidence"]]
    assert all("quote" in e for e in got)
    # relations
    n1 = cl.get(f"/v1/entity/{org}", params={"section": "neighbors", "limit": 1}).json()
    assert n1["total"] == full["neighbors_total"] and len(n1["items"]) == 1
    assert n1["items"][0]["entity_id"] == full["neighbors"][0]["entity_id"]
    # history is newest first, and a bad section is a 400
    h = cl.get(f"/v1/entity/{org}", params={"section": "history"}).json()
    assert [x["event_id"] for x in h["items"]] == [x["event_id"] for x in reversed(full["history"])]
    assert cl.get(f"/v1/entity/{org}", params={"section": "nope"}).status_code == 400
    assert cl.get("/v1/entity/organization:nope", params={"section": "evidence"}).status_code == 404


def test_the_entity_index_equals_the_scan_it_replaced(app):
    S, _cl = app
    s = S._store()
    S.ingest([{"kind": "entity", "entity_type": "person", "entity_key": "Person 003",
               "payload": {"properties": {"name": "Person 003", "role": "CEO"}}, "confidence": 0.9}])
    S.ingest([{"kind": "entity", "entity_type": "person", "entity_key": "Person 003",
               "payload": {"properties": {"name": "Person 003", "role": "CFO", "email": "a@b.c"}}}])

    def scan(etype, key):
        out = []
        for ev in s._translated_events():
            if ev["kind"] != "entity" or ev["entity_type"] != etype:
                continue
            props = (ev["payload"] or {}).get("properties", {})
            d = s.derive_key(etype, props)
            if (d if d is not None else ev["entity_key"]) == key:
                out.append(ev["event_id"])
        return out
    for e in s.current_entities()[:25]:
        key = e["natural_key"]
        assert [r["event_id"] for r in s.entity_history("person", key)] == scan("person", key)
        assert sorted(r["event_id"] for r in s.entity_provenance("person", key)) == scan("person", key)
    # appends extend the index in place; the answers stay right
    before = s._entity_event_index()
    S.ingest([{"kind": "entity", "entity_type": "person", "entity_key": "Person 003",
               "payload": {"properties": {"name": "Person 003", "role": "COO"}}}])
    assert s._entity_event_index() is before, "an append must extend the index, not rebuild it"
    assert [r["event_id"] for r in s.entity_history("person", "name=person 003")] == \
        scan("person", "name=person 003")
    assert s.entity_property_confidence("person", "name=person 003")["role"] is None


def test_the_trust_index_memo_changes_nothing(mem):
    from canongraph.autonomy import trust
    S = mem
    S.ingest_document("a.md", "Maya Okonkwo is the Chief Executive Officer of Harbor Analytics.",
                      source="a.md")
    for p in S.list_proposals("pending", None, 100)["proposals"]:
        S.accept_proposal(p["proposal_id"])
    s = S._store()
    from canongraph.autonomy import logfold
    f = logfold.cached(s)
    memo = trust.TrustIndex(s, f)
    plain = trust.TrustIndex.__new__(trust.TrustIndex)
    real = trust._LookupMemo
    try:
        trust._LookupMemo = lambda store: store           # the unmemoized lookups
        plain.__init__(s, f)
    finally:
        trust._LookupMemo = real
    assert memo.entities == plain.entities and memo.props == plain.props and memo.rels == plain.rels


def test_the_log_carries_the_dossier_indexes(mem):
    s = mem._store()
    names = {r["name"] for r in s.query("SELECT name FROM sqlite_master WHERE type='index'")}
    assert "entity_type_key_idx" in names
    plan = " ".join(str(tuple(r.values())) for r in s.query(
        "EXPLAIN QUERY PLAN SELECT * FROM entity WHERE entity_type='person' AND "
        "natural_key='name=x'"))
    assert "entity_type_key_idx" in plan
    # the other dossier reads were already keyed: pin it so a schema change cannot scan them
    for sql, idx in (
            ("SELECT * FROM assertion_evidence WHERE entity_id='a' ORDER BY evidence_id",
             "assertion_evidence_entity_idx"),
            ("SELECT DISTINCT doc_id FROM mention WHERE entity_id='a'", "mention_entity_idx"),
            ("SELECT COUNT(*), MAX(event_id) FROM event_log WHERE kind IN ('document','merge')",
             "event_log_kind_")):                    # cg290 added a second index led by kind: either is a keyed read
        got = " ".join(str(tuple(r.values())) for r in s.query("EXPLAIN QUERY PLAN " + sql))
        assert idx in got, f"{sql} no longer uses {idx}: {got}"


def test_background_threads_step_aside_for_a_waiting_request():
    """A marked thread does not take the store lock while a request is waiting for it (bounded)."""
    from canongraph import bgpriority as bgp
    out = {}

    def bg():
        bgp.mark()
        t = time.monotonic()
        bgp.yield_to_foreground()
        out["waited"] = time.monotonic() - t
    bgp.entering()
    th = threading.Thread(target=bg)
    th.start()
    time.sleep(0.05)
    bgp.leaving()
    th.join()
    assert 0.04 < out["waited"] < 0.5
    t = time.monotonic()
    bgp.yield_to_foreground()                  # the main thread is not marked: never waits
    assert time.monotonic() - t < 0.01
