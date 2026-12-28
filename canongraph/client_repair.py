"""Detect and repair how an AI app is wired to CanonGraph (Step 0 of the extensions design).

THE CORRECT FORM. An AI app's `canongraph` entry runs the app's own launcher
(`~/Library/Application Support/CanonGraph/bin/canongraph-mcp`) with the single argument `serve`.
No `--profile`: the server then follows whichever project is active in the CanonGraph app. An
entry that names a project (`serve --profile X`) keeps serving X after the person switches
projects, which is how Claude Desktop ended up on `OldProject` and Codex on `default`.

STATE per client, from `client_state()`:
    connected      the entry is the current form
    stale          an entry exists but is not the current form; `reason` says why
                   pinned_project    its arguments name one fixed project
                   missing_command   its command no longer exists on disk
                   old_command       it runs something other than the app's launcher
                   hand_edited       (Codex) written in a TOML spelling this code does not edit
                   unrecognised      the entry is not a command + arguments
    not_connected  no entry
    unknown        the config file exists but could not be read; nothing is claimed

Only the `canongraph` entry is ever read out of a config; nothing else in it is returned.

REPAIR (`repair_client`) edits ONLY the canongraph entry, in place, as text:
  * JSON (Claude Desktop, Cursor, Claude Code's file): the canongraph value is spliced into the
    original text, so every other key, server, ordering and byte of whitespace is unchanged.
  * TOML (Codex): only the `command` and `args` lines of `[mcp_servers.canongraph]` are replaced;
    other keys in that table (e.g. `startup_timeout_sec`), other tables and comments are untouched.
  * the result is re-parsed before anything is written, the previous file is copied to
    `<file>.bak-<timestamp>`, and the new file replaces the old atomically.
  * a file that does not parse is REFUSED: nothing is written and no backup is made.
"""
from __future__ import annotations

import json
import os
import re
import shutil
import time
from typing import Any, Dict, List, Optional, Tuple

try:  # Python 3.11+
    import tomllib
except ModuleNotFoundError:  # pragma: no cover
    tomllib = None

SERVE_ARGS = ["serve"]
_WS = re.compile(r"[ \t\r\n]*")


class RepairRefused(ValueError):
    """The file was left untouched; the message says why in plain words."""


# ── reading the canongraph entry ────────────────────────────────────────────────────────────


def read_entry(client: str, path: str) -> Tuple[str, Optional[Dict[str, Any]]]:
    """`(status, entry)`. status: "missing_file" | "unreadable" | "absent" | "present" |
    "hand_edited" (Codex only). entry is the canongraph command/args dict when present."""
    if not os.path.exists(path):
        return "missing_file", None
    try:
        raw = open(path, encoding="utf-8").read()
    except (OSError, UnicodeDecodeError):
        return "unreadable", None
    if client == "codex":
        return _read_codex(raw)
    if not raw.strip():
        return "absent", None
    try:
        data = json.loads(raw)
    except ValueError:
        return "unreadable", None
    if not isinstance(data, dict):
        return "unreadable", None
    servers = data.get("mcpServers")
    if servers is None:
        return "absent", None
    if not isinstance(servers, dict):
        return "unreadable", None
    if "canongraph" not in servers:
        return "absent", None
    e = servers["canongraph"]
    return "present", e if isinstance(e, dict) else {}


def _read_codex(raw: str) -> Tuple[str, Optional[Dict[str, Any]]]:
    from .wizard.engine import CODEX_DOTTED_KEY_RE, _codex_inline_entry, _codex_table_block
    if tomllib is not None:
        try:
            data = tomllib.loads(raw)
        except tomllib.TOMLDecodeError:
            return "unreadable", None
        e = (data.get("mcp_servers") or {}).get("canongraph")
        if e is None:
            return "absent", None
        if _codex_table_block(raw) is None:
            return "hand_edited", e if isinstance(e, dict) else {}
        return "present", e if isinstance(e, dict) else {}
    block = _codex_table_block(raw)  # pragma: no cover - 3.10 textual fallback
    if block is None:
        if CODEX_DOTTED_KEY_RE.search(raw) or _codex_inline_entry(raw):
            return "hand_edited", {}
        return "absent", None
    text = raw[block[0]:block[1]]
    cm = re.search(r'(?m)^[ \t]*command[ \t]*=[ \t]*"([^"]*)"', text)
    am = re.search(r"(?ms)^[ \t]*args[ \t]*=[ \t]*\[(.*?)\]", text)
    args = re.findall(r'"([^"]*)"', am.group(1)) if am else None
    return "present", {"command": cm.group(1) if cm else None, "args": args}


# ── classification ──────────────────────────────────────────────────────────────────────────


def current_command() -> Optional[str]:
    from .clients_rest import resolve_command
    return resolve_command()[0]


def _args_pinned(args: Any) -> bool:
    return isinstance(args, list) and any(
        isinstance(a, str) and (a in ("--profile", "-p") or a.startswith("--profile="))
        for a in args)


def classify(entry: Optional[Dict[str, Any]], want: Optional[str]) -> Tuple[str, Optional[str], List[str]]:
    """`(state, reason, reasons)` for one entry against the current command `want`."""
    if entry is None:
        return "not_connected", None, []
    command, args = entry.get("command"), entry.get("args")
    if not isinstance(command, str) or not command or (args is not None and not isinstance(args, list)):
        return "stale", "unrecognised", ["unrecognised"]
    reasons = []
    if _args_pinned(args):
        reasons.append("pinned_project")
    if not os.path.isfile(os.path.expanduser(command)):
        reasons.append("missing_command")
    elif want and os.path.abspath(os.path.expanduser(command)) != os.path.abspath(want):
        reasons.append("old_command")
    if not reasons and not (isinstance(args, list) and args[:1] == ["serve"]):
        reasons.append("unrecognised")
    if reasons:
        return "stale", reasons[0], reasons
    return "connected", None, []


def client_state(client: str, path: str, *, via_plugin: bool = False) -> Dict[str, Any]:
    """The three-plus-one state of one client. Never raises, never returns config contents beyond
    the canongraph entry's command."""
    if via_plugin:
        return {"state": "connected", "reason": None, "reasons": []}
    status, entry = read_entry(client, path)
    if status == "unreadable":
        return {"state": "unknown", "reason": "unreadable", "reasons": ["unreadable"]}
    if status == "hand_edited":
        return {"state": "stale", "reason": "hand_edited", "reasons": ["hand_edited"]}
    if status in ("missing_file", "absent"):
        return {"state": "not_connected", "reason": None, "reasons": []}
    state, reason, reasons = classify(entry, current_command())
    return {"state": state, "reason": reason, "reasons": reasons}


# ── JSON: splice the canongraph value into the original text ───────────────────────────────


def _skip_ws(raw: str, i: int) -> int:
    return _WS.match(raw, i).end()


def _members(raw: str, i: int):
    """Members of the JSON object whose `{` is at raw[i]: ([(key, key_start, val_start, val_end)],
    index of the closing brace)."""
    dec = json.JSONDecoder()
    assert raw[i] == "{"
    i = _skip_ws(raw, i + 1)
    out = []
    while raw[i] != "}":
        kstart = i
        key, i = dec.raw_decode(raw, i)
        i = _skip_ws(raw, i)
        if raw[i] != ":":
            raise ValueError("bad JSON")
        i = _skip_ws(raw, i + 1)
        vstart = i
        _v, i = dec.raw_decode(raw, i)
        out.append((key, kstart, vstart, i))
        i = _skip_ws(raw, i)
        if raw[i] == ",":
            i = _skip_ws(raw, i + 1)
    return out, i


def _line_indent(raw: str, pos: int) -> Optional[str]:
    ls = raw.rfind("\n", 0, pos) + 1
    seg = raw[ls:pos]
    return seg if seg.strip() == "" else None


def _render(entry: Dict[str, Any], indent: str, unit: str) -> str:
    """The entry as JSON, continuation lines indented to sit at `indent`."""
    if unit == "":
        return json.dumps(entry, ensure_ascii=False)
    body = json.dumps(entry, indent=unit, ensure_ascii=False)
    return body.replace("\n", "\n" + indent)


def _insert_member(raw: str, obj_start: int, name: str, entry: Dict[str, Any],
                   container_indent: str) -> str:
    """Add `"name": entry` as the last member of the object at obj_start (which has no `name`)."""
    members, close = _members(raw, obj_start)
    if not members:
        unit = "  "
        ind = container_indent + unit
        text = "{\n" + ind + json.dumps(name) + ": " + _render(entry, ind, unit) + "\n" + container_indent + "}"
        return raw[:obj_start] + text + raw[close + 1:]
    first_ind = _line_indent(raw, members[0][1])
    last_end = members[-1][3]
    if first_ind is None:                       # single-line object
        text = ", " + json.dumps(name) + ": " + _render(entry, "", "")
    else:
        unit = first_ind[len(container_indent):] if first_ind.startswith(container_indent) \
            and len(first_ind) > len(container_indent) else "  "
        text = ",\n" + first_ind + json.dumps(name) + ": " + _render(entry, first_ind, unit)
    return raw[:last_end] + text + raw[last_end:]


def splice_json(raw: str, entry: Dict[str, Any]) -> str:
    """Return `raw` with `mcpServers.canongraph` set to `entry`, every other byte unchanged."""
    if not raw.strip():
        return json.dumps({"mcpServers": {"canongraph": entry}}, indent=2, ensure_ascii=False) + "\n"
    top = _skip_ws(raw, 0)
    if raw[top] != "{":
        raise ValueError("not an object")
    members, _ = _members(raw, top)
    mcp = next((m for m in members if m[0] == "mcpServers"), None)
    if mcp is None:
        return _insert_top_level_mcp(raw, top, entry)
    if not raw[mcp[2]] == "{":
        raise ValueError("mcpServers is not an object")
    sub, _close = _members(raw, mcp[2])
    cg = next((m for m in sub if m[0] == "canongraph"), None)
    kind_ind = _line_indent(raw, mcp[1]) or ""
    if cg is not None:
        member_ind = _line_indent(raw, cg[1])
        if member_ind is None:
            return raw[:cg[2]] + _render(entry, "", "") + raw[cg[3]:]
        unit = member_ind[len(kind_ind):] or "  "
        return raw[:cg[2]] + _render(entry, member_ind, unit) + raw[cg[3]:]
    return _insert_member(raw, mcp[2], "canongraph", entry, kind_ind)


def _insert_top_level_mcp(raw: str, top: int, entry: Dict[str, Any]) -> str:
    members, close = _members(raw, top)
    if not members:
        return json.dumps({"mcpServers": {"canongraph": entry}}, indent=2, ensure_ascii=False) + "\n"
    first_ind = _line_indent(raw, members[0][1])
    last_end = members[-1][3]
    if first_ind is None:
        text = ', "mcpServers": ' + json.dumps({"canongraph": entry}, ensure_ascii=False)
    else:
        unit = first_ind or "  "
        text = (",\n" + first_ind + '"mcpServers": '
                + json.dumps({"canongraph": entry}, indent=unit, ensure_ascii=False).replace("\n", "\n" + first_ind))
    return raw[:last_end] + text + raw[last_end:]


# ── TOML: replace only `command` and `args` in [mcp_servers.canongraph] ────────────────────


def _array_end(text: str, i: int) -> int:
    """Index just past the `]` that closes the array whose `[` is at text[i] (strings and
    comments skipped)."""
    depth, n = 0, len(text)
    while i < n:
        c = text[i]
        if c in "\"'":
            q = c
            i += 1
            while i < n and text[i] != q:
                i += 2 if (q == '"' and text[i] == "\\") else 1
        elif c == "#":
            while i < n and text[i] != "\n":
                i += 1
            continue
        elif c == "[":
            depth += 1
        elif c == "]":
            depth -= 1
            if depth == 0:
                return i + 1
        i += 1
    raise ValueError("unterminated array")


def splice_toml(raw: str, command: str, args: List[str]) -> str:
    from .wizard.engine import CODEX_DOTTED_KEY_RE, _codex_inline_entry, _codex_table_block
    cmd_line = f"command = {json.dumps(command)}"
    args_line = "args = [" + ", ".join(json.dumps(a) for a in args) + "]"
    block = _codex_table_block(raw)
    if block is None:
        if CODEX_DOTTED_KEY_RE.search(raw) or _codex_inline_entry(raw):
            raise RepairRefused("Codex's settings describe CanonGraph in a hand-written form that "
                                "this app does not edit. Remove that entry, then connect again.")
        table = "[mcp_servers.canongraph]\n" + cmd_line + "\n" + args_line + "\n"
        if not raw:
            return table
        sep = "" if raw.endswith("\n\n") else ("\n" if raw.endswith("\n") else "\n\n")
        return raw + sep + table
    start, end = block
    header_end = raw.index("\n", start) + 1 if "\n" in raw[start:end] else end
    body = raw[header_end:end]
    m = re.search(r"(?m)^([ \t]*)command[ \t]*=.*$", body)
    if m:
        body = body[:m.start()] + m.group(1) + cmd_line + body[m.end():]
    else:
        body = cmd_line + "\n" + body
    a = re.search(r"(?m)^([ \t]*)args[ \t]*=[ \t]*\[", body)
    if a:
        e = _array_end(body, a.end() - 1)
        body = body[:a.start()] + a.group(1) + args_line + body[e:]
    else:
        body = body.replace(cmd_line + "\n", cmd_line + "\n" + args_line + "\n", 1)
    if not raw[start:end].endswith("\n") and header_end == end:
        body = "\n" + body
    return raw[:header_end] + body + raw[end:]


# ── the writer ──────────────────────────────────────────────────────────────────────────────


def _entry_for(client: str, command: str) -> Dict[str, Any]:
    e: Dict[str, Any] = {"command": command, "args": list(SERVE_ARGS)}
    return {"type": "stdio", **e} if client == "claude-code" else e


def repair_client(client: str, path: str, command: str, now: Optional[float] = None) -> Dict[str, Any]:
    """Write the current-form canongraph entry into `path` (client is a cli client name:
    claude-desktop | cursor | codex | claude-code). Returns
    `{"written": bool, "created": bool, "backup": path|None}`; raises RepairRefused with plain
    words and writes NOTHING (no backup) when the file cannot be read or edited safely."""
    entry = _entry_for(client, command)
    want_args = list(SERVE_ARGS)
    existed = os.path.exists(path)
    raw = ""
    if existed:
        try:
            raw = open(path, encoding="utf-8").read()
        except (OSError, UnicodeDecodeError) as e:
            raise RepairRefused(f"could not read the settings file ({type(e).__name__}); nothing changed")
    if client == "codex":
        if tomllib is not None and raw.strip():
            try:
                tomllib.loads(raw)
            except tomllib.TOMLDecodeError:
                raise RepairRefused("the settings file is not valid TOML; nothing was changed. "
                                    "Fix or remove it, then connect again.")
        new = splice_toml(raw, entry["command"], want_args)
        if tomllib is not None:
            try:
                tomllib.loads(new)
            except tomllib.TOMLDecodeError:
                raise RepairRefused("the edited settings would not be valid TOML; nothing was changed")
    else:
        if raw.strip():
            try:
                data = json.loads(raw)
            except ValueError:
                raise RepairRefused("the settings file is not valid JSON; nothing was changed. "
                                    "Fix or remove it, then connect again.")
            if not isinstance(data, dict) or (data.get("mcpServers") is not None
                                              and not isinstance(data.get("mcpServers"), dict)):
                raise RepairRefused("the settings file has an unexpected shape; nothing was changed")
        try:
            new = splice_json(raw, entry)
            check = json.loads(new)
        except (ValueError, AssertionError, IndexError, KeyError):
            raise RepairRefused("could not edit the settings file safely; nothing was changed")
        if check["mcpServers"]["canongraph"] != entry:
            raise RepairRefused("could not edit the settings file safely; nothing was changed")
    if new == raw and existed:
        return {"written": False, "created": False, "backup": None}
    backup = None
    if existed:
        stamp = time.strftime("%Y%m%d-%H%M%S", time.localtime(now))
        backup = f"{path}.bak-{stamp}"
        n = 1
        while os.path.exists(backup):
            n += 1
            backup = f"{path}.bak-{stamp}-{n}"
        shutil.copy2(path, backup)
    else:
        os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
    from .private_fs import unique_tmp as _utmp
    tmp = _utmp(path)
    with open(tmp, "w", encoding="utf-8") as f:
        f.write(new)
    if existed:
        shutil.copystat(path, tmp)
    os.replace(tmp, path)
    return {"written": True, "created": not existed, "backup": backup}
