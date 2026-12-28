"""One-click MCP wiring for the app (2.1 gap 9).

    GET  /api/v1/clients/connect                 which command a connection would use, and per
                                                 client: wired? to which memory? config path
    POST /api/v1/clients/connect {client, memory} ADMIN — write that client's MCP config

Clients: `claude_desktop` and `cursor` (JSON `mcpServers`), `codex` (TOML `[mcp_servers]`),
`claude_code` (see below). Writing reuses the CLI's own writers (`cli._write_client_config`,
`cli._write_codex_config` — back up to `.bak`, merge, preserve other servers, refuse a corrupt
file, atomic replace), so the app and `canongraph config --write` can never disagree, and a
second connect is a no-op update of the same entry.

WHICH COMMAND. The entry is `<command> serve --profile <memory>`, where `<command>` is, in order:
  1. the APP'S LAUNCHER, `~/Library/Application Support/CanonGraph/bin/canongraph-mcp`
     (`CG_MCP_LAUNCHER` when the Rust shell passes it) — THE path: CanonGraph ships as a desktop
     app, and a person with no Python, uv or terminal must be able to connect. The app installs it
     on every launch (desktop/src-tauri/src/launcher.rs): a tiny shell script that execs the app's
     OWN frozen engine in stdio-MCP mode (`cg-sidecar mcp`, desktop/sidecar.py) wherever the app
     currently lives — the path recorded on the last launch, else Spotlight by bundle id, else
     /Applications and ~/Applications. Moving or updating the app does not break the config: the
     path in the client's config is the launcher's, which never moves — never a path inside the
     .app bundle;
  2. else an INSTALLED `canongraph` CLI (a developer install: `~/.local/bin`, Homebrew, PATH) —
     a fallback for a machine where the app has never been opened (tests, CI, a server).
Both open the same memory safely (one SQLite store per memory; writers serialize). When neither
exists the connect is REFUSED (409) with what to do — writing a config whose command
does not exist is the "it silently never starts" failure.

CLAUDE CODE gets the whole integration, not just the server: skills, hooks and the MCP entry
(canongraph/claude_code_integration.py — previewable, idempotent, cleanly removable), all
running the app's bundled engine through its launchers.

NO SECRETS. The entry is a command and arguments only: stdio needs no token, and none is ever
written (the app's admin token stays in the Rust shell). CLAUDE CODE: the CanonGraph plugin
already registers the server; writing `~/.claude.json` as well is the duplicate registration that
starts two servers — so when the plugin is installed, connect answers `already connected (the
plugin)` and writes nothing.
"""
from __future__ import annotations

import asyncio
import os
from typing import Any, Dict, Optional

from . import client_repair

CLIENTS = {"claude_desktop": "claude-desktop", "cursor": "cursor", "codex": "codex",
           "claude_code": "claude-code"}
_CANDIDATES = ("~/.local/bin/canongraph", "/opt/homebrew/bin/canongraph",
               "/usr/local/bin/canongraph")


def installed_cli() -> Optional[str]:
    """The absolute path of an INSTALLED `canongraph` CLI, or None. PATH first (a GUI-launched
    app's PATH rarely has ~/.local/bin, hence the candidates), then the marker `canongraph serve`
    records; never a path inside an .app bundle."""
    from .cli import _plugin_binary_status
    which, recorded = _plugin_binary_status()
    cands = [which, *(os.path.expanduser(c) for c in _CANDIDATES), recorded]
    env = os.getenv("CG_CONNECT_COMMAND")
    if env:
        cands.insert(0, env)
    for c in cands:
        if c and os.path.isfile(c) and os.access(c, os.X_OK) and ".app/" not in c:
            return os.path.realpath(c) if not os.path.islink(c) else os.path.abspath(c)
    return None


INSTALL_HINT = "Open the CanonGraph app once — it installs the connector AI tools start"
LAUNCHER_REL = os.path.join("Library", "Application Support", "CanonGraph", "bin", "canongraph-mcp")


def mcp_launcher() -> Optional[str]:
    """The app's stable MCP launcher (see the module docstring), or None when the app has never
    installed one. `CG_MCP_LAUNCHER` (set by the Rust shell for its engine) wins over the default
    location. Must be an executable file outside any .app bundle."""
    cands = [os.getenv("CG_MCP_LAUNCHER"), os.path.join(os.path.expanduser("~"), LAUNCHER_REL)]
    for c in cands:
        if c and os.path.isfile(c) and os.access(c, os.X_OK) and ".app/" not in c:
            return os.path.abspath(c)
    return None


def resolve_command() -> tuple:
    """`(command, kind)` a client config should use: kind "app" (the app's launcher — the default),
    "cli" (an installed CLI, the fallback), or `(None, None)`."""
    launcher = mcp_launcher()
    if launcher:
        return launcher, "app"
    cli = installed_cli()
    if cli:
        return cli, "cli"
    return None, None


def _plugin_installed() -> bool:
    try:
        from .wizard.engine import installed_plugin_version
        return installed_plugin_version() is not None
    except Exception:  # noqa: BLE001
        return False


def _config_path(client: str) -> str:
    from .cli import _client_config_path
    return _client_config_path(CLIENTS[client])


def _wired_to(client: str) -> Dict[str, Any]:
    """What this client's config holds for canongraph: `{wired, command, profile}`."""
    import json
    import re
    path = _config_path(client)
    out = {"wired": False, "command": None, "profile": None, "config_path": path}
    try:
        raw = open(path, encoding="utf-8").read()
    except OSError:
        return out
    if client == "codex":
        m = re.search(r"(?ms)^\[mcp_servers\.canongraph\]\s*\n(.*?)(?=^\[|\Z)", raw)
        if not m:
            return out
        cm = re.search(r'command\s*=\s*"([^"]*)"', m.group(1))
        pm = re.search(r'"--profile",\s*"([^"]*)"', m.group(1))
        out.update(wired=True, command=cm.group(1) if cm else None,
                   profile=pm.group(1) if pm else None)
        return out
    try:
        entry = ((json.loads(raw) or {}).get("mcpServers") or {}).get("canongraph")
    except (ValueError, AttributeError):
        return out
    if isinstance(entry, dict):
        args = entry.get("args") or []
        prof = args[args.index("--profile") + 1] if "--profile" in args and \
            args.index("--profile") + 1 < len(args) else None
        out.update(wired=True, command=entry.get("command"), profile=prof)
    return out


# The name each app gives itself when it connects (what the session log holds) -> its card here.
_APP_NAMES = (("claude-ai", "claude_desktop"), ("local-agent-mode", "claude_desktop"),
              ("claude-code", "claude_code"), ("codex", "codex"), ("cursor", "cursor"))


def _last_used() -> Optional[Dict[str, float]]:
    """{client: when it last made a call in the open project}; None when that is not known (the
    session log is off), so a card never says "not used yet" about something nobody recorded."""
    from . import session_log
    try:
        root = session_log._root()
        if not session_log.enabled(root):
            return None
        out: Dict[str, float] = {}
        for app, at in session_log.last_by_app(root).items():
            client = next((c for start, c in _APP_NAMES if app.lower().startswith(start)), None)
            if client:
                out[client] = max(at, out.get(client, 0.0))
        return out
    except Exception:  # noqa: BLE001 - the settings check still answers
        return None


def status() -> Dict[str, Any]:
    cli, kind = resolve_command()
    used = _last_used()
    rows = []
    for client in CLIENTS:
        w = _wired_to(client)
        row = {"client": client, **w,
               "command_ok": bool(w["command"]) and os.path.isfile(str(w["command"])),
               "use_known": used is not None, "last_used": (used or {}).get(client)}
        via_plugin = client == "claude_code" and _plugin_installed()
        row.update(client_repair.client_state(CLIENTS[client], w["config_path"],
                                              via_plugin=via_plugin))
        if via_plugin:
            row.update(via_plugin=True, wired=True)
        elif client == "claude_code":
            from .claude_code_integration import status as _cci_status
            row["integration"] = _cci_status()
        rows.append(row)
    return {"command": cli, "command_found": cli is not None, "command_kind": kind,
            "install": INSTALL_HINT, "clients": rows}


def connect(client: str, memory: Optional[str] = None) -> Dict[str, Any]:
    """Connect (or repair) `client` so it runs the app's launcher with `serve` and NO project name:
    it then follows the project open in the app. `memory` is accepted for older callers and
    ignored for the written entry. Only the canongraph entry is edited (see client_repair);
    a timestamped backup is kept; an unreadable file is refused and left alone. Idempotent."""
    if client not in CLIENTS:
        raise ValueError(f"client must be one of {sorted(CLIENTS)}")
    if client == "claude_code" and _plugin_installed():
        return {"client": client, "memory": memory, "written": False, "via_plugin": True,
                "note": "already connected: the CanonGraph plugin registers the server in Claude "
                        "Code; a second registration would start two servers"}
    cmd, kind = resolve_command()
    if cmd is None:
        raise LookupError("the CanonGraph app's MCP launcher is missing — open the CanonGraph app "
                          "once (it installs the launcher), then connect again")
    path = _config_path(client)
    if client == "claude_code":
        before = client_repair.client_state("claude-code", path)["state"]
        if before == "not_connected":
            # first connect: the whole integration (skills + hooks + the server entry), unpinned
            from . import claude_code_integration as _cci
            out = _cci.install(None)
            return {"client": client, "memory": memory, "written": True, "config_path": path,
                    "command": cmd, "command_kind": kind, "args": list(client_repair.SERVE_ARGS),
                    "integration": True, "changes": out["changes"], "backup": None,
                    "restart": "start a new Claude Code session to load it"}
    try:
        res = client_repair.repair_client(CLIENTS[client], path, cmd)
    except client_repair.RepairRefused as e:
        raise ValueError(str(e))
    return {"client": client, "memory": memory, "written": res["written"], "config_path": path,
            "command": cmd, "command_kind": kind, "args": list(client_repair.SERVE_ARGS),
            "backup": res["backup"],
            "restart": "quit and reopen the app to load the new connection" if res["written"] else None}


async def rest_connect(request):
    from starlette.responses import JSONResponse
    from . import server as S
    if request.method == "GET":
        return JSONResponse(await asyncio.to_thread(status))
    S._memory_admin_gate("connect an AI client")
    body = await S._rest_body(request)
    client, memory = body.get("client"), body.get("memory")
    if client not in CLIENTS:
        raise S._RestError(400, f"'client' must be one of {sorted(CLIENTS)}")
    try:
        out = await asyncio.to_thread(connect, client, memory)
    except LookupError as e:
        raise S._RestError(409, str(e), reason="cli_missing")
    except RuntimeError as e:
        raise S._RestError(409, str(e), reason="conflict")
    except ValueError as e:
        raise S._RestError(400, str(e))
    return JSONResponse(out)


def routes():
    from starlette.routing import Route
    return [Route("/v1/clients/connect", rest_connect, methods=["GET", "POST"])]
