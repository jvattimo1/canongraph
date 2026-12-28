"""Shared helpers for the real-use evaluation scripts (qa_eval.py, sample_judge.py).

* `run_claude` — one headless Claude Code call (`claude -p`), optionally with ONE MCP server, and
  the transcript parsed into: final text, tool calls (name + input) and tool results (text).
  Built-in tools are disabled, user/project settings (hooks, plugins, memory) are not loaded and
  the session is not persisted, so an eval call can only see what the prompt and the MCP give it.
* `canongraph_mcp_config` — an MCP config that runs `canongraph serve` against an EVAL memory home
  (never the owner's ~/.canongraph).
* `wilson` — 95% Wilson score interval for a proportion.
* `extract_json` — the last JSON object in a model's reply.

No client content lives here.
"""
from __future__ import annotations

import json
import math
import os
import re
import subprocess
import sys
import tempfile
import time
from typing import Any, Dict, List, Optional, Sequence

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
OWNER_HOME = os.path.realpath(os.path.expanduser("~/.canongraph"))
MCP_NAME = "cgeval"

# the read-only CanonGraph tools an analyst's agent uses to answer (server.py, readOnlyHint=True)
READ_TOOLS = ("search", "describe_entity", "observations", "observation_at", "answer",
              "context_pack", "neighbors", "query", "resolve", "tables", "get_document",
              "list_documents", "provenance_query", "contradictions", "gaps", "memory_status",
              "get_topology",
              # cg54: run_script (Code Mode) and the later read verbs — hidden unless an arm keeps them
              "run_script", "what_changed", "list_calls", "get_call")


def wilson(k: int, n: int, z: float = 1.96) -> Optional[List[float]]:
    """95% Wilson score interval [lo, hi] for k successes out of n (None when n == 0)."""
    if n <= 0:
        return None
    p = k / n
    den = 1 + z * z / n
    mid = (p + z * z / (2 * n)) / den
    half = z * math.sqrt(p * (1 - p) / n + z * z / (4 * n * n)) / den
    return [round(max(0.0, mid - half), 3), round(min(1.0, mid + half), 3)]


def rate(k: int, n: int) -> Dict[str, Any]:
    return {"k": k, "n": n, "rate": round(k / n, 3) if n else None, "ci95": wilson(k, n)}


def refuse_owner_home(path: str) -> None:
    if os.path.realpath(os.path.expanduser(path)).startswith(OWNER_HOME):
        raise SystemExit("refusing to use the owner's ~/.canongraph — point at an eval home")


def canongraph_mcp_config(home: str, out_path: str, python: Optional[str] = None,
                          repo: Optional[str] = None, profile: Optional[str] = None,
                          threads: int = 2, extra_env: Optional[Dict[str, str]] = None) -> str:
    """Write an MCP config that serves the memory at `home` over stdio; returns the path.
    `extra_env` adds server env vars (e.g. CG_READ_ONLY=1 so no write tool is even registered)."""
    refuse_owner_home(home)
    repo = repo or REPO
    env = {"CANONGRAPH_HOME": os.path.realpath(home), "PYTHONPATH": repo,
           "CG_ONNX_THREADS": str(threads), "OMP_NUM_THREADS": str(threads),
           "CG_CONDUCTOR": "off", "CG_TRANSPORT": "stdio",
           "PATH": os.environ.get("PATH", "/usr/bin:/bin")}
    env.update(extra_env or {})
    args = ["-m", "canongraph.cli"]
    if profile:
        args += ["--profile", profile]
    args += ["serve"]
    cfg = {"mcpServers": {MCP_NAME: {"command": python or sys.executable, "args": args,
                                     "env": env, "cwd": repo}}}
    with open(out_path, "w", encoding="utf-8") as f:
        json.dump(cfg, f, indent=1)
    return out_path


def _content_text(content: Any) -> str:
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        return "\n".join(_content_text(c.get("text", c.get("content", "")) if isinstance(c, dict) else c)
                         for c in content)
    return str(content or "")


USAGE_LIMIT = re.compile(r"you've hit your (?:session|usage|weekly)? ?limit", re.I)


def run_claude(prompt: str, *, model: str = "sonnet", system: Optional[str] = None,
               mcp_config: Optional[str] = None, allowed_tools: Sequence[str] = (),
               disallowed_tools: Sequence[str] = (),
               timeout: float = 600.0, cwd: Optional[str] = None,
               claude_bin: str = "claude") -> Dict[str, Any]:
    """One headless Claude call. Returns {text, tool_calls, tool_results, cost_usd, seconds, error,
    usage, num_turns}. `disallowed_tools` (MCP tool names) are REMOVED from the model's context —
    unlike tools merely absent from `allowed_tools`, which the model still sees and may try."""
    cwd = cwd or tempfile.mkdtemp(prefix="cg-eval-cwd-")
    cmd = [claude_bin, "-p", prompt, "--model", model, "--tools", "",
           "--setting-sources", "", "--no-session-persistence",
           "--output-format", "stream-json", "--verbose"]
    if system:
        cmd += ["--append-system-prompt", system]
    if mcp_config:
        cmd += ["--strict-mcp-config", "--mcp-config", mcp_config]
        if allowed_tools:
            cmd += ["--allowedTools", ",".join(f"mcp__{MCP_NAME}__{t}" for t in allowed_tools)]
        if disallowed_tools:
            cmd += ["--disallowedTools", ",".join(f"mcp__{MCP_NAME}__{t}" for t in disallowed_tools)]
    else:
        cmd += ["--strict-mcp-config"]
    t0 = time.monotonic()
    out: Dict[str, Any] = {"text": "", "tool_calls": [], "tool_results": [], "cost_usd": None,
                           "seconds": None, "error": None, "usage": None, "num_turns": None,
                           "tools_exposed": None}
    try:
        p = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout, cwd=cwd,
                           stdin=subprocess.DEVNULL)
        raw = p.stdout
    except subprocess.TimeoutExpired as exc:
        raw = exc.stdout.decode() if isinstance(exc.stdout, bytes) else (exc.stdout or "")
        out["error"] = "timeout"
    texts: List[str] = []
    for line in raw.splitlines():
        try:
            d = json.loads(line)
        except ValueError:
            continue
        t = d.get("type")
        if t == "system" and d.get("subtype") == "init" and isinstance(d.get("tools"), list):
            # what the model was actually shown — proves an arm's tool exposure
            out["tools_exposed"] = sorted(str(n).split("__")[-1] for n in d["tools"]
                                          if str(n).startswith(f"mcp__{MCP_NAME}__"))
        elif t == "assistant":
            for c in (d.get("message") or {}).get("content") or []:
                if c.get("type") == "text":
                    texts.append(c.get("text", ""))
                elif c.get("type") == "tool_use":
                    out["tool_calls"].append({"name": str(c.get("name", "")).split("__")[-1],
                                              "input": c.get("input")})
        elif t == "user":
            for c in (d.get("message") or {}).get("content") or []:
                if isinstance(c, dict) and c.get("type") == "tool_result":
                    out["tool_results"].append(_content_text(c.get("content")))
        elif t == "result":
            out["cost_usd"] = d.get("total_cost_usd")
            out["usage"] = usage_tokens(d.get("usage"))
            out["num_turns"] = d.get("num_turns")
            if d.get("is_error") and not out["error"]:
                out["error"] = str(d.get("subtype") or "error")
            if d.get("result"):
                out["text"] = d["result"]
    if not out["text"]:
        out["text"] = texts[-1] if texts else ""
    if not raw.strip() and not out["error"]:
        out["error"] = "no output"
    if not out["error"] and USAGE_LIMIT.search(out["text"] or "") and len(out["text"]) < 300:
        # the CLI reports a plan usage limit as a normal, "successful" reply — treat it as a failure
        # so runners retry the question and graders do not cache a non-verdict
        out["error"] = "usage_limit"
    out["seconds"] = round(time.monotonic() - t0, 1)
    return out


def usage_tokens(u: Any) -> Optional[Dict[str, int]]:
    """Token counts from a `result` event's usage: input (uncached), cache_write, cache_read,
    output, and total_input = input + cache_write + cache_read (everything the model read)."""
    if not isinstance(u, dict):
        return None
    g = lambda k: int(u.get(k) or 0)  # noqa: E731
    out = {"input": g("input_tokens"), "cache_write": g("cache_creation_input_tokens"),
           "cache_read": g("cache_read_input_tokens"), "output": g("output_tokens")}
    out["total_input"] = out["input"] + out["cache_write"] + out["cache_read"]
    return out


def extract_json(text: str) -> Optional[Any]:
    """The last parseable JSON object/array in `text` (fenced or bare)."""
    for m in reversed(list(re.finditer(r"```(?:json)?\s*(\{.*?\}|\[.*?\])\s*```", text, re.S))):
        try:
            return json.loads(m.group(1))
        except ValueError:
            pass
    # bare: the last top-level value that decodes
    dec, last, i = json.JSONDecoder(), None, 0
    while i < len(text):
        if text[i] in "{[":
            try:
                obj, end = dec.raw_decode(text, i)
                if isinstance(obj, (dict, list)) and obj:
                    last = obj
                i = end
                continue
            except ValueError:
                pass
        i += 1
    return last
