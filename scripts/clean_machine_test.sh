#!/bin/bash
# The clean-machine test: the built CanonGraph.app as a brand-new user would run it — a temp HOME,
# PATH=/usr/bin:/bin, no uv/python/node/brew reachable, no HF caches, the internet blocked, the app
# copied into a temp Applications folder — then a first memory, the e2e corpus + a scanned PDF,
# OCR / extraction / search / answers, Claude Desktop connected and driven over stdio MCP beside
# the app's engine, the Claude Code integration installed and its hook run, and everything removed.
#
#   scripts/clean_machine_test.sh                       # the app built in this tree
#   scripts/clean_machine_test.sh /path/to/CanonGraph.app [--keep]
#
# The steps are in scripts/gate/clean_machine.py (also the release gate's `clean-machine` stage).
# The DEFINITIVE test — another macOS user account or a VM — is in docs/RELEASING.md.
set -euo pipefail
REPO="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
APP="${1:-$REPO/desktop/src-tauri/target/release/bundle/macos/CanonGraph.app}"
shift || true
# The OBSERVER needs the dev venv (the `mcp` client); the product under test never sees it.
PY="${CG_GATE_PYTHON:-}"
if [ -z "$PY" ]; then
  for c in "$REPO/.venv/bin/python" "$(git -C "$REPO" rev-parse --path-format=absolute --git-common-dir 2>/dev/null | xargs dirname 2>/dev/null)/.venv/bin/python"; do
    [ -x "$c" ] && PY="$c" && break
  done
fi
[ -n "$PY" ] || { echo "no dev venv python (set CG_GATE_PYTHON)"; exit 2; }
RESULT="$(mktemp -t cg-clean-result).json"
set +e
"$PY" "$REPO/scripts/gate/clean_machine.py" --app "$APP" --result "$RESULT" "$@"
rc=$?
set -e
"$PY" - "$RESULT" <<'PY'
import json, sys
rows = json.load(open(sys.argv[1]))["checks"]
bad = [r for r in rows if r["status"] == "fail"]
print(f"\nclean-machine: {len(rows) - len(bad)}/{len(rows)} checks passed" + (" — FAILED" if bad else ""))
PY
rm -f "$RESULT"
exit $rc
