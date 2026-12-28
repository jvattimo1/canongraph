"""P4 — auto-promotion + per-target undo, wired end-to-end through MCP/CLI/REST (Fable #20 P4).

The headline acceptance test is the F2 repro flipped: ingest at low confidence, `prune apply`
demotes it, re-ingesting the SAME entity confidently un-demotes it automatically -- with `prune
audit`/`prune_status` showing the auto-promotion marker and its reason. Plus per-target undo (F6).
Embedded backend only (mirrors test_prune_apply.py).
"""
import shutil
import tempfile

import canongraph.server as S
from canongraph.server import build_http_app
from canongraph import cli
from starlette.testclient import TestClient

OLD = "2019-01-01T00:00:00+00:00"


def _setup(monkeypatch):
    d = tempfile.mkdtemp()
    monkeypatch.setenv("CG_BACKEND", "embedded")
    monkeypatch.setenv("CG_DATA_DIR", d)
    monkeypatch.setenv("CG_TOPOLOGY", "topologies/buyout-pe.yaml")
    monkeypatch.delenv("CG_READ_ONLY", raising=False)
    monkeypatch.delenv("CG_PRUNE_UNDO_DAYS", raising=False)
    S._reset_backend()
    return d


def _teardown(d):
    log, graph = S._backend()
    log.close()
    graph.close()
    S._reset_backend()
    shutil.rmtree(d, ignore_errors=True)


# ── P4 review Finding 1: the perf gate, wired end-to-end through server.ingest ───────────────────
def test_ingest_skips_read_events_scan_when_nothing_ever_demoted(monkeypatch):
    """With nothing EVER demoted in this profile, a plain server.ingest() must not fold the whole
    event log looking for auto-promotion targets -- it should short-circuit on the cheap
    has_active_demotions() existence check before ever calling read_events()."""
    d = _setup(monkeypatch)
    try:
        s = S._store()
        calls = {"n": 0}
        orig_read_events = s.read_events

        def _spy():
            calls["n"] += 1
            return orig_read_events()

        monkeypatch.setattr(s, "read_events", _spy)
        S.ingest([{"kind": "entity", "entity_type": "company", "entity_key": "PerfCo",
                  "payload": {"properties": {"name": "PerfCo"}}, "confidence": 0.95}])
        assert calls["n"] == 0
        assert s.has_active_demotions() is False
    finally:
        _teardown(d)


# ── the F2 repro, flipped: the headline acceptance test ──────────────────────────────────────────
def test_f2_flip_confident_reassertion_promotes(monkeypatch):
    d = _setup(monkeypatch)
    try:
        S.ingest([{"kind": "entity", "entity_type": "company", "entity_key": "Sam Rivera Inc",
                  "payload": {"properties": {"name": "Sam Rivera Inc"}}, "confidence": 0.3}])
        assert S.prune(min_confidence=0.35)["demoted"] >= 1
        assert S.describe_entity("Sam Rivera Inc")["demoted"] is True

        # confidently re-assert the SAME fact
        S.ingest([{"kind": "entity", "entity_type": "company", "entity_key": "Sam Rivera Inc",
                  "payload": {"properties": {"name": "Sam Rivera Inc", "hq": "Austin"}},
                  "confidence": 0.95}])
        assert S.describe_entity("Sam Rivera Inc")["demoted"] is False   # the ratchet is closed
        assert S.describe_entity("Sam Rivera Inc")["properties"]["hq"] == "Austin"

        status = S.prune_status()
        assert status["demoted_now"] == 0
        promotions = [m for m in status["audit_tail"] if m["kind"] == "promotion"]
        assert any(m["actor"] == "auto-promote" and m["reason"] and "0.95" in m["reason"]
                  for m in promotions)
    finally:
        _teardown(d)


def test_verified_at_low_confidence_promotes(monkeypatch):
    d = _setup(monkeypatch)
    try:
        S.ingest([{"kind": "entity", "entity_type": "company", "entity_key": "LowConfCo",
                  "payload": {"properties": {"name": "LowConfCo"}}, "confidence": 0.3}])
        assert S.prune(min_confidence=0.35)["demoted"] >= 1
        assert S.describe_entity("LowConfCo")["demoted"] is True

        S.ingest([{"kind": "entity", "entity_type": "company", "entity_key": "LowConfCo",
                  "payload": {"properties": {"name": "LowConfCo"}},
                  "confidence": 0.1, "verified": True}])
        assert S.describe_entity("LowConfCo")["demoted"] is False
    finally:
        _teardown(d)


def test_reassert_below_floor_not_verified_stays_demoted(monkeypatch):
    d = _setup(monkeypatch)
    try:
        S.ingest([{"kind": "entity", "entity_type": "company", "entity_key": "StillUnsure",
                  "payload": {"properties": {"name": "StillUnsure"}}, "confidence": 0.3}])
        assert S.prune(min_confidence=0.35)["demoted"] >= 1
        assert S.describe_entity("StillUnsure")["demoted"] is True

        # re-asserted again, still below the floor, still not verified
        S.ingest([{"kind": "entity", "entity_type": "company", "entity_key": "StillUnsure",
                  "payload": {"properties": {"name": "StillUnsure"}}, "confidence": 0.3}])
        assert S.describe_entity("StillUnsure")["demoted"] is True    # never resurrects itself
    finally:
        _teardown(d)


def test_hard_tier_elapsed_window_not_resurrected(monkeypatch):
    d = _setup(monkeypatch)
    try:
        s = S._store()
        S.ingest([{"kind": "entity", "entity_type": "company", "entity_key": "HardCo",
                  "payload": {"properties": {"name": "HardCo"}}, "confidence": 0.3}])
        nk = s.derive_key("company", {"name": "HardCo"})
        target = {"type": "entity", "entity_type": "company", "natural_key": nk}
        with s.write_lock():
            s.append_events([{"kind": "demotion", "payload": {
                "target": target, "actor": "pruner", "tier": "hard", "undo_deadline": OLD}}])
            s.apply_incremental()
        assert S.describe_entity("HardCo")["demoted"] is True

        S.ingest([{"kind": "entity", "entity_type": "company", "entity_key": "HardCo",
                  "payload": {"properties": {"name": "HardCo"}}, "confidence": 0.95}])
        assert S.describe_entity("HardCo")["demoted"] is True   # NOT resurrected (window elapsed)
    finally:
        _teardown(d)


def test_no_spurious_promotion_marker_on_brand_new_fact(monkeypatch):
    d = _setup(monkeypatch)
    try:
        S.ingest([{"kind": "entity", "entity_type": "company", "entity_key": "OldCo",
                  "observed_at": OLD, "payload": {"properties": {"name": "OldCo"}}}])
        S.prune(older_than_days=365)
        before = S.prune_status()["audit_total"]

        S.ingest([{"kind": "entity", "entity_type": "company", "entity_key": "BrandNewCo",
                  "payload": {"properties": {"name": "BrandNewCo"}}, "confidence": 0.95}])
        after = S.prune_status()["audit_total"]
        assert after == before   # nothing demoted for this fact -> no marker appended
    finally:
        _teardown(d)


def test_relationship_promotion_via_ingest(monkeypatch):
    d = _setup(monkeypatch)
    try:
        s = S._store()
        S.ingest([
            {"kind": "entity", "entity_type": "deal", "entity_key": "Falcon",
             "payload": {"properties": {"codename": "Falcon"}}},
            {"kind": "entity", "entity_type": "company", "entity_key": "Acme",
             "payload": {"properties": {"name": "Acme"}}},
            {"kind": "relationship", "confidence": 0.2,
             "payload": {"rel_key": "targets", "from_type": "deal", "from_key": "Falcon",
                        "to_type": "company", "to_key": "Acme"}},
        ])
        target = {"type": "relationship", "rel_key": "targets", "from_type": "deal",
                 "from_natural_key": s._natural_key("deal", "Falcon"), "to_type": "company",
                 "to_natural_key": s._natural_key("company", "Acme")}
        with s.write_lock():
            s.append_events([{"kind": "demotion", "payload": {"target": target, "actor": "pruner",
                                                              "tier": "soft"}}])
            s.apply_incremental()
        assert bool(s.current_relationships()[0]["demoted"]) is True

        S.ingest([{"kind": "relationship", "confidence": 0.9,
                  "payload": {"rel_key": "targets", "from_type": "deal", "from_key": "Falcon",
                             "to_type": "company", "to_key": "Acme"}}])
        assert bool(s.current_relationships()[0]["demoted"]) is False
    finally:
        _teardown(d)


def test_document_promotion_via_ingest(monkeypatch):
    d = _setup(monkeypatch)
    try:
        s = S._store()
        S.ingest([{"kind": "document", "confidence": 0.2,
                  "payload": {"doc_id": "d1", "text": "a memo", "links": []}}])
        with s.write_lock():
            s.append_events([{"kind": "demotion", "payload": {
                "target": {"type": "document", "doc_id": "d1"}, "actor": "pruner", "tier": "soft"}}])
            s.apply_incremental()
        assert bool(next(d for d in s.current_documents() if d["doc_id"] == "d1")["demoted"]) is True

        S.ingest([{"kind": "document", "confidence": 0.9,
                  "payload": {"doc_id": "d1", "text": "a memo", "links": []}}])
        assert bool(next(d for d in s.current_documents() if d["doc_id"] == "d1")["demoted"]) is False
    finally:
        _teardown(d)


# ── per-target undo (Fable F6) ────────────────────────────────────────────────────────────────────
def test_mcp_prune_undo_per_target_restores_only_one(monkeypatch):
    d = _setup(monkeypatch)
    try:
        S.ingest([
            {"kind": "entity", "entity_type": "company", "entity_key": "Alpha",
             "observed_at": OLD, "payload": {"properties": {"name": "Alpha"}}},
            {"kind": "entity", "entity_type": "company", "entity_key": "Beta",
             "observed_at": OLD, "payload": {"properties": {"name": "Beta"}}},
        ])
        assert S.prune(older_than_days=365)["demoted"] >= 2
        assert S.describe_entity("Alpha")["demoted"] is True
        assert S.describe_entity("Beta")["demoted"] is True

        res = S.prune_undo(target="company:Alpha")
        assert res["promoted"] == 1
        assert S.describe_entity("Alpha")["demoted"] is False
        assert S.describe_entity("Beta")["demoted"] is True     # untouched

        # unknown target -> clean no-op, never an error
        res2 = S.prune_undo(target="company:Ghost")
        assert res2["promoted"] == 0
    finally:
        _teardown(d)


def test_cli_prune_undo_per_target(monkeypatch, tmp_path, capsys):
    monkeypatch.setenv("CANONGRAPH_HOME", str(tmp_path / "cg"))
    monkeypatch.delenv("CG_READ_ONLY", raising=False)
    for v in ("CG_BACKEND", "CG_DATA_DIR", "CG_TOPOLOGY"):
        monkeypatch.delenv(v, raising=False)
    assert cli.main(["init", "--name", "pe", "--template", "buyout-pe"]) == 0
    from canongraph.profile import resolve_read_profile
    from canongraph.viewer import _open_log_store
    log = _open_log_store(resolve_read_profile("pe"))
    log.append_events([
        {"kind": "entity", "entity_type": "company", "entity_key": "Alpha",
         "observed_at": OLD, "payload": {"properties": {"name": "Alpha"}}},
        {"kind": "entity", "entity_type": "company", "entity_key": "Beta",
         "observed_at": OLD, "payload": {"properties": {"name": "Beta"}}},
    ])
    log.apply_incremental()
    log.close()
    capsys.readouterr()

    assert cli.main(["--profile", "pe", "prune", "apply", "--older-than", "365", "--yes"]) == 0
    capsys.readouterr()
    assert cli.main(["--profile", "pe", "prune", "undo", "--target", "company:Alpha"]) == 0
    assert "promoted 1" in capsys.readouterr().out

    assert cli.main(["--profile", "pe", "prune", "undo", "--target", "company:Ghost"]) == 0
    assert "no matching demoted target" in capsys.readouterr().out


def test_rest_prune_undo_optional_target(monkeypatch):
    d = _setup(monkeypatch)
    monkeypatch.setenv("CG_AUTH_TOKEN", "secret")
    H = {"Authorization": "Bearer secret"}
    try:
        S.ingest([
            {"kind": "entity", "entity_type": "company", "entity_key": "Alpha",
             "observed_at": OLD, "payload": {"properties": {"name": "Alpha"}}},
            {"kind": "entity", "entity_type": "company", "entity_key": "Beta",
             "observed_at": OLD, "payload": {"properties": {"name": "Beta"}}},
        ])
        S.prune(older_than_days=365)
        client = TestClient(build_http_app())
        # no body at all -- still works exactly as before (undo everything within the window)
        r = client.post("/api/v1/prune/undo", headers=H)
        assert r.status_code == 200 and r.json()["promoted"] >= 2
        assert S.describe_entity("Alpha")["demoted"] is False
        assert S.describe_entity("Beta")["demoted"] is False

        # re-demote both, then undo just one via the REST body
        S.prune(older_than_days=365)
        r2 = client.post("/api/v1/prune/undo", headers=H, json={"target": "company:Alpha"})
        assert r2.status_code == 200 and r2.json()["promoted"] == 1
        assert S.describe_entity("Alpha")["demoted"] is False
        assert S.describe_entity("Beta")["demoted"] is True
    finally:
        monkeypatch.delenv("CG_AUTH_TOKEN", raising=False)
        _teardown(d)
