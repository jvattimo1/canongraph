"""cg330 (review of cg325): Reading now also holds off while an import runs or memory is pressed (the one
busy rule); once the import ends it still starts by itself, and the person's Read now is never held.
Invented data, no model."""
import contextlib
import threading
import time
import types

import pytest

from canongraph import idle, reading


class _S:
    def _resolved(self):
        return types.SimpleNamespace(name="larch")

    def _bind_profile(self, name):
        return contextlib.nullcontext()


@pytest.fixture()
def fake(monkeypatch):
    idle._reset()
    state = {"busy": "importing", "runs": 0}
    ran = threading.Event()

    def run(S, force=False):
        state["runs"] += 1
        ran.set()
        return {"ok": True}
    monkeypatch.setattr(idle, "busy_reason", lambda *a, **k: state["busy"])
    monkeypatch.setattr(reading, "due", lambda S, now=None: True)
    monkeypatch.setattr(reading, "run", run)
    monkeypatch.setattr(reading, "POLL_S", 0.02)
    yield state, ran
    reading.stop_watch()
    idle._reset()


def test_reading_waits_for_the_import_then_starts_by_itself(fake):
    state, ran = fake
    reading.watch(_S())
    time.sleep(0.3)
    assert state["runs"] == 0 and idle.refusal("reading")["code"] == "importing"
    state["busy"] = None                                  # the import ended
    assert ran.wait(5.0), "Reading did not start by itself after the import"


def test_read_now_during_an_import_is_not_held(fake, monkeypatch):
    state, ran = fake
    monkeypatch.setattr(reading, "_STATE", {})
    assert reading.start(_S())["started"] is True
    assert ran.wait(5.0), "the person's Read now was held by the import"
