"""cg60 slim surface: ~6 tools, short descriptions, hard payload caps, `remember`, modes."""
import asyncio
import json
import re

import pytest

pytest.importorskip("quickjs")

from tests import slim_fixture  # noqa: E402


@pytest.fixture()
def S(tmp_path, monkeypatch):
    S = slim_fixture.build(tmp_path, monkeypatch)
    yield S
    monkeypatch.setenv("CG_MCP_TOOLS", "lean")
    S._register_read_tools()
    S._reset_backend()


def tools(S):
    return {t.name: t for t in asyncio.run(S.mcp.list_tools())}


def call(S, name, args):
    res = asyncio.run(S.mcp.call_tool(name, args))
    content = res[0] if isinstance(res, tuple) else res
    return "".join(getattr(c, "text", "") for c in content)


def test_default_surface_is_six_tools():
    import os
    from canongraph.codemode import registry
    old = os.environ.pop("CG_MCP_TOOLS", None)
    try:
        assert registry.surface_mode() == "slim"
    finally:
        if old is not None:
            os.environ["CG_MCP_TOOLS"] = old


def test_slim_lists_exactly_the_seven_tools(S):
    t = tools(S)
    assert set(t) == {"search", "read", "what_changed", "map", "run_script", "remember", "manage"}
    for n in ("search", "read", "what_changed", "map", "remember", "manage"):
        assert len(t[n].description) <= 420, n
    assert t["search"].annotations.readOnlyHint and t["remember"].annotations.readOnlyHint is False
    assert t["run_script"].annotations.readOnlyHint is True


def test_slim_list_is_far_smaller_than_lean_and_full(S, monkeypatch):
    def size():
        return sum(len(json.dumps({"n": t.name, "d": t.description or "", "s": t.inputSchema}))
                   for t in tools(S).values())
    slim = size()
    monkeypatch.setenv("CG_MCP_TOOLS", "lean")
    S._register_read_tools()
    lean = size()
    monkeypatch.setenv("CG_MCP_TOOLS", "full")
    S._register_read_tools()
    full = size()
    assert slim < 0.35 * lean < full, (slim, lean, full)


def test_modes_switch_back_and_forth(S, monkeypatch):
    for mode, expect in (("lean", {"describe_entity", "ingest", "run_script"}),
                         ("full", {"neighbors", "ingest", "run_script"}),
                         ("slim", {"search", "map", "remember"})):
        monkeypatch.setenv("CG_MCP_TOOLS", mode)
        S._register_read_tools()
        got = set(tools(S))
        assert expect <= got, (mode, expect - got)
        assert ("ingest" in got) == (mode != "slim")
        assert ("remember" in got) == (mode == "slim")
        assert ("manage" in got) == (mode == "slim")
        assert ("map" in got) == (mode == "slim")


def test_search_is_one_line_per_hit_under_the_cap(S):
    out = call(S, "search", {"query": "payroll Keltrin", "k": 8})
    lines = out.splitlines()
    assert lines[0].startswith('search "payroll Keltrin"') and len(lines) >= 4
    assert len(out) <= 6000
    for ln in lines[1:]:
        assert re.match(r"^\d+\. \[[0-9a-f]{8}\] \S+", ln), ln
    assert re.search(r"register\.pdf · p\.\d", out) or "register.pdf" in out


def test_search_cap_holds_for_many_big_hits(S, monkeypatch):
    for i in range(30):
        S.ingest_document(f"big-{i}.md", ("payroll " * 60 + f"unique{i} ") * 20, source=f"big-{i}.md")
    monkeypatch.setenv("CG_SLIM_SEARCH_CHARS", "1800")
    out = call(S, "search", {"query": "payroll", "k": 20})
    assert len(out) <= 1800, len(out)
    assert out.splitlines()[0].startswith("search")


def test_expand_returns_the_full_passage_by_id(S):
    out = call(S, "search", {"query": "incumbent payroll provider"})
    hid = re.search(r"\[([0-9a-f]{8})\] note-a\.md", out).group(1)
    full = call(S, "search", {"query": "", "expand": [hid]})
    assert "Orvana Shared Services is the incumbent payroll provider." in full
    assert "Keltrin Partners takes over" in full
    assert "not found" in call(S, "search", {"query": "", "expand": ["deadbeef"]})
    assert "not a passage id" in call(S, "search", {"query": "", "expand": ["zz"]})


def test_search_doc_filter(S):
    out = call(S, "search", {"query": "payroll", "doc": "note-a.md"})
    assert all("note-a.md" in ln for ln in out.splitlines()[1:])


def test_what_changed_is_capped_text(S, monkeypatch):
    out = call(S, "what_changed", {})
    assert "next time: since=" in out
    monkeypatch.setenv("CG_SLIM_CHANGES_CHARS", "600")
    assert len(call(S, "what_changed", {})) <= 600


def test_run_script_renders_compact_and_capped(S, monkeypatch):
    out = call(S, "run_script", {"code": "const r = await cg.search({query:'payroll', top_k:3});"
                                         "return r.passages.map(p => p.doc_id)"})
    assert out.startswith("[") and "cites:" in out
    assert "chunk_id" not in out and "char_start" not in out and "notice" not in out
    monkeypatch.setenv("CG_SLIM_SCRIPT_CHARS", "800")
    big = call(S, "run_script", {"code": "return Array.from({length: 2000}, (_, i) => 'row ' + i)"})
    assert len(big) <= 800 + 400 and "cap" in big
    err = call(S, "run_script", {"code": "return nope.x"})
    assert err.startswith("script error")


def test_run_script_keeps_every_read_binding(S):
    from canongraph.codemode import registry
    out = call(S, "run_script", {"code": "return Object.keys(cg).sort()"})
    names = json.loads(out.split("\ncites")[0])
    assert {"describe_entity", "neighbors", "query", "tables", "search", "get_document"} <= set(names)
    assert set(names) == set(registry.bindings())


def test_remember_saves_a_searchable_note(S):
    out = call(S, "remember", {"text": "We agreed Keltrin takes payroll in month three.",
                               "title": "Payroll decision"})
    assert out.startswith("saved notes/payroll-decision-")
    hits = call(S, "search", {"query": "Keltrin takes payroll in month three"})
    assert "notes/payroll-decision-" in hits
    assert call(S, "remember", {"text": "  "}).startswith("remember needs")


def test_remember_is_gone_in_read_only_mode(S, monkeypatch):
    monkeypatch.setenv("CG_READ_ONLY", "1")
    S._register_write_tools()
    try:
        assert "remember" not in tools(S)
    finally:
        monkeypatch.delenv("CG_READ_ONLY")
        S._register_write_tools()
    assert "remember" in tools(S)


def test_remember_refuses_without_the_writer_role(S, monkeypatch):
    monkeypatch.setattr(S, "_role_allows", lambda role: False)
    S._register_write_tools()
    S.mcp.remove_tool("remember")
    S._register_write_tools()
    out = call(S, "remember", {"text": "x"})
    assert "forbidden" in out


def test_old_write_tool_names_get_a_helpful_refusal(S):
    with pytest.raises(Exception) as e:
        asyncio.run(S.mcp.call_tool("ingest", {"events": []}))
    assert "slim" in str(e.value) and 'manage(action="ingest"' in str(e.value)


def test_instructions_teach_search_read_cite(S):
    ins = S.mcp._mcp_server.instructions
    assert "search" in ins and "read" in ins and "cite" in ins and "map" in ins and len(ins) < 900


def test_the_http_engine_server_keeps_the_lean_surface(S, monkeypatch):
    """The slim default is for stdio agents; the engine's HTTP door (curator, app) keeps review_*."""
    monkeypatch.delenv("CG_MCP_TOOLS", raising=False)
    monkeypatch.setenv("CG_ALLOW_ANONYMOUS", "1")
    S.build_http_app()
    names = set(tools(S))
    assert {"review_batch", "review_decide", "ingest"} <= names and "map" not in names
    monkeypatch.setenv("CG_MCP_TOOLS", "slim")
    S._register_read_tools()


# ── cg92: the same text held in two files ────────────────────────────────────────────────────

TWIN = ("The Brindle logistics agreement runs for an initial term of three years and renews for "
        "successive one year terms unless either party gives ninety days written notice. ") * 3


def test_identical_text_in_two_files_is_one_hit_that_names_both(S):
    S.ingest_document("contracts/brindle.md", TWIN, source="contracts/brindle.md")
    S.ingest_document("copies/brindle (copy).md", TWIN, source="copies/brindle (copy).md")
    out = call(S, "search", {"query": "Brindle logistics agreement initial term", "k": 8})
    hits = [ln for ln in out.splitlines() if re.match(r"^\d+\. \[", ln)]
    ids = [re.match(r"^\d+\. \[([0-9a-f]{8})\]", ln).group(1) for ln in hits]
    assert len(ids) == len(set(ids))                       # no passage is listed twice
    twin = [ln for ln in hits if "brindle" in ln]
    assert len(twin) == 1 and "also in:" in twin[0]
    assert "contracts/brindle.md" in twin[0] and "copies/brindle (copy).md" in twin[0]


def test_expanding_text_held_in_two_files_names_both(S):
    S.ingest_document("contracts/brindle.md", TWIN, source="contracts/brindle.md")
    S.ingest_document("copies/brindle (copy).md", TWIN, source="copies/brindle (copy).md")
    out = call(S, "search", {"query": "Brindle logistics agreement initial term"})
    hid = re.search(r"\[([0-9a-f]{8})\] \S*brindle", out).group(1)
    full = call(S, "search", {"query": "", "expand": [hid]})
    assert "initial term of three years" in full
    assert "contracts/brindle.md" in full and "copies/brindle (copy).md" in full
    assert "same text also in" in full


# ── cg92: the document list is whole (paged) and can be narrowed by name ─────────────────────

def test_the_document_list_pages_through_every_document(S):
    for i in range(140):
        S.ingest_document(f"room/{i:03d} Harrow statement of work {i}.md", f"Statement {i}.",
                          source=f"room/{i:03d} Harrow statement of work {i}.md")
    first = call(S, "read", {})
    total = int(re.match(r"(\d+) document\(s\)", first).group(1))
    assert total >= 146 and "60+" not in first
    seen, cursor, pages = [], 0, 0
    while True:
        out = call(S, "read", {"cursor": cursor})
        seen += [ln for ln in out.splitlines()[1:] if ln and not ln.startswith("(")]
        m = re.search(r"read\(cursor=(\d+)\)", out)
        pages += 1
        if not m or pages > 20:
            break
        cursor = int(m.group(1))
    assert len(seen) == total == len(set(seen)) and pages >= 2


def test_the_document_list_narrows_by_part_of_a_name(S):
    for i in range(70):
        S.ingest_document(f"room/{i:03d} Harrow statement of work {i}.md", f"Statement {i}.",
                          source=f"room/{i:03d} Harrow statement of work {i}.md")
    S.ingest_document("room/Harrow amendment 2.md", "Amendment.", source="room/Harrow amendment 2.md")
    out = call(S, "read", {"at": "harrow amendment"})
    assert out.startswith("1 of ") and "room/Harrow amendment 2.md" in out
    assert "statement of work" not in out
    none = call(S, "read", {"at": "no such name anywhere"})
    assert none.startswith("0 of ")
