"""Free smoke test of arm B's plumbing against a built run directory (no model, no claude):

  1. clone RUN/homes/base, start arm B's MCP server over stdio from the generated config,
  2. list the tools (must pass arms4.exposure_ok: read tools + ingest/ingest_document only),
  3. save a note with ingest_document, stop the server (end of "session 1"),
  4. start a NEW server process on the same home ("session 2") and find the note with search,
  5. land the update batch through the product's ingest (what a watched folder does) and check that
     the new document is searchable and `what_changed` reports the drop.

    python scripts/eval/round4/smoke_b.py --run RUN [--deal deal_a] [--arm B|B2]

`--arm B2` (cg60) runs the same five steps against the slim surface: the tool list must be exactly
the six declared in b2_spec.json, the note is saved with `remember`, and `read` / `map` are exercised.
"""
from __future__ import annotations

import asyncio
import json
import os
import shutil
import sys
import tempfile

import common  # noqa: F401
import arms4 as AR
import episodes as EP
import workspace as WS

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
    ap.add_argument("--deal", default="deal_a")
    ap.add_argument("--arm", default="B", choices=["B", "B2"])
    a = ap.parse_args()
    b2 = a.arm == "B2"
    eps = EP.load()
    ep = next(e for e in eps if e["deal"] == a.deal and e["template"] == "plan_changes")        # start = base
    scratch = tempfile.mkdtemp(prefix="r4smoke-")
    ws = WS.Workspace(a.run, ep, "mcp", scratch)
    out = {}
    try:
        cfg = AR.mcp_config(a.arm, ws.home, ws.deal, os.path.join(ws.root, "mcp.json"))

        async def s1(s):
            tools = [t.name for t in (await s.list_tools()).tools]
            out["tools"] = tools
            out["exposure"] = AR.exposure_ok(a.arm, {"tools_exposed": [f"mcp__{AR.MCP_NAME}__{t}" for t in tools],
                                                   "model": "x"})
            note = "Decision for the record: we approach Zorblex Holdings first."
            if b2:
                r = await s.call_tool("remember", {"text": note, "title": "session 1"})
            else:
                r = await s.call_tool("ingest_document", {"doc_id": "notes/session-1",
                                                          "source": "session notes", "text": note})
            out["save"] = text_of(r)[:200]
        asyncio.run(session(cfg, s1))

        async def s2(s):
            q = {"query": "which supplier did we decide to approach first"}
            r = await s.call_tool("search", q if b2 else dict(q, top_k=5))
            out["note_found"] = "Zorblex" in text_of(r)
            out["search_chars"] = len(text_of(r))
        asyncio.run(session(cfg, s2))

        added = ws.apply_pre([{"op": "add_batch", "batch": "update"}])          # new versions land between sessions
        out["ingested"] = added

        async def s3(s):
            q = {"query": "Quality of Earnings adjusted EBITDA normalisation"}
            r = await s.call_tool("search", q if b2 else dict(q, top_k=5))
            out["update_found"] = "Quality of Earnings" in text_of(r)
            if b2:
                reg = text_of(await s.call_tool("read", {}))
                out["read_register_chars"] = len(reg)
                out["mirror_dir_named"] = "mirror" in reg
                first = next((ln.split(" (")[0].strip() for ln in reg.splitlines()[1:] if ln.strip()), "")
                if first:
                    page = text_of(await s.call_tool("read", {"doc": first}))
                    out["read_first_doc"] = {"doc": first, "chars": len(page), "head": page[:120]}
                out["map_chars"] = len(text_of(await s.call_tool("map", {"entity": "Quality of Earnings"})))
            names = [t.name for t in (await s.list_tools()).tools]
            if "what_changed" in names:
                out["what_changed"] = text_of(await s.call_tool("what_changed", {}))[:400]
        asyncio.run(session(cfg, s3))
    finally:
        ws.close()
        shutil.rmtree(scratch, ignore_errors=True)
    print(json.dumps(out, indent=1))
    ok = out.get("exposure") is None and out.get("note_found") and out.get("update_found")
    sys.exit(0 if ok else 1)


if __name__ == "__main__":
    main()
