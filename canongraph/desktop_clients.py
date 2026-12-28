"""Real MCP client detection for the desktop app's "Connected" rail (spec §6 / Task 10), plus
the AGENT roster the "build the graph from this document" handoff offers as launch targets.

Two DIFFERENT facts about an agent, and conflating them is what made this rail lie:

  * **wired** — this client has a `canongraph` MCP entry in its own config file. That is what
    `detect_clients()` has always answered, via `canongraph.wizard.engine.client_wiring()` —
    the SAME probe `canongraph doctor` / the setup wizard's report already use (which in turn
    resolves paths via `canongraph.cli._client_config_path` and parses each client's config the
    same way `cmd_config`/`_write_client_config` do) — so the rail can never disagree with the
    CLI about what "wired" means, and this module carries no duplicate path-guessing or
    config-parsing logic of its own.
  * **launchable** — a CLI exists on disk that we can start WITH A PROMPT, so the app can hand
    a document off to an agent instead of only telling the user to go do it themselves. Wired
    does not imply launchable (Claude Desktop is a GUI app: it can be wired and still has no
    prompt-taking CLI), and launchable does not imply wired (the binary can be installed while
    canongraph is not registered with it).

`detect_agents()` returns both, per agent, so the UI can say the true thing in each of the four
combinations instead of guessing. ONLY agents with a real prompt-taking CLI are listed as launch
targets:

    claude  ->  `claude [options] [prompt]`   (Claude Code)
    codex   ->  `codex [OPTIONS] [PROMPT]`    (Codex CLI)

Claude Desktop and Cursor deliberately have NO entry in `_AGENT_CLI`: neither ships a CLI that
takes a prompt, so neither can ever report `launchable: true` here. This app has shipped a false
affordance three times; an agent gets into `_AGENT_CLI` only when someone has verified that its
binary accepts a prompt argument.

CLAUDE CODE (the fix): Claude Code registers canongraph in `~/.claude.json`, which
`client_wiring()` probes under the key `legacy-claude-json`. That key was EXCLUDED from the rail
as "an internal duplicate-registration probe" — with the result that the rail reported "Claude
Desktop: not wired" while silently omitting the one agent that actually was wired. The probe is
the right one (it resolves `_client_config_path("claude-code")`); only its exclusion was wrong.
It is surfaced here as "Claude Code" and the key's legacy name is mapped, not duplicated.

Honesty is the whole point of this module. `client_wiring()`'s probes are three-state per
client (wired True / False / None-for-"we could not tell" — a corrupt file, non-UTF8 bytes, an
unexpected shape) and NEVER raise. The rail only has a two-state pip (ok / idle), so this
collapses that third state into "not wired": a missing config, an unreadable one, and a
malformed one all read as `wired: False` here — never a guess, never surfaced as connected.
`launchable` is resolved with the same discipline: any failure to resolve a binary is
`launchable: False` with `cli_path: None`, never a path we have not confirmed is an executable
file.

This module reads config files the wizard/CLI already read for the same purpose. It returns
only whether a canongraph entry is present, the config path, and a resolved binary path — never
the file's other contents, never a token or credential. No connector (GitHub, Drive, ...)
belongs here: CanonGraph has no connector framework, so there is nothing genuine to detect for
one — that is the desktop UI's job to render as visibly inert, not this module's job to fake.
"""

import os
import plistlib
import shutil
from typing import Dict, List, Optional

# (agent id, human label, the `client_wiring()` probe key that answers "wired?" for it), in
# display order. Claude Code leads because it is the client CanonGraph's own plugin wires.
# `legacy-claude-json` is `client_wiring()`'s name for the ~/.claude.json probe — see the module
# docstring for why the name is legacy and the probe is not.
_RAIL_CLIENTS = [
    ("claude-code", "Claude Code", "legacy-claude-json"),
    ("claude-desktop", "Claude Desktop", "claude-desktop"),
    ("cursor", "Cursor", "cursor"),
    ("codex", "Codex", "codex"),
]

# agent id -> the binary name that accepts a PROMPT argument. An agent absent from this map can
# never report launchable=true. Verified command shapes: `claude [options] [prompt]` and
# `codex [OPTIONS] [PROMPT]`. Do NOT add an entry without checking the binary really takes a
# prompt — an entry here is what puts a "Send to <agent>" button in front of a user.
_AGENT_CLI = {
    "claude-code": "claude",
    "codex": "codex",
}

# Where to look for those binaries BEYOND this process's PATH.
#
# This is the same caveat `server._write_canongraph_bin_marker` documents for canongraph's own
# binary: a GUI-launched app does NOT inherit your shell's PATH. A Tauri/macOS-bundle launch
# starts with roughly `/usr/bin:/bin:/usr/sbin:/sbin`, so a bare `shutil.which("claude")` in the
# desktop sidecar returns None for a `claude` that is sitting right there in `~/.local/bin` —
# and the app would report "not launchable" about an agent the user runs every day. That is the
# same silent no-op the bin marker exists to prevent, arriving through a different door.
#
# These are the standard user/package install prefixes, checked AFTER the process PATH so an
# explicit PATH entry always wins. Existence and executability are still verified per candidate;
# nothing here is assumed to be present.
_EXTRA_BIN_DIRS = (
    "~/.local/bin",        # uv tool / pipx / npm --prefix ~/.local (where `claude` installs)
    "~/bin",
    "~/.bun/bin",
    "~/.cargo/bin",
    "~/.npm-global/bin",
    "/opt/homebrew/bin",   # Homebrew on Apple silicon (where `codex` installs)
    "/usr/local/bin",      # Homebrew on Intel / manual installs
    "/opt/local/bin",      # MacPorts
    "/usr/bin",
)


# DESKTOP APPS THAT CAN BE OPENED WITH A PROMPT (`openable`) — a THIRD fact, distinct from both
# `wired` and `launchable`. `launchable` means a terminal CLI that takes a prompt argument;
# `openable` means the desktop APP is installed and registers a URL scheme the shell can hand a
# prompt to (`claude://claude.ai/new?q=...`, `codex://threads/new?prompt=...`, built in
# desktop/src-tauri/src/desktop_open.rs). It is True ONLY when the app bundle was found on disk:
# never assumed from a config file, never from the app's name.
#
#   * Claude Desktop is `Claude.app`.
#   * Codex Desktop is NOT found by name. It ships inside a bundle named for another product, so
#     it is found by its Info.plist `CFBundleIdentifier` (`com.openai.codex`), read with plistlib.
#     An unreadable or malformed plist is "not that app", never an error.
#
# The Codex desktop app and the Codex CLI read the same `~/.codex/config.toml`, so the
# `codex-desktop` row's `wired` is the `codex` probe: one registration, two ways in.
_APP_DIRS = ("/Applications", "~/Applications")
_CLAUDE_DESKTOP_BUNDLE = "Claude.app"
_CODEX_DESKTOP_BUNDLE_ID = "com.openai.codex"


def _bundle_identifier(app_path: str) -> Optional[str]:
    try:
        with open(os.path.join(app_path, "Contents", "Info.plist"), "rb") as fh:
            data = plistlib.load(fh)
    except Exception:  # noqa: BLE001 - missing, unreadable or malformed: not that app
        return None
    ident = data.get("CFBundleIdentifier") if isinstance(data, dict) else None
    return ident if isinstance(ident, str) else None


def find_app_bundle(*, name: Optional[str] = None, bundle_id: Optional[str] = None) -> Optional[str]:
    """Absolute path of an installed `.app` directory, matched by file `name` or by Info.plist
    `bundle_id`, searched in `_APP_DIRS`; None when none is on disk. Never raises."""
    for raw in _APP_DIRS:
        base = os.path.expanduser(raw)
        try:
            if name:
                candidate = os.path.join(base, name)
                if os.path.isdir(candidate):
                    return candidate
                continue
            for entry in sorted(os.listdir(base)):
                candidate = os.path.join(base, entry)
                if entry.endswith(".app") and os.path.isdir(candidate) \
                        and _bundle_identifier(candidate) == bundle_id:
                    return candidate
        except OSError:
            continue
    return None


def _desktop_app_present(agent_id: str) -> bool:
    if agent_id == "claude-desktop":
        return find_app_bundle(name=_CLAUDE_DESKTOP_BUNDLE) is not None
    if agent_id == "codex-desktop":
        return find_app_bundle(bundle_id=_CODEX_DESKTOP_BUNDLE_ID) is not None
    return False


def resolve_agent_cli(binary: str) -> Optional[str]:
    """Absolute path to `binary` if it exists as an EXECUTABLE FILE, else None.

    This process's PATH is asked FIRST, through `shutil.which` — the same question, asked the
    same way, that `cli._doctor_binary_check`, `server._write_canongraph_bin_marker` and
    `wizard.actions` already ask about canongraph's own binary. Only when that comes back empty
    do the `_EXTRA_BIN_DIRS` prefixes get checked, so an explicit PATH entry always wins and the
    fallback is exactly the GUI-launch case it exists for.

    Deliberately NOT `os.path.realpath`-ed, which is where this differs from
    `_write_canongraph_bin_marker`. `~/.local/bin/claude` is a symlink into a VERSIONED directory
    (`~/.local/share/claude/versions/2.1.235`); recording the realpath would bake today's version
    number into a launch command that must keep working after the next auto-update. The marker
    wants the resolved identity of a binary; a launch target wants the stable name. Both are
    absolute paths — that is the part that matters for a process with no useful PATH.

    Never raises: a permission error while stat-ing a candidate just means that candidate is not
    the answer."""
    if not binary:
        return None
    found = shutil.which(binary)
    if found:
        return os.path.abspath(found)
    for raw in _EXTRA_BIN_DIRS:
        candidate = os.path.join(os.path.expanduser(raw), binary)
        try:
            # Same two conditions shutil.which applies, so a binary found through the fallback is
            # held to exactly the standard one found on PATH is: a real file (never a directory
            # that happens to share the name) and actually executable.
            if os.path.isfile(candidate) and os.access(candidate, os.X_OK):
                return os.path.abspath(candidate)
        except OSError:
            continue
    return None


# The Codex desktop app: roster-only (the rail is unchanged), wired through the Codex config.
_CODEX_DESKTOP = ("codex-desktop", "Codex Desktop", "codex")


def detect_clients() -> List[Dict]:
    """One row per MCP client the rail shows: `{"client": <label>, "wired": bool, "path": str}`.

    `wired` is True ONLY when `wizard.engine.client_wiring()` found an actual canongraph MCP
    entry in that client's config. A missing file, an unreadable file, or a malformed one all
    collapse to False — never surfaced as connected, and this never raises.

    The row SHAPE is deliberately unchanged by the Claude Code fix — the rail gains a row, not a
    key. `id` lives on `detect_agents()` rows, which is where anything needs to address an agent
    programmatically; adding it here too would only break the existing shape contract
    (tests/test_rest_desktop_routes.py pins `set(row.keys())`) for no caller's benefit."""
    from .wizard.engine import client_wiring

    wiring = client_wiring()
    return [
        {
            "client": label,
            "wired": wiring[probe_key]["wired"] is True,
            "path": wiring[probe_key]["config_path"],
        }
        for _agent_id, label, probe_key in _RAIL_CLIENTS
    ]


def detect_agents() -> List[Dict]:
    """One row per agent for the "build the graph from this document" handoff:
    `{"id", "name", "wired", "launchable", "openable", "cli_path", "config_path"}`.

    `openable` (see `_APP_DIRS`) is True only for Claude Desktop / Codex Desktop whose app bundle
    is on disk; it is a different fact from `launchable` and never implies it.

    `wired` and `launchable` are INDEPENDENT (see the module docstring) and both are booleans —
    never None, never a guess. `cli_path` is an absolute path when `launchable` is True and
    None otherwise; an agent with no prompt-taking CLI (Claude Desktop, Cursor) reports
    `launchable: False` unconditionally, because there is nothing on this machine that could
    accept the handoff for it.

    An agent is a usable launch target only when BOTH are true: launchable says the app can
    start it, wired says the agent it starts will actually be able to see this memory."""
    from .wizard.engine import client_wiring

    wiring = client_wiring()
    agents = []
    roster = list(_RAIL_CLIENTS) + [_CODEX_DESKTOP]
    for agent_id, label, probe_key in roster:
        binary = _AGENT_CLI.get(agent_id)
        cli_path = resolve_agent_cli(binary) if binary else None
        agents.append({
            "id": agent_id,
            "name": label,
            "wired": wiring[probe_key]["wired"] is True,
            "launchable": cli_path is not None,
            "openable": _desktop_app_present(agent_id),
            "cli_path": cli_path,
            "config_path": wiring[probe_key]["config_path"],
        })
    return agents
