"""P4 — opt-in hard-tier purge with signed-archive reversibility (Fable #20).

The DESTRUCTIVE escalation: physically purge hard-tier demotions past their undo window, driving
the existing retract/redact primitives, archiving the victim events first. Triple-gated
(CG_PRUNE_HARD_TIER_ENABLED + topology tier=hard + window elapsed). Embedded backend.
"""
import json
import os
import shutil
import tempfile

import pytest

import canongraph.server as S
from canongraph.server import build_http_app
from canongraph import prune as P
from starlette.testclient import TestClient

OLD = "2019-01-01T00:00:00+00:00"

# buyout-pe topology + a hard-tier pruning rule for `company`.
_HARD_PRUNING = """
pruning:
  entities:
    company:
      ttl_days: 365
      tier: hard
"""


def _hard_topology(tmp) -> str:
    base = open("topologies/buyout-pe.yaml", encoding="utf-8").read()
    path = os.path.join(tmp, "topo-hard.yaml")
    with open(path, "w", encoding="utf-8") as f:
        f.write(base + _HARD_PRUNING)
    return path


def _setup(monkeypatch, hard=True):
    d = tempfile.mkdtemp()
    monkeypatch.setenv("CG_BACKEND", "embedded")
    monkeypatch.setenv("CG_DATA_DIR", d)
    monkeypatch.setenv("CG_TOPOLOGY", _hard_topology(d) if hard else "topologies/buyout-pe.yaml")
    monkeypatch.delenv("CG_READ_ONLY", raising=False)
    monkeypatch.delenv("CG_PRUNE_UNDO_DAYS", raising=False)      # window configured per-test (see _make_hard_eligible)
    monkeypatch.delenv("CG_PRUNE_HARD_TIER_ENABLED", raising=False)
    S._reset_backend()
    return d


def _teardown(d):
    log, graph = S._backend()
    log.close()
    graph.close()
    S._reset_backend()
    shutil.rmtree(d, ignore_errors=True)


def _seed_old_company():
    S.ingest([{"kind": "entity", "entity_type": "company", "entity_key": "OldCo",
               "observed_at": OLD, "payload": {"properties": {"name": "OldCo", "hq": "Austin"}}}])


def _make_hard_eligible():
    """Re-demote the current hard-tier target with an ELAPSED undo_deadline so it clears the third
    (window-elapsed) gate. Under the triple-gate semantics a demotion with no undo window is NOT
    purge-eligible, so a hard-purge test must configure + elapse a real window first."""
    s = S._store()
    hard = [d for d in P.current_demotions(s) if d.get("tier") == "hard"]
    assert hard, "expected a hard-tier demotion to exist"
    with s.write_lock():
        s.append_events([{"kind": "demotion", "payload": {
            "target": hard[0]["target"], "actor": hard[0].get("actor", "pruner"),
            "tier": "hard", "undo_deadline": OLD}}])
        s.apply_incremental()


# ── gating ────────────────────────────────────────────────────────────────────────────────────
def test_commit_disabled_without_env_gate(monkeypatch):
    d = _setup(monkeypatch)
    try:
        _seed_old_company()
        assert S.prune()["demoted"] >= 1                        # demote at tier=hard
        res = S.prune_commit()                                  # gate off
        assert res["purged"] == 0 and "error" in res
        assert S.describe_entity("OldCo")["found"] is True      # nothing purged
    finally:
        _teardown(d)


def test_soft_demotion_never_hard_committed(monkeypatch):
    d = _setup(monkeypatch, hard=False)                          # no hard rule -> env shortcut = soft
    monkeypatch.setenv("CG_PRUNE_HARD_TIER_ENABLED", "1")
    try:
        _seed_old_company()
        assert S.prune(older_than_days=365)["by_tier"]["soft"] >= 1
        res = S.prune_commit()
        assert res["purged"] == 0                                # soft is not eligible for purge
        assert S.describe_entity("OldCo")["found"] is True
    finally:
        monkeypatch.delenv("CG_PRUNE_HARD_TIER_ENABLED", raising=False)
        _teardown(d)


# ── the purge + archive ──────────────────────────────────────────────────────────────────────
def test_commit_purges_hard_tier_and_archives(monkeypatch):
    d = _setup(monkeypatch)
    monkeypatch.setenv("CG_PRUNE_HARD_TIER_ENABLED", "1")
    try:
        _seed_old_company()
        S.prune()                                                # demote OldCo at tier=hard
        _make_hard_eligible()                                    # configure + elapse the undo window
        dry = S.prune_commit(dry_run=True)
        assert dry["dry_run"] is True and dry["eligible"] >= 1
        assert S.describe_entity("OldCo")["found"] is True       # dry-run deletes nothing

        res = S.prune_commit()
        assert res["purged"] >= 1
        assert S.describe_entity("OldCo")["found"] is False      # physically gone
        # a signed, recoverable archive was written first
        assert res["archive"] and os.path.exists(res["archive"])
        archive = json.load(open(res["archive"]))
        assert archive["manifest"]["event_count"] >= 1
        assert archive["manifest"]["targets"][0]["type"] == "entity"
    finally:
        monkeypatch.delenv("CG_PRUNE_HARD_TIER_ENABLED", raising=False)
        _teardown(d)


def test_commit_then_restore_recovers(monkeypatch):
    d = _setup(monkeypatch)
    monkeypatch.setenv("CG_PRUNE_HARD_TIER_ENABLED", "1")
    try:
        _seed_old_company()
        S.prune()
        _make_hard_eligible()                                    # configure + elapse the undo window
        archive_path = S.prune_commit()["archive"]
        assert S.describe_entity("OldCo")["found"] is False
        # restore: re-append the archived events (bypassing the tombstone) + reproject
        archive = json.load(open(archive_path))
        events = P.restore_events_from_archive(archive)
        assert events
        s = S._store()
        with s.write_lock():
            s.append_events(events)
            S._projector().rebuild_from_log()
        got = S.describe_entity("OldCo")
        assert got["found"] is True and got["properties"]["hq"] == "Austin"   # recovered intact
    finally:
        monkeypatch.delenv("CG_PRUNE_HARD_TIER_ENABLED", raising=False)
        _teardown(d)


# ── refuse to purge when the recovery archive can't be persisted ─────────────────────────────────
def test_commit_refuses_without_persisted_archive(monkeypatch):
    d = _setup(monkeypatch)
    monkeypatch.setenv("CG_PRUNE_HARD_TIER_ENABLED", "1")
    try:
        _seed_old_company()
        S.prune()
        _make_hard_eligible()
        # simulate the archive failing to persist (e.g. no data_dir): the commit must REFUSE
        monkeypatch.setattr(S, "_write_prune_archive", lambda *a, **k: None)
        res = S.prune_commit()
        assert res["purged"] == 0 and "error" in res
        assert S.describe_entity("OldCo")["found"] is True       # nothing deleted (recoverable)
    finally:
        monkeypatch.delenv("CG_PRUNE_HARD_TIER_ENABLED", raising=False)
        _teardown(d)


# ── CLI restore is fail-closed against a tampered signed archive ─────────────────────────────────
def test_cli_restore_refuses_tampered_archive(monkeypatch):
    from canongraph import cli
    d = _setup(monkeypatch)
    monkeypatch.setenv("CG_PRUNE_HARD_TIER_ENABLED", "1")
    monkeypatch.setenv("CG_SYNC_KEY", "team-secret")
    try:
        _seed_old_company()
        S.prune()
        _make_hard_eligible()
        archive_path = S.prune_commit()["archive"]
        assert S.describe_entity("OldCo")["found"] is False
        # tamper the SIGNED archive on disk, then attempt a CLI restore
        data = json.load(open(archive_path))
        data["events"][0]["payload"]["properties"]["hq"] = "TAMPERED"
        with open(archive_path, "w") as f:
            json.dump(data, f)
        S._reset_backend()
        assert cli.main(["prune", "restore", archive_path]) != 0    # refused, fail-closed
        S._reset_backend()
        assert S.describe_entity("OldCo")["found"] is False          # nothing restored
    finally:
        monkeypatch.delenv("CG_PRUNE_HARD_TIER_ENABLED", raising=False)
        monkeypatch.delenv("CG_SYNC_KEY", raising=False)
        _teardown(d)


# ── REST gate ───────────────────────────────────────────────────────────────────────────────────
def test_commit_rest_gated_and_readonly(monkeypatch):
    d = _setup(monkeypatch)
    monkeypatch.setenv("CG_AUTH_TOKEN", "secret")
    H = {"Authorization": "Bearer secret"}
    try:
        _seed_old_company()
        S.prune()
        client = TestClient(build_http_app())
        assert client.post("/api/v1/prune/commit", json={}).status_code == 401   # needs auth
        # gate off -> 200 but purged 0 with error
        r = client.post("/api/v1/prune/commit", headers=H, json={"dry_run": False})
        assert r.status_code == 200 and r.json()["purged"] == 0
        # read-only -> 403
        monkeypatch.setenv("CG_READ_ONLY", "1")
        assert client.post("/api/v1/prune/commit", headers=H, json={}).status_code == 403
    finally:
        monkeypatch.delenv("CG_READ_ONLY", raising=False)
        monkeypatch.delenv("CG_AUTH_TOKEN", raising=False)
        _teardown(d)


# ── unit: hard_commit_targets fail-safe / real third gate (both backends) ────────────────────────
def _seed_hard_demotion(store, undo_deadline):
    """Append a tier='hard' demotion marker (optionally with an undo_deadline) directly, so the
    hard_commit_targets folder sees a currently-demoted hard target."""
    target = {"type": "entity", "entity_type": "company", "natural_key": "OldCo"}
    payload = {"target": target, "actor": "pruner", "tier": "hard"}
    if undo_deadline is not None:
        payload["undo_deadline"] = undo_deadline
    store.append_events([{"kind": "demotion", "payload": payload}])
    store.apply_incremental()
    return target


def test_hard_commit_skips_unparseable_deadline(log_store):
    from datetime import datetime, timezone
    _seed_hard_demotion(log_store, "not-a-date")
    # fail SAFE: an unparseable undo_deadline must NEVER become purge-eligible (leave recoverable).
    assert P.hard_commit_targets(log_store, datetime.now(timezone.utc)) == []


def test_hard_commit_skips_missing_deadline(log_store):
    from datetime import datetime, timezone
    _seed_hard_demotion(log_store, None)
    # the REAL third gate: no configured undo window -> not purge-eligible (blocked until set+elapsed).
    assert P.hard_commit_targets(log_store, datetime.now(timezone.utc)) == []


def test_hard_commit_eligible_only_with_elapsed_window(log_store):
    from datetime import datetime, timezone
    _seed_hard_demotion(log_store, OLD)   # a present, parseable, elapsed deadline
    out = P.hard_commit_targets(log_store, datetime.now(timezone.utc))
    assert len(out) == 1 and out[0]["tier"] == "hard"


def test_hard_commit_not_eligible_before_window_elapses(log_store):
    from datetime import datetime, timezone, timedelta
    future = (datetime.now(timezone.utc) + timedelta(days=30)).isoformat()
    _seed_hard_demotion(log_store, future)
    assert P.hard_commit_targets(log_store, datetime.now(timezone.utc)) == []


# ── unit: archive round-trip on a bare log store (both backends) ─────────────────────────────────
def test_archive_roundtrip_reconstructs(log_store, monkeypatch):
    from datetime import datetime, timezone
    monkeypatch.delenv("CG_SYNC_KEY", raising=False)      # unsigned archive, no key -> restorable
    log_store.append_events([{"kind": "entity", "entity_type": "company", "entity_key": "Acme",
                              "payload": {"properties": {"name": "Acme", "hq": "NYC"}}}])
    log_store.apply_incremental()
    now = datetime(2026, 7, 17, tzinfo=timezone.utc)
    target = {"target": {"type": "entity", "entity_type": "company",
                         "natural_key": log_store.derive_key("company", {"name": "Acme"})}}
    archive = P.build_archive(log_store, [target], "pruner", now)
    assert archive["manifest"]["event_count"] >= 1
    events = P.restore_events_from_archive(archive)
    assert events and events[0]["kind"] == "entity"
    assert events[0]["payload"]["properties"]["hq"] == "NYC"


# ── unit: fail-closed signature verification on restore (both backends) ──────────────────────────
def _signed_archive(store, key):
    from datetime import datetime, timezone
    store.append_events([{"kind": "entity", "entity_type": "company", "entity_key": "Acme",
                          "payload": {"properties": {"name": "Acme", "hq": "NYC"}}}])
    store.apply_incremental()
    now = datetime(2026, 7, 17, tzinfo=timezone.utc)
    target = {"target": {"type": "entity", "entity_type": "company",
                         "natural_key": store.derive_key("company", {"name": "Acme"})}}
    return P.build_archive(store, [target], "pruner", now, sync_key=key)


def test_restore_valid_signed_archive_roundtrips(log_store, monkeypatch):
    monkeypatch.setenv("CG_SYNC_KEY", "team-secret")
    archive = _signed_archive(log_store, "team-secret")
    assert isinstance(archive.get("signature"), str)
    events = P.restore_events_from_archive(archive)          # verifies with the env key
    assert events and events[0]["payload"]["properties"]["hq"] == "NYC"


def test_restore_rejects_body_tampered_archive(log_store, monkeypatch):
    monkeypatch.setenv("CG_SYNC_KEY", "team-secret")
    archive = _signed_archive(log_store, "team-secret")
    archive["events"][0]["payload"]["properties"]["hq"] = "TAMPERED"
    with pytest.raises(ValueError):
        P.restore_events_from_archive(archive)              # restore NOTHING on a tampered body


def test_restore_rejects_wrong_key(log_store, monkeypatch):
    archive = _signed_archive(log_store, "team-secret")
    monkeypatch.setenv("CG_SYNC_KEY", "different-key")
    with pytest.raises(ValueError):
        P.restore_events_from_archive(archive)              # wrong key -> rejected


def test_restore_rejects_signed_archive_with_no_key(log_store, monkeypatch):
    archive = _signed_archive(log_store, "team-secret")
    monkeypatch.delenv("CG_SYNC_KEY", raising=False)
    with pytest.raises(ValueError):
        P.restore_events_from_archive(archive)              # signed but unverifiable -> rejected


def test_restore_rejects_unsigned_archive_when_key_configured(log_store, monkeypatch):
    monkeypatch.delenv("CG_SYNC_KEY", raising=False)
    archive = _signed_archive(log_store, None)              # built with no key -> unsigned
    assert "signature" not in archive
    monkeypatch.setenv("CG_SYNC_KEY", "team-secret")
    with pytest.raises(ValueError):
        P.restore_events_from_archive(archive)              # a signed archive was expected


def test_restore_verifies_before_reconstructing_events(log_store, monkeypatch):
    monkeypatch.setenv("CG_SYNC_KEY", "team-secret")
    archive = _signed_archive(log_store, "team-secret")
    archive["events"][0]["kind"] = "document"              # tamper the event stream itself
    with pytest.raises(ValueError):
        P.restore_events_from_archive(archive)              # raises before any event is reconstructed
