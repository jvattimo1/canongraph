"""Size of the MCP tool list an agent pays for in every session (chars; tokens ~ chars/4).

    python scripts/eval/toollist_tokens.py [slim|lean|full]

Counts, per tool, name + description + input schema, plus the server instructions — what a
client puts in the model's context at session start. No tokenizer is available offline, so tokens
are chars/4 (the same estimate cg54/cg60 used)."""
import asyncio
import json
import os
import sys

mode = sys.argv[1] if len(sys.argv) > 1 else "slim"
os.environ["CG_MCP_TOOLS"] = mode
os.environ.setdefault("CANONGRAPH_HOME", "/tmp/cg-toollist-home")
os.environ.setdefault("CG_DATA_DIR", "/tmp/cg-toollist-data")
os.environ.setdefault("CG_BACKEND", "embedded")
import canongraph.server as S  # noqa: E402

S._register_read_tools()
tools = asyncio.run(S.mcp.list_tools())
rows = []
for t in tools:
    n = len(json.dumps({"name": t.name, "description": t.description or "", "inputSchema": t.inputSchema},
                       separators=(",", ":")))
    rows.append((t.name, n))
ins = len(S.mcp._mcp_server.instructions or "")
total = sum(n for _, n in rows) + ins
for name, n in sorted(rows, key=lambda r: -r[1]):
    print(f"{name:16s}{n:7d} chars  ~{n // 4:5d} tokens")
print(f"{'instructions':16s}{ins:7d} chars  ~{ins // 4:5d} tokens")
print(f"{'TOTAL ' + mode:16s}{total:7d} chars  ~{total // 4:5d} tokens  ({len(rows)} tools)")
