"""Graph 2.0 D2 + G3 — spine admission (a derived, incremental view: an entity is a NODE only when a
door admits it, otherwise a searchable MENTION) and shape validation before write (domain / range,
cardinality, required properties, value types -> doubts, never the graph). Every name is invented.
Each guard records the mutation applied, seen to fail, and reverted (DELIBERATE-BREAK)."""
import pytest
from starlette.testclient import TestClient

from canongraph import shapes, spine
from canongraph import server as S_
from canongraph import spotter as SP
from tests.autonomy_fixtures import FakeModel


@pytest.fixture(autouse=True)
def _prose_relations_let_through(monkeypatch):
    """cg104 holds every relation the local model reads in prose (measured precision 0.29). These
    tests are about what happens to one that IS let through, so they turn the hold off; the hold
    itself is tested in tests/test_relcues.py."""
    monkeypatch.setenv("CG_TAGGER_RELATIONS", "auto")


@pytest.fixture()
def room(tmp_path, monkeypatch):
    """A universal (data-room) memory with the fake spotter and inline extraction."""
    monkeypatch.setenv("CANONGRAPH_HOME", str(tmp_path / "cg"))
    for v in ("CG_TOPOLOGY", "CG_DATA_DIR", "CG_BACKEND", "CANONGRAPH_PROFILE", "CG_READ_ONLY",
              "CG_AUTO_ACCEPT_MIN", "CG_AUTH_TOKEN", "CG_TOKENS", "CG_AUTONOMY",
              "CG_SPOTTER_ACCEPT_MIN", "CG_CONDUCTOR", "CG_SPINE_ADMISSION", "CG_FAMILIES"):
        monkeypatch.delenv(v, raising=False)
    monkeypatch.setenv("CG_SPOTTER", "on")
    monkeypatch.setenv("CG_EXTRACTION_MODE", "inline")
    monkeypatch.setenv("CG_AUTONOMY_TENTATIVE", "on")
    SP._reset_for_tests()
    FakeModel.conf, FakeModel.rels = 0.99, []
    monkeypatch.setattr(SP, "model", lambda: FakeModel())
    from canongraph import profile as P
    P.create_profile("room", topology_src="canongraph/topologies/universal.yaml")
    P.set_active_profile("room")
    S_._reset_backend()
    yield S_
    S_._reset_backend()
    SP._reset_for_tests()


def _eid(S, name, etype="organization"):
    return S._store().find_endpoint_id(etype, name)


def _adm(S):
    return spine.admission(S._store())


def _full(S):
    return spine.compute(S._store())


def _same(S):
    a, b = _adm(S), _full(S)
    assert a.doors == b.doors, (a.doors, b.doors)


# ── the rule ─────────────────────────────────────────────────────────────────────────────────

def test_a_name_in_one_document_is_a_mention_and_a_second_document_admits_it(room):
    """DELIBERATE-BREAK (applied, failed, restored): `Spec.recurs_min` forced to 3 — the
    two-document organization stayed a mention."""
    S = room
    S.ingest_document("a.md", "Cortland Freight signed a renewal last spring.", source="a.md")
    cf = _eid(S, "Cortland Freight")
    assert cf is not None                                    # the entity is kept ...
    a = _adm(S)
    assert a.active and cf in a.mentions and not a.is_node(cf)   # ... as a mention
    S.ingest_document("b.md", "A second note about Cortland Freight and its fleet.", source="b.md")
    a = _adm(S)
    assert a.is_node(cf) and a.door(cf) == "recurs"
    # the second document is a SIGHTING of the first finding (no new evidence row): it counts
    read = spine._fold_index(S._store(), spine.spec_of(S._store()), {})[0]
    assert read[cf] == {"a.md", "b.md"}
    _same(S)


def test_a_mention_stays_searchable_and_resolvable_but_is_not_drawn_or_counted(room):
    S = room
    S.ingest_document("a.md", "Cortland Freight signed a renewal last spring.", source="a.md")
    cf = _eid(S, "Cortland Freight")
    d = S.describe_entity("Cortland Freight")
    assert d["found"] and d["graph_node"] is False and d["door"] is None
    hits = S.search("Cortland Freight renewal", top_k=3)["passages"]
    assert hits and "Cortland Freight" in hits[0]["text"]
    body = TestClient(S.build_rest_app()).get("/v1/viewdata").json()
    assert cf not in {n["id"] for n in body["graph"]["nodes"]}
    from canongraph import health
    rep = health.report(S, with_queues=False)
    assert rep["mentions_kept"] >= 1 and rep["nodes"] == 0
    doc = S.get_document("a.md")
    assert {"name": "Cortland Freight", "type": "organization"} in doc["also_mentioned"]


def _rel(rk, ft, fk, tt, tk, **props):
    return {"kind": "relationship", "entity_type": ft, "entity_key": fk,
            "payload": {"rel_key": rk, "from_type": ft, "from_key": fk, "to_type": tt,
                        "to_key": tk, "properties": props}}


def test_typed_relation_to_an_admitted_node_admits_one_hop_only(room, monkeypatch):
    """DELIBERATE-BREAK (applied, failed, restored): the relation door over any neighbour (not
    only base-admitted ones) in `_finish` — the second hop was admitted."""
    S = room
    S.ingest_document("a.md", "Maya Okonkwo works at Harbor Analytics.", source="a.md")
    S.ingest_document("c.md", "Rachel Kim joined the board.", source="c.md")
    st = S._store()
    ha = _eid(S, "Harbor Analytics")
    maya, rk = _eid(S, "Maya Okonkwo", "person"), _eid(S, "Rachel Kim", "person")
    monkeypatch.setattr(spine, "_person_entities", lambda store, spec=None: {ha})
    st.append_events([_rel("works_at", "person", "Maya Okonkwo", "organization",
                           "Harbor Analytics"),
                      _rel("reports_to", "person", "Rachel Kim", "person", "Maya Okonkwo")])
    st.apply_incremental()
    spine.reset(st)
    a = _adm(S)
    assert a.door(ha) == "person" and a.door(maya) == "relation"
    assert rk is not None and not a.is_node(rk)              # two hops from a door: a mention
    _same(S)


def test_a_tentative_prose_edge_is_not_a_spine_edge_until_it_is_confirmed(room):
    """An edge only the policy's tentative tier wrote from prose (measured 50% right) admits no
    neighbour and is not drawn; a person's accept of it makes it a spine edge.

    DELIBERATE-BREAK (applied, failed, restored): `return 2` for every finding in
    `_fold_index.rank` — the tentative edge admitted Maya."""
    S = room
    FakeModel.rels = [("works_at", "Maya Okonkwo", "Harbor Analytics")]
    S.ingest([{"kind": "entity", "entity_type": "organization", "entity_key": "Harbor Analytics",
               "payload": {"properties": {"name": "Harbor Analytics"}}}])
    S.ingest_document("a.md", "Maya Okonkwo works at Harbor Analytics.", source="a.md")
    st = S._store()
    maya, ha = _eid(S, "Maya Okonkwo", "person"), _eid(S, "Harbor Analytics")
    rows = st.query("SELECT rel_key FROM relationship WHERE rel_key = 'works_at'")
    assert rows, "the fake spotter's relation was not written"            # M6: no skip
    a = _adm(S)
    assert ("works_at", maya, ha) in a.weak_edges and not a.is_node(maya)
    assert not a.edge_ok("works_at", maya, ha)
    body = TestClient(S.build_rest_app()).get("/v1/viewdata").json()
    assert not [e for e in body["graph"]["edges"] if e.get("rel") == "works_at"]
    pid = next(p["proposal_id"] for p in S.list_proposals(None, None, 100)["proposals"]
               if p["change"].get("kind") == "relationship")
    from canongraph.autonomy import spotcheck
    spotcheck.answer(S, pid, "right", actor="joe")                         # M6: no skip
    a = _adm(S)
    assert a.edge_ok("works_at", maya, ha) and a.door(maya) in ("relation", "person")
    _same(S)


def test_names_that_are_not_things_never_get_in(room, monkeypatch):
    """The lexical gate closes the non-structural doors; an unexplained acronym closes `relation`."""
    S = room
    for i in range(2):
        S.ingest_document(f"d{i}.md", f"Note {i}: QZX and Cortland Freight.", source=f"d{i}.md")
    st = S._store()
    st.append_events([{"kind": "entity", "entity_type": "organization", "entity_key": "QZX",
                       "payload": {"properties": {"name": "QZX"}}}])
    st.apply_incremental()
    spine.reset(st)
    info = spine._new_state(st, spine.spec_of(st))["info"]
    q = _eid(S, "QZX")
    assert info[q]["acronym"] == "QZX" and not info[q].get("expanded")
    assert not spine._name_ok(info[q])
    spec = spine.spec_of(st)
    seen_twice = {**info[q], "docs": {"d0.md", "d1.md"}, "weak": False}
    # FIX ROUND 1 (C1): recurrence opens to an acronym (its lexical half still applies); one
    # document plus a relation does not
    assert spine._base_door(q, seen_twice, spec, set(), None) == "recurs"
    assert spine._base_door(q, {**seen_twice, "docs": {"d0.md"}}, spec, set(), None) is None
    assert spine._base_door(q, {**seen_twice, "junk": "a label"}, spec, set(), None) is None
    assert spine._base_door(q, seen_twice, spec, {q}, None) == "person"   # a person's word wins
    assert spine._name_junk("person", "Chief Growth Officer")
    assert spine._name_junk("person", "Former Director")
    assert not spine._name_junk("person", "Rachel Kim")
    assert spine._name_junk("organization", "tbc")


def test_a_persons_accept_always_admits(room):
    S = room
    passage_doc = S.ingest_document("a.md", "Northbeam Ventures led the round.", source="a.md")
    del passage_doc
    p = S.search("Northbeam Ventures", top_k=1)["passages"][0]
    pid = S.propose(origin="document_extraction", change={
        "kind": "entity", "entity_type": "organization", "entity_key": "Quillfeather Inc",
        "properties": {"name": "Quillfeather Inc"}},
        evidence=[{"chunk_id": p["chunk_id"], "doc_id": p["doc_id"]}])["proposal_id"]
    S.accept_proposal(pid, actor="joe")
    k = _eid(S, "Quillfeather Inc")
    assert _adm(S).door(k) == "person"
    _same(S)


def test_a_figure_admits_and_retiring_it_withdraws_the_node(room):
    """The table / figure door is evidence, not history: when the figure goes (a mapping change
    retires it), the node goes with it — no retraction machinery."""
    from canongraph.observations import service as OS
    S = room
    S.ingest_document("a.md", "Cortland Freight signed a renewal last spring.", source="a.md")
    st = S._store()
    cf = _eid(S, "Cortland Freight")
    assert not _adm(S).is_node(cf)
    assert OS.supported(st)
    OS.record_observation(st, cf, "revenue", "FY25", "actual", 12.5, unit="USD",
                          source={"doc_id": "a.md", "quote": "renewal"})
    a = _adm(S)
    assert a.door(cf) == "figures"
    _same(S)
    with st._lock:
        st._conn.execute("UPDATE observation SET superseded_by = 'x'")
        st._conn.commit()
    spine.reset(st)
    assert not _adm(S).is_node(cf)


def test_admission_off_and_non_data_room_memories_draw_every_entity(room, monkeypatch):
    S = room
    S.ingest_document("a.md", "Cortland Freight signed a renewal last spring.", source="a.md")
    monkeypatch.setenv("CG_SPINE_ADMISSION", "off")
    assert _adm(S).is_node(_eid(S, "Cortland Freight")) and not _adm(S).active
    from canongraph.topology import load_topology
    assert spine.spec_for(load_topology("topologies/personal.yaml")) is None
    assert spine.spec_for(load_topology("topologies/tech-diligence.yaml")) is None
    d = spine.spec_for(load_topology("topologies/diligence.yaml"))
    assert "business_unit" in d.types and "place" in d.relation_only and "works_at" in d.relations
    assert "mentions" not in d.relations


def test_the_spine_declaration_lives_in_the_log_fold(room):
    from canongraph.schema_log import state_of
    t = state_of(S_._store()).topology()
    assert t is not None and t.spine is not None and "organization" in t.spine.types


def test_incremental_equals_full_over_a_sequence_of_changes(room):
    """DELIBERATE-BREAK (applied, failed, restored): `_dirty` ignoring new `mention` rows (the
    rowid watermark loop skipped) — the second document's recurrence was never seen."""
    S = room
    texts = ["Cortland Freight and Meridian Freight met.", "Meridian Freight hired Tom Albrecht.",
             "Cortland Freight works with Harbor Analytics.", "Harbor Analytics and Rachel Kim.",
             "Meridian Freight, Harbor Analytics and Northbeam Ventures."]
    for i, t in enumerate(texts):
        S.ingest_document(f"d{i}.md", t, source=f"d{i}.md")
        _same(S)
    w = dict(spine.WORK)
    _adm(S)
    assert spine.WORK["full"] == w["full"]                     # cached: nothing recomputed


def test_incremental_work_is_proportional_to_the_change(room):
    S = room
    for i in range(6):
        S.ingest_document(f"d{i}.md", f"Note {i}: Cortland Freight renewal.", source=f"d{i}.md")
    _adm(S)
    before = dict(spine.WORK)
    S.ingest_document("x.md", "Meridian Freight renewal.", source="x.md")
    _adm(S)
    assert spine.WORK["full"] == before["full"]
    assert spine.WORK["entities"] - before["entities"] <= 3     # the new name, not the memory


def test_queues_count_only_findings_that_can_reach_the_graph(room):
    from canongraph.curator import queues
    S = room
    S.ingest_document("a.md", "Cortland Freight signed a renewal.", source="a.md")
    p = S.search("Cortland Freight", top_k=1)["passages"][0]
    ev = [{"chunk_id": p["chunk_id"], "doc_id": p["doc_id"]}]
    S.propose(origin="document_extraction", change={
        "kind": "entity", "entity_type": "topic", "entity_key": "Renewal season",
        "properties": {"name": "Renewal season"}}, evidence=ev)
    S.propose(origin="document_extraction", change={
        "kind": "entity", "entity_type": "organization", "entity_key": "Quillfeather Inc",
        "properties": {"name": "Quillfeather Inc"}}, evidence=ev)
    c = queues.counts(S)
    # FIX ROUND 1 (I2): routed like any finding until the mention pass handles it (no hidden queue)
    assert "mentions" not in c and c["person"] >= 2
    assert c.get("conflicts_mentions") in (0, None)
    spec = spine.spec_of(S._store())
    assert not spine.finding_reaches_graph(spec, {"kind": "entity", "entity_type": "topic"})
    assert spine.finding_reaches_graph(spec, {"kind": "relationship", "rel_key": "works_at"})
    assert not spine.finding_reaches_graph(spec, {"kind": "relationship", "rel_key": "mentions"})


# ── shapes (G3) ─────────────────────────────────────────────────────────────────────────────

@pytest.mark.parametrize("kind,good,bad", [
    ("url", "www.example.com", "call us"), ("email", "a@b.io", "a at b"),
    ("percent", "12.5%", "twelve"), ("year", "FY2024", "next year"),
    ("integer", "1,200", "1.5"), ("money", "$4.2m", "lots"), ("number", "3.4", "n/a"),
    ("date", "31 March 2025", "soon"), ("identifier", "01234567", "")])
def test_value_kinds(kind, good, bad):
    assert shapes.value_ok(kind, good)
    if bad:
        assert not shapes.value_ok(kind, bad)


def _topo():
    from canongraph.topology import load_topology
    return load_topology("topologies/diligence.yaml")


def test_domain_range_required_and_value_type_violations():
    """DELIBERATE-BREAK (applied, failed, restored): dropping the range check — the works_at to a
    product passed."""
    t = _topo()
    assert shapes.violation(t, {"kind": "relationship", "rel_key": "works_at",
                                "from_type": "person", "to_type": "product"}).endswith("(range)")
    assert "domain" in shapes.violation(t, {"kind": "relationship", "rel_key": "works_at",
                                            "from_type": "organization",
                                            "to_type": "organization"})
    assert shapes.violation(t, {"kind": "relationship", "rel_key": "works_at",
                                "from_type": "person", "to_type": "organization"}) is None
    bad = {"kind": "entity", "entity_type": "organization", "entity_key": "Acme",
           "properties": {"name": "Acme", "website": "not a site"}}
    assert "website" in shapes.violation(t, bad)
    t.entity("business_unit").required = ["owner"]
    bu = {"kind": "entity", "entity_type": "business_unit", "entity_key": "Data",
          "properties": {"name": "Data"}}
    assert "owner" in shapes.violation(t, bu)
    assert shapes.violation(t, bu, existing_props={"owner": "Acme"}) is None


def test_cardinality_holds_the_extra_edge_in_doubts_with_its_reason(room):
    """A person works at no more than three organizations at once: the fourth finding fails the
    gate with the shape's reason and is never written; an ended edge does not count.

    DELIBERATE-BREAK (applied, failed, restored): `if f.get("shape")` removed from
    `policy.gates_pass` — the fourth edge passed the gates."""
    from canongraph.autonomy import needs, policy
    from canongraph.autonomy.features import Context
    S = room
    st = S._store()
    orgs = ["Harbor Analytics", "Cortland Freight", "Meridian Freight", "Northbeam Ventures"]
    S.ingest([{"kind": "entity", "entity_type": "person", "entity_key": "Maya Okonkwo",
               "payload": {"properties": {"name": "Maya Okonkwo"}}}] +
             [{"kind": "entity", "entity_type": "organization", "entity_key": o,
               "payload": {"properties": {"name": o}}} for o in orgs])
    for o in orgs[:3]:
        S.ingest([{"kind": "relationship", "entity_type": "person", "entity_key": "Maya Okonkwo",
                   "payload": {"rel_key": "works_at", "from_type": "person",
                               "from_key": "Maya Okonkwo", "to_type": "organization",
                               "to_key": o, "properties": {}}}])
    S.ingest_document("a.md", "Maya Okonkwo joined Northbeam Ventures.", source="a.md")
    p = S.search("Maya Okonkwo Northbeam", top_k=1)["passages"][0]
    change = {"kind": "relationship", "rel_key": "works_at", "from_type": "person",
              "from_key": "Maya Okonkwo", "to_type": "organization",
              "to_key": "Northbeam Ventures", "properties": {}}
    S.ingest([{"kind": "entity", "entity_type": "organization", "entity_key": "Quillfeather Inc",
               "payload": {"properties": {"name": "Quillfeather Inc"}}},
              _rel("works_at", "person", "Maya Okonkwo", "organization", "Quillfeather Inc",
                   until="2021")])
    why = shapes.violation(S._topo(), change, st)
    assert why and "at most 3" in why and "already has 3" in why   # the ended edge is not counted
    # a re-sighting of an edge it already has is not a violation
    assert shapes.violation(S._topo(), {**change, "to_key": "Harbor Analytics"}, st) is None
    # an ended edge does not count against the maximum
    assert shapes.violation(S._topo(), {**change, "properties": {"until": "2021"}}, st) is None
    pid = S.propose(origin="document_extraction", change=change,
                    evidence=[{"chunk_id": p["chunk_id"], "doc_id": p["doc_id"],
                               "char_start": 0, "char_end": 38}])["proposal_id"]
    ctx = Context(S)
    f = ctx.features(pid)
    assert f.get("shape") and not policy.gates_pass(f)[0]
    assert policy.gates_pass(f)[1].startswith("shape:")
    row = {"proposal_id": pid, "status": "pending", "change": change}
    assert needs.Needs(S, ctx=ctx).of(row)["category"] == "shape"
    rels = st.query("SELECT COUNT(*) AS n FROM relationship WHERE rel_key='works_at'")
    assert rels[0]["n"] == 4                    # three current + the ended one; nothing written


def test_the_topology_validates_shape_declarations():
    from canongraph.topology import Topology, validate_topology
    t = _topo().model_copy(deep=True)
    t.entity("organization").value_types = {"website": "colour", "nope": "url"}
    t.relationship("works_at").max_per_from = 0
    issues = validate_topology(t)
    assert any("unknown kind" in i for i in issues)
    assert any("'nope' not a declared property" in i for i in issues)
    assert any("max_per_from" in i for i in issues)
    assert isinstance(t, Topology)


def test_table_door_is_one_rule_with_the_expansion():
    assert spine.table_admits(2, False) and spine.table_admits(0, True)
    assert not spine.table_admits(1, False)


def _records(doc, names):
    return {"doc_id": doc, "extractor": "table", "tables": [{"sql_name": "xt_pipe", "records": [
        {"row": i + 1, "identity": f"rec:{doc}:{i}", "fields": {"Account": n},
         "links": [{"role": "account", "type": "organization", "name": n}]}
        for i, n in enumerate(names)]}]}


def test_two_documents_table_records_admit_and_a_changed_mapping_withdraws_the_node(room, monkeypatch):
    """B3's admission is this rule: a name the tables of two DOCUMENTS link to is a node (L1 fix:
    not two records — one document listing it twice is a mention); when a new mapping of one of
    them no longer links it, the node is withdrawn automatically.

    DELIBERATE-BREAK (applied, failed, restored): `_update` ignoring the names whose linked
    documents moved (`moved_keys = set()`) — the withdrawal (its record was deleted, which the
    rowid watermark cannot see) was missed by the incremental view while the full derivation saw
    it."""
    from canongraph.tabular import records as R
    S = room
    S.ingest_document("p.md", "Pipeline export, accounts by stage.", source="p.md")
    S.ingest_document("q.md", "Partner list, by region.", source="q.md")
    S.ingest([{"kind": "entity", "entity_type": "organization", "entity_key": n,
               "payload": {"properties": {"name": n}}}
              for n in ("Cortland Freight", "Meridian Freight")])
    st = S._store()
    cf, mf = _eid(S, "Cortland Freight"), _eid(S, "Meridian Freight")
    monkeypatch.setattr(spine, "_person_entities", lambda store, spec=None: set())
    spine.reset(st)
    assert R.supported(st)
    assert not _adm(S).is_node(cf)
    with st.write_lock():
        R.write_records(st, _records("p.md", ["Cortland Freight", "Cortland Freight",
                                               "Meridian Freight", "Meridian Freight"]))
    assert not _adm(S).is_node(cf) and not _adm(S).is_node(mf)     # one document: mentions
    with st.write_lock():
        R.write_records(st, _records("q.md", ["Cortland Freight"]))
    a = _adm(S)
    assert a.door(cf) == "records" and not a.is_node(mf)
    _same(S)
    with st.write_lock():
        R.write_records(st, _records("p.md", ["Meridian Freight"]))
    assert not _adm(S).is_node(cf)
    _same(S)


def test_replay_gives_the_same_admission(room):
    S = room
    for i, t in enumerate(["Cortland Freight and Meridian Freight met.",
                           "Meridian Freight hired Tom Albrecht.", "Cortland Freight again."]):
        S.ingest_document(f"d{i}.md", t, source=f"d{i}.md")
    before = dict(_adm(S).doors)
    S._projector().rebuild_from_log(floor=S._demote_floor())
    S._reset_backend()
    after = dict(_adm(S).doors)
    assert before == after and before


def test_structural_links_never_admit(room):
    """A table's `mentions` link from its dataset to a name in a cell says nothing about the
    name: written directly (as the earlier table writer did), it does not admit its end — a
    direct entity write does."""
    S = room
    S.ingest_document("a.md", "Cortland Freight signed a renewal.", source="a.md")
    S.ingest([{"kind": "entity", "entity_type": "dataset", "entity_key": "Pipeline sheet",
               "payload": {"properties": {"name": "Pipeline sheet"}}},
              {"kind": "relationship", "entity_type": "dataset", "entity_key": "Pipeline sheet",
               "payload": {"rel_key": "mentions", "from_type": "dataset",
                           "from_key": "Pipeline sheet", "to_type": "organization",
                           "to_key": "Cortland Freight", "properties": {}}}])
    cf = _eid(S, "Cortland Freight")
    assert cf is not None and not _adm(S).is_node(cf)
    S.ingest([{"kind": "entity", "entity_type": "organization", "entity_key": "Meridian Freight",
               "payload": {"properties": {"name": "Meridian Freight"}}}])
    assert _adm(S).door(_eid(S, "Meridian Freight")) == "explicit"      # M2: its own label
    _same(S)


def test_a_weak_edge_between_two_nodes_is_not_drawn_or_counted(room, monkeypatch):
    S = room
    FakeModel.rels = [("works_at", "Maya Okonkwo", "Harbor Analytics")]
    S.ingest_document("a.md", "Maya Okonkwo works at Harbor Analytics.", source="a.md")
    st = S._store()
    maya, ha = _eid(S, "Maya Okonkwo", "person"), _eid(S, "Harbor Analytics")
    assert st.query("SELECT 1 FROM relationship WHERE rel_key = 'works_at'")  # M6: no skip
    monkeypatch.setattr(spine, "_person_entities", lambda store, spec=None: {maya, ha})
    spine.reset(st)
    a = _adm(S)
    assert a.is_node(maya) and a.is_node(ha) and not a.edge_ok("works_at", maya, ha)
    body = TestClient(S.build_rest_app()).get("/v1/viewdata").json()
    assert not [e for e in body["graph"]["edges"] if e.get("rel") == "works_at"]
    from canongraph import health
    assert health.report(S, with_queues=False)["edges"] == 0


# ── deal codenames are spine in a data room ───────────────────────────────────────────────────

def test_project_is_declared_spine_for_universal_and_recurs_into_the_graph(room, monkeypatch):
    """A data room's deal codenames are `project` (universal without the deals pack): a project
    two documents name is a node by the same recurrence door; one document keeps it a mention.
    The diligence template declares `deal` (it has no `project` type); both bundled copies agree.
    DELIBERATE-BREAK (applied, failed, restored): `project` dropped from the universal spine block
    — the two-document project stayed a mention."""
    from canongraph.topology import load_topology
    for src in ("canongraph/topologies/universal.yaml", "topologies/universal.yaml"):
        assert "project" in spine.spec_for(load_topology(src)).types, src
    for src in ("canongraph/topologies/diligence.yaml", "topologies/diligence.yaml"):
        assert "deal" in spine.spec_for(load_topology(src)).types, src
    assert "project" in spine.DEFAULT_SPINE["types"] and "deal" in spine.DEFAULT_SPINE["types"]

    real = FakeModel.extract

    def extract(self, text, schema, **kw):
        out = real(self, text, schema, **kw)
        if "Project Aldebaran" in text:
            out["entities"]["project"] = [SP_span(text, "Project Aldebaran")]
        return out
    from tests.autonomy_fixtures import _span as SP_span_
    SP_span = lambda t, n: SP_span_(t, n, 0.99)  # noqa: E731
    monkeypatch.setattr(FakeModel, "extract", extract)
    S = room
    S.ingest_document("a.md", "Project Aldebaran covers the Hollis Marine carve-out.", source="a.md")
    pid = _eid(S, "Project Aldebaran", "project")
    assert pid is not None and not _adm(S).is_node(pid)          # one document: a mention
    S.ingest_document("b.md", "Project Aldebaran closes in the spring.", source="b.md")
    a = _adm(S)
    assert a.is_node(pid) and a.door(pid) == "recurs"
    _same(S)


# ── FIX ROUND 1 ───────────────────────────────────────────────────────────────────────────────

@pytest.fixture()
def dili(room, monkeypatch):
    """A diligence memory (it has business units) — same fake spotter, a few acronym names."""
    import tests.autonomy_fixtures as AF
    monkeypatch.setattr(AF, "ORGS", AF.ORGS + ["HARBCO", "KPMG", "EY", "HSBC"])
    from canongraph import profile as P
    P.create_profile("dili", topology_src="canongraph/topologies/diligence.yaml")
    P.set_active_profile("dili")
    S_._reset_backend()
    yield S_


def test_c1_structural_doors_come_before_the_acronym_name_gate(dili, monkeypatch):
    """C1: a confirmed subject named by an acronym, a business unit "EMEA" with figures and table
    records, and acronym organizations that recur are nodes — the acronym gate closes only the
    doors with no structural evidence (relation).

    DELIBERATE-BREAK (applied, failed, restored): `_name_ok` checked before the subject / anchor
    doors in `_base_door` (the old order) — HARBCO and EMEA stayed mentions; `_name_ok` (not only
    the lexical half) on the recurrence door — KPMG stayed a mention."""
    from canongraph import subject_links
    from canongraph.observations import service as OS
    from canongraph.tabular import records as R
    S = dili
    S.ingest_document("d0.md", "HARBCO retained KPMG, EY and HSBC this year.", source="d0.md")
    S.ingest_document("d1.md", "The lenders' note: HSBC agreed terms; KPMG and EY audit HARBCO.",
                      source="d1.md")
    st = S._store()
    monkeypatch.setattr(spine, "_person_entities", lambda store, spec=None: set())
    S.ingest([{"kind": "entity", "entity_type": "business_unit", "entity_key": "EMEA",
               "payload": {"properties": {"name": "EMEA", "owner": "HARBCO"}}}])
    subject_links.confirm(S, "HARBCO", [], actor="joe")
    st = S._store()
    emea = st.query("SELECT entity_id FROM entity WHERE entity_type = 'business_unit'")[0][
        "entity_id"]
    OS.record_observation(st, emea, "revenue", "FY25", "actual", 12.5, unit="EUR",
                          source={"doc_id": "d0.md", "quote": "Note 0"})
    if R.supported(st):
        rec = _records("d0.md", ["EMEA", "EMEA"])
        for t in rec["tables"]:
            for r in t["records"]:
                r["links"] = [{"role": "segment", "type": "business_unit", "name": "EMEA"}]
        with st.write_lock():
            R.write_records(st, rec)
    spine.reset(st)
    a = _adm(S)
    harbco = _eid(S, "HARBCO")
    assert a.door(harbco) == "subject", a.doors
    assert a.door(emea) in ("anchor", "figures", "records")
    for n in ("KPMG", "EY", "HSBC"):
        e = _eid(S, n)
        assert e is not None and a.is_node(e), (n, a.door(e))
    _same(S)
    # the structural doors bypass the gate; the relation door still needs a name
    spec = spine.spec_of(st)
    b = {"type": "organization", "spine": True, "acronym": "QZX", "expanded": False,
         "docs": set(), "figures": False, "records": 0, "junk": None}
    assert spine._base_door("q", {**b, "figures": True}, spec, set(), None) == "figures"
    assert spine._base_door("q", {**b, "records": 3}, spec, set(), None) == "records"
    assert spine._base_door("q", b, spec, set(), "q") == "subject"
    assert spine._base_door("q", {**b, "docs": {"a", "b"}}, spec, set(), None) == "recurs"
    assert not spine._name_ok(b)               # the relation door's gate


def _conflict(cid, eid, verdict="conflict", aspect="revenue", status="open"):
    return {"id": cid, "entity_id": eid, "entity": eid, "aspect": aspect, "verdict": verdict,
            "status": status, "materiality": 0.5, "sides": [{"doc_id": "a.md", "value": "1"},
                                                            {"doc_id": "b.md", "value": "2"}]}


@pytest.mark.parametrize("curator_on", [False, True])
def test_i1_conflict_counts_and_lists_agree_and_mentions_are_a_filter(room, monkeypatch,
                                                                      curator_on):
    """I1: a conflict about a MENTION is out of the default list AND every count (queue counts,
    health, the curator's batch); the "also show conflicts about mentions" filter brings it back
    with its own count. API, MCP and the service agree, curator on or off.

    DELIBERATE-BREAK (applied, failed, restored): the default `listing` not dropping the
    mention conflicts (`mentions=True` forced) — the list said 2 while the counts said 1."""
    from canongraph import health
    from canongraph.autonomy import doubts
    from canongraph.conflicts import service as CS
    from canongraph.curator import queues
    S = room
    S.ingest([{"kind": "entity", "entity_type": "organization", "entity_key": "Harbor Analytics",
               "payload": {"properties": {"name": "Harbor Analytics"}}}])
    S.ingest_document("a.md", "Cortland Freight signed a renewal last spring.", source="a.md")
    st = S._store()
    node, mention = _eid(S, "Harbor Analytics"), _eid(S, "Cortland Freight")
    assert _adm(S).is_node(node) and not _adm(S).is_node(mention)
    rows = [_conflict("c1", node), _conflict("c2", mention)]
    idx = {"conflicts": rows, "by_id": {c["id"]: c for c in rows}}
    monkeypatch.setattr(CS, "_read_index", lambda S_: {"conflicts": [dict(c) for c in rows],
                                                       "by_id": idx["by_id"]})
    monkeypatch.setattr(CS, "index", lambda S_, allow_stale=False: idx)
    monkeypatch.setattr(queues, "enabled", lambda S_: curator_on)
    q = "doubts" if curator_on else "person"
    lst = CS.listing(S, queue=q)
    assert lst["total"] == 1 and lst["about_mentions"] == 1
    assert [c["id"] for g in lst["groups"] for c in g["conflicts"]] == ["c1"]
    assert lst["by_verdict"] == {"conflict": 1}
    c = queues.counts(S)
    assert c["conflicts_" + q] == lst["total"] and c["conflicts_mentions"] == 1
    assert CS.listing(S)["total"] == 1                          # no queue: the same rule
    both = CS.listing(S, queue=q, mentions=True)
    assert both["total"] == 2 and both["about_mentions"] == 1
    assert {c["id"]: bool(c.get("about_mention")) for g in both["groups"]
            for c in g["conflicts"]} == {"c1": False, "c2": True}
    assert health.report(S, with_queues=False)["conflicts"]["open"] == 1
    # the REST API and the MCP tool read the same rule
    cl = TestClient(S.build_rest_app())
    assert cl.get(f"/v1/conflicts?queue={q}").json()["total"] == 1
    assert cl.get(f"/v1/conflicts?queue={q}&mentions=1").json()["total"] == 2
    assert {c["id"] for c in S.contradictions()["conflicts"]} == {"c1"}
    assert {c["id"] for c in S.contradictions(include_mentions=True)["conflicts"]} == {"c1",
                                                                                      "c2"}
    # the curator is handed exactly what its count says
    got = doubts.batch(S, size=25, full=False)
    ids = {m for it in got.get("items") or [] for m in (it.get("member_ids") or [])}
    assert "c1" in ids and "c2" not in ids


@pytest.mark.parametrize("curator_on", [False, True])
def test_i2_no_finding_is_stuck_invisible_counts_equal_lists(room, monkeypatch, curator_on):
    """I2: a finding that can only ever add to MENTIONS is handled without a person — accepted
    as a mention-level fact when its evidence passes the gates (searchable, citable, resolvable),
    otherwise set aside (findable under "Set aside", decidable, restored when it earns a place).
    A merge about non-spine names stays an identity decision: the curator's doubts with the
    curator on, Needs you with it off. Every count equals its list, in both modes.

    DELIBERATE-BREAK (applied, failed, restored): `route_proposal` sending mention-level
    findings to the old hidden `mentions` queue — the queue count no longer matched the list
    before the pass."""
    from canongraph.curator import queues
    from canongraph.autonomy import volume
    import tests.autonomy_fixtures as AF
    monkeypatch.delenv("CG_AUTONOMY_TENTATIVE", raising=False)
    monkeypatch.setenv("CG_AUTONOMY_TENTATIVE", "off")
    monkeypatch.setattr(queues, "enabled", lambda S_: curator_on)
    real = AF.FakeModel.extract

    def extract(self, text, schema, **kw):
        out = real(self, text, schema, **kw)
        for n in ("Harbor Summit", "renewal season"):
            if n in text:
                out["entities"].setdefault("event", []).append(AF._span(text, n, 0.99))
        return out
    monkeypatch.setattr(AF.FakeModel, "extract", extract)
    S = room
    # dated: cg80's tag-less gate files an event only with its date (canongraph/salience_gate.py)
    S.ingest_document("a.md", "Cortland Freight presented at Harbor Summit on 4 May 2026 during "
                              "the renewal season.", source="a.md")
    S.ingest([{"kind": "entity", "entity_type": "topic", "entity_key": k,
               "payload": {"properties": {"name": k}}} for k in ("Fleet renewal", "Fleet renewals")])
    S.propose(origin="duplicate", change={"kind": "merge", "entity_type": "topic",
                                          "winner_key": "Fleet renewal",
                                          "loser_key": "Fleet renewals"})
    cl = TestClient(S.build_rest_app())
    q = "doubts" if curator_on else "person"

    def listed(status="pending"):
        body = cl.get(f"/v1/proposals?status={status}&queue={q}&limit=500").json()
        return body["proposals"]

    def check():
        c = queues.counts(S)
        rows = listed()
        assert c[q] == len(rows), (c, [r["change"] for r in rows])
        other = "person" if q == "doubts" else "doubts"
        assert c[other] == len(cl.get(f"/v1/proposals?status=pending&queue={other}&limit=500")
                                 .json()["proposals"])
        assert "mentions" not in c or not c["mentions"]
        return rows

    pend = {(r["change"].get("kind"), r["change"].get("entity_type"),
             r["change"].get("entity_key")) for r in check()}
    assert ("entity", "event", "Harbor Summit") in pend         # visible before the pass, too
    rep = volume.review_volume_pass(S)
    assert "error" not in str(rep), rep
    rows = check()
    kinds = {(r["change"].get("kind"), r["change"].get("entity_type")) for r in rows}
    assert ("merge", "topic") in kinds                           # identity: still a decision
    assert ("entity", "organization") in kinds                   # spine finding: still a decision
    assert not [r for r in rows if r["change"].get("entity_type") == "event"]
    # accepted as a mention-level fact: an entity, resolvable, not a graph node
    hs = _eid(S, "Harbor Summit", "event")
    assert hs is not None and not _adm(S).is_node(hs)
    assert S.describe_entity("Harbor Summit")["found"]
    # the one whose evidence fails the gates is set aside, findable and decidable
    aside = cl.get("/v1/proposals?status=set_aside&limit=500").json()["proposals"]
    assert any(r["change"].get("entity_key") == "renewal season" for r in aside), aside
    got = next(r for r in aside if r["change"].get("entity_key") == "renewal season")
    # the older zero-value rule (one_off) reads it first; the mention rule holds it either way
    assert got.get("set_aside", {}).get("code") in ("one_off", "mention_level")
    from canongraph.autonomy.logfold import cached
    pid = got["proposal_id"]
    assert volume._mention_level(S, cached(S._store()), {pid: "pending"}, accept=False) == {
        pid: "mention_level"}


def _slow_builds(monkeypatch, seconds):
    import time as _t
    real = spine._new_state

    def slow(store, spec):
        _t.sleep(seconds)
        return real(store, spec)
    monkeypatch.setattr(spine, "_new_state", slow)


def _settle(store, timeout=20.0):
    import time as _t
    end = _t.monotonic() + timeout
    while _t.monotonic() < end:
        th = getattr(store, "_spine_bg", None)
        if th is None or not th.is_alive():
            return
        _t.sleep(0.02)
    raise AssertionError("the background admission build did not finish")


def test_i3_reads_never_wait_on_a_full_build(room, monkeypatch):
    """I3 (cg38 pattern): with stale-while-revalidate on (the desktop engine), the first read and
    every read during a full rebuild return at once — the last snapshot, or the inactive view
    when there is none yet (persisted snapshots are loaded on open) — while ONE background build
    (single-flight) refreshes it.

    DELIBERATE-BREAK (applied, failed, restored): `admission` ignoring `_async()` (always
    building inline) — the first read took the whole slowed build."""
    import time as _t
    S = room
    for i, t in enumerate(["Cortland Freight and Meridian Freight met.",
                           "Meridian Freight hired Tom Albrecht.", "Cortland Freight again."]):
        S.ingest_document(f"d{i}.md", t, source=f"d{i}.md")
    st = S._store()
    spine.reset(st)
    monkeypatch.setenv("CG_SPINE_ASYNC", "on")
    _slow_builds(monkeypatch, 1.0)
    full0 = spine.WORK["full"]
    t0 = _t.monotonic()
    first = spine.admission(st)
    again = spine.admission(st)                   # a second reader during the build: no 2nd build
    assert _t.monotonic() - t0 < 0.5
    assert not first.active and first.stats.get("building")
    assert again.stats.get("building")
    _settle(st)
    assert spine.WORK["full"] == full0 + 1          # single-flight
    a = spine.admission(st)
    assert a.active and a.doors == spine.compute(st).doors
    # a global event (identity moved by an undo, a schema change ...) -> the next read is served
    # the last snapshot at once and a background build refreshes it
    st.append_events([{"kind": "family_override", "actor": "joe",
                       "payload": {"op": "split", "doc_ids": ["d0.md", "d2.md"],
                                   "actor": "joe"}}])
    st.apply_incremental()
    t0 = _t.monotonic()
    stale = spine.admission(st)
    assert _t.monotonic() - t0 < 0.5 and stale.doors == a.doors and stale.active
    _settle(st)
    assert spine.admission(st).doors == spine.compute(st).doors
    # a fresh process (a new store object) serves the PERSISTED snapshot at once
    from canongraph import derived
    end = _t.monotonic() + 10
    while derived.load(st, spine.SNAPSHOT, None) is None and _t.monotonic() < end:
        _t.sleep(0.02)                            # saved off the build thread
    spine.reset(st)
    st._spine_bg = None
    t0 = _t.monotonic()
    warm = spine.admission(st)
    assert _t.monotonic() - t0 < 0.5
    assert warm.active and warm.doors == a.doors, warm.stats
    _settle(st)


def test_i3_merge_alias_and_subject_events_are_incremental(room):
    """I3: a person's merge, an alias and a subject change re-derive the entities they touch, not
    the memory (the next read after a merge click does not pay a full build).

    DELIBERATE-BREAK (applied, failed, restored): `merge` back in GLOBAL_KINDS — the merge forced
    a full build."""
    S = room
    for i, t in enumerate(["Cortland Freight and Meridian Freight met.",
                           "Meridian Freight hired Tom Albrecht.", "Cortland Freight again.",
                           "Harbor Analytics bought Meridian Freight."]):
        S.ingest_document(f"d{i}.md", t, source=f"d{i}.md")
    st = S._store()
    _adm(S)
    full0 = spine.WORK["full"]
    S.merge("organization", "Cortland Freight", "Meridian Freight")
    a = _adm(S)
    assert spine.WORK["full"] == full0, "a merge forced a full rebuild"
    assert a.doors == _full(S).doors
    assert _eid(S, "Meridian Freight") == _eid(S, "Cortland Freight")
    full1 = spine.WORK["full"]
    S.alias("organization", "Harbor Analytics", "Harbor HQ")
    a = _adm(S)
    assert a.doors == _full(S).doors
    full2 = spine.WORK["full"]
    assert full2 - full1 <= 1                    # _full above counts one; the read none


def test_m2_an_explicit_write_has_its_own_door_and_an_engine_write_admits_nothing(room):
    """M2: an agent's direct write is the `explicit` door (not `person`); an ENGINE's direct
    write (actor `policy:…`) admits nothing by itself.

    DELIBERATE-BREAK (applied, failed, restored): the `policy:` actor filter in
    `_person_entities` removed — the engine-written organization was admitted."""
    S = room
    st = S._store()
    S.ingest([{"kind": "entity", "entity_type": "organization", "entity_key": "Meridian Freight",
               "payload": {"properties": {"name": "Meridian Freight"}}}])
    st.append_events([{"kind": "entity", "entity_type": "organization",
                       "entity_key": "Cortland Freight", "actor": "policy:table",
                       "payload": {"properties": {"name": "Cortland Freight"},
                                   "_prov": {"actor": "policy:table"}}}])
    st.apply_incremental()
    a = _adm(S)
    assert a.door(_eid(S, "Meridian Freight")) == "explicit"
    cf = _eid(S, "Cortland Freight")
    assert cf is not None and not a.is_node(cf)
    _same(S)


def test_m3_m4_shape_edge_cases():
    """M3: a finding filed under a type the schema has since renamed is not held as a domain /
    range violation (append translates and enforces the pair). M4: `former: false` and an
    `until` in the future are CURRENT edges — they count against the maximum.

    DELIBERATE-BREAK (applied, failed, restored): `_ended` back to "any non-empty value" — the
    `former: False` edge read as ended."""
    t = _topo()
    renamed = {"kind": "relationship", "rel_key": "works_at", "from_type": "staff_member",
               "to_type": "organization"}
    assert shapes.violation(t, renamed) is None
    assert "domain" in shapes.violation(t, {**renamed, "from_type": "organization"})
    assert shapes._ended({"former": True}) and shapes._ended({"until": "2021"})
    assert not shapes._ended({"former": False}) and not shapes._ended({"former": "no"})
    assert not shapes._ended({"until": "2099"}) and not shapes._ended({"until": None})
    assert shapes._ended({"end_date": "31 March 2020"})


def test_m7_also_mentioned_keeps_the_salience_order_it_is_given(room):
    """M7: `also_mentioned` keeps the caller's order (get_document passes the names by how often
    the document mentions them), so the cap keeps the salient ones, not an alphabetical slice.

    DELIBERATE-BREAK (applied, failed, restored): the old (type, name) sort — Cortland came
    first."""
    S = room
    S.ingest_document("a.md", "Meridian Freight, Meridian Freight and Meridian Freight again; "
                              "Cortland Freight once.", source="a.md")
    st = S._store()
    mf, cf = _eid(S, "Meridian Freight"), _eid(S, "Cortland Freight")
    got = [a["name"] for a in spine.also_mentioned(st, [mf, cf])]
    assert got == ["Meridian Freight", "Cortland Freight"]
    assert [a["name"] for a in spine.also_mentioned(st, [cf, mf], limit=1)] == ["Cortland Freight"]
