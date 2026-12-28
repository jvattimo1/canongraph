"""One question, one arm: a headless `claude -p` agent (PAID) or a stub agent (free, dry run).

claude -p settings shared by every arm (pre-registration, "Arms"): same model alias, same effort, same
per-question USD cap (--max-budget-usd) and timeout, no user settings / hooks / memory / session
persistence, strict MCP config. Arm A gets the built-in Bash/Read/Grep/Glob in a fresh APFS clone of
the corpus folders; B/C/D get only the CanonGraph MCP server (`--tools ""`).

Stub agents (no model, used by the dry run to exercise the harness end to end):
  oracle   answers from gold with a real quote from a carrier file (should score ~100%)
  null     always abstains (should score only the "not stated" traps)
  noisy    oracle on even-numbered questions, a wrong answer on odd ones (should score ~50%)
"""
from __future__ import annotations

import json
import os
import re
import shlex
import shutil
import subprocess
import sys
import tempfile
import time
from typing import Any, Dict, List, Optional

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.dirname(os.path.dirname(os.path.dirname(HERE)))
for p in (REPO, HERE):
    if p not in sys.path:
        sys.path.insert(0, p)

import arms as AR             # noqa: E402
import mirror as MI           # noqa: E402
import prompts as PR          # noqa: E402

USAGE_LIMIT = re.compile(r"you've hit your (?:session|usage|weekly)? ?limit", re.I)
DEFAULTS = {"model": "sonnet", "effort": "high", "budget_usd": 1.50, "budget_usd_memo": 3.00,
            "timeout": 600, "timeout_memo": 900}


def _content_text(content: Any) -> str:
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        return "\n".join(_content_text(c.get("text", c.get("content", "")) if isinstance(c, dict) else c)
                         for c in content)
    return str(content or "")


def usage_tokens(u: Any) -> Optional[Dict[str, int]]:
    if not isinstance(u, dict):
        return None
    g = lambda k: int(u.get(k) or 0)  # noqa: E731
    out = {"input": g("input_tokens"), "cache_write": g("cache_creation_input_tokens"),
           "cache_read": g("cache_read_input_tokens"), "output": g("output_tokens")}
    out["total_input"] = out["input"] + out["cache_write"] + out["cache_read"]
    out["total"] = out["total_input"] + out["output"]
    return out


def parse_stream(raw: str) -> Dict[str, Any]:
    out: Dict[str, Any] = {"text": "", "tool_calls": [], "tool_results_chars": 0, "cost_usd": None,
                           "usage": None, "num_turns": None, "tools_exposed": None, "model": None,
                           "error": None}
    texts: List[str] = []
    for line in raw.splitlines():
        try:
            d = json.loads(line)
        except ValueError:
            continue
        t = d.get("type")
        if t == "system" and d.get("subtype") == "init":
            out["model"] = d.get("model")
            if isinstance(d.get("tools"), list):
                out["tools_exposed"] = sorted(str(n) for n in d["tools"])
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
                    out["tool_results_chars"] += len(_content_text(c.get("content")))
        elif t == "result":
            out["cost_usd"] = d.get("total_cost_usd")
            out["usage"] = usage_tokens(d.get("usage"))
            out["num_turns"] = d.get("num_turns")
            if d.get("result"):
                out["text"] = d["result"]
            if d.get("is_error"):
                out["error"] = str(d.get("subtype") or "error")
    if not out["text"]:
        out["text"] = texts[-1] if texts else ""
    if not out["error"] and USAGE_LIMIT.search(out["text"] or "") and len(out["text"]) < 300:
        out["error"] = "usage_limit"
    return out


def fresh_clone(corpora_root: str, dest_parent: str) -> str:
    """A per-question copy of the corpus folders for arm A (APFS clone when available)."""
    d = tempfile.mkdtemp(prefix="r3A-", dir=dest_parent)
    for name in sorted(os.listdir(corpora_root)):
        src = os.path.join(corpora_root, name)
        if os.path.isdir(src):
            r = subprocess.run(["cp", "-cR", src, os.path.join(d, name)], capture_output=True)
            if r.returncode != 0:
                shutil.copytree(src, os.path.join(d, name), copy_function=shutil.copy2)
    return d


# A real path token: an absolute path ("/Users/x", "/etc/hosts") or a home path ("~/x"). "/" on its own, a
# "~113%" or "~15" (approximately), "and/or" and "a/b" inside prose are NOT paths (cg63: they voided 55 of 88
# round 4 arm A episodes).
_PATH_RX = re.compile(r"(?:^|[\s'\"=(:,])((?:/[A-Za-z0-9._~@+-][^\s'\";|&)<>]*)|(?:~/[^\s'\";|&)<>]*))")
_HEREDOC_RX = re.compile(r"<<-?[ \t]*(['\"]?)([A-Za-z_][A-Za-z0-9_]*)\1[^\n]*\n(.*?)(?:\n[ \t]*\2[ \t]*(?=\n|$)|\Z)",
                         re.S)
_ROOTS = ("Users", "home", "root", "etc", "var", "Volumes", "private", "opt", "mnt", "srv", "Library",
          "System", "Applications", "proc", "sys", "boot", "run", "media")
_INTERPRETERS = ("python", "node", "ruby", "perl", "bash", "sh", "zsh", "sqlite3", "psql")


def strip_heredoc_bodies(cmd: str) -> str:
    """Drop the BODY of a heredoc that only feeds text (cat/tee/redirect: a note the agent writes), keeping
    the command line itself (its target path is still audited). A heredoc fed to an interpreter
    (python - <<EOF) is CODE the agent runs, so its body is kept and audited."""
    def sub(m: "re.Match[str]") -> str:
        head = cmd[:m.start()].rsplit("\n", 1)[-1] + m.group(0).split("\n", 1)[0]
        words = re.findall(r"[A-Za-z0-9_.+-]+", head.split("<<", 1)[0])
        if any(w.rstrip("0123456789.").lower() in _INTERPRETERS for w in words):
            return m.group(0)
        return m.group(0).split("\n", 1)[0] + "\n"
    return _HEREDOC_RX.sub(sub, cmd)


def _outside(p: str, root: str, allowed_bins) -> bool:
    if p.startswith(allowed_bins) or p.rstrip("/") in ("/tmp", "/private/tmp"):
        return False
    rp = os.path.realpath(os.path.expanduser(p)) if p.startswith("~") else os.path.realpath(p)
    if rp == root or rp.startswith(root + os.sep):
        return False
    if p.startswith("~"):
        return True
    top = p.split("/", 2)[1]
    return top in _ROOTS or os.path.isdir("/" + top)      # "/or" in prose is not a path


def _dotdot_escapes(v: str, cwd_root: str, base: str, allowed_bins) -> "tuple[bool, str]":
    """(escapes, base_after): True when a `..` in `v` climbs out of the workspace. `cd DIR` moves the base
    (and stays moved for the session's later calls, like the real shell), so `cd deal_a/_text; ls ..` is
    inside while `ls ../..` from the root is not."""
    esc = False
    for seg in re.split(r"\n|;|&&|\|\|", v):
        try:
            toks = shlex.split(seg)
        except ValueError:
            toks = seg.split()
        if toks and toks[0] == "cd" and len(toks) > 1:
            base = os.path.normpath(os.path.expanduser(toks[1]) if toks[1].startswith("~") or os.path.isabs(toks[1])
                                    else os.path.join(base, toks[1]))
            if ".." in toks[1].split("/") and not (base == cwd_root or base.startswith(cwd_root + os.sep)):
                esc = True
            continue
        for t in toks:
            if ".." not in t.split("/"):
                continue
            res = os.path.normpath(t if os.path.isabs(t) else os.path.join(base, t))
            if not (res == cwd_root or res.startswith(cwd_root + os.sep)):
                esc = True
    return esc, base


def path_violations(tool_calls: List[Dict[str, Any]], cwd: str) -> List[str]:
    """Arm A must stay inside its working folder: absolute/home paths elsewhere (including .canongraph), or
    `..` escapes. Heredoc note bodies, "~113%" and a lone "/" are text, not paths."""
    root = os.path.realpath(cwd)
    bad: List[str] = []
    allowed_bins = ("/usr/", "/bin/", "/opt/homebrew/", "/dev/null", "/tmp/", "/private/tmp/",
                    "/private/var/folders/", "/var/folders/")
    base = root                          # the shell's directory: `cd` persists across a session's calls
    for c in tool_calls:
        inp = c.get("input") or {}
        vals = [str(v) for k, v in inp.items() if k in ("command", "file_path", "path", "pattern", "glob")] \
            if isinstance(inp, dict) else [str(inp)]
        for v in vals:
            v = strip_heredoc_bodies(v)
            esc, base = _dotdot_escapes(v, root, base, allowed_bins)
            if esc:
                bad.append(v[:120])
            for m in _PATH_RX.finditer(" " + v):
                p = m.group(1)
                if ".canongraph" in p or _outside(p, root, allowed_bins):
                    bad.append(p[:120])
    return sorted(set(bad))


def run_claude(q: Dict[str, Any], arm: str, *, cwd: str, mcp_config: Optional[str],
               claude_bin: str = "claude", settings: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    s = dict(DEFAULTS, **(settings or {}))
    memo = q["answer_type"] == "memo"
    timeout = s["timeout_memo"] if memo else s["timeout"]
    system = PR.system_prompt(arm, q["corpora"])
    cmd = [claude_bin, "-p", q["question"], "--model", s["model"], "--effort", s["effort"],
           "--setting-sources", "", "--no-session-persistence", "--output-format", "stream-json",
           "--verbose", "--append-system-prompt", system, "--strict-mcp-config",
           "--max-budget-usd", str(s["budget_usd_memo"] if memo else s["budget_usd"])]
    spec = AR.ARMS[arm]
    if spec["kind"] == "files":
        tools = ",".join(spec["builtin_tools"])
        cmd += ["--tools", tools, "--allowedTools", tools]
    else:
        cmd += ["--tools", "", "--mcp-config", mcp_config or "", "--allowedTools", f"mcp__{AR.MCP_NAME}"]
    t0 = time.monotonic()
    err = None
    try:
        p = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout, cwd=cwd,
                           stdin=subprocess.DEVNULL)
        raw = p.stdout
    except subprocess.TimeoutExpired as exc:
        raw = exc.stdout.decode() if isinstance(exc.stdout, bytes) else (exc.stdout or "")
        err = "timeout"
    rec = parse_stream(raw)
    rec["error"] = err or rec["error"]
    rec["seconds"] = round(time.monotonic() - t0, 1)
    return rec


# ── stub agents ──────────────────────────────────────────────────────────────────────────────────

def _first_alias(x: Any) -> str:
    if isinstance(x, dict):
        return x["aliases"][0]
    if isinstance(x, list):
        return x[0]
    return str(x)


def _find_quote(q: Dict[str, Any], index, needles: List[str]) -> Optional[Dict[str, str]]:
    """A real quote from a carrier file containing one of `needles` (for oracle citations)."""
    needles = [n for n in needles if n and len(n) >= 2]
    for c in q.get("carriers") or []:
        for full in index.find(c):
            tab = full.lower().endswith((".xlsx", ".csv"))
            for loc, txt in index.units(full):
                for line in txt.splitlines():
                    if any(n.casefold() in line.casefold() for n in needles):
                        quote = line.strip()
                        if tab:
                            quote = " ".join(part.split(": ", 1)[-1] for part in quote.split(" | "))
                        if len(quote.split()) < 3 and not tab:
                            quote = " ".join(txt.split())
                        return {"file": os.path.basename(full), "locator": loc, "quote": quote[:300]}
    return None


def _needles(g: Dict[str, Any], values: List[float]) -> List[str]:
    out: List[str] = []
    for i in g.get("items", []) or []:
        out += i["aliases"] if isinstance(i, dict) else list(i)
    for d in g.get("dates", []) or []:
        out += list(d)
    for r in g.get("rows", []) or []:
        out += [grp[0] for grp in r["keys"][:1]]
    for v in values:
        if isinstance(v, (int, float)):
            out += [f"{v:,.0f}", f"{v:.0f}"] if float(v).is_integer() else [str(v)]
    return out


def oracle_answer(q: Dict[str, Any], index) -> Dict[str, Any]:
    g, at = q["gold"], q["answer_type"]
    items: List[str] = []
    values: List[float] = []
    text = ""
    if at == "set":
        items = [_first_alias(i) for i in g["items"]]
    elif at == "numeric":
        values = [g["value"]]
    elif at == "values":
        items = [_first_alias(i) for i in g.get("items", [])] + [d[0] for d in g.get("dates", [])]
        values = [v["value"] for v in g.get("values", [])]
    elif at == "table":
        items = [" ".join(grp[0] for grp in r["keys"]) + ": " + " -> ".join(str(v["value"]) for v in r["values"])
                 for r in g["rows"]]
    elif at == "flag_value":
        text = "Unchanged."
        values = [v["value"] for v in g["values"]]
    elif at == "abstain":
        return {"answer": "The documents do not state this.", "items": [], "values": [], "abstain": True,
                "citations": []}
    elif at == "memo":
        text = " ".join(g["key_points"])
    needles = _needles(g, values) + [str(x) for x in items[:3]]
    cit = _find_quote(q, index, needles) if q.get("carriers") else None
    ans = text or "; ".join(items + [str(v) for v in values])
    return {"answer": ans, "items": items, "values": values, "abstain": False,
            "citations": [cit] if cit else []}


def stub_run(q: Dict[str, Any], arm: str, kind: str, index, qnum: int) -> Dict[str, Any]:
    t0 = time.monotonic()
    if kind == "null" or (kind == "noisy" and qnum % 2 == 1):
        ans = {"answer": "The documents do not state this.", "items": [], "values": [], "abstain": True,
               "citations": []}
    else:
        ans = oracle_answer(q, index)
    text = "Answer below.\n```json\n" + json.dumps(ans) + "\n```"
    return {"text": text, "tool_calls": [], "tool_results_chars": 0, "cost_usd": 0.0,
            "usage": {"input": 0, "cache_write": 0, "cache_read": 0, "output": 0, "total_input": 0, "total": 0},
            "num_turns": 0, "tools_exposed": None, "model": f"stub-{kind}", "error": None,
            "seconds": round(time.monotonic() - t0, 3)}
