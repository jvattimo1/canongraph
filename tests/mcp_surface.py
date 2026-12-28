"""Test helpers for the two MCP read surfaces (cg54 Code Mode).

`CG_MCP_TOOLS=lean` (the default) registers run_script + a few direct read verbs; the other read
verbs are reachable only as `cg.<name>()` inside run_script. `CG_MCP_TOOLS=full` registers every
read verb as its own tool. Tests that assert "verb X is a read-only MCP tool" now say WHICH
surface they mean, instead of silently depending on the default.
"""
import asyncio
import contextlib
import os


def tool_map():
    import canongraph.server as S
    return {t.name: t for t in asyncio.run(S.mcp.list_tools())}


@contextlib.contextmanager
def full_surface():
    """Every read verb registered as its own tool, for the duration of the block."""
    import canongraph.server as S
    old = os.environ.get("CG_MCP_TOOLS")
    os.environ["CG_MCP_TOOLS"] = "full"
    S._register_read_tools()
    try:
        yield tool_map()
    finally:
        if old is None:
            os.environ.pop("CG_MCP_TOOLS", None)
        else:
            os.environ["CG_MCP_TOOLS"] = old
        S._register_read_tools()


def assert_read_verb(name):
    """A read-only tool on the full surface AND reachable on the default (lean) one — directly or
    as a run_script binding."""
    from canongraph.codemode import registry as R
    with full_surface() as tools:
        assert name in tools, name
        assert tools[name].annotations.readOnlyHint is True, name
    lean = tool_map()
    assert name in lean or name in R.bindings(), name
