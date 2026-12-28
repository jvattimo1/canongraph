"""P3 — apply / undo / status / audit surfaces for automated pruning (Fable #20).

Embedded-backend tests for the reversible demote write path across MCP, REST, and CLI, plus the
CG_READ_ONLY blast-radius gate on all three.
"""
import asyncio
import shutil
import tempfile

import canongraph.server as S
from canongraph.server import build_http_app
from canongraph import cli
from starlette.testclient import TestClient

OLD = "2019-01-01T00:00:00+00:00"


def _setup(monkeypatch, home=None):
    d = tempfile.mkdtemp()
    monkeypatch.setenv("CG_BACKEND", "embedded")
    monkeypatch.setenv("CG_DATA_DIR", d)
    monkeypatch.setenv("CG_TOPOLOGY", "topologies/buyout-pe.yaml")
    monkeypatch.delenv("CG_READ_ONLY", raising=False)
    monkeypatch.delenv("CG_COLD_PENALTY", raising=False)
    monkeypatch.delenv("CG_PRUNE_UNDO_DAYS", raising=False)
    S._reset_backend()
    return d


def _teardown(d):
    log, graph = S._backend()
    log.close()
    graph.close()
    S._reset_backend()
    shutil.rmtree(d, ignore_errors=True)


# ── MCP apply / status / audit / undo cycle ──────────────────────────────────────────────────────
def test_prune_apply_status_audit_undo(monkeypatch):
    d = _setup(monkeypatch)
    try:
        S.ingest([
            {"kind": "entity", "entity_type": "company", "entity_key": "OldCo",
             "observed_at": OLD, "payload": {"properties": {"name": "OldCo"}}},
            {"kind": "entity", "entity_type": "company", "entity_key": "NewCo",
             "payload": {"properties": {"name": "NewCo"}}},
        ])
        res = S.prune(older_than_days=365)
        assert res["demoted"] >= 1
        assert S.describe_entity("OldCo")["demoted"] is True
        assert S.describe_entity("NewCo")["demoted"] is False     # fresh entity untouched

        st = S.prune_status()
        assert st["demoted_now"] >= 1
        assert st["audit_total"] >= 1

        undo = S.prune_undo()
        assert undo["promoted"] >= 1
        assert S.describe_entity("OldCo")["demoted"] is False      # reversed
        assert S.prune_status()["demoted_now"] == 0
    finally:
        _teardown(d)


def test_prune_apply_demotes_document_out_of_search(monkeypatch):
    d = _setup(monkeypatch)
    try:
        S.ingest_document("stale", "Project Falcon revenue via cyber SOC automation",
                          source="STALE", observed_at=OLD)
        S.ingest_document("keep", "Project Falcon revenue via cyber SOC automation",
                          source="KEEP")
        S.prune(older_than_days=365)                               # demotes the old document
        res = S.search("revenue cyber automation", top_k=5)
        sources = {p["source"] for p in res["passages"]}
        assert "STALE" in sources and "KEEP" in sources            # demoted doc DOWN-RANKED, not hidden
        rank = {p["source"]: i for i, p in enumerate(res["passages"])}
        assert rank["KEEP"] < rank["STALE"]                        # live doc outranks the demoted one
        # include_cold restores it to full rank
        cold = {p["source"] for p in
                S.search("revenue cyber automation", top_k=5, include_cold=True)["passages"]}
        assert "STALE" in cold
    finally:
        _teardown(d)


# ── REST apply / status / undo + read-only gate ──────────────────────────────────────────────────
def test_prune_rest_apply_status_undo(monkeypatch):
    d = _setup(monkeypatch)
    monkeypatch.setenv("CG_AUTH_TOKEN", "secret")
    H = {"Authorization": "Bearer secret"}
    try:
        S.ingest([{"kind": "entity", "entity_type": "company", "entity_key": "OldCo",
                   "observed_at": OLD, "payload": {"properties": {"name": "OldCo"}}}])
        client = TestClient(build_http_app())
        # apply requires auth
        assert client.post("/api/v1/prune", json={"older_than_days": 365}).status_code == 401
        r = client.post("/api/v1/prune", headers=H, json={"older_than_days": 365})
        assert r.status_code == 200 and r.json()["demoted"] >= 1
        assert client.get("/api/v1/prune/status", headers=H).json()["demoted_now"] >= 1
        assert client.post("/api/v1/prune/undo", headers=H).json()["promoted"] >= 1
    finally:
        monkeypatch.delenv("CG_AUTH_TOKEN", raising=False)
        _teardown(d)


def test_prune_read_only_blocks_writes(monkeypatch):
    d = _setup(monkeypatch)
    monkeypatch.setenv("CG_AUTH_TOKEN", "secret")
    H = {"Authorization": "Bearer secret"}
    try:
        S.ingest([{"kind": "entity", "entity_type": "company", "entity_key": "OldCo",
                   "observed_at": OLD, "payload": {"properties": {"name": "OldCo"}}}])
        # MCP: prune/prune_undo are suppressed, and a direct call refuses the demote at the call;
        # the read modes (preview/status, folded into `prune` in Phase 2) keep working.
        monkeypatch.setenv("CG_READ_ONLY", "1")
        S._register_write_tools()
        names = {t.name for t in asyncio.run(S.mcp.list_tools())}
        assert "prune" not in names and "prune_undo" not in names
        assert "CG_READ_ONLY" in S.prune(older_than_days=365).get("error", "")
        assert "error" not in S.prune(older_than_days=365, mode="preview")
        assert "error" not in S.prune(mode="status")
        # REST: write routes 403, read routes still work
        client = TestClient(build_http_app())
        assert client.post("/api/v1/prune", headers=H, json={"older_than_days": 365}).status_code == 403
        assert client.post("/api/v1/prune/undo", headers=H).status_code == 403
        assert client.post("/api/v1/prune/preview", headers=H,
                           json={"older_than_days": 365}).status_code == 200
    finally:
        monkeypatch.delenv("CG_READ_ONLY", raising=False)
        S._register_write_tools()
        monkeypatch.delenv("CG_AUTH_TOKEN", raising=False)
        _teardown(d)


# ── CLI apply / status / undo via main() ─────────────────────────────────────────────────────────
def test_cli_prune_apply_undo(monkeypatch, tmp_path, capsys):
    monkeypatch.setenv("CANONGRAPH_HOME", str(tmp_path / "cg"))
    monkeypatch.delenv("CG_READ_ONLY", raising=False)
    for v in ("CG_BACKEND", "CG_DATA_DIR", "CG_TOPOLOGY"):
        monkeypatch.delenv(v, raising=False)
    assert cli.main(["init", "--name", "pe", "--template", "buyout-pe"]) == 0
    # seed old data directly into the profile's log store
    from canongraph.profile import resolve_read_profile
    from canongraph.viewer import _open_log_store
    log = _open_log_store(resolve_read_profile("pe"))
    log.append_events([{"kind": "entity", "entity_type": "company", "entity_key": "OldCo",
                        "observed_at": OLD, "payload": {"properties": {"name": "OldCo"}}}])
    log.apply_incremental()
    log.close()
    capsys.readouterr()

    # read-only refuses apply
    monkeypatch.setenv("CG_READ_ONLY", "1")
    assert cli.main(["--profile", "pe", "prune", "apply", "--older-than", "365", "--yes"]) == 3
    monkeypatch.delenv("CG_READ_ONLY", raising=False)

    assert cli.main(["--profile", "pe", "prune", "apply", "--older-than", "365", "--yes"]) == 0
    assert "demoted 1" in capsys.readouterr().out
    assert cli.main(["--profile", "pe", "prune", "status"]) == 0
    assert "currently demoted: 1" in capsys.readouterr().out
    assert cli.main(["--profile", "pe", "prune", "undo"]) == 0
    assert "promoted 1" in capsys.readouterr().out
    assert cli.main(["--profile", "pe", "prune", "status"]) == 0
    assert "currently demoted: 0" in capsys.readouterr().out
