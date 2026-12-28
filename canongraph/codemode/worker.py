"""The Code Mode worker: runs ONE script at a time in a fresh QuickJS isolate (child process).

Started by `sandbox.py` (`python -m canongraph.codemode.worker`, or `cg-sidecar jsbox` when
frozen). Speaks JSON lines on stdin/stdout and nothing else:

    parent -> worker  {"op": "run", "code", "names", "now_ms", "seed", "limits", "allow_unconfined"}
    worker -> parent  {"op": "calls", "calls": [[id, name, args_json], ...]}
    parent -> worker  {"op": "results", "results": [[id, ok, payload_json | error_text], ...]}
    worker -> parent  {"op": "done", "ok", "result" | "error", "logs", "logs_dropped", "js_cpu_s"}

THE BOUNDARY. No Python callable or object is ever put into the JS context. `cg.<name>()` is a JS
stub that queues `[id, name, JSON]` and returns a Promise; when the JS job queue is empty the
worker reads the queue as a STRING, the parent runs the verbs, and the results go back in as a
STRING that JS parses. (The quickjs binding also refuses Python callables while a time limit is
set — so this is the only design that has both.)

LIMITS. The JS heap and stack are capped by QuickJS; JS CPU time is a cumulative budget across
every segment the script runs (the interrupt handler, measured with process CPU time — the only
other thread, the parent-death watchdog, sleeps). Regex backtracking and BigInt maths in this QuickJS do NOT check the interrupt —
the parent's wall deadline kills this process, which is why the engine lives here and not in the
sidecar. If the parent itself dies, a watchdog thread exits this process, and RLIMIT_CPU (armed per
script) ends it even if nothing else does.

Deliberately imports nothing from canongraph: the frozen sidecar dispatches here before any heavy
import.
"""
from __future__ import annotations

import json
import os
import re
import sys
import threading
import time

try:            # imported HERE: after the Seatbelt closes the filesystem nothing can be imported
    import resource
except ImportError:  # pragma: no cover — not on Windows
    resource = None

# The prelude runs before the script, in the same fresh isolate. It captures the built-ins it
# relies on (a script may overwrite JSON / Array.prototype — that only breaks itself), defines
# the internal hooks as non-writable, non-configurable globals, and installs `cg`, `console`,
# a seeded Math.random and a frozen clock.
PRELUDE = r"""
(function () {
  "use strict";
  const G = globalThis;
  const stringify = JSON.stringify, parse = JSON.parse, isArray = Array.isArray;
  const NAMES = parse(G.__cg_names_in);
  const CFG = parse(G.__cg_cfg_in);
  delete G.__cg_names_in; delete G.__cg_cfg_in;
  // QuickJS's own real-time clock (a non-standard global): the clock is frozen, so it goes too
  delete G.__date_clock;
  const queue = [];
  const pending = Object.create(null);   // not a Map: a script may rewrite Map.prototype
  let waiting = 0;
  let seq = 0;
  const logs = [];
  let logChars = 0, logDropped = 0;
  const state = { done: false, ok: false, result: null, error: null, undef: false };

  function show(v) {
    if (typeof v === "string") return v;
    try { const s = stringify(v); return s === undefined ? String(v) : s; } catch (e) { return String(v); }
  }
  function logger(prefix) {
    return function (...a) {
      let line = prefix;
      for (let i = 0; i < a.length; i++) line += (i ? " " : "") + show(a[i]);
      line = "" + line;                  // a primitive string, whatever a script overrode
      if (logs.length >= CFG.log_lines || logChars + line.length > CFG.log_chars) { logDropped++; return; }
      logs[logs.length] = line; logChars += line.length;
    };
  }
  function def(name, value) {
    Object.defineProperty(G, name, { value: value, writable: false, configurable: false, enumerable: false });
  }
  function reject(e) { e.__cg_binding = true; return Promise.reject(e); }
  function call(name, args) {
    if (args === undefined) args = {};
    if (args === null || typeof args !== "object" || isArray(args)) {
      return reject(new TypeError("cg." + name + ": pass one options object, e.g. cg." + name + "({...})"));
    }
    let s;
    try { s = stringify(args); } catch (e) {
      return reject(new TypeError("cg." + name + ": options must be plain JSON (" + e.message + ")"));
    }
    if (seq >= CFG.max_calls) {
      return reject(new Error("too many cg calls (limit " + CFG.max_calls + ") — aggregate with fewer, broader calls"));
    }
    const id = ++seq;
    queue[queue.length] = [id, name, s];
    return new Promise(function (res, rej) { pending[id] = [res, rej]; waiting++; });
  }
  // A table result ({columns, rows[{values}]}) keeps `values` as the plain list it is, and each
  // list also answers to its column names (`row.values.monthly_fee`). The names are not
  // enumerable: a returned row is the same JSON as before, so nothing costs more tokens and a
  // script that indexes by position still works. A name the list already has (`length`, `map`,
  // an index) is left alone.
  const defProp = Object.defineProperty;
  function named(v) {
    try {
      if (v && typeof v === "object" && isArray(v.columns) && isArray(v.rows)) {
        const cols = [];
        for (let i = 0; i < v.columns.length; i++) {
          const c = v.columns[i];
          cols[i] = typeof c === "string" ? c : (c && typeof c.name === "string" ? c.name : null);
        }
        for (let j = 0; j < v.rows.length; j++) {
          const vals = v.rows[j] && v.rows[j].values;
          if (!isArray(vals)) continue;
          for (let i = 0; i < cols.length && i < vals.length; i++) {
            const n = cols[i];
            if (n === null || n in vals) continue;
            defProp(vals, n, { value: vals[i], enumerable: false, writable: false, configurable: false });
          }
        }
      }
    } catch (e) { /* the result is still usable by position */ }
    return v;
  }
  const cg = {};
  for (const n of NAMES) cg[n] = function (args) { return call(n, args); };
  Object.freeze(cg);

  // deterministic: a seeded PRNG (mulberry32) and a clock frozen at the call's start
  let seed = CFG.seed >>> 0;
  Math.random = function () {
    seed = (seed + 0x6D2B79F5) >>> 0;
    let t = seed;
    t = Math.imul(t ^ (t >>> 15), t | 1);
    t ^= t + Math.imul(t ^ (t >>> 7), t | 61);
    return ((t ^ (t >>> 14)) >>> 0) / 4294967296;
  };
  const RealDate = Date, NOW = CFG.now_ms;
  function FrozenDate(...a) {
    if (!new.target) return new RealDate(NOW).toString();
    return a.length === 0 ? new RealDate(NOW) : new RealDate(...a);
  }
  FrozenDate.prototype = RealDate.prototype;
  // `new (new Date().constructor)()` must not reach the real clock either
  Object.defineProperty(RealDate.prototype, "constructor", { value: FrozenDate, writable: false,
                                                             configurable: false, enumerable: false });
  FrozenDate.now = function () { return NOW; };
  FrozenDate.parse = RealDate.parse;
  FrozenDate.UTC = RealDate.UTC;
  G.Date = FrozenDate;

  def("cg", cg);
  def("console", Object.freeze({ log: logger(""), info: logger(""), debug: logger(""),
                                 warn: logger("warn: "), error: logger("error: ") }));
  def("TODAY", new RealDate(NOW).toISOString().slice(0, 10));
  def("__cg_take", function () { const s = stringify(queue); queue.length = 0; return s; });
  def("__cg_deliver", function (text) {
    const rows = parse(text);
    for (let i = 0; i < rows.length; i++) {
      const row = rows[i];
      const p = pending[row[0]];
      if (!p) continue;
      delete pending[row[0]]; waiting--;
      if (row[1]) p[0](named(parse(row[2])));
      else { const e = new Error(row[2]); e.__cg_binding = true; p[1](e); }
    }
  });
  def("__cg_finish", function (ok, v) {
    state.done = true;
    if (ok) {
      state.undef = (v === undefined);
      try {
        const s = stringify(v === undefined ? null : v);
        state.ok = true; state.result = (s === undefined ? "null" : s);
      } catch (e) {
        state.error = { name: "TypeError", message: "the returned value is not JSON (" + e.message + ")", stack: "" };
      }
    } else {
      const e = v;
      // a binding's error was made by the prelude: its stack points there, not at the script
      state.error = { name: (e && e.name) ? String(e.name) : "Error",
                      message: (e && e.message !== undefined) ? String(e.message) : String(e),
                      stack: (e && e.stack && !e.__cg_binding) ? String(e.stack) : "" };
    }
  });
  // The status is serialised by hand: JSON.stringify of an OBJECT consults toJSON, which a script
  // can define on Object.prototype / Array.prototype to forge it. Primitives never consult it, so
  // only strings, numbers and booleans this prelude made itself go through stringify.
  function str(v) { return v === null || v === undefined ? "null" : stringify("" + v); }
  def("__cg_status", function () {
    let L = "[";
    for (let i = 0; i < logs.length; i++) L += (i ? "," : "") + str(logs[i]);
    L += "]";
    const e = state.error;
    const E = e === null ? "null" : '{"name":' + str(e.name) + ',"message":' + str(e.message) +
                                    ',"stack":' + str(e.stack) + "}";
    return '{"done":' + (state.done ? "true" : "false") + ',"ok":' + (state.ok ? "true" : "false") +
           ',"result":' + (state.result === null ? "null" : str(state.result)) + ',"error":' + E +
           ',"undef":' + (state.undef ? "true" : "false") + ',"waiting":' + (waiting | 0) +
           ',"logs":' + L + ',"logs_dropped":' + (logDropped | 0) + "}";
  });
})();
"""

# The script is the body of an async function, so `await` and `return` work at top level. Its
# first line is line 2 of this wrapper — LINE_OFFSET maps engine line numbers back to the script.
WRAP_HEAD = "(async function __cg_script() {\n"
WRAP_TAIL = "\n})().then(function (v) { __cg_finish(true, v); }, function (e) { __cg_finish(false, e); });"
LINE_OFFSET = 1

_LINE_RE = re.compile(r"<input>:(\d+)")


def _send(out, msg) -> None:
    out.write((json.dumps(msg, separators=(",", ":")) + "\n").encode("utf-8"))
    out.flush()


def _recv(inp):
    line = inp.readline()
    if not line:
        raise EOFError
    return json.loads(line)


class _Budget:
    """Cumulative JS CPU budget across segments (process CPU time; this process is single-threaded)."""

    def __init__(self, ctx, seconds: float):
        self.ctx, self.left = ctx, float(seconds)

    def run(self, fn):
        if self.left <= 0:
            raise _Limit("cpu")
        self.ctx.set_time_limit(max(self.left, 0.001))
        t0 = time.process_time()
        try:
            return fn()
        finally:
            self.left -= time.process_time() - t0


class _Limit(Exception):
    pass


def _classify(exc: Exception, budget: _Budget, limits) -> dict:
    text = str(exc)
    first = text.strip().splitlines()[0] if text.strip() else type(exc).__name__
    if "interrupted" in first or budget.left <= 0:
        return {"kind": "limit", "message": f"CPU time limit exceeded ({limits['cpu_s']} s of "
                                            "JavaScript) — compute less, or move work into a query"}
    if "out of memory" in first:
        return {"kind": "limit", "message": f"memory limit exceeded ({limits['memory_mb']} MB)"}
    if "stack overflow" in first.lower() or "call stack" in first.lower():
        return {"kind": "limit", "message": "stack overflow (recursion too deep)"}
    name, _, msg = first.partition(": ")
    m = _LINE_RE.search(text)
    err = {"kind": name if msg else "Error", "message": msg or first}
    if m:
        err["line"] = int(m.group(1)) - LINE_OFFSET
    return err


def _script_error(e: dict, limits) -> dict:
    msg = e.get("message") or ""
    if e.get("name") == "InternalError" and msg == "out of memory":
        return {"kind": "limit", "message": f"memory limit exceeded ({limits['memory_mb']} MB)"}
    if e.get("name") == "InternalError" and msg == "stack overflow":
        return {"kind": "limit", "message": "stack overflow (recursion too deep)"}
    out = {"kind": e.get("name") or "Error", "message": msg}
    m = _LINE_RE.search(e.get("stack") or "")
    if m:
        out["line"] = int(m.group(1)) - LINE_OFFSET
    return out


def _arm_cpu_rlimit(limits) -> None:
    """Kernel backstop (RLIMIT_CPU): this process may burn at most what one script can legitimately
    use from here — its JS CPU budget plus its wall budget plus a margin — before SIGXCPU ends it.
    It bounds a worker nothing else stops (its parent gone, the watchdog starved): the regex and
    BigInt loops QuickJS never interrupts included. Re-armed per script, relative to now."""
    if resource is None:
        return
    try:
        used = resource.getrusage(resource.RUSAGE_SELF)
        used_s = used.ru_utime + used.ru_stime
        budget = float(limits.get("cpu_s", 5)) + float(limits.get("wall_s", 30)) + CPU_MARGIN_S
        _soft, hard = resource.getrlimit(resource.RLIMIT_CPU)
        soft = int(used_s + budget) + 1
        if hard != resource.RLIM_INFINITY and soft > hard:
            soft = hard
        resource.setrlimit(resource.RLIMIT_CPU, (soft, hard))
    except Exception:  # noqa: BLE001 — not available here: the watchdog and the parent's kill hold
        pass


CPU_MARGIN_S = 2.0
_UNCONFINED = ("the script sandbox could not be confined (macOS Seatbelt was not applied), so "
               "run_script is refused rather than run unconfined")


def run_one(job: dict, inp, out) -> None:
    import quickjs
    limits = job["limits"]
    if not SEATBELT and not job.get("allow_unconfined"):
        _send(out, {"op": "done", "ok": False, "seatbelt": False, "js_cpu_s": 0, "logs": [],
                    "logs_dropped": 0, "error": {"kind": "unavailable", "message": _UNCONFINED}})
        return
    _arm_cpu_rlimit(limits)
    ctx = quickjs.Context()
    ctx.set_memory_limit(int(limits["memory_mb"]) << 20)
    ctx.set_max_stack_size(int(limits["stack_kb"]) << 10)
    budget = _Budget(ctx, limits["cpu_s"])
    calls_made = 0

    def done(payload):
        payload["op"] = "done"
        payload["js_cpu_s"] = round(limits["cpu_s"] - budget.left, 4)
        payload["seatbelt"] = SEATBELT
        _send(out, payload)

    try:
        ctx.set("__cg_names_in", json.dumps(list(job["names"])))
        ctx.set("__cg_cfg_in", json.dumps({
            "now_ms": int(job["now_ms"]), "seed": int(job.get("seed", 1)),
            "log_lines": int(limits["log_lines"]), "log_chars": int(limits["log_chars"]),
            "max_calls": int(limits["max_calls"])}))
        budget.run(lambda: ctx.eval(PRELUDE))
    except Exception as exc:  # noqa: BLE001 — the prelude itself failing is an engine problem
        done({"ok": False, "error": {"kind": "internal", "message": f"sandbox setup failed: {exc}"},
              "logs": [], "logs_dropped": 0})
        return
    deliver = ctx.get("__cg_deliver")
    status = None
    try:
        budget.run(lambda: ctx.eval(WRAP_HEAD + job["code"] + WRAP_TAIL))
        while True:
            def drain():
                while ctx.execute_pending_job():
                    pass
            budget.run(drain)
            raw = budget.run(lambda: ctx.eval("__cg_status()"))
            status = json.loads(raw) if isinstance(raw, str) else None
            if status is None:
                raise RuntimeError("sandbox status unreadable")
            if status["done"]:
                break
            raw = budget.run(lambda: ctx.eval("__cg_take()"))
            calls = json.loads(raw) if isinstance(raw, str) else None
            if not isinstance(calls, list):
                raise RuntimeError("sandbox call queue unreadable")
            if not calls:
                done({"ok": False, "error": {
                    "kind": "Error",
                    "message": "the script is waiting on something that can never finish (a "
                               "promise that is never resolved?). Await cg.* calls; no timers "
                               "exist."},
                      "logs": status.get("logs") or [], "logs_dropped": status.get("logs_dropped", 0)})
                return
            calls_made += len(calls)
            _send(out, {"op": "calls", "calls": calls})
            reply = _recv(inp)
            if reply.get("op") != "results":
                raise RuntimeError("protocol: expected results")
            text = json.dumps(reply["results"])
            budget.run(lambda: deliver(text))
    except EOFError:
        raise
    except Exception as exc:  # noqa: BLE001 — every engine failure is reported, never raised
        logs, dropped = [], 0
        try:
            st = json.loads(ctx.eval("__cg_status()"))
            logs, dropped = st.get("logs") or [], st.get("logs_dropped", 0)
        except Exception:  # noqa: BLE001 — after OOM / interrupt the context may be unusable
            pass
        done({"ok": False, "error": _classify(exc, budget, limits), "logs": logs,
              "logs_dropped": dropped})
        return
    payload = {"logs": status.get("logs") or [], "logs_dropped": status.get("logs_dropped", 0)}
    if status["ok"]:
        payload.update(ok=True, result=status["result"], returned_undefined=status["undef"])
    else:
        payload.update(ok=False, error=_script_error(status["error"] or {}, limits))
    done(payload)


# macOS Seatbelt profile for the worker AFTER start-up: nothing may be opened, connected, executed
# or looked up. Already-open descriptors (the stdin/stdout pipes) keep working. Defence in depth
# against a QuickJS memory-safety bug (this QuickJS is from 2021): even native code running in this
# process could not read a memory, reach the network or start a program.
_SEATBELT_PROFILE = b"(version 1)(deny default)(allow signal (target self))(allow sysctl-read)"


def seatbelt() -> bool:
    """Confine this process (macOS). True when the profile is in force. Call it only after every
    import the worker needs: afterwards no file can be opened, so no module can be imported.
    False means NOT confined, and the worker then refuses scripts (fails closed) unless the job
    explicitly allows an unconfined run (CG_CODEMODE_ALLOW_UNCONFINED=1 in the server).
    CG_CODEMODE_SEATBELT=0 simulates a failure (tests)."""
    if sys.platform != "darwin" or os.getenv("CG_CODEMODE_SEATBELT") == "0":
        return False
    try:
        import ctypes
        lib = ctypes.CDLL("/usr/lib/libsandbox.1.dylib")
        lib.sandbox_init.argtypes = [ctypes.c_char_p, ctypes.c_uint64,
                                     ctypes.POINTER(ctypes.c_char_p)]
        err = ctypes.c_char_p()
        return lib.sandbox_init(_SEATBELT_PROFILE, 0, ctypes.byref(err)) == 0
    except Exception:  # noqa: BLE001 — not available: the other layers still hold
        return False


SEATBELT = False
WATCH_INTERVAL_S = 0.25


def _watch_parent(ppid: int) -> None:
    """Parent-death watchdog: when the server dies (SIGKILL, a crash, SIGTERM with no cleanup) this
    process is re-parented, and it exits at once — even mid-script. A worker blocked reading its
    pipe sees EOF anyway; this covers the one that never reads again (a runaway regex: QuickJS
    releases the GIL while it runs, so this thread keeps ticking)."""
    while True:
        time.sleep(WATCH_INTERVAL_S)
        if os.getppid() != ppid:
            os._exit(0)


def main() -> int:
    global SEATBELT
    import quickjs  # noqa: F401 — loaded BEFORE the seatbelt closes the filesystem
    ppid = os.getppid()
    if ppid == 1:          # already orphaned before it began
        return 0
    threading.Thread(target=_watch_parent, args=(ppid,), name="cg-jsbox-watchdog",
                     daemon=True).start()
    # stdout carries the protocol only: anything else printing goes to stderr
    out = os.fdopen(os.dup(1), "wb")
    sys.stdout = sys.stderr
    inp = os.fdopen(os.dup(0), "rb")
    SEATBELT = seatbelt()
    while True:
        try:
            job = _recv(inp)
        except (EOFError, ValueError):
            return 0
        if job.get("op") != "run":
            continue
        try:
            run_one(job, inp, out)
        except EOFError:
            return 0


if __name__ == "__main__":
    sys.exit(main())
