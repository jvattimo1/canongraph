"""Task 3a-i — the `synonyms` vocabulary on the topology model.

EntityDef.synonyms maps a canonical DECLARED property to the alternate keys an LLM may
plausibly write; RelationshipDef.synonyms lists alternate rel_keys. Both are append-time
WRITE POLICY, not projection shape — so they validate strictly at load / `doctor` time and
are EXCLUDED from `schema_fingerprint` (adding one must never invalidate an on-disk graph).
"""
import pytest

from canongraph.topology import (
    EntityDef, RelationshipDef, Topology, schema_fingerprint, validate_topology)


def _topo(**overrides) -> Topology:
    """A minimal valid topology; overrides replace top-level Topology fields."""
    base = dict(
        vertical="t",
        entities=[
            EntityDef(key="person", label="Person", properties=["name", "role", "email"]),
            EntityDef(key="company", label="Company", properties=["name", "sector"]),
        ],
        relationships=[
            RelationshipDef(key="works_at", **{"from": "person"}, to="company",
                            rel_type="WORKS_AT"),
            RelationshipDef(key="knows", **{"from": "person"}, to="person", rel_type="KNOWS"),
        ],
    )
    base.update(overrides)
    return Topology(**base)


# ── model + maps ─────────────────────────────────────────────────────────────────────────


def test_synonyms_default_empty_and_maps_empty():
    t = _topo()
    assert t.entities[0].synonyms == {}
    assert t.relationships[0].synonyms == []
    assert t.property_synonym_map() == {}
    assert t.rel_synonym_map() == {}


def test_property_synonym_map_inverts_per_type():
    t = _topo()
    t.entities[0].synonyms = {"role": ["title", "position", "job_title"]}
    assert t.property_synonym_map() == {
        "person": {"title": "role", "position": "role", "job_title": "role"}}
    assert validate_topology(t) == []


def test_rel_synonym_map_inverts():
    t = _topo()
    t.relationships[0].synonyms = ["employed_by", "member_of_company"]
    assert t.rel_synonym_map() == {"employed_by": "works_at",
                                   "member_of_company": "works_at"}
    assert validate_topology(t) == []


def test_entity_and_rel_property_maps():
    t = _topo()
    t.relationships[0].properties = ["since"]
    assert t.entity_property_map()["person"] == frozenset({"name", "role", "email"})
    assert t.entity_property_map()["company"] == frozenset({"name", "sector"})
    assert t.rel_property_map()["works_at"] == frozenset({"since"})
    assert t.rel_property_map()["knows"] == frozenset()


def test_yaml_shape_parses(tmp_path):
    from canongraph.topology import load_topology
    p = tmp_path / "t.yaml"
    p.write_text("""\
vertical: t
entities:
  - key: person
    label: Person
    properties: [name, role]
    synonyms:
      role: [title, position]
relationships:
  - key: works_at
    from: person
    to: person
    rel_type: WORKS_AT
    synonyms: [employed_by]
""")
    t = load_topology(str(p))
    assert t.property_synonym_map() == {"person": {"title": "role", "position": "role"}}
    assert t.rel_synonym_map() == {"employed_by": "works_at"}


# ── validation ───────────────────────────────────────────────────────────────────────────


def test_canonical_must_be_declared():
    t = _topo()
    t.entities[0].synonyms = {"salary": ["compensation"]}
    assert any("canonical 'salary'" in i for i in validate_topology(t))


def test_synonym_may_target_a_resolution_key():
    """A synonym for an identity property is legitimate — canonicalization runs BEFORE
    derive_key, so {full_name: ...} can satisfy resolution_keys [name]."""
    t = _topo()
    t.entities[0].synonyms = {"name": ["full_name"]}
    assert validate_topology(t) == []


def test_synonym_colliding_with_declared_property_rejected():
    t = _topo()
    t.entities[0].synonyms = {"role": ["email"]}   # email is a real property of person
    assert any("cannot be both real and an alias" in i for i in validate_topology(t))


def test_synonym_mapping_to_two_canonicals_rejected():
    t = _topo()
    t.entities[0].synonyms = {"role": ["title"], "email": ["title"]}
    assert any("maps to both" in i for i in validate_topology(t))


def test_synonym_snake_case_enforced():
    t = _topo()
    t.entities[0].synonyms = {"role": ["Job Title"]}
    assert any("must be snake_case" in i for i in validate_topology(t))


def test_self_mapping_synonym_rejected():
    t = _topo()
    t.entities[0].synonyms = {"role": ["role"]}
    issues = validate_topology(t)
    assert issues  # 'role' is a declared property, so it can't also be an alias


def test_rel_synonym_colliding_with_declared_rel_key_rejected():
    t = _topo()
    t.relationships[0].synonyms = ["knows"]        # knows is a declared relationship
    assert any("itself a declared relationship key" in i for i in validate_topology(t))


def test_rel_synonym_claimed_twice_rejected():
    t = _topo()
    t.relationships[0].synonyms = ["linked_to"]
    t.relationships[1].synonyms = ["linked_to"]
    assert any("claimed by both" in i for i in validate_topology(t))


def test_rel_synonym_snake_case_enforced():
    t = _topo()
    t.relationships[0].synonyms = ["EmployedBy"]
    assert any("must be snake_case" in i for i in validate_topology(t))


# ── schema_fingerprint exclusion (the load-bearing decision) ─────────────────────────────


def test_fingerprint_unchanged_when_synonyms_added():
    """Synonyms are consumed ONLY at append time: they change how NO stored event materializes
    or projects, so declaring one must never invalidate an on-disk graph (no rebuild)."""
    plain = _topo()
    withsyn = _topo()
    withsyn.entities[0].synonyms = {"role": ["title", "position"]}
    withsyn.relationships[0].synonyms = ["employed_by"]
    assert schema_fingerprint(plain) == schema_fingerprint(withsyn)
