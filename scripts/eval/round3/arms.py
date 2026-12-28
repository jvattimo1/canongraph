"""The four arms (pre-registration, "Arms") and the MCP server wrapper that makes arm C.

    A  files only       built-in Bash/Read/Grep/Glob in a copy of the corpus folders (+ _text mirror)
    B  CanonGraph       shipped lean surface (run_script + direct verbs), read-only server
    C  documents only   B's memory and server with every GRAPH verb removed from the read-verb registry
                        BEFORE registration (so: not a tool, not a cg.* binding in run_script, not in the
                        script type declarations, not dispatchable) + graph arm / graph prior off in search
    D  AI schema        B's surface on a separate memory whose topology an LLM proposed (arm_d.py)

Run as a module to serve:  python scripts/eval/round3/arms.py serve --arm C
"""
from __future__ import annotations

import json
import re
import os
import sys
from typing import Any, Dict, List, Optional

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.dirname(os.path.dirname(os.path.dirname(HERE)))

# graph verbs: everything above the document layer (entities, resolution, relations, observations,
# prose-event tables, the query DSL); `answer` and `review_batch` are hidden in EVERY CanonGraph arm.
GRAPH_VERBS = ("query", "describe_entity", "resolve", "neighbors", "get_topology", "observations",
               "observation_at", "contradictions", "gaps", "provenance_query", "context_pack")
HIDDEN_ALL = ("answer", "review_batch")
DOC_VERBS = ("search", "tables", "get_document", "list_documents", "memory_status", "list_profiles",
             "what_changed", "list_calls", "get_call")

ARMS: Dict[str, Dict[str, Any]] = {
    "A": {"label": "files", "kind": "files", "builtin_tools": ["Bash", "Read", "Grep", "Glob"]},
    "B": {"label": "canongraph", "kind": "mcp", "memory": "main", "remove": list(HIDDEN_ALL),
          "env": {}},
    "C": {"label": "documents_only", "kind": "mcp", "memory": "main",
          "remove": list(HIDDEN_ALL) + list(GRAPH_VERBS),
          "env": {"CG_GRAPH_ARM": "off", "CG_GRAPH_PRIOR_W": "0", "R3_STRIP_MENTIONS": "1"}},
    "D": {"label": "ai_schema", "kind": "mcp", "memory": "ai_schema", "remove": list(HIDDEN_ALL),
          "env": {}},
}
MCP_NAME = "cgeval"


def is_graph_call(tool: str, tool_input: Any) -> List[str]:
    """Graph verbs a tool call used: the tool itself, or cg.<verb>( inside a run_script source."""
    if tool in GRAPH_VERBS:
        return [tool]
    if tool == "run_script" and isinstance(tool_input, dict):
        code = str(tool_input.get("code") or "")
        return sorted({v for v in GRAPH_VERBS if f"cg.{v}(" in code.replace(" ", "")})
    return []


def mcp_config(arm: str, home: str, primary: str, out_path: str, python: Optional[str] = None) -> str:
    """stdio MCP config for a CanonGraph arm, served by THIS module (so arm C's removal applies)."""
    spec = ARMS[arm]
    home_r = os.path.realpath(home)
    if home_r.startswith(os.path.realpath(os.path.expanduser("~/.canongraph"))):
        raise SystemExit("refusing to serve the owner's ~/.canongraph")
    env = {"CANONGRAPH_HOME": home_r, "CANONGRAPH_PROFILE": primary, "PYTHONPATH": REPO,
           "CG_READ_ONLY": "1", "CG_MCP_TOOLS": "lean", "CG_CONDUCTOR": "off", "CG_TRANSPORT": "stdio",
           "CG_ONNX_THREADS": "2", "OMP_NUM_THREADS": "2", "R3_REMOVE": ",".join(spec["remove"]),
           "PATH": os.environ.get("PATH", "/usr/bin:/bin")}
    env.update(spec.get("env") or {})
    cfg = {"mcpServers": {MCP_NAME: {"command": python or sys.executable,
                                     "args": [os.path.join(HERE, "arms.py"), "serve"],
                                     "env": env, "cwd": REPO}}}
    with open(out_path, "w", encoding="utf-8") as f:
        json.dump(cfg, f, indent=1)
    return out_path


def strip_verbs(text: str, remove: List[str]) -> str:
    """The server instructions with removed verbs taken out mechanically (so arm C's instructions never
    name a tool it does not have). Only list separators are touched; the prose is the product's."""
    import re
    for v in remove:
        for pat in (rf"cg\.{v}, ", rf", cg\.{v}\b", rf"\b{v}, ", rf", {v}\b", rf" or {v}\b", rf"\b{v} or "):
            text = re.sub(pat, "", text)
    return re.sub(r"\s{2,}", " ", text)


def _drop_mentions(out: Any) -> Any:
    """Search results without the graph context (entity mentions) — arm C reads passages only."""
    if isinstance(out, dict):
        out = dict(out)
        for k in ("mentions", "mentions_more", "entities", "graph"):
            out.pop(k, None)
        if isinstance(out.get("passages"), list):
            out["passages"] = [_drop_mentions(p) for p in out["passages"]]
    return out


def _strip_search_mentions(R) -> None:
    import dataclasses
    import functools
    t = R.REGISTRY["search"]
    fn = t.fn

    @functools.wraps(fn)
    def search(*a, **kw):
        return _drop_mentions(fn(*a, **kw))
    summary = re.sub(r", mentions\[\{id,name,type\}\]", "", t.summary).replace(" + graph prior", "")
    R.REGISTRY["search"] = dataclasses.replace(t, fn=search, summary=summary)


def apply_removal(remove: List[str], strip_mentions: bool = False) -> Dict[str, Any]:
    """Drop read verbs from the registry and re-register the surface. Returns what is exposed."""
    if REPO not in sys.path:
        sys.path.insert(0, REPO)
    from canongraph import server as S
    from canongraph.codemode import registry as R
    S._SERVER_INSTRUCTIONS = strip_verbs(S._SERVER_INSTRUCTIONS, remove)
    S._SERVER_INSTRUCTIONS_NO_SCRIPT = strip_verbs(S._SERVER_INSTRUCTIONS_NO_SCRIPT, remove)
    if "query" in remove:
        # the run_script intro and the search summary point at cg.query; keep their prose, drop the verb
        intro = S._RUN_SCRIPT_INTRO.replace("Prefer cg.query / cg.tables", "Prefer cg.tables")
        intro = re.sub(r"Example:\n  const r = await cg\.query\(.*?return r\.rows;\n",
                       "Example:\n  const r = await cg.tables({op: \"list\", query: \"pipeline\"});\n"
                       "  return r;\n", intro, flags=re.S)
        S._RUN_SCRIPT_INTRO = intro
        import dataclasses
        for name, t in list(R.REGISTRY.items()):
            new = t.summary.replace("(cg.query / cg.tables)", "(cg.tables)").replace("cg.query / ", "")
            if new != t.summary:
                R.REGISTRY[name] = dataclasses.replace(t, summary=new)
    if strip_mentions and "search" in R.REGISTRY:
        _strip_search_mentions(R)
    for name in remove:
        R.REGISTRY.pop(name, None)
        if name in S.mcp._tool_manager._tools:
            S.mcp.remove_tool(name)
    S._register_read_tools()
    for name in remove:                       # a direct tool registered before the pop
        if name in S.mcp._tool_manager._tools:
            S.mcp.remove_tool(name)
    return {"tools": sorted(S.mcp._tool_manager._tools), "bindings": sorted(R.bindings())}


def serve() -> None:
    remove = [x for x in (os.environ.get("R3_REMOVE") or "").split(",") if x]
    apply_removal(remove, strip_mentions=os.environ.get("R3_STRIP_MENTIONS") == "1")
    from canongraph import cli
    sys.argv = ["canongraph", "serve"]
    cli.main()


if __name__ == "__main__":
    if len(sys.argv) > 1 and sys.argv[1] == "serve":
        serve()
    else:
        print(__doc__)
