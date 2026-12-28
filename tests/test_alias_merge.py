"""Alias + merge conformance (Item 10 write-path), run on BOTH log backends.

Alias maps an alternate key to an existing canonical entity; merge folds a duplicate
(loser) into a canonical (winner), rewiring its relationships + document links and removing
the loser — deterministically under a full log replay. Every test runs against Postgres AND
SQLite via the parametrized `log_store` fixture, so the two backends stay behavioral twins.
"""
import pytest


def _companies(*names):
    return [{"kind": "entity", "entity_type": "company", "entity_key": n,
             "payload": {"properties": {"name": n}}} for n in names]


def _company_ids(log_store):
    return {e["entity_id"] for e in log_store.current_entities()
            if e["entity_type"] == "company"}


# ------------------------------------------------------------------ event validation

def test_alias_event_validation(log_store):
    with pytest.raises(ValueError, match="alias event requires"):
        log_store.append_events([{"kind": "alias", "payload": {
            "entity_type": "company", "alias_key": "Acme", "actor": "user"}}])  # no canonical_key
    with pytest.raises(ValueError, match="not declared"):
        log_store.append_events([{"kind": "alias", "payload": {
            "entity_type": "spaceship", "alias_key": "A", "canonical_key": "B", "actor": "user"}}])
    assert log_store.read_events() == []   # nothing poisoned the log


def test_merge_event_validation(log_store):
    with pytest.raises(ValueError, match="merge event requires"):
        log_store.append_events([{"kind": "merge", "payload": {
            "entity_type": "company", "loser_key": "Acme", "actor": "user"}}])  # no winner_key
    with pytest.raises(ValueError, match="same entity"):
        log_store.append_events([{"kind": "merge", "payload": {
            "entity_type": "company", "loser_key": "Acme", "winner_key": " acme ",
            "actor": "user"}}])   # self-merge (normalize collapses them)
    assert log_store.read_events() == []


# ------------------------------------------------------------------ alias

def test_alias_resolves_and_survives_rebuild(log_store):
    log_store.append_events(_companies("Acme Corp"))
    log_store.replay()
    canon = log_store.find_endpoint_id("company", "Acme Corp")
    assert canon is not None

    log_store.append_events([{"kind": "alias", "payload": {
        "entity_type": "company", "alias_key": "Acme", "canonical_key": "Acme Corp",
        "actor": "user"}}])
    log_store.replay()
    assert log_store.find_endpoint_id("company", "Acme") == canon   # alias -> canonical
    assert _company_ids(log_store) == {canon}                       # no entity created

    # Determinism: a second full replay reproduces the same resolution.
    log_store.replay()
    assert log_store.find_endpoint_id("company", "Acme") == canon
    assert _company_ids(log_store) == {canon}


def test_owns_own_entity_distinguishes_natural_key_from_alias(log_store):
    # The guard behind refusing to alias a key that already owns its own entity.
    log_store.append_events(_companies("Acme Corp"))
    log_store.replay()
    # A materialized entity owns its own natural key; a brand-new alternate key does not.
    assert log_store.owns_own_entity("company", "Acme Corp") is True
    assert log_store.owns_own_entity("company", "Acme") is False

    # After aliasing, the alias key STILL owns no entity of its own (it is only an alias target),
    # while the canonical continues to own its entity.
    log_store.append_events([{"kind": "alias", "payload": {
        "entity_type": "company", "alias_key": "Acme", "canonical_key": "Acme Corp",
        "actor": "user"}}])
    log_store.replay()
    assert log_store.owns_own_entity("company", "Acme") is False
    assert log_store.owns_own_entity("company", "Acme Corp") is True


def test_ingest_under_alias_key_lands_on_canonical(log_store):
    log_store.append_events(_companies("Acme Corp"))
    log_store.replay()
    canon = log_store.find_endpoint_id("company", "Acme Corp")
    log_store.append_events([{"kind": "alias", "payload": {
        "entity_type": "company", "alias_key": "Acme", "canonical_key": "Acme Corp",
        "actor": "user"}}])
    log_store.replay()

    # A later fact ingested under the ALIAS key updates the canonical entity, not a new one.
    log_store.append_events([{"kind": "entity", "entity_type": "company", "entity_key": "Acme",
                              "payload": {"properties": {"name": "Acme", "hq": "Boston"}}}])
    log_store.replay()
    assert _company_ids(log_store) == {canon}
    props = log_store.entity_properties(canon)
    assert props.get("hq") == "Boston"   # folded onto the canonical entity


# ------------------------------------------------------------------ merge

def test_merge_removes_loser_and_rewires_relationship(log_store):
    log_store.append_events(_companies("Acme", "Acme Corp") + [
        {"kind": "entity", "entity_type": "deal", "entity_key": "Alpha",
         "payload": {"properties": {"codename": "Alpha"}}},
        {"kind": "relationship", "payload": {
            "rel_key": "targets", "from_type": "deal", "from_key": "Alpha",
            "to_type": "company", "to_key": "Acme"}}])
    log_store.replay()
    winner = log_store.find_endpoint_id("company", "Acme Corp")
    loser = log_store.find_endpoint_id("company", "Acme")
    assert winner != loser and loser in _company_ids(log_store)

    log_store.append_events([{"kind": "merge", "payload": {
        "entity_type": "company", "loser_key": "Acme", "winner_key": "Acme Corp",
        "actor": "user"}}])
    log_store.replay()

    assert loser not in _company_ids(log_store)          # loser removed
    assert winner in _company_ids(log_store)             # winner survives
    rels = log_store.current_relationships()
    assert len(rels) == 1                                # no dangling / duplicate edge
    assert rels[0]["to_entity_id"] == winner            # rewired to the winner
    assert log_store.find_endpoint_id("company", "Acme") == winner   # loser key -> winner


def test_ingest_under_loser_key_lands_on_winner(log_store):
    log_store.append_events(_companies("Acme", "Acme Corp"))
    log_store.replay()
    winner = log_store.find_endpoint_id("company", "Acme Corp")
    loser = log_store.find_endpoint_id("company", "Acme")
    log_store.append_events([{"kind": "merge", "payload": {
        "entity_type": "company", "loser_key": "Acme", "winner_key": "Acme Corp",
        "actor": "user"}}])
    log_store.replay()

    # A fact ingested under the loser key AFTER the merge must land on the winner (no resurrection).
    log_store.append_events([{"kind": "entity", "entity_type": "company", "entity_key": "Acme",
                              "payload": {"properties": {"name": "Acme", "hq": "Boston"}}}])
    log_store.replay()
    assert loser not in _company_ids(log_store)
    assert log_store.find_endpoint_id("company", "Acme") == winner
    assert log_store.entity_properties(winner).get("hq") == "Boston"


def test_merge_dedupes_duplicate_edges(log_store):
    # A deal targets BOTH the loser and the winner; the merge collapses them to ONE edge.
    log_store.append_events(_companies("Acme", "Acme Corp") + [
        {"kind": "entity", "entity_type": "deal", "entity_key": "Alpha",
         "payload": {"properties": {"codename": "Alpha"}}},
        {"kind": "relationship", "payload": {
            "rel_key": "targets", "from_type": "deal", "from_key": "Alpha",
            "to_type": "company", "to_key": "Acme"}},
        {"kind": "relationship", "payload": {
            "rel_key": "targets", "from_type": "deal", "from_key": "Alpha",
            "to_type": "company", "to_key": "Acme Corp"}}])
    log_store.replay()
    assert len(log_store.current_relationships()) == 2

    log_store.append_events([{"kind": "merge", "payload": {
        "entity_type": "company", "loser_key": "Acme", "winner_key": "Acme Corp",
        "actor": "user"}}])
    log_store.replay()
    rels = log_store.current_relationships()
    assert len(rels) == 1
    assert rels[0]["to_entity_id"] == log_store.find_endpoint_id("company", "Acme Corp")


def test_merge_rewrites_document_links(log_store):
    log_store.append_events(_companies("Acme", "Acme Corp") + [
        {"kind": "document", "payload": {
            "doc_id": "d1", "text": "Acme news",
            "links": [{"entity_type": "company", "entity_key": "Acme"}]}}])
    log_store.replay()
    log_store.append_events([{"kind": "merge", "payload": {
        "entity_type": "company", "loser_key": "Acme", "winner_key": "Acme Corp",
        "actor": "user"}}])
    log_store.replay()

    doc = log_store.current_documents()[0]
    link = doc["links"][0]
    assert log_store._natural_key("company", link["entity_key"]) == \
        log_store._natural_key("company", "Acme Corp")   # repointed to the winner
    # The link now resolves to the winner id (no dangling reference).
    assert log_store.find_endpoint_id("company", link["entity_key"]) == \
        log_store.find_endpoint_id("company", "Acme Corp")


def test_merge_records_provenance(log_store):
    log_store.append_events(_companies("Acme", "Acme Corp"))
    log_store.replay()
    log_store.append_events([{"kind": "merge", "payload": {
        "entity_type": "company", "loser_key": "Acme", "winner_key": "Acme Corp",
        "actor": "auditor"}}])
    ev = [e for e in log_store.read_events() if e["kind"] == "merge"][0]
    assert ev["payload"]["actor"] == "auditor"      # who
    assert ev["ts"]                                  # when (event-log timestamp)


def test_chained_merge(log_store):
    # B merged into A, then A merged into C: B and A both resolve to C.
    log_store.append_events(_companies("A", "B", "C"))
    log_store.replay()
    a = log_store.find_endpoint_id("company", "A")
    c = log_store.find_endpoint_id("company", "C")
    log_store.append_events([
        {"kind": "merge", "payload": {"entity_type": "company", "loser_key": "B",
                                      "winner_key": "A", "actor": "user"}},
        {"kind": "merge", "payload": {"entity_type": "company", "loser_key": "A",
                                      "winner_key": "C", "actor": "user"}}])
    log_store.replay()
    assert _company_ids(log_store) == {c}
    assert log_store.find_endpoint_id("company", "A") == c
    assert log_store.find_endpoint_id("company", "B") == c
    assert a not in _company_ids(log_store)


def test_merge_rebuild_equivalence(log_store):
    # A full replay is deterministic: rebuilding twice yields byte-identical merged state.
    log_store.append_events(_companies("Acme", "Acme Corp") + [
        {"kind": "entity", "entity_type": "deal", "entity_key": "Alpha",
         "payload": {"properties": {"codename": "Alpha"}}},
        {"kind": "relationship", "payload": {
            "rel_key": "targets", "from_type": "deal", "from_key": "Alpha",
            "to_type": "company", "to_key": "Acme"}},
        {"kind": "document", "payload": {
            "doc_id": "d1", "text": "Acme news",
            "links": [{"entity_type": "company", "entity_key": "Acme"}]}},
        {"kind": "merge", "payload": {"entity_type": "company", "loser_key": "Acme",
                                      "winner_key": "Acme Corp", "actor": "user"}}])
    log_store.replay()

    def snapshot():
        return (sorted((e["entity_id"], e["natural_key"],
                        tuple(sorted(e["properties"].items())))
                       for e in log_store.current_entities()),
                sorted((r["rel_key"], r["from_entity_id"], r["to_entity_id"])
                       for r in log_store.current_relationships()),
                sorted((d["doc_id"], tuple(sorted(tuple(sorted(l.items()))
                        for l in d["links"]))) for d in log_store.current_documents()))

    first = snapshot()
    log_store.replay()
    assert snapshot() == first


# ------------------------------------------------------------------ graph projection

def _merge_scenario(log):
    """Two companies (Acme loser, Acme Corp winner) + a deal that TARGETS the loser."""
    log.append_events(_companies("Acme", "Acme Corp") + [
        {"kind": "entity", "entity_type": "deal", "entity_key": "Alpha",
         "payload": {"properties": {"codename": "Alpha"}}},
        {"kind": "relationship", "payload": {
            "rel_key": "targets", "from_type": "deal", "from_key": "Alpha",
            "to_type": "company", "to_key": "Acme"}}])


def _assert_graph_after_merge(log, graph):
    from canongraph.topology import load_topology
    from canongraph.project import Projector
    t = load_topology("topologies/buyout-pe.yaml")
    proj = Projector(log, graph, t)
    _merge_scenario(log)
    count = {"match": [{"node": "c", "type": "company"}], "return": {"n": "count(c)"}}
    proj.rebuild_from_log()
    assert graph.run_named_query(count)[0]["n"] == 2

    log.append_events([{"kind": "merge", "payload": {
        "entity_type": "company", "loser_key": "Acme", "winner_key": "Acme Corp",
        "actor": "user"}}])
    proj.rebuild_from_log()
    # The loser Company node is gone and the TARGETS edge now points at the winner.
    assert graph.run_named_query(count)[0]["n"] == 1
    tgt = graph.run_named_query({"match": [{"node": "d", "type": "deal"}, {"rel": "targets"},
                                           {"node": "c", "type": "company"}],
                                 "return": {"name": "c.name"}})
    assert len(tgt) == 1 and tgt[0]["name"] == "Acme Corp"


def test_merge_reflected_in_the_embedded_graph(tmp_path):
    import shutil
    from canongraph.backends.sqlite_log_store import SqliteLogStore
    from canongraph.backends.sqlite_graph_store import SqliteGraphStore
    from canongraph.topology import load_topology
    t = load_topology("topologies/buyout-pe.yaml")
    kw = dict(resolution=t.resolution_map(), entity_types=[e.key for e in t.entities],
              relationships={r.key: (r.from_, r.to) for r in t.relationships})
    log = SqliteLogStore(f"{tmp_path}/log.sqlite", **kw)
    log.init_schema()
    graph = SqliteGraphStore(t, log, f"{tmp_path}/chunk_vec.sqlite")
    try:
        _assert_graph_after_merge(log, graph)
    finally:
        log.close()
        graph.close()
        shutil.rmtree(tmp_path, ignore_errors=True)
