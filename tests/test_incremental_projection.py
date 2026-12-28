"""Incremental GRAPH projection (Fable #9, 2nd/final slice): the plain ingest path projects ONLY
what changed since the graph watermark (last_projected_event_id) into the graph, instead of
re-MERGEing the whole snapshot + dropping/recreating Kùzu's Chunk table + rebuilding the vector
index on every ingest.

The LOAD-BEARING guard is the EQUIVALENCE suite: build a graph via a SEQUENCE of incremental
ingests, capture the full graph state (entity nodes + props, relationship edges + props, chunk
nodes + text + embedding vectors, and vector-search ranking for a fixed query), then force a FULL
rebuild and assert the two graphs are IDENTICAL. If incremental ever diverges from a full rebuild
that is a Critical bug and these tests must catch it.

Runs on the embedded stack via the `stack` fixture. It wires a LogStore + GraphStore + Projector with a
deterministic embedder so embeddings/search are reproducible across the incremental build and the
full rebuild.
"""
import os
import tempfile
import shutil
import hashlib

import pytest

from canongraph.topology import load_topology
from canongraph.project import Projector

class SpyEmbedder:
    """Deterministic, fast embedder (content-hash -> vector) so embeddings and vector-search are
    reproducible: the same chunk text always yields the same vector, in the incremental build and
    in the forced full rebuild. Also records the chunks it was asked to embed (unused here, but
    mirrors the projector's embedder contract)."""

    dim = 24

    def __init__(self):
        self.calls = []

    def embed(self, texts):
        texts = list(texts)
        self.calls.append(texts)
        out = []
        for t in texts:
            h = hashlib.sha256(t.encode()).digest()
            out.append([(h[i % len(h)] / 255.0) for i in range(self.dim)])
        return out

    def identity(self):
        return {"provider": "spy", "model": "spy", "version": "1", "dim": self.dim,
                "normalize": False}


@pytest.fixture()
def stack():
    """A wired (Projector, LogStore, GraphStore, embedder) tuple: SQLite log + SqliteGraphStore."""
    t = load_topology("topologies/buyout-pe.yaml")
    kw = dict(resolution=t.resolution_map(),
              entity_types=[e.key for e in t.entities],
              relationships={r.key: (r.from_, r.to) for r in t.relationships})
    emb = SpyEmbedder()
    from canongraph.backends.sqlite_log_store import SqliteLogStore
    from canongraph.backends.sqlite_graph_store import SqliteGraphStore
    d = tempfile.mkdtemp()
    s = SqliteLogStore(f"{d}/log.sqlite", **kw)
    s.init_schema()
    graph = SqliteGraphStore(t, s, f"{d}/chunk_vec.sqlite")
    proj = Projector(s, graph, t, embedder=emb)
    yield proj, s, graph, t
    s.close(); graph.close()
    shutil.rmtree(d, ignore_errors=True)


# ---- event builders (buyout-pe topology) -----------------------------------------------------

def _company(name, **props):
    return {"kind": "entity", "entity_type": "company", "entity_key": name,
            "payload": {"properties": {"name": name, **props}}}


def _deal(codename, **props):
    return {"kind": "entity", "entity_type": "deal", "entity_key": codename,
            "payload": {"properties": {"codename": codename, **props}}}


def _sector(name):
    return {"kind": "entity", "entity_type": "sector", "entity_key": name,
            "payload": {"properties": {"name": name}}}


def _targets(codename, company, **props):
    return {"kind": "relationship", "payload": {
        "rel_key": "targets", "from_type": "deal", "from_key": codename,
        "to_type": "company", "to_key": company, "properties": props}}


def _in_sector(company, sector, **props):
    return {"kind": "relationship", "payload": {
        "rel_key": "in_sector", "from_type": "company", "from_key": company,
        "to_type": "sector", "to_key": sector, "properties": props}}


def _doc(doc_id, text, links=None):
    return {"kind": "document", "payload": {
        "doc_id": doc_id, "text": text, "source": "test",
        "links": links or []}}


def _link(entity_type, entity_key):
    return {"entity_type": entity_type, "entity_key": entity_key}


# ---- drivers ---------------------------------------------------------------------------------

def _ingest(stack, events):
    """One plain ingest, mirroring server.ingest: append -> apply_incremental -> incremental
    project, all under the write lock."""
    proj, s, graph, t = stack
    with s.write_lock():
        s.append_events(events)
        s.apply_incremental()
        proj.project()


def _full_rebuild(stack):
    proj, s, graph, t = stack
    with s.write_lock():
        proj.rebuild_from_log()


def _is_kuzu(graph):
    return type(graph).__name__ == "KuzuGraphStore"      # retired; kept so old branches read clearly


def _is_embedded(graph):
    return type(graph).__name__ == "SqliteGraphStore"


def _count(graph, etype, **where):
    """How many `etype` entities the served graph holds — a declarative query, so it runs on every
    backend (the embedded store has no Cypher)."""
    node = {"node": "n", "type": etype}
    if where:
        node["where"] = where
    return graph.run_named_query({"match": [node], "return": {"n": "count(n)"}})[0]["n"]


def _dump(graph, t):
    """Capture the full SERVED graph state as plain comparable Python: entities (id + properties),
    relationships (endpoints + properties), chunks (id + text + doc + embedding vector) and
    chunk -> entity mentions. Backend-specific read shape, but consistent WITHIN a backend — the
    equivalence check compares a backend against itself (incremental sequence vs full rebuild).

    Embedded (Phase 1): entities/relationships ARE the log store's tables the graph store serves,
    chunks are the sqlite-vec rows, mentions the `mention` table — the same three places `search`,
    `query` and the graph prior read."""
    if _is_embedded(graph):
        log = graph._log
        entities = sorted((e["entity_type"], e["entity_id"], e["properties"])
                          for e in log.current_entities())
        # SERVED edges: a named query joins BOTH endpoints to materialized entity rows, so an edge
        # to a never-materialized slot is invisible to readers — exactly as a Kùzu/Neo4j edge
        # whose endpoint node was absent was never created.
        live = {e[1] for e in entities}
        rels = sorted(((r["rel_key"], r["from_entity_id"], r["to_entity_id"], r["properties"])
                       for r in log.current_relationships()
                       if r["from_entity_id"] in live and r["to_entity_id"] in live), key=repr)
        rag = graph._ensure_rag()
        ids = sorted(rag.stored_chunk_ids()) if rag is not None else []
        meta = rag.chunk_metadata(ids) if ids else {}
        embs = rag.chunk_embeddings(ids) if ids else {}
        chunks = [(i, meta[i]["text"], meta[i]["doc_id"], embs.get(i)) for i in ids]
        mentions = sorted({(r["chunk_id"], r["entity_id"]) for r in log.query(
            "SELECT chunk_id, entity_id FROM mention") if r["entity_id"] in live})
        return {"entities": entities, "relationships": rels, "chunks": chunks,
                "mentions": mentions}
    entities = []
    for e in t.entities:
        q = (f"MATCH (n:{e.label}) RETURN n.entity_id AS id, properties(n) AS props "
             f"ORDER BY n.entity_id")
        for r in graph.run_query(q):
            entities.append((e.label, r["id"], r["props"]))
    rels = []
    for r_ in t.relationships:
        q = (f"MATCH (a)-[r:{r_.rel_type}]->(b) "
             f"RETURN a.entity_id AS f, b.entity_id AS tgt, properties(r) AS props "
             f"ORDER BY f, tgt")
        for r in graph.run_query(q):
            rels.append((r_.rel_type, r["f"], r["tgt"], r["props"]))
    chunks = []
    for r in graph.run_query(
            "MATCH (c:Chunk) RETURN c.chunk_id AS id, c.text AS text, c.doc_id AS doc, "
            "c.embedding AS emb ORDER BY c.chunk_id"):
        emb = list(r["emb"]) if r["emb"] is not None else None
        chunks.append((r["id"], r["text"], r["doc"], emb))
    mentions = []
    for r in graph.run_query(
            "MATCH (c:Chunk)-[:MENTIONS]->(x) "
            "RETURN c.chunk_id AS cid, x.entity_id AS eid ORDER BY cid, eid"):
        mentions.append((r["cid"], r["eid"]))
    mentions.sort()
    return {"entities": entities, "relationships": rels, "chunks": chunks, "mentions": mentions}


def _qvec(emb=None):
    return SpyEmbedder().embed(["cybersecurity growth revenue"])[0]


def _assert_equivalent(stack):
    """THE load-bearing guard: incremental-built graph == full-rebuild graph, including
    vector-search ranking for a fixed query."""
    proj, s, graph, t = stack
    q = _qvec()
    inc = _dump(graph, t)
    inc_search = graph.vector_search(q, k=5)
    _full_rebuild(stack)
    full = _dump(graph, t)
    full_search = graph.vector_search(q, k=5)
    assert inc["entities"] == full["entities"], "entity nodes/props diverged from full rebuild"
    assert inc["relationships"] == full["relationships"], "relationship edges diverged"
    assert inc["chunks"] == full["chunks"], "chunk nodes/text/embeddings diverged"
    assert inc["mentions"] == full["mentions"], "document MENTIONS edges diverged from full rebuild"
    assert inc_search == full_search, "vector-search ranking diverged from full rebuild"


# ---- equivalence scenarios -------------------------------------------------------------------

def test_entity_only_batches_equivalent(stack):
    _ingest(stack, [_company("Aegis Cloud", hq="Boston"), _deal("Aurora")])
    _ingest(stack, [_company("Borealis"), _sector("Cybersecurity SaaS")])
    _assert_equivalent(stack)


def test_relationship_batches_equivalent(stack):
    _ingest(stack, [_company("Aegis Cloud"), _deal("Aurora"), _sector("Cybersecurity SaaS")])
    _ingest(stack, [_targets("Aurora", "Aegis Cloud", lead=True)])
    _ingest(stack, [_in_sector("Aegis Cloud", "Cybersecurity SaaS")])
    _assert_equivalent(stack)


def test_document_batches_equivalent(stack):
    _ingest(stack, [_company("Aegis Cloud")])
    _ingest(stack, [_doc("d1", "Aegis Cloud grows fast in cybersecurity.",
                         [_link("company", "Aegis Cloud")])])
    _ingest(stack, [_doc("d2", "A second document about revenue and margins.")])
    _assert_equivalent(stack)


def test_mixed_batch_equivalent(stack):
    _ingest(stack, [_company("Aegis Cloud", hq="Boston"), _deal("Aurora"),
                    _sector("Cybersecurity SaaS"),
                    _targets("Aurora", "Aegis Cloud"),
                    _in_sector("Aegis Cloud", "Cybersecurity SaaS"),
                    _doc("d1", "Aegis Cloud is a cybersecurity company.",
                         [_link("company", "Aegis Cloud")])])
    _ingest(stack, [_company("Borealis"), _deal("Boreal"), _targets("Boreal", "Borealis"),
                    _doc("d2", "Borealis revenue is climbing.",
                         [_link("company", "Borealis")])])
    _assert_equivalent(stack)


def test_document_whose_entity_is_created_in_same_batch_equivalent(stack):
    # The doc links a company created in the SAME batch — the MENTIONS edge must resolve to the
    # brand-new entity id, identically under incremental and full rebuild.
    _ingest(stack, [_company("Aegis Cloud"),
                    _doc("d1", "Aegis Cloud is new here.", [_link("company", "Aegis Cloud")])])
    _assert_equivalent(stack)


def test_update_existing_entity_across_batches_equivalent(stack):
    _ingest(stack, [_company("Aegis Cloud", hq="Boston")])
    _ingest(stack, [_company("Aegis Cloud", hq="Austin")])   # property update folds onto the node
    _ingest(stack, [_company("Aegis Cloud")])                 # no-op-ish re-ingest
    _assert_equivalent(stack)


def test_update_existing_document_across_batches_equivalent(stack):
    _ingest(stack, [_company("Aegis Cloud")])
    _ingest(stack, [_doc("d1", "Original text about Aegis.", [_link("company", "Aegis Cloud")])])
    _ingest(stack, [_doc("d1", "Updated text about Aegis Cloud and cybersecurity revenue.",
                         [_link("company", "Aegis Cloud")])])
    _assert_equivalent(stack)


def test_merge_midstream_then_resume_equivalent(stack):
    """The critical scenario: a MERGE in the middle triggers a FULL re-projection + watermark reset
    (mirroring server.merge: append marker, then rebuild_from_log), then MORE incremental ingests
    reference the merged-away key and must still match a full rebuild."""
    proj, s, graph, t = stack
    _ingest(stack, [_company("Aegis Cloud", hq="Boston"), _company("Aegis", hq="Boston"),
                    _deal("Aurora"), _targets("Aurora", "Aegis")])
    # Middle: merge the duplicate (loser "Aegis") into "Aegis Cloud" — server.merge does this via
    # append(merge) + full rebuild_from_log (which resets last_projected_event_id to head).
    with s.write_lock():
        s.append_events([{"kind": "merge", "actor": "t", "payload": {
            "entity_type": "company", "winner_key": "Aegis Cloud", "loser_key": "Aegis",
            "actor": "t"}}])
        proj.rebuild_from_log()
    # Resume: incremental ingests that reference the merged-away loser key + a doc linking it.
    _ingest(stack, [_company("Aegis", hq="Austin")])                     # -> winner
    _ingest(stack, [_deal("Boreal"), _targets("Boreal", "Aegis")])       # endpoint -> winner
    _ingest(stack, [_doc("d1", "About Aegis and its growth.",
                         [_link("company", "Aegis")])])                   # link -> winner key
    _assert_equivalent(stack)


def test_alias_midstream_then_resume_equivalent(stack):
    proj, s, graph, t = stack
    _ingest(stack, [_company("International Business Machines", hq="Armonk")])
    with s.write_lock():
        s.append_events([{"kind": "alias", "actor": "t", "payload": {
            "entity_type": "company", "canonical_key": "International Business Machines",
            "alias_key": "IBM", "actor": "t"}}])
        proj.rebuild_from_log()
    _ingest(stack, [_company("IBM", hq="Armonk")])   # -> canonical
    _ingest(stack, [_doc("d1", "IBM revenue.", [_link("company", "IBM")])])
    _assert_equivalent(stack)


def test_redact_midstream_then_resume_equivalent(stack):
    """A REDACT in the middle removes a document + triggers a full re-projection (mirroring
    server._redact_document: redact_document then rebuild_from_log), then resume incrementally."""
    proj, s, graph, t = stack
    _ingest(stack, [_company("Aegis Cloud")])
    _ingest(stack, [_doc("secret", "Confidential deal terms.", [_link("company", "Aegis Cloud")]),
                    _doc("keep", "Public info about Aegis Cloud.")])
    with s.write_lock():
        s.redact_document("secret", actor="t")
        proj.rebuild_from_log()
    _ingest(stack, [_company("Borealis")])
    _ingest(stack, [_doc("d3", "Borealis update.", [_link("company", "Borealis")])])
    # The redacted doc's chunks are gone from the graph.
    assert not any(c[2] == "secret" for c in _dump(graph, t)["chunks"])
    _assert_equivalent(stack)


# ---- deferred endpoint: reference-before-entity (the critical bug) ---------------------------

def test_relationship_before_endpoint_entity_equivalent(stack):
    """TARGETS-before-endpoint: Batch A appends a relationship whose `to` company has NO entity
    event yet (endpoint minted as an identifier slot only, no node -> edge silently dropped);
    Batch B gives that company its first entity event. The relationship event is now BEHIND the
    graph watermark, so incremental must pull it back in when the node materializes — else the
    TARGETS edge is permanently missing vs a full rebuild."""
    _ingest(stack, [_deal("Aurora"), _targets("Aurora", "Aegis Cloud", lead=True)])
    _ingest(stack, [_company("Aegis Cloud", hq="Boston")])
    _assert_equivalent(stack)


def test_document_link_before_endpoint_entity_equivalent(stack):
    """MENTIONS-before-endpoint: Batch A ingests a document linking a company that has NO entity
    event yet (MENTIONS silently dropped — no node to MATCH); Batch B creates that company. The
    document is behind the watermark, so incremental must re-project it so the MENTIONS appears."""
    _ingest(stack, [_doc("d1", "Aegis Cloud grows fast in cybersecurity revenue.",
                         [_link("company", "Aegis Cloud")])])
    _ingest(stack, [_company("Aegis Cloud")])
    _assert_equivalent(stack)


def test_mixed_some_endpoints_deferred_equivalent(stack):
    """Mixed: in ONE batch some endpoints exist and some don't — an edge/link to the present
    company projects immediately; the edge/link to the not-yet-created company is deferred. When
    the deferred company arrives in a later batch, ONLY its deferred references must be pulled in
    (the already-present ones stay put), matching a full rebuild exactly."""
    _ingest(stack, [_deal("Aurora"), _company("Aegis Cloud"),
                    _targets("Aurora", "Aegis Cloud"),       # both endpoints present -> projects
                    _targets("Aurora", "Borealis"),          # `to` endpoint deferred -> dropped
                    _doc("d1", "Aegis Cloud and Borealis both grow in cybersecurity.",
                         [_link("company", "Aegis Cloud"),   # present -> MENTIONS projects
                          _link("company", "Borealis")])])   # deferred -> MENTIONS dropped
    _ingest(stack, [_company("Borealis")])                   # deferred endpoint now materializes
    _assert_equivalent(stack)


def test_endpoint_never_materialized_no_edge_either_path(stack):
    """The other half of the invariant: an endpoint that NEVER gets an entity event stays a bare
    `entity_identifier` slot with no node, so NEITHER incremental NOR full rebuild can create its
    edge/MENTIONS. Equivalence must hold (both empty) — the fix must not conjure a phantom edge."""
    proj, s, graph, t = stack
    _ingest(stack, [_deal("Aurora"), _targets("Aurora", "Ghost Co"),
                    _doc("d1", "Ghost Co is only ever mentioned, never created.",
                         [_link("company", "Ghost Co")])])
    _assert_equivalent(stack)
    dump = _dump(graph, t)
    assert dump["relationships"] == [], "no edge may exist for a never-materialized endpoint"
    assert dump["mentions"] == [], "no MENTIONS may exist for a never-materialized endpoint"


# ---- defensive fallback ----------------------------------------------------------------------

def test_marker_in_incremental_window_falls_back_to_full_reprojection(stack):
    """DEFENSIVE FALLBACK: if a marker (merge) somehow reaches the INCREMENTAL project() path
    (rather than the rebuild command), project() must detect it and fall back to a FULL
    re-projection (graph.rebuild), folding the loser away — never applying it as an incremental
    upsert. Verified by spying on graph.rebuild AND by state equivalence to a full rebuild."""
    proj, s, graph, t = stack
    _ingest(stack, [_company("Aegis Cloud"), _company("Aegis")])
    # Append a merge marker but drive the INCREMENTAL path (project), not rebuild_from_log.
    with s.write_lock():
        s.append_events([{"kind": "merge", "actor": "t", "payload": {
            "entity_type": "company", "winner_key": "Aegis Cloud", "loser_key": "Aegis",
            "actor": "t"}}])
        s.apply_incremental()   # materialization also falls back to full replay on the marker
        calls = {"rebuild": 0}
        orig = graph.rebuild
        def spy(snap):
            calls["rebuild"] += 1
            return orig(snap)
        graph.rebuild = spy
        proj.project()
        graph.rebuild = orig
    assert calls["rebuild"] == 1, "incremental project must fall back to a full graph rebuild"
    # Loser folded away: exactly one Company node remains.
    assert _count(graph, "company") == 1
    _assert_equivalent(stack)


# ---- perf sanity: O(batch), not O(history) ---------------------------------------------------

def test_entity_only_ingest_skips_chunk_table_and_vector_index(stack):
    """Perf guard (call-count, not wall-clock): once documents exist, an entity/relationship-only
    ingest must NOT rewrite the chunk subgraph — _write_documents (which on Kùzu drops/recreates
    the Chunk table + rebuilds the vector index) is called ZERO times. That removes the dominant
    per-ingest cost from the common case."""
    proj, s, graph, t = stack
    # Establish chunks + a vector index.
    _ingest(stack, [_company("Aegis Cloud"),
                    _doc("d1", "Aegis Cloud cybersecurity.", [_link("company", "Aegis Cloud")])])
    assert graph.vector_search(_qvec(), k=5)   # index exists / searchable

    calls = {"n": 0}
    orig = graph._write_documents
    def spy(*a, **k):
        calls["n"] += 1
        return orig(*a, **k)
    graph._write_documents = spy
    # Kùzu-only: also prove the vector index is never rebuilt (belt-and-suspenders).
    idx_calls = {"n": 0}
    if _is_kuzu(graph):
        conn_orig = graph._conn.execute
        def conn_spy(q, *a, **k):
            if "CREATE_VECTOR_INDEX" in q:
                idx_calls["n"] += 1
            return conn_orig(q, *a, **k)
        graph._conn.execute = conn_spy

    _ingest(stack, [_company("Borealis"), _deal("Aurora"), _targets("Aurora", "Borealis")])

    graph._write_documents = orig
    if _is_kuzu(graph):
        graph._conn.execute = conn_orig
    assert calls["n"] == 0, "entity/relationship-only ingest must not touch the chunk subgraph"
    assert idx_calls["n"] == 0, "entity/relationship-only ingest must not rebuild the vector index"
    # Correctness preserved: the earlier document is still projected and searchable.
    assert graph.vector_search(_qvec(), k=5)
    assert _count(graph, "company", name="Borealis") == 1


def test_document_ingest_touches_chunk_subgraph(stack):
    """Complement to the perf guard: an ingest that DOES change a document rewrites the chunk
    subgraph (so the new chunks/vectors become searchable) — _write_documents is called."""
    proj, s, graph, t = stack
    _ingest(stack, [_company("Aegis Cloud")])
    calls = {"n": 0}
    orig = graph._write_documents
    def spy(*a, **k):
        calls["n"] += 1
        return orig(*a, **k)
    graph._write_documents = spy
    _ingest(stack, [_doc("d1", "Aegis Cloud cybersecurity revenue.",
                         [_link("company", "Aegis Cloud")])])
    graph._write_documents = orig
    assert calls["n"] == 1, "a document ingest must rewrite the chunk subgraph"


def test_property_update_of_document_linked_entity_skips_chunk_rebuild(stack):
    """Perf tightening (deferred-reference fix): updating an ALREADY-materialized, document-linked
    entity must NOT re-run the chunk/index rebuild. The deferred-DOCUMENT sweep exists to give a
    doc its MENTIONS once a referenced entity's node is FIRST created (out-of-order ingest); but an
    entity that already HAS a node already had that MENTIONS established, so re-projecting the whole
    document set for it is pure waste — and on Kùzu it drops/recreates the Chunk table + rebuilds
    the vector index (the O(all-documents) cost #9 removed). Ingest doc + entity X (node + chunks +
    index built once), then a PROPERTY UPDATE for X, and assert _write_documents / CREATE_VECTOR_INDEX
    fire ZERO times for that update while X's document + MENTIONS stay intact and searchable."""
    proj, s, graph, t = stack
    # Establish X's node + a document linking X (chunks + vector index built once).
    _ingest(stack, [_company("Aegis Cloud"),
                    _doc("d1", "Aegis Cloud cybersecurity.", [_link("company", "Aegis Cloud")])])
    assert graph.vector_search(_qvec(), k=5)   # index exists / searchable
    before = _dump(graph, t)
    assert before["mentions"], "sanity: X's MENTIONS was established when its node first materialized"

    calls = {"n": 0}
    orig = graph._write_documents
    def spy(*a, **k):
        calls["n"] += 1
        return orig(*a, **k)
    graph._write_documents = spy
    idx_calls = {"n": 0}
    if _is_kuzu(graph):
        conn_orig = graph._conn.execute
        def conn_spy(q, *a, **k):
            if "CREATE_VECTOR_INDEX" in q:
                idx_calls["n"] += 1
            return conn_orig(q, *a, **k)
        graph._conn.execute = conn_spy

    # PROPERTY UPDATE for the already-materialized, document-linked entity X.
    _ingest(stack, [_company("Aegis Cloud", hq="Austin")])

    graph._write_documents = orig
    if _is_kuzu(graph):
        graph._conn.execute = conn_orig
    assert calls["n"] == 0, ("updating an already-materialized doc-linked entity must not "
                             "re-project the document set")
    assert idx_calls["n"] == 0, "such an update must not rebuild the vector index"
    # Correctness preserved: X's document, its MENTIONS, and search all survive the update.
    assert graph.vector_search(_qvec(), k=5)
    after = _dump(graph, t)
    assert after["chunks"] == before["chunks"], "chunk subgraph must be untouched by the update"
    assert after["mentions"] == before["mentions"], "MENTIONS must survive the property update"
    # Co-verify correctness: the incrementally-built graph still equals a full rebuild.
    _assert_equivalent(stack)
