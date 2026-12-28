"""Setup-wizard detection engine (P0): ONE machine-readable report of everything setup cares
about, composed from the SAME helpers doctor renders — never a second doctor. Where a check
exists (readiness, format coverage, PATH/marker, capture health) this module calls the existing
function; only the three probes doctor lacks are new: installed-plugin version skew, per-client
wiring, and the embedder cache.

The report is the wire contract shared by `canongraph setup status --json`, the `setup_status`
MCP tool, and the /setup skill — plain JSON-serializable data, no prose, so every surface
renders the same facts and none can drift.

Setup STATE (`<canongraph_home>/setup/state.json`) is advisory, never load-bearing: profiles
and client configs remain the ground truth, and a deleted/corrupt state file just means "no
setup in progress". It exists so the flow survives the mandatory client restart mid-setup and
so the SessionStart hook can offer to resume.
"""
import json
import os
import re
import time
from typing import Dict, Optional

from ..profile import _atomic_write_json, canongraph_home

# ---- setup state ---------------------------------------------------------------------------

STATE_VERSION = 1


def _state_path() -> str:
    return os.path.join(canongraph_home(), "setup", "state.json")


def _now_iso() -> str:
    return time.strftime("%Y-%m-%dT%H:%M:%S%z")


def read_setup_state() -> Optional[Dict]:
    """The current setup state, or None when there is none. Corrupt/unreadable state is
    ADVISORY data gone bad — report None (no setup in progress) rather than crash a surface
    (the SessionStart hook, the report) that must never fail over a scratch file."""
    try:
        with open(_state_path(), encoding="utf-8") as f:
            state = json.load(f)
        return state if isinstance(state, dict) else None
    except (OSError, json.JSONDecodeError):
        return None


def _write_state(state: Dict) -> None:
    os.makedirs(os.path.dirname(_state_path()), exist_ok=True)
    _atomic_write_json(_state_path(), state, indent=2)


def begin_setup(profile: Optional[str] = None) -> Dict:
    """Mark a setup as in progress (the /setup skill calls this when it starts). Re-entrant
    over an INTERRUPTED flow: beginning again keeps the original started_at (and step
    progress), so a setup resumed after a client restart reads as one flow. A prior
    COMPLETE state is a finished story — beginning after it (wiring a new client months
    later) starts a fresh flow with a fresh started_at, not a resumed ancient one."""
    prior = read_setup_state()
    if prior and prior.get("phase") != "in-progress":
        prior = None
    now = _now_iso()
    state = {
        "version": STATE_VERSION,
        "phase": "in-progress",
        "profile": profile or (prior or {}).get("profile"),
        "started_at": (prior or {}).get("started_at") or now,
        "updated_at": now,
        "step": (prior or {}).get("step") or "detect",
        "steps_done": (prior or {}).get("steps_done") or [],
        "events": (prior or {}).get("events") or [],
    }
    for key in ("draft", "smoke"):
        if prior and prior.get(key) is not None:
            state[key] = prior[key]
    _write_state(state)
    return state


def update_setup_state(**fields) -> Dict:
    """Merge fields into the current state and stamp updated_at. The write path every action
    uses — one place, atomic.

    Starts a fresh flow (via begin_setup) when there is no state OR the existing state is
    already COMPLETE: mutating after completion means the user reopened the wizard to do
    something new (wire another client, add a memory), which is a new flow — not a resumed
    ancient one with a stale 'complete' phase and leftover draft/smoke."""
    state = read_setup_state()
    if state is None or state.get("phase") == "complete":
        state = begin_setup()
    state.update(fields)
    state["updated_at"] = _now_iso()
    _write_state(state)
    return state


_EVENT_CAP = 50


def append_setup_event(text: str, actor: str = "wizard") -> Dict:
    """Append one event to the feed the AI strip renders. Newest last, capped at the tail —
    the feed is a status line's data source, not an audit log (the event LOG is the audit)."""
    state = read_setup_state() or begin_setup()
    events = list(state.get("events") or [])
    events.append({"ts": _now_iso(), "actor": str(actor)[:40], "text": str(text)[:500]})
    return update_setup_state(events=events[-_EVENT_CAP:])


def complete_setup() -> Dict:
    """Mark setup complete (the /setup skill calls this after the smoke test). Completing
    with no prior state still records a complete state — 'setup finished' is true regardless
    of whether the begin marker survived.

    PRESERVES the prior state's fields (step, smoke, events, …) and only flips the phase:
    the Done surface reads `smoke.client_verified` to show whether the client-side write was
    proven, so wiping smoke on completion would make the Done card read 'unverified' even
    when it was just verified. A re-opened completed flow starts fresh anyway (begin_setup /
    update_setup_state reset a non-in-progress state), so keeping the fields here is safe."""
    prior = read_setup_state() or {}
    now = _now_iso()
    state = {
        **prior,
        "version": STATE_VERSION,
        "phase": "complete",
        "profile": prior.get("profile"),
        "started_at": prior.get("started_at") or now,
        "updated_at": now,
    }
    _write_state(state)
    return state


# ---- probes doctor lacks -------------------------------------------------------------------


def _manifest_version(path: str) -> Optional[str]:
    """plugin.json -> its version string, iff it is canongraph's manifest. None otherwise."""
    try:
        with open(path, encoding="utf-8") as f:
            manifest = json.load(f)
    except Exception:
        return None
    if isinstance(manifest, dict) and manifest.get("name") == "canongraph":
        version = manifest.get("version")
        return str(version) if version else None
    return None


def _version_sort_key(version: str):
    """Newest-first ordering for version-named cache dirs: numeric dotted prefixes compare
    numerically ('0.10.0' > '0.9.0'), anything unparseable sorts last. Deliberately tiny —
    not a SemVer implementation, just enough to pick the newest installed snapshot."""
    try:
        return (1, tuple(int(p) for p in version.split("+")[0].split(".")))
    except ValueError:
        return (0, ())


def _read_json_file(path: str):
    try:
        with open(path, encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return None


def installed_plugin_version() -> Optional[str]:
    """The version of the canongraph plugin AS CLAUDE CODE HAS IT INSTALLED AND ENABLED, or None.
    Precedence: $CLAUDE_PLUGIN_ROOT (authoritative when the client itself launched us), then
    Claude Code's own records: `~/.claude/plugins/installed_plugins.json` must list
    `canongraph@<marketplace>` AND `~/.claude/settings.json` `enabledPlugins` must have it true.
    Only then is the version read (record installPath, else the cache dir, else the record).

    The cache (`plugins/cache/<marketplace>/canongraph/<version>/`) alone never counts: Claude
    Code keeps it after `claude plugin uninstall`. None therefore means "not installed/enabled,
    or the records are absent/unreadable" — never a claim built from leftover files."""
    import glob

    root = os.environ.get("CLAUDE_PLUGIN_ROOT")
    if root:
        version = _manifest_version(os.path.join(root, ".claude-plugin", "plugin.json"))
        if version:
            return version

    claude_dir = os.path.join(os.path.expanduser("~"), ".claude")
    plugins_dir = os.path.join(claude_dir, "plugins")
    installed = _read_json_file(os.path.join(plugins_dir, "installed_plugins.json"))
    settings = _read_json_file(os.path.join(claude_dir, "settings.json"))
    if not isinstance(installed, dict) or not isinstance(settings, dict):
        return None
    records = installed.get("plugins")
    enabled = settings.get("enabledPlugins")
    if not isinstance(records, dict) or not isinstance(enabled, dict):
        return None

    best = None
    for key, entries in records.items():
        if not isinstance(key, str) or not key.startswith("canongraph@"):
            continue
        if enabled.get(key) is not True:
            continue
        marketplace = key.split("@", 1)[1]
        entries = entries if isinstance(entries, list) else [entries]
        versions = []
        for entry in entries:
            if not isinstance(entry, dict):
                continue
            v = None
            ip = entry.get("installPath")
            if isinstance(ip, str):
                v = _manifest_version(os.path.join(ip, ".claude-plugin", "plugin.json"))
            if not v and entry.get("version"):
                v = str(entry["version"])
            if v:
                versions.append(v)
        if not versions:
            for path in glob.glob(os.path.join(plugins_dir, "cache", marketplace, "canongraph",
                                               "*", ".claude-plugin", "plugin.json")):
                v = _manifest_version(path)
                if v:
                    versions.append(v)
        # Installed + enabled but version unreadable: still installed.
        cand = max(versions, key=_version_sort_key) if versions else "unknown"
        if best is None or _version_sort_key(cand) > _version_sort_key(best):
            best = cand
    return best


def _version_skew(binary_version: str, plugin_version: Optional[str]):
    """True/False when both sides are known; None (honest unknown) when either isn't.
    '0.0.0+unknown' is a checkout without package metadata — unknown, not older-than-all."""
    if not plugin_version or binary_version == "0.0.0+unknown":
        return None
    return plugin_version != binary_version


def _json_client_wiring(path: str) -> Dict:
    """Probe one JSON-config client (claude-desktop / cursor / the legacy ~/.claude.json):
    does the file exist, and does it carry a canongraph mcpServers entry?

    The probe NEVER raises — detection runs on exactly the broken machines setup exists for,
    so any file we can't interpret (corrupt JSON, non-UTF8 bytes, a valid-JSON config whose
    mcpServers isn't the shape we expect) reports wired=None: "we don't know", never a crash
    and never a guess. A present-but-malformed canongraph entry is wired=True with
    command=None — the registration exists; what it runs is unknowable."""
    entry = {"config_path": path, "exists": os.path.exists(path), "wired": False,
             "command": None}
    if not entry["exists"]:
        return entry
    try:
        with open(path, encoding="utf-8") as f:
            data = json.load(f)
        if not isinstance(data, dict):
            entry["wired"] = None
            return entry
        servers = data.get("mcpServers")
        if servers is None:
            return entry                       # no registrations at all: honestly not wired
        if not isinstance(servers, dict):
            entry["wired"] = None
            return entry
        if "canongraph" in servers:
            entry["wired"] = True
            server = servers["canongraph"]
            if isinstance(server, dict):
                command = server.get("command")
                entry["command"] = command if isinstance(command, str) else None
    except Exception:
        entry["wired"] = None
    return entry


# The three TOML spellings a wired Codex config can use, all valid to Codex. The bare-table
# header (with an optional trailing comment) is the ONLY form `config --client codex --write`
# edits; the dotted/inline forms are detected so the report never claims "not wired" about a
# hand-authored working config (and so the writer can refuse rather than duplicate the key).
CODEX_TABLE_HEADER_RE = re.compile(r"(?m)^[ \t]*\[mcp_servers\.canongraph\][ \t]*(?:#.*)?$")
CODEX_DOTTED_KEY_RE = re.compile(r"(?m)^[ \t]*mcp_servers\.canongraph[.\s]")
_MCP_SERVERS_HEADER_RE = re.compile(r"(?m)^[ \t]*\[mcp_servers\][ \t]*(?:#.*)?$")
_ANY_TABLE_HEADER_RE = re.compile(r"(?m)^[ \t]*\[")


def _codex_table_block(text: str):
    """(start, end) span of the bare [mcp_servers.canongraph] table — header line through the
    line before the next table header (or EOF) — or None. The span is what the writer may
    replace; the probe uses it to read `command` from OUR table only, never a neighbor's."""
    header = CODEX_TABLE_HEADER_RE.search(text)
    if not header:
        return None
    after = text[header.end():]
    next_header = _ANY_TABLE_HEADER_RE.search(after)
    end = header.end() + (next_header.start() if next_header else len(after))
    return header.start(), end


def _codex_inline_entry(text: str) -> bool:
    """True when a [mcp_servers] table carries a `canongraph = ...` key (inline-table form)."""
    header = _MCP_SERVERS_HEADER_RE.search(text)
    if not header:
        return False
    after = text[header.end():]
    next_header = _ANY_TABLE_HEADER_RE.search(after)
    block = after[:next_header.start()] if next_header else after
    return re.search(r"(?m)^[ \t]*canongraph[ \t]*=", block) is not None


def _codex_wiring(path: str) -> Dict:
    """Probe Codex's ~/.codex/config.toml. Detection is textual (Python 3.10 has no stdlib
    TOML parser) and recognizes all three spellings of a wired entry; `command` is read from
    the bare-table form only, bounded to OUR table's block. Never raises — anything
    unreadable reports wired=None (see _json_client_wiring)."""
    entry = {"config_path": path, "exists": os.path.exists(path), "wired": False,
             "command": None}
    if not entry["exists"]:
        return entry
    try:
        with open(path, encoding="utf-8") as f:
            text = f.read()
        block = _codex_table_block(text)
        if block is not None:
            entry["wired"] = True
            m = re.search(r'(?m)^[ \t]*command[ \t]*=[ \t]*"([^"]*)"',
                          text[block[0]:block[1]])
            entry["command"] = m.group(1) if m else None
        elif CODEX_DOTTED_KEY_RE.search(text) or _codex_inline_entry(text):
            entry["wired"] = True
    except Exception:
        entry["wired"] = None
    return entry


def client_wiring() -> Dict:
    """Per-client wiring probes for every client `canongraph config` can target, plus the
    legacy ~/.claude.json (a DUPLICATE registration when present — the Claude Code plugin
    already owns that client, and two registrations mean two servers)."""
    from ..cli import _client_config_path
    return {
        "claude-desktop": _json_client_wiring(_client_config_path("claude-desktop")),
        "cursor": _json_client_wiring(_client_config_path("cursor")),
        "codex": _codex_wiring(_client_config_path("codex")),
        "legacy-claude-json": _json_client_wiring(_client_config_path("claude-code")),
    }


def embedder_report() -> Dict:
    """Which embedder a first ingest/search will use, and whether its model is already
    cached (False => the first use pays a download — the 'it hung' stall setup exists to
    prevent). Only the pinned model2vec default has a cache probe; a CG_EMBEDDER override
    reports cached=None (unknown) rather than probing the wrong model."""
    from ..embed import MODEL2VEC_MODEL, pinned_model_is_cached
    selected = os.environ.get("CG_EMBEDDER")
    if not selected or selected == "model2vec":
        return {"provider": "model2vec", "model": MODEL2VEC_MODEL,
                "cached": pinned_model_is_cached()}
    return {"provider": selected, "model": None, "cached": None}


# ---- the report ----------------------------------------------------------------------------


def setup_report(resolved=None) -> Dict:
    """The setup detection report: everything the /setup skill
    needs to decide what to do next, as plain data.

    Composition over duplication: resolution, readiness, format coverage, PATH/marker and
    capture health come from the same functions doctor prints — this report and doctor can
    disagree only if one stops calling the shared helper. Read-only toward user configs and
    setup state; the readiness probe opens (and, for a fresh default profile, materializes)
    the profile's backend exactly as doctor does."""
    from .. import server as S
    from ..cli import INSTALL_COMMAND, _plugin_binary_status, _version
    from ..extract import extractor_status
    from ..profile import effective_capture_config, list_profiles, resolve_profile
    from .. import inbox

    if resolved is None:
        resolved = resolve_profile()
    binary_version = _version()

    st = extractor_status()
    formats = {
        "ready": sorted(e for e, i in st.items() if i["available"]),
        "missing": sorted(e for e, i in st.items() if not i["available"]),
        "install_hint": "update the CanonGraph app (it bundles every document reader)"
        if any(not i["available"] for i in st.values()) else None,
    }

    ok, checks = S._readiness_report(resolved=resolved)
    note = checks.pop("note", None)

    which, recorded = _plugin_binary_status()
    plugin_version = installed_plugin_version()
    plugin = {
        "on_path": which,
        "recorded_binary": recorded,
        "wired": bool(which),
        "installed_version": plugin_version,
        "skew": _version_skew(binary_version, plugin_version),
    }

    from ..cli import _profile_counts
    memories = []
    for name in list_profiles():
        counts = _profile_counts(name)
        memories.append({"name": name, **counts,
                         "default_write_target": name == resolved.name})

    capture = {
        "last": (inbox.read_ledger(resolved.root, n=1) or [None])[-1] if resolved.root else None,
        "pending_inbox": len(inbox.pending(resolved.root)) if resolved.root else 0,
        "config": effective_capture_config(resolved.root) if resolved.root else None,
    }

    if checks.get("graph") == "in-use":
        status = "IN-USE"
    else:
        status = "OK" if ok else "NOT-READY"

    return {
        "version": binary_version,
        "profile": {"name": resolved.name, "source": resolved.source,
                    "backend": resolved.backend, "topology_path": resolved.topology_path,
                    "data_dir": resolved.data_dir},
        "formats": formats,
        "readiness": {"ok": ok, "checks": checks, "note": note},
        "memories": memories,
        "plugin": plugin,
        "clients": client_wiring(),
        "embedder": embedder_report(),
        "capture": capture,
        "state": read_setup_state(),
        "status": status,
        "install_command": INSTALL_COMMAND,
    }
