"""cg183 - review of cg182: a stop asked while the last read/map call is under way must still be
recorded as a stop (and hold automatic reads), not as a finished run followed by an automatic
card-only read. The caller is always a stub; the documents are invented."""
import time

import pytest

from canongraph import reading as RD
from tests.test_reading import S  # noqa: F401 - the shared memory fixture
from tests.test_reading_robust import Stub, big, use  # noqa: F401


@pytest.fixture(autouse=True)
def clean(monkeypatch):
    RD._STOP_REQ.clear()
    RD._STATE.update(running=False, stopping=False)
    RD._WATCH.clear()
    RD._CUR.clear()
    monkeypatch.setattr(RD, "_call_in_progress", lambda: False)
    yield
    RD._STOP_REQ.clear()
    RD._WATCH.clear()


class StopOnLastMap(Stub):
    """Presses Stop while the last map call (one per document here) is under way."""

    def __init__(self, maps, **kw):
        super().__init__(**kw)
        self.maps, self.seen = maps, 0

    def __call__(self, prompt, model, budget):
        out = super().__call__(prompt, model, budget)
        if self.kind(prompt) == "map":
            self.seen += 1
            if self.seen == self.maps:
                assert RD.stop()["stopped"] is True
        return out


def test_a_stop_during_the_last_call_before_the_card_is_recorded_as_a_stop(big, monkeypatch):
    RD.save_settings(big, auto=True)
    n = len(RD.documents(big))
    stub = use(monkeypatch, StopOnLastMap(n))
    RD.run(big)
    assert stub.seen == n
    sent = stub.n
    rec = RD.latest(big)
    assert rec["outcome"] == "stopped", rec["outcome"]
    assert "stopped by you." in RD.progress_line(rec)
    assert RD._held_by_stop(big) is True
    # what the run read and mapped still stands
    assert set(RD._covered(big)) == {d["doc_id"] for d in RD.documents(big)}
    assert set(RD._mapped(big)) == {d["doc_id"] for d in RD.documents(big)}
    # and nothing starts by itself afterwards (no card-only read behind the person's back)
    t = time.time()
    for _ in range(3):
        t += 3 * RD.QUIET_S
        assert not (RD.due(big, now=t) or RD.due(big, now=t + RD.QUIET_S + 1))
    assert stub.n == sent


def test_the_same_on_the_map_only_route(big, monkeypatch):
    use(monkeypatch, Stub(bad_kind="map"))
    RD.run(big)                                      # read, but nothing mapped
    n = len(RD.documents(big))
    assert not RD._mapped(big)
    stub = use(monkeypatch, StopOnLastMap(n))
    rep = RD.run(big)
    assert stub.seen == n and rep.get("route") == "map"
    rec = RD.latest(big)
    assert rec["outcome"] == "stopped", rec["outcome"]
    assert RD._held_by_stop(big) is True
    assert set(RD._mapped(big)) == {d["doc_id"] for d in RD.documents(big)}
