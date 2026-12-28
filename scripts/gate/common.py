"""Shared plumbing for the release gate: checks, an engine handle, process-group hygiene.

STANDARD LIBRARY ONLY. The stages that talk to an engine are clients of it — the frozen binary or
`desktop/sidecar.py` from source — never an import of the engine they are testing (the same rule
desktop/smoke_frozen.py follows, for the same reason: an import would let the test borrow what the
binary failed to bundle).

PROCESS HYGIENE. Every child the gate starts goes into its OWN process group
(`start_new_session=True`) and is registered here; `kill_all()` runs from `atexit`, from the
SIGTERM/SIGINT handler and from every stage's `finally`, and signals the whole GROUP — so an
engine or llama-server spawned by a harness that itself died is still reaped. Nothing is ever
killed by name: the owner may have the real app (and its own llama-server) running.
"""
from __future__ import annotations

import atexit
import json
import os
import signal
import socket
import subprocess
import sys
import tempfile
import time
import traceback
import urllib.error
import urllib.parse
import urllib.request
from contextlib import contextmanager
from typing import Any, Callable, Dict, List, Optional

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

# ── process groups ────────────────────────────────────────────────────────────────────────────
_PGIDS: List[int] = []
_TMPDIRS: List[str] = []


def _reap_group(pgid: int, grace: float = 8.0) -> None:
    try:
        os.killpg(pgid, signal.SIGTERM)
    except (ProcessLookupError, PermissionError):
        return
    deadline = time.monotonic() + grace
    while time.monotonic() < deadline:
        try:
            os.killpg(pgid, 0)
        except (ProcessLookupError, PermissionError):
            return
        time.sleep(0.2)
    try:
        os.killpg(pgid, signal.SIGKILL)
    except (ProcessLookupError, PermissionError):
        pass


def kill_all() -> None:
    while _PGIDS:
        _reap_group(_PGIDS.pop())


def cleanup_tmp() -> None:
    import shutil
    if os.environ.get("CG_GATE_KEEP_TMP") == "1":
        return
    while _TMPDIRS:
        shutil.rmtree(_TMPDIRS.pop(), ignore_errors=True)


def _on_signal(signum, _frame):
    kill_all()
    cleanup_tmp()
    raise SystemExit(128 + signum)


def install_handlers() -> None:
    atexit.register(cleanup_tmp)
    atexit.register(kill_all)
    for s in (signal.SIGTERM, signal.SIGHUP):
        signal.signal(s, _on_signal)


def mktemp(prefix: str) -> str:
    """A temp dir removed at exit (CG_GATE_KEEP_TMP=1 keeps them for a post-mortem)."""
    d = tempfile.mkdtemp(prefix=prefix)
    _TMPDIRS.append(d)
    return d


def spawn(cmd: List[str], *, env: Optional[Dict[str, str]] = None, cwd: Optional[str] = None,
          log_path: Optional[str] = None, stdin=subprocess.DEVNULL) -> subprocess.Popen:
    """Start `cmd` in its own process group, registered for reaping."""
    out = open(log_path, "ab") if log_path else subprocess.DEVNULL
    p = subprocess.Popen(cmd, env=env, cwd=cwd, stdout=out, stderr=subprocess.STDOUT,
                         stdin=stdin, start_new_session=True)
    _PGIDS.append(p.pid)
    return p


def stop(p: subprocess.Popen) -> None:
    if p.pid in _PGIDS:
        _PGIDS.remove(p.pid)
    _reap_group(p.pid)
    try:
        p.wait(timeout=5)
    except subprocess.TimeoutExpired:
        pass


def run(cmd: List[str], *, env=None, cwd=None, log_path: Optional[str] = None,
        timeout: float = 600) -> Dict[str, Any]:
    """Run to completion in a process group; on timeout the whole group is killed."""
    t0 = time.monotonic()
    p = spawn(cmd, env=env, cwd=cwd, log_path=log_path)
    timed_out = False
    try:
        rc = p.wait(timeout=timeout)
    except subprocess.TimeoutExpired:
        timed_out, rc = True, -9
    finally:
        # Children the command left behind (a harness's engine, a llama-server) die with it.
        stop(p)
    return {"rc": rc, "seconds": round(time.monotonic() - t0, 1), "timed_out": timed_out}


def tail(path: Optional[str], n: int = 40) -> str:
    if not path or not os.path.exists(path):
        return ""
    with open(path, "rb") as fh:
        try:
            fh.seek(-200_000, os.SEEK_END)
        except OSError:
            fh.seek(0)
        lines = fh.read().decode("utf-8", "replace").splitlines()
    return "\n".join(lines[-n:])


def free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


# ── checks ───────────────────────────────────────────────────────────────────────────────────
class Checks:
    """An ordered list of named checks with pass / fail / warn / skip, timing and metrics.

    `with checks.step("name"):` times a block and records an exception as a FAILURE of that check
    (with its traceback) instead of aborting the stage — so one broken route does not hide the
    ten checks after it."""

    def __init__(self) -> None:
        self.items: List[Dict[str, Any]] = []
        self.metrics: Dict[str, Any] = {}

    def add(self, name: str, status: str, detail: str = "", seconds: Optional[float] = None,
            **metrics) -> Dict[str, Any]:
        assert status in ("pass", "fail", "warn", "skip"), status
        row = {"name": name, "status": status, "detail": detail}
        if seconds is not None:
            row["seconds"] = round(seconds, 2)
        if metrics:
            row["metrics"] = metrics
        self.items.append(row)
        mark = {"pass": "✓", "fail": "✗", "warn": "!", "skip": "·"}[status]
        print(f"  {mark} {name}{' — ' + detail if detail else ''}", flush=True)
        return row

    def ok(self, name, detail="", **m):
        return self.add(name, "pass", detail, **m)

    def fail(self, name, detail="", **m):
        return self.add(name, "fail", detail, **m)

    def warn(self, name, detail="", **m):
        return self.add(name, "warn", detail, **m)

    def skip(self, name, detail="", **m):
        return self.add(name, "skip", detail, **m)

    def expect(self, name: str, cond: bool, detail: str = "", *, warn_only: bool = False, **m):
        return self.add(name, "pass" if cond else ("warn" if warn_only else "fail"), detail, **m)

    @contextmanager
    def step(self, name: str):
        t0 = time.monotonic()
        box: Dict[str, Any] = {"detail": "", "status": None, "metrics": {}}
        try:
            yield box
        except Exception as exc:  # noqa: BLE001 — a check failing is the point
            tb = traceback.format_exc(limit=4)
            self.add(name, "fail", f"{type(exc).__name__}: {exc}\n{tb}",
                     seconds=time.monotonic() - t0)
            return
        self.add(name, box["status"] or "pass", box["detail"], seconds=time.monotonic() - t0,
                 **box["metrics"])

    @property
    def failed(self) -> bool:
        return any(i["status"] == "fail" for i in self.items)

    def write(self, path: Optional[str]) -> None:
        if path:
            with open(path, "w") as fh:
                json.dump({"checks": self.items, "metrics": self.metrics}, fh, indent=1,
                          default=str)


class GateError(AssertionError):
    pass


def need(cond: bool, msg: str) -> None:
    if not cond:
        raise GateError(msg)


# ── an engine to test ─────────────────────────────────────────────────────────────────────────
class Engine:
    """One engine process — the frozen `cg-sidecar` or `desktop/sidecar.py` from source — in a
    throwaway HOME + CANONGRAPH_HOME, on a free loopback port, with a generated bearer token.

    The environment is built from scratch for the frozen binary (like smoke_frozen.py): a dev
    shell's PYTHONPATH / HF_HOME / venv must not leak in and let the binary borrow what it failed
    to bundle."""

    def __init__(self, *, binary: Optional[str] = None, python: Optional[str] = None,
                 home: Optional[str] = None, canongraph_home: Optional[str] = None,
                 ingest_roots: Optional[List[str]] = None, extra_env: Optional[Dict] = None,
                 log_path: Optional[str] = None, wrap: Optional[List[str]] = None,
                 spotter: bool = True):
        self.binary, self.python = binary, python
        work = mktemp("cg-gate-engine-")
        self.home = home or os.path.join(work, "home")
        self.cg_home = canongraph_home or os.path.join(work, "cg")
        os.makedirs(self.home, exist_ok=True)
        os.makedirs(self.cg_home, exist_ok=True)
        self.log_path = log_path or os.path.join(work, "engine.log")
        self.port = free_port()
        self.token = "gate-" + os.urandom(12).hex()
        env = {"PATH": "/usr/bin:/bin:/usr/sbin:/sbin", "HOME": self.home,
               "CANONGRAPH_HOME": self.cg_home, "CG_AUTH_TOKEN": self.token,
               "CG_SPOTTER": "on" if spotter else "off", "PYTHONUNBUFFERED": "1",
               "CG_INGEST_ROOTS": os.pathsep.join(ingest_roots or [work]),
               "TMPDIR": os.environ.get("TMPDIR", "/tmp")}
        if not binary:
            # From source: what desktop/sidecar.py sets only when frozen, set explicitly, and the
            # dev machine's HF cache (the source tree has no bundle to point at).
            env.update({"PYTHONPATH": REPO, "HF_HUB_OFFLINE": os.environ.get("CG_GATE_HF_OFFLINE", "1"),
                        "HF_HOME": os.environ.get("HF_HOME") or
                        os.path.expanduser("~/.cache/huggingface"),
                        "CG_SPOTTER_BACKEND": "onnx",
                        "CG_DEFAULT_EMBEDDER": "onnx:bge-small-en-v1.5"})
        if os.environ.get("CG_GATE_TEMPLATE"):      # A3: build the gate's memories with another topology
            env["CG_DEFAULT_TEMPLATE"] = os.environ["CG_GATE_TEMPLATE"]
        env.update(extra_env or {})
        self.env = env
        self.wrap = wrap or []
        self.proc: Optional[subprocess.Popen] = None
        self.ready_ms: Optional[float] = None

    @property
    def kind(self) -> str:
        return f"frozen {self.binary}" if self.binary else "source desktop/sidecar.py"

    def start(self, timeout: float = 180) -> "Engine":
        if self.binary:
            cmd = [self.binary, "--port", str(self.port)]
        else:
            cmd = [self.python or sys.executable, os.path.join(REPO, "desktop", "sidecar.py"),
                   "--port", str(self.port)]
        t0 = time.monotonic()
        self.proc = spawn(self.wrap + cmd, env=self.env, cwd=self.home, log_path=self.log_path)
        deadline = t0 + timeout
        while time.monotonic() < deadline:
            if self.proc.poll() is not None:
                raise GateError(f"engine exited early ({self.proc.returncode}):\n"
                                f"{tail(self.log_path, 25)}")
            try:
                urllib.request.urlopen(f"http://127.0.0.1:{self.port}/ready", timeout=2)
                self.ready_ms = round((time.monotonic() - t0) * 1000)
                return self
            except (urllib.error.URLError, OSError):
                time.sleep(0.25)
        raise GateError(f"engine not ready after {timeout}s:\n{tail(self.log_path, 25)}")

    def stop(self) -> None:
        if self.proc:
            stop(self.proc)
            self.proc = None

    def __enter__(self):
        return self.start()

    def __exit__(self, *exc):
        self.stop()

    # HTTP ------------------------------------------------------------------------------------
    def call(self, method: str, path: str, body: Any = None, timeout: float = 120,
             ok_codes=(200,)) -> Any:
        url = f"http://127.0.0.1:{self.port}{path}"
        data = json.dumps(body).encode() if body is not None else None
        req = urllib.request.Request(url, data=data, method=method, headers={
            "Authorization": f"Bearer {self.token}", "content-type": "application/json"})
        try:
            with urllib.request.urlopen(req, timeout=timeout) as r:
                raw = r.read()
                code = r.status
        except urllib.error.HTTPError as e:
            raw, code = e.read(), e.code
        try:
            out = json.loads(raw) if raw else {}
        except ValueError:
            out = {"_raw": raw[:500].decode("utf-8", "replace")}
        if code not in ok_codes:
            raise GateError(f"{method} {path} -> {code}: {json.dumps(out)[:600]}")
        return out

    def get(self, path: str, **kw) -> Any:
        return self.call("GET", path, **kw)

    def post(self, path: str, body: Any = None, **kw) -> Any:
        return self.call("POST", path, {} if body is None else body, **kw)

    def rss_mb(self) -> Optional[float]:
        """Resident memory of the engine's process GROUP (the frozen onedir build is one process;
        a source run may fork helpers)."""
        if not self.proc:
            return None
        try:
            out = subprocess.run(["ps", "-o", "rss=", "-g", str(self.proc.pid)],
                                 capture_output=True, text=True, timeout=10).stdout
            return round(sum(int(x) for x in out.split()) / 1024, 1)
        except (OSError, ValueError, subprocess.SubprocessError):
            return None

    def wait_extraction_idle(self, timeout: float = 900, doc_ids: Optional[List[str]] = None
                             ) -> Dict[str, Any]:
        """Poll the background extraction until every (or each named) document settles."""
        deadline = time.monotonic() + timeout
        st: Dict[str, Any] = {}
        while time.monotonic() < deadline:
            st = self.get("/api/v1/extraction/status", timeout=30)
            rows = st.get("documents") or []
            if doc_ids:
                rows = [r for r in rows if r.get("doc_id") in doc_ids]
                done = len(rows) >= len(doc_ids) and all(
                    r.get("state") in ("done", "failed", "skipped") for r in rows)
            else:
                done = bool(st.get("idle")) or (rows and all(
                    r.get("state") in ("done", "failed", "skipped") for r in rows))
            if done:
                return st
            time.sleep(1)
        raise GateError(f"extraction did not settle in {timeout}s: {json.dumps(st)[:400]}")


def stage_main(fn: Callable[[Checks, Any], None], build_parser: Callable) -> None:
    """Entry point shared by the stage scripts: parse, run, write the JSON, exit 1 on a failure."""
    ap = build_parser()
    ap.add_argument("--result", help="write the checks here as JSON")
    args = ap.parse_args()
    install_handlers()
    checks = Checks()
    try:
        fn(checks, args)
    except Exception as exc:  # noqa: BLE001
        checks.fail("stage crashed", f"{type(exc).__name__}: {exc}\n{traceback.format_exc()}")
    finally:
        kill_all()
        checks.write(args.result)
    sys.exit(1 if checks.failed else 0)
