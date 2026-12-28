"""Fable #17 — TEAM SYNC AS SIGNED LOG REPLICATION.

Actor identity (real per-instance attribution), signed segment export, verified idempotent
import, and the honest additive merge semantics. Log-level tests run on BOTH backends via the
`log_store` conformance fixture; two-instance convergence/round-trip use isolated SQLite stores
(two teammates cannot share one Postgres DB); one full embedded (SQLite+Kùzu) e2e drives the CLI.
"""
import os
import shutil
import tempfile

import pytest

from canongraph.topology import load_topology

KEY = "team-shared-secret-key"
TOPO_PATH = "topologies/buyout-pe.yaml"


def _topo():
    return load_topology(TOPO_PATH)


def _sqlite_store(tmp, resolution_topo):
    from canongraph.backends.sqlite_log_store import SqliteLogStore
    t = resolution_topo
    s = SqliteLogStore(
        os.path.join(tmp, "log.sqlite"),
        resolution=t.resolution_map(),
        entity_types=[e.key for e in t.entities],
        relationships={r.key: (r.from_, r.to) for r in t.relationships})
    s.init_schema()
    return s


@pytest.fixture()
def two_stores():
    """Two isolated SQLite log stores = two teammates A and B."""
    t = _topo()
    da, db = tempfile.mkdtemp(), tempfile.mkdtemp()
    a, b = _sqlite_store(da, t), _sqlite_store(db, t)
    yield a, b
    a.close(); b.close()
    shutil.rmtree(da, ignore_errors=True); shutil.rmtree(db, ignore_errors=True)


def _company(name, actor, **props):
    return {"kind": "entity", "entity_type": "company", "entity_key": name,
            "payload": {"properties": {"name": name, **props}}, "actor": actor}


# ── 1. Actor identity ────────────────────────────────────────────────────────────────────────



def test_configured_actor_backward_compatible(monkeypatch):
    """Absent CG_ACTOR (and no profile actor) -> None, so the write paths keep their legacy
    'assistant'/'user' default (backward compatible)."""
    from canongraph.profile import configured_actor, instance_actor
    monkeypatch.delenv("CG_ACTOR", raising=False)
    assert configured_actor() is None
    assert configured_actor({"actor": "carol"}) == "carol"
    monkeypatch.setenv("CG_ACTOR", "dave")
    assert configured_actor() == "dave"                 # env wins over profile
    assert configured_actor({"actor": "carol"}) == "dave"
    assert instance_actor() == "dave"


# ── 2. Signed export + verified idempotent import (log level, BOTH backends) ───────────────────

def test_round_trip_into_reset_store(log_store):
    """Export from a populated store, wipe it, then import the segment back -> the entities /
    relationships / documents are reconstructed, attributed to the ORIGINATING actor. Runs on
    Postgres AND SQLite via the conformance fixture."""
    from canongraph import sync
    topo = _topo()
    log_store.append_events([
        _company("Acme", "alice", hq="Boston"),
        {"kind": "entity", "entity_type": "deal", "entity_key": "Alpha",
         "payload": {"properties": {"codename": "Alpha"}}, "actor": "alice"},
        {"kind": "relationship", "actor": "alice", "payload": {
            "rel_key": "targets", "from_type": "deal", "from_key": "Alpha",
            "to_type": "company", "to_key": "Acme", "properties": {}}},
        {"kind": "document", "source": "memo", "actor": "alice",
         "payload": {"doc_id": "d1", "text": "Acme memo", "source": "memo",
                     "links": [{"entity_type": "company", "entity_key": "Acme"}]}}])
    seg = sync.build_segment(log_store, topo, actor="alice", key=KEY)
    assert seg["manifest"]["event_count"] == 4
    assert seg["manifest"]["actor"] == "alice"

    log_store.reset(destroy_log=True)
    assert log_store.read_events() == []
    res = sync.import_segment(log_store, seg, key=KEY, topo=topo)
    assert res["appended"] == 4 and res["skipped"] == 0
    log_store.replay()

    ents = {e["natural_key"]: e for e in log_store.current_entities()}
    acme = next(e for k, e in ents.items() if "acme" in k)
    assert acme["properties"]["hq"] == "Boston"
    assert len(log_store.current_relationships()) == 1
    assert {d["doc_id"] for d in log_store.current_documents()} == {"d1"}
    # Attribution: the imported event carries the ORIGINATING actor, not the importer.
    prov = log_store.entity_provenance("company", acme["natural_key"])
    assert prov and prov[0]["actor"] == "alice"


def test_import_is_idempotent(log_store):
    """Importing the SAME segment twice appends 0 the second time; state is unchanged."""
    from canongraph import sync
    topo = _topo()
    log_store.append_events([_company("Acme", "alice"), _company("Beta", "alice")])
    seg = sync.build_segment(log_store, topo, actor="alice", key=KEY)
    log_store.reset(destroy_log=True)

    first = sync.import_segment(log_store, seg, key=KEY, topo=topo)
    assert first["appended"] == 2
    n_events = len(log_store.read_events())
    second = sync.import_segment(log_store, seg, key=KEY, topo=topo)
    assert second["appended"] == 0 and second["skipped"] == 2
    assert len(log_store.read_events()) == n_events   # nothing added on the re-import


def test_tampered_and_wrong_key_rejected(log_store):
    """A flipped byte OR a wrong CG_SYNC_KEY is REJECTED fail-closed: nothing is imported."""
    from canongraph import sync
    topo = _topo()
    log_store.append_events([_company("Acme", "alice", hq="Boston")])
    seg = sync.build_segment(log_store, topo, actor="alice", key=KEY)
    log_store.reset(destroy_log=True)

    # (a) tamper: flip a payload byte -> signature no longer matches.
    import copy
    tampered = copy.deepcopy(seg)
    tampered["events"][0]["payload"]["properties"]["hq"] = "EVIL"
    with pytest.raises(sync.SyncError, match="signature"):
        sync.import_segment(log_store, tampered, key=KEY, topo=topo)
    assert log_store.read_events() == []              # imported nothing

    # (b) wrong key.
    with pytest.raises(sync.SyncError, match="signature"):
        sync.import_segment(log_store, seg, key="not-the-team-key", topo=topo)
    assert log_store.read_events() == []


def test_incompatible_topology_refused(log_store):
    """A segment whose topology fingerprint doesn't match the local schema is refused, not blindly
    imported."""
    from canongraph import sync
    topo = _topo()
    log_store.append_events([_company("Acme", "alice")])
    seg = sync.build_segment(log_store, topo, actor="alice", key=KEY)
    log_store.reset(destroy_log=True)
    # Forge an incompatible fingerprint, then RE-SIGN so it passes the HMAC check and the topology
    # guard is what must reject it (isolating the guard from the signature check).
    seg["manifest"]["topology"]["fingerprint"] = "deadbeefdeadbeef"
    seg["signature"] = sync._sign(
        {"manifest": seg["manifest"], "events": seg["events"]}, KEY)
    with pytest.raises(sync.SyncError, match="incompatible topology"):
        sync.import_segment(log_store, seg, key=KEY, topo=topo)
    assert log_store.read_events() == []


@pytest.mark.parametrize("events", ["not-a-list", {"kind": "entity"}, 42])
def test_verify_segment_rejects_non_list_events(events):
    """Hardening: a validly-SIGNED segment whose `events` is not a LIST (a string/dict/int) must
    fail with a clean SyncError, not an uncaught TypeError deeper in the import path. Not
    attacker-reachable (forgery needs CG_SYNC_KEY) — this is clean, fail-closed behavior."""
    from canongraph import sync
    manifest = {"format": sync.FORMAT}
    seg = {"manifest": manifest, "events": events}
    seg["signature"] = sync._sign({"manifest": manifest, "events": events}, KEY)  # correctly signed
    with pytest.raises(sync.SyncError, match="events.*list"):
        sync.verify_segment(seg, KEY)


def test_verify_segment_rejects_non_dict_manifest():
    """Companion guard: a signed segment whose `manifest` is not a dict must raise SyncError, not
    crash when the format field is read off it."""
    from canongraph import sync
    seg = {"manifest": "not-a-dict", "events": []}
    seg["signature"] = sync._sign({"manifest": "not-a-dict", "events": []}, KEY)
    with pytest.raises(sync.SyncError, match="manifest.*dict"):
        sync.verify_segment(seg, KEY)


def test_export_requires_key(log_store):
    from canongraph import sync
    with pytest.raises(sync.SyncError, match="team sync key"):
        sync.build_segment(log_store, _topo(), actor="alice", key=None)


# ── 4. Full embedded (SQLite + Kùzu) e2e through the CLI ───────────────────────────────────────

def _cli(argv):
    import contextlib
    import io
    import canongraph.cli as C
    buf = io.StringIO()
    with contextlib.redirect_stdout(buf):
        code = C.main(argv)
    return code, buf.getvalue()


def test_cli_sync_export_import_embedded_e2e(monkeypatch, tmp_path):
    """End-to-end over the CLI on the EMBEDDED backend (SQLite + Kùzu, zero external services):
    populate teammate A's log, `sync export` a signed segment, `sync import` it into teammate B,
    and confirm B's GRAPH projection (Kùzu) now holds A's entities/relationship + document,
    attributed to A. Also confirms fail-closed on a wrong key and idempotency on re-import."""
    from canongraph import profile as P
    from canongraph.backends.sqlite_log_store import SqliteLogStore

    monkeypatch.setenv("CANONGRAPH_HOME", str(tmp_path))
    for var in ("CG_TOPOLOGY", "CG_DATA_DIR", "CG_BACKEND", "CANONGRAPH_PROFILE"):
        monkeypatch.delenv(var, raising=False)
    monkeypatch.setenv("CG_SYNC_KEY", KEY)
    monkeypatch.setenv("CG_ACTOR", "alice")

    # Two profiles with the SAME topology (so their fingerprints match) = two teammates.
    P.create_profile("teamA", topology_src=TOPO_PATH)
    P.create_profile("teamB", topology_src=TOPO_PATH)
    a_root = P.profile_dir("teamA")

    # Populate A's LOG directly (export reads the log only; no need to open A's graph).
    t = _topo()
    a_log = SqliteLogStore(
        os.path.join(a_root, "log.sqlite"), resolution=t.resolution_map(),
        entity_types=[e.key for e in t.entities],
        relationships={r.key: (r.from_, r.to) for r in t.relationships})
    a_log.init_schema()
    a_log.append_events([
        _company("Acme", "alice", hq="Boston"),
        {"kind": "entity", "entity_type": "sector", "entity_key": "Cyber",
         "payload": {"properties": {"name": "Cyber"}}, "actor": "alice"},
        {"kind": "relationship", "actor": "alice", "payload": {
            "rel_key": "in_sector", "from_type": "company", "from_key": "Acme",
            "to_type": "sector", "to_key": "Cyber"}},
        {"kind": "document", "source": "memo", "actor": "alice",
         "payload": {"doc_id": "d1", "text": "Acme is a cyber company.", "source": "memo",
                     "links": [{"entity_type": "company", "entity_key": "Acme"}]}}])
    a_log.close()

    seg_path = os.path.join(str(tmp_path), "segment.json")
    code, out = _cli(["--profile", "teamA", "sync", "export", "--out", seg_path])
    assert code == 0 and "exported 4 event(s)" in out and os.path.exists(seg_path)

    # Wrong key -> fail closed (import nothing).
    monkeypatch.setenv("CG_SYNC_KEY", "wrong-key")
    code, _ = _cli(["--profile", "teamB", "sync", "import", seg_path])
    assert code == 1
    monkeypatch.setenv("CG_SYNC_KEY", KEY)

    # Correct key -> import + rebuild the graph projection.
    code, out = _cli(["--profile", "teamB", "sync", "import", seg_path])
    assert code == 0 and "imported 4 new event(s) from 'alice'" in out

    # Assert B's GRAPH holds A's facts, and the log attributes them to alice.
    from canongraph.backends.factory import make_backend
    b_log, b_graph = make_backend(t, backend="embedded", data_dir=P.profile_dir("teamB"))
    try:
        rows = b_graph.run_named_query(
            {"match": [{"node": "c", "type": "company"}, {"rel": "in_sector"},
                       {"node": "s", "type": "sector"}], "return": {"c": "c.name", "s": "s.name"}})
        assert rows == [{"c": "Acme", "s": "Cyber"}]
        assert {d["doc_id"] for d in b_log.current_documents()} == {"d1"}
        acme = next(e for e in b_log.current_entities()
                    if e["entity_type"] == "company" and "acme" in e["natural_key"])
        prov = b_log.entity_provenance("company", acme["natural_key"])
        assert prov and prov[0]["actor"] == "alice"
    finally:
        b_log.close(); b_graph.close()

    # Idempotent: a second import of the same segment adds 0.
    code, out = _cli(["--profile", "teamB", "sync", "import", seg_path])
    assert code == 0 and "imported 0 new event(s)" in out


# ── 3. Convergence + the honest conflict boundary (two isolated SQLite teammates) ──────────────

def _exchange(a, b, topo):
    """Full bidirectional exchange: A imports B's segment and B imports A's, then both replay."""
    from canongraph import sync
    seg_a = sync.build_segment(a, topo, actor="alice", key=KEY)
    seg_b = sync.build_segment(b, topo, actor="bob", key=KEY)
    sync.import_segment(b, seg_a, key=KEY, topo=topo)
    sync.import_segment(a, seg_b, key=KEY, topo=topo)
    a.replay(); b.replay()


def _materialized(store):
    return {e["natural_key"]: dict(e["properties"]) for e in store.current_entities()}


def test_convergence_non_conflicting(two_stores):
    """A ingests facts about {α}, B about {β}, plus ONE shared-name entity with DIFFERENT
    (additive) properties. After a full A<->B exchange, both converge to IDENTICAL materialized
    state — disjoint facts union, the shared-name entity resolves/merges to one."""
    a, b = two_stores
    topo = _topo()
    a.append_events([
        _company("Acme", "alice", hq="Boston"),
        _company("Shared Corp", "alice", founded="1999")])
    b.append_events([
        _company("Beta", "bob", hq="Berlin"),
        _company("Shared Corp", "bob", ceo="Pat")])   # same name, DIFFERENT field
    _exchange(a, b, topo)

    ea, eb = _materialized(a), _materialized(b)
    # Both hold all three companies (disjoint α/β union + one shared).
    assert set(k for k in ea) == set(k for k in eb)
    assert len(ea) == 3
    shared_a = next(v for k, v in ea.items() if "shared" in k)
    shared_b = next(v for k, v in eb.items() if "shared" in k)
    # Non-conflicting fields on the shared entity union identically on both sides.
    assert shared_a == shared_b == {"name": "Shared Corp", "founded": "1999", "ceo": "Pat"}
    assert ea == eb                                    # fully converged


def test_conflicting_same_field_is_last_by_local_order(two_stores):
    """Pin the HONEST v1 boundary: when both teammates set the SAME field of the SAME entity to
    DIFFERENT values, there is NO principled merge — each side ends up with the value applied LAST
    in its own local replay order (the foreign import, appended after its own event). The two
    instances DIVERGE on that field. Documented, not surprising."""
    a, b = two_stores
    topo = _topo()
    a.append_events([_company("Acme", "alice", stage="early")])
    b.append_events([_company("Acme", "bob", stage="late")])
    _exchange(a, b, topo)

    acme_a = next(v for k, v in _materialized(a).items() if "acme" in k)
    acme_b = next(v for k, v in _materialized(b).items() if "acme" in k)
    # A appended B's event last -> A shows B's value; B appended A's event last -> B shows A's.
    assert acme_a["stage"] == "late"
    assert acme_b["stage"] == "early"
    assert acme_a["stage"] != acme_b["stage"]          # v1 does NOT auto-reconcile same-field edits


# ── 5. Retraction is DURABLE against re-import (tombstone, Finding 1) ───────────────────────────

def _seg_with(store, events, actor="alice"):
    """Append `events` to `store` then build a signed segment over its full fact log."""
    from canongraph import sync
    store.append_events(events)
    return sync.build_segment(store, _topo(), actor=actor, key=KEY)


def _idem_of(store, kind, match):
    """The idem_key of the FIRST log event of `kind` for which `match(event)` is true."""
    return next(e["idem_key"] for e in store.read_events()
               if e["kind"] == kind and match(e))


def test_retracted_entity_durable_against_reimport(log_store):
    """Finding 1 (Important): B imports A's segment (fact F present) -> B retracts F -> B RE-imports
    A's SAME segment. The tombstone (retracted_idem_keys) makes the re-import a no-op for F, so a
    locally-'forgotten' fact is NOT resurrected. Both backends via the conformance fixture."""
    from canongraph import sync
    topo = _topo()
    seg = _seg_with(log_store, [_company("Acme", "alice", hq="Boston")])
    log_store.reset(destroy_log=True)                  # B starts empty

    assert sync.import_segment(log_store, seg, key=KEY, topo=topo)["appended"] == 1
    log_store.replay()
    f_key = _idem_of(log_store, "entity", lambda e: "acme" in (e["entity_key"] or "").lower())
    assert any("acme" in k for k in _materialized(log_store))   # F present

    log_store.retract_entity("company", "Acme")        # forget F
    log_store.replay()
    assert not any("acme" in k for k in _materialized(log_store))   # F gone
    assert f_key in log_store.retracted_idem_keys()    # tombstoned (hash only)

    res = sync.import_segment(log_store, seg, key=KEY, topo=topo)   # RE-import A's segment
    assert res["appended"] == 0                         # tombstone refuses F
    log_store.replay()
    assert not any("acme" in k for k in _materialized(log_store))   # still gone


def test_retracted_relationship_durable_against_reimport(log_store):
    """Analogous to the entity case for retract_relationship: a re-import does NOT resurrect a
    locally-retracted edge (its idem_key is tombstoned); the endpoint entities stay present."""
    from canongraph import sync
    topo = _topo()
    seg = _seg_with(log_store, [
        _company("Acme", "alice"),
        {"kind": "entity", "entity_type": "sector", "entity_key": "Cyber",
         "payload": {"properties": {"name": "Cyber"}}, "actor": "alice"},
        {"kind": "relationship", "actor": "alice", "payload": {
            "rel_key": "in_sector", "from_type": "company", "from_key": "Acme",
            "to_type": "sector", "to_key": "Cyber"}}])
    log_store.reset(destroy_log=True)

    assert sync.import_segment(log_store, seg, key=KEY, topo=topo)["appended"] == 3
    log_store.replay()
    rel_key = _idem_of(log_store, "relationship", lambda e: True)
    assert len(log_store.current_relationships()) == 1

    log_store.retract_relationship("in_sector", "Acme", "Cyber")
    log_store.replay()
    assert log_store.current_relationships() == []
    assert rel_key in log_store.retracted_idem_keys()

    res = sync.import_segment(log_store, seg, key=KEY, topo=topo)   # re-import
    assert res["appended"] == 0                         # edge tombstoned; entities already present
    log_store.replay()
    assert log_store.current_relationships() == []      # edge not resurrected
    assert len(_materialized(log_store)) == 2           # both endpoints survive


def test_tombstone_survives_rebuild(log_store):
    """The tombstone is DERIVED from the retained `retraction` markers, so a full rebuild_from_log
    (replay) preserves it: retracted_idem_keys() still returns the purged key and a re-import still
    refuses F after replay."""
    from canongraph import sync
    topo = _topo()
    seg = _seg_with(log_store, [_company("Acme", "alice")])
    log_store.reset(destroy_log=True)
    sync.import_segment(log_store, seg, key=KEY, topo=topo)
    log_store.replay()
    f_key = _idem_of(log_store, "entity", lambda e: "acme" in (e["entity_key"] or "").lower())
    log_store.retract_entity("company", "Acme")

    log_store.replay()                                  # full rebuild from the log
    assert f_key in log_store.retracted_idem_keys()     # still tombstoned after replay
    assert sync.import_segment(log_store, seg, key=KEY, topo=topo)["appended"] == 0


def test_non_retracted_fact_still_imports(log_store):
    """Regression: the tombstone blocks ONLY the retracted fact. With F tombstoned, importing a
    segment carrying F AND a brand-new fact G appends G normally (F skipped)."""
    from canongraph import sync
    topo = _topo()
    seg_fg = _seg_with(log_store, [_company("Acme", "alice"), _company("Beta", "alice")])
    log_store.reset(destroy_log=True)
    sync.import_segment(log_store, seg_fg, key=KEY, topo=topo)
    log_store.replay()
    log_store.retract_entity("company", "Acme")         # forget only F=Acme
    log_store.replay()

    res = sync.import_segment(log_store, seg_fg, key=KEY, topo=topo)   # re-import F+G
    assert res["appended"] == 0                          # F tombstoned, G already present
    # And a FRESH G (Gamma) not seen before still imports past the tombstone.
    seg_g = sync.build_segment(
        _fresh_source([_company("Gamma", "alice")]), topo, actor="alice", key=KEY)
    res2 = sync.import_segment(log_store, seg_g, key=KEY, topo=topo)
    assert res2["appended"] == 1                         # G imports normally
    log_store.replay()
    mats = _materialized(log_store)
    assert any("gamma" in k for k in mats) and not any("acme" in k for k in mats)


def test_signed_but_malformed_segment_raises_syncerror(log_store):
    """Finding 3: a validly-SIGNED segment whose events are malformed — an undeclared entity type
    (ValueError) or a missing `kind` (KeyError) — raises SyncError (not a raw traceback) and imports
    NOTHING (atomic validate-first; the log is untouched)."""
    from canongraph import sync
    topo = _topo()
    seg = _seg_with(log_store, [_company("Acme", "alice")])
    log_store.reset(destroy_log=True)

    # (a) undeclared entity type -> ValueError inside append validation, re-signed so it passes HMAC.
    bad_type = _resign({**seg, "events": [
        {**seg["events"][0], "entity_type": "bogus_type"}]})
    with pytest.raises(sync.SyncError, match="validation"):
        sync.import_segment(log_store, bad_type, key=KEY, topo=topo)
    assert log_store.read_events() == []                 # nothing imported

    # (b) missing `kind` -> KeyError during dedup, likewise wrapped as SyncError.
    ev = {k: v for k, v in seg["events"][0].items() if k != "kind"}
    bad_kind = _resign({**seg, "events": [ev]})
    with pytest.raises(sync.SyncError, match="validation"):
        sync.import_segment(log_store, bad_kind, key=KEY, topo=topo)
    assert log_store.read_events() == []


def _resign(seg):
    """Re-HMAC a mutated segment with the team key so it passes verify_segment (isolating the
    downstream validation path from the signature check)."""
    from canongraph import sync
    out = {"manifest": seg["manifest"], "events": seg["events"]}
    out["signature"] = sync._sign(out, KEY)
    return out


def _fresh_source(events):
    """A throwaway SQLite store (source teammate) holding `events`, for building an extra segment."""
    t = _topo()
    d = tempfile.mkdtemp()
    s = _sqlite_store(d, t)
    s.append_events(events)
    return s


# ── 6. CLI reports a malformed-but-signed segment cleanly (Finding 3) ──────────────────────────

def _cli_err(argv):
    """Run the CLI capturing BOTH stdout and stderr (the clean error goes to stderr)."""
    import contextlib
    import io
    import canongraph.cli as C
    out, err = io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        code = C.main(argv)
    return code, out.getvalue(), err.getvalue()


def test_cli_sync_import_malformed_segment_exits_nonzero(monkeypatch, tmp_path):
    """A validly-signed segment whose events are malformed (undeclared entity type) makes
    `sync import` exit NON-ZERO with a readable message on stderr — no uncaught traceback — and
    imports nothing (Finding 3 through the CLI)."""
    import json
    from canongraph import profile as P, sync

    monkeypatch.setenv("CANONGRAPH_HOME", str(tmp_path))
    for var in ("CG_TOPOLOGY", "CG_DATA_DIR", "CG_BACKEND", "CANONGRAPH_PROFILE"):
        monkeypatch.delenv(var, raising=False)
    monkeypatch.setenv("CG_SYNC_KEY", KEY)
    monkeypatch.setenv("CG_ACTOR", "alice")
    P.create_profile("teamB", topology_src=TOPO_PATH)

    # Build a good segment (from a throwaway source), corrupt one event's type, then RE-SIGN.
    seg = sync.build_segment(
        _fresh_source([_company("Acme", "alice")]), _topo(), actor="alice", key=KEY)
    seg["events"][0]["entity_type"] = "bogus_type"
    seg["signature"] = sync._sign({"manifest": seg["manifest"], "events": seg["events"]}, KEY)
    seg_path = os.path.join(str(tmp_path), "bad.json")
    with open(seg_path, "w", encoding="utf-8") as f:
        json.dump(seg, f)

    code, out, err = _cli_err(["--profile", "teamB", "sync", "import", seg_path])
    assert code == 1                                   # clean non-zero exit, not a crash
    assert "validation" in err.lower()                 # readable message
    assert "Traceback" not in err and "Traceback" not in out
