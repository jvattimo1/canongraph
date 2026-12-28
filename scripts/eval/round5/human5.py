"""Joe's blind memo set for group M (at most 10 items, shuffled, arm labels hidden) and its scorer.

    python scripts/eval/round5/human5.py build --run RUN --run-id r1 [--arms A,B2] [--out DIR]
    python scripts/eval/round5/human5.py score --sheet DIR/scoring_sheet.csv --key DIR/sealed/key.json

`build` takes the seq-track memos of projects p2..p6 for the two arms (10 memos), anonymizes them (tool and
product names replaced by [tool], as the judge sees them), shuffles them with a fixed seed and writes:
  DIR/items/item_01.md ...   the decision question, a short fact sheet of what is actually true, the memo
  DIR/scoring_sheet.csv      item, quality_1to5, would_act_yes_no, better_than_a_typical_analyst_yes_no, notes
  DIR/sealed/key.json        item -> arm, project (do not open before scoring)
`score` unseals: mean quality per arm, would-act rate, and the paired difference per project.
"""
from __future__ import annotations

import csv
import json
import os
import random
import sys
from typing import Any, Dict, List

import common5 as C
import grade5 as G
import items5 as IT
import judge as J3             # noqa: E402

PROJECTS = ("p2", "p3", "p4", "p5", "p6")
SEED = 20261024


def build(run: str, run_id: str, arms: List[str], out: str) -> Dict[str, Any]:
    C.refuse_owner(run)
    T = IT.load()
    memos = []
    for arm in arms:
        p = os.path.join(run, "results", run_id, f"{arm}__seq.jsonl")
        recs = {json.loads(l)["sid"]: json.loads(l) for l in open(p, encoding="utf-8") if l.strip()}
        for pid in PROJECTS:
            rec = recs.get(f"{pid}.s4")
            ans = G.extract((rec or {}).get("text") or "") or {}
            memos.append({"arm": arm, "project": pid, "memo": J3.anonymize(G._flat(ans.get("memo")).strip())})
    random.Random(SEED).shuffle(memos)
    memos = memos[:10]
    os.makedirs(os.path.join(out, "items"), exist_ok=True)
    os.makedirs(os.path.join(out, "sealed"), exist_ok=True)
    key = {}
    for i, m in enumerate(memos):
        iid = f"item_{i + 1:02d}"
        key[iid] = {"arm": m["arm"], "project": m["project"]}
        pr = T["projects"][m["project"]]
        tk = next(t for t in pr["sessions"][3]["tasks"] if t["kind"] == "memo")
        f = tk["gold"]["facts"]
        lines = [f"# {iid}", "", f"**Project type:** {pr['type'].replace('_', ' ')}  ", f"**Client:** {f['client']}", "",
                 f"**Decision question:** {tk['text'].split(': ', 1)[-1]}", "", "## What is actually true (hidden from the writer)", "",
                 f"- What really drives the outcome: {f['driver']} (management credits {f['red_herring']}, which has no effect)",
                 f"- Most exposed next: {', '.join(f['most_exposed'])}", f"- {f['q4']}",
                 "- Live risks, most serious first: " + "; ".join(f"{r['entity']} ({r['kind'].replace('_', ' ')}, about ${r['exposure_k']}k)" for r in f["risks"]),
                 "- Resolved, NOT live: " + "; ".join(f"{r['entity']} ({r['kind'].replace('_', ' ')})" for r in f["resolved_non_risks"]),
                 "", "## The memo", "", m["memo"] or "_(no memo was written)_", ""]
        open(os.path.join(out, "items", f"{iid}.md"), "w", encoding="utf-8").write("\n".join(lines))
    with open(os.path.join(out, "scoring_sheet.csv"), "w", newline="", encoding="utf-8") as fh:
        w = csv.writer(fh)
        w.writerow(["item", "quality_1to5", "would_act_yes_no", "better_than_a_typical_analyst_yes_no", "notes"])
        for iid in key:
            w.writerow([iid, "", "", "", ""])
    json.dump(key, open(os.path.join(out, "sealed", "key.json"), "w"), indent=1)
    return {"items": len(key), "out": out}


def score(sheet: str, key_path: str) -> Dict[str, Any]:
    key = json.load(open(key_path))
    rows = list(csv.DictReader(open(sheet, encoding="utf-8")))
    by_arm: Dict[str, List[Dict[str, Any]]] = {}
    for r in rows:
        k = key.get(r["item"])
        if not k or not str(r.get("quality_1to5") or "").strip():
            continue
        by_arm.setdefault(k["arm"], []).append({"project": k["project"], "q": float(r["quality_1to5"]),
                                                "act": str(r.get("would_act_yes_no", "")).strip().lower().startswith("y")})
    out: Dict[str, Any] = {a: {"n": len(v), "quality_mean": round(sum(x["q"] for x in v) / len(v), 2),
                               "would_act": round(sum(x["act"] for x in v) / len(v), 2)} for a, v in by_arm.items() if v}
    arms = sorted(by_arm)
    if len(arms) == 2:
        a, b = arms
        qa = {x["project"]: x["q"] for x in by_arm[a]}
        qb = {x["project"]: x["q"] for x in by_arm[b]}
        both = sorted(set(qa) & set(qb))
        out["paired"] = {"projects": both, f"{b}_minus_{a}": round(sum(qb[p] - qa[p] for p in both) / len(both), 2) if both else None}
    return out


if __name__ == "__main__":
    import argparse
    ap = argparse.ArgumentParser()
    ap.add_argument("cmd", choices=["build", "score"])
    ap.add_argument("--run")
    ap.add_argument("--run-id")
    ap.add_argument("--arms", default="A,B2")
    ap.add_argument("--out")
    ap.add_argument("--sheet")
    ap.add_argument("--key")
    a = ap.parse_args()
    if a.cmd == "build":
        print(json.dumps(build(a.run, a.run_id, a.arms.split(","), a.out or os.path.join(a.run, "human", a.run_id))))
    else:
        print(json.dumps(score(a.sheet, a.key), indent=1))
