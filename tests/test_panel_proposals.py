"""cg137 in-app approval: a client that cannot ask the person (no MCP elicitation) PROPOSES a panel;
only the app's routes approve it. All data invented (tests/codemode2_fixture.py)."""
import asyncio

import pytest

from tests.codemode2_fixture import build
from canongraph import panels as P
from tests.test_panels import REC, PARAMS, TABLE, Ctx, d, recipe  # noqa: F401


@pytest.fixture()
def mem(tmp_path, monkeypatch):
    S, ents = build(tmp_path, monkeypatch)
    monkeypatch.delenv("CG_AGENT_REMOVALS", raising=False)
    yield S
    monkeypatch.setenv("CG_MCP_TOOLS", "lean")
    S._register_read_tools()
    S._reset_backend()


def call(S, mode, monkeypatch, tool, a, ctx=None):
    from canongraph import slim
    monkeypatch.setenv("CG_MCP_TOOLS", mode)
    S._register_read_tools()
    S._register_write_tools()
    if mode == "slim":
        return asyncio.run(slim.manage_tool(tool, a, None, ctx))
    return asyncio.run(S.mcp._tool_manager._tools[tool].fn(ctx=ctx, **a))


@pytest.fixture()
def client(mem):
    from starlette.testclient import TestClient
    from canongraph.server_rest import build_rest_app
    return TestClient(build_rest_app())


@pytest.mark.parametrize("mode", ["lean", "slim"])
def test_no_elicitation_records_a_proposal_not_a_panel(mem, monkeypatch, mode):
    recipe(mem)
    out = call(mem, mode, monkeypatch, "panel_save", d(), None)
    assert "open CanonGraph" in str(out) and "Overview to approve it" in str(out)
    assert mem.panels()["count"] == 0                      # never shown as a panel
    pend = P.pending(mem._store())
    assert len(pend) == 1 and pend[0]["name"] == "rev-table" and pend[0]["title"] == "Revenue"
    assert "table" in pend[0]["shows"] and '"rev"' in pend[0]["runs"]


def test_with_elicitation_nothing_changes(mem, monkeypatch):
    recipe(mem)
    ctx = Ctx()
    call(mem, "lean", monkeypatch, "panel_save", d(), ctx)
    assert mem.panels()["count"] == 1 and P.pending(mem._store()) == []
    monkeypatch.setenv("CG_AGENT_REMOVALS", "allow")
    call(mem, "lean", monkeypatch, "panel_save", d(name="other"), None)
    assert mem.panels()["count"] == 2 and P.pending(mem._store()) == []


def test_removal_without_elicitation_stays_refused(mem, monkeypatch):
    recipe(mem)
    call(mem, "lean", monkeypatch, "panel_save", d(), Ctx())
    out = call(mem, "lean", monkeypatch, "panel_remove", {"name": "rev-table"}, None)
    assert "remove the panel themselves" in str(out) and mem.panels()["count"] == 1


def test_a_bad_proposal_is_refused_like_a_bad_save(mem, monkeypatch):
    recipe(mem)
    out = call(mem, "lean", monkeypatch, "panel_save", d(display={"type": "pie", "options": {}}), None)
    assert "error" in str(out).lower() and P.pending(mem._store()) == []
    out = call(mem, "lean", monkeypatch, "panel_save", d(recipe="ghost"), None)
    assert P.pending(mem._store()) == []
    out = call(mem, "lean", monkeypatch, "panel_save",
               d(display={"type": "table", "options": {"columns": [{"key": "nope", "label": "X"}]}}), None)
    assert "not proposed" in str(out) and P.pending(mem._store()) == []


def test_same_name_replaces_the_older_proposal(mem, monkeypatch):
    recipe(mem)
    call(mem, "lean", monkeypatch, "panel_save", d(title="First"), None)
    call(mem, "lean", monkeypatch, "panel_save", d(title="Second"), None)
    pend = P.pending(mem._store())
    assert [p["title"] for p in pend] == ["Second"]


def test_the_cap(mem, monkeypatch):
    recipe(mem)
    for i in range(P.MAX_PENDING):
        P.propose(mem._store(), "assistant", d(name=f"p{i}"))
    with pytest.raises(P.PanelError) as e:
        P.propose(mem._store(), "assistant", d(name="one-too-many"))
    assert e.value.code == "too_many_proposals" and "Overview" in str(e.value)
    P.propose(mem._store(), "assistant", d(name="p3", title="Replaced"))   # a replacement is fine
    assert len(P.pending(mem._store())) == P.MAX_PENDING
    out = call(mem, "lean", monkeypatch, "panel_save", d(name="nope"), None)
    assert "already waiting" in str(out)


def test_rest_list_preview_approve(mem, client):
    recipe(mem)
    P.propose(mem._store(), "assistant", d())
    lst = client.get("/v1/panels/proposals").json()
    assert lst["count"] == 1
    pid = lst["proposals"][0]["id"]
    pre = client.post(f"/v1/panels/proposals/{pid}/preview", json={}).json()
    assert pre["rows"] and pre["problems"] == []
    assert mem.panels()["count"] == 0                      # a preview saves nothing
    assert client.get("/v1/panels/proposals").json()["count"] == 1
    ok = client.post(f"/v1/panels/proposals/{pid}/approve", json={}).json()
    assert ok["approved"] == "rev-table"
    assert mem.panels()["count"] == 1 and client.get("/v1/panels/proposals").json()["count"] == 0
    assert client.post(f"/v1/panels/proposals/{pid}/approve", json={}).status_code == 404
    kinds = [e["_kind"] for e in P._events(mem._store(), P.ALL_KINDS)]
    assert kinds.count("panel_saved") == 1 and kinds[-1] == "panel_proposal_closed"
    assert P._events(mem._store(), (P.PROPOSAL_CLOSED,))[0]["outcome"] == "approved"


def test_rest_decline(mem, client):
    recipe(mem)
    P.propose(mem._store(), "assistant", d())
    pid = client.get("/v1/panels/proposals").json()["proposals"][0]["id"]
    assert client.post(f"/v1/panels/proposals/{pid}/decline", json={}).json() == {"declined": "rev-table"}
    assert mem.panels()["count"] == 0 and client.get("/v1/panels/proposals").json()["count"] == 0
    assert P._events(mem._store(), (P.PROPOSAL_CLOSED,))[0]["outcome"] == "declined"
    assert client.post("/v1/panels/proposals/999/decline", json={}).status_code == 404
    assert client.post("/v1/panels/proposals/x/preview", json={}).status_code == 404


def test_approval_rechecks_the_recipe(mem, client):
    recipe(mem)
    P.propose(mem._store(), "assistant", d())
    mem.recipe_remove("rev")
    pid = client.get("/v1/panels/proposals").json()["proposals"][0]["id"]
    pre = client.post(f"/v1/panels/proposals/{pid}/preview", json={}).json()
    assert pre["problems"] and pre["rows"] == []
    assert client.post(f"/v1/panels/proposals/{pid}/approve", json={}).status_code == 400
    assert mem.panels()["count"] == 0


def test_read_only_blocks_approval(mem, client, monkeypatch):
    recipe(mem)
    P.propose(mem._store(), "assistant", d())
    pid = client.get("/v1/panels/proposals").json()["proposals"][0]["id"]
    monkeypatch.setenv("CG_READ_ONLY", "1")
    assert client.post(f"/v1/panels/proposals/{pid}/approve", json={}).status_code == 403
    assert client.post(f"/v1/panels/proposals/{pid}/decline", json={}).status_code == 403


@pytest.mark.parametrize("mode", ["slim", "lean", "full"])
def test_no_agent_surface_can_approve(mem, monkeypatch, mode):
    """No MCP tool, `manage` action or script function approves, declines or lists proposals."""
    from canongraph import slim
    monkeypatch.setenv("CG_MCP_TOOLS", mode)
    mem._register_read_tools()
    mem._register_write_tools()
    names = set(mem.mcp._tool_manager._tools)
    assert not [n for n in names if "panel" in n and ("propos" in n or "approve" in n or "decline" in n)], names
    table = slim._manage_table()
    assert not [n for n in table if "panel" in n and ("propos" in n or "approve" in n or "decline" in n)], list(table)
    recipe(mem)
    P.propose(mem._store(), "assistant", d())
    out = asyncio.run(slim.manage_tool("panel_approve", {"id": 1}, None, Ctx()))
    assert mem.panels()["count"] == 0 and "panel_approve" in out    # unknown action: the help text
    from canongraph.codemode import registry
    assert "panel_approve" not in str(getattr(registry, "FUNCTIONS", ""))


def test_a_proposal_that_names_a_redacted_document_is_withheld(mem, client):
    recipe(mem)
    docs = mem._store().query("SELECT doc_id FROM document ORDER BY doc_id")
    assert docs
    doc_id = docs[0]["doc_id"]
    P.propose(mem._store(), "assistant", d(title=f"About {doc_id}", description=f"from {doc_id}"))
    assert len(P.pending(mem._store())) == 1
    mem.redact(doc_id)
    pend = client.get("/v1/panels/proposals").json()["proposals"]
    assert len(pend) == 1 and pend[0]["withheld"] and doc_id not in str(pend[0])
    assert client.post(f"/v1/panels/proposals/{pend[0]['id']}/approve", json={}).status_code == 400
    assert client.post(f"/v1/panels/proposals/{pend[0]['id']}/preview", json={}).status_code == 400
    assert mem.panels()["count"] == 0


def test_the_reserved_name(mem):
    recipe(mem)
    with pytest.raises(P.PanelError):
        P.validate_definition(d(name="proposals"))


def test_an_invalid_proposal_event_is_refused_by_the_log(mem):
    recipe(mem)
    with pytest.raises(Exception):
        P._append(mem._store(), "assistant", P.PROPOSED, {"name": "x", "actor": "a", "at": "t",
                                                          "title": "<b>", "recipe": "rev",
                                                          "display": TABLE})
    with pytest.raises(Exception):
        P._append(mem._store(), "person", P.PROPOSAL_CLOSED, {"name": "x", "actor": "a", "at": "t",
                                                              "proposal": 1, "outcome": "maybe"})
