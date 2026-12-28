"""Stage 2 — the eval gates, replay mode (recorded model answers; no live model needed).

    python scripts/gate/evals.py [--quick] [--ci] [--result out.json]

  retrieval + resolution   tests/eval/eval.py — every metric against tests/eval/thresholds.py
  table QA                 its "table answer accuracy" row (7 questions, HARD floor 1.000)
  tokens-to-answer         tests/eval/tokens_to_answer.py — TOKENS_TO_ANSWER_THRESHOLDS
  autonomy                 scripts/autonomy_eval.py without a model: the policy's auto precision,
                           the tentative tier's coverage/precision, independence (no false
                           independence on the synthetic copy/version/paste set)
  relation filling         scripts/pairs_eval.py --corpus e2e|anaphora|heldout — replays the
                           RECORDED model scores (tests/eval/pairs_scores.*.json)
  reference resolution     scripts/coref_eval.py --rules-only — per-rule precision
  held-out replay          scripts/gate/heldout.py — the sealed real-project question set through
                           search, held against its baseline (skipped where the set is absent)

The replay evals are deterministic, so each is also compared with the result committed next to
it (tests/eval/*_result.json): a drift is a WARNING (something changed the pipeline — look), a
threshold miss is a FAILURE. The autonomy / pairs / coref evals run GLiNER2; with --ci and no
model on the machine they are skipped, loudly.
"""
from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
import tempfile
import time

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))))
from scripts.gate.common import REPO, Checks, stage_main  # noqa: E402

# Floors under the committed measurement (2026-09-27, 80 findings, all labelled: auto 0.941 ·
# coverage 0.562 · tentative 0.718; with the model's veto: auto 1.000 · tentative 0.926),
# with margin: precision is the quality promise, coverage the convenience one.
AUTONOMY_FLOORS = {"earning.auto_precision": 0.90, "tentative.coverage": 0.45,
                   "tentative.tentative_precision": 0.65}
PAIRS_FLOORS = {"e2e": 0.90, "anaphora": 0.90, "heldout": 0.70}
COREF_PRECISION_FLOOR = 0.95


def _metric_checks(checks: Checks, results, thresholds, label: str) -> None:
    for r in results:
        spec = thresholds.get(r.name)
        v = r.value
        if spec is None:
            checks.add(f"{label}: {r.name}", "pass", f"{v:.3f} (reported, no threshold)")
            continue
        thr, d = spec["threshold"], spec.get("direction", ">=")
        ok = v >= thr if d == ">=" else v <= thr
        checks.add(f"{label}: {r.name}", "pass" if ok else "fail", f"{v:.3f} {d} {thr}",
                   value=round(v, 4))


def _gliner_present() -> bool:
    try:
        import canongraph.gliner_onnx as g
        g.bundle_manifest()
        return True
    except Exception:  # noqa: BLE001
        return False


def _run_json(cmd, timeout, log) -> dict:
    out = os.path.join(tempfile.mkdtemp(prefix="cg-gate-eval-"), "out.json")
    with open(log, "ab") as fh:
        fh.write(f"\n$ {' '.join(cmd)} --json {out}\n".encode())
        fh.flush()
        r = subprocess.run(cmd + ["--json", out], cwd=REPO, stdout=fh, stderr=subprocess.STDOUT,
                           timeout=timeout, env={**os.environ, "PYTHONPATH": REPO})
    if r.returncode != 0 or not os.path.exists(out):
        raise RuntimeError(f"{os.path.basename(cmd[1])} exited {r.returncode}")
    return json.load(open(out))


def evals(checks: Checks, args) -> None:
    os.environ.setdefault("HF_HUB_OFFLINE", "1")
    log = args.log or os.path.join(tempfile.mkdtemp(prefix="cg-gate-eval-"), "evals.log")
    from tests.eval import thresholds as T
    results = tta = None
    with checks.step("retrieval + resolution eval ran") as box:
        t0 = time.monotonic()
        from tests.eval import eval as E
        results = E.run_all()
        with open(log, "a") as fh:
            fh.write(E.format_scorecard(results) + "\n")
        box["detail"] = f"{len(results)} metrics in {time.monotonic() - t0:.0f}s"
    if results is not None:
        table = [r for r in results if r.name == "table answer accuracy"]
        _metric_checks(checks, [r for r in results if r.name != "table answer accuracy"],
                       T.THRESHOLDS, "retrieval")
        _metric_checks(checks, table, T.THRESHOLDS, "table QA")
    if args.quick:
        checks.skip("tokens-to-answer / autonomy / pairs / coref", "--quick")
        return
    with checks.step("tokens-to-answer eval ran") as box:
        from tests.eval import tokens_to_answer as TTA
        t0 = time.monotonic()
        tta = TTA.gate_metrics()
        box["detail"] = f"{time.monotonic() - t0:.0f}s"
    if tta is not None:
        _metric_checks(checks, tta, T.TOKENS_TO_ANSWER_THRESHOLDS, "tokens-to-answer")

    if not _gliner_present():
        status = "skip" if args.ci else "fail"
        checks.add("autonomy / pairs / coref evals", status,
                   "GLiNER2 ONNX export not on this machine — these evals run the extractor")
        return
    py = args.python
    with checks.step("autonomy eval (no model): policy, tentative tier, independence") as box:
        a = _run_json([py, "scripts/autonomy_eval.py", "--skip-pooled"], 2400, log)
        sc = a["scenarios"]
        earn = sc["earning"]["before_spotchecks"]
        tent = sc["earning+tentative (no model)"]["before_spotchecks"]
        got = {"earning.auto_precision": earn.get("auto_precision") or 0,
               "tentative.coverage": tent.get("coverage") or 0,
               "tentative.tentative_precision": tent.get("tentative_precision") or 0}
        low = {k: v for k, v in got.items() if v < AUTONOMY_FLOORS[k]}
        falsely_indep = [k for k, v in (a["independence"].get("synthetic_cases") or {}).items()
                         if v.get("false_independence")]
        box["metrics"] = got
        box["detail"] = " · ".join(f"{k} {v:.3f} (≥ {AUTONOMY_FLOORS[k]})" for k, v in got.items())
        if low or falsely_indep:
            raise AssertionError(f"below floor: {low}; false independence: {falsely_indep}")
        ref = json.load(open(os.path.join(REPO, "tests", "eval", "autonomy_eval_result.json")))
        ref_t = ref["scenarios"]["earning+tentative (no model)"]["before_spotchecks"]
        # Ratios wobble by a finding or two between runs (measured: the no-model tentative
        # precision read 0.692, 0.718 and 0.737 on three runs of the same tree).
        # Counts may move by a finding or two as well (measured 79 / 80 / 80 findings on three runs
        # of one tree: GLiNER2 scores that sit on the threshold). Beyond that it is a real drift.
        def moved(k):
            a, b = ref_t.get(k), tent.get(k)
            if a is None or b is None:
                return a != b
            if isinstance(a, float) or isinstance(b, float):
                return abs(a - b) > 0.035
            return abs(a - b) > 2
        drift = [f"{k} {ref_t.get(k)} → {tent.get(k)}" for k in
                 ("findings", "auto", "coverage", "tentative_precision") if moved(k)]
        if drift or (tent.get("unlabelled") or 0) > 2:
            box["status"] = "warn"
            box["detail"] += (f" — DRIFT from the committed result ({'; '.join(drift)}); "
                              f"{tent.get('unlabelled')} findings have no hand label (labels "
                              f"stale for the current extractor — they count as not handled)")
    ref = json.load(open(os.path.join(REPO, "tests", "eval", "pairs_eval_result.json")))
    for corpus, floor in PAIRS_FLOORS.items():
        with checks.step(f"relation filling replay ({corpus}): pairs precision") as box:
            p = _run_json([py, "scripts/pairs_eval.py", "--corpus", corpus], 1800, log)
            pr = p["pairs"]["precision"] or 0
            box["metrics"] = {"precision": pr, "n": p["pairs"]["n"]}
            box["detail"] = (f"{p['pairs']['right']}/{p['pairs']['n']} right = {pr:.3f} (≥ {floor}); "
                             f"shipped triples {p['triples']['precision']}")
            if pr < floor:
                raise AssertionError(box["detail"])
            want = (ref.get(corpus) or {}).get("pairs") or {}
            if want and (want.get("n"), want.get("right")) != (p["pairs"]["n"], p["pairs"]["right"]):
                box["status"] = "warn"
                box["detail"] += (f" — DRIFT from the committed result "
                                  f"({want.get('right')}/{want.get('n')})")
    with checks.step("reference resolution (coref rules): per-rule precision") as box:
        c = _run_json([py, "scripts/coref_eval.py", "--rules-only"], 900, log)
        rules = (c.get("resolution") or {}).get("per_rule") or {}
        lowp = {k: v["precision"] for k, v in rules.items()
                if v.get("precision") is not None and v["precision"] < COREF_PRECISION_FLOOR}
        box["detail"] = f"{len(rules)} rules, precision ≥ {COREF_PRECISION_FLOOR} on all but {lowp or 'none'}"
        if lowp:
            raise AssertionError(box["detail"])
    # The sealed question set on a real project (scripts/gate/heldout.py): lives outside the
    # repository, so CI and a machine without it skip, loudly. Numbers and ids only.
    if args.ci:
        checks.skip("held-out replay", "NOT RUN in CI: the sealed set holds real project content")
    else:
        from scripts.gate import heldout as _heldout
        _heldout.heldout(checks, _heldout._parser().parse_args(["--python", py]))


def _parser():
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--python", default=sys.executable)
    ap.add_argument("--quick", action="store_true")
    ap.add_argument("--ci", action="store_true")
    ap.add_argument("--log")
    return ap


if __name__ == "__main__":
    sys.path.insert(0, REPO)
    stage_main(evals, _parser)
