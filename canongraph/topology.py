from typing import Any, List, Optional, Dict
from pydantic import BaseModel, Field


class ReferenceDef(BaseModel):
    """One reference attribute (Task 2): the VALUE of `property` on an entity write becomes (or
    updates) a node of entity type `to` — minted under `to`'s single resolution key — linked by
    the declared relationship `rel` (self -> to). The property is writable VOCABULARY (the
    capture agent writes the natural flat shape, e.g. {"sector": "Fintech"}) but it is NOT a
    column: it must never also appear in `properties`. List-valued payloads mint one edge per
    item. Expansion happens in the server ingest path BEFORE append, so the log stores the
    expanded shape and replay stays a pure fold. Append-time WRITE POLICY like `synonyms`:
    consumed only before an event exists, changes how NO stored event materializes or projects,
    and therefore EXCLUDED from `schema_fingerprint` — the projection-shape change lives in the
    `to` entity def and the `rel` relationship def, which are already fingerprinted."""
    property: str
    to: str
    rel: str


class EntityDef(BaseModel):
    key: str                       # e.g. "company"
    label: str                     # Neo4j label, e.g. "Company"
    # What this type MEANS, in one sentence, in this memory's own terms (D17). Optional and
    # additive; absent, everything degrades to using the bare key, which is exactly today's
    # behaviour.
    #
    # NOT decoration. It is the extraction prompt for the bundled spotter: GLiNER2's schema takes
    # {type_key: description}, and MEASURED on the same text, declaring types with real
    # descriptions rather than bare labels cut the confidence variance across surrounding context
    # from 0.011 to 0.0026 — and calling the model with no schema at all gave 0.219, enough to flip
    # an auto-accept decision (see D15 as amended, and D17).
    #
    # It is also the honest place for a memory's vocabulary to live. "What does `workstream` mean
    # in this engagement?" is a question the topology should answer, and the same sentence serves
    # the agent handoff prompt and the project-dictionary surface.
    description: str = ""
    properties: List[str] = []
    # What each PROPERTY means, one short phrase per declared property (Phase 2). Same role as
    # `description`, one level down: it is the extraction prompt for the value. GLiNER2's property
    # pass takes a per-field description, and the conductor's filling prompt lists it beside the
    # property name. Without it the local model read `role` as "what they do" and filed activities
    # ("leads the migration") as a person's role; "job title or position — not an activity" is the
    # fix. Optional and additive: absent, the bare property name is used, exactly as before.
    # Advisory metadata — creates no column, changes no projection shape, so it is excluded from
    # `schema_fingerprint` (the `shape` dict lists its fields explicitly). Keys must be declared
    # properties (validate_topology); a property rename carries its description along.
    property_descriptions: Dict[str, str] = {}
    resolution_keys: List[str] = ["name"]   # which properties define identity
    indexes: List[str] = []        # extra lookup indexes (resolution_keys are always indexed)
    # OPT-IN personal-name identity normalization. List the resolution_keys whose values are
    # PERSONAL names ("John Smith"), and "Smith, John" derives the SAME identity key — the
    # duplicate class every CSV/CRM "Last, First" export produces. Deliberately per-TYPE and
    # OFF by default: organization names legitimately carry commas ("Acme, Inc.", "Smith, Jones
    # & Co"), and blindly reordering those would fabricate identities. Like `resolution_keys`
    # this is a resolution POLICY field: it is excluded from `schema_fingerprint` (it doesn't
    # change projection shape), and — exactly like editing `resolution_keys` — turning it on for
    # a type with EXISTING comma-bearing data changes those keys, so run `canongraph rebuild`
    # after opting an existing profile in (the log is the source of truth; a full replay
    # re-derives every key and folds the duplicates). Must be a subset of resolution_keys.
    personal_name_keys: List[str] = []
    # OPT-IN controlled-vocabulary synonyms: canonical DECLARED property -> alternate keys the
    # LLM may plausibly write ("role: [title, position, job_title]"). At APPEND time a synonym
    # key in payload.properties is folded to its canonical key, so the log stores the canonical
    # form and replay stays a pure fold of stored payloads (no projection-time re-derivation).
    # Fold-only-when-absent: if an event carries BOTH the canonical key and a synonym, the
    # canonical value wins and the synonym is left under its raw key (never silently dropped —
    # it then trips the unknown-property advisory instead). Like `resolution_keys` this is
    # append-time WRITE POLICY, not projection shape: it creates no column and changes how NO
    # stored event materializes, so it is excluded from `schema_fingerprint` and adding one
    # never invalidates an on-disk graph.
    synonyms: Dict[str, List[str]] = {}
    # OPT-IN reference attributes (Task 2): properties whose VALUE is a shared concept that
    # becomes its own node + edge instead of a dead string property. See ReferenceDef. A
    # reference property is writable vocabulary (entity_property_map includes it) but never a
    # declared column, never identity, and never simultaneously in `properties`.
    references: List[ReferenceDef] = []
    # Optional per-property Kùzu column type hint (property name -> one of STRING/DOUBLE/INT64/BOOL).
    # Default {} = all STRING (unchanged behavior). Neo4j ignores this — it stores native types.
    # This is what lets embedded named queries return numeric props as numbers, not strings.
    property_types: Dict[str, str] = {}
    # OPT-IN controlled VALUE vocabulary (Task 5): declared property -> the closed set of values
    # it may take ("stage: [seed, series_a, series_b, growth]"). At APPEND time a payload value
    # whose NORMALIZED form (see `enum_norm` — case/whitespace/hyphen/underscore only, never
    # fuzzy) equals a member's normalized form is rewritten to that member's DECLARED spelling,
    # so "Series A" / "series-a" / " SERIES  A " all land as `series_a` in the LOG and replay
    # stays a pure fold. Anything else is ADVISORY: the value is stored as written and the ingest
    # response carries `enum_warnings` — a memory spun up mid-workflow must never hit a wall
    # because the AI guessed a value, and a silently-snapped near-miss would be a wrong fact.
    #
    # Deliberately a SEPARATE field from `property_types`: those values are a strict DDL
    # allowlist (_KUZU_COL_TYPES) interpolated verbatim into Kùzu column DDL, so an `enum:[...]`
    # string cannot ride there without breaking that invariant. Enum MEMBERS by contrast are
    # data, never identifiers — they reach the graph only as bound query parameters — so they
    # are free-form strings with no snake_case restriction; the topology author picks the stored
    # spelling.
    #
    # NOT allowed on `resolution_keys` or on a `references` property; see validate_topology for
    # the reasoning (identity has its OWN normalization layer, and endpoint keys never pass
    # through property canonicalization). That restriction is what makes this field
    # identity-neutral and therefore excluded from `schema_fingerprint`: it creates no column,
    # changes no projection shape, and changes how NO stored event materializes.
    enums: Dict[str, List[str]] = {}
    # Optional: names the ONE property that is this type's mutable, human-facing label (e.g. a
    # display name that may be corrected or rebranded). Advisory metadata, but it is VALIDATED to
    # NOT appear in resolution_keys — encoding the design lesson that a renameable display field
    # must never be part of identity, or "renaming" it silently mints a new entity. Default None =
    # unchanged behavior. If a type needs both a stable identity and a renameable label, give it a
    # separate identity property (a slug/id) and point display_property at the label.
    display_property: Optional[str] = None
    # Properties that are semantically SINGLE-VALUED current state — a thing has exactly one
    # `status` / `owner` / `stage` at a time (W3-11). OPT-IN and empty by default: it is the only
    # thing that turns the read-only `contradictions` radar on for this type, so two differently-
    # sourced claims about one of these is a real disagreement to surface rather than noise. Purely
    # advisory metadata — it constrains NOTHING on the write path (nothing is rejected or
    # overwritten) and, like resolution_keys/indexes, is EXCLUDED from schema_fingerprint, so
    # adding it never invalidates an on-disk graph. Resolution keys are ignored here (they are
    # identity, not state). See canongraph/contradictions.py.
    single_valued: List[str] = []
    # ── W3-10 blind spots: the OPT-IN completeness annotation ────────────────────────────────
    # What YOU say a complete entity of this type looks like, instead of letting `gaps()` infer
    # it from your population. `expected` names declared PROPERTIES; `expected_relationships`
    # names declared RELATIONSHIP keys with this entity type at either endpoint (direction-
    # agnostic). Both default to [] — an existing topology without them behaves EXACTLY as
    # before (no norm is declared, so `gaps()` falls back entirely to population inference).
    # A declared expectation is authoritative: it replaces the inferred norm for the same
    # attribute, skips the prevalence threshold / min-peers floor, and skips the activity gate
    # (you stated the rule; the tool does not second-guess it). Deliberately EXCLUDED from
    # `schema_fingerprint` — see that function.
    expected: List[str] = []
    expected_relationships: List[str] = []
    # ── Graph 2.0 G3: SHAPES (canongraph/shapes.py) ─────────────────────────────────────────
    # `required`: properties every finding of this type must carry to enter the graph;
    # `value_types`: property -> the kind of value it holds (text | number | integer | percent |
    # year | date | url | email | money | identifier). A finding that breaks either is held in the
    # doubts queue with the reason, never written. Write policy only: excluded from the
    # fingerprint (it creates no column and changes no projection).
    required: List[str] = []
    value_types: Dict[str, str] = {}
    # ── Phase 4, the living schema (canongraph/schema_log.py) ────────────────────────────────
    # These three are written by the LOG FOLD into the topology.yaml cache; a hand-authored
    # topology never needs them and every one defaults to "no change from today".
    #
    # `type_id`: the STABLE lineage id of this type — the key it had when it was first declared
    # (salted `key~N` only if that key was ever used by another lineage). Deterministic entity ids
    # are derived from it, not from the display key, so a `type_renamed` event moves no entity id
    # and a rename-back is byte-identical. None means "same as `key`" — true of every type that
    # was never renamed, which is why existing memories keep every id they have.
    type_id: Optional[str] = None
    # `retired`: hidden from the writable vocabulary, the extraction schema and search mentions;
    # its data is kept and materialized, and `type_restored` brings it back. Writes of a retired
    # type are refused at append (restore it first).
    retired: bool = False
    # cg80 (canongraph/core.py): `extract: false` — a QUIET type: live, writable (agents, tables,
    # the subject pass), shown and searchable like any other, but the bundled extractor does not
    # look for it in prose. The universal core keeps generic kinds (topic, task, place, document,
    # dataset) this way, so a memory tags only salient things. Read-side policy: excluded from the
    # fingerprint (the shape dict lists its fields explicitly) and omitted from a spec while True.
    extract: bool = True
    # `coercions`: property -> the coercion rule a `property_retyped` event recorded
    # ("strict" | "lenient"). Applied at MATERIALIZATION to every value of the property; a value
    # that fails is QUARANTINED (kept raw in `property_quarantine`, flagged) — never dropped.
    coercions: Dict[str, str] = {}
    # `property_ids`: property -> its lineage id, ONLY for properties whose current name differs
    # from the name they were first declared under (i.e. renamed ones). Feeds the proposal id's
    # content address so a re-extraction after a property rename collides with the original.
    property_ids: Dict[str, str] = {}

    def lineage_id(self) -> str:
        return self.type_id or self.key


class RelationshipDef(BaseModel):
    key: str                       # e.g. "targets"
    from_: str = Field(alias="from")   # entity key
    to: str                        # entity key
    rel_type: str                  # Neo4j rel type, e.g. "TARGETS"
    # One sentence describing the relationship, same role as EntityDef.description (D17).
    # Load-bearing for relation extraction specifically: D14 measured that GLiNER2's relation
    # quality depends heavily on the WORDING of the relation name — "is CEO of" worked perfectly
    # while "CEO of" produced a nonsense self-relation at 0.83 confidence. A description gives the
    # model the sentence the key alone cannot carry.
    description: str = ""
    properties: List[str] = []
    # Optional per-property Kùzu column type hint (property name -> one of STRING/DOUBLE/INT64/BOOL).
    # Default {} = all STRING (unchanged behavior). Neo4j ignores this — it stores native types.
    # This is what lets embedded named queries return numeric rel props as numbers, not strings.
    property_types: Dict[str, str] = {}
    # OPT-IN alternate rel_keys that canonicalize to THIS relationship at append time
    # ("works_at: [employed_by, member_of_company]"). Turns the hard rejection of an undeclared
    # rel_key (LogStoreBase._validate_event) into an auto-fix for the declared synonyms. Write
    # policy, excluded from `schema_fingerprint` (see EntityDef.synonyms for the reasoning).
    synonyms: List[str] = []
    # OPT-IN controlled VALUE vocabulary for EDGE properties (Task 5) — same semantics, same
    # append-time snap, same advisory `enum_warnings` as EntityDef.enums. Present for symmetry
    # because an edge property (`works_at.employment_type`) is exactly as prone to free-text
    # drift as a node property, and because a field pydantic would otherwise silently IGNORE on
    # a relationship def is the class of silent no-op this topology layer validates against
    # everywhere else. Relationships have no identity of their own, so the resolution-key
    # restriction that applies to entities has no analogue here.
    enums: Dict[str, List[str]] = {}
    # CanonGraph 2.3 (canongraph/conflicts): EXCLUSIVE — a source holds at most ONE current target
    # at a time (a person's current employer, an organization's parent, the one company a deal
    # targets). Two different current targets for one source is a conflict to surface; one
    # stated as past ("formerly", "joined from") is a change over time. Advisory metadata: it
    # constrains nothing on the write path and is excluded from the schema fingerprint.
    exclusive: bool = False
    # Graph 2.0 G3 (canongraph/shapes.py): CARDINALITY — at most `max_per_from` current edges of
    # this key leave one source (a person works_at <= 3 organizations; a product is owned_by one
    # unit), at most `max_per_to` arrive at one target. A finding that would exceed it is held in
    # the doubts queue with the reason. Domain / range are `from` / `to` (enforced at append).
    max_per_from: Optional[int] = None
    max_per_to: Optional[int] = None
    # Phase 4 lineage id (see EntityDef.type_id): the key this relationship was first declared
    # under. None means "same as `key`". Relationship rows are keyed by the CURRENT key (replay
    # translates historical rel_keys), so this only feeds the proposal id's content address.
    rel_id: Optional[str] = None
    property_ids: Dict[str, str] = {}

    model_config = {"populate_by_name": True}

    def lineage_id(self) -> str:
        return self.rel_id or self.key


class QueryDef(BaseModel):
    """A named, read-only query in the topology's catalog.

    Written DECLARATIVELY (`match` / `return` / `order_by` — see canongraph/query_dsl.py), which
    compiled to parameterized SQL. `cypher:` is the legacy form; the embedded backend refuses it
    with a message naming the declarative form.
    Exactly one of the two must be present."""
    id: str
    description: str = ""
    params: List[str] = []
    cypher: Optional[str] = None
    match: Optional[List[Dict[str, Any]]] = None
    return_: Optional[Dict[str, str]] = Field(default=None, alias="return")
    order_by: List[str] = []
    distinct: bool = False
    limit: Optional[int] = None

    model_config = {"populate_by_name": True}


class MetricDef(BaseModel):
    name: str
    unit: str = ""
    format: str = ""


class PruningRule(BaseModel):
    """One automated-pruning rule (Fable #20). Conservative by default: ``tier='exempt'`` means
    NEVER prune. A rule qualifies a fact as a pruning candidate primarily by age
    (``ttl_days`` — the observed_at/ts is older than the TTL); ``min_confidence`` and orphan status
    corroborate, and ``protect_verified`` shields human-confirmed facts. See
    docs/roadmap-automated-pruning.md §4."""
    ttl_days: Optional[float] = None          # age gate; None = no age-based selection
    tier: str = "exempt"                       # 'exempt' | 'soft' (demote) | 'hard' (gated purge)
    min_confidence: Optional[float] = None     # flag facts scored below this confidence
    protect_verified: bool = True              # never flag verified=true facts


class PruningPolicyDef(BaseModel):
    """Automated-pruning policy for a topology. ``default`` applies to any entity type without a
    specific ``entities`` entry; ``documents`` governs ingested documents. Everything is exempt by
    default — pruning is strictly opt-in per type. Deliberately EXCLUDED from
    ``schema_fingerprint`` (it does not affect projection shape), so adding it never invalidates an
    on-disk graph. Instance overrides live in profile.json; CG_PRUNE_* env wins over both."""
    default: PruningRule = Field(default_factory=PruningRule)
    entities: Dict[str, PruningRule] = {}      # keyed by entity type key
    documents: PruningRule = Field(default_factory=PruningRule)


class SpineDef(BaseModel):
    """Graph 2.0 D2 (canongraph/spine.py): the types that may be graph NODES (everything else is a
    searchable mention), the types admitted only through a relation (`place`), the relations that
    admit a neighbour (default: every declared relation between spine types), and the recurrence
    thresholds. Read-side policy: excluded from the fingerprint."""
    types: List[str] = []
    relation_only: List[str] = []
    relations: Optional[List[str]] = None
    recurs_min: int = 2
    records_min: int = 2
    # G1: per-type table-admission cap. A column naming more than this many distinct things is a
    # dataset (admits nothing); the global default is 60. A type whose lists are legitimately long
    # (a TSA schedule's services) raises its own: `admit_cap: {tsa_service: 200}`.
    admit_cap: Dict[str, int] = {}


class Topology(BaseModel):
    vertical: str
    spine: Optional[SpineDef] = None
    entities: List[EntityDef] = []
    relationships: List[RelationshipDef] = []
    queries: List["QueryDef"] = []
    metrics: List["MetricDef"] = []
    pruning: Optional[PruningPolicyDef] = None
    # Graph 2.0 P1: which prose-event schema this memory type declares (canongraph/prose_events.py);
    # read-side policy, not part of the fingerprint. None = deal_flow when a deal/opportunity type exists.
    event_schema: Optional[str] = None
    # G1: the prose-event schema by its other name (`prose_events: carve_out`); wins over
    # `event_schema` when both are set. Same read-side policy: not part of the fingerprint.
    prose_events: Optional[str] = None

    def entity(self, key: str) -> Optional[EntityDef]:
        return next((e for e in self.entities if e.key == key), None)

    def relationship(self, key: str) -> Optional[RelationshipDef]:
        return next((r for r in self.relationships if r.key == key), None)

    def query(self, query_id: str) -> Optional["QueryDef"]:
        return next((q for q in self.queries if q.id == query_id), None)

    def type_id_map(self) -> Dict[str, str]:
        """entity type key -> lineage type id, ONLY for types whose id differs from their key
        (renamed ones). `{}` for every never-renamed topology, which keeps minting byte-identical."""
        return {e.key: e.type_id for e in self.entities if e.type_id and e.type_id != e.key}

    def retired_types(self) -> frozenset:
        """Entity type keys hidden by a `type_retired` event (Phase 4)."""
        return frozenset(e.key for e in self.entities if e.retired)

    def coercion_map(self) -> Dict[str, Dict[str, tuple]]:
        """entity type key -> {property: (declared column type, coercion rule)} for the
        properties a `property_retyped` event put a coercion on."""
        return {e.key: {p: (e.property_types.get(p, "STRING"), rule)
                        for p, rule in e.coercions.items()}
                for e in self.entities if e.coercions}

    def store_kwargs(self) -> Dict[str, Any]:
        """Every topology-derived map a LogStore is constructed (or re-bound) with — ONE place, so
        the factory, a schema change's re-bind, and any direct constructor cannot drift."""
        return dict(resolution=self.resolution_map(),
                    entity_types=[e.key for e in self.entities],
                    relationships={r.key: (r.from_, r.to) for r in self.relationships},
                    personal_names=self.personal_name_map(),
                    property_synonyms=self.property_synonym_map(),
                    rel_synonyms=self.rel_synonym_map(),
                    entity_properties=self.entity_property_map(),
                    rel_properties=self.rel_property_map(),
                    entity_enums=self.entity_enum_map(),
                    rel_enums=self.rel_enum_map(),
                    type_ids=self.type_id_map(),
                    retired_types=self.retired_types(),
                    coercions=self.coercion_map())

    def resolution_map(self) -> Dict[str, List[str]]:
        """entity type key -> the property names that define its identity."""
        return {e.key: list(e.resolution_keys) for e in self.entities}

    def personal_name_map(self) -> Dict[str, List[str]]:
        """entity type key -> the identity properties whose values are PERSONAL names, for the
        types that OPT IN via `personal_name_keys`. Types that don't opt in are absent, so the
        default map is `{}` and identity derivation is byte-identical to before this feature."""
        return {e.key: list(e.personal_name_keys) for e in self.entities if e.personal_name_keys}

    def property_synonym_map(self) -> Dict[str, Dict[str, str]]:
        """entity type key -> {synonym: canonical property}, for the types that declare
        `synonyms`. Types without synonyms are absent, so the default map is `{}` and the
        append path is byte-identical to before this feature."""
        out: Dict[str, Dict[str, str]] = {}
        for e in self.entities:
            m = {s: canon for canon, alts in e.synonyms.items() for s in alts}
            if m:
                out[e.key] = m
        return out

    def rel_synonym_map(self) -> Dict[str, str]:
        """alternate rel_key -> the declared rel_key it canonicalizes to."""
        return {s: r.key for r in self.relationships for s in r.synonyms}

    def entity_enum_map(self) -> Dict[str, Dict[str, List[str]]]:
        """entity type key -> {property: [declared members]} (Task 5), for the types that declare
        `enums`. Types without enums are absent, so the default map is {} and the append path is
        byte-identical to before this feature."""
        return {e.key: {p: list(v) for p, v in e.enums.items() if v}
                for e in self.entities if e.enums}

    def rel_enum_map(self) -> Dict[str, Dict[str, List[str]]]:
        """rel_key -> {property: [declared members]} (Task 5). Same default-{} property as
        entity_enum_map."""
        return {r.key: {p: list(v) for p, v in r.enums.items() if v}
                for r in self.relationships if r.enums}

    def reference_map(self) -> Dict[str, List[ReferenceDef]]:
        """entity type key -> its declared references (Task 2). Types without references are
        absent, so the default map is {} and the ingest path is byte-identical to before this
        feature."""
        return {e.key: list(e.references) for e in self.entities if e.references}

    def entity_property_map(self) -> Dict[str, frozenset]:
        """entity type key -> its declared property names (properties ∪ resolution_keys ∪
        reference properties) — the vocabulary the unknown-property check (Task 3a-iii)
        validates against. Reference properties are INCLUDED: the flat shape is the intended
        wire format, so the advisory and CG_STRICT_PROPERTIES must accept them on every append
        path — including the CLI/store-direct paths that never expand."""
        return {e.key: (frozenset(e.properties) | frozenset(e.resolution_keys)
                        | frozenset(r.property for r in e.references))
                for e in self.entities}

    def rel_property_map(self) -> Dict[str, frozenset]:
        """rel_key -> its declared relationship property names."""
        return {r.key: frozenset(r.properties) for r in self.relationships}


def schema_fingerprint(topology: "Topology") -> str:
    """Stable 16-hex digest of everything that determines whether historical log data still
    projects under this topology: entity KEY (the durable `entity_type` in the event log, which
    keys the projection maps + `MENTIONS_{key}` tables) + label + property columns +
    property_types, and relationship KEY (`rel_key` in the log) + rel_type + endpoint labels +
    rel property columns + rel property_types. Used as the `schema_version` provenance stamp
    (Plan B2) so a captured fact records the schema it was captured under, and by the Kùzu store
    to refuse reopening under an incompatible topology. Deliberately excludes fields that don't
    affect projection compatibility (queries, resolution_keys, indexes). Also excluded: the
    Task 3a `synonyms` vocabulary (entity AND relationship) — synonyms are consumed ONLY at
    append time, before an event exists, so they change how NO stored event materializes or
    projects; including them would force a full graph rebuild every time a user teaches the
    schema a new alias, for zero integrity benefit. `references` (Task 2) is excluded for the
    SAME reason: it is consumed only at append (the ingest path expands the flat property into
    entity + relationship events BEFORE they exist in the log). A reference property was never
    a column (validation forbids it from `properties`), and the concept node/edge tables come
    from the `to` entity def and `rel` relationship def — both ALREADY fingerprinted — so the
    field itself changes zero projection shape. The one transition that does change shape (an
    existing flat property losing its column) can only happen via `promote_property`, which
    edits `properties` — which IS fingerprinted, forcing the rebuild through the migration
    protocol exactly where it belongs. `enums` (Task 5) is excluded on the SAME grounds once
    more: the column already exists (an enum may only be declared on a property that is ALREADY
    in `properties`, which IS fingerprinted), the members are values rather than schema, and the
    snap is consumed only at append — before an event exists — so it changes how NO stored event
    materializes or projects. Including it would force a full graph rebuild every time a user
    teaches the schema one more vocabulary member, for zero integrity benefit. The one field
    whose value-rewriting COULD have changed historical identity — an enum on a resolution key —
    is rejected outright by validate_topology, so this exclusion carries no hidden identity
    hazard. And, for the SAME
    reason `pruning` is excluded, the W3-10 `expected` / `expected_relationships` annotation:
    it declares an ANALYSIS norm for the `gaps()` read tool, creates no column or table and
    changes no projection shape, so adding it to a live topology must never invalidate an
    on-disk graph or force a rebuild. (The `shape` dict below lists its fields EXPLICITLY, so a
    new EntityDef field is excluded by construction — this note records that the exclusion is
    INTENDED, not accidental.) Lives here (dep-free)
    so both the topology-layer stamp and the Kùzu store share ONE definition without a circular
    import."""
    import hashlib
    import json
    shape = {
        "entities": sorted(
            [e.key, e.label, sorted(e.properties), dict(sorted(e.property_types.items()))]
            for e in topology.entities),
        "relationships": sorted(
            [r.key, r.rel_type,
             next((x.label for x in topology.entities if x.key == r.from_), r.from_),
             next((x.label for x in topology.entities if x.key == r.to), r.to),
             sorted(r.properties), dict(sorted(r.property_types.items()))]
            for r in topology.relationships),
    }
    return hashlib.sha256(json.dumps(shape, sort_keys=True).encode()).hexdigest()[:16]


import yaml


_KEYED = ("entities", "relationships", "queries", "metrics")


def _topology_file(ref: str, rel_to: str) -> str:
    """`extends: diligence` -> the bundled topology of that name; a path (relative to the extending
    file) -> that file."""
    import os
    here = os.path.dirname(os.path.abspath(rel_to))
    for cand in (os.path.join(here, ref), os.path.join(here, ref + ".yaml"),
                 os.path.join(os.path.dirname(os.path.abspath(__file__)), "topologies", ref + ".yaml")):
        if os.path.isfile(cand):
            return cand
    raise ValueError(f"topology {rel_to!r} extends {ref!r}, which was not found")


def _key_of(item) -> Optional[str]:
    return (item.get("key") or item.get("id") or item.get("name")) if isinstance(item, dict) else None


def merge_topology_data(base: dict, child: dict) -> dict:
    """G1: `child` EXTENDS `base` (both parsed YAML). Lists of entities / relationships / queries /
    metrics merge by key (a child entry with the same key replaces the base's, new ones follow);
    `spine` merges (types and relation_only union, `admit_cap` per type, scalars override); every
    other field of the child overrides."""
    out = dict(base)
    for k, v in child.items():
        if k == "extends":
            continue
        if k in _KEYED and isinstance(v, list):
            merged = list(out.get(k) or [])
            for item in v:
                kk = _key_of(item)
                at = next((i for i, x in enumerate(merged) if kk is not None and _key_of(x) == kk), None)
                if at is None:
                    merged.append(item)
                else:
                    merged[at] = item
            out[k] = merged
        elif k == "spine" and isinstance(v, dict) and isinstance(out.get("spine"), dict):
            sp = dict(out["spine"])
            for sk, sv in v.items():
                if sk in ("types", "relation_only") and isinstance(sv, list):
                    sp[sk] = list(dict.fromkeys([*(sp.get(sk) or []), *sv]))
                elif sk == "admit_cap" and isinstance(sv, dict):
                    sp[sk] = {**(sp.get(sk) or {}), **sv}
                else:
                    sp[sk] = sv
            out["spine"] = sp
        else:
            out[k] = v
    return out


def _load_data(path: str, _seen: tuple = ()) -> dict:
    import os
    real = os.path.realpath(path)
    if real in _seen:
        raise ValueError(f"topology extends itself: {path!r}")
    with open(path) as f:
        data = yaml.safe_load(f) or {}
    ref = data.get("extends") if isinstance(data, dict) else None
    if ref:
        if not isinstance(ref, str):
            raise ValueError(f"topology {path!r}: `extends` must be a topology name or path")
        base = _load_data(_topology_file(ref, path), _seen + (real,))
        data = merge_topology_data(base, data)
    return data


def load_topology(path: str) -> Topology:
    data = _load_data(path)
    t = Topology.model_validate(data)
    # Validate at the boundary so EVERY consumer (benchmark, query, projector) gets a
    # topology whose labels/rel_types are safe to interpolate into Cypher — not just the
    # projector. Fail fast rather than build a query from an unvalidated label.
    issues = validate_topology(t)
    if issues:
        raise ValueError(f"invalid topology {path!r}: {issues}")
    return t


import re
import unicodedata

# Anchored with \Z (not $) so a trailing newline is REJECTED: `$` matches just before a final
# `\n`, which would let a value like "Company\n" slip through validation before being
# interpolated into Cypher/DDL. \Z matches only at the very end of the string.
_KEY_RE = re.compile(r"^[a-z][a-z0-9_]*\Z")
_LABEL_RE = re.compile(r"^[A-Z][A-Za-z0-9]*\Z")
_REL_RE = re.compile(r"^[A-Z][A-Z0-9_]*\Z")
_PROP_RE = re.compile(r"^[a-z][a-z0-9_]*\Z")   # property names are interpolated into index DDL
# Kùzu column types allowed as property_types VALUES — these are interpolated verbatim into DDL,
# so the set is a strict allowlist (never derived from user text).
_KUZU_COL_TYPES = {"STRING", "DOUBLE", "INT64", "BOOL"}
# Phase 4 `property_retyped` coercion rules (see schema_log.coerce_value).
COERCION_RULES = frozenset({"strict", "lenient"})

# ── Task 5: the enum matching rule ───────────────────────────────────────────────────────
# Separators an enum value may spell differently without changing which member it names.
_ENUM_SEP_RE = re.compile(r"[\s_\-‐-―]+")


def enum_norm(value: str) -> str:
    """The comparison form of ONE enum value or member. `"Series A"`, `"series-a"`, `" SERIES  A "`
    and `"series_a"` all reduce to `"series_a"`; `"seriesa"` does NOT.

    EXACT-AFTER-NORMALIZATION, and nothing more. The rule is exactly four things: NFKC (so a
    fullwidth or decomposed spelling folds like every other identity path in this codebase),
    casefold, collapse of runs of whitespace / underscores / hyphens (ASCII and the Unicode dash
    block) to a single separator, and strip. There is deliberately NO fuzzy/edit-distance
    matching: an enum snap REWRITES the value stored in an append-only log, so a near-miss that
    snapped would be a silently wrong fact — strictly worse than the free-text drift this exists
    to prevent. Anything that does not match exactly under this rule is out-of-enum: stored as
    written, reported as an advisory `enum_warnings` entry. (The advisory MAY use fuzzy scoring
    for its `did_you_mean` hint — a hint changes no data.)

    Lives here, next to `schema_fingerprint`, for the same reason: dep-free, so validate_topology's
    ambiguity check and LogStoreBase's append-time snap share ONE definition of the rule and can
    never disagree about which values collide."""
    folded = unicodedata.normalize("NFKC", str(value)).casefold()
    return "_".join(p for p in _ENUM_SEP_RE.split(folded) if p)


# ── Read-only shape guard for named queries (Item 1, secondary layer) ────────────────────
# The `query` MCP tool runs a topology-declared named query's Cypher. The PRIMARY read-only
# enforcement is a Neo4j READ transaction (Neo4jGraphStore.run_read_query) — Neo4j itself
# refuses any write clause. Kùzu has no read-only transaction mode, so THIS guard is the real
# enforcement on the embedded backend, and it also runs at validate_topology time so a
# write-clause named query fails at load / `canongraph doctor` on both backends.
#
# This is a GUARD, not a full Cypher parser. It is deliberately CONSERVATIVE to avoid
# false-positives on legitimate reads: string literals / backtick-quoted identifiers /
# comments are stripped first (so a keyword inside quoted text never trips it), and a keyword
# used as a PROPERTY name (a token right after `.`) or a map key (a token right before `:`) is
# ignored — only standalone clause keywords count.

# Clause keywords that MUTATE the graph or perform I/O. `DETACH DELETE` is covered by DELETE.
# The first group is Cypher (Neo4j + Kùzu); the second is Kùzu's write/IO surface — Kùzu
# executes these via conn.execute() and, unlike Neo4j, has NO read-only transaction mode, so
# this blocklist is the real enforcement on the embedded backend. COPY (bulk load / `COPY ... TO`
# exfil), ALTER (schema mutation), LOAD FROM (scan external files), INSTALL (extensions),
# ATTACH/USE (mount + switch databases), IMPORT/EXPORT DATABASE (bulk dump/restore).
_WRITE_CLAUSES = {"CREATE", "MERGE", "SET", "DELETE", "REMOVE", "DROP",
                  "COPY", "ALTER", "LOAD", "INSTALL", "ATTACH", "USE", "IMPORT", "EXPORT"}
# A read body's FIRST clause keyword must be one of these. CALL is allowed here only as a
# `CALL { ... }` read subquery; a bare `CALL proc(...)` is rejected in the write scan below.
_READ_FIRST = {"MATCH", "OPTIONAL", "WITH", "UNWIND", "RETURN", "CALL"}
_WORD_RE = re.compile(r"\w+")


def _strip_cypher_noise(body: str) -> str:
    """Blank out string literals ('...', "..."), backtick-quoted identifiers (`...`), and
    comments (// line, /* block */) so a clause-keyword scan can't be fooled by a keyword that
    appears inside quoted text or a comment. Each is replaced by a space to preserve token
    boundaries."""
    out = []
    i, n = 0, len(body)
    while i < n:
        c = body[i]
        if c == "/" and i + 1 < n and body[i + 1] == "/":          # line comment
            j = body.find("\n", i)
            i = n if j == -1 else j
            out.append(" ")
            continue
        if c == "/" and i + 1 < n and body[i + 1] == "*":          # block comment
            j = body.find("*/", i + 2)
            i = n if j == -1 else j + 2
            out.append(" ")
            continue
        if c in ("'", '"', "`"):                                    # quoted string / identifier
            quote = c
            i += 1
            while i < n:
                if body[i] == "\\" and quote != "`":                # backtick ids have no escapes
                    i += 2
                    continue
                if body[i] == quote:
                    i += 1
                    break
                i += 1
            out.append(" ")
            continue
        out.append(c)
        i += 1
    return "".join(out)


def check_read_shape(cypher: str) -> Optional[str]:
    """Return None if `cypher` looks like a read-only query body, else a human-readable reason.

    Conservative guard (see the module comment above): the FIRST clause keyword must be a read
    keyword (MATCH / OPTIONAL MATCH / WITH / UNWIND / RETURN / CALL {), and no top-level write /
    IO clause (CREATE / MERGE / SET / DELETE / DETACH DELETE / REMOVE / DROP, plus the Kùzu
    write/IO keywords COPY / ALTER / LOAD / INSTALL / ATTACH / USE / IMPORT / EXPORT) or bare
    procedure CALL may appear. Keywords inside string literals/comments, or used as property
    names (`c.deleted`) or map keys (`{set: 1}`), are ignored — only standalone clause keywords
    count. Not a full parser; the Neo4j READ transaction is the authoritative enforcement there.

    P0a: Kùzu executes multiple ';'-separated statements in ONE conn.execute(), so a body that
    STARTS with a read clause but hides a second write/IO statement (e.g. `... RETURN n ; COPY
    (...) TO '/tmp/exfil.csv'`) would otherwise reach the write path. A named query is
    single-statement by design, so we REJECT any top-level ';' outright, and — belt-and-suspenders
    — apply the read-first check to EACH statement."""
    stripped = _strip_cypher_noise(cypher)
    matches = list(_WORD_RE.finditer(stripped))
    if not matches:
        return "empty query body"

    def _is_ignored(m, text) -> bool:
        # token used as a property name (preceded by '.') or a map key (followed by ':', but not
        # '::' which is a type predicate) is NOT a clause keyword.
        start, end = m.start(), m.end()
        if start > 0 and text[start - 1] == ".":
            return True
        stripped_rest = text[end:].lstrip()
        if stripped_rest.startswith(":") and not stripped_rest.startswith("::"):
            return True
        return False

    # (1) Multi-statement rejection. Split the noise-stripped body on ';' (comments/strings/
    # backticks are already blanked, so no ';' inside quotes/comments survives here). A named
    # query is single-statement, so more than one non-empty statement — including a read-then-write
    # pair like `... RETURN n ; COPY (...) TO ...` — is illegitimate and rejected.
    statements = [s for s in stripped.split(";") if s.strip()]
    if len(statements) > 1:
        return ("query body has multiple statements (a ';'-separated statement) — named queries "
                "must be a single read statement")

    # (2) Per-statement read-first check (belt-and-suspenders behind (1)): each non-empty
    # statement's leading clause keyword must be a read keyword.
    for stmt in statements:
        stmt_matches = list(_WORD_RE.finditer(stmt))
        if not stmt_matches:
            continue
        first = stmt_matches[0]
        if _is_ignored(first, stmt) or first.group(0).upper() not in _READ_FIRST:
            return (f"query must start with a read clause "
                    f"(MATCH/OPTIONAL MATCH/WITH/UNWIND/RETURN/CALL {{), got {first.group(0)!r}")

    # (3) No write/IO clause or bare procedure CALL anywhere in the body.
    for m in matches:
        if _is_ignored(m, stripped):
            continue
        word = m.group(0).upper()
        if word in _WRITE_CLAUSES:
            return f"query contains a write clause {word!r} (named queries must be read-only)"
        if word == "CALL":
            # `CALL { ... }` is a read subquery (allowed); `CALL proc(...)` is a procedure call.
            if not stripped[m.end():].lstrip().startswith("{"):
                return "query contains a procedure CALL (named queries must be read-only)"
    return None


def _enum_member_issues(members, where: str) -> List[str]:
    """Validate ONE enum's member list (Task 5). Shared by the entity and relationship checks.

    Members are DATA, not identifiers — they reach the graph only as bound query parameters
    (kuzu_graph_store binds `n.{p} = ${p}`), never interpolated — so there is deliberately no
    snake_case restriction: the topology author picks the spelling that gets stored. What IS
    rejected is anything that makes the snap ill-defined:
      * an empty list — it would make EVERY value out-of-enum, which is never what an author
        meant to declare;
      * a non-string or blank member — there is nothing to match against;
      * two members that COLLIDE under `enum_norm` ("series_a" and "Series A", or "series-a") —
        the snap would then depend on declaration order, and the loser's spelling could never
        be written at all.
    Note the collision check uses the exact function the append path uses, so validation and
    runtime can never disagree about which members are distinguishable."""
    issues: List[str] = []
    if not members:
        issues.append(f"enums {where} declares no members — an empty set makes every value "
                      f"out-of-enum")
        return issues
    seen: Dict[str, str] = {}
    for m in members:
        if not isinstance(m, str) or not m.strip():
            issues.append(f"enums {where} has an empty or non-string member {m!r}")
            continue
        norm = enum_norm(m)
        if norm in seen and seen[norm] != m:
            issues.append(
                f"enums {where}: members {seen[norm]!r} and {m!r} are indistinguishable "
                f"(both normalize to {norm!r}) — one of them could never be written")
        seen[norm] = m
    return issues


def validate_topology(t: Topology) -> List[str]:
    """Return a list of human-readable issue strings (empty = valid)."""
    issues: List[str] = []
    keys = set()
    for e in t.entities:
        if not _KEY_RE.match(e.key):
            issues.append(f"entity key invalid (must be snake_case): {e.key!r}")
        if not _LABEL_RE.match(e.label):
            issues.append(f"entity label invalid (must be PascalCase): {e.label!r}")
        if e.key in keys:
            issues.append(f"duplicate entity key: {e.key!r}")
        keys.add(e.key)
        # Property names reach Cypher via generated index DDL, so they must be safe to interpolate.
        for p in list(e.properties) + list(e.resolution_keys) + list(e.indexes):
            if not _PROP_RE.match(p):
                issues.append(f"property name invalid (must be snake_case): {p!r} on {e.key!r}")
        # single_valued (W3-11) is advisory metadata read by the `contradictions` radar, but a name
        # that isn't a declared property is a silent no-op — catch the typo at load/doctor time.
        for p in e.single_valued:
            if not _PROP_RE.match(p):
                issues.append(f"single_valued name invalid (must be snake_case): {p!r} on {e.key!r}")
            elif p not in e.properties:
                issues.append(f"single_valued entry {p!r} not a declared property of {e.key!r}")
        # property_descriptions describe DECLARED properties; a key naming anything else is a
        # typo that would silently never reach a prompt.
        for p, d in e.property_descriptions.items():
            if p not in e.properties:
                issues.append(f"property_descriptions entry {p!r} not a declared property of {e.key!r}")
            elif not isinstance(d, str) or not d.strip():
                issues.append(f"property_descriptions[{p!r}] on {e.key!r} must be a non-empty string")
        # personal_name_keys only makes sense for properties that PARTICIPATE in identity — a
        # non-identity property is never fed to derive_key, so listing one is a silent no-op the
        # author would never notice. Reject it at load / `canongraph doctor` instead.
        for p in e.personal_name_keys:
            if not _PROP_RE.match(p):
                issues.append(
                    f"personal_name_keys name invalid (must be snake_case): {p!r} on {e.key!r}")
            elif p not in e.resolution_keys:
                issues.append(
                    f"personal_name_keys entry {p!r} on {e.key!r} is not one of its "
                    f"resolution_keys {list(e.resolution_keys)}")
        # synonyms (Task 3a): each canonical must be a declared property; each alternate must
        # be snake_case (it is compared against payload keys and interpolated into error/warning
        # text), must NOT itself be a declared property (ambiguous: is 'title' real or an
        # alias?), and must map to exactly ONE canonical within the type. Reference properties
        # (Task 2) count as declared here: a reference prop is a LEGAL synonym canonical
        # ("sector: [industry]" folds, then expands), and a synonym alternate colliding with a
        # reference prop is rejected by the same `s in declared_props` check below.
        declared_props = (set(e.properties) | set(e.resolution_keys)
                          | {r.property for r in e.references})
        seen_alts: Dict[str, str] = {}
        for canon, alts in e.synonyms.items():
            if canon not in declared_props:
                issues.append(f"synonyms canonical {canon!r} not a declared property of {e.key!r}")
            for s in alts:
                if not _PROP_RE.match(s):
                    issues.append(f"synonym invalid (must be snake_case): {s!r} on {e.key!r}")
                if s in declared_props:
                    issues.append(
                        f"synonym {s!r} on {e.key!r} is itself a declared property — a key "
                        f"cannot be both real and an alias")
                elif s == canon:
                    issues.append(f"synonym {s!r} on {e.key!r} maps to itself")
                if s in seen_alts and seen_alts[s] != canon:
                    issues.append(
                        f"synonym {s!r} on {e.key!r} maps to both {seen_alts[s]!r} and {canon!r}")
                seen_alts[s] = canon
        # property_types: keys must be declared properties (and safe to interpolate); values are
        # interpolated verbatim into column DDL, so restrict them to the Kùzu type allowlist.
        for p, tname in e.property_types.items():
            if not _PROP_RE.match(p):
                issues.append(f"property_types name invalid (must be snake_case): {p!r} on {e.key!r}")
            elif p not in e.properties:
                issues.append(f"property_types key {p!r} not a declared property of {e.key!r}")
            if tname not in _KUZU_COL_TYPES:
                issues.append(
                    f"property_types type {tname!r} for {p!r} on {e.key!r} not allowed "
                    f"(must be one of {sorted(_KUZU_COL_TYPES)})")
        # coercions (Phase 4, written by `property_retyped`): a rule on an undeclared property is
        # a silent no-op, and an unknown rule name would be ignored at materialization.
        for p, rule in e.coercions.items():
            if p not in e.properties:
                issues.append(f"coercions key {p!r} not a declared property of {e.key!r}")
            if rule not in COERCION_RULES:
                issues.append(f"coercion rule {rule!r} for {p!r} on {e.key!r} not one of "
                              f"{sorted(COERCION_RULES)}")
        # enums (Task 5): the controlled VALUE vocabulary. Validated hard here because every
        # failure mode is otherwise a SILENT no-op — an enum on a key that is never written
        # simply never fires, and the author would never notice.
        #
        # Two placement restrictions, both load-bearing:
        #   * NOT a resolution key. Identity already has its own normalization layer
        #     (_normalize: NFKC + casefold + whitespace-collapse, plus the opted-in
        #     personal_name_keys fold), and — decisively — relationship/alias/merge ENDPOINT keys
        #     never pass through payload-property canonicalization at all. An enum on identity
        #     would therefore rewrite the node's key ("Series A" -> "series_a", identity
        #     "series_a") while an edge naming the same thing kept deriving "series a", fracturing
        #     nodes from the edges that point at them. Trim/whitespace normalization is safe on
        #     identity precisely because it is a no-op under _normalize; an enum snap is not.
        #   * NOT a `references` property. That value becomes its own NODE, keyed by the target
        #     type's resolution key — which, by the rule above, may not carry an enum either.
        #     Snapping the flat value here would move the concept node's identity without moving
        #     the edge's to_key, the same fracture by another route.
        ref_props = {r.property for r in e.references}
        for p, members in e.enums.items():
            if not _PROP_RE.match(p):
                issues.append(f"enums name invalid (must be snake_case): {p!r} on {e.key!r}")
                continue
            if p in ref_props:
                issues.append(
                    f"enums entry {p!r} on {e.key!r} is a reference property — its value becomes "
                    f"a node of type {next(r.to for r in e.references if r.property == p)!r}; "
                    f"declare the controlled vocabulary on that type instead")
            elif p not in e.properties:
                issues.append(f"enums key {p!r} not a declared property of {e.key!r}")
            elif p in e.resolution_keys:
                issues.append(
                    f"enums entry {p!r} on {e.key!r} is a resolution key — an enum rewrites the "
                    f"stored value, which would move this entity's identity while relationship "
                    f"endpoint keys (which never pass through property canonicalization) kept "
                    f"deriving the old one. Identity is already case/whitespace-normalized; "
                    f"enums are for non-identity properties")
            # An enum is a STRING vocabulary. Declaring one on a DOUBLE/INT64/BOOL column would
            # store the member fine in the log and then blow up at graph write, where _coerce
            # turns the declared column type into float()/int()/bool() of the member — a
            # load-time issue is far better than a projection crash mid-ingest.
            tname = e.property_types.get(p)
            if tname is not None and tname != "STRING":
                issues.append(
                    f"enums entry {p!r} on {e.key!r} is declared {tname} in property_types — "
                    f"enum members are strings; use STRING (the default) for an enum column")
            issues.extend(_enum_member_issues(members, f"{p!r} on {e.key!r}"))
        # display_property guardrail: the declared human-facing label must be a real property and
        # must NOT be part of identity — a renameable field in resolution_keys means "renaming" it
        # actually mints a new entity (the PI-3 footgun). Separate identity (a slug/id) from display.
        if e.display_property is not None:
            if e.display_property not in e.properties:
                issues.append(
                    f"display_property {e.display_property!r} is not a declared property of {e.key!r}")
            if e.display_property in e.resolution_keys:
                issues.append(
                    f"display_property {e.display_property!r} must not be in resolution_keys on "
                    f"{e.key!r} — a mutable display field cannot be part of identity; give {e.key!r} "
                    f"a separate identity property (a slug/id) and keep {e.display_property!r} as the "
                    f"renameable label")
        # W3-10 `expected`: names a DECLARED property, so a typo fails at load / `doctor` rather
        # than silently declaring a norm on a property that can never be present.
        for p in e.expected:
            if not _PROP_RE.match(p):
                issues.append(f"expected name invalid (must be snake_case): {p!r} on {e.key!r}")
            elif p not in e.properties:
                issues.append(f"expected {p!r} is not a declared property of {e.key!r}")
    rkeys = set()
    for r in t.relationships:
        if not _REL_RE.match(r.rel_type):
            issues.append(f"rel_type invalid (must be UPPER_SNAKE): {r.rel_type!r}")
        if r.key in rkeys:
            issues.append(f"duplicate relationship key: {r.key!r}")
        rkeys.add(r.key)
        if t.entity(r.from_) is None:
            issues.append(f"relationship {r.key!r} 'from' references unknown entity: {r.from_!r}")
        if t.entity(r.to) is None:
            issues.append(f"relationship {r.key!r} 'to' references unknown entity: {r.to!r}")
        # Relationship property names reach Cypher/DDL via interpolation (declared rel columns
        # and `r.{p}` SET clauses), so they must be safe to interpolate too.
        for p in r.properties:
            if not _PROP_RE.match(p):
                issues.append(f"rel property name invalid (must be snake_case): {p!r} on {r.key!r}")
        # rel property_types: keys must be declared rel properties (and safe to interpolate); values
        # are interpolated verbatim into rel column DDL, so restrict them to the Kùzu type allowlist.
        for p, tname in r.property_types.items():
            if not _PROP_RE.match(p):
                issues.append(f"rel property_types name invalid (must be snake_case): {p!r} on {r.key!r}")
            elif p not in r.properties:
                issues.append(f"rel property_types key {p!r} not a declared property of {r.key!r}")
            if tname not in _KUZU_COL_TYPES:
                issues.append(
                    f"rel property_types type {tname!r} for {p!r} on {r.key!r} not allowed "
                    f"(must be one of {sorted(_KUZU_COL_TYPES)})")
        # rel enums (Task 5): same rules as entity enums minus the identity restriction — an
        # edge has no resolution keys, so there is no endpoint-key desync to guard against.
        for p, members in r.enums.items():
            if not _PROP_RE.match(p):
                issues.append(f"rel enums name invalid (must be snake_case): {p!r} on {r.key!r}")
                continue
            if p not in r.properties:
                issues.append(f"rel enums key {p!r} not a declared property of {r.key!r}")
            tname = r.property_types.get(p)
            if tname is not None and tname != "STRING":
                issues.append(
                    f"rel enums entry {p!r} on {r.key!r} is declared {tname} in property_types — "
                    f"enum members are strings; use STRING (the default) for an enum column")
            issues.extend(_enum_member_issues(members, f"{p!r} on {r.key!r}"))
    # relationship synonyms (Task 3a): snake_case, never colliding with a declared rel key
    # (ambiguity: is 'works_at' real or an alias?) and never claimed by two relationships.
    rel_alt_owner: Dict[str, str] = {}
    for r in t.relationships:
        for s in r.synonyms:
            if not _KEY_RE.match(s):
                issues.append(f"rel synonym invalid (must be snake_case): {s!r} on {r.key!r}")
            if s in rkeys:
                issues.append(
                    f"rel synonym {s!r} on {r.key!r} is itself a declared relationship key")
            if s in rel_alt_owner and rel_alt_owner[s] != r.key:
                issues.append(
                    f"rel synonym {s!r} claimed by both {rel_alt_owner[s]!r} and {r.key!r}")
            rel_alt_owner[s] = r.key
    # W3-10 `expected_relationships`: checked AFTER the relationship loop so every rel def is
    # known. Each name must be a declared relationship key with THIS entity type at one endpoint
    # — a rel that can never touch the type would declare an unsatisfiable norm.
    for e in t.entities:
        for rk in e.expected_relationships:
            if not _KEY_RE.match(rk):
                issues.append(
                    f"expected_relationships key invalid (must be snake_case): {rk!r} on {e.key!r}")
                continue
            touching = [r for r in t.relationships
                        if r.key == rk and (r.from_ == e.key or r.to == e.key)]
            if not touching:
                issues.append(
                    f"expected_relationships {rk!r} on {e.key!r} is not a declared relationship "
                    f"with {e.key!r} at either endpoint")
    # references (Task 2): checked AFTER the relationship loop so every rel def is known.
    # A reference property must be snake_case, must not be identity (an event's identity can
    # never be expanded away into an edge), must not simultaneously be a flat column, and must
    # not be claimed twice. The target must be a declared SINGLE-resolution-key entity type (a
    # concept node minted from one scalar value needs exactly one identity property), and `rel`
    # must be a declared relationship whose endpoints are exactly self -> target. Type-level
    # cycles/self-references (company.parent -> company) are deliberately LEGAL: expansion is a
    # single pass over the client batch and minted concept events carry only the target's
    # resolution key, so they can never themselves match a reference property.
    for e in t.entities:
        flat = set(e.properties)
        seen_ref = set()
        for ref in e.references:
            if not _PROP_RE.match(ref.property):
                issues.append(
                    f"reference property invalid (must be snake_case): {ref.property!r} on {e.key!r}")
                continue
            if ref.property in e.resolution_keys:
                issues.append(
                    f"reference property {ref.property!r} on {e.key!r} is a resolution key — "
                    f"identity cannot be expanded away into an edge")
            elif ref.property in flat:
                issues.append(
                    f"reference property {ref.property!r} on {e.key!r} is also a declared "
                    f"property — a key cannot be both a flat column and a reference "
                    f"(promote_property converts an existing property)")
            if ref.property in seen_ref:
                issues.append(f"duplicate reference for property {ref.property!r} on {e.key!r}")
            seen_ref.add(ref.property)
            target = t.entity(ref.to)
            if target is None:
                issues.append(
                    f"reference {ref.property!r} on {e.key!r} targets unknown entity type {ref.to!r}")
            elif len(target.resolution_keys) != 1:
                issues.append(
                    f"reference {ref.property!r} on {e.key!r} targets {ref.to!r}, whose identity "
                    f"is composite ({list(target.resolution_keys)}) — a concept node minted from "
                    f"one value needs a single resolution key")
            rdef = t.relationship(ref.rel)
            if rdef is None:
                issues.append(
                    f"reference {ref.property!r} on {e.key!r} names undeclared relationship {ref.rel!r}")
            elif (rdef.from_, rdef.to) != (e.key, ref.to):
                issues.append(
                    f"reference {ref.property!r} on {e.key!r}: relationship {ref.rel!r} is declared "
                    f"{rdef.from_}->{rdef.to}, but this reference needs {e.key}->{ref.to}")
    qids = set()
    for q in t.queries:
        if not _KEY_RE.match(q.id):
            issues.append(f"query id invalid (must be snake_case): {q.id!r}")
        if q.id in qids:
            issues.append(f"duplicate query id: {q.id!r}")
        qids.add(q.id)
        if (q.cypher is None) == (q.match is None):
            issues.append(f"query {q.id!r} must define exactly one of `match` (declarative) or "
                          f"`cypher` (legacy, server backend only)")
            continue
        if q.cypher is not None:
            # A legacy named query is run by the read-only `query` tool, so its body must be
            # read-only. Reject a write-clause (or bare procedure-call) body at load / doctor.
            # (Neo4j additionally enforces this at execution via a READ transaction.)
            reason = check_read_shape(q.cypher)
            if reason:
                issues.append(f"query {q.id!r} is not read-only: {reason}")
            continue
        # Declarative: validated STRUCTURALLY against this topology (types, rel keys and their
        # declared direction, declared properties, declared params). There is no write syntax to
        # check for — the DSL cannot express one.
        from .query_dsl import QuerySpecError, parse, query_spec
        try:
            parse(query_spec(q), t)
        except QuerySpecError as e:
            issues.append(f"query {q.id!r}: {e}")
    if t.pruning is not None:
        valid_tiers = {"exempt", "soft", "hard"}

        def _check_rule(rule, where):
            if rule.tier not in valid_tiers:
                issues.append(
                    f"pruning {where}: tier {rule.tier!r} invalid "
                    f"(must be one of {sorted(valid_tiers)})")
            if rule.ttl_days is not None and rule.ttl_days < 0:
                issues.append(f"pruning {where}: ttl_days must be >= 0, got {rule.ttl_days}")
            if rule.min_confidence is not None and not (0.0 <= rule.min_confidence <= 1.0):
                issues.append(
                    f"pruning {where}: min_confidence must be in [0.0, 1.0], "
                    f"got {rule.min_confidence}")

        _check_rule(t.pruning.default, "default")
        _check_rule(t.pruning.documents, "documents")
        for etype, rule in t.pruning.entities.items():
            if t.entity(etype) is None:
                issues.append(f"pruning references unknown entity type: {etype!r}")
            _check_rule(rule, f"entities.{etype!r}")
    issues += _shape_issues(t)
    return issues


VALUE_TYPES = frozenset({"text", "number", "integer", "percent", "year", "date", "url", "email",
                         "money", "identifier"})


def _shape_issues(t: "Topology") -> List[str]:
    """Graph 2.0 D2/G3: the spine and the shapes name declared things (a typo is a silent no-op)."""
    issues: List[str] = []
    for e in t.entities:
        for p in e.required:
            if p not in e.properties:
                issues.append(f"required entry {p!r} not a declared property of {e.key!r}")
        for p, vt in e.value_types.items():
            if p not in e.properties:
                issues.append(f"value_types entry {p!r} not a declared property of {e.key!r}")
            if vt not in VALUE_TYPES:
                issues.append(f"value_types {p!r} on {e.key!r}: unknown kind {vt!r} "
                              f"(one of {sorted(VALUE_TYPES)})")
    for r in t.relationships:
        for f in ("max_per_from", "max_per_to"):
            v = getattr(r, f)
            if v is not None and v < 1:
                issues.append(f"{f} on {r.key!r} must be >= 1, got {v}")
    if t.spine is not None:
        # a spine type the topology does not declare (yet) is allowed: a pack may add it later
        # (`universal` lists `product`, which the product pack brings); it is ignored until then
        for k in list(t.spine.types) + list(t.spine.relation_only) + list(t.spine.relations or []):
            if not _KEY_RE.match(k):
                issues.append(f"spine entry invalid (must be snake_case): {k!r}")
        if t.spine.recurs_min < 1 or t.spine.records_min < 1:
            issues.append("spine recurs_min / records_min must be >= 1")
    return issues


def validate_queries_for_columns(queries, columns_by_label):
    """queries: list of (id, cypher). columns_by_label: {Label: set(prop)}.
    Returns human-readable issue strings for any <var>.<prop> that references a property not
    declared for the var's matched label. Used to reject embedded-unsupported topology queries
    at load (Kùzu errors on undeclared-property access; Neo4j silently returns null)."""
    issues = []
    for qid, cypher in queries:
        if not cypher:
            continue   # a declarative query: validate_topology checks its columns structurally
        binds = dict(re.findall(r"\(\s*(\w+)\s*:\s*(\w+)", cypher))  # var -> Label
        for var, prop in re.findall(r"\b(\w+)\.(\w+)\b", cypher):
            label = binds.get(var)
            if label and label in columns_by_label and prop not in columns_by_label[label]:
                issues.append(f"query {qid!r}: {var}.{prop} not a declared column of {label}")
    return issues
