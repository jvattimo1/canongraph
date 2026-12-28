"""The ADVERSARIAL stress run for recency in ranking (CG 2.6 → 2.7).

Every document in the standing retrieval evals (tests/eval/eval.py, tests/eval/tokens_to_answer)
is given a RANDOM "as of" date — a month drawn uniformly from 2019–2026, seeded by its doc id, so
it is the same every run and uncorrelated with relevance. Recency can then only HURT: any recall
or token cost lost is the price of the tie-break when dates carry no information. The run is
repeated per condition:

    off        CG_RECENCY_TIEBREAK=off — pure relevance order
    gap18      the tie-break with the 2.6 out-of-date gap (CG_OLDER_MONTHS=18)
    gap12      the tie-break with the 2.7 gap (12 months, the default)
    band_only  the tie-break's band re-order alone (the out-of-date rule never fires)

    python scripts/eval/recency_stress.py [--json out.json] [--seeds 26,27,28]

Counts only; nothing about any real memory.
"""
from __future__ import annotations

import argparse
import hashlib
import io
import json
import os
import sys
import contextlib

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, REPO)

CONDITIONS = {"off": {"CG_RECENCY_TIEBREAK": "off"},
              "gap18": {"CG_RECENCY_TIEBREAK": "on", "CG_OLDER_MONTHS": "18"},
              "gap12": {"CG_RECENCY_TIEBREAK": "on", "CG_OLDER_MONTHS": "12"},
              # the band re-order alone: an out-of-date gap no pair of dates reaches
              "band_only": {"CG_RECENCY_TIEBREAK": "on", "CG_OLDER_MONTHS": "999"}}


def _random_dates(seed: int):
    from canongraph.docdates import fold as F
    from canongraph.docdates import parse as P
    real = F.dates

    def fake(store):
        out = {}
        for doc_id, d in real(store).items():
            h = int(hashlib.sha256(f"{seed}:{doc_id}".encode()).hexdigest(), 16)
            y, m = 2019 + h % 8, 1 + (h // 8) % 12
            o = P.ordinal(y, m)
            out[doc_id] = {"from_month": o, "to_month": o, "precision": "month",
                           "label": f"{y:04d}-{m:02d}", "display": f"{m}/{y}", "basis": "stress"}
        return out
    return real, fake


def run(seed: int) -> dict:
    from canongraph.docdates import fold as F
    from tests.eval import eval as E, tokens_to_answer as T
    real, fake = _random_dates(seed)
    out = {}
    saved = {k: os.environ.get(k) for k in ("CG_RECENCY_TIEBREAK", "CG_OLDER_MONTHS")}
    F.dates = fake
    try:
        for name, env in CONDITIONS.items():
            os.environ.update(env)
            if "CG_OLDER_MONTHS" not in env:
                os.environ.pop("CG_OLDER_MONTHS", None)
            with contextlib.redirect_stdout(io.StringIO()):
                res = {r.name: r for r in E.run_all()}
                tta = T.run_benchmark()
            out[name] = {
                "answer_bearing_recall@1": round(res["answer-bearing recall@1"].value, 3),
                "search_recall@1": round(res["search recall@1"].value, 3),
                "search_recall@5": round(res["search recall@5"].value, 3),
                "paraphrase_recall@1": round(res["paraphrase recall@1"].value, 3),
                "tta_cg_search_mean_tokens": round(tta["arms"]["cg-search"]["mean_tokens"], 1),
                "tta_cg_search_correct": f"{tta['arms']['cg-search']['correct']}/"
                                         f"{tta['arms']['cg-search']['questions']}"}
    finally:
        F.dates = real
        for k, v in saved.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v
    return out


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--json")
    ap.add_argument("--seeds", default="26")
    a = ap.parse_args()
    rep = {f"seed{s}": run(int(s)) for s in a.seeds.split(",")}
    print(json.dumps(rep, indent=1))
    if a.json:
        with open(a.json, "w") as fh:
            json.dump(rep, fh, indent=1)


if __name__ == "__main__":
    main()
