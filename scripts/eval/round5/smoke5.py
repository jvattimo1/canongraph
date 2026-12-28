"""Free smoke test of arm B2's plumbing for Round 5 (no model, no claude) on a built RUN directory:

  1. a fresh track memory; land project p4's Q1 pack through the product's own ingest (creates "work"),
  2. start B2's MCP server over stdio from the generated config; the tools must be exactly B2's six,
  3. save a note with `remember` (session 1), stop the server,
  4. a NEW server process on the same home (session 2): the note is found by `search`,
  5. land the Q2 pack; a Q2 document is searchable, `read` and `what_changed` answer.

    nice -n 20 taskpolicy -b python scripts/eval/round5/smoke5.py --run RUN
"""
from __future__ import annotations

import asyncio
import json
import os
import shutil
import sys
import tempfile

import common5 as C
import arms4 as AR
import items5 as IT
import workspace5 as WS

from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client


async def session(cfg_path: str, fn):
    cfg = json.load(open(cfg_path))["mcpServers"][AR.MCP_NAME]
    params = StdioServerParameters(command=cfg["command"], args=cfg["args"], env=cfg["env"], cwd=cfg["cwd"])
    async with stdio_client(params) as (r, w):
        async with ClientSession(r, w) as s:
            await s.initialize()
            return await fn(s)


def text_of(res) -> str:
    return "\n".join(getattr(c, "text", "") for c in res.content)


def main() -> None:
    import argparse
    ap = argparse.ArgumentParser()
    ap.add_argument("--run", required=True)
    a = ap.parse_args()
    T = IT.load()
    pr = T["projects"]["p4"]
    scratch = tempfile.mkdtemp(prefix="r5smoke-")
    ws = WS.TrackWorkspace(a.run, "cold_p4", "mcp", scratch)
    out = {}
    try:
        out["ingest_q1"] = ws.land(pr["folder"], "Q1")
        cfg = AR.mcp_config("B2", ws.home, C.PROFILE, os.path.join(ws.root, "mcp.json"))

        async def s1(s):
            tools = [t.name for t in (await s.list_tools()).tools]
            out["tools"] = tools
            out["exposure"] = AR.exposure_ok("B2", {"tools_exposed": [f"mcp__{AR.MCP_NAME}__{t}" for t in tools],
                                                    "model": "x"})
            r = await s.call_tool("remember", {"text": "Agreement: memos for assessment projects go to Zelda Quorvane.",
                                               "title": "session 1"})
            out["save"] = text_of(r)[:200]
        asyncio.run(session(cfg, s1))

        async def s2(s):
            r = await s.call_tool("search", {"query": "who reviews memos for assessment projects"})
            out["note_found"] = "Quorvane" in text_of(r)
        asyncio.run(session(cfg, s2))

        out["ingest_q2"] = ws.land(pr["folder"], "Q2")

        async def s3(s):
            r = await s.call_tool("search", {"query": f"{pr['codename']} Q2 board pack renewals churned"})
            out["q2_found"] = "Q2 board pack" in text_of(r)
            out["read_chars"] = len(text_of(await s.call_tool("read", {})))
            out["what_changed"] = text_of(await s.call_tool("what_changed", {}))[:300]
        asyncio.run(session(cfg, s3))
    finally:
        ws.close()
        shutil.rmtree(scratch, ignore_errors=True)
    print(json.dumps(out, indent=1))
    ok = out.get("exposure") is None and out.get("note_found") and out.get("q2_found")
    sys.exit(0 if ok else 1)


if __name__ == "__main__":
    main()
