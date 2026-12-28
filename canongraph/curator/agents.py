"""Which coding agent can curate on this Mac, and the exact argv of a headless run (cg34).

The same two agents the desktop's Terminal handoff knows (`desktop/src-tauri/src/agents.rs`,
`desktop_clients._AGENT_CLI`): Claude Code (`claude`) and Codex (`codex`) — resolved the same way
(`desktop_clients.resolve_agent_cli`: this process's PATH, then the GUI-launch fallbacks), held to
the same gate (`check_program`: an absolute, normalised path whose file name IS that agent's
binary, an executable regular file). The run is a child process spawned with an ARGV — never a
shell string — so nothing the prompt contains is ever interpreted.

WHAT THE HEADLESS RUN MAY DO. Claude Code is started with:
  * `-p` and `--output-format stream-json` — non-interactive, machine-readable progress and usage;
  * `--setting-sources local` from an empty private working folder — the person's user and
    project settings are not read, so none of their hooks, plugins or MCP servers load (a memory
    plugin capturing the curation session would copy document text somewhere else). Measured:
    `--safe-mode` would also drop the `--mcp-config` server, so it is not used;
  * `--strict-mcp-config --mcp-config <file>` — exactly ONE MCP server: this engine, reached with
    the run's own short-lived credential (curator/tokens.py: writer role, MCP only, review
    decisions only, pinned to this memory);
  * `--tools ""` — no built-in tool at all (no shell, no file access, no web);
  * `--allowedTools` — only the CanonGraph read tools and `review_decide`;
  * `--permission-mode dontAsk`, `--no-session-persistence` — nothing waits for a person and no
    transcript is saved by the agent.
Codex is started with `codex exec --json --sandbox read-only` and the same single MCP server
(`-c mcp_servers.canongraph.url=…`, its bearer token read from an environment variable).

SIGNED IN. Claude Code: `claude auth status --json` → `loggedIn`. Codex: `codex login status`
exits 0. Both are asked with a short timeout and cached for a few minutes.
"""
from __future__ import annotations

import json
import os
import subprocess
import threading
import time
from typing import Any, Dict, List, Optional

AGENTS = {"claude-code": {"binary": "claude", "label": "Claude Code"},
          "codex": {"binary": "codex", "label": "Codex"}}
MCP_NAME = "canongraph"
# cg54: `tables` and `neighbors` are tools on the FULL surface (CG_MCP_TOOLS=full, or no
# JavaScript engine) and run_script bindings on the default lean one — `cg.tables(...)` /
# `cg.neighbors(...)` — so the curator may use either. run_script can only read (no write is a
# binding); allowing a tool the server does not register is harmless.
READ_TOOLS = ("review_batch", "search", "get_document", "describe_entity", "tables", "neighbors",
              "run_script")
WRITE_TOOLS = ("review_decide",)

_CACHE: Dict[str, Any] = {}
_LOCK = threading.Lock()
TTL = 300.0


def check_program(agent: str, program: Optional[str]) -> Optional[str]:
    """None when `program` may be launched as `agent`, else why not (the launch gate)."""
    spec = AGENTS.get(agent)
    if spec is None:
        return f"{agent!r} is not an agent this app knows how to start"
    if not program or "\0" in program:
        return f"{spec['label']} is not installed"
    if not os.path.isabs(program) or os.path.normpath(program) != program:
        return "the agent's location must be an absolute, normalised path"
    if os.path.basename(program) != spec["binary"]:
        return f"that is not the {spec['binary']} program"
    if not os.path.isfile(program) or not os.access(program, os.X_OK):
        return f"{spec['label']}'s program is not an executable file"
    return None


def _status_env(agent: str, program: str) -> Dict[str, str]:
    """cg304: the sign-in question was asked with the ENGINE's environment. An app opened from the Dock
    has a bare PATH (/usr/bin:/bin...), and Codex is a script that starts with `env node`: node was not
    found, the question exited 127, and a signed-in Codex was reported as "not signed in" - unless the
    app happened to be started from a terminal. The question now gets the same environment a run gets,
    with the program's own folder (and the folder it links to) first, where its interpreter sits."""
    env = child_env(agent)
    here = [os.path.dirname(program), os.path.dirname(os.path.realpath(program))]
    env["PATH"] = os.pathsep.join([d for d in dict.fromkeys(here) if d] + [env["PATH"]])
    return env


def _signed_in(agent: str, program: str) -> Dict[str, Any]:
    try:
        if agent == "claude-code":
            r = subprocess.run([program, "auth", "status", "--json"], capture_output=True,
                               text=True, timeout=15, stdin=subprocess.DEVNULL, env=_status_env(agent, program))
            try:
                body = json.loads(r.stdout or "{}")
            except ValueError:
                body = {}
            ok = bool(body.get("loggedIn"))
            return {"signed_in": ok,
                    "plan": body.get("subscriptionType") if ok else None,
                    "method": body.get("authMethod") if ok else None}
        r = subprocess.run([program, "login", "status"], capture_output=True, text=True,
                           timeout=15, stdin=subprocess.DEVNULL, env=_status_env(agent, program))
        return {"signed_in": r.returncode == 0}
    except (OSError, subprocess.SubprocessError) as exc:
        return {"signed_in": False, "error": f"{type(exc).__name__}"}


def detect(refresh: bool = False) -> Dict[str, Dict[str, Any]]:
    """{agent: {label, installed, path, signed_in, ready, why}} — `ready` when the agent can run a
    curation now. Never raises; cached for TTL seconds."""
    with _LOCK:
        hit = _CACHE.get("detect")
        if hit and not refresh and time.time() - hit[0] < TTL:
            return hit[1]
    from ..desktop_clients import resolve_agent_cli
    out: Dict[str, Dict[str, Any]] = {}
    for agent, spec in AGENTS.items():
        path = None
        try:
            path = resolve_agent_cli(spec["binary"])
        except Exception:  # noqa: BLE001
            path = None
        row: Dict[str, Any] = {"label": spec["label"], "installed": bool(path), "path": path}
        bad = check_program(agent, path) if path else f"{spec['label']} is not installed"
        if bad:
            row.update(signed_in=False, ready=False, why=bad)
        else:
            row.update(_signed_in(agent, path))
            row["ready"] = bool(row.get("signed_in"))
            if not row["ready"]:
                row["why"] = (f"{spec['label']} is installed but not signed in — run "
                              f"`{spec['binary']} {'auth login' if agent == 'claude-code' else 'login'}`"
                              " once in Terminal")
        out[agent] = row
    with _LOCK:
        _CACHE["detect"] = (time.time(), out)
    return out


_BEHIND: Dict[str, Any] = {}


def detect_for_display() -> Dict[str, Dict[str, Any]]:
    """cg159: `detect` for a status screen. Once there is an answer it is returned at once - when
    older than TTL, one background thread asks the agents again (`claude auth status` is a child
    process: seconds, far more under memory pressure, and it ran on the Reading settings poll every
    five minutes). With no answer yet it is detected here, as `detect` does. A launch still uses
    `detect` (exact)."""
    with _LOCK:
        hit = _CACHE.get("detect")
    if hit is None:
        return detect()
    if time.time() - hit[0] >= TTL:
        with _LOCK:
            th = _BEHIND.get("thread")
            if th is None or not th.is_alive():
                th = threading.Thread(target=lambda: detect(refresh=True), daemon=True,
                                      name="cg-agents-detect")
                _BEHIND["thread"] = th
                th.start()
    return hit[1]


def allowed_tools() -> List[str]:
    return [f"mcp__{MCP_NAME}__{t}" for t in READ_TOOLS + WRITE_TOOLS]


def mcp_config(url: str, token: str) -> Dict[str, Any]:
    """Claude Code's --mcp-config for one HTTP MCP server with a bearer token."""
    return {"mcpServers": {MCP_NAME: {"type": "http", "url": url,
                                      "headers": {"Authorization": f"Bearer {token}"}}}}


# Headless runs spend the owner's own plan, so Claude defaults to the smaller Sonnet; any other
# model (Opus included) is one Settings field away. Codex keeps its own default.
DEFAULT_MODELS: Dict[str, str] = {"claude-code": "sonnet"}


def effective_model(agent: str, model: Optional[str]) -> Optional[str]:
    """The model a run uses: the person's choice, else the agent's curation default."""
    return (model or "").strip() or DEFAULT_MODELS.get(agent) or None


def argv(agent: str, program: str, prompt: str, config_path: Optional[str] = None,
         url: Optional[str] = None, model: Optional[str] = None) -> List[str]:
    """The child's argv. The prompt is ONE element, whatever it contains."""
    bad = check_program(agent, program)
    if bad:
        raise ValueError(bad)
    if "\0" in prompt or not prompt.strip():
        raise ValueError("unusable prompt")
    if agent == "claude-code":
        if not config_path:
            raise ValueError("a Claude Code run needs its MCP config file")
        out = [program, "-p", "--output-format", "stream-json", "--verbose",
               "--setting-sources", "local", "--strict-mcp-config", "--mcp-config", config_path,
               "--tools", "", "--allowedTools", ",".join(allowed_tools()),
               "--permission-mode", "dontAsk", "--no-session-persistence"]
        if model:
            out += ["--model", model]
        return out + ["--", prompt]
    if not url:
        raise ValueError("a Codex run needs the MCP URL")
    out = [program, "exec", "--json", "--sandbox", "read-only", "--skip-git-repo-check",
           "-c", f'mcp_servers.{MCP_NAME}.url="{url}"',
           "-c", f'mcp_servers.{MCP_NAME}.bearer_token_env_var="CG_CURATOR_TOKEN"']
    if model:
        out += ["-m", model]
    return out + [prompt]


def child_env(agent: str, token: Optional[str] = None) -> Dict[str, str]:
    """A minimal environment for the child: enough to find its own config and credentials (HOME,
    the user, the locale, a temp dir, a PATH), nothing of the engine's (no CG_* variable, no
    token but the run's own, and that one only for Codex, which reads it from the environment)."""
    keep = ("HOME", "USER", "LOGNAME", "LANG", "LC_ALL", "LC_CTYPE", "TMPDIR", "SHELL", "TERM",
            "__CF_USER_TEXT_ENCODING", "SSH_AUTH_SOCK")
    env = {k: v for k, v in os.environ.items() if k in keep}
    env["PATH"] = os.pathsep.join(p for p in (
        os.path.expanduser("~/.local/bin"), "/opt/homebrew/bin", "/usr/local/bin", "/usr/bin",
        "/bin", "/usr/sbin", "/sbin") if p)
    env["CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC"] = "1"
    if agent == "codex" and token:
        env["CG_CURATOR_TOKEN"] = token
    return env


def json_call_argv(program: str, prompt: str, model: Optional[str] = None,
                   max_budget_usd: Optional[float] = None) -> List[str]:
    """The argv of a ONE-SHOT, no-MCP, no-tools Claude Code call that answers in text (B2, the table
    mapper). The same hardening as a curation run (own settings off, no tool of any kind, nothing
    persisted, nothing waits for a person) minus the MCP server: this call reads the prompt and
    writes JSON, and reaches nothing of the memory. `--output-format json` gives one result object
    on stdout. The prompt is ONE argv element."""
    bad = check_program("claude-code", program)
    if bad:
        raise ValueError(bad)
    if "\0" in prompt or not prompt.strip():
        raise ValueError("unusable prompt")
    out = [program, "-p", "--output-format", "json", "--setting-sources", "local",
           "--strict-mcp-config", "--tools", "", "--permission-mode", "dontAsk",
           "--no-session-persistence"]
    m = effective_model("claude-code", model)
    if m:
        out += ["--model", m]
    if max_budget_usd is not None:
        # calls2b: a hard dollar cap Claude Code enforces itself (call summaries)
        out += ["--max-budget-usd", f"{max(0.01, float(max_budget_usd)):.2f}"]
    return out + ["--", prompt]
