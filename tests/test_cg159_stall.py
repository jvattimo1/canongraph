"""cg159 - engine stall, round 3: the graph view, the spine admission behind it, Graph 2.0's
decisions-at-risk count, the transcription status's memory reading and the Reading routes answer
from what they have while an import moves the log. Invented data only."""
import subprocess
import sys
import threading
import time

import pytest

from tests.test_cg156_stall import S, _add  # noqa: F401 - the fixture and helper
from tests.test_d2_spine import room, _prose_relations_let_through  # noqa: F401


# ── the memory the OS can hand out (calls/transcription) ────────────────────────────────────

VM_STAT = """Mach Virtual Memory Statistics: (page size of 16384 bytes)
Pages free:                               21008.
Pages active:                            400000.
Pages inactive:                          445491.
Pages speculative:                         2587.
Pages throttled:                              0.
Pages wired down:                        100000.
Pages purgeable:                             48.
"""


def test_parse_vm_stat_counts_free_inactive_speculative_purgeable():
    from canongraph import sysmem
    assert sysmem.parse_vm_stat(VM_STAT) == 16384 * (21008 + 445491 + 2587 + 48)
    assert sysmem.parse_vm_stat("") is None


@pytest.mark.skipif(sys.platform != "darwin", reason="the Mach reading is macOS only")
def test_available_bytes_reads_mach_not_a_child_and_agrees_with_vm_stat(monkeypatch):
    from canongraph import sysmem
    sysmem._reset_for_tests()
    ref = sysmem.parse_vm_stat(subprocess.run(["vm_stat"], capture_output=True, text=True).stdout)

    def no_child(*a, **k):
        raise AssertionError("a subprocess was started")
    monkeypatch.setattr(subprocess, "run", no_child)
    got = sysmem.available_bytes(fresh=True)
    assert got is not None and got > 0
    # the two readings are a moment apart: the same order of magnitude, within 3 GB (a busy
    # machine frees or takes more than 1 GB between them)
    assert abs(got - ref) < (3 << 30), (got, ref)


def test_available_bytes_is_cached_and_read_once_by_concurrent_callers(monkeypatch):
    from canongraph import sysmem
    sysmem._reset_for_tests()
    calls = []

    def slow():
        calls.append(1)
        time.sleep(0.2)
        return 7 << 30
    monkeypatch.setattr(sysmem, "_read_available", slow)
    out = []
    ths = [threading.Thread(target=lambda: out.append(sysmem.available_bytes())) for _ in range(8)]
    for t in ths:
        t.start()
    for t in ths:
        t.join()
    assert out == [7 << 30] * 8 and len(calls) == 1
    sysmem._reset_for_tests()


def test_transcription_status_memory_check_uses_the_cached_reading(monkeypatch):
    from canongraph import sysmem
    from canongraph.calls import sttmodels as M
    sysmem._reset_for_tests()
    monkeypatch.setattr(sysmem, "_read_available", lambda: 20 << 30)
    assert M.available_ram_bytes() == 20 << 30
    assert M.memory_check()["ok"] is True
    sysmem._reset_for_tests()


# ── Reading: settings and card ──────────────────────────────────────────────────────────────

def _recorded(S, n, run="r1"):
    from canongraph import reading as R
    from canongraph.autonomy.engine import append_log_only
    return append_log_only(S, [{"kind": R.RECORDED, "payload": {
        "run_id": f"{run}-{i}", "docs": {}, "relations": [], "conflicts": [], "cost_usd": 0.01,
        "at": "2026-11-30T10:00:00+00:00", "_prov": {"run": run}}} for i in range(n)])


def test_reading_runs_are_a_keyed_read_equal_to_the_full_scan(S, monkeypatch):
    from canongraph import reading as R
    for i in range(3):
        S.ingest_document(doc_id=f"m{i}", source=f"m{i}.md", text=f"Osprey Labs note {i}.")
        _recorded(S, 2, run=f"r{i}")
    s = S._store()
    full = [e["payload"] for e in s.read_events() if e["kind"] == R.RECORDED]

    def boom(*a, **k):
        raise AssertionError("the whole log was decoded")
    monkeypatch.setattr(type(s), "read_events", boom)
    assert R._runs(S) == full and len(full) == 6
    st = R.status(S)
    assert st["last"]["relations"] == 0 and st["last"]["conflicts"] == 0
    assert R.latest(S) == full[-1]


def test_reading_card_get_serves_the_card_and_refreshes_behind_on_the_desktop(S, monkeypatch):
    from canongraph import cards, reading as R
    S.ingest_document(doc_id="m0", source="m0.md", text="Osprey Labs note.")
    R._ensure_card(S, S._active_name(), exact=True)            # the first card: at once
    assert cards.own(S) is not None
    monkeypatch.setenv("CG_EXTRACTION_MODE", "process")
    gate = threading.Event()
    seen = []

    def slow_ensure(S_, name=None):
        seen.append(name)
        gate.wait(10)
    monkeypatch.setattr(cards, "ensure", slow_ensure)
    t0 = time.monotonic()
    R._ensure_card(S, S._active_name(), exact=False)
    assert time.monotonic() - t0 < 0.5                         # not on the request
    gate.set()
    end = time.monotonic() + 5
    while not seen and time.monotonic() < end:
        time.sleep(0.02)
    assert seen == [S._active_name()]
    from tests.test_cg156_stall import _quiet
    _quiet(S)


# ── Graph 2.0: decisions at risk ────────────────────────────────────────────────────────────

def test_events_of_run_from_the_head_before_equals_the_full_scan(S):
    from canongraph.tabular import backfill as bf
    s = S._store()
    _recorded(S, 2, run="other")
    head = s.head_event_id()
    ids = _recorded(S, 3, run="tl-run")
    S.ingest_document(doc_id="m9", source="m9.md", text="Osprey Labs later note.")
    assert bf._events_of_run(s, "tl-run") == sorted(ids)
    assert bf._events_of_run(s, "tl-run", after=head) == sorted(ids)


def test_decisions_at_risk_is_one_compute_per_log_state(S, monkeypatch):
    from canongraph import graph2 as G
    n = [0]

    def count(S_):
        n[0] += 1
        time.sleep(0.1)
        return 3
    monkeypatch.setattr(G, "_decisions_at_risk", count)
    out = []
    ths = [threading.Thread(target=lambda: out.append(G.decisions_at_risk(S))) for _ in range(8)]
    for t in ths:
        t.start()
    for t in ths:
        t.join()
    assert out == [3] * 8 and n[0] <= 2
    assert G.decisions_at_risk(S) == 3 and n[0] <= 2            # same log: cached
    S.ingest_document(doc_id="m1", source="m1.md", text="Osprey Labs note.")
    assert G.decisions_at_risk(S) == 3 and n[0] <= 3            # the log moved: exact again


# ── the spine admission during an import ────────────────────────────────────────────────────

def _spine_case(room, monkeypatch):
    from canongraph import spine
    monkeypatch.setenv("CG_SPINE_ASYNC", "on")
    monkeypatch.setenv("CG_LASTGOOD_MIN_INTERVAL_S", "0.2")
    S = room
    texts = ["Cortland Freight and Meridian Freight met.", "Meridian Freight hired Tom Albrecht.",
             "Cortland Freight works with Harbor Analytics."]
    for i, t in enumerate(texts):
        S.ingest_document(f"d{i}.md", t, source=f"d{i}.md")
    spine.warm(S._store())
    return S, spine


def test_spine_serves_the_last_admission_while_another_process_writes(room, monkeypatch):
    S, spine = _spine_case(room, monkeypatch)
    from canongraph import derived
    s = S._store()
    before = spine.admission(s)
    monkeypatch.setattr(derived, "external_only", lambda *a, **k: True)  # the writer is a worker
    real_update = spine._update
    gate = threading.Event()

    def slow_update(*a, **k):
        gate.wait(10)
        return real_update(*a, **k)
    monkeypatch.setattr(spine, "_update", slow_update)
    S.ingest_document("d3.md", "Harbor Analytics and Northbeam Ventures signed.", source="d3.md")
    t0 = time.monotonic()
    got = spine.admission(s)
    assert time.monotonic() - t0 < 0.5                          # never waits on the update
    assert got is before                                        # the last admission, as it was
    gate.set()
    end = time.monotonic() + 15
    while time.monotonic() < end and s._spine_cache[0] != spine._sig(s):
        time.sleep(0.05)
    assert s._spine_cache[0] == spine._sig(s)                   # brought level behind
    assert spine.admission(s).doors == spine.compute(s).doors    # and exact


def test_spine_own_write_is_still_exact_on_the_read(room, monkeypatch):
    S, spine = _spine_case(room, monkeypatch)
    s = S._store()
    spine.admission(s)
    S.ingest_document("d3.md", "Harbor Analytics and Northbeam Ventures signed.", source="d3.md")
    got = spine.admission(s)                                    # this process wrote: inline
    assert got.doors == spine.compute(s).doors


def test_spine_never_serves_a_stale_admission_across_a_rewrite():
    from canongraph import spine
    assert spine._same_rewrites(((10, 5, 0), (), ()), ((12, 7, 0), (), ()))
    assert not spine._same_rewrites(((10, 5, 0), (), ()), ((12, 7, 1), (), ()))
    assert not spine._same_rewrites(((-1,), (), ()), ((12, 7, 0), (), ()))


# ── the graph view's patch ──────────────────────────────────────────────────────────────────

class _Sig:
    def __init__(self, sig):
        self.sig = sig

    def log_signature(self):
        return self.sig


def test_view_patch_of_another_process_writes_is_computed_behind_the_request(monkeypatch):
    import canongraph.server as srv
    from canongraph import derived, server_rest as R
    monkeypatch.setenv("CG_EXTRACTION_MODE", "process")
    monkeypatch.setattr(derived, "external_only", lambda *a, **k: True)
    done = threading.Event()

    def slow(data_dir, hit, s, sig):
        time.sleep(0.5)
        done.set()
        return {"patched": 1}
    monkeypatch.setattr(R, "_view_patch_compute", slow)
    vb = {"graph_base": {}}
    hit = ((5, 5, 0), time.monotonic(), vb)
    with srv._VIEW_LOCK:
        srv._VIEW_PATCHED.pop("dd-cg159", None)
    t0 = time.monotonic()
    out = R._view_patch("dd-cg159", hit, _Sig((9, 9, 0)), (9, 9, 0))
    assert out is vb and time.monotonic() - t0 < 0.3
    assert done.wait(5)
    end = time.monotonic() + 2
    while time.monotonic() < end and "dd-cg159" in srv._VIEW_PATCHING:
        time.sleep(0.02)


def test_view_patch_of_this_process_write_is_still_on_the_request(monkeypatch):
    from canongraph import derived, server_rest as R
    monkeypatch.setenv("CG_EXTRACTION_MODE", "process")
    monkeypatch.setattr(derived, "external_only", lambda *a, **k: False)
    monkeypatch.setattr(R, "_view_patch_compute", lambda d, h, s, sig: {"patched": 1})
    import canongraph.server as srv
    with srv._VIEW_LOCK:
        srv._VIEW_PATCHED.pop("dd-cg159b", None)
    out = R._view_patch("dd-cg159b", ((5, 5, 0), time.monotonic(), {}), _Sig((9, 9, 0)), (9, 9, 0))
    assert out == {"patched": 1}


# ── the engine log says the read width and a recycle ────────────────────────────────────────

def test_engine_log_lines_for_read_width_and_recycle(monkeypatch):
    from canongraph import bgworker, enginelog, spotter
    lines = []
    monkeypatch.setattr(enginelog, "event", lambda ev, **f: lines.append((ev, f)))
    monkeypatch.setenv("CG_WORKER_LANE", "extract")
    monkeypatch.delenv("CG_SPOTTER_PARALLEL", raising=False)
    monkeypatch.setenv("CG_EXTRACT_MEM_BUDGET_MB", "4000")
    monkeypatch.setattr(spotter, "_LAST_WIDTH", {})
    w = spotter.parallel_width()
    ev = [f for e, f in lines if e == "read_width"]
    assert ev and ev[-1]["width"] == w
    spotter.parallel_width()
    assert len([1 for e, _ in lines if e == "read_width"]) == len(ev)   # only on a change
    monkeypatch.setenv("CG_WORKER_RECYCLE_MB", "1000")
    monkeypatch.setattr(bgworker, "_recycle_every", lambda: 1)
    assert bgworker._should_recycle("extract", 5, rss=2000.0)
    rec = [f for e, f in lines if e == "recycle"]
    assert rec == [{"lane": "extract", "rss_mb": 2000, "limit_mb": 1000, "documents": 5}]


# ── memory: what the caches hold ────────────────────────────────────────────────────────────

def test_pair_jaccard_keeps_only_pairs_a_reader_can_tell_from_zero():
    """Every reader of `pair_jaccard` compares it (or max(it, x)) with a threshold at or above
    PAIR_JACCARD_MIN, so a dropped pair reads exactly as before (0.0). Lowering a threshold below
    it must fail here."""
    from canongraph.autonomy import independence as I
    from canongraph.families import detect as D
    for t in (I.DOC_NEAR_DUP, D.CONTENT_NAMED, D.CONTENT_RENAMED):
        assert t >= I.PAIR_JACCARD_MIN


def test_light_and_full_event_reads_share_one_decode(S):
    """cg230: the store keeps ONE decoded copy (the lean one); a full read is that copy with the
    four heavy kinds filled in from SQL for the caller alone, and nothing of them is kept."""
    for i in range(5):
        S.ingest_document(doc_id=f"m{i}", source=f"m{i}.md", text=f"Osprey Labs note {i}.")
    s = S._store()
    light = s.read_events(light=True)
    full = s.read_events()
    assert [r["event_id"] for r in light] == [r["event_id"] for r in full]
    assert getattr(s, "_events_memo", None) is None
    lm = s._events_light_memo[2]
    heavy = s.HEAVY_KINDS
    stripped = tuple(s.LIGHT_STRIP)         # a document's text and a chunk set's chunks are left out
    by_id = {r["event_id"]: r for r in full}
    assert all(a["payload"] == by_id[a["event_id"]]["payload"] for a in lm
               if a["kind"] not in heavy and a["kind"] not in stripped)
    assert all(a["payload"] == {} for a in lm if a["kind"] in heavy)
    assert any(r["payload"].get("text") for r in full if r["kind"] == "document")
    # an append extends it and they still agree
    S.ingest_document(doc_id="m9", source="m9.md", text="Osprey Labs later note.")
    l2, f2 = s.read_events(light=True), s.read_events()
    assert [(r["event_id"], s._light_row(r)["payload"]) for r in f2] == \
        [(r["event_id"], r["payload"]) for r in l2]


def test_agent_detection_for_a_status_screen_never_waits_once_known(monkeypatch):
    from canongraph.curator import agents
    calls = []
    gate = threading.Event()

    def slow(refresh=False):
        calls.append(refresh)
        if refresh:
            gate.wait(5)
        out = {"claude-code": {"ready": True, "why": None}}
        with agents._LOCK:
            agents._CACHE["detect"] = (time.time(), out)
        return out
    monkeypatch.setattr(agents, "detect", slow)
    monkeypatch.setattr(agents, "_CACHE", {})
    assert agents.detect_for_display()["claude-code"]["ready"]          # none yet: detected here
    with agents._LOCK:
        agents._CACHE["detect"] = (time.time() - agents.TTL - 1, {"claude-code": {"ready": False}})
    t0 = time.monotonic()
    got = agents.detect_for_display()
    assert time.monotonic() - t0 < 0.3 and got["claude-code"]["ready"] is False   # last answer
    agents.detect_for_display()                                         # one refresher at a time
    gate.set()
    agents._BEHIND["thread"].join(5)
    assert calls == [False, True]
