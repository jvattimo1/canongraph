"""An AI app's first questions on a large project: background work keeps out of their way."""
import threading
import time

import pytest

from canongraph import bgpriority as bgp
from canongraph.backends import sqlite_log_store as sls


def test_after_its_long_wait_a_job_works_a_tenth_of_the_time(monkeypatch):
    monkeypatch.setattr(bgp, "_MAX_TOOL_ASIDE", 0.05)
    worked = []

    def job():
        end = time.monotonic() + 1.5
        while time.monotonic() < end:
            t = time.monotonic()
            while time.monotonic() - t < 0.02:
                pass
            worked.append(time.monotonic() - t)
            bgp.stand_aside_for_tool()
    bgp.tool_enter()
    try:
        th = threading.Thread(target=job, name="cg-subject-pages")
        th.start()
        th.join(10)
    finally:
        bgp.tool_leave()
    assert 2 <= len(worked) and sum(worked) < 0.45           # it goes on, and mostly rests


def test_the_rest_ends_with_the_call(monkeypatch):
    monkeypatch.setattr(bgp, "_MAX_TOOL_ASIDE", 0.01)
    out = {}

    def job():
        bgp.stand_aside_for_tool()
        time.sleep(0.2)                                       # work worth nearly two seconds of rest
        t = time.monotonic()
        bgp.stand_aside_for_tool()
        out["s"] = time.monotonic() - t
    bgp.tool_enter()
    th = threading.Thread(target=job, name="cg-subject-pages")
    th.start()
    time.sleep(0.5)
    bgp.tool_leave()
    th.join(5)
    assert 0.1 < out["s"] < 1.0


def test_wait_for_quiet(monkeypatch):
    monkeypatch.setattr(bgp, "_LAST_TOOL", [time.monotonic() - 60])
    t = time.monotonic()
    bgp.wait_for_quiet(30)
    assert time.monotonic() - t < 0.1
    bgp.tool_enter()
    try:
        t = time.monotonic()
        bgp.wait_for_quiet(0.1, limit_s=0.3)                  # never for ever
        assert 0.2 < time.monotonic() - t < 2.5
    finally:
        bgp.tool_leave()
    t = time.monotonic()
    bgp.wait_for_quiet(0.3)
    assert 0.2 < time.monotonic() - t < 2


def test_a_connector_reads_beside_a_held_write_lock(tmp_path, monkeypatch):
    monkeypatch.delenv("CG_STORE_READERS", raising=False)
    monkeypatch.delenv("CG_EXTRACTION_MODE", raising=False)
    s = sls.SqliteLogStore(str(tmp_path / "log.sqlite"))
    assert not s._readers_on()
    monkeypatch.setattr(sls, "READERS_BY_DEFAULT", [True])
    assert s._readers_on()
    held, free = threading.Event(), threading.Event()

    def hold():
        with s._lock:
            held.set()
            free.wait(5)
    th = threading.Thread(target=hold)
    th.start()
    held.wait(5)
    t = time.monotonic()
    assert s.query("SELECT COUNT(*) AS n FROM sqlite_master")[0]["n"] >= 0
    assert time.monotonic() - t < 1
    free.set()
    th.join(5)
    monkeypatch.setenv("CG_STORE_READERS", "0")
    assert not s._readers_on()


@pytest.mark.parametrize("code,want", [
    ("return params.a + 1", 4),
    ("const params = {a: 10}; return params.a", 10),
    ("const {params} = {params: 5}; return params", 5),
])
def test_a_script_sent_with_params_can_use_them(code, want):
    from canongraph import server as S
    if S._code_mode_unavailable():
        pytest.skip("no script engine here")
    assert S.run_script(code, params={"a": 3})["result"] == want


def test_a_search_leaves_a_large_index_to_the_background(tmp_path, monkeypatch):
    from canongraph.tabular import rowindex
    s = sls.SqliteLogStore(str(tmp_path / "log.sqlite"))
    from tests.test_dec24_row_index_once import _payload, _put
    _put(s, _payload("a", 1, 300))
    monkeypatch.setattr(rowindex, "SEARCH_ROWS", 100)
    assert rowindex.ensure(s, at_most=100) == {"indexed": 0, "removed": 0, "left": 1}
    started = []
    monkeypatch.setattr(rowindex, "_finish_later", lambda st: started.append(1))
    assert rowindex.search(s, "DEP0.SRV.00008") == [] and started
    rowindex.ensure(s)
    assert len(rowindex.search(s, "DEP0.SRV.00008")) == 1


def test_a_search_does_not_wait_on_a_job_that_waits_for_it(monkeypatch):
    """The document layer's cold wait, the families' one computation, and a background job inside it."""
    from canongraph.doclayer import fold as layer
    from canongraph.families import fold as fam

    class Store:
        pass
    s, inside = Store(), threading.Event()
    monkeypatch.setattr(fam, "_sig", lambda st: (1, 1))
    monkeypatch.setattr(layer, "_sig", lambda st: (1, 1))

    def compute(st):
        inside.set()
        for _ in range(3):
            time.sleep(0.05)
            bgp.stand_aside_for_tool()
        return dict(fam.EMPTY)
    monkeypatch.setattr(fam, "compute", compute)
    monkeypatch.setattr(layer, "_build", lambda st, state, sig: ({"families": fam.families(st)}, {}))
    job = threading.Thread(target=fam.families, args=(s,), name="cg-subject-pages")
    job.start()
    assert inside.wait(5)
    bgp.tool_enter()
    try:
        t = time.monotonic()
        got = layer.cached(s)
        assert time.monotonic() - t < 1.0 and "families" in got       # 2 s, and without the layer, before
    finally:
        bgp.tool_leave()
    job.join(10)


def test_a_search_looks_at_the_tables_again_only_when_they_moved(tmp_path, monkeypatch):
    from canongraph.tabular import rowindex
    from tests.test_dec24_row_index_once import _payload, _put
    s = sls.SqliteLogStore(str(tmp_path / "log.sqlite"))
    s.init_schema()
    _put(s, _payload("a", 1, 50))
    assert len(rowindex.search(s, "DEP0.SRV.00008")) == 1
    calls, real = [], rowindex.ensure
    monkeypatch.setattr(rowindex, "ensure", lambda *a, **k: (calls.append(1), real(*a, **k))[1])
    assert len(rowindex.search(s, "DEP0.SRV.00009")) == 1 and calls == []
    _put(s, _payload("b", 2, 50))                             # new tables, the same log
    assert len(rowindex.search(s, "DEP1.SRV.00009")) == 1 and calls
    rowindex.drop_all(s._conn)                                # a permanent removal drops the index
    assert len(rowindex.search(s, "DEP1.SRV.00009")) == 1


def test_a_quick_read_does_not_queue_behind_a_slow_search():
    import asyncio
    from canongraph import server as S
    done = []

    def slow():
        time.sleep(0.6)
        done.append("slow")

    def quick():
        done.append("quick")

    async def both():
        await asyncio.gather(S._beside(slow)(), S._beside(quick)())
    asyncio.run(both())
    assert done == ["quick", "slow"]


def test_an_answer_never_mixes_two_projects():
    import threading
    from canongraph import server as S
    calls = []

    def fn():
        calls.append(S._GEN)
        if len(calls) == 1:
            S._GEN += 1                                   # the project was switched while it ran
        return S._GEN
    assert S._in_one_project(fn, True) == S._GEN and len(calls) == 2
    from mcp.server.fastmcp.exceptions import ToolError
    calls.clear()
    with pytest.raises(ToolError, match="switched"):
        S._in_one_project(fn, False)
    order, inside, go = [], threading.Event(), threading.Event()

    def read():
        with S._READS_NOW:
            inside.set()
            go.wait(5)
            order.append("read")
    t = threading.Thread(target=read)
    t.start()
    inside.wait(5)
    u = threading.Thread(target=lambda: (S._READS_NOW.let_end(5), order.append("switch")))
    u.start()
    go.set()
    t.join(5), u.join(5)
    assert order == ["read", "switch"]


def test_a_table_added_while_the_index_is_updated_is_not_taken_as_indexed(monkeypatch):
    from canongraph.tabular import rowindex as R

    class Store:
        pass
    st, tables = Store(), [1]
    monkeypatch.setattr(R, "_tables_state", lambda s: ("log", *tables))
    monkeypatch.setattr(R, "_state", lambda s: ("log", *tables, 0, 0))
    monkeypatch.setattr(R, "ensure", lambda s, **k: tables.__setitem__(0, 2) or {})
    monkeypatch.setattr(R, "_old_left", lambda s: False)
    try:
        R.search(st, "HM-4417 berth")
    except Exception:  # noqa: BLE001 - no real store behind it
        pass
    assert not hasattr(st, "_row_index_whole")


def test_a_switch_waits_for_reads_before_it_takes_the_opening_lock(monkeypatch):
    from canongraph import server as S
    held = []

    def let_end(limit_s=30.0):
        import threading
        free = []
        t = threading.Thread(target=lambda: free.append(S._BACKEND_INIT_LOCK.acquire(timeout=0.5)) or (free[0] and S._BACKEND_INIT_LOCK.release()))
        t.start(), t.join()
        held.append(not free[0])
    monkeypatch.setattr(S._READS_NOW, "let_end", let_end)
    with pytest.raises(Exception):
        S._seed_process_target("no-such-project-anywhere")
    assert held == [False]
