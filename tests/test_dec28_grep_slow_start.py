"""28 Dec 2026: on a busy Mac the matcher child took over 3 s to START, and that was charged to the
pattern: an ordinary first search was refused as "too expensive", the child was killed, and the next
search began cold again. Starting is now waited for on its own; the pattern's deadline is unchanged."""
import sys

import pytest

from canongraph.codemode import grep as G


@pytest.fixture
def slow_start(monkeypatch):
    real = G.matcher_argv()
    code = "import os, sys, time; time.sleep(1.5); os.execv(sys.argv[1], sys.argv[1:])"
    monkeypatch.setattr(G, "matcher_argv", lambda: [sys.executable, "-c", code, *real])


def _match(m, pattern, line, seconds):
    try:
        return m.match(pattern, 0, [line], True, seconds)
    finally:
        m.kill()


def test_a_slow_start_is_not_charged_to_the_pattern(slow_start):
    assert _match(G._Matcher(), r"rent", "the rent is due", 1.0) == [[0, ["rent"]]]


def test_a_runaway_pattern_is_still_stopped_at_its_own_deadline(slow_start):
    with pytest.raises(G.PatternTooExpensive):
        _match(G._Matcher(), r"(a|aa)+$", "a" * 60 + "b", 1.0)


def test_a_child_that_never_starts_is_a_failure_and_not_blamed_on_the_pattern(monkeypatch):
    monkeypatch.setattr(G, "matcher_argv", lambda: [sys.executable, "-c", "import time; time.sleep(60)"])
    monkeypatch.setattr(G, "START_S", 0.5, raising=False)
    with pytest.raises(RuntimeError) as e:
        _match(G._Matcher(), r"rent", "the rent is due", 1.0)
    assert not isinstance(e.value, G.PatternTooExpensive)
