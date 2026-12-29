import os
import tempfile, shutil

# cg54 Code Mode: run_script's worker is confined by macOS Seatbelt and fails CLOSED elsewhere
# (run_script is then off). CI runs on Linux with fictional data only, so the suite opts in to the
# unconfined worker there — set before the server module registers its surface at import.
import sys as _sys
if _sys.platform != "darwin":
    os.environ.setdefault("CG_CODEMODE_ALLOW_UNCONFINED", "1")

# cg60: the PRODUCT default surface is `slim`. The pre-cg60 suite asserts the cg54 `lean` surface
# (run_script + direct verbs + every write tool) everywhere, so it runs on `lean`; the slim surface
# has its own tests (tests/test_slim_*.py), which select it explicitly.
os.environ.setdefault("CG_MCP_TOOLS", "lean")

# Tests move the home folder with HOME, which Windows ignores (it reads USERPROFILE): without this a
# test there would read and write the real home.
if os.name == "nt":
    _expanduser = os.path.expanduser

    def _home_first(path):
        p, home = os.fspath(path), os.environ.get("HOME")
        if home and isinstance(p, str) and (p == "~" or p[:2] in ("~/", "~\\")):
            return home + p[1:]
        return _expanduser(path)

    os.path.expanduser = _home_first

import pytest

if os.name == "nt":                          # a process cannot change its time zone there
    import time as _time
    _time.tzset = lambda: pytest.skip("Windows has no time.tzset")
# ── The user's real memories are OFF LIMITS to this suite ─────────────────────────────────────
# `profile.canongraph_home()` (profile.py:71-76) falls back to `~/.canongraph` whenever
# CANONGRAPH_HOME is unset, so ANY
# test that touches the profile layer without setting it operates on the developer's actual
# memories — creating, renaming, or DELETING real profiles. Roughly 60% of the suite's files set
# it individually today, which means the protection is opt-in and one forgotten monkeypatch away
# from destroying data. For a product whose entire promise is not losing your memory, a test run
# that CAN reach real memories is unacceptable regardless of whether it currently does.
#
# So point every test at a throwaway home by default. This is autouse, and pytest instantiates
# autouse fixtures BEFORE explicitly-requested ones at the same scope, so the many fixtures that
# set their own CANONGRAPH_HOME still win — this is a floor, not a ceiling. Tests keep working
# unchanged; what changes is that FORGETTING is no longer dangerous.
#
# AND A SENTINEL BEHIND IT. The per-test home only covers code that runs INSIDE a test. Code that
# runs outside one — at collection, in a session fixture, in a background thread (the extraction
# worker, the model lane) that outlives the test whose monkeypatch set the variable — reads the
# PROCESS environment, which used to be the developer's (unset → ~/.canongraph). The release gate
# caught exactly that: a `default` memory created under its fallback CANONGRAPH_HOME. So the
# process-level value is a sentinel directory nothing may write to: each test fails if the
# sentinel changed while it ran, and the session fails if it is not empty at the end.
_SENTINEL_HOME = tempfile.mkdtemp(prefix="cg-test-sentinel-home-")
os.environ["CANONGRAPH_HOME"] = _SENTINEL_HOME
# The Claude Code hooks fall back to the CanonGraph APP's launcher under the real HOME; most hook
# tests inherit the developer's HOME, where a real app may be installed. Never exec it from a test
# (tests of that fallback set their own HOME and clear this).
os.environ["CG_HOOKS_NO_APP_LAUNCHER"] = "1"
# cg156: the engine log (canongraph/enginelog.py) defaults to ~/Library/Logs/CanonGraph - the
# person's own log, which the suite filled with its invented routes and recomputes. Every test
# writes to a temporary folder instead (a test that inspects the log sets its own).
os.environ["CG_LOG_DIR"] = tempfile.mkdtemp(prefix="cg-test-logs-")

# The app's support folder (recordings, call settings, speech models) defaults to
# ~/Library/Application Support/CanonGraph: the person's own, where a real call may be recording
# while the suite runs. Reading's scheduler now asks whether a call is in progress, so a test that
# forgot to set this would read that folder and change its answer with the person's day. Every
# test gets an empty one; tests of calls set their own.
os.environ.setdefault("CG_SUPPORT_DIR", tempfile.mkdtemp(prefix="cg-test-support-"))

# The ~60s inbox-drain daemon (server._start_inbox_drain_timer) is started by any test that calls
# serve() and then lives for the whole process, ticking against whichever CANONGRAPH_HOME is
# current: mid-test it resolves and caches ANOTHER test's memory in server globals, and between
# tests it creates `default` under the sentinel. Off for the suite; its tick is tested directly
# (tests/test_server_drain_inbox.py calls _daemon_drain_tick()).
os.environ["CG_INBOX_DRAIN_INTERVAL"] = "0"

# cg92: a removal asked for through the agent's `manage` tool needs the person's yes (asked through
# the client) or the owner's standing permission. The suite written before that gives the
# permission; tests/test_manage_removals.py removes it to test the gate.
os.environ.setdefault("CG_AGENT_REMOVALS", "allow")
# The Briefing judge's calls are off by default in the product (CG_JUDGE_DAILY_CALLS=0). The
# judge's own tests exercise it switched on; the default is pinned in test_cg164_briefing_fixes.
os.environ.setdefault("CG_JUDGE_DAILY_CALLS", "90")
# Table matching (spreadsheet cells compared for conflicts) is OFF by default in the product since
# 2 Dec 2026. The suite was written with it on and still exercises it; the product default is
# pinned in tests/test_cg168c_base.py.
os.environ.setdefault("CG_CONFLICTS_TABLES_DEFAULT", "on")

# cg77: a REST write may leave its projection rebuild to a background catch-up (canongraph/
# deferred.py). The suite runs the synchronous path by default -- its REST tests read their own
# write at once; tests/test_cg77_busy_actions.py turns the deferral on where it tests it.
os.environ.setdefault("CG_DEFER_ACTIONS", "0")


_SENTINEL_STACKS = []


def _trap_sentinel_writes():
    """Record WHO creates a memory under the sentinel: the stack is the diagnosis."""
    import threading
    import traceback
    from canongraph import profile as _P
    orig = _P.create_profile

    def create_profile(*a, **kw):
        if os.path.realpath(_P.canongraph_home()) == os.path.realpath(_SENTINEL_HOME):
            _SENTINEL_STACKS.append(f"thread {threading.current_thread().name}:\n"
                                    + "".join(traceback.format_stack(limit=25)))
        return orig(*a, **kw)
    _P.create_profile = create_profile


_trap_sentinel_writes()


def _sentinel_entries():
    try:
        return sorted(os.listdir(_SENTINEL_HOME))
    except OSError:
        return []


@pytest.fixture(autouse=True)
def _isolate_canongraph_home(tmp_path_factory, monkeypatch, request):
    monkeypatch.setenv("CANONGRAPH_HOME", str(tmp_path_factory.mktemp("cg-home")))
    yield
    # A test that turned the inbox-drain daemon on (CG_INBOX_DRAIN_INTERVAL > 0, then serve())
    # must not leave it ticking into the next test's home.
    import sys as _sys
    _srv = _sys.modules.get("canongraph.server")
    if _srv is not None and getattr(_srv, "_INBOX_DRAIN_THREAD_STARTED", False):
        _srv._stop_inbox_drain_timer()
    # The health monitor's timer (health.Monitor, started by any /v1/health read) resolves the
    # active memory on each tick; left running it creates `default` in a later test's home.
    _health = _sys.modules.get("canongraph.health")
    if _health is not None:
        _health.stop_monitor(wait=20.0)
    # The reading scheduler (reading.watch, started with the HTTP server) looks at the active
    # memory once a minute, for ever.
    _reading = _sys.modules.get("canongraph.reading")
    if _reading is not None:
        _reading.stop_watch()
    # Re-reading's scheduler (rereading.watch, cg297) is the same kind of thread: left running it
    # resolved the profile in a later test's home once a minute (five teardown errors in one full run).
    _rereading = _sys.modules.get("canongraph.rereading")
    if _rereading is not None:
        _rereading.stop_watch()
    _recheck = _sys.modules.get("canongraph.calls.recheck")    # cg323: the same kind of scheduler thread
    if _recheck is not None:
        _recheck.stop_watch()
    _recall = _sys.modules.get("canongraph.recallcheck")    # cg316: the same kind of scheduler thread
    if _recall is not None:
        _recall.stop_watch()
    _idle = _sys.modules.get("canongraph.idle")             # cg325: one test's turns never hold back the next's
    if _idle is not None:
        _idle._reset()
    # One-shot background work a test started and did not wait for (a health report being
    # computed, a derived view being rebuilt, the Overview / Briefing worker a read started): let
    # it finish in THIS test's home. cg234: the Overview worker was left running into the next
    # test, resolved the profile in the gap between two tests' homes and cached the sentinel's.
    import threading as _threading
    for _t in list(_threading.enumerate()):
        if _t.name.startswith(("cg-health-report", "cg-derived-build", "cg-derived-save",
                                "cg-overview-build", "cg-briefing-build", "cg-briefing-live",
                                "canongraph-model-warmup")) \
                and _t is not _threading.current_thread():
            try:
                _t.join(20.0)
            except RuntimeError:        # listed, but not started yet on a slow machine: nothing to wait for
                pass
    # The model lane's one thread lives for the whole process: a names pass still in its hands
    # goes on in the next test's gap between two homes. Drop what is queued, let the one in hand end.
    _jobs = _sys.modules.get("canongraph.extraction_jobs")
    if _jobs is not None and (_jobs._CQ.unfinished_tasks or _jobs._CBUSY.is_set()):
        import time as _time
        _jobs.reset()
        _end = _time.monotonic() + 20.0
        while (_jobs._CQ.unfinished_tasks or _jobs._CBUSY.is_set()) and _time.monotonic() < _end:
            _time.sleep(0.02)
    # The start-up queue (a page's list read behind a request) is one thread for the whole process too:
    # a list still being read when its test ended opened the next home, or the sentinel's, by itself.
    _start = _sys.modules.get("canongraph.startup")
    if _start is not None and (_start._QUEUE or _start._RUNNING[0]):
        with _start._CV:
            _start._QUEUE.clear()
            _start._CV.wait_for(lambda: _start._RUNNING[0] is None, 20.0)
    after = _sentinel_entries()
    if after:
        # Anything in the sentinel appeared since the previous test's check (it is emptied after
        # each report): during this test, or in the gap after the one before it.
        shutil.rmtree(_SENTINEL_HOME, ignore_errors=True)
        os.makedirs(_SENTINEL_HOME, exist_ok=True)
        stacks = "\n".join(_SENTINEL_STACKS[:2])
        _SENTINEL_STACKS.clear()
        pytest.fail(f"{request.node.nodeid} (or a thread left running by it or the test before it) "
                    f"wrote to the process-level CANONGRAPH_HOME instead of its own: {after}\n"
                    f"{stacks}", pytrace=False)


def pytest_collection_finish(session):
    # Written already? Then it happened while IMPORTING / collecting — say so, precisely.
    if _sentinel_entries():
        print(f"\n✗ collection wrote {_sentinel_entries()} to the sentinel CANONGRAPH_HOME")


def pytest_sessionfinish(session, exitstatus):
    left = _sentinel_entries()
    if left:
        import time as _t
        for n in left:
            p = os.path.join(_SENTINEL_HOME, n)
            print(f"\n  {n}: created {_t.time() - os.stat(p).st_mtime:.0f}s before the session "
                  f"ended; contents {sorted(os.listdir(p)) if os.path.isdir(p) else '-'}")
        for st in _SENTINEL_STACKS[:3]:
            print("\n  created by:\n" + st)
        print(f"\n✗ the suite wrote {left} to the sentinel CANONGRAPH_HOME ({_SENTINEL_HOME}) — "
              "code ran outside a test's isolated memory home")
        session.exitstatus = 1
    shutil.rmtree(_SENTINEL_HOME, ignore_errors=True)


# ── ingest_file's confinement, and why the suite has to opt itself in ──────────────────────────
# `ingest_file` now refuses any path outside `CG_INGEST_ROOTS` (gate 2 F-7), which defaults to the
# user's HOME. Every test that ingests a fixture file writes it under pytest's tmp_path — which on
# macOS is /var/folders/..., i.e. NOT under home — so without this the confinement would refuse the
# entire suite.
#
# Pointing the roots at the session's temp root is the honest fix, not a bypass: the tests really
# are reading files the test wrote, in a directory the test owns. What must NOT happen is a blanket
# disable, because then the production default is never the thing under test. So this widens the
# roots to the temp tree ONLY, and the refusal paths are exercised for real in
# tests/test_ingest_confinement.py, which sets its own narrower roots and asserts on real refusals.
#
# Same shape as the home fixture above: autouse, so it is a FLOOR — a test that sets its own
# CG_INGEST_ROOTS still wins.
@pytest.fixture(autouse=True)
def _allow_ingest_from_tmp(tmp_path_factory, monkeypatch):
    import os as _os
    roots = [str(tmp_path_factory.getbasetemp()), _os.path.realpath(tempfile.gettempdir())]
    monkeypatch.setenv("CG_INGEST_ROOTS", _os.pathsep.join(roots))


@pytest.fixture(autouse=True)
def _review_queue_routing_off_unless_under_test(monkeypatch, request):
    """cg83: the engine now routes every pending finding to a quiet state (no review queue). The
    older review-volume tests pin the policy's own semantics, so the routing is off for them;
    tests/test_cg83_*.py run with it on (the default)."""
    if "cg83" not in os.path.basename(str(request.node.fspath)):
        monkeypatch.setenv("CG_NO_QUEUE", "off")
    yield


@pytest.fixture(autouse=True)
def _suite_runs_on_the_lean_surface():
    """cg60: a test that switches the MCP surface (or deletes CG_MCP_TOOLS, which now means `slim`)
    must not leave the shared server module on another surface for the tests after it."""
    yield
    srv = _sys.modules.get("canongraph.server")
    if srv is None or os.environ.get("CG_MCP_TOOLS") != "lean":
        return
    names = set(srv.mcp._tool_manager._tools)
    if "remember" in names or ("ingest_document" not in names and not os.environ.get("CG_READ_ONLY")):
        srv._register_read_tools()


@pytest.fixture()
def log_store():
    """A LogStore under test (the embedded SqliteLogStore)."""
    from canongraph.topology import load_topology
    t = load_topology("topologies/buyout-pe.yaml")
    kw = dict(resolution=t.resolution_map(),
              entity_types=[e.key for e in t.entities],
              relationships={r.key: (r.from_, r.to) for r in t.relationships},
              # Mirror make_backend's wiring so store-level tests see production identity
              # derivation. buyout-pe opts no type into the personal-name fold, so this is {}.
              personal_names=t.personal_name_map())
    from canongraph.backends.sqlite_log_store import SqliteLogStore
    d = tempfile.mkdtemp()
    s = SqliteLogStore(f"{d}/log.sqlite", **kw)
    s.init_schema()
    yield s
    s.close()
    shutil.rmtree(d, ignore_errors=True)


class _SeededSqliteGraph:
    """The embedded SqliteGraphStore under the graph conformance suite.

    It has no entity tables of its own: it serves entities/relationships straight from the LOG
    store's materialized rows. So a synthetic conformance snapshot is first written THERE — exactly
    the rows materialization would have produced — and only then handed to the real store, which
    projects the chunk side (vectors + link mentions) as it does in production."""

    def __init__(self, topology, d):
        from canongraph.backends.sqlite_graph_store import SqliteGraphStore
        from canongraph.backends.sqlite_log_store import SqliteLogStore
        self.log = SqliteLogStore(f"{d}/log.sqlite", resolution=topology.resolution_map(),
                                  entity_types=[e.key for e in topology.entities])
        self.log.init_schema()
        self.store = SqliteGraphStore(topology, self.log, f"{d}/chunk_vec.sqlite")

    def _seed(self, snap, wipe):
        import json as _json
        with self.log._transaction():
            if wipe:
                self.log._conn.execute("DELETE FROM entity")
                self.log._conn.execute("DELETE FROM relationship")
            for e in snap.get("entities") or []:
                self.log._conn.execute(
                    "INSERT OR REPLACE INTO entity (entity_id, entity_type, natural_key, properties) "
                    "VALUES (?,?,?,?)", (e["entity_id"], e["entity_type"], e["natural_key"],
                                         _json.dumps(e["properties"], sort_keys=True)))
            for r in snap.get("relationships") or []:
                self.log._conn.execute(
                    "INSERT OR REPLACE INTO relationship (rel_key, from_entity_id, to_entity_id, "
                    "properties) VALUES (?,?,?,?)", (r["rel_key"], r["from_entity_id"],
                                                     r["to_entity_id"],
                                                     _json.dumps(r["properties"], sort_keys=True)))

    def project(self, snap):
        self._seed(snap, wipe=False)
        self.store.project(snap)

    def project_incremental(self, snap):
        self._seed(snap, wipe=False)
        self.store.project_incremental(snap)

    def rebuild(self, snap):
        self._seed(snap, wipe=True)
        self.store.rebuild(snap)

    def close(self):
        self.store.close()
        self.log.close()

    def __getattr__(self, name):
        return getattr(self.store, name)


@pytest.fixture()
def graph_store():
    """A GraphStore under test: the embedded SqliteGraphStore, which has no Cypher engine
    (Cypher-bodied conformance tests skip; their declarative twins run)."""
    from canongraph.topology import load_topology
    t = load_topology("topologies/buyout-pe.yaml")
    d = tempfile.mkdtemp()
    g = _SeededSqliteGraph(t, d)
    yield g
    g.close()
    shutil.rmtree(d, ignore_errors=True)



# ── cg36: the precision gate is OFF for the pre-cg36 suite ───────────────────────────────────
# canongraph/precision.py keeps every extraction path measured below the 95% bar out of the
# automatic (`auto` / `tentative`) tiers. The autonomy, admission, subject and graph-quality tests
# exercise the MECHANICS of those tiers with a fake model whose findings sit on such paths, so
# they run with the gate off (the previous behaviour, `CG_PRECISION_GATE=off`). The gate itself —
# on (opt-in since A2) — is tested in tests/test_cg36_source.py, which sets the variable per test.
@pytest.fixture(autouse=True)
def _precision_gate_off_for_legacy_tests(request, monkeypatch):
    if "test_cg36_" not in request.node.nodeid:
        monkeypatch.setenv("CG_PRECISION_GATE", "off")
    yield


@pytest.fixture(autouse=True)
def _the_test_thread_is_never_left_marked_background():
    """A test that runs a background thread's body on the test thread itself (cg277's refresher tests do)
    leaves that thread marked "background" and "may not create a project" for every later test: linked
    refreshes are then handed to a worker that does not exist, and 19 unrelated tests failed in a full run."""
    yield
    import sys as _sys
    bp = _sys.modules.get("canongraph.bgpriority")
    if bp is not None:
        for flag in ("background", "never_create"):
            if hasattr(bp._LOCAL, flag):
                delattr(bp._LOCAL, flag)


@pytest.fixture(autouse=True)
def _no_save_reminder_left_on():
    """`serve()` switches the save reminder on for its process; a test that calls it must not leave
    every later test's search and read replies one line longer."""
    from canongraph import slim
    slim.SAVE_REMINDER_ON[0] = False
    slim._SAVE_STATE.update(calls=0, saved=False, project=None)
    yield
    slim.SAVE_REMINDER_ON[0] = False


@pytest.fixture(autouse=True)
def _connector_reads_setting_put_back():
    """`serve()` switches the extra read connections on for its whole process; a test that starts it in this
    process must not hand that to the next one."""
    from canongraph.backends import sqlite_log_store as sls
    before = sls.READERS_BY_DEFAULT[0]
    yield
    sls.READERS_BY_DEFAULT[0] = before


@pytest.fixture(autouse=True)
def _enough_free_memory(monkeypatch):
    """Transcription waits while the machine has under a few GB free, which is right in the app and would
    hang a test on a small one (GitHub's 7 GB Macs). A test about that wait sets its own figure."""
    from canongraph.calls import sttmodels
    real = sttmodels.available_ram_bytes
    monkeypatch.setattr(sttmodels, "available_ram_bytes", lambda: max(real() or 0, 16 << 30))
