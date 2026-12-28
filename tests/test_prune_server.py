"""P0 — the prune_preview MCP tool + REST route on the embedded backend (Fable #20).

Drives the server module (SqliteLogStore + KuzuGraphStore, no external services), asserting the
read-only preview surfaces work end to end and honor auth + read-only registration.
"""
import asyncio
import shutil
import tempfile

import canongraph.server as S
from canongraph.server import build_http_app
from starlette.testclient import TestClient

OLD = "2019-01-01T00:00:00+00:00"


def _setup(monkeypatch):
    d = tempfile.mkdtemp()
    monkeypatch.setenv("CG_BACKEND", "embedded")
    monkeypatch.setenv("CG_DATA_DIR", d)
    monkeypatch.setenv("CG_TOPOLOGY", "topologies/buyout-pe.yaml")
    monkeypatch.delenv("CG_READ_ONLY", raising=False)
    S._reset_backend()
    return d


def _teardown(d):
    log, graph = S._backend()
    log.close()
    graph.close()
    S._reset_backend()
    shutil.rmtree(d, ignore_errors=True)


def test_prune_preview_mcp_tool(monkeypatch):
    d = _setup(monkeypatch)
    try:
        S.ingest([
            {"kind": "entity", "entity_type": "company", "entity_key": "OldCo",
             "observed_at": OLD, "payload": {"properties": {"name": "OldCo"}}},
            {"kind": "entity", "entity_type": "company", "entity_key": "NewCo",
             "payload": {"properties": {"name": "NewCo"}}},
        ])
        out = S.prune_preview(older_than_days=365)
        keys = {c["key"] for c in out["candidates"] if c["kind"] == "entity"}
        assert any("oldco" in k for k in keys)
        assert not any("newco" in k for k in keys)     # fresh entity is not stale
        assert out["candidate_count"] >= 1
        assert "notice" in out
        # entity_type filter
        assert S.prune_preview(older_than_days=365, entity_type="deal")["candidate_count"] == 0
        # no policy at all -> nothing selected
        assert S.prune_preview()["candidate_count"] == 0
    finally:
        _teardown(d)


def test_prune_preview_rest_route(monkeypatch):
    d = _setup(monkeypatch)
    monkeypatch.setenv("CG_AUTH_TOKEN", "secret")
    try:
        S.ingest([{"kind": "entity", "entity_type": "company", "entity_key": "OldCo",
                   "observed_at": OLD, "payload": {"properties": {"name": "OldCo"}}}])
        client = TestClient(build_http_app())
        # fail-closed: same bearer auth as every other /api route
        assert client.post("/api/v1/prune/preview",
                           json={"older_than_days": 365}).status_code == 401
        r = client.post("/api/v1/prune/preview",
                        headers={"Authorization": "Bearer secret"},
                        json={"older_than_days": 365})
        assert r.status_code == 200
        body = r.json()
        assert body["candidate_count"] >= 1
        assert body["candidates"][0]["tier"] == "soft"
        # malformed number -> 400, never a 500
        assert client.post("/api/v1/prune/preview",
                           headers={"Authorization": "Bearer secret"},
                           json={"older_than_days": "soon"}).status_code == 400
    finally:
        monkeypatch.delenv("CG_AUTH_TOKEN", raising=False)
        _teardown(d)


def test_prune_preview_survives_read_only_mode(monkeypatch):
    """Previewing is a READ — it must keep working under CG_READ_ONLY=1. Since Phase 2 it is
    `prune(mode="preview")` (and REST /v1/prune/preview), and only the demote is gated."""
    monkeypatch.setenv("CG_READ_ONLY", "1")
    out = S.prune(mode="preview")
    assert "CG_READ_ONLY" not in str(out.get("error", ""))

