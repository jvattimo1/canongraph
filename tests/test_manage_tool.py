"""cg61: the `manage` tool - the write / admin verbs behind one compact slim tool."""
import asyncio
import json
import os
import re

import pytest

pytest.importorskip("quickjs")

from tests import slim_fixture  # noqa: E402

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


@pytest.fixture()
def S(tmp_path, monkeypatch):
    S = slim_fixture.build(tmp_path, monkeypatch)
    S._tmp = tmp_path
    yield S
    monkeypatch.setenv("CG_MCP_TOOLS", "lean")
    S._register_read_tools()
    S._reset_backend()


def call(S, name, args):
    res = asyncio.run(S.mcp.call_tool(name, args))
    content = res[0] if isinstance(res, tuple) else res
    return "".join(getattr(c, "text", "") for c in content)


def manage(S, action, args=None, **kw):
    a = {"action": action}
    if args is not None:
        a["args"] = args
    a.update(kw)
    return call(S, "manage", a)


def js(text):
    return json.loads(text)


# ── surface ─────────────────────────────────────────────────────────────────────────────────

def test_manage_description_is_short_and_the_list_stays_small(S):
    t = {x.name: x for x in asyncio.run(S.mcp.list_tools())}
    assert "manage" in t and len(t["manage"].description) <= 520
    assert t["manage"].annotations.readOnlyHint is False
    size = sum(len(json.dumps({"n": x.name, "d": x.description or "", "s": x.inputSchema}))
               for x in t.values())
    assert size < 0.35 * 76000, size


def test_manage_is_absent_outside_slim_and_in_read_only(S, monkeypatch):
    monkeypatch.setenv("CG_READ_ONLY", "1")
    S._register_write_tools()
    assert "manage" not in {x.name for x in asyncio.run(S.mcp.list_tools())}
    monkeypatch.delenv("CG_READ_ONLY")
    S._register_write_tools()
    assert "manage" in {x.name for x in asyncio.run(S.mcp.list_tools())}
    monkeypatch.setenv("CG_MCP_TOOLS", "lean")
    S._register_read_tools()
    assert "manage" not in {x.name for x in asyncio.run(S.mcp.list_tools())}


# ── help (progressive disclosure) ───────────────────────────────────────────────────────────

def test_help_lists_every_action_and_topic_gives_arguments(S):
    out = manage(S, "help")
    for a in ("ingest_document", "schema", "purge", "delete_profile", "review_batch", "setup_apply",
              "resolve", "merge", "redact"):
        assert re.search(rf"^\s+{a} - ", out, re.M), a
    h = manage(S, "help", topic="purge")
    assert "confirm: bool = False" in h and "needs admin role" not in h and "[write" in h
    assert "needs admin role" in manage(S, "help", topic="delete_profile")
    assert "doc_id: str (required)" in manage(S, "help", topic="ingest_document")
    assert 'no action "nope"' in manage(S, "help", topic="nope")
    assert "ingest_document" in manage(S, "help", topic="ingest_doc")
    assert len(manage(S, "help", topic="ingest")) <= 2500


def test_unknown_action_and_bad_args_are_text_not_crashes(S):
    assert 'no action "frobnicate"' in manage(S, "frobnicate")
    out = manage(S, "ingest_document", {"doc_id": "x"})
    assert out.startswith("bad arguments for ingest_document") and "help" in out
    assert "bad arguments" in manage(S, "ingest_document", {"doc_id": "x", "text": "t", "bogus": 1})
    assert "JSON object" in manage(S, "get_topology", "not json")
    assert js(manage(S, "get_topology", "{}"))


# ── per family ──────────────────────────────────────────────────────────────────────────────

def test_ingest_family_then_search_finds_it(S):
    out = js(manage(S, "ingest_document", {
        "doc_id": "memo-1.md", "source": "memo-1.md",
        "text": "Marlowe Freight appointed Dara Quill as logistics lead in March."}))
    assert not out.get("error"), out
    assert "memo-1.md" in call(S, "search", {"query": "Dara Quill logistics lead"})
    p = S._tmp / "side.txt"
    p.write_text("Vessel schedule: the Corvid departs Tuesday.")
    f = js(manage(S, "ingest_file", {"path": str(p)}))
    assert not f.get("error"), f
    ev = js(manage(S, "ingest", {"events": []}))
    assert isinstance(ev, dict)


def test_read_actions_resolve_describe_topology_document(S):
    top = js(manage(S, "get_topology"))
    assert top and not top.get("error")
    assert js(manage(S, "memory_status"))
    assert js(manage(S, "list_profiles"))
    doc = js(manage(S, "get_document", {"doc_id": "note-a.md", "max_chars": 200}))
    assert not doc.get("error"), doc
    r = js(manage(S, "resolve", {"name": "Keltrin Partners", "entity_type": "Organization"}))
    assert isinstance(r, dict)
    d = manage(S, "describe_entity", {"id_or_name": "Keltrin Partners"})
    assert d and "failed" not in d[:40]
    rb = js(manage(S, "review_batch", {"item": "proposals", "size": 5}))
    assert "run_id" in rb or "count" in rb


def test_schema_and_extend_preview_only(S):
    out = manage(S, "extend", {"topology": {"vertical": "t", "entity_types": []}, "dry_run": True})
    assert "bad arguments" not in out and "failed:" not in out[:30], out
    sch = js(manage(S, "schema", {"op": "view"}))
    assert isinstance(sch, dict) and not sch.get("error"), sch
    assert "unknown schema op" in manage(S, "schema", {"op": "status"})


def test_graph_edit_family_reaches_the_verbs(S):
    for action, args in (
            ("alias", {"entity_type": "Organization", "canonical_key": "Keltrin Partners",
                       "alias_key": "Keltrin"}),
            ("merge", {"entity_type": "Organization", "winner_key": "Keltrin Partners",
                       "loser_key": "Keltrin Partners Ltd"}),
            ("retract", {"target": "entity", "entity_type": "Organization", "key": "Nobody Inc"}),
            ("prune", {"mode": "preview"}), ("prune_undo", {}),
            ("distrust", {"source_doc_id": "memo-never.md"}),
            ("propose", {"kind": "change", "change": {}, "rationale": "x"}),
            ("review_decide", {"decisions": []})):
        out = manage(S, action, args)
        assert "bad arguments" not in out and "no action" not in out, (action, out)
        assert "failed:" not in out[:80] or "Error" in out, (action, out)


def test_profile_lifecycle_and_guards(S, monkeypatch):
    for v in ("CG_DATA_DIR", "CG_TOPOLOGY", "CG_BACKEND"):
        monkeypatch.delenv(v, raising=False)
    c = js(manage(S, "create_profile", {"name": "scratch_x"}))
    assert not c.get("error"), c
    assert any("scratch_x" in json.dumps(p) for p in [js(manage(S, "list_profiles"))])
    # cg354: an AI app changes only the open project: another one is refused whatever the links, and a switch asks
    # the person (here the standing answer is "never ask", as before cg354)
    assert "Switch to scratch_x to change it" in manage(S, "delete_profile", {"name": "scratch_x"})
    from canongraph.overview import direct
    direct.save_settings(S, switch="never")
    u = js(manage(S, "use_profile", {"name": "scratch_x"}))
    assert not u.get("error"), u
    # delete without confirm only previews
    pre = js(manage(S, "delete_profile", {"name": "scratch_x"}))
    assert pre.get("confirm_required") is True
    assert "scratch_x" in json.dumps(js(manage(S, "list_profiles")))
    js(manage(S, "use_profile", {"name": "default"}))
    assert "Switch to scratch_x to change it" in manage(S, "delete_profile", {"name": "scratch_x", "confirm": True})
    js(manage(S, "use_profile", {"name": "scratch_x"}))
    done = js(manage(S, "delete_profile", {"name": "scratch_x", "confirm": True}))
    assert not done.get("error"), done


def test_destructive_guards_are_unchanged(S):
    pu = js(manage(S, "purge", {"source_doc_id": "note-a.md"}))
    assert pu.get("confirm_required") or pu.get("error") or pu.get("would_purge") is not None, pu
    assert "note-a.md" in call(S, "search", {"query": "incumbent payroll provider"})
    red = js(manage(S, "redact", {"doc_id": "note-b.md"}))
    assert isinstance(red, dict)
    assert not red.get("error"), red


def test_setup_actions(S):
    a = manage(S, "setup_apply", {"action": "nonexistent_step"})
    assert a and "bad arguments" not in a


# ── gates ───────────────────────────────────────────────────────────────────────────────────

def test_writer_role_and_admin_role_are_enforced(S, monkeypatch):
    monkeypatch.setattr(S, "_role_allows", lambda role: role == "reader")
    out = manage(S, "ingest_document", {"doc_id": "x.md", "text": "t"})
    assert "forbidden" in out and "writer" in out
    out = manage(S, "create_profile", {"name": "nope_y"})
    assert "forbidden" in out and "admin" in out
    assert "nope_y" not in json.dumps(js(manage(S, "list_profiles")))


def test_lock_memories_refuses_admin_verbs_but_not_data_writes(S, monkeypatch):
    monkeypatch.setenv("CANONGRAPH_LOCK_MEMORIES", "1")
    assert "CANONGRAPH_LOCK_MEMORIES" in manage(S, "create_profile", {"name": "lock_z"})
    assert "CANONGRAPH_LOCK_MEMORIES" in manage(S, "delete_profile", {"name": "x", "confirm": True})
    ok = js(manage(S, "ingest_document", {"doc_id": "l.md", "text": "locked but writable"}))
    assert not ok.get("error")


def test_read_only_mode_refuses_writes_at_the_call(S, monkeypatch):
    monkeypatch.setenv("CG_READ_ONLY", "1")
    out = manage(S, "ingest_document", {"doc_id": "ro.md", "text": "nope"})
    assert "CG_READ_ONLY" in out
    assert js(manage(S, "get_topology"))             # reads still work


def test_old_names_point_at_manage(S):
    for n in ("ingest", "resolve", "review_batch", "setup_apply", "purge"):
        with pytest.raises(Exception) as e:
            asyncio.run(S.mcp.call_tool(n, {}))
        assert f'manage(action="{n}"' in str(e.value)


def test_result_is_capped(S, monkeypatch):
    monkeypatch.setenv("CG_SLIM_MANAGE_CHARS", "600")
    out = manage(S, "get_topology")
    assert len(out) <= 800 and ("cap 600" in out or len(out) < 600)


# ── skills ──────────────────────────────────────────────────────────────────────────────────

def _skill_actions():
    names = set()
    for d in sorted(os.listdir(os.path.join(REPO, "skills"))):
        f = os.path.join(REPO, "skills", d, "SKILL.md")
        if os.path.isfile(f):
            names |= {m for m in re.findall(r'manage\(action="([a-z_]+)"', open(f).read())}
    return names


def test_every_manage_action_a_skill_names_exists(S):
    from canongraph import slim
    table = slim._manage_table()
    named = _skill_actions()
    assert named, "skills should reference manage(action=...)"
    assert named - {"help"} <= set(table), named - set(table)


def test_every_tool_a_skill_calls_exists_on_slim(S):
    """Each tool-like verb in a skill is a slim tool, a manage action, or a run_script binding."""
    from canongraph import slim
    from canongraph.codemode import registry
    slim_tools = {x.name for x in asyncio.run(S.mcp.list_tools())}
    ok = slim_tools | set(slim._manage_table()) | set(registry.REGISTRY) | {"tables", "query"}
    verbs = set()
    for d in os.listdir(os.path.join(REPO, "skills")):
        f = os.path.join(REPO, "skills", d, "SKILL.md")
        if os.path.isfile(f):
            verbs |= set(re.findall(r"`(?:mcp__\w+__)?([a-z_]+)\(", open(f).read()))
    known = (set(S._RETIRED_MCP_TOOLS) | {fn.__name__ for fn, _ in S._WRITE_TOOLS})
    for v in verbs & known:
        assert v in ok, v


# ── stdio smoke: capture -> ingest -> search on the default surface ─────────────────────────

def test_stdio_skill_flow_capture_ingest_search(tmp_path):
    from mcp import ClientSession, StdioServerParameters
    from mcp.client.stdio import stdio_client
    home = str(tmp_path / "home")
    os.makedirs(home)
    env = {"PATH": os.environ.get("PATH", ""), "HOME": os.environ.get("HOME", "/tmp"),
           "PYTHONPATH": REPO, "CANONGRAPH_HOME": home, "CG_CONDUCTOR": "off",
           "CG_ONNX_THREADS": "2", "CG_BACKEND": "embedded"}
    # off macOS run_script needs this opt-in (tests/conftest.py), and the server is a child
    # process with its own environment: without it the child registers the 53-tool list
    if os.environ.get("CG_CODEMODE_ALLOW_UNCONFINED"):
        env["CG_CODEMODE_ALLOW_UNCONFINED"] = os.environ["CG_CODEMODE_ALLOW_UNCONFINED"]
    import sys

    async def flow():
        params = StdioServerParameters(command=sys.executable, args=["-m", "canongraph.cli", "serve"],
                                       env=env, cwd=REPO)
        async with stdio_client(params) as (rd, wr):
            async with ClientSession(rd, wr) as s:
                await s.initialize()
                names = {t.name for t in (await s.list_tools()).tools}
                txt = lambda r: "".join(getattr(c, "text", "") for c in r.content)
                top = txt(await s.call_tool("manage", {"action": "get_topology"}))
                ing = txt(await s.call_tool("manage", {"action": "ingest_document", "args": {
                    "doc_id": "capture/1.md", "source": "capture",
                    "text": "Harlow Rigging chose Pelham Dock as its northern depot."}}))
                hit = txt(await s.call_tool("search", {"query": "Pelham Dock northern depot"}))
                return names, top, ing, hit
    names, top, ing, hit = asyncio.run(asyncio.wait_for(flow(), 240))
    assert "manage" in names and "ingest" not in names and len(names) == 7
    assert top and '"error"' not in top[:20]
    assert "capture/1.md" in hit, (ing, hit)


def test_handoff_prompts_tell_a_slim_agent_where_the_verbs_went():
    from canongraph import handoff
    class T:
        entities = []
        relationships = []
    for p in (handoff.build_extraction_prompt("mem", "d.md", T()),
              handoff.build_topology_prompt("mem", "d.md", T())):
        assert 'manage(action="resolve"' in p
