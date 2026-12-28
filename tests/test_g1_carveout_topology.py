"""G1: the generic carve-out topology template and the `extends:` that lets a deal's own topology
build on it. No client names: every identifier here is invented or generic."""
import textwrap

import pytest

from canongraph import spine
from canongraph.observations import measures as M
from canongraph.topology import load_topology, merge_topology_data

CARVE = "canongraph/topologies/carve_out.yaml"


def test_carve_out_extends_diligence_and_adds_its_own():
    t = load_topology(CARVE)
    base = load_topology("canongraph/topologies/diligence.yaml")
    keys = {e.key for e in t.entities}
    assert {e.key for e in base.entities} <= keys and {"system", "tsa_service"} <= keys
    rels = {r.key: r for r in t.relationships}
    assert {r.key for r in base.relationships} <= set(rels)
    for k in ("depends_on", "uses_system", "covers_system", "tsa_provided_by", "consent_from"):
        assert k in rels
    assert (rels["depends_on"].from_, rels["depends_on"].to) == ("system", "system")
    assert t.vertical == "carve_out" and t.prose_events == "carve_out"
    assert [q.id for q in base.queries] == [q.id for q in t.queries]       # inherited


def test_the_spine_adds_the_types_and_a_per_type_cap():
    t = load_topology(CARVE)
    assert {"system", "tsa_service", "organization", "contract"} <= set(t.spine.types)
    assert spine.admit_cap(t, "tsa_service") == 200
    assert spine.admit_cap(t, "organization") == 60
    assert spine.spec_for(t).cap("tsa_service") == 200


def test_every_declared_metric_is_a_known_measure():
    t = load_topology(CARVE)
    for m in t.metrics:
        if m.name in {x.name for x in load_topology("canongraph/topologies/diligence.yaml").metrics}:
            continue
        assert M.normalise_measure(m.name.replace("_", " ")).measure == m.name, m.name


def test_prose_events_select_the_schema():
    from canongraph import prose_events as PE

    class S:
        def _topo(self):
            return load_topology(CARVE)
    assert PE.schema_name(S()) == "carve_out"


def test_a_deal_topology_can_extend_it(tmp_path):
    p = tmp_path / "deal.yaml"
    p.write_text(textwrap.dedent("""
        extends: carve_out
        vertical: deal_x
        spine:
          admit_cap: {tsa_service: 400, system: 120}
        entities:
          - key: system
            label: System
            description: "A deal-specific reading of a system."
            properties: [name, vendor, environment]
            resolution_keys: [name]
          - key: workstream
            label: Workstream
            description: "A named separation workstream."
            properties: [name]
            resolution_keys: [name]
        """))
    t = load_topology(str(p))
    assert t.vertical == "deal_x" and t.prose_events == "carve_out"        # inherited
    ent = {e.key: e for e in t.entities}
    assert "environment" in ent["system"].properties and "workstream" in ent
    assert "tsa_service" in ent and "organization" in ent
    assert spine.admit_cap(t, "tsa_service") == 400 and spine.admit_cap(t, "system") == 120
    assert {"system", "tsa_service"} <= set(t.spine.types)


def test_extends_cannot_loop_or_miss(tmp_path):
    a = tmp_path / "a.yaml"
    a.write_text("extends: a.yaml\nvertical: a\nentities: []\n")
    with pytest.raises(ValueError):
        load_topology(str(a))
    b = tmp_path / "b.yaml"
    b.write_text("extends: nothing_here\nvertical: b\nentities: []\n")
    with pytest.raises(ValueError):
        load_topology(str(b))


def test_merge_replaces_by_key_and_keeps_order():
    out = merge_topology_data({"entities": [{"key": "a", "x": 1}, {"key": "b"}]},
                              {"entities": [{"key": "a", "x": 2}, {"key": "c"}]})
    assert out["entities"] == [{"key": "a", "x": 2}, {"key": "b"}, {"key": "c"}]
