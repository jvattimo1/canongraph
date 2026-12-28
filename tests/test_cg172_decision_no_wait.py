"""cg172: a person's decision ("Which is right?" Save) never waits for a conflicts rebuild.

2 Dec 2026, live: Save on the Briefing did nothing; two requests were found waiting on the
rebuild's single flight (`issues.check -> resolve_question -> _read_index -> index -> _base ->
flight`) while the first rebuild after an install ran for minutes. Invented data only."""
import threading
import time

from canongraph.conflicts import issues as I
from tests.test_cg163_conflicts_cost import (S, _body, _builds, _desktop, _project,  # noqa: F401
                                             )


def _stale_base_with_a_rebuild_held(S_, monkeypatch):
    from canongraph.conflicts import service
    _project(S_, 20)
    service.index(S_)                                   # a base exists (the worker's build)
    _desktop(monkeypatch)
    monkeypatch.setenv("CG_LASTGOOD_MIN_INTERVAL_S", "3600")
    monkeypatch.setenv("CG_LASTGOOD_OWN_FLOOR_S", "3600")
    first = _body(S_)
    assert first["count"] > 0
    real = service._build_base
    gate = threading.Event()

    def held(S2, s2, sig):
        gate.wait(120)                                  # a rebuild that takes minutes
        return real(S2, s2, sig)
    monkeypatch.setattr(service, "_build_base", held)
    # this process writes, so the base is older than the log and a rebuild starts behind
    S_.ingest_document("late.md", "Org 0001 Holdings reported ARR of $77.0M.", source="late.md")
    shown = _body(S_)
    assert shown["updating"] is True and shown["issues"]
    return service, gate, shown


def test_save_returns_at_once_while_a_rebuild_runs_and_the_decision_shows(S, monkeypatch):  # noqa: F811
    service, gate, shown = _stale_base_with_a_rebuild_held(S, monkeypatch)
    try:
        it = shown["issues"][0]
        t = time.monotonic()
        out = I.check(S, it["entity_id"], it["aspect"], "both", "tester", None,
                      "Both stand: one is the signing period, the other the transition period")
        took = time.monotonic() - t
        assert took < 3.0, took                          # it waited for the whole rebuild before
        assert out["batch_id"] and out["resolved"] >= 1
        after = _body(S)
        checked = _body(S, status="checked")
        assert it["id"] not in {x["id"] for x in after["issues"]}
        assert it["id"] in {x["id"] for x in checked["issues"]}
        # and Undo, also without waiting
        t = time.monotonic()
        service.undo_batch(S, out["batch_id"], "tester")
        assert time.monotonic() - t < 3.0
        assert it["id"] in {x["id"] for x in _body(S)["issues"]}
    finally:
        gate.set()


def test_a_single_and_a_batch_decision_do_not_wait_either(S, monkeypatch):  # noqa: F811
    service, gate, shown = _stale_base_with_a_rebuild_held(S, monkeypatch)
    try:
        idx = service._decision_index(S)
        open_ids = [c["id"] for c in idx["conflicts"] if c["status"] == "open" and c["verdict"] == "conflict"]
        assert len(open_ids) >= 3
        t = time.monotonic()
        service.resolve(S, open_ids[0], "not_a_conflict", "tester")
        service.resolve_many(S, open_ids[1:3], "both_valid", "tester")
        assert time.monotonic() - t < 3.0
    finally:
        gate.set()


def test_outside_the_desktop_engine_a_decision_reads_the_exact_index(S, monkeypatch):  # noqa: F811
    """The CLI and an AI app's own server have no rebuild behind them: exact, as before."""
    from canongraph.conflicts import service
    _project(S, 6)
    monkeypatch.delenv("CG_EXTRACTION_MODE", raising=False)
    calls = []
    real = service._read_index
    monkeypatch.setattr(service, "_read_index", lambda S_: calls.append(service._DISPLAY.get()) or real(S_))
    service._decision_index(S)
    assert calls == [False]                              # not through the display path
