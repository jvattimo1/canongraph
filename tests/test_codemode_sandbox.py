"""cg54 Code Mode — the sandbox itself (canongraph/codemode/sandbox.py + worker.py).

What must hold, whatever a script does: no filesystem, network, imports, timers or host objects;
CPU, wall, memory, stack, call-count and size limits that END the script (including the paths
QuickJS's interrupt handler never sees — regex backtracking); a fresh isolate per call; nothing but
JSON text crossing the boundary; deterministic randomness and clock. Fictional data only.
"""
import json
import subprocess
import sys
import tempfile
import time

import pytest

from canongraph.codemode import sandbox as SB

pytest.importorskip("quickjs")


def _echo(name, args):
    if name == "echo":
        return {"got": args, "doc_id": "memo-kestrel.md", "locator": "p. 2"}
    if name == "boom":
        raise ValueError("the verb failed")
    if name == "big":
        return {"blob": "x" * (5 * 1024 * 1024)}
    return {}


NAMES = ["echo", "boom", "big"]


def run(code, **lim):
    out = SB.run(code, _echo, NAMES, lim=lim or None)
    out.pop("_citations", None)
    return out


@pytest.fixture(autouse=True, scope="module")
def _shutdown_workers():
    yield
    SB.shutdown()


# ── it runs, and only the final value comes back ─────────────────────────────────────────────

def test_a_script_returns_its_value_as_json():
    out = run("const r = await cg.echo({n: 41}); return {n: r.got.n + 1}")
    assert out["ok"] and json.loads(out["result_json"]) == {"n": 42}
    assert out["calls"] == 1


def test_parallel_calls_are_served_in_one_round_trip():
    out = run("const rs = await Promise.all([1, 2, 3].map(i => cg.echo({i}))); "
              "return rs.map(r => r.got.i)")
    assert json.loads(out["result_json"]) == [1, 2, 3] and out["calls"] == 3


def test_a_verb_error_rejects_the_promise_and_can_be_caught():
    out = run("try { await cg.boom({}) } catch (e) { return 'caught: ' + e.message }")
    assert json.loads(out["result_json"]) == "caught: cg.boom: ValueError: the verb failed"
    out = run("return await cg.boom({})")
    assert not out["ok"] and "the verb failed" in out["error"]["message"]
    assert "line" not in out["error"]         # the prelude's line would only mislead


def test_errors_carry_the_script_line():
    out = run("const a = 1;\nconst b = 2;\nthrow new Error('bad total')")
    assert out["error"] == {"kind": "Error", "message": "bad total", "line": 3}
    out = run("const a = 1;\nlet x = ;")
    assert out["error"]["kind"] == "SyntaxError" and out["error"]["line"] == 2


def test_options_must_be_one_json_object():
    assert "one options object" in run("return await cg.echo(5)")["error"]["message"]
    assert "plain JSON" in run("return await cg.echo({n: 1n})")["error"]["message"]


def test_returning_nothing_is_flagged():
    out = run("await cg.echo({})")
    assert out["ok"] and out["result_json"] == "null" and "return" in out["warning"]


def test_logs_are_captured_and_capped():
    out = run("for (let i = 0; i < 80; i++) console.log('row', i); return 1")
    assert out["logs"][:2] == ["row 0", "row 1"] and len(out["logs"]) == 50
    assert out["logs_dropped"] == 30


# ── no escape ────────────────────────────────────────────────────────────────────────────────

def test_no_filesystem_network_process_or_timer_globals():
    out = run("return [typeof require, typeof process, typeof std, typeof os, typeof fetch, "
              "typeof XMLHttpRequest, typeof setTimeout, typeof setInterval, typeof Deno, "
              "typeof Bun, typeof WebAssembly, typeof __python__]")
    assert set(json.loads(out["result_json"])) == {"undefined"}


def test_dynamic_import_cannot_load_a_module():
    for mod in ("os", "std", "fs", "./worker.py", "/etc/hosts"):
        out = run(f"return await import({json.dumps(mod)})")
        assert not out["ok"] and "could not load module" in out["error"]["message"], mod


def test_static_import_is_a_syntax_error():
    out = run("import fs from 'fs';\nreturn 1")
    assert not out["ok"] and out["error"]["kind"] == "SyntaxError"


def test_only_known_globals_exist():
    """Every global is a standard ECMAScript built-in or one of ours — nothing from the host."""
    out = run("return Object.getOwnPropertyNames(globalThis)")
    names = set(json.loads(out["result_json"]))
    ours = {"cg", "console", "TODAY", "__cg_take", "__cg_deliver", "__cg_finish", "__cg_status"}
    standard = {
        "Object", "Function", "Array", "Number", "parseFloat", "parseInt", "Infinity", "NaN",
        "undefined", "decodeURI", "decodeURIComponent", "encodeURI", "encodeURIComponent",
        "escape", "unescape", "isFinite", "isNaN", "Boolean", "String", "Symbol", "Date",
        "Promise", "RegExp", "Error", "EvalError", "RangeError", "ReferenceError", "SyntaxError",
        "TypeError", "URIError", "InternalError", "AggregateError", "JSON", "Math", "Reflect",
        "Proxy", "Map", "Set", "WeakMap", "WeakSet", "WeakRef", "FinalizationRegistry",
        "ArrayBuffer", "SharedArrayBuffer", "DataView", "Atomics", "Int8Array", "Uint8Array",
        "Uint8ClampedArray", "Int16Array", "Uint16Array", "Int32Array", "Uint32Array",
        "BigInt64Array", "BigUint64Array", "Float32Array", "Float64Array", "BigInt", "eval",
        "globalThis", "Operators", "BigFloat", "BigDecimal", "BigFloatEnv"}
    assert names - standard - ours == set(), names - standard - ours
    assert ours <= names


def test_cg_and_the_internal_hooks_cannot_be_replaced():
    out = run("cg.echo = () => 1; globalThis.cg = {}; "
              "try { globalThis.__cg_take = () => '[]' } catch (e) {} "
              "return [Object.isFrozen(cg), typeof cg.echo, __cg_take.toString().includes('stringify')]")
    assert json.loads(out["result_json"]) == [True, "function", True]


def test_each_call_gets_a_fresh_isolate():
    assert run("Object.prototype.leak = 'x'; globalThis.kept = 7; return 1")["ok"]
    out = run("return [({}).leak === undefined, typeof kept]")
    assert json.loads(out["result_json"]) == [True, "undefined"]


def test_a_binding_name_outside_the_registry_is_refused():
    lim = SB.limits()
    assert SB._serve_call([1, "write_everything", "{}"], set(NAMES), _echo, lim, [], set()) == [
        1, False, "cg.write_everything is not a binding"]
    with pytest.raises(ValueError):
        SB._check_calls([[1, "echo"]], set(NAMES), lim, 0)
    with pytest.raises(ValueError):
        SB._check_calls("[]", set(NAMES), lim, 0)


def test_the_worker_holds_no_secrets_in_its_environment(monkeypatch):
    monkeypatch.setenv("CG_AUTH_TOKEN", "fictional-secret-token")
    monkeypatch.setenv("CANONGRAPH_HOME", "/nonexistent/fictional-home")
    env = SB._worker_env()
    assert "CG_AUTH_TOKEN" not in env and "CANONGRAPH_HOME" not in env


# ── limits end the script ────────────────────────────────────────────────────────────────────

def test_cpu_limit_stops_an_infinite_loop():
    t = time.monotonic()
    out = run("while (true) {}", cpu_s=1.0, wall_s=20)
    assert not out["ok"] and out["error"]["kind"] == "limit" and "CPU" in out["error"]["message"]
    assert time.monotonic() - t < 10


def test_cpu_budget_is_cumulative_across_awaits():
    out = run("for (let k = 0; k < 50; k++) { await cg.echo({}); "
              "const t = Date.now(); let i = 0; while (i < 3e6) i++; } return 1",
              cpu_s=0.5, wall_s=20)
    assert not out["ok"] and out["error"]["kind"] == "limit"


def test_wall_deadline_kills_catastrophic_regex():
    """QuickJS's regex engine never consults the interrupt handler: only the kill bounds it."""
    t = time.monotonic()
    out = run("return /(a+)+$/.test('a'.repeat(40) + 'b')", wall_s=2)
    assert not out["ok"] and "wall-clock" in out["error"]["message"]
    assert time.monotonic() - t < 8
    assert run("return 2 + 2")["result_json"] == "4"      # a fresh worker serves the next call


def test_memory_limit():
    out = run("const a = []; while (true) a.push('x'.repeat(1e6))", memory_mb=32)
    assert not out["ok"] and out["error"]["kind"] == "limit" and "memory" in out["error"]["message"]


def test_stack_limit():
    out = run("function f() { return f() } return f()")
    assert not out["ok"] and "stack" in out["error"]["message"]


def test_call_count_limit():
    out = run("for (let i = 0; i < 30; i++) await cg.echo({i}); return 1", max_calls=10)
    assert not out["ok"] and "too many cg calls" in out["error"]["message"]


def test_a_huge_verb_result_is_refused_not_delivered():
    out = run("try { await cg.big({}) } catch (e) { return e.message }")
    assert "larger than 4 MB" in json.loads(out["result_json"])


def test_a_promise_that_never_resolves_ends_the_script():
    out = run("await new Promise(() => {}); return 1")
    assert not out["ok"] and "never finish" in out["error"]["message"]


def test_code_size_and_empty_code():
    assert not run("")["ok"]
    assert "longer than" in run("return 1;" + " " * 200_000)["error"]["message"]


# ── deterministic ────────────────────────────────────────────────────────────────────────────

def test_random_and_clock_are_deterministic():
    a = SB.run("return [Math.random(), Math.random(), Date.now(), new Date().getTime(), TODAY]",
               _echo, NAMES, now_ms=1767225600000)
    b = SB.run("return [Math.random(), Math.random(), Date.now(), new Date().getTime(), TODAY]",
               _echo, NAMES, now_ms=1767225600000)
    va = json.loads(a["result_json"])
    assert va == json.loads(b["result_json"])
    assert va[2] == va[3] == 1767225600000 and va[4] == "2026-01-01"
    out = run("return new Date('2025-03-31').getUTCMonth()")
    assert out["result_json"] == "2"


# ── citations ────────────────────────────────────────────────────────────────────────────────

def test_citations_are_harvested_from_what_the_script_read():
    out = SB.run("const r = await cg.echo({}); return r.doc_id", _echo, NAMES)
    assert out["_citations"] == [{"doc_id": "memo-kestrel.md", "locator": "p. 2"}]


@pytest.mark.skipif(sys.platform != "darwin", reason="macOS Seatbelt")
def test_the_worker_process_is_confined_by_seatbelt():
    """Defence in depth below the JS boundary: even native code in the worker (a QuickJS memory
    bug) could not open a file, connect, or run a program."""
    assert SB.run("return 1", _echo, NAMES)["seatbelt"] is True
    code = ("from canongraph.codemode import worker; import socket, subprocess\n"
            "assert worker.seatbelt()\n"
            "res = []\n"
            "for f in (lambda: open('/etc/hosts').read(), "
            "lambda: open('fictional-out.txt', 'w'), "
            "lambda: socket.socket().connect(('127.0.0.1', 9)), "
            "lambda: subprocess.run(['/bin/echo'])):\n"
            "    try:\n        f(); res.append('open')\n"
            "    except Exception as e:\n        res.append(type(e).__name__)\n"
            "print(res)\n")
    r = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, timeout=60,
                       env=SB._worker_env(), cwd=tempfile.mkdtemp())
    assert r.returncode == 0, r.stderr
    assert "open" not in r.stdout and r.stdout.count("PermissionError") == 4, r.stdout


def test_a_dead_idle_worker_is_replaced():
    assert run("return 1")["ok"]
    with SB._IDLE_LOCK:
        for w in SB._IDLE:
            w.proc.kill()
            w.proc.wait()
    assert run("return 2")["result_json"] == "2"
