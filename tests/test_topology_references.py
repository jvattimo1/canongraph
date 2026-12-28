"""Task 2 — the `references` field on the topology model.

EntityDef.references declares that a property's VALUE is a shared concept that becomes its own
node + edge at ingest, instead of a dead string property. Like `synonyms` it is append-time
WRITE POLICY, not projection shape — it validates strictly at load / `doctor` time and is
EXCLUDED from `schema_fingerprint` (the concept node/edge tables come from the `to` entity def
and `rel` relationship def, which are already fingerprinted).
"""
import pytest

from canongraph.topology import (
    EntityDef, ReferenceDef, RelationshipDef, Topology, schema_fingerprint, validate_topology)


def _topo(**overrides) -> Topology:
    """A minimal valid topology: company -[in_sector]-> sector, plus a self-type edge."""
    base = dict(
        vertical="t",
        entities=[
            EntityDef(key="company", label="Company", properties=["name", "stage"]),
            EntityDef(key="sector", label="Sector", properties=["name"]),
        ],
        relationships=[
            RelationshipDef(key="in_sector", **{"from": "company"}, to="sector",
                            rel_type="IN_SECTOR"),
            RelationshipDef(key="subsidiary_of", **{"from": "company"}, to="company",
                            rel_type="SUBSIDIARY_OF"),
        ],
    )
    base.update(overrides)
    return Topology(**base)


def _ref(property="sector", to="sector", rel="in_sector") -> ReferenceDef:
    return ReferenceDef(property=property, to=to, rel=rel)


# ── model + maps ─────────────────────────────────────────────────────────────────────────


def test_references_default_empty_and_map_empty():
    t = _topo()
    assert t.entities[0].references == []
    assert t.reference_map() == {}


def test_reference_map_keyed_by_declaring_type():
    t = _topo()
    t.entities[0].references = [_ref()]
    m = t.reference_map()
    assert list(m) == ["company"]
    assert (m["company"][0].property, m["company"][0].to, m["company"][0].rel) == (
        "sector", "sector", "in_sector")


def test_entity_property_map_includes_reference_props():
    """The flat shape is the intended wire format, so the unknown-property advisory and
    CG_STRICT_PROPERTIES must accept a reference key on every append path."""
    t = _topo()
    t.entities[0].references = [_ref()]
    assert "sector" in t.entity_property_map()["company"]
    assert validate_topology(t) == []


def test_yaml_shape_parses(tmp_path):
    from canongraph.topology import load_topology
    p = tmp_path / "t.yaml"
    p.write_text("""\
vertical: t
entities:
  - key: company
    label: Company
    properties: [name, stage]
    references:
      - property: sector
        to: sector
        rel: in_sector
      - property: technologies
        to: technology
        rel: uses
  - key: sector
    label: Sector
    properties: [name]
  - key: technology
    label: Technology
    properties: [name]
relationships:
  - key: in_sector
    from: company
    to: sector
    rel_type: IN_SECTOR
  - key: uses
    from: company
    to: technology
    rel_type: USES
""")
    t = load_topology(str(p))
    refs = t.reference_map()["company"]
    assert [(r.property, r.to, r.rel) for r in refs] == [
        ("sector", "sector", "in_sector"), ("technologies", "technology", "uses")]


# ── validation ───────────────────────────────────────────────────────────────────────────


def test_valid_reference_passes():
    t = _topo()
    t.entities[0].references = [_ref()]
    assert validate_topology(t) == []


def test_reference_prop_snake_case_enforced():
    t = _topo()
    t.entities[0].references = [_ref(property="Sector Name")]
    assert any("must be snake_case" in i for i in validate_topology(t))


def test_reference_prop_cannot_be_a_resolution_key():
    t = _topo()
    t.entities[0].references = [_ref(property="name")]
    assert any("is a resolution key" in i for i in validate_topology(t))


def test_reference_prop_cannot_also_be_a_flat_property():
    t = _topo()
    t.entities[0].references = [_ref(property="stage", to="sector", rel="in_sector")]
    assert any("both a flat column and a reference" in i for i in validate_topology(t))


def test_duplicate_reference_for_one_property_rejected():
    t = _topo()
    t.entities[0].references = [_ref(), _ref()]
    assert any("duplicate reference" in i for i in validate_topology(t))


def test_reference_to_unknown_entity_rejected():
    t = _topo()
    t.entities[0].references = [_ref(to="industry")]
    assert any("unknown entity type 'industry'" in i for i in validate_topology(t))


def test_reference_to_composite_identity_target_rejected():
    """A concept node minted from one scalar value needs a single resolution key."""
    t = _topo()
    t.entities[1].resolution_keys = ["name", "region"]
    t.entities[1].properties = ["name", "region"]
    t.entities[0].references = [_ref()]
    assert any("composite" in i for i in validate_topology(t))


def test_reference_rel_must_be_declared():
    t = _topo()
    t.entities[0].references = [_ref(rel="belongs_to")]
    assert any("undeclared relationship 'belongs_to'" in i for i in validate_topology(t))


def test_reference_rel_endpoints_must_match():
    t = _topo()
    # subsidiary_of is company->company, but the reference needs company->sector.
    t.entities[0].references = [_ref(rel="subsidiary_of")]
    assert any("needs company->sector" in i for i in validate_topology(t))


def test_self_reference_is_legal():
    """Type-level cycles are useful (parent company): expansion is a single pass and minted
    events carry only the target's resolution key, so there is no runtime recursion."""
    t = _topo()
    t.entities[0].references = [_ref(property="parent", to="company", rel="subsidiary_of")]
    assert validate_topology(t) == []


def test_synonym_canonical_may_be_a_reference_prop():
    """`synonyms: {sector: [industry]}` where `sector` is a reference: the synonym folds at
    canonicalize time, then the reference expands — both write policy, both legal together."""
    t = _topo()
    t.entities[0].references = [_ref()]
    t.entities[0].synonyms = {"sector": ["industry"]}
    assert validate_topology(t) == []


def test_synonym_alternate_colliding_with_reference_prop_rejected():
    t = _topo()
    t.entities[0].references = [_ref()]
    t.entities[0].synonyms = {"stage": ["sector"]}   # is 'sector' real or an alias?
    assert any("cannot be both real and an alias" in i for i in validate_topology(t))


def test_reference_prop_rejected_from_column_only_fields():
    """single_valued / expected / property_types name COLUMNS; a reference prop is not one.
    The read-side norm for a reference is expected_relationships on the edge instead."""
    t = _topo()
    t.entities[0].references = [_ref()]
    t.entities[0].single_valued = ["sector"]
    t.entities[0].expected = ["sector"]
    t.entities[0].property_types = {"sector": "STRING"}
    issues = validate_topology(t)
    assert any("single_valued entry 'sector'" in i for i in issues)
    assert any("expected 'sector'" in i for i in issues)
    assert any("property_types key 'sector'" in i for i in issues)


# ── schema_fingerprint exclusion (the load-bearing decision) ─────────────────────────────


def test_fingerprint_unchanged_when_references_added():
    """`references` is consumed ONLY at append time: a reference property was never a column,
    and the concept node/edge tables come from the `to`/`rel` defs, which are already
    fingerprinted. Declaring a reference over already-declared types must never invalidate an
    on-disk graph (no rebuild, no Kùzu open-refusal)."""
    plain = _topo()
    withref = _topo()
    withref.entities[0].references = [_ref()]
    assert schema_fingerprint(plain) == schema_fingerprint(withref)
