"""cg161 — the Briefing routes: GET only reads the saved view (never computes), a person's action
shows on the next GET of the same process, the writes are gated, the build follows a new conflicts
index, and a caller holding the store lock never waits on the build. Invented names only."""
import threading
import time

import pytest
from starlette.testclient import TestClient

from canongraph.briefing import build as B, marker as M, view as V
from tests.test_cg161_briefing import S, _index, _two  # noqa: F401


def _boom(*a, **k):
    raise AssertionError("computed on the request")


def _client(S):
    return TestClient(S.build_rest_app())


def test_get_never_computes(S, monkeypatch):  # noqa: F811
    from canongraph.conflicts import service as CS
    c = _client(S)
    monkeypatch.setattr(B, "collect", _boom)
    monkeypatch.setattr(CS, "_build_base", _boom)
    r = c.get("/v1/briefing")
    assert r.status_code == 200 and r.json()["header"]["state"] == "empty"
    _two(S)
    t0 = time.monotonic()
    r = c.get("/v1/briefing")
    assert r.status_code == 200 and r.json()["header"]["state"] == "preparing"
    assert time.monotonic() - t0 < 2.0
    V.join(S)                               # the build behind it raised (logged), nothing saved
    assert V.saved(S) is None
    monkeypatch.undo()
    _index(S)
    V.build_now(S)
    monkeypatch.setattr(B, "collect", _boom)
    monkeypatch.setattr(CS, "_build_base", _boom)
    body = c.get("/v1/briefing").json()
    assert body["header"]["state"] == "ready" and body["disagrees"]
    assert body["header"]["rules_only"] is True
    V.join(S)


def _shown_within(c, line_id, seconds=20.0):
    end = time.monotonic() + seconds
    while True:
        b = c.get("/v1/briefing").json()
        if line_id in [x["id"] for x in b["disagrees"] + b["still_open"]]:
            return True
        if time.monotonic() > end:
            return False
        time.sleep(0.1)


def test_an_undone_settlement_comes_back_after_a_build_that_left_it_out(S):  # noqa: F811
    """Settle, a background build lands (without the line), Undo: the line stayed missing, because
    nothing told the read that the saved view was older than the undo."""
    _two(S)
    _index(S)
    V.build_now(S)
    c = _client(S)
    arr = next(x for x in c.get("/v1/briefing").json()["disagrees"] if x["aspect"] == "arr")
    s = c.post("/v1/conflicts/check", json={"entity_id": arr["entity_id"], "aspect": "arr",
                                            "answer": "a", "keep_value": arr["sides"][0]["value"]})
    assert s.status_code == 200, s.text
    V.join(S)
    V.build_now(S)
    assert c.post("/v1/conflicts/undo_batch", json={"batch_id": s.json()["batch_id"]}).status_code == 200
    assert _shown_within(c, arr["id"])
    V.join(S)
    builds = V._sched(S._store()).builds
    for _ in range(3):
        c.get("/v1/briefing")
    V.join(S)
    assert V._sched(S._store()).builds == builds            # one rebuild, not one per read


def test_own_actions_show_on_the_next_get(S):  # noqa: F811
    _two(S)
    _index(S)
    V.build_now(S)
    c = _client(S)
    b = c.get("/v1/briefing").json()
    arr = next(x for x in b["disagrees"] if x["aspect"] == "arr")
    other = next(x for x in b["disagrees"] if x["aspect"] != "arr")
    # Later
    r = c.post("/v1/briefing/later", json={"line_id": other["id"]}).json()
    assert r["line_id"] == other["id"] and r["back_at"]
    b = c.get("/v1/briefing").json()
    assert other["id"] not in [x["id"] for x in b["disagrees"] + b["still_open"]]
    # caught up: the new lines fold into Earlier, and Undo brings them back
    r = c.post("/v1/briefing/caught-up", json={"as_of": b["header"]["as_of"]}).json()
    assert r["marker"] and r["undo_token"]
    b2 = c.get("/v1/briefing").json()
    assert b2["header"]["since"] == r["marker"] and not b2["disagrees"]
    assert [x["id"] for x in b2["earlier"]["disagrees"]] == [arr["id"]]
    u = c.post("/v1/briefing/caught-up/undo", json={"undo_token": r["undo_token"]})
    assert u.status_code == 200 and u.json()["marker"] is None
    assert [x["id"] for x in c.get("/v1/briefing").json()["disagrees"]] == [arr["id"]]
    assert c.post("/v1/briefing/caught-up/undo",
                  json={"undo_token": r["undo_token"]}).status_code == 400
    # Settle is the conflicts check: gone on the next GET, back after its undo
    s = c.post("/v1/conflicts/check", json={"entity_id": arr["entity_id"], "aspect": "arr",
                                            "answer": "a", "keep_value": arr["sides"][0]["value"]})
    assert s.status_code == 200, s.text
    assert arr["id"] not in [x["id"] for x in c.get("/v1/briefing").json()["disagrees"]]
    c.post("/v1/conflicts/undo_batch", json={"batch_id": s.json()["batch_id"]})
    # (at once, or after the short rebuild when a build landed between the two)
    assert _shown_within(c, arr["id"])
    # client questions: recorded only
    q = c.post("/v1/briefing/client-questions", json={"line_id": arr["id"]}).json()
    assert q == {"line_id": arr["id"], "count": 1}
    assert c.post("/v1/briefing/later", json={}).status_code == 400
    V.join(S)


def test_writes_are_gated(S, monkeypatch):  # noqa: F811
    c = _client(S)
    monkeypatch.setenv("CG_READ_ONLY", "1")
    for p, body in (("/v1/briefing/caught-up", {"as_of": "2026-11-30T10:00:00Z"}),
                    ("/v1/briefing/caught-up/undo", {"undo_token": "cu:x"}),
                    ("/v1/briefing/later", {"line_id": "cq:x"}),
                    ("/v1/briefing/client-questions", {"line_id": "cq:x"})):
        assert c.post(p, json=body).status_code == 403, p
    assert c.get("/v1/briefing").status_code == 200


def test_the_briefing_follows_a_new_conflicts_index(S, monkeypatch):  # noqa: F811
    S.ingest_document("a.md", "# Larch Holdings overview, March 2026\n\nLarch Holdings "
                      "reported ARR of $38.4M.", source="a.md")
    S.ingest_document("b.md", "# Larch Holdings board pack, Q1 2026\n\nARR is $41.0M.",
                      source="b.md")
    _index(S)
    V.build_now(S)
    c = _client(S)
    assert [x["aspect"] for x in c.get("/v1/briefing").json()["disagrees"]] == ["arr"]
    S.ingest_document("e.md", "# Larch Holdings staff note, March 2026\n\nLarch Holdings has "
                      "214 employees.", source="e.md")
    S.ingest_document("f.md", "# Larch Holdings HR pack, Q1 2026\n\nThe company employs 260 "
                      "people.", source="f.md")
    _index(S)                                # the conflicts recompute finishes ...
    c.get("/v1/briefing")                    # ... and the next read asks for a briefing at once
    V.join(S)
    aspects = {x["aspect"] for x in c.get("/v1/briefing").json()["disagrees"]}
    assert aspects == {"arr", "headcount"}


def test_while_only_counts_move_a_rebuild_is_rate_limited(S, monkeypatch):  # noqa: F811
    monkeypatch.setenv("CG_BRIEFING_EVERY_S", "60")
    started = []
    monkeypatch.setattr(V, "build_now", lambda S_, wait=True: started.append(1))
    assert V.schedule(S) is True
    V.join(S)
    assert V.schedule(S) is False            # within the interval
    assert V.schedule(S, now=True) is True   # a new index does not wait
    V.join(S)
    assert len(started) == 2


def test_a_caller_holding_the_store_lock_never_waits_on_the_build(S, monkeypatch):  # noqa: F811
    """The build holds its flight and needs the store lock; a request inside the store lock
    (a writer) reads, schedules and even asks for a build: none of it waits."""
    _two(S)
    _index(S)
    V.build_now(S)
    s = S._store()
    inside, release = threading.Event(), threading.Event()
    real = B.collect
    # cg161c: with the guard gone the writer would wait on the flight forever while holding the
    # store lock (and the teardown with it). A flight that gives up after 3 s turns that hang into
    # a failure in seconds: the writer's call then takes >= 3 s.
    st = V._sched(s)

    class _Deadline:
        def __init__(self, lk):
            self.lk = lk

        def acquire(self, blocking=True, timeout=-1):
            if blocking and timeout < 0:
                timeout = 3.0
            return self.lk.acquire(blocking, timeout) if blocking else self.lk.acquire(False)

        def release(self):
            self.lk.release()
    monkeypatch.setattr(st, "lock", _Deadline(st.lock))

    def collect(S_):
        inside.set()
        release.wait(10)
        with s._lock:                        # what every store read may do
            return real(S_)
    monkeypatch.setattr(B, "collect", collect)
    builder = threading.Thread(target=V.build_now, args=(S,), daemon=True)
    builder.start()
    assert inside.wait(5)
    out = {}

    def writer():
        with s._lock:
            release.set()                    # the build now waits for the store lock we hold
            t0 = time.monotonic()
            out["read"] = V.read(S)["header"]["state"]
            out["schedule"] = V.schedule(S, now=True)
            out["build"] = V.build_now(S)
            out["took"] = time.monotonic() - t0
    w = threading.Thread(target=writer, daemon=True)
    w.start()
    w.join(10)
    builder.join(10)
    assert not w.is_alive() and not builder.is_alive(), "deadlock: briefing build vs store lock"
    assert out["took"] < 2.0, "a caller holding the store lock waited on the briefing build"
    assert out["read"] == "ready" and out["build"] is None
    V.join(S)


def test_marker_state_is_read_from_the_log_not_the_saved_view(S):  # noqa: F811
    _two(S)
    _index(S)
    V.build_now(S)
    v = V.saved(S)
    M.later(S, v["lines"][0]["id"])
    assert v is V.saved(S)                   # no rebuild needed ...
    assert v["lines"][0]["id"] not in [x["id"] for x in V.read(S)["disagrees"]]   # ... to hide it
    V.join(S)
