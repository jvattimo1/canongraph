"""SF-8 (pre-launch scale audit): stop materializing whole tables just for a count / near-match.

- count_entities()/count_relationships() answer with SELECT COUNT(*) instead of len()-ing a full
  current_entities()/current_relationships() load (two full-table loads per write).
- candidates_for_type(entity_type, limit) filters by type + LIMITs in SQL, so resolution's
  near-match scan only touches that type's rows up to the cap — not every entity.

Both are exercised on BOTH backends via the parametrized `log_store` fixture.
"""
import pytest


def _seed(store):
    store.append_events([
        {"kind": "entity", "entity_type": "company", "entity_key": "Acme",
         "payload": {"properties": {"name": "Acme"}}},
        {"kind": "entity", "entity_type": "company", "entity_key": "Beta",
         "payload": {"properties": {"name": "Beta"}}},
        {"kind": "entity", "entity_type": "sector", "entity_key": "Cyber",
         "payload": {"properties": {"name": "Cyber"}}},
        {"kind": "relationship", "payload": {"rel_key": "in_sector",
            "from_type": "company", "from_key": "Acme", "to_type": "sector",
            "to_key": "Cyber", "properties": {}}},
    ])
    store.replay()


@pytest.mark.integration
def test_counts_match_full_load_length(log_store):
    _seed(log_store)
    assert log_store.count_entities() == len(log_store.current_entities()) == 3
    assert log_store.count_relationships() == len(log_store.current_relationships()) == 1


@pytest.mark.integration
def test_counts_empty_store(log_store):
    assert log_store.count_entities() == 0
    assert log_store.count_relationships() == 0


@pytest.mark.integration
def test_candidates_for_type_filters_and_decodes(log_store):
    _seed(log_store)
    companies = log_store.candidates_for_type("company", 100)
    assert {c.get("entity_type") for c in companies} == {"company"}
    # properties decoded to a dict on BOTH backends (never a raw JSON string)
    for c in companies:
        assert isinstance(c["properties"], dict)
    assert {c["properties"]["name"] for c in companies} == {"Acme", "Beta"}
    # matches the type-filtered slice of current_entities (same source, same rows)
    ce = [e for e in log_store.current_entities() if e.get("entity_type") == "company"]
    assert [c["entity_id"] for c in companies] == [e["entity_id"] for e in ce]


@pytest.mark.integration
def test_candidates_for_type_limit_caps_rows(log_store):
    _seed(log_store)
    assert len(log_store.candidates_for_type("company", 1)) == 1


@pytest.mark.integration
def test_candidates_for_type_empty(log_store):
    assert log_store.candidates_for_type("company", 100) == []
