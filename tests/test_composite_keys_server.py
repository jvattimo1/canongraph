"""Composite-identity ergonomics at the SERVER boundary (components P0).

A composite-keyed entity (resolution_keys like [capability, project]) must be referenced by a
DICT of its identity properties everywhere. Two places broke that contract before this phase:

1. describe_entity's document listing compared str(link_entity_key) against name/natural_key —
   a dict entity_key stringifies as "{'capability': ...}" and never matches, so a
   composite-keyed entity listed ZERO linked documents (breaking pull-in).
2. The retract tool typed key/from_key/to_key as `str`, so the MCP schema rejected the dict
   form the store layer already handles (blocking audit/trim of composite-keyed entities).

Runs on the EMBEDDED backend with a component-shaped topology (capability + implementation
keyed [capability, project]) — the exact shape the component-library feature uses."""
import asyncio
import json
import shutil
import tempfile
from pathlib import Path

import pytest

import canongraph.server as S

_TOPOLOGY = """\
vertical: comptest
entities:
  - key: project
    label: Project
    properties: [name]
    resolution_keys: [name]
  - key: capability
    label: Capability
    properties: [name, summary]
    resolution_keys: [name]
  - key: implementation
    label: Implementation
    properties: [name, capability, project, stack]
    resolution_keys: [capability, project]
relationships:
  - key: implements
    from: implementation
    to: capability
    rel_type: IMPLEMENTS
  - key: built_in
    from: implementation
    to: project
    rel_type: BUILT_IN
queries: []
"""

_IMPL_KEY = {"capability": "Hybrid search", "project": "Aspen"}


@pytest.fixture()
def component_backend(monkeypatch):
    """Isolated embedded backend wired with the component-shaped topology above."""
    d = tempfile.mkdtemp()
    topo = Path(d) / "topology.yaml"
    topo.write_text(_TOPOLOGY)
    monkeypatch.setenv("CG_BACKEND", "embedded")
    monkeypatch.setenv("CG_DATA_DIR", d)
    monkeypatch.setenv("CG_TOPOLOGY", str(topo))
    S._reset_backend()
    yield
    try:
        log, graph = S._backend()
        log.close()
        graph.close()
    except Exception:
        pass
    S._reset_backend()
    shutil.rmtree(d, ignore_errors=True)


def _seed_component():
    S.ingest([
        {"kind": "entity", "entity_type": "project", "entity_key": "Aspen",
         "payload": {"properties": {"name": "Aspen"}}},
        {"kind": "entity", "entity_type": "capability", "entity_key": "Hybrid search",
         "payload": {"properties": {"name": "Hybrid search",
                                    "summary": "keyword + vector search fused"}}},
        {"kind": "entity", "entity_type": "implementation",
         "payload": {"properties": {"name": "Hybrid search — Aspen",
                                    "capability": "Hybrid search", "project": "Aspen",
                                    "stack": "python"}}},
        {"kind": "relationship",
         "payload": {"rel_key": "implements", "from_type": "implementation",
                     "from_key": _IMPL_KEY, "to_type": "capability",
                     "to_key": "Hybrid search"}},
    ])


def test_describe_entity_lists_documents_linked_by_dict_key(component_backend):
    """A card linked to the composite-keyed implementation (dict entity_key) must appear in
    describe_entity(implementation)['documents'] — this is pull-in's manifest read."""
    _seed_component()
    S.ingest_document(
        "component-card--hybrid-search--aspen",
        "CAPABILITY CARD: Hybrid search — Aspen implementation. Fuses FTS and vector ranks.",
        source="componentize: aspen",
        links=[{"entity_type": "implementation", "entity_key": dict(_IMPL_KEY)}])
    hit = S.resolve("", "implementation", properties=dict(_IMPL_KEY))
    assert hit["is_new"] is False
    desc = S.describe_entity(hit["entity_id"])
    assert desc["found"] is True
    doc_ids = [d["doc_id"] for d in desc["documents"]]
    assert "component-card--hybrid-search--aspen" in doc_ids


def test_describe_entity_string_links_still_match(component_backend):
    """Regression guard: plain string entity_key links (the existing contract for single-key
    types) must keep matching exactly as before."""
    _seed_component()
    S.ingest_document(
        "cap-doc", "Hybrid search blends keyword and vector retrieval.",
        links=[{"entity_type": "capability", "entity_key": "Hybrid search"}])
    desc = S.describe_entity("Hybrid search")
    assert [d["doc_id"] for d in desc["documents"]] == ["cap-doc"]


def test_retract_tool_schema_accepts_dict_keys():
    """The MCP tool boundary must accept the dict key form for composite-identity types: the
    schema for key/from_key/to_key allows an object, not just a string."""
    tools = {t.name: t for t in asyncio.run(S.mcp.list_tools())}
    props = tools["retract"].inputSchema["properties"]
    for param in ("key", "from_key", "to_key"):
        assert "object" in json.dumps(props[param]), (
            f"retract param {param!r} must accept a dict of resolution keys "
            f"(composite-identity types cannot be referenced by a bare string)")


def test_retract_entity_with_dict_key_removes_the_implementation(component_backend):
    _seed_component()
    out = S.retract(target="entity", entity_type="implementation", key=dict(_IMPL_KEY))
    assert "error" not in out
    assert out["removed"] >= 1
    hit = S.resolve("", "implementation", properties=dict(_IMPL_KEY))
    assert hit["is_new"] is True


def test_retract_relationship_with_dict_endpoint_key(component_backend):
    _seed_component()
    out = S.retract(target="relationship", rel_key="implements",
                    from_key=dict(_IMPL_KEY), to_key="Hybrid search")
    assert "error" not in out
    assert out["removed"] >= 1
    # Both endpoint entities survive a relationship retraction.
    assert S.resolve("", "implementation", properties=dict(_IMPL_KEY))["is_new"] is False
    assert S.resolve("Hybrid search", "capability")["is_new"] is False
