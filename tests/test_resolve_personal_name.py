"""Personal-name identity folding (W4-14 part A).

"Smith, John" and "John Smith" are one person — the duplicate class every CSV/CRM "Last, First"
export produces. The fold is OPT-IN per entity type via the topology's `personal_name_keys`,
because organization names legitimately carry commas ("Acme, Inc.", "Smith, Jones & Co") and
reordering those would FABRICATE an identity.

The critical property these tests pin is BACK-COMPAT: `derive_key`/`_natural_key` feed the
materialized `natural_key` column and the `entity_identifier` registry, so a normalization change
can orphan already-stored entities. Two things make that safe here:
  1. a type that does NOT opt in derives byte-identical keys (default => the feature is inert), and
  2. an opted-in type still derives byte-identical keys for every value WITHOUT a comma,
so an existing memory keeps resolving. Only comma-bearing values under an opted-in type change,
and for those the documented migration is `canongraph rebuild` (the log is the source of truth;
a full replay re-derives every key and folds the duplicates) — exercised below.
"""

import pytest

from canongraph.backends.log_base import LogStoreBase
from canongraph.topology import Topology, load_topology, validate_topology


# ── topology plumbing ────────────────────────────────────────────────────────────────────────

def _bind(store, *, personal_names):
    """Rebind an open log store to a person/organization topology, with or without the opt-in.
    Rebinding (rather than opening a second store) is exactly the "same data, new topology"
    situation an operator creates by editing their profile's topology.yaml."""
    store._init_identity(
        {"person": ["name"], "organization": ["name"], "project": ["name"],
         "implementation": ["capability", "project"]},
        ["person", "organization", "project", "implementation"],
        {"member_of": ("person", "organization")},
        personal_names=personal_names)
    return store


@pytest.fixture()
def people(log_store):
    """The `log_store` conformance fixture (Postgres + SQLite) bound to an OPTED-IN person type."""
    return _bind(log_store, personal_names={"person": ["name"]})


@pytest.fixture()
def people_legacy(log_store):
    """The same store bound WITHOUT the opt-in — i.e. an existing profile's topology."""
    return _bind(log_store, personal_names=None)


# ── the fold itself (pure, no store) ─────────────────────────────────────────────────────────

@pytest.mark.parametrize("raw,folded", [
    ("Smith, John", "john smith"),
    ("SMITH,JOHN", "john smith"),
    ("  Smith ,  John  ", "john smith"),
    ("O'Brien, Sean", "sean o'brien"),
    ("Van Der Berg, Jan", "jan van der berg"),
    ("García, María", "maría garcía"),
    ("Smith, John Q.", "john q. smith"),
])
def test_inverted_personal_names_fold(raw, folded):
    assert LogStoreBase._fold_personal_name(LogStoreBase._normalize(raw)) == folded


@pytest.mark.parametrize("raw", [
    "Acme, Inc.",                 # legal suffix -> an organization, not "Last, First"
    "Smith, Jones & Co",          # '&' + org marker
    "Smith, Jones and Partners",
    "Hooli, LLC",
    "Stanford, University",
    "Smith, John, Jr.",           # two commas: a suffix list, not an inversion
    ", John",                     # empty side
    "Smith,",
    "John Smith",                 # no comma: nothing to do
    "Ridgeline Capital Partners, Global Infrastructure Advisory Group",   # too many tokens
    "4471, ticket",               # not name-shaped
    "name=smith, john",           # an ALREADY-DERIVED key must never be reordered
])
def test_dangerous_or_inapplicable_values_are_left_alone(raw):
    norm = LogStoreBase._normalize(raw)
    assert LogStoreBase._fold_personal_name(norm) == norm


def test_fold_is_idempotent():
    once = LogStoreBase._fold_personal_name(LogStoreBase._normalize("Smith, John"))
    assert LogStoreBase._fold_personal_name(once) == once


# ── topology opt-in ──────────────────────────────────────────────────────────────────────────

def test_personal_name_map_is_empty_by_default():
    """Every type that does not opt in is absent, so the default map is {} — the feature is
    inert for any topology that predates it."""
    t = load_topology("topologies/buyout-pe.yaml")
    assert t.personal_name_map() == {}


def test_bundled_personal_topology_opts_person_in_but_not_organization():
    t = load_topology("canongraph/default_topology.yaml")
    assert t.personal_name_map() == {"person": ["name"]}
    assert t.entity("organization").personal_name_keys == []


def test_personal_name_keys_must_be_resolution_keys():
    t = Topology.model_validate({
        "vertical": "x",
        "entities": [{"key": "person", "label": "Person", "properties": ["name", "email"],
                      "resolution_keys": ["name"], "personal_name_keys": ["email"]}]})
    issues = validate_topology(t)
    assert any("personal_name_keys" in i and "resolution_keys" in i for i in issues)


def test_personal_name_keys_excluded_from_schema_fingerprint():
    """It's a resolution POLICY field, like resolution_keys — it must not invalidate an
    on-disk graph projection (which is keyed on projection SHAPE)."""
    from canongraph.topology import schema_fingerprint
    base = {"vertical": "x", "entities": [
        {"key": "person", "label": "Person", "properties": ["name"], "resolution_keys": ["name"]}]}
    opted = {"vertical": "x", "entities": [
        {"key": "person", "label": "Person", "properties": ["name"], "resolution_keys": ["name"],
         "personal_name_keys": ["name"]}]}
    assert (schema_fingerprint(Topology.model_validate(base))
            == schema_fingerprint(Topology.model_validate(opted)))


# ── store-level: the intended equivalence folds (both backends) ──────────────────────────────

def test_reordered_person_names_resolve_to_one_entity(people):
    people.append_events([
        {"kind": "entity", "entity_type": "person", "entity_key": "John Smith",
         "payload": {"properties": {"name": "John Smith", "role": "CFO"}}},
        {"kind": "entity", "entity_type": "person", "entity_key": "Smith, John",
         "payload": {"properties": {"name": "Smith, John", "email": "js@example.com"}}},
    ])
    people.replay()
    persons = [e for e in people.current_entities() if e["entity_type"] == "person"]
    assert len(persons) == 1, f"expected one folded person, got {persons}"
    # Both spellings resolve to it, and the two events' properties merged onto ONE entity.
    eid = persons[0]["entity_id"]
    assert people.find_endpoint_id("person", "Smith, John") == eid
    assert people.find_endpoint_id("person", "John Smith") == eid
    assert people.find_endpoint_id("person", "  smith ,  john ") == eid
    assert people.entity_properties(eid)["role"] == "CFO"


def test_folded_person_is_one_relationship_endpoint(people):
    """The fold has to hold on the ENDPOINT path too, or a relationship written under the
    inverted spelling would silently mint a second person."""
    people.append_events([
        {"kind": "entity", "entity_type": "person", "entity_key": "John Smith",
         "payload": {"properties": {"name": "John Smith"}}},
        {"kind": "entity", "entity_type": "organization", "entity_key": "Acme, Inc.",
         "payload": {"properties": {"name": "Acme, Inc."}}},
        {"kind": "relationship", "payload": {
            "rel_key": "member_of", "from_type": "person", "from_key": "Smith, John",
            "to_type": "organization", "to_key": "Acme, Inc."}},
    ])
    people.replay()
    persons = [e for e in people.current_entities() if e["entity_type"] == "person"]
    assert len(persons) == 1
    rels = people.current_relationships()
    assert len(rels) == 1 and rels[0]["from_entity_id"] == persons[0]["entity_id"]


# ── store-level: the dangerous false positives do NOT fold ───────────────────────────────────

def test_organization_names_with_commas_are_never_folded(people):
    """`organization` is NOT opted in, so its comma-bearing names keep their exact identity —
    "Acme, Inc." must never become "Inc. Acme", and must never collide with a reversed spelling."""
    org_names = ["Acme, Inc.", "Smith, Jones & Co", "Hooli, LLC"]
    people.append_events(
        [{"kind": "entity", "entity_type": "organization", "entity_key": n,
          "payload": {"properties": {"name": n}}} for n in org_names])
    people.replay()
    orgs = [e for e in people.current_entities() if e["entity_type"] == "organization"]
    assert len(orgs) == len(org_names)
    assert {o["natural_key"] for o in orgs} == {
        f"name={LogStoreBase._normalize(n)}" for n in org_names}
    # And the reversed spelling is a DIFFERENT organization, as it must be.
    assert people.find_endpoint_id("organization", "Inc. Acme") is None


def test_org_shaped_names_do_not_fold_even_under_an_opted_in_type(people):
    """Belt and braces: even when an organization name lands in the opted-in `person` type
    (a mis-typed ingest), the org-marker / token-shape guards refuse to reorder it."""
    names = ["Acme, Inc.", "Smith, Jones & Co", "Smith, John, Jr."]
    people.append_events(
        [{"kind": "entity", "entity_type": "person", "entity_key": n,
          "payload": {"properties": {"name": n}}} for n in names])
    people.replay()
    persons = [e for e in people.current_entities() if e["entity_type"] == "person"]
    assert {p["natural_key"] for p in persons} == {
        f"name={LogStoreBase._normalize(n)}" for n in names}


def test_composite_key_types_are_untouched(people):
    """A composite derived key carries '=' and \\x1f segments; the fold must not reach into it."""
    key = people.derive_key("implementation",
                            {"capability": "Hybrid search", "project": "Aspen, Basecamp"})
    assert key == "capability=hybrid search\x1fproject=aspen, basecamp"


# ── back-compat: EXISTING profiles keep resolving ────────────────────────────────────────────

# Names an existing memory could plausibly hold, including comma-bearing ones.
_EXISTING_NAMES = [
    "John Smith", "jane doe", "  Ada   Lovelace ", "María García", "O'Brien", "Dr. Xu",
    "Acme, Inc.", "Smith, John", "Smith, Jones & Co", "Berkshire Hathaway",
]


def test_derive_key_byte_identical_for_a_type_that_does_not_opt_in(people_legacy):
    """The pre-change algorithm, pinned literally: no topology opt-in => nothing changes for
    ANY value, comma-bearing or not. This is what makes every existing profile inert."""
    for n in _EXISTING_NAMES:
        expected = f"name={LogStoreBase._normalize(n)}"
        assert people_legacy.derive_key("person", {"name": n}) == expected
        assert people_legacy._natural_key("person", n) == expected


def test_derive_key_byte_identical_for_comma_free_values_when_opted_in(people):
    """Even WITH the opt-in, any value that has no comma derives exactly as before — which is
    the overwhelming majority of stored names, so an opted-in existing profile keeps resolving."""
    for n in _EXISTING_NAMES:
        if "," in n:
            continue
        assert people.derive_key("person", {"name": n}) == f"name={LogStoreBase._normalize(n)}"


def test_existing_profile_still_resolves_after_opting_in(log_store):
    """The full scenario: a memory written under the OLD topology, then the topology opts
    `person` in (as an operator editing topology.yaml would). Every already-stored entity whose
    name has no comma still resolves to its SAME entity_id — nothing is orphaned."""
    _bind(log_store, personal_names=None)
    log_store.append_events(
        [{"kind": "entity", "entity_type": "person", "entity_key": n,
          "payload": {"properties": {"name": n}}}
         for n in ("John Smith", "Ada Lovelace", "María García")]
        + [{"kind": "entity", "entity_type": "organization", "entity_key": "Acme, Inc.",
            "payload": {"properties": {"name": "Acme, Inc."}}}])
    log_store.replay()
    before = {n: log_store.find_endpoint_id("person", n)
              for n in ("John Smith", "Ada Lovelace", "María García")}
    before["_org"] = log_store.find_endpoint_id("organization", "Acme, Inc.")
    assert all(before.values())

    _bind(log_store, personal_names={"person": ["name"]})          # operator opts in
    after = {n: log_store.find_endpoint_id("person", n) for n in before if n != "_org"}
    after["_org"] = log_store.find_endpoint_id("organization", "Acme, Inc.")
    assert after == before, "opting in orphaned an existing entity"
    # ...and the materialized state is unchanged without any rebuild at all.
    assert {e["natural_key"] for e in log_store.current_entities()} == {
        "name=john smith", "name=ada lovelace", "name=maría garcía", "name=acme, inc."}


def test_rebuild_is_the_migration_for_pre_existing_inverted_names(log_store):
    """The one case that DOES change: a person stored under "Smith, John" BEFORE the opt-in.
    `canongraph rebuild` (a full replay — the log is the source of truth) re-derives every key
    and folds the two spellings into one entity, which is the intended end state."""
    _bind(log_store, personal_names=None)
    log_store.append_events([
        {"kind": "entity", "entity_type": "person", "entity_key": "Smith, John",
         "payload": {"properties": {"name": "Smith, John", "role": "CFO"}}},
        {"kind": "entity", "entity_type": "person", "entity_key": "John Smith",
         "payload": {"properties": {"name": "John Smith", "email": "js@example.com"}}},
    ])
    log_store.replay()
    assert len([e for e in log_store.current_entities() if e["entity_type"] == "person"]) == 2

    _bind(log_store, personal_names={"person": ["name"]})
    log_store.replay()                                   # == `canongraph rebuild`
    persons = [e for e in log_store.current_entities() if e["entity_type"] == "person"]
    assert len(persons) == 1
    props = log_store.entity_properties(persons[0]["entity_id"])
    assert props["role"] == "CFO" and props["email"] == "js@example.com"
