"""cg43 — the engine holds the Mac awake while it works (canongraph/awake.py)."""
import subprocess
import sys

import pytest

from canongraph import awake


class _Proc:
    def __init__(self, argv):
        self.argv, self.alive = argv, True

    def poll(self):
        return None if self.alive else 0

    def terminate(self):
        self.alive = False

    def wait(self, timeout=None):
        return 0


@pytest.fixture
def fake(monkeypatch):
    made = []

    def popen(argv, **kw):
        p = _Proc(argv)
        made.append(p)
        return p
    monkeypatch.setattr(sys, "platform", "darwin")
    monkeypatch.setattr(awake.subprocess, "Popen", popen)
    monkeypatch.setattr(awake.shutil, "which", lambda n: "/usr/bin/caffeinate")
    monkeypatch.delenv("CG_KEEP_AWAKE", raising=False)
    monkeypatch.setattr(awake, "_HELD", 0)
    monkeypatch.setattr(awake, "_PROC", None)
    return made


def test_one_assertion_for_nested_holds_and_released_at_the_end(fake):
    with awake.hold():
        with awake.hold():
            assert len(fake) == 1 and awake.active()
        assert fake[0].alive            # the outer hold is still open
    assert not fake[0].alive and not awake.active()
    argv = fake[0].argv
    assert argv[1:3] == ["-i", "-s"] and "-w" in argv   # idle + AC system sleep, ends with us


def test_released_when_the_work_raises(fake):
    with pytest.raises(RuntimeError):
        with awake.hold():
            raise RuntimeError("boom")
    assert not fake[0].alive


def test_off_switch_and_other_platforms_do_nothing(fake, monkeypatch):
    monkeypatch.setenv("CG_KEEP_AWAKE", "0")
    with awake.hold():
        pass
    monkeypatch.delenv("CG_KEEP_AWAKE")
    monkeypatch.setattr(sys, "platform", "linux")
    with awake.hold():
        pass
    assert fake == []


def test_a_caffeinate_that_will_not_start_never_blocks_the_work(fake, monkeypatch):
    def boom(*a, **k):
        raise OSError("no")
    monkeypatch.setattr(awake.subprocess, "Popen", boom)
    ran = []
    with awake.hold():
        ran.append(1)
    assert ran == [1]


def test_an_extraction_job_runs_inside_the_hold(fake, monkeypatch):
    from canongraph import server as S
    seen = []
    monkeypatch.setattr(S, "_spotter_pass", lambda *a, **k: seen.append(awake.active()) or None)

    class JS:
        def finish(self, *a, **k):
            pass
    S._run_spotter_for_job(JS(), "d.pdf", None)
    assert seen == [True] and not awake.active()


@pytest.mark.skipif(sys.platform != "darwin", reason="caffeinate is macOS")
def test_the_real_caffeinate_starts_and_stops():
    import shutil
    if not shutil.which("caffeinate"):
        pytest.skip("no caffeinate")
    with awake.hold():
        assert awake.active()
    assert not awake.active()
