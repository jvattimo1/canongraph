"""The KPI scorecard: one command, the same measures, any checkout.

    python scripts/eval/scorecard/run.py --repo CHECKOUT --tag NAME [--parts figures,recall,entities,calls]
    python scripts/eval/scorecard/run.py --compare TAG_A TAG_B

Writes ~/.local/share/canongraph-eval/scorecard/<TAG>/scorecard.json and scorecard.md. Fictional
data only. The agent A/B against Claude + grep is deliberately not here: it is a pre-registered run
of its own, so its row carries the date of the last one.

Figures and conflicts are reported per set. `dev` was tuned on and `heldout` and `exam2` are used
exams: all three are regression checks now. An improvement claim needs a new sealed exam.
"""
from __future__ import annotations

import argparse
import glob
import json
import os
import shutil
import subprocess
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(os.path.dirname(os.path.dirname(HERE)))
EVAL = os.path.expanduser("~/.local/share/canongraph-eval")
OUT = os.path.join(EVAL, "scorecard")
SET = os.path.join(EVAL, "figset", "set")
DEALFLOW = os.path.join(EVAL, "realeval", "dealflow", "corpus")
GLINER = os.path.join(ROOT, "..", "cg82-glinerspike", "scripts", "eval", "glinerspike")
SPLITS = ("dev", "heldout", "exam2", "exam3")
LAST_AB = {"when": "2026-10-21", "correct": "13/14 vs 14/14 files + grep", "speed": "about 2x faster", "tokens": "about 2x more"}
PART_TIMEOUT = 3600


def run(cmd, env, timeout=PART_TIMEOUT):
    """stdout of one step; the step's last line is its JSON result."""
    r = subprocess.run(cmd, env=env, capture_output=True, text=True, timeout=timeout, cwd=env.get("CG_SCORE_CWD"))
    if r.returncode != 0:
        raise RuntimeError(f"{os.path.basename(cmd[1])}: {(r.stderr or r.stdout)[-400:]}")
    return r.stdout


def last_json(text):
    return json.loads([ln for ln in text.strip().splitlines() if ln.startswith("{")][-1])


def base_env(repo, home):
    return {"PATH": os.environ["PATH"], "HOME": os.environ["HOME"], "PYTHONPATH": repo, "CG_SCORE_REPO": repo,
            "CANONGRAPH_HOME": os.path.realpath(home), "CG_SPOTTER": "on", "CG_DEFAULT_TEMPLATE": "universal",
            "CG_CONDUCTOR": "off", "CG_EXTRACTION_MODE": "background", "CG_ONNX_THREADS": "2", "OMP_NUM_THREADS": "2",
            "CG_INGEST_ROOTS": os.path.realpath(EVAL), "CG_QUESTION_LOG": "off"}


def part_figures(repo, work):
    out = {}
    py = sys.executable
    for split in SPLITS:
        home = os.path.join(work, "homes", split)
        shutil.rmtree(home, ignore_errors=True)
        os.makedirs(home)
        env = base_env(repo, home)
        ingest = []
        for wd in sorted(glob.glob(os.path.join(SET, split, "*"))):
            files = sorted(glob.glob(os.path.join(wd, "docs", "*.pdf")))
            topo = os.path.join(repo, "topologies", "universal.yaml")
            ingest.append(last_json(run([py, os.path.join(HERE, "ingest_timed.py"), os.path.basename(wd), topo] + files, env)))
        fj = os.path.join(work, f"fig_{split}.json")
        rj = os.path.join(work, f"read_{split}.json")
        run([py, os.path.join(ROOT, "scripts/eval/figset/fig_score.py"), "--home", home, "--root", SET, "--split", split, "--json", fj], env)
        run([py, os.path.join(ROOT, "scripts/eval/figset/read_score.py"), "--root", SET, "--split", split, "--json", rj], env)
        t = json.load(open(fj))["total"]
        cells = json.load(open(rj))["summary"]["table_cells"]["ALL"]
        wd = sorted(glob.glob(os.path.join(SET, split, "*")))[0]
        lat = last_json(run([py, os.path.join(HERE, "latency.py"), os.path.basename(wd), os.path.join(wd, "gold.json")], env))
        out[split] = {"figures": t, "cells_right": cells["unit_ok"], "cells": cells["n"], "latency": lat, "ingest": {
            "files": sum(i["files"] for i in ingest), "pages": sum(i["pages"] for i in ingest),
            "failed": sum(i["failed"] for i in ingest), "searchable_s": round(sum(i["searchable_s"] for i in ingest), 1),
            "extracted_s": round(sum(i["extracted_s"] for i in ingest), 1)}}
    return out


def part_recall(repo, work):
    """Document-level recall over the deal-flow corpus (fictional), no model."""
    home = os.path.join(work, "homes", "recall")
    shutil.rmtree(home, ignore_errors=True)
    os.makedirs(home)
    env = base_env(repo, home)
    script = os.path.join(repo, "scripts/eval/retrieval_metric.py")
    t0 = time.monotonic()
    run([sys.executable, script, "build", "--corpus", DEALFLOW, "--home", home], env)
    built = time.monotonic() - t0
    j = os.path.join(work, "recall.json")
    run([sys.executable, script, "run", "--home", home, "--questions", os.path.join(repo, "tests/eval/dealflow/questions.yaml"), "--json", j], env)
    r = json.load(open(j))
    return {**{k: r.get(k) for k in ("n", "recall@1", "recall@5", "recall@10", "coverage@10", "mrr")}, "build_s": round(built, 1)}


def part_entities(repo, work):
    """GLiNER on the labelled held-out passages. The harness lives on cg82/glinerspike."""
    if not os.path.isdir(GLINER):
        return {"skipped": "cg82-glinerspike worktree missing"}
    env = base_env(repo, os.path.join(work, "homes", "entities"))
    os.makedirs(env["CANONGRAPH_HOME"], exist_ok=True)
    env["CG_SCORE_CWD"] = GLINER
    run([sys.executable, "run_extract.py", "--set", "heldout", "--variant", "shipped"], env)
    j = os.path.join(work, "entities.json")
    run([sys.executable, "score.py", "--set", "heldout", "shipped", "--json", j], env)
    return json.load(open(j))


def part_calls(repo, work):
    env = base_env(repo, os.path.join(work, "homes", "calls"))
    os.makedirs(env["CANONGRAPH_HOME"], exist_ok=True)
    env["CG_SCORECARD_TESTS"] = os.path.join(ROOT, "tests")
    return last_json(run([sys.executable, os.path.join(HERE, "calls.py"), os.path.join(work, "calls")], env))


PARTS = {"figures": part_figures, "recall": part_recall, "entities": part_entities, "calls": part_calls}


def md(tag, repo, sha, res):
    f = res.get("figures") or {}
    lines = [f"# Scorecard: {tag}", "", f"Code: `{sha}`. Fictional data.", "", "| KPI | Measure | Result |", "|---|---|---|"]

    def row(k, m, v):
        lines.append(f"| {k} | {m} | {v} |")

    r = res.get("recall") or {}
    if isinstance(r, dict) and "error" not in r:
        row("Recall", "deal-flow questions, recall@5 / @10, document level", f"{r.get('recall@5')} / {r.get('recall@10')} (n={r.get('n')})")
    for s in SPLITS:
        x = f.get(s) if isinstance(f, dict) else None
        if not x or "figures" not in x:
            continue
        t = x["figures"]
        row("Figures", f"{s}: right value, period, company", f"{t['company']} of {t['cells']}; {t['wrong_number']} wrong numbers, {t['wrong_scale']} wrong scale")
        row("Conflicts", f"{s}: planted found / false alarms", f"{t['found']} of {t['planted']} / {t['false_alarms']}")
        row("Tables", f"{s}: cells in right column with scale", f"{x['cells_right']} of {x['cells']}")
        row("Tokens", f"{s}: value in one search reply; avg reply (chars/4)", f"{t['value_in_reply']} of {t['lookups']}; {t['avg_tokens']}")
        row("Response speed", f"{s}: search p50 / p95, cold", f"{x['latency']['p50_ms']} / {x['latency']['p95_ms']} ms, cold {x['latency']['cold_ms']} ms")
        i = x["ingest"]
        row("Ingestion speed", f"{s}: {i['pages']} pages, searchable / extracted", f"{i['searchable_s']} / {i['extracted_s']} s")
    e = res.get("entities") or {}
    row("Entities and relationships", "GLiNER held-out", json.dumps(e)[:220].replace("|", "/"))
    c = res.get("calls") or {}
    if "word_error_rate" in c:
        row("Call accuracy", "synthetic speech: word error rate; speaker time; key terms", f"{c['word_error_rate']}; {c['speaker_time_right']}; {c['key_terms_right']} of {c['key_terms']}")
    row("Answers vs Claude + grep", f"not automated, last run {LAST_AB['when']}", f"{LAST_AB['correct']}; {LAST_AB['speed']}; {LAST_AB['tokens']}")
    for p, v in res.items():
        if isinstance(v, dict) and "error" in v:
            lines.append(f"\n**{p} failed:** {v['error'][:300]}")
    return "\n".join(lines) + "\n"


def compare(a, b):
    def load(t):
        return json.load(open(os.path.join(OUT, t, "scorecard.json")))
    A, B = load(a), load(b)
    print(f"| Measure | {a} | {b} |\n|---|---|---|")
    for s in SPLITS:
        x, y = (A["results"].get("figures") or {}).get(s), (B["results"].get("figures") or {}).get(s)
        if not x or not y or "figures" not in x or "figures" not in y:
            continue
        for k in ("company", "found", "false_alarms", "wrong_number", "wrong_scale", "value_in_reply", "avg_tokens"):
            print(f"| {s} {k} | {x['figures'][k]} | {y['figures'][k]} |")
        print(f"| {s} extracted_s | {x['ingest']['extracted_s']} | {y['ingest']['extracted_s']} |")
        print(f"| {s} search p50 ms | {x['latency']['p50_ms']} | {y['latency']['p50_ms']} |")
    for k in ("recall@5", "recall@10"):
        print(f"| {k} | {(A['results'].get('recall') or {}).get(k)} | {(B['results'].get('recall') or {}).get(k)} |")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--repo")
    ap.add_argument("--tag")
    ap.add_argument("--parts", default="figures,recall,entities,calls")
    ap.add_argument("--compare", nargs=2)
    a = ap.parse_args()
    if a.compare:
        return compare(*a.compare)
    repo = os.path.realpath(a.repo)
    work = os.path.join(OUT, a.tag)
    os.makedirs(work, exist_ok=True)
    sha = subprocess.run(["git", "-C", repo, "rev-parse", "--short", "HEAD"], capture_output=True, text=True).stdout.strip()
    path = os.path.join(work, "scorecard.json")
    res = json.load(open(path))["results"] if os.path.exists(path) else {}
    for p in a.parts.split(","):
        t0 = time.monotonic()
        try:
            res[p] = PARTS[p](repo, work)
        except Exception as exc:  # noqa: BLE001  one part failing must not lose the others
            res[p] = {"error": f"{type(exc).__name__}: {exc}"}
        print(p, round(time.monotonic() - t0), "s", flush=True)
        json.dump({"tag": a.tag, "sha": sha, "at": time.time(), "results": res}, open(path, "w"), indent=1, default=str)
    open(os.path.join(work, "scorecard.md"), "w").write(md(a.tag, repo, sha, res))
    print(os.path.join(work, "scorecard.md"))


if __name__ == "__main__":
    main()
