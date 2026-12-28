"""cg304: a signed-in Codex was shown as "not signed in" when the app was opened from the Dock: the
sign-in question ran with the engine's bare PATH, and Codex is a script whose interpreter was not found."""
import os
import stat

from canongraph.curator import agents


def _exe(path, text):
    path.write_text(text)
    path.chmod(path.stat().st_mode | stat.S_IXUSR)


def test_the_sign_in_question_finds_an_interpreter_beside_the_program(tmp_path, monkeypatch):
    tools = tmp_path / "tools"
    tools.mkdir()
    _exe(tools / "larchnode", "#!/bin/sh\nexit 0\n")
    _exe(tools / "codex", "#!/usr/bin/env larchnode\n")
    monkeypatch.setenv("PATH", "/usr/bin:/bin")            # what a Dock-launched app has
    assert agents._signed_in("codex", str(tools / "codex")) == {"signed_in": True}


def test_it_also_follows_a_link_to_where_the_program_really_is(tmp_path, monkeypatch):
    real, link = tmp_path / "real", tmp_path / "bin"
    real.mkdir(), link.mkdir()
    _exe(real / "larchnode", "#!/bin/sh\nexit 0\n")
    _exe(real / "codex", "#!/usr/bin/env larchnode\n")
    os.symlink(real / "codex", link / "codex")
    monkeypatch.setenv("PATH", "/usr/bin:/bin")
    assert agents._signed_in("codex", str(link / "codex"))["signed_in"] is True


def test_the_question_gets_no_engine_variable(tmp_path, monkeypatch):
    monkeypatch.setenv("CG_AUTH_TOKEN", "x")
    env = agents._status_env("codex", str(tmp_path / "codex"))
    assert not any(k.startswith("CG_") for k in env)
    assert env["PATH"].split(os.pathsep)[0] == str(tmp_path)
