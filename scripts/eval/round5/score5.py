"""Score Round 5 runs and evaluate the pre-registered rules (rules5.json).

    python scripts/eval/round5/score5.py --run RUN --run-ids r1,r2 [--x B2] [--base A] [--judge stub|claude]

Writes RUN/score/<ids>/{rows.jsonl, compare.json, scorecard.md}. Grading is deterministic (grade5) except the
memo judge (stub by default; `--judge claude` is PAID and needs --confirm-paid-judge). A session voided in a
run is dropped for ALL arms of that run (and the lesson checks of its project). Comparisons are paired by item
with a bootstrap over items (an item's value = its mean over runs); P is paired by forecast session (its Brier
over 6 events); L's learning effect is the paired difference-in-differences (seq minus cold, X minus A).
"""
from __future__ import annotations

import json
import math
import os
from collections import defaultdict
from typing import Any, Dict, List, Optional, Tuple

import common5 as C
import build5 as BU
import grade5 as G
import items5 as IT
import judge5 as J
import score as SC3            # noqa: E402  (round 3: wilson, _boot, eval_tests, _consistent)
import score4 as SC4           # noqa: E402  (round 4: safe_eval)

HERE = C.HERE
RULES = os.path.join(HERE, "rules5.json")


# ── load + grade ───────────────────────────────────────────────────────────────────────────────────

def load(run: str, run_ids: List[str], T: Dict[str, Any], index, judge) -> Tuple[List[Dict], List[Dict]]:
    rows: List[Dict[str, Any]] = []
    sess: List[Dict[str, Any]] = []
    for rid in run_ids:
        d = os.path.join(run, "results", rid)
        files = sorted(f for f in os.listdir(d) if f.endswith(".jsonl")) if os.path.isdir(d) else []
        void_sids = set()
        per = []
        for fn in files:
            arm, track = fn[:-6].split("__")
            recs = [json.loads(l) for l in open(os.path.join(d, fn), encoding="utf-8") if l.strip()]
            if len(recs) != len(IT.track_sessions(T, track)):
                continue                                          # an incomplete track is never scored
            for r in recs:
                if r.get("voids"):
                    void_sids.add((track, r["sid"]))
            per.append((arm, track, recs))
        for arm, track, recs in per:
            g = G.grade_track(T, track, [r["text"] for r in recs], index, judge, run_id=rid, arm=arm)
            vproj = {sid.split(".")[0] for tr, sid in void_sids if tr == track}
            for r in g["rows"]:
                r["void"] = (track, r["sid"]) in void_sids or (r["kind"] == "lesson" and r["project"] in vproj)
                rows.append(r)
            for r, gs in zip(recs, g["sessions"]):
                u = r.get("usage") or {}
                sess.append({"run_id": rid, "arm": arm, "track": track, "sid": r["sid"], "project": r["project"],
                             "void": (track, r["sid"]) in void_sids, "tokens": float(u.get("total") or 0.0),
                             "seconds": float(r.get("seconds") or 0.0), "usd": float(r.get("cost_usd") or 0.0),
                             "tool_calls": float(r.get("n_tool_calls") or 0.0),
                             "note": 1.0 if r.get("note_writes") else 0.0, "parsed": 1.0 if gs["parsed"] else 0.0,
                             "contaminated": float(gs["contaminated"]), "setup_seconds": r.get("setup_seconds")})
    return rows, sess


# ── slices and pairing ─────────────────────────────────────────────────────────────────────────────

def in_slice(r: Dict[str, Any], sl: Dict[str, Any]) -> bool:
    if r.get("void"):
        return False
    if "groups" in sl and r["group"] not in sl["groups"]:
        return False
    if "kinds" in sl and r["kind"] not in sl["kinds"]:
        return False
    if "projects" in sl and r["project"] not in sl["projects"]:
        return False
    return True


def value(r: Dict[str, Any], metric: str) -> Optional[float]:
    v = r.get(metric)
    return None if v is None else float(v)


def paired(rows, a: str, b: str, sl: Dict[str, Any], metric: str, run_ids: List[str], track: str = "seq",
           key: str = "item_id"):
    """{item: (mean over runs of a, of b)} for the given track; track == "did" gives seq minus the matching cold
    track per arm (the learning effect), paired over items present in all four cells."""
    cell: Dict[Tuple[str, str, str, str], float] = {}
    for r in rows:
        if not in_slice(r, sl):
            continue
        v = value(r, metric)
        if v is None:
            continue
        tr = "seq" if r["track"] == "seq" else "cold"
        cell[(r["run_id"], r[key], r["arm"], tr)] = v
    per_run: Dict[str, Dict[str, Tuple[float, float]]] = defaultdict(dict)
    items = {(rid, it) for rid, it, _, _ in cell}
    for rid, it in items:
        if track == "did":
            need = [(rid, it, x, t) for x in (a, b) for t in ("seq", "cold")]
            if all(n in cell for n in need):
                per_run[rid][it] = (cell[(rid, it, a, "seq")] - cell[(rid, it, a, "cold")],
                                    cell[(rid, it, b, "seq")] - cell[(rid, it, b, "cold")])
        elif track == "self":                                # one arm: seq vs cold (a = b)
            if (rid, it, a, "seq") in cell and (rid, it, a, "cold") in cell:
                per_run[rid][it] = (cell[(rid, it, a, "seq")], cell[(rid, it, a, "cold")])
        else:
            tr = "seq" if track == "seq" else "cold"
            if (rid, it, a, tr) in cell and (rid, it, b, tr) in cell:
                per_run[rid][it] = (cell[(rid, it, a, tr)], cell[(rid, it, b, tr)])
    pooled: Dict[str, Tuple[float, float]] = {}
    for it in {it for d in per_run.values() for it in d}:
        xs = [per_run[rid][it] for rid in run_ids if it in per_run.get(rid, {})]
        pooled[it] = (sum(x[0] for x in xs) / len(xs), sum(x[1] for x in xs) / len(xs))
    return pooled, per_run


def evaluate(rows, sess, run_ids: List[str], rules: Dict[str, Any], x: str, base: str = "A",
             r4_noharm: str = "unknown") -> Dict[str, Any]:
    B, seed = rules["bootstrap"]["resamples"], rules["bootstrap"]["seed"]
    out: Dict[str, Any] = {"rules": {}, "x": x, "base": base}
    for r in rules["rules"]:
        if r.get("variant_only") and x == "B2":
            continue
        a = x if r["a"] == "X" else r["a"]
        b = base if r["b"] == "A" else (x if r["b"] == "X" else r["b"])
        sl = rules["slices"][r["slice"]]
        src = sess if sl.get("sessions") else rows
        pooled, per_run = paired(src, a, b, sl, r["metric"], run_ids, r.get("track", "seq"),
                                 key="sid" if sl.get("sessions") else "item_id")
        point, ci = SC3._boot(pooled, r["stat"], B, seed)
        runs = {rid: SC3._boot(d, r["stat"], 1, seed)[0] for rid, d in per_run.items() if d}
        passed = bool(pooled) and SC3.eval_tests(point, ci, r["tests"]) and SC3._consistent(runs, r["tests"])
        out["rules"][r["id"]] = {"n": len(pooled), "point": None if math.isnan(point) else round(point, 4),
                                 "ci95": [round(ci[0], 4), round(ci[1], 4)], "per_run": runs, "passed": passed,
                                 "descriptive": r.get("descriptive", False), "a": a, "b": b,
                                 "track": r.get("track", "seq"), "metric": r["metric"], "slice": r["slice"]}
    P = {k: v["passed"] for k, v in out["rules"].items()}
    P["NH_R4"] = r4_noharm == "pass"                 # external: Round 4's recall no-harm for this arm
    out["r4_noharm"] = r4_noharm
    out["decisions"] = {k: SC4.safe_eval(e, P) for k, e in rules["decisions"].items()
                        if not (k == "variant_ships" and x == "B2")}
    return out


# ── descriptive scorecard ──────────────────────────────────────────────────────────────────────────

def _mean(xs):
    xs = [x for x in xs if x is not None]
    return round(sum(xs) / len(xs), 4) if xs else None


def calibration(rows, arm: str, track: str = "seq", bins: int = 5) -> Dict[str, Any]:
    ev = [e for r in rows if r["arm"] == arm and r["track"] == track and r["kind"] == "forecast" and not r["void"]
          for e in r["events"]]
    if not ev:
        return {}
    tab = []
    ece = 0.0
    for i in range(bins):
        lo, hi = i / bins, (i + 1) / bins
        b = [e for e in ev if (lo <= e["p_used"] < hi) or (i == bins - 1 and e["p_used"] == 1.0)]
        if b:
            mp, my = sum(e["p_used"] for e in b) / len(b), sum(e["y"] for e in b) / len(b)
            ece += len(b) / len(ev) * abs(mp - my)
            tab.append({"bin": f"{lo:.1f}-{hi:.1f}", "n": len(b), "mean_p": round(mp, 3), "freq": round(my, 3)})
    brier = sum((e["p_used"] - e["y"]) ** 2 for e in ev) / len(ev)
    ref = sum((e["p_naive"] - e["y"]) ** 2 for e in ev) / len(ev)
    exp_oracle = sum(e["p_true"] * (1 - e["p_true"]) for e in ev) / len(ev)
    return {"n_events": len(ev), "brier": round(brier, 4), "brier_climatology": round(ref, 4),
            "bss_vs_climatology": round(1 - brier / ref, 4) if ref else None, "ece": round(ece, 4),
            "oracle_expected_brier": round(exp_oracle, 4), "missing": sum(e["missing"] for e in ev),
            "mean_p": round(sum(e["p_used"] for e in ev) / len(ev), 3),
            "base_rate": round(sum(e["y"] for e in ev) / len(ev), 3), "reliability": tab}


def scorecard(rows, sess) -> Dict[str, Any]:
    card: Dict[str, Any] = {}
    arms = sorted({r["arm"] for r in rows} | {s["arm"] for s in sess})
    for arm in arms:
        c: Dict[str, Any] = {}
        for track in ("seq", "cold"):
            R = [r for r in rows if r["arm"] == arm and (r["track"] == "seq") == (track == "seq") and not r["void"]]
            if not R:
                continue
            t: Dict[str, Any] = {}
            for g in C.GROUPS:
                rg = [r for r in R if r["group"] == g]
                if not rg:
                    continue
                cell: Dict[str, Any] = {"n": len(rg)}
                cor = [r["correct"] for r in rg if r.get("correct") is not None and r["kind"] not in ("list",)]
                if cor:
                    k = sum(cor)
                    cell.update(accuracy=round(k / len(cor), 3), ci95=SC3.wilson(int(round(k)), len(cor)),
                                n_scored=len(cor))
                for m in ("excess", "brier", "dir_ok", "cover80", "ape", "cited_correct", "verify_ok", "decoy_rate", "ndcg",
                          "judge_score", "negative_transfer"):
                    v = _mean([r.get(m) for r in rg])
                    if v is not None:
                        cell[m] = v
                if g == "L":
                    cell["by_kind"] = {k: _mean([r["correct"] for r in rg if r["kind"] == k])
                                       for k in sorted({r["kind"] for r in rg})}
                    cell["by_lesson"] = {r0["item_id"].split(".")[1]: None for r0 in rg if r0["kind"] == "lesson"}
                    for key in cell["by_lesson"]:
                        cell["by_lesson"][key] = _mean([r["correct"] for r in rg if r["kind"] == "lesson"
                                                        and r["item_id"].endswith("." + key)])
                t[g] = cell
            if track == "seq":
                t["calibration"] = calibration(rows, arm, "seq")
                t["by_project"] = {}
                for pid in IT.load()["tracks"]["seq"]:
                    rp = [r for r in R if r["project"] == pid and r["group"] in ("I", "R", "F")
                          and r.get("correct") is not None and r["kind"] != "list"]
                    t["by_project"][pid] = _mean([r["correct"] for r in rp])
            S = [s for s in sess if s["arm"] == arm and (s["track"] == "seq") == (track == "seq") and not s["void"]]
            if S:
                t["cost"] = {m: _mean([s[m] for s in S]) for m in ("tokens", "seconds", "usd", "tool_calls", "note",
                                                                    "parsed", "contaminated")}
                t["cost"]["sessions"] = len(S)
                t["cost"]["usd_total"] = round(sum(s["usd"] for s in S), 2)
            c[track] = t
        card[arm] = c
    card["_voids"] = sorted({(s["run_id"], s["track"], s["sid"]) for s in sess if s["void"]})
    return card


def render_md(card, ev, run_ids: List[str]) -> str:
    x, base = ev["x"], ev["base"]
    L = [f"# Round 5 scorecard: runs {', '.join(run_ids)}; arm under test {x} vs {base}", "",
         "## Per arm (seq track; cold = projects 4-6 alone)", "",
         "| arm | track | F acc | I acc | R recall | decoy rate | L acc | P excess | P Brier | P BSS | ECE | dir ok | 80% cover | M judge | tokens/session | s/session |",
         "|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|"]
    for arm in sorted(k for k in card if not k.startswith("_")):
        for track, t in card[arm].items():
            g = lambda G_, m: t.get(G_, {}).get(m)          # noqa: E731
            cal = t.get("calibration") or {}
            f = lambda v: "-" if v is None else (f"{v:.3f}" if isinstance(v, float) else str(v))   # noqa: E731
            L.append(f"| {arm} | {track} | {f(g('F', 'accuracy'))} | {f(g('I', 'accuracy'))} | {f(g('R', 'accuracy'))} | "
                     f"{f(g('R', 'decoy_rate'))} | {f(g('L', 'accuracy'))} | {f(g('P', 'excess'))} | {f(g('P', 'brier'))} | "
                     f"{f(cal.get('bss_vs_climatology'))} | {f(cal.get('ece'))} | {f(g('P', 'dir_ok'))} | "
                     f"{f(g('P', 'cover80'))} | {f(g('M', 'judge_score'))} | {f((t.get('cost') or {}).get('tokens'))} | "
                     f"{f((t.get('cost') or {}).get('seconds'))} |")
    L += ["", "## Rules", "", "| rule | a vs b | track | slice / metric | n | point | 95% CI | per run | passed |",
          "|---|---|---|---|---|---|---|---|---|"]
    for k, v in ev["rules"].items():
        L.append(f"| {k}{' (descriptive)' if v['descriptive'] else ''} | {v['a']} vs {v['b']} | {v['track']} | "
                 f"{v['slice']} / {v['metric']} | {v['n']} | {v['point']} | {v['ci95']} | "
                 f"{', '.join(f'{r}: {p:.3g}' for r, p in v['per_run'].items())} | {v['passed']} |")
    L += ["", f"## Decisions (Round 4 recall no-harm for {x}: {ev.get('r4_noharm')})", ""] + \
        [f"- **{k}**: {v}" for k, v in ev["decisions"].items()]
    L += ["", f"Voided (run, track, session): {len(card['_voids'])}."]
    return "\n".join(L) + "\n"


def main(argv: Optional[List[str]] = None) -> Dict[str, Any]:
    import argparse
    ap = argparse.ArgumentParser()
    ap.add_argument("--run", required=True)
    ap.add_argument("--run-ids", required=True)
    ap.add_argument("--x", default="B2")
    ap.add_argument("--base", default="A")
    ap.add_argument("--judge", default="stub", choices=["stub", "claude"])
    ap.add_argument("--confirm-paid-judge", action="store_true")
    ap.add_argument("--r4-noharm", default="unknown", choices=["pass", "fail", "unknown"],
                    help="Round 4's NH_pool verdict for the arm under test (score4.py --x B2)")
    ap.add_argument("--out", default=None)
    ap.add_argument("--quiet", action="store_true")
    a = ap.parse_args(argv)
    if a.judge == "claude" and not a.confirm_paid_judge:
        raise SystemExit("--judge claude is a paid opus call per memo: pass --confirm-paid-judge after Joe's go/no-go")
    run_ids = a.run_ids.split(",")
    out = a.out or os.path.join(a.run, "score", "_".join(run_ids))
    os.makedirs(out, exist_ok=True)
    T = IT.load()
    judge = J.Judge(a.judge, os.path.join(a.run, f"judge5_{a.judge}.jsonl"))
    rows, sess = load(a.run, run_ids, T, BU.index(a.run), judge)
    rules = json.load(open(RULES))
    ev = evaluate(rows, sess, run_ids, rules, a.x, a.base, a.r4_noharm)
    card = scorecard(rows, sess)
    with open(os.path.join(out, "rows.jsonl"), "w", encoding="utf-8") as f:
        for r in rows:
            f.write(json.dumps(r, default=str) + "\n")
    with open(os.path.join(out, "compare.json"), "w", encoding="utf-8") as f:
        json.dump({"scorecard": card, "evaluation": ev, "judge": a.judge}, f, indent=1, default=str)
    md = render_md(card, ev, run_ids)
    with open(os.path.join(out, "scorecard.md"), "w", encoding="utf-8") as f:
        f.write(md)
    if not a.quiet:
        print(md)
    return {"card": card, "evaluation": ev, "rows": rows, "sess": sess}


if __name__ == "__main__":
    main()
