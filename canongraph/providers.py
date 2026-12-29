"""One interface for the engine's OWN model reading: which program reads the text, and who that is.

Reading, the Overview's questions, written call summaries, linking and the table mapper all take a
plain `caller(prompt, model, budget) -> (text, meta)`, and every answer is checked against the
document whatever wrote it. This module is what stands behind that caller:

    claude-code  Claude Code, headless (the code that was always here, moved: same argv)
    codex        the Codex command-line tool, non-interactive (`codex exec`)
    local        the model the app runs on loopback (llm.py): nothing leaves the Mac
    command      a program the person configured in Settings: prompt on stdin, reply on stdout

A provider has an `id`, a `label` (what the person reads), a `receiver` (who gets the text, for the
disclosure), `detect()` -> {ready, why} (cached: never a child process per poll), `tiers` (which of
its models stands for "fast" and "strong": the settings keep speaking in tiers, and the old model
names `haiku` / `sonnet` / `opus` map onto them), `max_chars()` (how large one prompt may be) and
`call(prompt, model, budget, timeout, prefix)` -> (text, meta). `meta` is what the provider
reports about the call (tokens, cost) or else the characters; never any text.

LOCAL-FIRST. No provider is on by default. Which one a project uses is the person's choice, made
in Settings and recorded as a consent event naming the provider and its receiver
(reading.change_settings); nothing in this module decides that, and nothing here is reachable from
an MCP verb. The `command` provider is the dangerous one: its program is a Mac-wide setting that
only `set_command` writes, and `set_command` is called from ONE admin-gated route
(reading.routes -> /v1/reading/command), never from a project file, an import or an AI app.
The command is run with an ARGV (never a shell string), a minimal environment (no CG_* variable,
so no engine token), a private temporary working folder and a timeout.
"""
from __future__ import annotations

import json
import logging
import os
import re
import shutil
import signal
import stat
import subprocess
import tempfile
import threading
import time
import unicodedata
from contextlib import contextmanager
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Tuple

_log = logging.getLogger("canongraph")

IDS = ("claude-code", "codex", "local", "command")
DEFAULT_ID = "claude-code"
_LEGACY = {"claude": "claude-code"}          # the value older builds wrote for "Claude Code"

# the prompt size one provider may be handed, in characters (about a quarter of the tokens)
CLAUDE_MAX_CHARS = 480_000                   # WHOLE_MAX_TOKENS (120k tokens) x 4: as before
CODEX_MAX_CHARS = 400_000
COMMAND_MAX_CHARS = 120_000                  # a program we know nothing about: the old per-piece size
LOCAL_CTX_DEFAULT = 8192                     # llm_server.rs DEFAULT_CTX: the shell starts it with this
LOCAL_REPLY_TOKENS = 2500                    # what is left for the answer in the same context
LOCAL_CHARS_PER_TOKEN = 3                    # conservative: ids, numbers and tables tokenise densely
ARG_MAX_CHARS = 150_000                      # a Claude Code prompt longer than this goes on stdin
CHILD_OUTPUT_MAX = 2_000_000                 # cg247: the most of a child's reply that is read back
COMMAND_FILE_MAX = 8_000_000                 # the largest file the command may write (its reply too)


def canonical(engine: Any) -> Optional[str]:
    """The provider id a stored `engine` value means, or None for "off" and anything unknown."""
    if not isinstance(engine, str):
        return None
    e = _LEGACY.get(engine, engine)
    return e if e in IDS else None


def stored_form(pid: str) -> str:
    """How an id is written to a settings file: Claude Code keeps the old word, so a file stays
    readable by an older build (which reads any other value as off, the safe way round)."""
    return "claude" if pid == "claude-code" else pid


def tier_of(model: Optional[str]) -> str:
    """The tier a model name stands for: haiku (and "fast") are fast; everything else is strong."""
    m = (model or "").strip().lower()
    return "fast" if m == "fast" or "haiku" in m else "strong"


# ── the tolerant "one JSON object" reader (all five call sites) ───────────────────────────────

def _balanced(text: str, start: int) -> Optional[int]:
    """The index just past the object that opens at `start` (a `{`), string- and escape-aware;
    None when it is never closed (a reply cut short)."""
    depth, in_str, esc = 0, False, False
    for i in range(start, len(text)):
        c = text[i]
        if in_str:
            if esc:
                esc = False
            elif c == "\\":
                esc = True
            elif c == '"':
                in_str = False
            continue
        if c == '"':
            in_str = True
        elif c == "{":
            depth += 1
        elif c == "}":
            depth -= 1
            if depth == 0:
                return i + 1
    return None


JSON_REPLY_MAX = 1_000_000                   # a longer reply is not read as an answer
_FENCE = re.compile(r"```[A-Za-z]*[ \t]*\n(.*?)\n?```", re.DOTALL)


def _top_objects(t: str) -> Optional[List[Dict[str, Any]]]:
    """The top-level JSON objects in `t`, in order; None when an object is opened and never closed
    (a reply cut short: whatever came before it may be an example, never the answer). A balanced
    span that is not JSON (prose such as "{like this}") is skipped whole."""
    out: List[Dict[str, Any]] = []
    i = 0
    while True:
        i = t.find("{", i)
        if i < 0:
            return out
        j = _balanced(t, i)
        if j is None:
            return None
        try:
            obj = json.loads(t[i:j])
        except ValueError:
            obj = None
        if isinstance(obj, dict):
            out.append(obj)
        i = j


def extract_json_object(text: Any) -> Optional[Dict[str, Any]]:
    """The ONE JSON object in a model's reply, or None (a failed call, never a guess). Tolerates a
    sentence before or after and braces inside strings. A reply in a code fence is read from the
    fence alone (prose after it may hold braces). cg247: TWO or more objects (an echo of the
    prompt's example before the answer, an answer and a correction) are ambiguous: None, not the
    largest; so is a reply cut short after a complete object, and a reply over JSON_REPLY_MAX."""
    if not isinstance(text, str) or not text.strip() or len(text) > JSON_REPLY_MAX:
        return None
    t = text.strip()
    try:
        whole = json.loads(t)
        return whole if isinstance(whole, dict) else None
    except ValueError:
        pass
    fenced = [f for f in _FENCE.findall(t) if "{" in f]
    if fenced:
        objs: List[Dict[str, Any]] = []
        for f in fenced:
            got = _top_objects(f)
            if got is None:
                return None
            objs.extend(got)
        return objs[0] if len(objs) == 1 else None
    objs2 = _top_objects(t)
    return objs2[0] if objs2 is not None and len(objs2) == 1 else None


# ── which provider this thread's calls go to ──────────────────────────────────────────────────

_CTX = threading.local()


@contextmanager
def using(provider_id: Optional[str]):
    """Calls made on this thread inside the block go to `provider_id` (None: no change)."""
    prev = getattr(_CTX, "pid", None)
    if provider_id:
        _CTX.pid = provider_id
    try:
        yield
    finally:
        _CTX.pid = prev


def current_id() -> str:
    return getattr(_CTX, "pid", None) or DEFAULT_ID


def bind(fn: Callable, provider_id: Optional[str]) -> Callable:
    """`fn` wrapped so that it runs with `provider_id` as the provider (a worker thread does not
    inherit the thread that chose it)."""
    def bound(*a, **kw):
        with using(provider_id):
            return fn(*a, **kw)
    return bound


# ── a child process, run the same way for every program ───────────────────────────────────────

class ProviderChanged(Exception):
    """cg247: the provider a call was bound to is no longer the one the person agreed to."""


def _failed(msg: str) -> Exception:
    from .tabular import model_map
    return model_map.ModelFailed(msg)


def _run_child(argv: List[str], prompt: str, env: Dict[str, str], cwd: str, timeout: float,
               who: str, max_file_bytes: Optional[int] = None) -> Tuple[str, str, int]:
    """Run `argv` (never through a shell) with `prompt` on stdin; (stdout, stderr, returncode).
    The child has its own process group, killed as a group on timeout, when it has answered (cg247:
    nothing it started in the background outlives the call) and at exit (the same registry the
    Claude Code path uses). Its output goes to files in `cwd`, not pipes, so a descendant that keeps
    a pipe open cannot hold the call past its timeout; at most CHILD_OUTPUT_MAX characters of each
    are read back. `max_file_bytes` caps the size of any file the child writes (RLIMIT_FSIZE): for
    the command, whose output size is the program's to choose."""
    from .tabular import model_map
    proc = None
    out_path, err_path = os.path.join(cwd, ".stdout"), os.path.join(cwd, ".stderr")

    def _limit():                                        # runs in the child, before exec
        if max_file_bytes:
            import resource
            resource.setrlimit(resource.RLIMIT_FSIZE, (max_file_bytes, max_file_bytes))

    try:
        with open(out_path, "wb") as fo, open(err_path, "wb") as fe:
            proc = subprocess.Popen(argv, cwd=cwd, env=env, stdin=subprocess.PIPE, stdout=fo, stderr=fe,
                                    start_new_session=True, preexec_fn=_limit if max_file_bytes else None)
        with model_map._LOCK:
            model_map._CHILDREN.add(proc.pid)
        try:
            try:
                proc.communicate(prompt.encode("utf-8"), timeout=timeout)
            except subprocess.TimeoutExpired as exc:
                model_map._kill_group(proc.pid)
                proc.wait()
                raise _failed(f"{who} did not answer in {int(timeout)}s") from exc
        finally:
            model_map._kill_group(proc.pid)              # whatever it left running in its group
    except (OSError, subprocess.SubprocessError) as exc:
        raise _failed(f"{who} could not be started: {type(exc).__name__}") from exc
    finally:
        if proc is not None:
            with model_map._LOCK:
                model_map._CHILDREN.discard(proc.pid)

    def _read(p: str) -> str:
        try:
            with open(p, "rb") as fh:
                return fh.read(CHILD_OUTPUT_MAX).decode("utf-8", errors="replace")
        except OSError:
            return ""
    return _read(out_path), _read(err_path), proc.returncode


def _private_tmp(prefix: str) -> str:
    tmp = tempfile.mkdtemp(prefix=prefix)
    os.chmod(tmp, 0o700)
    return tmp


def _meta(prompt: str, text: str, **extra: Any) -> Dict[str, Any]:
    out: Dict[str, Any] = {"cost_usd": 0.0, "chars_in": len(prompt), "chars_out": len(text)}
    out.update(extra)
    return out


# ── the providers ─────────────────────────────────────────────────────────────────────────────

class Provider:
    id = ""
    label = ""
    receiver = ""
    off_mac = True                      # does the text leave this Mac through it?
    tiers: Dict[str, Optional[str]] = {}

    def detect(self) -> Dict[str, Any]:             # pragma: no cover - interface
        raise NotImplementedError

    def max_chars(self) -> int:                      # pragma: no cover - interface
        raise NotImplementedError

    def call(self, prompt: str, model: Optional[str], budget: float, timeout: float,
             prefix: str = "cg-read-") -> Tuple[str, Dict[str, Any]]:   # pragma: no cover
        raise NotImplementedError

    def model_for(self, model: Optional[str]) -> Optional[str]:
        """The provider's own model name for a setting's value (a tier or an old Claude name)."""
        return self.tiers.get(tier_of(model))

    def disclosure(self, feature: str) -> str:
        return disclosure_text(self, feature)

    def describe(self) -> Dict[str, Any]:
        d = self.detect()
        return {"id": self.id, "label": self.label, "receiver": self.receiver,
                "off_mac": self.off_mac, "ready": bool(d.get("ready")), "state": d.get("state"),
                "why": d.get("why"), "max_chars": self.max_chars()}


class ClaudeCode(Provider):
    id = "claude-code"
    label = "Claude Code"
    receiver = "Anthropic, through your own Claude Code"
    tiers = {"fast": "haiku", "strong": "sonnet"}

    def detect(self) -> Dict[str, Any]:
        from .curator import agents
        row = agents.detect_for_display().get("claude-code") or {}
        if row.get("ready"):
            return {"ready": True, "state": "ready", "why": None}
        installed = bool(row.get("installed"))
        return {"ready": False, "state": "not_signed_in" if installed else "not_installed",
                "why": row.get("why") or "Claude Code is not installed"}

    def max_chars(self) -> int:
        return CLAUDE_MAX_CHARS

    def model_for(self, model: Optional[str]) -> Optional[str]:
        m = (model or "").strip()
        return self.tiers.get(m) if m in ("fast", "strong") else (m or self.tiers["strong"])

    def call(self, prompt, model, budget, timeout, prefix="cg-read-"):
        """Claude Code headless (no tools, no MCP, nothing persisted). Long prompts go on stdin,
        because a whole memory can pass the size macOS allows for one argument. This is the code
        that was `reading._call_claude`, unchanged."""
        from .curator import agents
        from .tabular import model_map
        model = self.model_for(model)
        if len(prompt) <= ARG_MAX_CHARS:
            return model_map.claude_result(prompt, model, timeout=timeout, prefix=prefix,
                                           max_budget_usd=budget)
        program = model_map._claude_program()
        if not program:
            raise model_map.ModelFailed("Claude Code is not installed or not signed in")
        argv = agents.json_call_argv(program, "Follow the instructions in the input above, exactly.",
                                     model, budget)
        tmp = tempfile.mkdtemp(prefix=prefix)
        try:
            os.chmod(tmp, 0o700)
            proc = subprocess.run(argv, cwd=tmp, env=agents.child_env("claude-code"), input=prompt,
                                  capture_output=True, text=True, timeout=timeout)
        except subprocess.TimeoutExpired as exc:
            raise model_map.ModelFailed(f"Claude did not answer in {int(timeout)}s") from exc
        finally:
            shutil.rmtree(tmp, ignore_errors=True)
        try:
            body = json.loads(proc.stdout or "{}")
        except ValueError:
            raise model_map.ModelFailed("Claude's reply was not JSON") from None
        if not isinstance(body, dict) or body.get("is_error") or not isinstance(body.get("result"), str):
            raise model_map.ModelFailed("Claude returned an error"
                                        + (f" ({str(body.get('subtype'))[:40]})" if isinstance(body, dict) else ""))
        u = body.get("usage") if isinstance(body.get("usage"), dict) else {}
        usage: Dict[str, Any] = {k: int(u.get(k) or 0) for k in model_map.USAGE_KEYS}
        cost = body.get("total_cost_usd")
        usage["cost_usd"] = float(cost) if isinstance(cost, (int, float)) else 0.0
        return body["result"], usage


# What `codex exec` is started with. Every flag below is in the installed CLI's own `codex exec
# --help` (0.173.0); none is a guess. Why each is there:
#   --ignore-user-config   do not load $CODEX_HOME/config.toml: the person's MCP servers, plugins,
#                          profiles and hooks never load, and their configuration is never read
#                          (auth still comes from CODEX_HOME: "auth still uses CODEX_HOME")
#   --ignore-rules         no user or project execpolicy `.rules`
#   --ephemeral            no session files persisted
#   --sandbox read-only    the model-generated shell commands run read-only
#   --skip-git-repo-check  the working folder is an empty private folder, not a repository
#   --color never          plain output
#   -C <tmp>               the agent's working root is this call's own 0700 folder
#   -o <file>              the agent's LAST MESSAGE is written there: that is the reply
#   -c key=value           (documented override mechanism) no approvals, no web search, no history
#   -                      the prompt is read from stdin
CODEX_FLAGS = ("--ignore-user-config", "--ignore-rules", "--ephemeral", "--skip-git-repo-check",
               "--sandbox", "read-only", "--color", "never")
CODEX_OVERRIDES = ('approval_policy="never"', 'web_search="disabled"', 'history.persistence="none"')
# cg247: a read-only sandbox still lets the model RUN commands that READ, anywhere on the Mac
# (`codex sandbox -- cat <a file outside the folder>` prints it), and what a command prints goes to
# the provider. The shell and every other tool family the CLI lets one run switch off are switched
# off; an unknown name makes `codex exec` refuse to start, so a CLI that renamed one fails closed.
# What is left in the CLI (an image viewer, a patch tool, sub-agents) is confined by the operating
# system: see CODEX_SEATBELT.
CODEX_DISABLE = ("shell_tool", "apps", "plugins", "remote_plugin", "multi_agent", "image_generation",
                 "browser_use", "browser_use_external", "in_app_browser", "computer_use", "hooks",
                 "memories", "tool_suggest", "goals", "sleep_tool", "skill_mcp_dependency_install")
SANDBOX_EXEC = "/usr/bin/sandbox-exec"
# The whole Codex process tree runs under this macOS sandbox profile: nothing of the person's (their
# home folder, other volumes, the shared and per-user temporary folders) can be read or written,
# except this call's own private folder, Codex's own folder (its sign-in) and the CLI's own install.
# Listing (not reading) the folders above those is allowed: the CLI walks up from its working folder.
# Paths come in as parameters (-D), never spliced into the profile text. An allow names exactly the
# operations its deny names: `file-read*` does not undo a `file-read-data` deny.
CODEX_SEATBELT = """(version 1)
(allow default)
(deny file-read-data file-read-xattr file-write*
  (subpath "/Users") (subpath "/Volumes") (subpath "/private/tmp") (subpath "/private/var/folders"))
(deny network-outbound
  (subpath "/Users") (subpath "/private/tmp") (subpath "/private/var/folders"))
(allow file-read-data file-read-xattr file-write* (subpath (param "WORK")) (subpath (param "CODEX_HOME")))
(allow file-read-data file-read-xattr (subpath (param "PROGRAM_ROOT")) (subpath (param "NODE_ROOT")))
"""


def _ancestors(path: str) -> List[str]:
    out, p = [], os.path.dirname(path)
    while p and p != os.path.dirname(p):
        out.append(p)
        p = os.path.dirname(p)
    return out


def codex_env(work: str) -> Dict[str, str]:
    """The Codex child's environment: the curator's minimal one (no CG_* variable), its temporary
    files in this call's own folder, and no SSH agent socket."""
    from .curator import agents
    env = agents.child_env("codex")
    env.pop("SSH_AUTH_SOCK", None)
    env["TMPDIR"] = os.path.realpath(work) + "/"
    return env


def codex_confined(argv: List[str], work: str, env: Dict[str, str]) -> List[str]:
    """`argv` (a `codex exec` command) wrapped in the macOS sandbox above. Raises ValueError when
    the Mac has no sandbox-exec: the call is then refused, never run unconfined."""
    if not os.path.isfile(SANDBOX_EXEC) or not os.access(SANDBOX_EXEC, os.X_OK):
        raise ValueError("Codex cannot be confined on this Mac")
    home = env.get("HOME") or os.path.expanduser("~")
    real_work = os.path.realpath(work)
    codex_home = os.path.realpath(os.path.join(home, ".codex"))
    program_root = os.path.dirname(os.path.dirname(os.path.realpath(argv[0])))
    node = shutil.which("node", path=env.get("PATH")) or "/usr/bin/true"
    node_root = os.path.dirname(os.path.dirname(os.path.realpath(node)))
    for root in (program_root, node_root):
        # a root at or above the home folder would open the person's files again
        if os.path.realpath(home).startswith(root.rstrip("/") + "/") or root in ("/", os.path.realpath(home)):
            raise ValueError("Codex's install cannot be confined on this Mac")
    listable = _ancestors(real_work)          # the folders above this call's own (names, not contents)
    profile = CODEX_SEATBELT + "(allow file-read-data\n" + "".join(
        f'  (literal (param "A{i}"))\n' for i in range(len(listable))) + ")\n"
    out = [SANDBOX_EXEC, "-p", profile, "-D", f"WORK={real_work}", "-D", f"CODEX_HOME={codex_home}",
           "-D", f"PROGRAM_ROOT={program_root}", "-D", f"NODE_ROOT={node_root}"]
    for i, a in enumerate(listable):
        out += ["-D", f"A{i}={a}"]
    return out + argv


class Codex(Provider):
    id = "codex"
    label = "Codex"
    receiver = "OpenAI, through your own Codex"
    # Codex picks its own default model; the person's Codex account decides which that is. A tier
    # maps to None (no `-m`): this task does not choose a model name on the person's behalf.
    tiers = {"fast": None, "strong": None}

    def detect(self) -> Dict[str, Any]:
        from .curator import agents
        row = agents.detect_for_display().get("codex") or {}
        if row.get("ready"):
            return {"ready": True, "state": "ready", "why": None}
        installed = bool(row.get("installed"))
        return {"ready": False, "state": "not_signed_in" if installed else "not_installed",
                "why": row.get("why") or "Codex is not installed"}

    def max_chars(self) -> int:
        return CODEX_MAX_CHARS

    def program(self) -> Optional[str]:
        from .curator import agents
        row = agents.detect().get("codex") or {}
        return row.get("path") if row.get("ready") else None

    def argv(self, program: str, out_file: str, cwd: str, model: Optional[str] = None) -> List[str]:
        from .curator import agents
        bad = agents.check_program("codex", program)
        if bad:
            raise ValueError(bad)
        out = [program, "exec", *CODEX_FLAGS, "-C", cwd, "-o", out_file]
        for kv in CODEX_OVERRIDES:
            out += ["-c", kv]
        for feature in CODEX_DISABLE:
            out += ["--disable", feature]
        if model:
            out += ["-m", model]
        return out + ["-"]

    def call(self, prompt, model, budget, timeout, prefix="cg-read-"):
        from .curator import agents
        if "\0" in prompt or not prompt.strip():
            raise _failed("unusable prompt")
        program = self.program()
        if not program:
            raise _failed("Codex is not installed or not signed in")
        tmp = _private_tmp(prefix)
        out_file = os.path.join(tmp, "last-message.txt")
        try:
            env = codex_env(tmp)
            argv = codex_confined(self.argv(program, out_file, tmp, self.model_for(model)), tmp, env)
            _out, err, rc = _run_child(argv, prompt, env, tmp, timeout, "Codex")
            try:
                with open(out_file, "rb") as fh:
                    text = fh.read(CHILD_OUTPUT_MAX).decode("utf-8", errors="replace")
            except OSError:
                text = ""
        except ValueError as exc:
            raise _failed(str(exc)) from exc
        finally:
            shutil.rmtree(tmp, ignore_errors=True)
        if rc != 0 or not text.strip():
            raise _failed("Codex returned an error" + (f" (exit {rc})" if rc else " (no reply)"))
        extra: Dict[str, Any] = {}
        m = re.search(r"tokens used\D{0,6}([\d,]{1,12})", err or "", re.I)
        if m:
            extra["tokens"] = int(m.group(1).replace(",", ""))
        return text, _meta(prompt, text, **extra)


class Local(Provider):
    id = "local"
    label = "The model on this Mac"
    receiver = "nobody: the model on this Mac"
    off_mac = False
    tiers = {"fast": None, "strong": None}

    def detect(self) -> Dict[str, Any]:
        from . import llm
        if llm.configured():
            return {"ready": True, "state": "ready", "why": None}
        return {"ready": False, "state": "no_model", "why": "No model is loaded on this Mac"}

    def max_chars(self) -> int:
        from . import llm
        try:
            ctx = int(llm.status().get("ctx_tokens") or LOCAL_CTX_DEFAULT)
        except Exception:  # noqa: BLE001
            ctx = LOCAL_CTX_DEFAULT
        return max(2_000, (ctx - LOCAL_REPLY_TOKENS) * LOCAL_CHARS_PER_TOKEN)

    def call(self, prompt, model, budget, timeout, prefix="cg-read-"):
        from . import llm
        if len(prompt) > self.max_chars():
            raise _failed("the prompt is larger than the local model can read")
        try:
            r = llm.chat([{"role": "system", "content": "You answer with one JSON object only."},
                          {"role": "user", "content": prompt}],
                         max_tokens=LOCAL_REPLY_TOKENS, timeout=timeout, strict=True)
        except llm.ModelUnavailable as exc:
            raise _failed(str(exc)[:160]) from exc
        if not r or not isinstance(r.get("content"), str) or not r["content"].strip():
            raise _failed("the local model did not answer")
        u = r.get("usage") if isinstance(r.get("usage"), dict) else {}
        extra: Dict[str, Any] = {}
        if isinstance(u.get("prompt_tokens"), int):
            extra["input_tokens"] = u["prompt_tokens"]
        if isinstance(u.get("completion_tokens"), int):
            extra["output_tokens"] = u["completion_tokens"]
        return r["content"], _meta(prompt, r["content"], **extra)


# ── the user-configured command (Mac-wide; ONE writer) ────────────────────────────────────────

COMMAND_FILE = "reader-command.json"
_CMD_LOCK = threading.Lock()


def _command_path() -> Path:
    from .calls import sttmodels
    return sttmodels.support_dir() / COMMAND_FILE


COMMAND_MAX_PARTS = 16
COMMAND_MAX_PART_CHARS = 300


def displayable(part: str) -> bool:
    """True when `part` reads in the native dialog exactly as it will run: no control or format
    character (bidi marks, zero-width), no line or paragraph separator, no double quote, no
    whitespace but plain single spaces inside it. The Rust dialog (confirm.rs `shown_verbatim`)
    applies the same test, so what the person approves is what the engine runs."""
    if not part or len(part) > COMMAND_MAX_PART_CHARS or part != part.strip(" "):
        return False
    for c in part:
        if c in '"\u201c\u201d':
            return False
        if c != " " and (c.isspace() or unicodedata.category(c) in ("Cc", "Cf", "Zl", "Zp", "Co", "Cs", "Cn")):
            return False
    return True


def _clean_argv(argv: Any) -> List[str]:
    """The command exactly as given, or ValueError. Nothing is rewritten (cg247): the native dialog
    shows the argv the page sent, so the engine runs that argv or refuses it. The program is an
    absolute, normalised path to an executable file (no PATH lookup: `llm` could be a different
    program here than the one the person had in mind)."""
    if not isinstance(argv, list) or not argv or len(argv) > COMMAND_MAX_PARTS:
        raise ValueError("the command is a program and its arguments, as a list")
    out: List[str] = []
    for a in argv:
        if not isinstance(a, str) or not displayable(a):
            raise ValueError("each part of the command must be plain text of at most "
                             f"{COMMAND_MAX_PART_CHARS} characters, with no quotes or hidden characters")
        out.append(a)
    prog = out[0]
    if not os.path.isabs(prog) or os.path.normpath(prog) != prog:
        raise ValueError("give the program's full path, for example /opt/homebrew/bin/llm")
    if not os.path.isfile(prog) or not os.access(prog, os.X_OK):
        raise ValueError("the program is not an executable file on this Mac")
    return out


def command_argv() -> Optional[List[str]]:
    """The configured command's argv, or None. Read from the Mac-wide file only, and only when it is
    a regular file of this user's, not reached through a symlink, that nobody else can write."""
    if not hasattr(os, "getuid"):      # Windows: "only this user can write it" is not checked there yet
        return None
    try:
        fd = os.open(str(_command_path()), os.O_RDONLY | os.O_NOFOLLOW)
    except OSError:
        return None
    try:
        st = os.fstat(fd)
        if not stat.S_ISREG(st.st_mode) or st.st_uid != os.getuid() or st.st_mode & 0o077:
            return None
        with os.fdopen(fd, "r", encoding="utf-8") as fh:
            fd = -1
            raw = json.loads(fh.read(65536))
        argv = raw.get("argv") if isinstance(raw, dict) else None
        return _clean_argv(argv) if argv else None
    except (OSError, ValueError, AttributeError):
        return None
    finally:
        if fd >= 0:
            os.close(fd)


def set_command(argv: Optional[List[str]]) -> Optional[List[str]]:
    """Save (or, with None, clear) the command. The ONLY writer. Its one caller is the admin-gated
    route `/v1/reading/command`; nothing a project, an import or an MCP verb carries reaches it."""
    from .private_fs import write_private
    with _CMD_LOCK:
        p = _command_path()
        if argv is None:
            try:
                p.unlink()
            except OSError:
                pass
            return None
        clean = _clean_argv(argv)
        write_private(p, json.dumps({"argv": clean, "set_at": int(time.time())}))
        return clean


class Command(Provider):
    id = "command"
    label = "Your own command"
    receiver = "whatever the command you configured sends it to"
    tiers = {"fast": None, "strong": None}

    def detect(self) -> Dict[str, Any]:
        if command_argv():
            return {"ready": True, "state": "ready", "why": None}
        return {"ready": False, "state": "not_configured", "why": "No command is configured"}

    def max_chars(self) -> int:
        return COMMAND_MAX_CHARS

    def call(self, prompt, model, budget, timeout, prefix="cg-read-"):
        from .curator import agents
        argv = command_argv()
        if not argv:
            raise _failed("no command is configured")
        if "\0" in prompt or not prompt.strip():
            raise _failed("unusable prompt")
        tmp = _private_tmp(prefix)
        try:
            out, _err, rc = _run_child(argv, prompt, agents.child_env("command"), tmp, timeout,
                                       "The command", max_file_bytes=COMMAND_FILE_MAX)
        finally:
            shutil.rmtree(tmp, ignore_errors=True)
        if rc != 0 or not out.strip():
            raise _failed("The command returned an error" + (f" (exit {rc})" if rc else " (no reply)"))
        return out, _meta(prompt, out)


_REGISTRY: Dict[str, Provider] = {p.id: p for p in (ClaudeCode(), Codex(), Local(), Command())}


def get(pid: Optional[str]) -> Provider:
    p = _REGISTRY.get(canonical(pid) or "")
    if p is None:
        raise ValueError(f"{pid!r} is not a reading provider")
    return p


def current() -> Provider:
    return get(current_id())


def all_providers() -> List[Provider]:
    return [_REGISTRY[i] for i in IDS]


def roster() -> List[Dict[str, Any]]:
    """The four providers with their state, for the page (never a child process: cached detection)."""
    return [p.describe() for p in all_providers()]


def complete(prompt: str, model: Optional[str], budget: float, timeout: float,
             prefix: str = "cg-read-") -> Tuple[str, Dict[str, Any]]:
    """One call to the provider this thread is bound to (`using`; Claude Code when none)."""
    return current().call(prompt, model, budget, timeout, prefix)


def limit_chars(provider_id: Optional[str] = None) -> int:
    return get(provider_id or current_id()).max_chars()


# ── the disclosure shown BEFORE a provider takes effect ───────────────────────────────────────

_WHAT = {
    "reading": "the text of this project's documents, including the rows of their tables",
    "call_summary": "each call's transcript and your notes for that call",
    "call_summary_unfiled": "each call's transcript and your notes for that call",
    "call_summary_app": "each call's transcript and your notes for that call",
}
_EXTRA = {
    "reading": (" Nothing else is sent, and nothing goes anywhere else. Reading then looks again at what "
                "changed (re-reading) and sends the same kinds of text, with your saved notes, the transcripts "
                "of calls and the questions you asked AI apps, to the same place."),
    "call_summary": " Nothing else is sent. The audio never leaves this Mac.",
    "call_summary_unfiled": " Nothing else is sent. The audio never leaves this Mac.",
    # cg312 (call-summary-2): the app-wide wording also says what a call filed in a project sends
    "call_summary_app": (" When this AI also reads a project's documents for you (Reading is on there), a call "
                         "filed in that project also sends the names and key facts shown on that project's "
                         "Overview: the company's names, key people and their roles, systems, products, "
                         "customers and vendors, and a short list of facts (with your corrections), each with "
                         "the name of the document it comes from. Nothing else is sent. The audio never leaves "
                         "this Mac."),
}


def disclosure_text(provider: Provider, feature: str) -> str:
    """The sentence for `provider` and `feature`. Claude Code's is the one the app always showed
    (consent.DISCLOSURE, pinned by a test): this builds the others from the provider's receiver."""
    if feature == "overview_request":                      # cg313: the box's own wording, built below
        return _overview_request_text(provider)
    what = _WHAT.get(feature, "the text it reads")
    if provider.id == "claude-code":
        from . import consent
        return consent.DISCLOSURE[feature]["text"]
    if provider.id == "local":
        return (f"This uses the model on this Mac to read {what}. Nothing leaves this Mac, and "
                "nothing is sent anywhere." + (" The audio never leaves this Mac."
                                               if feature != "reading" else ""))
    if provider.id == "command":
        return (f"Turning this on sends {what} to the command you configured in Settings. "
                "CanonGraph cannot know where that command sends the text: that is up to the "
                "command." + _EXTRA[feature])
    return (f"Turning this on sends {what} to {provider.receiver} on this Mac."
            + _EXTRA[feature])


# cg313: "Change this page" has its own disclosure, built from the provider's receiver (Claude Code's is
# consent.DISCLOSURE["overview_request"], pinned by a test).
_OVERVIEW_WHAT = "the sentence you type and what this page holds"
# cg314: every kind of thing the prompt can carry (request.outline + request.content), in plain words
_OVERVIEW_TAIL = (" That is: the titles of its tabs and blocks, including ones you typed; its summary, facts and "
                  "figures, with the names of the documents and calls they come from; document names and headings; "
                  "people's names and roles; next steps from your calls; and the dates and notes you put on its "
                  "timeline. Parts of the page you have hidden are included. The text of your own notes and "
                  "questions is not sent. Nothing changes on the page until you approve the drafted change.")


def _overview_request_text(provider: Provider) -> str:
    if provider.id == "claude-code":
        from . import consent
        return consent.DISCLOSURE["overview_request"]["text"]
    if provider.id == "local":
        return (f"Changing the page by asking uses the model on this Mac to read {_OVERVIEW_WHAT}. Nothing leaves "
                "this Mac, and nothing is sent anywhere." + _OVERVIEW_TAIL)
    if provider.id == "command":
        return (f"Changing the page by asking sends {_OVERVIEW_WHAT} to the command you configured in Settings. "
                "CanonGraph cannot know where that command sends the text: that is up to the command."
                + _OVERVIEW_TAIL)
    return f"Changing the page by asking sends {_OVERVIEW_WHAT} to {provider.receiver} on this Mac." + _OVERVIEW_TAIL
