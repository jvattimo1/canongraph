"""What the Round 5 sample can detect: a simulation of the pre-registered rules (no agent involved).

Binary slices (ANALYSIS = I + R planted + L; F; L): each item has a shared difficulty u ~ U(lo, hi) (arm A
answers it with probability u), arm X with probability clip(u + delta). Prediction (P): the 12 real forecast
sessions with their real outcomes y and true probabilities p*; each arm forecasts logit(p*) + N(0, s) per event
(s_A fixed, s_X smaller or larger), scored by Brier per session. `runs` repeated runs are averaged per item as
in the scorer. The rule passes as in score5 (point test + bootstrap 95% CI test + each run's sign).

    python scripts/eval/round5/power5.py [--sims 300]
"""
from __future__ import annotations

import json
import math
import random
import sys

import common5  # noqa: F401
import items5 as IT
import score as SC3            # noqa: E402

B = 1000


def boot_pass(pairs, stat, tests, per_run):
    point, ci = SC3._boot(pairs, stat, B, 7)
    runs = {k: SC3._boot(v, stat, 1, 7)[0] for k, v in per_run.items()}
    return SC3.eval_tests(point, ci, tests) and SC3._consistent(runs, tests)


def sim_binary(n, delta, runs, tests, rng, lo=0.25, hi=0.9):
    per_run = {}
    us = [rng.uniform(lo, hi) for _ in range(n)]
    for r in range(runs):
        d = {}
        for i, u in enumerate(us):
            a = 1.0 if rng.random() < u else 0.0
            x = 1.0 if rng.random() < min(1.0, max(0.0, u + delta)) else 0.0
            d[i] = (x, a)
        per_run[f"r{r}"] = d
    pooled = {i: (sum(per_run[r][i][0] for r in per_run) / runs, sum(per_run[r][i][1] for r in per_run) / runs)
              for i in range(n)}
    return boot_pass(pooled, "diff_pts", tests, per_run)


def sim_brier(events_by_sess, s_a, s_x, runs, tests, rng, metric="brier"):
    def fc(p, s):
        lp = math.log(p / (1 - p)) + rng.gauss(0, s)
        return 1 / (1 + math.exp(-lp))
    per_run = {}
    for r in range(runs):
        d = {}
        for k, ev in events_by_sess.items():
            tgt = (lambda e: e["y"]) if metric == "brier" else (lambda e: e["p_true"])
            bx = sum((fc(e["p_true"], s_x) - tgt(e)) ** 2 for e in ev) / len(ev)
            ba = sum((fc(e["p_true"], s_a) - tgt(e)) ** 2 for e in ev) / len(ev)
            d[k] = (bx, ba)
        per_run[f"r{r}"] = d
    pooled = {k: (sum(per_run[r][k][0] for r in per_run) / runs, sum(per_run[r][k][1] for r in per_run) / runs)
              for k in events_by_sess}
    return boot_pass(pooled, "diff", tests, per_run)


def main(sims: int = 300) -> dict:
    rng = random.Random(20261024)
    T = IT.load()
    ev = {it["item_id"]: it["events"] for it in IT.all_items(T) if it["kind"] == "forecast"}
    out = {}
    win = {"point_ge": 10, "ci_low_gt": 0}
    for name, n in (("ANALYSIS = I + R (n=48)", 48), ("I (n=24)", 24), ("R (n=24)", 24), ("L (n=25)", 25)):
        out[name] = {runs: [round(sum(sim_binary(n, d / 100, runs, win, rng) for _ in range(sims)) / sims, 2)
                            for d in (0, 10, 20, 30)] for runs in (1, 2)}
    for floor in (-15, -20):
        out[f"F no-harm floor {floor} (n=30, A~0.9)"] = {
            runs: [round(sum(sim_binary(30, d / 100, runs, {"ci_low_ge": floor}, rng, 0.8, 1.0) for _ in range(sims)) / sims, 2)
                   for d in (0, -10, -20)] for runs in (1, 2)}
    n_ev = sum(len(v) for v in ev.values())
    for metric, thr in (("brier", -0.01), ("brier", -0.02), ("excess", -0.01), ("excess", -0.02)):
        out[f"P {metric} ({len(ev)} sessions, {n_ev} events) point_le {thr}"] = {
            runs: [round(sum(sim_brier(ev, 1.0, s_x, runs, {"point_le": thr, "ci_high_lt": 0}, rng, metric)
                             for _ in range(sims)) / sims, 2) for s_x in (1.0, 0.7, 0.5, 0.0)] for runs in (1, 2)}
    # how big are these effects in excess-Brier units? (mean over the real events)
    def exc(s):
        r2 = random.Random(5)
        tot = 0.0
        for v in ev.values():
            for e in v:
                lp = math.log(e["p_true"] / (1 - e["p_true"]))
                tot += sum((1 / (1 + math.exp(-(lp + r2.gauss(0, s)))) - e["p_true"]) ** 2 for _ in range(50)) / 50
        return round(tot / n_ev, 4)
    out["excess Brier of a forecaster with logit noise s (1.0 / 0.7 / 0.5 / 0.0)"] = [exc(s) for s in (1.0, 0.7, 0.5, 0.0)]
    return out


if __name__ == "__main__":
    sims = int(sys.argv[sys.argv.index("--sims") + 1]) if "--sims" in sys.argv else 300
    res = main(sims)
    print("binary: pass rate at true gain 0 / +10 / +20 / +30 points; F: at true change 0 / -10 / -20; "
          "P: at forecast noise s_X = 1.0 (= A) / 0.6 / 0.3 / 0.0 (logit sd; A = 1.0)")
    print(json.dumps(res, indent=1))
