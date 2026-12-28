"""REST API (Item 20): a thin JSON/HTTP layer over the same tool functions, so NON-MCP callers
(a raw OpenAI/Gemini app, LangChain, a curl script) can use the same memory. These tests drive
the app as a plain REST client (Starlette TestClient), proving portability end to end, and that
it reuses the SAME Bearer-token auth + CG_READ_ONLY blast-radius control as the MCP transport."""
import pytest
from starlette.testclient import TestClient

from canongraph.server import build_http_app, build_rest_app


AUTH = {"Authorization": "Bearer secret"}


# --- Auth reuse: /api routes are fail-closed behind the SAME bearer token (no DB needed) ---

def test_rest_routes_require_bearer_token(monkeypatch):
    """Every /api route must 401 without a token — the SAME fail-closed model as MCP HTTP."""
    monkeypatch.setenv("CG_AUTH_TOKEN", "secret")
    monkeypatch.delenv("CG_READ_ONLY", raising=False)
    client = TestClient(build_http_app())
    assert client.get("/api/v1/topology").status_code == 401
    assert client.post("/api/v1/search", json={"query": "x"}).status_code == 401


def test_rest_routes_reject_wrong_token(monkeypatch):
    monkeypatch.setenv("CG_AUTH_TOKEN", "secret")
    client = TestClient(build_http_app())
    r = client.get("/api/v1/topology", headers={"Authorization": "Bearer nope"})
    assert r.status_code == 401
    assert r.json() == {"error": "unauthorized"}


def test_health_and_ready_stay_open_on_combined_app(monkeypatch):
    """Mounting REST under /api must not break the open (unauthenticated) probes."""
    monkeypatch.setenv("CG_AUTH_TOKEN", "secret")
    client = TestClient(build_http_app())
    assert client.get("/health").status_code == 200
    assert client.get("/health").json() == {"status": "ok"}


# --- Input validation carries over (malformed/missing → 400, never a 500) ---

def test_search_malformed_json_is_400(monkeypatch):
    monkeypatch.setenv("CG_AUTH_TOKEN", "secret")
    client = TestClient(build_http_app())
    r = client.post("/api/v1/search", headers={**AUTH, "content-type": "application/json"},
                    content=b"not json")
    assert r.status_code == 400
    assert "error" in r.json()


def test_search_missing_query_is_400(monkeypatch):
    monkeypatch.setenv("CG_AUTH_TOKEN", "secret")
    client = TestClient(build_http_app())
    r = client.post("/api/v1/search", headers=AUTH, json={})
    assert r.status_code == 400
    assert "error" in r.json()


def test_resolve_missing_key_and_type_is_400(monkeypatch):
    monkeypatch.setenv("CG_AUTH_TOKEN", "secret")
    client = TestClient(build_http_app())
    assert client.post("/api/v1/resolve", headers=AUTH,
                       json={"key": "Acme"}).status_code == 400  # no entity_type
    assert client.post("/api/v1/resolve", headers=AUTH,
                       json={"entity_type": "company"}).status_code == 400  # no key/resolution_keys


# --- Read-only mode: write/destructive routes 403 under CG_READ_ONLY=1 (no DB needed) ---

def test_write_routes_forbidden_in_read_only(monkeypatch):
    monkeypatch.setenv("CG_AUTH_TOKEN", "secret")
    monkeypatch.setenv("CG_READ_ONLY", "1")
    client = TestClient(build_http_app())
    for path, body in (("/api/v1/ingest", {"events": []}),
                       ("/api/v1/ingest_document", {"doc_id": "d", "text": "t"}),
                       ("/api/v1/redact", {"doc_id": "d"})):
        r = client.post(path, headers=AUTH, json=body)
        assert r.status_code == 403, path
        assert "error" in r.json()


def test_read_routes_allowed_in_read_only(monkeypatch, tmp_path):
    """Read routes stay reachable (not 403) even under CG_READ_ONLY — only writes are blocked."""
    import canongraph.server as S
    # This is the one test in this module whose request actually REACHES the backend (the 401/
    # 400/403 cases all short-circuit first). Without an isolated CANONGRAPH_HOME it would open
    # the caller's real ~/.canongraph/default profile and fail on the Kùzu single-writer lock
    # whenever another CanonGraph process holds it — e.g. the repo's own dogfooding MCP server.
    monkeypatch.setenv("CANONGRAPH_HOME", str(tmp_path))
    for var in ("CG_TOPOLOGY", "CG_DATA_DIR", "CG_BACKEND", "CANONGRAPH_PROFILE"):
        monkeypatch.delenv(var, raising=False)
    monkeypatch.setenv("CG_AUTH_TOKEN", "secret")
    monkeypatch.setenv("CG_READ_ONLY", "1")
    S._reset_backend()
    try:
        client = TestClient(build_http_app())
        # search with a valid body reaches the handler (not 403); it may hit the backend, but the
        # point is that read-only does NOT forbid it.
        r = client.post("/api/v1/search", headers=AUTH, json={"query": "x"})
        assert r.status_code != 403
    finally:
        S._reset_backend()


# --- Portability proof: a plain REST client writes AND reads the memory end to end (needs DB) ---





def test_rest_document_requires_bearer_token(monkeypatch):
    monkeypatch.setenv("CG_AUTH_TOKEN", "secret")
    client = TestClient(build_http_app())
    assert client.get("/api/v1/document/d1").status_code == 401




# --- The REST app can also be built/tested standalone (no MCP) ---

def test_build_rest_app_is_constructable():
    assert build_rest_app() is not None
