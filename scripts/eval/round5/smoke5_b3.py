"""Free smoke test of arm B3's plumbing (B2 + the project ledger) for Round 5 (no model, no claude) on a built
RUN directory. Like smoke5.py for B2, plus the ledger across server processes:

  1. a fresh track memory; land project p4's Q1 pack through the product's ingest,
  2. session 1 (B3's MCP server over stdio): exactly B3's six tools; the instructions point at the ledger;
     remember(kind=...) writes an agreement (preference, cited to the user), a hypothesis with cited evidence
     and a verdict, and a forecast,
  3. session 2 (a NEW server process): the instructions carry the agreement; read(doc="@ledger") shows it all,
  4. land the Q2 pack; session 3: "since the last session" names the Q2 documents, the open forecast is
     flagged, an outcome is recorded with a Q2 citation and the calibration line appears,
  5. prints the session-start payload sizes (instructions and read(doc="@ledger"), chars and ~tokens).

    nice -n 20 taskpolicy -b python scripts/eval/round5/smoke5_b3.py --run RUN
"""
from __future__ import annotations

import asyncio
import json
import os
import re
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
            init = await s.initialize()
            return await fn(s, init.instructions or "")


def _doc_of(line: str) -> str:
    """A document id from read()'s listing line: `doc_id` or `doc_id (source)`; ids may hold spaces."""
    return re.sub(r" \([^()]*\)$", "", line.strip())


def text_of(res) -> str:
    return "\n".join(getattr(c, "text", "") for c in res.content)


def main() -> None:
    import argparse
    ap = argparse.ArgumentParser()
    ap.add_argument("--run", required=True)
    a = ap.parse_args()
    T = IT.load()
    pr = T["projects"]["p4"]
    scratch = tempfile.mkdtemp(prefix="r5smokeb3-")
    ws = WS.TrackWorkspace(a.run, "cold_p4", "mcp", scratch)
    out: dict = {}
    proj = pr["codename"]
    try:
        out["ingest_q1"] = len(ws.land(pr["folder"], "Q1"))
        cfg = AR.mcp_config("B3", ws.home, C.PROFILE, os.path.join(ws.root, "mcp.json"))

        async def s1(s, ins):
            tools = [t.name for t in (await s.list_tools()).tools]
            out["tools"] = tools
            out["exposure"] = AR.exposure_ok("B3", {"tools_exposed": [f"mcp__{AR.MCP_NAME}__{t}" for t in tools],
                                                    "model": "x"})
            out["s1_instructions_point_at_ledger"] = 'read(doc="@ledger")' in ins
            listing = text_of(await s.call_tool("read", {}))
            doc = next(_doc_of(ln) for ln in listing.splitlines()[1:] if ln.strip())
            out["cited_doc"] = doc
            calls = [
                {"kind": "preference", "text": "Agreement: memos for assessment projects go to the agreed reviewer",
                 "cite": "user"},
                {"kind": "hypothesis", "text": "Renewal churn is driven by the data, not management's story",
                 "project": proj, "p": 0.5},
                {"kind": "prediction", "text": "Churn at renewal stays above plan next quarter #renewal",
                 "project": proj, "p": 0.7, "by": "2027-Q2"},
            ]
            outs = [text_of(await s.call_tool("remember", c)) for c in calls]
            h = re.search(r"\[(h[0-9a-f]+)\]", outs[1]).group(1)
            outs.append(text_of(await s.call_tool("remember", {"kind": "for", "about": h, "cite": doc,
                                                               "text": "The Q1 pack shows the pattern"})))
            outs.append(text_of(await s.call_tool("remember", {"kind": "verdict", "about": h,
                                                               "text": "supported: the Q1 pack"})))
            out["s1_writes"] = [o[:90] for o in outs]
            out["pred_id"] = re.search(r"\[(p[0-9a-f]+)\]", outs[2]).group(1)
        asyncio.run(session(cfg, s1))

        async def s2(s, ins):
            led = text_of(await s.call_tool("read", {"doc": "@ledger"}))
            out["s2_instructions_carry_agreement"] = "agreed reviewer" in ins
            out["s2_ledger_has_all"] = all(x in led for x in ("agreed reviewer", "SUPPORTED", "70% by 2027-Q2"))
            out["s2_instructions_chars"] = len(ins)
            out["s2_ledger_chars"] = len(led)
        asyncio.run(session(cfg, s2))

        out["ingest_q2"] = len(ws.land(pr["folder"], "Q2"))

        async def s3(s, ins):
            led = text_of(await s.call_tool("read", {"doc": "@ledger"}))
            since = led.split("== Since the last session ==", 1)[-1]
            out["s3_since_names_q2"] = "Q2" in since or "q2" in since.lower()
            out["s3_open_forecast_flagged"] = "arrived since" in led
            listing = text_of(await s.call_tool("read", {}))
            q2 = next((_doc_of(ln) for ln in listing.splitlines()[1:] if "q2" in ln.lower()), out["cited_doc"])
            res = text_of(await s.call_tool("remember", {"kind": "outcome", "about": out["pred_id"], "p": 1,
                                                         "cite": q2, "text": "it happened"}))
            out["s3_outcome"] = res[:120]
            out["s3_calibration"] = "resolved forecast" in text_of(await s.call_tool("read", {"doc": "@ledger"}))
            out["s3_instructions_chars"] = len(ins)
            out["s3_ledger_chars"] = len(led)
            out["s3_ledger_tokens_approx"] = round(len(led) / 4)
            out["s3_ledger_text"] = led
        asyncio.run(session(cfg, s3))
    finally:
        ws.close()
        shutil.rmtree(scratch, ignore_errors=True)
    print(json.dumps(out, indent=1))
    ok = (out.get("exposure") is None and out.get("s2_ledger_has_all") and out.get("s2_instructions_carry_agreement")
          and out.get("s3_calibration") and out.get("s3_since_names_q2"))
    sys.exit(0 if ok else 1)


if __name__ == "__main__":
    main()
