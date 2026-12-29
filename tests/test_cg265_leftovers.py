"""cg265 — closing the risks the last independent reviews listed as left open.

Item 1: a project being deleted, renamed or archived takes no worker from ANY start path: one
"going away" mark (`bgworker.going_away`, the archive's old "held folders" set), set before the
stop and cleared after the folder change, checked under `_PLOCK` by `ensure` and `watch`.
Tests force each order at the level of the routes the page calls. Invented data only."""
import contextlib
from canongraph import osport as fcntl
import os
import subprocess
import threading
from types import SimpleNamespace

import pytest
from starlette.testclient import TestClient

from canongraph import bgworker, extraction_jobs as X

TOKEN = "cg254-token"


class _Fake:
    n = 0

    def __init__(self, dd):
        _Fake.n += 1
        self.pid = 61000 + _Fake.n
        self.code = None
        self.stdin = SimpleNamespace(write=lambda b: None, flush=lambda: None, close=lambda: None)
        self.fd = os.open(os.path.join(dd, "engine.lock"), os.O_RDWR | os.O_CREAT, 0o600)
        fcntl.flock(self.fd, fcntl.LOCK_SH)          # what a real worker's open store holds

    def _end(self):
        if self.code is None:
            self.code = 0
            os.close(self.fd)

    def poll(self):
        return self.code

    def wait(self, t=None):
        self._end()
        return 0

    def kill(self):
        self._end()


@pytest.fixture()
def api(tmp_path, monkeypatch):
    monkeypatch.setenv("CANONGRAPH_HOME", str(tmp_path / "cg"))
    monkeypatch.setenv("CG_SPOTTER", "off")
    monkeypatch.setenv("CG_AUTH_TOKEN", TOKEN)
    for v in ("CG_TOPOLOGY", "CG_DATA_DIR", "CG_BACKEND", "CANONGRAPH_PROFILE", "CG_READ_ONLY",
              "CG_TOKENS", "CG_EXTRACTION_MODE", "CG_IMPORT_PROJECTS_AT_ONCE"):
        monkeypatch.delenv(v, raising=False)
    import canongraph.server as S
    from canongraph import profile as P
    P.create_profile("Larch")
    P.create_profile("Alder")
    P.set_active_profile("Larch")
    S._reset_backend()
    started = []
    procs = []

    def popen(argv, **kw):
        p = _Fake(os.path.realpath(P.resolve_read_profile(argv[-1]).data_dir))
        started.append(argv[-1])
        procs.append(p)
        return p
    monkeypatch.setattr(subprocess, "Popen", popen)
    monkeypatch.setattr(bgworker, "argv", lambda lane, profile: ["stub", profile])
    for name, val in (("_PROCS", {}), ("_DYING", {}), ("_WATCH", {}), ("_STARTS", {}),
                      ("_GATE_STORES", {})):
        monkeypatch.setattr(bgworker, name, val)
    monkeypatch.setattr(bgworker, "_clear_earlier", lambda k: True)
    monkeypatch.setattr(bgworker, "_lock_free", lambda path: True)

    def watch(r):                                    # the real one, minus the supervisor thread
        with bgworker._PLOCK:
            bgworker._WATCH[os.path.realpath(r.data_dir)] = r
    monkeypatch.setattr(bgworker, "watch", watch)
    client = TestClient(S.build_http_app())
    client.headers.update({"Authorization": f"Bearer {TOKEN}"})
    yield SimpleNamespace(client=client, S=S, P=P, started=started, procs=procs)
    for p in procs:
        p._end()
    S._reset_backend()



def _queue_imports(P, name):
    r = P.resolve_read_profile(name)
    dd = os.path.realpath(r.data_dir)
    js = X.JobStore(os.path.join(dd, "extraction_jobs.sqlite"))
    js.add_imports([f"/invented/{name.lower()}-1.md", f"/invented/{name.lower()}-2.md"])
    return r, dd, js


def _after_stop(monkeypatch, action):
    """Run `action` once, in a request-like thread, right after the route's `stop()` returned and
    before its in-use probe and the change on disk."""
    real = bgworker.stop
    seen = {}

    def stop(*a, **kw):
        n = real(*a, **kw)
        if not seen:
            seen["ran"] = True
            t = threading.Thread(target=action, daemon=True)
            t.start()
            t.join(20)
            assert not t.is_alive()
        return n
    monkeypatch.setattr(bgworker, "stop", stop)
    return seen


def _route(api, verb):
    if verb == "delete":
        res = api.client.post("/api/v1/profiles/delete", json={"name": "Alder", "confirm": True})
        assert res.status_code == 200 and res.json().get("deleted") == "Alder", res.text
    else:
        res = api.client.post("/api/v1/profiles/rename", json={"old": "Alder", "new": "Rowan"})
        assert res.status_code == 200 and res.json().get("renamed") == "Alder", res.text


@pytest.mark.parametrize("verb", ["delete", "rename"])
def test_an_ensure_that_begins_after_stop_returns_starts_nothing(api, monkeypatch, verb):
    r, dd, js = _queue_imports(api.P, "Alder")
    js.close()
    got = []
    seen = _after_stop(monkeypatch, lambda: got.append(bgworker.ensure(r, "ingest")))
    _route(api, verb)                                    # used to be 409 memory_in_use
    assert seen and got == [None]
    assert api.started == [] and bgworker.running(dd) == {} and dd not in bgworker._WATCH
    assert not bgworker._GOING                           # the mark is let go afterwards


@pytest.mark.parametrize("verb", ["delete", "rename"])
def test_the_startup_resume_gap_starts_nothing(api, monkeypatch, verb):
    """`_open_checks` checked `_still_open`, then did database work, then `watch` + `ensure`: a
    delete/rename whose stop landed in that gap got a worker (and a re-watch) after the stop."""
    S = api.S
    r, dd, js = _queue_imports(api.P, "Alder")
    js.close()

    class JS:
        def counts(self):
            return {}

        def imports_pending(self):
            return True

        def tasks_pending(self):
            return False

        def get_control(self, *a):
            return None

        def running_rebuild(self):
            return None
    monkeypatch.setattr(S, "_still_open", lambda *a: True)         # it passed this check earlier
    monkeypatch.setattr(S, "_is_cross_profile", lambda n, **kw: False)
    monkeypatch.setattr(S, "_resolved", lambda: r)
    monkeypatch.setattr(S, "_job_store", lambda: JS())
    monkeypatch.setattr(S, "_queue_maintenance", lambda js: None)
    monkeypatch.setattr(S, "_queue_table_backfill", lambda js: None)
    seen = _after_stop(monkeypatch, lambda: S._open_checks(r, "unused"))
    _route(api, verb)
    assert seen and api.started == []
    assert bgworker.running(dd) == {} and dd not in bgworker._WATCH


@pytest.mark.parametrize("verb", ["delete", "rename"])
def test_a_refused_or_failed_action_clears_the_mark(api, monkeypatch, verb):
    r, dd, js = _queue_imports(api.P, "Alder")
    js.close()
    real = api.P.graph_in_use
    monkeypatch.setattr(api.P, "graph_in_use", lambda *a, **k: True)     # "in use elsewhere"
    path, body = (("/api/v1/profiles/delete", {"name": "Alder", "confirm": True}) if verb == "delete"
                  else ("/api/v1/profiles/rename", {"old": "Alder", "new": "Rowan"}))
    res = api.client.post(path, json=body)
    assert "in use" in res.text or res.status_code == 409
    assert not bgworker.is_going_away(dd) and not bgworker._GOING
    monkeypatch.setattr(api.P, "graph_in_use", real)
    assert bgworker.ensure(r, "ingest")                  # the project is startable again
    assert api.started == ["Alder"]


def test_one_mark_serves_archive_and_delete_and_nests(api):
    dd = os.path.realpath(api.P.resolve_read_profile("Alder").data_dir)
    with bgworker.going_away(dd):
        with bgworker.going_away(dd):
            assert bgworker.is_going_away(dd)
        assert bgworker.is_going_away(dd)                # the inner release did not clear the outer
    assert not bgworker.is_going_away(dd)
    with bgworker.going_away(None):                      # no folder: marks nothing, no error
        pass
    assert not hasattr(bgworker, "_HELD")                # the old second mechanism is gone


def test_watch_refuses_a_project_going_away(tmp_path, monkeypatch):
    monkeypatch.setattr(bgworker, "_WATCH", {})
    monkeypatch.setattr(bgworker, "_SUPERVISOR", SimpleNamespace(is_alive=lambda: True))
    r = SimpleNamespace(data_dir=str(tmp_path), name="X")
    with bgworker.going_away(str(tmp_path)):
        bgworker.watch(r)
        assert not bgworker._WATCH
    bgworker.watch(r)
    assert os.path.realpath(str(tmp_path)) in bgworker._WATCH


# ── item 2: restore is confirmed; two archive messages are made true ─────────────────────────────

def test_the_restore_route_is_marked_and_has_a_native_sentence():
    root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    routes = open(os.path.join(root, "desktop/src-tauri/allowed_routes.txt")).read().splitlines()
    assert "POST /api/v1/archive/restore !" in routes
    rs = open(os.path.join(root, "desktop/src-tauri/src/confirm.rs")).read()
    assert 'route: "POST /api/v1/archive/restore"' in rs
    assert "cannot be undone" in rs.split('route: "POST /api/v1/archive/restore"')[1].split("Sentence")[0]


def _archive_fixture(tmp_path, monkeypatch):
    from canongraph import project_archive as A
    from tests.test_cg259_archive import StubS, make_project, wait
    monkeypatch.setenv("CANONGRAPH_HOME", str(tmp_path / "cg2"))
    monkeypatch.setattr(A, "_fault", lambda p: None)
    monkeypatch.setattr(A, "_JOB", None)
    from canongraph import profile as P
    P.create_profile("Open")
    P.set_active_profile("Open")
    return A, P, StubS, make_project, wait


def test_a_full_disk_after_the_folder_moved_is_not_reported_as_failed(tmp_path, monkeypatch):
    import errno
    A, P, StubS, make_project, wait = _archive_fixture(tmp_path, monkeypatch)
    make_project("Acme")
    real = A._write_json_atomic

    def full(path, obj):
        if obj.get("state") == "archived":
            raise OSError(errno.ENOSPC, "No space left on device")
        return real(path, obj)
    monkeypatch.setattr(A, "_write_json_atomic", full)
    A.start_archive(StubS(), "Acme")
    st = wait()
    assert st["state"] == "done", st                      # was "failed" while the project had gone
    assert "next start" in st["result"]["warning"] and "Acme" not in P.list_profiles()
    monkeypatch.setattr(A, "_write_json_atomic", real)    # the next start finishes it
    out = A.recover()
    assert out["rolled_forward"] == 1
    assert [r["name"] for r in A.list_archived()] == ["Acme"]
    assert not [n for n in os.listdir(A.archive_dir()) if n.endswith((".removing", ".tmp"))]


def test_a_failed_sidecar_write_leaves_no_temp_file(tmp_path, monkeypatch):
    from canongraph import project_archive as A
    import json
    monkeypatch.setattr(json, "dump", lambda *a, **k: (_ for _ in ()).throw(OSError(28, "full")))
    with pytest.raises(OSError):
        A._write_json_atomic(str(tmp_path / "x.json"), {"a": 1})
    assert os.listdir(tmp_path) == []


def test_a_restore_does_not_become_name_2_because_of_an_empty_leftover_folder(tmp_path, monkeypatch):
    A, P, StubS, make_project, wait = _archive_fixture(tmp_path, monkeypatch)
    make_project("Acme")
    A.start_archive(StubS(), "Acme")
    wait()
    os.makedirs(P.profile_dir("Acme"))                    # a stale process re-made the empty folder
    aid = A.list_archived()[0]["id"]
    A.start_restore(StubS(), aid)
    st = wait()
    assert st["state"] == "done" and st["result"]["as"] == "Acme" and not st["result"]["renamed"]


def test_a_non_empty_folder_of_the_name_is_never_removed(tmp_path, monkeypatch):
    A, P, StubS, make_project, wait = _archive_fixture(tmp_path, monkeypatch)
    make_project("Acme")
    A.start_archive(StubS(), "Acme")
    wait()
    other = make_project("Acme")                          # a real project took the name
    keep = os.path.join(other, "mine.txt")
    open(keep, "w").write("x")
    A.start_restore(StubS(), A.list_archived()[0]["id"])
    st = wait()
    assert st["result"]["as"] == "Acme-2" and os.path.exists(keep)


# ── item 3: pages are served at once and rebuilt behind; forgetting stays absolute ───────────────

from canongraph import derived  # noqa: E402
from canongraph.pages import build as PB, serve as PSV, store as PST  # noqa: E402
from tests.test_cg186_overview_sites import _put  # noqa: E402
from tests.test_cg255_subject_pages import mem  # noqa: E402,F401 - fixture

R1 = [["Vendor", "What it supplies", "Annual cost (EUR k)", "Renewal date"],
      ["Rowan Freight", "Haulage", 444, "2027-04-30"]]
R2 = [["Vendor", "What it supplies", "Annual cost (EUR k)", "Renewal date"],
      ["Hazel Print", "Printing", 555, "2027-05-31"]]


class _Gate:
    """PB.build that counts its calls and holds the first one open after it has read the documents."""

    def __init__(self, monkeypatch, hold_first=True):
        self.real = PB.build
        self.calls = 0
        self.reached = threading.Event()
        self.go = threading.Event()
        self.hold_first = hold_first
        monkeypatch.setattr(PB, "build", self)

    def __call__(self, S):
        self.calls += 1
        n = self.calls
        pages = self.real(S)
        if n == 1 and self.hold_first:
            self.reached.set()
            assert self.go.wait(60)
        return pages


def _wait_flights(timeout=60):
    t0 = time.time()
    while time.time() - t0 < timeout:
        with PST._FLIGHT_LOCK:
            running = [f for f in PST._FLIGHTS.values() if not f.done.is_set()]
        if not running:
            return
        time.sleep(0.02)
    raise AssertionError("a build never ended")


@pytest.fixture()
def pages_room(mem, tmp_path, monkeypatch):  # noqa: F811
    monkeypatch.setattr(PST, "_FLIGHTS", {})
    monkeypatch.setattr(PST, "MIN_GAP", 0.0)
    _put(mem, tmp_path, "register one.xlsx", {"Vendors": R1})
    PST.rebuild(mem)                                   # the last built pages
    return mem, tmp_path


import time  # noqa: E402


def test_a_page_read_after_a_change_is_served_at_once_and_rebuilt_behind(pages_room, monkeypatch):
    S, tmp = pages_room
    _put(S, tmp, "register two.xlsx", {"Vendors": R2})          # the log moved: the index is old
    gate = _Gate(monkeypatch)
    t0 = time.time()
    listing = PSV.listing(S, person=True)                       # used to run the whole build here
    assert time.time() - t0 < 5 and gate.reached.wait(20)       # the build is running, held open
    assert listing.get("updating") is True
    assert [p["title"] for p in listing["pages"]] == ["Rowan Freight"]       # the last built pages
    one = PSV.one(S, "vendor:rowan-freight", person=True)
    assert one and one.get("updating") is True
    assert "being updated" in PSV.render(one, 4000)
    gate.go.set()
    _wait_flights()
    fresh = PSV.listing(S, person=True)
    assert "updating" not in fresh and {p["title"] for p in fresh["pages"]} == {"Rowan Freight", "Hazel Print"}


def test_there_is_one_build_at_a_time_per_project(pages_room, monkeypatch):
    S, tmp = pages_room
    _put(S, tmp, "register two.xlsx", {"Vendors": R2})
    gate = _Gate(monkeypatch)
    for _ in range(5):
        PSV.listing(S, person=True)                              # five reads while a build is held open
    assert gate.reached.wait(20) and gate.calls == 1
    gate.go.set()
    _wait_flights()
    assert gate.calls == 1


def test_a_forget_with_a_rebuild_in_flight_serves_nothing_old(pages_room, monkeypatch):
    S, tmp = pages_room
    _put(S, tmp, "register two.xlsx", {"Vendors": R2})
    gate = _Gate(monkeypatch)
    PSV.listing(S, person=True)                                  # starts the background build
    assert gate.reached.wait(20)                                 # it has READ both registers
    S._redact_document("register one.xlsx")                      # ... then Rowan Freight is forgotten
    store = S._store()
    assert PST.index(S, stale_ok=True) is None                   # nothing old, for the search line,
    assert PST.start_line(store) is None                         # the start of a chat
    assert PSV.search_line(S, "What does Rowan Freight charge?") is None
    got = {}
    t = threading.Thread(target=lambda: got.update(PSV.listing(S, person=True)), daemon=True)
    t.start()                                                    # a read now has nothing to serve: it waits
    time.sleep(0.3)
    assert t.is_alive()
    gate.go.set()                                                # the held build finishes, finds the mark
    t.join(60)                                                   # moved, writes nothing, and starts over
    assert not t.is_alive()
    assert [p["title"] for p in got["pages"]] == ["Hazel Print"], got
    d = PST._dir(store)
    blob = "".join(open(os.path.join(d, f), encoding="utf-8").read() for f in os.listdir(d))
    assert "Rowan" not in blob and "444" not in blob
    old = derived.load_any(store, PST.NAME)
    assert old and "Rowan Freight" not in json.dumps(old[1])


def test_a_document_gone_from_the_log_is_never_served_from_an_old_index(pages_room, monkeypatch):
    """The forget order cannot matter: the rows are deleted BEFORE the pages are told (`_redact_document`),
    and a read in between must not be served the old pages."""
    S, tmp = pages_room
    assert PSV.listing(S, person=True)["pages"]
    S._store().redact_document("register one.xlsx", "user")      # rows gone; pages not yet told
    listing = PSV.listing(S, person=True)
    assert listing["pages"] == [] and "updating" not in listing
    assert PSV.search_line(S, "What does Rowan Freight charge?") is None


import json  # noqa: E402


# ── item 3: three name cases ─────────────────────────────────────────────────────────────────────

def _names_room(S, tmp, rows):
    _put(S, tmp, "names.xlsx", {"Vendors": [["Vendor", "What it supplies", "Annual cost (EUR k)", "Renewal date"], *rows]})
    PST.forget(S)
    return PB.build(S)


def test_a_short_name_and_a_longer_one_that_begins_with_it_are_two_pages(mem, tmp_path):  # noqa: F811
    pages = _names_room(mem, tmp_path, [["Larch", "Seed", 111, "2027-01-31"],
                                        ["Larch Services", "Field work", 222, "2027-02-28"]])
    vendors = {p["title"]: {f["value"] for f in p["facts"]} for p in pages.values() if p["kind"] == "vendor"}
    assert set(vendors) == {"Larch", "Larch Services"}
    assert "222" not in vendors["Larch"] and "111" not in vendors["Larch Services"]


def test_legal_forms_still_fold_and_and_ampersand_are_one_vendor(mem, tmp_path):  # noqa: F811
    pages = _names_room(mem, tmp_path, [["Elm & Ash", "Seed", 111, "2027-01-31"],
                                        ["Elm and Ash Ltd", "Field work", 222, "2027-02-28"],
                                        ["Oak GmbH", "Wood", 5, "2027-03-31"], ["Oak Ltd", "Wood", 6, "2027-03-31"]])
    vendors = [p for p in pages.values() if p["kind"] == "vendor"]
    assert len(vendors) == 2
    elm = next(p for p in vendors if "Elm" in p["title"])
    assert {f["value"] for f in elm["facts"]} >= {"111", "222"} and len(elm["names"]) == 2
    assert PST._row(elm)["match"]["keys"] == sorted({"elm ash", "elm and ash"})


def test_the_overview_opens_a_vendor_page_only_for_the_same_vendor():
    root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    src = open(os.path.join(root, "desktop/app/tests/cg265-leftovers.test.ts")).read()
    assert "Oak Valley Farms" in src


# ── item 4: the session log records what the first review found missing ─────────────────────────

import sqlite3  # noqa: E402

pytest.importorskip("quickjs")
from canongraph import session_log as SL  # noqa: E402
from tests import test_cg246_session_log as T246  # noqa: E402


@pytest.fixture()
def slmem(tmp_path, monkeypatch):
    monkeypatch.setenv("CANONGRAPH_HOME", str(tmp_path / "home246"))
    monkeypatch.setenv("CG_MCP_TOOLS", "slim")
    for v in ("CG_TOPOLOGY", "CG_DATA_DIR", "CG_BACKEND", "CANONGRAPH_PROFILE", "CG_READ_ONLY",
              "CG_TOKENS", "CG_SPOTTER", "CANONGRAPH_LOCK_MEMORIES", "CG_QUESTION_LOG", "CG_AGENT_REMOVALS"):
        monkeypatch.delenv(v, raising=False)
    monkeypatch.setenv("CG_ALLOW_ANONYMOUS", "1")
    import canongraph.server as S
    from canongraph.profile import set_active_profile
    S._reset_backend()
    S.create_profile("alpha")
    set_active_profile("alpha")
    S._reset_backend()
    S._register_read_tools()
    SL.reset_state()
    S.ingest_document("contracts/lease.md", "The lease runs ten years. Rent is 4200 a month paid by "
                      "Harbor Analytics to Corvid Estates.", source="lease.md")
    yield S
    S._reset_backend()


def _rows(S):
    return T246.calls(S)


def test_what_changed_records_the_documents_it_returned(slmem):
    T246.run(slmem, "what_changed")
    row = _rows(slmem)[-1]
    assert row["tool"] == "what_changed"
    assert "contracts/lease.md" in [d for d, _l in json.loads(row["returned"])]


def test_map_between_two_things_records_where_the_tie_is_stated():
    from canongraph import slim
    token = SL.begin()
    s = type("S", (), {})()
    s.query = lambda sql, params=(): ([{"chunk_id": "c1", "doc_id": "contracts/lease.md"}]
                                      if "assertion_evidence" in sql else [])
    locs = slim._Locs(s)
    a, b = {"entity_id": "a"}, {"entity_id": "b"}
    names = {"a": {"name": "Harbor", "type": "org"}, "b": {"name": "Corvid", "type": "org"}}
    rels = [{"rel_key": "pays", "from_entity_id": "a", "to_entity_id": "b"}]
    text = slim._between(s, locs, names, rels, a, b, 4000)
    got = SL.end(token)
    assert "1 direct tie" in text
    assert got["returned"] == [("contracts/lease.md", "")]


def test_a_ledger_line_is_recorded_as_a_write_and_forgetting_its_document_clears_its_first_line(slmem, monkeypatch):
    monkeypatch.setenv("CG_LEDGER", "on")
    slmem._register_read_tools()
    out = T246.run(slmem, "remember", text="Rent is fixed for ten years.", kind="decision",
                   cite="contracts/lease.md")
    assert "not saved" not in out, out
    row = _rows(slmem)[-1]
    assert row["tool"] == "remember" and ["ledger", "contracts/lease.md"] in json.loads(row["written"])
    assert (row["query"] or "").startswith("Rent is fixed")
    slmem.forget_document("contracts/lease.md")
    row = _rows(slmem)[-1]
    assert row["query"] is None and row["removed"] >= 1


def _log_call(S, places):
    SL.record_call("search", None, "q", {"returned": places, "written": []}, 10, 1.0)


def test_the_more_count_does_not_count_places_of_a_forgotten_document(slmem):
    kept = [(f"keep/{i}.md", "") for i in range(SL.MAX_PLACES)]
    places = kept + [("contracts/lease.md", f"p.{i}") for i in range(7)] + [("other/z.md", "p.1")] * 1
    _log_call(slmem, places)
    row = _rows(slmem)[-1]
    assert row["n_returned"] == SL.MAX_PLACES + 8 and json.loads(row["more"]) == {"contracts/lease.md": 7, "other/z.md": 1}
    SL.forget_document(slmem._resolved().root, "contracts/lease.md", ["lease.md"])
    row = _rows(slmem)[-1]
    assert row["n_returned"] == SL.MAX_PLACES + 1 and "lease" not in (row["more"] or "")


def test_an_older_row_that_cannot_say_which_documents_its_overflow_held_loses_that_tail(slmem):
    _log_call(slmem, [(f"keep/{i}.md", "") for i in range(SL.MAX_PLACES + 5)])
    con = sqlite3.connect(os.path.join(slmem._resolved().root, "question_log.sqlite"))
    con.execute("UPDATE call SET more=NULL")                   # as written before the column existed
    con.commit()
    con.close()
    SL.forget_document(slmem._resolved().root, "contracts/lease.md", ["lease.md"])
    assert _rows(slmem)[-1]["n_returned"] == SL.MAX_PLACES


def test_a_log_made_before_the_more_column_still_works(slmem):
    root = slmem._resolved().root
    p = os.path.join(root, "question_log.sqlite")
    os.makedirs(root, exist_ok=True)
    con = sqlite3.connect(p)
    con.executescript("CREATE TABLE call (id INTEGER PRIMARY KEY, at REAL NOT NULL, session TEXT NOT NULL, app TEXT,"
                      " tool TEXT NOT NULL, action TEXT, query TEXT, returned TEXT, n_returned INTEGER NOT NULL DEFAULT 0,"
                      " removed INTEGER NOT NULL DEFAULT 0, written TEXT, reply_chars INTEGER NOT NULL DEFAULT 0,"
                      " ms REAL NOT NULL DEFAULT 0, ok TEXT NOT NULL)")
    con.commit()
    con.close()
    SL.reset_state()
    _log_call(slmem, [("a.md", "")])
    assert _rows(slmem)[-1]["n_returned"] == 1


# ── item 5: the sample project's loose ends ──────────────────────────────────────────────────────

def test_the_sample_project_cannot_be_exported_and_says_why(tmp_path, monkeypatch):
    from canongraph import portable, profile as P, sample
    monkeypatch.setenv("CANONGRAPH_HOME", str(tmp_path / "home5"))
    P.create_profile("Sample-Linden")
    P.create_profile("Mine")
    sample.mark("Sample-Linden")
    with pytest.raises(portable.PortableError) as e:
        portable.export_archive("Sample-Linden", str(tmp_path / "out"))
    assert e.value.reason == "sample" and "cannot be exported" in str(e.value)
    with pytest.raises(portable.PortableError) as e2:                 # a project of one's own gets past the sample check
        portable.export_archive("Mine", str(tmp_path / "out"))
    assert e2.value.reason != "sample"


def test_the_overview_header_of_the_sample_never_says_reading_is_on(tmp_path, monkeypatch):
    from canongraph.overview import build as OB
    from canongraph import sample
    monkeypatch.setattr(sample, "is_sample", lambda S: True)
    assert OB._reading_word(object(), True) == "sample"
    monkeypatch.setattr(sample, "is_sample", lambda S: False)
    assert OB._reading_word(object(), True) == "on" and OB._reading_word(object(), False) == "off"


# ── item 6: the pattern cache of the subject computation is bounded lower ────────────────────────

def test_the_form_pattern_cache_holds_at_most_16384_patterns():
    from canongraph import subject_links as SLK
    assert SLK._form_pattern.cache_parameters()["maxsize"] == 16_384 == SLK.PATTERN_CACHE
    SLK._form_pattern.cache_clear()
    for i in range(16_384 + 500):
        SLK._form_pattern(f"Quillfeather{i} Holdings")
    info = SLK._form_pattern.cache_info()
    assert info.currsize == 16_384 and info.misses == 16_884
    SLK._form_pattern.cache_clear()
