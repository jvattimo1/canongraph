"""W3-11 — contradiction radar: two differently-sourced claims that disagree about the SAME
single-valued property, RIGHT NOW.

Both-backend (postgres + sqlite via the `log_store` fixture) unit tests for
``canongraph.contradictions.find_contradictions`` — a pure, deterministic, METADATA-ONLY fold over
the event log (no LLM, no document text). The tests are written around the precision boundary,
because that is the whole product: a noisy contradiction list is worse than none.

FLAGGED:   two different sources whose CURRENT belief about one opt-in `single_valued` property
           disagrees, close enough in time that the newer one did not simply supersede the older.
NOT FLAGGED: one source revising itself over time; a stale cross-source value the newer one
           cleanly supersedes; a later agreement; a property nobody annotated as single-valued;
           values that differ only by case/whitespace; assertions with no attributable source;
           low-confidence assertions; demoted or retracted facts.
"""
import pytest

from canongraph import contradictions as C
from canongraph.topology import load_topology


# ── fixtures / helpers ───────────────────────────────────────────────────────────────────────
def _topology(company=("hq",), deal=()):
    """buyout-pe with an OPT-IN single_valued annotation (the only thing that turns detection on)."""
    t = load_topology("topologies/buyout-pe.yaml")
    t.entity("company").single_valued = list(company)
    t.entity("deal").single_valued = list(deal)
    return t


def _ev(etype, ident, props, source=None, actor=None, at=None, confidence=None, verified=False):
    ev = {"kind": "entity", "entity_type": etype, "entity_key": next(iter(ident.values())),
          "payload": {"properties": {**ident, **props}}}
    if source is not None:
        ev["source"] = source
    if actor is not None:
        ev["actor"] = actor
    if at is not None:
        ev["observed_at"] = at
    if confidence is not None:
        ev["confidence"] = confidence
    if verified:
        ev["verified"] = True
    return ev


def _hq(value, source=None, at=None, actor=None, confidence=None, verified=False, name="Acme"):
    return _ev("company", {"name": name}, {"hq": value}, source=source, actor=actor, at=at,
               confidence=confidence, verified=verified)


def _write(store, events):
    store.append_events(events)
    store.apply_incremental()


def _find(store, topology=None, **kw):
    return C.find_contradictions(store, topology or _topology(), **kw)


def _values(c):
    return {v["value"] for v in c["values"]}


# ── the headline case: two sources disagree about the current value ──────────────────────────
def test_two_sources_disagreeing_now_is_flagged(log_store):
    _write(log_store, [
        _hq("Boston", source="contract.pdf", at="2026-06-01T00:00:00+00:00", confidence=0.9),
        _hq("New York", source="slack", at="2026-06-10T00:00:00+00:00", confidence=0.8),
    ])
    report = _find(log_store)
    assert report["contradiction_count"] == 1
    c = report["contradictions"][0]
    assert c["entity_type"] == "company"
    assert c["property"] == "hq"
    assert _values(c) == {"Boston", "New York"}
    # BOTH sides are returned with their own provenance — neither is silently dropped.
    by_value = {v["value"]: v for v in c["values"]}
    assert by_value["New York"]["sources"][0]["source"] == "slack"
    assert by_value["Boston"]["sources"][0]["source"] == "contract.pdf"
    assert by_value["Boston"]["sources"][0]["confidence"] == 0.9
    assert by_value["Boston"]["sources"][0]["observed_at"].startswith("2026-06-01")
    assert c["gap_days"] == pytest.approx(9.0, abs=0.01)
    assert c["source_count"] == 2


def test_different_actors_same_source_channel_still_counts_as_two_sources(log_store):
    _write(log_store, [
        _hq("Boston", actor="assistant", at="2026-06-01T00:00:00+00:00"),
        _hq("New York", actor="alice", at="2026-06-03T00:00:00+00:00"),
    ])
    report = _find(log_store)
    assert report["contradiction_count"] == 1
    assert _values(report["contradictions"][0]) == {"Boston", "New York"}


# ── supersession is NOT a contradiction ──────────────────────────────────────────────────────
def test_same_source_revising_itself_is_not_a_contradiction(log_store):
    """One source changing its mind over time is a normal update, not a disagreement."""
    _write(log_store, [
        _hq("Boston", source="crm", at="2026-01-01T00:00:00+00:00", confidence=0.9),
        _hq("New York", source="crm", at="2026-06-01T00:00:00+00:00", confidence=0.9),
    ])
    assert _find(log_store)["contradiction_count"] == 0


def test_stale_cross_source_value_is_cleanly_superseded(log_store):
    """A five-year-old claim from another source is superseded, not contradicted: beyond
    `max_gap_days` the newer assertion is assumed to have replaced the older one."""
    _write(log_store, [
        _hq("Boston", source="contract.pdf", at="2019-01-01T00:00:00+00:00"),
        _hq("New York", source="slack", at="2026-06-01T00:00:00+00:00"),
    ])
    assert _find(log_store)["contradiction_count"] == 0
    # ...but it IS surfaced if the caller widens the window explicitly.
    assert _find(log_store, max_gap_days=5000)["contradiction_count"] == 1


def test_later_agreement_clears_the_contradiction(log_store):
    """Once the dissenting source re-asserts the same value, the sources agree — nothing to flag."""
    _write(log_store, [
        _hq("Boston", source="contract.pdf", at="2026-06-01T00:00:00+00:00"),
        _hq("New York", source="slack", at="2026-06-05T00:00:00+00:00"),
    ])
    assert _find(log_store)["contradiction_count"] == 1
    _write(log_store, [_hq("New York", source="contract.pdf", at="2026-06-09T00:00:00+00:00")])
    assert _find(log_store)["contradiction_count"] == 0


# ── noise control: nothing is watched unless the topology opts in ────────────────────────────
def test_no_single_valued_annotation_flags_nothing(log_store):
    _write(log_store, [
        _hq("Boston", source="contract.pdf", at="2026-06-01T00:00:00+00:00"),
        _hq("New York", source="slack", at="2026-06-03T00:00:00+00:00"),
    ])
    report = _find(log_store, topology=_topology(company=()))
    assert report["contradiction_count"] == 0
    assert report["watched"] == {}


def test_unannotated_property_on_a_watched_type_is_not_flagged(log_store):
    """`deal.date` is genuinely multi-valued-ish and NOT annotated: two sources disagreeing about
    it must produce zero noise, even though `company.hq` on the same topology IS watched."""
    _write(log_store, [
        _ev("deal", {"codename": "Falcon"}, {"date": "2026-01-01"}, source="a",
            at="2026-06-01T00:00:00+00:00"),
        _ev("deal", {"codename": "Falcon"}, {"date": "2026-02-02"}, source="b",
            at="2026-06-02T00:00:00+00:00"),
    ])
    assert _find(log_store)["contradiction_count"] == 0
    # annotating it turns detection on for that property only.
    assert _find(log_store, topology=_topology(deal=("date",)))["contradiction_count"] == 1


def test_resolution_key_property_is_never_watched(log_store):
    """A resolution key IS the identity — two different values are two different entities, never a
    contradiction — so it is dropped from the watch set even if annotated."""
    t = _topology(company=("name", "hq"))
    _write(log_store, [_hq("Boston", source="a", at="2026-06-01T00:00:00+00:00")])
    report = _find(log_store, topology=t)
    assert report["watched"] == {"company": ["hq"]}


def test_case_and_whitespace_variants_are_not_a_contradiction(log_store):
    _write(log_store, [
        _hq("Boston", source="contract.pdf", at="2026-06-01T00:00:00+00:00"),
        _hq("  boston ", source="slack", at="2026-06-03T00:00:00+00:00"),
    ])
    assert _find(log_store)["contradiction_count"] == 0


def test_unattributable_assertions_are_not_flagged(log_store):
    """With no source and no actor on either side we cannot PROVE two sources disagree — so we
    say nothing rather than guess (precision over recall)."""
    _write(log_store, [
        _hq("Boston", at="2026-06-01T00:00:00+00:00"),
        _hq("New York", at="2026-06-03T00:00:00+00:00"),
    ])
    assert _find(log_store)["contradiction_count"] == 0


def test_one_side_missing_provenance_is_not_flagged(log_store):
    """A known source vs an unattributed assertion is not positive evidence of TWO sources."""
    _write(log_store, [
        _hq("Boston", source="contract.pdf", at="2026-06-01T00:00:00+00:00"),
        _hq("New York", at="2026-06-03T00:00:00+00:00"),
    ])
    assert _find(log_store)["contradiction_count"] == 0


# ── confidence / demotion / retraction ───────────────────────────────────────────────────────
def test_low_confidence_side_is_ignored(log_store):
    _write(log_store, [
        _hq("Boston", source="contract.pdf", at="2026-06-01T00:00:00+00:00", confidence=0.9),
        _hq("New York", source="slack", at="2026-06-03T00:00:00+00:00", confidence=0.1),
    ])
    assert _find(log_store)["contradiction_count"] == 0
    # both sides confident enough -> flagged; and the caller can raise the bar.
    _write(log_store, [_hq("New York", source="slack", at="2026-06-04T00:00:00+00:00",
                           confidence=0.8)])
    assert _find(log_store)["contradiction_count"] == 1
    assert _find(log_store, min_confidence=0.85)["contradiction_count"] == 0


def test_unstamped_confidence_does_not_disqualify(log_store):
    """No confidence recorded == unknown, not low (the same convention prune.py's `_fold_conf`
    uses): an unstamped assertion still counts."""
    _write(log_store, [
        _hq("Boston", source="contract.pdf", at="2026-06-01T00:00:00+00:00"),
        _hq("New York", source="slack", at="2026-06-03T00:00:00+00:00", confidence=0.9),
    ])
    assert _find(log_store)["contradiction_count"] == 1


def test_demoted_entity_is_excluded(log_store):
    _write(log_store, [
        _hq("Boston", source="contract.pdf", at="2026-06-01T00:00:00+00:00"),
        _hq("New York", source="slack", at="2026-06-03T00:00:00+00:00"),
    ])
    assert _find(log_store)["contradiction_count"] == 1
    nk = log_store.derive_key("company", {"name": "Acme"})
    _write(log_store, [{"kind": "demotion", "payload": {
        "target": {"type": "entity", "entity_type": "company", "natural_key": nk},
        "actor": "pruner", "tier": "soft"}}])
    assert _find(log_store)["contradiction_count"] == 0
    # promoting it back restores the finding (nothing was lost).
    _write(log_store, [{"kind": "promotion", "payload": {
        "target": {"type": "entity", "entity_type": "company", "natural_key": nk},
        "actor": "user"}}])
    assert _find(log_store)["contradiction_count"] == 1


def test_retracted_entity_is_excluded(log_store):
    _write(log_store, [
        _hq("Boston", source="contract.pdf", at="2026-06-01T00:00:00+00:00"),
        _hq("New York", source="slack", at="2026-06-03T00:00:00+00:00"),
    ])
    assert _find(log_store)["contradiction_count"] == 1
    log_store.retract_entity("company", "Acme", actor="user")
    log_store.replay()
    assert _find(log_store)["contradiction_count"] == 0


# ── shape / bounds ───────────────────────────────────────────────────────────────────────────
def test_three_sources_three_values_lists_every_side(log_store):
    _write(log_store, [
        _hq("Boston", source="contract.pdf", at="2026-06-01T00:00:00+00:00"),
        _hq("New York", source="slack", at="2026-06-03T00:00:00+00:00"),
        _hq("Chicago", source="crm", at="2026-06-05T00:00:00+00:00"),
    ])
    c = _find(log_store)["contradictions"][0]
    assert _values(c) == {"Boston", "New York", "Chicago"}
    assert c["source_count"] == 3
    # newest-first, deterministically
    assert [v["value"] for v in c["values"]] == ["Chicago", "New York", "Boston"]


def test_filters_and_limit(log_store):
    _write(log_store, [
        _hq("Boston", source="a", at="2026-06-01T00:00:00+00:00", name="Acme"),
        _hq("New York", source="b", at="2026-06-03T00:00:00+00:00", name="Acme"),
        _hq("Paris", source="a", at="2026-06-01T00:00:00+00:00", name="Zenith"),
        _hq("Berlin", source="b", at="2026-06-03T00:00:00+00:00", name="Zenith"),
        _ev("deal", {"codename": "Falcon"}, {"date": "2026-01-01"}, source="a",
            at="2026-06-01T00:00:00+00:00"),
        _ev("deal", {"codename": "Falcon"}, {"date": "2026-02-02"}, source="b",
            at="2026-06-02T00:00:00+00:00"),
    ])
    t = _topology(company=("hq",), deal=("date",))
    assert _find(log_store, topology=t)["contradiction_count"] == 3
    assert _find(log_store, topology=t, entity_type="company")["contradiction_count"] == 2
    assert _find(log_store, topology=t, property_name="date")["contradiction_count"] == 1
    capped = _find(log_store, topology=t, limit=1)
    assert capped["contradiction_count"] == 1 and capped["truncated"] is True
    assert capped["total"] == 3


def test_result_is_deterministic(log_store):
    _write(log_store, [
        _hq("Paris", source="a", at="2026-06-01T00:00:00+00:00", name="Zenith"),
        _hq("Berlin", source="b", at="2026-06-03T00:00:00+00:00", name="Zenith"),
        _hq("Boston", source="a", at="2026-06-01T00:00:00+00:00", name="Acme"),
        _hq("New York", source="b", at="2026-06-03T00:00:00+00:00", name="Acme"),
    ])
    a = _find(log_store)
    b = _find(log_store)
    assert a == b
    assert [c["natural_key"] for c in a["contradictions"]] == \
        sorted(c["natural_key"] for c in a["contradictions"])


def test_long_values_are_truncated(log_store):
    long_a, long_b = "A" * 900, "B" * 900
    _write(log_store, [
        _hq(long_a, source="a", at="2026-06-01T00:00:00+00:00"),
        _hq(long_b, source="b", at="2026-06-03T00:00:00+00:00"),
    ])
    c = _find(log_store)["contradictions"][0]
    for v in c["values"]:
        assert len(v["value"]) <= C.MAX_VALUE_CHARS
        assert v["value_truncated"] is True


def test_verified_is_surfaced_per_side(log_store):
    _write(log_store, [
        _hq("Boston", source="contract.pdf", at="2026-06-01T00:00:00+00:00", verified=True),
        _hq("New York", source="slack", at="2026-06-03T00:00:00+00:00"),
    ])
    c = _find(log_store)["contradictions"][0]
    by_value = {v["value"]: v for v in c["values"]}
    assert by_value["Boston"]["sources"][0]["verified"] is True
    assert by_value["New York"]["sources"][0]["verified"] is False


def test_empty_log_is_clean(log_store):
    report = _find(log_store)
    assert report["contradiction_count"] == 0
    assert report["contradictions"] == []
    assert report["watched"] == {"company": ["hq"]}
