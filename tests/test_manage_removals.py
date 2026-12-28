"""cg92: an agent's removal (redact, retract, merge, purge, delete_profile) needs the PERSON's
yes — asked through the client — or the owner's standing permission. A flag the model sets is not
a yes."""
import asyncio

import pytest

from tests import slim_fixture


@pytest.fixture()
def S(tmp_path, monkeypatch):
    S = slim_fixture.build(tmp_path, monkeypatch)
    monkeypatch.delenv("CG_AGENT_REMOVALS", raising=False)
    yield S
    monkeypatch.setenv("CG_MCP_TOOLS", "lean")
    S._register_read_tools()
    S._reset_backend()


class _Ctx:
    """A client that asks its user and returns what they chose."""

    def __init__(self, action="accept", allow=True, fail=False):
        self.action, self.allow, self.fail, self.asked = action, allow, fail, []

    async def elicit(self, message, schema):
        self.asked.append(message)
        if self.fail:
            raise RuntimeError("this client has no elicitation")
        data = schema(allow=self.allow) if self.action == "accept" else None
        return type("R", (), {"action": self.action, "data": data})()


def _docs(S):
    return {d["doc_id"] for d in S._store().current_documents()}


def test_a_removal_the_model_asks_for_is_refused_without_the_person(S):
    from canongraph import slim
    out = slim.manage("redact", {"doc_id": "register.pdf"})
    assert "needs the user's own yes" in out and "Nothing was changed" in out
    assert "register.pdf" in _docs(S)
    # the model setting a confirm flag changes nothing
    out = slim.manage("delete_profile", {"name": "anything", "confirm": True})
    assert "needs the user's own yes" in out


def test_the_person_is_asked_through_the_client_and_yes_runs_it(S):
    from canongraph import slim
    ctx = _Ctx()
    out = asyncio.run(slim.manage_tool("redact", {"doc_id": "register.pdf"}, None, ctx))
    assert len(ctx.asked) == 1 and "register.pdf" in ctx.asked[0] and "Allow it?" in ctx.asked[0]
    assert "needs the user's own yes" not in out
    assert "register.pdf" not in _docs(S)


@pytest.mark.parametrize("ctx", [_Ctx(action="decline"), _Ctx(action="cancel"),
                                 _Ctx(action="accept", allow=False)])
def test_a_no_leaves_everything_as_it_was(S, ctx):
    from canongraph import slim
    out = asyncio.run(slim.manage_tool("redact", {"doc_id": "register.pdf"}, None, ctx))
    assert "The user said no" in out and "register.pdf" in _docs(S)


@pytest.mark.parametrize("ctx", [None, _Ctx(fail=True)])
def test_a_client_that_cannot_ask_gets_a_refusal_never_an_assumed_yes(S, ctx):
    from canongraph import slim
    out = asyncio.run(slim.manage_tool("redact", {"doc_id": "register.pdf"}, None, ctx))
    assert "needs the user's own yes" in out and "register.pdf" in _docs(S)


def test_the_owners_standing_permission_runs_it_without_a_question(S, monkeypatch):
    from canongraph import slim
    monkeypatch.setenv("CG_AGENT_REMOVALS", "allow")
    ctx = _Ctx()
    out = asyncio.run(slim.manage_tool("redact", {"doc_id": "register.pdf"}, None, ctx))
    assert ctx.asked == [] and "needs the user's own yes" not in out
    assert "register.pdf" not in _docs(S)


def test_other_actions_are_not_gated(S):
    from canongraph import slim
    ctx = _Ctx()
    out = asyncio.run(slim.manage_tool("memory_status", {}, None, ctx))
    assert ctx.asked == [] and '"ready"' in out
    assert "manage(action" in asyncio.run(slim.manage_tool("help", None, None, ctx))


def test_the_registered_manage_tool_is_the_asking_one(S):
    tools = {t.name: t for t in asyncio.run(S.mcp.list_tools())}
    props = tools["manage"].inputSchema["properties"]
    assert set(props) == {"action", "args", "topic"}            # the client context is not an argument
    res = asyncio.run(S.mcp.call_tool("manage", {"action": "redact", "args": {"doc_id": "register.pdf"}}))
    content = res[0] if isinstance(res, tuple) else res
    text = "".join(getattr(c, "text", "") for c in content)
    assert "needs the user's own yes" in text and "register.pdf" in _docs(S)
