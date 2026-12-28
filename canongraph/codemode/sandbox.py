"""Parent side of Code Mode: run a script in a QuickJS worker process and serve its `cg.*` calls.

`run(code, dispatch)` -> `{ok, result | error, logs, calls, citations, elapsed_ms, ...}`.

* The worker (`worker.py`) is a CHILD PROCESS kept warm between calls; each script gets a fresh
  isolate inside it. At the wall deadline the parent SIGKILLs it — the only bound that holds for
  every path (QuickJS's regex and BigInt loops ignore its interrupt handler) — and the next call
  starts a new one.
* Everything the worker sends is treated as untrusted: JSON only, binding names from the registry,
  argument and call-count caps. Nothing but JSON text goes back.
* The worker's environment is minimal (no auth token, no memory location) and its cwd is a temp
  directory: even a hypothetical engine escape would land in a process that holds nothing.
* Confinement fails CLOSED: on macOS a worker that could not apply Seatbelt refuses scripts; off
  macOS run_script is unavailable unless CG_CODEMODE_ALLOW_UNCONFINED=1 says otherwise.
* A worker serves ONE memory (`scope`): it is never reused after the active memory changes.
* Each verb runs in a thread bounded by the wall deadline: a slow verb is abandoned (it cannot be
  killed) and the script ends on time; while too many abandoned verbs are still running, new
  scripts are refused ("busy") so they cannot pile up.
* Workers die with the server: `shutdown` (atexit) kills idle AND running ones; each worker also
  watches for its parent's death and carries an RLIMIT_CPU backstop (worker.py).
"""
from __future__ import annotations

import atexit
import contextvars
import json
import os
import selectors
import subprocess
import sys
import tempfile
import threading
import time
from typing import Any, Callable, Dict, List, Optional

from . import citations as _cit


def _env_num(name: str, default: float) -> float:
    try:
        v = float(os.getenv(name, ""))
        return v if v > 0 else default
    except ValueError:
        return default


def limits() -> Dict[str, Any]:
    return {
        "cpu_s": _env_num("CG_CODEMODE_CPU_S", 5.0),
        "wall_s": _env_num("CG_CODEMODE_WALL_S", 30.0),
        "memory_mb": int(_env_num("CG_CODEMODE_MEMORY_MB", 64)),
        "stack_kb": 1024,
        "max_calls": int(_env_num("CG_CODEMODE_MAX_CALLS", 200)),
        "max_args_bytes": 64 * 1024,
        "max_payload_bytes": 4 * 1024 * 1024,
        "max_total_payload_bytes": 24 * 1024 * 1024,
        "max_result_chars": int(_env_num("CG_CODEMODE_MAX_RESULT_CHARS", 24000)),
        "max_code_chars": 100_000,
        "log_lines": 50,
        "log_chars": 4000,
        "max_error_chars": 2000,
        "max_kind_chars": 64,
        "max_abandoned": 2,
    }


def allow_unconfined() -> bool:
    """An explicit operator opt-in to run scripts without OS confinement (off macOS)."""
    return os.getenv("CG_CODEMODE_ALLOW_UNCONFINED") == "1"


def available() -> Optional[str]:
    """None when the engine can run here, else why not."""
    try:
        import quickjs  # noqa: F401
    except Exception as exc:  # noqa: BLE001
        return f"the JavaScript engine (quickjs) is not installed: {type(exc).__name__}"
    if sys.platform != "darwin" and not allow_unconfined():
        return (f"run_script needs the macOS Seatbelt sandbox to confine its worker, which "
                f"{sys.platform} does not have; it is disabled here (set "
                "CG_CODEMODE_ALLOW_UNCONFINED=1 to run scripts unconfined on purpose)")
    return None


def worker_argv() -> List[str]:
    if getattr(sys, "frozen", False):
        return [sys.executable, "jsbox"]
    return [sys.executable, "-m", "canongraph.codemode.worker"]


def _worker_env() -> Dict[str, str]:
    keep = ("PATH", "TMPDIR", "LANG", "LC_ALL", "SYSTEMROOT")
    env = {k: os.environ[k] for k in keep if k in os.environ}
    if not getattr(sys, "frozen", False):
        # the dev interpreter must find this package; nothing else of the parent's env is passed
        pkg_root = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
        env["PYTHONPATH"] = pkg_root
    env["PYTHONDONTWRITEBYTECODE"] = "1"
    return env


class _Worker:
    def __init__(self, scope: str = ""):
        self.scope = scope
        self.cwd = tempfile.mkdtemp(prefix="cg-jsbox-")
        self.proc = subprocess.Popen(worker_argv(), stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                     stderr=subprocess.DEVNULL, cwd=self.cwd, env=_worker_env(),
                                     close_fds=True)
        self.buf = b""
        self.sel = selectors.DefaultSelector()
        self.sel.register(self.proc.stdout, selectors.EVENT_READ)

    def alive(self) -> bool:
        return self.proc.poll() is None

    def send(self, msg: Dict) -> None:
        self.proc.stdin.write((json.dumps(msg, separators=(",", ":")) + "\n").encode("utf-8"))
        self.proc.stdin.flush()

    def recv(self, deadline: float, max_bytes: int = 64 * 1024 * 1024) -> Dict:
        fd = self.proc.stdout.fileno()
        while b"\n" not in self.buf:
            left = deadline - time.monotonic()
            if left <= 0:
                raise TimeoutError
            if not self.sel.select(timeout=left):
                raise TimeoutError
            chunk = os.read(fd, 1 << 16)
            if not chunk:
                raise EOFError
            self.buf += chunk
            if len(self.buf) > max_bytes:
                raise ValueError("worker message too large")
        line, _, self.buf = self.buf.partition(b"\n")
        try:
            msg = json.loads(line)
        except RecursionError:
            raise ValueError("worker message nested too deeply") from None
        if not isinstance(msg, dict):
            raise ValueError("worker message is not an object")
        return msg

    def kill(self) -> None:
        try:
            self.proc.kill()
            self.proc.wait(timeout=5)
        except Exception:  # noqa: BLE001
            pass
        try:
            self.sel.close()
        except Exception:  # noqa: BLE001
            pass
        try:
            os.rmdir(self.cwd)
        except OSError:
            pass


_IDLE: List[_Worker] = []
_LIVE: set = set()             # workers running a script right now (for shutdown)
_IDLE_LOCK = threading.Lock()
_MAX_IDLE = 2


def _acquire(scope: str) -> _Worker:
    """A warm worker that has only ever served `scope` (one memory), else a new one. Idle workers
    of another memory are killed: a worker is never reused across memories."""
    stale = []
    got = None
    with _IDLE_LOCK:
        while _IDLE:
            w = _IDLE.pop()
            if w.scope == scope and w.alive():
                got = w
                break
            stale.append(w)
        if got is None:
            stale.extend(w for w in _IDLE if w.scope != scope)
            _IDLE[:] = [w for w in _IDLE if w.scope == scope]
    for w in stale:
        w.kill()
    w = got or _Worker(scope)
    with _IDLE_LOCK:
        _LIVE.add(w)
    return w


def _release(w: _Worker) -> None:
    with _IDLE_LOCK:
        _LIVE.discard(w)
        if w.alive() and len(_IDLE) < _MAX_IDLE:
            _IDLE.append(w)
            return
    w.kill()


def _discard(w: _Worker) -> None:
    with _IDLE_LOCK:
        _LIVE.discard(w)
    w.kill()


def shutdown() -> None:
    """Kill every worker — idle and running (registered with atexit: none outlives the server)."""
    with _IDLE_LOCK:
        ws, _IDLE[:] = list(_IDLE) + list(_LIVE), []
        _LIVE.clear()
    for w in ws:
        w.kill()


atexit.register(shutdown)


# ── verbs run in a thread bounded by the wall deadline ────────────────────────────────────────
_ABANDONED = 0                 # verbs still running after their script hit the deadline
_AB_LOCK = threading.Lock()


def abandoned() -> int:
    with _AB_LOCK:
        return _ABANDONED


def _call_verb(dispatch: Callable[[str, Dict], Any], name: str, args: Dict, deadline: float):
    """dispatch(name, args) in a daemon thread, in the caller's context (the active memory is a
    ContextVar). Raises TimeoutError at the deadline; the verb is then ABANDONED — a Python thread
    cannot be killed — and counted until it finishes."""
    global _ABANDONED
    left = deadline - time.monotonic()
    if left <= 0:
        raise TimeoutError
    ctx = contextvars.copy_context()
    box: Dict[str, Any] = {}
    done = threading.Event()
    state = {"abandoned": False}

    def target():
        global _ABANDONED
        try:
            box["v"] = ctx.run(dispatch, name, args)
        except BaseException as exc:  # noqa: BLE001 — handed to the caller
            box["e"] = exc
        finally:
            with _AB_LOCK:
                done.set()
                if state["abandoned"]:
                    _ABANDONED -= 1

    threading.Thread(target=target, name=f"cg-verb-{name}", daemon=True).start()
    if not done.wait(left):
        with _AB_LOCK:
            if not done.is_set():
                state["abandoned"] = True
                _ABANDONED += 1
                raise TimeoutError
    if "e" in box:
        raise box["e"]
    return box["v"]


def _check_calls(calls: Any, names: set, lim: Dict, made: int) -> List:
    if not isinstance(calls, list):
        raise ValueError("malformed call list")
    out = []
    for c in calls:
        if (not isinstance(c, list) or len(c) != 3 or not isinstance(c[0], int)
                or not isinstance(c[1], str) or not isinstance(c[2], str)):
            raise ValueError("malformed call")
        out.append(c)
    if made + len(out) > lim["max_calls"]:
        raise OverflowError(f"too many cg calls (limit {lim['max_calls']})")
    return out


def _serve_call(c: List, names: set, dispatch: Callable[[str, Dict], Any], lim: Dict,
                cits: List[Dict], seen: set, deadline: Optional[float] = None):
    """Run one call. Its citations go into `cits` (a per-call list the caller merges ONLY when the
    result is really delivered). TimeoutError when the verb overruns `deadline`."""
    cid, name, args_text = c
    if name not in names:
        return [cid, False, f"cg.{name} is not a binding"]
    if len(args_text.encode("utf-8")) > lim["max_args_bytes"]:
        return [cid, False, f"cg.{name}: options larger than {lim['max_args_bytes']} bytes"]
    try:
        args = json.loads(args_text)
    except RecursionError:
        return [cid, False, f"cg.{name}: options nested too deeply"]
    except ValueError:
        return [cid, False, f"cg.{name}: options are not JSON"]
    if not isinstance(args, dict):
        return [cid, False, f"cg.{name}: pass one options object"]
    try:
        if deadline is None:
            res = dispatch(name, args)
        else:
            res = _call_verb(dispatch, name, args, deadline)
    except TimeoutError:
        raise
    except Exception as exc:  # noqa: BLE001 — a verb's failure is the script's to handle
        return [cid, False, f"cg.{name}: {type(exc).__name__}: {exc}"[:2000]]
    try:
        text = _cit.dumps(res)
    except (ValueError, RecursionError):
        return [cid, False, f"cg.{name}: the result could not be serialised"]
    if len(text.encode("utf-8")) > lim["max_payload_bytes"]:
        return [cid, False, f"cg.{name}: result larger than {lim['max_payload_bytes'] >> 20} MB — "
                            "narrow it (limit / top_k / columns)"]
    _cit.harvest(res, cits, seen)
    return [cid, True, text]


def _cap(text: Any, n: int) -> str:
    text = text if isinstance(text, str) else str(text)
    return text if len(text) <= n else text[:n] + f"… [{len(text) - n} more characters cut]"


def _finish(msg: Dict, lim: Dict) -> Dict:
    """The parent's view of a `done` message: everything in it is untrusted and capped HERE,
    whatever the worker (or a script forging its status) produced."""
    out: Dict[str, Any] = {"ok": msg.get("ok") is True}
    logs: List[str] = []
    total, dropped = 0, 0
    raw_logs = msg.get("logs") if isinstance(msg.get("logs"), list) else []
    for x in raw_logs:
        if not isinstance(x, str) or len(logs) >= lim["log_lines"] \
                or total + len(x) > lim["log_chars"]:
            dropped += 1
            continue
        logs.append(x)
        total += len(x)
    out["logs"] = logs
    reported = msg.get("logs_dropped")
    dropped += reported if isinstance(reported, int) and 0 <= reported < 10 ** 9 else 0
    if dropped:
        out["logs_dropped"] = dropped
    if out["ok"]:
        res_text = msg.get("result")
        if not isinstance(res_text, str):
            raise ValueError("protocol: result is not text")
        out["result_json"] = res_text
        if msg.get("returned_undefined") is True:
            out["warning"] = "the script returned nothing — end it with `return <value>`"
    else:
        err = msg.get("error") if isinstance(msg.get("error"), dict) else {}
        kind = err.get("kind") or "Error"
        e: Dict[str, Any] = {"kind": (kind if isinstance(kind, str) else str(kind))[:lim["max_kind_chars"]],
                             "message": _cap(err.get("message") or "", lim["max_error_chars"])}
        if isinstance(err.get("line"), int) and not isinstance(err.get("line"), bool):
            e["line"] = err["line"]
        out["error"] = e
    cpu = msg.get("js_cpu_s")
    out["js_cpu_s"] = cpu if isinstance(cpu, (int, float)) and not isinstance(cpu, bool) else None
    out["seatbelt"] = msg.get("seatbelt") is True
    return out


def run(code: str, dispatch: Callable[[str, Dict], Any], names: List[str],
        lim: Optional[Dict] = None, seed: int = 1, now_ms: Optional[int] = None,
        scope: str = "") -> Dict:
    """Run `code` (the body of an async function) and return the structured outcome. `scope`
    names the memory the script reads: a worker only ever serves one."""
    lim = dict(limits(), **(lim or {}))
    t0 = time.monotonic()
    deadline = t0 + lim["wall_s"]
    logs: List[str] = []
    out: Dict[str, Any] = {}
    if not isinstance(code, str) or not code.strip():
        return {"ok": False, "error": {"kind": "Error", "message": "no code"}, "logs": [],
                "calls": 0, "elapsed_ms": 0}
    if len(code) > lim["max_code_chars"]:
        return {"ok": False, "error": {"kind": "limit",
                                       "message": f"code longer than {lim['max_code_chars']} chars"},
                "logs": [], "calls": 0, "elapsed_ms": 0}
    why = available()
    if why:
        return {"ok": False, "error": {"kind": "unavailable", "message": why}, "logs": [],
                "calls": 0, "elapsed_ms": 0}
    if abandoned() >= lim["max_abandoned"]:
        return {"ok": False, "error": {"kind": "busy", "message":
                                       "an earlier script's cg call overran its time limit and is "
                                       "still finishing in the background — try again shortly"},
                "logs": [], "calls": 0, "elapsed_ms": 0}
    unconfined_ok = allow_unconfined()
    names_set = set(names)
    cits: List[Dict] = []
    seen: set = set()
    made, delivered = 0, 0
    used: set = set()
    job = {"op": "run", "code": code, "names": sorted(names_set), "seed": int(seed),
           "now_ms": int(now_ms if now_ms is not None else time.time() * 1000),
           "limits": {k: lim[k] for k in ("cpu_s", "wall_s", "memory_mb", "stack_kb",
                                           "log_lines", "log_chars", "max_calls")},
           "allow_unconfined": unconfined_ok}
    w = _acquire(scope)
    healthy = False
    try:
        try:
            w.send(job)
        except OSError:          # an idle worker that died since its last script: start afresh
            _discard(w)
            w = _acquire(scope)
            w.send(job)
        while True:
            msg = w.recv(deadline)
            op = msg.get("op")
            if op == "calls":
                calls = _check_calls(msg.get("calls"), names_set, lim, made)
                made += len(calls)
                results = []
                for c in calls:
                    if time.monotonic() > deadline:
                        raise TimeoutError
                    mine: List[Dict] = []
                    r = _serve_call(c, names_set, dispatch, lim, mine, seen, deadline=deadline)
                    if c[1] in names_set:
                        used.add(c[1])
                    if r[1]:
                        delivered += len(r[2])
                        if delivered > lim["max_total_payload_bytes"]:
                            r = [r[0], False, "total data read by the script exceeds "
                                              f"{lim['max_total_payload_bytes'] >> 20} MB"]
                            mine = []        # never delivered: not a citation
                    cits.extend(mine)
                    results.append(r)
                if time.monotonic() > deadline:
                    raise TimeoutError
                w.send({"op": "results", "results": results})
                continue
            if op != "done":
                raise ValueError("protocol: unexpected message")
            out = _finish(msg, lim)
            if not out["seatbelt"] and not unconfined_ok:
                # fail closed: an unconfined worker's output is not trusted and it is not reused
                out = {"ok": False, "seatbelt": False, "logs": [],
                       "error": {"kind": "unavailable", "message":
                                 "the script sandbox could not be confined (macOS Seatbelt was "
                                 "not applied), so run_script is refused rather than run "
                                 "unconfined"}}
                break
            healthy = True
            break
    except TimeoutError:
        out = {"ok": False, "error": {"kind": "limit", "message":
                                      f"wall-clock limit exceeded ({lim['wall_s']:g} s) — the "
                                      "script was stopped"}, "logs": logs}
    except OverflowError as exc:
        out = {"ok": False, "error": {"kind": "limit", "message": str(exc)}, "logs": logs}
    except (EOFError, ValueError, OSError) as exc:
        out = {"ok": False, "error": {"kind": "internal",
                                      "message": f"sandbox worker failed: {type(exc).__name__}"},
               "logs": logs}
    finally:
        if healthy:
            _release(w)
        else:
            _discard(w)
    out["calls"] = made
    out["elapsed_ms"] = int((time.monotonic() - t0) * 1000)
    out["_citations"] = cits
    out["_reads"] = sorted(used)
    return out
