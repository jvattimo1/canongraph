"""Task 3a-i / 3a-iv — synonym auto-canonicalization + reversed-edge auto-flip at APPEND.

The load-bearing invariant: canonicalization happens BEFORE validation, idem-key hashing, and
insert, so the source-of-truth LOG stores the canonical vocabulary and replay stays a pure
fold of stored payloads. A later synonym edit changes ZERO historical behavior, and the
existing hard rejections (undeclared rel_key, wrong-direction endpoints) remain the fallback
for anything the synonym map / flip cannot prove.

Runs on the embedded SqliteLogStore (zero external services); canonicalize_payload lives on
LogStoreBase, so the Postgres Store shares the exact same code path by construction.
"""
import pytest

from canongraph.backends.sqlite_log_store import SqliteLogStore


@pytest.fixture()
def syn_store(tmp_path):
    """A store wired with a small topology that declares property AND rel synonyms:
    person(name, role, email; role: [title, position]) -works_at-> company(name),
    plus a self-type person -knows-> person edge (no detectable reversal)."""
    s = SqliteLogStore(
        str(tmp_path / "log.sqlite"),
        resolution={"person": ["name"], "company": ["name"]},
        entity_types=["person", "company"],
        relationships={"works_at": ("person", "company"), "knows": ("person", "person")},
        property_synonyms={"person": {"title": "role", "position": "role"}},
        rel_synonyms={"employed_by": "works_at", "member_of_company": "works_at"},
        entity_properties={"person": frozenset({"name", "role", "email"}),
                           "company": frozenset({"name"})},
        rel_properties={"works_at": frozenset({"since"}), "knows": frozenset()})
    s.init_schema()
    yield s
    s.close()


def _payloads(store):
    return [ev["payload"] for ev in store.read_events()]


# ── entity property-key synonyms ─────────────────────────────────────────────────────────


def test_synonym_key_folds_to_canonical_in_the_stored_payload(syn_store):
    syn_store.append_events([{"kind": "entity", "entity_type": "person", "entity_key": None,
                              "payload": {"properties": {"name": "Ada", "title": "CEO"}}}])
    (p,) = _payloads(syn_store)
    assert p["properties"] == {"name": "Ada", "role": "CEO"}   # the LOG holds canonical form


def test_both_canonical_and_synonym_present_canonical_wins_synonym_kept_raw(syn_store):
    """Fold-only-when-absent: canonicalization must never destroy data. The synonym stays
    under its raw key (and would trip the unknown-property advisory), the canonical wins."""
    syn_store.append_events([{"kind": "entity", "entity_type": "person", "entity_key": None,
                              "payload": {"properties": {"name": "Ada", "role": "CEO",
                                                         "title": "Chief"}}}])
    (p,) = _payloads(syn_store)
    assert p["properties"]["role"] == "CEO"
    assert p["properties"]["title"] == "Chief"


def test_two_synonyms_of_one_canonical_never_destroy_a_value(syn_store):
    """REGRESSION: `role: [title, position]` means two keys compete for one canonical. Folding
    both would land two values on `role` and silently destroy the loser INSIDE AN APPEND-ONLY
    LOG — strictly worse than the vocabulary drift this feature exists to prevent. Exactly one
    may fold; the other keeps its raw key. Every value the caller sent must still be present."""
    sent = {"name": "Ada", "title": "CEO", "position": "Chief of Staff"}
    syn_store.append_events([{"kind": "entity", "entity_type": "person", "entity_key": None,
                              "payload": {"properties": dict(sent)}}])
    (p,) = _payloads(syn_store)
    stored = p["properties"]
    assert sorted(stored.values()) == sorted(sent.values()), "a value was destroyed by the fold"
    assert stored["role"] == "Chief of Staff"   # 'position' wins: first by SORTED key order
    assert stored["title"] == "CEO"             # the loser survives under its raw key


def test_fold_winner_is_sort_order_not_insertion_order(syn_store):
    """The winner must not depend on which key the caller happened to write first, or the same
    facts would land differently across two identical-in-meaning events (and idem-key dedup
    would miss). Sorted order makes it deterministic."""
    a, b = {"title": "X", "position": "Y"}, {"position": "Y", "title": "X"}
    for i, props in enumerate((a, b)):
        syn_store.append_events([{"kind": "entity", "entity_type": "person",
                                  "entity_key": f"p{i}",
                                  "payload": {"properties": {"name": f"p{i}", **props}}}])
    first, second = (ev["payload"]["properties"] for ev in syn_store.read_events())
    assert first["role"] == second["role"] == "Y"
    assert first["title"] == second["title"] == "X"


def test_declared_keys_pass_through_byte_identical(syn_store):
    props = {"name": "Ada", "role": "CEO", "email": "a@x.io"}
    syn_store.append_events([{"kind": "entity", "entity_type": "person", "entity_key": None,
                              "payload": {"properties": dict(props)}}])
    (p,) = _payloads(syn_store)
    assert p["properties"] == props


def test_synonym_on_a_type_without_synonyms_is_untouched(syn_store):
    syn_store.append_events([{"kind": "entity", "entity_type": "company", "entity_key": None,
                              "payload": {"properties": {"name": "Acme", "title": "x"}}}])
    (p,) = _payloads(syn_store)
    assert p["properties"] == {"name": "Acme", "title": "x"}


def test_caller_payload_is_never_mutated(syn_store):
    payload = {"properties": {"name": "Ada", "title": "CEO"}}
    syn_store.append_events([{"kind": "entity", "entity_type": "person", "entity_key": None,
                              "payload": payload}])
    assert payload == {"properties": {"name": "Ada", "title": "CEO"}}   # pure


# ── relationship-type synonyms ───────────────────────────────────────────────────────────


def test_rel_synonym_canonicalizes_rel_key(syn_store):
    syn_store.append_events([{"kind": "relationship", "payload": {
        "rel_key": "employed_by", "from_type": "person", "from_key": "Ada",
        "to_type": "company", "to_key": "Acme"}}])
    (p,) = _payloads(syn_store)
    assert p["rel_key"] == "works_at"


def test_undeclared_non_synonym_rel_key_still_hard_rejected(syn_store):
    with pytest.raises(ValueError, match="not declared"):
        syn_store.append_events([{"kind": "relationship", "payload": {
            "rel_key": "bribes", "from_type": "person", "from_key": "Ada",
            "to_type": "company", "to_key": "Acme"}}])
    assert syn_store.read_events() == []


# ── reversed-edge auto-flip (3a-iv) ──────────────────────────────────────────────────────


def test_reversed_asymmetric_edge_lands_flipped(syn_store):
    syn_store.append_events([{"kind": "relationship", "payload": {
        "rel_key": "works_at", "from_type": "company", "from_key": "Acme",
        "to_type": "person", "to_key": "Ada"}}])
    (p,) = _payloads(syn_store)
    assert (p["from_type"], p["from_key"]) == ("person", "Ada")
    assert (p["to_type"], p["to_key"]) == ("company", "Acme")


def test_rel_synonym_and_flip_compose_in_one_pass(syn_store):
    """company -employed_by-> person canonicalizes the key AND flips the direction."""
    syn_store.append_events([{"kind": "relationship", "payload": {
        "rel_key": "employed_by", "from_type": "company", "from_key": "Acme",
        "to_type": "person", "to_key": "Ada"}}])
    (p,) = _payloads(syn_store)
    assert p["rel_key"] == "works_at"
    assert (p["from_type"], p["to_type"]) == ("person", "company")


def test_non_reversal_type_mismatch_still_hard_rejected(syn_store):
    # Not the declared pair reversed — just wrong. Keeps today's endpoints error.
    with pytest.raises(ValueError, match="endpoints"):
        syn_store.append_events([{"kind": "relationship", "payload": {
            "rel_key": "works_at", "from_type": "company", "from_key": "Acme",
            "to_type": "company", "to_key": "Globex"}}])
    assert syn_store.read_events() == []


def test_self_type_edge_is_never_flipped(syn_store):
    """person -knows-> person is symmetric: there is no detectable reversal, so the event
    lands exactly as written (the writer's direction is taken as truth)."""
    syn_store.append_events([{"kind": "relationship", "payload": {
        "rel_key": "knows", "from_type": "person", "from_key": "Ada",
        "to_type": "person", "to_key": "Grace"}}])
    (p,) = _payloads(syn_store)
    assert (p["from_key"], p["to_key"]) == ("Ada", "Grace")


# ── determinism / idem-key / bypass ──────────────────────────────────────────────────────


def test_idem_key_of_synonym_event_equals_its_canonical_twin(syn_store):
    """Canonicalization runs BEFORE idem hashing, so the loose and canonical spellings of one
    fact content-address identically — dedup-on-import recognizes them as the same fact."""
    syn_store.append_events([{"kind": "entity", "entity_type": "person", "entity_key": None,
                              "payload": {"properties": {"name": "Ada", "title": "CEO"}}}])
    syn_store.append_events([{"kind": "entity", "entity_type": "person", "entity_key": None,
                              "payload": {"properties": {"name": "Ada", "role": "CEO"}}}])
    a, b = syn_store.read_events()
    assert a["idem_key"] == b["idem_key"]


def test_canonicalize_false_stores_bytes_verbatim(syn_store):
    """The team-sync import path: payloads must land exactly as sent (content-address
    fidelity), so canonicalize=False bypasses every fold."""
    syn_store.append_events([{"kind": "entity", "entity_type": "person", "entity_key": None,
                              "payload": {"properties": {"name": "Ada", "title": "CEO"}}}],
                            canonicalize=False)
    (p,) = _payloads(syn_store)
    assert p["properties"] == {"name": "Ada", "title": "CEO"}


def test_marker_kinds_are_untouched(syn_store):
    """Contentless markers (alias/merge/demotion/...) carry no vocabulary; canonicalize_payload
    must pass them through unchanged."""
    syn_store.append_events([{"kind": "entity", "entity_type": "person", "entity_key": None,
                              "payload": {"properties": {"name": "Ada"}}},
                             {"kind": "entity", "entity_type": "person", "entity_key": None,
                              "payload": {"properties": {"name": "Ada Lovelace"}}}])
    marker = {"entity_type": "person", "alias_key": "Ada",
              "canonical_key": "Ada Lovelace", "actor": "user"}
    syn_store.append_events([{"kind": "alias", "payload": dict(marker)}])
    assert syn_store.read_events()[-1]["payload"] == marker


def test_replay_folds_the_canonical_form(syn_store):
    """End-to-end determinism: the materialized entity carries `role`, never `title` — replay
    is a pure fold of the (already canonical) stored payloads."""
    syn_store.append_events([{"kind": "entity", "entity_type": "person", "entity_key": None,
                              "payload": {"properties": {"name": "Ada", "title": "CEO"}}}])
    syn_store.replay()
    (ent,) = syn_store.current_entities()
    assert ent["properties"].get("role") == "CEO"
    assert "title" not in ent["properties"]
