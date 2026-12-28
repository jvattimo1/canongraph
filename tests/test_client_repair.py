"""Step 0: stale-registration detection and in-place repair for the AI apps' configs.
Every test runs under a throwaway HOME; no real config is touched."""
import json
import os
import stat

import pytest
from starlette.testclient import TestClient

from canongraph import client_repair as R
from canongraph import server as S


@pytest.fixture()
def env(tmp_path, monkeypatch):
    home = tmp_path / "home"
    home.mkdir()
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("CANONGRAPH_HOME", str(tmp_path / "cg"))
    monkeypatch.setenv("PATH", str(tmp_path / "nobin"))
    for v in ("CG_TOPOLOGY", "CG_DATA_DIR", "CG_BACKEND", "CANONGRAPH_PROFILE", "CG_READ_ONLY",
              "CG_AUTH_TOKEN", "CG_TOKENS", "CG_CONNECT_COMMAND", "CANONGRAPH_LOCK_MEMORIES"):
        monkeypatch.delenv(v, raising=False)
    launcher = home / "Library" / "Application Support" / "CanonGraph" / "bin" / "canongraph-mcp"
    launcher.parent.mkdir(parents=True)
    launcher.write_text("#!/bin/sh\n")
    launcher.chmod(launcher.stat().st_mode | stat.S_IXUSR)
    monkeypatch.setenv("CG_MCP_LAUNCHER", str(launcher))
    old = home / ".local" / "bin" / "canongraph"
    old.parent.mkdir(parents=True)
    old.write_text("#!/bin/sh\n")
    old.chmod(old.stat().st_mode | stat.S_IXUSR)
    from canongraph import profile as P
    P.create_profile("harbor", topology_src="topologies/tech-diligence.yaml")
    P.set_active_profile("harbor")
    S._reset_backend()
    yield home, launcher, old
    S._reset_backend()


def _desktop(home):
    return home / "Library" / "Application Support" / "Claude" / "claude_desktop_config.json"


def _state(client, path):
    return R.client_state(client, str(path))


def test_states_and_reasons_json(env):
    home, launcher, old = env
    cfg = _desktop(home)
    cfg.parent.mkdir(parents=True)
    assert _state("claude-desktop", cfg)["state"] == "not_connected"      # no file
    def put(entry):
        cfg.write_text(json.dumps({"mcpServers": {"canongraph": entry}}))
        return _state("claude-desktop", cfg)
    assert put({"command": str(launcher), "args": ["serve"]})["state"] == "connected"
    r = put({"command": str(launcher), "args": ["serve", "--profile", "OldProject"]})
    assert (r["state"], r["reason"]) == ("stale", "pinned_project")
    r = put({"command": str(old), "args": ["serve"]})
    assert (r["state"], r["reason"]) == ("stale", "old_command")
    r = put({"command": "/nope/canongraph", "args": ["serve"]})
    assert (r["state"], r["reason"]) == ("stale", "missing_command")
    r = put({"command": str(old), "args": ["serve", "--profile", "OldProject"]})
    assert r["reason"] == "pinned_project" and "old_command" in r["reasons"]
    cfg.write_text(json.dumps({"mcpServers": {"other": {"command": "x"}}}))
    assert _state("claude-desktop", cfg)["state"] == "not_connected"
    cfg.write_text("{ not json")
    assert _state("claude-desktop", cfg)["state"] == "unknown"


def test_states_toml(env):
    home, launcher, old = env
    p = home / ".codex" / "config.toml"
    p.parent.mkdir()
    p.write_text(f'[mcp_servers.canongraph]\ncommand = "{old}"\nargs = ["serve", "--profile", "default"]\n'
                 "startup_timeout_sec = 120\n")
    r = _state("codex", p)
    assert (r["state"], r["reason"]) == ("stale", "pinned_project")
    p.write_text(f'[mcp_servers.canongraph]\ncommand = "{launcher}"\nargs = ["serve"]\n')
    assert _state("codex", p)["state"] == "connected"
    p.write_text('mcp_servers.canongraph.command = "x"\n')
    assert _state("codex", p)["reason"] == "hand_edited"


def test_repair_json_keeps_everything_else_byte_for_byte(env):
    home, launcher, old = env
    cfg = _desktop(home)
    cfg.parent.mkdir(parents=True)
    before = (
        '{\n    "theme": "dark",   \n    "mcpServers": {\n        "other": {"command": "x", "args": ["é"]},\n'
        f'        "canongraph": {{"command": "{old}", "args": ["serve", "--profile", "OldProject"]}},\n'
        '        "zed": {"command": "z"}\n    },\n    "tail": [1, 2]\n}\n')
    cfg.write_text(before)
    res = R.repair_client("claude-desktop", str(cfg), str(launcher), now=1000)
    assert res["written"] and os.path.exists(res["backup"]) and ".bak-" in res["backup"]
    assert open(res["backup"]).read() == before
    after = cfg.read_text()
    data = json.loads(after)
    assert data["mcpServers"]["canongraph"] == {"command": str(launcher), "args": ["serve"]}
    # everything outside the canongraph value is byte-identical
    pre, rest = before.split('"canongraph": ')
    assert after.startswith(pre + '"canongraph": ')
    assert after.endswith('        "zed": {"command": "z"}\n    },\n    "tail": [1, 2]\n}\n')
    assert 'é' in after
    assert _state("claude-desktop", cfg)["state"] == "connected"
    again = R.repair_client("claude-desktop", str(cfg), str(launcher))
    assert again["written"] is False and cfg.read_text() == after


def test_repair_json_adds_when_absent(env):
    home, launcher, _ = env
    cfg = _desktop(home)
    cfg.parent.mkdir(parents=True)
    cfg.write_text('{\n  "mcpServers": {\n    "other": {"command": "x"}\n  },\n  "k": 1\n}\n')
    R.repair_client("claude-desktop", str(cfg), str(launcher))
    d = json.loads(cfg.read_text())
    assert d["mcpServers"]["other"] == {"command": "x"} and d["k"] == 1
    assert d["mcpServers"]["canongraph"]["args"] == ["serve"]
    cfg.write_text('{"k": 1}')
    R.repair_client("claude-desktop", str(cfg), str(launcher))
    assert json.loads(cfg.read_text())["mcpServers"]["canongraph"]["args"] == ["serve"]
    cfg.write_text('{"mcpServers": {}}')
    R.repair_client("claude-desktop", str(cfg), str(launcher))
    assert json.loads(cfg.read_text())["mcpServers"]["canongraph"]["command"] == str(launcher)


def test_repair_toml_edits_only_our_table(env):
    home, launcher, old = env
    p = home / ".codex" / "config.toml"
    p.parent.mkdir()
    before = (
        '# my codex settings\nmodel = "gpt"  # keep\n\n[mcp_servers.other]\ncommand = "o"\n\n'
        "[mcp_servers.canongraph]  # ours\n"
        f'command = "{old}"\nargs = [\n  "serve",   # pinned\n  "--profile", "default",\n]\n'
        "startup_timeout_sec = 120\n\n[projects.x]\ntrust = true\n")
    p.write_text(before)
    res = R.repair_client("codex", str(p), str(launcher))
    after = p.read_text()
    assert open(res["backup"]).read() == before
    assert "# my codex settings" in after and 'model = "gpt"  # keep' in after
    assert "startup_timeout_sec = 120" in after and "[projects.x]\ntrust = true\n" in after
    assert "[mcp_servers.other]\ncommand = \"o\"" in after and "[mcp_servers.canongraph]  # ours" in after
    assert "--profile" not in after
    assert _state("codex", p)["state"] == "connected"
    # adds the table when absent, keeping the rest
    p.write_text("# c\nmodel = 'x'\n")
    R.repair_client("codex", str(p), str(launcher))
    t = p.read_text()
    assert t.startswith("# c\nmodel = 'x'\n") and _state("codex", p)["state"] == "connected"


def test_unparseable_files_are_untouched_and_not_backed_up(env):
    home, launcher, _ = env
    cfg = _desktop(home)
    cfg.parent.mkdir(parents=True)
    cfg.write_text("{ nope")
    with pytest.raises(R.RepairRefused):
        R.repair_client("claude-desktop", str(cfg), str(launcher))
    assert cfg.read_text() == "{ nope" and os.listdir(cfg.parent) == [cfg.name]
    p = home / ".codex" / "config.toml"
    p.parent.mkdir()
    p.write_text("[broken\n")
    with pytest.raises(R.RepairRefused):
        R.repair_client("codex", str(p), str(launcher))
    assert p.read_text() == "[broken\n" and os.listdir(p.parent) == [p.name]
    p.write_text('mcp_servers.canongraph.command = "x"\n')
    with pytest.raises(R.RepairRefused):
        R.repair_client("codex", str(p), str(launcher))
    assert os.listdir(p.parent) == [p.name]


def test_rest_status_and_repair(env):
    home, launcher, old = env
    cfg = _desktop(home)
    cfg.parent.mkdir(parents=True)
    cfg.write_text(json.dumps({"mcpServers": {"canongraph": {"command": str(old),
                   "args": ["serve", "--profile", "OldProject"]}, "o": {"command": "x"}}}))
    c = TestClient(S.build_rest_app())
    row = next(r for r in c.get("/v1/clients/connect").json()["clients"] if r["client"] == "claude_desktop")
    assert row["state"] == "stale" and row["reason"] == "pinned_project"
    r = c.post("/v1/clients/connect", json={"client": "claude_desktop"})
    assert r.status_code == 200 and r.json()["args"] == ["serve"] and r.json()["backup"]
    row = next(r for r in c.get("/v1/clients/connect").json()["clients"] if r["client"] == "claude_desktop")
    assert row["state"] == "connected"
    assert json.loads(cfg.read_text())["mcpServers"]["o"] == {"command": "x"}
    cfg.write_text("{ bad")
    assert c.post("/v1/clients/connect", json={"client": "claude_desktop"}).status_code == 400
    assert cfg.read_text() == "{ bad"
