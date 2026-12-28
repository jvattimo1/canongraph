"""A memory's topology, expressed as the bundled spotter's extraction schema.

The agent handoff prompt is already built from the memory's own topology. The spotter needs the
same declaration in GLiNER2's shape, so that BOTH callers are driven by one source rather than two
that happen to agree.

These tests need no model and no torch — the schema is a pure function of the topology, which is
what makes it testable at all. The model-dependent half (does extraction actually respect it) is
covered by the spotter's own tests.
"""
import pytest

from canongraph import topology as T
from canongraph import spotter_schema as SS


@pytest.fixture(scope="module")
def topo():
    return T.load_topology("topologies/personal.yaml")


class _Ent:
    def __init__(self, key, description="", properties=(), resolution_keys=("name",)):
        self.key, self.description = key, description
        self.properties, self.resolution_keys = list(properties), list(resolution_keys)


class _Rel:
    def __init__(self, key, description=""):
        self.key, self.description = key, description


class _Topo:
    def __init__(self, entities=(), relationships=()):
        self.entities, self.relationships = list(entities), list(relationships)


def test_every_SPAN_IDENTIFIABLE_type_reaches_the_schema(topo):
    """The spotter may propose exactly the types this memory can store AND that a single span can
    identify — no others.

    ⚠️ NARROWED FROM "every declared type", by a real document. `personal.yaml`'s `implementation`
    resolves on a COMPOSITE key, [capability, project]; the spotter has one span and can only
    produce a name. Including it manufactured junk (`implementation:Deliverables`,
    `implementation:occupancy` from a diligence SOW) and then failed every relationship touching
    one with "implementation endpoint needs identifying properties; got a bare value" — the error
    a user meets after pressing Accept.
    """
    schema = SS.entity_descriptions(topo)
    identifiable = {e.key for e in topo.entities if len(e.resolution_keys or []) == 1}
    assert set(schema) == identifiable, "the extraction schema disagrees with the topology"
    assert "person" in schema and "project" in schema
    assert "implementation" not in schema, "a composite-key type is being asked for by name"
    assert SS.unspottable(topo) == ["implementation"]


def test_a_described_type_passes_its_description_and_an_undescribed_one_falls_back():
    """Descriptions are optional and additive. A type without one must still be extractable —
    dropping it would make writing prose a prerequisite for the type existing.

    DELIBERATE-BREAK (applied, failed, restored): returning `e.description` directly, without the
    `or e.key` fallback, yields an empty description for undescribed types — which GLiNER2 accepts
    and then extracts nothing for.
    """
    t = _Topo([_Ent("workstream", "A stream of diligence work with an owner and a deadline."),
               _Ent("finding")])
    d = SS.entity_descriptions(t)
    assert d["workstream"].startswith("A stream of diligence work")
    assert d["finding"] == "finding", "an undescribed type lost its schema entry"


def test_an_undescribed_relationship_key_is_made_readable():
    """The key is a database identifier; the model is reading English. `works_for` -> `works for`
    is free and strictly better than the raw key.

    This matters more for relationships than for entities: D14 measured that GLiNER2's relation
    quality tracks the WORDING — "is CEO of" was perfect while "CEO of" produced a nonsense
    self-relation at 0.83 confidence on the same page."""
    t = _Topo(relationships=[_Rel("works_for"), _Rel("reports_to", "A person's line manager.")])
    d = SS.relationship_descriptions(t)
    assert d["works_for"] == "works for", "a snake_case key was handed to the model raw"
    assert d["reports_to"] == "A person's line manager."


def test_identity_keys_are_never_requested_as_extractable_fields(topo):
    """Identity is the graph's business. Asking the model to also produce the resolution key
    invites a DIFFERENT value than the span it matched, which is how one real thing becomes two
    entities — the exact failure Phase 0.5's resolution work exists to prevent."""
    fields = SS.property_fields(topo)
    for e in topo.entities:
        for key in (e.resolution_keys or []):
            assert key not in fields.get(e.key, []), (
                f"{e.key}.{key} is a resolution key and must not be extracted as a field")


def test_name_is_never_a_field_even_when_it_is_not_a_resolution_key(topo):
    """⚠️ THE CASE THE RESOLUTION-KEY FILTER MISSES, and it is live in the shipped topology.

    `personal.yaml`'s `implementation` resolves on [capability, project], so `name` is an ordinary
    property there and sailed straight through the resolution-key filter into the extraction
    schema. But `name` is the DISPLAY name — the extractor already returns it as the matched span's
    text, and asking the model to produce it again invites a value that disagrees with its own
    span.

    Found by reading the generated schema, not by any type check.

    DELIBERATE-BREAK (applied, failed, restored): dropping `_NEVER_A_FIELD` from the skip set puts
    `name` back on `implementation` and fails this.
    """
    fields = SS.property_fields(topo)
    for entity_key, props in fields.items():
        assert "name" not in props, f"{entity_key} would be asked to extract its own display name"
    # And specifically the entity that exposed the bug.
    impl = next((e for e in topo.entities if e.key == "implementation"), None)
    if impl is not None:
        assert "name" in impl.properties and "name" not in impl.resolution_keys, (
            "the fixture that motivates this test has changed; re-check the filter")


def test_a_type_whose_only_properties_are_identity_asks_for_no_fields():
    """An entity with nothing but its identity has nothing to extract. It must be absent from the
    field map rather than present with an empty list — an empty `.structure()` is a request for
    nothing, and GLiNER2 should not be asked to do it."""
    t = _Topo([_Ent("tag", properties=["name"], resolution_keys=["name"])])
    assert "tag" not in SS.property_fields(t)


def test_undescribed_reports_what_is_missing(topo):
    """The raw material for the project-dictionary surface, and an honest measure of the extraction
    quality currently being left on the table. The bundled topologies describe nothing yet, so this
    should report everything."""
    missing = SS.undescribed(topo)
    assert "person" in missing and "works_on" in missing
    t = _Topo([_Ent("workstream", "A stream of work.")], [_Rel("owns", "Ownership.")])
    assert SS.undescribed(t) == []


def test_the_schema_is_buildable_without_torch_installed():
    """The mapping is a pure function of the topology and must stay importable in an environment
    with no model — which is most of CI, and the whole reason this logic does not live inside the
    spotter."""
    calls = []

    class FakeSchema:
        def entities(self, d): calls.append(("entities", d)); return self
        def relations(self, d): calls.append(("relations", d)); return self
        def structure(self, k): calls.append(("structure", k)); return self
        def field(self, n, dtype=None): calls.append(("field", n)); return self

    class FakeModel:
        def create_schema(self): return FakeSchema()

    t = _Topo([_Ent("person", "A human.", ["name", "role"], ["name"])],
              [_Rel("works_for", "Employment.")])

    # The ENTITY schema asks for entities and relations, and DELIBERATELY NO FIELDS. Structure
    # blocks on an entity schema suppress entity extraction entirely past four of them — measured,
    # see build_property_schema — so properties come from a second pass.
    SS.build_schema(FakeModel(), t)
    kinds = [c[0] for c in calls]
    assert kinds[0] == "entities"
    assert "relations" in kinds
    assert "structure" not in kinds, (
        "the entity schema is requesting structures again — that returns ZERO entities")

    # The PROPERTY schema is the other half: structures and fields, no entities.
    calls.clear()
    SS.build_property_schema(FakeModel(), t)
    kinds = [c[0] for c in calls]
    assert "entities" not in kinds, "the property pass is asking for entities too"
    assert ("field", "role") in calls
    assert ("field", "name") not in calls, "the display name was requested as a field"


def test_has_properties_says_whether_a_second_pass_is_worth_running():
    """A topology whose types declare nothing beyond identity has no properties to fetch, and
    running a second forward pass for nothing is pure cost."""
    bare = _Topo([_Ent("tag", properties=["name"], resolution_keys=["name"])])
    assert SS.has_properties(bare) is False
    rich = _Topo([_Ent("person", properties=["name", "role"], resolution_keys=["name"])])
    assert SS.has_properties(rich) is True


# ── the diligence topology, and the picker that makes it reachable ────────────────────────────

def test_the_diligence_topology_is_fully_described_and_fully_spottable():
    """⚠️ THE FIRST TOPOLOGY WRITTEN TO EXPLOIT WHAT WE MEASURED.

    Every quality complaint from the first real SOW run traced to reading it through
    `personal.yaml` — a CODE topology offering `capability`, `implementation`, `built_in`,
    `reused_in`. The model typed "Deliverables" as an implementation because that was the only
    vocabulary on offer. It was answering correctly.

    Two properties this one must keep, both measured:
      * EVERY TYPE DESCRIBED — the description IS the extraction prompt (0.0026 context variance
        with real descriptions, 0.011 with bare labels, 0.219 with no schema at all).
      * EVERY TYPE IDENTIFIABLE FROM ONE SPAN — a composite key makes the spotter manufacture junk
        and then fail on accept.

    DELIBERATE-BREAK (applied, failed, restored): removing the `description:` from `finding` fails
    the first assertion; giving `metric` resolution_keys [name, period] fails the second.
    """
    topo = T.load_topology("topologies/tech-diligence.yaml")
    assert SS.undescribed(topo) == [], (
        f"these types would extract on the fallback path: {SS.undescribed(topo)}")
    assert SS.unspottable(topo) == [], (
        f"the spotter cannot identify these, so it must not be asked to find them: "
        f"{SS.unspottable(topo)}")
    keys = {e.key for e in topo.entities}
    assert {"workstream", "finding", "technology", "metric"} <= keys, \
        "the diligence vocabulary lost a type the work depends on"
    assert "implementation" not in keys and "capability" not in keys, \
        "code vocabulary leaked back into the diligence topology"


def test_every_diligence_relationship_declares_both_endpoints():
    """The topology's from/to constraint is the highest-precision control in the system — it
    dropped three of six extracted relations on one sentence. A relationship missing an endpoint
    declaration is a relationship that control cannot check."""
    topo = T.load_topology("topologies/tech-diligence.yaml")
    endpoints = SS.relationship_endpoints(topo)
    assert endpoints, "no relationships declared"
    types = {e.key for e in topo.entities}
    for key, (frm, to) in endpoints.items():
        assert frm in types, f"{key} starts at undeclared type {frm!r}"
        assert to in types, f"{key} ends at undeclared type {to!r}"
