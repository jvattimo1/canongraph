"""Graph 2.0 E2: an existing data-room memory built on the old universal topology moves onto the
diligence topology — one reversible schema event — so the table records, cell-cited figures and
typed table links reach it through their ordinary triggers. Undo restores the projection exactly.
Synthetic, invented names.

DELIBERATE-BREAK (each applied, seen to fail, reverted):
  * `target_spec` taking the diligence person def as is (dropping `affiliation`) ->
    test_the_target_keeps_identity_and_every_property fails.
  * `target_spec` not retiring `opportunity` -> test_the_switch_turns_the_table_expansion_on fails.
  * `undo` skipping the backfill runs -> test_undo_restores_the_projection_exactly fails.
  * `undo` not passing `undoes` -> test_undo_restores_the_projection_exactly fails (the switch
    still reads as live).
"""
import json
import os
import sqlite3

import pytest

from canongraph import graph2 as G
from canongraph import server as S
from canongraph import spotter as SP
from canongraph.schema_log import spec_hash, state_of
from canongraph.tabular import records as R
from canongraph.topology import Topology, load_topology
from tests.autonomy_fixtures import FakeModel
from tests.test_table_expand_e2e import _export

ROOM = {
    "Financial due diligence report.md": "Quality of earnings. Harbor Analytics revenue grew.",
    "Board pack March.md": "Board meeting. Daniel Ferreira presented. Cortland Freight renewed.",
    "Share purchase agreement.md": "This Agreement is made between Harbor Analytics and "
                                   "Kestrel Growth Partners. WHEREAS the parties agree.",
}


def _old_universal():
    """The universal core plus the sales pack (`opportunity`) — the shape older data rooms were built on."""
    from canongraph import packs
    core = load_topology(os.path.join(os.path.dirname(G.__file__), "topologies", "universal.yaml"))
    return Topology.model_validate(packs.enabled_spec(core, "sales")[0])


def _home(tmp_path, monkeypatch, topology=None):
    if topology is None:
        import yaml
        from canongraph.schema_log import spec_of
        topology = str(tmp_path / "old-universal.yaml")
        with open(topology, "w") as f:
            yaml.safe_dump(spec_of(_old_universal()), f, sort_keys=False)
    stage = tmp_path / "docs"
    stage.mkdir()
    monkeypatch.setenv("CANONGRAPH_HOME", str(tmp_path / "cg"))
    for v in ("CG_TOPOLOGY", "CG_DATA_DIR", "CG_BACKEND", "CANONGRAPH_PROFILE", "CG_READ_ONLY",
              "CG_CONDUCTOR", "CG_TABLE_BACKFILL", "CG_TABLE_EXPAND", "CG_SPINE_ADMISSION",
              "CANONGRAPH_LOCK_MEMORIES"):
        monkeypatch.delenv(v, raising=False)
    monkeypatch.setenv("CG_SPOTTER", "on")
    monkeypatch.setenv("CG_EXTRACTION_MODE", "inline")
    monkeypatch.setenv("CG_INGEST_ROOTS", str(stage))
    SP._reset_for_tests()
    monkeypatch.setattr(SP, "model", lambda: FakeModel())
    from canongraph import profile as P
    P.create_profile("room", topology_src=topology)
    P.set_active_profile("room")
    S._reset_backend()
    return stage


@pytest.fixture()
def room(tmp_path, monkeypatch):
    """An old data room: universal topology, a pipeline export (rows became `opportunity` nodes)
    and three data-room documents."""
    stage = _home(tmp_path, monkeypatch)
    # built the way an older version built it: the rows became nodes, no records (a deal-flow schema
    # now takes the table expansion on its own - F4 - so the old state is made with it off)
    monkeypatch.setenv("CG_TABLE_EXPAND", "off")
    p = str(stage / "pipeline.xlsx")
    _export(p)
    S.ingest_file(p)
    for name, text in ROOM.items():
        f = stage / name
        f.write_text(text)
        S.ingest_file(str(f))
    S.wait_for_extraction(300)
    monkeypatch.delenv("CG_TABLE_EXPAND")
    yield S
    S._reset_backend()
    SP._reset_for_tests()


def _types(s):
    return {r["entity_type"] for r in s.query("SELECT entity_type FROM entity WHERE demoted = 0")}


# ── the target schema ────────────────────────────────────────────────────────────────────────

def test_the_target_keeps_identity_and_every_property():
    old = _old_universal()
    assert "opportunity" in {e.key for e in old.entities}
    spec = G.target_spec(old)
    t = Topology.model_validate(spec)
    ents = {e.key: e for e in t.entities}
    assert t.vertical == "diligence" and G.graph2_ready(t)
    assert {"business_unit", "contract"} <= set(ents)
    for k in ("metric", "topic", "event", "task", "decision", "opportunity"):
        assert ents[k].retired, k
    assert not ents["project"].retired                       # a spine type, kept
    for e in old.entities:                                   # nothing is dropped
        assert e.key in ents
        assert set(e.properties) <= set(ents[e.key].properties), e.key
        assert list(ents[e.key].resolution_keys) == list(e.resolution_keys), e.key
    assert {r.key for r in old.relationships} <= {r.key for r in t.relationships}
    # the diligence wording is what extraction reads now
    dil = {e.key: e for e in G.diligence_topology().entities}
    assert ents["organization"].description == dil["organization"].description


# ── offering it ──────────────────────────────────────────────────────────────────────────────

def test_a_data_room_is_offered_the_upgrade(room):
    a = G.assess(room)
    assert a["offer"] is True and a["state"] == "offered", a
    assert a["data_room_documents"] >= 3


def test_a_memory_that_is_not_a_data_room_is_not_offered(tmp_path, monkeypatch):
    stage = _home(tmp_path, monkeypatch)
    f = stage / "notes.md"
    f.write_text("Shopping list and a recipe.")
    S.ingest_file(str(f))
    a = G.assess(S)
    assert a["offer"] is False and a["state"] == "not_data_room"
    assert G.run(S, do_backup=False, backfill="none")["state"] == "refused"
    S._reset_backend()


def test_a_diligence_memory_needs_nothing(tmp_path, monkeypatch):
    _home(tmp_path, monkeypatch, "topologies/diligence.yaml")
    assert G.assess(S)["state"] == "ready"
    assert G.run(S, do_backup=False)["state"] == "nothing_to_do"
    S._reset_backend()


# ── the switch ───────────────────────────────────────────────────────────────────────────────

def test_the_switch_turns_the_table_expansion_on(room):
    s = room._store()
    assert "opportunity" in _types(s)
    assert R.find_records(s, [], limit=10)["count"] == 0
    rep = G.run(room, do_backup=False, backfill="inline", use_model=False)
    assert rep["state"] == "done", rep
    assert room._table_expansion_on()
    s = room._store()
    assert R.find_records(s, [], limit=1000)["count"] == 36       # the rows are records now
    ev = [e for e in s.read_events() if e["kind"] == "topology_set"][-1]
    assert (ev["payload"] or {}).get("actor") == G.ACTOR
    assert G.live_migration(s)["change_id"] == rep["change_id"]
    assert G.assess(room)["state"] == "migrated"
    # the old opportunity rows keep their rows (retired: kept, hidden), never deleted
    n = s.query("SELECT COUNT(*) AS n FROM entity WHERE entity_type = 'opportunity'")[0]["n"]
    assert n > 0
    # a second run does nothing
    assert G.run(room, do_backup=False)["state"] == "nothing_to_do"


def test_undo_restores_the_projection_exactly(room):
    # the baseline is the projection the log rebuilds to (an incremental projection may hold
    # rows a rebuild does not re-derive; the switch rebuilds, so compare like with like)
    room._projector().rebuild_from_log(floor=room._demote_floor())
    s = room._store()
    before = G.projection_digest(s)
    spec0 = spec_hash(state_of(s).topology())
    rep = G.run(room, do_backup=False, backfill="inline", use_model=False)
    assert rep["state"] == "done"
    assert G.projection_digest(room._store()) != before
    out = G.undo(room)
    assert out["state"] == "undone", out
    assert out["backfill_undone"] and out["backfill_undone"][0]["state"] == "undone"
    s = room._store()
    assert G.projection_digest(s) == before
    assert spec_hash(state_of(s).topology()) == spec0
    assert G.live_migration(s) is None
    assert room._table_expansion_on()                       # a deal-flow schema takes it on its own
    assert G.assess(room)["offer"] is True                       # it can be offered again
    assert G.undo(room)["state"] == "nothing_to_undo"


def test_a_persons_decisions_survive_the_switch_and_its_undo(room):
    S_ = room
    S_.ingest([{"kind": "entity", "entity_type": "organization", "entity_key": "Quillon Ltd",
                "payload": {"properties": {"name": "Quillon Ltd", "industry": "logistics"}}},
               {"kind": "entity", "entity_type": "organization", "entity_key": "Quillon Limited",
                "payload": {"properties": {"name": "Quillon Limited"}}},
               {"kind": "entity", "entity_type": "person", "entity_key": "Nadia Trell",
                "payload": {"properties": {"name": "Nadia Trell", "affiliation": "Quillon Ltd"}}}])
    S_.merge("organization", "Quillon Ltd", "Quillon Limited")
    S_.alias("organization", "Quillon Ltd", "Quillon")
    r = S_._propose_batch("document_extraction", [
        {"change": {"kind": "entity", "entity_type": "organization",
                    "properties": {"name": n}}, "evidence": None, "rationale": None,
         "confidence": None, "score": None, "extra": {}} for n in ("Verrow Group", "Ostlake plc")])
    pids = [x.get("proposal_id") or x.get("id") for x in r["results"]]
    S_.accept_proposal(pids[0])
    S_.reject_proposal(pids[1], reason="not a company")

    def snapshot():
        s = S_._store()
        return {"winner": s.find_endpoint_id("organization", "Quillon Limited"),
                "alias": s.find_endpoint_id("organization", "Quillon"),
                "accepted": s.find_endpoint_id("organization", "Verrow Group"),
                "rejected": s.find_endpoint_id("organization", "Ostlake plc"),
                "person": json.loads(s.query(
                    "SELECT properties FROM entity WHERE entity_id = %s",
                    (s.find_endpoint_id("person", "Nadia Trell"),))[0]["properties"]),
                "statuses": {p["proposal_id"]: p["status"] for p in S_.list_proposals(
                    status=None, limit=500)["proposals"] if p["proposal_id"] in pids}}
    snap = snapshot()
    assert snap["winner"] and snap["winner"] == snap["alias"] and snap["accepted"]
    assert snap["rejected"] is None
    G.run(S_, do_backup=False, backfill="inline", use_model=False)
    assert snapshot() == snap
    G.undo(S_)
    assert snapshot() == snap


def test_backup_copies_the_memory_consistently(room):
    path = G.backup(room)
    assert os.path.isdir(path) and "/.backup/room/graph2-" in path
    c = sqlite3.connect(os.path.join(path, "log.sqlite"))
    head = c.execute("SELECT MAX(event_id) FROM event_log").fetchone()[0]
    c.close()
    assert head == room._store().head_event_id()
    assert os.path.exists(os.path.join(path, "topology.yaml"))
    assert not os.path.exists(os.path.join(path, "log.sqlite-wal"))
    for _ in range(3):
        G.backup(room)
    assert len(os.listdir(os.path.dirname(path))) == G.KEEP_BACKUPS


def test_the_migration_records_its_progress_and_backup(room):
    seen = []
    rep = G.run(room, progress=lambda r: seen.append(r["state"]), backfill="none")
    assert rep["state"] == "done" and os.path.isdir(rep["backup"])
    assert seen[:3] == ["starting", "backing_up", "backing_up"] and seen[-1] == "done"
    assert "switching" in seen
    st = G.status(room)
    assert st["run"]["state"] == "done" and st["can_undo"] is True


def test_the_worker_task_switches_and_queues_the_backfill(room):
    js = room._job_store()
    G.run_task(room, js, {"payload": {"op": "migrate"}})
    assert G.live_migration(room._store()) is not None
    assert js.task_pending("table_backfill")
    assert js.get_control(G.TASK)["state"] == "done"
    G.run_task(room, js, {"payload": {"op": "undo"}})
    assert G.live_migration(room._store()) is None
    assert js.get_control(G.TASK)["state"] == "undone"


# ── REST ─────────────────────────────────────────────────────────────────────────────────────

def test_rest_offers_previews_and_refuses_writes_when_read_only(room, monkeypatch):
    from starlette.testclient import TestClient
    c = TestClient(S.build_rest_app())
    got = c.get("/v1/graph2").json()
    assert got["offer"] is True and got["state"] == "offered"
    prev = c.get("/v1/graph2?preview=1").json()
    assert "business_unit" in prev["add_types"]
    assert any(x["type"] == "opportunity" for x in prev["retire"])
    monkeypatch.setenv("CG_READ_ONLY", "1")
    assert c.post("/v1/graph2", json={"op": "migrate"}).status_code == 403
    monkeypatch.delenv("CG_READ_ONLY")
    assert c.post("/v1/graph2", json={"op": "nonsense"}).status_code == 400


def test_the_cli_previews_runs_and_undoes(room, capsys):
    from canongraph.cli import main
    assert main(["graph2", "--dry-run", "--json"]) == 0
    prev = json.loads(capsys.readouterr().out)
    assert prev["offer"] is True and "business_unit" in prev["add_types"]
    assert main(["graph2", "--json", "--no-model", "--no-backup"]) == 0
    out = json.loads(capsys.readouterr().out)
    assert out["state"] == "done" and out["backfill"]["state"] == "done"
    assert main(["graph2", "--undo", "--json"]) == 0
    assert json.loads(capsys.readouterr().out)["state"] == "undone"


# ── fix round 1 ──────────────────────────────────────────────────────────────────────────────

def test_a_failed_rebuild_after_the_switch_still_records_the_change_id(room, monkeypatch):
    """I1: the switch event is appended before the rebuild; if the rebuild raises, the run is
    `failed` but the change_id is kept, so the app can offer Undo."""
    real = room._apply_schema_job_safe

    def rebuild_dies(r, op, params, **kw):
        out = real(r, op, params, **kw)
        return {"error": "RuntimeError: rebuild died", "code": "apply_failed",
                "change_ids": out["change_ids"]}

    monkeypatch.setattr(room, "_apply_schema_job_safe", rebuild_dies)
    rep = G.run(room, do_backup=False, backfill="none")
    assert rep["state"] == "failed"
    live = G.live_migration(room._store())
    assert live is not None and rep["change_id"] == live["change_id"]
    st = G.status(room)
    assert st["migrated"] and st["can_undo"] and st["run"]["change_id"] == live["change_id"]


def test_status_counts_decisions_made_since_the_upgrade_that_undo_would_remove(room, monkeypatch):
    from canongraph.tabular import backfill as bf
    G.run(room, do_backup=False, backfill="none")
    assert G.status(room)["decisions_at_risk"] == 0
    cid = G.live_migration(room._store())["change_id"]
    s = room._store()
    monkeypatch.setattr(bf, "load_state", lambda S: {"runs": [
        {"run_id": "r1", "head_before": cid, "status": "done"}]})
    # two tagged events of the run, plus a person's later decisions about two findings it filed
    monkeypatch.setattr(bf, "_events_of_run", lambda s_, rid, after=0, **kw: [101, 102, 103, 104])
    monkeypatch.setattr(G, "_run_decisions", lambda s_, rid, ids: 2)
    assert G.status(room)["decisions_at_risk"] == 2


def test_a_large_universal_data_room_is_offered_without_force(room, monkeypatch):
    """M6: ~315 documents of which ~1/3 are data-room types, topology universal -> offered."""
    from canongraph.doctypes import fold
    types = {f"d{i}": {"type": ("fdd" if i % 3 == 0 else "other")} for i in range(315)}
    monkeypatch.setattr(fold, "types", lambda store: types)
    a = G.assess(room)
    assert a["vertical"] == "universal"
    assert a["offer"] is True and a["state"] == "offered", a
    assert a["documents"] == 315 and a["data_room_documents"] == 105
