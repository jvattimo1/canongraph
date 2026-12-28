"""2.1 gap 9: POST /v1/clients/connect writes a client's MCP config (admin), backed up and
idempotent, pointing at the INSTALLED CLI, never carrying a secret. Every test runs under a
throwaway HOME — the user's real client configs are never touched."""
import json
import os
import stat

import pytest
from starlette.testclient import TestClient

from canongraph import server as S


@pytest.fixture()
def env(tmp_path, monkeypatch):
    home = tmp_path / "home"
    home.mkdir()
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("CANONGRAPH_HOME", str(tmp_path / "cg"))
    monkeypatch.setenv("PATH", str(tmp_path / "nobin"))
    for v in ("CG_TOPOLOGY", "CG_DATA_DIR", "CG_BACKEND", "CANONGRAPH_PROFILE", "CG_READ_ONLY",
              "CG_AUTH_TOKEN", "CG_TOKENS", "CG_CONNECT_COMMAND", "CANONGRAPH_LOCK_MEMORIES",
              "CG_MCP_LAUNCHER"):
        monkeypatch.delenv(v, raising=False)
    cli = home / ".local" / "bin" / "canongraph"
    cli.parent.mkdir(parents=True)
    cli.write_text("#!/bin/sh\n")
    cli.chmod(cli.stat().st_mode | stat.S_IXUSR)
    from canongraph import profile as P
    P.create_profile("harbor", topology_src="topologies/tech-diligence.yaml")
    P.set_active_profile("harbor")
    S._reset_backend()
    yield home, cli
    S._reset_backend()


def test_connect_claude_desktop_writes_backs_up_and_is_idempotent(env):
    """DELIBERATE-BREAK (applied, failed, restored): `installed_cli` looking only at PATH and the
    serve marker (the ~/.local/bin candidates dropped — a GUI app's PATH never has it) — connect
    returned 409 and the status assert failed."""
    home, cli = env
    cfg = home / "Library" / "Application Support" / "Claude" / "claude_desktop_config.json"
    cfg.parent.mkdir(parents=True)
    cfg.write_text(json.dumps({"mcpServers": {"other": {"command": "x"}}, "theme": "dark"}))
    c = TestClient(S.build_rest_app())
    r = c.post("/v1/clients/connect", json={"client": "claude_desktop", "memory": "harbor"})
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["command"] == str(cli) and body["args"] == ["serve"]
    data = json.loads(cfg.read_text())
    assert data["theme"] == "dark" and "other" in data["mcpServers"]
    assert data["mcpServers"]["canongraph"] == {"command": str(cli),
                                                "args": ["serve"]}
    assert any(n.startswith(cfg.name + ".bak-") for n in os.listdir(cfg.parent))
    first = cfg.read_text()
    assert c.post("/v1/clients/connect",
                  json={"client": "claude_desktop", "memory": "harbor"}).status_code == 200
    assert cfg.read_text() == first                              # idempotent
    for secret in ("token", "Bearer", "key"):
        assert secret not in first
    st = c.get("/v1/clients/connect").json()
    row = next(x for x in st["clients"] if x["client"] == "claude_desktop")
    assert row["wired"] and row["profile"] is None and row["command_ok"]
    assert row["state"] == "connected"          # follows the open project; names none


def test_connect_cursor_and_codex(env):
    home, cli = env
    c = TestClient(S.build_rest_app())
    assert c.post("/v1/clients/connect", json={"client": "cursor", "memory": "harbor"}
                  ).status_code == 200
    assert json.loads((home / ".cursor" / "mcp.json").read_text())["mcpServers"]["canongraph"]
    assert c.post("/v1/clients/connect", json={"client": "codex", "memory": "harbor"}
                  ).status_code == 200
    toml = (home / ".codex" / "config.toml").read_text()
    assert "[mcp_servers.canongraph]" in toml and str(cli) in toml and "--profile" not in toml


def test_claude_code_is_left_to_the_plugin(env):
    home, _cli = env
    man = home / ".claude" / "plugins" / "cache" / "m" / "canongraph" / "1.0.0" / ".claude-plugin"
    man.mkdir(parents=True)
    (man / "plugin.json").write_text(json.dumps({"name": "canongraph", "version": "1.0.0"}))
    (home / ".claude" / "plugins" / "installed_plugins.json").write_text(json.dumps(
        {"version": 2, "plugins": {"canongraph@m": [{"scope": "user", "version": "1.0.0"}]}}))
    (home / ".claude" / "settings.json").write_text(
        json.dumps({"enabledPlugins": {"canongraph@m": True}}))
    r = TestClient(S.build_rest_app()).post(
        "/v1/clients/connect", json={"client": "claude_code", "memory": "harbor"})
    assert r.status_code == 200 and r.json()["written"] is False and r.json()["via_plugin"]
    assert not (home / ".claude.json").exists()


def test_leftover_plugin_cache_does_not_block_claude_code(env):
    """`claude plugin uninstall` leaves the cache behind; that must not count as installed."""
    home, _cli = env
    man = home / ".claude" / "plugins" / "cache" / "m" / "canongraph" / "1.0.0" / ".claude-plugin"
    man.mkdir(parents=True)
    (man / "plugin.json").write_text(json.dumps({"name": "canongraph", "version": "1.0.0"}))
    r = TestClient(S.build_rest_app()).post(
        "/v1/clients/connect", json={"client": "claude_code", "memory": "harbor"})
    assert not r.json().get("via_plugin")


def test_no_installed_cli_is_a_409_and_nothing_is_written(env):
    home, cli = env
    cli.unlink()
    r = TestClient(S.build_rest_app()).post(
        "/v1/clients/connect", json={"client": "cursor", "memory": "harbor"})
    assert r.status_code == 409 and "open the CanonGraph app" in r.text
    assert not (home / ".cursor" / "mcp.json").exists()


def test_connect_is_admin_only_and_validates(env, monkeypatch):
    monkeypatch.setenv("CG_TOKENS", "w:tokW:writer,a:tokA:admin")
    c = TestClient(S.build_http_app())
    body = {"client": "cursor", "memory": "harbor"}
    assert c.post("/api/v1/clients/connect", json=body,
                  headers={"Authorization": "Bearer tokW"}).status_code == 403
    assert c.post("/api/v1/clients/connect", json={"client": "nope", "memory": "harbor"},
                  headers={"Authorization": "Bearer tokA"}).status_code == 400


def _launcher(home):
    lp = home / "Library" / "Application Support" / "CanonGraph" / "bin" / "canongraph-mcp"
    lp.parent.mkdir(parents=True, exist_ok=True)
    lp.write_text("#!/bin/sh\n")
    lp.chmod(0o755)
    return lp


def test_without_a_cli_connect_uses_the_apps_launcher(env):
    """Distribution: a person with only the app (no uv, no Python) can still connect. The config
    names the app's STABLE launcher — never a path inside CanonGraph.app. DELIBERATE-BREAK
    (applied, failed, restored): `resolve_command` returning only `installed_cli()` → 409."""
    home, cli = env
    cli.unlink()
    lp = _launcher(home)
    c = TestClient(S.build_rest_app())
    st = c.get("/v1/clients/connect").json()
    assert st["command"] == str(lp) and st["command_kind"] == "app" and st["command_found"]
    r = c.post("/v1/clients/connect", json={"client": "claude_desktop", "memory": "harbor"})
    assert r.status_code == 200, r.text
    assert r.json()["command_kind"] == "app"
    cfg = home / "Library" / "Application Support" / "Claude" / "claude_desktop_config.json"
    entry = json.loads(cfg.read_text())["mcpServers"]["canongraph"]
    assert entry == {"command": str(lp), "args": ["serve"]}
    assert ".app/" not in entry["command"]
    assert c.post("/v1/clients/connect", json={"client": "codex", "memory": "harbor"}
                  ).status_code == 200
    assert json.dumps(str(lp)) in (home / ".codex" / "config.toml").read_text()


def test_the_apps_launcher_is_preferred_over_an_installed_cli(env):
    """CanonGraph ships as an app: its launcher is THE path; a developer CLI is the fallback."""
    home, cli = env
    lp = _launcher(home)
    st = TestClient(S.build_rest_app()).get("/v1/clients/connect").json()
    assert st["command"] == str(lp) and st["command_kind"] == "app"
    lp.unlink()
    st = TestClient(S.build_rest_app()).get("/v1/clients/connect").json()
    assert st["command"] == str(cli) and st["command_kind"] == "cli"


def test_the_launcher_env_override_and_bundle_paths_are_refused(env, tmp_path, monkeypatch):
    from canongraph import clients_rest as CR
    home, _cli = env
    inside = tmp_path / "CanonGraph.app" / "Contents" / "canongraph-mcp"
    inside.parent.mkdir(parents=True)
    inside.write_text("#!/bin/sh\n")
    inside.chmod(0o755)
    monkeypatch.setenv("CG_MCP_LAUNCHER", str(inside))
    assert CR.mcp_launcher() is None                       # never a path inside a bundle
    lp = _launcher(home)
    assert CR.mcp_launcher() == str(lp)
