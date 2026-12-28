#!/bin/zsh
# Round 3 LEAN run (Amendment 1): everything between "the corpora exist" and the one run command.
# Usage: scripts/eval/round3/lean_prep.sh RUN        (RUN already holds corpora/ from `build.py corpora`)
#
# Step 2 is the ONLY paid step (arm D's schema proposals: one `claude -p` call per corpus, about $2 in all): the controller runs this script, nobody else. Builds are slow (the deal rooms keep a 610 s
# gap between their two batches; FUND is 1,067 files) and run niced.
set -euo pipefail
RUN=${1:?RUN dir}
cd "$(dirname "$0")/../../.."
PY=../../.venv/bin/python; [ -x $PY ] || PY=.venv/bin/python
N="nice -n 20 taskpolicy -b env CG_ONNX_THREADS=4 OMP_NUM_THREADS=4"
B=scripts/eval/round3/build.py
# 1. B/C memories: deal rooms with the conductor ON (the shipped default), FUND as in E0e (conductor off)
$=N $PY $B memories --run $RUN --home-name main --only deal_a,deal_b --llm
$=N $PY $B memories --run $RUN --home-name main --only fund
# 2. arm D: AI-designed schemas (PAID), then D's memories under them
$PY scripts/eval/round3/arm_d.py propose --run $RUN --proposer claude
$=N $PY $B memories --run $RUN --home-name ai_schema --topologies $RUN/topologies_d --only deal_a,deal_b --llm
$=N $PY $B memories --run $RUN --home-name ai_schema --topologies $RUN/topologies_d --only fund
# 3. free checks: the exposure contract of every arm
for m in deal_a fund; do $PY scripts/eval/round3/probe.py --run $RUN --memory $m; done
echo "READY: $PY scripts/eval/round3/run.py --run $RUN --run-id lean1 --agent claude --lean"
