"""cg277 — what the reviews of cg265 to cg276 left open, safety first. Invented data only.

Item 1: a background refresher never creates a project and stops when its project is gone."""
import os
import threading
import time

import pytest

from canongraph import bgpriority


@pytest.fixture()
def home(tmp_path, monkeypatch):
    h = tmp_path / "cg"
    monkeypatch.setenv("CANONGRAPH_HOME", str(h))
    for v in ("CG_TOPOLOGY", "CG_DATA_DIR", "CG_BACKEND", "CANONGRAPH_PROFILE"):
        monkeypatch.delenv(v, raising=False)
    import canongraph.server as S
    S._reset_backend()
    yield h
    S._reset_backend()


def _no_default(h):
    return not (h / "profiles" / "default").exists() and not any(
        n == "default" for n in (os.listdir(h) if h.exists() else []))


def _in_thread(fn):
    out = {}

    def run():
        try:
            out["r"] = fn()
        except BaseException as e:  # noqa: BLE001
            out["e"] = e
    t = threading.Thread(target=run)
    t.start()
    t.join(20)
    assert not t.is_alive()
    return out


def test_a_thread_that_may_not_create_resolves_nothing_when_no_project_exists(home):
    import canongraph.server as S

    def work():
        bgpriority.never_create()
        return S._resolved()
    out = _in_thread(work)
    assert isinstance(out.get("e"), S.ProjectGone)
    assert _no_default(home)


def test_a_thread_that_may_not_create_opens_nothing(home):
    import canongraph.server as S
    from canongraph import profile as P
    P.create_profile("Larch")
    P.set_active_profile("Larch")
    S._reset_backend()

    def work():
        bgpriority.never_create()
        return S._store()
    out = _in_thread(work)
    assert isinstance(out.get("e"), S.ProjectGone)
    assert S._BACKEND is None


def test_the_viewdata_refresher_does_not_create_default_when_the_project_goes_while_it_waits(home):
    """The order that made `default` appear: the refresher sleeps; the last project is deleted;
    it wakes and resolves the active project."""
    import canongraph.server as S
    from canongraph import profile as P, server_rest as R
    P.create_profile("Larch")
    P.set_active_profile("Larch")
    S._reset_backend()
    dd = S._resolved().data_dir
    S._store()
    with S._VIEW_LOCK:
        S._VIEW_STATE[dd] = {"building": True, "queued": True, "next_ok": time.monotonic() + 1.0}
        S._VIEW_REFRESHING.add(dd)
    t = threading.Thread(target=R._view_base_refresh, args=(dd,), daemon=True,
                         name="cg-viewdata-refresh")
    t.start()                                         # asleep for a second
    S._reset_backend()                                # the project is closed ...
    P.delete_profile("Larch")                         # ... and deleted: no project is left
    t.join(20)
    assert not t.is_alive()
    assert _no_default(home)
    assert "default" not in [p["name"] if isinstance(p, dict) else p for p in P.list_profiles()]
    st = S._VIEW_STATE.get(dd) or {}
    assert not st.get("building") and not st.get("queued") and not st.get("error")
    assert dd not in S._VIEW_REFRESHING


def test_the_viewdata_refresher_stops_for_a_project_that_is_no_longer_the_open_one(home):
    import canongraph.server as S
    from canongraph import profile as P, server_rest as R
    P.create_profile("Larch")
    P.create_profile("Alder")
    P.set_active_profile("Larch")
    S._reset_backend()
    dd = S._resolved().data_dir
    S._store()
    built = []
    orig = R._view_base_build
    R._view_base_build = lambda *a, **k: built.append(a)
    try:
        with S._VIEW_LOCK:
            S._VIEW_STATE[dd] = {"building": True, "queued": False,
                                 "next_ok": time.monotonic() + 0.5}
        t = threading.Thread(target=R._view_base_refresh, args=(dd,), daemon=True)
        t.start()
        S._reset_backend()
        P.set_active_profile("Alder")                 # the person switched meanwhile
        t.join(20)
    finally:
        R._view_base_build = orig
    assert built == []                                # never built Alder's graph under Larch's key


def _join(prefix):
    for t in threading.enumerate():
        if t.name.startswith(prefix):
            t.join(15)


def test_the_derived_rebuild_thread_may_not_create(home, monkeypatch):
    import canongraph.server as S
    from canongraph import derived
    monkeypatch.setattr(derived, "_idle_s", lambda: 0.0)

    class St:
        db_path = str(home / "x" / "log.sqlite")
    monkeypatch.setattr(S, "_store", lambda: St())
    seen = []
    derived.build_in_background(S, "viewdata", fn=lambda: seen.append(bgpriority.creation_forbidden()))
    _join("cg-derived-build")
    assert seen == [True] and _no_default(home)


def test_the_readcache_refresher_does_not_create_a_project(home, monkeypatch):
    import canongraph.server as S
    from canongraph import readcache
    built = []
    monkeypatch.setattr(readcache, "_build", lambda *a, **k: built.append(1))
    readcache._refresh(S, (str(home / "none"), "k"), "n", lambda: None)
    _join("cg-read-")
    assert built == [] and _no_default(home)


def test_the_lastgood_refreshers_may_not_create(home, monkeypatch):
    from canongraph import lastgood
    seen = []

    class St:
        pass
    lastgood.refresh_behind(St(), "n", lambda: seen.append(bgpriority.creation_forbidden()),
                            lambda: False)
    _join("cg-behind-")
    assert seen == [True]
    e = lastgood._Entry()
    flags = []

    def compute_shared(*a, **k):
        flags.append(bgpriority.creation_forbidden())
        e.dead = True                    # one round, then the loop ends
    monkeypatch.setattr(lastgood, "_sig", lambda s: (1, 1))
    monkeypatch.setattr(lastgood, "_compute_shared", compute_shared)
    t = threading.Thread(target=lastgood._refresh_loop, args=(St(), e, "n", lambda: None))
    t.start()
    t.join(15)
    assert flags == [True] and _no_default(home)


def test_the_health_timer_may_not_create(home, monkeypatch):
    import canongraph.server as S
    from canongraph import health
    m = health.Monitor(S)
    flags = []
    stop = threading.Event()

    def tick():
        flags.append(bgpriority.creation_forbidden())
        stop.set()
        m._wake.set()
        return S._resolved()             # nothing exists: ProjectGone, caught by the loop
    monkeypatch.setattr(m, "tick", tick)
    _in_thread(lambda: m._loop(stop))
    assert flags == [True] and _no_default(home)


def test_the_conflicts_rebuilder_ends_quietly_when_nothing_is_open(home):
    import canongraph.server as S
    from canongraph.conflicts import service as CS
    from canongraph import lastgood

    class St:
        pass
    s = St()
    CS.rebuild_behind(S, s, own=True)
    _join("cg-conflicts-rebuild")
    assert _no_default(home) and S._BACKEND is None


# ── item 2: the going-away mark on disk, honoured by every engine and every worker ───────────────────

import json
import signal
import subprocess
import sys
from types import SimpleNamespace

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

_ENGINE = r'''
import os, sys, time, subprocess
sys.path.insert(0, REPO)
from types import SimpleNamespace
from canongraph import bgworker
dd, log, stop = sys.argv[1], sys.argv[2], sys.argv[3]

class Fake:
    pid = 4242
    stdin = SimpleNamespace(write=lambda b: None, flush=lambda: None, close=lambda: None)
    def poll(self): return 1                     # dies at once: the next ensure starts another
    def wait(self, t=None): return 1
    def kill(self): pass

real_popen = subprocess.Popen
def popen(argv, **kw):
    if argv[0] != "stub":
        return real_popen(argv, **kw)
    with open(log, "a") as f:
        f.write("start\n")
    return Fake()
subprocess.Popen = popen
bgworker.argv = lambda lane, profile: ["stub", profile]
bgworker._clear_earlier = lambda k: True
bgworker.waiting_for = lambda r: None
r = SimpleNamespace(name="Larch", data_dir=dd)
while not os.path.exists(stop):
    bgworker.ensure(r, "extract")
    time.sleep(0.05)
'''.replace("REPO", repr(REPO))


@pytest.fixture()
def project(home):
    from canongraph import profile as P
    P.create_profile("Larch")
    r = P.resolve_read_profile("Larch")
    return SimpleNamespace(r=r, dd=os.path.realpath(r.data_dir), home=home)


def _lines(p):
    try:
        return len(open(p).read().split())
    except OSError:
        return 0


def _wait(cond, secs=20.0):
    end = time.time() + secs
    while time.time() < end:
        if cond():
            return True
        time.sleep(0.05)
    return False


def test_the_mark_is_a_small_whole_file_with_its_writers_pid_and_start_time(project):
    from canongraph import bgworker
    marks = project.home / bgworker.MARK_DIR
    assert not bgworker.going_on_disk(project.dd)
    with bgworker.going_away(project.dd):
        names = os.listdir(marks)
        assert len(names) == 1 and names[0].endswith(f".{os.getpid()}.json")   # no temp file left
        m = json.load(open(marks / names[0]))
        assert m["pid"] == os.getpid() and m["start"] and m["at"]
        assert project.dd not in json.dumps(m)           # the folder is named by a digest, no path
        assert bgworker.going_on_disk(project.dd)
        with bgworker.going_away(project.dd):            # two overlapping actions: one mark
            assert len(os.listdir(marks)) == 1
        assert bgworker.going_on_disk(project.dd)        # the inner release did not clear it
    assert not bgworker.going_on_disk(project.dd)
    assert not marks.exists()                            # and nothing is left behind


def test_another_engine_starts_no_worker_while_this_one_deletes_and_starts_one_after(project, tmp_path):
    """Two real processes. The other engine's supervisor asks for a worker every 50 ms."""
    from canongraph import bgworker
    log, stop = str(tmp_path / "starts.log"), str(tmp_path / "stop")
    env = {**os.environ, "CANONGRAPH_HOME": str(project.home)}
    child = subprocess.Popen([sys.executable, "-c", _ENGINE, project.dd, log, stop], env=env)
    try:
        assert _wait(lambda: _lines(log) >= 1, 60), "the other engine never started its stub worker"
        with bgworker.going_away(project.dd):
            time.sleep(0.5)                              # let a pass of the other engine finish
            n1 = _lines(log)
            time.sleep(1.0)                              # twenty more asks
            assert _lines(log) == n1                     # not one start while the mark stands
        assert _wait(lambda: _lines(log) > n1, 20)       # refused only while the mark stood
    finally:
        open(stop, "w").close()
        child.wait(30)


def test_a_mark_left_by_a_crashed_process_is_recognised_and_removed(project):
    from canongraph import bgworker
    code = ("import sys; sys.path.insert(0, %r); from canongraph import bgworker; "
            "bgworker.hold_project(sys.argv[1]); print('held', flush=True); import time; time.sleep(60)"
            % REPO)
    child = subprocess.Popen([sys.executable, "-c", code, project.dd], stdout=subprocess.PIPE,
                             text=True, env={**os.environ, "CANONGRAPH_HOME": str(project.home)})
    try:
        assert child.stdout.readline().strip() == "held"
        assert bgworker.going_on_disk(project.dd)        # alive: trusted
        child.send_signal(signal.SIGKILL)                # a crash: nothing was cleared
        child.wait(20)
        marks = project.home / bgworker.MARK_DIR
        assert os.listdir(marks)                         # the file is still there ...
        assert not bgworker.going_on_disk(project.dd)    # ... and is stale: recognised, removed
        assert not marks.exists() or not os.listdir(marks)
    finally:
        if child.poll() is None:
            child.kill()
            child.wait(20)


def test_a_reused_pid_does_not_make_a_stale_mark_live(project):
    from canongraph import bgworker
    other = subprocess.Popen(["sleep", "60"])
    try:
        marks = project.home / bgworker.MARK_DIR
        os.makedirs(marks)
        path = marks / (bgworker._mark_prefix(project.dd) + f"{other.pid}.json")
        # another start time under the pid of a live process: a pid reused after a crash
        path.write_text(json.dumps({"pid": other.pid, "start": "Mon Jan  1 00:00:00 2001",
                                    "at": time.time()}))
        assert not bgworker.going_on_disk(project.dd) and not path.exists()
        # the real start time: live
        path.write_text(json.dumps({"pid": other.pid, "start": bgworker._proc_start(other.pid),
                                    "at": time.time()}))
        assert bgworker.going_on_disk(project.dd) and path.exists()
        # no start time to compare: trusted for an hour, never for ever
        path.write_text(json.dumps({"pid": other.pid, "at": time.time() - 2 * 3600}))
        assert not bgworker.going_on_disk(project.dd)
        path.write_text(json.dumps({"pid": other.pid, "at": time.time() - 60}))
        assert bgworker.going_on_disk(project.dd)
        path.write_text("{ not json")
        assert not bgworker.going_on_disk(project.dd)
    finally:
        other.kill()
        other.wait(20)


def test_a_mark_of_another_project_stops_nothing(project):
    from canongraph import bgworker, profile as P
    P.create_profile("Alder")
    other = os.path.realpath(P.resolve_read_profile("Alder").data_dir)
    with bgworker.going_away(other):
        assert not bgworker.going_on_disk(project.dd)
        assert bgworker.is_going_away(other)


def test_ensure_starts_nothing_for_a_project_another_process_is_changing(project, monkeypatch, tmp_path):
    from canongraph import bgworker
    started = []
    real = subprocess.Popen
    monkeypatch.setattr(subprocess, "Popen",
                        lambda argv, **k: started.append(1) if argv[0] == "stub" else real(argv, **k))
    monkeypatch.setattr(bgworker, "argv", lambda lane, profile: ["stub", profile])
    monkeypatch.setattr(bgworker, "_clear_earlier", lambda k: True)
    monkeypatch.setattr(bgworker, "waiting_for", lambda r: None)
    for n in ("_PROCS", "_DYING", "_WATCH", "_STARTS", "_GOING", "_GOING_WATCHED"):
        monkeypatch.setattr(bgworker, n, {})
    marks = project.home / bgworker.MARK_DIR
    os.makedirs(marks)
    other = subprocess.Popen(["sleep", "60"])
    try:
        (marks / (bgworker._mark_prefix(project.dd) + f"{other.pid}.json")).write_text(json.dumps(
            {"pid": other.pid, "start": bgworker._proc_start(other.pid), "at": time.time()}))
        assert bgworker.ensure(project.r, "extract") is None and started == []
    finally:
        other.kill()
        other.wait(20)


def test_a_worker_leaves_at_once_when_its_project_is_being_changed(project, monkeypatch):
    """The worker's own start-up: a mark before the store opens, or one that landed while it opened
    (it holds `engine.lock` by then, which the action probes AFTER writing the mark)."""
    from canongraph import bgworker
    import canongraph.server as S
    exits = []

    def fake_exit(code):
        exits.append(code)
        raise SystemExit(code)
    monkeypatch.setattr(os, "_exit", fake_exit)
    # main() is a process's entry point: it writes the process environment and module state directly. Run
    # inside the test process, that must be put back, or every later test runs "as a worker" (19 unrelated
    # failures in a full run: linked refreshes handed on to a worker that does not exist).
    for var in ("CG_WORKER_LANE", "CG_EXTRACTION_MODE", "CG_SQLITE_BUSY_MS"):
        monkeypatch.setenv(var, os.environ.get(var, ""))
        if var not in os.environ or os.environ[var] == "":
            monkeypatch.delenv(var, raising=False)
    monkeypatch.setattr(bgworker, "_PROFILE", bgworker._PROFILE)
    from canongraph import enginelog
    monkeypatch.setattr(enginelog, "init", lambda *a, **k: None)
    import logging
    monkeypatch.setattr(logging, "basicConfig", lambda *a, **k: None)
    monkeypatch.setattr(bgworker, "_read_stdin", lambda: None)
    monkeypatch.setattr(bgworker, "_watch_parent", lambda: None)
    monkeypatch.setattr(bgworker, "_watch_ceiling", lambda lane: None)
    monkeypatch.setattr(os, "nice", lambda n: 0)
    ran = []
    monkeypatch.setattr(bgworker, "run_extract", lambda S_: ran.append(1) or "idle")
    monkeypatch.setattr(bgworker, "take_lane_lock", lambda *a, **k: True)
    opened = []

    # the mark lands while the store opens
    def store():
        opened.append(1)
        bgworker.hold_project(project.dd)
        return object()
    monkeypatch.setattr(S, "_store", store)
    with pytest.raises(SystemExit):
        bgworker.main(["--lane", "extract", "--profile", "Larch"])
    assert exits == [0] and opened == [1] and ran == []
    bgworker.release_project(project.dd)

    # the mark is already there: the store is not even opened
    exits.clear()
    opened.clear()
    bgworker.hold_project(project.dd)
    try:
        monkeypatch.setattr(S, "_store", lambda: opened.append(1))
        with pytest.raises(SystemExit):
            bgworker.main(["--lane", "extract", "--profile", "Larch"])
    finally:
        bgworker.release_project(project.dd)
    assert exits == [0] and opened == [] and ran == []


def test_a_real_worker_process_leaves_without_opening_the_project(project):
    """A real worker subprocess (the real entry point) started while another process holds the mark;
    and, as the control, the same worker with no mark, which does open the project."""
    from canongraph import bgworker
    env = {**os.environ, "CANONGRAPH_HOME": str(project.home), "CG_SPOTTER": "off",
           "CG_PARENT_PID": str(os.getpid()), "CG_EXTRACTION_MODE": "worker"}
    argv = [sys.executable, "-m", "canongraph.bgworker", "--lane", "extract", "--profile", "Larch"]
    lock = os.path.join(project.dd, "engine.lock")
    with bgworker.going_away(project.dd):
        p = subprocess.Popen(argv, env=env, cwd=REPO, stdin=subprocess.PIPE,
                             stderr=subprocess.DEVNULL)
        try:
            assert p.wait(180) == 0                      # left by itself, nothing failed
        finally:
            p.kill()
    assert not os.path.exists(lock)                      # it never opened the store
    assert not os.path.exists(os.path.join(project.dd, "extraction_jobs.sqlite"))
    q = subprocess.Popen(argv, env=env, cwd=REPO, stdin=subprocess.PIPE, stderr=subprocess.DEVNULL)
    try:
        assert _wait(lambda: os.path.exists(lock), 120)  # no mark: it opens the project
    finally:
        q.stdin.close()
        try:
            q.wait(60)
        except subprocess.TimeoutExpired:
            q.kill()
            q.wait(30)


# ── item 4: pages (a change during a build, "being prepared", one register row stays together) ───────

from canongraph.pages import build as PB, serve as PSV, store as PST, systems as SYS  # noqa: E402
from tests.test_cg186_overview_sites import _put  # noqa: E402
from tests.test_cg255_subject_pages import mem  # noqa: E402,F401
from tests.test_cg265_leftovers import R1, R2, _Gate, _wait_flights  # noqa: E402

R3 = [["Vendor", "What it supplies", "Annual cost (EUR k)", "Renewal date"],
      ["Linden Cartage", "Haulage", 321, "2027-06-30"]]


@pytest.fixture()
def pages_room(mem, tmp_path, monkeypatch):  # noqa: F811
    monkeypatch.setattr(PST, "_FLIGHTS", {})
    monkeypatch.setattr(PST, "MIN_GAP", 0.0)
    _put(mem, tmp_path, "register one.xlsx", {"Vendors": R1})
    PST.rebuild(mem)
    return mem, tmp_path


def test_a_change_that_arrives_during_a_build_is_built_when_it_ends_without_a_later_read(pages_room, monkeypatch):
    S, tmp = pages_room
    _put(S, tmp, "register two.xlsx", {"Vendors": R2})
    gate = _Gate(monkeypatch)
    PSV.listing(S, person=True)                         # starts the build; held open after it read the documents
    assert gate.reached.wait(20)
    _put(S, tmp, "register three.xlsx", {"Vendors": R3})      # a change DURING the build
    gate.go.set()
    _wait_flights()
    assert gate.calls == 2                              # one more build, started by the first one's end
    # nobody read in between: the saved index is already the current one
    assert PST._current(S._store())
    fresh = PSV.listing(S, person=True)
    assert "updating" not in fresh
    assert {p["title"] for p in fresh["pages"]} == {"Rowan Freight", "Hazel Print", "Linden Cartage"}


def test_the_follow_up_builds_are_bounded(pages_room, monkeypatch):
    """A project written to without end gets at most FOLLOW_UPS more builds from one flight."""
    S, tmp = pages_room
    monkeypatch.setattr(PST, "FOLLOW_UPS", 2)
    monkeypatch.setattr(PST, "MIN_GAP", 0.0)
    n = []
    real = PST.rebuild

    def busy(S_, *a, **k):
        out = real(S_, *a, **k)
        n.append(1)
        _put(S_, tmp, f"more {len(n)}.xlsx", {"Vendors": [R1[0], [f"Plane {len(n)}", "x", 1, "2027-01-01"]]})
        return out
    monkeypatch.setattr(PST, "rebuild", busy)
    PST.background(S)
    _wait_flights()
    assert len(n) == 3


def _hold_first_build(S, monkeypatch, tmp_path):
    """A project with documents and no pages built yet, whose first build is held open."""
    gate = _Gate(monkeypatch)
    return gate


def test_the_first_build_ever_does_not_hold_up_the_request_that_asked(mem, tmp_path, monkeypatch):  # noqa: F811
    monkeypatch.setattr(PST, "_FLIGHTS", {})
    monkeypatch.setattr(PST, "MIN_GAP", 0.0)
    monkeypatch.setattr(PST, "FIRST_WAIT", 0.3)
    _put(mem, tmp_path, "register one.xlsx", {"Vendors": R1})
    gate = _Gate(monkeypatch)
    out = _in_thread(lambda: (PSV.listing(mem, person=True), PSV.one(mem, "vendor:rowan-freight", person=True),
                              mem.pages()))
    try:
        assert "r" in out, out                              # it came back while the build is still held open
        listing, one, ai = out["r"]
        assert listing["pages"] == [] and listing["preparing"] is True and "prepared" in listing["note"]
        assert one == {"id": "vendor:rowan-freight", "preparing": True}
        assert ai["preparing"] is True and ai["pages"] == []
        assert mem.page("vendor:rowan-freight")["preparing"] is True        # an AI app is told, not given an error
    finally:
        gate.go.set()
    _wait_flights()
    done = PSV.listing(mem, person=True)
    assert [p["title"] for p in done["pages"]] == ["Rowan Freight"] and "preparing" not in done


def test_a_small_first_build_is_still_waited_for(mem, tmp_path, monkeypatch):  # noqa: F811
    monkeypatch.setattr(PST, "_FLIGHTS", {})
    _put(mem, tmp_path, "register one.xlsx", {"Vendors": R1})
    listing = PSV.listing(mem, person=True)
    assert [p["title"] for p in listing["pages"]] == ["Rowan Freight"] and "preparing" not in listing


def test_the_call_ids_a_persons_page_lists_decide_whether_an_old_index_is_served(mem, monkeypatch):  # noqa: F811
    from canongraph import derived
    person = {"id": "person:fern-ash", "kind": "person", "title": "Fern Ash", "names": ["Fern Ash"], "org": None,
              "match_names": ["Fern Ash"], "facts": [], "documents": [], "quotes": [], "differences": [],
              "yours": {}, "calls": [{"id": "call:gone-1", "date": "2026-11-02", "title": "Kick-off"}]}
    monkeypatch.setattr(PB, "build", lambda S: {"person:fern-ash": person})
    idx = PST.rebuild(mem)
    assert "call:gone-1" in idx["docs"]
    # the call is not in the project (removed without the forget hook): the old index is not served
    assert not PST._still_valid(mem._store(), idx)


def test_a_systems_register_rows_stay_together_for_the_person_and_for_an_ai_app(mem, tmp_path, monkeypatch):  # noqa: F811
    monkeypatch.setattr(PST, "background", lambda S: None)
    reg = [["Application", "Environment", "Version", "Owner"],
           ["Larch Portal", "Production", "4.2", "Finance"],
           ["Larch Portal", "Staging", "5.0-beta", "Platform"]]
    _put(mem, tmp_path, "Plant System Register.xlsx", {"Systems": reg})
    PST.rebuild(mem)
    page = PST.get(mem, "system:larch-portal")
    assert page and len(page["rows"]) == 2
    by_row = {}
    for f in page["facts"]:
        assert f.get("row"), f                          # every cell says which row it came from
        by_row.setdefault(f["row"], {})[f["label"]] = f["value"]
    assert sorted(by_row.values(), key=lambda d: d["Environment"]) == [
        {"Environment": "Production", "Version": "4.2", "Owner": "Finance"},
        {"Environment": "Staging", "Version": "5.0-beta", "Owner": "Platform"}]
    # the person's page: the facts of one row are in one group
    text = PSV.render(page, 4000)
    groups = [g for g in text.split("register row ")[1:]]
    assert len(groups) == 2
    for g in groups:
        has = {k: (k in g) for k in ("Production", "4.2", "Staging", "5.0-beta")}
        assert (has["Production"] and has["4.2"] and not has["Staging"] and not has["5.0-beta"]) or \
               (has["Staging"] and has["5.0-beta"] and not has["Production"] and not has["4.2"]), g
        assert "read these together" in g


def test_a_cut_never_splits_a_register_row():
    facts = [{"id": f"a{i}", "row": "r1" if i < 3 else "r2"} for i in range(6)]
    assert [f["id"] for f in SYS._cut_at_row(facts, 4)] == ["a0", "a1", "a2"]      # r2 is left out whole
    assert len(SYS._cut_at_row(facts, 3)) == 3 and len(SYS._cut_at_row(facts, 9)) == 6
    one = [{"id": f"b{i}", "row": "r1"} for i in range(6)]
    assert len(SYS._cut_at_row(one, 4)) == 4                                       # one row bigger than the cap


# ── item 5: small true things ─────────────────────────────────────────────────────────────────────────

def test_the_archive_warning_says_what_failed_in_plain_words_and_shows_no_path(tmp_path, monkeypatch):
    import errno
    from canongraph import project_archive as A
    from tests.test_cg265_leftovers import _archive_fixture
    A_, P, StubS, make_project, wait = _archive_fixture(tmp_path, monkeypatch)
    make_project("Acme")
    real = A._write_json_atomic
    secret_path = "/Users/invented/Library/Archive/acme-0001.json"

    def full(path, obj):
        if obj.get("state") == "archived":
            raise OSError(errno.ENOSPC, "No space left on device", secret_path)
        return real(path, obj)
    monkeypatch.setattr(A, "_write_json_atomic", full)
    A.start_archive(StubS(), "Acme")
    st = wait()
    w = st["result"]["warning"]
    assert st["state"] == "done" and "disk is full" in w and "next start" in w
    assert "/" not in w and "Users" not in w and "No space" not in w and "Errno" not in w


def test_another_failure_of_that_write_does_not_claim_the_disk_is_full():
    import errno
    from canongraph import project_archive as A
    w = A._unmarked_warning(PermissionError(errno.EACCES, "Permission denied", "/Users/invented/x/y.json"))
    assert "full" not in w and "/" not in w and "Permission" not in w and "next start" in w
    assert "disk is full" in A._unmarked_warning(OSError(errno.ENOSPC, "x", "/p"))
    assert "disk is full" in A._unmarked_warning(OSError("database or disk is full"))


class _Obs:
    def __init__(self, first):
        self.first, self.sql = first, []

    def query(self, sql, params=()):
        self.sql.append(sql)
        if len(self.sql) == 1 and self.first is not None:
            raise self.first
        return [{"obs_id": "o1"}]


def test_obs_query_falls_back_to_select_star_only_when_a_column_is_missing():
    import sqlite3
    from canongraph import changes
    s = _Obs(sqlite3.OperationalError("no such column: period_label"))
    assert changes._obs_query(s, "obs_id IN (?)", ("o1",)) == [{"obs_id": "o1"}]
    assert s.sql[1].startswith("SELECT * FROM observation")
    for e in (sqlite3.OperationalError("database is locked"), sqlite3.OperationalError("database or disk is full"),
              RuntimeError("boom")):
        s = _Obs(e)
        with pytest.raises(type(e)):
            changes._obs_query(s, "obs_id IN (?)", ("o1",))
        assert len(s.sql) == 1                           # no second read that hides the first error
    s = _Obs(None)
    assert changes._obs_query(s, "x = ?", (1,)) == [{"obs_id": "o1"}] and len(s.sql) == 1


def test_short_rows_has_the_same_rule():
    import sqlite3
    from canongraph import changes
    with pytest.raises(sqlite3.OperationalError):
        changes._short_rows(_Obs(sqlite3.OperationalError("database is locked")), "n", "w", ())
