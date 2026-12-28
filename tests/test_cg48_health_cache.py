"""cg48 — the REST health report is stale-while-revalidate: a request never pays for the
whole-log fold / conflict index / queue counts that any write invalidates."""
import threading
import time
from types import SimpleNamespace

import pytest

from canongraph import health as H


@pytest.fixture()
def fake(tmp_path, monkeypatch):
    H._RCACHE.clear()
    S = SimpleNamespace(_resolved=lambda: SimpleNamespace(data_dir=str(tmp_path)))
    calls = {"n": 0, "delay": 0.0, "gate": None}

    def slow_report(_S, with_queues=True):
        calls["n"] += 1
        if calls["gate"] is not None:
            calls["gate"].wait(10)
        time.sleep(calls["delay"])
        return {"nodes": calls["n"], "status": "ok"}

    monkeypatch.setattr(H, "report", slow_report)
    yield S, calls
    H._RCACHE.clear()


def test_warm_report_is_instant_and_computed_once(fake):
    S, calls = fake
    calls["delay"] = 0.3
    first = H.report_cached(S)
    assert first["nodes"] == 1
    t = time.monotonic()
    for _ in range(20):
        assert H.report_cached(S)["nodes"] == 1
    assert time.monotonic() - t < 0.2 and calls["n"] == 1


def test_stale_report_is_served_at_once_and_refreshed_behind(fake, monkeypatch):
    S, calls = fake
    H.report_cached(S)
    monkeypatch.setattr(H, "REPORT_FRESH_S", 0.0)
    calls["delay"] = 0.5                                   # the recompute is slow now
    t = time.monotonic()
    r = H.report_cached(S)
    assert time.monotonic() - t < 0.2                      # the old report, immediately
    assert r["nodes"] == 1 and r["refreshing"] is True
    time.sleep(0.9)
    monkeypatch.setattr(H, "REPORT_FRESH_S", 60.0)
    assert H.report_cached(S)["nodes"] == 2                # the refresh landed


def test_concurrent_askers_share_one_computation(fake):
    S, calls = fake
    calls["delay"] = 0.3
    out = []
    ts = [threading.Thread(target=lambda: out.append(H.report_cached(S))) for _ in range(6)]
    [t.start() for t in ts]
    [t.join() for t in ts]
    assert calls["n"] == 1 and all(o["nodes"] == 1 for o in out)


def test_a_report_taken_while_the_spine_builds_ages_fast(fake, monkeypatch):
    S, calls = fake
    monkeypatch.setattr(H, "report", lambda _S, with_queues=True: {"nodes": None,
                                                                  "spine_building": True})
    r = H.report_cached(S)
    assert r["spine_building"] is True                     # still said, never hidden
    monkeypatch.setattr(H, "REPORT_BUILDING_FRESH_S", 0.0)
    monkeypatch.setattr(H, "report", lambda _S, with_queues=True: {"nodes": 800})
    H.report_cached(S)                                     # stale -> background refresh
    time.sleep(0.3)
    assert H.report_cached(S)["nodes"] == 800


def test_a_failing_refresh_keeps_the_last_good_report(fake, monkeypatch):
    S, calls = fake
    H.report_cached(S)
    monkeypatch.setattr(H, "REPORT_FRESH_S", 0.0)
    monkeypatch.setattr(H, "report", lambda *a, **k: (_ for _ in ()).throw(RuntimeError("x")))
    assert H.report_cached(S)["nodes"] == 1
    time.sleep(0.2)
    assert H.report_cached(S)["nodes"] == 1
