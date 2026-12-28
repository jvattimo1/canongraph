"""cg48 fix round, I1 — the health report cache never holds one memory's numbers under another's key.

THE BUG: `report_cached` keyed the report by the memory active at ask time, but the background
refresh called `report(S)`, which read `S._store()` (and the queue counts) whenever it ran — up to
~12 s later. A switch to memory B meanwhile computed B's (or a mixed A/B) report and stored it as
A's, served as fresh on the way back to A.

THE FIX: the memory (store + resolved paths) is captured once, at request time, and the refresh
computes against exactly that; a refresh that finds the active memory changed before or after
computing stores nothing. Fictional memories only.

Deliberate breaks (applied, seen to fail, reverted):
  * `_refresh_report` computing with the live `S` instead of the pinned one ->
    test_a_switch_during_the_refresh_never_caches_the_other_memory fails.
"""
import threading
from types import SimpleNamespace

import pytest

from canongraph import health as H


class _Server:
    """The server module's surface the health cache uses: which memory is active."""

    def __init__(self, a, b):
        self.mem = {"a": a, "b": b}
        self.active = "a"

    def _store(self):
        return self.mem[self.active]["store"]

    def _resolved(self):
        return SimpleNamespace(data_dir=self.mem[self.active]["dir"])


@pytest.fixture()
def server(tmp_path, monkeypatch):
    H._RCACHE.clear()
    (tmp_path / "a").mkdir()
    (tmp_path / "b").mkdir()
    S = _Server({"store": SimpleNamespace(name="Fictional Memory A"), "dir": str(tmp_path / "a")},
                {"store": SimpleNamespace(name="Fictional Memory B"), "dir": str(tmp_path / "b")})
    gate = {"enter": threading.Event(), "go": threading.Event()}

    def report(S_, with_queues=True):
        gate["enter"].set()
        gate["go"].wait(10)
        return {"memory": S_._store().name, "dir": S_._resolved().data_dir}

    monkeypatch.setattr(H, "report", report)
    yield S, gate
    H._RCACHE.clear()


def test_a_switch_during_the_refresh_never_caches_the_other_memory(server):
    S, gate = server
    key_a = H._report_key(S)
    t = threading.Thread(target=lambda: H.report_cached(S, wait=True))
    t.start()
    assert gate["enter"].wait(5)
    S.active = "b"                       # the person switches memory while A's report runs
    gate["go"].set()
    t.join(10)
    rep = H._RCACHE[key_a]["rep"]
    assert rep is None or rep["memory"] == "Fictional Memory A", rep


def test_the_report_is_computed_for_the_memory_asked_about(server):
    S, gate = server
    gate["go"].set()
    rep = H.report_cached(S)
    assert rep["memory"] == "Fictional Memory A"
    S.active = "b"
    rep_b = H.report_cached(S)
    assert rep_b["memory"] == "Fictional Memory B"
    S.active = "a"
    assert H.report_cached(S)["memory"] == "Fictional Memory A"


def test_a_refresh_started_after_a_switch_computes_nothing_for_the_old_key(server):
    S, gate = server
    gate["go"].set()
    key_a = H._report_key(S)
    pinned = H._pin(S)
    S.active = "b"
    H._RCACHE.setdefault(key_a, {"rep": None, "at": 0.0, "busy": None})
    busy = threading.Event()
    H._refresh_report(pinned, key_a, busy, S)
    assert busy.is_set() and H._RCACHE[key_a]["rep"] is None
