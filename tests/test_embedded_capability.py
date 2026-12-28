"""Embedded-backend capability checks at topology load.

The Kùzu-specific guards that used to live here (a persisted schema fingerprint refusing a store
built under another topology, an embedding-dimension refusal, the legacy-table refusal) protected
Kùzu's PHYSICAL tables. The embedded graph is now the log store's own relational projection
(Phase 1): entity properties are JSON, so a topology change never leaves an incompatible physical
schema behind — replay under the new topology re-derives it — and the embedder's dimension is
guarded per profile (server._reconcile_embedder) with the vector store re-created on a change.
What remains meaningful is load-time validation of the named queries.
"""
from canongraph.query_dsl import QuerySpecError, parse, query_spec
from canongraph.topology import load_topology, validate_queries_for_columns

import pytest


def test_rejects_legacy_cypher_query_referencing_undeclared_property():
    t = load_topology("topologies/buyout-pe.yaml")
    cols = {e.label: set(["entity_id"] + list(e.properties)) for e in t.entities}
    issues = validate_queries_for_columns([("bad", "MATCH (c:Company) RETURN c.undeclared_prop")], cols)
    assert issues and "undeclared_prop" in issues[0]


def test_declared_queries_pass():
    t = load_topology("topologies/buyout-pe.yaml")
    for q in t.queries:
        parse(query_spec(q), t)          # raises on an undeclared column / type / rel


def test_declarative_query_referencing_undeclared_property_is_refused():
    t = load_topology("topologies/buyout-pe.yaml")
    with pytest.raises(QuerySpecError, match="undeclared_prop"):
        parse({"match": [{"node": "c", "type": "company"}],
               "return": {"x": "c.undeclared_prop"}}, t)
