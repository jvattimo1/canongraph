"""Stage 8 — performance budgets: measured and REPORTED; the gate fails only on a gross regression.

    python scripts/gate/perf.py --bin <frozen cg-sidecar> [--result out.json]

  cold start      time from spawn to /ready in a fresh HOME (median of 3)
  ingest          the app e2e corpus (desktop/app/e2e/corpus), file by file through
                  /ingest_file: total time until the last ingest RETURNED (searchable), and until
                  background extraction is idle (graph-ready)
  search          p50 / p95 over 50 queries drawn from the corpus, reranked (what Ask sends)
  memory          the engine's resident set after all of the above
  interactive     cg31: every interactive route's p95 on a synthetic memory at the owner's scale
                  (≥7,000 entities, ≥13,000 findings, another connection writing between rounds —
                  scripts/bench_interactive.py), against that script's per-route budgets

Budgets are (warn, fail) pairs — the warn line is roughly 2x what a healthy build measures on an
M-series Mac, the fail line is where something is clearly broken (a model reloading per request,
a lost index, a runaway cache). They are generous on purpose: this stage exists to catch
the order-of-magnitude regression, not to gate on noise.
"""
from __future__ import annotations

import argparse
import os
import re
import statistics
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))))
from scripts.gate.common import REPO, Checks, Engine, mktemp, stage_main  # noqa: E402

CORPUS = os.path.join(REPO, "desktop", "app", "e2e", "corpus")
BUDGETS = {                       # metric: (warn above, fail above)
    # measured on the 2.1 build (M-series, 36 GB): 0.6 s · 0.9 s · 12 s · 79 ms · 102 ms · 1.8 GB
    "cold_start_s": (3.0, 15.0),
    "ingest_return_s": (10.0, 60.0),
    "graph_ready_s": (60.0, 600.0),
    "search_p50_ms": (250.0, 1500.0),
    "search_p95_ms": (500.0, 3000.0),
    "rss_mb": (2500.0, 5000.0),
}


def queries(n: int = 50):
    out = []
    for f in sorted(os.listdir(CORPUS)):
        if not f.endswith((".md", ".txt")):
            continue
        text = open(os.path.join(CORPUS, f), encoding="utf-8").read()
        for s in re.split(r"(?<=[.!?])\s+|\n+", text):
            words = re.findall(r"[A-Za-z][A-Za-z0-9$%'-]+", s)
            if len(words) >= 6:
                out.append(" ".join(words[:7]))
    step = max(1, len(out) // n)
    return out[::step][:n]


def judge(checks: Checks, name: str, key: str, value, unit: str) -> None:
    warn, fail = BUDGETS[key]
    status = "fail" if value > fail else ("warn" if value > warn else "pass")
    checks.add(name, status, f"{value:g} {unit} (budget: warn > {warn:g}, fail > {fail:g})",
               **{key: value})
    checks.metrics[key] = value


def perf(checks: Checks, args) -> None:
    env = {"HF_HOME": args.hf_home} if args.hf_home else {}
    starts = []
    for _ in range(3):
        e = Engine(binary=args.bin, python=args.python, spotter=False, extra_env=env)
        e.start()
        starts.append(e.ready_ms / 1000)
        e.stop()
    judge(checks, "cold start (median of 3)", "cold_start_s", round(statistics.median(starts), 2), "s")

    work = mktemp("cg-gate-perf-")
    import shutil
    docs = []
    for f in sorted(os.listdir(CORPUS)):
        if not f.startswith("."):
            shutil.copy(os.path.join(CORPUS, f), os.path.join(work, f))
            docs.append(os.path.join(work, f))
    eng = Engine(binary=args.bin, python=args.python, ingest_roots=[work], extra_env=env,
                 log_path=args.engine_log)
    eng.start()
    try:
        t0 = time.monotonic()
        for d in docs:
            eng.post("/api/v1/ingest_file", {"path": d}, timeout=900)
        ingest = time.monotonic() - t0
        judge(checks, f"ingest {len(docs)} files — returned (searchable)", "ingest_return_s",
              round(ingest, 1), "s")
        eng.wait_extraction_idle(timeout=1800)
        judge(checks, f"ingest {len(docs)} files — graph-ready (extraction idle)", "graph_ready_s",
              round(time.monotonic() - t0, 1), "s")
        qs = queries(50)
        eng.post("/api/v1/search", {"query": "warm up", "rerank": True})
        lat = []
        for q in qs:
            t = time.monotonic()
            eng.post("/api/v1/search", {"query": q, "rerank": True, "top_k": 8})
            lat.append((time.monotonic() - t) * 1000)
        lat.sort()
        p50 = round(statistics.median(lat))
        p95 = round(lat[min(len(lat) - 1, int(0.95 * len(lat)))])
        judge(checks, f"search p50 over {len(lat)} queries (reranked)", "search_p50_ms", p50, "ms")
        judge(checks, f"search p95 over {len(lat)} queries (reranked)", "search_p95_ms", p95, "ms")
        rss = eng.rss_mb()
        if rss is not None:
            judge(checks, "engine resident memory after ingest + search", "rss_mb", rss, "MB")
    finally:
        eng.stop()
    interactive(checks, args)


def interactive(checks: Checks, args) -> None:
    """cg31 — the interactive routes at the owner's scale (the review queue, the schema and its
    plan, a dossier, the activity feed, conflicts and their resolutions, the graph view)."""
    import json
    import subprocess
    out = os.path.join(mktemp("cg-gate-interactive-"), "bench.json")
    script = os.path.join(REPO, "scripts", "bench_interactive.py")
    r = subprocess.run([args.python, script, "--scale", "3", "--findings", "13000", "--rounds", "3",
                        "--json", out], capture_output=True, text=True, timeout=3600)
    if not os.path.exists(out):
        checks.add("interactive routes at scale", "fail",
                   f"the bench did not finish: {(r.stderr or r.stdout)[-400:]}")
        return
    rep = json.load(open(out))
    for name, v in rep["routes"].items():
        checks.add(f"interactive p95 — {name}", "pass" if v["ok"] else "fail",
                   f"{v['p95']:g} s (p50 {v['p50']:g} s, budget {v['budget']:g} s)")
        checks.metrics[f"interactive_{name}_p95_s"] = v["p95"]


def _parser():
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--bin")
    ap.add_argument("--python", default=sys.executable)
    ap.add_argument("--hf-home")
    ap.add_argument("--engine-log")
    return ap


if __name__ == "__main__":
    stage_main(perf, _parser)
