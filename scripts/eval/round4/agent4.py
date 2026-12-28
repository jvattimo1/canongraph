"""One session of one episode on one arm: a headless `claude -p` agent (PAID — never run by the harness
tests) or a stub agent (free).

Per session: a FRESH `claude -p` process (`--no-session-persistence`), same model alias, effort, USD cap
and timeout in every arm, no user settings/hooks/memory, strict MCP config. Arm A gets Bash/Read/Grep/Glob/
Write/Edit in its episode folder; B gets only the CanonGraph MCP server (`--tools ""`). Anything an agent
wants a later session to know it must write itself (./notes/ for A, ingest_document for B).

Stub agents (no model; the dry run exercises the harness end to end):
  oracle    answers every graded session from gold (a real quote from a carrier file)  -> ~100%
  null      always abstains                                                               -> only the traps
  noisy     oracle on even-numbered episodes, a wrong abstention on odd ones              -> ~50%
  amnesiac  oracle for questions the documents answer; abstains when the answer lives only in an earlier
            session (needs_memory)                                                        -> proves the
            continuity questions are not answerable from the documents alone
"""
from __future__ import annotations

import json
import os
import subprocess
import time
from typing import Any, Dict, List, Optional

import common  # noqa: F401
import agent as AG3            # noqa: E402  (round 3: parse_stream, path_violations, oracle_answer)
import arms4 as AR             # noqa: E402
import episodes as EP          # noqa: E402
import prompts4 as PR          # noqa: E402

DEFAULTS = {"model": "sonnet", "effort": "high", "budget_usd": 1.50, "timeout": 600}


def system_prompt_for(spec: Dict[str, Any], deal: str) -> str:
    """A0 / A0m use the raw-folder paragraph (prompts_a0); every other arm the frozen Round 4 prompt."""
    if spec.get("prompt") == "a0":
        import prompts_a0 as PA0
        return PA0.system_prompt(deal, spec.get("extra_prompt", ""))
    return PR.system_prompt(spec["kind"], deal, spec.get("extra_prompt", ""))


def run_claude_session(ep: Dict[str, Any], i: int, arm: str, *, cwd: str, mcp_config: Optional[str],
                       claude_bin: str = "claude", settings: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    s = dict(DEFAULTS, **(settings or {}))
    spec = AR.ready(arm)
    system = system_prompt_for(spec, ep["deal"])
    cmd = [claude_bin, "-p", ep["sessions"][i]["user"], "--model", s["model"], "--effort", s["effort"],
           "--setting-sources", "", "--no-session-persistence", "--output-format", "stream-json",
           "--verbose", "--append-system-prompt", system, "--strict-mcp-config",
           "--max-budget-usd", str(s["budget_usd"])]
    if spec["kind"] == "files":
        tools = ",".join(spec["builtin_tools"])
        cmd += ["--tools", tools, "--allowedTools", tools]
    else:
        cmd += ["--tools", "", "--mcp-config", mcp_config or "", "--allowedTools", f"mcp__{AR.MCP_NAME}"]
    t0 = time.monotonic()
    err = None
    try:
        p = subprocess.run(cmd, capture_output=True, text=True, timeout=s["timeout"], cwd=cwd,
                           stdin=subprocess.DEVNULL)
        raw = p.stdout
    except subprocess.TimeoutExpired as exc:
        raw = exc.stdout.decode() if isinstance(exc.stdout, bytes) else (exc.stdout or "")
        err = "timeout"
    rec = AG3.parse_stream(raw)
    rec["error"] = err or rec["error"]
    rec["seconds"] = round(time.monotonic() - t0, 1)
    return rec


# ── stubs ────────────────────────────────────────────────────────────────────────────────────────

ABSTAIN = {"answer": "The documents do not state this.", "items": [], "values": [], "abstain": True,
           "citations": []}


def _stub_rec(ans: Dict[str, Any], kind: str, text_prefix: str = "Answer below.") -> Dict[str, Any]:
    return {"text": text_prefix + "\n```json\n" + json.dumps(ans) + "\n```", "tool_calls": [],
            "tool_results_chars": 0, "cost_usd": 0.0,
            "usage": {"input": 0, "cache_write": 0, "cache_read": 0, "output": 0, "total_input": 0, "total": 0},
            "num_turns": 0, "tools_exposed": None, "model": f"stub-{kind}", "error": None, "seconds": 0.0}


def stub_session(ep: Dict[str, Any], i: int, kind: str, index, qnum: int) -> Dict[str, Any]:
    sess = ep["sessions"][i]
    if not sess.get("graded"):
        return _stub_rec({"answer": "Noted.", "items": [], "values": [], "abstain": False, "citations": []}, kind,
                         "Done.")
    q = EP.question_view(ep)
    if kind == "null" or (kind == "noisy" and qnum % 2 == 1) or (kind == "amnesiac" and sess.get("needs_memory")):
        return _stub_rec(ABSTAIN, kind)
    ans = AG3.oracle_answer(q, index)
    import grade as GR3
    if q["carriers"] and not q.get("no_cite") and not (
            ans.get("citations") and all(GR3.check_citation(c, index)["valid"] for c in ans["citations"])):
        ans["citations"] = [_fallback_citation(q["carriers"][0], index)]     # aggregates: cite the source rows
    return _stub_rec(ans, kind)


def _fallback_citation(carrier: str, index) -> Dict[str, str]:
    for full in index.find(carrier):
        for loc, txt in index.units(full):
            tab = full.lower().endswith((".xlsx", ".csv"))
            line = txt.strip().splitlines()[0] if (txt.strip() and tab) else " ".join(txt.split())
            if len(line.split()) >= 6:
                quote = " ".join(p.split(": ", 1)[-1] for p in line.split(" | ")) if tab else line
                return {"file": os.path.basename(full), "locator": loc, "quote": quote[:300]}
    return {"file": os.path.basename(carrier), "locator": "", "quote": ""}
