"""Exposure probe (free): start each CanonGraph arm's MCP server exactly as the agent would, over stdio,
and record what it exposes — tools, server instructions, the `cg.*` bindings declared to run_script —
then make a few plain read calls. Asserts the arm contract (pre-registration, "Arms"):

  B, D   graph verbs reachable (as direct tools or cg.* bindings); no write tools; no `answer`
  C      NO graph verb anywhere (tool list, run_script declarations, server instructions), search
         passages carry no entity mentions; no write tools

    python scripts/eval/round3/probe.py --run RUN [--arms B,C,D] [--memory deal_a]
"""
from __future__ import annotations

import asyncio
import json
import os
import re
import sys
from typing import Any, Dict, List

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.dirname(os.path.dirname(os.path.dirname(HERE)))
for p in (REPO, HERE):
    if p not in sys.path:
        sys.path.insert(0, p)

import arms as AR    # noqa: E402

WRITE_TOOLS = ("ingest", "ingest_file", "ingest_document", "merge", "alias", "retract", "purge", "redact",
               "extend", "schema", "propose", "prune", "use_profile", "create_profile", "delete_profile")


async def _probe(cfg_path: str, memory: str) -> Dict[str, Any]:
    from mcp import ClientSession, StdioServerParameters
    from mcp.client.stdio import stdio_client
    cfg = json.load(open(cfg_path))["mcpServers"][AR.MCP_NAME]
    params = StdioServerParameters(command=cfg["command"], args=cfg["args"], env=cfg["env"], cwd=cfg.get("cwd"))
    out: Dict[str, Any] = {}
    async with stdio_client(params) as (r, w):
        async with ClientSession(r, w) as s:
            init = await s.initialize()
            out["instructions"] = init.instructions or ""
            tools = (await s.list_tools()).tools
            out["tools"] = sorted(t.name for t in tools)
            rs = next((t for t in tools if t.name == "run_script"), None)
            desc = rs.description if rs else ""
            out["script_bindings"] = sorted(set(re.findall(r"^\s{2}(\w+)\(opts", desc, re.M)))
            out["script_desc_chars"] = len(desc)
            res = await s.call_tool("search", {"query": "supplier contract change of control", "top_k": 3})
            txt = "".join(getattr(c, "text", "") for c in res.content)
            out["search_ok"] = not res.isError
            out["search_has_mentions"] = '"mentions"' in txt
            out["search_chars"] = len(txt)
            if "what_changed" in out["tools"]:
                wc = await s.call_tool("what_changed", {})
                wtxt = "".join(getattr(c, "text", "") for c in wc.content)
                out["what_changed_ok"] = not wc.isError
                out["what_changed_head"] = wtxt[:600]
            if rs:
                sc = await s.call_tool("run_script", {"code": "return await cg.memory_status({})"})
                out["run_script_ok"] = not sc.isError
    return out


def check(arm: str, rep: Dict[str, Any]) -> List[str]:
    bad: List[str] = []
    surf = set(rep["tools"]) | set(rep["script_bindings"])
    if set(rep["tools"]) & set(WRITE_TOOLS):
        bad.append(f"write tools exposed: {sorted(set(rep['tools']) & set(WRITE_TOOLS))}")
    if "answer" in surf:
        bad.append("`answer` exposed")
    if arm == "C":
        leak = surf & set(AR.GRAPH_VERBS)
        if leak:
            bad.append(f"graph verbs exposed: {sorted(leak)}")
        for v in AR.GRAPH_VERBS:
            if re.search(rf"\bcg\.{v}\b|\b{v}\(", rep["instructions"]):
                bad.append(f"instructions name {v}")
        if rep.get("search_has_mentions"):
            bad.append("search passages carry entity mentions")
    else:
        if not (surf & set(AR.GRAPH_VERBS)):
            bad.append("no graph verb reachable")
    return bad


def run(run_dir: str, arms: List[str], memory: str) -> Dict[str, Any]:
    out: Dict[str, Any] = {}
    for arm in arms:
        home = os.path.join(run_dir, "homes", "ai_schema" if arm == "D" else "main")
        if not os.path.isdir(home):
            out[arm] = {"skipped": f"no home {os.path.basename(home)}"}
            continue
        cfg = AR.mcp_config(arm, home, memory, os.path.join(run_dir, f"mcp_{arm}.json"))
        rep = asyncio.run(_probe(cfg, memory))
        rep["violations"] = check(arm, rep)
        out[arm] = rep
    return out


if __name__ == "__main__":
    import argparse
    ap = argparse.ArgumentParser()
    ap.add_argument("--run", required=True)
    ap.add_argument("--arms", default="B,C,D")
    ap.add_argument("--memory", default="deal_a")
    a = ap.parse_args()
    rep = run(a.run, a.arms.split(","), a.memory)
    with open(os.path.join(a.run, "probe.json"), "w", encoding="utf-8") as f:
        json.dump(rep, f, indent=1)
    for arm, r in rep.items():
        print(arm, "tools:", r.get("tools"), "bindings:", r.get("script_bindings"),
              "violations:", r.get("violations"))
