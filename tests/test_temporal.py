"""Temporal validity + recency (Fable #16) — reads over the append-only log.

These exercise the backend-agnostic temporal reads on BOTH log-store backends via the
parametrized `log_store` fixture (Postgres + SQLite): observed_at (valid time) riding the
`_prov` provenance channel, the derived superseded_at history view, and the ephemeral as-of
(transaction-time) fold. They assert the temporal path is a pure READ — it never mutates the
materialized tables or watermarks.
"""

from datetime import datetime, timedelta, timezone


def _key(log_store, name):
    """The resolved natural key for a company named `name` (the topology has a resolution
    policy, so the stored key is derive_key's normalized form, e.g. 'name=acme')."""
    return log_store.derive_key("company", {"name": name})


# ── Piece 1: observed_at (valid time) via _prov ───────────────────────────────────────────

def test_observed_at_rides_prov_channel(log_store):
    """An event carrying observed_at folds it into payload['_prov'] (no schema change) and it
    surfaces in entity_provenance."""
    log_store.append_events([{
        "kind": "entity", "entity_type": "company", "entity_key": "Acme",
        "observed_at": "2020-01-01T00:00:00+00:00",
        "payload": {"properties": {"name": "Acme"}}}])
    ev = log_store.read_events()[0]
    assert ev["payload"]["_prov"]["observed_at"] == "2020-01-01T00:00:00+00:00"
    prov = log_store.entity_provenance("company", _key(log_store, "Acme"))
    assert prov[0]["observed_at"] == "2020-01-01T00:00:00+00:00"


def test_observed_at_defaults_to_ts_when_absent(log_store):
    """A legacy event (no observed_at) stays byte-identical: no _prov key is added for it, and
    observed_at defaults to the event's ts on read."""
    log_store.append_events([{
        "kind": "entity", "entity_type": "company", "entity_key": "Acme",
        "payload": {"properties": {"name": "Acme"}}}])
    ev = log_store.read_events()[0]
    assert "_prov" not in (ev["payload"] or {})
    prov = log_store.entity_provenance("company", _key(log_store, "Acme"))
    assert prov[0]["observed_at"] == ev["ts"]


# ── Piece 2: derived superseded_at history view ───────────────────────────────────────────

def test_entity_history_derives_superseded_at(log_store):
    """Three updates on one entity: each earlier value is superseded_at the NEXT event's
    observed_at; the latest value has superseded_at None."""
    log_store.append_events([
        {"kind": "entity", "entity_type": "company", "entity_key": "Acme",
         "observed_at": "2020-01-01T00:00:00+00:00",
         "payload": {"properties": {"name": "Acme", "hq": "Boston"}}},
        {"kind": "entity", "entity_type": "company", "entity_key": "Acme",
         "observed_at": "2021-01-01T00:00:00+00:00",
         "payload": {"properties": {"name": "Acme", "hq": "NYC"}}},
        {"kind": "entity", "entity_type": "company", "entity_key": "Acme",
         "observed_at": "2022-01-01T00:00:00+00:00",
         "payload": {"properties": {"name": "Acme", "hq": "SF"}}}])
    hist = log_store.entity_history("company", _key(log_store, "Acme"))
    assert [h["observed_at"] for h in hist] == [
        "2020-01-01T00:00:00+00:00", "2021-01-01T00:00:00+00:00", "2022-01-01T00:00:00+00:00"]
    assert hist[0]["superseded_at"] == "2021-01-01T00:00:00+00:00"
    assert hist[1]["superseded_at"] == "2022-01-01T00:00:00+00:00"
    assert hist[2]["superseded_at"] is None
    assert hist[2]["properties"]["hq"] == "SF"


def test_entity_history_empty_for_unknown(log_store):
    assert log_store.entity_history("company", _key(log_store, "Nope")) == []


# ── Piece 3: as-of (transaction time) ephemeral fold ──────────────────────────────────────

def test_entities_as_of_transaction_time(log_store):
    log_store.append_events([{
        "kind": "entity", "entity_type": "company", "entity_key": "Acme",
        "payload": {"properties": {"name": "Acme", "hq": "Boston"}}}])
    # Everything appended so far is before "now + 1h"; the entity exists as of then.
    future = (datetime.now(timezone.utc) + timedelta(hours=1)).isoformat()
    state = log_store.entities_as_of(future)
    acme = next(e for e in state if e["natural_key"] == _key(log_store, "Acme"))
    assert acme["properties"]["hq"] == "Boston"
    # ...but NOT as of a time before the first event.
    past = (datetime.now(timezone.utc) - timedelta(days=3650)).isoformat()
    assert log_store.entities_as_of(past) == []


def test_as_of_is_read_only(log_store):
    """The as-of fold must not mutate materialized state or the materialization watermark."""
    log_store.append_events([{
        "kind": "entity", "entity_type": "company", "entity_key": "Acme",
        "payload": {"properties": {"name": "Acme"}}}])
    log_store.replay()
    before_entities = log_store.current_entities()
    before_wm = log_store._materialized_watermark()
    log_store.entities_as_of((datetime.now(timezone.utc) + timedelta(hours=1)).isoformat())
    log_store.entities_as_of((datetime.now(timezone.utc) - timedelta(days=9999)).isoformat())
    assert log_store.current_entities() == before_entities
    assert log_store._materialized_watermark() == before_wm


# ── Piece 3b: as-of == replay-to-cutoff equivalence (marker folding) ──────────────────────
# entities_as_of(T) must equal a REAL replay-to-cutoff: delete every event with ts > T, replay,
# read current_entities(). The bug was that as-of ignored merge/alias markers, re-materializing a
# merged-away loser as a phantom live entity. These harness scenarios pin the equivalence on BOTH
# backends: merge before/after T, alias before/after T, chained merge, property-update ordering.

# Fixed ascending transaction times (canonical UTC ISO, so a lexical drop-by-ts is unambiguous).
_T1 = "2020-01-01T00:00:00+00:00"
_T2 = "2020-02-01T00:00:00+00:00"
_T3 = "2020-03-01T00:00:00+00:00"
_T4 = "2020-04-01T00:00:00+00:00"


def _company(name, **props):
    return {"kind": "entity", "entity_type": "company", "entity_key": name,
            "payload": {"properties": {"name": name, **props}}}


def _merge(winner, loser):
    return {"kind": "merge", "payload": {"entity_type": "company",
            "winner_key": winner, "loser_key": loser, "actor": "user"}}


def _alias(canonical, alias_key):
    return {"kind": "alias", "payload": {"entity_type": "company",
            "canonical_key": canonical, "alias_key": alias_key, "actor": "user"}}


def _state(records):
    """(entity_type, natural_key) -> properties, for set+property equivalence comparison."""
    return {(r["entity_type"], r["natural_key"]): r["properties"] for r in records}


def _append_at(log_store, event, ts):
    """Append one event and stamp it with a controlled transaction time `ts`."""
    (eid,) = log_store.append_events([event])
    log_store.query("UPDATE event_log SET ts = %s WHERE event_id = %s", (ts, eid))
    return eid


def _asof_vs_replay(log_store, events_with_ts, cutoff):
    """Append (event, ts) pairs, capture entities_as_of(cutoff), then build the ground-truth
    replay-to-cutoff (drop events with ts > cutoff, replay, read current_entities) and return
    (as_of_state, replay_state) for comparison. Mutates the store — call last in a test."""
    ids = [(_append_at(log_store, ev, ts), ts) for ev, ts in events_with_ts]
    as_of = _state(log_store.entities_as_of(cutoff))
    cut = log_store._parse_ts(cutoff)
    drop = [eid for eid, ts in ids if log_store._parse_ts(ts) > cut]
    if drop:
        ph = ",".join("%s" for _ in drop)
        log_store.query(f"DELETE FROM event_log WHERE event_id IN ({ph})", tuple(drop))
    log_store.replay()
    return as_of, _state(log_store.current_entities())


def test_as_of_equals_replay_merge_before_T(log_store):
    """THE failing case: a merge BEFORE T folds the loser away. as-of must NOT resurrect it."""
    events = [(_company("Acme", hq="Boston"), _T1),
              (_company("Acme Corp", hq="NYC"), _T2),
              (_merge("Acme Corp", "Acme"), _T3)]
    as_of, truth = _asof_vs_replay(log_store, events, cutoff=_T4)
    assert as_of == truth
    # The merged-away loser is gone; only the winner survives (with the winner's own props).
    assert (("company", _key(log_store, "Acme")) not in as_of)
    assert as_of[("company", _key(log_store, "Acme Corp"))]["hq"] == "NYC"


def test_as_of_equals_replay_merge_after_T(log_store):
    """A merge AFTER T has not happened yet — both entities are still separate as of T."""
    events = [(_company("Acme"), _T1),
              (_company("Acme Corp"), _T2),
              (_merge("Acme Corp", "Acme"), _T4)]
    as_of, truth = _asof_vs_replay(log_store, events, cutoff=_T3)
    assert as_of == truth
    assert ("company", _key(log_store, "Acme")) in as_of
    assert ("company", _key(log_store, "Acme Corp")) in as_of


def test_as_of_equals_replay_alias_before_T(log_store):
    """An alias BEFORE T redirects a later ingest under the alias key onto the canonical."""
    events = [(_company("Acme Corp"), _T1),
              (_alias("Acme Corp", "Acme"), _T2),
              (_company("Acme", hq="Boston"), _T3)]   # lands on the canonical
    as_of, truth = _asof_vs_replay(log_store, events, cutoff=_T4)
    assert as_of == truth
    # Only the canonical exists; the alias key never materialized its own entity.
    assert set(as_of) == {("company", _key(log_store, "Acme Corp"))}
    assert as_of[("company", _key(log_store, "Acme Corp"))]["hq"] == "Boston"


def test_as_of_equals_replay_alias_after_T(log_store):
    """An alias AFTER T is not yet in effect: the pre-alias ingest under that key stands alone."""
    events = [(_company("Acme Corp"), _T1),
              (_alias("Acme Corp", "Acme"), _T4)]
    as_of, truth = _asof_vs_replay(log_store, events, cutoff=_T2)
    assert as_of == truth
    assert set(as_of) == {("company", _key(log_store, "Acme Corp"))}


def test_as_of_equals_replay_chained_merge_before_T(log_store):
    """Chained merges B->A then A->C before T fold everything into the final winner C."""
    events = [(_company("A"), _T1),
              (_company("B"), _T2),
              (_company("C"), _T3),
              (_merge("A", "B"), _T4),      # B -> A
              (_merge("C", "A"), _T4)]      # A -> C  (so B -> C transitively)
    as_of, truth = _asof_vs_replay(log_store, events, cutoff=_T4)
    assert as_of == truth
    assert set(as_of) == {("company", _key(log_store, "C"))}


def test_as_of_equals_replay_property_updates_straddling_T(log_store):
    """Two updates on one entity straddling T: as-of reflects only the value(s) known by T."""
    events = [(_company("Acme", hq="Boston"), _T1),
              (_company("Acme", hq="NYC"), _T3)]
    as_of, truth = _asof_vs_replay(log_store, events, cutoff=_T2)
    assert as_of == truth
    assert as_of[("company", _key(log_store, "Acme"))]["hq"] == "Boston"


# ── Tier 1 #5 FIX 1: entities_as_of must apply the SAME confidence-floor guard live
# materialization does — a below-floor "rumor" between two trusted values must never surface at
# an as-of time between them (the footgun the adversarial review caught: the old wholesale
# last-write-wins fold here could show a below-floor value the real graph at T never held).

def _company_conf(name, confidence, **props):
    ev = _company(name, **props)
    ev["confidence"] = confidence
    return ev


def test_as_of_equals_replay_confidence_guard_matches_full_replay(log_store):
    """(0.95 CTO -> 0.3 VP guarded -> 0.8 correction): at a T between the 0.3 and 0.8 events,
    as-of must show the still-trusted "CTO" (NOT the 0.3 rumor), matching a REAL replay-to-cutoff
    at the same T with the SAME (default) floor on both sides — the determinism invariant."""
    events = [(_company_conf("Sam", 0.95, role="CTO"), _T1),
              (_company_conf("Sam", 0.3, role="VP"), _T2),            # below floor: guarded
              (_company_conf("Sam", 0.8, role="CTO-emeritus"), _T4)]  # later confident correction
    as_of, truth = _asof_vs_replay(log_store, events, cutoff=_T3)   # between the T2 rumor and T4
    assert as_of == truth
    assert as_of[("company", _key(log_store, "Sam"))]["role"] == "CTO"   # NOT the 0.3 rumor


def test_as_of_explicit_floor_matches_replay_with_same_floor(log_store):
    """A caller passing an EXPLICIT floor (mirroring server.py's profile-resolved _demote_floor())
    must fold identically to a replay()/rebuild_from_log() bounded to T with that SAME floor —
    even when it differs from the env-only default. Here a custom floor of 0.5 demotes an update
    that the default 0.35 floor would have accepted, proving entities_as_of actually USES the
    explicit floor rather than silently falling back to the default."""
    events = [(_company_conf("Robin", 0.9, role="CTO"), _T1),
              (_company_conf("Robin", 0.4, role="VP"), _T2)]   # >= default 0.35, < custom 0.5
    custom_floor = 0.5
    for ev, ts in events:
        _append_at(log_store, ev, ts)
    # At the explicit custom floor (0.5): the 0.4 update is a guarded rumor -> "CTO" surfaces,
    # matching a replay bounded to the same floor.
    as_of_custom = _state(log_store.entities_as_of(_T3, floor=custom_floor))
    log_store.replay(floor=custom_floor)
    truth_custom = _state(log_store.current_entities())
    assert as_of_custom == truth_custom
    assert as_of_custom[("company", _key(log_store, "Robin"))]["role"] == "CTO"
    # Sanity: at the DEFAULT floor (0.35, no explicit floor passed), the SAME 0.4 update is
    # trusted and wins -- proving the explicit 0.5 above, not the default, drove the guard.
    as_of_default = _state(log_store.entities_as_of(_T3))
    assert as_of_default[("company", _key(log_store, "Robin"))]["role"] == "VP"


# ── Retraction lossiness (honest, unfixable v1 limitation) ────────────────────────────────

def test_as_of_after_retraction_shows_entity_absent(log_store):
    """A retraction physically PURGES the entity's events, so as-of AFTER a retraction correctly
    shows the entity absent — AND, because the events are gone, an as-of for a time BEFORE the
    retraction (when the entity truly existed) also cannot reconstruct it. This lossy behavior is
    documented on the public contract; the test pins it so the limitation stays visible."""
    _append_at(log_store, _company("Acme", hq="Boston"), _T1)
    log_store.replay()
    log_store.retract_entity("company", "Acme")
    # After the retraction: absent as of "now" (correct).
    future = (datetime.now(timezone.utc) + timedelta(hours=1)).isoformat()
    assert all(r["natural_key"] != _key(log_store, "Acme")
               for r in log_store.entities_as_of(future))
    # LOSSY: even as of _T2 (after the entity's t1 creation, before the retraction) it is absent —
    # the purged events can no longer be replayed. This is the documented, unavoidable limitation.
    assert all(r["natural_key"] != _key(log_store, "Acme")
               for r in log_store.entities_as_of(_T2))
