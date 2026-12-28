#!/bin/zsh
# Real-use evaluation runner: build a FRESH memory from a whole data-room folder with this checkout's
# engine, then score it three ways — graph gold (per-file precision/recall), sampled precision judge,
# and the analyst Q&A set — and write everything to <REALEVAL>/runs/<date>/.
#
#   scripts/eval/real_folder_run.sh <folder> <realeval-dir> [--limit N] [--skip-build] [--tag NAME]
#
# <realeval-dir> holds the private inputs (never in the repo): qa.yaml, gold/ (YAMLs + manifest.tsv),
# files/ (the gold files, for table_records lookups), optional extra_files.txt (one absolute path per
# line: documents added to the build that are not in <folder>), and judge_cache.jsonl (shared across
# runs so a rerun only judges new facts).
#
# Load rules: runs under `caffeinate -i -s` and `nice -n 10` with CG_ONNX_THREADS=4; the build is one
# process, the judges are sequential headless Claude calls. Never touches ~/.canongraph.
# --limit N builds from the first N files only (smoke test); --skip-build reuses runs/<tag>/home.
# Env: PY (python with the engine's deps; default .venv/bin/python of this checkout or python3),
#      QA_MODEL (sonnet), GRADER_MODEL (opus), JUDGE_MODEL (opus), JUDGE_N (150), QA_ONLY (ids),
#      BUILD_TIMEOUT seconds (43200).
set -euo pipefail

usage() { sed -n '2,16p' "$0"; exit 2; }
[[ $# -ge 2 ]] || usage
FOLDER=${1:A}; RE=${2:A}; shift 2
LIMIT=""; SKIP_BUILD=0; TAG=$(date +%F)
while [[ $# -gt 0 ]]; do
  case $1 in
    --limit) LIMIT=$2; shift 2;;
    --skip-build) SKIP_BUILD=1; shift;;
    --tag) TAG=$2; shift 2;;
    *) usage;;
  esac
done

REPO=${0:A:h:h:h}
PY=${PY:-}
if [[ -z $PY ]]; then
  if [[ -x $REPO/.venv/bin/python ]]; then PY=$REPO/.venv/bin/python; else PY=python3; fi
fi
OUT=$RE/runs/$TAG
HOMEDIR=$OUT/home
OWNER=${HOME:A}/.canongraph
case ${HOMEDIR:A} in ${OWNER}*) echo "refusing: eval home inside ~/.canongraph"; exit 1;; esac
[[ -d $FOLDER ]] || { echo "no folder $FOLDER"; exit 1; }
[[ -f $RE/qa.yaml && -d $RE/gold ]] || { echo "need $RE/qa.yaml and $RE/gold/"; exit 1; }
mkdir -p $OUT
LOG=$OUT/run.log
export CG_ONNX_THREADS=${CG_ONNX_THREADS:-4} OMP_NUM_THREADS=${CG_ONNX_THREADS:-4} PYTHONPATH=$REPO
RUN=(caffeinate -i -s nice -n 10)
say() { print -r -- "[$(date '+%F %T')] $*" | tee -a $LOG; }

# OCR helper: the source engine finds cg-ocr only via CG_OCR_HELPER / PATH, so scanned PDFs used to be
# skipped silently. ocr_helper.py tries CG_OCR_HELPER, the installed app, the build cache, then
# compiles desktop/ocr/cg-ocr.swift; the answer (or a loud "OFF") goes in the log.
OCR_FOUND=$("$PY" $REPO/scripts/eval/ocr_helper.py 2>> $LOG) || OCR_FOUND=off
export CG_OCR_HELPER=$OCR_FOUND
if [[ $OCR_FOUND == off ]]; then say "!! OCR is OFF — scanned PDFs and images will be skipped (see log above)"
else say "OCR helper: $OCR_FOUND"; fi

say "repo $(git -C $REPO rev-parse --short HEAD 2>/dev/null || echo '?') · folder ${FOLDER:t} · out $OUT"

# ── 1. file list: every regular file in the folder (+ extra files), one per basename ────────────
LIST=$OUT/files.txt
"$PY" - "$FOLDER" "$RE/extra_files.txt" "${LIMIT:-0}" > $LIST <<'EOF'
import os, sys
folder, extra, limit = sys.argv[1], sys.argv[2], int(sys.argv[3])
paths = []
for root, dirs, files in os.walk(folder):
    dirs[:] = sorted(d for d in dirs if not d.startswith("."))
    for f in sorted(files):
        if not f.startswith("."):
            paths.append(os.path.join(root, f))
if os.path.exists(extra):
    paths += [l.strip() for l in open(extra) if l.strip() and not l.startswith("#")]
seen, out = set(), []
for p in paths:
    b = os.path.basename(p)
    if b in seen or not os.path.isfile(p):
        continue                      # the build stages files by basename: keep the first copy
    seen.add(b)
    out.append(p)
if limit:
    out = out[:limit]
print("\n".join(out))
EOF
say "files: $(wc -l < $LIST | tr -d ' ')"

# ── 2. build a fresh memory (diligence template) ─────────────────────────────────────────────────
if [[ $SKIP_BUILD -eq 0 ]]; then
  [[ -e $HOMEDIR ]] && { say "home exists — refusing to overwrite $HOMEDIR (use a new --tag)"; exit 1; }
  say "build start"
  $RUN "$PY" - "$LIST" "$HOMEDIR" "${BUILD_TIMEOUT:-43200}" >> $LOG 2>&1 <<'EOF'
import json, os, sys
sys.path.insert(0, os.path.join(os.environ["PYTHONPATH"], "scripts", "eval"))
import graph_quality as GQ   # the same build path graph_gold uses, without its 60-file cap
files = [l.strip() for l in open(sys.argv[1]) if l.strip()]
S, home, meta = GQ.build(None, home=sys.argv[2], files=files, template="diligence",
                         timeout=float(sys.argv[3]))
meta["home"] = home
print("BUILD", json.dumps(meta), flush=True)
EOF
  say "build done: $(grep '^BUILD' $LOG | tail -1)"
fi
say "ocr coverage"
BUILD_JSON=$(grep '^BUILD ' $LOG | tail -1 | sed 's/^BUILD //')
"$PY" $REPO/scripts/eval/ocr_coverage.py $HOMEDIR --build-meta "$BUILD_JSON" > $OUT/ocr_coverage.txt 2>> $LOG \
  || print "(ocr coverage unavailable)" > $OUT/ocr_coverage.txt
say "$(head -2 $OUT/ocr_coverage.txt | tr '\n' ' ')"
[[ -d $HOMEDIR ]] || { say "no memory at $HOMEDIR"; exit 1; }

# ── 3. graph gold (per-file precision / recall on the labelled files) ───────────────────────────
say "graph_gold"
$RUN "$PY" $REPO/scripts/eval/graph_gold.py dump $HOMEDIR --out $OUT/dump.json >> $LOG 2>&1
$RUN "$PY" $REPO/scripts/eval/graph_gold.py score --dump $OUT/dump.json --gold $RE/gold \
  --folder $RE/files --json $OUT/graph_gold.json --per-file > $OUT/graph_gold.txt 2>> $LOG || say "graph_gold failed"

# ── 4. sampled precision judge ───────────────────────────────────────────────────────────────────
say "sample_judge"
$RUN "$PY" $REPO/scripts/eval/sample_judge.py run $HOMEDIR --out $OUT/judge --n ${JUDGE_N:-150} \
  --model ${JUDGE_MODEL:-opus} --cache $RE/judge_cache.jsonl >> $LOG 2>&1 || say "sample_judge failed"

# ── 5. analyst Q&A ───────────────────────────────────────────────────────────────────────────────
say "qa_eval"
QA_ARGS=(--home $HOMEDIR --profile gq --qa $RE/qa.yaml --out $OUT/qa --model ${QA_MODEL:-sonnet}
         --grader-model ${GRADER_MODEL:-opus} --python $PY)
[[ -n ${QA_ONLY:-} ]] && QA_ARGS+=(--only $QA_ONLY)
$RUN "$PY" $REPO/scripts/eval/qa_eval.py run $QA_ARGS >> $LOG 2>&1 || say "qa_eval failed"

# ── 6. one summary ───────────────────────────────────────────────────────────────────────────────
{
  print "# Real-use evaluation — $TAG"
  print
  print "Folder \`${FOLDER:t}\` · files $(wc -l < $LIST | tr -d ' ') · engine $(git -C $REPO rev-parse --short HEAD 2>/dev/null || echo '?')"
  print; print "## Build"; print '```'; grep '^BUILD' $LOG | tail -1 || true; print '```'
  print; print "## Image-only coverage (counts)"; print '```'; cat $OUT/ocr_coverage.txt; print '```'
  print; print "## Graph gold"; print '```'; grep -v '"doc_type": null' $OUT/graph_gold.txt 2>/dev/null || true; print '```'
  print; cat $OUT/judge/precision.md 2>/dev/null || print "(no judge output)"
  print; cat $OUT/qa/scorecard.md 2>/dev/null || print "(no Q&A output)"
} > $OUT/summary.md
say "done → $OUT/summary.md"
