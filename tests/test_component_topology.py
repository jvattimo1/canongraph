"""Component-library topology (components P1): capability + implementation in the DEFAULT
topology.

The model: a `capability` is the reusable idea ("Hybrid search"), one node across all codebases;
an `implementation` is one project's version of it, keyed compositely [capability, project] and
linked via IMPLEMENTS (with confidence/similarity/lumped evidence properties), BUILT_IN, and
REUSED_IN. "Two versions of one capability" is one Capability node + N Implementation nodes —
never merge (merge deletes the loser's properties).

The execution test is load-bearing: static validation (check_read_shape /
validate_queries_for_columns) does not prove the named queries actually RUN on Kùzu's Cypher
dialect — only executing them on a seeded embedded backend does."""
import shutil
import tempfile

import pytest

import canongraph.server as S


def test_default_topology_declares_component_types():
    from canongraph.topology import load_topology
    t = load_topology("canongraph/default_topology.yaml")
    ents = {e.key: e for e in t.entities}
    assert "capability" in ents and "implementation" in ents
    assert ents["capability"].resolution_keys == ["name"]
    # Composite identity: ONE implementation per capability per project; re-componentizing a
    # project upserts instead of duplicating.
    assert ents["implementation"].resolution_keys == ["capability", "project"]
    # capability/project must ALSO be declared properties so they become typed graph columns
    # the named queries can read (i.project) — resolution_keys alone don't create columns.
    for p in ("capability", "project"):
        assert p in ents["implementation"].properties

    rels = {r.key: r for r in t.relationships}
    assert rels["implements"].from_ == "implementation"
    assert rels["implements"].to == "capability"
    # Durable lump evidence (auto-link, report after — and AUDIT later): every automatic
    # "same capability" link records its judgment on the edge itself.
    for p in ("confidence", "similarity", "lumped"):
        assert p in (rels["implements"].properties or [])
    assert (rels["implements"].property_types or {}).get("lumped") == "BOOL"
    assert rels["built_in"].from_ == "implementation" and rels["built_in"].to == "project"
    assert rels["reused_in"].from_ == "implementation" and rels["reused_in"].to == "project"

    query_ids = {q.id for q in t.queries}
    assert {"implementations_of_capability", "capabilities_in_project",
            "capability_catalog"} <= query_ids


def test_component_additions_are_additive_over_previous_default():
    """A pre-component default profile reaches the new schema via `canongraph extend` — which
    refuses anything non-additive. Simulate the OLD default (component types stripped) and
    assert the new default is a pure superset."""
    import yaml
    from canongraph.migrate import additive_diff
    from canongraph.topology import load_topology, Topology

    new = load_topology("canongraph/default_topology.yaml")
    with open("canongraph/default_topology.yaml") as f:
        raw = yaml.safe_load(f)
    raw["entities"] = [e for e in raw["entities"]
                       if e["key"] not in ("capability", "implementation")]
    raw["relationships"] = [r for r in raw["relationships"]
                            if r["key"] not in ("implements", "built_in", "reused_in")]
    raw["queries"] = [q for q in raw["queries"]
                      if q["id"] not in ("implementations_of_capability",
                                         "capabilities_in_project", "capability_catalog")]
    old = Topology(**raw)
    assert additive_diff(old, new) == []


@pytest.fixture()
def default_backend(monkeypatch):
    """Isolated embedded backend on the DEFAULT (personal) topology."""
    d = tempfile.mkdtemp()
    monkeypatch.setenv("CG_BACKEND", "embedded")
    monkeypatch.setenv("CG_DATA_DIR", d)
    monkeypatch.setenv("CG_TOPOLOGY", "canongraph/default_topology.yaml")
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


def _impl_key(cap, proj):
    return {"capability": cap, "project": proj}


def _seed_two_projects_one_capability():
    """Aspen and Basecamp both implement Hybrid search; Aspen also has a Genie connection."""
    S.ingest([
        {"kind": "entity", "entity_type": "project", "entity_key": "Aspen",
         "payload": {"properties": {"name": "Aspen"}}},
        {"kind": "entity", "entity_type": "project", "entity_key": "Basecamp",
         "payload": {"properties": {"name": "Basecamp"}}},
        {"kind": "entity", "entity_type": "capability", "entity_key": "Hybrid search",
         "payload": {"properties": {"name": "Hybrid search", "kind": "feature",
                                    "summary": "keyword + vector retrieval, rank-fused"}}},
        {"kind": "entity", "entity_type": "capability", "entity_key": "Genie connection",
         "payload": {"properties": {"name": "Genie connection", "kind": "integration_pattern",
                                    "summary": "Databricks Genie API wiring"}}},
        {"kind": "entity", "entity_type": "implementation",
         "payload": {"properties": {"name": "Hybrid search — Aspen",
                                    "capability": "Hybrid search", "project": "Aspen",
                                    "language": "python", "stack": "fastapi",
                                    "status": "active", "captured_at": "2026-07-01"}}},
        {"kind": "entity", "entity_type": "implementation",
         "payload": {"properties": {"name": "Hybrid search — Basecamp",
                                    "capability": "Hybrid search", "project": "Basecamp",
                                    "language": "typescript", "stack": "nextjs",
                                    "status": "active", "captured_at": "2026-07-10"}}},
        {"kind": "entity", "entity_type": "implementation",
         "payload": {"properties": {"name": "Genie connection — Aspen",
                                    "capability": "Genie connection", "project": "Aspen",
                                    "language": "python", "stack": "fastapi",
                                    "status": "active", "captured_at": "2026-07-01"}}},
        {"kind": "relationship",
         "payload": {"rel_key": "implements", "from_type": "implementation",
                     "from_key": _impl_key("Hybrid search", "Aspen"),
                     "to_type": "capability", "to_key": "Hybrid search",
                     "properties": {"confidence": 0.95, "lumped": False}}},
        {"kind": "relationship",
         "payload": {"rel_key": "implements", "from_type": "implementation",
                     "from_key": _impl_key("Hybrid search", "Basecamp"),
                     "to_type": "capability", "to_key": "Hybrid search",
                     "properties": {"confidence": 0.9, "similarity": 0.82, "lumped": True}}},
        {"kind": "relationship",
         "payload": {"rel_key": "implements", "from_type": "implementation",
                     "from_key": _impl_key("Genie connection", "Aspen"),
                     "to_type": "capability", "to_key": "Genie connection",
                     "properties": {"confidence": 0.9, "lumped": False}}},
        {"kind": "relationship",
         "payload": {"rel_key": "built_in", "from_type": "implementation",
                     "from_key": _impl_key("Hybrid search", "Aspen"),
                     "to_type": "project", "to_key": "Aspen"}},
        {"kind": "relationship",
         "payload": {"rel_key": "built_in", "from_type": "implementation",
                     "from_key": _impl_key("Hybrid search", "Basecamp"),
                     "to_type": "project", "to_key": "Basecamp"}},
        {"kind": "relationship",
         "payload": {"rel_key": "built_in", "from_type": "implementation",
                     "from_key": _impl_key("Genie connection", "Aspen"),
                     "to_type": "project", "to_key": "Aspen"}},
    ])


def test_component_queries_execute_on_the_embedded_backend(default_backend):
    """Seed via real ingest, run all three named queries on the embedded backend, and check the
    rows — pins that the declarative queries compile and execute on the actual store."""
    _seed_two_projects_one_capability()

    r = S.query("implementations_of_capability", {"name": "Hybrid search"})
    rows = r["rows"]
    assert [row["project"] for row in rows] == ["Aspen", "Basecamp"]
    assert rows[0]["implementation"] == "Hybrid search — Aspen"
    assert rows[1]["language"] == "typescript"

    r = S.query("capabilities_in_project", {"name": "Aspen"})
    caps = {row["capability"] for row in r["rows"]}
    assert caps == {"Hybrid search", "Genie connection"}

    r = S.query("capability_catalog")
    catalog = {row["capability"]: row["implementations"] for row in r["rows"]}
    assert catalog == {"Hybrid search": 2, "Genie connection": 1}


def test_reused_in_edge_records_reuse(default_backend):
    """The reuse skill's ask-first record: implementation -> project it was pulled into. This is
    the never-reused signal component-audit reads."""
    _seed_two_projects_one_capability()
    S.ingest([
        {"kind": "entity", "entity_type": "project", "entity_key": "Cedar",
         "payload": {"properties": {"name": "Cedar"}}},
        {"kind": "relationship",
         "payload": {"rel_key": "reused_in", "from_type": "implementation",
                     "from_key": _impl_key("Hybrid search", "Aspen"),
                     "to_type": "project", "to_key": "Cedar",
                     "properties": {"reused_at": "2026-07-23",
                                    "notes": "adapted for Cedar's Express stack"}}},
    ])
    hit = S.resolve("", "implementation", properties=_impl_key("Hybrid search", "Aspen"))
    desc = S.describe_entity(hit["entity_id"])
    reuse = [n for n in desc["neighbors"] if n["rel_key"] == "reused_in"]
    assert len(reuse) == 1 and reuse[0]["name"] == "Cedar"
