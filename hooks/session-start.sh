#!/usr/bin/env bash
# CanonGraph SESSION-START MEMORY DIGEST (Fable P3) — SessionStart hook shim.
#
# NOTHING today reminds the in-session agent to actually capture structured facts (entities/
# relationships) as it works: the `capture` skill is model-invoked, and during heads-down coding
# the model gets no nudge. Meanwhile the one capture path that provably works while you work is
# the IN-SESSION agent writing through its OWN running MCP server (in-process, holds the lock,
# projects immediately) — so the fix is to DRIVE that path via hook-injected context rather than
# spawn a second process (see hooks/capture-session.sh's retirement of the `claude -p` respawn).
#
# Claude Code merges a SessionStart hook's `additionalContext` straight into the new session. This
# hook emits a compact memory digest (`canongraph digest` — LOG-STORE-ONLY, never opens the Kùzu
# graph, so it is always safe to run even while a server holds the graph's single-writer lock)
# plus a standing instruction to capture proactively. One hook, three effects: (a) the model
# actually gets reminded to capture as it works, (b) the digest doubles as the "here's what you
# already know" token-savings pitch at session start, and (c) the pending-inbox count folded into
# the digest surfaces capture health with zero terminal commands.
#
# W1-3: that digest is now a DIFF ("since you last visited"), not a static summary — and it is
# SILENT when nothing changed. This script needs NO change for that: the `[ -z "$DIGEST" ]` guard
# below already turns an empty digest into a clean, output-free exit 0. Deliberately unchanged.
#
# NON-INTRUSIVE by design: SessionStart is non-blocking, and this script swallows every error and
# ALWAYS exits 0 — a digest failure (missing binary, empty profile, a corrupt log store) must
# never wedge or delay a new session. It emits NOTHING (not even a blank additionalContext) when
# there's nothing to say. Setup-wizard P0 carved out ONE exception to that silence: a missing
# binary now emits a short recovery line (the plugin is installed — this hook running proves it —
# so silence there was hiding a broken install, not avoiding noise); and an in-progress setup
# adds a resume hint. A healthy install with nothing new to report is as silent as ever.
set -u

# PATH robustness (Fable F4/P6): prefer the ABSOLUTE binary path `canongraph serve` recorded at
# its own startup (a GUI-launched app like Claude Desktop doesn't inherit your shell's PATH, so a
# bare `command -v canongraph` silently no-ops when the binary lives somewhere like ~/.local/bin
# that isn't on the app's PATH); fall back to a PATH lookup. No-op cleanly (exit 0) if neither
# resolves — nothing to inject.
# CANONGRAPH_BIN first: the CanonGraph APP installs these hooks with it set to its own
# `canongraph` launcher (~/Library/Application Support/CanonGraph/bin/canongraph, which execs the
# engine bundled in the app) — a person who only has the app has no other canongraph to call.
CG_BIN="${CANONGRAPH_BIN:-}"
if [ -z "$CG_BIN" ] || [ ! -x "$CG_BIN" ]; then
  CG_BIN="$(cat "${CANONGRAPH_HOME:-$HOME/.canongraph}/bin" 2>/dev/null)"
fi
if [ -z "$CG_BIN" ] || [ ! -x "$CG_BIN" ]; then
  CG_BIN="$(command -v canongraph 2>/dev/null || true)"
fi
# Last: the app's own launcher at its stable path (installed by the app on every launch).
# (CG_HOOKS_NO_APP_LAUNCHER=1 is the test suite's seam: tests run with the developer's real HOME,
# where a real app may be installed — they must never exec it.)
if { [ -z "$CG_BIN" ] || [ ! -x "$CG_BIN" ]; } && [ "${CG_HOOKS_NO_APP_LAUNCHER:-0}" != "1" ]; then
  _APP_CLI="$HOME/Library/Application Support/CanonGraph/bin/canongraph"
  if [ -x "$_APP_CLI" ]; then CG_BIN="$_APP_CLI"; else CG_BIN=""; fi
fi
if [ -n "$CG_BIN" ] && [ ! -x "$CG_BIN" ]; then CG_BIN=""; fi
if [ -z "$CG_BIN" ]; then
  # Setup-wizard P0: a missing binary is NO LONGER a silent no-op. This hook only runs when
  # the integration is installed — so the user opted in, the MCP server just can't start, and
  # "Claude quietly has no memory tools" was the single most common first-five-minutes
  # failure. One short recovery line in-session, instead of nothing. The fix is in the APP
  # (cli.INSTALL_COMMAND — keep them identical). Static text, printed without python3: a Mac
  # whose app is gone has no bundled interpreter either.
  printf '%s\n' '{"hookSpecificOutput": {"hookEventName": "SessionStart", "additionalContext": "The CanonGraph integration is installed in Claude Code, but the CanonGraph app (whose engine it runs) was not found, so the memory server cannot start and no memory tools are available. If the user wants their memory working: install or reopen the CanonGraph app, then Open CanonGraph → Settings → AI → Connect Claude Code, restart this client, and say \u0027set up canongraph\u0027 to finish guided setup."}}'
  exit 0
fi

# Setup-wizard P0: an in-progress setup (the advisory marker `canongraph setup begin`
# writes) means the flow was interrupted — usually by the mandatory mid-setup client
# restart. Offer to resume. Corrupt/absent state reads as empty (advisory data, never a
# reason to fail a session start).
_STATE_FILE="${CANONGRAPH_HOME:-$HOME/.canongraph}/setup/state.json"
RESUME=""
if [ -f "$_STATE_FILE" ]; then
  RESUME="$(python3 - "$_STATE_FILE" <<'EOF' 2>/dev/null || true
import json
import sys

try:
    with open(sys.argv[1], encoding="utf-8") as f:
        state = json.load(f)
except Exception:
    state = None
if isinstance(state, dict) and state.get("phase") == "in-progress":
    started = state.get("started_at") or "recently"
    print("A CanonGraph setup is in progress (started %s) — offer to resume it: run "
          "`canongraph setup status --json` and continue from the first incomplete step "
          "of the setup skill." % started)
EOF
)"
fi

# PROFILE PINNING: mirrors capture-session.sh/capture-stop.sh — when a multi-profile user has
# pinned CANONGRAPH_PROFILE for this session's server, the digest must describe the SAME memory,
# not whatever the mutable active-profile pointer currently points at. Word-split of
# $_PROFILE_ARG is intentional.
_PROFILE_ARG=""
if [ -n "${CANONGRAPH_PROFILE:-}" ]; then
  _PROFILE_ARG="--profile ${CANONGRAPH_PROFILE}"
fi

# `canongraph digest` is log-store-only (no Kùzu open, no embedder load) — cheap and safe to run
# unconditionally here. Any failure (missing profile, corrupt store, anything) is swallowed by
# `|| true`, which yields an empty DIGEST -> exit 0 below, never a crash or a stall.
# cg248: `--app claude-code`: the "Last time here" lines carry only what was asked through Claude Code
# (another app's questions would go to this app's provider without the person's say).
DIGEST="$("$CG_BIN" $_PROFILE_ARG digest --app claude-code 2>/dev/null)"
_DIGEST_RC=$?
[ "$_DIGEST_RC" = "0" ] || DIGEST=""

# cg64: the PROJECT LEDGER (what earlier sessions concluded, decided, left open; hypotheses and
# forecasts) — log-store-only like the digest, capped at 7,000 characters (Claude Code keeps 10,000
# of a hook's context), silent when the memory has no ledger yet. Only real ledger output is used
# (an older engine without the command prints nothing useful).
LEDGER="$("$CG_BIN" $_PROFILE_ARG ledger session-start 2>/dev/null || true)"
case "$LEDGER" in
  "PROJECT LEDGER"*) ;;
  *) LEDGER="" ;;
esac
if [ -z "$DIGEST" ] && [ -z "$RESUME" ] && [ -z "$LEDGER" ]; then
  exit 0
fi

# Emit the SessionStart hookSpecificOutput contract via a small inline python3 (no jq/JSON-in-bash
# escaping footguns). A quoted heredoc (<<'EOF') so the digest (and the resume line) travel ONLY
# via argv, never interpolated into the python source (safe against a digest line containing
# quotes/backslashes). Both may be present; either alone justifies output.
python3 - "$DIGEST" "$RESUME" "$LEDGER" <<'EOF'
import json
import sys

digest = sys.argv[1] if len(sys.argv) > 1 else ""
resume = sys.argv[2] if len(sys.argv) > 2 else ""
ledger = sys.argv[3] if len(sys.argv) > 3 else ""
BUDGET = 9000  # Claude Code keeps 10,000 characters of a hook's context; stay clear of it


def fit(text, room, marker):
    """text trimmed by WHOLE lines to at most `room` characters; a visible marker says how many
    lines were left out. Never cuts a line in half."""
    if len(text) <= room:
        return text
    lines = text.split("\n")
    kept = []
    used = 0
    for i, line in enumerate(lines):
        mk = marker % (len(lines) - i)
        if used + len(line) + 1 + len(mk) > room:
            break
        kept.append(line)
        used += len(line) + 1
    mk = marker % (len(lines) - len(kept))
    return ("\n".join(kept) + "\n" + mk) if kept else mk[:room]


parts = []
room = BUDGET
if ledger:
    ledger = fit(ledger, room, '+%d more line(s) \u2014 read(doc="@ledger")')
    parts.append(ledger)
    room -= len(ledger) + 1
if digest and room > 0:
    tail = ("\nUsing it: search, then read, then cite document + locator; map shows how things "
            "tie together and which documents to read; run_script computes counts and totals. "
            "As you work, save durable decisions and conclusions with remember (one short note: "
            "what, why, which document), proactively; the canongraph capture skill files "
            "structured facts instead through manage (resolve before ingest, honest confidence, "
            "salient-only); manage(action=\"help\") lists the write and admin actions.")
    head = "CanonGraph memory is active for this project.\n"
    body = fit(digest, max(room - len(head) - len(tail), 0),
               "+%d more line(s) \u2014 run `canongraph digest`")
    block = head + body + tail
    if len(block) <= room:
        parts.append(block)
        room -= len(block) + 1
if resume and room > 0:
    parts.append(resume[:room])
print(json.dumps({
    "hookSpecificOutput": {
        "hookEventName": "SessionStart",
        "additionalContext": "\n".join(parts),
    }
}))
EOF

exit 0
