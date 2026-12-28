#!/usr/bin/env bash
# CanonGraph AUTOMATIC CAPTURE (Fable #15) — SessionEnd hook shim.
#
# On session end, EXTRACTIVELY record the session transcript as searchable memory by invoking
# `canongraph spool-transcript` (Fable F1/P1). This RECORDS the session (the substantive
# user + assistant turns) as memory; it is NOT AI summarization — the engine has no LLM.
# The proactive `capture` skill is what extracts STRUCTURED facts during a session; this
# hook is the automatic safety-net that preserves the session itself so nothing is lost.
#
# spool-transcript (not ingest-transcript) is deliberate: it NEVER opens the graph or loads an
# embedder — it only writes one JSON file into the profile's capture inbox — so this hook can
# NEVER collide with a live `canongraph serve`'s Kùzu single-writer lock (F1), and never pays the
# embedder's cold-load cost on session end's time budget. The running server (or the next
# `canongraph drain`/CLI use) drains the inbox into the graph within about a minute.
#
# STRUCTURED CAPTURE (Fable F3/P3): growing the graph itself — not just the session archive — used
# to be an opt-in `claude -p` respawn here (CANONGRAPH_STRUCTURED_AUTOCAPTURE=1). That path is
# RETIRED by default: it cost a full extra session (30s+), silently required `claude` on the
# hook's PATH, and its child MCP server could never take the graph lock anyway (F1 — dead on
# arrival while you work). It is replaced by hooks/session-start.sh + hooks/precompact.sh, which
# drive the SAME structured capture in-session, through the agent's OWN running (lock-holding)
# server, at zero extra process/token cost. The old respawn survives ONLY as an explicit,
# documented-deprecated opt-in: set CANONGRAPH_STRUCTURED_AUTOCAPTURE=legacy (not "1") to restore
# it; the plain "1" value no longer spawns anything.
#
# NON-INTRUSIVE by design: SessionEnd is non-blocking, and this script swallows every
# error and ALWAYS exits 0 so a capture failure can never wedge Claude Code's session end.
# It no-ops cleanly when the `canongraph` binary is missing (the plugin registers config
# but does not install the CLI — mirroring /context-init's honesty) or when there is no
# usable transcript.
#
# DISABLE it any of these ways:
#   * set  CANONGRAPH_NO_AUTOCAPTURE=1  in your environment, or
#   * remove / rename  hooks/hooks.json  in the plugin, or
#   * uninstall the plugin.
set -u

# Opt-out switch.
if [ "${CANONGRAPH_NO_AUTOCAPTURE:-}" = "1" ]; then
  exit 0
fi

# PATH robustness (Fable F4/P6): a GUI-launched app (Claude Desktop) does not inherit your
# shell's PATH, so a bare `command -v canongraph` silently no-ops when the binary lives
# somewhere like ~/.local/bin (uv/pipx) that isn't on the app's PATH. Prefer the ABSOLUTE path
# `canongraph serve` recorded at its own startup; fall back to a PATH lookup. No-op cleanly
# (exit 0) if neither resolves — the binary is genuinely absent.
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
  exit 0
fi

# PROFILE PINNING (moved up from the background-worker section below so it's available to the
# `capture config --effective --json` probe right here too — plain bash var, the subshell later
# still inherits it unchanged). Word-split of $_PROFILE_ARG is intentional.
_PROFILE_ARG=""
if [ -n "${CANONGRAPH_PROFILE:-}" ]; then
  _PROFILE_ARG="--profile ${CANONGRAPH_PROFILE}"
fi

# Fetch the resolved profile's EFFECTIVE capture config ONCE (log-free, no backend open — hook-
# safe, the SAME probe capture-stop.sh uses). Both the `auto` global gate right below and the
# auto-demote floor at the bottom of this script read from this SAME JSON, so this hook can never
# disagree with `canongraph doctor` about whether auto-capture is paused, or with the
# server's own promote-side floor about what "the" demote floor is.
_CFG="$("$CG_BIN" $_PROFILE_ARG capture config --effective --json 2>/dev/null || true)"

# `capture.auto == false` (profile.json, set via `canongraph capture config --set auto=false`) is a GLOBAL
# opt-out for automatic capture, IN ADDITION to CANONGRAPH_NO_AUTOCAPTURE above (P6 review: `auto`
# was wired to nothing before this fix — capture_status/doctor reported capture paused while this
# hook kept firing regardless). CANONGRAPH_NO_AUTOCAPTURE, checked above, still wins outright.
_AUTO_ON="$(printf '%s' "$_CFG" | python3 -c '
import json, sys
try:
    d = json.load(sys.stdin)
    print("0" if d.get("auto") is False else "1")
except Exception:
    print("1")
' 2>/dev/null || echo 1)"
if [ "$_AUTO_ON" != "1" ]; then
  exit 0
fi

# The hook receives a JSON object on stdin. Pull `transcript_path` with stdlib python
# (no `jq` dependency). Any parse failure / absent field yields an empty string -> no-op.
INPUT="$(cat 2>/dev/null || true)"
TRANSCRIPT_PATH="$(printf '%s' "$INPUT" | python3 -c '
import json, sys
try:
    print((json.load(sys.stdin) or {}).get("transcript_path", ""))
except Exception:
    print("")
' 2>/dev/null || true)"

if [ -z "$TRANSCRIPT_PATH" ] || [ ! -f "$TRANSCRIPT_PATH" ]; then
  exit 0
fi

# Best-effort capture, OUT OF BAND. Run the ingest DETACHED in the BACKGROUND so this shim
# returns instantly and can NEVER hang session end — regardless of whether a `timeout` binary
# exists (macOS, the primary target, ships neither `timeout` nor `gtimeout`, so a foreground
# call would run uncapped and a slow first-time embedder load could stall session end).
# The very first capture may therefore run in the background while the embedder model
# loads/downloads; it finishes out-of-band. All output/errors are swallowed; we always exit 0.
#
# Belt-and-suspenders: if a `timeout`/`gtimeout` binary is present, still wrap the (already
# backgrounded) call so a wedged run is also time-bounded. Word-split of $_RUN is intentional.
if command -v timeout >/dev/null 2>&1; then
  _RUN="timeout 300"
elif command -v gtimeout >/dev/null 2>&1; then
  _RUN="gtimeout 300"
else
  _RUN=""
fi

# ── ONE ordered background worker ─────────────────────────────────────────────────────────────
# Run the whole pipeline in a SINGLE detached subshell, SEQUENTIALLY, so there is exactly one
# writer at a time and the steps happen in the right order:
#   1. extractive spool-transcript (always) — preserve the session verbatim, lock-free,
#   2. LEGACY-ONLY structured capture via `claude -p` (only if
#      CANONGRAPH_STRUCTURED_AUTOCAPTURE=legacy — RETIRED, see the header comment; the default
#      path is session-start.sh/precompact.sh driving in-session capture instead) — write
#      structured facts, unsure ones at low confidence,
#   3. auto-demote (unless CANONGRAPH_NO_AUTODEMOTE=1) — demote the low-confidence facts written in
#      steps 1-2 so they drop out of trusted recall. Running LAST, after capture completes, is why
#      this is sequenced: a parallel demote could race ahead of the capture and see nothing.
# Detached (setsid/nohup) + backgrounded so exiting this shim can't signal it and it can never hang
# session end. Every step is time-bounded by $_RUN and swallows all I/O.
# The auto-demote floor (P6 review fix): CANONGRAPH_DEMOTE_FLOOR, if EXPLICITLY set, wins outright
# (env override, fast path — mirrors capture-stop.sh's CANONGRAPH_STOP_CAPTURE pattern). Otherwise
# read `.demote_floor` from the SAME effective-capture-config JSON ($_CFG) fetched above for the
# `auto` gate — it already resolves defaults(0.35) < profile.json `capture.demote_floor` <
# CG_PRUNE_MIN_CONFIDENCE env, so this hook demotes at the EXACT floor the server's promote-side
# `_demote_floor()` uses, not a bash-only hardcoded 0.35 that ignores a profile-only override.
if [ -n "${CANONGRAPH_DEMOTE_FLOOR:-}" ]; then
  _FLOOR="${CANONGRAPH_DEMOTE_FLOOR}"
else
  _FLOOR="$(printf '%s' "$_CFG" | python3 -c '
import json, sys
try:
    d = json.load(sys.stdin)
    v = d.get("demote_floor")
    print(v if v is not None else 0.35)
except Exception:
    print(0.35)
' 2>/dev/null || echo 0.35)"
fi
case "$_FLOOR" in ''|*[!0-9.]*) _FLOOR=0.35 ;; esac   # sanitize: fall back on anything non-numeric
_CAP_PROMPT="Use the canongraph capture skill. Read the session transcript at ${TRANSCRIPT_PATH} and update the active CanonGraph memory with the durable, structured facts from it (decisions, entities, relationships), scoring confidence honestly. Do not ask questions; write unsure facts with low confidence (below 0.35)."

# PROFILE PINNING (see the $_PROFILE_ARG definition above, near the top of this script, which the
# background worker below inherits): this worker is DETACHED and runs asynchronously, so the
# mutable active-profile pointer may change (a multi-profile user switching memories) between
# session end and when the worker actually runs. Pinning to CANONGRAPH_PROFILE when set keeps
# session content in the RIGHT memory. When unset (the single-profile default — the common case),
# the resolved active profile is used, which for a one-memory user is always correct.

# A `( … ) &` subshell INHERITS the vars above (no export/new-process quirks), runs the steps in
# order, ignores SIGHUP (nohup-equivalent, cross-platform — macOS ships no `setsid`), and is
# disowned so exiting this shim can't signal it. Each step is time-bounded by $_RUN and can't fail
# the pipeline (`|| true`); the whole thing is best-effort and we always `exit 0` below.
(
  trap '' HUP INT
  $_RUN "$CG_BIN" $_PROFILE_ARG spool-transcript "$TRANSCRIPT_PATH" >/dev/null 2>&1 || true
  # RETIRED (Fable F3/P3): this used to fire on CANONGRAPH_STRUCTURED_AUTOCAPTURE=1 by default.
  # It now requires the explicit, documented-deprecated value "legacy" — a plain "1" no longer
  # spawns anything, because session-start.sh/precompact.sh drive the same structured capture
  # in-session (through the agent's own lock-holding server) without the extra process/token cost.
  if [ "${CANONGRAPH_STRUCTURED_AUTOCAPTURE:-}" = "legacy" ] && command -v claude >/dev/null 2>&1; then
    # REENTRANCY GUARD: the child `claude -p` will itself fire a SessionEnd hook when it exits —
    # which would re-invoke THIS script and spawn another `claude -p`, unbounded. Setting the
    # opt-out in the child's environment makes that child hook no-op (it exits early on
    # CANONGRAPH_NO_AUTOCAPTURE=1). The child still captures via the skill/MCP — only the hook is
    # suppressed — so recursion stops at depth 1.
    CANONGRAPH_NO_AUTOCAPTURE=1 $_RUN claude -p "$_CAP_PROMPT" >/dev/null 2>&1 || true
  fi
  if [ "${CANONGRAPH_NO_AUTODEMOTE:-}" != "1" ]; then
    $_RUN "$CG_BIN" $_PROFILE_ARG prune apply --min-confidence "$_FLOOR" --yes >/dev/null 2>&1 || true
  fi
) >/dev/null 2>&1 &
disown >/dev/null 2>&1 || true   # drop the bg job from the job table (belt-and-suspenders)

exit 0
