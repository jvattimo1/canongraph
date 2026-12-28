"""28 Dec 2026: the connect card read "Connected" from the settings file alone. It now says when the app
last made a call in the open project, and says nothing about use when calls are not recorded."""
import os

import pytest

from canongraph import clients_rest as C
from canongraph import session_log as SL


@pytest.fixture
def root(tmp_path, monkeypatch):
    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    monkeypatch.delenv("CG_QUESTION_LOG", raising=False)
    r = tmp_path / "p"
    r.mkdir()
    monkeypatch.setattr(SL, "_root", lambda: str(r))
    return str(r)


def _calls(root, *rows):
    conn = SL._connect(SL._path(root))
    conn.executemany("INSERT INTO call (at, session, app, tool, ok) VALUES (?, 's', ?, 'search', 'ok')", rows)
    conn.commit()
    conn.close()


def _row(client):
    return next(r for r in C.status()["clients"] if r["client"] == client)


def test_each_app_gets_its_own_latest_call(root):
    _calls(root, (10.0, "claude-ai"), (30.0, "local-agent-mode-canongraph"), (20.0, "claude-code"),
           (40.0, "codex-mcp-client"), (99.0, "another-app"), (98.0, None))
    assert _row("claude_desktop")["last_used"] == 30.0
    assert _row("claude_code")["last_used"] == 20.0
    assert _row("codex")["last_used"] == 40.0
    assert _row("cursor")["last_used"] is None and _row("cursor")["use_known"] is True


def test_no_calls_yet_is_not_used_and_creates_no_file(root):
    assert _row("claude_desktop")["last_used"] is None and _row("claude_desktop")["use_known"] is True
    assert not os.path.exists(SL._path(root))


def test_when_recording_is_off_nothing_is_said_about_use(root):
    _calls(root, (10.0, "claude-ai"))
    open(os.path.join(root, SL.OFF_MARK), "w").close()
    assert _row("claude_desktop")["use_known"] is False and _row("claude_desktop")["last_used"] is None


def test_an_unreadable_log_never_breaks_the_settings_check(root):
    with open(SL._path(root), "wb") as f:
        f.write(b"not a database" * 100)
    assert _row("claude_desktop")["last_used"] is None
