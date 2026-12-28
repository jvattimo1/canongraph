"""B3 as-you-work capture: the Stop hook (capture-stop.sh) re-runs the extractive
`spool-transcript` (F1/P1 — never `ingest-transcript` directly) INCREMENTALLY during a session —
OPT-IN (CANONGRAPH_STOP_CAPTURE=1) and debounced so it can't thrash. Idempotent (stable session
doc_id), no structured/demote passes."""
import json
import os
import stat
import subprocess
import time
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parent.parent
HOOKS_JSON = REPO / "hooks" / "hooks.json"
STOP = REPO / "hooks" / "capture-stop.sh"


# ── structural contract ───────────────────────────────────────────────────────────────────────

def test_hooks_json_registers_stop_hook():
    cfg = json.loads(HOOKS_JSON.read_text())
    assert "Stop" in cfg["hooks"], "must register a Stop hook (B3 as-you-work capture)"
    cmds = [h for m in cfg["hooks"]["Stop"] for h in (m.get("hooks") or [])
            if h.get("type") == "command"]
    assert cmds and "capture-stop.sh" in cmds[0]["command"]
    assert "${CLAUDE_PLUGIN_ROOT}" in cmds[0]["command"]


def test_stop_script_exists_executable_and_contract():
    assert STOP.is_file() and (STOP.stat().st_mode & stat.S_IXUSR)
    body = STOP.read_text()
    assert "spool-transcript" in body                  # extractive spool (F1: never opens the graph)
    assert "CANONGRAPH_STOP_CAPTURE" in body            # opt-in
    assert "CANONGRAPH_NO_AUTOCAPTURE" in body          # honors global off
    assert "command -v canongraph" in body             # no-op when missing
    # NO structured pass / NO demote — those are session-end concerns. Assert the script never
    # actually INVOKES them (the header comment mentions them only to say it doesn't).
    assert "$_RUN claude" not in body and "canongraph $_PROFILE_ARG prune" not in body
    assert "exit 0" in body


# ── functional (fake canongraph on PATH) ──────────────────────────────────────────────────────

@pytest.fixture()
def harness(tmp_path):
    """A fake `canongraph` that logs its args, a transcript, and a home dir — on an isolated PATH."""
    bindir = tmp_path / "bin"; bindir.mkdir()
    log = tmp_path / "calls.log"
    fake = bindir / "canongraph"
    fake.write_text(f'#!/usr/bin/env bash\nprintf "%s\\n" "$*" >> "{log}"\n')
    fake.chmod(0o755)
    transcript = tmp_path / "t.jsonl"
    transcript.write_text('{"role":"user","content":"hi"}\n')
    env = {**os.environ, "PATH": f"{bindir}:{os.environ['PATH']}",
           "CANONGRAPH_HOME": str(tmp_path / "cg")}
    for v in ("CANONGRAPH_STOP_CAPTURE", "CANONGRAPH_NO_AUTOCAPTURE", "CANONGRAPH_PROFILE"):
        env.pop(v, None)
    stdin = json.dumps({"transcript_path": str(transcript), "session_id": "sess-1"})
    return env, log, stdin


def _run(env, stdin):
    subprocess.run(["bash", str(STOP)], input=stdin, text=True, env=env,
                   capture_output=True, timeout=20)


def _wait_for_calls(log, n=1, timeout=8.0):
    end = time.time() + timeout
    while time.time() < end:
        if log.exists() and len(log.read_text().splitlines()) >= n:
            return log.read_text()
        time.sleep(0.1)
    return log.read_text() if log.exists() else ""


def _wait_for_text(log, substr, timeout=8.0):
    """Wait until `log` contains `substr` (robust to the extra, now-unconditional
    `capture config --effective --json` probe call landing in the log BEFORE the backgrounded
    `spool-transcript` call does — a plain line-count wait can race and return too early)."""
    end = time.time() + timeout
    while time.time() < end:
        if log.exists() and substr in log.read_text():
            return log.read_text()
        time.sleep(0.1)
    return log.read_text() if log.exists() else ""


def _fake_bin_with_config(tmp_path, log, cfg_json):
    """A fake `canongraph` that logs every invocation (like `harness`'s) AND, when invoked as the
    `capture config --effective --json` probe, prints `cfg_json` on stdout — so a test can drive
    the hook's `auto` / `stop_hook` gates via a profile-only (no env) effective config, exactly
    like the real CLI would after `configure_capture(...)`."""
    bindir = tmp_path / "bin2"; bindir.mkdir()
    fake = bindir / "canongraph"
    fake.write_text(
        "#!/usr/bin/env bash\n"
        f'printf "%s\\n" "$*" >> "{log}"\n'
        'case "$*" in\n'
        '  *"capture config --effective --json"*)\n'
        f"    printf '%s' '{cfg_json}'\n"
        "    ;;\n"
        "esac\n"
    )
    fake.chmod(0o755)
    return bindir


def test_opt_in_required(harness):
    """With no env override, the hook consults the profile's effective capture config (Fable
    F4/P6) — the fake `canongraph` binary here doesn't implement `capture config --effective
    --json`, so that call yields nothing usable and the DEFAULT (stop_hook=false) applies: it must
    still NOT spool. (The hook may log the `capture config` probe call itself; only the absence of
    a `spool-transcript` invocation is the actual contract here.)"""
    env, log, stdin = harness            # CANONGRAPH_STOP_CAPTURE unset, no profile override
    _run(env, stdin)
    time.sleep(1.0)
    out = log.read_text() if log.exists() else ""
    assert "spool-transcript" not in out, "must NOT capture unless opted in (env or profile)"


def test_captures_when_enabled(harness):
    env, log, stdin = harness
    env["CANONGRAPH_STOP_CAPTURE"] = "1"
    _run(env, stdin)
    # NOTE: the `capture config --effective --json` auto-gate probe (P6 review fix) now ALWAYS
    # runs first (even on this explicit-env fast path — `auto` is a master switch that must
    # override it), so the log gets a probe line before the backgrounded spool line; wait for the
    # spool text specifically rather than a raw line count.
    out = _wait_for_text(log, "spool-transcript")
    assert "spool-transcript" in out    # ran the extractive spool


def test_global_optout_wins(harness):
    env, log, stdin = harness
    env["CANONGRAPH_STOP_CAPTURE"] = "1"
    env["CANONGRAPH_NO_AUTOCAPTURE"] = "1"
    _run(env, stdin)
    time.sleep(1.0)
    assert not log.exists(), "CANONGRAPH_NO_AUTOCAPTURE=1 must suppress even when opted in"


def test_debounce_skips_rapid_second_run(harness):
    env, log, stdin = harness
    env["CANONGRAPH_STOP_CAPTURE"] = "1"
    env["CANONGRAPH_STOP_DEBOUNCE_SECONDS"] = "300"    # long window
    _run(env, stdin)
    _wait_for_text(log, "spool-transcript")
    _run(env, stdin)                                    # immediate second turn
    time.sleep(1.0)
    # Each run also logs its own (now-unconditional) `capture config --effective --json` auto-gate
    # probe, so the total line count is no longer exactly 1 -- assert on the thing that actually
    # matters: exactly ONE `spool-transcript` (the second run's probe still fires, but it must be
    # debounced BEFORE ever reaching the spool call).
    assert log.read_text().count("spool-transcript") == 1, \
        "second run within the window must be skipped"


# ── P6 review: capture.auto is a genuine global opt-out (IMPORTANT fix) ─────────────────────────

def test_auto_false_pauses_stop_hook_even_with_stop_hook_true(tmp_path):
    """`configure_capture(auto=False)` must pause this hook too (not just capture_status/doctor's
    report), even when `stop_hook` is ALSO true in the same effective config, and even with NO env
    override at all -- `auto` is the master switch."""
    log = tmp_path / "calls.log"
    bindir = _fake_bin_with_config(tmp_path, log, '{"auto": false, "stop_hook": true}')
    transcript = tmp_path / "t.jsonl"
    transcript.write_text('{"role":"user","content":"hi"}\n')
    env = {**os.environ, "PATH": f"{bindir}:{os.environ['PATH']}",
           "CANONGRAPH_HOME": str(tmp_path / "cg")}
    for v in ("CANONGRAPH_STOP_CAPTURE", "CANONGRAPH_NO_AUTOCAPTURE", "CANONGRAPH_PROFILE"):
        env.pop(v, None)
    stdin = json.dumps({"transcript_path": str(transcript), "session_id": "sess-auto-off"})
    _run(env, stdin)
    time.sleep(1.0)
    out = log.read_text() if log.exists() else ""
    assert "spool-transcript" not in out, "capture.auto=false must pause the Stop hook entirely"


def test_no_autocapture_env_still_wins_over_profile_auto_true(tmp_path):
    """CANONGRAPH_NO_AUTOCAPTURE=1 must still opt out even when the profile reports `auto: true`
    (env is checked FIRST, before any profile lookup -- it exits before the fake binary is ever
    invoked, so nothing is logged at all)."""
    log = tmp_path / "calls.log"
    bindir = _fake_bin_with_config(tmp_path, log, '{"auto": true, "stop_hook": true}')
    transcript = tmp_path / "t.jsonl"
    transcript.write_text('{"role":"user","content":"hi"}\n')
    env = {**os.environ, "PATH": f"{bindir}:{os.environ['PATH']}",
           "CANONGRAPH_HOME": str(tmp_path / "cg"), "CANONGRAPH_NO_AUTOCAPTURE": "1"}
    for v in ("CANONGRAPH_STOP_CAPTURE", "CANONGRAPH_PROFILE"):
        env.pop(v, None)
    stdin = json.dumps({"transcript_path": str(transcript), "session_id": "sess-no-auto"})
    _run(env, stdin)
    time.sleep(1.0)
    assert not log.exists(), "CANONGRAPH_NO_AUTOCAPTURE=1 must suppress before any profile lookup"


def test_positive_stop_hook_path_profile_only_no_env(tmp_path):
    """The review's missing test: a profile-only effective config (`{"stop_hook": true,
    "auto": true}`, NO env override at all) must cause the Stop hook to actually spool -- proving
    the profile.json `capture.stop_hook: true` path (not just the CANONGRAPH_STOP_CAPTURE=1 env
    fast path) genuinely works end-to-end."""
    log = tmp_path / "calls.log"
    bindir = _fake_bin_with_config(tmp_path, log, '{"stop_hook": true, "auto": true}')
    transcript = tmp_path / "t.jsonl"
    transcript.write_text('{"role":"user","content":"hi"}\n')
    env = {**os.environ, "PATH": f"{bindir}:{os.environ['PATH']}",
           "CANONGRAPH_HOME": str(tmp_path / "cg")}
    for v in ("CANONGRAPH_STOP_CAPTURE", "CANONGRAPH_NO_AUTOCAPTURE", "CANONGRAPH_PROFILE"):
        env.pop(v, None)
    stdin = json.dumps({"transcript_path": str(transcript), "session_id": "sess-profile-only"})
    _run(env, stdin)
    out = _wait_for_text(log, "spool-transcript")
    assert "spool-transcript" in out, \
        "profile-only capture.stop_hook=true (no env) must actually spool"
