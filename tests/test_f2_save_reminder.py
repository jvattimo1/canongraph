"""After a few searches and reads with nothing saved, an AI app is told once to save its conclusion."""
import pytest

from canongraph import slim


@pytest.fixture(autouse=True)
def _fresh(monkeypatch):
    monkeypatch.setattr(slim, "_SAVE_STATE", {"calls": 0, "saved": False})
    monkeypatch.setattr(slim, "SAVE_REMINDER_ON", [True])
    monkeypatch.delenv("CG_READ_ONLY", raising=False)


def _replies(n):
    return [slim._save_reminder(f"reply {i}") for i in range(1, n + 1)]


def test_the_line_comes_on_the_second_call_and_once_more_later():
    out = _replies(20)
    with_line = [i for i, r in enumerate(out, start=1) if r.endswith(slim.SAVE_REMINDER)]
    assert with_line == list(slim.SAVE_REMINDER_AT) == [2, 10]
    assert out[0] == "reply 1" and "remember(" in out[1]


def test_nothing_is_said_after_a_save():
    _replies(2)
    slim.saved_something()
    assert all(not r.endswith(slim.SAVE_REMINDER) for r in _replies(20))


def test_nothing_is_said_in_read_only_mode_or_outside_an_ai_app_connector(monkeypatch):
    monkeypatch.setenv("CG_READ_ONLY", "1")
    assert all(not r.endswith(slim.SAVE_REMINDER) for r in _replies(20))
    monkeypatch.delenv("CG_READ_ONLY")
    monkeypatch.setattr(slim, "SAVE_REMINDER_ON", [False])
    assert all(not r.endswith(slim.SAVE_REMINDER) for r in _replies(20))
