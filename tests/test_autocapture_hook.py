"""Structural validation of the automatic-capture SessionEnd hook (Fable #15, F1/P1).

The plugin ships a hook that, on session end, runs `canongraph spool-transcript` on the
session transcript so the session is preserved as searchable memory. This suite asserts the
authored artifacts are well-formed against the Claude Code plugin hook contract (verified
against the official docs): a `hooks/hooks.json` at the plugin root registering a SessionEnd
command hook that points at a bundled, executable shim which calls `spool-transcript` (NEVER
`ingest-transcript` directly — F1: a hook must never open the graph, only spool into the
profile's capture inbox for the lock-holder to drain).
"""
import json
import os
import stat
import subprocess
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
HOOKS_JSON = REPO / "hooks" / "hooks.json"
HOOK_SCRIPT = REPO / "hooks" / "capture-session.sh"


def test_hooks_json_exists_and_is_valid_json():
    assert HOOKS_JSON.is_file(), f"missing hook config at {HOOKS_JSON}"
    json.loads(HOOKS_JSON.read_text(encoding="utf-8"))


def test_registers_session_end_command_hook():
    cfg = json.loads(HOOKS_JSON.read_text(encoding="utf-8"))
    hooks = cfg.get("hooks")
    assert isinstance(hooks, dict), "hooks.json must have a top-level `hooks` object"
    # SessionEnd: fires once when the whole session ends, non-blocking (the always-on extractive
    # safety net). A Stop hook ALSO exists now (B3 as-you-work capture) but it is OPT-IN
    # (CANONGRAPH_STOP_CAPTURE=1) and debounced, so it does NOT run aggressively on every turn.
    assert "SessionEnd" in hooks, "must register a SessionEnd hook (fires once at session end)"
    matchers = hooks["SessionEnd"]
    assert isinstance(matchers, list) and matchers, "SessionEnd must be a non-empty list"
    # Find the command hook object.
    cmds = [h for m in matchers for h in (m.get("hooks") or [])
            if h.get("type") == "command"]
    assert cmds, "SessionEnd must contain a `command` hook"
    cmd = cmds[0]["command"]
    # Points at the bundled shim via the plugin-root variable.
    assert "${CLAUDE_PLUGIN_ROOT}" in cmd, \
        "the hook command must reference the bundled script via ${CLAUDE_PLUGIN_ROOT}"
    assert "capture-session.sh" in cmd


def test_hook_script_exists_and_is_executable():
    assert HOOK_SCRIPT.is_file(), f"missing hook script at {HOOK_SCRIPT}"
    mode = HOOK_SCRIPT.stat().st_mode
    assert mode & stat.S_IXUSR, f"{HOOK_SCRIPT} must be executable"


def test_hook_script_calls_spool_transcript_and_is_non_intrusive():
    body = HOOK_SCRIPT.read_text(encoding="utf-8")
    # F1: the hook must SPOOL, never open the graph directly via ingest-transcript.
    assert "spool-transcript" in body, "the shim must invoke `canongraph spool-transcript`"
    spool_lines = [ln for ln in body.splitlines()
                   if "spool-transcript" in ln and not ln.lstrip().startswith("#")]
    assert spool_lines, "must actually INVOKE spool-transcript, not just mention it in a comment"
    # Non-intrusive contract: no-op when the binary is missing, and always exit 0.
    assert "command -v canongraph" in body, "must no-op cleanly when canongraph is not installed"
    assert "exit 0" in body
    # Reads the transcript path from the hook's stdin JSON contract (verified field name).
    assert "transcript_path" in body
    # Documents an opt-out.
    assert "CANONGRAPH_NO_AUTOCAPTURE" in body
    # The capture pipeline runs DETACHED in the BACKGROUND so the shim returns instantly and can
    # never hang session end (macOS ships no `timeout`/`setsid`, so a foreground call would run
    # uncapped). It lives in ONE backgrounded subshell — one writer, ordered — that ignores SIGHUP
    # and is disowned (the cross-platform nohup-equivalent detachment).
    assert "trap '' HUP" in body, "the worker must ignore SIGHUP so exiting the shim can't signal it"
    assert "disown" in body, "the backgrounded worker must be disowned from the job table"
    assert any(line.strip().endswith("&") for line in body.splitlines()), \
        "the capture pipeline must be backgrounded with `&`"


def test_hook_script_syntax_is_valid():
    # `bash -n` parses without executing — catches a shipped syntax error.
    r = subprocess.run(["bash", "-n", str(HOOK_SCRIPT)], capture_output=True, text=True)
    assert r.returncode == 0, r.stderr


def test_hook_script_noops_zero_on_missing_binary():
    """With canongraph absent from PATH, the shim must no-op and exit 0 (never wedge)."""
    env = dict(os.environ, PATH="/usr/bin:/bin")
    r = subprocess.run([str(HOOK_SCRIPT)], input='{"transcript_path":"/does/not/exist"}',
                       capture_output=True, text=True, env=env)
    assert r.returncode == 0


def test_hook_script_noops_zero_on_optout():
    env = dict(os.environ, CANONGRAPH_NO_AUTOCAPTURE="1")
    r = subprocess.run([str(HOOK_SCRIPT)], input='{"transcript_path":"/x"}',
                       capture_output=True, text=True, env=env)
    assert r.returncode == 0
