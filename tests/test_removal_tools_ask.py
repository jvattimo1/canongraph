"""cg112: on the lean and full tool sets the removals (redact, retract, merge, purge,
delete_profile) are MCP tools guarded by the person's yes, not by a `confirm` the model sets."""
import asyncio

import pytest

from tests import slim_fixture


@pytest.fixture(params=["lean", "full"])
def S(request, tmp_path, monkeypatch):
    S = slim_fixture.build(tmp_path, monkeypatch, mode=request.param)
    monkeypatch.delenv("CG_AGENT_REMOVALS", raising=False)
    S._register_write_tools()
    yield S
    monkeypatch.setenv("CG_MCP_TOOLS", "lean")
    S._register_read_tools()
    S._reset_backend()


class _Ctx:
    def __init__(self, action="accept", allow=True):
        self.action, self.allow, self.asked = action, allow, []

    async def elicit(self, message, schema):
        self.asked.append(message)
        data = schema(allow=self.allow) if self.action == "accept" else None
        return type("R", (), {"action": self.action, "data": data})()


def _call(S, tool_name, ctx, **kw):
    tool = S.mcp._tool_manager._tools[tool_name]
    return asyncio.run(tool.fn(ctx=ctx, **kw))


def _docs(S):
    return {d["doc_id"] for d in S._store().current_documents()}


CALLS = {
    "redact": dict(doc_id="register.pdf"),
    "retract": dict(target="entity", entity_type="organization", key="Orvana"),
    "merge": dict(entity_type="organization", winner_key="Orvana", loser_key="Keltrin"),
    "purge": dict(actor="someone", confirm=True),
    "delete_profile": dict(name="nonexistent", confirm=True),
}


def test_all_five_are_registered_with_a_ctx_the_schema_hides(S):
    for name in CALLS:
        t = S.mcp._tool_manager._tools[name]
        assert "ctx" not in t.parameters.get("properties", {})


@pytest.mark.parametrize("name", list(CALLS))
@pytest.mark.parametrize("ctx", [None, _Ctx(action="decline")])
def test_refused_without_approval_even_with_confirm(S, name, ctx):
    before = _docs(S)
    out = _call(S, name, ctx, **CALLS[name])
    assert "error" in out and ("needs the user's own yes" in out["error"] or "said no" in out["error"])
    assert _docs(S) == before


@pytest.mark.parametrize("name", list(CALLS))
def test_runs_when_the_person_says_yes(S, name):
    ctx = _Ctx()
    out = _call(S, name, ctx, **CALLS[name])
    assert len(ctx.asked) == 1 and "Allow it?" in ctx.asked[0]
    assert "needs the user's own yes" not in str(out)
    if name == "redact":
        assert "register.pdf" not in _docs(S)


def test_owner_env_switch_runs_without_a_question(S, monkeypatch):
    monkeypatch.setenv("CG_AGENT_REMOVALS", "allow")
    ctx = _Ctx()
    _call(S, "redact", ctx, doc_id="register.pdf")
    assert ctx.asked == [] and "register.pdf" not in _docs(S)


def test_purge_and_delete_profile_previews_are_not_asked(S):
    ctx = _Ctx()
    out = _call(S, "purge", ctx, actor="someone")
    assert ctx.asked == [] and "needs the user's own yes" not in str(out)
    out = _call(S, "delete_profile", ctx, name="nonexistent")
    assert ctx.asked == []


def test_the_shared_functions_are_unguarded(S):
    """REST handlers and Python callers use these directly."""
    out = S.redact("register.pdf")
    assert "needs the user's own yes" not in str(out)
    assert "register.pdf" not in _docs(S)
