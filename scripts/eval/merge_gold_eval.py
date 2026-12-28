"""cg80 — merge precision / recall of the self-resolving duplicates on the fictional gold set.

    python scripts/eval/merge_gold_eval.py [--gold tests/eval/merge_gold.json] [--json out.json]

Each gold case is one memory in miniature: two live nodes, the other names of that type, the
documents, an optional edge between the two. The verdict (`canongraph.selfresolve.classify`) is
merge / distinct / ask. Reported:

  precision   merges that are right / merges made            (target >= 0.98)
  recall      right merges / pairs that are truly one thing  (what is decided without a person)
  asked       pairs left for a person                          (should be the ambiguous ones)
  by_class    per gold class: merged / distinct / asked, and the mistakes by id
"""
from __future__ import annotations

import argparse
import collections
import json
import os
import sys
from typing import Any, Dict

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, REPO)

GOLD = os.path.join(REPO, "tests", "eval", "merge_gold.json")


def run_case(case: Dict[str, Any]) -> Dict[str, Any]:
    from canongraph import selfresolve as SR
    et = case["type"]
    a = SR.Node("a", et, case["a"], dict(case.get("a_props") or {}), 1)
    b = SR.Node("b", et, case["b"], dict(case.get("b_props") or {}), 0)
    others = [SR.Node(f"o{i}", et, n, {}, 0) for i, n in enumerate(case.get("others") or [])]
    docs = [(f"d{i}", t) for i, t in enumerate(case.get("docs") or [])]
    edges = [("a", "b")] if case.get("edge") else []
    ctx = SR.Context([a, b] + others, docs, edges)
    return SR.classify(a, b, ctx)


def folded_at_ingest(case: Dict[str, Any]) -> bool:
    """Two spellings identity folding (canongraph/identity.py) already makes ONE node at import —
    case, spacing, punctuation, an absent legal form. Such a pair never reaches the self-resolve
    pass in a real memory; scored apart (`ingest_folded`)."""
    from canongraph import identity
    fa = identity.fold_key(case["type"], case["a"])
    fb = identity.fold_key(case["type"], case["b"])
    return bool(fa and fb and identity.compatible(fa, fb))


def evaluate(path: str = GOLD, skip_ingest_folded: bool = False) -> Dict[str, Any]:
    with open(path, encoding="utf-8") as fh:
        gold = json.load(fh)["cases"]
    folded = [c for c in gold if folded_at_ingest(c)]
    if skip_ingest_folded:
        gold = [c for c in gold if not folded_at_ingest(c)]
    tp = fp = fn_ask = fn_distinct = tn = 0
    by_class: Dict[str, Dict[str, Any]] = collections.defaultdict(
        lambda: {"merge": 0, "distinct": 0, "ask": 0, "wrong": []})
    mistakes = []
    for c in gold:
        v = run_case(c)
        verdict = v["verdict"]
        row = by_class[c["class"]]
        row[verdict] += 1
        if verdict == "merge":
            if c["same"]:
                tp += 1
            else:
                fp += 1
                row["wrong"].append(c["id"])
                mistakes.append({"id": c["id"], "verdict": verdict, "code": v["code"]})
        else:
            if c["same"]:
                if verdict == "ask":
                    fn_ask += 1
                else:
                    fn_distinct += 1
                    row["wrong"].append(c["id"])
                    mistakes.append({"id": c["id"], "verdict": verdict, "code": v["code"]})
            else:
                tn += 1
    pos = tp + fn_ask + fn_distinct
    return {
        "cases": len(gold), "positives": pos, "negatives": len(gold) - pos,
        "merges": tp + fp, "right_merges": tp, "wrong_merges": fp,
        "precision": round(tp / (tp + fp), 4) if tp + fp else None,
        "recall": round(tp / pos, 4) if pos else None,
        "asked": sum(r["ask"] for r in by_class.values()),
        "kept_apart_wrongly": fn_distinct,
        "ingest_folded_cases": len(folded), "ingest_folded_skipped": bool(skip_ingest_folded),
        "by_class": {k: dict(v) for k, v in sorted(by_class.items())},
        "mistakes": mistakes,
    }


def main(argv=None) -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--gold", default=GOLD)
    ap.add_argument("--json")
    ap.add_argument("--skip-ingest-folded", action="store_true",
                    help="leave out pairs identity folding already merges at import")
    a = ap.parse_args(argv)
    rep = evaluate(a.gold, a.skip_ingest_folded)
    txt = json.dumps(rep, indent=1)
    if a.json:
        with open(a.json, "w") as fh:
            fh.write(txt)
    print(txt)


if __name__ == "__main__":
    main()
