"""cg166 — the first minutes after launch on a large project: nothing queues on one holder.

Items: (1) GET /v1/briefing makes no query for the document list; (2) the job store's reads never
wait on its lock and the documents list asks only for its rows; (3) opening a project only opens
it; (4) first answers are the last run's saved value or "building", computed behind one at a time;
(5) the Briefing keeps its last view while a new conflicts base is built; (6) a launch storm on an
invented 1,500-document project. Invented data only ("Larch", "Birch")."""
import asyncio
import json
import os
import sqlite3
import threading
import time

import pytest

from tests.test_cg161_briefing import S, _two, _index  # noqa: F401
from canongraph.briefing import build as B, view as V
from canongraph import derived, lastgood, startup


def _docid(S, src):
    return next(r["doc_id"] for r in S._store().query("SELECT doc_id, source FROM document")
                if r["source"] == src)


class _Spy:
    """Record every SQL statement the store's `query` runs."""

    def __init__(self, s, monkeypatch):
        self.sql = []
        real = s.query

        me = threading.current_thread()

        def query(sql, params=()):
            if threading.current_thread() is me:      # the read's own thread, not a build behind
                self.sql.append(" ".join(sql.split()))
            return real(sql, params)
        monkeypatch.setattr(s, "query", query)

    def listed(self):
        return [q for q in self.sql if "FROM document" in q and "document_" not in q]


def _rewrite_elsewhere(S, delete_doc=None):
    """What another process's redaction looks like here: an in-place change to the log (the
    rewrite counter moves) and, optionally, a document row gone - through a second connection."""
    c = sqlite3.connect(S._store().db_path)
    try:
        if delete_doc:
            c.execute("DELETE FROM document WHERE doc_id=?", (delete_doc,))
        c.execute("UPDATE event_log SET payload=payload WHERE event_id=(SELECT MIN(event_id) "
                  "FROM event_log)")
        c.commit()
    finally:
        c.close()


# ── 1. the Briefing read ─────────────────────────────────────────────────────────────────────

def test_the_briefing_read_makes_no_document_list_query(S, monkeypatch):  # noqa: F811
    _two(S)
    _index(S)
    V.build_now(S)
    s = S._store()
    spy = _Spy(s, monkeypatch)
    body = V.read(S)
    assert body["header"]["state"] == "ready" and "41.0M" in json.dumps(body)
    assert spy.listed() == []
    # a restart: nothing in memory, the saved view carries the list
    for k in ("_briefing_view", "_briefing_live"):
        s.__dict__.pop(k, None)
    body2 = V.read(S)
    assert spy.listed() == []
    assert body2["header"]["coverage"] == body["header"]["coverage"]
    assert "41.0M" in json.dumps(body2)


def test_an_import_after_the_build_reads_the_list_behind_the_read(S, monkeypatch):  # noqa: F811
    _two(S)
    _index(S)
    V.build_now(S)
    s = S._store()
    S.ingest_document("c.md", "Birch Group has 12 employees.", source="c.md")
    spy = _Spy(s, monkeypatch)
    V.read(S)
    t = s.__dict__.get("_briefing_live_thread")
    if t is not None:
        t.join(10)
    assert "c.md" in V.known_live(s)["docs"]          # refreshed behind
    assert spy.listed() == []                          # the read itself listed nothing
    assert len(V.last_live(s, V.saved(S))) == 3


def test_no_documents_is_never_said_from_an_older_list(S):  # noqa: F811
    assert V.read(S)["header"]["state"] == "empty"
    _two(S)
    assert V.read(S)["header"]["state"] == "preparing"
    V.join(S)


def test_a_redaction_is_honoured_on_the_very_next_get(S):  # noqa: F811
    _two(S)
    _index(S)
    V.build_now(S)
    assert "41.0M" in json.dumps(V.read(S))
    S.redact(_docid(S, "b.md"))
    body = json.dumps(V.read(S))
    assert "41.0M" not in body and "b.md" not in body
    assert V.known_live(S._store()) is None or "b.md" not in V.known_live(S._store())["docs"]


def test_another_processes_rewrite_is_never_crossed(S, monkeypatch):  # noqa: F811
    """A list taken before a rewrite made elsewhere is not used: the read lists anew, so a document
    gone in another process is filtered at once."""
    _two(S)
    _index(S)
    V.build_now(S)
    assert "41.0M" in json.dumps(V.read(S))
    _rewrite_elsewhere(S, delete_doc=_docid(S, "b.md"))
    spy = _Spy(S._store(), monkeypatch)
    body = json.dumps(V.read(S))
    assert "41.0M" not in body
    assert len(spy.listed()) == 1                     # exactness costs one query here


# ── 2. the job store ─────────────────────────────────────────────────────────────────────────

def _held(js):
    held, release = threading.Event(), threading.Event()

    def holder():
        with js._lock:
            held.set()
            release.wait(30)
    t = threading.Thread(target=holder, daemon=True)
    t.start()
    assert held.wait(5)
    return release, t


def test_light_job_store_reads_never_wait_on_its_lock(S):  # noqa: F811
    js = S._job_store()
    js.enqueue("a.md", None)
    js.add_task("derive", {"name": "conflicts_index"})
    release, t = _held(js)
    try:
        t0 = time.monotonic()
        assert js.task_pending("derive", {"name": "conflicts_index"})
        assert js.counts()["queued"] == 1
        assert js.get("a.md")["state"] == "queued"
        assert [r["doc_id"] for r in js.all()] == ["a.md"]
        assert js.doc_states(["a.md"])["a.md"]["state"] == "queued"
        assert js.imports_pending() == 0 and js.tasks_pending() == 1
        took = time.monotonic() - t0
    finally:
        release.set()
        t.join(5)
    assert took < 1.0, took


def test_a_writer_reads_its_own_write(S):  # noqa: F811
    js = S._job_store()
    for i in range(20):
        d = f"larch-{i}.md"
        js.enqueue(d, None)
        assert js.get(d)["state"] == "queued"
        assert js.claim(d, None, "me:1")
        assert js.doc_states([d])[d]["state"] == "running"
        assert js.finish(d, None, "done", report={"ran": True})
        assert js.get(d)["state"] == "done"


def test_doc_states_equal_what_every_decoded_report_says(S):  # noqa: F811
    js = S._job_store()
    for i in range(6):
        d = f"larch-{i}.md"
        js.enqueue(d, None)
        js.claim(d, None, "me:1")
        rep, why = {"ran": True, "chunks": 4}, None
        if i % 2:
            rep["read_in_part"] = {"read": i, "of": 9, "starts": 3}
            why = f"Read in part: {i} of 9 sections."
        js.finish(d, None, "done", report=rep, reason=why)
    js.enqueue("larch-q.md", None)
    full = {r["doc_id"]: r for r in js.all()}
    got = js.doc_states(list(full))
    for d, r in full.items():
        assert got[d]["state"] == r["state"] and got[d]["reason"] == r.get("reason")
        assert S._read_in_part_of(got[d]) == S._read_in_part_of(r)
    assert S._read_in_part_of(got["larch-1.md"]) == {"read": 1, "of": 9}


def test_recover_requeues_only_a_dead_owners_rows(S):  # noqa: F811
    import socket
    js = S._job_store()
    for d, owner in (("dead.md", f"{socket.gethostname()}:999999"),
                     ("alive.md", f"{socket.gethostname()}:{os.getpid()}")):
        js.enqueue(d, None)
        js.claim(d, None, owner)
    rows = js.recover()
    assert [r["doc_id"] for r in rows] == ["dead.md"]
    assert js.get("alive.md")["state"] == "running"


def test_the_documents_page_answers_while_the_job_store_lock_is_held(S, monkeypatch):  # noqa: F811
    for i in range(30):
        S.ingest_document(f"larch-{i:02d}.md", f"Larch memo {i}.", source=f"larch-{i:02d}.md")
    js = S._job_store()
    js.enqueue("larch-03.md", None)
    js.claim("larch-03.md", None, "me:1")
    js.finish("larch-03.md", None, "done", report={"read_in_part": {"read": 2, "of": 5}},
              reason="Read in part: 2 of 5 sections.")
    calls = []
    monkeypatch.setattr(type(js), "all", lambda self: calls.append(1) or [])
    release, t = _held(js)
    try:
        t0 = time.monotonic()
        body = S.documents_page(limit=50)
        took = time.monotonic() - t0
    finally:
        release.set()
        t.join(5)
    assert took < 2.0, took
    assert calls == []                                  # never every job of the project
    row = next(d for d in body["documents"] if d["doc_id"] == "larch-03.md")
    assert row["extraction"]["read_in_part"] == {"read": 2, "of": 5}


# ── 3. opening a project ─────────────────────────────────────────────────────────────────────

def test_opening_a_project_never_waits_for_its_checks(S, monkeypatch):  # noqa: F811
    from canongraph import bgworker
    from canongraph.tabular import compact
    S.ingest_document("a.md", "Larch Holdings has 214 employees.", source="a.md")
    S._job_store().add_task("derive", {"name": "conflicts_index"})   # work for the worker
    S._reset_backend()
    monkeypatch.setenv("CG_EXTRACTION_MODE", "process")
    monkeypatch.setattr(S, "_warm_read_caches", lambda: None)
    ensured, gate = [], threading.Event()
    monkeypatch.setattr(bgworker, "ensure", lambda r, lane: ensured.append(lane))
    monkeypatch.setattr(bgworker, "watch", lambda r: None)
    monkeypatch.setattr(compact, "needed", lambda store: gate.wait(20) and False)
    try:
        t0 = time.monotonic()
        S._store()
        took = time.monotonic() - t0
        assert took < 5.0, took                            # the check is behind, not inside
        assert not ensured
        assert any(startup.pending(n) for n in
                   [f"open_checks:{S._resolved().data_dir}"])
    finally:
        gate.set()
    assert startup.join(20)
    assert "extract" in ensured                          # a queued task: the worker is started
    assert any(n.startswith("open_checks:") for n in startup.done())


# ── 4. first answers after launch ────────────────────────────────────────────────────────────

@pytest.fixture()
def desk(S, monkeypatch):  # noqa: F811
    monkeypatch.setenv("CG_EXTRACTION_MODE", "process")
    monkeypatch.setattr(derived, "request", lambda *a, **k: None)
    monkeypatch.setattr(derived, "external_only", lambda *a, **k: True)
    S.ingest_document("a.md", "Larch Holdings has 214 employees.", source="a.md")
    startup.join(10)
    yield S
    startup.join(20)


def test_first_answer_is_building_then_the_value_then_saved(desk):
    S = desk
    gate, n = threading.Event(), []

    def compute():
        n.append(1)
        gate.wait(20)
        return {"rows": [1, 2], "total": 2}
    t0 = time.monotonic()
    body = lastgood.route(S, "larch-list", ("k",), compute, persist=True,
                          building={"rows": [], "total": 0})
    assert time.monotonic() - t0 < 1.0
    assert body == {"rows": [], "total": 0, "startup": "building",
                    "retry_after": lastgood.RETRY_AFTER_S}
    again = lastgood.route(S, "larch-list", ("k",), compute, persist=True,
                           building={"rows": [], "total": 0})
    assert again["startup"] == "building"
    gate.set()
    assert startup.join(20)
    assert n == [1]                                       # one compute for both requests
    assert lastgood.route(S, "larch-list", ("k",), compute, persist=True,
                          building={"rows": [], "total": 0}) == {"rows": [1, 2], "total": 2}
    path = lastgood._saved_path(S._store(), "larch-list", ("k",))
    assert os.path.exists(path) and json.load(open(path))["value"]["total"] == 2


def test_after_a_restart_the_saved_value_is_served_while_it_recomputes(desk):
    S = desk
    lastgood.route(S, "larch-list", ("k",), lambda: {"total": 7}, persist=True,
                   building={"total": 0})
    assert startup.join(20)
    lastgood.drop(S._store())                             # what a restart leaves: no value in memory
    S.ingest_document("b.md", "Birch Group has 12 employees.", source="b.md")
    gate = threading.Event()

    def slow():
        gate.wait(20)
        return {"total": 8}
    t0 = time.monotonic()
    body = lastgood.route(S, "larch-list", ("k",), slow, persist=True, building={"total": 0})
    assert time.monotonic() - t0 < 1.0
    assert body == {"total": 7, "updating": True}
    gate.set()
    assert startup.join(20)
    assert lastgood.route(S, "larch-list", ("k",), slow, persist=True,
                          building={"total": 0}) == {"total": 8}


def test_a_saved_value_is_never_served_across_a_rewrite_or_kept_after_a_redaction(desk):
    S = desk
    lastgood.route(S, "larch-list", ("k",), lambda: {"total": 7}, persist=True,
                   building={"total": 0})
    assert startup.join(20)
    lastgood.drop(S._store())
    _rewrite_elsewhere(S)
    gate = threading.Event()
    body = lastgood.route(S, "larch-list", ("k",), lambda: gate.wait(20) and {"total": 9},
                          persist=True, building={"total": 0})
    assert body.get("startup") == "building"              # never the saved 7
    gate.set()
    assert startup.join(20)
    path = lastgood._saved_path(S._store(), "larch-list", ("k",))
    assert os.path.exists(path)
    S.redact(_docid(S, "a.md"))
    assert not os.path.exists(path)                       # a redaction deletes every saved value


def test_first_computes_run_one_at_a_time_in_the_fixed_order(desk):
    S = desk
    st = {"now": 0, "max": 0, "order": []}
    lk = threading.Lock()
    gate = threading.Event()

    def make(name):
        def compute():
            gate.wait(20)
            with lk:
                st["now"] += 1
                st["max"] = max(st["max"], st["now"])
                st["order"].append(name)
            time.sleep(0.05)
            with lk:
                st["now"] -= 1
            return {"name": name}
        return compute
    # a step that holds the queue while the others arrive (in reverse of the fixed order)
    startup.enqueue("hold", lambda: gate.wait(20))
    for name in ("families", "gaps", "activity", "documents"):
        lastgood.route(S, name, ("x",), make(name), persist=True, building={})
    gate.set()
    assert startup.join(30)
    assert st["max"] == 1
    assert st["order"] == ["documents", "activity", "gaps", "families"]


def test_a_rest_route_answers_building_then_data(desk):
    import httpx
    S = desk
    app = S.build_rest_app()

    async def main():
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app),
                                     base_url="http://cg") as c:
            r = await c.get("/v1/documents?limit=50")
            first = r.json()
            assert startup.join(20)
            r2 = await c.get("/v1/documents?limit=50")
            return first, r2.json()
    first, second = asyncio.run(main())
    assert first.get("startup") == "building" or first.get("documents")
    assert [d["doc_id"] for d in second["documents"]] == ["a.md"]
    assert "startup" not in second


# ── 5. the Briefing after an index version change ────────────────────────────────────────────

def _no_usable_index(S, monkeypatch):
    from canongraph.conflicts import service as CS
    S._store().__dict__.pop("_conflicts_index", None)
    monkeypatch.setattr(CS, "_versioned", lambda *a, **k: None)   # the saved index is of an older version
    monkeypatch.setattr(derived, "request", lambda *a, **k: None)


def test_the_briefing_keeps_its_last_view_until_a_new_index_exists(S, monkeypatch):  # noqa: F811
    _two(S)
    _index(S)
    V.build_now(S)
    before = V.read(S)
    assert before["header"]["state"] == "ready" and "41.0M" in json.dumps(before)
    _no_usable_index(S, monkeypatch)
    V.build_now(S)
    body = V.read(S)
    assert body["header"]["state"] == "ready" and "41.0M" in json.dumps(body)
    assert body.get("updating") is True and body.get("index_pending") is True


def test_the_kept_view_never_crosses_a_rewrite_or_a_redaction(S, monkeypatch):  # noqa: F811
    _two(S)
    _index(S)
    V.build_now(S)
    _no_usable_index(S, monkeypatch)
    _rewrite_elsewhere(S)
    V.build_now(S)
    assert V.read(S)["header"]["state"] == "preparing"


def test_after_a_redaction_the_briefing_prepares_without_the_document(S, monkeypatch):  # noqa: F811
    _two(S)
    _index(S)
    V.build_now(S)
    S.redact(_docid(S, "b.md"))
    _no_usable_index(S, monkeypatch)
    V.build_now(S)
    body = json.dumps(V.read(S))
    assert "41.0M" not in body and "b.md" not in body
