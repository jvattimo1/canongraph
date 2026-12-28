import pytest

# Phase 1: one chunk namespace. The projector hands every graph store the VAULT chunk ids (the ids
# citations and evidence carry); a store must key vectors and mentions on exactly those.
D1C0 = "chunk:docver:d1:v1:000000:aaaaaaaaaaaa"
D2C0 = "chunk:docver:d2:v1:000000:bbbbbbbbbbbb"


def _cypher_only(graph_store):
    """The embedded SqliteGraphStore has no Cypher engine (Phase 1). A Cypher-bodied assertion
    cannot run there; its declarative twin below (`*_named`) asserts the same thing on EVERY
    backend, so skipping here loses no coverage."""
    from canongraph.backends.sqlite_graph_store import SqliteGraphStore
    if isinstance(getattr(graph_store, "store", graph_store), SqliteGraphStore):
        pytest.skip("no Cypher on the embedded SqliteGraphStore; see the declarative twin")

def _snapshot():
    return {
        "entities": [
            {"entity_id": "company:1", "entity_type": "company", "natural_key": "aegis cloud",
             "properties": {"name": "Aegis Cloud", "hq": "Boston"}},
            {"entity_id": "sector:1", "entity_type": "sector", "natural_key": "cybersecurity saas",
             "properties": {"name": "Cybersecurity SaaS"}},
            {"entity_id": "deal:1", "entity_type": "deal", "natural_key": "aurora",
             "properties": {"codename": "Aurora"}},
            {"entity_id": "metric:1", "entity_type": "metric",
             "natural_key": "company=aegis cloud\x1fname=revenue\x1fperiod=2024",
             "properties": {"company": "Aegis Cloud", "name": "revenue", "value": 215.0,
                            "period": "2024", "unit": "USD_M", "source": "cim"}},
        ],
        "relationships": [
            {"rel_key": "targets", "from_entity_id": "deal:1", "to_entity_id": "company:1", "properties": {}},
            {"rel_key": "in_sector", "from_entity_id": "company:1", "to_entity_id": "sector:1", "properties": {}},
            {"rel_key": "has_metric", "from_entity_id": "deal:1", "to_entity_id": "metric:1", "properties": {}},
        ],
        "documents": [],
    }

def test_project_and_query(graph_store):
    _cypher_only(graph_store)
    graph_store.ensure_schema(embedding_dim=384)
    graph_store.project(_snapshot())
    rows = graph_store.run_query(
        "MATCH (d:Deal)-[:TARGETS]->(c:Company)-[:IN_SECTOR]->(s:Sector) "
        "WHERE s.name = $sector RETURN d.codename AS deal, c.name AS company", {"sector": "Cybersecurity SaaS"})
    assert len(rows) == 1 and rows[0]["company"] == "Aegis Cloud"

def test_project_is_idempotent(graph_store):
    _cypher_only(graph_store)
    graph_store.ensure_schema(embedding_dim=384)
    graph_store.project(_snapshot())
    graph_store.project(_snapshot())
    rows = graph_store.run_query("MATCH (c:Company) RETURN count(c) AS n")
    assert rows[0]["n"] == 1

def test_metric_points_returns_numeric_values(graph_store):
    graph_store.ensure_schema(embedding_dim=384)
    graph_store.project(_snapshot())
    pts = graph_store.metric_points("Metric", "revenue")
    assert len(pts) == 1
    assert isinstance(pts[0]["value"], (int, float)) and pts[0]["value"] == 215.0

def test_vector_search(graph_store):
    graph_store.ensure_schema(embedding_dim=384)
    snap = _snapshot()
    vec = [0.0] * 384; vec[0], vec[1], vec[2] = 0.1, 0.2, 0.3
    q = [0.0] * 384;   q[0], q[1], q[2] = 0.1, 0.2, 0.25
    snap["documents"] = [{"doc_id": "d1", "source": "cim", "chunks": ["hello world"],
                          "chunk_ids": [D1C0],
                          "embs": [vec], "links": [("Company", "company:1")]}]
    graph_store.project(snap)
    hits = graph_store.vector_search(q, k=1)
    assert hits and hits[0]["text"] == "hello world" and "score" in hits[0]
    # #12: vector_search carries chunk_id so its ranking fuses with keyword ranking by chunk.
    assert hits[0]["chunk_id"] == D1C0


def test_vector_search_returns_nearest_first(graph_store):
    """B1 regression: vector_search MUST return NEAREST-FIRST (monotonic non-increasing score),
    not insertion/internal order. The RRF fuser ranks by list POSITION, so scrambled order silently
    wrecks retrieval (measured top-1 30% before the embedded ORDER BY / sort fix). Chunks are
    inserted WORST-first on purpose, so a backend returning insertion order fails this test."""
    graph_store.ensure_schema(embedding_dim=384)
    snap = _snapshot()
    q = [0.0] * 384;    q[0] = 1.0
    near = [0.0] * 384; near[0] = 1.0                # identical direction to q -> closest
    mid = [0.0] * 384;  mid[0], mid[1] = 0.7, 0.7    # partially aligned -> middle
    far = [0.0] * 384;  far[1] = 1.0                 # orthogonal to q -> farthest
    # order near<mid<far holds under both cosine and L2, so the test is metric-agnostic.
    snap["documents"] = [{"doc_id": "d1", "source": "s",
                          "chunks": ["far chunk", "mid chunk", "near chunk"],
                          "embs": [far, mid, near], "links": []}]
    graph_store.project(snap)
    hits = graph_store.vector_search(q, k=3)
    assert hits and len(hits) == 3
    scores = [h["score"] for h in hits]
    assert scores == sorted(scores, reverse=True), f"not nearest-first (scrambled ranks): {scores}"
    assert hits[0]["text"] == "near chunk", f"closest embedding must rank #0, got {hits[0]['text']!r}"


def test_chunk_mentions_returns_linked_entities(graph_store):
    """#12: a chunk's MENTIONS edges (#9b) surface as {id, name, type} so `search` returns
    graph context. Verified on BOTH backends (Kùzu MENTIONS_<key> tables; Neo4j :MENTIONS)."""
    graph_store.ensure_schema(embedding_dim=384)
    snap = _snapshot()
    vec = [0.0] * 384; vec[0] = 0.1
    snap["documents"] = [{"doc_id": "d1", "source": "cim", "chunks": ["hello world"],
                          "chunk_ids": [D1C0],
                          "embs": [vec], "links": [("Company", "company:1")]}]
    graph_store.project(snap)
    m = graph_store.chunk_mentions([D1C0])
    assert list(m[D1C0]) == [{"id": "company:1", "name": "Aegis Cloud", "type": "company"}]


def test_chunk_mentions_empty_for_unlinked_chunk(graph_store):
    graph_store.ensure_schema(embedding_dim=384)
    snap = _snapshot()
    vec = [0.0] * 384; vec[0] = 0.1
    snap["documents"] = [{"doc_id": "d1", "source": "cim", "chunks": ["hello world"],
                          "chunk_ids": [D1C0], "embs": [vec], "links": []}]
    graph_store.project(snap)
    assert graph_store.chunk_mentions([D1C0]) == {D1C0: []}


def test_rebuild_without_a_document_removes_its_chunks(graph_store):
    """The projection-level redaction guarantee: `redact` deletes the document from the log and
    triggers a full rebuild whose snapshot carries the FULL current document set — so a rebuild
    WITHOUT a document must remove its chunks from vector search. This used to ride implicitly
    on Kùzu's replace-all upsert; the RagIndex contract is now pinned to per-id merge
    (canongraph/rag/index.py), so KuzuGraphStore._write_documents deletes the stale ids
    explicitly and this test guards that it actually does."""
    graph_store.ensure_schema(embedding_dim=384)
    snap = _snapshot()
    keep = [0.0] * 384; keep[0] = 1.0
    gone = [0.0] * 384; gone[1] = 1.0
    snap["documents"] = [
        {"doc_id": "d1", "source": "s", "chunks": ["keep me"], "chunk_ids": [D1C0],
         "embs": [keep], "links": []},
        {"doc_id": "d2", "source": "s", "chunks": ["forget me"], "chunk_ids": [D2C0],
         "embs": [gone], "links": []},
    ]
    graph_store.project(snap)
    assert any(h["chunk_id"] == D2C0 for h in graph_store.vector_search(gone, k=5))

    redacted = _snapshot()
    redacted["documents"] = [
        {"doc_id": "d1", "source": "s", "chunks": ["keep me"], "chunk_ids": [D1C0],
         "embs": [keep], "links": []},
    ]
    graph_store.rebuild(redacted)
    hits = graph_store.vector_search(gone, k=5) or []
    assert all(h["chunk_id"] != D2C0 for h in hits), "redacted document's chunks survived rebuild"
    assert any(h["chunk_id"] == D1C0 for h in graph_store.vector_search(keep, k=5))


def test_chunk_mentions_no_documents(graph_store):
    """No documents projected yet -> empties, never an error (Chunk/MENTIONS tables absent)."""
    graph_store.ensure_schema(embedding_dim=384)
    graph_store.project(_snapshot())
    assert graph_store.chunk_mentions(["chunk:docver:nope:v1:000000:cccccccccccc"]) == {
        "chunk:docver:nope:v1:000000:cccccccccccc": []}
    assert graph_store.chunk_mentions([]) == {}

def test_relationship_properties_round_trip(graph_store):
    _cypher_only(graph_store)
    graph_store.ensure_schema(embedding_dim=384)
    snap = _snapshot()
    snap["entities"].append({"entity_id": "advisor:1", "entity_type": "advisor", "natural_key": "harbor lane",
                             "properties": {"name": "Harbor Lane"}})
    snap["relationships"].append({"rel_key": "advised_by", "from_entity_id": "deal:1", "to_entity_id": "advisor:1",
                                  "properties": {"role": "lead"}})
    graph_store.project(snap)
    rows = graph_store.run_query(
        "MATCH (d:Deal)-[r:ADVISED_BY]->(a:Advisor) RETURN r.role AS role")
    assert len(rows) == 1 and rows[0]["role"] == "lead"

def test_relationship_numeric_property_type_parity(graph_store):
    _cypher_only(graph_store)
    graph_store.ensure_schema(embedding_dim=384)
    snap = _snapshot()
    snap["entities"].append({"entity_id":"advisor:1","entity_type":"advisor","natural_key":"harbor lane",
                             "properties":{"name":"Harbor Lane"}})
    snap["relationships"].append({"rel_key":"advised_by","from_entity_id":"deal:1","to_entity_id":"advisor:1",
                                  "properties":{"role":"lead","fee":1.5}})
    graph_store.project(snap)
    rows = graph_store.run_query("MATCH (d:Deal)-[r:ADVISED_BY]->(a:Advisor) RETURN r.fee AS fee, r.role AS role")
    assert len(rows) == 1
    assert isinstance(rows[0]["fee"], (int, float)) and not isinstance(rows[0]["fee"], bool)
    assert rows[0]["fee"] == 1.5 and rows[0]["role"] == "lead"

def test_named_query_numeric_type_parity(graph_store):
    _cypher_only(graph_store)
    graph_store.ensure_schema(embedding_dim=384)
    graph_store.project(_snapshot())  # _snapshot's metric has value 215.0 (a float)
    rows = graph_store.run_query("MATCH (m:Metric {name: $n}) RETURN m.value AS value", {"n": "revenue"})
    assert len(rows) == 1
    assert isinstance(rows[0]["value"], (int, float)) and not isinstance(rows[0]["value"], bool)
    assert rows[0]["value"] == 215.0

def test_run_read_query_runs_reads(graph_store):
    _cypher_only(graph_store)
    graph_store.ensure_schema(embedding_dim=384)
    graph_store.project(_snapshot())
    rows = graph_store.run_read_query("MATCH (c:Company) RETURN c.name AS name")
    assert len(rows) == 1 and rows[0]["name"] == "Aegis Cloud"

def test_run_read_query_refuses_write_clause(graph_store):
    _cypher_only(graph_store)
    # Item 1: the `query` MCP tool routes through run_read_query, which must refuse a write
    # clause on BOTH backends (Neo4j via a READ transaction; Kùzu via the read-shape guard).
    graph_store.ensure_schema(embedding_dim=384)
    graph_store.project(_snapshot())
    with pytest.raises(Exception):
        graph_store.run_read_query("MATCH (n) DETACH DELETE n")
    # the graph was NOT mutated
    assert graph_store.run_read_query("MATCH (c:Company) RETURN count(c) AS n")[0]["n"] == 1

def test_rebuild_replaces_graph(graph_store):
    _cypher_only(graph_store)
    graph_store.ensure_schema(embedding_dim=384)
    graph_store.project(_snapshot())
    empty = {"entities": [], "relationships": [], "documents": []}
    graph_store.rebuild(empty)
    assert graph_store.run_query("MATCH (c:Company) RETURN count(c) AS n")[0]["n"] == 0


# ── Declarative twins (Phase 1): the same assertions, via run_named_query, on EVERY backend ────

def _q(match, ret, **kw):
    return {"match": match, "return": ret, **kw}


def test_project_and_query_named(graph_store):
    graph_store.ensure_schema(embedding_dim=384)
    graph_store.project(_snapshot())
    rows = graph_store.run_named_query(_q(
        [{"node": "d", "type": "deal"}, {"rel": "targets"}, {"node": "c", "type": "company"},
         {"rel": "in_sector"}, {"node": "s", "type": "sector", "where": {"name": "$sector"}}],
        {"deal": "d.codename", "company": "c.name"}, params=["sector"]),
        {"sector": "Cybersecurity SaaS"})
    assert rows == [{"deal": "Aurora", "company": "Aegis Cloud"}]


def test_project_is_idempotent_named(graph_store):
    graph_store.ensure_schema(embedding_dim=384)
    graph_store.project(_snapshot())
    graph_store.project(_snapshot())
    rows = graph_store.run_named_query(_q([{"node": "c", "type": "company"}], {"n": "count(c)"}))
    assert rows[0]["n"] == 1


def test_relationship_properties_round_trip_named(graph_store):
    graph_store.ensure_schema(embedding_dim=384)
    snap = _snapshot()
    snap["entities"].append({"entity_id": "advisor:1", "entity_type": "advisor",
                             "natural_key": "harbor lane", "properties": {"name": "Harbor Lane"}})
    snap["relationships"].append({"rel_key": "advised_by", "from_entity_id": "deal:1",
                                  "to_entity_id": "advisor:1",
                                  "properties": {"role": "lead", "fee": 1.5}})
    graph_store.project(snap)
    rows = graph_store.run_named_query(_q(
        [{"node": "d", "type": "deal"}, {"rel": "advised_by", "as": "r"},
         {"node": "a", "type": "advisor"}], {"role": "r.role", "fee": "r.fee"}))
    assert len(rows) == 1 and rows[0]["role"] == "lead"
    assert isinstance(rows[0]["fee"], (int, float)) and not isinstance(rows[0]["fee"], bool)
    assert rows[0]["fee"] == 1.5


def test_named_query_numeric_type_parity_named(graph_store):
    graph_store.ensure_schema(embedding_dim=384)
    graph_store.project(_snapshot())
    rows = graph_store.run_named_query(_q(
        [{"node": "m", "type": "metric", "where": {"name": "$n"}}], {"value": "m.value"},
        params=["n"]), {"n": "revenue"})
    assert len(rows) == 1
    assert isinstance(rows[0]["value"], (int, float)) and not isinstance(rows[0]["value"], bool)
    assert rows[0]["value"] == 215.0


def test_rebuild_replaces_graph_named(graph_store):
    graph_store.ensure_schema(embedding_dim=384)
    graph_store.project(_snapshot())
    graph_store.rebuild({"entities": [], "relationships": [], "documents": []})
    rows = graph_store.run_named_query(_q([{"node": "c", "type": "company"}], {"n": "count(c)"}))
    assert rows[0]["n"] == 0
