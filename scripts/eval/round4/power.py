"""Minimum detectable effect for the pre-registered rules (a simulation, no agent involved).

Each episode has a shared difficulty u ~ U(0.25, 0.9) (arm A answers it with probability u); arm X answers with
probability min(1, max(0, u + delta)). `runs` repeated runs per episode are averaged (an episode's value = its
mean over runs, as in the scorer). The rule passes when the paired point estimate >= `thr` points and the
bootstrap 95% CI low > 0 (WIN rules), or the CI low >= -10 (no-harm rules).

    python scripts/eval/round4/power.py
"""
from __future__ import annotations

import random
import sys

import common  # noqa: F401
import score as SC3        # noqa: E402


def sim(n: int, delta: float, runs: int, kind: str, thr: float, sims: int = 300, B: int = 600, seed: int = 7,
        lo: float = 0.25, hi: float = 0.9, floor: float = -10.0):
    rng = random.Random(seed)
    ok = 0
    for _ in range(sims):
        per = {}
        for i in range(n):
            u = rng.uniform(lo, hi)
            a = sum(rng.random() < u for _ in range(runs)) / runs
            b = sum(rng.random() < min(1.0, max(0.0, u + delta)) for _ in range(runs)) / runs
            per[str(i)] = (b, a)
        p, ci = SC3._boot(per, "diff_pts", B, rng.randrange(10**6))
        ok += (p >= thr and ci[0] > 0) if kind == "win" else (ci[0] >= floor)
    return ok / sims


def main() -> None:
    rows = []
    for name, n, thr in (("S (n=16)", 16, 15), ("MEM = T+C+X+S (n=46)", 46, 10), ("one group (n=10)", 10, 10)):
        for runs in (1, 2):
            rows.append((name, runs, [round(sim(n, d, runs, "win", thr), 2) for d in (0.0, 0.1, 0.2, 0.3, 0.4)]))
    print("P(WIN rule passes) at true accuracy gain of 0, +10, +20, +30, +40 points")
    for r in rows:
        print(f"  {r[0]:24s} runs={r[1]}  {r[2]}")
    print("No-harm on NOHARM = L+V+N+A (n=42), arm A accuracy ~ U(0.7, 1.0) (mean 0.85, the Round 3 regime);")
    print("P(CI low >= floor) at true gain -20, -10, 0 points")
    for floor in (-10.0, -15.0):
        for runs in (1, 2):
            print(f"  floor={floor:+.0f} runs={runs}  "
                  f"{[round(sim(42, d, runs, 'noharm', 0, lo=0.7, hi=1.0, floor=floor), 2) for d in (-0.2, -0.1, 0.0)]}")


if __name__ == "__main__":
    main()
