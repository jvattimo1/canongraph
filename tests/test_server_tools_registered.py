"""The MCP surface — exactly these tools, nothing else (Phase 2 consolidation: 58 → 35).

The rule the surface was cut by: every tool a skill or hook names stays; the rest stays only if an
agent genuinely needs it. Everything removed still exists as a Python function (REST, the CLI and
other verbs call it) and is listed with its replacement in `server._RETIRED_MCP_TOOLS`.

cg60: THREE surfaces. The product default is `slim` (search / read / what_changed / map /
run_script / remember — tests/test_slim_surface.py); this file pins the other two.

cg54 Code Mode: surfaces from one registry (canongraph/codemode/registry.py).
`CG_MCP_TOOLS=lean` (the pre-cg60 default) = run_script + the direct read verbs + every write tool; the
other read verbs are reachable only as `cg.<name>()` inside run_script. `CG_MCP_TOOLS=full` =
every read verb (full docstrings) + run_script + every write tool, for clients that cannot use
run_script well.
"""
import asyncio
import json
import pathlib
import re

import pytest

from canongraph.server import mcp

# the 28 read verbs (full surface); every one is declared in the registry
READ_TOOLS = {"get_topology", "query", "resolve", "search", "describe_entity", "get_document",
              "list_profiles", "memory_status",
              "contradictions",  # W3-11: contradiction radar
              "provenance_query",  # W3-12: the blast radius of an origin (preview half)
              "gaps",           # W3-10: blind spots — make ABSENCE queryable
              "list_documents",  # Vault: the document/asset register view
              "neighbors",      # Phase 0.5: generic multi-hop traversal, no authored Cypher
              "answer",         # Phase 5b: a cited, grounding-checked answer (nothing persisted)
              "context_pack",   # 2.1: the cited brief for other applications (nothing persisted)
              "observations", "observation_at",  # Graph 2.0 A4: cited figures on an entity
              "tables",         # 3.0: list / read / aggregate / SQL over extracted tables (cited)
              "review_batch",   # cg32: a review batch for the agent reviewer (/canongraph:review)
              "what_changed",   # cg49: what the newest documents changed (cited)
              "list_calls", "get_call",   # cg50: calls and transcripts (minute-cited)
              "figures", "sql", "grep",   # cg74: cited figures / safe SQL views / text grep for scripts
              "recipes", "recipe", "help",
              "names",          # e2: the name book for one name (forms, rules, candidates)
              "panels", "panel"}   # cg135: custom panels; cg74: saved analysis recipes, on-demand type definitions
# cg54: the lean default — the commonest single calls, the review loop's batch, the memory list
# (not a binding: it names OTHER memories) and run_script for everything else
LEAN_READ_TOOLS = {"run_script", "search", "describe_entity", "get_document", "resolve",
                   "what_changed", "review_batch", "list_profiles",
                   "get_topology", "memory_status"}   # the skills' orientation / readiness calls
FULL_READ_TOOLS = READ_TOOLS | {"run_script"}
WRITE_TOOLS = {"ingest", "ingest_document",
               "ingest_file",   # Plan 3: bytes into the vault, text into the graph
               "redact", "retract", "merge", "alias",
               "propose",       # kind = change | duplicates | drift — queued for a human's review
               "prune",         # mode = apply | preview | status
               "prune_undo",
               "distrust", "purge",  # W3-12: act on an ORIGIN (reversible / destructive)
               "use_profile", "create_profile", "delete_profile",  # memory lifecycle
               "schema",  # Phase 4: the living schema — every schema verb, previewed + undoable
               "extend", "promote_property", "unify_property",  # the skills' schema names
               "setup_apply",  # the /setup skill's wizard
               "review_decide",  # cg32: the agent reviewer's decisions (recorded as the agent's)
               "names_propose",  # e2: an AI app PROPOSES two names are (not) one; the person decides
               "recipe_save", "recipe_remove",  # cg74: saved analysis recipes
               "panel_save", "panel_remove",  # cg135: custom panels (both need the person's yes)
               "overview_propose",
               "call_import",  # cg208: an AI app brings in a call from another platform (lean / full only)
               "finding_claim"}  # cg364: an AI app says it is on one finding (advice only)
# cg199: an AI app proposes a change to the Overview (a tool only on lean / full)


@pytest.fixture()
def surface(monkeypatch):
    """Switch the read surface for one test and restore the default afterwards."""
    import canongraph.server as S

    def switch(mode):
        if mode is None:
            monkeypatch.delenv("CG_MCP_TOOLS", raising=False)
        else:
            monkeypatch.setenv("CG_MCP_TOOLS", mode)
        S._register_read_tools()
        return {t.name: t for t in asyncio.run(S.mcp.list_tools())}
    yield switch
    monkeypatch.delenv("CG_MCP_TOOLS", raising=False)
    S._register_read_tools()


SLIM_TOOLS = {"search", "read", "what_changed", "map", "run_script", "remember", "manage"}


def test_all_tools_registered(surface):
    assert set(surface(None)) == SLIM_TOOLS      # the default is slim (cg60)
    names = set(surface("lean"))
    assert names == LEAN_READ_TOOLS | WRITE_TOOLS
    assert len(names) == 39     # setup_open removed; + recipe_save / recipe_remove (cg74); + names_propose (e2)
    names = set(surface("full"))
    assert names == FULL_READ_TOOLS | WRITE_TOOLS
    assert len(names) == 61     # + names, names_propose (e2); setup_open removed; (45 before cg74's six read verbs and two recipe writes) # 35 after Phase 2, + context_pack (2.1), + tables (3.0),
    #                             + review_batch / review_decide (cg32),
    #                             + observations / observation_at (Graph 2.0 A4),
    #                             + what_changed (cg49)
    #                             + list_calls / get_call (cg50)
    #                             + run_script (cg54)


def test_every_read_verb_is_reachable_in_both_modes(surface):
    """Lean drops tools, never capabilities: what is not a tool is a run_script binding."""
    from canongraph.codemode import registry as R
    lean = set(surface("lean"))
    for name in READ_TOOLS:
        assert name in lean or name in R.bindings(), name
    assert set(R.REGISTRY) - set(R.BINDING_ONLY) == READ_TOOLS and set(R.BINDING_ONLY) <= set(R.bindings())


def test_lean_direct_tools_carry_the_compact_description(surface):
    from canongraph.codemode import registry as R
    tools = surface("lean")
    for name in LEAN_READ_TOOLS - {"run_script"}:
        assert tools[name].description == R.REGISTRY[name].direct_description(), name
        assert len(tools[name].description) <= 900, name
    full = surface("full")
    assert full["search"].description.startswith("Hybrid graph-aware search")   # the docstring


def test_run_script_description_carries_the_compact_signatures_and_loads_types_on_demand(
        surface, monkeypatch):
    """cg74: the description holds a signature per binding; the full TypeScript is on demand
    (cg.help / read @api), or in the description when CG_CODEMODE_TYPES=full."""
    from canongraph.codemode import dts
    from canongraph.codemode import registry as R
    for mode in ("lean", "full"):
        desc = surface(mode)["run_script"].description
        assert dts.compact() in desc and "await cg." in desc
        assert dts.generate() not in desc and "interface Passage" not in desc
        for name in R.bindings():
            assert name in desc, name
        assert "cg.help" in desc and "@api" in desc
    monkeypatch.setenv("CG_CODEMODE_TYPES", "full")
    for mode in ("lean", "full"):
        desc = surface(mode)["run_script"].description
        assert dts.generate() in desc and "await cg." in desc


def _size(tools):
    return sum(len(json.dumps({"name": t.name, "description": t.description or "",
                               "input_schema": t.inputSchema})) for t in tools.values())


def test_the_lean_list_is_much_smaller_than_the_full_one(surface):
    """Tool descriptions are paid for in every session (measured in the cg54 report)."""
    lean, full = _size(surface("lean")), _size(surface("full"))
    assert lean < 0.6 * full, (lean, full)


def test_without_the_javascript_engine_the_surface_falls_back_to_full(surface, monkeypatch):
    import canongraph.server as S
    monkeypatch.setattr(S, "_code_mode_unavailable", lambda: "quickjs missing (simulated)")
    names = set(surface("lean"))
    assert names == READ_TOOLS | WRITE_TOOLS and "run_script" not in names


def test_retired_tools_are_gone_and_each_names_its_replacement():
    import canongraph.server as S
    names = {t.name for t in asyncio.run(mcp.list_tools())}
    assert not (set(S._RETIRED_MCP_TOOLS) & names)
    for name, replacement in S._RETIRED_MCP_TOOLS.items():
        assert callable(getattr(S, name)), f"{name}: the function itself must survive"
        assert replacement.strip(), name


def test_every_tool_a_skill_or_hook_names_is_still_registered(surface):
    """The plugin must not break: any `name(`-call or backticked tool name in skills/ or hooks/
    that was ever an MCP tool must still be one ON THE SURFACE THE SKILL IS WRITTEN FOR: `recall`
    and the hooks for the default slim surface; every other skill carries the "Tool surface" note
    and is written for the lean/full one. A read verb that is run_script-only is named in skills as
    `cg.<name>(`, which this scan does not count as a tool call (the leading `cg.` is part of the
    reference)."""
    import canongraph.server as S
    root = pathlib.Path(__file__).resolve().parents[1]
    ever = set(surface("full")) | set(S._RETIRED_MCP_TOOLS)

    def used_in(paths):
        text = "\n".join(p.read_text() for p in paths)
        return {n for n in ever if re.search(r"(`%s[`(]|(?<![.\w])%s\()" % (n, n), text)}

    skills = sorted((root / "skills").glob("*/SKILL.md"))
    hooks = [p for p in (root / "hooks").rglob("*") if p.is_file() and p.suffix in (".md", ".sh", ".json")]
    slim_files = [p for p in skills if p.parent.name == "recall"] + hooks
    full_files = [p for p in skills if p.parent.name != "recall"]
    slim = set(surface(None))
    used = used_in(slim_files)
    assert used, "found no tool references at all — the scan is broken"
    assert used <= slim, f"recall/hooks reference tools not on the slim surface: {sorted(used - slim)}"
    assert "run_script" in used, "the recall skill must teach run_script"
    lean = set(surface("lean"))
    used_full = used_in(full_files)
    assert used_full <= lean, f"skills reference tools not on the lean surface: {sorted(used_full - lean)}"
    from canongraph import slim as _slim
    manage_actions = set(_slim._manage_table())
    for p in full_files:      # cg61: a skill that writes says how to reach its verbs on slim: `manage`
        t = " ".join(p.read_text().split())
        assert "Tool surface." in t and 'manage(action="' in t, p.parent.name
        assert "--tools full" not in t, p.parent.name
        for n in used_in([p]):        # every write/admin verb it names is a manage action (or a read binding)
            assert n in manage_actions or n in S._cm_registry.REGISTRY or n in slim, (p.parent.name, n)


def test_tool_annotations_advertise_read_only_and_destructive(surface):
    tools = surface("full")
    assert tools["run_script"].annotations.readOnlyHint is True
    assert tools["run_script"].annotations.openWorldHint is False
    for n in READ_TOOLS:
        assert tools[n].annotations is not None, n
        assert tools[n].annotations.readOnlyHint is True, n
    for n in WRITE_TOOLS:
        assert tools[n].annotations.readOnlyHint is False, n
    # ingest_file CREATES (a document, and a stored file) and destroys nothing — so a compliant
    # client must NOT prompt before it.
    assert tools["ingest_file"].annotations.destructiveHint is False
    assert tools["propose"].annotations.destructiveHint is False
    for n in ("redact", "retract", "merge", "purge", "delete_profile", "schema"):
        assert tools[n].annotations.destructiveHint is True, n


def test_read_only_mode_registers_only_read_tools(monkeypatch, surface):
    # CG_READ_ONLY=1 is the first line of the blast-radius control: the write/destructive tools are
    # NOT registered, so a prompt-injection payload surfaced by `search` has no destructive tool
    # to reach. (The second line — every verb refusing at the call — is test_mcp_write_gates.py.)
    # run_script stays: it can only read (no write is a binding — test_codemode_bindings.py).
    import canongraph.server as S
    monkeypatch.setenv("CG_READ_ONLY", "1")
    S._register_write_tools()
    try:
        names = set(surface("lean"))
        assert names == LEAN_READ_TOOLS
        names = set(surface("full"))
        assert names == FULL_READ_TOOLS
        assert not (names & WRITE_TOOLS)
    finally:
        monkeypatch.delenv("CG_READ_ONLY", raising=False)
        S._register_write_tools()
    # restored
    names = set(surface("lean"))
    assert names == LEAN_READ_TOOLS | WRITE_TOOLS
