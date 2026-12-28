"""D1 per-user authorization roles: a token's role (reader < writer < admin) gates what it can do.
CG_TOKENS='alice:tokA:admin,bob:tokB:writer,carol:tokC:reader'. Roles apply on the shared HTTP
surface; local/stdio (no bound role) is unrestricted. Backward-compat: a role-less token = admin."""
import json
import os

import pytest
from starlette.testclient import TestClient

from canongraph.server import build_http_app


@pytest.fixture()
def home(tmp_path, monkeypatch):
    monkeypatch.setenv("CANONGRAPH_HOME", str(tmp_path / "cg"))
    for v in ("CG_TOPOLOGY", "CG_DATA_DIR", "CG_BACKEND", "CANONGRAPH_PROFILE",
              "CG_TOKENS", "CG_AUTH_TOKEN", "CG_READ_ONLY", "CANONGRAPH_LOCK_MEMORIES"):
        monkeypatch.delenv(v, raising=False)
    import canongraph.server as S
    S._reset_backend()
    yield
    S._reset_backend()


# ── parsing + the role ladder ─────────────────────────────────────────────────────────────────

def test_roles_parsed_and_default_writer(monkeypatch):
    import canongraph.server as S
    monkeypatch.setenv("CG_TOKENS", "alice:tokA:admin,bob:tokB:writer,carol:tokC:reader,dave:tokD")
    t = S._load_tokens()
    # A per-user token with no explicit role defaults to WRITER (fail-safe, D1 review #1) — a
    # forgotten :role must NOT silently grant admin/delete_profile. Explicit :admin is required.
    assert t == {"tokA": ("alice", "admin"), "tokB": ("bob", "writer"),
                 "tokC": ("carol", "reader"), "tokD": ("dave", "writer")}   # role-less => writer


def test_unknown_role_downgraded_to_reader(monkeypatch):
    import canongraph.server as S
    monkeypatch.setenv("CG_TOKENS", "eve:tokE:superuser")     # typo/bogus role
    assert S._load_tokens()["tokE"].role == "reader"          # least privilege, not admin


def test_role_allows_ladder():
    import canongraph.server as S
    def with_role(r, need):
        tok = S._REQUEST_ROLE.set(r)
        try:
            return S._role_allows(need)
        finally:
            S._REQUEST_ROLE.reset(tok)
    assert with_role("reader", "writer") is False
    assert with_role("writer", "writer") is True
    assert with_role("writer", "admin") is False
    assert with_role("admin", "admin") is True
    assert S._role_allows("admin") is True                    # unbound (local) => unrestricted


# ── MCP tool enforcement (the registration guard) ─────────────────────────────────────────────

def test_mcp_write_tools_role_guarded(home):
    import canongraph.server as S
    from canongraph import profile as P
    P.create_profile("default"); P.set_active_profile("default")
    S._reset_backend()
    ev = [{"kind": "entity", "entity_type": "person", "entity_key": "Z",
           "payload": {"properties": {"name": "Z"}}}]
    # Re-register so the guarded wrappers are installed, then drive the registered tool functions.
    S._register_write_tools()
    import asyncio as _aio

    def _sync(fn):                  # a write tool may ask the person first, so it may be async
        def call(*args, **kw):
            r = fn(*args, **kw)
            return _aio.run(r) if _aio.iscoroutine(r) else r
        return call
    ingest = _sync(S.mcp._tool_manager._tools["ingest"].fn)
    use_profile = _sync(S.mcp._tool_manager._tools["use_profile"].fn)
    extend = _sync(S.mcp._tool_manager._tools["extend"].fn)
    # A non-additive spec (drops every entity) — irrelevant to the role check itself: reader/writer
    # must be blocked by the GUARD before `extend` ever parses this, so its content doesn't matter.
    bogus_topology = "vertical: x\nentities: []\nrelationships: []\n"

    reader = S._REQUEST_ROLE.set("reader")
    try:
        assert "forbidden" in ingest(ev).get("error", "")          # reader can't write
        assert "forbidden" in extend(bogus_topology, dry_run=True).get("error", "")
    finally:
        S._REQUEST_ROLE.reset(reader)

    writer = S._REQUEST_ROLE.set("writer")
    try:
        assert ingest(ev)["appended"] == 1                          # writer CAN write data
        import asyncio as _aio                                    # cg354: use_profile may ask the person: async
        r = use_profile("default")
        r = _aio.run(r) if _aio.iscoroutine(r) else r
        assert "forbidden" in r.get("error", "")                    # ...but not memory-admin
        assert "forbidden" in extend(bogus_topology, dry_run=True).get("error", "")  # extend is admin-only too
    finally:
        S._REQUEST_ROLE.reset(writer)

    admin = S._REQUEST_ROLE.set("admin")
    try:
        r = use_profile("default")
        r = _aio.run(r) if _aio.iscoroutine(r) else r
        assert "error" not in r                                      # admin CAN switch memories
        out = extend(bogus_topology, dry_run=True)
        assert "forbidden" not in (out.get("error") or "")           # admin's call actually ran
    finally:
        S._REQUEST_ROLE.reset(admin)


# ── REST enforcement ──────────────────────────────────────────────────────────────────────────

def test_rest_reader_cannot_write_writer_can(home, monkeypatch):
    monkeypatch.setenv("CG_TOKENS", "carol:tokC:reader,bob:tokB:writer")
    client = TestClient(build_http_app())
    body = {"events": []}
    # reader: 403 on a write route, but 200-ish (not 403) on a read route
    assert client.post("/api/v1/ingest", headers={"Authorization": "Bearer tokC"},
                       json=body).status_code == 403
    assert client.get("/api/v1/topology",
                      headers={"Authorization": "Bearer tokC"}).status_code != 403
    # writer: not forbidden on the write route
    assert client.post("/api/v1/ingest", headers={"Authorization": "Bearer tokB"},
                       json=body).status_code != 403


def test_middleware_binds_role_into_downstream_context():
    """D1 review #2: BearerAuthMiddleware binds _REQUEST_ROLE so the downstream app (where FastMCP
    runs the sync tool, and where _role_guarded reads the role at call time) sees the authenticated
    role. This is the propagation the MCP guard depends on — verified end-to-end at the ASGI layer."""
    import asyncio
    import canongraph.server as S
    seen = {}

    async def app(scope, receive, send):
        seen["role"] = S._REQUEST_ROLE.get()           # exactly what _role_guarded reads
        seen["allows_write"] = S._role_allows("writer")
        await S.BearerAuthMiddleware._json(send, 200, {"ok": True})

    mw = S.BearerAuthMiddleware(app, {"tokR": S._Principal("carol", "reader")})
    scope = {"type": "http", "path": "/api/v1/x",
             "headers": [(b"authorization", b"Bearer tokR")]}

    async def recv():
        return {"type": "http.request", "body": b""}

    async def send(_m):
        pass

    asyncio.run(mw(scope, recv, send))
    assert seen["role"] == "reader"                    # role reached the tool-execution context
    assert seen["allows_write"] is False               # ...and the guard would deny a write there


def test_local_stdio_unrestricted(home):
    """No bound role (local/stdio) => full access; the guards are no-ops."""
    import canongraph.server as S
    from canongraph import profile as P
    P.create_profile("default"); P.set_active_profile("default")
    S._reset_backend(); S._register_write_tools()
    ingest = S.mcp._tool_manager._tools["ingest"].fn
    out = ingest([{"kind": "entity", "entity_type": "person", "entity_key": "L",
                   "payload": {"properties": {"name": "L"}}}])
    import asyncio
    if asyncio.iscoroutine(out):          # a write that may have to ask the person is async
        out = asyncio.run(out)
    assert out["appended"] == 1
