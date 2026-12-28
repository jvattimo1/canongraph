"""The Claude Code integration installed FROM THE APP (skills + hooks + MCP server), in a throwaway
HOME: preview == what is written, idempotent, other settings/hooks/servers/skills preserved, hooks
and server run the APP's launchers (never a `canongraph` on PATH), and uninstall removes exactly
what it added."""
import json
import os
import stat
import subprocess

import pytest
from starlette.testclient import TestClient

from canongraph import claude_code_integration as CCI
from canongraph import server as S


@pytest.fixture()
def env(tmp_path, monkeypatch):
    home = tmp_path / "home"
    home.mkdir()
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("CANONGRAPH_HOME", str(tmp_path / "cg"))
    monkeypatch.setenv("PATH", "/usr/bin:/bin")
    for v in ("CG_TOPOLOGY", "CG_DATA_DIR", "CG_BACKEND", "CANONGRAPH_PROFILE", "CG_READ_ONLY",
              "CG_AUTH_TOKEN", "CG_TOKENS", "CG_CONNECT_COMMAND", "CANONGRAPH_LOCK_MEMORIES",
              "CG_MCP_LAUNCHER", "CG_CLAUDE_ASSETS", "CLAUDE_PLUGIN_ROOT"):
        monkeypatch.delenv(v, raising=False)
    bin_ = home / "Library" / "Application Support" / "CanonGraph" / "bin"
    bin_.mkdir(parents=True)
    for n in ("canongraph-mcp", "canongraph"):
        (bin_ / n).write_text("#!/bin/sh\necho launcher-$0 \"$@\"\n")
        (bin_ / n).chmod(0o755)
    from canongraph import profile as P
    P.create_profile("harbor", topology_src="topologies/tech-diligence.yaml")
    P.set_active_profile("harbor")
    S._reset_backend()
    yield home, bin_
    S._reset_backend()


def _seed_user_state(home):
    (home / ".claude" / "skills" / "my-own").mkdir(parents=True)
    (home / ".claude" / "skills" / "my-own" / "SKILL.md").write_text("---\nname: my-own\n---\nx\n")
    (home / ".claude" / "settings.json").write_text(json.dumps({
        "model": "opus", "hooks": {"Stop": [{"matcher": "", "hooks": [
            {"type": "command", "command": "/usr/local/bin/mine.sh"}]}]}}))
    (home / ".claude.json").write_text(json.dumps({
        "numStartups": 7, "mcpServers": {"other": {"type": "stdio", "command": "x"}}}))


def test_preview_install_idempotent_and_clean_uninstall(env):
    home, bin_ = env
    _seed_user_state(home)
    before = {p: (home / p).read_text() for p in (".claude/settings.json", ".claude.json")}

    pv = CCI.plan("install", "harbor")
    assert pv["assets_found"] and not pv["installed"]
    paths = {c["path"]: c["change"] for c in pv["changes"]}
    assert paths[str(home / ".claude" / "skills" / "canongraph-setup")] == "create"
    assert paths[str(home / ".claude" / "settings.json")] == "update"
    assert paths[str(home / ".claude.json")] == "update"

    CCI.install("harbor")
    # skills: prefixed, name rewritten, marked; the user's own skill untouched
    sk = (home / ".claude" / "skills" / "canongraph-setup" / "SKILL.md").read_text()
    assert "\nname: canongraph-setup\n" in sk and "name: setup\n" not in sk
    assert (home / ".claude" / "skills" / "canongraph-setup" / CCI.MARKER).exists()
    assert (home / ".claude" / "skills" / "my-own" / "SKILL.md").exists()
    # hooks: others kept; ours run OUR copy with CANONGRAPH_BIN = the app's CLI launcher
    st = json.loads((home / ".claude" / "settings.json").read_text())
    assert st["model"] == "opus"
    stop_cmds = [h["command"] for g in st["hooks"]["Stop"] for h in g["hooks"]]
    assert "/usr/local/bin/mine.sh" in stop_cmds
    ours = [c for c in stop_cmds if "CANONGRAPH_BIN=" in c]
    assert len(ours) == 1 and "'" + str(bin_ / "canongraph") + "'" in ours[0]
    assert set(st["hooks"]) >= {"SessionStart", "SessionEnd", "Stop", "PreCompact"}
    script = home / "Library" / "Application Support" / "CanonGraph" / "claude-code" / "hooks" / "capture-stop.sh"
    assert script.exists() and os.stat(script).st_mode & stat.S_IXUSR
    # MCP: the app's launcher, other servers and keys kept
    cj = json.loads((home / ".claude.json").read_text())
    assert cj["numStartups"] == 7 and "other" in cj["mcpServers"]
    assert cj["mcpServers"]["canongraph"] == {"type": "stdio", "command": str(bin_ / "canongraph-mcp"),
                                              "args": ["serve", "--profile", "harbor"]}
    assert (home / ".claude.json.bak").exists()

    # idempotent: a second preview says nothing would change, and install writes the same bytes
    again = CCI.plan("install", "harbor")
    assert {c["change"] for c in again["changes"]} == {"unchanged"}, again["changes"]
    assert again["installed"] and again["up_to_date"]
    snap = (home / ".claude" / "settings.json").read_text()
    CCI.install("harbor")
    assert (home / ".claude" / "settings.json").read_text() == snap

    # uninstall: exactly what it added
    un = CCI.plan("uninstall")
    assert all(c["change"] in ("remove", "update") for c in un["changes"])
    CCI.uninstall()
    assert not (home / ".claude" / "skills" / "canongraph-setup").exists()
    assert (home / ".claude" / "skills" / "my-own" / "SKILL.md").exists()
    assert json.loads((home / ".claude" / "settings.json").read_text()) == json.loads(before[".claude/settings.json"])
    assert json.loads((home / ".claude.json").read_text()) == json.loads(before[".claude.json"])
    assert not (home / "Library" / "Application Support" / "CanonGraph" / "claude-code").exists()
    assert (bin_ / "canongraph-mcp").exists()          # the launchers belong to the app


def test_the_installed_hook_calls_the_apps_launcher_not_path(env, tmp_path):
    """Run the SessionStart hook command exactly as Claude Code would (through a shell): it must
    call the app's `canongraph` launcher, with a PATH that has a decoy `canongraph` on it."""
    home, bin_ = env
    CCI.install("harbor")
    decoy = tmp_path / "decoy"
    decoy.mkdir()
    (decoy / "canongraph").write_text("#!/bin/sh\necho DECOY\n")
    (decoy / "canongraph").chmod(0o755)
    st = json.loads((home / ".claude" / "settings.json").read_text())
    cmd = st["hooks"]["SessionStart"][0]["hooks"][0]["command"]
    out = subprocess.run(["/bin/sh", "-c", cmd], input="{}", capture_output=True, text=True,
                         env={"HOME": str(home), "PATH": f"{decoy}:/usr/bin:/bin"}, timeout=60)
    assert "DECOY" not in out.stdout + out.stderr
    assert "launcher-" + str(bin_ / "canongraph") in out.stdout, (out.stdout, out.stderr)


def test_refusals(env):
    home, _ = env
    # a user-owned skill dir with our prefixed name is never overwritten
    d = home / ".claude" / "skills" / "canongraph-recall"
    d.mkdir(parents=True)
    (d / "SKILL.md").write_text("mine")
    with pytest.raises(RuntimeError):
        CCI.install("harbor")
    assert (d / "SKILL.md").read_text() == "mine"
    d.joinpath("SKILL.md").unlink()
    d.rmdir()
    # a corrupt settings.json is refused, not clobbered
    (home / ".claude" / "settings.json").write_text("{nope")
    with pytest.raises(ValueError):
        CCI.plan("install", "harbor")
    assert (home / ".claude" / "settings.json").read_text() == "{nope"


def test_connect_claude_code_installs_the_integration_over_rest(env):
    home, bin_ = env
    c = TestClient(S.build_rest_app())
    pv = c.get("/v1/integrations/claude-code?memory=harbor").json()
    assert pv["action"] == "install" and pv["changes"]
    r = c.post("/v1/clients/connect", json={"client": "claude_code", "memory": "harbor"})
    assert r.status_code == 200, r.text
    assert r.json()["integration"] and r.json()["command_kind"] == "app"
    assert (home / ".claude" / "skills" / "canongraph-capture" / "SKILL.md").exists()
    row = next(x for x in c.get("/v1/clients/connect").json()["clients"] if x["client"] == "claude_code")
    assert row["wired"] and row["profile"] is None and row["integration"]["installed"]
    r = c.post("/v1/integrations/claude-code", json={"action": "uninstall"})
    assert r.status_code == 200 and r.json()["done"]
    assert not (home / ".claude" / "skills" / "canongraph-capture").exists()
    assert c.post("/v1/integrations/claude-code", json={"action": "nope"}).status_code == 400


def test_an_app_update_with_changed_skills_refreshes_the_installed_copy(env, tmp_path, monkeypatch):
    """Updated skills must REACH users who connected Claude Code from an older build: the manifest
    records a content hash, and `refresh_if_installed` (run when the app's engine starts)
    re-installs when it differs — even at the same version number."""
    import shutil as _sh
    home, _bin = env
    assets = tmp_path / "assets"
    root = CCI.assets_dir()
    _sh.copytree(os.path.join(root, "skills"), assets / "skills")
    _sh.copytree(os.path.join(root, "hooks"), assets / "hooks")
    monkeypatch.setenv("CG_CLAUDE_ASSETS", str(assets))
    CCI.install("harbor")
    assert CCI.status()["up_to_date"] and CCI.refresh_if_installed() is None
    skill = assets / "skills" / "recall" / "SKILL.md"
    skill.write_text(skill.read_text() + "\nA line the new build added.\n")
    assert not CCI.status()["up_to_date"]
    out = CCI.refresh_if_installed()
    assert out["refreshed"] and any(c["change"] == "update" for c in out["changes"])
    installed = home / ".claude" / "skills" / "canongraph-recall" / "SKILL.md"
    assert "A line the new build added." in installed.read_text()
    assert CCI.status()["up_to_date"]


def test_refresh_does_nothing_when_never_installed(env):
    assert CCI.refresh_if_installed() is None


def test_the_shipped_skills_assume_the_app_not_pypi():
    """Every skill the installer ships: no PyPI install line, no bare `canongraph <cmd>` on PATH —
    the MCP tools, or the app's launcher by its full path."""
    import re
    root = CCI.assets_dir()
    for name in os.listdir(os.path.join(root, "skills")):
        text = open(os.path.join(root, "skills", name, "SKILL.md"), encoding="utf-8").read()
        assert "uv tool install" not in text and "pip install canongraph" not in text, name
        for m in re.finditer(r"(?m)^\s*canongraph [a-z]", text):
            raise AssertionError(f"{name}: bare `canongraph` command: {m.group(0)!r}")
        assert "canongraph doctor" not in text, name
