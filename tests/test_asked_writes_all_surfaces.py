"""s5: the writes in slim.ASKED_WRITES ask the person on the lean and full tool sets too (the
engine's HTTP MCP endpoint serves the lean set), through one shared rule, `slim.needs_person`."""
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
    def __init__(self, allow=True):
        self.allow, self.asked = allow, []

    async def elicit(self, message, schema):
        self.asked.append(message)
        return type("R", (), {"action": "accept", "data": schema(allow=self.allow)})()


def _call(S, tool, ctx, **kw):
    return asyncio.run(S.mcp._tool_manager._tools[tool].fn(ctx=ctx, **kw))


ASKS = {
    "distrust": dict(actor="invented-bot"),
    "alias": dict(entity_type="organization", canonical_key="Invented Co", alias_key="Other Co"),
    "prune": dict(),
    "create_profile": dict(name="invented-new"),
    "setup_apply": dict(action="note", args={"text": "x"}),
    "ingest_file": dict(path="/invented-folder/other/report.txt"),
    "review_decide": dict(decisions=[{"id": "e:1", "decision": "accept", "reason": "r"}]),
    "promote_property": dict(entity_type="person", property="role", to="role", rel="has"),
    "unify_property": dict(entity_type="person", canonical="role", aliases=["title"]),
}


def test_the_registered_tools_cover_the_shared_list(S):
    from canongraph import slim
    registered = set(S.mcp._tool_manager._tools)
    for name in slim.ASKED_WRITES:
        if name in ("schema",):
            continue
        assert name in registered or name in ("extend",), name


@pytest.mark.parametrize("name", list(ASKS))
@pytest.mark.parametrize("ctx", [None, _Ctx(allow=False)])
def test_refused_without_the_persons_yes(S, name, ctx):
    out = _call(S, name, ctx, **ASKS[name])
    assert "error" in out and ("needs the user's own yes" in out["error"] or "said no" in out["error"]), out


def test_the_person_is_asked_and_yes_goes_on(S):
    ctx = _Ctx()
    out = _call(S, "create_profile", ctx, **{"name": "invented-new"})
    assert len(ctx.asked) == 1 and "invented-new" in ctx.asked[0]
    assert "needs the user's own yes" not in str(out)


def test_owner_switch_and_dry_runs_do_not_ask(S, monkeypatch):
    ctx = _Ctx()
    _call(S, "prune", ctx, mode="preview")
    _call(S, "promote_property", ctx, entity_type="person", property="role", to="role", rel="has",
          dry_run=True)
    assert ctx.asked == []
    monkeypatch.setenv("CG_AGENT_REMOVALS", "allow")
    _call(S, "distrust", ctx, actor="invented-bot")
    assert ctx.asked == []


def test_a_curation_run_is_not_asked(S):
    from canongraph.curator import tokens
    ctx = _Ctx()
    tok = tokens.CURRENT.set(tokens.Grant("curator", "writer", "curator", None, None, 9e12, "r1"))
    try:
        out = _call(S, "review_decide", ctx,
                    decisions=[{"id": "e:1", "decision": "accept", "reason": "r"}])
    finally:
        tokens.CURRENT.reset(tok)
    assert ctx.asked == [] and "needs the user's own yes" not in str(out)
