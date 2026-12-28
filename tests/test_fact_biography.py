"""Fact Biography — the whole life of one belief, not just its newest record.

`/api/entity` has always returned the FULL provenance array, but the viewer dossier rendered only
`provenance[0]` and threw the rest away. These tests pin the data contract the biography needs:
the detail payload carries every observation AND the per-value supersession timeline
(`history`, each entry with a derived `superseded_at`), joinable by `event_id` — so the dossier can
show who said what, when, how sure they were, and what each observation changed.
"""
import pytest

from canongraph.topology import load_topology
from canongraph.viewer import entity_detail


def _ent(key, props, confidence=None, actor=None, source=None):
    ev = {"kind": "entity", "entity_type": "company", "entity_key": key,
          "payload": {"properties": props}}
    if confidence is not None:
        ev["confidence"] = confidence
    if source is not None:
        ev["source"] = source
    if actor is not None:
        ev["payload"]["_prov"] = {"actor": actor}
    return ev


def _entity_id(log, natural_key):
    return next(e["entity_id"] for e in log.current_entities()
                if e["entity_type"] == "company" and e["natural_key"] == natural_key)


@pytest.fixture
def seeded(log_store):
    """One entity revised three times by two different actors."""
    log_store.append_events([_ent("Acme", {"name": "Acme", "hq": "Boston"},
                                  confidence=0.9, actor="jane", source="kickoff.md")])
    log_store.apply_incremental()
    log_store.append_events([_ent("Acme", {"name": "Acme", "hq": "New York"},
                                  confidence=0.95, actor="tom", source="slack")])
    log_store.apply_incremental()
    log_store.append_events([_ent("Acme", {"name": "Acme", "hq": "New York", "stage": "customer"},
                                  confidence=0.8, actor="tom", source="crm")])
    log_store.apply_incremental()
    return log_store


def test_detail_returns_every_observation_not_just_the_newest(seeded):
    nk = seeded.derive_key("company", {"name": "Acme"})
    d = entity_detail(seeded, _entity_id(seeded, nk))
    assert d["found"] is True
    assert len(d["provenance"]) == 3, "the dossier needs the whole life of the belief"


def test_detail_carries_the_supersession_timeline(seeded):
    nk = seeded.derive_key("company", {"name": "Acme"})
    d = entity_detail(seeded, _entity_id(seeded, nk))
    hist = d["history"]
    assert len(hist) == 3
    # oldest-first, and only the CURRENT value is still in force
    assert [h["superseded_at"] is None for h in hist] == [False, False, True]


def test_history_and_provenance_join_by_event_id(seeded):
    """The join that makes the biography possible: every history entry must find its actor/source."""
    nk = seeded.derive_key("company", {"name": "Acme"})
    d = entity_detail(seeded, _entity_id(seeded, nk))
    by_id = {p["event_id"]: p for p in d["provenance"]}
    actors = [by_id[h["event_id"]]["actor"] for h in d["history"]]
    assert actors == ["jane", "tom", "tom"]


def test_history_records_the_value_that_changed(seeded):
    """'hq: Boston -> New York' — the git-blame payoff — must be derivable from the payload."""
    nk = seeded.derive_key("company", {"name": "Acme"})
    d = entity_detail(seeded, _entity_id(seeded, nk))
    hqs = [h["properties"].get("hq") for h in d["history"]]
    assert hqs == ["Boston", "New York", "New York"]


def test_per_observation_confidence_is_preserved(seeded):
    nk = seeded.derive_key("company", {"name": "Acme"})
    d = entity_detail(seeded, _entity_id(seeded, nk))
    assert [h["confidence"] for h in d["history"]] == [0.9, 0.95, 0.8]


def test_single_observation_entity_still_works(log_store):
    log_store.append_events([_ent("Solo", {"name": "Solo"}, confidence=0.7, actor="jane")])
    log_store.apply_incremental()
    nk = log_store.derive_key("company", {"name": "Solo"})
    d = entity_detail(log_store, _entity_id(log_store, nk))
    assert len(d["history"]) == 1
    assert d["history"][0]["superseded_at"] is None, "a lone value is current, not superseded"
