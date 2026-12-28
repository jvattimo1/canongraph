"""cg252: nothing a configured program starts outlives its call. One killpg is not enough on macOS:
the signal reaches the members one after another, so a process born into the group after the kernel
listed it (a subshell whose `sleep` was just killed goes on to fork `touch`) survives. The group is
signalled until it is empty. Invented data only; every program is a stub; no model, no network."""
import json
import os
import subprocess
import sys
import threading
import time

import pytest

from canongraph import providers as P
from canongraph.tabular import model_map


def _stub(tmp_path, name, body):
    d = tmp_path / "bin"
    d.mkdir(exist_ok=True)
    p = d / name
    p.write_text("#!/bin/sh\n" + body)
    p.chmod(0o755)
    return str(p)


@pytest.fixture()
def busy_threads():
    """Threads of the test process keep the interpreter busy while the call runs."""
    stop = threading.Event()

    def spin():
        while not stop.is_set():
            sum(range(2000))
            time.sleep(0.0005)
    ts = [threading.Thread(target=spin, daemon=True) for _ in range(3)]
    for t in ts:
        t.start()
    yield
    stop.set()
    for t in ts:
        t.join()


def _group_is_empty(pgid):
    """No live member is left in group `pgid` (macOS: ESRCH when empty, EPERM when only zombies
    are left). Checked at once after the call: no waiting for a background `touch` that a loaded
    Mac could delay past any margin."""
    try:
        os.killpg(pgid, 0)
    except OSError:
        return True
    return False


def _cleanup(pgids):
    for g in pgids:                                 # only groups our own stubs started
        try:
            os.killpg(g, 9)
        except OSError:
            pass


def _members(pgid):
    out = subprocess.run(["ps", "-ax", "-o", "pid=,pgid="], capture_output=True, text=True).stdout
    return [int(a) for a, g in (ln.split() for ln in out.splitlines() if ln.strip()) if int(g) == pgid]


def test_a_member_the_first_signal_misses_is_still_killed(tmp_path, monkeypatch, busy_threads):
    """Deterministic: the first pass of signals reaches every member of the group except one (what
    macOS does when a process is born into the group while it is being signalled: the real thing
    misses one run in a few dozen). With a single killpg that member lives and touches its file."""
    monkeypatch.setenv("CG_SUPPORT_DIR", str(tmp_path / "support"))
    late, spared, other = tmp_path / "late", tmp_path / "spared", tmp_path / "other"
    prog = _stub(tmp_path, "lingers",
                 'cat > /dev/null; echo "{\\"a\\": 1}"\n'
                 f'( sleep 30; touch {str(other)!r} ) &\n'
                 f"sh -c 'echo $$ > {str(spared)!r}.tmp; mv {str(spared)!r}.tmp {str(spared)!r}; "
                 f"sleep 30; touch {str(late)!r}' &\n")
    P.set_command([prog])
    real = os.killpg
    calls, groups = [], []

    def killpg(pgid, sig):
        calls.append(sig)
        groups.append(pgid)
        if len(calls) > 1:
            return real(pgid, sig)
        for _ in range(300):                       # the spared member is in the group by now
            if spared.exists():
                break
            time.sleep(0.01)
        keep = int(spared.read_text())
        for m in _members(pgid):
            if m != keep:
                os.kill(m, sig)
    monkeypatch.setattr(model_map.os, "killpg", killpg)
    try:
        text, _ = P.get("command").call("p", "sonnet", 0, 20)
        monkeypatch.setattr(model_map.os, "killpg", real)
        assert json.loads(text) == {"a": 1}
        assert _group_is_empty(groups[0])         # the member the first pass missed was killed too
        assert len(calls) >= 3
    finally:
        monkeypatch.setattr(model_map.os, "killpg", real)
        _cleanup(set(groups))


def test_no_descendant_survives_many_calls(tmp_path, monkeypatch):
    """The real thing, repeated: the background child's `sleep` and its parent die together."""
    monkeypatch.setenv("CG_SUPPORT_DIR", str(tmp_path / "support"))
    marks = tmp_path / "marks"
    marks.mkdir()
    prog = _stub(tmp_path, "many", f'cat > /dev/null; echo "{{\\"a\\": 1}}"\n'
                                   f'( sleep 30; touch {str(marks)!r}/m$$ ) &\n')
    P.set_command([prog])
    real, groups = os.killpg, []

    def spy(pgid, sig):
        groups.append(pgid)
        return real(pgid, sig)
    monkeypatch.setattr(model_map.os, "killpg", spy)
    try:
        for _ in range(150):
            groups.clear()
            P.get("command").call("p", "sonnet", 0, 20)
            assert _group_is_empty(groups[0])
        assert os.listdir(marks) == []           # no survivor forked its `touch` (the cg252 race)
    finally:
        monkeypatch.setattr(model_map.os, "killpg", real)
        _cleanup(set(groups))


def test_the_claude_call_kills_what_the_child_left(tmp_path, monkeypatch):
    monkeypatch.setenv("CG_SUPPORT_DIR", str(tmp_path / "support"))
    leader = tmp_path / "leader"
    prog = _stub(tmp_path, "claude", f'echo $$ > {str(leader)!r}\n'
                 '( sleep 30 ) >/dev/null 2>&1 &\n'
                 'echo \'{"result": "ok", "usage": {}}\'\n')
    monkeypatch.setattr(model_map, "_claude_program", lambda: prog)
    from canongraph.curator import agents
    monkeypatch.setattr(agents, "json_call_argv", lambda program, prompt, model, budget: [program])
    pgid = None
    try:
        text, _ = model_map.claude_result("p", "sonnet")
        assert text == "ok"
        pgid = int(leader.read_text())            # the stub's pid = its group (start_new_session)
        assert _group_is_empty(pgid)              # its background child did not outlive the call
    finally:
        _cleanup([pgid] if pgid else [])


def test_a_group_with_nothing_left_returns_at_once():
    t0 = time.time()
    model_map._kill_group(2 ** 22 - 3)                # no such group
    assert time.time() - t0 < 0.5
