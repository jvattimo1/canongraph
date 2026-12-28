"""Graph Build 2.0 A3: the `diligence` topology — the types and closed relation vocabulary a
data-room memory is built against."""
import os
import re

import pytest

from canongraph import profile as P
from canongraph import spotter_schema as ss
from canongraph.topology import load_topology, validate_topology

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
PATH = os.path.join(REPO, "topologies", "diligence.yaml")

RELATIONS = {"works_at", "director_of", "founded", "shareholder_of", "invested_in", "managed_by",
             "acquired", "subsidiary_of", "unit_of", "in_unit", "offers", "customer_of",
             "supplier_of", "partner_of", "competitor_of", "advises", "lender_to", "auditor_of",
             "party_to", "targets", "located_in", "part_of"}
STRUCTURAL = {"mentions", "mentions_person"}


@pytest.fixture(scope="module")
def topo():
    return load_topology(PATH)


def test_loads_and_validates(topo):
    assert topo.vertical == "diligence"
    assert validate_topology(topo) == []


def test_the_closed_relation_vocabulary_is_the_22_of_the_design(topo):
    keys = {r.key for r in topo.relationships}
    assert RELATIONS <= keys
    assert keys - RELATIONS == STRUCTURAL        # nothing else: the vocabulary is closed


def test_dropped_node_types_are_gone(topo):
    keys = {e.key for e in topo.entities}
    assert not keys & {"metric", "topic", "event", "task", "decision", "opportunity", "project"}
    assert {"organization", "business_unit", "product", "person", "deal", "contract", "fund",
            "place", "dataset"} == keys


def test_business_unit_is_keyed_owner_name_and_product_carries_its_owner(topo):
    """Product was meant to be (owner, name) too; the real gold measured type accuracy 0.814 with
    it composite (the spotter never finds composite types), so it is keyed on name and keeps
    `owner` as a property (see the note in diligence.yaml)."""
    by = {e.key: e for e in topo.entities}
    assert by["business_unit"].resolution_keys == ["owner", "name"]
    assert by["product"].resolution_keys == ["name"] and "owner" in by["product"].properties
    for k in ("organization", "person", "deal", "contract", "fund", "place"):
        assert by[k].resolution_keys == ["name"]


def test_composite_identity_keeps_same_named_units_and_products_apart(topo, tmp_path):
    """'Data' of one company is not 'Data' of another: the node id carries the owner."""
    from canongraph.backends.sqlite_log_store import SqliteLogStore
    s = SqliteLogStore(str(tmp_path / "d.db"), resolution=topo.resolution_map(),
                       entity_types=[e.key for e in topo.entities],
                       relationships={r.key: (r.from_, r.to) for r in topo.relationships},
                       personal_names=topo.personal_name_map())
    s.init_schema()

    def ent(t, owner, name):
        return {"kind": "entity", "entity_type": t, "entity_key": s.derive_key(t, {"owner": owner, "name": name}),
                "payload": {"properties": {"owner": owner, "name": name}}}

    s.append_events([ent("business_unit", "Acme", "Data"), ent("business_unit", "Birch", "Data"),
                     ent("business_unit", "Acme", "Data"),
                     ent("business_unit", "Birch", "Data")])
    s.apply_incremental()
    rows = s._conn.execute(
        "SELECT entity_type, natural_key FROM entity ORDER BY entity_type, natural_key").fetchall()
    keys = [r[1] for r in rows if r[0] == "business_unit"]
    assert len(keys) == 2
    # the id carries the owner: each key names its company as well as the unit
    assert any("acme" in k.lower() for k in keys) and any("birch" in k.lower() for k in keys)
    assert all("data" in k.lower() for k in keys)


def test_composite_types_are_not_asked_of_gliner(topo):
    asked = set(ss.entity_descriptions(topo))
    assert "business_unit" not in asked
    assert set(ss.unspottable(topo)) == {"business_unit"}
    assert {"organization", "product", "person", "deal", "contract", "fund", "place"} <= asked


def test_relation_endpoints_are_fixed(topo):
    r = {x.key: (x.from_, x.to) for x in topo.relationships}
    assert r["unit_of"] == ("business_unit", "organization")
    assert r["in_unit"] == ("product", "business_unit")
    assert r["offers"] == ("organization", "product")
    assert r["managed_by"] == ("fund", "organization")
    assert r["party_to"] == ("organization", "contract")
    assert r["targets"] == ("deal", "organization")
    assert r["works_at"] == ("person", "organization")


def test_every_description_is_a_prompt_that_says_what_does_not_count(topo):
    """Entity and relation descriptions are the extraction prompts: each names a near-miss it
    excludes. (The two structural table links are not extracted, so they are exempt.)"""
    for e in topo.entities:
        if e.key == "dataset":
            continue
        assert re.search(r"\bNot\b", e.description), e.key
    for r in topo.relationships:
        if r.key in STRUCTURAL:
            continue
        assert re.search(r"\bNot\b", r.description), r.key
        assert len(r.description) > 40, r.key
    descs = ss.relationship_descriptions(topo)
    assert RELATIONS <= set(descs)


def test_packaged_copy_matches_the_source():
    pkg = os.path.join(REPO, "canongraph", "topologies", "diligence.yaml")
    assert open(pkg).read() == open(PATH).read()


def test_data_room_choice_selects_the_diligence_template(monkeypatch):
    monkeypatch.delenv("CG_DEFAULT_TEMPLATE", raising=False)
    for c in ("data room", "Data-Room", "dataroom", "data_room", "diligence"):
        assert P.template_for_choice(c) == "diligence"
    assert P.template_for_choice("personal") == "personal"
    assert P.template_for_choice(None) == P.DEFAULT_TEMPLATE == "universal"


def test_a_data_room_memory_is_created_with_the_diligence_topology(tmp_path, monkeypatch):
    monkeypatch.setenv("CANONGRAPH_HOME", str(tmp_path))
    monkeypatch.delenv("CG_DEFAULT_TEMPLATE", raising=False)
    import canongraph.server as S
    out = S.create_profile("room", "data room")
    assert out.get("created") == "room" and out["topology"] == "diligence", out


def test_existing_default_is_unchanged(tmp_path, monkeypatch):
    monkeypatch.setenv("CANONGRAPH_HOME", str(tmp_path))
    monkeypatch.delenv("CG_DEFAULT_TEMPLATE", raising=False)
    import canongraph.server as S
    assert S.create_profile("plain")["topology"] == "universal"
