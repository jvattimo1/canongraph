"""Fable #19 — LIVE memory viewer: the interactive graph data layer (graph builder, search,
provenance drill-down, as-of time travel, live-changes delta).
"""
import os
import time

import pytest

# --------------------------------------------------------------------------- seeding


def _seed(log):
    """Append a small deal-world memory: two companies, a sector, a person, an in_sector
    relationship, and a document that MENTIONS a company (a resolvable link → mention edge),
    with actor/source/observed_at provenance on the company. Returns the ts recorded just
    after the first batch (before the 'late' entity), for as-of testing."""
    log.append_events([
        {"kind": "entity", "entity_type": "company", "entity_key": "Acme",
         "payload": {"properties": {"name": "Acme", "hq": "NYC"}},
         "source": "memo.txt", "actor": "user", "source_doc_id": "doc-1",
         "observed_at": "2020-01-01T00:00:00"},
        {"kind": "entity", "entity_type": "sector", "entity_key": "SaaS",
         "payload": {"properties": {"name": "SaaS"}}},
        {"kind": "entity", "entity_type": "advisor", "entity_key": "Jane",
         "payload": {"properties": {"name": "Jane"}}},
        {"kind": "relationship", "entity_type": None, "entity_key": None,
         "payload": {"rel_key": "in_sector", "from_type": "company", "from_key": "Acme",
                     "to_type": "sector", "to_key": "SaaS", "properties": {}}},
        {"kind": "document", "entity_type": None, "entity_key": None,
         "payload": {"doc_id": "doc-1", "source": "memo.txt",
                     "text": "Acme is a leading widget maker headquartered in NYC.",
                     "links": [{"entity_type": "company", "entity_key": "Acme"}]}},
    ])
    log.replay()
    # Populate the lexical keyword index exactly as the Projector does at ingest time (the viewer's
    # keyword_search reads this rebuildable index that lives in the log-store DB).
    log.index_chunks([{"doc_id": "doc-1", "source": "memo.txt",
                       "chunks": ["Acme is a leading widget maker headquartered in NYC."]}])
    # transaction-time boundary: everything above is <= t_mid; the 'late' company is > t_mid.
    t_mid = max(ev["ts"] for ev in log.read_events())
    time.sleep(1.1)  # cross a whole second so SQLite's second-resolution ts separates the batches
    log.append_events([
        {"kind": "entity", "entity_type": "company", "entity_key": "Globex",
         "payload": {"properties": {"name": "Globex", "hq": "Berlin"}}},
    ])
    log.replay()
    return t_mid


@pytest.fixture()
def embedded_log(tmp_path):
    """A seeded embedded SqliteLogStore wired with the buyout-pe topology."""
    from canongraph.backends.sqlite_log_store import SqliteLogStore
    from canongraph.topology import load_topology
    t = load_topology("topologies/buyout-pe.yaml")
    log = SqliteLogStore(
        os.path.join(str(tmp_path), "log.sqlite"),
        resolution=t.resolution_map(),
        entity_types=[e.key for e in t.entities],
        relationships={r.key: (r.from_, r.to) for r in t.relationships})
    log.init_schema()
    t_mid = _seed(log)
    try:
        yield log, t_mid
    finally:
        log.close()


@pytest.fixture()
def any_log(embedded_log):
    """Yields (log, t_mid) for the embedded log store."""
    return embedded_log


# --------------------------------------------------------------------------- graph builder


def test_build_graph_nodes_edges_mentions(any_log):
    from canongraph.viewer import build_graph
    log, _ = any_log
    g = build_graph(log)

    by_label = {n["label"]: n for n in g["nodes"]}
    # entity nodes present, typed
    assert by_label["Acme"]["type"] == "company"
    assert by_label["SaaS"]["type"] == "sector"
    assert by_label["Jane"]["type"] == "advisor"
    # a document node exists
    doc = next(n for n in g["nodes"] if n["type"] == "document")
    assert doc["id"].startswith("doc::")

    # in_sector relationship edge Acme -> SaaS
    acme, saas = by_label["Acme"]["id"], by_label["SaaS"]["id"]
    assert any(e["from"] == acme and e["to"] == saas and e["rel"] == "in_sector"
               and e["kind"] == "rel" for e in g["edges"])
    # a MENTION edge from the doc to Acme (resolved via find_endpoint_id)
    assert any(e["from"] == doc["id"] and e["to"] == acme and e["kind"] == "mention"
               for e in g["edges"])

    assert g["truncated"] is False
    assert g["total_nodes"] == len(g["nodes"])


def test_build_graph_caps_and_reports_total(any_log):
    from canongraph.viewer import build_graph
    log, _ = any_log
    g = build_graph(log, cap=2)
    assert g["truncated"] is True
    assert len(g["nodes"]) == 2
    assert g["total_nodes"] > 2
    # every retained edge connects two retained nodes
    kept = {n["id"] for n in g["nodes"]}
    for e in g["edges"]:
        assert e["from"] in kept and e["to"] in kept


# --------------------------------------------------------------------------- search


def test_search_returns_keyword_hits_and_mentions(any_log):
    from canongraph.viewer import build_graph, search_memory
    log, _ = any_log
    g = build_graph(log)
    acme = next(n for n in g["nodes"] if n["label"] == "Acme")["id"]

    res = search_memory(log, "widget")
    # the doc chunk mentioning widgets is a keyword hit
    assert any(h["doc_id"] == "doc-1" for h in res["chunk_hits"])
    # and it surfaces the entity that doc MENTIONS
    assert acme in res["mention_ids"]


def test_search_matches_entity_names(any_log):
    from canongraph.viewer import build_graph, search_memory
    log, _ = any_log
    g = build_graph(log)
    acme = next(n for n in g["nodes"] if n["label"] == "Acme")["id"]
    res = search_memory(log, "Acme")
    assert acme in res["entity_ids"]


def test_search_empty_query_is_safe(any_log):
    from canongraph.viewer import search_memory
    log, _ = any_log
    res = search_memory(log, "")
    assert res["entity_ids"] == [] and res["chunk_hits"] == [] and res["mention_ids"] == []


def test_search_hostile_query_does_not_raise(any_log):
    from canongraph.viewer import search_memory
    log, _ = any_log
    # punctuation / FTS operators / markup must not break tokenization or injection
    for q in ["<script>alert(1)</script>", 'a"b OR "x', "*(){};--", "</script>"]:
        res = search_memory(log, q)
        assert isinstance(res["chunk_hits"], list)


# --------------------------------------------------------------------------- provenance


def test_entity_detail_returns_provenance(any_log):
    from canongraph.viewer import build_graph, entity_detail
    log, _ = any_log
    acme = next(n for n in build_graph(log)["nodes"] if n["label"] == "Acme")["id"]

    d = entity_detail(log, acme)
    assert d["found"] is True and d["type"] == "company"
    assert d["provenance"], "expected provenance records"
    p = d["provenance"][0]
    assert p["actor"] == "user"
    assert p["source"] == "memo.txt"
    assert p["observed_at"] == "2020-01-01T00:00:00"
    # the supporting document chunk text is reachable ("why do you believe this")
    assert d["sources"], "expected a supporting document"
    assert any("Acme" in (s.get("text_preview") or "") for s in d["sources"])


# --------------------------------------------------------------------------- as-of


def test_graph_as_of_hides_later_entities(any_log):
    from canongraph.viewer import build_graph, graph_as_of
    log, t_mid = any_log
    g = build_graph(log)
    acme = next(n for n in g["nodes"] if n["label"] == "Acme")["id"]
    globex = next(n for n in g["nodes"] if n["label"] == "Globex")["id"]

    asof = graph_as_of(log, t_mid)
    alive = set(asof["alive_ids"])
    assert acme in alive           # existed by t_mid
    assert globex not in alive     # created after t_mid → faded out


def test_graph_as_of_is_read_only(any_log):
    from canongraph.viewer import build_graph, graph_as_of
    log, t_mid = any_log
    before = build_graph(log)
    graph_as_of(log, t_mid)
    after = build_graph(log)
    assert len(before["nodes"]) == len(after["nodes"])  # no mutation of materialized state


# --------------------------------------------------------------------------- live changes


def test_changes_since_reflects_new_ingest(any_log):
    from canongraph.viewer import changes_since
    log, _ = any_log
    head = log.head_event_id()
    # nothing new since head
    assert changes_since(log, head)["changed"] is False

    log.append_events([
        {"kind": "entity", "entity_type": "company", "entity_key": "Initech",
         "payload": {"properties": {"name": "Initech"}}}])
    log.replay()

    delta = changes_since(log, head)
    assert delta["changed"] is True
    assert delta["head"] > head
    assert any(n["label"] == "Initech" for n in delta["nodes"])
    assert any("Initech" in ev["summary"] for ev in delta["events"])
