"""Round 4 runner: every episode x every arm, sessions in order, one run id at a time.

    # free dry run with a stub agent (needs RUN built by build4.py corpora; memories only for real agents)
    python scripts/eval/round4/run4.py --run RUN --run-id dry --agent stub-oracle

    # the daily slice / the full set with the real agent (PAID or subscription usage: needs Joe's go/no-go)
    python scripts/eval/round4/run4.py --run RUN --run-id d1 --agent claude --slice --confirm-paid-run
    python scripts/eval/round4/run4.py --run RUN --run-id r1 --agent claude --confirm-paid-run

Results: RUN/results/<run-id>/<arm>.jsonl, one line per episode (resumable: done (episode, arm) pairs are
skipped). Per episode the arms run CONCURRENTLY; within an arm the sessions run in order, each a fresh
process. Episodes run in a fixed seeded order. --max-total-usd stops the run (a partial run is reported,
never decided on).
"""
from __future__ import annotations

import concurrent.futures as cf
import json
import os
import random
import shutil
import subprocess
import sys
import threading
import time
from typing import Any, Dict, List, Optional

import common  # noqa: F401
import agent as AG3            # noqa: E402
import agent4 as AG            # noqa: E402
import arms4 as AR             # noqa: E402
import episodes as EP          # noqa: E402
import mirror as MI            # noqa: E402
import prompts4 as PR          # noqa: E402
import prompts_a0 as PA0       # noqa: E402
import rawfolder as RF         # noqa: E402
import workspace as WS         # noqa: E402

HERE, REPO = common.HERE, common.REPO
ORDER_SEED = 20261023
SLICE = os.path.join(HERE, "slice.json")
RULES = os.path.join(HERE, "rules4.json")


def _qnum(ep: Dict[str, Any]) -> int:
    """Parity source for the noisy stub: a hash of the episode id (uniform within every group)."""
    import hashlib
    return hashlib.sha256(ep["id"].encode()).digest()[0]


def order(eps: List[Dict[str, Any]], run_id: str) -> List[Dict[str, Any]]:
    out = sorted(eps, key=lambda e: e["id"])
    random.Random(f"{ORDER_SEED}-{run_id}").shuffle(out)
    return out


def run_meta(agent: str, settings: Dict[str, Any], arms: List[str]) -> Dict[str, Any]:
    def git(*a):
        try:
            return subprocess.run(["git", "-C", REPO, *a], capture_output=True, text=True).stdout.strip()
        except OSError:
            return ""
    frozen = os.path.join(HERE, "FROZEN.json")
    return {"engine_commit": git("rev-parse", "HEAD"), "dirty": bool(git("status", "--porcelain")),
            "episodes_sha256": common.sha256_path(EP.OUT), "rules_sha256": common.sha256_path(RULES),
            "slice_sha256": common.sha256_path(SLICE), "prompt_hash": PR.prompt_hash(),
            "frozen_sha256": common.sha256_path(frozen) if os.path.exists(frozen) else None,
            "agent": agent, "arms": arms, "settings": settings, "started": time.strftime("%F %T"),
            **({"a0_prompt_hash": PA0.prompt_hash(), "a0_environment": RF.environment()}
               if any(AR.ARMS4[a].get("prompt") == "a0" for a in arms) else {})}


def _trim_calls(calls: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    for c in calls:
        s = json.dumps(c.get("input"))
        if len(s) > 4000:
            c["input"] = {"truncated": s[:4000]}
    return calls


def aggregate(ep: Dict[str, Any], arm: str, run_id: str, recs: List[Dict[str, Any]], voids: List[str]) -> Dict[str, Any]:
    fin = recs[-1]

    def tot(k):
        return sum(float(((r.get("usage") or {}).get("total") if k == "tokens" else r.get(k)) or 0.0) for r in recs)
    calls = [c for r in recs for c in r["tool_calls"]]
    wrote = [c["name"] for r in recs[:-1] for c in r["tool_calls"]
             if c["name"] in ("ingest_document", "ingest", "Write", "Edit") or
             (c["name"] == "Bash" and "notes" in json.dumps(c.get("input")))]
    return {"id": ep["id"], "group": ep["group"], "arm": arm, "run_id": run_id, "n_sessions": len(recs),
            "text": fin.get("text") or "", "usage": fin.get("usage"), "cost_usd": fin.get("cost_usd"),
            "seconds": fin.get("seconds"), "n_tool_calls": len(fin["tool_calls"]), "model": fin.get("model"),
            "error": fin.get("error"),
            "ep_tokens": tot("tokens"), "ep_cost_usd": tot("cost_usd"), "ep_seconds": tot("seconds"),
            "ep_tool_calls": len(calls), "saved_notes": bool(wrote), "note_writes": len(wrote),
            "tool_calls": _trim_calls(calls), "voids": voids,
            "sessions": [{"n": i + 1, "seconds": r.get("seconds"), "usage": r.get("usage"),
                          "cost_usd": r.get("cost_usd"), "n_tool_calls": len(r["tool_calls"]),
                          "error": r.get("error"), "text": (r.get("text") or "")[:3000]}
                         for i, r in enumerate(recs)]}


class Runner:
    def __init__(self, run: str, run_id: str, agent: str, arms: List[str], settings: Dict[str, Any],
                 max_total_usd: float, index, claude_bin: str = "claude"):
        common.refuse_owner(run)
        self.run, self.run_id, self.agent, self.arms = run, run_id, agent, arms
        self.settings, self.max_total_usd, self.index, self.claude_bin = settings, max_total_usd, index, claude_bin
        self.out = os.path.join(run, "results", run_id)
        os.makedirs(self.out, exist_ok=True)
        self.lock = threading.Lock()
        self.spent = 0.0
        self.done = {a: self._done(a) for a in arms}
        self.scratch = os.path.join(run, "scratch")
        os.makedirs(self.scratch, exist_ok=True)
        raw = any(AR.ARMS4[a].get("text_mirror") is False for a in arms)
        self.manifest = WS.load_manifest(run) if (not agent.startswith("stub-") or raw) else None

    def _done(self, arm: str) -> set:
        p = os.path.join(self.out, f"{arm}.jsonl")
        out = set()
        if os.path.exists(p):
            for ln in open(p, encoding="utf-8"):
                if ln.strip():
                    d = json.loads(ln)
                    self.spent += float(d.get("ep_cost_usd") or 0.0)
                    out.add(d["id"])
        return out

    def _probe_raw(self, ep: Dict[str, Any], spec: Dict[str, Any]) -> List[str]:
        ws = WS.Workspace(self.run, ep, spec["kind"], self.scratch, self.manifest, arm_spec=spec)
        try:
            for s in ep["sessions"]:
                if s.get("pre"):
                    ws.apply_pre(s["pre"])
            return [f"s0: {w}" for w in RF.exposure(ws.cwd, AG.system_prompt_for(spec, ep["deal"]),
                                                    [os.path.join(ws.deal, r) for r in ws.files])]
        finally:
            ws.close()

    def _cfg(self, arm: str, ws: WS.Workspace) -> str:
        return AR.mcp_config(arm, ws.home, ws.deal, os.path.join(ws.root, "mcp.json"))

    def one(self, ep: Dict[str, Any], arm: str, qnum: int) -> Dict[str, Any]:
        spec = AR.ready(arm)
        voids: List[str] = []
        recs: List[Dict[str, Any]] = []
        setup = 0.0
        if self.agent.startswith("stub-"):
            for i in range(len(ep["sessions"])):
                recs.append(AG.stub_session(ep, i, self.agent[5:], self.index, qnum))
            if spec.get("text_mirror") is False:                  # free exposure probe: an A0 workspace holds no mirror
                voids += self._probe_raw(ep, spec)
        else:
            ws = WS.Workspace(self.run, ep, spec["kind"], self.scratch, self.manifest, arm_spec=spec)
            try:
                cfg = self._cfg(arm, ws) if spec["kind"] == "mcp" else None
                if spec.get("text_mirror") is False:
                    voids += [f"s0: {w}" for w in RF.exposure(ws.cwd, AG.system_prompt_for(spec, ep["deal"]),
                                                              [os.path.join(ws.deal, r) for r in ws.files])]
                for i, s in enumerate(ep["sessions"]):
                    if s.get("pre"):
                        t_pre = time.monotonic()
                        ws.apply_pre(s["pre"])
                        setup += time.monotonic() - t_pre          # landing new versions is setup, not question time
                    rec = AG.run_claude_session(ep, i, arm, cwd=ws.cwd, mcp_config=cfg,
                                                claude_bin=self.claude_bin, settings=self.settings)
                    recs.append(rec)
                    why = AR.exposure_ok(arm, rec)
                    if why:
                        voids.append(f"s{i + 1}: {why}")
                    if spec.get("text_mirror") is False:           # nothing a session did may have created a mirror
                        voids += [f"s{i + 1}: {w}" for w in RF.exposure(ws.cwd, "", None) if w.startswith("mirror-like")
                                  and not any(m in w for m in ("notes/",))]
                    if spec["kind"] == "files":
                        bad = AG3.path_violations(rec["tool_calls"], ws.cwd)
                        if bad:
                            voids.append(f"s{i + 1}: path outside folder {bad[:3]}")
                        t = ws.tampered()
                        if t:
                            voids.append(f"s{i + 1}: document files changed {t[:3]}")
                    if rec.get("error") == "usage_limit":
                        voids.append(f"s{i + 1}: usage_limit")
                        break
            finally:
                ws.close()
        rec = aggregate(ep, arm, self.run_id, recs, voids)
        rec["setup_seconds"] = round(setup, 1)
        with self.lock:
            self.spent += float(rec.get("ep_cost_usd") or 0.0)
            with open(os.path.join(self.out, f"{arm}.jsonl"), "a", encoding="utf-8") as f:
                f.write(json.dumps(rec) + "\n")
        return rec

    def go(self, eps: List[Dict[str, Any]], workers: int = 2) -> Dict[str, Any]:
        n = 0
        for i, ep in enumerate(order(eps, self.run_id)):
            if self.spent >= self.max_total_usd:
                print(f"STOP: spend {self.spent:.2f} reached the cap {self.max_total_usd}", flush=True)
                break
            todo = [a for a in self.arms if ep["id"] not in self.done[a]]
            with cf.ThreadPoolExecutor(max_workers=max(1, min(workers, len(todo) or 1))) as ex:
                futs = {ex.submit(self.one, ep, a, _qnum(ep)): a for a in todo}
                for fu in cf.as_completed(futs):
                    r = fu.result()
                    n += 1
                    print(f"[{self.run_id} {i + 1}/{len(eps)} {r['arm']}] {ep['id']} sessions={r['n_sessions']} "
                          f"{r['ep_seconds']}s calls={r['ep_tool_calls']} usd={r['ep_cost_usd']} "
                          f"err={r['error']} void={r['voids']}", flush=True)
        return {"records": n, "spent_usd": round(self.spent, 4)}


def select(eps: List[Dict[str, Any]], only: Optional[str], groups: Optional[str], use_slice: bool) -> List[Dict[str, Any]]:
    if use_slice:
        want = set(json.load(open(SLICE, encoding="utf-8"))["ids"])
        eps = [e for e in eps if e["id"] in want]
    if only:
        want = set(only.split(","))
        eps = [e for e in eps if e["id"] in want]
    if groups:
        want = set(groups.split(","))
        eps = [e for e in eps if e["group"] in want]
    return eps


def main(argv: Optional[List[str]] = None) -> None:
    import argparse
    ap = argparse.ArgumentParser()
    ap.add_argument("--run", required=True)
    ap.add_argument("--run-id", required=True)
    ap.add_argument("--agent", default="stub-oracle",
                    choices=["claude", "stub-oracle", "stub-null", "stub-noisy", "stub-amnesiac"])
    ap.add_argument("--arms", default="A,B")
    ap.add_argument("--only", default=None, help="comma-separated episode ids")
    ap.add_argument("--groups", default=None, help="comma-separated group letters, e.g. S,T")
    ap.add_argument("--slice", action="store_true", help="the fixed 20-episode daily slice (slice.json)")
    ap.add_argument("--max-total-usd", type=float, default=150.0)
    ap.add_argument("--model", default=AG.DEFAULTS["model"])
    ap.add_argument("--workers", type=int, default=2)
    ap.add_argument("--claude-bin", default="claude")
    ap.add_argument("--confirm-paid-run", action="store_true",
                    help="required with --agent claude: a real-agent run uses subscription/API usage")
    a = ap.parse_args(argv)
    if a.agent == "claude" and not a.confirm_paid_run:
        raise SystemExit("--agent claude uses paid/subscription usage: pass --confirm-paid-run after Joe's go/no-go")
    common.refuse_owner(a.run)
    arms = a.arms.split(",")
    for x in arms:
        AR.ready(x)
    eps = select(EP.load(), a.only, a.groups, a.slice)
    settings = dict(AG.DEFAULTS, model=a.model)
    roots = {c: os.path.join(a.run, "corpora", c) for c in common.DEALS if os.path.isdir(os.path.join(a.run, "corpora", c))}
    index = MI.CorpusIndex(roots)
    os.makedirs(os.path.join(a.run, "results", a.run_id), exist_ok=True)
    with open(os.path.join(a.run, "results", a.run_id, "meta.json"), "w", encoding="utf-8") as f:
        json.dump(run_meta(a.agent, settings, arms), f, indent=1)
    r = Runner(a.run, a.run_id, a.agent, arms, settings, a.max_total_usd, index, a.claude_bin)
    print(json.dumps(r.go(eps, a.workers)))


if __name__ == "__main__":
    main()
