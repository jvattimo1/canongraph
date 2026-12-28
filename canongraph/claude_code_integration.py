"""Install / update / remove the Claude Code integration FROM THE APP (2.1 distribution).

CanonGraph ships as a desktop app with no terminal step, so the Claude Code integration the repo
used to ship as a plugin (skills/ + hooks/ + an MCP server) is installed by the app, into Claude
Code's documented USER-SCOPE layout — plain files, no marketplace, no `claude plugin install`:

  * skills  → `~/.claude/skills/canongraph-<name>/SKILL.md` (prefixed so a user's own `/setup`
              or `/recall` is never shadowed; the frontmatter `name` is rewritten to match);
  * hooks   → the scripts are copied to `~/Library/Application Support/CanonGraph/claude-code/
              hooks/`, and `~/.claude/settings.json` gains one `hooks` entry per event whose
              command runs them with `CANONGRAPH_BIN` set to the app's `canongraph` launcher and
              the app's `hookbin/python3` shim first on PATH — the hooks call the ENGINE BUNDLED
              IN THE APP, never a `canongraph` (or a python3) the machine may not have;
  * MCP     → `~/.claude.json` `mcpServers.canongraph` = the app's `canongraph-mcp` launcher
              (`{"type": "stdio", "command": <launcher>, "args": ["serve", "--profile", <memory>]}`).
              The server's default tool surface is SLIM (cg60/cg61): search / read / map / what_changed /
              run_script / remember / manage — "how to use CanonGraph" is one sentence: search -> read
              -> cite, map for ties, run_script for numbers. The skills that write or edit the schema
              (capture, context-init, manage-memory, review, ...) use the seventh tool,
              `manage(action, args)`, so NO `--tools` flag is needed; `install(tools="lean"|"full")`
              remains for a developer who wants a bigger surface.

`plan()` is the PREVIEW the app shows before anything is written: every path, and whether it
would be created, updated, left unchanged or removed. `install()` and `uninstall()` perform
exactly that plan. A manifest (`.../CanonGraph/claude-code/manifest.json`) records what was
written, and every skill directory carries a `.canongraph-managed` marker — uninstall removes
ONLY what carries our marks: our skill dirs, the hook entries whose command points into our hooks
dir, and an `mcpServers.canongraph` entry whose command is our launcher. Other settings, other
hooks, other servers and the user's own skills are preserved. Every JSON file is backed up to
`<file>.bak` before it is changed, and a file that is not valid JSON is refused, never clobbered.

Where the sources come from: `CG_CLAUDE_ASSETS`, else the frozen bundle (`<_MEIPASS>/claude-code`
— desktop/cg-sidecar.spec ships skills/ and hooks/ there), else this source tree's root.

If the repo's marketplace PLUGIN is installed (a developer setup), installing this as well would
register the server and the hooks twice — `plan()` reports the conflict and `install()` refuses.
"""
from __future__ import annotations

import json
import os
import re
import shlex
import shutil
import sys
from typing import Any, Dict, List, Optional

MARKER = ".canongraph-managed"
SKILL_PREFIX = "canongraph-"
_SUPPORT_REL = os.path.join("Library", "Application Support", "CanonGraph")


def _home() -> str:
    return os.path.expanduser("~")


def support_dir() -> str:
    return os.path.join(_home(), _SUPPORT_REL)


def integration_dir() -> str:
    return os.path.join(support_dir(), "claude-code")


def manifest_path() -> str:
    return os.path.join(integration_dir(), "manifest.json")


def skills_root() -> str:
    return os.path.join(_home(), ".claude", "skills")


def settings_path() -> str:
    return os.path.join(_home(), ".claude", "settings.json")


def claude_json_path() -> str:
    return os.path.join(_home(), ".claude.json")


def cli_launcher() -> str:
    return os.path.join(support_dir(), "bin", "canongraph")


def hookbin() -> str:
    """The app's `python3` shim dir (desktop/src-tauri/src/launcher.rs): the hooks' JSON snippets
    run on the app's bundled interpreter — a Mac with only the app has no python3."""
    return os.path.join(support_dir(), "hookbin")


def mcp_launcher() -> str:
    from .clients_rest import mcp_launcher as _found
    return _found() or os.path.join(support_dir(), "bin", "canongraph-mcp")


def assets_dir() -> Optional[str]:
    """Where skills/ and hooks/ are read from (see the module docstring)."""
    cands = [os.getenv("CG_CLAUDE_ASSETS")]
    base = getattr(sys, "_MEIPASS", None)
    if base:
        cands.append(os.path.join(base, "claude-code"))
    cands.append(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
    for c in cands:
        if c and os.path.isdir(os.path.join(c, "skills")) and \
                os.path.isfile(os.path.join(c, "hooks", "hooks.json")):
            return c
    return None


def _version() -> str:
    try:
        from importlib.metadata import version
        return version("canongraph")
    except Exception:  # noqa: BLE001
        return "0.0.0+unknown"


# ── what would be written ────────────────────────────────────────────────────────────────────
def _skills(assets: str) -> Dict[str, Dict[str, bytes]]:
    """{installed dir name: {relative file: bytes}} with the frontmatter name rewritten."""
    out: Dict[str, Dict[str, bytes]] = {}
    src_root = os.path.join(assets, "skills")
    for name in sorted(os.listdir(src_root)):
        src = os.path.join(src_root, name)
        if not os.path.isfile(os.path.join(src, "SKILL.md")):
            continue
        target = SKILL_PREFIX + name
        files: Dict[str, bytes] = {}
        for dirpath, _dirs, fnames in os.walk(src):
            for fn in fnames:
                full = os.path.join(dirpath, fn)
                rel = os.path.relpath(full, src)
                data = open(full, "rb").read()
                if rel == "SKILL.md":
                    text = data.decode("utf-8")
                    text = re.sub(r"(?m)\A(---\s*\n(?:.*\n)*?)name:\s*.*\n",
                                  lambda m: m.group(1) + f"name: {target}\n", text, count=1)
                    data = text.encode("utf-8")
                files[rel] = data
        files[MARKER] = f"installed by the CanonGraph app {_version()} — removed by its uninstall\n".encode()
        out[target] = files
    return out


def _hook_scripts(assets: str) -> Dict[str, bytes]:
    d = os.path.join(assets, "hooks")
    return {fn: open(os.path.join(d, fn), "rb").read()
            for fn in sorted(os.listdir(d)) if fn.endswith(".sh")}


def _hook_entries(assets: str) -> Dict[str, List[Dict[str, Any]]]:
    """hooks.json with each `${CLAUDE_PLUGIN_ROOT}/hooks/X.sh` command rewritten to run OUR copy
    with CANONGRAPH_BIN = the app's CLI launcher and the app's `python3` shim first on PATH (paths
    shell-quoted: they contain a space)."""
    src = json.load(open(os.path.join(assets, "hooks", "hooks.json"), encoding="utf-8"))["hooks"]
    hooks_dir = os.path.join(integration_dir(), "hooks")
    out: Dict[str, List[Dict[str, Any]]] = {}
    for event, groups in src.items():
        new_groups = []
        for g in groups:
            hs = []
            for h in g.get("hooks", []):
                m = re.search(r"hooks/([A-Za-z0-9_.-]+\.sh)", h.get("command", ""))
                if not m:
                    continue
                cmd = (f"CANONGRAPH_BIN={shlex.quote(cli_launcher())} "
                       f"PATH={shlex.quote(hookbin())}:\"$PATH\" "
                       f"{shlex.quote(os.path.join(hooks_dir, m.group(1)))}")
                hs.append({**h, "command": cmd})
            if hs:
                new_groups.append({**g, "hooks": hs})
        if new_groups:
            out[event] = new_groups
    return out


def _mcp_entry(memory: Optional[str], tools: Optional[str] = None) -> Dict[str, Any]:
    """The `canongraph` MCP server entry. The engine's default surface is slim (search, read, map,
    what_changed, run_script, remember, manage - the write skills use `manage`); `tools` = "lean" |
    "full" adds `--tools <x>` for a developer who wants a bigger surface (the default is implicit)."""
    args = ["serve"] + (["--profile", memory] if memory else [])
    if tools in ("lean", "full"):
        args += ["--tools", tools]
    return {"type": "stdio", "command": mcp_launcher(), "args": args}


def _is_ours_hook(h: Dict[str, Any]) -> bool:
    return os.path.join(integration_dir(), "hooks") in str(h.get("command", ""))


def _is_ours_mcp(entry: Any) -> bool:
    return isinstance(entry, dict) and os.path.join(_SUPPORT_REL, "bin") in str(entry.get("command", ""))


def _load_json(path: str) -> Dict[str, Any]:
    """{} for a missing/empty file; ValueError for a file that is not a JSON object."""
    if not os.path.exists(path):
        return {}
    raw = open(path, encoding="utf-8").read()
    if not raw.strip():
        return {}
    data = json.loads(raw)       # JSONDecodeError is a ValueError
    if not isinstance(data, dict):
        raise ValueError(f"{path} is not a JSON object")
    return data


def _write_json(path: str, data: Dict[str, Any]) -> None:
    os.makedirs(os.path.dirname(path), exist_ok=True)
    if os.path.exists(path):
        shutil.copyfile(path, path + ".bak")
    from .private_fs import unique_tmp as _utmp
    tmp = _utmp(path)
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(data, f, indent=2)
        f.write("\n")
    os.replace(tmp, path)


def _strip_our_hooks(hooks: Dict[str, Any]) -> Dict[str, Any]:
    out: Dict[str, Any] = {}
    for event, groups in (hooks or {}).items():
        if not isinstance(groups, list):
            out[event] = groups
            continue
        kept = []
        for g in groups:
            if not isinstance(g, dict):
                kept.append(g)
                continue
            hs = [h for h in g.get("hooks", []) if not (isinstance(h, dict) and _is_ours_hook(h))]
            if hs:
                kept.append({**g, "hooks": hs})
            elif not g.get("hooks"):
                kept.append(g)
        if kept:
            out[event] = kept
    return out


def _plugin_conflict() -> bool:
    from .clients_rest import _plugin_installed
    return _plugin_installed()


def assets_sha() -> Optional[str]:
    """A content hash of what this build would install (skills + hook scripts + hooks.json). The
    manifest records it, so an app update that changes a SKILL.md or a hook is noticed even when
    the version number did not move — and `refresh_if_installed` re-installs it."""
    import hashlib
    assets = assets_dir()
    if not assets:
        return None
    h = hashlib.sha256()
    for sub in ("skills", "hooks"):
        root = os.path.join(assets, sub)
        for dirpath, dirs, files in os.walk(root):
            dirs.sort()
            for fn in sorted(files):
                full = os.path.join(dirpath, fn)
                h.update(os.path.relpath(full, assets).encode() + b"\0")
                h.update(open(full, "rb").read())
    return h.hexdigest()


def refresh_if_installed() -> Optional[Dict[str, Any]]:
    """Ship updated skills/hooks to a user who already connected Claude Code: when the manifest's
    `assets_sha` differs from this build's, re-install for the same memory (idempotent; only our
    marked files change). Called in the background when the app's engine starts. Never raises;
    returns what it did, or None when there was nothing to do."""
    try:
        man = json.load(open(manifest_path(), encoding="utf-8"))
    except (OSError, ValueError):
        return None
    try:
        cur = assets_sha()
        if not cur or man.get("assets_sha") == cur or _plugin_conflict():
            return None
        out = install(man.get("memory"))
        return {"refreshed": True, "changes": [c for c in out["changes"] if c["change"] != "unchanged"]}
    except Exception as e:  # noqa: BLE001 — a refresh must never take the engine down
        return {"refreshed": False, "error": f"{type(e).__name__}: {e}"}


def status() -> Dict[str, Any]:
    man = None
    try:
        man = json.load(open(manifest_path(), encoding="utf-8"))
    except (OSError, ValueError):
        pass
    return {"installed": man is not None, "installed_version": (man or {}).get("version"),
            "memory": (man or {}).get("memory"), "app_version": _version(),
            "up_to_date": bool(man) and man.get("assets_sha") == assets_sha(),
            "plugin_conflict": _plugin_conflict(), "assets_found": assets_dir() is not None}


def plan(action: str = "install", memory: Optional[str] = None,
         tools: Optional[str] = None) -> Dict[str, Any]:
    """The preview: `{"action", "changes": [{"path", "change", "what"}], ...status}`.
    `change` is one of create / update / unchanged / remove."""
    if action not in ("install", "uninstall"):
        raise ValueError("action must be 'install' or 'uninstall'")
    st = status()
    changes: List[Dict[str, str]] = []

    def file_change(path: str, data: bytes) -> str:
        try:
            return "unchanged" if open(path, "rb").read() == data else "update"
        except OSError:
            return "create"

    if action == "install":
        assets = assets_dir()
        if not assets:
            raise LookupError("the Claude Code integration files are missing from this build")
        for sk, files in _skills(assets).items():
            d = os.path.join(skills_root(), sk)
            kinds = {file_change(os.path.join(d, rel), data) for rel, data in files.items()}
            change = "create" if kinds == {"create"} else ("unchanged" if kinds == {"unchanged"} else "update")
            changes.append({"path": d, "change": change, "what": f"skill /{sk}"})
        for fn, data in _hook_scripts(assets).items():
            p = os.path.join(integration_dir(), "hooks", fn)
            changes.append({"path": p, "change": file_change(p, data), "what": "hook script"})
        try:
            cur = _load_json(settings_path())
        except ValueError as e:
            raise ValueError(f"refusing to write: {settings_path()} is not valid JSON ({e})")
        new_hooks = _strip_our_hooks(cur.get("hooks") or {})
        for ev, groups in _hook_entries(assets).items():
            new_hooks.setdefault(ev, []).extend(groups)
        changes.append({"path": settings_path(),
                        "change": "unchanged" if new_hooks == (cur.get("hooks") or {}) else
                        ("update" if os.path.exists(settings_path()) else "create"),
                        "what": "hooks: " + ", ".join(sorted(_hook_entries(assets)))})
        try:
            cj = _load_json(claude_json_path())
        except ValueError as e:
            raise ValueError(f"refusing to write: {claude_json_path()} is not valid JSON ({e})")
        cur_mcp = (cj.get("mcpServers") or {}).get("canongraph")
        changes.append({"path": claude_json_path(),
                        "change": "unchanged" if cur_mcp == _mcp_entry(memory, tools) else
                        ("update" if os.path.exists(claude_json_path()) else "create"),
                        "what": "MCP server `canongraph` → the app's launcher"
                                + (f" (memory {memory})" if memory else "")})
    else:
        man = {}
        try:
            man = json.load(open(manifest_path(), encoding="utf-8"))
        except (OSError, ValueError):
            pass
        names = set(man.get("skills") or [])
        if os.path.isdir(skills_root()):
            names |= {n for n in os.listdir(skills_root())
                      if os.path.isfile(os.path.join(skills_root(), n, MARKER))}
        for sk in sorted(names):
            d = os.path.join(skills_root(), sk)
            if os.path.isfile(os.path.join(d, MARKER)):
                changes.append({"path": d, "change": "remove", "what": f"skill /{sk}"})
        if os.path.isdir(integration_dir()):
            changes.append({"path": integration_dir(), "change": "remove",
                            "what": "hook scripts + manifest"})
        try:
            cur = _load_json(settings_path())
            if _strip_our_hooks(cur.get("hooks") or {}) != (cur.get("hooks") or {}):
                changes.append({"path": settings_path(), "change": "update",
                                "what": "remove CanonGraph's hook entries (others kept)"})
        except ValueError:
            pass
        try:
            cj = _load_json(claude_json_path())
            if _is_ours_mcp((cj.get("mcpServers") or {}).get("canongraph")):
                changes.append({"path": claude_json_path(), "change": "update",
                                "what": "remove the `canongraph` MCP server (others kept)"})
        except ValueError:
            pass
    return {"action": action, "memory": memory, "changes": changes, **st}


def install(memory: Optional[str] = None, tools: Optional[str] = None) -> Dict[str, Any]:
    """Install or update. Idempotent: a second run reports every change as `unchanged`."""
    if _plugin_conflict():
        raise RuntimeError("the CanonGraph Claude Code plugin is already installed — it registers "
                           "the same server and hooks; remove the plugin first "
                           "(`/plugin uninstall canongraph`) or keep using it")
    p = plan("install", memory, tools)
    assets = assets_dir()
    assert assets
    skills = _skills(assets)
    for sk, files in skills.items():
        d = os.path.join(skills_root(), sk)
        if os.path.isdir(d) and not os.path.isfile(os.path.join(d, MARKER)):
            raise RuntimeError(f"{d} exists and was not installed by CanonGraph — leaving it alone")
    for sk, files in skills.items():
        d = os.path.join(skills_root(), sk)
        if os.path.isdir(d):
            shutil.rmtree(d)
        for rel, data in files.items():
            fp = os.path.join(d, rel)
            os.makedirs(os.path.dirname(fp), exist_ok=True)
            with open(fp, "wb") as f:
                f.write(data)
    hooks_dir = os.path.join(integration_dir(), "hooks")
    os.makedirs(hooks_dir, exist_ok=True)
    for fn, data in _hook_scripts(assets).items():
        fp = os.path.join(hooks_dir, fn)
        with open(fp, "wb") as f:
            f.write(data)
        os.chmod(fp, 0o755)
    cur = _load_json(settings_path())
    new_hooks = _strip_our_hooks(cur.get("hooks") or {})
    for ev, groups in _hook_entries(assets).items():
        new_hooks.setdefault(ev, []).extend(groups)
    if new_hooks != (cur.get("hooks") or {}):
        cur["hooks"] = new_hooks
        _write_json(settings_path(), cur)
    cj = _load_json(claude_json_path())
    servers = cj.get("mcpServers") if isinstance(cj.get("mcpServers"), dict) else {}
    if servers.get("canongraph") != _mcp_entry(memory, tools):
        servers["canongraph"] = _mcp_entry(memory, tools)
        cj["mcpServers"] = servers
        _write_json(claude_json_path(), cj)
    man = {"version": _version(), "assets_sha": assets_sha(), "memory": memory, "skills": sorted(skills),
           "hooks_dir": hooks_dir, "settings": settings_path(), "claude_json": claude_json_path()}
    with open(manifest_path(), "w", encoding="utf-8") as f:
        json.dump(man, f, indent=2)
    return {**p, "done": True, "restart": "start a new Claude Code session to load it"}


def uninstall() -> Dict[str, Any]:
    """Remove exactly what carries our marks (see the module docstring)."""
    p = plan("uninstall")
    for c in p["changes"]:
        path = c["path"]
        if c["what"].startswith("skill /") and os.path.isfile(os.path.join(path, MARKER)):
            shutil.rmtree(path)
    try:
        cur = _load_json(settings_path())
        stripped = _strip_our_hooks(cur.get("hooks") or {})
        if stripped != (cur.get("hooks") or {}):
            if stripped:
                cur["hooks"] = stripped
            else:
                cur.pop("hooks", None)
            _write_json(settings_path(), cur)
    except ValueError:
        pass
    try:
        cj = _load_json(claude_json_path())
        if _is_ours_mcp((cj.get("mcpServers") or {}).get("canongraph")):
            del cj["mcpServers"]["canongraph"]
            _write_json(claude_json_path(), cj)
    except ValueError:
        pass
    shutil.rmtree(integration_dir(), ignore_errors=True)
    return {**p, "done": True}


# ── REST ─────────────────────────────────────────────────────────────────────────────────────
async def rest_integration(request):
    """GET  /api/v1/integrations/claude-code[?action=install|uninstall&memory=X] → status + preview
    POST /api/v1/integrations/claude-code {action: install|uninstall, memory?}  ADMIN"""
    import asyncio
    from starlette.responses import JSONResponse
    from . import server as S
    if request.method == "GET":
        action = request.query_params.get("action") or "install"
        memory = request.query_params.get("memory") or None
        try:
            return JSONResponse(await asyncio.to_thread(plan, action, memory))
        except (ValueError, LookupError) as e:
            raise S._RestError(400, str(e))
    S._memory_admin_gate("install the Claude Code integration")
    body = await S._rest_body(request)
    action = body.get("action")
    if action not in ("install", "uninstall"):
        raise S._RestError(400, "'action' must be 'install' or 'uninstall'")
    memory = body.get("memory") or None
    if memory is not None:
        from .profile import list_profiles
        if memory not in list_profiles():
            raise S._RestError(400, f"no memory named {memory!r}")
    try:
        out = await asyncio.to_thread(install if action == "install" else uninstall,
                                      *([memory] if action == "install" else []))
    except RuntimeError as e:
        raise S._RestError(409, str(e), reason="conflict")
    except (ValueError, LookupError) as e:
        raise S._RestError(400, str(e))
    return JSONResponse(out)


def routes():
    from starlette.routing import Route
    return [Route("/v1/integrations/claude-code", rest_integration, methods=["GET", "POST"])]
