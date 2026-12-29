"""Stage 6 — the agent front door: the CLI as an agent installs it, driven over MCP stdio.

    python scripts/gate/agent_door.py [--bin <frozen cg-sidecar>] [--result out.json]

  1. `uv tool install <this working tree>` into a TEMP tool dir + bin dir (UV_TOOL_DIR /
     UV_TOOL_BIN_DIR) — never the owner's ~/.local/share/uv/tools/canongraph or ~/.local/bin.
  2. A minimal MCP client (the `mcp` package's stdio client) against `<cli> serve`, in a throwaway
     HOME + CANONGRAPH_HOME: exactly the expected tool list for the surface it serves (read from
     the source of truth, tests/test_server_tools_registered.py — the slim default, lean, and again
     with CG_MCP_TOOLS=full), none of the retired ones; ingest -> ingest_document -> search ->
     describe_entity -> context_pack (inside run_script on lean) -> propose.
  3. The same memory under CG_READ_ONLY=1: every write tool is gone from the list, a write is
     refused, reads still answer.
  4. `POST /api/v1/clients/connect` for each of the four clients, against an engine in a
     throwaway HOME with CG_CONNECT_COMMAND = the temp CLI; each written config is parsed, holds no
     secret, and its command is LAUNCHED and answers `initialize` + `list_tools`.

Needs the `mcp` package (the dev venv has it).
"""
from __future__ import annotations

import argparse
import ast
import asyncio
import json
import os
import subprocess
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))))
from scripts.gate.common import REPO, Checks, Engine, mktemp, need, stage_main  # noqa: E402

MEMORY = "agentgate"


def _surface_sets():
    """The literal tool sets of the test that pins the surface (READ_TOOLS, LEAN_READ_TOOLS,
    WRITE_TOOLS, ...) — parsed, not imported."""
    tree = ast.parse(open(os.path.join(REPO, "tests", "test_server_tools_registered.py")).read())
    sets = {}
    for node in tree.body:
        if isinstance(node, ast.Assign) and isinstance(node.value, ast.Set):
            sets[node.targets[0].id] = {ast.literal_eval(e) for e in node.value.elts}
    return sets


def expected_surface(mode=None):
    """The exact tool list `serve` registers for CG_MCP_TOOLS=`mode`: slim (the stdio default, cg60) =
    search / read / what_changed / map / run_script / remember; lean = the lean read tools
    (run_script + the direct verbs) + every write tool; full = every read verb + run_script + every
    write tool."""
    sets = _surface_sets()
    m = mode or "slim"
    if m == "slim":
        return set(sets["SLIM_TOOLS"])
    if m == "full":
        return sets["READ_TOOLS"] | {"run_script"} | sets["WRITE_TOOLS"]
    return sets["LEAN_READ_TOOLS"] | sets["WRITE_TOOLS"]


def expected_tools():
    """READ_TOOLS | WRITE_TOOLS from the test that pins the surface, and the retired names from
    server._RETIRED_MCP_TOOLS — parsed, not imported, so the gate reads the same source of truth
    without importing the engine it is testing."""
    sets = _surface_sets()
    srv = ast.parse(open(os.path.join(REPO, "canongraph", "server.py")).read())
    retired = set()
    for node in srv.body:
        tgt = getattr(node, "target", None) or (node.targets[0] if isinstance(node, ast.Assign) else None)
        if getattr(tgt, "id", None) == "_RETIRED_MCP_TOOLS" and isinstance(node.value, ast.Dict):
            retired = {ast.literal_eval(k) for k in node.value.keys}
    return sets["READ_TOOLS"], sets["WRITE_TOOLS"], retired


def install_cli(tmp: str, log_path: str) -> str:
    env = {**os.environ, "UV_TOOL_DIR": os.path.join(tmp, "tools"),
           "UV_TOOL_BIN_DIR": os.path.join(tmp, "bin"), "UV_NO_MODIFY_PATH": "1"}
    with open(log_path, "ab") as log:
        subprocess.run(["uv", "tool", "install", "--force", REPO], env=env, stdout=log,
                       stderr=subprocess.STDOUT, check=True, timeout=900)
    cli = os.path.join(tmp, "bin", "canongraph")
    need(os.access(cli, os.X_OK), f"uv did not produce {cli}")
    return cli


def _payload(res):
    txt = "".join(getattr(c, "text", "") for c in res.content or [])
    try:
        return json.loads(txt)
    except ValueError:
        return {"_text": txt}


async def _say_yes(context, params):
    """The user's answer when the server asks before a write (MCP elicitation): yes."""
    from mcp.types import ElicitResult
    return ElicitResult(action="accept", content={"allow": True})


async def mcp_session(command: str, args, env, body, timeout: float = 600, answer=_say_yes):
    from mcp import ClientSession, StdioServerParameters
    from mcp.client.stdio import stdio_client
    params = StdioServerParameters(command=command, args=list(args), env=env)

    async def go():
        errlog = open(os.environ.get("CG_GATE_MCP_ERRLOG", os.devnull), "a")
        async with stdio_client(params, errlog=errlog) as (r, w):
            async with ClientSession(r, w, elicitation_callback=answer) as s:
                await s.initialize()
                return await body(s)
    try:
        return await asyncio.wait_for(go(), timeout)
    except BaseExceptionGroup as eg:   # anyio wraps the real error; report the leaf
        leaf = eg
        while isinstance(leaf, BaseExceptionGroup):
            leaf = leaf.exceptions[0]
        raise leaf


def _env(home: str, cg_home: str, **extra) -> dict:
    return {"HOME": home, "CANONGRAPH_HOME": cg_home, "PATH": "/usr/bin:/bin",
            "HF_HOME": os.environ.get("HF_HOME") or os.path.expanduser("~/.cache/huggingface"),
            "HF_HUB_OFFLINE": os.environ.get("CG_GATE_HF_OFFLINE", "1"), "PYTHONUNBUFFERED": "1", **extra}


def door(checks: Checks, args) -> None:
    tmp = mktemp("cg-gate-agent-")
    log = args.log or os.path.join(tmp, "install.log")
    os.environ["CG_GATE_MCP_ERRLOG"] = log  # the servers' stderr, for the failure tail
    with checks.step("install the CLI from the working tree into a temp uv tool dir") as box:
        t0 = time.monotonic()
        cli = install_cli(tmp, log)
        ver = subprocess.run([cli, "--version"], capture_output=True, text=True, timeout=120)
        box["detail"] = f"{(ver.stdout or ver.stderr).strip()[:80]} in {time.monotonic() - t0:.0f}s"
        owner = os.path.expanduser("~/.local/share/uv/tools/canongraph")
        need(not os.path.realpath(cli).startswith(owner), "installed over the owner's tool")
    read, write, retired = expected_tools()
    home, cg = os.path.join(tmp, "home"), os.path.join(tmp, "cg")
    os.makedirs(home)
    os.makedirs(cg)

    async def flow(s):
        out = {}
        tools = {t.name for t in (await s.list_tools()).tools}
        out["tools"] = tools

        async def call(tool, **kw):
            r = await s.call_tool(tool, kw)
            p = _payload(r)
            if r.isError or (isinstance(p, dict) and p.get("error")):
                raise AssertionError(f"{tool}: {json.dumps(p)[:400]}")
            return p
        out["create"] = await call("create_profile", name=MEMORY)
        out["use"] = await call("use_profile", name=MEMORY)
        out["ingest"] = await call("ingest", events=[{
            "kind": "entity", "entity_type": "organization", "entity_key": "Aldermoor Systems",
            "payload": {"properties": {"name": "Aldermoor Systems"}}}])
        out["doc"] = await call("ingest_document", doc_id="aldermoor-brief",
                                text="Aldermoor Systems builds tidal turbine controllers in Orkney. "
                                     "Its chief engineer is Morag Lindqvist.",
                                links=[{"entity_type": "organization",
                                        "entity_key": "Aldermoor Systems"}])
        out["search"] = await call("search", query="tidal turbine controllers", top_k=3)
        out["describe"] = await call("describe_entity", id_or_name="Aldermoor Systems")
        if "context_pack" in tools:
            out["pack"] = await call("context_pack", topic="What does Aldermoor Systems build?")
        else:   # the lean default: every other read verb is a run_script binding
            res = await call("run_script", code="return await cg.context_pack("
                             "{topic: 'What does Aldermoor Systems build?'})")
            out["pack"] = res.get("result") or {}
            out["pack_citations"] = res.get("citations") or []
        out["propose"] = await call("propose", kind="change", origin="document_extraction", change={
            "kind": "entity", "entity_type": "person", "entity_key": "Morag Lindqvist",
            "properties": {"name": "Morag Lindqvist", "role": "chief engineer"}},
            rationale="release gate")
        out["status"] = await call("memory_status")
        return out

    with checks.step("MCP stdio: tool list, ingest → search → describe → context_pack → propose") as box:
        t0 = time.monotonic()
        o = asyncio.run(mcp_session(cli, ["serve"], _env(home, cg, CG_MCP_TOOLS="lean"), flow))
        tools = o["tools"]
        want = expected_surface("lean")
        need(tools == want, f"surface drift (lean): missing {sorted(want - tools)}, "
                            f"extra {sorted(tools - want)}")
        need(not (tools & retired), f"retired tools registered: {sorted(tools & retired)}")
        passages = o["search"].get("passages") or []
        need(passages and passages[0].get("doc_id") == "aldermoor-brief",
             f"search did not find the document: {passages[:1]}")
        need((o["describe"].get("entity") or o["describe"]).get("id") or o["describe"].get("name"),
             f"describe_entity: {json.dumps(o['describe'])[:200]}")
        md = o["pack"].get("markdown") or json.dumps(o["pack"])
        need("aldermoor" in md.lower(), "context_pack does not mention the entity")
        pid = o["propose"].get("proposal_id") or (o["propose"].get("proposal") or {}).get("proposal_id")
        need(pid, f"propose returned no proposal id: {o['propose']}")
        need(o.get("pack_citations", [True]), "run_script(context_pack) returned no citations")
        box["detail"] = (f"lean: {len(tools)} tools ({len(tools - write)} read / {len(write)} "
                         f"write), 0 retired; proposal {pid}; {time.monotonic() - t0:.1f}s")

    async def list_only(s):
        return {t.name for t in (await s.list_tools()).tools}

    with checks.step("default surface (no CG_MCP_TOOLS): the seven slim tools, no write but remember/manage") as box:
        tools = asyncio.run(mcp_session(cli, ["serve"], _env(home, cg), list_only))
        want = expected_surface("slim")
        need(tools == want, f"surface drift (slim): missing {sorted(want - tools)}, "
                            f"extra {sorted(tools - want)}")
        need(not (tools & write - {"remember", "manage"}), f"write tools on the slim surface: {sorted(tools & write)}")
        box["detail"] = f"slim: {len(tools)} tools"

    with checks.step("CG_MCP_TOOLS=full: every read verb is its own tool") as box:
        tools = asyncio.run(mcp_session(cli, ["serve"], _env(home, cg, CG_MCP_TOOLS="full"),
                                        list_only))
        want = expected_surface("full")
        need(tools == want, f"surface drift (full): missing {sorted(want - tools)}, "
                            f"extra {sorted(tools - want)}")
        need(read <= tools, f"read verbs missing on full: {sorted(read - tools)}")
        box["detail"] = f"full: {len(tools)} tools"

    async def unasked(s):
        return _payload(await s.call_tool("create_profile", {"name": "unasked"}))

    with checks.step("a client that cannot ask the user: a new project is refused") as box:
        p = asyncio.run(mcp_session(cli, ["serve"], _env(home, cg, CG_MCP_TOOLS="lean"), unasked,
                                    answer=None))
        need("own yes" in str((p or {}).get("error") or ""), f"not refused: {json.dumps(p)[:300]}")
        need(not os.path.exists(os.path.join(cg, "unasked")), "refused, yet the project was made")
        box["detail"] = "refused, nothing written"

    async def ro_flow(s):
        tools = {t.name for t in (await s.list_tools()).tools}
        r = await s.call_tool("ingest_document", {"doc_id": "nope", "text": "must be refused"})
        search = _payload(await s.call_tool("search", {"query": "tidal turbine", "top_k": 3,
                                                        "profile": MEMORY}))
        return tools, r, search

    with checks.step("CG_READ_ONLY=1: write tools gone, a write refused, reads answer") as box:
        tools, r, search = asyncio.run(mcp_session(
            cli, ["serve", "--profile", MEMORY], _env(home, cg, CG_READ_ONLY="1", CG_MCP_TOOLS="lean"), ro_flow))
        need(not (tools & write), f"write tools registered read-only: {sorted(tools & write)}")
        need(r.isError or "error" in json.dumps(_payload(r)).lower(),
             f"a write was accepted read-only: {_payload(r)}")
        need(any(p.get("doc_id") == "aldermoor-brief" for p in search.get("passages") or []),
             f"reads broken read-only: {json.dumps(search)[:200]}")
        box["detail"] = f"{len(tools)} read tools; ingest_document refused"

    connect(checks, args, cli, tmp)


def connect(checks: Checks, args, cli: str, tmp: str) -> None:
    import tomllib
    eng = Engine(binary=args.bin, python=args.python, spotter=False,
                 extra_env={"CG_CONNECT_COMMAND": cli, **({"HF_HOME": args.hf_home}
                                                          if args.hf_home else {})},
                 log_path=os.path.join(tmp, "connect-engine.log"))
    eng.start()
    try:
        eng.post("/api/v1/profiles", {"name": MEMORY})
        st = eng.get("/api/v1/clients/connect")
        need(st.get("command_found") and os.path.realpath(st.get("command")) == os.path.realpath(cli),
             f"connect would not use the temp CLI: {st}")
        # Claude Code's entry names the launcher the desktop app keeps in the person's Application
        # Support folder; stand in for it with one that starts the CLI under test.
        launcher = os.path.join(eng.home, "Library", "Application Support", "CanonGraph", "bin",
                                "canongraph-mcp")
        os.makedirs(os.path.dirname(launcher), exist_ok=True)
        with open(launcher, "w") as f:
            f.write(f'#!/bin/sh\nexec "{cli}" "$@"\n')
        os.chmod(launcher, 0o755)
        ours = {os.path.realpath(cli), os.path.realpath(launcher)}
        written = {}
        for client in ("claude_desktop", "cursor", "codex", "claude_code"):
            with checks.step(f"clients/connect writes a valid {client} config") as box:
                out = eng.post("/api/v1/clients/connect", {"client": client, "memory": MEMORY})
                need(out.get("written"), f"not written: {out}")
                path = out["config_path"]
                need(path.startswith(eng.home), f"wrote OUTSIDE the throwaway HOME: {path}")
                raw = open(path).read()
                need(eng.token not in raw, "the engine token leaked into a client config")
                if client == "codex":
                    entry = tomllib.loads(raw)["mcp_servers"]["canongraph"]
                else:
                    entry = json.loads(raw)["mcpServers"]["canongraph"]
                need(os.path.realpath(entry["command"]) in ours,
                     f"command {entry['command']!r}")
                # no project name: the server follows whichever project is open in the app
                need(list(entry.get("args") or []) == ["serve"], f"args {entry.get('args')}")
                again = eng.post("/api/v1/clients/connect", {"client": client, "memory": MEMORY})
                need(open(path).read().count("canongraph") == raw.count("canongraph"),
                     "a second connect duplicated the entry")
                written[client] = entry
                box["detail"] = os.path.relpath(path, eng.home) + (" (idempotent)" if again else "")
        st2 = eng.get("/api/v1/clients/connect")
        wired = {r["client"]: r.get("wired") and r.get("command_ok") for r in st2.get("clients") or []}
        checks.expect("clients/connect: status reports all four wired", all(wired.values()),
                      json.dumps(wired))
    finally:
        eng.stop()
    # every config's command, launched as the client would launch it
    for client, entry in written.items():
        with checks.step(f"{client}: the configured command starts and answers MCP") as box:
            async def lt(s):
                return {t.name for t in (await s.list_tools()).tools}
            tools = asyncio.run(mcp_session(entry["command"], entry["args"],
                                            _env(eng.home, eng.cg_home), lt, timeout=300))
            want = expected_surface("slim")
            need(tools == want, f"{len(tools)} tools, expected {sorted(want)}")
            box["detail"] = f"{len(tools)} tools"


def _parser():
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--bin", help="frozen cg-sidecar for the clients/connect check "
                                  "(default: the source tree)")
    ap.add_argument("--python", default=sys.executable)
    ap.add_argument("--hf-home")
    ap.add_argument("--log", help="uv install log")
    return ap


if __name__ == "__main__":
    stage_main(door, _parser)
