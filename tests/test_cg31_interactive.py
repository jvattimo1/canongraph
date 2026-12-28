"""cg31 — every interactive path answers in about a second on a large memory, while workers write.

Each fast path below must return EXACTLY what the slow path it replaced returned; these tests pin
that on small memories where both can run.

  * the dossier's contested / suggested-history values (autonomy/review.py) for ONE entity;
  * the activity feed's "re-opened" counts, evaluated only for the findings on the page;
  * passage-copy detection with memoized shingles (autonomy/independence.py);
  * the review queue's facets: a status asked for scans only that status, counted by the database;
  * the conflicts index: resolutions are an OVERLAY on the findings, a resolution that cannot move
    reliability carries the findings forward without a rebuild, and an undo of a resolution that
    wrote nothing steps the projection watermarks over its marker instead of rebuilding.

Deliberate breaks (applied, seen to fail, reverted):
  * review._disputes with `entity_id` skipping the `known["entity_id"] != entity_id` check ->
    test_dossier_disputes_for_one_entity_equal_the_whole_fold fails (another entity's row leaks);
  * activity.feed passing `among=None`'s result through an empty set -> the reopened count test
    fails (0 instead of 1);
  * service._overlay keeping the base's status (no `c2["status"] = status`) ->
    test_a_resolution_shows_at_once_without_a_rebuild fails ('open' != 'resolved');
  * service._carry_forward skipping the "only resolution events since" query ->
    test_a_foreign_write_between_is_never_carried_forward fails (the stale findings served);
  * SqliteLogStore.skip_inert_marker not checking the watermarks were at the head ->
    test_undo_of_a_plain_resolution_skips_the_rebuild_exactly fails on the lagging case.
"""
import json
import random

import pytest
from starlette.testclient import TestClient

from canongraph.autonomy import engine
from canongraph.autonomy import independence as I
from tests.autonomy_fixtures import mem  # noqa: F401


# ── autonomy: dossier, activity, independence ─────────────────────────────────────────────────

DOC_A = "Maya Okonkwo is the Chief Executive Officer of Harbor Analytics."


def _reopening_memory(S):
    engine.set_override(S, "entity", "person", "trust", "tester")
    S.ingest_document("a.md", DOC_A, source="a.md")
    S.ingest_document("c.md", "Maya Okonkwo is the Chief Operating Officer.", source="c.md")
    S.ingest_document("d.md", "Ravi Shah is the Chief Financial Officer of Harbor Analytics.",
                      source="d.md")
    S.ingest_document("e.md", "Ravi Shah is the Chief Technology Officer.", source="e.md")


def test_dossier_disputes_for_one_entity_equal_the_whole_fold(mem):
    S = mem
    _reopening_memory(S)
    from canongraph.autonomy import features as F, review as R
    ctx = F.Context(S)
    whole_c, whole_h = R.contested(ctx), R.suggested_history(ctx)
    assert whole_c, "the scenario must have a contested value"
    for e in S._store().current_entities():
        eid = e["entity_id"]
        fresh = F.Context(S)
        assert R.contested(fresh, eid) == ({eid: whole_c[eid]} if eid in whole_c else {})
        assert R.suggested_history(fresh, eid) == (
            {eid: whole_h[eid]} if eid in whole_h else {})
    maya = S.describe_entity("Maya Okonkwo")
    assert maya["property_trust"]["role"]["contested"]


def test_activity_reopened_counts_equal_the_whole_evaluation(mem):
    S = mem
    _reopening_memory(S)
    from canongraph.autonomy import activity as A
    whole = A._reopened_by(S)
    assert whole, "the scenario must re-open an automatic value"
    every = set(S._store().query("SELECT proposal_id FROM proposal")[i]["proposal_id"]
                for i in range(len(S._store().query("SELECT proposal_id FROM proposal"))))
    assert A._reopened_by(S, among=every) == whole
    some = set(list(whole)[:1])
    assert A._reopened_by(S, among=some) == {k: v for k, v in whole.items() if k in some}
    assert A._reopened_by(S, among=set()) == {}
    feed = A.feed(S, limit=50)
    assert sum(e["counts"].get("reopened", 0) for e in feed["entries"]) >= 1


def _reference_passage_copied(ctx_a, ctx_b):
    for a in ctx_a:
        sa = I.shingles(a, 3)
        if len(sa) < 4:
            continue
        for b in ctx_b:
            sb = I.shingles(b, 3)
            if len(sb) >= 4 and I.jaccard(sa, sb) >= I.PASSAGE_COPY:
                return True
    return False


def test_memoized_passage_copies_match_the_reference():
    rng = random.Random(31)
    words = "the company reported revenue growth of ten percent in the quarter across all " \
            "regions while churn fell and the board approved the plan".split()
    for _ in range(300):
        def ctx():
            return " ".join(rng.choice(words) for _ in range(rng.randint(0, 30)))
        a = [ctx() for _ in range(rng.randint(0, 3))]
        b = [ctx() for _ in range(rng.randint(0, 3))]
        if rng.random() < 0.3 and a:
            b.append(a[0])
        assert I.passage_copied(a, b) == _reference_passage_copied(a, b)
        assert I.passage_copied(a, b) == _reference_passage_copied(a, b)     # from the memo
    got = I._shingles_memo("one two three four", 3)
    assert isinstance(got, frozenset) and got == I.shingles("one two three four", 3)


def test_vector_minhash_is_the_reference():
    rng = random.Random(61)
    edge = [0, (1 << 64) - 1, I._PRIME, I._PRIME - 1, I._PRIME + 1, 1 << 61, (1 << 62) + 5]
    for n in (1, 2, 3, 17, 500, 4000):
        hs = [rng.getrandbits(64) for _ in range(n)] + edge
        assert I._minhash_vector(hs) == I._minhash_reference(hs)
    text = " ".join(rng.choice(["alpha", "beta", "gamma", "delta", "eps"]) for _ in range(300))
    I._MINHASH_MEMO.clear()
    assert I.minhash(text) == I._minhash_reference(
        [int.from_bytes(__import__("hashlib").blake2b(s.encode(), digest_size=8).digest(), "big")
         for s in I.shingles(text, 5)])


# ── the review queue's facets ────────────────────────────────────────────────────────────────

def test_faceted_pending_queue_equals_the_scanned_path(mem, monkeypatch):
    S = mem
    _reopening_memory(S)
    S.propose(origin="duplicate", change={"kind": "merge", "entity_type": "organization",
                                          "winner_key": "a", "loser_key": "b"},
              rationale="probable duplicate")
    c = TestClient(S.build_rest_app())
    fast = c.get("/v1/proposals", params={"status": "pending", "facets": "1",
                                          "limit": "50"}).json()
    store_cls = type(S._store())
    monkeypatch.delattr(store_cls, "proposal_status_counts")
    slow = c.get("/v1/proposals", params={"status": "pending", "facets": "1",
                                          "limit": "50"}).json()
    assert fast["facets"] == slow["facets"]
    assert [r["proposal_id"] for r in fast["proposals"]] == \
        [r["proposal_id"] for r in slow["proposals"]]
    assert fast["proposals"] == slow["proposals"]
    for k in ("matched", "scan_truncated", "salience", "reconcile"):
        assert fast[k] == slow[k], k
    # `scanned` now counts the rows of the asked status read, not every status's
    assert fast["scanned"] == fast["facets"]["status"]["pending"] <= slow["scanned"]
    assert fast["facets"]["status"]["pending"] >= 1


# ── the conflicts index: overlay, carry-forward, inert undo ─────────────────────────────────

A = ("# Acme Corp overview, March 2026\n\nAcme Corp reported ARR of $38.4M. Revenue in FY2025 "
     "was $30M. Acme Corp has 214 employees.")
B = ("# Acme Corp board pack, Q1 2026\n\nARR is $41.0M. Revenue in FY2025 was $30.2M. Net "
     "revenue in FY2025 was $27M. The company employs about 220 people.")


@pytest.fixture()
def C(tmp_path, monkeypatch):
    monkeypatch.setenv("CANONGRAPH_HOME", str(tmp_path / "home"))
    for v in ("CG_TOPOLOGY", "CG_DATA_DIR", "CG_BACKEND", "CANONGRAPH_PROFILE", "CG_READ_ONLY",
              "CG_TOKENS", "CG_AUTH_TOKEN", "CG_SPOTTER", "CG_EXTRACTION_MODE"):
        monkeypatch.delenv(v, raising=False)
    from canongraph import profile as P
    import canongraph.server as Srv
    P.create_profile("c", topology_src="canongraph/topologies/universal.yaml")
    P.set_active_profile("c")
    Srv._reset_backend()
    Srv.ingest([{"kind": "entity", "entity_type": "organization", "entity_key": "Acme Corp",
                 "payload": {"properties": {"name": "Acme Corp"}}}])
    Srv.ingest_document("a.md", A, source="a.md")
    Srv.ingest_document("b.md", B, source="b.md")
    yield Srv
    Srv._reset_backend()


def _fresh(S):
    """The index a process that never saw this memory builds."""
    import os
    from canongraph.conflicts import service
    s = S._store()
    s._conflicts_index = None
    s._conflicts_overlay = None
    d = os.path.join(os.path.dirname(s.db_path), "derived", "conflicts_index.json")
    if os.path.exists(d):
        os.remove(d)
    return json.loads(json.dumps(service.index(S)["conflicts"], sort_keys=True))


def _plain(idx):
    return json.loads(json.dumps(idx["conflicts"], sort_keys=True))


def _count_builds(monkeypatch):
    from canongraph.conflicts import detect as D
    calls = []
    real = D.compare_all

    def counting(*a, **k):
        calls.append(1)
        return real(*a, **k)
    monkeypatch.setattr(D, "compare_all", counting)
    return calls


def _arr(S):
    from canongraph.conflicts import service
    return next(c for c in service.index(S)["conflicts"] if c["aspect"] == "arr")


def test_a_resolution_shows_at_once_without_a_rebuild(C, monkeypatch):
    from canongraph.conflicts import service
    c = _arr(C)
    builds = _count_builds(monkeypatch)
    cl = TestClient(C.build_rest_app())
    for res in ("not_a_conflict", "both_valid"):
        r = cl.post("/v1/conflicts/resolve", json={"id": c["id"], "resolution": res})
        assert r.status_code == 200, r.text
        got = service.index(C)["by_id"][c["id"]]
        assert got["status"] == "resolved" and got["resolution"]["resolution"] == res
        assert cl.get("/v1/conflicts").json()["total"] == 0
        assert builds == [], "a plain resolution must not rebuild the findings"
        assert _plain(service.index(C)) == _fresh(C)
        builds.clear()
        assert cl.post("/v1/conflicts/undo", json={"id": c["id"]}).status_code == 200
        assert service.index(C)["by_id"][c["id"]]["status"] == "open"
        assert builds == []
        assert _plain(service.index(C)) == _fresh(C)
        builds.clear()


def test_a_reliability_resolution_is_exact_outside_the_desktop_engine(C, monkeypatch):
    from canongraph.conflicts import service
    c = _arr(C)
    side = next(i for i, sd in enumerate(c["sides"]) if sd["doc_id"] == "a.md")
    builds = _count_builds(monkeypatch)
    service.resolve(C, c["id"], "source_outdated", "joe", outdated=side)
    got = _plain(service.index(C))
    assert builds, "reliability moved: the findings are rebuilt"
    assert got == _fresh(C)
    service.undo(C, c["id"], "joe")
    assert _plain(service.index(C)) == _fresh(C)


def test_a_foreign_write_between_is_never_carried_forward(C, monkeypatch):
    """Another process appends ONE event while this one would carry the findings forward: the
    counts add up, but the event is not a resolution — nothing is carried."""
    from canongraph.conflicts import service
    from canongraph.viewer import _open_log_store
    s = C._store()
    c = _arr(C)
    pre = service._sig(s)
    base = s._conflicts_index[1]
    log = _open_log_store(C._resolved())
    try:
        log.append_events([{"kind": "entity", "entity_type": "organization",
                            "entity_key": "Other Co",
                            "payload": {"properties": {"name": "Other Co"}}}])
    finally:
        log.close()
    assert service._carry_forward(C, s, pre) is False
    assert s._conflicts_index[0] == pre and s._conflicts_index[1] is base
    builds = _count_builds(monkeypatch)
    service.resolve(C, c["id"], "not_a_conflict", "joe")
    assert _plain(service.index(C)) == _fresh(C)
    assert builds, "the memory changed: the findings are rebuilt, never carried"


def _snap(S):
    s = S._store()
    q = lambda sql: [tuple(r.values()) for r in s.query(sql)]  # noqa: E731
    return {"entity": q("SELECT entity_id, entity_type, natural_key, properties FROM entity "
                        "ORDER BY entity_id"),
            "rel": q("SELECT rel_key, from_entity_id, to_entity_id, properties FROM relationship "
                     "ORDER BY rel_key, from_entity_id, to_entity_id"),
            "mention": q("SELECT * FROM mention ORDER BY 1, 2, 3"),
            "proposal": q("SELECT proposal_id, status FROM proposal ORDER BY proposal_id")}


def test_undo_of_a_plain_resolution_skips_the_rebuild_exactly(C, monkeypatch):
    from canongraph import project
    from canongraph.conflicts import service
    s = C._store()
    c = _arr(C)
    service.resolve(C, c["id"], "not_a_conflict", "joe")
    s.read_events()                                   # the decoded memo is current
    rebuilt = []
    real = project.Projector.rebuild_from_log
    monkeypatch.setattr(project.Projector, "rebuild_from_log",
                        lambda self, *a, **k: (rebuilt.append(1), real(self, *a, **k))[1])
    service.undo(C, c["id"], "joe")
    assert rebuilt == [], "an inert undo steps over its marker"
    head = s.head_event_id()
    assert s._materialized_watermark() == head and s.projected_watermark() == head
    kept = s.read_events()
    s._events_light_memo = None        # cg230: the kept decode is the lean one
    assert kept == s.read_events(), "the kept decoded log is the log"
    before = _snap(C)
    monkeypatch.setattr(project.Projector, "rebuild_from_log", real)
    C._projector().rebuild_from_log(floor=C._demote_floor())
    assert _snap(C) == before, "a full rebuild changes nothing"
    # LAGGING: an event still waits to be applied -> the marker is never stepped over
    service.resolve(C, c["id"], "not_a_conflict", "joe")
    rid = service._resolution_events(s, c["id"])[-1]["event_id"]
    pre = service._sig(s)
    s.query("UPDATE projection_state SET last_projected_event_id = last_projected_event_id - 1 "
            "WHERE id = 1")
    s.purge_events([rid], "conflict_resolution_undone", {
        "conflict_id": c["id"], "actor": "joe", "at": "2026-10-02T00:00:00+00:00",
        "resolution": "not_a_conflict"})
    assert s.skip_inert_marker(pre[0]) is False
    assert s.projected_watermark() == pre[0] - 1


def test_in_the_desktop_engine_a_resolution_never_waits_for_the_worker(C, monkeypatch):
    """Process mode: the worker has written since the findings were built (the stale ones are
    served); a person resolves -> the listing shows it at once, nothing is rebuilt on the
    request, and the worker is asked only when reliability moved."""
    from canongraph import derived
    from canongraph.conflicts import service
    from canongraph.viewer import _open_log_store
    c = _arr(C)
    monkeypatch.setenv("CG_EXTRACTION_MODE", "process")
    asked = []
    monkeypatch.setattr(derived, "request", lambda S_, name, force=False: asked.append(force))
    log = _open_log_store(C._resolved())
    try:
        log.append_events([{"kind": "entity", "entity_type": "organization",
                            "entity_key": "Other Co",
                            "payload": {"properties": {"name": "Other Co"}}}])
    finally:
        log.close()
    builds = _count_builds(monkeypatch)
    cl = TestClient(C.build_rest_app())
    assert cl.get("/v1/conflicts").json()["total"] >= 1
    r = cl.post("/v1/conflicts/resolve", json={"id": c["id"], "resolution": "not_a_conflict"})
    assert r.status_code == 200
    assert cl.get("/v1/conflicts").json()["total"] == 0
    assert service.index(C, allow_stale=True)["by_id"][c["id"]]["status"] == "resolved"
    assert builds == []
    assert True not in asked
    side = next(i for i, sd in enumerate(c["sides"]) if sd["doc_id"] == "a.md")
    cl.post("/v1/conflicts/undo", json={"id": c["id"]})
    assert builds == []
    cl.post("/v1/conflicts/resolve", json={"id": c["id"], "resolution": "source_outdated",
                                           "outdated": side})
    assert builds == [] and True in asked


def test_the_log_carries_its_read_index(C):
    s = C._store()
    names = {r["name"] for r in s.query("SELECT name FROM sqlite_master WHERE type='index'")}
    assert "event_log_kind_pid_idx" in names
    plan = " ".join(str(tuple(r.values())) for r in s.query(
        "EXPLAIN QUERY PLAN SELECT event_id FROM event_log WHERE kind='proposal_created' AND "
        "json_extract(payload, '$.proposal_id') IN ('x')"))
    assert "event_log_kind_pid_idx" in plan


# ── the graph view: one base for every filter and page ──────────────────────────────────────

def test_one_graph_base_serves_every_filter_and_page(C, monkeypatch):
    from canongraph import viewer
    import canongraph.server as Srv
    C.ingest([{"kind": "entity", "entity_type": "person", "entity_key": "Dana Reyes",
               "payload": {"properties": {"name": "Dana Reyes"}}}])
    Srv._VIEW_CACHE.clear()
    built = []
    real = viewer.graph_base
    monkeypatch.setattr(viewer, "graph_base", lambda *a, **k: (built.append(1), real(*a, **k))[1])
    cl = TestClient(C.build_rest_app())
    full = cl.get("/v1/viewdata", params={"limit": "400"}).json()
    some = cl.get("/v1/viewdata", params={"limit": "400", "types": "organization,person"}).json()
    page = cl.get("/v1/viewdata", params={"limit": "1", "offset": "1"}).json()
    assert built == [1], "one whole-graph build serves every filter and page"
    want = sorted((n for n in full["graph"]["nodes"] if n["type"] in ("organization", "person")),
                  key=lambda n: (-n["degree"], str(n["id"])))
    assert [n["id"] for n in some["graph"]["nodes"]] == [n["id"] for n in want]
    kept = {n["id"] for n in want}
    assert some["graph"]["edges"] == [e for e in full["graph"]["edges"]
                                      if e["from"] in kept and e["to"] in kept]
    assert some["graph"]["counts"] == full["graph"]["counts"]
    order = sorted(full["graph"]["nodes"], key=lambda n: (-n["degree"], str(n["id"])))
    assert [n["id"] for n in page["graph"]["nodes"]] == [order[1]["id"]]
    # a page never changes the shared base (the server annotates and serializes pages)
    vb = Srv._view_base_cached(C._resolved().data_dir)
    pg = viewer.view_page(vb, types=["organization", "person"], limit=400)
    pg["graph"]["nodes"][0]["label"] = "changed"
    pg["graph"]["edges"] and pg["graph"]["edges"][0].update({"rel": "changed"})
    again = viewer.view_page(vb, types=["organization", "person"], limit=400)
    assert again["graph"]["nodes"][0]["label"] != "changed"
    assert all(e["rel"] != "changed" for e in again["graph"]["edges"])
    # a write moves the log: the next request builds again
    C.ingest([{"kind": "entity", "entity_type": "person", "entity_key": "Ravi Shah",
               "payload": {"properties": {"name": "Ravi Shah"}}}])
    assert any(n["label"] == "Ravi Shah" for n in cl.get("/v1/viewdata").json()["graph"]["nodes"])
    assert built == [1, 1]


# ── the Conflicts view at hundreds of items: clusters, kinds, one decision for many ───────────

def _copies(C):
    C.ingest_document("a2.md", A.replace("overview", "overview (copy)"), source="a2.md")


def test_near_duplicates_collapse_and_resolve_together(C):
    from canongraph.conflicts import service
    _copies(C)
    cl = TestClient(C.build_rest_app())
    flat = cl.get("/v1/conflicts", params={"limit": "200"}).json()
    col = cl.get("/v1/conflicts", params={"limit": "200", "collapse": "1"}).json()
    arr = [c for g in flat["groups"] for c in g["conflicts"] if c["aspect"] == "arr"]
    assert len(arr) == 2, "two copies of one document disagree with the board pack twice"
    rep = next(c for g in col["groups"] for c in g["conflicts"] if c["aspect"] == "arr")
    assert rep["similar"] == 1 and set([rep["id"], *rep["similar_ids"]]) == {c["id"] for c in arr}
    assert col["total"] == flat["total"] and col["clusters"] < col["total"]
    assert flat["by_aspect"].get("arr") == 2
    r = cl.post("/v1/conflicts/resolve_batch", json={
        "ids": [rep["id"], *rep["similar_ids"]], "resolution": "pick", "keep_value": "$41.0M"})
    assert r.status_code == 200, r.text
    out = r.json()
    assert out["resolved"] == 2 and out["skipped"] == 0
    idx = service.index(C)
    for c in arr:
        got = idx["by_id"][c["id"]]
        assert got["status"] == "resolved"
        assert got["sides"][got["resolution"]["pick"]]["value"] == "$41.0M"
    assert cl.post("/v1/conflicts/undo_batch", json={"batch_id": out["batch_id"]}).json()[
        "undone"] == 2
    assert all(service.index(C)["by_id"][c["id"]]["status"] == "open" for c in arr)
    assert _plain(service.index(C)) == _fresh(C)


def test_dismiss_all_of_one_kind_is_one_undoable_decision(C, monkeypatch):
    from canongraph import project
    from canongraph.conflicts import service
    _copies(C)
    cl = TestClient(C.build_rest_app())
    n = cl.get("/v1/conflicts").json()["by_aspect"]["arr"]
    builds = _count_builds(monkeypatch)
    r = cl.post("/v1/conflicts/resolve_batch", json={
        "filter": {"verdict": "conflict", "aspect": "arr"}, "resolution": "not_a_conflict"})
    assert r.status_code == 200 and r.json()["resolved"] == n
    after = cl.get("/v1/conflicts").json()
    assert after["by_aspect"].get("arr", 0) == 0
    assert builds == [], "dismissing a kind never rebuilds the findings"
    assert _plain(service.index(C)) == _fresh(C)
    builds.clear()
    rebuilt = []
    real = project.Projector.rebuild_from_log
    monkeypatch.setattr(project.Projector, "rebuild_from_log",
                        lambda self, *a, **k: (rebuilt.append(1), real(self, *a, **k))[1])
    cl.post("/v1/conflicts/undo_batch", json={"batch_id": r.json()["batch_id"]})
    assert rebuilt == [] and builds == []
    assert cl.get("/v1/conflicts").json()["by_aspect"]["arr"] == n
    # a filter that names no kind is refused: "dismiss everything" is not one click
    bad = cl.post("/v1/conflicts/resolve_batch", json={"filter": {"verdict": "conflict"},
                                                       "resolution": "not_a_conflict"})
    assert bad.status_code == 400


def test_a_plain_resolution_leaves_the_other_views_readable(C, monkeypatch):
    """Process mode: resolving a conflict "not a conflict" writes no fact and moves no
    reliability, so the review queue (read cache) and the autonomy Context are not rebuilt by it;
    "source outdated" does move reliability, so the Context is.

    Deliberate break (applied, seen to fail, reverted): service._UNMOVED without
    "read:proposals" -> the queue was rebuilt after the plain resolution (2 builds, not 1)."""
    from canongraph import derived, readcache
    from canongraph.conflicts import service
    monkeypatch.setenv("CG_EXTRACTION_MODE", "process")
    monkeypatch.setattr(derived, "request", lambda *a, **k: None)
    c = _arr(C)                  # first: on a loaded machine building the findings takes a while
    import time as _t
    deadline = _t.time() + 60    # the fixture's documents are extracted in a background thread:
    while not C.extraction_status().get("idle", True) and _t.time() < deadline:
        _t.sleep(0.1)            # its writes are this process's own and would rebuild every view
    readcache.clear()
    # cg34: the stale-serving path refreshes in a BACKGROUND thread (readcache._refresh), which
    # also calls `build` — racing the assert below; any timing change flipped this test. What
    # it guards is the SYNCHRONOUS rebuild, so the background refresh is not started here.
    monkeypatch.setattr(readcache, "_refresh", lambda *a, **k: None)
    built = []
    readcache.cached(C, "proposals", "k", lambda: built.append(1) or {"ok": 1})
    service.resolve(C, c["id"], "not_a_conflict", "joe")
    readcache.cached(C, "proposals", "k", lambda: built.append(1) or {"ok": 1})
    assert built == [1], "a plain resolution rebuilt the review queue"
    from canongraph.autonomy import features as F
    ctx = F.Context.shared(C)
    service.undo(C, c["id"], "joe")
    assert F.Context.shared(C) is ctx
    side = next(i for i, sd in enumerate(c["sides"]) if sd["doc_id"] == "a.md")
    service.resolve(C, c["id"], "source_outdated", "joe", outdated=side)
    assert F.Context.shared(C) is not ctx, "reliability moved: the Context is rebuilt"
