"""cg169 item 2 - one read limit for the machine: two processes (a "worker" at width 3 and an
"API" at width 1, fake encoders that only sleep) never run more reads together than the largest
width. Invented; no model is loaded."""
import json
import os
import subprocess
import sys
import threading

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

CHILD = r"""
import json, sys, threading, time
from canongraph import readgate
cap, threads, rounds = int(sys.argv[1]), int(sys.argv[2]), int(sys.argv[3])
readgate.resize(cap)
spans = []
def run():
    for _ in range(rounds):
        with readgate.slot():
            t0 = time.time(); time.sleep(0.05); spans.append((t0, time.time()))
ts = [threading.Thread(target=run) for _ in range(threads)]
[t.start() for t in ts]; [t.join() for t in ts]
print(json.dumps(spans))
"""


def _run(home, cap, threads, rounds, shared="on"):
    env = dict(os.environ, CANONGRAPH_HOME=home, CG_READGATE_SHARED=shared, PYTHONPATH=ROOT)
    return subprocess.Popen([sys.executable, "-c", CHILD, str(cap), str(threads), str(rounds)],
                            env=env, stdout=subprocess.PIPE, text=True, cwd=ROOT)


def _overlap(spans):
    ev = sorted([(a, 1) for a, _ in spans] + [(b, -1) for _, b in spans],
                key=lambda x: (x[0], x[1]))
    cur = peak = 0
    for _t, d in ev:
        cur += d
        peak = max(peak, cur)
    return peak


def _both(tmp_path, shared):
    home = str(tmp_path / "home")
    os.makedirs(home)
    w = _run(home, 3, 3, 12, shared)
    a = _run(home, 1, 2, 12, shared)
    out = []
    for p in (w, a):
        o, _ = p.communicate(timeout=120)
        assert p.returncode == 0
        out.append(json.loads(o.strip().splitlines()[-1]))
    return out


def test_two_processes_stay_within_the_widest_width(tmp_path):
    w, a = _both(tmp_path, "on")
    assert len(a) == 24 and len(w) == 36              # the API's reads wait their turn, not starve
    assert _overlap(w + a) <= 3
    assert _overlap(w) <= 3 and _overlap(a) <= 1


def test_without_the_machine_gate_the_two_exceed_it(tmp_path):
    # the deliberate break: with sharing off the old behaviour (w + a) shows
    w, a = _both(tmp_path, "off")
    assert _overlap(w + a) == 4


def test_dead_processes_are_pruned_and_never_block(tmp_path, monkeypatch):
    from canongraph import readgate
    home = tmp_path / "home"
    (home / "readgate").mkdir(parents=True)
    # a crashed worker that "holds" 3 reads and waits
    p = subprocess.Popen([sys.executable, "-c", "pass"])
    p.wait()
    (home / "readgate" / f"{p.pid}.json").write_text(json.dumps({"cap": 3, "active": 3, "waiting": 1}))
    monkeypatch.setenv("CANONGRAPH_HOME", str(home))
    readgate._reset_for_tests()
    readgate.resize(1)
    done = []

    def go():
        with readgate.slot():
            done.append(1)
    t = threading.Thread(target=go)
    t.start()
    t.join(10)
    assert done == [1]
    assert not (home / "readgate" / f"{p.pid}.json").exists()
    readgate._reset_for_tests()


def test_an_entry_whose_pid_now_belongs_to_another_program_never_blocks(tmp_path, monkeypatch):
    # cg169b: a worker leaves with `os._exit` while reads are in flight, so its entry still says
    # "3 reading"; its pid is then given to an unrelated program (here pid 1, always alive). The
    # entry must count as dead, or every read on the machine waits for ever.
    from canongraph import readgate
    home = tmp_path / "home"
    (home / "readgate").mkdir(parents=True)
    (home / "readgate" / "1.json").write_text(json.dumps({"cap": 3, "active": 3, "waiting": 0}))
    (home / "readgate" / "1.alive").write_text("")          # left behind, nobody holds it
    monkeypatch.setenv("CANONGRAPH_HOME", str(home))
    readgate._reset_for_tests()
    readgate.resize(1)
    done = []

    def go():
        with readgate.slot():
            done.append(1)
    t = threading.Thread(target=go, daemon=True)
    t.start()
    t.join(10)
    assert done == [1]
    assert not (home / "readgate" / "1.json").exists()
    readgate._reset_for_tests()


def test_a_live_peer_holds_its_lifetime_lock(tmp_path, monkeypatch):
    from canongraph import readgate
    home = tmp_path / "home"
    monkeypatch.setenv("CANONGRAPH_HOME", str(home))
    readgate._reset_for_tests()
    readgate.resize(2)
    d = str(home / "readgate")
    me = os.getpid()
    # this process holds its own `.alive`; a second descriptor (as a peer would open it) cannot lock it
    assert readgate._peer_alive(d, me) is True
    readgate._reset_for_tests()
