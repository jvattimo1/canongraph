"""SessionEnd hook behavior — auto-demote step + the RETIRED `claude -p` structured pass.

The hook must stay non-blocking and always exit 0, no-op without the `canongraph` binary, run a
confidence-only demote gated by its opt-out envs. The `claude -p` structured-autocapture respawn
(Fable F3/P3) is retired: it is superseded by hooks/session-start.sh + hooks/precompact.sh driving
the same structured capture IN-SESSION through the agent's own lock-holding server. It survives
only as an explicit, documented-deprecated opt-in on CANONGRAPH_STRUCTURED_AUTOCAPTURE=legacy — a
plain "1" (the OLD opt-in value) must NOT spawn it anymore.
"""
import json
import os
import subprocess
import time
from pathlib import Path

HOOK = Path("hooks/capture-session.sh").resolve()


def _run(env_extra, stdin=""):
    env = {**os.environ, "PATH": "/usr/bin:/bin"}   # no canongraph on PATH -> no-op path
    env.update(env_extra)
    return subprocess.run(["bash", str(HOOK)], input=stdin, capture_output=True, text=True, env=env)


def test_hook_exits_zero_with_no_binary_and_no_transcript():
    r = _run({}, stdin='{"transcript_path": ""}')
    assert r.returncode == 0


def test_hook_references_auto_demote_and_its_gates():
    src = HOOK.read_text()
    assert "prune" in src and "apply" in src
    assert "--min-confidence" in src
    assert "CANONGRAPH_DEMOTE_FLOOR" in src
    assert "0.35" in src
    assert "CANONGRAPH_NO_AUTODEMOTE" in src


def test_hook_demote_is_backgrounded_and_swallows_errors():
    src = HOOK.read_text()
    assert ">/dev/null 2>&1" in src
    assert src.rstrip().endswith("exit 0")


def test_structured_pass_is_legacy_opt_in_only():
    src = HOOK.read_text()
    assert "CANONGRAPH_STRUCTURED_AUTOCAPTURE" in src
    assert "command -v claude" in src
    # Retired (Fable F3/P3): gated on the explicit "legacy" value, not "1" (the old opt-in).
    assert '"${CANONGRAPH_STRUCTURED_AUTOCAPTURE:-}" = "legacy"' in src
    assert '"${CANONGRAPH_STRUCTURED_AUTOCAPTURE:-}" = "1"' not in src


def test_pipeline_is_one_sequenced_worker_demote_last():
    """Codex [high]: demote must run AFTER capture, not race it. The three steps live in ONE
    backgrounded subshell (a single `) ... &`), in order: ingest -> optional structured -> demote."""
    src = HOOK.read_text()
    lines = src.splitlines()

    def _cmd_line(needle):
        # The actual command line (not a comment) that runs `needle`.
        return next(i for i, ln in enumerate(lines)
                    if needle in ln and not ln.lstrip().startswith("#"))

    i_ingest = _cmd_line("spool-transcript")
    i_struct = _cmd_line("claude -p")
    i_demote = _cmd_line("prune apply")
    assert i_ingest < i_struct < i_demote          # demote is last in source order
    # Exactly one backgrounded worker (one `) >/dev/null 2>&1 &`), and it ignores SIGHUP (detached).
    assert src.count(") >/dev/null 2>&1 &") == 1
    assert "trap '' HUP" in src


def test_bash_syntax_is_valid():
    import subprocess
    r = subprocess.run(["bash", "-n", str(HOOK)], capture_output=True, text=True)
    assert r.returncode == 0, r.stderr


def test_worker_pins_the_profile_when_set():
    """Codex round-5 [high]: the detached worker resolves to the mutable active-profile pointer,
    so a multi-profile user who switches memories could get session content captured/demoted in the
    WRONG graph. The worker must pin CANONGRAPH_PROFILE explicitly on the write commands."""
    src = HOOK.read_text()
    assert "CANONGRAPH_PROFILE" in src
    assert "_PROFILE_ARG" in src
    # Both write commands carry the profile arg.
    ingest = next(ln for ln in src.splitlines()
                  if "spool-transcript" in ln and not ln.lstrip().startswith("#"))
    demote = next(ln for ln in src.splitlines()
                  if "prune apply" in ln and not ln.lstrip().startswith("#"))
    assert "$_PROFILE_ARG" in ingest
    assert "$_PROFILE_ARG" in demote


# ── functional: the retired respawn must not fire by default (fake canongraph+claude on PATH) ──

def _fake_bin_dir(tmp_path, log_path):
    """A bin dir with fake `canongraph` and `claude` shims that both just log their invocation —
    lets us assert on WHETHER `claude -p ...` gets invoked at all, without a real Claude Code."""
    bindir = tmp_path / "bin"
    bindir.mkdir()
    for name in ("canongraph", "claude"):
        shim = bindir / name
        shim.write_text(f'#!/usr/bin/env bash\nprintf "%s %s\\n" "{name}" "$*" >> "{log_path}"\n')
        shim.chmod(0o755)
    return bindir


def _run_hook_and_wait(tmp_path, extra_env):
    log = tmp_path / "calls.log"
    bindir = _fake_bin_dir(tmp_path, log)
    transcript = tmp_path / "t.jsonl"
    transcript.write_text('{"role":"user","content":"hi"}\n')
    env = {**os.environ, "PATH": f"{bindir}:/usr/bin:/bin",
           "CANONGRAPH_HOME": str(tmp_path / "cg"), "CANONGRAPH_NO_AUTODEMOTE": "1"}
    for v in ("CANONGRAPH_STRUCTURED_AUTOCAPTURE", "CANONGRAPH_PROFILE"):
        env.pop(v, None)
    env.update(extra_env)
    stdin = json.dumps({"transcript_path": str(transcript)})
    r = subprocess.run(["bash", str(HOOK)], input=stdin, text=True, env=env,
                       capture_output=True, timeout=20)
    assert r.returncode == 0
    import time
    deadline = time.time() + 8.0
    while time.time() < deadline:
        if log.exists() and "canongraph" in log.read_text():
            break
        time.sleep(0.1)
    time.sleep(0.5)   # let the (backgrounded) worker finish its sequential steps
    return log.read_text() if log.exists() else ""


def test_claude_p_not_spawned_when_env_unset(tmp_path):
    out = _run_hook_and_wait(tmp_path, {})
    assert "claude " not in out, f"claude -p must not spawn by default: {out!r}"


def test_claude_p_not_spawned_by_old_opt_in_value_one(tmp_path):
    """The OLD opt-in value "1" is retired -- it must no longer spawn `claude -p`."""
    out = _run_hook_and_wait(tmp_path, {"CANONGRAPH_STRUCTURED_AUTOCAPTURE": "1"})
    assert "claude " not in out, f"CANONGRAPH_STRUCTURED_AUTOCAPTURE=1 must be a no-op now: {out!r}"


def test_claude_p_spawned_only_under_explicit_legacy_opt_in(tmp_path):
    out = _run_hook_and_wait(tmp_path, {"CANONGRAPH_STRUCTURED_AUTOCAPTURE": "legacy"})
    assert "claude -p" in out, f"the documented legacy escape hatch must still work: {out!r}"


def _fake_bin_dir_with_config(tmp_path, log_path, cfg_json):
    """Like `_fake_bin_dir`, but the fake `canongraph` shim ALSO answers
    `capture config --effective --json` with `cfg_json` on stdout -- lets a test drive the hook's
    `auto` gate via a profile-only (no env) effective config, mirroring the real CLI after
    `configure_capture(...)`."""
    bindir = tmp_path / "bin"
    bindir.mkdir()
    canongraph = bindir / "canongraph"
    canongraph.write_text(
        "#!/usr/bin/env bash\n"
        f'printf "%s %s\\n" "canongraph" "$*" >> "{log_path}"\n'
        'case "$*" in\n'
        '  *"capture config --effective --json"*)\n'
        f"    printf '%s' '{cfg_json}'\n"
        "    ;;\n"
        "esac\n"
    )
    canongraph.chmod(0o755)
    claude = bindir / "claude"
    claude.write_text(f'#!/usr/bin/env bash\nprintf "%s %s\\n" "claude" "$*" >> "{log_path}"\n')
    claude.chmod(0o755)
    return bindir


# ── P6 review: capture.auto is a genuine global opt-out (IMPORTANT fix) ─────────────────────────

def test_auto_false_pauses_session_end_hook_entirely(tmp_path):
    """`configure_capture(auto=False)` must pause the WHOLE SessionEnd pipeline (spool + demote),
    not just what capture_status/doctor report -- with NO env override at all, purely from a
    profile-only effective config."""
    log = tmp_path / "calls.log"
    bindir = _fake_bin_dir_with_config(tmp_path, log, '{"auto": false}')
    transcript = tmp_path / "t.jsonl"
    transcript.write_text('{"role":"user","content":"hi"}\n')
    env = {**os.environ, "PATH": f"{bindir}:/usr/bin:/bin",
           "CANONGRAPH_HOME": str(tmp_path / "cg")}
    for v in ("CANONGRAPH_STRUCTURED_AUTOCAPTURE", "CANONGRAPH_PROFILE",
              "CANONGRAPH_NO_AUTOCAPTURE", "CANONGRAPH_NO_AUTODEMOTE"):
        env.pop(v, None)
    stdin = json.dumps({"transcript_path": str(transcript)})
    r = subprocess.run(["bash", str(HOOK)], input=stdin, text=True, env=env,
                       capture_output=True, timeout=20)
    assert r.returncode == 0
    time.sleep(1.5)   # give the (would-be) backgrounded worker a chance to have run
    out = log.read_text() if log.exists() else ""
    assert "spool-transcript" not in out, "capture.auto=false must pause the extractive spool"
    assert "prune apply" not in out, "capture.auto=false must pause the auto-demote too"


def test_no_autocapture_env_still_wins_over_profile_auto_true(tmp_path):
    """CANONGRAPH_NO_AUTOCAPTURE=1 must still opt out even when the profile reports `auto: true` --
    it's checked FIRST, before any binary/profile resolution, so nothing is ever logged."""
    log = tmp_path / "calls.log"
    bindir = _fake_bin_dir_with_config(tmp_path, log, '{"auto": true}')
    transcript = tmp_path / "t.jsonl"
    transcript.write_text('{"role":"user","content":"hi"}\n')
    env = {**os.environ, "PATH": f"{bindir}:/usr/bin:/bin",
           "CANONGRAPH_HOME": str(tmp_path / "cg"), "CANONGRAPH_NO_AUTOCAPTURE": "1"}
    for v in ("CANONGRAPH_STRUCTURED_AUTOCAPTURE", "CANONGRAPH_PROFILE", "CANONGRAPH_NO_AUTODEMOTE"):
        env.pop(v, None)
    stdin = json.dumps({"transcript_path": str(transcript)})
    r = subprocess.run(["bash", str(HOOK)], input=stdin, text=True, env=env,
                       capture_output=True, timeout=20)
    assert r.returncode == 0
    time.sleep(1.0)
    assert not log.exists(), "CANONGRAPH_NO_AUTOCAPTURE=1 must suppress before any profile lookup"


def test_auto_demote_floor_reads_profile_demote_floor_no_env(tmp_path):
    """P6 review CRITICAL fix: with NO env override at all, the SessionEnd auto-demote step must
    invoke `prune apply --min-confidence <profile's capture.demote_floor>`, not a bash-hardcoded
    0.35 -- proving the floor genuinely comes from the profile, matching what `_demote_floor()`
    (the promote side) would resolve for the SAME profile."""
    log = tmp_path / "calls.log"
    bindir = _fake_bin_dir_with_config(tmp_path, log, '{"auto": true, "demote_floor": 0.25}')
    transcript = tmp_path / "t.jsonl"
    transcript.write_text('{"role":"user","content":"hi"}\n')
    env = {**os.environ, "PATH": f"{bindir}:/usr/bin:/bin",
           "CANONGRAPH_HOME": str(tmp_path / "cg")}
    for v in ("CANONGRAPH_STRUCTURED_AUTOCAPTURE", "CANONGRAPH_PROFILE",
              "CANONGRAPH_NO_AUTOCAPTURE", "CANONGRAPH_NO_AUTODEMOTE", "CANONGRAPH_DEMOTE_FLOOR"):
        env.pop(v, None)
    stdin = json.dumps({"transcript_path": str(transcript)})
    r = subprocess.run(["bash", str(HOOK)], input=stdin, text=True, env=env,
                       capture_output=True, timeout=20)
    assert r.returncode == 0
    deadline = time.time() + 8.0
    out = ""
    while time.time() < deadline:
        out = log.read_text() if log.exists() else ""
        if "prune apply" in out:
            break
        time.sleep(0.1)
    assert "--min-confidence 0.25" in out, \
        f"expected the profile's demote_floor (0.25), not the bash default: {out!r}"


def test_structured_pass_has_reentrancy_guard():
    """Codex [high]: the child `claude -p` fires its OWN SessionEnd hook on exit, which would
    re-invoke this script and recurse. The invocation must set CANONGRAPH_NO_AUTOCAPTURE=1 in the
    child env (the hook exits early on that) so recursion stops at depth 1."""
    src = HOOK.read_text()
    # The actual invocation line (not a comment) runs `claude -p "$_CAP_PROMPT"`.
    invocations = [ln for ln in src.splitlines()
                   if 'claude -p "$_CAP_PROMPT"' in ln and not ln.lstrip().startswith("#")]
    assert invocations, "hook must invoke claude -p with the capture prompt"
    for line in invocations:
        assert "CANONGRAPH_NO_AUTOCAPTURE=1" in line, \
            "claude -p must run with the reentrancy guard (CANONGRAPH_NO_AUTOCAPTURE=1) set"
