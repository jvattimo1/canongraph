"""cg60 free local measure: replay the tool calls an agent made in Round 3 (arm B, lean surface)
against the lean surface AND the slim surface of the SAME memory, and compare what each returned
(characters of result text, 4 chars ~ 1 token). No model, no `claude`.

    python scripts/eval/cg60_replay.py --run ~/.local/share/canongraph-eval/round3/dry1 \
        --results lean1 --out /tmp/replay.json [--limit N] [--arm B]

The memory is COPIED first (the server opens it read/write); the owner's ~/.canongraph is refused.
One subprocess per primary memory (a server binds one). Calls that have no slim twin are mapped:
search -> search, get_document -> read, describe_entity / resolve -> map, list_documents -> read(),
run_script -> run_script (same program); get_topology / memory_status are orientation calls the slim
surface does not need (counted as 0 on the slim side and listed as `dropped`).
"""
from __future__ import annotations

import argparse
import asyncio
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.dirname(os.path.dirname(HERE))
DROPPED = ("get_topology", "memory_status", "list_profiles", "run_script_placeholder")


def slim_twin(name: str, inp: dict):
    if name == "search":
        return "search", {"query": inp.get("query", ""), "k": int(inp.get("top_k") or 8)}
    if name == "get_document":
        return "read", {"doc": inp.get("doc_id", "")}
    if name in ("describe_entity", "resolve"):
        return "map", {"entity": inp.get("id_or_name") or inp.get("name") or ""}
    if name == "list_documents":
        return "read", {}
    if name == "run_script":
        return "run_script", {"code": inp.get("code", "")}
    return None


def text_of(res) -> str:
    content = res[0] if isinstance(res, tuple) else res
    return "".join(getattr(c, "text", "") for c in content)


def worker(home: str, profile: str, calls_path: str, out_path: str) -> None:
    os.environ.update(CANONGRAPH_HOME=home, CANONGRAPH_PROFILE=profile, CG_CONDUCTOR="off",
                      CG_ONNX_THREADS="2", OMP_NUM_THREADS="2", CG_TRANSPORT="stdio")
    sys.path.insert(0, REPO)
    from canongraph import server as S
    for name in ("answer", "review_batch"):                     # hidden in every CanonGraph arm
        from canongraph.codemode import registry as R
        R.REGISTRY.pop(name, None)
    calls = json.load(open(calls_path))
    out = []

    async def run(mode, items):
        os.environ["CG_MCP_TOOLS"] = mode
        S._register_read_tools()
        res = []
        for tool, args in items:
            t0 = time.monotonic()
            try:
                r = await asyncio.wait_for(S.mcp.call_tool(tool, args), 120)
                res.append((len(text_of(r)), round(time.monotonic() - t0, 2), None))
            except Exception as e:                              # noqa: BLE001
                res.append((len(str(e)), round(time.monotonic() - t0, 2), str(e)[:120]))
        return res
    lean_items = [(c["name"], c["input"]) for c in calls]
    lean = asyncio.run(run("lean", lean_items))
    twins = [slim_twin(c["name"], c["input"]) for c in calls]
    idx = [i for i, t in enumerate(twins) if t]
    slim = asyncio.run(run("slim", [twins[i] for i in idx]))
    by = dict(zip(idx, slim))
    for i, c in enumerate(calls):
        s = by.get(i)
        out.append({"q": c["q"], "tool": c["name"], "lean": lean[i][0], "lean_s": lean[i][1],
                    "lean_err": lean[i][2], "slim": s[0] if s else 0, "slim_s": s[1] if s else 0,
                    "slim_tool": twins[i][0] if twins[i] else None, "slim_err": s[2] if s else None})
    json.dump(out, open(out_path, "w"))


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--run", required=True)
    ap.add_argument("--results", default="lean1")
    ap.add_argument("--arm", default="B")
    ap.add_argument("--out", required=True)
    ap.add_argument("--limit", type=int, default=0, help="questions (0 = all)")
    ap.add_argument("--worker", nargs=4, metavar=("HOME", "PROFILE", "CALLS", "OUT"))
    a = ap.parse_args()
    if a.worker:
        worker(*a.worker)
        return
    run = os.path.expanduser(a.run)
    if os.path.realpath(run).startswith(os.path.realpath(os.path.expanduser("~/.canongraph"))):
        raise SystemExit("refusing the owner's ~/.canongraph")
    sys.path.insert(0, os.path.join(REPO, "scripts", "eval", "round3"))
    sys.path.insert(0, os.path.join(REPO, "scripts", "eval"))
    import questions as Q
    qs = {q["id"]: q for q in Q.load()}
    recs = [json.loads(x) for x in open(os.path.join(run, "results", a.results, f"{a.arm}.jsonl"))]
    if a.limit:
        recs = recs[:a.limit]
    scratch = tempfile.mkdtemp(prefix="cg60replay-")
    home = os.path.join(scratch, "main")
    shutil.copytree(os.path.join(run, "homes", "main"), home)
    by_primary = {}
    for r in recs:
        primary = (qs.get(r["id"]) or {}).get("primary") or r.get("primary") or "fund"
        for t in r["tool_calls"]:
            by_primary.setdefault(primary, []).append({"q": r["id"], "name": t["name"], "input": t.get("input") or {}})
    rows = []
    env = dict(os.environ, PYTHONPATH=REPO)
    for primary, calls in sorted(by_primary.items()):
        cp, op = os.path.join(scratch, f"{primary}.calls.json"), os.path.join(scratch, f"{primary}.out.json")
        json.dump(calls, open(cp, "w"))
        subprocess.run([sys.executable, os.path.abspath(__file__), "--run", a.run, "--out", a.out,
                        "--worker", home, primary, cp, op], env=env, check=True)
        rows += json.load(open(op))
    shutil.rmtree(scratch, ignore_errors=True)
    json.dump(rows, open(a.out, "w"))
    summarize(rows, recs)


def summarize(rows, recs) -> None:
    import statistics
    lean, slim = sum(r["lean"] for r in rows), sum(r["slim"] for r in rows)
    per_q = {}
    for r in rows:
        d = per_q.setdefault(r["q"], [0, 0])
        d[0] += r["lean"]
        d[1] += r["slim"]
    print(f"calls {len(rows)}  questions {len(per_q)}")
    print(f"result chars  lean {lean}  slim {slim}  ({100 * slim / max(lean, 1):.1f}%)  "
          f"~tokens {lean // 4} -> {slim // 4}")
    print(f"per question median chars  lean {int(statistics.median(v[0] for v in per_q.values()))}  "
          f"slim {int(statistics.median(v[1] for v in per_q.values()))}")
    by_tool = {}
    for r in rows:
        d = by_tool.setdefault(r["tool"], [0, 0, 0])
        d[0] += 1
        d[1] += r["lean"]
        d[2] += r["slim"]
    for t, (n, l, s) in sorted(by_tool.items(), key=lambda x: -x[1][1]):
        print(f"  {t:18s} n={n:4d} lean={l:9d} slim={s:8d}")
    errs = [r for r in rows if r["slim_err"] or r["lean_err"]]
    print(f"errors: lean {sum(1 for r in rows if r['lean_err'])}  slim {sum(1 for r in rows if r['slim_err'])}")


if __name__ == "__main__":
    main()
