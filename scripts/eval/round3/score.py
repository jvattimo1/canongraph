"""Score Round 3 runs and evaluate the pre-registered rules.

    python scripts/eval/round3/score.py --run RUN --run-ids r1,r2 [--judge stub|claude]

Writes RUN/score/{graded.jsonl, scorecard.md, compare.json}. Grading is deterministic (grade.py)
except the memo set (judge.py). Voided (question, run) pairs are dropped for ALL arms of that run.
Comparisons are paired by question with a cluster bootstrap over questions (a question's value is its
mean over the runs), as fixed in rules.json; each rule also reports per-run point estimates for the
consistency requirement.
"""
from __future__ import annotations

import json
import math
import os
import random
import sys
from collections import defaultdict
from typing import Any, Dict, List, Optional, Tuple

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.dirname(os.path.dirname(os.path.dirname(HERE)))
for p in (REPO, HERE):
    if p not in sys.path:
        sys.path.insert(0, p)

import grade as GR            # noqa: E402
import judge as JU            # noqa: E402
import mirror as MI           # noqa: E402
import questions as QS        # noqa: E402

RULES = os.path.join(HERE, "rules.json")


def wilson(k: int, n: int, z: float = 1.96) -> Optional[List[float]]:
    if n <= 0:
        return None
    p = k / n
    den = 1 + z * z / n
    mid = (p + z * z / (2 * n)) / den
    half = z * math.sqrt(p * (1 - p) / n + z * z / (4 * n * n)) / den
    return [round(max(0.0, mid - half), 3), round(min(1.0, mid + half), 3)]


def metric_value(g: Dict[str, Any], rec: Dict[str, Any], metric: str) -> Optional[float]:
    if metric == "correct":
        return 1.0 if g.get("correct") else 0.0
    if metric == "cited_correct":
        return 1.0 if g.get("cited_correct") else 0.0
    if metric == "citations_valid":
        return 1.0 if g.get("citations_valid") else 0.0
    if metric == "f1":
        return float(g.get("f1", 1.0 if g.get("correct") else 0.0))
    if metric == "usd":
        return float(rec.get("cost_usd") or 0.0)
    if metric == "seconds":
        return float(rec.get("seconds") or 0.0)
    if metric == "tokens":
        return float((rec.get("usage") or {}).get("total") or 0.0)
    if metric == "tool_calls":
        return float(rec.get("n_tool_calls") or 0.0)
    if metric == "graph_used":
        return 1.0 if rec.get("graph_used") else 0.0
    raise KeyError(metric)


def load(run: str, run_ids: List[str], judge, index) -> List[Dict[str, Any]]:
    qs = {q["id"]: q for q in QS.load()}
    rows: List[Dict[str, Any]] = []
    for rid in run_ids:
        d = os.path.join(run, "results", rid)
        recs: Dict[Tuple[str, str], Dict[str, Any]] = {}
        for fn in sorted(os.listdir(d)) if os.path.isdir(d) else []:
            if fn.endswith(".jsonl"):
                for ln in open(os.path.join(d, fn), encoding="utf-8"):
                    if ln.strip():
                        r = json.loads(ln)
                        recs[(r["id"], r["arm"])] = r          # last record wins (a rerun)
        void_q = {qid for (qid, _), r in recs.items() if r.get("voids")}
        for (qid, arm), r in recs.items():
            if qid not in qs:
                continue
            g = GR.grade(qs[qid], r.get("text") or "", index, judge=judge)
            rows.append({"run_id": rid, "id": qid, "arm": arm, "set": qs[qid]["set"], "grade": g, "rec": r,
                         "void": qid in void_q})
    return rows


def _boot(per_q: Dict[str, Tuple[float, float]], stat: str, B: int, seed: int) -> Tuple[float, List[float]]:
    keys = sorted(per_q)
    a = [per_q[k][0] for k in keys]
    b = [per_q[k][1] for k in keys]

    def f(ia: List[float], ib: List[float]) -> float:
        if stat in ("diff_pts", "diff"):
            m = (sum(ia) - sum(ib)) / len(ia)
            return m * (100.0 if stat == "diff_pts" else 1.0)
        if stat == "rel_change":
            mb = sum(ib) / len(ib)
            return (sum(ia) / len(ia) - mb) / mb if mb else 0.0
        if stat == "share":
            return sum(ia) / len(ia)
        raise KeyError(stat)
    if not keys:
        return float("nan"), [float("nan"), float("nan")]
    point = f(a, b)
    rng = random.Random(seed)
    vals = []
    n = len(keys)
    for _ in range(B):
        idx = [rng.randrange(n) for _ in range(n)]
        vals.append(f([a[i] for i in idx], [b[i] for i in idx]))
    vals.sort()
    return point, [vals[int(0.025 * B)], vals[min(B - 1, int(0.975 * B))]]


def paired(rows, a: str, b: Optional[str], sets: List[str], metric: str, run_ids: List[str]):
    """{qid: (mean over runs of arm a, mean over runs of arm b)} over non-void pairs; per-run dicts too."""
    by = defaultdict(dict)
    for r in rows:
        if r["void"] or r["set"] not in sets:
            continue
        by[(r["run_id"], r["id"])][r["arm"]] = metric_value(r["grade"], r["rec"], metric)
    per_run: Dict[str, Dict[str, Tuple[float, float]]] = defaultdict(dict)
    for (rid, qid), v in by.items():
        if a in v and (b is None or b in v):
            per_run[rid][qid] = (v[a], v[b] if b else 0.0)
    pooled: Dict[str, Tuple[float, float]] = {}
    qids = set().union(*[set(d) for d in per_run.values()]) if per_run else set()
    for qid in qids:
        xs = [per_run[rid][qid] for rid in run_ids if qid in per_run.get(rid, {})]
        pooled[qid] = (sum(x[0] for x in xs) / len(xs), sum(x[1] for x in xs) / len(xs))
    return pooled, per_run


def eval_tests(point: float, ci: List[float], tests: Dict[str, float]) -> bool:
    ok = True
    for k, v in tests.items():
        if k == "point_ge":
            ok &= point >= v
        elif k == "point_le":
            ok &= point <= v
        elif k == "ci_low_ge":
            ok &= ci[0] >= v
        elif k == "ci_low_gt":
            ok &= ci[0] > v
        elif k == "ci_low_le":
            ok &= ci[0] <= v
        elif k == "ci_high_lt":
            ok &= ci[1] < v
    return bool(ok)


def _consistent(point_by_run: Dict[str, float], tests: Dict[str, float]) -> bool:
    """Each run's point estimate has the sign the threshold requires (point tests only)."""
    for p in point_by_run.values():
        if "point_ge" in tests and p < tests["point_ge"]:
            return False
        if "point_le" in tests and p > tests["point_le"]:
            return False
    return True


def lean_rules(rules: Dict[str, Any]) -> Dict[str, Any]:
    """The lean design (Amendment 1) as an ordinary rules dict: same bootstrap, its own slices,
    rules and decisions."""
    ln = rules["lean"]
    return {"bootstrap": rules["bootstrap"], "slices": ln["slices"], "rules": ln["rules"],
            "decisions": ln["decisions"], "lean": True}


def evaluate(rows, run_ids: List[str], rules: Dict[str, Any]) -> Dict[str, Any]:
    B, seed = rules["bootstrap"]["resamples"], rules["bootstrap"]["seed"]
    out: Dict[str, Any] = {"rules": {}}
    for r in rules["rules"]:
        sets = rules["slices"][r["slice"]]
        pooled, per_run = paired(rows, r["a"], r["b"], sets, r["metric"], run_ids)
        point, ci = _boot(pooled, r["stat"], B, seed)
        runs = {rid: _boot(d, r["stat"], 1, seed)[0] for rid, d in per_run.items() if d}
        passed = bool(pooled) and eval_tests(point, ci, r["tests"]) and _consistent(runs, r["tests"])
        out["rules"][r["id"]] = {"n_questions": len(pooled), "point": round(point, 4),
                                 "ci95": [round(ci[0], 4), round(ci[1], 4)], "per_run": runs,
                                 "passed": passed, "descriptive": r.get("descriptive", False)}
    P = {k: v["passed"] for k, v in out["rules"].items()}
    dec = {}
    for k, expr in rules["decisions"].items():
        if expr == "otherwise":
            continue
        dec[k] = bool(eval(expr, {"__builtins__": {}}, P))     # expressions are the frozen rules file
    if "Q2_c_switch_to_D" in dec:
        dec["Q2_b_shrink_to_plumbing"] = not dec["Q2_c_switch_to_D"] and not dec["Q2_a_keep_graph"]
    out["decisions"] = dec
    return out


def scorecard(rows, run_ids: List[str]) -> Dict[str, Any]:
    card: Dict[str, Any] = {}
    agg = defaultdict(list)
    for r in rows:
        if r["void"]:
            continue
        for key in ((r["arm"], r["set"]), (r["arm"], "ALL")):
            agg[key].append(r)
    for (arm, s), rs in sorted(agg.items()):
        n = len(rs)
        k = sum(bool(r["grade"].get("correct")) for r in rs)
        cc = sum(bool(r["grade"].get("cited_correct")) for r in rs)
        cv = sum(bool(r["grade"].get("citations_valid")) for r in rs)
        locc = sum(r["grade"].get("citations", {}).get("locator_checked", 0) for r in rs)
        loco = sum(r["grade"].get("citations", {}).get("locator_ok", 0) for r in rs)
        mean = lambda m: round(sum(metric_value(r["grade"], r["rec"], m) for r in rs) / n, 4)  # noqa: E731
        card.setdefault(arm, {})[s] = {
            "n": n, "accuracy": round(k / n, 3), "ci95": wilson(k, n), "cited_correct": round(cc / n, 3),
            "citations_valid": round(cv / n, 3), "locator_accuracy": round(loco / locc, 3) if locc else None,
            "usd_mean": mean("usd"), "seconds_mean": mean("seconds"), "tokens_mean": mean("tokens"),
            "tool_calls_mean": mean("tool_calls"), "graph_used_share": mean("graph_used")}
    card["_voids"] = sorted({(r["run_id"], r["id"]) for r in rows if r["void"]})
    card["_usd_total"] = round(sum(float(r["rec"].get("cost_usd") or 0) for r in rows), 2)
    return card


def render_md(card: Dict[str, Any], ev: Dict[str, Any], run_ids: List[str]) -> str:
    L = [f"# Round 3 scorecard — runs {', '.join(run_ids)}", ""]
    sets = ["S1", "S2", "S3", "S4", "S5", "S6", "S7", "ALL"]
    L.append("| arm | " + " | ".join(sets) + " | USD/q | s/q | tokens/q | calls/q | graph used | cites valid | locator ok |")
    L.append("|---|" + "---|" * (len(sets) + 7))
    for arm in sorted(k for k in card if not k.startswith("_")):
        c = card[arm]
        cells = [f"{c[s]['accuracy']:.2f} (n={c[s]['n']})" if s in c else "—" for s in sets]
        a = c.get("ALL", {})
        L.append(f"| {arm} | " + " | ".join(cells) + f" | {a.get('usd_mean')} | {a.get('seconds_mean')} | "
                 f"{a.get('tokens_mean')} | {a.get('tool_calls_mean')} | {a.get('graph_used_share')} | "
                 f"{a.get('citations_valid')} | {a.get('locator_accuracy')} |")
    L += ["", "## Rules", "", "| rule | n | point | 95% CI | per run | passed |", "|---|---|---|---|---|---|"]
    for k, v in ev["rules"].items():
        L.append(f"| {k}{' (descriptive)' if v['descriptive'] else ''} | {v['n_questions']} | {v['point']} | "
                 f"{v['ci95']} | {', '.join(f'{r}: {p:.3g}' for r, p in v['per_run'].items())} | {v['passed']} |")
    L += ["", "## Decisions", ""] + [f"- **{k}**: {v}" for k, v in ev["decisions"].items()]
    L += ["", f"Voided (run, question) pairs: {len(card['_voids'])}. Total agent USD: {card['_usd_total']}."]
    return "\n".join(L) + "\n"


def main(argv: Optional[List[str]] = None) -> None:
    import argparse
    ap = argparse.ArgumentParser()
    ap.add_argument("--run", required=True)
    ap.add_argument("--run-ids", required=True)
    ap.add_argument("--judge", default="stub", choices=["stub", "claude"])
    ap.add_argument("--out", default=None)
    ap.add_argument("--lean", action="store_true", help="evaluate the lean design (rules.json: lean)")
    a = ap.parse_args(argv)
    run_ids = a.run_ids.split(",")
    out = a.out or os.path.join(a.run, "score", "_".join(run_ids))
    os.makedirs(out, exist_ok=True)
    roots = {c: os.path.join(a.run, "corpora", c) for c in ("fund", "deal_a", "deal_b")
             if os.path.isdir(os.path.join(a.run, "corpora", c))}
    judge = JU.Judge(a.judge, cache_path=os.path.join(a.run, "judge_cache.jsonl"))
    rows = load(a.run, run_ids, judge, MI.CorpusIndex(roots))
    rules = json.load(open(RULES))
    ev = evaluate(rows, run_ids, lean_rules(rules) if a.lean else rules)
    card = scorecard(rows, run_ids)
    with open(os.path.join(out, "graded.jsonl"), "w", encoding="utf-8") as f:
        for r in rows:
            f.write(json.dumps({k: r[k] for k in ("run_id", "id", "arm", "set", "void", "grade")}) + "\n")
    with open(os.path.join(out, "compare.json"), "w", encoding="utf-8") as f:
        json.dump({"scorecard": card, "evaluation": ev, "judge_usd": judge.cost_usd}, f, indent=1, default=str)
    md = render_md(card, ev, run_ids)
    with open(os.path.join(out, "scorecard.md"), "w", encoding="utf-8") as f:
        f.write(md)
    print(md)


if __name__ == "__main__":
    main()
