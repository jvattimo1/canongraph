"""cg253: review checks on cg252's group kill. A normal call keeps its whole answer (the group is
killed only after the leader has exited and, for the Claude Code path, its pipes reached EOF); the
loop costs nothing on an empty group and stops at once on EPERM (a group of zombies only, on macOS,
or one with a member that is not ours). Stub programs only; no model, no network."""
import errno
import os
import signal
import subprocess
import sys
import time

import pytest

from canongraph import providers as P
from canongraph.tabular import model_map

_SLOW_WRITER = """\
import sys, time
sys.stdin.read() if {stdin} else None
chunk = "{{c:05d}}" + "x" * 4090 + "\\n"
out = open({target}, "w") if {target} else sys.stdout
for c in range(120):                       # ~490 KB, written over ~0.6 s in small pieces
    out.write(chunk.format(c=c))
    out.flush()
    time.sleep(0.005)
out.write("END\\n")
out.flush()
"""


def _expected():
    return "".join(f"{c:05d}" + "x" * 4090 + "\n" for c in range(120)) + "END\n"


def _py_stub(tmp_path, name, stdin=True, target=None):
    d = tmp_path / "bin"
    d.mkdir(exist_ok=True)
    p = d / name
    p.write_text(f"#!{sys.executable}\n" + _SLOW_WRITER.format(stdin=stdin, target=repr(target)))
    p.chmod(0o755)
    return str(p)


def test_a_slow_large_answer_from_the_command_arrives_whole(tmp_path, monkeypatch):
    monkeypatch.setenv("CG_SUPPORT_DIR", str(tmp_path / "support"))
    P.set_command([_py_stub(tmp_path, "slow")])
    text, _ = P.get("command").call("p", "sonnet", 0, 30)
    assert text == _expected()


def test_a_slow_large_answer_written_to_a_file_arrives_whole(tmp_path):
    """The Codex shape: the answer goes to a file in the call's folder (`-o`), read after the kill."""
    work = tmp_path / "work"
    work.mkdir()
    out_file = str(work / "answer.txt")
    prog = _py_stub(tmp_path, "slowfile", target=out_file)
    _out, _err, rc = P._run_child([prog], "p", dict(os.environ), str(work), 30, "stub")
    assert rc == 0
    with open(out_file) as fh:
        assert fh.read() == _expected()


def test_a_slow_large_answer_from_claude_arrives_whole(tmp_path, monkeypatch):
    monkeypatch.setenv("CG_SUPPORT_DIR", str(tmp_path / "support"))
    d = tmp_path / "bin"
    d.mkdir()
    prog = d / "claude"
    prog.write_text(f"#!{sys.executable}\n" + """\
import json, sys, time
body = json.dumps({"result": "y" * 400000 + "END", "usage": {}})
for i in range(0, len(body), 8000):
    sys.stdout.write(body[i:i + 8000]); sys.stdout.flush(); time.sleep(0.005)
""")
    prog.chmod(0o755)
    monkeypatch.setattr(model_map, "_claude_program", lambda: str(prog))
    from canongraph.curator import agents
    monkeypatch.setattr(agents, "json_call_argv", lambda program, prompt, model, budget: [program])
    text, _ = model_map.claude_result("p", "sonnet")
    assert text == "y" * 400000 + "END"


def _counting(monkeypatch, behaviour):
    calls, sleeps = [], []

    def killpg(pgid, sig):
        calls.append(sig)
        behaviour(pgid, sig)
    monkeypatch.setattr(model_map.os, "killpg", killpg)
    monkeypatch.setattr(model_map.time, "sleep", lambda s: sleeps.append(s))
    return calls, sleeps


def test_an_empty_group_costs_two_syscalls_and_no_sleep(monkeypatch):
    def gone(pgid, sig):
        raise ProcessLookupError(errno.ESRCH, "No such process")
    calls, sleeps = _counting(monkeypatch, gone)
    model_map._kill_group(12345)
    assert calls == [signal.SIGSTOP, signal.SIGKILL] and sleeps == []


def test_eperm_stops_the_loop_at_once(monkeypatch):
    def not_ours(pgid, sig):
        raise PermissionError(errno.EPERM, "Operation not permitted")
    calls, sleeps = _counting(monkeypatch, not_ours)
    model_map._kill_group(12345)
    assert calls == [signal.SIGSTOP, signal.SIGKILL] and sleeps == []


def test_a_group_of_only_the_unreaped_leader_returns_at_once():
    """macOS answers EPERM (not ESRCH) for a group whose only member is a zombie: the loop must
    take that as 'nothing left' and not spin its 200 passes."""
    p = subprocess.Popen(["/bin/sh", "-c", "exit 0"], start_new_session=True)
    try:
        os.waitid(os.P_PID, p.pid, os.WEXITED | os.WNOWAIT)     # exited, still a zombie: id held
        t0 = time.monotonic()
        model_map._kill_group(p.pid)
        assert time.monotonic() - t0 < 0.5
    finally:
        p.wait()


def test_kill_group_holds_no_engine_lock(monkeypatch):
    """The engine's lock is free while a group is being killed (other threads keep going)."""
    seen = []

    def killpg(pgid, sig):
        seen.append(model_map._LOCK.locked())
        raise ProcessLookupError(errno.ESRCH, "No such process")
    monkeypatch.setattr(model_map.os, "killpg", killpg)
    model_map._kill_group(12345)
    assert seen and not any(seen)
