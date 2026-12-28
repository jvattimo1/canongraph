#!/usr/bin/env bash
# CanonGraph AS-YOU-WORK CAPTURE (Fable B3) — Stop hook shim.
#
# The SessionEnd hook (capture-session.sh) records the transcript once, when the session ENDS.
# This Stop hook runs the SAME extractive capture INCREMENTALLY as you work — after an assistant
# turn — so the memory grows during a long session, not only at the end. It calls
# `canongraph spool-transcript` (Fable F1/P1), not `ingest-transcript`: spooling never opens the
# graph or loads an embedder, so it can never collide with a live `canongraph serve`'s Kùzu lock
# and is near-instant on every turn. It reuses the session's STABLE doc_id, so each drain REPLACES
# the session document with the fuller transcript (idempotent; no duplicates). It does NOT run the
# expensive structured `claude -p` pass or the demote step — those stay at session end, where they
# belong.
#
# OPT-IN (this is more frequent than session-end capture, so it's off unless you ask):
#   * enable with  CANONGRAPH_STOP_CAPTURE=1  (env, power-user override), or
#   * set the profile's `capture.stop_hook: true` (profile.json, changeable via
#     `canongraph capture config --set stop_hook=true` — Fable F4/P6: a
#     GUI-launched app doesn't inherit your shell's env, so a setting that "looks on in your
#     terminal" can be silently off in reality; profile.json reaches the hook either way).
# DEBOUNCED so it can't thrash on every turn: at most once per CANONGRAPH_STOP_DEBOUNCE_SECONDS
# (default 90) per session.
#
# NON-INTRUSIVE, exactly like the SessionEnd hook: detached background worker, swallows every
# error, ALWAYS exits 0, no-ops cleanly when canongraph is missing or there's no transcript.
# Honors CANONGRAPH_NO_AUTOCAPTURE=1 (global off) and CANONGRAPH_PROFILE (profile pinning).
set -u

# Global opt-out (shared with the SessionEnd hook + reentrancy guard) -- a pure, fast env check,
# checked FIRST so it never even resolves the binary.
if [ "${CANONGRAPH_NO_AUTOCAPTURE:-}" = "1" ]; then
  exit 0
fi

# PATH robustness (Fable F4/P6): prefer the ABSOLUTE binary path `canongraph serve` recorded at
# its own startup; fall back to a PATH lookup. No-op cleanly (exit 0) if neither resolves.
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

_PROFILE_ARG=""
if [ -n "${CANONGRAPH_PROFILE:-}" ]; then
  _PROFILE_ARG="--profile ${CANONGRAPH_PROFILE}"
fi

# Fetch the resolved profile's EFFECTIVE capture config ONCE (log-free, no backend open — hook-
# safe). Both the `auto` global gate right below and the `stop_hook` opt-in further down read from
# this SAME JSON. NOTE (P6 review): this is now fetched UNCONDITIONALLY, even when
# CANONGRAPH_STOP_CAPTURE is explicitly set — `auto` is a MASTER switch (mirrors
# CANONGRAPH_NO_AUTOCAPTURE) that must pause this hook regardless of the per-hook stop_hook
# opt-in, so the old "fast path, no profile lookup" for an explicit CANONGRAPH_STOP_CAPTURE=1 no
# longer applies; the extra call is the same log-free, hook-safe probe used everywhere else here.
_CFG="$("$CG_BIN" $_PROFILE_ARG capture config --effective --json 2>/dev/null || true)"

# `capture.auto == false` (profile.json, set via `canongraph capture config --set auto=false`) is a GLOBAL
# opt-out for BOTH hooks, IN ADDITION to CANONGRAPH_NO_AUTOCAPTURE above (P6 review: `auto` was
# wired to nothing before this fix — capture_status/doctor reported capture paused while this hook
# kept firing regardless). CANONGRAPH_NO_AUTOCAPTURE, checked above, still wins outright.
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

# Opt-in gate (Fable F4/P6): CANONGRAPH_STOP_CAPTURE, if EXPLICITLY set, wins outright (env
# override). Otherwise consult the SAME resolved profile's effective capture config ($_CFG, fetched
# above) so a profile.json `capture.stop_hook: true` setting actually reaches this hook, not just
# your shell.
if [ -n "${CANONGRAPH_STOP_CAPTURE:-}" ]; then
  if [ "${CANONGRAPH_STOP_CAPTURE}" != "1" ]; then
    exit 0
  fi
else
  _STOP_ON="$(printf '%s' "$_CFG" | python3 -c '
import json, sys
try:
    d = json.load(sys.stdin)
    print("1" if d.get("stop_hook") else "0")
except Exception:
    print("0")
' 2>/dev/null || echo 0)"
  if [ "$_STOP_ON" != "1" ]; then
    exit 0
  fi
fi

# Stdin is a JSON object with `transcript_path` and `session_id` (stdlib python; no jq dependency).
INPUT="$(cat 2>/dev/null || true)"
read -r TRANSCRIPT_PATH SESSION_ID <<EOF
$(printf '%s' "$INPUT" | python3 -c '
import json, sys
try:
    d = json.load(sys.stdin) or {}
    print((d.get("transcript_path") or "").replace(" ", "%20"), d.get("session_id") or "")
except Exception:
    print("", "")
' 2>/dev/null || true)
EOF
TRANSCRIPT_PATH="${TRANSCRIPT_PATH//%20/ }"

if [ -z "$TRANSCRIPT_PATH" ] || [ ! -f "$TRANSCRIPT_PATH" ]; then
  exit 0
fi

# ── Debounce (per session) ────────────────────────────────────────────────────────────────────
# Run at most once per window per session, so a long session with many turns re-ingests
# periodically (batching new turns) instead of on every single turn. The watermark is the epoch of
# the last run, keyed by session id under a private state dir. A missing/older watermark => run.
_HOME="${CANONGRAPH_HOME:-$HOME/.canongraph}"
_WM_DIR="${_HOME}/.stop-capture"
_KEY="$(printf '%s' "${SESSION_ID:-$TRANSCRIPT_PATH}" | tr -c 'A-Za-z0-9._-' '_')"
_WM="${_WM_DIR}/${_KEY}"
_DEBOUNCE="${CANONGRAPH_STOP_DEBOUNCE_SECONDS:-90}"
_NOW="$(date +%s 2>/dev/null || echo 0)"
_LAST="$(cat "$_WM" 2>/dev/null || echo 0)"
case "$_LAST" in ''|*[!0-9]*) _LAST=0 ;; esac
if [ "$_NOW" -ne 0 ] && [ "$((_NOW - _LAST))" -lt "$_DEBOUNCE" ]; then
  exit 0   # within the debounce window — skip this turn
fi
mkdir -p "$_WM_DIR" >/dev/null 2>&1 || true
printf '%s' "$_NOW" > "$_WM" 2>/dev/null || true

# ── Detached, time-bounded, best-effort ingest (same discipline as capture-session.sh) ──────────
if command -v timeout >/dev/null 2>&1; then _RUN="timeout 300"
elif command -v gtimeout >/dev/null 2>&1; then _RUN="gtimeout 300"
else _RUN=""; fi

# Extractive spool ONLY (no structured claude -p, no demote — those are session-end concerns).
(
  trap '' HUP INT
  $_RUN "$CG_BIN" $_PROFILE_ARG spool-transcript "$TRANSCRIPT_PATH" >/dev/null 2>&1 || true
) >/dev/null 2>&1 &
disown >/dev/null 2>&1 || true

exit 0
