"""P0 setup wizard: the SessionStart hook's two setup duties — (a) a missing binary is no
longer a SILENT no-op (the plugin is installed; saying nothing costs users their first five
minutes), and (b) an in-progress setup offers to resume after the mid-setup client restart.
Functional layer runs the real script with a fake binary, same pattern as the capture-hook
tests; the W1-3 invariant (silent when there is truly nothing to say) is re-pinned too."""
import json
import os
import stat
import subprocess
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parent.parent
SCRIPT = REPO_ROOT / "hooks" / "session-start.sh"


# ── structural ─────────────────────────────────────────────────────────────────────────────


def test_script_names_the_one_install_command():
    from canongraph.cli import INSTALL_COMMAND
    assert INSTALL_COMMAND in SCRIPT.read_text()


def test_script_reads_the_setup_state_file():
    assert "setup/state.json" in SCRIPT.read_text()


# ── functional ─────────────────────────────────────────────────────────────────────────────


def _run_hook(env):
    return subprocess.run(["bash", str(SCRIPT)], env=env, text=True,
                          capture_output=True, timeout=20)


def _base_env(tmp_path, bin_dir):
    return {
        "PATH": f"{bin_dir}:/usr/bin:/bin",
        "HOME": str(tmp_path / "home"),
        "CANONGRAPH_HOME": str(tmp_path / "cg"),
    }


def _fake_binary(tmp_path, digest=""):
    """A fake `canongraph` on PATH whose `digest` subcommand prints the given text."""
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    fake = bin_dir / "canongraph"
    fake.write_text("#!/usr/bin/env bash\n"
                    f"if [ \"$1\" = digest ] || [ \"$2\" = digest ]; then"
                    f" printf %s '{digest}'; fi\nexit 0\n")
    fake.chmod(fake.stat().st_mode | stat.S_IXUSR)
    return bin_dir


def test_missing_binary_emits_recovery_context(tmp_path):
    empty_bin = tmp_path / "bin"
    empty_bin.mkdir()
    (tmp_path / "home").mkdir()
    result = _run_hook(_base_env(tmp_path, empty_bin))
    assert result.returncode == 0
    payload = json.loads(result.stdout)
    context = payload["hookSpecificOutput"]["additionalContext"]
    from canongraph.cli import INSTALL_COMMAND
    assert INSTALL_COMMAND in context             # the fix is in the app — never PyPI
    assert "uv tool install" not in context
    assert "restart" in context.lower()


def test_in_progress_setup_offers_resume(tmp_path):
    bin_dir = _fake_binary(tmp_path)                    # empty digest
    (tmp_path / "home").mkdir()
    state_dir = tmp_path / "cg" / "setup"
    state_dir.mkdir(parents=True)
    (state_dir / "state.json").write_text(json.dumps(
        {"version": 1, "phase": "in-progress", "profile": "default",
         "started_at": "2026-08-08T12:00:00", "updated_at": "2026-08-08T12:00:00"}))
    result = _run_hook(_base_env(tmp_path, bin_dir))
    assert result.returncode == 0
    context = json.loads(result.stdout)["hookSpecificOutput"]["additionalContext"]
    assert "setup" in context.lower()
    assert "resume" in context.lower()


def test_still_silent_when_nothing_to_say(tmp_path):
    """W1-3's invariant survives: binary present, empty digest, no setup state → NO output.
    The recovery/resume additions must not turn every quiet session start into noise."""
    bin_dir = _fake_binary(tmp_path)
    (tmp_path / "home").mkdir()
    result = _run_hook(_base_env(tmp_path, bin_dir))
    assert result.returncode == 0
    assert result.stdout.strip() == ""


def test_complete_setup_state_stays_silent(tmp_path):
    bin_dir = _fake_binary(tmp_path)
    (tmp_path / "home").mkdir()
    state_dir = tmp_path / "cg" / "setup"
    state_dir.mkdir(parents=True)
    (state_dir / "state.json").write_text(json.dumps({"version": 1, "phase": "complete"}))
    result = _run_hook(_base_env(tmp_path, bin_dir))
    assert result.returncode == 0
    assert result.stdout.strip() == ""


def test_corrupt_setup_state_stays_silent(tmp_path):
    """The state file is advisory scratch — a hand-mangled one must read as 'no setup in
    progress', never crash or noise up a session start."""
    bin_dir = _fake_binary(tmp_path)
    (tmp_path / "home").mkdir()
    state_dir = tmp_path / "cg" / "setup"
    state_dir.mkdir(parents=True)
    (state_dir / "state.json").write_text("{broken")
    result = _run_hook(_base_env(tmp_path, bin_dir))
    assert result.returncode == 0
    assert result.stdout.strip() == ""


def test_resume_and_digest_combine_into_one_context(tmp_path):
    bin_dir = _fake_binary(tmp_path, digest="memory: 3 entities, 1 document")
    (tmp_path / "home").mkdir()
    state_dir = tmp_path / "cg" / "setup"
    state_dir.mkdir(parents=True)
    (state_dir / "state.json").write_text(json.dumps(
        {"version": 1, "phase": "in-progress", "started_at": "2026-08-08T12:00:00"}))
    result = _run_hook(_base_env(tmp_path, bin_dir))
    assert result.returncode == 0
    context = json.loads(result.stdout)["hookSpecificOutput"]["additionalContext"]
    assert "3 entities" in context                 # the digest half
    assert "resume" in context.lower()             # the setup half


def _fake_app_launcher(home, rc, stderr=""):
    """The app's `canongraph` launcher at its stable path, answering `digest` with `rc`."""
    d = home / "Library" / "Application Support" / "CanonGraph" / "bin"
    d.mkdir(parents=True)
    f = d / "canongraph"
    f.write_text(f"#!/bin/sh\necho '{stderr}' >&2\n[ \"$1\" = digest ] && echo 'memory: 3 entities'\nexit {rc}\n")
    f.chmod(0o755)
    return f


def test_the_apps_launcher_is_found_at_its_stable_path(tmp_path):
    """Nothing on PATH, no marker: the hook still finds the app's launcher by its stable path."""
    empty_bin = tmp_path / "bin"
    empty_bin.mkdir()
    home = tmp_path / "home"
    _fake_app_launcher(home, 0)
    env = {**_base_env(tmp_path, empty_bin), "CG_HOOKS_NO_APP_LAUNCHER": "0"}
    ctx = json.loads(_run_hook(env).stdout)["hookSpecificOutput"]["additionalContext"]
    assert "memory: 3 entities" in ctx


def test_no_sign_in_is_ever_asked_for(tmp_path):
    """No account is needed: even when the launcher exits 3, the hook never tells the person to
    sign in."""
    empty_bin = tmp_path / "bin"
    empty_bin.mkdir()
    home = tmp_path / "home"
    _fake_app_launcher(home, 3, "CanonGraph: signed out")
    env = {**_base_env(tmp_path, empty_bin), "CG_HOOKS_NO_APP_LAUNCHER": "0"}
    r = _run_hook(env)
    assert r.returncode == 0
    assert "sign in" not in r.stdout.lower()


# ── cg66 M12: the whole payload stays under the 10,000-character hook limit ─────────────────


def test_worst_case_payload_is_trimmed_to_the_budget_by_whole_lines(tmp_path):
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    ledger_lines = "".join(f"line {i:04d} Aspen payroll provider is Orvana\\n" for i in range(600))
    digest_lines = "".join(f"digest {i:04d} Dovecrest document changed\\n" for i in range(600))
    fake = bin_dir / "canongraph"
    fake.write_text(
        "#!/usr/bin/env bash\n"
        "a=\"$*\"\n"
        f"case \"$a\" in *session-start*) printf 'PROJECT LEDGER\\n{ledger_lines}';;"
        f" *digest*) printf '{digest_lines}';; esac\nexit 0\n")
    fake.chmod(fake.stat().st_mode | stat.S_IXUSR)
    (tmp_path / "home").mkdir()
    state_dir = tmp_path / "cg" / "setup"
    state_dir.mkdir(parents=True)
    (state_dir / "state.json").write_text(json.dumps(
        {"version": 1, "phase": "in-progress", "started_at": "2026-08-08T12:00:00"}))
    result = _run_hook(_base_env(tmp_path, bin_dir))
    assert result.returncode == 0
    context = json.loads(result.stdout)["hookSpecificOutput"]["additionalContext"]
    assert len(context) <= 9000
    assert context.startswith("PROJECT LEDGER")
    assert '+' in context and 'read(doc="@ledger")' in context      # visible marker
    assert "digest 0000" not in context or "more line(s)" in context
    for line in context.split("\n"):
        assert not line.startswith("line ") or line.rstrip().endswith("Orvana")   # no half lines


def test_small_payload_is_untouched_and_resume_survives(tmp_path):
    bin_dir = _fake_binary(tmp_path, digest="memory: 3 entities")
    (tmp_path / "home").mkdir()
    state_dir = tmp_path / "cg" / "setup"
    state_dir.mkdir(parents=True)
    (state_dir / "state.json").write_text(json.dumps(
        {"version": 1, "phase": "in-progress", "started_at": "2026-08-08T12:00:00"}))
    context = json.loads(_run_hook(_base_env(tmp_path, bin_dir)).stdout)[
        "hookSpecificOutput"]["additionalContext"]
    assert "more line(s)" not in context and "3 entities" in context and "resume" in context.lower()
