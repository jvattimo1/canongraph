"""Release-gate stage: the end-to-end acceptance harness, FAST mode (cg35).

    python scripts/gate/acceptance.py [--bin <frozen cg-sidecar> | --python PY] --out DIR --result R

A thin door: `scripts/e2e_acceptance.py --fast` writes its scorecard (scorecard.md / .json in
--out), `per_path.json` beside it (precision per extractor x kind x type|relation, per gold room) and, with --result, one gate check per scorecard row (PASS → pass, WARN → warn, FAIL →
fail, MANUAL / N/A → skip).

A1 (Graph Build 2.0): unless --rooms says otherwise the gate runs the fictional room AND the two
graph-gold rooms (the wow corpus and the cg30 data room), prints their gold tables and fails a
headline metric that loses more than 2 points against tests/eval/graph_gold/baseline.json."""
from __future__ import annotations

import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))))
from scripts.e2e_acceptance import main  # noqa: E402

if __name__ == "__main__":
    argv = sys.argv[1:]
    if not any(a == "--rooms" or a.startswith("--rooms=") for a in argv):
        argv = ["--rooms", "fictional,wow,dataroom", *argv]
    sys.exit(main(["--fast", *argv]))
