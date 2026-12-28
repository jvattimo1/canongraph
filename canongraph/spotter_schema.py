"""A memory's topology, expressed as an extraction schema.

THIS IS THE PIECE THAT MAKES "THE SAME ACROSS MODELS" TRUE FOR EXTRACTION. The agent handoff prompt
is already built from the memory's own topology (`handoff.py`) — it names the real entity types,
their real properties and their real resolution keys, so an agent cannot invent types the memory
cannot store. The bundled spotter needs the identical thing in the shape GLiNER2 wants, and this
module is that translation, so both callers are driven by ONE declaration.

⚠️ USE THE SCHEMA API, NOT A BARE LABEL LIST. This is not a style preference, it is the difference
between a usable signal and an unusable one. MEASURED on the same text with the same padding:

    how the types are declared                        worst confidence delta across contexts
    extract_entities(text, ["project", ...])                   0.219    <- flips an auto-accept gate
    create_schema().entities({key: key})                       0.011
    create_schema().entities({key: real description})          0.0026

Appending one sentence about SKIING to a paragraph about project delivery moved a project's
confidence by 0.22 on the bare-list path — enough to turn "queue for review" into "accept
automatically". On the schema path the same perturbation moves it by 0.003. See D15 (as amended)
and D17.

WHY DESCRIPTIONS ARE LOAD-BEARING FOR RELATIONSHIPS ESPECIALLY. D14 measured that GLiNER2's
relation quality tracks the WORDING of the relation name: "is CEO of" was perfect, while "CEO of"
on the same page produced a nonsense self-relation at 0.83 confidence. A topology key like
`works_for` is a database identifier, not a sentence — the description is what supplies the
sentence.
"""
from __future__ import annotations

from typing import Dict, List, Optional


def _active(entity) -> bool:
    """Phase 4: a RETIRED type (schema_log `type_retired`) is not extracted — its data is kept,
    but the spotter must not keep proposing a type the user took out of the vocabulary."""
    return not getattr(entity, "retired", False)


def _extracted(entity) -> bool:
    """cg80: a type the bundled extractor looks for in prose — active and not a quiet type
    (`extract: false`, canongraph/core.py: kept, writable and shown, never tagged from prose)."""
    return _active(entity) and bool(getattr(entity, "extract", True))


def _retired_keys(topo) -> set:
    return {e.key for e in getattr(topo, "entities", []) if not _active(e)}


def _quiet_keys(topo) -> set:
    return {e.key for e in getattr(topo, "entities", []) if not _extracted(e)}


def identifiable_by_span(entity) -> bool:
    """Can a single extracted span identify one of these?

    ⚠️ FOUND BY RUNNING A REAL SOW, and it caused two visible failures at once. `personal.yaml`'s
    `implementation` resolves on a COMPOSITE key — `[capability, project]` — so identifying one
    requires two property values. The spotter has a span: it can produce a name and nothing else.

    What that produced in practice, from one document:
      * junk entities — `implementation:Deliverables`, `implementation:occupancy` — because the
        model will happily type any noun as anything the schema offers; and
      * a hard failure on every relationship touching one:
        "implementation endpoint needs identifying properties ['capability', 'project']; got a
        bare value" — the red banner a user sees after pressing Accept.

    So a type the spotter cannot IDENTIFY must not be a type the spotter is asked to FIND. The
    engine already knew this was impossible; the extraction schema simply was not asking.

    Single-key resolution is the test, not the key's NAME: a type resolving on `title` or `code` is
    perfectly identifiable from one span. Only arity matters."""
    keys = list(getattr(entity, "resolution_keys", []) or [])
    return len(keys) == 1


def entity_descriptions(topo) -> Dict[str, str]:
    """{entity_key: description} for the types a span can identify.

    Falls back to the KEY when no description is declared: a type with no description must still be
    extractable, just less precisely. Dropping those would make writing prose a prerequisite for a
    type existing at all, which is not a trade anyone asked for.

    Composite-key types ARE dropped — see `identifiable_by_span`. That is not a quality preference:
    the spotter cannot produce a valid proposal for one, so including it manufactures junk and
    guarantees a downstream failure."""
    return {e.key: (getattr(e, "description", "") or "").strip() or e.key
            for e in getattr(topo, "entities", [])
            if e.key and identifiable_by_span(e) and _extracted(e)}


def unspottable(topo) -> List[str]:
    """Entity keys the spotter is deliberately not asked to find, because a single span cannot
    identify one. Reported so the exclusion is visible rather than mysterious — an agent, which can
    read a whole document and supply both halves of a composite key, is still perfectly able to
    propose these."""
    return [e.key for e in getattr(topo, "entities", [])
            if e.key and not identifiable_by_span(e) and _active(e)]


def relationship_descriptions(topo) -> Dict[str, str]:
    """{relationship_key: description}, falling back to a readable form of the key.

    The fallback un-snake-cases (`works_for` -> `works for`) because the key is an identifier and
    the model is reading English. It is a cheap improvement on the raw key and costs nothing when
    a real description exists."""
    out = {}
    retired = _quiet_keys(topo)          # retired or quiet ends: the model is not asked
    for r in getattr(topo, "relationships", []):
        if not r.key or getattr(r, "from_", None) in retired or getattr(r, "to", None) in retired:
            continue
        desc = (getattr(r, "description", "") or "").strip()
        out[r.key] = desc or r.key.replace("_", " ")
    return out


# Never asked for as a FIELD, whatever the topology says. `name` is the display name, and the
# extractor already returns it as the matched span's text — asking the model to also produce it as
# a field invites a value that disagrees with the span it came from, which is precisely how one
# real thing becomes two entities.
#
# ⚠️ NOT COVERED BY THE RESOLUTION-KEY FILTER, which is why it is separate. `personal.yaml`'s
# `implementation` resolves on [capability, project], so `name` is an ordinary property there and
# sailed straight through. Caught by reading the generated schema, not by the type system.
_NEVER_A_FIELD = frozenset({"name"})


def property_fields(topo) -> Dict[str, List[str]]:
    """{entity_key: [property names to extract]} — everything except identity and display name.

    Resolution keys are EXCLUDED on purpose. Identity is the graph's business and is derived from
    the name the extractor already returns; asking the model to also produce the identity key
    invites it to propose a DIFFERENT one, which is how one real thing becomes two entities."""
    out = {}
    for e in getattr(topo, "entities", []):
        if not _active(e):
            continue
        skip = set(getattr(e, "resolution_keys", []) or []) | _NEVER_A_FIELD
        props = [p for p in (getattr(e, "properties", []) or []) if p not in skip]
        if props:
            out[e.key] = props
    return out


def property_descriptions(topo) -> Dict[str, Dict[str, str]]:
    """{entity_key: {property: description}} for the properties that declare one (Phase 2).

    Handed to GLiNER2 as each `.field(..., description=)` and to the conductor's filling prompt.
    A property with none is simply absent — the bare name is what the model sees, as before."""
    out: Dict[str, Dict[str, str]] = {}
    for e in getattr(topo, "entities", []):
        descs = {p: d.strip() for p, d in (getattr(e, "property_descriptions", None) or {}).items()
                 if isinstance(d, str) and d.strip()}
        if descs:
            out[e.key] = descs
    return out


def _field(schema, prop: str, desc: Optional[str]):
    return schema.field(prop, dtype="str", description=desc) if desc else \
        schema.field(prop, dtype="str")


def build_property_schema(model, topo):
    """A schema of ONLY `.structure()` blocks — the second pass.

    ⚠️ STRUCTURES AND ENTITIES CANNOT SHARE ONE SCHEMA PAST A CERTAIN SIZE. MEASURED on
    personal.yaml, adding structure blocks to an entity schema one at a time:

        structures   entities returned
             0             3
             1-3           3      (both work)
             4             3      (the 4th structure silently stops being filled)
             5             0      <- ENTITY EXTRACTION COLLAPSES ENTIRELY

    So a single-pass schema carrying every type's properties returns NO ENTITIES AT ALL. Turning
    properties on naively would have emptied the graph rather than enriched it.

    A structures-only pass has no such limit: all five types filled, 0.06 s. That is why extraction
    is two forward passes rather than one — D18's "one pass" was an optimisation, and this
    constraint retires it."""
    schema = model.create_schema()
    described = entity_descriptions(topo)
    pdescs = property_descriptions(topo)
    for entity_key, props in property_fields(topo).items():
        if entity_key not in described:
            continue          # a type the spotter cannot identify has no properties worth asking for
        schema = schema.structure(entity_key)
        for p in props:
            schema = _field(schema, p, pdescs.get(entity_key, {}).get(p))
    return schema


def has_properties(topo) -> bool:
    """Whether a second pass is worth running at all — a topology whose types declare nothing
    beyond identity has no properties to fetch."""
    described = entity_descriptions(topo)
    return any(k in described for k in property_fields(topo))


def build_schema(model, topo, with_properties: bool = False):
    """The GLiNER2 schema for this memory. One `extract()` call covers entities and relations.

    `model` is passed in rather than imported so this module stays importable — and testable —
    without torch or the model weights present, which is most of CI.

    D18: one call, not three. The schema path runs entities and relations in a single forward pass,
    so relations are resolved against the same span set the entities came from rather than a second
    independent extraction that may have found different spans."""
    schema = model.create_schema().entities(entity_descriptions(topo))
    rels = relationship_descriptions(topo)
    if rels:
        schema = schema.relations(rels)
    # ⚠️ DEFAULT False, AND DO NOT CHANGE IT WITHOUT READING `build_property_schema`. Structures on
    # an entity schema suppress entity extraction entirely past four blocks — measured. Properties
    # come from a SECOND pass.
    if with_properties:
        pdescs = property_descriptions(topo)
        for entity_key, props in property_fields(topo).items():
            schema = schema.structure(entity_key)
            for p in props:
                schema = _field(schema, p, pdescs.get(entity_key, {}).get(p))
    return schema


def relationship_endpoints(topo) -> Dict[str, tuple]:
    """{relationship_key: (from_entity_key, to_entity_key)} — the types each edge may connect.

    ⚠️ THE MODEL DOES NOT ENFORCE THIS, AND SILENTLY PRODUCES EDGES THE TOPOLOGY FORBIDS. GLiNER2
    matches relation NAMES against spans; it has no idea `knows` is declared person -> person.
    Measured on one 162-character sentence against personal.yaml, THREE of six extracted relations
    were type-invalid:

        knows       Bluefin (project) -> event sourcing (topic)     declared person -> person
        implements  Bluefin (project) -> event sourcing (topic)     declared implementation -> capability
        built_in    Project Bluefin (project) -> Ridgeline (org)    declared implementation -> project

    Each would have become a proposal, and `knows` arrived at 0.987 — high enough to auto-accept
    under a plausible threshold. The topology already knows these are impossible; the engine simply
    was not asking. This is exactly the class of check a schema-driven system should do for free and
    a model cannot do at all."""
    out = {}
    for r in getattr(topo, "relationships", []):
        if not r.key:
            continue
        frm = getattr(r, "from_", None) or getattr(r, "from", None)
        out[r.key] = (frm, getattr(r, "to", None))
    return out


def undescribed(topo) -> List[str]:
    """Type and relationship keys with no description — the extraction quality a user is leaving on
    the table, and the raw material for the project-dictionary surface (task #20).

    Reported rather than warned about: a memory created from a bundled template starts with none,
    and nagging on every ingest would be noise. It becomes useful when something ASKS."""
    out = []
    for e in getattr(topo, "entities", []):
        if not (getattr(e, "description", "") or "").strip():
            out.append(e.key)
    for r in getattr(topo, "relationships", []):
        if not (getattr(r, "description", "") or "").strip():
            out.append(r.key)
    return out
