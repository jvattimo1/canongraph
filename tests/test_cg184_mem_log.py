"""cg184 — the engine log says how much memory the process holds after each step (the footprint,
which counts what macOS compressed or swapped out), and once every few minutes."""
import sys
import threading

import pytest

from canongraph import enginelog, sysmem


def test_the_footprint_is_read_and_grows_with_what_is_held():
    a = sysmem.footprint_mb()
    assert a is not None and a > 1
    held = bytearray(120 * 1024 * 1024)
    for i in range(0, len(held), 4096):          # touch every page
        held[i] = 1
    b = sysmem.footprint_mb()
    assert b is not None and b - a > 60
    del held


def test_the_footprint_falls_back_to_the_resident_size(monkeypatch):
    monkeypatch.setattr(sys, "platform", "linux")
    monkeypatch.setattr(sysmem, "rss_mb", lambda pid=None: 123.4)
    assert sysmem.footprint_mb() == 123.4


def _fields(line):
    return dict(p.split("=", 1) for p in line.split()[3:] if "=" in p)


@pytest.fixture()
def log(tmp_path, monkeypatch):
    monkeypatch.setenv("CG_LOG_DIR", str(tmp_path))
    monkeypatch.delenv("CG_MEM_LOG", raising=False)
    enginelog.shutdown()
    yield tmp_path
    enginelog.shutdown()


def test_a_recompute_line_carries_the_memory(log):
    assert enginelog.init("engine")
    enginelog.recompute("families", 1.5, "log_moved")
    line = next(ln for ln in open(log / "engine.log").read().splitlines() if " recompute " in ln)
    f = _fields(line)
    assert f["name"] == "families" and f["reason"] == "log_moved" and int(f["mem_mb"]) > 1


def test_memory_that_cannot_be_read_is_minus_one_and_never_raises(log, monkeypatch):
    def boom():
        raise OSError("no")
    monkeypatch.setattr(sysmem, "footprint_mb", boom)
    assert enginelog.mem_mb() == -1
    assert enginelog.init("engine")
    enginelog.recompute("families", 0.1, "first")
    assert "mem_mb=-1" in open(log / "engine.log").read()


def test_the_periodic_line_is_off_outside_the_app_and_on_when_asked(log, monkeypatch):
    assert enginelog.init("engine")
    assert not any(t.name == "cg-mem-log" for t in threading.enumerate())
    enginelog.shutdown()
    monkeypatch.setenv("CG_MEM_LOG", "on")
    monkeypatch.setenv("CG_MEM_LOG_S", "5")
    assert enginelog.init("engine")
    t = next(t for t in threading.enumerate() if t.name == "cg-mem-log")
    enginelog.mem_line()
    f = _fields(next(ln for ln in open(log / "engine.log").read().splitlines() if " mem " in ln))
    assert int(f["mem_mb"]) > 1 and int(f["rss_mb"]) > 1 and int(f["threads"]) >= 1
    enginelog.shutdown()
    t.join(3)
    assert not t.is_alive()                      # shutdown stops it: nothing leaks into later tests


def test_the_periodic_line_can_be_switched_off_in_the_app(log, monkeypatch):
    monkeypatch.setattr(sys, "frozen", True, raising=False)
    monkeypatch.setenv("CG_MEM_LOG", "off")
    assert enginelog.init("engine")
    assert not any(t.name == "cg-mem-log" for t in threading.enumerate())
