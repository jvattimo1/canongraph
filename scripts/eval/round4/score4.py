"""Score Round 4 runs and evaluate the pre-registered rules (rules4.json).

    python scripts/eval/round4/score4.py --run RUN --run-ids r1,r2 [--x B] [--slice]

Writes RUN/score/<ids>/{graded.jsonl, scorecard.md, compare.json}. Grading is deterministic (grade4 over the
frozen Round 3 grader). An episode voided in a run is dropped for ALL arms of that run. Comparisons are
paired by episode with a cluster bootstrap over episodes (an episode's value = its mean over runs).
`--x` names the arm under test (default B); rules with b = "B" apply only when x != B.
"""
from __future__ import annotations

import json
import os
from collections import defaultdict
from typing import Any, Dict, List, Optional, Tuple

import common  # noqa: F401
import episodes as EP          # noqa: E402
import grade4 as G4            # noqa: E402
import mirror as MI            # noqa: E402
import score as SC3            # noqa: E402  (round 3: wilson, bootstrap, rule tests)

HERE = common.HERE
RULES = os.path.join(HERE, "rules4.json")


def metric_value(g: Dict[str, Any], rec: Dict[str, Any], metric: str) -> Optional[float]:
    if metric == "correct":
        return 1.0 if g.get("correct") else 0.0
    if metric == "cited_correct":
        return 1.0 if g.get("cited_correct") else 0.0
    if metric == "citations_valid":
        return (1.0 if g.get("citations_valid") else 0.0) if g.get("needs_cite") else None
    if metric == "false_abstain":
        return 1.0 if g.get("false_abstain") else 0.0
    if metric == "tokens":
        return float((rec.get("usage") or {}).get("total") or 0.0)
    if metric == "tokens_ep":
        return float(rec.get("ep_tokens") or 0.0)
    if metric == "seconds":
        return float(rec.get("seconds") or 0.0)
    if metric == "seconds_ep":
        return float(rec.get("ep_seconds") or 0.0)
    if metric == "tool_calls":
        return float(rec.get("n_tool_calls") or 0.0)
    if metric == "tool_calls_ep":
        return float(rec.get("ep_tool_calls") or 0.0)
    if metric == "usd":
        return float(rec.get("cost_usd") or 0.0)
    if metric == "usd_ep":
        return float(rec.get("ep_cost_usd") or 0.0)
    if metric == "note_rate":
        return 1.0 if rec.get("saved_notes") else 0.0
    raise KeyError(metric)


def load(run: str, run_ids: List[str], eps: Dict[str, Dict[str, Any]], index) -> List[Dict[str, Any]]:
    rows: List[Dict[str, Any]] = []
    for rid in run_ids:
        d = os.path.join(run, "results", rid)
        recs: Dict[Tuple[str, str], Dict[str, Any]] = {}
        for fn in sorted(os.listdir(d)) if os.path.isdir(d) else []:
            if fn.endswith(".jsonl"):
                for ln in open(os.path.join(d, fn), encoding="utf-8"):
                    if ln.strip():
                        r = json.loads(ln)
                        recs[(r["id"], r["arm"])] = r              # last record wins (a rerun)
        void_q = {qid for (qid, _), r in recs.items() if r.get("voids")}
        for (qid, arm), r in recs.items():
            if qid not in eps:
                continue
            g = G4.grade_episode(eps[qid], r.get("text") or "", index)
            rows.append({"run_id": rid, "id": qid, "arm": arm, "group": eps[qid]["group"],
                         "tags": eps[qid]["tags"], "grade": g, "rec": r, "void": qid in void_q})
    return rows


def in_slice(row: Dict[str, Any], sl: Any) -> bool:
    if isinstance(sl, dict):
        return sl["tag"] in row["tags"]
    return row["group"] in sl


def paired(rows, a: str, b: str, sl: Any, metric: str, run_ids: List[str]):
    by: Dict[Tuple[str, str], Dict[str, Optional[float]]] = defaultdict(dict)
    for r in rows:
        if r["void"] or not in_slice(r, sl):
            continue
        by[(r["run_id"], r["id"])][r["arm"]] = metric_value(r["grade"], r["rec"], metric)
    per_run: Dict[str, Dict[str, Tuple[float, float]]] = defaultdict(dict)
    for (rid, qid), v in by.items():
        if v.get(a) is not None and v.get(b) is not None:
            per_run[rid][qid] = (v[a], v[b])
    pooled: Dict[str, Tuple[float, float]] = {}
    for qid in set().union(*[set(d) for d in per_run.values()]) if per_run else set():
        xs = [per_run[rid][qid] for rid in run_ids if qid in per_run.get(rid, {})]
        pooled[qid] = (sum(x[0] for x in xs) / len(xs), sum(x[1] for x in xs) / len(xs))
    return pooled, per_run


def safe_eval(expr: str, names: Dict[str, bool]) -> bool:
    """and / or / not / names only (the expressions come from the frozen rules file)."""
    import ast

    def ev(n):
        if isinstance(n, ast.Expression):
            return ev(n.body)
        if isinstance(n, ast.BoolOp):
            vals = [ev(v) for v in n.values]
            return all(vals) if isinstance(n.op, ast.And) else any(vals)
        if isinstance(n, ast.UnaryOp) and isinstance(n.op, ast.Not):
            return not ev(n.operand)
        if isinstance(n, ast.Name):
            return bool(names.get(n.id, False))
        raise ValueError(f"unsupported expression node {type(n).__name__}")
    return bool(ev(ast.parse(expr, mode="eval")))


def evaluate(rows, run_ids: List[str], rules: Dict[str, Any], x: str, base: str = "A") -> Dict[str, Any]:
    B, seed = rules["bootstrap"]["resamples"], rules["bootstrap"]["seed"]
    out: Dict[str, Any] = {"rules": {}, "x": x}
    for r in rules["rules"]:
        if r.get("variant_only") and x == "B":
            continue
        a = x if r["a"] == "X" else r["a"]
        b = x if r["b"] == "X" else r["b"]
        if r["b"] == "A":
            b = base
        sl = rules["slices"][r["slice"]]
        pooled, per_run = paired(rows, a, b, sl, r["metric"], run_ids)
        point, ci = SC3._boot(pooled, r["stat"], B, seed)
        runs = {rid: SC3._boot(d, r["stat"], 1, seed)[0] for rid, d in per_run.items() if d}
        passed = bool(pooled) and SC3.eval_tests(point, ci, r["tests"]) and SC3._consistent(runs, r["tests"])
        out["rules"][r["id"]] = {"n_episodes": len(pooled), "point": round(point, 4),
                                 "ci95": [round(ci[0], 4), round(ci[1], 4)], "per_run": runs,
                                 "passed": passed, "descriptive": r.get("descriptive", False), "vs": b}
    P = {k: v["passed"] for k, v in out["rules"].items()}
    out["decisions"] = {k: safe_eval(e, P) for k, e in rules["decisions"].items()
                        if not (k == "variant_ships" and x == "B")}
    return out


def group_compare(rows, run_ids: List[str], rules: Dict[str, Any], x: str, base: str = "A") -> Dict[str, Any]:
    """Per group, X vs base: paired point + CI for correct / tokens / seconds / tool calls, and a verdict."""
    B, seed = rules["bootstrap"]["resamples"], rules["bootstrap"]["seed"]
    thr = rules["group_thresholds"]
    res: Dict[str, Any] = {}
    for g in common.GROUPS:
        cell: Dict[str, Any] = {}
        for metric, stat in (("correct", "diff_pts"), ("cited_correct", "diff_pts"), ("citations_valid", "diff_pts"),
                             ("tokens", "rel_change"), ("tokens_ep", "rel_change"), ("seconds", "rel_change"),
                             ("tool_calls", "rel_change")):
            pooled, _ = paired(rows, x, base, [g], metric, run_ids)
            if not pooled:
                continue
            p, ci = SC3._boot(pooled, stat, B, seed)
            cell[metric] = {"n": len(pooled), "point": round(p, 3), "ci95": [round(ci[0], 3), round(ci[1], 3)]}
        if "correct" in cell:
            c, t = cell["correct"], thr.get(g, thr["default"])
            cell["verdict"] = ("WIN" if c["point"] >= t and c["ci95"][0] > 0 else
                               "LOSS" if c["ci95"][1] < 0 else "TIE/INCONCLUSIVE")
        res[g] = cell
    return res


def scorecard(rows) -> Dict[str, Any]:
    card: Dict[str, Any] = {}
    agg = defaultdict(list)
    for r in rows:
        if r["void"]:
            continue
        for key in ((r["arm"], r["group"]), (r["arm"], "ALL")):
            agg[key].append(r)
    for (arm, s), rs in sorted(agg.items()):
        n = len(rs)
        k = sum(bool(r["grade"].get("correct")) for r in rs)
        nc = [r for r in rs if r["grade"].get("needs_cite")]
        mean = lambda m: round(sum(metric_value(r["grade"], r["rec"], m) or 0.0 for r in rs) / n, 4)  # noqa: E731
        card.setdefault(arm, {})[s] = {
            "n": n, "accuracy": round(k / n, 3), "ci95": SC3.wilson(k, n),
            "cited_correct": mean("cited_correct"),
            "citations_valid": round(sum(bool(r["grade"].get("citations_valid")) for r in nc) / len(nc), 3) if nc else None,
            "false_abstain": mean("false_abstain"), "tokens_mean": mean("tokens"), "tokens_ep_mean": mean("tokens_ep"),
            "seconds_mean": mean("seconds"), "tool_calls_mean": mean("tool_calls"), "note_rate": mean("note_rate"),
            "usd_mean": mean("usd"), "usd_ep_mean": mean("usd_ep")}
    card["_voids"] = sorted({(r["run_id"], r["id"]) for r in rows if r["void"]})
    card["_usd_total"] = round(sum(float(r["rec"].get("ep_cost_usd") or 0) for r in rows), 2)
    return card


def render_md(card, ev, groups, run_ids: List[str]) -> str:
    gs = list(common.GROUPS) + ["ALL"]
    L = [f"# Round 4 scorecard: runs {', '.join(run_ids)}; arm under test {ev['x']}", "",
         "Accuracy by group (n in brackets)", "",
         "| arm | " + " | ".join(gs) + " | tokens/q | s/q | calls/q | cites valid | false abstain |",
         "|---|" + "---|" * (len(gs) + 5)]
    for arm in sorted(k for k in card if not k.startswith("_")):
        c = card[arm]
        a = c.get("ALL", {})
        cells = [f"{c[s]['accuracy']:.2f} ({c[s]['n']})" if s in c else "-" for s in gs]
        L.append(f"| {arm} | " + " | ".join(cells) + f" | {a.get('tokens_mean')} | {a.get('seconds_mean')} | "
                 f"{a.get('tool_calls_mean')} | {a.get('citations_valid')} | {a.get('false_abstain')} |")
    L += ["", f"Per group, {ev['x']} minus A (paired, bootstrap 95% CI): accuracy in points, cost as relative change", "",
          "| group | n | correct | tokens (final) | tokens (episode) | seconds | tool calls | verdict |",
          "|---|---|---|---|---|---|---|---|"]
    for g, cell in groups.items():
        if "correct" not in cell:
            continue
        f = lambda m: (f"{cell[m]['point']:+.3g} [{cell[m]['ci95'][0]:+.3g}, {cell[m]['ci95'][1]:+.3g}]"   # noqa: E731
                       if m in cell else "-")
        L.append(f"| {g} {common.GROUP_NAMES[g]} | {cell['correct']['n']} | {f('correct')} | {f('tokens')} | "
                 f"{f('tokens_ep')} | {f('seconds')} | {f('tool_calls')} | {cell.get('verdict')} |")
    L += ["", "## Rules", "", "| rule | vs | n | point | 95% CI | per run | passed |", "|---|---|---|---|---|---|---|"]
    for k, v in ev["rules"].items():
        L.append(f"| {k}{' (descriptive)' if v['descriptive'] else ''} | {v['vs']} | {v['n_episodes']} | {v['point']} | "
                 f"{v['ci95']} | {', '.join(f'{r}: {p:.3g}' for r, p in v['per_run'].items())} | {v['passed']} |")
    L += ["", "## Decisions", ""] + [f"- **{k}**: {v}" for k, v in ev["decisions"].items()]
    L += ["", f"Voided (run, episode) pairs: {len(card['_voids'])}. Total agent USD: {card['_usd_total']}."]
    return "\n".join(L) + "\n"


def main(argv: Optional[List[str]] = None) -> Dict[str, Any]:
    import argparse
    ap = argparse.ArgumentParser()
    ap.add_argument("--run", required=True)
    ap.add_argument("--run-ids", required=True)
    ap.add_argument("--x", default="B")
    ap.add_argument("--base", default="A")
    ap.add_argument("--rules", default=RULES, help="rules file (default rules4.json; rules_a0.json for B2 vs A0)")
    ap.add_argument("--out", default=None)
    ap.add_argument("--quiet", action="store_true")
    a = ap.parse_args(argv)
    run_ids = a.run_ids.split(",")
    out = a.out or os.path.join(a.run, "score", "_".join(run_ids))
    os.makedirs(out, exist_ok=True)
    roots = {c: os.path.join(a.run, "corpora", c) for c in common.DEALS if os.path.isdir(os.path.join(a.run, "corpora", c))}
    eps = {e["id"]: e for e in EP.load()}
    rows = load(a.run, run_ids, eps, MI.CorpusIndex(roots))
    rules = json.load(open(a.rules))
    ev = evaluate(rows, run_ids, rules, a.x, a.base)
    groups = group_compare(rows, run_ids, rules, a.x, a.base)
    card = scorecard(rows)
    with open(os.path.join(out, "graded.jsonl"), "w", encoding="utf-8") as f:
        for r in rows:
            f.write(json.dumps({k: r[k] for k in ("run_id", "id", "arm", "group", "void", "grade")}) + "\n")
    with open(os.path.join(out, "compare.json"), "w", encoding="utf-8") as f:
        json.dump({"scorecard": card, "groups": groups, "evaluation": ev}, f, indent=1, default=str)
    md = render_md(card, ev, groups, run_ids)
    with open(os.path.join(out, "scorecard.md"), "w", encoding="utf-8") as f:
        f.write(md)
    if not a.quiet:
        print(md)
    return {"card": card, "groups": groups, "evaluation": ev}


if __name__ == "__main__":
    main()
