"""P3 (Fable F3): in-session structured capture surfaces.

`canongraph digest` is a log-store-only summary (never opens the Kùzu graph, so it's safe to run
while a server holds the lock). The SessionStart hook injects that digest + a proactive-capture
instruction into a new session; the PreCompact hook injects a capture-before-you-forget nudge —
both via the Claude Code `additionalContext` contract, always non-blocking / exit 0.
"""
import json
import os
import subprocess
from pathlib import Path

import pytest

import canongraph.cli as C

SS_HOOK = Path("hooks/session-start.sh").resolve()
PC_HOOK = Path("hooks/precompact.sh").resolve()


@pytest.fixture
def home(monkeypatch, tmp_path):
    monkeypatch.setenv("CANONGRAPH_HOME", str(tmp_path))
    for var in ("CG_BACKEND", "CG_EMBEDDER", "CANONGRAPH_PROFILE", "CG_READ_ONLY"):
        monkeypatch.delenv(var, raising=False)
    return tmp_path


# ---- `canongraph digest` (log-store-only) ----

def test_digest_empty_profile_exits_zero(home, capsys):
    C.main(["init", "--name", "default"])
    capsys.readouterr()
    rc = C.main(["digest"])
    assert rc == 0
    assert "default" in capsys.readouterr().out.lower()


def test_digest_json_has_expected_shape(home, capsys):
    C.main(["init", "--name", "default"])
    capsys.readouterr()
    rc = C.main(["digest", "--json"])
    assert rc == 0
    d = json.loads(capsys.readouterr().out)
    assert d["profile"] == "default"
    for k in ("entities", "relationships", "documents", "recent_entities", "pending_inbox"):
        assert k in d, f"digest --json missing key {k!r}"


def test_digest_never_opens_the_graph(home, monkeypatch, capsys):
    """The whole point (F1-safe): digest is log-store-only, so it must run without ever opening the
    graph store."""
    C.main(["init", "--name", "default"])
    capsys.readouterr()
    import canongraph.backends.sqlite_graph_store as G

    def _boom(*a, **k):
        raise AssertionError("digest must be log-store-only — it opened the graph store")

    monkeypatch.setattr(G.SqliteGraphStore, "__init__", _boom)
    assert C.main(["digest"]) == 0


# ---- hook runner ----

def _run_hook(hook, extra_path_dir=None, env_extra=None):
    path = f"{extra_path_dir}:/usr/bin:/bin" if extra_path_dir else "/usr/bin:/bin"
    env = {**os.environ, "PATH": path}
    env.update(env_extra or {})
    return subprocess.run(["bash", str(hook)], capture_output=True, text=True, env=env)


# ---- SessionStart hook ----

def test_session_start_bash_is_valid():
    assert subprocess.run(["bash", "-n", str(SS_HOOK)]).returncode == 0


def test_session_start_no_binary_exits_zero_with_recovery_context():
    # No canongraph on PATH -> exit 0 (never crash/stall) BUT no longer silent: setup-wizard
    # P0 turned this — the plugin's single most common first-five-minutes failure — into a
    # one-line guided recovery. The install line + restart choreography live in the context;
    # the deeper contract (exact content, resume behavior) is pinned in test_setup_hook.py.
    r = _run_hook(SS_HOOK)
    assert r.returncode == 0
    hso = json.loads(r.stdout)["hookSpecificOutput"]
    assert hso["hookEventName"] == "SessionStart"
    assert "Connect Claude Code" in hso["additionalContext"]
    assert "uv tool install" not in hso["additionalContext"]


def test_session_start_emits_valid_additionalcontext(tmp_path):
    # A fake `canongraph` that echoes a digest lets us assert the hook's JSON contract independent
    # of the real binary/build.
    bindir = tmp_path / "bin"
    bindir.mkdir()
    fake = bindir / "canongraph"
    fake.write_text('#!/usr/bin/env bash\necho "memory: 3 entities, 1 document"\n')
    fake.chmod(0o755)
    r = _run_hook(SS_HOOK, extra_path_dir=str(bindir))
    assert r.returncode == 0, r.stderr
    hso = json.loads(r.stdout)["hookSpecificOutput"]
    assert hso["hookEventName"] == "SessionStart"
    assert "3 entities" in hso["additionalContext"]
    assert "capture" in hso["additionalContext"].lower()


def test_session_start_digest_with_quotes_and_backslashes_stays_valid_json(tmp_path):
    """Injection-safety: the digest reaches python via argv + a quoted heredoc, so a digest line
    containing quotes/backslashes must not break the JSON (or inject) — it must round-trip intact."""
    bindir = tmp_path / "bin"
    bindir.mkdir()
    fake = bindir / "canongraph"
    # a nasty digest: a double-quote, a backslash, and a fake JSON-breaking sequence
    fake.write_text('#!/usr/bin/env bash\nprintf \'entity "Acme\\\\Corp" }{ "x\\n\'\n')
    fake.chmod(0o755)
    r = _run_hook(SS_HOOK, extra_path_dir=str(bindir))
    assert r.returncode == 0, r.stderr
    ctx = json.loads(r.stdout)["hookSpecificOutput"]["additionalContext"]   # must parse
    assert 'Acme\\Corp' in ctx and '"' in ctx   # the quote + backslash survived intact


# ---- PreCompact hook ----

def test_precompact_bash_is_valid():
    assert subprocess.run(["bash", "-n", str(PC_HOOK)]).returncode == 0


def test_precompact_emits_valid_additionalcontext():
    r = _run_hook(PC_HOOK)  # static nudge — needs no binary
    assert r.returncode == 0, r.stderr
    hso = json.loads(r.stdout)["hookSpecificOutput"]
    assert hso["hookEventName"] == "PreCompact"
    assert "capture" in hso["additionalContext"].lower()


# ---- hooks.json wiring ----

def test_hooks_json_wires_sessionstart_and_precompact():
    hooks = json.loads(Path("hooks/hooks.json").read_text())["hooks"]
    assert "SessionStart" in hooks and "PreCompact" in hooks

    def _cmds(evt):
        return " ".join(h["command"] for grp in hooks[evt] for h in grp["hooks"])

    assert "session-start.sh" in _cmds("SessionStart")
    assert "precompact.sh" in _cmds("PreCompact")
