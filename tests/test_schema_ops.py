"""Phase 4 — the living schema: the topology is IN the log, and every schema verb is an event.

What these tests hold the line on:
  * the fold — a memory's first open moves its schema into the log; the yaml is a cache;
  * every verb — preview counts == what apply actually changes;
  * `rebuild(log) == projection` survives rename / retire / retype / merge / rename-back / undo,
    including a replay into an EMPTY database from the log alone;
  * entity ids never move across a rename (they are derived from the type's LINEAGE id), so
    citations, proposals and mentions still resolve after rename, merge and rename-back;
  * a re-extraction after a rename COLLIDES with the original proposal instead of duplicating;
  * gates live INSIDE the verbs (admin role, read-only, memory lock, in-use, migration marker);
  * D13 — nothing reachable from document content can change the schema.
"""
import json
import os
import sqlite3

import pytest

TOPO = """\
vertical: living
entities:
  - key: technology
    label: Technology
    description: A software technology or platform.
    properties: [name, cost, vendor]
  - key: person
    label: Person
    properties: [name, role]
  - key: company
    label: Company
    properties: [name]
relationships:
  - key: uses
    from: person
    to: technology
    rel_type: USES
  - key: works_at
    from: person
    to: company
    rel_type: WORKS_AT
queries: []
"""


@pytest.fixture()
def S(tmp_path, monkeypatch):
    monkeypatch.setenv("CANONGRAPH_HOME", str(tmp_path / "cg"))
    for v in ("CG_TOPOLOGY", "CG_DATA_DIR", "CG_BACKEND", "CANONGRAPH_PROFILE", "CG_TOKENS",
              "CG_AUTH_TOKEN", "CG_READ_ONLY", "CANONGRAPH_LOCK_MEMORIES",
              "CG_STRICT_PROPERTIES", "CG_AUTO_ACCEPT_MIN"):
        monkeypatch.delenv(v, raising=False)
    import canongraph.server as srv
    from canongraph import profile as P
    src = tmp_path / "living.yaml"
    src.write_text(TOPO)
    P.create_profile("living", topology_src=str(src))
    P.set_active_profile("living")
    srv._reset_backend()
    yield srv
    srv._reset_backend()


def _seed(S, tmp_path):
    """Three technologies, two people, edges, one ACCEPTED proposal with evidence (so there is a
    citation and a mention), one PENDING proposal naming `technology`."""
    S.ingest([
        {"kind": "entity", "entity_type": "technology", "entity_key": "Kafka",
         "payload": {"properties": {"name": "Kafka", "cost": "12", "vendor": "Apache"}}},
        {"kind": "entity", "entity_type": "technology", "entity_key": "Postgres",
         "payload": {"properties": {"name": "Postgres", "cost": "1,200"}}},
        {"kind": "entity", "entity_type": "technology", "entity_key": "Redis",
         "payload": {"properties": {"name": "Redis", "cost": "cheap"}}},
        {"kind": "entity", "entity_type": "person", "entity_key": "Ann",
         "payload": {"properties": {"name": "Ann", "role": "CTO"}}},
        {"kind": "entity", "entity_type": "person", "entity_key": "Bo",
         "payload": {"properties": {"name": "Bo"}}},
        {"kind": "relationship", "payload": {"rel_key": "uses", "from_type": "person",
                                             "from_key": "Ann", "to_type": "technology",
                                             "to_key": "Kafka"}},
        {"kind": "relationship", "payload": {"rel_key": "uses", "from_type": "person",
                                             "from_key": "Bo", "to_type": "technology",
                                             "to_key": "Redis"}},
    ])
    doc = tmp_path / "stack.md"
    doc.write_text("# Stack\n\nOur platform runs on Kafka for streaming events.\n")
    S.ingest_file(str(doc))
    passage = S.search("Kafka streaming", top_k=1)["passages"][0]
    span = {"chunk_id": passage["chunk_id"], "doc_id": passage["doc_id"],
            "char_start": passage["char_start"], "char_end": passage["char_end"]}
    acc = S.propose(origin="document_extraction",
                    change={"kind": "entity", "entity_type": "technology",
                            "properties": {"name": "Kafka"}}, evidence=[span])
    S.accept_proposal(acc["proposal_id"], actor="joe")
    pend = S.propose(origin="document_extraction",
                     change={"kind": "entity", "entity_type": "technology",
                             "properties": {"name": "Flink"}})
    return {"accepted": acc["proposal_id"], "pending": pend["proposal_id"], "span": span,
            "passage": passage}


def _snapshot(s):
    """Every derived table that must agree between a rebuild and the live projection."""
    ents = sorted((e["entity_id"], e["entity_type"], e["natural_key"],
                   json.dumps(e["properties"], sort_keys=True)) for e in s.current_entities())
    rels = sorted((r["rel_key"], r["from_entity_id"], r["to_entity_id"])
                  for r in s.current_relationships())
    props = sorted((p["proposal_id"], p["status"], json.dumps(p["change"], sort_keys=True))
                   for p in s.proposals(limit=10000))
    ev = sorted(tuple(r.get(k) for k in ("evidence_id", "entity_id", "rel_key", "from_entity_id",
                                        "to_entity_id", "chunk_id"))
                for r in s.query("SELECT * FROM assertion_evidence"))
    ident = sorted(tuple(r.values()) for r in s.query(
        "SELECT entity_type, source, source_id, entity_id FROM entity_identifier"))
    quar = sorted((q["entity_id"], q["property"], q["event_id"], json.dumps(q["raw_value"]))
                  for q in s.quarantined_values())
    return {"entities": ents, "relationships": rels, "proposals": props, "evidence": ev,
            "identifiers": ident, "quarantine": quar}


def _schema_events(s):
    from canongraph.schema_log import SCHEMA_KINDS
    return [e for e in s.read_events() if e["kind"] in SCHEMA_KINDS]


def _preview(S, op, **params):
    out = S.schema(op, params)
    assert "error" not in out, out
    return out


def _apply(S, op, preview=None, **params):
    pv = preview or _preview(S, op, **params)
    out = S.schema(op, params, confirm=True, preview_fingerprint=pv["preview_fingerprint"])
    assert out.get("applied"), out
    return pv, out


# ── the fold ────────────────────────────────────────────────────────────────────────────────

def test_first_open_moves_the_schema_into_the_log_exactly_once(S):
    s = S._store()
    evs = _schema_events(s)
    assert [e["kind"] for e in evs] == ["topology_set"]
    assert evs[0]["payload"]["actor"] == "system:bootstrap"
    S._reset_backend()
    assert len(_schema_events(S._store())) == 1, "a reopen must not append a second baseline"


def test_the_yaml_is_a_cache_and_a_hand_edit_is_adopted_not_lost(S):
    r = S._resolved()
    S._store()
    S._reset_backend()
    text = open(r.topology_path).read().replace("properties: [name]\nrelationships",
                                                "properties: [name, city]\nrelationships")
    open(r.topology_path, "w").write(text)
    s = S._store()
    kinds = [(e["kind"], e["payload"].get("actor")) for e in _schema_events(s)]
    assert kinds[-1] == ("topology_set", "system:adopted-topology-yaml")
    assert "city" in S._topo().entity("company").properties


def test_a_stale_cache_is_rewritten_from_the_log_not_adopted(S, tmp_path):
    _seed(S, tmp_path)
    _apply(S, "rename_type", **{"from": "technology", "to": "system"})
    r = S._resolved()
    cache = open(r.topology_path).read()
    assert cache.startswith("# canongraph: topology cache")
    # Simulate another process having renamed it back while THIS file stayed our (headered) cache.
    s = S._store()
    with s.write_lock():
        s.append_events([{"kind": "type_renamed", "payload": {"from": "system", "to": "technology",
                                                              "actor": "peer", "at": "t"}}])
    S._reset_backend()
    assert S._topo().entity("technology") is not None      # the log won
    assert "key: technology" in open(r.topology_path).read()


# ── rename type: preview == actual, ids stable, citations survive ────────────────────────────

def test_rename_type_preview_counts_equal_the_actual_change(S, tmp_path):
    """DELIBERATE-BREAK (applied, failed, restored): forcing replay down the untranslated path
    (`if plan.trivial:` -> `if True:` in SqliteLogStore.replay) fails this; so does minting ids
    from the display key instead of the lineage id (log_base._mint_entity_id)."""
    seed = _seed(S, tmp_path)
    s = S._store()
    ids_before = {e["entity_id"] for e in s.current_entities()}
    pv = _preview(S, "rename_type", **{"from": "technology", "to": "system"})
    imp = pv["impact"]
    # Kafka, Postgres, Redis (the Flink proposal is PENDING — no entity yet); Ann->Kafka, Bo->Redis
    assert (imp["entities"], imp["edges"], imp["evidence"]) == (3, 2, 1)
    assert imp["proposals"] == 2 and imp["proposals_pending"] == 1
    assert imp["relationship_types"] == ["uses"]
    _, out = _apply(S, "rename_type", preview=pv, **{"from": "technology", "to": "system"})
    s = S._store()
    systems = [e for e in s.current_entities() if e["entity_type"] == "system"]
    assert len(systems) == imp["entities"]
    assert not [e for e in s.current_entities() if e["entity_type"] == "technology"]
    assert {e["entity_id"] for e in s.current_entities()} == ids_before, "a rename moved an id"
    sys_ids = {e["entity_id"] for e in systems}
    edges = [r for r in s.current_relationships()
             if r["from_entity_id"] in sys_ids or r["to_entity_id"] in sys_ids]
    assert len(edges) == imp["edges"]
    mentioning = [p for p in s.proposals(limit=100) if p["change"].get("entity_type") == "system"]
    assert len(mentioning) == imp["proposals"]
    assert s.proposal(seed["pending"])["change"]["entity_type"] == "system"
    ev = [r for r in s.query("SELECT * FROM assertion_evidence") if r["entity_id"] in sys_ids]
    assert len(ev) == imp["evidence"]
    # the vocabulary moved with it
    topo = S.get_topology()
    assert {e["key"] for e in topo["entities"]} == {"system", "person", "company"}
    assert [r for r in topo["relationships"] if r["key"] == "uses"][0]["to"] == "system"
    assert S._topo().entity("system").type_id == "technology"


def test_citations_mentions_and_proposals_resolve_after_rename_merge_and_rename_back(S, tmp_path):
    """DELIBERATE-BREAK (applied, failed, restored): dropping the end-of-replay
    `_rewrite_evidence_ids` pass fails the merge half of this (the loser's citation is orphaned)."""
    seed = _seed(S, tmp_path)
    kafka = S.describe_entity("Kafka")
    assert kafka["evidence"], "setup: the accepted fact should cite its sentence"
    kid = kafka["entity_id"]

    _apply(S, "rename_type", **{"from": "technology", "to": "system"})
    after = S.describe_entity("Kafka")
    assert after["entity_id"] == kid and after["entity_type"] == "system"
    assert [e["evidence_id"] for e in after["evidence"]] == \
        [e["evidence_id"] for e in kafka["evidence"]]
    mentions = S._store().chunk_mentions([seed["span"]["chunk_id"]])[seed["span"]["chunk_id"]]
    assert kid in {m["id"] for m in mentions}

    # merge the cited entity INTO another one: its citation must follow the winner
    S.merge("system", "Postgres", "Kafka")
    pg = S.describe_entity("Postgres")
    assert pg["evidence"], "a merge orphaned the loser's citation"
    mentions = S._store().chunk_mentions([seed["span"]["chunk_id"]])[seed["span"]["chunk_id"]]
    assert pg["entity_id"] in {m["id"] for m in mentions}

    _apply(S, "rename_type", **{"from": "system", "to": "technology"})
    back = S.describe_entity("Postgres")
    assert back["entity_type"] == "technology" and back["evidence"]
    assert S._store().proposal(seed["accepted"])["change"]["entity_type"] == "technology"


def test_a_reextraction_after_a_rename_collides_instead_of_duplicating(S, tmp_path):
    """DELIBERATE-BREAK (applied, failed, restored): hashing the raw change instead of its
    lineage identity in proposals.new_proposal_id fails this."""
    seed = _seed(S, tmp_path)
    _apply(S, "rename_type", **{"from": "technology", "to": "system"})
    again = S.propose(origin="document_extraction",
                      change={"kind": "entity", "entity_type": "system",
                              "properties": {"name": "Flink"}})
    assert again["deduped"] is True
    assert again["proposal_id"] == seed["pending"]
    # and after a property rename too
    _apply(S, "rename_property", type="system", **{"from": "vendor", "to": "maker"})
    p1 = S.propose(origin="document_extraction",
                   change={"kind": "entity", "entity_type": "system",
                           "properties": {"name": "Kafka", "maker": "Apache"}})
    assert p1["deduped"] is False
    _apply(S, "rename_property", type="system", **{"from": "maker", "to": "vendor"})
    p2 = S.propose(origin="document_extraction",
                   change={"kind": "entity", "entity_type": "system",
                           "properties": {"name": "Kafka", "vendor": "Apache"}})
    assert p2["deduped"] is True and p2["proposal_id"] == p1["proposal_id"]


# ── the other verbs ─────────────────────────────────────────────────────────────────────────

def test_rename_property_preview_equals_actual_and_identity_is_refused(S, tmp_path):
    _seed(S, tmp_path)
    pv = _preview(S, "rename_property", type="technology", **{"from": "cost", "to": "price"})
    assert pv["impact"]["entities"] == 3
    _apply(S, "rename_property", preview=pv, type="technology", **{"from": "cost", "to": "price"})
    techs = [e for e in S._store().current_entities() if e["entity_type"] == "technology"]
    assert sum("price" in e["properties"] for e in techs) == 3
    assert not any("cost" in e["properties"] for e in techs)
    bad = S.schema("rename_property", {"type": "technology", "from": "name", "to": "title"})
    assert "resolution key" in bad["error"]


def test_retype_quarantines_values_it_cannot_coerce_and_undo_restores_them(S, tmp_path):
    """DELIBERATE-BREAK (applied, failed, restored): skipping `_quarantine_values` in
    kinds._apply_entity (refused values silently dropped) fails this."""
    _seed(S, tmp_path)
    before = _snapshot(S._store())
    pv = _preview(S, "retype_property", type="technology", property="cost", to_type="DOUBLE")
    assert pv["impact"]["values_quarantined"] == 2           # "1,200" and "cheap" under strict
    _, out = _apply(S, "retype_property", preview=pv, type="technology", property="cost",
                    to_type="DOUBLE")
    s = S._store()
    q = s.quarantined_values()
    assert len(q) == pv["impact"]["values_quarantined"]
    assert {x["raw_value"] for x in q} == {"1,200", "cheap"}
    kafka = [e for e in s.current_entities() if e["natural_key"] == "name=kafka"][0]
    assert kafka["properties"]["cost"] == 12.0
    view = S.schema("view")
    cost = [p for t in view["types"] if t["key"] == "technology" for p in t["properties"]
            if p["name"] == "cost"][0]
    assert cost["type"] == "DOUBLE" and cost["quarantined"] == 2
    # undo appends the inverse; the graph is back exactly, nothing was deleted from the log
    n_events = len(s.read_events())
    change_id = out["change_ids"][0]
    upv = S.schema("undo", {"change_id": change_id})
    assert upv["undoes"] == change_id
    res = S.schema("undo", {"change_id": change_id}, confirm=True,
                   preview_fingerprint=upv["preview_fingerprint"])
    assert res.get("applied"), res
    s = S._store()
    assert len(s.read_events()) == n_events + 1
    assert _snapshot(s) == before


def test_lenient_coercion_accepts_what_strict_quarantines(S, tmp_path):
    _seed(S, tmp_path)
    pv = _preview(S, "retype_property", type="technology", property="cost", to_type="DOUBLE",
                  coercion="lenient")
    assert pv["impact"]["values_quarantined"] == 1           # only "cheap"
    _apply(S, "retype_property", preview=pv, type="technology", property="cost",
           to_type="DOUBLE", coercion="lenient")
    pg = [e for e in S._store().current_entities() if e["natural_key"] == "name=postgres"][0]
    assert pg["properties"]["cost"] == 1200.0


def test_retire_hides_the_type_everywhere_keeps_its_data_and_restore_brings_it_back(S, tmp_path):
    seed = _seed(S, tmp_path)
    before = _snapshot(S._store())
    pv = _preview(S, "retire_type", type="technology")
    assert pv["impact"]["entities"] == 3 and pv["warnings"]            # pending Flink proposal
    _apply(S, "retire_type", preview=pv, type="technology")
    topo = S.get_topology()
    assert "technology" not in {e["key"] for e in topo["entities"]}
    assert topo["retired_types"] == ["technology"]
    assert "uses" not in {r["key"] for r in topo["relationships"]}
    from canongraph import spotter_schema
    assert "technology" not in spotter_schema.entity_descriptions(S._topo())
    assert "uses" not in spotter_schema.relationship_descriptions(S._topo())
    s = S._store()
    assert _snapshot(s)["entities"] == before["entities"], "retiring dropped data"
    mentions = s.chunk_mentions([seed["span"]["chunk_id"]])[seed["span"]["chunk_id"]]
    assert not [m for m in mentions if m["type"] == "technology"]
    with pytest.raises(ValueError, match="retired"):
        S.ingest([{"kind": "entity", "entity_type": "technology", "entity_key": "Spark",
                   "payload": {"properties": {"name": "Spark"}}}])
    _apply(S, "restore_type", type="technology")
    assert "technology" in {e["key"] for e in S.get_topology()["entities"]}
    assert _snapshot(S._store()) == before


def test_rename_and_retarget_relationship(S, tmp_path):
    _seed(S, tmp_path)
    pv = _preview(S, "rename_relationship", **{"from": "uses", "to": "relies_on"})
    assert pv["impact"]["edges"] == 2
    _apply(S, "rename_relationship", preview=pv, **{"from": "uses", "to": "relies_on"})
    s = S._store()
    assert {r["rel_key"] for r in s.current_relationships()} == {"relies_on"}
    pv = _preview(S, "retarget_relationship", key="relies_on", to_type="company")
    assert pv["impact"]["edges"] == 2 and pv["impact"]["nonconforming_edges"] == 2
    _apply(S, "retarget_relationship", preview=pv, key="relies_on", to_type="company")
    assert len(S._store().current_relationships()) == 2, "retargeting dropped existing edges"
    assert S._topo().relationship("relies_on").to == "company"


def test_describe_feeds_the_extraction_schema(S, tmp_path):
    _apply(S, "describe", type="company", description="An organisation that employs people.")
    from canongraph import spotter_schema
    assert spotter_schema.entity_descriptions(S._topo())["company"] == \
        "An organisation that employs people."
    assert S.schema("view")["types"][2]["description"].startswith("An organisation")


def test_extend_is_recorded_as_granular_schema_events(S, tmp_path):
    import yaml
    spec = yaml.safe_load(TOPO)
    spec["entities"].append({"key": "team", "label": "Team", "properties": ["name"]})
    spec["entities"][2]["properties"].append("city")
    out = S.extend(spec)
    assert "error" not in out, out
    kinds = [e["kind"] for e in _schema_events(S._store())]
    assert sorted(kinds[-2:]) == ["property_added", "type_added"]


def test_stale_preview_is_refused_and_nothing_is_appended(S, tmp_path):
    """DELIBERATE-BREAK (applied, failed, restored): disabling the fingerprint check in
    schema_ops.apply fails this and the REST 409 assertion."""
    _seed(S, tmp_path)
    pv = _preview(S, "rename_type", **{"from": "technology", "to": "system"})
    S.ingest([{"kind": "entity", "entity_type": "technology", "entity_key": "Spark",
               "payload": {"properties": {"name": "Spark"}}}])
    n = len(S._store().read_events())
    out = S.schema("rename_type", {"from": "technology", "to": "system"}, confirm=True,
                   preview_fingerprint=pv["preview_fingerprint"])
    assert out["code"] == "stale_preview"
    assert len(S._store().read_events()) == n


def test_undo_of_an_additive_property_is_refused_not_faked(S, tmp_path):
    _, out = _apply(S, "add_property", type="company", property="city")
    res = S.schema("undo", {"change_id": out["change_ids"][0]})
    assert res["code"] == "not_undoable"


# ── determinism: rebuild(log) == projection, and a replay into an EMPTY database ─────────────

def test_replay_from_empty_is_deterministic_after_a_sequence_of_schema_changes(S, tmp_path):
    """The Phase 4 gate: rename, retire another, retype, merge, rename back, undo — then a rebuild
    in place AND a replay of the log alone into an empty database both equal the live state."""
    _seed(S, tmp_path)
    _apply(S, "rename_type", **{"from": "technology", "to": "system"})
    _apply(S, "retire_type", type="company")
    _, rt = _apply(S, "retype_property", type="system", property="cost", to_type="DOUBLE")
    S.merge("system", "Redis", "Kafka")
    _apply(S, "rename_property", type="person", **{"from": "role", "to": "title"})
    _apply(S, "rename_type", **{"from": "system", "to": "technology"})
    upv = S.schema("undo", {"change_id": rt["change_ids"][0]})
    assert "error" not in upv, upv
    S.schema("undo", {"change_id": rt["change_ids"][0]}, confirm=True,
             preview_fingerprint=upv["preview_fingerprint"])
    s = S._store()
    live = _snapshot(s)
    assert live["entities"] and live["evidence"]

    with s.write_lock():
        S._projector().rebuild_from_log()
    assert _snapshot(s) == live, "a rebuild in place diverged from the live projection"

    # Replay the LOG ALONE into an empty database, bound to the schema folded from that log.
    from canongraph.backends.sqlite_log_store import SqliteLogStore
    from canongraph.schema_log import state_of
    fresh = SqliteLogStore(str(tmp_path / "empty.sqlite"))
    fresh.init_schema()
    for ev in s.query("SELECT event_id, ts, kind, entity_type, entity_key, payload, source, "
                      "confidence, verified, idem_key FROM event_log ORDER BY event_id"):
        fresh.query("INSERT INTO event_log (event_id, ts, kind, entity_type, entity_key, "
                    "payload, source, confidence, verified, idem_key) VALUES "
                    "(?,?,?,?,?,?,?,?,?,?)", tuple(ev.values()))
    fresh.bind_topology(state_of(fresh).topology())
    fresh.replay()
    assert _snapshot(fresh) == live, "replay-from-empty is not deterministic"
    fresh.close()


# ── gates live INSIDE the verbs ─────────────────────────────────────────────────────────────

@pytest.mark.parametrize("env", ["CG_READ_ONLY", "CANONGRAPH_LOCK_MEMORIES"])
def test_the_verbs_themselves_refuse_under_the_locks(S, monkeypatch, env):
    """Called DIRECTLY — not through the MCP tool, not through REST — so a surface that forgot
    its own check still cannot reach a schema change.

    DELIBERATE-BREAK (applied, failed, restored): deleting `_gate()` from schema_ops.apply fails
    this (both locks), the non-admin-role test, and the writer-accepts-schema_change test. Removing
    `_schema_write_guard()` from the REST preview route fails tests/test_rest_write_gates.py."""
    from canongraph import schema_ops
    from canongraph.authz import MemoryAdminDenied
    s, r = S._store(), S._resolved()
    monkeypatch.setenv(env, "1")
    for call in (lambda: schema_ops.preview(s, "retire_type", {"type": "company"}),
                 lambda: schema_ops.apply(r, "retire_type", {"type": "company"}),
                 lambda: schema_ops.undo(r, 1)):
        with pytest.raises(MemoryAdminDenied):
            call()


@pytest.mark.parametrize("role", ["reader", "writer"])
def test_the_verbs_refuse_a_non_admin_role(S, role):
    from canongraph import authz, schema_ops
    s, r = S._store(), S._resolved()
    tok = authz._REQUEST_ROLE.set(role)
    try:
        with pytest.raises(authz.MemoryAdminDenied):
            schema_ops.apply(r, "retire_type", {"type": "company"})
        with pytest.raises(authz.MemoryAdminDenied):
            schema_ops.preview(s, "retire_type", {"type": "company"})
    finally:
        authz._REQUEST_ROLE.reset(tok)


def test_apply_refuses_a_memory_in_use_by_another_process_and_a_crashed_migration(S, monkeypatch):
    from canongraph import profile as P
    from canongraph import schema_ops
    r = S._resolved()
    monkeypatch.setattr(P, "graph_in_use", lambda _r: True)
    assert schema_ops.apply(r, "retire_type", {"type": "company"})["code"] == "graph_in_use"
    monkeypatch.setattr(P, "graph_in_use", lambda _r: False)
    P.write_migration(r.root, {"status": "migrating", "kind": "extend"})
    try:
        assert schema_ops.apply(r, "retire_type",
                                {"type": "company"})["code"] == "migration_in_progress"
    finally:
        P.write_migration(r.root, {"status": "committed"})


# ── D13: no schema change is reachable from document content ────────────────────────────────

def test_a_model_can_only_propose_a_schema_change_never_apply_one(S, tmp_path, monkeypatch):
    monkeypatch.setenv("CG_AUTO_ACCEPT_MIN", "0.5")
    out = S.propose(origin="model", confidence=1.0,
                    change={"kind": "schema_change", "op": "rename_type",
                            "params": {"from": "technology", "to": "system"}})
    assert out["auto_accepted"] is False
    row = S._store().proposal(out["proposal_id"])
    assert row["status"] == "pending"
    assert row["change"]["preview"]["impact"]["entities"] == 0      # carries its preview
    assert S._topo().entity("technology") is not None
    # a client cannot author a schema event through ingest
    with pytest.raises(ValueError, match="may not be ingested"):
        S.ingest([{"kind": "type_renamed", "payload": {"from": "technology", "to": "x"}}])
    assert S._topo().entity("technology") is not None
    # a WRITER accepting it is refused (applying is an admin act) and it stays pending
    from canongraph import authz
    tok = authz._REQUEST_ROLE.set("writer")
    try:
        with pytest.raises(ValueError):
            S.accept_proposal(out["proposal_id"])
    finally:
        authz._REQUEST_ROLE.reset(tok)
    assert S._store().proposal(out["proposal_id"])["status"] == "pending"
    # an admin accepting it applies it
    res = S.accept_proposal(out["proposal_id"])
    assert res["status"] == "accepted"
    assert S._topo().entity("system") is not None


def test_induction_grounding_counts_ride_on_the_type_proposal(S, tmp_path):
    from canongraph import schema_ops
    changes = schema_ops.induction_changes(
        [{"key": "vendor_org", "description": "A company selling software."},
         {"key": "unicorn", "description": "Never mentioned."}],
        {"vendor_org": [{"surface": "Apache"}, {"surface": "Apache"}, {"surface": "Oracle"}]})
    assert changes[0]["grounding"] == {"support": 3, "distinct_surfaces": 2,
                                       "examples": ["Apache", "Oracle"], "attested": True}
    assert changes[1]["grounding"]["attested"] is False       # shown, never silently dropped
    p = S.propose(origin="topology_induction", change=changes[0])
    row = S._store().proposal(p["proposal_id"])
    assert row["change"]["grounding"]["support"] == 3 and "preview" in row["change"]
    again = S.propose(origin="topology_induction", change=changes[0])
    assert again["deduped"] is True
    S.accept_proposal(p["proposal_id"])
    assert S._topo().entity("vendor_org").description == "A company selling software."


# ── REST ────────────────────────────────────────────────────────────────────────────────────

def test_rest_schema_view_preview_apply_undo(S, tmp_path, monkeypatch):
    from starlette.testclient import TestClient
    _seed(S, tmp_path)
    c = TestClient(S.build_rest_app())
    view = c.get("/v1/schema").json()
    tech = [t for t in view["types"] if t["key"] == "technology"][0]
    assert tech["count"] == 3 and tech["description"].startswith("A software")
    assert view["history"][0]["kind"] == "topology_set"
    assert c.post("/v1/schema/apply", json={"op": "retire_type", "type": "company"}
                  ).status_code == 400                        # no fingerprint
    pv = c.post("/v1/schema/preview", json={"op": "rename_type", "from": "technology",
                                            "to": "system"}).json()
    assert pv["impact"]["entities"] == 3
    r = c.post("/v1/schema/apply", json={"op": "rename_type", "from": "technology", "to": "system",
                                         "preview_fingerprint": pv["preview_fingerprint"]})
    assert r.status_code == 200 and r.json()["applied"]
    stale = c.post("/v1/schema/apply", json={"op": "retire_type", "type": "company",
                                             "preview_fingerprint": pv["preview_fingerprint"]})
    assert stale.status_code == 409
    hist = c.get("/v1/schema/history").json()["history"]
    assert hist[0]["kind"] == "type_renamed" and hist[0]["actor"]
    u = c.post("/v1/schema/undo", json={"change_id": hist[0]["change_id"]})
    assert u.status_code == 200 and u.json()["undoes"] == hist[0]["change_id"]
    assert S._topo().entity("technology") is not None


# ── an OLD memory (pre-Phase-4 log + evidence rows without entity ids) upgrades on open ────────

def test_an_old_memory_upgrades_on_first_open(S, tmp_path):
    """Build the memory with the current code, then turn it into what a pre-Phase-4 build left on
    disk: no schema events in the log, schema_version 16, citations with no entity ids."""
    seed = _seed(S, tmp_path)
    r = S._resolved()
    S._reset_backend()
    con = sqlite3.connect(os.path.join(r.data_dir, "log.sqlite"))
    from canongraph.schema_log import SCHEMA_KINDS
    con.execute(f"DELETE FROM event_log WHERE kind IN ({','.join('?' * len(SCHEMA_KINDS))})",
                SCHEMA_KINDS)
    con.execute("UPDATE assertion_evidence SET entity_id=NULL, rel_key=NULL, "
                "from_entity_id=NULL, to_entity_id=NULL")
    con.execute("DELETE FROM schema_version WHERE version = 17")
    con.commit()
    con.close()
    s = S._store()               # first open under the new code: migrate v17, bootstrap, rebuild
    assert [e["kind"] for e in _schema_events(s)] == ["topology_set"]
    rows = s.query("SELECT entity_id FROM assertion_evidence")
    assert rows and all(x["entity_id"] for x in rows), "the upgrade did not re-key citations"
    assert S.describe_entity("Kafka")["evidence"]
    assert s.proposal(seed["pending"])["status"] == "pending"


def test_extend_after_retire_keeps_the_hidden_type_retired(S, tmp_path):
    """DELIBERATE-BREAK (applied, failed, restored): `carried = None` in _extend_apply fails this."""
    """`get_topology` hides a retired type, so an agent building extend's COMPLETE spec from it
    leaves the type out. That must neither be refused as a removal nor silently un-retire it."""
    _seed(S, tmp_path)
    _apply(S, "retire_type", type="technology")
    spec = S.get_topology()
    spec = {"vertical": spec["vertical"],
            "entities": [{k: v for k, v in e.items()} for e in spec["entities"]],
            "relationships": spec["relationships"]}
    spec["entities"].append({"key": "team", "label": "Team", "properties": ["name"],
                             "resolution_keys": ["name"]})
    out = S.extend(spec)
    assert "error" not in out, out
    t = S._topo()
    assert t.entity("team") is not None
    assert t.entity("technology").retired, "extend un-retired a hidden type"
    assert S._store().count_entities() >= 5, "extend dropped the retired type's data"


def test_a_read_only_open_never_writes_the_schema(S, monkeypatch):
    monkeypatch.setenv("CG_READ_ONLY", "1")
    s = S._store()
    assert _schema_events(s) == []
    assert S._topo().entity("technology") is not None


def _describe(S, text):
    from canongraph import schema_ops
    out = schema_ops.apply(S._resolved(), "describe", {"type": "company", "description": text}, actor="a")
    assert out.get("applied"), out


def _company(S, topo=None):
    from canongraph import schema_log as SL
    topo = topo or SL.state_of(S._store()).topology()
    return next(e for e in topo.entities if e.key == "company").description


def test_an_open_that_read_the_file_before_a_change_does_not_revert_it(S):
    """An open reads topology.yaml, a schema change lands, then the open compares what it read with
    the log. The old content beside the new header looked like a hand edit and was adopted: the
    person's change was reverted without a word."""
    from canongraph import schema_log as SL
    from canongraph.topology import load_topology
    S._store()
    path = S._resolved().topology_path
    _describe(S, "First.")
    old = load_topology(path)
    _describe(S, "A firm the memory knows by name.")
    S._reset_backend()
    eff = SL.sync_on_open(S._store(), old, path)
    assert _company(S, eff) == _company(S) == "A firm the memory knows by name."
    assert SL.ADOPT_ACTOR not in [(e["payload"] or {}).get("actor") for e in SL.read_schema_events(S._store())]


def test_a_change_that_lands_while_a_hand_edit_is_being_adopted_wins(S, monkeypatch):
    from canongraph import schema_log as SL
    from canongraph.topology import load_topology
    st = S._store()
    path = S._resolved().topology_path
    _describe(S, "First.")
    with open(path) as fh:
        text = fh.read()
    with open(path, "w") as fh:
        fh.write(text.replace("First.", "Typed by hand."))
    edited = load_topology(path)
    done, real_exclusive = [], type(st).exclusive       # the adoption is about to take the write lock

    def exclusive(self):
        if not done:
            done.append(1)
            self.append_events([{"kind": "type_described", "payload": {
                "type": "company", "description": "Changed in the app.", "actor": "a", "at": SL._now()}}])
        return real_exclusive(self)

    monkeypatch.setattr(type(st), "exclusive", exclusive)
    eff = SL.sync_on_open(st, edited, path)
    assert done and _company(S, eff) == "Changed in the app."


def test_a_headerless_cache_of_an_earlier_state_is_rewritten_not_adopted(S):
    """A schema change arriving in the log from elsewhere (a team-sync import) while the yaml is
    still the bootstrap-era file: the file equals an EARLIER state of the log, so it is a stale
    cache — adopting it would silently revert the newer change."""
    s = S._store()
    r = S._resolved()
    with s.write_lock():
        s.append_events([{"kind": "type_renamed", "payload": {"from": "company", "to": "org",
                                                              "actor": "peer", "at": "t"}}])
    S._reset_backend()
    assert S._topo().entity("org") is not None
    assert "key: org" in open(r.topology_path).read()
    kinds = [e["kind"] for e in _schema_events(S._store())]
    assert kinds == ["topology_set", "type_renamed"], "the stale file was adopted"


def test_the_batched_extraction_path_also_collides_after_a_rename(S, tmp_path):
    """Background extraction proposes through `_propose_batch`, not `propose`. Found at merge:
    only `propose` passed the lineage identity, so a re-extraction after a type rename through the
    batched path would have minted a DUPLICATE of every finding.

    DELIBERATE-BREAK (applied, failed, restored): dropping `identity=` from `_prepare_proposal`'s
    `_proposals.build` call fails the `deduped` assertion."""
    seed = _seed(S, tmp_path)
    _apply(S, "rename_type", **{"from": "technology", "to": "system"})
    out = S._propose_batch("document_extraction", [
        {"change": {"kind": "entity", "entity_type": "system", "properties": {"name": "Flink"}}}])
    assert out["deduped"] == 1, out
    assert out["results"][0]["proposal_id"] == seed["pending"], out["results"]


# ── the preview fingerprint covers the IMPACT, not the log head (cg23) ─────────────────────────

def test_an_unrelated_append_after_preview_does_not_stale_it(S, tmp_path):
    """The local model's background lanes append all the time. A write about some OTHER type
    cannot change what renaming `technology` touches, so the preview must still apply.

    DELIBERATE-BREAK (applied, failed, restored): putting `log.head_event_id()` back into
    `fingerprint` fails this with stale_preview."""
    _seed(S, tmp_path)
    pv = _preview(S, "rename_type", **{"from": "technology", "to": "system"})
    S.ingest([{"kind": "entity", "entity_type": "company", "entity_key": "Acme",
               "payload": {"properties": {"name": "Acme"}}},
              {"kind": "relationship", "payload": {"rel_key": "works_at", "from_type": "person",
                                                   "from_key": "Ann", "to_type": "company",
                                                   "to_key": "Acme"}}])
    S.propose(origin="document_extraction",
              change={"kind": "entity", "entity_type": "person", "properties": {"name": "Cy"}})
    out = S.schema("rename_type", {"from": "technology", "to": "system"}, confirm=True,
                   preview_fingerprint=pv["preview_fingerprint"])
    assert out.get("applied"), out
    assert out["impact"]["entities"] == pv["impact"]["entities"]


@pytest.mark.parametrize("change", ["entity", "edge", "proposal", "schema"])
def test_an_append_that_alters_the_impact_stales_the_preview(S, tmp_path, change):
    _seed(S, tmp_path)
    pv = _preview(S, "rename_type", **{"from": "technology", "to": "system"})
    if change == "entity":
        S.ingest([{"kind": "entity", "entity_type": "technology", "entity_key": "Spark",
                   "payload": {"properties": {"name": "Spark"}}}])
    elif change == "edge":
        S.ingest([{"kind": "relationship", "payload": {"rel_key": "uses", "from_type": "person",
                                                       "from_key": "Ann", "to_type": "technology",
                                                       "to_key": "Postgres"}}])
    elif change == "proposal":
        S.propose(origin="document_extraction",
                  change={"kind": "entity", "entity_type": "technology",
                          "properties": {"name": "Beam"}})
    else:
        _apply(S, "describe", type="company", description="Employers.")
    out = S.schema("rename_type", {"from": "technology", "to": "system"}, confirm=True,
                   preview_fingerprint=pv["preview_fingerprint"])
    assert out.get("code") == "stale_preview", out


def test_undo_preview_survives_an_unrelated_append(S, tmp_path):
    _seed(S, tmp_path)
    _, out = _apply(S, "rename_type", **{"from": "technology", "to": "system"})
    upv = S.schema("undo", {"change_id": out["change_ids"][0]})
    S.ingest([{"kind": "entity", "entity_type": "company", "entity_key": "Acme",
               "payload": {"properties": {"name": "Acme"}}}])
    res = S.schema("undo", {"change_id": out["change_ids"][0]}, confirm=True,
                   preview_fingerprint=upv["preview_fingerprint"])
    assert res.get("applied"), res
    assert S._topo().entity("technology") is not None


def test_apply_holds_the_database_write_lock_across_recheck_and_append(S, tmp_path, monkeypatch):
    """A writer on ANOTHER handle (the server's own store — where the background lanes write)
    must not be able to append between the fingerprint recheck and the schema append.

    DELIBERATE-BREAK (applied, failed, restored): replacing `with log.exclusive():` with a no-op
    context lets the concurrent append land (the probe sees no lock)."""
    import sqlite3
    from canongraph import schema_ops
    _seed(S, tmp_path)
    r = S._resolved()
    pv = _preview(S, "retire_type", type="company")
    seen = {}
    real_plan = schema_ops.plan

    def probing_plan(*a, **kw):
        probe = sqlite3.connect(os.path.join(r.data_dir, "log.sqlite"), timeout=0.05)
        try:
            probe.execute("BEGIN IMMEDIATE")
            probe.execute("ROLLBACK")
            seen["other_writer_could_write"] = True
        except sqlite3.OperationalError:
            seen["other_writer_could_write"] = False
        finally:
            probe.close()
        return real_plan(*a, **kw)
    monkeypatch.setattr(schema_ops, "plan", probing_plan)
    out = S.schema("retire_type", {"type": "company"}, confirm=True,
                   preview_fingerprint=pv["preview_fingerprint"])
    assert out.get("applied"), out
    assert seen == {"other_writer_could_write": False}
