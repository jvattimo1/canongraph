"""Unit tests for the HTTP-transport Bearer auth middleware (no server/network needed)."""
import asyncio
import pytest
from canongraph.server import BearerAuthMiddleware, build_http_app


async def _call(mw, path, headers=None):
    """Drive one ASGI request through the middleware; return (status, body_dict_or_None,
    inner_called)."""
    scope = {"type": "http", "path": path, "headers": headers or []}
    sent = []

    async def receive():
        return {"type": "http.request", "body": b"", "more_body": False}

    async def send(msg):
        sent.append(msg)

    await mw(scope, receive, send)
    status = next((m["status"] for m in sent if m["type"] == "http.response.start"), None)
    body = next((m.get("body") for m in sent if m["type"] == "http.response.body"), None)
    import json
    try:
        parsed = json.loads(body) if body else None
    except (ValueError, TypeError):
        parsed = None  # inner app returned non-JSON (e.g. plain "ok") — fine
    return status, parsed


def _inner_app():
    state = {"called": False}

    async def app(scope, receive, send):
        state["called"] = True
        await send({"type": "http.response.start", "status": 200,
                    "headers": [(b"content-type", b"text/plain")]})
        await send({"type": "http.response.body", "body": b"ok"})

    return app, state


def test_health_is_open_and_never_hits_inner_app():
    app, state = _inner_app()
    mw = BearerAuthMiddleware(app, token="secret")
    status, body = asyncio.run(_call(mw, "/health"))
    assert status == 200
    assert body == {"status": "ok"}
    assert state["called"] is False  # short-circuited before the MCP app


def test_missing_token_is_rejected():
    app, state = _inner_app()
    mw = BearerAuthMiddleware(app, token="secret")
    status, body = asyncio.run(_call(mw, "/mcp"))
    assert status == 401
    assert state["called"] is False


def test_wrong_token_is_rejected():
    app, state = _inner_app()
    mw = BearerAuthMiddleware(app, token="secret")
    status, _ = asyncio.run(_call(mw, "/mcp", headers=[(b"authorization", b"Bearer nope")]))
    assert status == 401
    assert state["called"] is False


def test_correct_token_passes_through():
    app, state = _inner_app()
    mw = BearerAuthMiddleware(app, token="secret")
    status, _ = asyncio.run(_call(mw, "/mcp", headers=[(b"authorization", b"Bearer secret")]))
    assert status == 200
    assert state["called"] is True


def test_no_token_configured_disables_auth():
    app, state = _inner_app()
    mw = BearerAuthMiddleware(app, token=None)
    status, _ = asyncio.run(_call(mw, "/mcp"))
    assert status == 200
    assert state["called"] is True


# --- fail-closed HTTP app construction (#1) ---

def test_http_app_refuses_to_start_without_token(monkeypatch):
    monkeypatch.delenv("CG_AUTH_TOKEN", raising=False)
    monkeypatch.delenv("CG_ALLOW_ANONYMOUS", raising=False)
    with pytest.raises(RuntimeError, match="CG_AUTH_TOKEN"):
        build_http_app()


def test_http_app_starts_with_token(monkeypatch):
    monkeypatch.setenv("CG_AUTH_TOKEN", "secret")
    assert build_http_app() is not None


def test_http_app_allows_explicit_anonymous(monkeypatch):
    monkeypatch.delenv("CG_AUTH_TOKEN", raising=False)
    monkeypatch.setenv("CG_ALLOW_ANONYMOUS", "1")
    assert build_http_app() is not None


# --- readiness vs liveness (#4) ---

def test_ready_returns_200_when_deps_ok(monkeypatch):
    monkeypatch.setattr("canongraph.server._readiness_report",
                        lambda: (True, {"topology": True, "postgres": True, "neo4j": True}))
    app, state = _inner_app()
    mw = BearerAuthMiddleware(app, token="secret")
    status, body = asyncio.run(_call(mw, "/ready"))
    assert status == 200
    assert body["status"] == "ready"
    assert state["called"] is False  # readiness never reaches the MCP app or auth


def test_ready_returns_503_when_a_dep_is_down(monkeypatch):
    monkeypatch.setattr("canongraph.server._readiness_report",
                        lambda: (False, {"topology": True, "postgres": False, "neo4j": True}))
    app, state = _inner_app()
    mw = BearerAuthMiddleware(app, token="secret")
    status, body = asyncio.run(_call(mw, "/ready"))
    assert status == 503
    assert body["status"] == "not ready"
    assert body["checks"]["postgres"] is False


def test_liveness_stays_cheap_and_open():
    app, state = _inner_app()
    mw = BearerAuthMiddleware(app, token="secret")
    status, body = asyncio.run(_call(mw, "/health"))
    assert status == 200 and body == {"status": "ok"}


# --- Item 3: default bind is loopback; /ready trims disclosure ---

def test_default_http_host_is_loopback(monkeypatch):
    """A fresh `serve` must bind loopback (127.0.0.1), not all interfaces — exposing the
    engine on the network is opt-in via CG_HOST=0.0.0.0."""
    import canongraph.server as S
    monkeypatch.delenv("CG_HOST", raising=False)
    assert S._http_host() == "127.0.0.1"


def test_http_host_opt_in_to_all_interfaces(monkeypatch):
    import canongraph.server as S
    monkeypatch.setenv("CG_HOST", "0.0.0.0")
    assert S._http_host() == "0.0.0.0"


def test_ready_body_omits_profile_and_backend(monkeypatch):
    """The UNAUTHENTICATED /ready body must not leak profile/backend metadata strings, but
    must keep the boolean checks (including projection_up_to_date)."""
    monkeypatch.setattr(
        "canongraph.server._readiness_report",
        lambda: (True, {"topology": True, "log": True, "schema": True, "graph": True,
                        "projection_up_to_date": True,
                        "profile": "default", "backend": "embedded"}))
    app, state = _inner_app()
    mw = BearerAuthMiddleware(app, token="secret")
    status, body = asyncio.run(_call(mw, "/ready"))
    assert status == 200
    assert "profile" not in body["checks"]
    assert "backend" not in body["checks"]
    # boolean checks are retained
    assert body["checks"]["topology"] is True
    assert body["checks"]["projection_up_to_date"] is True


def test_doctor_readiness_report_keeps_profile_and_backend(tmp_path, monkeypatch):
    """The CLI doctor path (authenticated/local) keeps the full report incl. profile/backend —
    only the HTTP /ready body is trimmed."""
    monkeypatch.setenv("CANONGRAPH_HOME", str(tmp_path / "cg"))
    for v in ("CG_TOPOLOGY", "CG_DATA_DIR", "CG_BACKEND", "CANONGRAPH_PROFILE"):
        monkeypatch.delenv(v, raising=False)
    import canongraph.server as S
    from canongraph.profile import resolve_profile
    S._reset_backend()
    rp = resolve_profile()
    ok, checks = S._readiness_report(resolved=rp)
    assert checks["profile"] == "default"
    assert checks["backend"] == "embedded"
    S._reset_backend()
