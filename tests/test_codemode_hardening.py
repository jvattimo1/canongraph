"""cg54 Code Mode — the review's fix round (.superpowers/sdd/codemode-review.md).

I1 a runaway worker never outlives its server; I2 every byte the worker sends back is capped in
the parent; I3 every binding's citing rows become citations; I4 the release gates speak the lean
surface; I5 one slow verb cannot hold a script past its wall deadline, and run_script never blocks
the MCP event loop. Plus the review's minors. Fictional data only.
"""
import asyncio
import contextvars
import json
import os
import re
import signal
import subprocess
import sys
import tempfile
import textwrap
import threading
import time

import pytest

pytest.importorskip("quickjs")

from canongraph.codemode import citations as CIT  # noqa: E402
from canongraph.codemode import sandbox as SB  # noqa: E402
from tests.test_codemode_bindings import mem  # noqa: E402,F401  (fixture)

@pytest.fixture(autouse=True)
def _prose_relations_let_through(monkeypatch):
    """cg104 holds every relation the local model reads in prose (measured precision 0.29). These
    tests are about what happens to one that IS let through, so they turn the hold off; the hold
    itself is tested in tests/test_relcues.py."""
    monkeypatch.setenv("CG_TAGGER_RELATIONS", "auto")


REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
REGEX_BOMB = "return /(a+)+$/.test('a'.repeat(40) + 'b')"


def _echo(name, args):
    if name == "echo":
        return {"got": args, "doc_id": "memo-kestrel.md", "locator": "p. 2"}
    return {}


def run(code, **lim):
    out = SB.run(code, _echo, ["echo"], lim=lim or None)
    out.pop("_citations", None)
    return out


@pytest.fixture(autouse=True)
def _shutdown_workers():
    yield
    SB.shutdown()


def _alive(pid):
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    # a zombie still answers kill(0): ask ps for its state
    st = subprocess.run(["ps", "-o", "stat=", "-p", str(pid)], capture_output=True, text=True)
    return bool(st.stdout.strip()) and not st.stdout.strip().startswith("Z")


def _wait_dead(pid, seconds):
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        if not _alive(pid):
            return True
        time.sleep(0.1)
    return False


def _children(pid):
    r = subprocess.run(["pgrep", "-P", str(pid)], capture_output=True, text=True)
    return [int(x) for x in r.stdout.split()]


# ── I1: a runaway worker never outlives its server ───────────────────────────────────────────

def test_an_orphaned_worker_running_a_regex_bomb_exits_when_its_server_is_killed():
    """The server is SIGKILLed mid-regex (nothing in it runs): the worker notices its parent is
    gone and exits, instead of spinning a core until reboot."""
    code = textwrap.dedent(f"""
        import sys, threading, time
        sys.path.insert(0, {REPO!r})
        from canongraph.codemode import sandbox as SB
        threading.Thread(target=lambda: SB.run({REGEX_BOMB!r}, lambda n, a: {{}}, [],
                                               lim={{"wall_s": 600}}), daemon=True).start()
        print("ready", flush=True)
        time.sleep(600)
    """)
    srv = subprocess.Popen([sys.executable, "-c", code], stdout=subprocess.PIPE, text=True)
    try:
        assert srv.stdout.readline().strip() == "ready"
        workers = []
        for _ in range(100):
            workers = _children(srv.pid)
            if workers:
                break
            time.sleep(0.1)
        assert workers, "no worker started"
        time.sleep(1.0)                      # the worker is now deep in the regex
        assert all(_alive(w) for w in workers)
        srv.kill()
        srv.wait()
        assert all(_wait_dead(w, 10) for w in workers), "the worker outlived its server"
    finally:
        srv.kill()
        for w in _children(srv.pid):
            os.kill(w, signal.SIGKILL)


def test_the_worker_arms_a_cpu_rlimit_so_even_a_lost_worker_is_bounded():
    """Below the watchdog: the kernel ends a worker that burns more CPU than any script may
    (cpu + wall budget + margin), even when nothing kills it and its parent is still alive."""
    p = subprocess.Popen(SB.worker_argv(), stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                         stderr=subprocess.DEVNULL, env=SB._worker_env(),
                         cwd=tempfile.mkdtemp())
    try:
        lim = SB.limits()
        lim.update(cpu_s=1, wall_s=1)
        job = {"op": "run", "code": REGEX_BOMB, "names": [], "now_ms": 0, "seed": 1,
               "limits": {k: lim[k] for k in ("cpu_s", "wall_s", "memory_mb", "stack_kb",
                                               "log_lines", "log_chars", "max_calls")},
               "allow_unconfined": True}
        p.stdin.write((json.dumps(job) + "\n").encode())
        p.stdin.flush()                      # stdin stays open: no EOF, no kill from us
        rc = p.wait(timeout=30)
        assert rc == -signal.SIGXCPU, rc
    finally:
        p.kill()


def test_shutdown_also_kills_a_worker_that_is_running_a_script():
    """At server exit (atexit) every worker goes, the in-flight ones included."""
    box = {}
    t = threading.Thread(target=lambda: box.setdefault("out", run(REGEX_BOMB, wall_s=120)))
    t.start()
    time.sleep(1.5)
    t0 = time.monotonic()
    SB.shutdown()
    t.join(15)
    assert not t.is_alive() and time.monotonic() - t0 < 10
    assert box["out"]["ok"] is False


def test_shutdown_is_registered_to_run_at_exit():
    code = (f"import sys; sys.path.insert(0, {REPO!r})\n"
            "import atexit\nregistered = []\n"
            "orig = atexit.register\n"
            "atexit.register = lambda f, *a, **k: (registered.append(f), orig(f, *a, **k))[1]\n"
            "from canongraph.codemode import sandbox as SB\n"
            "print(SB.shutdown in registered)\n")
    r = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, timeout=60)
    assert r.stdout.strip() == "True", r.stderr


# ── I2: every byte the worker sends back is capped in the parent ─────────────────────────────

def test_a_huge_thrown_error_is_capped():
    out = run("throw new Error('x'.repeat(8000000))")
    assert not out["ok"] and len(out["error"]["message"]) <= 2100
    out = run("const e = new Error('m'); e.name = 'K'.repeat(100000); throw e")
    assert len(out["error"]["kind"]) <= 64


def test_a_forged_status_cannot_lift_the_log_cap():
    """`Object.prototype.toJSON` cannot forge the worker's status: it is serialised by the
    prelude's own code, and the parent caps the logs' total size whatever arrives."""
    out = run("""
        let n = 0;
        Object.prototype.toJSON = function () {
          if (n++ === 0) return {done: true, ok: true, result: "1", error: null, undef: false,
                                 waiting: 0, logs_dropped: 0,
                                 logs: Array.from({length: 50}, () => "y".repeat(4000))};
          return this;
        };
        console.log("real line");
        return 7""")
    assert sum(len(x) for x in out["logs"]) <= SB.limits()["log_chars"]
    assert out["logs"] == ["real line"] and out.get("result_json") == "7"


def test_the_parent_caps_logs_and_errors_whatever_the_worker_sends():
    lim = SB.limits()
    msg = {"op": "done", "ok": False, "seatbelt": True,
           "error": {"kind": "K" * 500, "message": "m" * 100000, "line": "7", "extra": "x"},
           "logs": ["y" * 9000] * 80 + [{"not": "a string"}]}
    out = SB._finish(msg, lim)
    assert len(out["error"]["kind"]) <= 64 and len(out["error"]["message"]) <= 2100
    assert "line" not in out["error"] and "extra" not in out["error"]
    assert sum(len(x) for x in out["logs"]) <= lim["log_chars"]
    assert all(isinstance(x, str) for x in out["logs"]) and out["logs_dropped"] > 0


# ── I3: every binding's citing rows become citations ─────────────────────────────────────────

def test_query_rows_cite_as_doc_where_quote():
    cits = []
    CIT.harvest({"rows": [{"type": "memo", "doc": "falcon-note.md",
                           "cite": {"doc": "falcon-note.md", "where": "chars 10-40", "quote": "q"}},
                          {"cite": [{"doc": "heron-note.md", "where": None, "quote": None}]}]},
                cits, set())
    assert cits == [{"doc_id": "falcon-note.md", "locator": "chars 10-40"},
                    {"doc_id": "heron-note.md"}]


def test_cg_query_over_documents_returns_citations(mem):
    out = mem.run_script("const r = await cg.query({spec: {source: 'documents'}}); "
                         "return r.rows.length")
    assert "error" not in out, out
    assert out["result"] >= 3
    assert {"falcon-note.md", "heron-note.md"} <= {c["doc_id"] for c in out["citations"]}


DOC = ("Board memo, March 2026. Daniel Ferreira is the Chief Financial Officer of Harbor "
       "Analytics. Harbor Analytics acquired Cortland Freight in FY2025.")

# every binding, called the way a script would — a new binding must be added here
BINDING_CALLS = {
    "search": {"query": "Harbor Analytics"}, "tables": {"op": "list"}, "list_documents": {},
    "get_document": {"doc_id": "board-memo.md"}, "describe_entity": {"id_or_name": "Harbor Analytics"},
    "neighbors": {"id_or_name": "Harbor Analytics"}, "get_topology": {},
    "query": {"spec": {"source": "relations"}}, "what_changed": {}, "list_calls": {},
    "contradictions": {}, "observations": {"subject": "Harbor Analytics"},
    "observation_at": {"subject": "Harbor Analytics", "measure": "revenue", "period": "FY2025"},
    "resolve": {"name": "Harbor Analytics", "entity_type": "organization"},
    "memory_status": {}, "review_batch": {}, "gaps": {}, "names": {"name": "Harbor Analytics"},
    "provenance_query": {"source_doc_id": "board-memo.md"},
    "answer": {"query": "who acquired Cortland Freight"}, "context_pack": {"topic": "Harbor Analytics"},
    "get_call": {"id": "no-such-call"}, "read": {"doc": "board-memo.md"},
    # cg74: Code Mode 2 (recipe is exercised in test_codemode2.py: it needs a saved recipe)
    "figures": {}, "sql": {"query": "SELECT doc_id FROM documents"}, "grep": {"pattern": "Harbor"},
    "recipes": {}, "help": {}, "panels": {}, "overview": {},
}


def _cited_docs(obj, docs):
    """The known documents a result names under a citing key (the oracle, independent of
    citations.harvest)."""
    found, stack = set(), [obj]
    while stack:
        cur = stack.pop()
        if isinstance(cur, dict):
            for k in ("doc_id", "doc"):
                if cur.get(k) in docs:
                    found.add(cur[k])
            stack.extend(cur.values())
        elif isinstance(cur, list):
            stack.extend(cur)
    return found


def test_every_binding_returns_citations_when_its_rows_cite(tmp_path, monkeypatch):
    from tests import autonomy_fixtures as AF
    monkeypatch.setenv("CANONGRAPH_HOME", str(tmp_path / "cg"))
    for v in ("CG_TOPOLOGY", "CG_DATA_DIR", "CG_BACKEND", "CANONGRAPH_PROFILE", "CG_READ_ONLY",
              "CG_AUTH_TOKEN", "CG_TOKENS", "CG_MCP_TOOLS"):
        monkeypatch.delenv(v, raising=False)
    monkeypatch.setenv("CG_SPOTTER", "on")
    monkeypatch.setenv("CG_EXTRACTION_MODE", "inline")
    from canongraph import profile as P
    from canongraph import server as S
    from canongraph import spotter as SP
    from canongraph.codemode import registry as R
    SP._reset_for_tests()
    AF.FakeModel.conf = 0.99
    AF.FakeModel.rels = [("works_at", "Daniel Ferreira", "Harbor Analytics"),
                         ("acquired", "Harbor Analytics", "Cortland Freight")]
    monkeypatch.setattr(SP, "model", lambda: AF.FakeModel())
    P.create_profile("cites", topology_src="topologies/tech-diligence.yaml")
    P.set_active_profile("cites")
    S._reset_backend()
    try:
        S.ingest_document("board-memo.md", DOC, source="board-memo.md")
        assert set(BINDING_CALLS) | {"recipe", "panel"} == set(R.bindings()), "add the new binding to BINDING_CALLS"
        docs = {"board-memo.md"}
        citing = []
        for name, args in BINDING_CALLS.items():
            direct = R.REGISTRY[name].call(dict(args))
            if not _cited_docs(direct, docs):
                continue
            citing.append(name)
            out = S.run_script(f"const r = await cg.{name}({json.dumps(args)}); return 1")
            assert "error" not in out, (name, out)
            assert {c["doc_id"] for c in out["citations"]} & docs, (name, out["citations"])
        # the shapes that matter must really be exercised, not skipped for want of data
        assert {"search", "get_document", "describe_entity", "neighbors", "query",
                "context_pack", "list_documents"} <= set(citing), citing
    finally:
        S._reset_backend()
        SP._reset_for_tests()
        AF.FakeModel.rels = []


# ── I4: the release gates speak the lean surface ─────────────────────────────────────────────

def test_the_acceptance_harness_reads_tables_through_run_script_on_lean():
    sys.path.insert(0, os.path.join(REPO, "scripts"))
    import e2e_acceptance as E
    a = object.__new__(E.MCPAgent)
    a.tools = ["run_script", "search"]
    seen = []
    rows = [{"values": [f"Service {i}", i * 100], "cells": ["A1"]} for i in range(250)]

    def fake_call(name, **args):
        seen.append((name, args))
        assert name == "run_script", name
        code = args["code"]
        spec = json.loads(re.search(r"cg\.tables\((\{.*?\})\)", code).group(1))
        if spec["op"] == "list":
            return {"result": {"tables": [{"table": "xt_fictional", "doc_id": "tsa.csv"}]}}
        off, lim = spec.get("offset", 0), spec["limit"]
        return {"result": {"columns": ["Service", "Fee"],
                           "rows": [{"values": r["values"], "cited": True}
                                    for r in rows[off:off + lim]]}}
    a.call = fake_call
    assert E.MCPAgent.top(a, "tsa fee")["table"] == "xt_fictional"
    rd = E.MCPAgent.tables(a, op="read", table="xt_fictional", limit=400)
    assert len(rd["rows"]) == 250 and rd["columns"] == ["Service", "Fee"]
    assert all(r.get("citations") or r.get("cells") for r in rd["rows"])
    assert all(n == "run_script" for n, _ in seen)


def test_the_acceptance_harness_calls_tables_directly_when_it_is_a_tool():
    sys.path.insert(0, os.path.join(REPO, "scripts"))
    import e2e_acceptance as E
    a = object.__new__(E.MCPAgent)
    a.tools = ["run_script", "search", "tables"]
    a.call = lambda name, **args: {"via": name}
    assert E.MCPAgent.tables(a, op="list") == {"via": "tables"}


def test_agent_door_expects_the_surface_of_the_mode_it_runs():
    from scripts.gate import agent_door as D
    from tests.test_server_tools_registered import (FULL_READ_TOOLS, LEAN_READ_TOOLS,
                                                    WRITE_TOOLS)
    assert D.expected_surface("lean") == LEAN_READ_TOOLS | WRITE_TOOLS
    assert D.expected_surface("full") == FULL_READ_TOOLS | WRITE_TOOLS
    assert D.expected_surface(None) == D.expected_surface("slim")       # the default ships slim (cg60)
    assert D.expected_surface("slim") == {"search", "read", "what_changed", "map", "run_script", "remember", "manage"}
    _read, write, retired = D.expected_tools()
    assert write == WRITE_TOOLS and "list_proposals" in retired


# ── I5: one slow verb cannot hold the script; the event loop stays free ──────────────────────

def test_one_slow_verb_is_cut_at_the_wall_deadline():
    def slow(name, args):
        time.sleep(3)
        return {}
    t0 = time.monotonic()
    out = SB.run("return await cg.slow({})", slow, ["slow"], lim={"wall_s": 1})
    assert time.monotonic() - t0 < 3.5
    assert not out["ok"] and "wall-clock" in out["error"]["message"]


def test_abandoned_verbs_are_bounded_then_scripts_resume():
    for _ in range(100):                     # an earlier test's abandoned verb finishes first
        if SB.abandoned() == 0:
            break
        time.sleep(0.1)
    ev = threading.Event()

    def stuck(name, args):
        if name == "stuck":
            ev.wait(120)          # let go below; long, so a slow machine cannot end it first
        return {}
    out = SB.run("return await cg.stuck({})", stuck, ["stuck"], lim={"wall_s": 0.5,
                                                                    "max_abandoned": 1})
    assert "wall-clock" in out["error"]["message"]
    busy = SB.run("return 1", stuck, ["stuck"], lim={"max_abandoned": 1})
    assert not busy["ok"] and busy["error"]["kind"] == "busy"
    ev.set()
    for _ in range(50):
        if SB.run("return 1", stuck, ["stuck"], lim={"max_abandoned": 1}).get("ok"):
            break
        time.sleep(0.1)
    else:
        pytest.fail("scripts did not resume after the abandoned verb finished")


def test_verbs_run_in_the_callers_context():
    var = contextvars.ContextVar("fictional_target", default=None)

    def look(name, args):
        return {"target": var.get()}
    tok = var.set("memory-b")
    try:
        out = SB.run("return (await cg.look({})).target", look, ["look"])
    finally:
        var.reset(tok)
    assert out["result_json"] == '"memory-b"'


def test_run_script_does_not_block_the_mcp_event_loop(mem, monkeypatch):
    monkeypatch.setattr(mem, "run_script", lambda code: (time.sleep(1.2), {"result": 1})[1])

    async def go():
        ticks = 0

        async def ticker():
            nonlocal ticks
            while True:
                await asyncio.sleep(0.05)
                ticks += 1
        tk = asyncio.create_task(ticker())
        await mem.mcp.call_tool("run_script", {"code": "return 1"})
        tk.cancel()
        return ticks
    assert asyncio.run(go()) >= 10


# ── minors ───────────────────────────────────────────────────────────────────────────────────

def test_seatbelt_fails_closed(monkeypatch):
    """If confinement cannot be applied the script is refused, never run unconfined."""
    monkeypatch.delenv("CG_CODEMODE_ALLOW_UNCONFINED", raising=False)
    env = dict(SB._worker_env(), CG_CODEMODE_SEATBELT="0")    # simulate sandbox_init failing
    monkeypatch.setattr(SB, "_worker_env", lambda: env)
    SB.shutdown()
    out = run("await cg.echo({}); return 1")
    assert not out["ok"] and out["error"]["kind"] == "unavailable"
    assert "Seatbelt" in out["error"]["message"] and out["calls"] == 0


def test_off_macos_run_script_is_disabled_unless_explicitly_allowed(monkeypatch):
    monkeypatch.setattr(SB.sys, "platform", "linux")
    monkeypatch.delenv("CG_CODEMODE_ALLOW_UNCONFINED", raising=False)
    why = SB.available()
    assert why and "Seatbelt" in why and "CG_CODEMODE_ALLOW_UNCONFINED" in why
    monkeypatch.setenv("CG_CODEMODE_ALLOW_UNCONFINED", "1")
    assert SB.available() is None


def test_a_worker_is_never_reused_across_memories():
    def pids():
        with SB._IDLE_LOCK:
            return {w.proc.pid for w in SB._IDLE}
    SB.shutdown()
    assert SB.run("return 1", _echo, ["echo"], scope="memory-a")["ok"]
    a = pids()
    assert SB.run("return 1", _echo, ["echo"], scope="memory-a")["ok"]
    assert pids() == a                                     # same memory: reused
    assert SB.run("return 1", _echo, ["echo"], scope="memory-b")["ok"]
    assert pids().isdisjoint(a) and not any(_alive(p) for p in a)


def test_run_script_scopes_its_worker_to_the_active_memory(mem, monkeypatch):
    seen = {}
    real = SB.run

    def spy(*a, **k):
        seen.update(k)
        return real(*a, **k)
    monkeypatch.setattr(SB, "run", spy)
    mem.run_script("return 1")
    assert seen.get("scope") and mem._resolved().name in seen["scope"]


def test_a_deeply_nested_result_or_option_is_a_structured_error(mem):
    out = mem.run_script("let a = []; for (let i = 0; i < 11000; i++) a = [a]; return a")
    assert out["error"]["kind"] == "limit" and "nested" in out["error"]["message"]
    out = run("let a = []; for (let i = 0; i < 11000; i++) a = [a]; "
              "try { await cg.echo({a}) } catch (e) { return e.message }")
    assert "nested" in json.loads(out["result_json"])


def test_the_real_clock_is_unreachable_through_date_constructor():
    out = SB.run("return [new (new Date().constructor)().getTime(), "
                 "Object.getPrototypeOf(new Date()).constructor.now(), "
                 "Date.prototype.constructor === Date]", _echo, ["echo"], now_ms=1767225600000)
    assert json.loads(out["result_json"]) == [1767225600000, 1767225600000, True]


def test_citations_match_whole_document_ids_not_substrings():
    cits = [{"doc_id": "a.md"}, {"doc_id": "data.md"}]
    picked, scope, _ = CIT.select(cits, json.dumps({"source": "data.md"}))
    assert scope == "used" and picked == [{"doc_id": "data.md"}]
    picked, scope, _ = CIT.select(cits, json.dumps("see a.md, p. 3"))
    assert picked == [{"doc_id": "a.md"}]


def test_citations_are_not_kept_for_data_the_script_never_received():
    def per_call(name, args):
        return {"doc_id": f"doc-{args['i']}.md", "blob": "x" * 600_000}
    out = SB.run("const got = []; for (let i = 0; i < 4; i++) { try { await cg.f({i}); got.push(i) }"
                 " catch (e) {} } return got", per_call, ["f"],
                 lim={"max_total_payload_bytes": 1_300_000})
    got = json.loads(out["result_json"])
    assert {c["doc_id"] for c in out["_citations"]} == {f"doc-{i}.md" for i in got}


def test_fallback_instructions_do_not_advertise_run_script(monkeypatch):
    import canongraph.server as S
    try:
        monkeypatch.setattr(S, "_code_mode_unavailable", lambda: "quickjs missing (simulated)")
        S._register_read_tools()
        assert "run_script" not in (S.mcp.instructions or "")
        monkeypatch.undo()
        S._register_read_tools()
        assert "run_script" in S.mcp.instructions
    finally:
        S._register_read_tools()


def test_the_curator_keeps_tables_and_neighbors_for_the_full_surface():
    from canongraph.curator import agents
    assert {"tables", "neighbors", "run_script"} <= set(agents.READ_TOOLS)


def test_an_old_direct_name_on_the_lean_surface_points_to_run_script(monkeypatch):
    import canongraph.server as S
    from mcp.server.fastmcp.exceptions import ToolError
    monkeypatch.delenv("CG_MCP_TOOLS", raising=False)
    S._register_read_tools()
    with pytest.raises(ToolError) as ei:
        asyncio.run(S.mcp.call_tool("tables", {"op": "list"}))
    msg = str(ei.value)
    assert "run_script" in msg and "cg.tables(" in msg
    with pytest.raises(ToolError) as ei:
        asyncio.run(S.mcp.call_tool("no_such_tool_at_all", {}))
    assert "Unknown tool" in str(ei.value)
