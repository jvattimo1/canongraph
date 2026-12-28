"""Round 5 runner: every TRACK x every arm; within a track the sessions run in order against one persistent
workspace (A: folder + notes; B2: one memory), each session a fresh agent process.

    # free dry run with a stub agent (RUN built by build5.py)
    python scripts/eval/round5/run5.py --run RUN --run-id s_oracle --agent stub-oracle

    # the real agent (PAID or subscription usage: needs Joe's go/no-go)
    python scripts/eval/round5/run5.py --run RUN --run-id r1 --agent claude --confirm-paid-run

Results: RUN/results/<run-id>/<arm>__<track>.jsonl, one line per session (a track is resumable as a whole: a
complete track is skipped, an incomplete one is discarded and rerun from its first session, because its
workspace no longer exists). Tracks: seq (p1..p6, 24 sessions) and cold_p4 / cold_p5 / cold_p6 (4 each).
Arms run concurrently (--workers). --max-total-usd stops the run (a partial run is reported, never decided on).
"""
from __future__ import annotations

import concurrent.futures as cf
import json
import os
import subprocess
import threading
import time
from typing import Any, Dict, List, Optional

import common5 as C
import agent as AG3            # noqa: E402  (round 3: path_violations)
import agent5 as AG
import arms4 as AR             # noqa: E402
import build5 as BU
import items5 as IT
import prompts5 as PR
import workspace5 as WS

HERE, REPO = C.HERE, C.REPO
RULES = os.path.join(HERE, "rules5.json")
ARMS5 = ("A", "B2", "B3")          # B3 (project ledger, cg64) is declared in arms4 / b3_spec.json


def run_meta(agent: str, settings: Dict[str, Any], arms: List[str], tracks: List[str]) -> Dict[str, Any]:
    def git(*a):
        try:
            return subprocess.run(["git", "-C", REPO, *a], capture_output=True, text=True).stdout.strip()
        except OSError:
            return ""
    frozen = os.path.join(HERE, "FROZEN5.json")
    return {"engine_commit": git("rev-parse", "HEAD"), "dirty": bool(git("status", "--porcelain")),
            "tracks_sha256": C.sha256_path(IT.OUT), "rules_sha256": C.sha256_path(RULES) if os.path.exists(RULES) else None,
            "prompt_hash": PR.prompt_hash(), "frozen_sha256": C.sha256_path(frozen) if os.path.exists(frozen) else None,
            "agent": agent, "arms": arms, "tracks": tracks, "settings": settings, "started": time.strftime("%F %T")}


def _trim(calls: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    for c in calls:
        s = json.dumps(c.get("input"))
        if len(s) > 3000:
            c["input"] = {"truncated": s[:3000]}
    return calls


NOTE_TOOLS = ("remember", "ingest_document", "ingest", "Write", "Edit")


def session_record(sess, track, arm, run_id, rec, voids, setup_s) -> Dict[str, Any]:
    calls = rec.get("tool_calls") or []
    notes = [c["name"] for c in calls if c["name"].split("__")[-1] in NOTE_TOOLS or
             (c["name"] == "Bash" and "notes" in json.dumps(c.get("input")))]
    return {"sid": sess["sid"], "project": sess["project"], "track": track, "arm": arm, "run_id": run_id,
            "text": rec.get("text") or "", "usage": rec.get("usage"), "cost_usd": rec.get("cost_usd"),
            "seconds": rec.get("seconds"), "setup_seconds": round(setup_s, 1), "n_tool_calls": len(calls),
            "model": rec.get("model"), "error": rec.get("error"), "voids": voids, "note_writes": len(notes),
            "tool_calls": _trim(calls)}


class Runner:
    def __init__(self, run: str, run_id: str, agent: str, arms: List[str], settings: Dict[str, Any],
                 max_total_usd: float, index, claude_bin: str = "claude"):
        C.refuse_owner(run)
        self.run, self.run_id, self.agent, self.arms = run, run_id, agent, arms
        self.settings, self.max_total_usd, self.index, self.claude_bin = settings, max_total_usd, index, claude_bin
        self.T = IT.load()
        self.out = os.path.join(run, "results", run_id)
        os.makedirs(self.out, exist_ok=True)
        self.lock = threading.Lock()
        self.spent = 0.0
        self.stopped = False
        self.scratch = os.path.join(run, "scratch")
        self.manifest = WS.load_manifest(run) if not agent.startswith("stub-") else None

    def path(self, arm: str, track: str) -> str:
        return os.path.join(self.out, f"{arm}__{track}.jsonl")

    def complete(self, arm: str, track: str) -> bool:
        p = self.path(arm, track)
        if not os.path.exists(p):
            return False
        recs = [json.loads(l) for l in open(p, encoding="utf-8") if l.strip()]
        ok = len(recs) == len(IT.track_sessions(self.T, track))
        if ok:
            with self.lock:
                self.spent += sum(float(r.get("cost_usd") or 0.0) for r in recs)
        else:
            os.remove(p)                                 # an incomplete track is rerun from the start
        return ok

    def one_track(self, arm: str, track: str) -> Dict[str, Any]:
        spec = AR.ready(arm)
        sessions = IT.track_sessions(self.T, track)
        recs: List[Dict[str, Any]] = []
        fh = open(self.path(arm, track), "w", encoding="utf-8")      # one line per session, written as it ends

        def keep(r):
            recs.append(r)
            fh.write(json.dumps(r) + "\n")
            fh.flush()
        if self.agent.startswith("stub-"):
            mem = AG.StubMemory(self.agent[5:])
            for s in sessions:
                ans = AG.stub_answer(self.T, s, track, mem, self.index)
                keep(session_record(s, track, arm, self.run_id, AG.stub_rec(ans, mem.kind), [], 0.0))
        else:
            ws = WS.TrackWorkspace(self.run, track, spec["kind"], self.scratch, self.manifest)
            try:
                cfg = (AR.mcp_config(arm, ws.home, C.PROFILE, os.path.join(ws.root, "mcp.json"))
                       if spec["kind"] == "mcp" else None)
                for s in sessions:
                    if self.stopped or self.spent >= self.max_total_usd:
                        self.stopped = True
                        break
                    t0 = time.monotonic()
                    folder = self.T["projects"][s["project"]]["folder"]
                    for b in s["lands"]:
                        ws.land(folder, b)
                    setup = time.monotonic() - t0
                    rec = AG.run_claude_session(s, track, arm, cwd=ws.cwd, mcp_config=cfg,
                                                claude_bin=self.claude_bin, settings=self.settings)
                    voids: List[str] = []
                    why = AR.exposure_ok(arm, rec)
                    if why:
                        voids.append(why)
                    if spec["kind"] == "files":
                        bad = AG3.path_violations(rec["tool_calls"], ws.cwd)
                        if bad:
                            voids.append(f"path outside folder {bad[:3]}")
                        t = ws.tampered()
                        if t:
                            voids.append(f"document files changed {t[:3]}")
                    if rec.get("error") == "usage_limit":
                        voids.append("usage_limit")
                    r = session_record(s, track, arm, self.run_id, rec, voids, setup)
                    keep(r)
                    with self.lock:
                        self.spent += float(r.get("cost_usd") or 0.0)
                    print(f"[{self.run_id} {arm} {track}] {s['sid']} {r['seconds']}s calls={r['n_tool_calls']} "
                          f"usd={r['cost_usd']} notes={r['note_writes']} err={r['error']} void={voids}", flush=True)
                    if "usage_limit" in voids:
                        self.stopped = True
                        break
            finally:
                ws.close()
        fh.close()
        return {"arm": arm, "track": track, "sessions": len(recs)}

    def go(self, tracks: List[str], workers: int = 2) -> Dict[str, Any]:
        jobs = [(a, t) for t in tracks for a in self.arms if not self.complete(a, t)]
        done = []
        with cf.ThreadPoolExecutor(max_workers=max(1, workers)) as ex:
            for fu in cf.as_completed([ex.submit(self.one_track, a, t) for a, t in jobs]):
                done.append(fu.result())
        return {"tracks_run": done, "spent_usd": round(self.spent, 4), "stopped": self.stopped}


def main(argv: Optional[List[str]] = None) -> None:
    import argparse
    ap = argparse.ArgumentParser()
    ap.add_argument("--run", required=True)
    ap.add_argument("--run-id", required=True)
    ap.add_argument("--agent", default="stub-oracle", choices=["claude"] + [f"stub-{k}" for k in AG.STUBS])
    ap.add_argument("--arms", default="A,B2")
    ap.add_argument("--tracks", default="seq,cold_p4,cold_p5,cold_p6")
    ap.add_argument("--max-total-usd", type=float, default=150.0)
    ap.add_argument("--model", default=AG.DEFAULTS["model"])
    ap.add_argument("--workers", type=int, default=2)
    ap.add_argument("--claude-bin", default="claude")
    ap.add_argument("--confirm-paid-run", action="store_true",
                    help="required with --agent claude: a real-agent run uses subscription/API usage")
    a = ap.parse_args(argv)
    if a.agent == "claude" and not a.confirm_paid_run:
        raise SystemExit("--agent claude uses paid/subscription usage: pass --confirm-paid-run after Joe's go/no-go")
    C.refuse_owner(a.run)
    arms = a.arms.split(",")
    for x in arms:
        AR.ready(x)
    tracks = a.tracks.split(",")
    T = IT.load()
    for t in tracks:
        if t not in T["tracks"]:
            raise SystemExit(f"unknown track {t!r}; tracks: {sorted(T['tracks'])}")
    settings = dict(AG.DEFAULTS, model=a.model)
    os.makedirs(os.path.join(a.run, "results", a.run_id), exist_ok=True)
    with open(os.path.join(a.run, "results", a.run_id, "meta.json"), "w", encoding="utf-8") as f:
        json.dump(run_meta(a.agent, settings, arms, tracks), f, indent=1)
    r = Runner(a.run, a.run_id, a.agent, arms, settings, a.max_total_usd, BU.index(a.run), a.claude_bin)
    print(json.dumps(r.go(tracks, a.workers)))


if __name__ == "__main__":
    main()
