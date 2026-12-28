"""cg125 — a worker whose memory is no longer the active one does not sit on its ~3 GB model for
the full 10-minute idle window; the active memory's worker keeps the long one."""
from canongraph import bgworker


def _active(monkeypatch, name):
    monkeypatch.setattr("canongraph.profile.read_active_profile", lambda: name)


def test_active_memory_keeps_the_long_idle_window(monkeypatch):
    monkeypatch.delenv("CG_WORKER_IDLE_EXIT", raising=False)
    monkeypatch.delenv("CG_WORKER_INACTIVE_EXIT", raising=False)
    monkeypatch.setattr(bgworker, "_PROFILE", "alpha")
    _active(monkeypatch, "alpha")
    assert bgworker._idle_limit() == 600.0


def test_switched_away_memory_exits_after_the_short_window(monkeypatch):
    monkeypatch.delenv("CG_WORKER_IDLE_EXIT", raising=False)
    monkeypatch.delenv("CG_WORKER_INACTIVE_EXIT", raising=False)
    monkeypatch.setattr(bgworker, "_PROFILE", "alpha")
    _active(monkeypatch, "beta")
    assert bgworker._idle_limit() == 30.0
    monkeypatch.setenv("CG_WORKER_INACTIVE_EXIT", "12")
    assert bgworker._idle_limit() == 12.0


def test_never_shortened_on_a_guess(monkeypatch):
    monkeypatch.delenv("CG_WORKER_IDLE_EXIT", raising=False)
    monkeypatch.setattr(bgworker, "_PROFILE", "alpha")
    _active(monkeypatch, None)                       # no pointer on disk
    assert bgworker._idle_limit() == 600.0
    monkeypatch.setattr(bgworker, "_PROFILE", None)  # a worker that does not know its memory
    _active(monkeypatch, "beta")
    assert bgworker._idle_limit() == 600.0

    def boom():
        raise OSError("unreadable")
    monkeypatch.setattr(bgworker, "_PROFILE", "alpha")
    monkeypatch.setattr("canongraph.profile.read_active_profile", boom)
    assert bgworker._idle_limit() == 600.0


def test_an_explicit_short_idle_exit_is_never_lengthened(monkeypatch):
    monkeypatch.setenv("CG_WORKER_IDLE_EXIT", "20")
    monkeypatch.delenv("CG_WORKER_INACTIVE_EXIT", raising=False)
    monkeypatch.setattr(bgworker, "_PROFILE", "alpha")
    _active(monkeypatch, "beta")
    assert bgworker._idle_limit() == 20.0
