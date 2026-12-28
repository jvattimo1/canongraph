"""Round 4 arms. The arm interface is a spec dict in ARMS4; later variants plug in by adding an entry
(status "ready") and, if they need server changes, a `remove`/`env`/`extra_prompt` or a new `serve` hook.

    A   files + grep: persistent working folder, the agent may write ./notes/ (Write/Edit/Bash)
    B   CanonGraph as shipped (lean MCP surface), memory persists, the agent may save notes with
        `ingest_document` / `ingest` (every other write and memory-admin tool is removed so a session
        cannot damage the memory it shares with later sessions)
    B2  slim tool surface (cg60)        search / read / what_changed / map / run_script / remember, hard
                                        payload caps, text mirror; declared in b2_spec.json (frozen by
                                        Amendment 1 of the pre-registration)
    B3  B2 + the project ledger (cg64)  same six tools; remember(kind=...) writes the ledger, read(doc="@ledger")
                                        reads it, the server's instructions carry its head; declared in
                                        b3_spec.json (Amendment 3 of the Round 4 pre-registration)
    B5  B2 + Code Mode 2 (cg74)         same six tools and prompt; run_script gains cg.figures / cg.sql / cg.grep /
                                        recipes and a lean description (signatures; types on demand); b5_spec.json
    B2L B2 as it ran before cg74        the paired control for B5: CG_CODEMODE_LEGACY=1 + CG_CODEMODE_TYPES=full;
                                        b2l_spec.json (B5m / B2Lm: the same two on the messy rooms)
    B4  B + compact "map" graph view    (planned; map tool + `extra_prompt`)
    A0  raw folder (Amendment 4)        A's tools and notes rule on the ORIGINAL files only: no `_text/` mirror and
                                        no hint of one (prompts_a0.py); libraries present are recorded, not added
    A0m, B2m  the messy pair (Amendment 4)  A0 / B2 on `corpora_messy` / `homes_messy` (rawfolder.py): a scanned
                                        PDF, a deck-style PDF whose figures are images, a workbook with merged
                                        header cells and a hidden sheet; same names, same gold

Run as a module to serve:  python scripts/eval/round4/arms4.py serve --arm B
"""
from __future__ import annotations

import json
import os
import sys
from typing import Any, Dict, List, Optional

import common  # noqa: F401
import arms as AR3            # noqa: E402  (round 3: removal machinery, MCP name)

HERE = common.HERE
REPO = common.REPO
MCP_NAME = AR3.MCP_NAME
HIDDEN_ALL = AR3.HIDDEN_ALL

# every write tool the server can register (canongraph/server.py _WRITE_TOOLS); a test keeps this exact
WRITE_TOOLS_ALL = ("ingest", "ingest_document", "ingest_file", "redact", "retract", "merge", "alias", "propose",
                   "review_decide", "prune", "prune_undo", "distrust", "purge", "use_profile", "create_profile",
                   "delete_profile", "schema", "extend", "promote_property", "unify_property", "setup_apply",
                   "recipe_save", "recipe_remove", "panel_save", "panel_remove", "overview_propose", "names_propose", "call_import",
                   "finding_claim")
NOTE_WRITES = ("ingest", "ingest_document")

def _spec(name: str) -> Dict[str, Any]:
    with open(os.path.join(HERE, name), encoding="utf-8") as f:
        sp = json.load(f)
    return {"label": sp["label"], "kind": "mcp", "status": "ready", "remove": list(HIDDEN_ALL),
            "writes": list(sp["writes"]), "env": dict(sp["env"]), "extra_prompt": sp["extra_prompt"],
            "tools": list(sp["tools"])}


def _b2() -> Dict[str, Any]:
    """B2 as declared in the frozen b2_spec.json (so the arm cannot drift from what was registered).
    Round 4 Amendment 3: b2_spec.json predates the cg64 ledger, so B2 runs with CG_LEDGER=off — the
    surface it was declared with (remember = a note, no @ledger, no ledger head in the instructions)."""
    sp = _spec("b2_spec.json")
    sp["env"].setdefault("CG_LEDGER", "off")
    return sp


def _b3() -> Dict[str, Any]:
    """B3 = B2 + the project ledger (cg64), as declared in the frozen b3_spec.json (Amendment 3)."""
    return _spec("b3_spec.json")


def _b5() -> Dict[str, Any]:
    """B5 = B2 on the Code Mode 2 code (cg74), as declared in b5_spec.json. Like B2 it runs with the
    ledger off, so the only difference from B2L is run_script's bindings and description."""
    sp = _spec("b5_spec.json")
    sp["env"].setdefault("CG_LEDGER", "off")
    return sp


def _b2l() -> Dict[str, Any]:
    """B2L = the pre-cg74 B2 (legacy bindings, full TypeScript description), b2l_spec.json."""
    sp = _spec("b2l_spec.json")
    sp["env"].setdefault("CG_LEDGER", "off")
    return sp


ARMS4: Dict[str, Dict[str, Any]] = {
    "A": {"label": "files", "kind": "files", "status": "ready",
          "builtin_tools": ["Bash", "Read", "Grep", "Glob", "Write", "Edit"]},
    "B": {"label": "canongraph", "kind": "mcp", "status": "ready", "remove": list(HIDDEN_ALL),
          "writes": list(NOTE_WRITES), "env": {}, "extra_prompt": ""},
    "B2": _b2(),
    "B5": _b5(),
    "B2L": _b2l(),
    "B3": _b3(),
    "A0": {"label": "rawfiles", "kind": "files", "status": "ready", "variant": "clean", "text_mirror": False,
           "prompt": "a0", "builtin_tools": ["Bash", "Read", "Grep", "Glob", "Write", "Edit"]},
    "A0m": {"label": "rawfiles_messy", "kind": "files", "status": "ready", "variant": "messy", "text_mirror": False,
            "prompt": "a0", "builtin_tools": ["Bash", "Read", "Grep", "Glob", "Write", "Edit"]},
    "B2m": dict(_b2(), label="slim_messy", variant="messy"),
    "B5m": dict(_b5(), label="codemode2_messy", variant="messy"),      # cg74: B5 / B2L on the messy rooms
    "B2Lm": dict(_b2l(), label="slim_legacy_messy", variant="messy"),
    "B4": {"label": "map_view", "kind": "mcp", "status": "planned", "remove": list(HIDDEN_ALL),
           "writes": list(NOTE_WRITES), "env": {}, "extra_prompt": ""},
}

# the import-grouping gap the eval server uses (product value: 600 s). A session-to-session document drop is
# a separate import when it lands more than this after the previous one; the eval harness ingests the update
# batch only after the base build (hours earlier), so a short gap keeps the update batch ONE import.
IMPORT_GAP_S = 60


def ready(arm: str) -> Dict[str, Any]:
    spec = ARMS4.get(arm)
    if spec is None:
        raise SystemExit(f"unknown arm {arm!r}; arms: {sorted(ARMS4)}")
    if spec["status"] != "ready":
        raise SystemExit(f"arm {arm} ({spec['label']}) is {spec['status']}: not implemented yet")
    return spec


def mcp_config(arm: str, home: str, profile: str, out_path: str, python: Optional[str] = None) -> str:
    spec = ready(arm)
    home_r = os.path.realpath(home)
    if home_r.startswith(common.OWNER):
        raise SystemExit("refusing to serve the owner's ~/.canongraph")
    env = {"CANONGRAPH_HOME": home_r, "CANONGRAPH_PROFILE": profile, "PYTHONPATH": REPO,
           "CG_MCP_TOOLS": "lean", "CG_CONDUCTOR": "off", "CG_TRANSPORT": "stdio",
           "CG_ONNX_THREADS": "2", "OMP_NUM_THREADS": "2", "R3_REMOVE": ",".join(spec["remove"]),
           "R4_WRITES": ",".join(spec["writes"]), "R4_IMPORT_GAP_S": str(IMPORT_GAP_S),
           "PATH": os.environ.get("PATH", "/usr/bin:/bin")}
    env.update(spec.get("env") or {})
    # off macOS run_script needs this opt-in; the served engine is a child with its own environment
    if os.environ.get("CG_CODEMODE_ALLOW_UNCONFINED"):
        env.setdefault("CG_CODEMODE_ALLOW_UNCONFINED", os.environ["CG_CODEMODE_ALLOW_UNCONFINED"])
    cfg = {"mcpServers": {MCP_NAME: {"command": python or sys.executable,
                                     "args": [os.path.join(HERE, "arms4.py"), "serve"],
                                     "env": env, "cwd": REPO}}}
    with open(out_path, "w", encoding="utf-8") as f:
        json.dump(cfg, f, indent=1)
    return out_path


def prune_writes(allowed: List[str]) -> List[str]:
    """Remove every write tool not in `allowed` from the live server. Returns the tools that remain."""
    if REPO not in sys.path:
        sys.path.insert(0, REPO)
    from canongraph import server as S
    for name in list(S.mcp._tool_manager._tools):
        # cg61: `manage` (the 7th slim tool) is a write door too; B2 is the frozen six-tool arm
        if (name in WRITE_TOOLS_ALL or name == "manage") and name not in allowed:
            S.mcp.remove_tool(name)
    return sorted(S.mcp._tool_manager._tools)


def exposure_ok(arm: str, rec: Dict[str, Any]) -> Optional[str]:
    """None when the tools the model was shown fit the arm; else the reason to void the session."""
    shown = rec.get("tools_exposed")
    if shown is None:
        return None if str(rec.get("model", "")).startswith("stub") else "no init event"
    spec = ready(arm)
    if spec["kind"] == "files":
        extra = [t for t in shown if t not in spec["builtin_tools"]]
        return f"unexpected tools {extra}" if extra else None
    mine = [t.split("__")[-1] for t in shown if t.startswith(f"mcp__{MCP_NAME}__")]
    other = [t for t in shown if not t.startswith(f"mcp__{MCP_NAME}__")]
    if other:
        return f"non-MCP tools shown {other[:5]}"
    if set(mine) & set(HIDDEN_ALL):
        return "hidden verb shown"
    bad = sorted(set(mine) & set(WRITE_TOOLS_ALL) - set(spec["writes"]))
    if bad:
        return f"write tools shown {bad}"
    if spec.get("tools"):                    # an arm that declares its exact tool list (B2)
        extra = sorted(set(mine) - set(spec["tools"]))
        missing = sorted(set(spec["tools"]) - set(mine))
        if extra or missing:
            return f"tools differ from the declared list: extra {extra} missing {missing}"
    return None


def serve() -> None:
    remove = [x for x in (os.environ.get("R3_REMOVE") or "").split(",") if x]
    AR3.apply_removal(remove)
    allowed = [x for x in (os.environ.get("R4_WRITES") or "").split(",") if x]
    prune_writes(allowed)
    from canongraph import server as S
    registered = S._register_write_tools

    def only_note_writes() -> None:         # serve() re-registers every write tool at startup: prune again
        registered()
        prune_writes(allowed)
    S._register_write_tools = only_note_writes
    gap = os.environ.get("R4_IMPORT_GAP_S")
    if gap:
        from canongraph import changes
        changes.IMPORT_GAP_S = int(gap)
    from canongraph import cli
    sys.argv = ["canongraph", "serve"]
    cli.main()


if __name__ == "__main__":
    if len(sys.argv) > 1 and sys.argv[1] == "serve":
        serve()
    else:
        print(__doc__)
