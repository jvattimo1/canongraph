"""Unit tests for canongraph.display — the ONE shared display-name policy (nice-names P0).

Covers the three-step fallback (name property -> prettified natural_key -> entity_id), the
natural-key prettifier (derive_key `k=v\\x1f...` shapes and legacy raw keys), and the
`is_idlike` heuristic later phases use to warn on session-id-style names.
"""
from canongraph.display import display_name, is_idlike, prettify_natural_key


# ------------------------------------------------------------------ display_name fallback chain

def test_name_property_wins_with_original_casing():
    ent = {"entity_id": "company:ab12cd34ef56", "natural_key": "name=acme",
           "properties": {"name": "Acme Corp"}}
    assert display_name(ent) == "Acme Corp"


def test_missing_name_falls_back_to_prettified_natural_key():
    ent = {"entity_id": "company:ab12cd34ef56", "natural_key": "name=acme corp",
           "properties": {"hq": "Denver"}}
    assert display_name(ent) == "Acme Corp"


def test_composite_natural_key_prettified():
    ent = {"entity_id": "deal:ab12cd34ef56",
           "natural_key": "codename=neptune\x1fyear=2024", "properties": {}}
    assert display_name(ent) == "Neptune · 2024"


def test_legacy_plain_natural_key_title_cased():
    # No resolution policy -> natural_key is the raw normalized entity_key.
    ent = {"entity_id": "sector:ab12cd34ef56", "natural_key": "enterprise saas",
           "properties": {}}
    assert display_name(ent) == "Enterprise Saas"


def test_idlike_natural_key_not_fake_prettified():
    # An id-like key must surface AS-IS (honesty) — title-casing a slug helps nobody.
    ent = {"entity_id": "thing:ab12cd34ef56", "natural_key": "asd0fds-40yadshu",
           "properties": {}}
    assert display_name(ent) == "asd0fds-40yadshu"


def test_last_resort_is_entity_id():
    ent = {"entity_id": "person:3fa4b2c9d1e0", "natural_key": None, "properties": {}}
    assert display_name(ent) == "person:3fa4b2c9d1e0"


def test_none_and_empty_entity():
    assert display_name(None) is None
    assert display_name({}) is None


def test_non_string_name_coerced():
    ent = {"entity_id": "metric:ab12cd34ef56", "properties": {"name": 42}}
    assert display_name(ent) == "42"


# ------------------------------------------------------------------ prettify_natural_key shapes

def test_prettify_single_key():
    assert prettify_natural_key("name=jane lee") == "Jane Lee"


def test_prettify_composite_joins_values():
    assert prettify_natural_key("name=jane lee\x1fcompany=acme") == "Jane Lee · Acme"


def test_prettify_empty_returns_none():
    assert prettify_natural_key("") is None
    assert prettify_natural_key(None) is None


def test_prettify_preserves_apostrophes():
    # str.title() would mangle "o'brien" -> "O'Brien" ... but also "acme's" -> "Acme'S";
    # the word-capitalizer must never touch anything past the first letter.
    assert prettify_natural_key("name=o'brien's pub") == "O'brien's Pub"


# ------------------------------------------------------------------ is_idlike heuristic

def test_uuids_are_idlike():
    assert is_idlike("550e8400-e29b-41d4-a716-446655440000")
    assert is_idlike("session-550e8400-e29b-41d4-a716-446655440000")
    assert is_idlike("Session 550e8400-e29b-41d4-a716-446655440000 (2026-07-16)")


def test_hex_runs_and_entity_ids_are_idlike():
    assert is_idlike("3fa4b2c9d1e0")
    assert is_idlike("person:3fa4b2c9d1e0")
    assert is_idlike("a1b2c3d4e5f6a7b8")


def test_session_slugs_are_idlike():
    assert is_idlike("asd0fds-40yadshu")
    assert is_idlike("x7kq9pw2-mtr41z8v")


def test_human_names_are_not_idlike():
    for name in ["Jane Lee", "Acme Corp", "Project Neptune", "GPT-4 Turbo", "7-Eleven",
                 "Q3 2026 Board Review", "O'Brien & Co", "web3", "MI6", "B2B Marketing",
                 "sess-e2e", "Series B"]:
        assert not is_idlike(name), name


def test_empty_is_not_idlike():
    assert not is_idlike("")
    assert not is_idlike(None)
