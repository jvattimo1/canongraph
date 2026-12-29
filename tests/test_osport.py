"""Locks and "is it still running?" go through canongraph/osport.py, which also works on Windows."""
import ast
import os
import subprocess
import sys
import threading
from pathlib import Path

import pytest

from canongraph import osport

ROOT = Path(__file__).resolve().parent.parent
HOLD = ("import os,sys,time;from canongraph import osport as o;fd=os.open(sys.argv[1],os.O_RDWR|os.O_CREAT);"
        "o.flock(fd,int(sys.argv[2]));print('held',flush=True);time.sleep(60)")


def _holder(path, flag):
    p = subprocess.Popen([sys.executable, "-c", HOLD, str(path), str(flag)], stdout=subprocess.PIPE, text=True,
                         cwd=ROOT, env={**os.environ, "PYTHONPATH": str(ROOT)})
    assert p.stdout.readline().strip() == "held"
    return p


def _free(fd, how):
    try:
        osport.flock(fd, how | osport.LOCK_NB)
    except BlockingIOError:
        return False
    osport.flock(fd, osport.LOCK_UN)
    return True


@pytest.mark.parametrize("held,shared_ok", [(osport.LOCK_EX, False), (osport.LOCK_SH, True)])
def test_a_lock_holds_between_processes_and_ends_with_its_owner(tmp_path, held, shared_ok):
    path = tmp_path / "x.lock"
    path.write_text("still readable")
    p = _holder(path, held)
    fd = os.open(path, os.O_RDWR)
    try:
        assert not _free(fd, osport.LOCK_EX)
        assert _free(fd, osport.LOCK_SH) is shared_ok
        assert path.read_text() == "still readable"        # a lock never blocks the file's content
        p.kill()
        p.wait()
        assert _free(fd, osport.LOCK_EX)
    finally:
        p.kill()
        p.wait()
        os.close(fd)


def test_a_second_lock_on_the_same_descriptor_replaces_the_first(tmp_path):
    fd, other = (os.open(tmp_path / "x.lock", os.O_RDWR | os.O_CREAT) for _ in range(2))
    try:
        osport.flock(fd, osport.LOCK_SH)
        osport.flock(fd, osport.LOCK_EX)
        assert not _free(other, osport.LOCK_SH)
        osport.flock(fd, osport.LOCK_UN)
        assert _free(other, osport.LOCK_EX)
    finally:
        os.close(fd)
        os.close(other)


def test_probe_tells_a_running_process_from_a_finished_one_and_leaves_it_alone():
    p = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(60)"])
    try:
        osport.probe(p.pid)
        assert p.poll() is None                             # asking did not stop it
    finally:
        p.kill()
        p.wait()
    with pytest.raises(ProcessLookupError):
        osport.probe(p.pid)


def test_pipewait_sees_output_silence_and_the_end():
    p = subprocess.Popen([sys.executable, "-c", "import sys,time;sys.stdin.readline();print('x',flush=True);"
                          "sys.stdin.readline()"], stdin=subprocess.PIPE, stdout=subprocess.PIPE)
    w = osport.PipeWait(p.stdout)
    try:
        assert w.select(0.05) is False                      # nothing said yet
        p.stdin.write(b"\n")
        p.stdin.flush()
        assert w.select(20) is True
        assert os.read(p.stdout.fileno(), 100).strip() == b"x"
        p.stdin.write(b"\n")
        p.stdin.flush()
        assert w.select(20) is True and os.read(p.stdout.fileno(), 100) == b""
    finally:
        w.close()
        p.kill()
        p.wait()


def test_files_are_replaced_moved_and_removed_while_briefly_in_use_or_read_only(tmp_path):
    d = tmp_path / "project"
    d.mkdir()
    old, new = d / "a.txt", d / "b.tmp"
    old.write_text("old")
    os.chmod(old, 0o444)                                    # like a mirror file
    new.write_text("new")
    held = open(old)
    threading.Timer(0.4, held.close).start()
    osport.replace(new, old)
    assert old.read_text() == "new"
    os.chmod(old, 0o444)
    held2 = open(old)
    threading.Timer(0.4, held2.close).start()
    osport.rename(d, tmp_path / "moved")
    osport.rmtree(tmp_path / "moved")
    assert not (tmp_path / "moved").exists() and not d.exists()


def test_no_engine_file_uses_the_mac_only_calls_directly():
    bad = []
    for path in [*(ROOT / "canongraph").rglob("*.py"), ROOT / "desktop" / "sidecar.py"]:
        if path.name == "osport.py":
            continue
        for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
            names = [a.name for a in node.names] if isinstance(node, ast.Import) else []
            if "fcntl" in names and path.name != "private_fs.py":   # its F_FULLFSYNC has a fallback
                bad.append(f"{path.name}:{node.lineno} import fcntl")
            if (isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute) and node.func.attr == "kill"
                    and len(node.args) == 2 and isinstance(node.args[1], ast.Constant) and node.args[1].value == 0):
                bad.append(f"{path.name}:{node.lineno} os.kill(pid, 0)")
    assert not bad, bad
