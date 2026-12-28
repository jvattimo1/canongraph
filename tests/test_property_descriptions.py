"""Topology `property_descriptions` reach BOTH prompts that fill property values (Phase 2).

WHY. The local model's property filling was ≈65% precise, and the commonest miss was an ACTIVITY
filed as a person's `role` ("leads the migration"). A property is a bare snake_case name to a
model; the description is what says `role` means a job title. It has to arrive in both places a
value is extracted:

  * GLiNER2's property pass — `.field(name, description=...)`, which gliner2 (and our ONNX port)
    renders into the structure prompt as `[DESCRIPTION] role: ...`;
  * the conductor's filling prompt (`conductor/fill.py`), beside each property name.

DELIBERATE-BREAK (applied, failed, restored): replacing `_field(schema, p, ...)` with
`schema.field(p, dtype="str")` in `build_property_schema` fails
`test_the_gliner2_property_prompt_carries_the_description`; formatting `properties=` back to
`", ".join(...)` in `plan_document` fails `test_the_fill_prompt_carries_the_description`.
"""
from canongraph import gliner_onnx
from canongraph import spotter_schema as SS
from canongraph.conductor import fill
from canongraph.topology import load_topology, validate_topology

ROLE_HINT = "job title or position"


class _Model:
    def create_schema(self):
        return gliner_onnx.Schema()


def _td():
    return load_topology("topologies/tech-diligence.yaml")


def test_both_templates_describe_role_and_validate():
    for path in ("topologies/tech-diligence.yaml", "topologies/personal.yaml",
                 "canongraph/topologies/tech-diligence.yaml", "canongraph/topologies/personal.yaml"):
        t = load_topology(path)
        assert validate_topology(t) == [], path
        person = next(e for e in t.entities if e.key == "person")
        assert ROLE_HINT in person.property_descriptions["role"], path
        assert "not an activity" in person.property_descriptions["role"], path


def test_a_description_for_an_undeclared_property_is_a_validation_error():
    t = _td()
    person = next(e for e in t.entities if e.key == "person")
    person.property_descriptions["salary"] = "annual pay"
    assert any("salary" in i for i in validate_topology(t))


def test_the_gliner2_property_prompt_carries_the_description():
    built = SS.build_property_schema(_Model(), _td()).build()
    prompts, types = gliner_onnx.schema_prompts(built)
    person = [" ".join(p) for p, ty in zip(prompts, types)
              if ty == "json_structures" and "person" in p[2]]
    assert person, "no person structure in the property pass"
    assert f"role: {ROLE_HINT}" in person[0]
    # A property with no description still asks, bare — additive, nothing lost.
    assert "email" in person[0]


def test_the_fill_prompt_carries_the_description():
    seen = []

    def ask(task, schema, prompt, inputs, **kw):
        seen.append(prompt)
        return None                       # "off schema" — we only want the prompt

    chunk = {"chunk_id": "c1", "text": "Maya Okonkwo is the CFO of Harbor Analytics."}
    found = {"entities": [{"text": "Maya Okonkwo", "entity_type": "person", "confidence": 0.9},
                          {"text": "Harbor Analytics", "entity_type": "organization",
                           "confidence": 0.9}],
             "relations": []}
    fill.plan_document("d1", [(chunk, found)], _td(), ask)
    about_maya = [p for p in seen if "Maya Okonkwo (person)" in p]
    assert about_maya, seen
    assert f"- role: {ROLE_HINT}" in about_maya[0]


def test_a_rename_carries_the_description_along():
    from canongraph import schema_log as SL
    st = SL.fold([SL.topology_set_event(_td(), "system:test", "t") | {"event_id": 1}])
    err = SL.apply_event(st, "property_renamed", {"type": "person", "from": "role", "to": "title"})
    assert err is None, err
    person = next(e for e in st.spec["entities"] if e["key"] == "person")
    assert ROLE_HINT in person["property_descriptions"]["title"]
    assert "role" not in person["property_descriptions"]
