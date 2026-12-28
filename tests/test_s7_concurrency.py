"""s7: two engines on one project (rebuilds, state files, lock files).

The desktop app runs one engine and each AI app runs its own on the same project files. Every test
here puts two store objects (or two processes) on the same files and shows the meeting is safe,
and that ONE engine does exactly the work it did before.
"""
import shutil
import tempfile

import pytest

from canongraph.backends.sqlite_graph_store import SqliteGraphStore
from canongraph.backends.sqlite_log_store import SqliteLogStore
from canongraph.project import Projector
from canongraph.topology import load_topology


class _FakeEmbedder:
    dim = 8

    def embed(self, texts):
        return [[float((len(t) % 5) + 1)] * self.dim for t in texts]

    def identity(self):
        return {"provider": "fake", "model": "f", "version": "", "dim": self.dim,
                "normalize": False}

    def identity_string(self):
        return "fake:f::8"


def _open(t, tmp_path, vec):
    log = SqliteLogStore(str(tmp_path / "log.sqlite"), resolution=t.resolution_map(),
                         entity_types=[e.key for e in t.entities],
                         relationships={r.key: (r.from_, r.to) for r in t.relationships})
    log.init_schema()
    graph = SqliteGraphStore(t, log, vec)
    return log, graph, Projector(log, graph, t, embedder=_FakeEmbedder())


@pytest.fixture()
def two(tmp_path):
    """Engine A and engine B: two store objects on the same files."""
    t = load_topology("topologies/buyout-pe.yaml")
    d = tempfile.mkdtemp()
    vec = f"{d}/chunk_vec.sqlite"
    a = _open(t, tmp_path, vec)
    b = _open(t, tmp_path, vec)
    yield a, b
    for log, graph, _p in (a, b):
        graph.close()
        log.close()
    shutil.rmtree(d, ignore_errors=True)


def _ingest(log, proj, doc_id, text):
    with log.write_lock():
        log.append_events([{"kind": "document", "payload": {
            "doc_id": doc_id, "text": text, "source": doc_id, "links": []}}])
        log.apply_incremental()
        proj.project()


def _hits(log, word):
    return [h["doc_id"] for h in log.keyword_search(word, 10)]


# ---- H1 ---------------------------------------------------------------------------------------

def test_h1_a_document_indexed_by_another_engine_during_a_rebuild_survives(two):
    (log_a, graph_a, proj_a), (log_b, _graph_b, proj_b) = two
    _ingest(log_a, proj_a, "alder", "Alder note about harbour cranes.")
    # engine B indexes "Larch memo" between engine A's replay and its graph rebuild
    real = graph_a.rebuild
    fired = []

    def rebuild_then_b_lands_first(snap):
        if not fired:
            fired.append(1)
            _ingest(log_b, proj_b, "larch", "Larch memo about lighthouse lamps.")
        return real(snap)

    graph_a.rebuild = rebuild_then_b_lands_first
    with log_a.write_lock():
        log_a.redact_document("alder")
        proj_a.rebuild_from_log()
    assert fired
    # the memo is in the document list ...
    assert "larch" in [d["doc_id"] for d in log_a.current_documents()]
    # ... and search finds it, and nothing says it is behind
    assert _hits(log_a, "lighthouse") == ["larch"]
    assert log_a.projection_lag()["up_to_date"]


def test_h1_one_engine_rebuild_marks_the_head_and_does_no_extra_projection(two, monkeypatch):
    (log_a, _graph_a, proj_a), _b = two
    _ingest(log_a, proj_a, "alder", "Alder note about harbour cranes.")
    _ingest(log_a, proj_a, "birch", "Birch note about ferries.")
    calls = []
    real_project = Projector.project
    monkeypatch.setattr(Projector, "project",
                        lambda self: calls.append(1) or real_project(self))
    with log_a.write_lock():
        proj_a.rebuild_from_log()
    assert calls == []
    lag = log_a.projection_lag()
    assert lag["up_to_date"] and lag["projected"] == lag["head"]
    assert _hits(log_a, "ferries") == ["birch"]


# ---- H2 ---------------------------------------------------------------------------------------

class _Resolved:
    root = ""


def _stale(log):
    """Documents in the log and materialised, but never projected (the watermark an upgrade leaves)."""
    with log.write_lock():
        log.append_events([{"kind": "document", "payload": {
            "doc_id": d, "text": t, "source": d, "links": []}} for d, t in
            (("alder", "Alder note about harbour cranes."), ("birch", "Birch note about ferries."))])
        log.apply_incremental()
    assert log.projected_watermark() == 0


def _count_rebuilds(proj, monkeypatch):
    calls = []
    real = proj.rebuild_from_log
    monkeypatch.setattr(proj, "rebuild_from_log",
                        lambda **kw: calls.append(1) or real(**kw))
    return calls


def test_h2_one_engine_opening_a_stale_project_rebuilds_once_as_before(two, monkeypatch):
    from canongraph.server import _catch_up_projection
    (log_a, _g, proj_a), _b = two
    _stale(log_a)
    calls = _count_rebuilds(proj_a, monkeypatch)
    _catch_up_projection(log_a, proj_a, _Resolved())
    assert calls == [1]
    assert log_a.projection_lag()["up_to_date"]
    assert _hits(log_a, "ferries") == ["birch"]
    # and a second open of the now-current project does nothing
    _catch_up_projection(log_a, proj_a, _Resolved())
    assert calls == [1]


def test_h2_an_engine_that_lost_the_race_does_not_repeat_the_rebuild(two, monkeypatch):
    from canongraph.server import _catch_up_projection
    (log_a, _ga, proj_a), (log_b, _gb, proj_b) = two
    _stale(log_a)
    # A read the watermark as 0, then B finished the whole rebuild before A took the claim.
    real_wm = log_a.projected_watermark
    seen = []

    def wm():
        if not seen:
            seen.append(1)
            return 0
        return real_wm()

    monkeypatch.setattr(log_a, "projected_watermark", wm)
    _catch_up_projection(log_b, proj_b, _Resolved())
    calls = _count_rebuilds(proj_a, monkeypatch)
    _catch_up_projection(log_a, proj_a, _Resolved())
    assert calls == []


def test_h2_an_engine_does_not_wait_for_or_repeat_a_rebuild_another_is_running(two, monkeypatch):
    from canongraph.server import _catch_up_projection
    from canongraph.xlock import file_lock
    from canongraph.server import _rebuild_claim_path
    (log_a, _ga, proj_a), _b = two
    _stale(log_a)
    calls = _count_rebuilds(proj_a, monkeypatch)
    with file_lock(_rebuild_claim_path(log_a)):          # another engine is rebuilding
        _catch_up_projection(log_a, proj_a, _Resolved())  # returns at once, no second rebuild
        assert calls == []
    # that engine died (the kernel dropped its claim): the next open takes the work over
    # (this call, or the waiter the first call left behind when it gets the freed claim first: one rebuild, once)
    _catch_up_projection(log_a, proj_a, _Resolved())
    end = time.monotonic() + 20
    while not (calls and log_a.projection_lag()["up_to_date"]) and time.monotonic() < end:
        time.sleep(0.02)
    assert log_a.projection_lag()["up_to_date"]
    time.sleep(0.7)                                       # past the waiter's next look: it repeats nothing
    assert calls == [1]


def test_h2_a_claim_file_left_behind_by_a_dead_engine_blocks_nobody(two, monkeypatch):
    from canongraph.server import _catch_up_projection, _rebuild_claim_path
    (log_a, _ga, proj_a), _b = two
    _stale(log_a)
    open(_rebuild_claim_path(log_a), "w").write("1234 99999")     # a stamp of a pid not running
    calls = _count_rebuilds(proj_a, monkeypatch)
    _catch_up_projection(log_a, proj_a, _Resolved())
    assert calls == [1]


# ---- M1 ---------------------------------------------------------------------------------------

import json
import os
import threading
import types


def _fake_S(tmp_path):
    return types.SimpleNamespace(
        _resolved=lambda: types.SimpleNamespace(data_dir=str(tmp_path), name="sorrel"))


def test_m1_backfill_marks_noted_by_many_writers_are_all_kept(tmp_path):
    from canongraph.tabular import backfill as BF
    S_ = _fake_S(tmp_path)
    errs = []

    def writer(w):
        try:
            for i in range(25):
                BF.note_expanded(S_, f"doc-{w}-{i}", f"v{i}")
        except Exception as exc:  # noqa: BLE001
            errs.append(exc)

    ts = [threading.Thread(target=writer, args=(w,)) for w in range(8)]
    [t.start() for t in ts]
    [t.join() for t in ts]
    assert not errs
    st = BF.load_state(S_)
    assert len(st["done"]) == 8 * 25                       # none lost, the file never torn
    assert not [f for f in os.listdir(tmp_path) if f.endswith(".tmp")]


def test_m1_a_running_backfill_keeps_a_mark_another_writer_noted_meanwhile(tmp_path):
    from canongraph.tabular import backfill as BF
    S_ = _fake_S(tmp_path)
    run = {"run_id": "tl1-aaaa", "status": "running", "docs": ["alder"],
           "progress": {"alder": "planned"}, "pid": os.getpid()}
    BF.update_state(S_, lambda st: st["runs"].append(run))
    BF.note_expanded(S_, "birch", "v2")                    # extraction of another document
    run["progress"]["alder"] = "done"
    BF.checkpoint(S_, run, {"alder": "v1"})               # the run's next save
    st = BF.load_state(S_)
    assert st["done"] == {"alder": "v1", "birch": "v2"}
    assert st["runs"][0]["progress"]["alder"] == "done"



from tests.test_l1_table_backfill import old_memory  # noqa: E402,F401  (the fixture)


def test_m1_a_backfill_run_keeps_a_mark_noted_by_extraction_during_it(old_memory, monkeypatch):
    from canongraph.tabular import backfill as BF
    S_ = old_memory
    real = S_._refresh_table_figures
    fired = []

    def refresh(*a, **kw):
        if not fired:
            fired.append(1)
            BF.note_expanded(S_, "rowan-extra", "v7")      # extraction of another document
        return real(*a, **kw)

    monkeypatch.setattr(S_, "_refresh_table_figures", refresh)
    rep = BF.run(S_, use_model=False)
    assert rep["state"] == "done" and fired
    st = BF.load_state(S_)
    assert st["done"].get("rowan-extra") == "v7"
    assert st["runs"][0]["status"] == "done" and len(st["runs"]) == 1


# ---- graph2 state (M1) ------------------------------------------------------------------------

def test_m1_graph2_runs_saved_by_many_writers_are_all_kept(tmp_path):
    from canongraph import graph2 as G2
    S_ = _fake_S(tmp_path)
    errs = []

    def writer(w):
        try:
            for i in range(20):
                G2._update(S_, {"run_id": f"r{w}-{i}", "state": "running"}, state="running")
        except Exception as exc:  # noqa: BLE001
            errs.append(exc)

    ts = [threading.Thread(target=writer, args=(w,)) for w in range(6)]
    [t.start() for t in ts]
    [t.join() for t in ts]
    assert not errs
    assert len(G2.load_state(S_)["runs"]) == 6 * 20
    assert not [f for f in os.listdir(tmp_path) if f.endswith(".tmp")]


# ---- M2: no two writers share a temp file name -------------------------------------------------

def _record_replace(monkeypatch):
    srcs = []
    real = os.replace
    monkeypatch.setattr(os, "replace", lambda a, b, *k, **kw: (srcs.append(str(a)), real(a, b))[1])
    return srcs


def _w_digest(d):
    from canongraph import digest
    return lambda: digest.write_watermark(str(d), 3, 1)


def _w_topology(d):
    from canongraph import schema_ops
    (d / "src.yaml").write_text("a: 1\n")
    return lambda: schema_ops._install_topology(str(d / "src.yaml"), str(d / "topology.yaml"))


def _w_voices(d):
    from pathlib import Path
    from canongraph.calls import voices
    return lambda: voices._save(Path(d / "v.json"), {"v": 1, "people": {}})


def _w_topology_cache(d):
    from canongraph import schema_log
    return lambda: schema_log._atomic_write(str(d / "cache.yaml"), "x: 1\n")


def _w_claude_code(d):
    from canongraph import claude_code_integration as C
    return lambda: C._write_json(str(d / "settings.json"), {"a": 1})


def _w_archive(d):
    from canongraph import project_archive as P
    return lambda: P._write_json_atomic(str(d / "m.json"), {"a": 1})


def _w_pages(d):
    from canongraph.pages import store
    return lambda: store._write(str(d / "p" / "page.json"), {"a": 1})


def _w_forgetting(d):
    from canongraph import forgetting
    return lambda: forgetting.bump(str(d))


def _w_readgate(d):
    from canongraph import readgate
    return lambda: readgate._write_self(str(d), 2)


@pytest.mark.parametrize("make", [_w_digest, _w_topology, _w_voices, _w_topology_cache,
                                  _w_claude_code, _w_archive, _w_pages, _w_forgetting,
                                  _w_readgate])
def test_m2_two_writes_never_share_a_temp_name(make, tmp_path, monkeypatch):
    write = make(tmp_path)
    srcs = _record_replace(monkeypatch)
    write()
    write()
    assert len(srcs) >= 2 and len(set(srcs)) == len(srcs), srcs
    assert not [f for f in tmp_path.rglob("*.tmp")]       # none left behind


def test_m2_the_other_writers_take_their_temp_name_from_the_one_helper():
    import canongraph
    root = os.path.dirname(canongraph.__file__)
    for rel in ("reading.py", "mirror.py", "client_repair.py", "autonomy/independence.py",
                "ledger/session.py", "server.py"):
        text = open(os.path.join(root, rel), encoding="utf-8").read()
        assert "unique_tmp" in text, rel


# ---- L1: the run claims of re-reading and call summaries ---------------------------------------

import multiprocessing
import time


def _dead_pid():
    pid = os.fork()
    if pid == 0:
        os._exit(0)
    os.waitpid(pid, 0)
    return pid


def _rr_S(tmp_path):
    return _fake_S(tmp_path)


def _stamp_file(p, pid, token="other", start=None):
    p.write_text(json.dumps({"pid": pid, "start": start, "token": token}))


def test_l1_release_never_removes_a_claim_another_engine_took_over(tmp_path):
    from canongraph import rereading as RR
    S_ = _rr_S(tmp_path)
    assert RR._claim(S_)
    lock = RR._dir(S_) / "run.lock"
    lock.unlink()                                     # this run lapsed and engine B took the claim
    _stamp_file(lock, os.getppid(), token="engine-b")
    RR._release(S_)
    assert lock.exists() and json.loads(lock.read_text())["token"] == "engine-b"


def test_l1_a_claim_whose_owner_is_not_running_is_taken_over_at_once(tmp_path):
    from canongraph import rereading as RR
    S_ = _rr_S(tmp_path)
    lock = RR._dir(S_)
    lock.mkdir(parents=True)
    _stamp_file(lock / "run.lock", _dead_pid())       # fresh mtime, owner gone
    assert not RR._lock_fresh(S_)
    assert RR._claim(S_)
    RR._release(S_)
    assert not (lock / "run.lock").exists()


def test_l1_a_claim_whose_owner_is_running_is_respected(tmp_path):
    from canongraph import rereading as RR
    S_ = _rr_S(tmp_path)
    d = RR._dir(S_)
    d.mkdir(parents=True)
    _stamp_file(d / "run.lock", os.getppid())          # another running process
    assert RR._lock_fresh(S_)
    assert not RR._claim(S_)
    assert (d / "run.lock").exists()


def test_l1_one_engine_claims_and_releases_as_before(tmp_path):
    from canongraph import rereading as RR
    S_ = _rr_S(tmp_path)
    assert RR._claim(S_) and not RR._claim(S_)         # one run at a time in a process
    RR._release(S_)
    assert not (RR._dir(S_) / "run.lock").exists()
    assert RR._claim(S_)
    RR._release(S_)


def _contender(data_dir, barrier, out, after):
    from canongraph import rereading as RR
    from canongraph.calls import jobs
    jobs._SELF_START.clear()                        # a forked child must read its own start time
    jobs._START_CACHE.clear()
    barrier.wait()
    out.put(bool(RR._claim(_fake_S(data_dir))))
    after.wait()                                    # a winner stays alive until all have tried


def test_l1_two_engines_that_both_see_one_stale_claim_do_not_both_take_it(tmp_path):
    ctx = multiprocessing.get_context("fork")
    both, seen_wins = 0, []
    for rnd in range(60):
        from canongraph import rereading as RR
        dd = tmp_path / f"p{rnd}"
        (RR._dir(_fake_S(dd))).mkdir(parents=True)
        lock = RR._dir(_fake_S(dd)) / "run.lock"
        _stamp_file(lock, _dead_pid() if rnd % 2 else os.getppid())
        old = time.time() - 7200
        os.utime(lock, (old, old))                      # stale by age, whoever the owner was
        barrier, out, after = ctx.Barrier(6), ctx.Queue(), ctx.Barrier(6)
        ps = [ctx.Process(target=_contender, args=(str(dd), barrier, out, after))
              for _ in range(6)]
        [p.start() for p in ps]
        [p.join() for p in ps]
        wins = sum(1 for _ in range(6) if out.get())
        both += wins != 1
        seen_wins.append(wins)
    assert both == 0, seen_wins


def test_l1_call_summary_claims_follow_the_same_rules(tmp_path, monkeypatch):
    from canongraph.calls import summary
    monkeypatch.setattr(summary, "_auto_dir", lambda: tmp_path)
    assert summary._claim("aa11") and not summary._claim("aa11")
    summary._release("aa11")
    assert not (tmp_path / "aa11.lock").exists()
    assert summary._claim("aa11")
    (tmp_path / "aa11.lock").unlink()                  # lapsed; engine B holds it now
    _stamp_file(tmp_path / "aa11.lock", os.getppid(), token="engine-b")
    summary._release("aa11")
    assert (tmp_path / "aa11.lock").exists()
    (tmp_path / "bb22.lock").write_text(json.dumps({"pid": _dead_pid(), "start": None, "token": "x"}))
    assert summary._claim("bb22")                       # a dead owner's claim is taken over
    summary._release("bb22")


# ---- L2: first-seen dates ----------------------------------------------------------------------

def test_l2_first_seen_ids_listed_at_the_same_moment_are_all_kept(tmp_path):
    from canongraph import findings
    S_ = _fake_S(tmp_path)
    barrier = threading.Barrier(8)
    errs = []

    def lister(w):
        try:
            barrier.wait()
            for i in range(15):
                findings._first_seen(S_, [f"f-{w}-{i}"], f"2026-01-{w + 1:02d}")
        except Exception as exc:  # noqa: BLE001
            errs.append(exc)

    ts = [threading.Thread(target=lister, args=(w,)) for w in range(8)]
    [t.start() for t in ts]
    [t.join() for t in ts]
    assert not errs
    seen = json.loads(open(findings._seen_path(S_)).read())
    assert len(seen) == 8 * 15                              # none lost, so none re-dated later
    assert seen["f-3-7"] == "2026-01-04"


def test_l2_one_engine_listing_known_ids_writes_nothing(tmp_path):
    from canongraph import findings
    S_ = _fake_S(tmp_path)
    assert findings._first_seen(S_, ["alder"], "2026-01-02") == {"alder": "2026-01-02"}
    p = findings._seen_path(S_)
    before = os.stat(p).st_mtime_ns
    assert findings._first_seen(S_, ["alder"], "2026-02-09") == {"alder": "2026-01-02"}
    assert os.stat(p).st_mtime_ns == before


# ---- round 2 (review F1-F7) -------------------------------------------------------------------

def _b_appends_unmaterialised(log_b):
    log_b.append_events([{"kind": "document", "payload": {
        "doc_id": "larch", "text": "Larch memo about lighthouse lamps.", "source": "larch",
        "links": []}}])


def test_f1_project_never_marks_past_an_event_that_is_logged_but_not_materialised(two):
    (log_a, _ga, proj_a), (log_b, _gb, proj_b) = two
    _ingest(log_a, proj_a, "alder", "Alder note about harbour cranes.")
    with log_a.write_lock():
        log_a.append_events([{"kind": "document", "payload": {
            "doc_id": "birch", "text": "Birch note about ferries.", "source": "birch", "links": []}}])
        log_a.apply_incremental()
    _b_appends_unmaterialised(log_b)                       # B: appended, not yet materialised
    with log_a.write_lock():
        proj_a.project()
    lag = log_a.projection_lag()
    assert lag["projected"] < lag["head"] and not lag["up_to_date"]
    # B finishes its ingest; repeated passes converge on the head and the document is found
    with log_b.write_lock():
        log_b.apply_incremental()
        proj_b.project()
        proj_b.project()
    assert log_b.projection_lag()["up_to_date"]
    assert _hits(log_b, "lighthouse") == ["larch"]


def test_f1_one_engine_marks_the_head_after_every_ingest(two):
    (log_a, _ga, proj_a), _b = two
    for i, w in enumerate(("alder", "birch", "rowan")):
        _ingest(log_a, proj_a, w, f"{w.title()} note about topic{i}.")
        lag = log_a.projection_lag()
        assert lag["projected"] == lag["head"]
    with log_a.write_lock():
        proj_a.project()                                   # nothing new: the mark stays the head
    assert log_a.projection_lag()["projected"] == log_a.head_event_id()


def test_f2_a_write_during_another_process_rebuild_does_not_repeat_the_rebuild(two):
    from canongraph.server import _rebuild_claim_path
    from canongraph.xlock import file_lock
    (log_a, _ga, proj_a), (log_b, graph_b, proj_b) = two
    _stale(log_a)
    calls = []
    real = graph_b.rebuild
    graph_b.rebuild = lambda snap: calls.append(1) or real(snap)
    # an untracked lock stands for another process: this one does not hold it
    with file_lock(_rebuild_claim_path(log_b), track=False):
        _ingest(log_b, proj_b, "cedar", "Cedar note about tugboats.")
        assert calls == []                                 # no O(corpus) rebuild beside the other's
        assert log_b.projected_watermark() == 0            # left behind, safe
        assert "cedar" in [d["doc_id"] for d in log_b.current_documents()]
    _ingest(log_b, proj_b, "elm", "Elm note about quays.")  # nobody rebuilding: as before
    assert calls == [1] and log_b.projection_lag()["up_to_date"]
    assert _hits(log_b, "tugboats") == ["cedar"]


def _waiter_threads():
    return [t for t in threading.enumerate() if t.name == "cg-rebuild-wait"]


def test_f3_an_engine_that_skipped_the_rebuild_catches_up_when_the_holder_finishes(two, monkeypatch):
    from canongraph import deferred, server as SV
    from canongraph.xlock import file_lock
    (log_a, _ga, proj_a), (log_b, _gb, proj_b) = two
    monkeypatch.setattr(SV, "_REBUILD_WAIT_POLL_S", 0.02)
    _stale(log_a)
    res = types.SimpleNamespace(root="", data_dir="", name="f3-current")
    claim = SV._rebuild_claim_path(log_a)
    with file_lock(claim, track=False):                    # another process rebuilds
        SV._catch_up_projection(log_b, proj_b, res)
        assert deferred._INFLIGHT.get("mem:f3-current", 0) == 1      # reported as updating
        _ingest(log_b, proj_b, "cedar", "Cedar note about tugboats.")
        assert log_b.projected_watermark() == 0
    # the other process's rebuild lands its result (same files), then its lock goes
    with log_a.write_lock():
        proj_a.rebuild_from_log()
    for t in _waiter_threads():
        t.join(5)
    assert not _waiter_threads()
    assert deferred._INFLIGHT.get("mem:f3-current", 0) == 0
    assert log_b.projection_lag()["up_to_date"]
    assert _hits(log_b, "tugboats") == ["cedar"]


def test_f3_a_holder_that_died_mid_rebuild_is_replaced_by_the_waiter(two, monkeypatch):
    from canongraph import server as SV
    from canongraph.xlock import file_lock
    (log_a, _ga, proj_a), (log_b, _gb, proj_b) = two
    monkeypatch.setattr(SV, "_REBUILD_WAIT_POLL_S", 0.02)
    _stale(log_a)
    res = types.SimpleNamespace(root="", data_dir="", name="f3-dead")
    with file_lock(SV._rebuild_claim_path(log_a), track=False):
        SV._catch_up_projection(log_b, proj_b, res)
    for t in _waiter_threads():                            # the holder is gone, watermark still 0
        t.join(5)
    assert log_b.projection_lag()["up_to_date"]
    assert _hits(log_b, "ferries") == ["birch"]


def test_f3_the_waiter_ends_when_the_store_closes(two, monkeypatch):
    from canongraph import deferred, server as SV
    from canongraph.xlock import file_lock
    (log_a, _ga, proj_a), (log_b, _gb, proj_b) = two
    monkeypatch.setattr(SV, "_REBUILD_WAIT_POLL_S", 0.02)
    _stale(log_a)
    res = types.SimpleNamespace(root="", data_dir="", name="f3-close")
    with file_lock(SV._rebuild_claim_path(log_a), track=False):
        SV._catch_up_projection(log_b, proj_b, res)
        assert _waiter_threads()
        log_b.close_readers()
        for t in _waiter_threads():
            t.join(5)
        assert not _waiter_threads()
    assert deferred._INFLIGHT.get("mem:f3-close", 0) == 0


def test_f4_a_second_engine_sees_the_claim_of_the_first_at_once(old_memory, monkeypatch):
    from canongraph.tabular import backfill as BF
    S_ = old_memory
    who = {"pid": 111}
    monkeypatch.setattr(BF.os, "getpid", lambda: who["pid"])
    monkeypatch.setattr(BF, "_alive", lambda pid: pid == 111)
    run = {"run_id": "tl1-dead", "status": "running", "docs": [], "progress": {}, "pid": 99999999,
           "head_before": 0, "attempts": {}}
    BF.update_state(S_, lambda st: st["runs"].append(run))
    seen = []
    real = BF._pending_extraction

    def b_arrives(S):
        if not seen:
            who["pid"] = 222                               # engine B calls run() right now
            seen.append(BF.run(S_, use_model=False))
            who["pid"] = 111
        return real(S)

    monkeypatch.setattr(BF, "_pending_extraction", b_arrives)
    BF.run(S_, use_model=False)
    assert seen and seen[0]["state"] == "busy" and seen[0]["run_id"] == "tl1-dead"


def _spy_ps(monkeypatch, tmp_path, locks):
    from canongraph import runclaim
    from canongraph.calls import jobs
    held = {"guard": False}
    real_guard = runclaim._guard

    class G:
        def __init__(self, p):
            self.g = real_guard(p)

        def __enter__(self):
            held["guard"] = True
            return self.g.__enter__()

        def __exit__(self, *a):
            held["guard"] = False
            return self.g.__exit__(*a)

    monkeypatch.setattr(runclaim, "_guard", G)
    bad = []
    real_start = jobs._read_start

    def spy(pid):
        if held["guard"] or any(lk.locked() for lk in locks):
            bad.append(pid)
        return real_start(pid)

    monkeypatch.setattr(jobs, "_read_start", spy)
    jobs._SELF_START.clear()
    jobs._START_CACHE.clear()
    return bad


def test_f5_no_ps_runs_under_the_guard_or_the_summary_lock(tmp_path, monkeypatch):
    from canongraph.calls import summary
    bad = _spy_ps(monkeypatch, tmp_path, [summary._AUTO_LOCK])
    monkeypatch.setattr(summary, "_auto_dir", lambda: tmp_path)
    _stamp_file(tmp_path / "h1.lock", os.getppid(), start=1)      # a running owner, an old start time
    assert summary._claim("h1") is False or True                  # (taken over or not: the ps is the point)
    summary._release("h1")
    assert bad == []


def test_f5_a_stamp_that_changed_while_it_was_judged_is_not_removed(tmp_path, monkeypatch):
    from canongraph import runclaim
    p = tmp_path / "x.lock"
    _stamp_file(p, _dead_pid(), token="old")
    real = runclaim._owner_gone

    def gone_then_b_takes_over(st):
        v = real(st)
        p.unlink()
        _stamp_file(p, os.getppid(), token="engine-b")
        return v

    monkeypatch.setattr(runclaim, "_owner_gone", gone_then_b_takes_over)
    assert runclaim.claim(p, 3600) is None
    assert json.loads(p.read_text())["token"] == "engine-b"


def test_f6_a_release_with_no_token_removes_only_a_claim_this_process_owns(tmp_path):
    from canongraph import runclaim
    p = tmp_path / "y.lock"
    _stamp_file(p, os.getppid(), token="engine-b")
    runclaim.release(p, None)
    assert p.exists()                                      # another engine's: untouched
    token = runclaim.claim(tmp_path / "z.lock", 3600)
    assert token
    runclaim.release(tmp_path / "z.lock", None)
    assert not (tmp_path / "z.lock").exists()              # ours: removed


def test_f7_a_store_whose_replay_returns_nothing_is_not_marked_past_what_is_materialised(two):
    (log_a, graph_a, proj_a), (log_b, _gb, _pb) = two
    _ingest(log_a, proj_a, "alder", "Alder note about harbour cranes.")
    real_replay = log_a.replay
    log_a.replay = lambda **kw: (real_replay(**kw), None)[1]
    real = graph_a.rebuild

    def b_appends(snap):
        _b_appends_unmaterialised(log_b)
        return real(snap)

    graph_a.rebuild = b_appends
    with log_a.write_lock():
        proj_a.rebuild_from_log()
    lag = log_a.projection_lag()
    assert lag["projected"] < lag["head"]


def test_m2_reading_save_brief_writes_through_a_temp_of_its_own(tmp_path, monkeypatch):
    from canongraph import reading
    S_ = _fake_S(tmp_path)
    monkeypatch.setattr(reading, "brief", lambda S: "A brief.")
    srcs = _record_replace(monkeypatch)
    assert reading.save_brief(S_) == "A brief."
    reading.save_brief(S_)
    assert len(srcs) == 2 and len(set(srcs)) == 2, srcs
    assert not list(tmp_path.rglob("*.tmp"))
    assert (tmp_path / "reading" / reading.BRIEF_FILE).read_text() == "A brief."


def test_m2_client_repair_writes_through_a_temp_of_its_own(tmp_path, monkeypatch):
    from canongraph import client_repair
    path = str(tmp_path / "settings.json")
    srcs = _record_replace(monkeypatch)
    assert client_repair.repair_client("claude-code", path, "engine-bin", now=1.0)["written"]
    open(path, "w").write('{"mcpServers": {}}')
    assert client_repair.repair_client("claude-code", path, "engine-bin", now=2.0)["written"]
    assert len(srcs) == 2 and len(set(srcs)) == 2, srcs
    assert not list(tmp_path.rglob("*.tmp"))
