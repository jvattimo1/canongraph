"""First-five-minutes polish: quiet CLI output, and a LOUD `canongraph doctor` when the
plugin's one setup requirement (the `canongraph` binary on PATH) isn't met.

Two failure modes are covered here, both of which used to be silent:

1. Third-party INFO chatter landing in the middle of a CLI command's output. Importing
   `canongraph.server` constructs a FastMCP, whose `__init__` calls `logging.basicConfig(
   level="INFO", format="%(message)s")` -- so httpx's `HTTP Request: GET https://huggingface.co/
   ... "HTTP/1.1 200 OK"` printed as a bare, un-prefixed line during the one-time model fetch.
2. A missing `canongraph` binary. The shipped hooks correctly exit 0 and say nothing (that is the
   right behavior for a non-blocking hook and is NOT changed here); the loudness belongs on the
   user-invoked surfaces -- `doctor` and `config`.
"""
import contextlib
import io
import logging

import pytest

from canongraph import cli as _cli


def _run(argv):
    import canongraph.cli as C
    buf = io.StringIO()
    with contextlib.redirect_stdout(buf):
        code = C.main(argv)
    return code, buf.getvalue()


@pytest.fixture()
def home(monkeypatch, tmp_path):
    monkeypatch.setenv("CANONGRAPH_HOME", str(tmp_path))
    for var in ("CG_TOPOLOGY", "CG_DATA_DIR", "CG_BACKEND", "CANONGRAPH_PROFILE", "CG_LOG_LEVEL"):
        monkeypatch.delenv(var, raising=False)
    return str(tmp_path)


# ── 1. quiet third-party output ───────────────────────────────────────────────────────────────

def test_quiet_raises_noisy_third_party_loggers_but_not_canongraphs_own(monkeypatch):
    from canongraph import cli as C

    monkeypatch.delenv("CG_LOG_LEVEL", raising=False)
    for name in C._NOISY_THIRD_PARTY_LOGGERS:
        logging.getLogger(name).setLevel(logging.NOTSET)
    logging.getLogger("canongraph").setLevel(logging.NOTSET)

    C._quiet_third_party_output()

    for name in C._NOISY_THIRD_PARTY_LOGGERS:
        assert logging.getLogger(name).level == logging.WARNING, name
    # WARNING and above still get through -- nothing is swallowed, only INFO/DEBUG is muted.
    assert logging.getLogger("httpx").isEnabledFor(logging.WARNING)
    assert logging.getLogger("httpx").isEnabledFor(logging.ERROR)
    assert not logging.getLogger("httpx").isEnabledFor(logging.INFO)
    # CanonGraph's own logger is untouched.
    assert logging.getLogger("canongraph").level == logging.NOTSET


def test_quiet_is_a_no_op_when_the_operator_set_cg_log_level(monkeypatch):
    """An explicit CG_LOG_LEVEL means "I want the logs" -- don't second-guess it."""
    from canongraph import cli as C

    monkeypatch.setenv("CG_LOG_LEVEL", "DEBUG")
    logging.getLogger("httpx").setLevel(logging.NOTSET)
    C._quiet_third_party_output()
    assert logging.getLogger("httpx").level == logging.NOTSET


def test_quiet_disables_hub_progress_bars_without_clobbering_a_user_setting(monkeypatch):
    import os

    from canongraph import cli as C

    monkeypatch.delenv("CG_LOG_LEVEL", raising=False)
    monkeypatch.delenv("HF_HUB_DISABLE_PROGRESS_BARS", raising=False)
    C._quiet_third_party_output()
    assert os.environ["HF_HUB_DISABLE_PROGRESS_BARS"] == "1"

    monkeypatch.setenv("HF_HUB_DISABLE_PROGRESS_BARS", "0")
    C._quiet_third_party_output()
    assert os.environ["HF_HUB_DISABLE_PROGRESS_BARS"] == "0"


def test_hf_token_advisory_filter_drops_only_that_message():
    """huggingface_hub logs whatever the Hub returns in an X-HF-Warning header, verbatim. Drop
    that one advisory; keep every other record on the same logger."""
    from canongraph.cli import _drop_hf_token_advisory

    def rec(msg):
        return logging.LogRecord("huggingface_hub.utils._http", logging.WARNING,
                                 "x.py", 1, msg, None, None)

    assert not _drop_hf_token_advisory(rec(
        "Warning: You are sending unauthenticated requests to the HF Hub. Please set a "
        "HF_TOKEN to enable higher rate limits and faster downloads."))
    assert _drop_hf_token_advisory(rec("HTTP Error 503 thrown while requesting GET https://x"))
    assert _drop_hf_token_advisory(rec("Rate limited. Waiting 8s before retry [Retry 1/5]."))


def test_serve_keeps_its_logging_but_other_commands_are_quieted(home, monkeypatch):
    """`canongraph serve` is a long-running server -- its logs are the point. Every other
    subcommand routes through _quiet_third_party_output first."""
    import canongraph.cli as C

    calls = []
    monkeypatch.setattr(C, "_quiet_third_party_output", lambda: calls.append(1))
    monkeypatch.setattr(C, "cmd_serve", lambda args: 0)
    monkeypatch.setitem(C._HANDLERS, "serve", lambda args: 0)

    C.main(["serve"])
    assert calls == []
    C.main(["doctor"])
    assert calls == [1]


# ── 2. the loud plugin self-check ─────────────────────────────────────────────────────────────

def test_doctor_reports_the_plugin_section_when_the_binary_is_present(home, monkeypatch):
    import shutil

    import canongraph.cli as C
    monkeypatch.setattr(shutil, "which", lambda name: "/opt/bin/canongraph" if name == "canongraph" else None)

    code, out = _run(["doctor"])
    assert code == 0
    assert "plugin:" in out
    assert "canongraph on PATH: /opt/bin/canongraph" in out
    assert "ACTION REQUIRED" not in out
    assert "status: OK" in out


def test_doctor_is_loud_and_actionable_when_the_binary_is_missing(home, monkeypatch):
    """The whole point: a missing binary must be UNMISSABLE and carry the exact fix command."""
    import shutil

    import canongraph.cli as C
    monkeypatch.setattr(shutil, "which", lambda name: None)
    monkeypatch.setattr(_cli, "_app_cli", lambda: None)  # nor the installed app\'s

    code, out = _run(["doctor"])
    assert "canongraph on PATH: MISSING" in out
    assert "ACTION REQUIRED" in out
    assert C.INSTALL_COMMAND in out                      # the exact fix, verbatim
    assert "restart your client" in out
    # The summary line can never read as a clean all-clear on its own.
    assert "NOT on PATH" in out.splitlines()[-1]
    # Memory readiness is what the exit code has always meant; a PATH problem doesn't rewrite it.
    assert code == 0


def test_doctor_falls_back_to_the_recorded_binary_marker(home, monkeypatch):
    """`canongraph serve` records its own absolute path; when PATH lookup fails, doctor points at
    it so a GUI-launched client can be configured with an absolute command."""
    import os
    import shutil

    import canongraph.cli as C
    marker_target = os.path.join(home, "fake-canongraph")
    with open(marker_target, "w", encoding="utf-8") as f:
        f.write("#!/bin/sh\n")
    with open(os.path.join(home, "bin"), "w", encoding="utf-8") as f:
        f.write(marker_target + "\n")
    monkeypatch.setattr(shutil, "which", lambda name: None)
    monkeypatch.setattr(_cli, "_app_cli", lambda: None)  # nor the installed app\'s

    _, out = _run(["doctor"])
    assert f"recorded binary path: {marker_target}" in out
    assert f"`{marker_target} serve`" in out
    assert C.INSTALL_COMMAND in out


def test_config_is_loud_too_when_the_binary_is_missing(home, monkeypatch):
    """`canongraph config` is the other moment a user wires up a client -- it used to emit a
    one-line `note:` there, which is exactly the quiet failure being fixed."""
    import shutil

    import canongraph.cli as C
    from canongraph import profile as P

    P.create_profile("default")
    monkeypatch.setattr(shutil, "which", lambda name: None)
    monkeypatch.setattr(_cli, "_app_cli", lambda: None)  # nor the installed app\'s

    code, out = _run(["config", "--client", "claude-code"])
    assert code == 0
    assert "ACTION REQUIRED" in out
    assert C.INSTALL_COMMAND in out


def test_config_json_mode_stays_pure_json_on_stdout(home, monkeypatch, capsys):
    """The banner must never break `canongraph config --json | jq` -- in JSON mode the whole of
    stdout still parses, and the warning goes to stderr as before."""
    import json
    import shutil

    from canongraph import profile as P

    P.create_profile("default")
    monkeypatch.setattr(shutil, "which", lambda name: None)
    monkeypatch.setattr(_cli, "_app_cli", lambda: None)  # nor the installed app\'s

    code, out = _run(["config", "--client", "claude-code", "--json"])
    assert code == 0
    json.loads(out)


def test_install_command_is_the_single_source_of_truth():
    """One install line, quoted by every surface. Guards against the CLI/skills drifting. (The
    README rebalance that also quotes it is held until the README pass lands; check it there.)"""
    import pathlib

    from canongraph.cli import INSTALL_COMMAND

    # 2.3: no PyPI — the one install step is in the app.
    assert INSTALL_COMMAND == "Open CanonGraph → Settings → AI → Connect Claude Code"
    root = pathlib.Path(__file__).resolve().parent.parent
    assert INSTALL_COMMAND in pathlib.Path(root, "skills/context-init/SKILL.md").read_text()
