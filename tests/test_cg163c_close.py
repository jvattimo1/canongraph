"""cg163c - what the cg163 review left open: an undo keeps the Conflicts list, no stale path serves
a base across a rewrite, the rebuild thread never loses a wake-up, the rebuild cadence counts
from the start of a build, page ranges, and one build for a caller that waited. Invented data only."""
import os
import threading
import time

import pytest

from canongraph.conflicts import issues as I
from tests.test_cg163_conflicts_cost import (S, _body, _builds, _desktop, _project,  # noqa: F401
                                             _wait)


def _hold_rebuilds(S_):
    """The background rebuild just ran a long build: it waits its gap (a slow import)."""
    from canongraph.conflicts import service
    st = service._rebuild_state(S_._store())
    now = time.monotonic()
    st.last_dur, st.t_end = 1000.0, now
    if hasattr(st, "t_start"):
        st.t_start = now - 1000.0
    return st


def _open_ids(body):
    return {x["id"] for x in body["issues"]}


def _pick(S_, it):
    return I.check(S_, it["entity_id"], it["aspect"], "a", "tester",
                   keep_value=it["values"][0]["value"])


def _bump_rewrites(s):
    """Any other rewrite of the log (a redaction's delete or evidence edit, a restore)."""
    with s.write_lock():
        s._conn.execute("UPDATE log_rewrites SET n = n + 1 WHERE id = 1")
        s._conn.commit()


def _ready(S_, monkeypatch, n=12):
    _project(S_, n)
    from canongraph.conflicts import service
    service.index(S_)                                   # the worker's batch-end build
    _desktop(monkeypatch)
    monkeypatch.setenv("CG_LASTGOOD_MIN_INTERVAL_S", "3600")
    monkeypatch.setenv("CG_LASTGOOD_OWN_FLOOR_S", "3600")
    _hold_rebuilds(S_)
    return service


# ── item 1: an undo of a pick keeps the list, the undone item back at once ───────────────────

def test_undo_of_a_pick_brings_the_item_back_at_once(S, monkeypatch):
    service = _ready(S, monkeypatch)
    seen = _builds(monkeypatch)
    first = _body(S)
    it = first["issues"][0]
    out = _pick(S, it)
    assert it["id"] not in _open_ids(_body(S))
    service.undo_batch(S, out["batch_id"], "tester")
    t = time.monotonic()
    back = _body(S)
    assert time.monotonic() - t < 2.0
    assert not back.get("building"), "an undo must not empty the list until a rebuild"
    assert back["updating"] is True
    assert it["id"] in _open_ids(back)
    assert seen["behind"] == 0


def test_two_undos_in_a_row_keep_the_base(S, monkeypatch):
    service = _ready(S, monkeypatch)
    first = _body(S)
    a, b = first["issues"][0], first["issues"][1]
    oa, ob = _pick(S, a), _pick(S, b)
    service.undo_batch(S, oa["batch_id"], "tester")
    service.undo_batch(S, ob["batch_id"], "tester")
    back = _body(S)
    assert not back.get("building")
    assert {a["id"], b["id"]} <= _open_ids(back)


def test_single_undo_keeps_the_base(S, monkeypatch):
    service = _ready(S, monkeypatch)
    it = _body(S)["issues"][0]
    _pick(S, it)
    cid = next(c["id"] for c in service.index(S)["conflicts"]
               if (c.get("resolution") or {}).get("resolution") == "pick")
    _hold_rebuilds(S)
    service.undo(S, cid, "tester")
    with service.display():
        service._read_index(S)                           # no Building


def test_a_redaction_after_an_undo_is_never_served_stale(S, monkeypatch):
    service = _ready(S, monkeypatch)
    it = _body(S)["issues"][0]
    out = _pick(S, it)
    service.undo_batch(S, out["batch_id"], "tester")
    _bump_rewrites(S._store())
    with service.display():
        with pytest.raises(service.Building):
            service._read_index(S)


def test_an_undo_after_a_redaction_is_never_served_stale(S, monkeypatch):
    service = _ready(S, monkeypatch)
    it = _body(S)["issues"][0]
    out = _pick(S, it)
    _bump_rewrites(S._store())
    service.undo_batch(S, out["batch_id"], "tester")
    with service.display():
        with pytest.raises(service.Building):
            service._read_index(S)


def test_an_undo_this_process_did_not_record_is_never_served_stale(S, monkeypatch):
    """Another process's undo purges rows this process never recorded: no stale base."""
    service = _ready(S, monkeypatch)
    it = _body(S)["issues"][0]
    _pick(S, it)
    s = S._store()
    rows = s.query("SELECT event_id FROM event_log WHERE kind='conflict_resolved'")
    with s.write_lock():                                 # the purge another process's undo makes
        s.purge_events([r["event_id"] for r in rows], "conflict_resolution_undone",
                       {"conflict_id": "cfb:elsewhere", "actor": "other",
                        "at": "2026-01-01T00:00:00+00:00", "resolution": "pick"})
    with service.display():
        with pytest.raises(service.Building):
            service._read_index(S)


# ── item 2: no stale path serves a build that finished after a redaction ───────────────────────

def _held_build_across_a_redaction(S_, monkeypatch):
    """A build that read the log before a redaction and finishes (stores, saves) after it."""
    from canongraph import derived
    from canongraph.conflicts import service
    _project(S_, 12)
    doc = S_.ingest_document("secret.md", "Org 0001 Holdings reported ARR of $55.5M.",
                             source="secret.md")
    doc_id = doc["doc_id"] if isinstance(doc, dict) else doc
    service.index(S_)
    S_.ingest_document("late.md", "Org 0002 Holdings has 4321 employees.", source="late.md")
    real = service._build_base
    started, gate, done = threading.Event(), threading.Event(), {}

    def held(S2, s2, sig):
        out = real(S2, s2, sig)                          # read before the redaction
        started.set()
        gate.wait(60)
        with service._LOCK:                              # ... and finished after it
            s2._conflicts_index = (sig, out)
        derived.save(s2, "conflicts_index", sig, out)
        done["out"] = out
        return out
    monkeypatch.setattr(service, "_build_base", held)
    th = threading.Thread(target=lambda: service.index(S_), name="held-build")
    th.start()
    assert started.wait(60)
    S_.redact(doc_id)
    gate.set()
    th.join(60)
    monkeypatch.setattr(service, "_build_base", real)
    return service, done["out"], doc_id


def _cites(base, doc_id):
    return any(sd.get("doc_id") == doc_id for c in base["conflicts"] for sd in c["sides"])


def test_any_stale_never_serves_a_build_that_finished_after_a_redaction(S, monkeypatch):
    service, stale, doc_id = _held_build_across_a_redaction(S, monkeypatch)
    assert _cites(stale, doc_id)
    with service.any_stale():
        got = service._base(S)
    assert got is not stale and not _cites(got, doc_id)


def test_background_reads_never_serve_a_build_that_finished_after_a_redaction(S, monkeypatch):
    service, stale, doc_id = _held_build_across_a_redaction(S, monkeypatch)
    from canongraph import derived
    monkeypatch.setenv("CG_DERIVED_BACKGROUND", "1")
    monkeypatch.setattr(derived, "build_in_background", lambda *a, **k: None)
    got = service._base(S, allow_stale=True)
    assert got is not stale and not (got and _cites(got, doc_id))


def test_desktop_decorating_reads_never_serve_a_build_that_finished_after_a_redaction(
        S, monkeypatch):
    service, stale, doc_id = _held_build_across_a_redaction(S, monkeypatch)
    from canongraph import derived
    _desktop(monkeypatch)
    monkeypatch.setattr(derived, "external_only", lambda *a, **k: True)
    got = service._base(S, allow_stale=True)
    assert got is not stale and not (got and _cites(got, doc_id))


# ── item 3: the rebuild thread never loses a wake-up ──────────────────────────────────────────

def test_an_own_write_arriving_as_the_rebuild_thread_exits_is_built(S, monkeypatch):
    """Forced interleaving: the thread read the log (level), then an own write and its
    `rebuild_behind` land before the thread returns. That write must still be built."""
    _project(S, 12)
    from canongraph.conflicts import service
    service.index(S)
    _desktop(monkeypatch)
    monkeypatch.setenv("CG_LASTGOOD_OWN_FLOOR_S", "0")
    monkeypatch.setenv("CG_LASTGOOD_MIN_INTERVAL_S", "0")
    seen = _builds(monkeypatch)
    s = S._store()
    real_sig = service._sig
    fired = threading.Event()

    def interleaved(store):
        cur = real_sig(store)
        if threading.current_thread().name == "cg-conflicts-rebuild" and not fired.is_set():
            fired.set()
            # the own write and its nudge, while this thread holds a level signature
            S.ingest_document("own.md", "Org 0004 Holdings has 1234 employees.",
                              source="own.md")
            service.rebuild_behind(S, s, own=True)
        return cur
    monkeypatch.setattr(service, "_sig", interleaved)
    service.rebuild_behind(S, s, own=True)
    assert _wait(lambda: fired.is_set(), 30)
    assert _wait(lambda: s._conflicts_index[0] == s.log_signature(), 30), \
        "the own write that arrived while the thread exited was never built"
    assert seen["behind"] == 1 and seen["request"] == 0


# ── item 4: the rebuild cadence counts from the START of the last build ───────────────────────

def test_the_next_rebuild_counts_from_the_start_of_the_last_one(monkeypatch):
    from canongraph.conflicts import service
    monkeypatch.setenv("CG_LASTGOOD_OWN_FLOOR_S", "3")
    monkeypatch.setenv("CG_LASTGOOD_MIN_INTERVAL_S", "30")
    monkeypatch.delenv("CG_CONFLICTS_REBUILD_FACTOR", raising=False)
    monkeypatch.delenv("CG_CONFLICTS_REBUILD_MAX_S", raising=False)
    b = service._Rebuild()
    assert service._next_allowed(b) <= time.monotonic()          # never built: at once
    b.t_start, b.t_end, b.last_dur, b.own = 1000.0, 1840.0, 840.0, True
    assert service._next_allowed(b) == 2800.0      # at most one 840 s build per 1,800 s
    b.t_start, b.t_end, b.last_dur = 1000.0, 1100.0, 100.0
    assert service._next_allowed(b) == 1500.0      # the 5x rule, from the start
    b.t_start, b.t_end, b.last_dur = 1000.0, 1000.2, 0.2
    assert service._next_allowed(b) == 1003.0      # the own floor
    b.t_start, b.t_end, b.last_dur = 1000.0, 3000.0, 2000.0
    assert service._next_allowed(b) == 3000.0      # longer than the cap: not before it ended


def test_each_background_build_logs_its_duration_and_the_next_allowed_time(S, monkeypatch):
    _project(S, 12)
    from canongraph import enginelog
    from canongraph.conflicts import service
    service.index(S)
    _desktop(monkeypatch)
    monkeypatch.setenv("CG_LASTGOOD_OWN_FLOOR_S", "0")
    lines = []
    monkeypatch.setattr(enginelog, "event", lambda ev, **f: lines.append((ev, f)))
    s = S._store()
    S.ingest_document("own.md", "Org 0005 Holdings has 2345 employees.", source="own.md")
    service.rebuild_behind(S, s, own=True)
    assert _wait(lambda: any(f.get("name") == "conflicts-base" for _e, f in lines), 60)
    ev, f = next((e, f) for e, f in lines if f.get("name") == "conflicts-base")
    assert ev == "recompute" and f["reason"] == "behind" and f["seconds"] >= 0
    assert f["next_in_s"] >= 0 and isinstance(f["next_at"], str) and "T" in f["next_at"]
    assert sum(1 for _e, f2 in lines if f2.get("name") == "conflicts-base") == 1


# ── item 5: a quote spanning two PDF pages shows the range ────────────────────────────────────

def test_a_quote_that_crosses_a_pdf_page_break_names_both_pages(S):
    from canongraph.vault.documents import version_events
    p1 = "Org 0007 Holdings reported revenue growth in the period. " * 12
    p2 = "Org 0007 Holdings reported ARR of $12.0M at the year end. " * 12
    text = p1 + p2
    doc = S.ingest_document("annual-report.pdf", text, source="annual-report.pdf")
    doc_id = doc["doc_id"] if isinstance(doc, dict) else doc
    spans = [(0, len(p1), 12), (len(p1), len(text), 13)]
    events, _ = version_events(doc_id, text, 2, page_spans=spans)
    s = S._store()
    s.append_events(events)
    s.apply_incremental(floor=S._demote_floor())
    chunks = events[1]["payload"]["chunks"]
    crossing = next(c for c in chunks if c.get("page_end"))
    single = next(c for c in chunks if not c.get("page_end"))
    cache = {}
    assert I._where(s, cache, {"chunk_id": crossing["chunk_id"]}) == \
        f"pp.{crossing['page']}-{crossing['page_end']}"
    assert I._where(s, cache, {"chunk_id": single["chunk_id"]}) == f"p.{single['page']}"


# ── item 6: a caller that waited on a build takes it when nothing was rewritten since ─────────

def test_a_caller_that_waited_on_the_build_takes_it_instead_of_building_again(S, monkeypatch):
    _project(S, 12)
    from canongraph.conflicts import service
    service.index(S)
    S.ingest_document("w1.md", "Org 0006 Holdings has 3456 employees.", source="w1.md")
    real = service._build_base
    started, gate, n = threading.Event(), threading.Event(), {"builds": 0}

    def held(S2, s2, sig):
        n["builds"] += 1
        started.set()
        gate.wait(60)
        return real(S2, s2, sig)
    monkeypatch.setattr(service, "_build_base", held)
    got = {}
    t1 = threading.Thread(target=lambda: got.__setitem__("first", service.index(S)))
    t1.start()
    assert started.wait(30)
    t2 = threading.Thread(target=lambda: got.__setitem__("second", service._base(S)))
    t2.start()                                            # arrives while the build runs
    time.sleep(0.5)
    S.ingest_document("w2.md", "Org 0007 Holdings has 4567 employees.", source="w2.md")
    gate.set()
    t1.join(60)
    t2.join(60)
    assert n["builds"] == 1, "the waiting caller built the whole base again"
    assert got["second"] is S._store()._conflicts_index[1] or got["second"]["conflicts"]


def test_a_caller_that_waited_builds_again_after_a_rewrite(S, monkeypatch):
    _project(S, 12)
    from canongraph.conflicts import service
    service.index(S)
    S.ingest_document("w1.md", "Org 0006 Holdings has 3456 employees.", source="w1.md")
    real = service._build_base
    started, gate, n = threading.Event(), threading.Event(), {"builds": 0}

    def held(S2, s2, sig):
        n["builds"] += 1
        started.set()
        gate.wait(60)
        return real(S2, s2, sig)
    monkeypatch.setattr(service, "_build_base", held)
    t1 = threading.Thread(target=lambda: service.index(S))
    t1.start()
    assert started.wait(30)
    t2 = threading.Thread(target=lambda: service._base(S))
    t2.start()
    time.sleep(0.5)
    _bump_rewrites(S._store())
    gate.set()
    t1.join(60)
    t2.join(60)
    assert n["builds"] == 2


# ── after the merge with the briefing branch: the build itself saves nothing across a redaction ──

def test_a_build_running_during_a_redaction_saves_nothing_it_read(S, monkeypatch):
    """The real `_build_base` (not a stand-in) reads the log, a redaction lands, the build ends:
    neither this process's memory nor the saved file may hold what the removed document said."""
    from canongraph import derived
    from canongraph.conflicts import service
    _project(S, 12)
    doc = S.ingest_document("secret.md", "Org 0001 Holdings reported ARR of $55.5M.",
                            source="secret.md")
    doc_id = doc["doc_id"] if isinstance(doc, dict) else doc
    service.index(S)
    S.ingest_document("late.md", "Org 0002 Holdings has 4321 employees.", source="late.md")
    real = service._attach_advice
    started, gate = threading.Event(), threading.Event()

    def held(s2, found):                                 # the last step before the save
        out = real(s2, found)
        started.set()
        gate.wait(60)
        return out
    monkeypatch.setattr(service, "_attach_advice", held)
    th = threading.Thread(target=lambda: service.index(S), name="held-build")
    th.start()
    assert started.wait(60)
    monkeypatch.setattr(service, "_attach_advice", real)
    S.redact(doc_id)
    gate.set()
    th.join(60)
    assert not th.is_alive()
    s = S._store()
    hit = getattr(s, "_conflicts_index", None)
    assert hit is None or not _cites(hit[1], doc_id)
    p = derived._path(s, "conflicts_index")
    if p and os.path.exists(p):
        text = open(p, encoding="utf-8").read()
        assert "55.5M" not in text and "secret.md" not in text
