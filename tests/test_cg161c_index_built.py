"""cg161c — pins the `index_built` hook: a conflicts index built in the desktop engine's API
process starts a briefing build by itself, with no read to notice it. Invented names only."""
from tests.test_cg161_briefing import S, _two, _index  # noqa: F401
from canongraph.briefing import view as V
from canongraph import derived


def _spy(monkeypatch):
    started = []
    real = V.build_now

    def build_now(S_, wait=True):
        started.append(1)
        return real(S_, wait)
    monkeypatch.setattr(V, "build_now", build_now)
    return started


def test_a_new_conflicts_index_starts_a_briefing_build_without_a_read(S, monkeypatch):  # noqa: F811
    monkeypatch.setattr(derived, "stale_reads_ok", lambda: True)
    _two(S)
    started = _spy(monkeypatch)
    _index(S)                                # no GET follows
    V.join(S)
    assert started, "the conflicts index build did not call index_built"
    assert V.saved(S)["state"] == "ready"


def test_outside_the_api_process_the_hook_builds_nothing(S, monkeypatch):  # noqa: F811
    monkeypatch.setattr(derived, "stale_reads_ok", lambda: False)
    _two(S)
    started = _spy(monkeypatch)
    _index(S)
    V.join(S)
    assert not started
