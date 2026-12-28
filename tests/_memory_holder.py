"""Hold a memory open from ANOTHER OS process, the way a live `canongraph serve` does.

Used by the tests about two processes sharing one memory. It opens the real embedded backend
(`make_backend`) in a subprocess and keeps it open until released — which holds the advisory
`engine.lock` (canongraph/engine_lock.py) exactly as a server would. It must be a separate process:
the lock, like Kùzu's before it, never reports THIS process as the holder.
"""
import contextlib
import os
import subprocess
import sys
import time
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent

_SCRIPT = """
import os, sys, time
from canongraph.backends.factory import make_backend
from canongraph.topology import load_topology
topo, data_dir, ready, release = sys.argv[1:5]
log, graph = make_backend(load_topology(topo), backend="embedded", data_dir=data_dir)
open(ready, "w").write("ready")
deadline = time.time() + 30
while not os.path.exists(release) and time.time() < deadline:
    time.sleep(0.05)
graph.close()
log.close()
"""


@contextlib.contextmanager
def hold_memory(topology_path, data_dir, tmp_path):
    ready = Path(tmp_path) / "holder.ready"
    release = Path(tmp_path) / "holder.release"
    for p in (ready, release):
        if p.exists():
            p.unlink()
    env = {**os.environ, "PYTHONPATH": str(REPO_ROOT)}
    proc = subprocess.Popen([sys.executable, "-c", _SCRIPT, str(topology_path), str(data_dir),
                             str(ready), str(release)],
                            env=env, cwd=str(REPO_ROOT),
                            stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    try:
        deadline = time.time() + 20
        while not ready.exists() and time.time() < deadline:
            if proc.poll() is not None:
                _out, err = proc.communicate()
                raise RuntimeError(f"holder process exited early: {err.decode()}")
            time.sleep(0.05)
        assert ready.exists(), "holder process never signaled it holds the memory"
        yield proc
    finally:
        release.write_text("go")
        try:
            proc.wait(timeout=10)
        except subprocess.TimeoutExpired:
            proc.kill()
            proc.wait(timeout=5)
