"""Task 5 — declared-enum value normalization + declared-string trim at APPEND.

The load-bearing invariant is the same one Task 3a established and Tasks 1/2 inherited:
normalization happens BEFORE validation, idem-key hashing, and insert, so the source-of-truth
LOG stores the canonical VALUE and replay stays a pure fold of stored payloads. A later enum
edit changes ZERO historical behavior, and materialization/projection never re-derive anything.

The matching rule is EXACT-AFTER-NORMALIZATION (`topology.enum_norm`: NFKC + casefold +
whitespace/underscore/hyphen collapse) and nothing fuzzier — a near-miss that snapped would
rewrite an append-only log into a silently wrong fact. Out-of-enum is ADVISORY: the value is
stored exactly as written (see test_enum_value_warnings.py for the warning channel).

Runs on the embedded SqliteLogStore (zero external services); canonicalize_payload lives on
LogStoreBase, so the Postgres Store shares the exact same code path by construction.
"""
import pytest

from canongraph.backends.sqlite_log_store import SqliteLogStore
from canongraph.topology import (Topology, enum_norm, schema_fingerprint,
                                 validate_topology)


@pytest.fixture()
def enum_store(tmp_path):
    """A store wired with a topology that declares enums on BOTH an entity property and an edge
    property, plus a property synonym pointing AT an enum'd key (`round` -> `stage`) so the
    canonicalize-then-snap ordering is exercised, and a free-text `notes` that must survive."""
    s = SqliteLogStore(
        str(tmp_path / "log.sqlite"),
        resolution={"company": ["name"], "person": ["name"]},
        entity_types=["company", "person"],
        relationships={"works_at": ("person", "company")},
        property_synonyms={"company": {"round": "stage"}},
        rel_synonyms={"employed_by": "works_at"},
        entity_properties={"company": frozenset({"name", "stage", "notes"}),
                           "person": frozenset({"name"})},
        rel_properties={"works_at": frozenset({"employment_type"})},
        entity_enums={"company": {"stage": ["seed", "series_a", "series_b", "growth"]}},
        rel_enums={"works_at": {"employment_type": ["full_time", "contract"]}})
    s.init_schema()
    yield s
    s.close()


def _props(store, kind="entity"):
    return [ev["payload"]["properties"]
            for ev in store.read_events() if ev["kind"] == kind]


def _company(store, **properties):
    store.append_events([{"kind": "entity", "entity_type": "company", "entity_key": None,
                          "payload": {"properties": properties}}])


# ── the enum snap ────────────────────────────────────────────────────────────────────────


@pytest.mark.parametrize("written", [
    "Series A",        # the canonical LLM spelling — the whole reason this task exists
    "series-a",        # hyphen
    "series_a",        # already canonical (idempotent)
    " SERIES  A ",     # case + padding + repeated inner whitespace
    "SERIES_A",
    "Series\tA",       # any whitespace run, not just spaces
])
def test_declared_spellings_all_snap_to_the_declared_member(enum_store, written):
    _company(enum_store, name="Acme", stage=written)
    assert _props(enum_store)[0]["stage"] == "series_a"     # the LOG holds the canonical value


def test_the_stored_value_is_the_topologys_spelling_not_the_normalized_form(tmp_path):
    """The author picks what gets stored. Members are DATA (bound query params, never
    interpolated), so a member may carry spaces/caps and the snap must reproduce it verbatim."""
    s = SqliteLogStore(
        str(tmp_path / "log.sqlite"), resolution={"company": ["name"]},
        entity_types=["company"], relationships={},
        entity_properties={"company": frozenset({"name", "stage"})},
        entity_enums={"company": {"stage": ["Series A", "Series B"]}})
    s.init_schema()
    s.append_events([{"kind": "entity", "entity_type": "company", "entity_key": None,
                      "payload": {"properties": {"name": "Acme", "stage": "series-a"}}}])
    assert _props(s)[0]["stage"] == "Series A"
    s.close()


@pytest.mark.parametrize("written", [
    "seriesa",         # separator REMOVED, not respelled — not the same token
    "series a2",
    "Series",
    "pre-seed",        # a plausible real value that simply isn't declared
    "Seed Round",
])
def test_a_non_matching_value_is_stored_as_written_never_guessed(enum_store, written):
    """No fuzzy matching, ever. An out-of-enum value lands verbatim (modulo the declared-string
    trim) — a snapped near-miss would be a silently wrong fact in an append-only log, which is
    strictly worse than the drift enums exist to prevent."""
    _company(enum_store, name="Acme", stage=written)
    assert _props(enum_store)[0]["stage"] == written.strip()


def test_out_of_enum_value_is_never_rejected(enum_store):
    """Advisory beats strict: a memory spun up mid-workflow must not hit a wall because the AI
    guessed a value. The append succeeds; the ingest response carries the warning."""
    _company(enum_store, name="Acme", stage="pre-seed")
    assert len(enum_store.read_events()) == 1


def test_non_string_value_on_an_enum_property_is_left_alone(enum_store):
    """The snap is defined over strings. A non-string is a TYPE question (`property_types` +
    the graph store's _coerce own that), so this must not mangle it — it is reported by the
    advisory instead."""
    _company(enum_store, name="Acme", stage=3)
    assert _props(enum_store)[0]["stage"] == 3


# ── ordering against Task 3a synonyms ────────────────────────────────────────────────────


def test_synonym_key_folds_BEFORE_the_enum_lookup(enum_store):
    """An enum is declared against the CANONICAL key. A value arriving under a synonym must
    fold to `stage` FIRST or the enum can never fire — this is the ordering the whole
    canonicalize_payload composition depends on."""
    _company(enum_store, name="Acme", round="Series B")
    (p,) = _props(enum_store)
    assert p == {"name": "Acme", "stage": "series_b"}       # key folded AND value snapped


def test_a_synonym_that_loses_a_collision_is_not_enum_snapped(enum_store):
    """Only the folded winner reaches the canonical key. The loser stays under its RAW key,
    which carries no enum declaration, so its value must be left untouched (canonicalization
    never destroys data — the property_warnings advisory reports it)."""
    _company(enum_store, name="Acme", stage="Series A", round="Series B")
    (p,) = _props(enum_store)
    assert p["stage"] == "series_a"        # the canonical won and snapped
    assert p["round"] == "Series B"        # the loser is verbatim, NOT snapped


# ── relationship (edge) enums ────────────────────────────────────────────────────────────


def _edge(store, rel_key, **properties):
    store.append_events([
        {"kind": "entity", "entity_type": "person", "entity_key": None,
         "payload": {"properties": {"name": "Ada"}}},
        {"kind": "entity", "entity_type": "company", "entity_key": None,
         "payload": {"properties": {"name": "Acme"}}},
        {"kind": "relationship", "payload": {
            "rel_key": rel_key, "from_type": "person", "from_key": "Ada",
            "to_type": "company", "to_key": "Acme", "properties": properties}}])


def test_edge_property_snaps_too(enum_store):
    _edge(enum_store, "works_at", employment_type="Full Time")
    assert _props(enum_store, "relationship")[0]["employment_type"] == "full_time"


def test_edge_enum_resolves_through_a_rel_key_synonym(enum_store):
    """The rel_key synonym rewrites first, so the enums of the CANONICAL relationship apply —
    the edge analogue of the entity ordering test above."""
    _edge(enum_store, "employed_by", employment_type="FULL-TIME")
    (ev,) = [e for e in enum_store.read_events() if e["kind"] == "relationship"]
    assert ev["payload"]["rel_key"] == "works_at"
    assert ev["payload"]["properties"]["employment_type"] == "full_time"


# ── the declared-string trim (and what it deliberately does NOT do) ──────────────────────


def test_declared_string_values_are_trimmed(enum_store):
    _company(enum_store, name="  Acme Corp  ", stage="seed")
    assert _props(enum_store)[0]["name"] == "Acme Corp"


def test_trim_does_not_collapse_internal_whitespace_or_newlines(enum_store):
    """Trim is EDGES ONLY. Collapsing internal whitespace would flatten the newlines out of a
    multi-line note and destroy data inside an append-only log."""
    _company(enum_store, name="Acme", notes="line one\nline  two\n")
    assert _props(enum_store)[0]["notes"] == "line one\nline  two"


def test_trim_does_not_touch_case(enum_store):
    """Casefolding a display value would render "Acme Corp" as "acme corp" in every read."""
    _company(enum_store, name="Acme Corp")
    assert _props(enum_store)[0]["name"] == "Acme Corp"


def test_undeclared_keys_are_left_alone(enum_store):
    """Only what the schema DESCRIBES is transformed. An undeclared key is the
    property_warnings advisory's business, not this one's."""
    _company(enum_store, name="Acme", nickname="  Acme Inc  ")
    assert _props(enum_store)[0]["nickname"] == "  Acme Inc  "


def test_trim_is_identity_neutral(enum_store):
    """The reason trim is safe on a resolution key (and an enum snap is not): identity already
    runs NFKC + casefold + whitespace-collapse, so stripping a name cannot move an entity's
    key. Both spellings must land on ONE entity."""
    _company(enum_store, name="  Acme Corp  ", stage="seed")
    _company(enum_store, name="Acme Corp", stage="series_a")
    enum_store.apply_incremental()
    assert enum_store.count_entities() == 1


# ── the byte-identical guarantee ─────────────────────────────────────────────────────────


def test_a_topology_without_enums_is_byte_identical(tmp_path):
    """No enums declared and no whitespace to trim: canonicalize_payload must return the SAME
    payload object, so every existing profile's write path is unchanged."""
    s = SqliteLogStore(
        str(tmp_path / "log.sqlite"), resolution={"company": ["name"]},
        entity_types=["company"], relationships={},
        entity_properties={"company": frozenset({"name", "stage"})})
    s.init_schema()
    payload = {"properties": {"name": "Acme", "stage": "Series A"}}
    assert s.canonicalize_payload("entity", "company", payload) is payload
    s.close()


def test_a_clean_payload_under_an_enum_topology_is_still_the_same_object(enum_store):
    payload = {"properties": {"name": "Acme", "stage": "series_a"}}
    assert enum_store.canonicalize_payload("entity", "company", payload) is payload


def test_canonicalize_never_mutates_the_callers_payload(enum_store):
    payload = {"properties": {"name": "  Acme  ", "stage": "Series A"}}
    out = enum_store.canonicalize_payload("entity", "company", payload)
    assert payload["properties"] == {"name": "  Acme  ", "stage": "Series A"}
    assert out["properties"] == {"name": "Acme", "stage": "series_a"}


def test_a_store_with_no_bound_topology_never_normalizes(tmp_path):
    s = SqliteLogStore(str(tmp_path / "log.sqlite"), resolution={"company": ["name"]})
    s.init_schema()
    s.append_events([{"kind": "entity", "entity_type": "company", "entity_key": None,
                      "payload": {"properties": {"name": " Acme ", "stage": "Series A"}}}])
    assert _props(s)[0] == {"name": " Acme ", "stage": "Series A"}
    s.close()


def test_document_payloads_are_untouched(enum_store):
    """Normalization only ever sees payload["properties"]. Document text must never be trimmed
    — it is the source of record for provenance quoting."""
    enum_store.append_events([{"kind": "document", "payload": {
        "doc_id": "d1", "text": "  padded text  "}}])
    (ev,) = [e for e in enum_store.read_events() if e["kind"] == "document"]
    assert ev["payload"]["text"] == "  padded text  "


# ── team-sync bypass (canonicalize=False must stay byte-verbatim) ────────────────────────


def test_sync_import_is_not_enum_normalized(enum_store):
    """`append_events(canonicalize=False)` is the ONE deliberate bypass: team-sync's
    content-addressed idem-key dedup requires stored bytes to match wire bytes exactly. The
    sender already canonicalized under its own topology at original append time; re-snapping
    here would change the hash and resurrect the fact as a duplicate."""
    ev = {"kind": "entity", "entity_type": "company", "entity_key": None,
          "payload": {"properties": {"name": " Acme ", "stage": "Series A"}}}
    # The WIRE key: what the sender computed and what its dedup check compares against.
    wire_key = enum_store.event_idem_key(
        ev["kind"], ev.get("entity_type"), ev.get("entity_key"),
        enum_store._apply_prov(ev["payload"], ev), ev.get("source"), ev.get("confidence"))
    enum_store.append_events([ev], canonicalize=False)
    assert _props(enum_store)[0] == {"name": " Acme ", "stage": "Series A"}
    # The whole REASON for the bypass, which the byte assertion above does not prove: the
    # stored idem-key must equal the wire key, or every re-sync re-appends the same facts
    # forever. Without this, the test passes with the feature removed.
    assert list(enum_store.read_events())[0]["idem_key"] == wire_key
    # Positive control: the same payload DOES normalize on the ordinary path, so the bypass
    # is demonstrably doing something rather than the feature being inert here.
    enum_store.append_events([{"kind": "entity", "entity_type": "company",
                               "entity_key": None,
                               "payload": {"properties": {"name": "Beta",
                                                          "stage": "Series A"}}}])
    assert _props(enum_store)[-1]["stage"] == "series_a"


# ── the matching rule itself ─────────────────────────────────────────────────────────────


@pytest.mark.parametrize("value,expected", [
    ("Series A", "series_a"), ("series-a", "series_a"), ("series_a", "series_a"),
    (" SERIES  A ", "series_a"), ("Series‐A", "series_a"),   # unicode hyphen
    ("ＳＥＲＩＥＳ Ａ", "series_a"),                                  # NFKC fullwidth
    ("seriesa", "seriesa"), ("", ""), ("__", ""),
    # ── NEGATIVES: these encode the "no fuzzy matching, EVER" promise ────────────────────
    # A snap rewrites a value inside an append-only log, so anything that is merely SIMILAR
    # must fail to match. Each of these behaves correctly today; pinned so a future tweak to
    # the separator class or the NFKC/casefold order cannot silently loosen the rule.
    ("s\u0435ries_a", "s\u0435ries_a"),   # Cyrillic \u0435 confusable — the critical negative
    ("series\u200ba", "series\u200ba"),   # zero-width space is NOT a separator
    ("series\u2212a", "series\u2212a"),   # MINUS SIGN is not a hyphen
    ("series\u2043a", "series\u2043a"),   # hyphen bullet
    # ── POSITIVES that are easy to break ─────────────────────────────────────────────────
    ("series\u00a0a", "series_a"),         # non-breaking space still collapses
    ("series\u2013a", "series_a"),         # en dash
    ("series\u2014a", "series_a"),         # em dash
])
def test_enum_norm_rule(value, expected):
    assert enum_norm(value) == expected


def test_confusable_survives_the_write_path_unsnapped(enum_store):
    """The unit rule above is only half the promise — prove a Cyrillic confusable actually
    survives the WRITE path unchanged rather than silently becoming the declared member. A
    homoglyph that snapped would be an invisible wrong fact in an append-only log."""
    _company(enum_store, name="Acme", stage="s\u0435ries_a")       # Cyrillic \u0435
    assert _props(enum_store)[-1]["stage"] == "s\u0435ries_a"      # stored exactly as asserted
    assert _props(enum_store)[-1]["stage"] != "series_a"


# ── topology validation ──────────────────────────────────────────────────────────────────


def _topo(**company):
    base = {"key": "company", "label": "Company", "properties": ["name", "stage"],
            "resolution_keys": ["name"]}
    base.update(company)
    return Topology.model_validate({"vertical": "t", "entities": [base]})


def test_enum_on_an_undeclared_property_is_rejected():
    issues = validate_topology(_topo(enums={"phase": ["a", "b"]}))
    assert any("not a declared property" in i for i in issues)


def test_enum_on_a_resolution_key_is_rejected():
    """The core placement rule: an enum REWRITES the stored value, which would move the
    entity's identity while relationship/alias endpoint keys — which never pass through
    property canonicalization — kept deriving the old one, fracturing nodes from their edges."""
    issues = validate_topology(_topo(enums={"name": ["acme", "globex"]}))
    assert any("is a resolution key" in i for i in issues)


def test_enum_on_a_reference_property_is_rejected():
    t = Topology.model_validate({
        "vertical": "t",
        "entities": [
            {"key": "company", "label": "Company", "properties": ["name"],
             "resolution_keys": ["name"], "enums": {"sector": ["fintech", "health"]},
             "references": [{"property": "sector", "to": "sector", "rel": "in_sector"}]},
            {"key": "sector", "label": "Sector", "properties": ["name"],
             "resolution_keys": ["name"]}],
        "relationships": [{"key": "in_sector", "from": "company", "to": "sector",
                           "rel_type": "IN_SECTOR"}]})
    issues = validate_topology(t)
    assert any("is a reference property" in i for i in issues)


def test_indistinguishable_members_are_rejected():
    """Two members colliding under enum_norm would make the snap declaration-order dependent
    and leave one spelling unwritable."""
    issues = validate_topology(_topo(enums={"stage": ["series_a", "Series A"]}))
    assert any("indistinguishable" in i for i in issues)


def test_empty_member_list_is_rejected():
    issues = validate_topology(_topo(enums={"stage": []}))
    assert any("declares no members" in i for i in issues)


def test_blank_member_is_rejected():
    issues = validate_topology(_topo(enums={"stage": ["seed", "  "]}))
    assert any("empty or non-string member" in i for i in issues)


def test_non_snake_case_enum_key_is_rejected():
    issues = validate_topology(_topo(enums={"Stage": ["seed"]}))
    assert any("enums name invalid" in i for i in issues)


def test_enum_on_a_numeric_column_is_rejected():
    """Members are strings; a DOUBLE/INT64/BOOL column would store them in the log and then
    crash at graph write, where _coerce applies float()/int()/bool() to them."""
    issues = validate_topology(
        _topo(enums={"stage": ["seed"]}, property_types={"stage": "INT64"}))
    assert any("enum members are strings" in i for i in issues)


def test_a_valid_enum_topology_has_no_issues():
    assert validate_topology(_topo(enums={"stage": ["seed", "series_a"]})) == []


def test_rel_enum_on_an_undeclared_rel_property_is_rejected():
    t = Topology.model_validate({
        "vertical": "t",
        "entities": [{"key": "person", "label": "Person", "properties": ["name"],
                      "resolution_keys": ["name"]}],
        "relationships": [{"key": "knows", "from": "person", "to": "person",
                           "rel_type": "KNOWS", "properties": ["since"],
                           "enums": {"kind": ["a", "b"]}}]})
    assert any("rel enums key" in i for i in validate_topology(t))


def test_enum_maps_default_to_empty():
    t = _topo()
    assert t.entity_enum_map() == {}
    assert t.rel_enum_map() == {}


# ── schema_fingerprint policy ────────────────────────────────────────────────────────────


def test_enums_are_excluded_from_schema_fingerprint():
    """Enums are consumed ONLY at append, create no column (the property is already in
    `properties`, which IS fingerprinted), and change no projection shape — so teaching the
    schema one more vocabulary member must never invalidate an on-disk graph or force a
    rebuild. Same precedent as `synonyms` and `references`."""
    plain = _topo()
    with_enums = _topo(enums={"stage": ["seed", "series_a"]})
    grown = _topo(enums={"stage": ["seed", "series_a", "growth"]})
    assert schema_fingerprint(plain) == schema_fingerprint(with_enums)
    assert schema_fingerprint(with_enums) == schema_fingerprint(grown)


def test_rel_enums_are_excluded_from_schema_fingerprint():
    def _t(enums):
        return Topology.model_validate({
            "vertical": "t",
            "entities": [{"key": "person", "label": "Person", "properties": ["name"],
                          "resolution_keys": ["name"]}],
            "relationships": [{"key": "knows", "from": "person", "to": "person",
                               "rel_type": "KNOWS", "properties": ["kind"], "enums": enums}]})
    assert schema_fingerprint(_t({})) == schema_fingerprint(_t({"kind": ["a", "b"]}))
