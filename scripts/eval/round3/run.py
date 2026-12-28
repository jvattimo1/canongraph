"""Round 3 runner: every question x every arm, one run id at a time.

    python scripts/eval/round3/run.py --run RUN --run-id r1 --agent claude        # PAID — needs go/no-go
    python scripts/eval/round3/run.py --run RUN --run-id dry --agent stub-oracle  # free dry run

RUN must hold corpora/ (build.py corpora), homes/main (B, C) and homes/ai_schema (D) for the
CanonGraph arms. Results: RUN/results/<run-id>/<arm>.jsonl (resumable: done (question, arm) pairs
are skipped). Per question, the arms run CONCURRENTLY (shared machine load); questions run in a
fixed seeded order. --max-total-usd stops the run (a partial run is reported, never decided on).
"""
from __future__ import annotations

import concurrent.futures as cf
import hashlib
import json
import os
import random
import shutil
import subprocess
import sys
import tempfile
import threading
import time
from typing import Any, Dict, List, Optional

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.dirname(os.path.dirname(os.path.dirname(HERE)))
for p in (REPO, HERE):
    if p not in sys.path:
        sys.path.insert(0, p)

import agent as AG            # noqa: E402
import arms as AR             # noqa: E402
import mirror as MI           # noqa: E402
import prompts as PR          # noqa: E402
import questions as QS        # noqa: E402

ORDER_SEED = 20261022


def sha256_path(p: str) -> str:
    return hashlib.sha256(open(p, "rb").read()).hexdigest()


def run_meta(run: str, agent: str, settings: Dict[str, Any]) -> Dict[str, Any]:
    def git(*a):
        try:
            return subprocess.run(["git", "-C", REPO, *a], capture_output=True, text=True).stdout.strip()
        except OSError:
            return ""
    ver = ""
    if agent == "claude":
        try:
            ver = subprocess.run(["claude", "--version"], capture_output=True, text=True).stdout.strip()
        except OSError:
            ver = "?"
    return {"engine_commit": git("rev-parse", "HEAD"), "dirty": bool(git("status", "--porcelain")),
            "questions_sha256": sha256_path(QS.OUT), "rules_sha256": sha256_path(os.path.join(HERE, "rules.json")),
            "worlds_sha256": sha256_path(os.path.join(HERE, "worlds.json")), "prompt_hash": PR.prompt_hash(),
            "agent": agent, "settings": settings, "claude_version": ver, "started": time.strftime("%F %T")}


def order(qs: List[Dict[str, Any]], run_id: str) -> List[Dict[str, Any]]:
    out = sorted(qs, key=lambda q: q["id"])
    random.Random(f"{ORDER_SEED}-{run_id}").shuffle(out)
    return out


def exposure_ok(arm: str, rec: Dict[str, Any]) -> Optional[str]:
    """None when the tools the model was shown fit the arm; else the reason to void."""
    shown = rec.get("tools_exposed")
    if shown is None:
        return None if str(rec.get("model", "")).startswith("stub") else "no init event"
    spec = AR.ARMS[arm]
    if spec["kind"] == "files":
        extra = [t for t in shown if t not in spec["builtin_tools"]]
        return f"unexpected tools {extra}" if extra else None
    mine = [t.split("__")[-1] for t in shown if t.startswith(f"mcp__{AR.MCP_NAME}__")]
    other = [t for t in shown if not t.startswith(f"mcp__{AR.MCP_NAME}__")]
    if other:
        return f"non-MCP tools shown {other[:5]}"
    if arm == "C" and set(mine) & set(AR.GRAPH_VERBS):
        return f"graph verbs shown in C {sorted(set(mine) & set(AR.GRAPH_VERBS))}"
    if set(mine) & set(AR.HIDDEN_ALL):
        return "hidden verb shown"
    return None


class Runner:
    def __init__(self, run: str, run_id: str, agent: str, arms: List[str], settings: Dict[str, Any],
                 max_total_usd: float, index):
        self.run, self.run_id, self.agent, self.arms = run, run_id, agent, arms
        self.settings, self.max_total_usd, self.index = settings, max_total_usd, index
        self.out = os.path.join(run, "results", run_id)
        os.makedirs(self.out, exist_ok=True)
        self.lock = threading.Lock()
        self.spent = 0.0
        self.done = {a: self._done(a) for a in arms}
        self.scratch = os.path.join(run, "scratch")
        os.makedirs(self.scratch, exist_ok=True)

    def _done(self, arm: str) -> set:
        p = os.path.join(self.out, f"{arm}.jsonl")
        if not os.path.exists(p):
            return set()
        out = set()
        for ln in open(p, encoding="utf-8"):
            if ln.strip():
                d = json.loads(ln)
                self.spent += float(d.get("cost_usd") or 0.0)     # a resumed run keeps its spend
                out.add(d["id"])
        return out

    def _cfg(self, arm: str, primary: str) -> str:
        home = os.path.join(self.run, "homes", "ai_schema" if arm == "D" else "main")
        path = os.path.join(self.run, "mcp", f"{arm}_{primary}.json")
        os.makedirs(os.path.dirname(path), exist_ok=True)
        if not os.path.exists(path):
            AR.mcp_config(arm, home, primary, path)
        return path

    def one(self, q: Dict[str, Any], arm: str, qnum: int) -> Dict[str, Any]:
        voids: List[str] = []
        if self.agent.startswith("stub-"):
            rec = AG.stub_run(q, arm, self.agent[5:], self.index, qnum)
        elif AR.ARMS[arm]["kind"] == "files":
            cwd = AG.fresh_clone(os.path.join(self.run, "corpora"), self.scratch)
            try:
                rec = AG.run_claude(q, arm, cwd=cwd, mcp_config=None, settings=self.settings)
                bad = AG.path_violations(rec["tool_calls"], cwd)
                if bad:
                    voids.append(f"path outside corpus: {bad[:3]}")
            finally:
                shutil.rmtree(cwd, ignore_errors=True)
        else:
            cwd = tempfile.mkdtemp(prefix=f"r3{arm}-", dir=self.scratch)
            rec = AG.run_claude(q, arm, cwd=cwd, mcp_config=self._cfg(arm, q["primary"]), settings=self.settings)
            shutil.rmtree(cwd, ignore_errors=True)
        why = exposure_ok(arm, rec)
        if why:
            voids.append(why)
        if rec.get("error") in ("usage_limit",):
            voids.append(rec["error"])
        graph = sorted({v for c in rec["tool_calls"] for v in AR.is_graph_call(c["name"], c.get("input"))})
        rec.update({"id": q["id"], "set": q["set"], "arm": arm, "run_id": self.run_id,
                    "n_tool_calls": len(rec["tool_calls"]), "graph_verbs": graph, "graph_used": bool(graph),
                    "voids": voids})
        for c in rec["tool_calls"]:                 # keep the record small
            s = json.dumps(c.get("input"))
            if len(s) > 4000:
                c["input"] = {"truncated": s[:4000]}
        with self.lock:
            self.spent += float(rec.get("cost_usd") or 0.0)
            with open(os.path.join(self.out, f"{arm}.jsonl"), "a", encoding="utf-8") as f:
                f.write(json.dumps(rec) + "\n")
        return rec

    def go(self, qs: List[Dict[str, Any]], workers: int = 4) -> Dict[str, Any]:
        n = 0
        for i, q in enumerate(order(qs, self.run_id)):
            if self.spent >= self.max_total_usd:
                print(f"STOP: spend {self.spent:.2f} reached the cap {self.max_total_usd}", flush=True)
                break
            todo = [a for a in self.arms if q["id"] not in self.done[a]]
            with cf.ThreadPoolExecutor(max_workers=max(1, min(workers, len(todo) or 1))) as ex:
                futs = {ex.submit(self.one, q, a, i): a for a in todo}
                for fu in cf.as_completed(futs):
                    r = fu.result()
                    n += 1
                    print(f"[{self.run_id} {i + 1}/{len(qs)} {r['arm']}] {q['id']} {r['seconds']}s "
                          f"calls={r['n_tool_calls']} usd={r.get('cost_usd')} err={r.get('error')} "
                          f"void={r['voids']}", flush=True)
        return {"records": n, "spent_usd": round(self.spent, 4)}


def main(argv: Optional[List[str]] = None) -> None:
    import argparse
    ap = argparse.ArgumentParser()
    ap.add_argument("--run", required=True)
    ap.add_argument("--run-id", required=True)
    ap.add_argument("--agent", default="stub-oracle",
                    choices=["claude", "stub-oracle", "stub-null", "stub-noisy"])
    ap.add_argument("--lean", action="store_true",
                    help="Amendment 1: arms A,B,D on S1+S2+S7, spend cap from rules.json (lean), then score")
    ap.add_argument("--arms", default=None, help="default A,B,C,D (A,B,D with --lean)")
    ap.add_argument("--only", default=None, help="comma-separated question ids")
    ap.add_argument("--sets", default=None, help="comma-separated sets, e.g. S1,S7")
    ap.add_argument("--max-total-usd", type=float, default=None, help="default 420 (lean: rules.json)")
    ap.add_argument("--model", default=AG.DEFAULTS["model"])
    ap.add_argument("--workers", type=int, default=4)
    a = ap.parse_args(argv)
    if os.path.realpath(a.run).startswith(os.path.realpath(os.path.expanduser("~/.canongraph"))):
        raise SystemExit("refusing ~/.canongraph")
    lean = json.load(open(os.path.join(HERE, "rules.json")))["lean"] if a.lean else None
    if lean:
        a.arms = a.arms or ",".join(lean["arms"])
        a.sets = a.sets or ",".join(lean["sets"])
        a.max_total_usd = a.max_total_usd if a.max_total_usd is not None else lean["max_total_usd"]
    a.arms = a.arms or "A,B,C,D"
    a.max_total_usd = a.max_total_usd if a.max_total_usd is not None else 420.0
    qs = QS.load()
    if a.only:
        want = set(a.only.split(","))
        qs = [q for q in qs if q["id"] in want]
    if a.sets:
        want = set(a.sets.split(","))
        qs = [q for q in qs if q["set"] in want]
    settings = dict(AG.DEFAULTS, model=a.model)
    roots = {c: os.path.join(a.run, "corpora", c) for c in ("fund", "deal_a", "deal_b")
             if os.path.isdir(os.path.join(a.run, "corpora", c))}
    index = MI.CorpusIndex(roots)
    meta = run_meta(a.run, a.agent, settings)
    os.makedirs(os.path.join(a.run, "results", a.run_id), exist_ok=True)
    with open(os.path.join(a.run, "results", a.run_id, "meta.json"), "w", encoding="utf-8") as f:
        json.dump(meta, f, indent=1)
    r = Runner(a.run, a.run_id, a.agent, a.arms.split(","), settings, a.max_total_usd, index)
    print(json.dumps(r.go(qs, a.workers)))
    if lean:                                  # one command: the run, then the lean scorecard
        import score as SC
        SC.main(["--run", a.run, "--run-ids", a.run_id, "--lean",
                 "--judge", "claude" if a.agent == "claude" else "stub"])


if __name__ == "__main__":
    main()
